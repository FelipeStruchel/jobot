"""Distance calculation service using Google Maps Directions API.

Strategy for extracting job location:
1. Regex first (free): look for known SP neighborhoods in the description
2. AI fallback (cheap): ask o4-mini to extract the most specific location
3. Structured fallback: use cidade/uf from the API
"""

from __future__ import annotations

import json
import logging
import re

import httpx
from openai import OpenAI

from config import settings
from database import db
from database.models import BairroExtraction, JobEntry, strict_json_schema

logger = logging.getLogger(__name__)

# Major São Paulo neighborhoods/regions for regex extraction
_SP_BAIRROS = [
    "Lapa",
    "Pinheiros",
    "Vila Mariana",
    "Moema",
    "Itaim Bibi",
    "Brooklin",
    "Santo Amaro",
    "Jabaquara",
    "Ipiranga",
    "Mooca",
    "Tatuapé",
    "Penha",
    "Vila Prudente",
    "São Mateus",
    "Itaquera",
    "Guaianases",
    "São Miguel",
    "Ermelino Matarazzo",
    "Vila Mara",
    "Aricanduva",
    "Carrão",
    "Vila Formosa",
    "Belém",
    "Brás",
    "Bom Retiro",
    "Santa Cecília",
    "Consolação",
    "Liberdade",
    "Sé",
    "República",
    "Bela Vista",
    "Cambuci",
    "Aclimação",
    "Paraíso",
    "Vila Clementino",
    "Saúde",
    "Cursino",
    "Vila das Mercês",
    "Santana",
    "Tucuruvi",
    "Tremembé",
    "Jaçanã",
    "Vila Guilherme",
    "Vila Maria",
    "Casa Verde",
    "Limão",
    "Freguesia do Ó",
    "Pirituba",
    "Lapa",
    "Perdizes",
    "Vila Leopoldina",
    "Jaguaré",
    "Butantã",
    "Morumbi",
    "Vila Sônia",
    "Raposo Tavares",
    "Rio Pequeno",
    "Campo Limpo",
    "Capão Redondo",
    "Jardim São Luís",
    "Jardim Ângela",
    "Socorro",
    "Cidade Dutra",
    "Grajaú",
    "Parelheiros",
    "Marsilac",
    "Vila Andrade",
    "Campo Belo",
    "Jardim Paulista",
    "Cerqueira César",
    "Higienópolis",
    "Pacaembu",
    "Sumaré",
    "Vila Madalena",
    "Água Rasa",
    "Vila Matilde",
    "Cidade Líder",
    "José Bonifácio",
    "Itaim Paulista",
    "Jardim Helena",
    "Vila Curuçá",
    "Lajeado",
    "Cidade Tiradentes",
    "Sapopemba",
    "São Lucas",
    "Interlagos",
    "Pedreira",
    "Jardim Marajoara",
    "Alphaville",
    "Barueri",
    "Osasco",
    "Guarulhos",
    "Taboão da Serra",
    "São Bernardo",
    "Santo André",
    "São Caetano",
    "Diadema",
    "Mauá",
    "Cotia",
    "Embu",
    "Carapicuíba",
    "Itapevi",
    "Berrini",
    "Faria Lima",
    "Paulista",
    "Vila Olímpia",
    "Chácara Santo Antônio",
    "Barra Funda",
    "Água Branca",
    "Pompeia",
    "Sumarezinho",
    "Centro",
    "Luz",
    "Campos Elíseos",
    "Anhangabaú",
]

# Build regex pattern (case insensitive, word boundaries)
_BAIRROS_PATTERN = re.compile(
    r"\b(" + "|".join(re.escape(b) for b in sorted(_SP_BAIRROS, key=len, reverse=True)) + r")\b",
    re.IGNORECASE,
)

# Patterns that often precede location info in job descriptions
_LOCATION_CONTEXT_RE = re.compile(
    r"(?:local(?:\s+de\s+trabalho)?|modalidade|presencial|endere[cç]o|regi[aã]o|bairro|unidade)"
    r"\s*[:|\-]?\s*(.{5,60})",
    re.IGNORECASE,
)


