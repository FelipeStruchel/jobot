"""OpenAI Responses API evaluator for job postings.

Evaluates jobs against the candidate's profile using the Responses API.
Instructions are built dynamically from the candidate profile, resume,
and evaluation criteria stored in the prompts directory.
"""

from __future__ import annotations

import json
import logging

from openai import OpenAI

from config import settings
from database import db
from database.models import JobAnalysis, strict_json_schema

logger = logging.getLogger(__name__)


def _get_client() -> OpenAI:
    return OpenAI(api_key=settings.OPENAI_API_KEY)


def _build_instructions() -> str:
    """Build the full evaluation instructions with candidate context."""
    template = (settings.PROMPTS_DIR / "assistant_instructions.txt").read_text(encoding="utf-8")
    profile = json.loads(settings.CANDIDATE_PROFILE_PATH.read_text(encoding="utf-8"))
    curriculo = settings.CURRICULO_PATH.read_text(encoding="utf-8")

    instructions = template.replace(
        "{candidate_profile}", json.dumps(profile, ensure_ascii=False, indent=2)
    ).replace("{curriculo}", curriculo)

    return instructions


def evaluate_job(job_message: str) -> dict:
    """Evaluate a job posting and return the parsed JSON result."""
    client = _get_client()
    instructions = _build_instructions()

    response = client.responses.create(
        model="gpt-5-mini-2025-08-07",
        instructions=instructions,
        input=[{"role": "user", "content": job_message}],
        text={
            "format": {
                "type": "json_schema",
                "name": "job_analysis",
                "strict": True,
                "schema": strict_json_schema(JobAnalysis),
            }
        },
        store=False,
    )

    if not response.output_text:
        raise RuntimeError("API não retornou resposta")

    return json.loads(response.output_text)


def refine_prompt_with_feedback() -> None:
    """Use GPT-5.4 to rewrite the prompt based on negative feedback."""
    negative = db.get_negative_feedback_with_jobs(limit=15)
    if not negative:
        return

    client = _get_client()
    prompt_path = settings.PROMPTS_DIR / "assistant_instructions.txt"
    current_prompt = prompt_path.read_text(encoding="utf-8")

    feedback_text = "\n".join(
        f"- Vaga \"{fb['titulo']}\" (desc: {fb['descricao'][:200]}...) → "
        f"IA deu score {fb['score_ia']} (\"{fb['avaliacao_ia']}\"). "
        f"ERRADO.{' Correção: ' + fb['comment'] if fb.get('comment') else ''}"
        for fb in negative
    )

    response = client.responses.create(
        model="gpt-5.4",
        instructions=(
            "Você é um especialista em prompt engineering. Receba o prompt atual e os feedbacks "
            "de erros da IA. Reescreva o prompt COMPLETO incorporando os aprendizados dos feedbacks "
            "como regras ou ajustes nos critérios existentes. NÃO adicione seções de exemplos - "
            "incorpore o aprendizado diretamente nos critérios. Mantenha os placeholders "
            "{candidate_profile} e {curriculo}. Mantenha a estrutura geral. "
            "Retorne APENAS o prompt reescrito, sem explicações."
        ),
        input=[
            {
                "role": "user",
                "content": f"PROMPT ATUAL:\n\n{current_prompt}\n\nFEEDBACKS DE ERROS:\n\n{feedback_text}",
            }
        ],
        store=False,
    )

    if response.output_text:
        prompt_path.write_text(response.output_text, encoding="utf-8")
        logger.info("Prompt refinado com base em %d feedbacks", len(negative))

    # Also refine title blacklist based on the same feedback
    _refine_title_blacklist(client, negative)


def _refine_title_blacklist(client: OpenAI, negative_feedback: list[dict]) -> None:
    """Use AI to suggest NEW words to add to the title blacklist. Never removes existing words."""
    blacklist_path = settings.TITLE_BLACKLIST_PATH
    try:
        current = json.loads(blacklist_path.read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError):
        current = {"palavras": []}

    existing_words = set(w.lower() for w in current.get("palavras", []))

    feedback_text = "\n".join(
        f"- Título: \"{fb['titulo']}\" | Score IA: {fb['score_ia']} | "
        f"Avaliação: \"{fb['avaliacao_ia']}\""
        f"{' | Correção: ' + fb['comment'] if fb.get('comment') else ''}"
        for fb in negative_feedback
    )

    response = client.responses.create(
        model="gpt-5.4",
        instructions=(
            "Você analisa feedbacks negativos de vagas de emprego e sugere NOVAS palavras para "
            "adicionar a uma blacklist de títulos. A blacklist filtra vagas pelo título antes da "
            "análise por IA, economizando créditos.\n\n"
            "REGRAS:\n"
            "- Analise APENAS os títulos das vagas nos feedbacks negativos.\n"
            "- Sugira apenas palavras/termos que estejam claramente presentes nos TÍTULOS e que "
            "indicam vagas que NÃO interessam ao candidato.\n"
            "- NÃO sugira palavras que já existem na blacklist atual.\n"
            "- Se nenhum feedback justifica adicionar novas palavras, retorne a lista vazia.\n"
            "- Você NÃO pode remover palavras existentes. Palavras podem ter sido adicionadas "
            "em contextos anteriores que você não conhece.\n\n"
            "Retorne APENAS um JSON válido no formato:\n"
            "{\"new_blacklisted_words\": [\"palavra1\", \"palavra2\"]}"
        ),
        input=[
            {
                "role": "user",
                "content": (
                    f"BLACKLIST ATUAL (apenas para contexto, NÃO modifique):\n"
                    f"{json.dumps(list(existing_words), ensure_ascii=False)}\n\n"
                    f"FEEDBACKS NEGATIVOS (vagas que a IA avaliou errado):\n{feedback_text}"
                ),
            }
        ],
        store=False,
    )

    if response.output_text:
        try:
            result = json.loads(response.output_text)
            new_words = result.get("new_blacklisted_words", [])
            if not isinstance(new_words, list) or not new_words:
                return

            # Merge: add only truly new words
            added = [w for w in new_words if w.lower() not in existing_words]
            if not added:
                return

            current_list = current.get("palavras", [])
            current_list.extend(added)
            blacklist_path.write_text(
                json.dumps({"palavras": current_list}, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
            logger.info("Blacklist de títulos: %d palavras adicionadas: %s", len(added), added)
        except json.JSONDecodeError:
            logger.warning("IA retornou JSON inválido para blacklist de títulos")
