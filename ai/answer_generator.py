from __future__ import annotations

import json
import logging

from openai import OpenAI

from config import settings
from database.models import AnswerResponse, strict_json_schema

logger = logging.getLogger(__name__)


def _load_prompt() -> str:
    return (settings.PROMPTS_DIR / "question_answer_prompt.txt").read_text(encoding="utf-8")


def _load_candidate_profile() -> dict:
    return json.loads(settings.CANDIDATE_PROFILE_PATH.read_text(encoding="utf-8"))


def _load_curriculo() -> str:
    return settings.CURRICULO_PATH.read_text(encoding="utf-8")


def generate_answers(questions: list[dict]) -> dict:
    """Generate answers for job application questions using OpenAI."""
    if not questions:
        return {}

    profile = _load_candidate_profile()
    curriculo = _load_curriculo()
    prompt_template = _load_prompt()

    # Format questions with type info and options
    lines = []
    for i, q in enumerate(questions):
        question_text = q.get("question", q.get("pergunta", str(q)))
        q_type = q.get("type", "DISCURSIVE")
        line = f"{i + 1}. [{q_type}] {question_text}"
        if q_type == "OBJECTIVE" and "options" in q:
            for opt in q["options"]:
                line += f"\n   - option_id={opt['option_id']}: {opt['answer']}"
        lines.append(line)
    perguntas_text = "\n".join(lines)

    prompt = (
        prompt_template.replace(
            "{candidate_profile}", json.dumps(profile, ensure_ascii=False, indent=2)
        )
        .replace("{curriculo}", curriculo)
        .replace("{perguntas}", perguntas_text)
    )

    logger.info("Gerando respostas para %d perguntas...", len(questions))

    client = OpenAI(api_key=settings.OPENAI_API_KEY)
    response = client.responses.create(
        model="gpt-4.1",
        instructions="Você é uma candidata respondendo perguntas de candidatura.",
        input=[{"role": "user", "content": prompt}],
        temperature=0.4,
        text={
            "format": {
                "type": "json_schema",
                "name": "answer_response",
                "strict": True,
                "schema": strict_json_schema(AnswerResponse),
            }
        },
        store=False,
    )

    raw = response.output_text or "{}"
    result = json.loads(raw)
    logger.info("Respostas geradas com sucesso")
    return result