def extract_destination(job: JobEntry) -> str:
    """Extract the most specific location from job data.

    Priority: regex neighborhood > AI extraction > structured cidade/uf.
    """
    descricao = job.data.descricao or ""
    horario = job.data.horario or ""
    text = f"{descricao} {horario}"

    # 1. Try regex: find known neighborhoods
    bairro = _extract_bairro_regex(text)
    if bairro:
        logger.info("Vaga %d: bairro extraído via regex: %s", job.job_id, bairro)
        return f"{bairro}, São Paulo, SP, Brasil"

    # 2. Try AI fallback for location extraction
    bairro_ai = _extract_bairro_ai(text, job.job_id)
    if bairro_ai:
        logger.info("Vaga %d: bairro extraído via IA: %s", job.job_id, bairro_ai)
        return f"{bairro_ai}, São Paulo, SP, Brasil"

    # 3. Fallback to structured data
    cidade = job.data.vagas[0].cidade if job.data.vagas else "São Paulo"
    uf = job.data.vagas[0].uf if job.data.vagas else "SP"
    logger.info("Vaga %d: usando localização estruturada: %s/%s", job.job_id, cidade, uf)
    return f"{cidade}, {uf}, Brasil"


def _extract_bairro_regex(text: str) -> str | None:
    """Try to extract a neighborhood from text using regex."""
    # First try context-aware patterns (e.g., "Local de trabalho: Lapa")
    for match in _LOCATION_CONTEXT_RE.finditer(text):
        context = match.group(1)
        bairro_match = _BAIRROS_PATTERN.search(context)
        if bairro_match:
            return bairro_match.group(1)

    # Then try standalone neighborhood mentions
    match = _BAIRROS_PATTERN.search(text)
    if match:
        return match.group(1)

    return None


def _extract_bairro_ai(text: str, job_id: int) -> str | None:
    """Use AI to extract the most specific location from job description."""
    if not settings.OPENAI_API_KEY:
        return None

    # Truncate description to save tokens
    text_truncated = text[:1500]

    try:
        client = OpenAI(api_key=settings.OPENAI_API_KEY)
        response = client.responses.create(
            model="o4-mini",
            instructions=(
                "Extraia o bairro ou região mais específica do local de trabalho "
                "desta vaga em São Paulo. Se não encontrar, retorne bairro como null."
            ),
            input=f"Descrição: {text_truncated}",
            text={
                "format": {
                    "type": "json_schema",
                    "name": "bairro_extraction",
                    "strict": True,
                    "schema": strict_json_schema(BairroExtraction),
                }
            },
            store=False,
        )
        parsed = json.loads(response.output_text or "{}")
        result = (parsed.get("bairro") or "").strip()
        if result and len(result) < 60:
            return result
    except Exception:
        logger.warning("Erro ao extrair bairro via IA para vaga %d", job_id, exc_info=True)

    return None


def get_transit_duration(destination: str) -> tuple[int | None, str | None]:
    """Get transit duration from candidate origin to destination via Google Maps.

    Returns (duration_seconds, duration_text) or (None, None) if unavailable.
    """
    if not settings.GOOGLE_MAPS_API_KEY:
        logger.warning("GOOGLE_MAPS_API_KEY não configurada")
        return None, None

    origin = settings.CANDIDATE_ORIGIN

    # Check cache first
    cached = db.get_cached_distance(origin, destination)
    if cached:
        logger.info("Cache hit: %s → %s = %s", origin, destination, cached[1])
        return cached

    # Call Google Maps Directions API
    try:
        response = httpx.get(
            "https://maps.googleapis.com/maps/api/directions/json",
            params={
                "origin": origin,
                "destination": destination,
                "mode": "transit",
                "language": "pt-BR",
                "key": settings.GOOGLE_MAPS_API_KEY,
            },
            timeout=15,
        )
        response.raise_for_status()
        data = response.json()

        if data.get("status") != "OK" or not data.get("routes"):
            logger.warning(
                "Google Maps sem rota: %s → %s (status=%s)",
                origin,
                destination,
                data.get("status"),
            )
            return None, None

        leg = data["routes"][0]["legs"][0]
        duration_seconds = leg["duration"]["value"]
        duration_text = leg["duration"]["text"]

        # Save to cache
        db.save_distance_cache(origin, destination, duration_seconds, duration_text)
        logger.info(
            "Google Maps: %s → %s = %s (%d seg)",
            origin,
            destination,
            duration_text,
            duration_seconds,
        )
        return duration_seconds, duration_text

    except Exception:
        logger.error("Erro ao consultar Google Maps: %s → %s", origin, destination, exc_info=True)
        return None, None


def get_transit_info_for_job(job: JobEntry) -> tuple[int | None, str | None, str | None]:
    """Full pipeline: extract destination + get transit duration.

    Returns (duration_seconds, duration_text, destination_used).
    """
    destination = extract_destination(job)
    duration_seconds, duration_text = get_transit_duration(destination)
    return duration_seconds, duration_text, destination
