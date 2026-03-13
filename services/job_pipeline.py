from __future__ import annotations

import json
import logging
import re

from ai.answer_generator import generate_answers
from ai.job_analyzer import analyze_job
from auth.catho_auth import CathoAuth
from config import settings
from database import db
from database.models import JobEntry
from notifier.discord_notifier import send_cycle_summary, send_job_alert
from scraper.catho_api import CathoAPI, filter_applicable_jobs
from services.distance_service import get_transit_info_for_job

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Pre-filter logic (moved from catho_api.py for save-all-first approach)
# ---------------------------------------------------------------------------

_SABADO_RE = re.compile(
    r"6\s*x\s*1"
    r"|sábados?(?!\s*(?:alternado|2|dois))"
    r"|sab(?:\.|\s)(?!\s*(?:alternado|2|dois))",
    re.IGNORECASE,
)


def _load_title_blacklist() -> list[str]:
    """Load blacklisted title words from JSON config."""
    try:
        data = json.loads(settings.TITLE_BLACKLIST_PATH.read_text(encoding="utf-8"))
        return [w.lower() for w in data.get("palavras", []) if w]
    except (FileNotFoundError, json.JSONDecodeError):
        return []


def _check_pre_filters(job: JobEntry) -> str | None:
    """Check if a job should be pre-filtered.

    Returns the filter reason string, or None if job passes all filters.
    """
    # Title blacklist check
    titulo_lower = job.data.titulo.lower()
    for palavra in _load_title_blacklist():
        if palavra in titulo_lower:
            return "titulo_blacklist"

    text = f"{job.data.descricao} {job.data.horario or ''}"
    if _SABADO_RE.search(text):
        return "escala_6x1"

    regime = (job.data.regime_contrato or "").lower()
    if "temporário" in regime or "temporario" in regime:
        return "contrato_temporario"

    return None


