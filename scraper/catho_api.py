from __future__ import annotations

import logging
import re
from datetime import datetime, timezone

import httpx

from auth.catho_auth import CathoAuth
from config import settings
from database.models import JobEntry, JobSearchResponse

logger = logging.getLogger(__name__)


class CathoAPI:
    def __init__(self, auth: CathoAuth) -> None:
        self._auth = auth
        self._build_id: str | None = None
        self._client = httpx.Client(timeout=30)

    def _get_build_id(self) -> str:
        """Extract Next.js buildId from the Catho jobs page."""
        if self._build_id:
            return self._build_id

        logger.info("Extraindo buildId do Catho...")
        response = self._client.get(
            f"{settings.CATHO_BASE_URL}/vagas/{settings.CATHO_SEARCH_SLUGS[0]}/",
            headers={"User-Agent": settings.USER_AGENT},
            follow_redirects=True,
        )
        response.raise_for_status()

        # Extract from __NEXT_DATA__ script tag
        match = re.search(r'"buildId"\s*:\s*"([^"]+)"', response.text)
        if not match:
            raise RuntimeError("Não foi possível extrair o buildId do Catho")

        self._build_id = match.group(1)
        logger.info("buildId extraído: %s", self._build_id)
        return self._build_id

    def invalidate_build_id(self) -> None:
        """Force re-extraction of buildId on next request."""
        self._build_id = None

    def search_jobs(
        self,
        slug: str | None = None,
        distance: int | None = None,
        last_days: int | None = None,
        page: int = 1,
    ) -> list[JobEntry]:
        slug = slug or settings.CATHO_SEARCH_SLUGS[0]
        distance = distance if distance is not None else settings.CATHO_SEARCH_DISTANCE
        last_days = last_days if last_days is not None else settings.CATHO_SEARCH_LAST_DAYS

        build_id = self._get_build_id()
        url = f"{settings.CATHO_SEARCH_BASE}/{build_id}/{slug}.json"

        params = {
            "distance": str(distance),
            "lastDays": str(last_days),
            "slug": slug,
        }
        if page > 1:
            params["page"] = str(page)

        logger.info(
            "Buscando vagas: slug=%s, distance=%d, lastDays=%d, page=%d",
            slug,
            distance,
            last_days,
            page,
        )

        try:
            response = self._client.get(
                url,
                params=params,
                headers={
                    "User-Agent": settings.USER_AGENT,
                    "x-nextjs-data": "1",
                    "Accept": "*/*",
                    "Referer": f"{settings.CATHO_BASE_URL}/vagas/{slug}/",
                },
                cookies=self._auth.get_auth_cookies(),
            )
            response.raise_for_status()
        except httpx.HTTPStatusError as e:
            if e.response.status_code == 404:
                logger.warning("buildId expirado, tentando novamente...")
                self.invalidate_build_id()
                build_id = self._get_build_id()
                url = f"{settings.CATHO_SEARCH_BASE}/{build_id}/{slug}.json"
                response = self._client.get(
                    url,
                    params=params,
                    headers={
                        "User-Agent": settings.USER_AGENT,
                        "x-nextjs-data": "1",
                        "Accept": "*/*",
                        "Referer": f"{settings.CATHO_BASE_URL}/vagas/{slug}/",
                    },
                    cookies=self._auth.get_auth_cookies(),
                )
                response.raise_for_status()
            else:
                raise

        search_response = JobSearchResponse.model_validate(response.json())
        jobs = search_response.get_jobs()
        logger.info("Encontradas %d vagas na página %d", len(jobs), page)
        return jobs

    def search_all_pages(
        self,
        slug: str | None = None,
        distance: int | None = None,
        last_days: int | None = None,
    ) -> list[JobEntry]:
        """Search all pages for a given slug until exhausted."""
        all_jobs: list[JobEntry] = []
        page = 1
        while True:
            jobs = self.search_jobs(slug=slug, distance=distance, last_days=last_days, page=page)
            if not jobs:
                break
            all_jobs.extend(jobs)
            if len(jobs) < 15:  # less than a full page means last page
                break
            page += 1
        logger.info(
            "Total após todas as páginas para '%s': %d",
            slug or settings.CATHO_SEARCH_SLUGS[0],
            len(all_jobs),
        )
        return all_jobs

    def get_job_questions(self, job_id: int) -> list[dict]:
        """Fetch application questions for a specific job."""
        user_id = self._auth.user_id
        logger.info("Buscando perguntas da vaga %d...", job_id)

        response = self._client.get(
            settings.CATHO_QUESTIONS_URL,
            params={"jobId": str(job_id), "userId": user_id},
            headers={
                **self._auth.get_auth_headers(),
                "Accept": "*/*",
                "Referer": f"{settings.CATHO_BASE_URL}/vagas/",
                "is-mobile": "false",
            },
            cookies=self._auth.get_auth_cookies(),
        )
        response.raise_for_status()
        raw = response.json()

        # API returns {"data": [{"questions": [...]}]} or variations
        if isinstance(raw, dict) and "data" in raw:
            data_list = raw["data"]
            if isinstance(data_list, list) and data_list:
                return data_list[0].get("questions", [])
        if isinstance(raw, dict) and "questions" in raw:
            return raw["questions"]
        if isinstance(raw, list):
            return raw
        return []

    def is_job_reported(self, job_id: int) -> bool:
        """Check if a job has been reported/flagged."""
        try:
            response = self._client.get(
                settings.CATHO_VERIFY_REPORTED_URL,
                params={"jobId": str(job_id)},
                headers=self._auth.get_auth_headers(),
                cookies=self._auth.get_auth_cookies(),
            )
            response.raise_for_status()
            data = response.json()
            return bool(data.get("reported", False))
        except Exception:
            logger.warning("Erro ao verificar se vaga %d foi reportada", job_id, exc_info=True)
            return False

    def close(self) -> None:
        self._client.close()


def filter_applicable_jobs(jobs: list[JobEntry]) -> list[JobEntry]:
    """Filter jobs where canApplyStatus != 0 (not already applied)."""
    return [j for j in jobs if j.can_apply_status != 0]


_SABADO_RE = re.compile(
    r"6\s*x\s*1"  # escala 6x1
    r"|sábados?(?!\s*(?:alternado|2|dois))"  # sábado sem "alternado", "2" ou "dois" perto
    r"|sab(?:\.|\s)(?!\s*(?:alternado|2|dois))",  # abreviação "sab." ou "sab "
    re.IGNORECASE,
)


def filter_bad_schedule(jobs: list[JobEntry]) -> list[JobEntry]:
    """Pre-filter jobs with incompatible schedules (6x1, every Saturday)."""
    result = []
    for job in jobs:
        text = f"{job.data.descricao} {job.data.horario or ''}"
        if _SABADO_RE.search(text):
            logger.info(
                "Vaga %d descartada por pré-filtro de horário: %s", job.job_id, job.data.titulo
            )
        else:
            result.append(job)
    return result


def filter_temporary_contracts(jobs: list[JobEntry]) -> list[JobEntry]:
    """Filter out temporary contract jobs."""
    result = []
    for job in jobs:
        regime = (job.data.regime_contrato or "").lower()
        if "temporário" in regime or "temporario" in regime:
            logger.info(
                "Vaga %d descartada por contrato temporário: %s", job.job_id, job.data.titulo
            )
        else:
            result.append(job)
    return result
