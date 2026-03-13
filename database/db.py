from __future__ import annotations

import json
import logging
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from typing import Generator

from config import settings
from database.models import JobEntry

logger = logging.getLogger(__name__)

SCHEMA = """
CREATE TABLE IF NOT EXISTS vagas (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    job_id INTEGER UNIQUE,
    titulo TEXT,
    empresa TEXT,
    link TEXT,
    data_publicacao TEXT,
    descricao TEXT,
    cidade TEXT,
    uf TEXT,
    regime_contrato TEXT,
    salario_info TEXT,
    possui_quest INTEGER DEFAULT 0,
    perguntas TEXT,
    respostas TEXT,
    score_ia INTEGER,
    avaliacao_ia TEXT,
    boa_vaga INTEGER,
    can_apply_status INTEGER,
    analisada INTEGER DEFAULT 0,
    transit_minutes INTEGER,
    motivo_filtro TEXT,
    criada_em TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);
"""

DISTANCE_CACHE_SCHEMA = """
CREATE TABLE IF NOT EXISTS distance_cache (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    origin TEXT NOT NULL,
    destination TEXT NOT NULL,
    duration_seconds INTEGER NOT NULL,
    duration_text TEXT NOT NULL,
    cached_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(origin, destination)
);
"""

FEEDBACK_SCHEMA = """
CREATE TABLE IF NOT EXISTS evaluation_feedback (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    job_id INTEGER UNIQUE NOT NULL,
    correct INTEGER NOT NULL,
    comment TEXT,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (job_id) REFERENCES vagas(job_id)
);
"""

# Columns that may not exist in older databases
_MIGRATION_COLUMNS = [
    ("transit_minutes", "INTEGER"),
    ("motivo_filtro", "TEXT"),
]


@contextmanager
def get_connection() -> Generator[sqlite3.Connection, None, None]:
    conn = sqlite3.connect(str(settings.DB_PATH))
    conn.row_factory = sqlite3.Row
    try:
        yield conn
    finally:
        conn.close()


def init_db() -> None:
    logger.info("Inicializando banco de dados em %s", settings.DB_PATH)
    with get_connection() as conn:
        conn.execute(SCHEMA)
        conn.execute(DISTANCE_CACHE_SCHEMA)
        conn.execute(FEEDBACK_SCHEMA)
        conn.commit()

        # Migrate existing databases: add new columns if missing
        for col_name, col_type in _MIGRATION_COLUMNS:
            try:
                conn.execute(f"ALTER TABLE vagas ADD COLUMN {col_name} {col_type}")
                conn.commit()
                logger.info("Coluna '%s' adicionada à tabela vagas", col_name)
            except sqlite3.OperationalError:
                pass  # column already exists


def job_exists(job_id: int) -> bool:
    with get_connection() as conn:
        row = conn.execute("SELECT 1 FROM vagas WHERE job_id = ?", (job_id,)).fetchone()
        return row is not None


def job_exists_analyzed(job_id: int) -> bool:
    """Check if a job exists and has already been analyzed."""
    with get_connection() as conn:
        row = conn.execute(
            "SELECT 1 FROM vagas WHERE job_id = ? AND analisada = 1", (job_id,)
        ).fetchone()
        return row is not None


