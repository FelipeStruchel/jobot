from __future__ import annotations

import logging

import httpx

from config import settings
from database.models import JobAnalysis, JobEntry

logger = logging.getLogger(__name__)


def _truncate_clean(text: str, max_len: int) -> str:
    """Truncate text at the last period or last full word within max_len."""
    if len(text) <= max_len:
        return text

    truncated = text[:max_len]

    # Try to cut at last period
    last_period = truncated.rfind(".")
    if last_period > max_len * 0.5:  # only if period is in the second half
        return truncated[: last_period + 1]

    # Otherwise cut at last space (full word)
    last_space = truncated.rfind(" ")
    if last_space > 0:
        return truncated[:last_space] + "..."

    return truncated + "..."


def _get_interest_label(score: int) -> tuple[int, str]:
    """Return (color, label) based on score."""
    if score >= 80:
        return 0x2ECC71, "Interesse Alto"  # green
    if score >= 65:
        return 0x3498DB, "Interesse Médio"  # blue
    if score >= 50:
        return 0xF39C12, "Interesse Baixo"  # orange
    return 0xE74C3C, "Sem Interesse"  # red (fallback)


def send_job_alert(
    job: JobEntry,
    analysis: JobAnalysis,
    answers: dict | None = None,
    transit_info: str | None = None,
) -> None:
    """Send a job alert to Discord via webhook."""
    if not settings.DISCORD_WEBHOOK_URL:
        logger.warning("DISCORD_WEBHOOK_URL não configurado, pulando notificação")
        return

    data = job.data
    empresa = data.anunciante.nome if not data.anunciante.confidencial else "Confidencial"
    cidade = data.vagas[0].cidade if data.vagas else "N/A"
    uf = data.vagas[0].uf if data.vagas else ""

    # Salary: prefer AI-extracted, fallback to API data
    salario = analysis.salario_extraido or (
        data.faixa_salarial if not data.salario_a_combinar else "A Combinar"
    )

    color, interesse = _get_interest_label(analysis.score)

    # Build embed fields (metadata only)
    fields = [
        {"name": "Empresa", "value": empresa, "inline": True},
        {"name": "Local", "value": f"{cidade}/{uf}", "inline": True},
        {"name": "Score IA", "value": f"**{analysis.score}/100** ({interesse})", "inline": True},
        {"name": "Regime", "value": data.regime_contrato or "N/A", "inline": True},
        {"name": "Salário", "value": salario, "inline": True},
        {"name": "Horário", "value": data.horario or "N/A", "inline": True},
        {"name": "Deslocamento", "value": transit_info or "Não calculado", "inline": True},
        {"name": "Avaliação", "value": analysis.motivo[:1024], "inline": False},
    ]

    # Questions and answers as separate numbered fields
    if answers and answers.get("respostas"):
        for i, r in enumerate(answers["respostas"][:5], 1):
            pergunta = r.get("pergunta", "?")
            resposta = r.get("resposta") or "-"
            fields.append(
                {
                    "name": f"Pergunta {i}: {pergunta}"[:256],
                    "value": resposta[:1024],
                    "inline": False,
                }
            )

    # Use embed description for the full job description (up to 4096 chars)
    descricao = _truncate_clean(data.descricao, 4096)

    payload = {
        "embeds": [
            {
                "title": data.titulo[:256],
                "url": job.link,
                "description": descricao,
                "color": color,
                "fields": fields,
                "footer": {"text": f"Job ID: {job.job_id} | Catho Job Monitor"},
            }
        ],
    }

    try:
        response = httpx.post(
            settings.DISCORD_WEBHOOK_URL,
            json=payload,
            timeout=10,
        )
        response.raise_for_status()
        logger.info("Alerta Discord enviado para vaga %d", job.job_id)
    except Exception:
        logger.error("Erro ao enviar alerta Discord para vaga %d", job.job_id, exc_info=True)


def send_cycle_summary(
    total_found: int,
    analyzed: int,
    notified: int,
    filtered_title: int = 0,
    filtered_schedule: int = 0,
    filtered_temp: int = 0,
    filtered_distance: int = 0,
) -> None:
    """Send a cycle summary message to Discord."""
    if not settings.DISCORD_WEBHOOK_URL:
        return

    lines = [
        f"**Vagas encontradas:** {total_found}",
        f"**Analisadas (novas):** {analyzed}",
        f"**Notificadas:** {notified}",
        f"**Descartadas por título (blacklist):** {filtered_title}",
        f"**Descartadas por horário/sábado:** {filtered_schedule}",
        f"**Descartadas por contrato temporário:** {filtered_temp}",
        f"**Descartadas por distância:** {filtered_distance}",
    ]

    payload = {
        "embeds": [
            {
                "title": "Resumo do Ciclo",
                "description": "\n".join(lines),
                "color": 0x95A5A6,  # gray
                "footer": {"text": "Catho Job Monitor"},
            }
        ],
    }

    try:
        response = httpx.post(
            settings.DISCORD_WEBHOOK_URL,
            json=payload,
            timeout=10,
        )
        response.raise_for_status()
        logger.info("Resumo de ciclo enviado ao Discord")
    except Exception:
        logger.error("Erro ao enviar resumo de ciclo ao Discord", exc_info=True)