def run_pipeline(auth: CathoAuth, api: CathoAPI) -> None:
    """Execute the full job monitoring pipeline."""
    logger.info("=" * 60)
    logger.info("Iniciando ciclo do pipeline...")

    # 1. Ensure valid auth
    _ = auth.token

    # 2. Search jobs across all configured slugs
    all_jobs: list[JobEntry] = []
    seen_ids: set[int] = set()
    for slug in settings.CATHO_SEARCH_SLUGS:
        try:
            slug_jobs = api.search_all_pages(slug=slug)
            for j in slug_jobs:
                if j.job_id not in seen_ids:
                    seen_ids.add(j.job_id)
                    all_jobs.append(j)
            logger.info("Slug '%s': %d vagas", slug, len(slug_jobs))
        except Exception:
            logger.error("Erro ao buscar vagas para slug '%s'", slug, exc_info=True)

    if not all_jobs:
        logger.info("Nenhuma vaga encontrada")
        return

    logger.info("Total de vagas retornadas (dedup): %d", len(all_jobs))

    # 3. Sync can_apply_status for existing jobs + auto feedback
    synced = 0
    for job in all_jobs:
        if db.job_exists(job.job_id):
            prev_status = db.get_previous_can_apply_status(job.job_id)
            db.update_can_apply_status(job.job_id, job.can_apply_status)
            synced += 1

            # Auto feedback: if just applied (1→0) and it was a good job
            if prev_status == 1 and job.can_apply_status == 0 and db.is_boa_vaga(job.job_id):
                if not db.get_feedback(job.job_id):
                    db.save_feedback(
                        job.job_id, correct=True, comment="Candidatura realizada (automático)"
                    )
                    logger.info("Feedback positivo automático para vaga %d", job.job_id)

    if synced:
        logger.info("can_apply_status atualizado para %d vagas existentes", synced)

    # 4. Filter only applicable jobs (not already applied)
    jobs = filter_applicable_jobs(all_jobs)
    logger.info("Após filtro canApplyStatus != 0: %d", len(jobs))

    # 5. Save ALL new jobs to database (even filtered ones)
    new_jobs: list[JobEntry] = []
    filtered_schedule = 0
    filtered_temp = 0
    filtered_title = 0

    # Collect jobs from API that need processing
    api_job_ids = set()
    for job in jobs:
        if db.job_exists(job.job_id):
            # If it exists but is not analyzed and not filtered, we should process it
            db_job = db.get_job(job.job_id)
            if db_job and db_job["analisada"] == 0 and db_job["motivo_filtro"] is None:
                new_jobs.append(job)
                api_job_ids.add(job.job_id)
            continue

        api_job_ids.add(job.job_id)
        motivo_filtro = _check_pre_filters(job)
        db.save_job(job, motivo_filtro=motivo_filtro)

        if motivo_filtro == "titulo_blacklist":
            filtered_title += 1
            logger.info(
                "Vaga %d salva com filtro: %s (%s)", job.job_id, motivo_filtro, job.data.titulo
            )
        elif motivo_filtro == "escala_6x1":
            filtered_schedule += 1
            logger.info(
                "Vaga %d salva com filtro: %s (%s)", job.job_id, motivo_filtro, job.data.titulo
            )
        elif motivo_filtro == "contrato_temporario":
            filtered_temp += 1
            logger.info(
                "Vaga %d salva com filtro: %s (%s)", job.job_id, motivo_filtro, job.data.titulo
            )
        else:
            new_jobs.append(job)

    # 5.1 Reconstruct jobs stuck in DB that were never evaluated
    unanalyzed_rows = db.get_unanalyzed_jobs()
    stuck_jobs_recovered = 0
    for row in unanalyzed_rows:
        job_id = row["job_id"]
        # Skip if already added from the current API sync
        if job_id in api_job_ids:
            continue

        # Reconstruct just enough JobEntry to run through _process_job
        from database.models import JobData, Anunciante, VagaLocal
        import json

        # We need mock inner structs for safe evaluation
        # Assume missing ones default based on their type
        vagas_list = []
        if row["cidade"]:
            vagas_list = [
                VagaLocal(
                    paisId=1,
                    pais="Brasil",
                    estadoId=1,
                    estado="SP",
                    uf=row["uf"] or "",
                    cidadeId=1,
                    cidade=row["cidade"],
                    total=1,
                )
            ]

        job_data = JobData(
            id=job_id,
            titulo=row["titulo"] or "",
            data=row["data_publicacao"] or "",
            dataAtualizacao=row["data_publicacao"] or "",
            empId=0,
            salarioACombinar=(
                True if not row["salario_info"] or row["salario_info"] == "A Combinar" else False
            ),
            faixaSalarial=(
                row["salario_info"]
                if row["salario_info"] and row["salario_info"] != "A Combinar"
                else ""
            ),
            possuiQuest=bool(row["possui_quest"]),
            descricao=row["descricao"] or "",
            regimeContrato=row["regime_contrato"] or "",
            vagas=vagas_list,
            anunciante=Anunciante(
                nome=row["empresa"] or "Confidencial",
                confidencial=(row["empresa"] == "Confidencial"),
            ),
        )

        recovered_job = JobEntry(
            job_id=job_id, canApplyStatus=row["can_apply_status"] or 1, job_customized_data=job_data
        )
        new_jobs.append(recovered_job)
        stuck_jobs_recovered += 1

    if stuck_jobs_recovered > 0:
        logger.info("Recuperadas %d vagas não analisadas do banco de dados.", stuck_jobs_recovered)

    logger.info(
        "Vagas para processar: %d (novas/pendentes), %d pré-filtradas (título=%d, horário=%d, temporário=%d)",
        len(new_jobs),
        filtered_title + filtered_schedule + filtered_temp,
        filtered_title,
        filtered_schedule,
        filtered_temp,
    )

    # 6. Process each new job (only those that passed pre-filters)
    processed = 0
    notified = 0
    filtered_distance = 0

    for job in new_jobs:
        try:
            was_notified, was_distance_filtered, was_title_filtered = _process_job(job, api)
            if was_title_filtered:
                filtered_title += 1
                continue
            processed += 1
            if was_notified:
                notified += 1
            if was_distance_filtered:
                filtered_distance += 1
        except Exception:
            logger.error("Erro ao processar vaga %d", job.job_id, exc_info=True)

    logger.info(
        "Ciclo concluído: %d processadas, %d notificadas, %d eliminadas por distância",
        processed,
        notified,
        filtered_distance,
    )

    # 7. Send cycle summary to Discord
    send_cycle_summary(
        total_found=len(all_jobs),
        analyzed=processed,
        notified=notified,
        filtered_title=filtered_title,
        filtered_schedule=filtered_schedule,
        filtered_temp=filtered_temp,
        filtered_distance=filtered_distance,
    )


