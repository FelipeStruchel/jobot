import os
from pathlib import Path
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")

# Catho
CATHO_EMAIL = os.getenv("CATHO_EMAIL", "")
CATHO_PASSWORD = os.getenv("CATHO_PASSWORD", "")
CATHO_TOKEN = os.getenv("CATHO_TOKEN", "")  # JWT from cactk cookie (~120 days)
CATHO_USER_ID = os.getenv("CATHO_USER_ID", "")  # from ckid cookie
CATHO_SEARCH_SLUGS = [
    s.strip() for s in os.getenv("CATHO_SEARCH_SLUGS", "recepcionista").split(",") if s.strip()
]
CATHO_SEARCH_DISTANCE = int(os.getenv("CATHO_SEARCH_DISTANCE", "50"))
CATHO_SEARCH_LAST_DAYS = int(os.getenv("CATHO_SEARCH_LAST_DAYS", "0"))

# OpenAI
OPENAI_API_KEY = os.getenv("OPENAI_API_KEY", "")

# Discord
DISCORD_WEBHOOK_URL = os.getenv("DISCORD_WEBHOOK_URL", "")

# Scheduler
SCRAPER_INTERVAL_MINUTES = int(os.getenv("SCRAPER_INTERVAL_MINUTES", "10"))

# Catho API constants
CATHO_LOGIN_URL = "https://seguro.catho.com.br/signin/signin"
CATHO_BASE_URL = "https://www.catho.com.br"
CATHO_SEARCH_BASE = f"{CATHO_BASE_URL}/vagas/_next/data"
CATHO_QUESTIONS_URL = f"{CATHO_BASE_URL}/vagas/api/job-questions/"
CATHO_VERIFY_REPORTED_URL = f"{CATHO_BASE_URL}/vagas/api/verify-reported-job/"

CATHO_BYPASS_TOKEN = "656ef38d9cf921a867cbb60daacd7b63841096eaba43bebbd6d2a15f6b3a82b82cdd196c81ed4b2f398cfe22bdaf0a6c50ce7be4e38b2a952e6f56826c56d085"
CATHO_SECURITY_TOKEN = "9c349d9d8027f6d0cac88cfd4953f6171fbff35cab58b3a2e013bd185bf7edd86cc9535940cadbb0eb63f93b10d35f0194bdbcf07ef5244e3a880862457afb4c"

USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/143.0.0.0 Safari/537.36 OPR/127.0.0.0"

# Google Maps
GOOGLE_MAPS_API_KEY = os.getenv("GOOGLE_MAPS_API_KEY", "")
CANDIDATE_ORIGIN = os.getenv("CANDIDATE_ORIGIN", "Vila Mara, São Paulo, SP, Brasil")
MAX_TRANSIT_MINUTES = int(os.getenv("MAX_TRANSIT_MINUTES", "90"))

# Candidate profile path
CANDIDATE_PROFILE_PATH = BASE_DIR / "config" / "candidate_profile.json"
TITLE_BLACKLIST_PATH = BASE_DIR / "config" / "title_blacklist.json"
CURRICULO_PATH = BASE_DIR / "config" / "curriculo.md"

# Database
DB_PATH = BASE_DIR / "catho.db"

# Prompts
PROMPTS_DIR = BASE_DIR / "prompts"