def save_job(job: JobEntry, motivo_filtro: str | None = None) -> None:
    data = job.data
    empresa = data.anunciante.nome if not data.anunciante.confidencial else "Confidencial"
    cidade = data.vagas[0].cidade if data.vagas else ""
    uf = data.vagas[0].uf if data.vagas else ""
    salario_info = data.faixa_salarial if not data.salario_a_combinar else "A Combinar"

    with get_connection() as conn:
        conn.execute(
            """
            INSERT OR IGNORE INTO vagas
            (job_id, titulo, empresa, link, data_publicacao, descricao,
             cidade, uf, regime_contrato, salario_info, possui_quest,
             can_apply_status, motivo_filtro)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                job.job_id,
                data.titulo,
                empresa,
                job.link,
                data.data,
                data.descricao,
                cidade,
                uf,
                data.regime_contrato,
                salario_info,
                1 if data.possui_quest else 0,
                job.can_apply_status,
                motivo_filtro,
            ),
        )
        conn.commit()
    logger.info(
        "Vaga salva: [%d] %s - %s (filtro=%s)", job.job_id, data.titulo, empresa, motivo_filtro
    )


def update_analysis(
    job_id: int,
    score: int,
    avaliacao: str,
    boa_vaga: bool,
    perguntas: list[dict] | None = None,
    respostas: dict | None = None,
    transit_minutes: int | None = None,
) -> None:
    with get_connection() as conn:
        conn.execute(
            """
            UPDATE vagas
            SET score_ia = ?, avaliacao_ia = ?, boa_vaga = ?,
                perguntas = ?, respostas = ?, analisada = 1,
                transit_minutes = ?
            WHERE job_id = ?
            """,
            (
                score,
                avaliacao,
                1 if boa_vaga else 0,
                json.dumps(perguntas, ensure_ascii=False) if perguntas else None,
                json.dumps(respostas, ensure_ascii=False) if respostas else None,
                transit_minutes,
                job_id,
            ),
        )
        conn.commit()
    logger.info("Análise atualizada para vaga %d (score=%d, boa=%s)", job_id, score, boa_vaga)


def get_unanalyzed_jobs() -> list[sqlite3.Row]:
    with get_connection() as conn:
        return conn.execute(
            "SELECT * FROM vagas WHERE analisada = 0 AND motivo_filtro IS NULL"
        ).fetchall()


def get_job(job_id: int) -> sqlite3.Row | None:
    with get_connection() as conn:
        return conn.execute("SELECT * FROM vagas WHERE job_id = ?", (job_id,)).fetchone()


def update_can_apply_status(job_id: int, status: int) -> None:
    with get_connection() as conn:
        conn.execute(
            "UPDATE vagas SET can_apply_status = ? WHERE job_id = ?",
            (status, job_id),
        )
        conn.commit()


def get_all_jobs() -> list[sqlite3.Row]:
    with get_connection() as conn:
        return conn.execute("SELECT * FROM vagas ORDER BY criada_em DESC").fetchall()


# ---------------------------------------------------------------------------
# Distance cache
# ---------------------------------------------------------------------------


def get_cached_distance(
    origin: str, destination: str, ttl_days: int = 30
) -> tuple[int, str] | None:
    """Return (duration_seconds, duration_text) from cache, or None if miss/expired."""
    origin_n = origin.strip().lower()
    destination_n = destination.strip().lower()
    cutoff = (datetime.now(timezone.utc) - timedelta(days=ttl_days)).isoformat()

    with get_connection() as conn:
        row = conn.execute(
            """
            SELECT duration_seconds, duration_text FROM distance_cache
            WHERE origin = ? AND destination = ? AND cached_at >= ?
            """,
            (origin_n, destination_n, cutoff),
        ).fetchone()

    if row:
        return (row["duration_seconds"], row["duration_text"])
    return None


def save_distance_cache(
    origin: str, destination: str, duration_seconds: int, duration_text: str
) -> None:
    origin_n = origin.strip().lower()
    destination_n = destination.strip().lower()

    with get_connection() as conn:
        conn.execute(
            """
            INSERT OR REPLACE INTO distance_cache
            (origin, destination, duration_seconds, duration_text, cached_at)
            VALUES (?, ?, ?, ?, CURRENT_TIMESTAMP)
            """,
            (origin_n, destination_n, duration_seconds, duration_text),
        )
        conn.commit()


def update_transit_minutes(job_id: int, minutes: int) -> None:
    with get_connection() as conn:
        conn.execute(
            "UPDATE vagas SET transit_minutes = ? WHERE job_id = ?",
            (minutes, job_id),
        )
        conn.commit()


# ---------------------------------------------------------------------------
# Evaluation feedback
# ---------------------------------------------------------------------------


def save_feedback(job_id: int, correct: bool, comment: str | None = None) -> None:
    with get_connection() as conn:
        conn.execute(
            """
            INSERT OR REPLACE INTO evaluation_feedback (job_id, correct, comment, created_at)
            VALUES (?, ?, ?, CURRENT_TIMESTAMP)
            """,
            (job_id, 1 if correct else 0, comment),
        )
        conn.commit()
    logger.info("Feedback salvo para vaga %d: correct=%s", job_id, correct)


def get_feedback(job_id: int) -> dict | None:
    with get_connection() as conn:
        row = conn.execute(
            "SELECT * FROM evaluation_feedback WHERE job_id = ?", (job_id,)
        ).fetchone()
    if row:
        return dict(row)
    return None


def get_all_feedback() -> list[dict]:
    with get_connection() as conn:
        rows = conn.execute("SELECT * FROM evaluation_feedback ORDER BY created_at DESC").fetchall()
    return [dict(r) for r in rows]


def get_feedback_stats() -> dict:
    with get_connection() as conn:
        row = conn.execute("""
            SELECT
                COUNT(*) as total,
                SUM(CASE WHEN correct = 1 THEN 1 ELSE 0 END) as corretas,
                SUM(CASE WHEN correct = 0 THEN 1 ELSE 0 END) as incorretas
            FROM evaluation_feedback
            """).fetchone()
    return {
        "total": row["total"] or 0,
        "corretas": row["corretas"] or 0,
        "incorretas": row["incorretas"] or 0,
    }


def get_negative_feedback_with_jobs(limit: int = 20) -> list[dict]:
    """Get recent negative feedback with job details for few-shot injection."""
    with get_connection() as conn:
        rows = conn.execute(
            """
            SELECT ef.job_id, ef.comment, v.titulo, v.descricao, v.score_ia, v.avaliacao_ia
            FROM evaluation_feedback ef
            JOIN vagas v ON ef.job_id = v.job_id
            WHERE ef.correct = 0
            ORDER BY ef.created_at DESC
            LIMIT ?
            """,
            (limit,),
        ).fetchall()
    return [dict(r) for r in rows]


def get_previous_can_apply_status(job_id: int) -> int | None:
    """Get the current can_apply_status before updating."""
    with get_connection() as conn:
        row = conn.execute(
            "SELECT can_apply_status FROM vagas WHERE job_id = ?", (job_id,)
        ).fetchone()
    if row:
        return row["can_apply_status"]
    return None


def is_boa_vaga(job_id: int) -> bool:
    with get_connection() as conn:
        row = conn.execute("SELECT boa_vaga FROM vagas WHERE job_id = ?", (job_id,)).fetchone()
    return bool(row and row["boa_vaga"])
