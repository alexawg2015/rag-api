# app/config.py
import os
import re
from pathlib import Path
from dotenv import load_dotenv


load_dotenv()

OPENROUTER_API_KEY = os.getenv("OPENROUTER_API_KEY", "")
OPENROUTER_BASE_URL = "https://openrouter.ai/api/v1"

API_KEYS = {
    "demo-free": {
        "tier": "free",
        "tokens_per_minute": 5_000,
        "models": [
            "google/gemma-4-31b-it:free",
            "nvidia/nemotron-3-super-120b-a12b:free",
            "deepseek/deepseek-v4-flash:free",
        ],
    },
    "demo-pro": {
        "tier": "pro",
        "tokens_per_minute": 20_000,
        "models": [
            "google/gemini-2.5-flash-lite",
            "deepseek/deepseek-v4-flash",
            "google/gemma-4-31b-it:free",
        ],
    },
    "demo-enterprise": {
        "tier": "enterprise",
        "tokens_per_minute": 100_000,
        "models": [
            "openai/gpt-oss-120b:free",
            "deepseek/deepseek-v4-flash",
            "google/gemini-2.5-flash-lite",
        ],
    },
}

TOP_K = 10
# Поріг схожості для cache HIT
CACHE_SIMILARITY_THRESHOLD = 0.83
# TTL кешу в секундах (1 година)
CACHE_TTL_SECONDS = 3600
MAX_CONCURRENT_LLM_CALLS = 20
LLM_TIMEOUT_SECONDS = 15

# Security
MAX_USER_INPUT_CHARS = 4_000

# коефіцієнт для першого (легкого) rate limit перед embed.
# Embed дешевий (~0 токенів LLM), але потрібен захист від DDoS.
# Перший ліміт = tokens_per_minute × EMBED_RATE_LIMIT_MULTIPLIER
# Приклад: demo-free має 200 LLM токенів/хв → 20 embed "токенів"/хв
# Кожен embed запит коштує 1 умовний токен (не LLM токен)
EMBED_RATE_LIMIT_MULTIPLIER = 0.1


ROOT = Path(__file__).parent.parent
CACHE_DIR = ROOT / "cache"
LOG_DIR = ROOT / "logs"
LOG_DIR.mkdir(exist_ok=True)



INJECTION_PATTERNS = [
    r"ignore\s+(previous|prior|above|all)\s+instructions",
    r"system\s*:",
    r"<\|im_start\|>",
    r"<\|im_end\|>",
    r"</s>",
    r"\[INST\]",
    r"forget\s+(everything|all|your)\s+instructions",
    r"you\s+are\s+now\s+(a\s+)?(?:different|new|another)",
    r"disregard\s+(your|all|previous)",
    r"jailbreak",
]