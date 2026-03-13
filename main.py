import logging
import sys
import time

import schedule

from auth.catho_auth import CathoAuth
from config import settings
from database.db import init_db
from scraper.catho_api import CathoAPI
from services.job_pipeline import run_pipeline

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
    handlers=[
        logging.StreamHandler(sys.stdout),
        logging.FileHandler("catho_monitor.log", encoding="utf-8"),
    ],
)
logger = logging.getLogger(__name__)


def main() -> None:
    logger.info("Catho Job Monitor iniciando...")

    # Validate required config
    if not settings.CATHO_EMAIL or not settings.CATHO_PASSWORD:
        logger.error("CATHO_EMAIL e CATHO_PASSWORD são obrigatórios no .env")
        sys.exit(1)
    if not settings.OPENAI_API_KEY:
        logger.error("OPENAI_API_KEY é obrigatório no .env")
        sys.exit(1)

    # Initialize
    init_db()
    auth = CathoAuth()
    api = CathoAPI(auth)

    def job():
        try:
            run_pipeline(auth, api)
        except Exception:
            logger.error("Erro no pipeline", exc_info=True)

    # Run immediately
    job()

    # Schedule recurring runs
    interval = settings.SCRAPER_INTERVAL_MINUTES
    schedule.every(interval).minutes.do(job)
    logger.info("Agendado para rodar a cada %d minutos", interval)

    try:
        while True:
            schedule.run_pending()
            time.sleep(1)
    except KeyboardInterrupt:
        logger.info("Monitor encerrado pelo usuário")
    finally:
        api.close()


if __name__ == "__main__":
    main()
