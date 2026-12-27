import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.update(DATA_DIR=tempfile.mkdtemp(), ALLOW_LOCAL_URLS="true", EVAL_HOOK_ENABLED="true", SEED_DEMO="false",
                  LLM_API_KEY="", LLM_BASE_URL="", CORE_URL="http://core.test/core")
