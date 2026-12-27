"""All settings come from environment variables. No secrets in the code."""
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def flag(name: str, default: str = "false") -> bool:
    return os.getenv(name, default).lower() in ("1", "true", "yes")


DATA_DIR = Path(os.getenv("DATA_DIR", ROOT / "data"))
EVAL_HOOK_ENABLED = flag("EVAL_HOOK_ENABLED")
SEED_DEMO = flag("SEED_DEMO")
PACK_ZIP = Path(os.getenv("PACK_ZIP", ROOT / "1797832538736-starr_claims_v1.zip"))
SEED_FILE = ROOT / "backend" / "seed" / "demo.json.gz"
FRONTEND = ROOT / "frontend" / "dist"

PUBLIC_URL = os.getenv("PUBLIC_URL", "").rstrip("/")
PAGE_WORKERS = int(os.getenv("PAGE_WORKERS", str(min(os.cpu_count() or 1, 4))))
MAX_ATTEMPTS = 3
MAX_FILE_MB = 25
MAX_FILES = 40
ALLOW_LOCAL_URLS = flag("ALLOW_LOCAL_URLS")   # only for tests on your own machine

CORE_URL = os.getenv("CORE_URL", "https://d1zpa9eaxy19y4.cloudfront.net/core")
CORE_USERNAME = os.getenv("CORE_USERNAME", "sandbox")
CORE_PASSWORD = os.getenv("CORE_PASSWORD", "starr-sandbox")  # public sandbox value from the brief

# Any service with an OpenAI-style chat API. Leave the key empty to run without AI.
LLM_BASE_URL = os.getenv("LLM_BASE_URL", "").rstrip("/")
LLM_API_KEY = os.getenv("LLM_API_KEY", "")
LLM_MODEL = os.getenv("LLM_MODEL", "")
LLM_STRUCTURE = flag("LLM_STRUCTURE", "true")  # may the text of an unclear page be sent to the AI model?
LLM_VISION = flag("LLM_VISION")               # may page images be sent to the AI model?
LLM_RUPEES_PER_1K_TOKENS = float(os.getenv("LLM_RUPEES_PER_1K_TOKENS", "0"))