def _process_job(job: JobEntry, api: CathoAPI) -> tuple[bool, bool, bool]:
    """Process a single job: blacklist re-check, distance check, analyze, answer questions, notify.

    Returns (was_notified, was_distance_filtered, was_title_filtered).
    """
    data = job.data
    empresa = data.anunciante.nome if not data.anunciante.confidencial else "Confidencial"
    logger.info("Processando vaga: [%d] %s - %s", job.job_id, data.titulo, empresa)

    # Re-check title blacklist (words may have been added since collection)
    titulo_lower = data.titulo.lower()
    for palavra in _load_title_blacklist():
        if palavra in titulo_lower:
            logger.info(
                "Vaga %d filtrada por blacklist de título na análise: '%s' (%s)",
                job.job_id, palavra, data.titulo,
            )
            with db.get_connection() as conn:
                conn.execute(
                    "UPDATE vagas SET motivo_filtro = ? WHERE job_id = ?",
                    ("titulo_blacklist", job.job_id),
                )
                conn.commit()
            return False, False, True

    # Distance check before AI analysis
    transit_seconds, transit_text, destination = get_transit_info_for_job(job)
    transit_minutes = round(transit_seconds / 60) if transit_seconds else None
    transit_info = f"{transit_text} via transporte público" if transit_text else None

    # Save transit info
    if transit_minutes is not None:
        db.update_transit_minutes(job.job_id, transit_minutes)

    # Pre-filter by distance (saves AI costs)
    max_minutes = settings.MAX_TRANSIT_MINUTES
    if transit_minutes is not None and transit_minutes > max_minutes:
        logger.info(
            "Vaga %d eliminada por distância: %d min (max %d) para %s",
            job.job_id,
            transit_minutes,
            max_minutes,
            destination,
        )
        db.update_analysis(
            job_id=job.job_id,
            score=0,
            avaliacao=f"Eliminada por distância: {transit_text} de deslocamento via transporte público (limite: {max_minutes}min)",
            boa_vaga=False,
            transit_minutes=transit_minutes,
        )
        # Update motivo_filtro
        with db.get_connection() as conn:
            conn.execute(
                "UPDATE vagas SET motivo_filtro = ? WHERE job_id = ?",
                ("distancia", job.job_id),
            )
            conn.commit()
        return False, True, False

    # Fetch questions before analysis
    questions = None
    if data.possui_quest:
        try:
            questions = api.get_job_questions(job.job_id)
        except Exception:
            logger.warning("Erro ao obter perguntas da vaga %d", job.job_id, exc_info=True)

    # AI analysis
    analysis = analyze_job(job, questions=questions, transit_info=transit_info)

    # Only generate answers for good jobs (saves AI costs)
    answers = None
    if analysis.boa_vaga and questions:
        try:
            answers = generate_answers(questions)
        except Exception:
            logger.warning("Erro ao gerar respostas da vaga %d", job.job_id, exc_info=True)

    # Update database with analysis
    db.update_analysis(
        job_id=job.job_id,
        score=analysis.score,
        avaliacao=analysis.motivo,
        boa_vaga=analysis.boa_vaga,
        perguntas=questions,
        respostas=answers,
        transit_minutes=transit_minutes,
    )

    # Send Discord notification for good jobs
    if analysis.boa_vaga:
        send_job_alert(job, analysis, answers, transit_info=transit_info)
        return True, False, False

    logger.info("Vaga %d não é boa (score=%d), sem notificação", job.job_id, analysis.score)
    return False, False, False
