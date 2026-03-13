from __future__ import annotations

import logging

from ai.job_evaluator import evaluate_job
from config import settings
from database.models import JobAnalysis, JobEntry

logger = logging.getLogger(__name__)


def _load_job_message_template() -> str:
    return (settings.PROMPTS_DIR / "job_message_template.txt").read_text(encoding="utf-8")


def analyze_job(
    job: JobEntry,
    questions: list[dict] | None = None,
    transit_info: str | None = None,
) -> JobAnalysis:
    """Evaluate a job using the OpenAI Responses API.

    Returns the parsed JobAnalysis.
    """
    data = job.data
    template = _load_job_message_template()

    empresa = data.anunciante.nome if not data.anunciante.confidencial else "Confidencial"
    beneficios = ", ".join(data.benef) if data.benef else "Não informado"

    # Format questions
    if questions:
        lines = []
        for q in questions:
            question_text = q.get("question") or q.get("pergunta", "?")
            line = f"- {question_text}"
            if q.get("type") == "OBJECTIVE" and "options" in q:
                opts = " | ".join(opt["answer"] for opt in q["options"])
                line += f" (Opções: {opts})"
            lines.append(line)
        perguntas_text = "\n".join(lines)
    else:
        perguntas_text = "Nenhuma pergunta disponível"

    replacements = {
        "{titulo}": data.titulo,
        "{empresa}": empresa,
        "{descricao}": data.descricao,
        "{cidade}": data.vagas[0].cidade if data.vagas else "Não informado",
        "{uf}": data.vagas[0].uf if data.vagas else "",
        "{regime_contrato}": data.regime_contrato,
        "{salario_info}": data.faixa_salarial if not data.salario_a_combinar else "A Combinar",
        "{horario}": data.horario or "Não informado",
        "{beneficios}": beneficios,
        "{score_match}": "Sim" if data.score_match else "Não",
        "{transit_info}": transit_info or "Não calculado",
        "{perguntas}": perguntas_text,
    }

    job_message = template
    for key, value in replacements.items():
        job_message = job_message.replace(key, value)

    logger.info("Analisando vaga %d: %s", job.job_id, data.titulo)

    result = evaluate_job(job_message)

    analysis = JobAnalysis.model_validate(result)
    logger.info("Vaga %d avaliada: score=%d, boa=%s", job.job_id, analysis.score, analysis.boa_vaga)
    return analysis
