# app/config.py
import os
import re
from pathlib import Path
from dotenv import load_dotenv

load_dotenv()

# ── OpenRouter ────────────────────────────────────────────────────────────────
# Один ключ дає доступ до 200+ моделей (OpenAI, Mistral, Google, Meta, etc.)
# Сумісний з OpenAI Python SDK — просто змінюємо base_url
OPENROUTER_API_KEY = os.getenv("OPENROUTER_API_KEY", "")
OPENROUTER_BASE_URL = "https://openrouter.ai/api/v1"

# ── API Keys і Tier-и ─────────────────────────────────────────────────────────
# Три хардкодованих ключі для демонстрації різних рівнів доступу.
# Кожен tier має:
#   - tokens_per_minute: ліміт реальних LLM токенів за хвилину
#   - models: fallback chain [primary, fallback1, fallback2]
#     primary — основна модель tier'у
#     fallback1 — від іншого провайдера, схожої якості
#     fallback2 — дешева/безкоштовна як останній рубіж
API_KEYS = {
    "demo-free": {
        "tier": "free",
        "tokens_per_minute": 5_000,
        "models": [
            "google/gemma-4-31b-it:free",           # primary — безкоштовна
            "nvidia/nemotron-3-super-120b-a12b:free", # fallback1 — безкоштовна
            "deepseek/deepseek-v4-flash:free",        # fallback2 — безкоштовна
        ],
    },
    "demo-pro": {
        "tier": "pro",
        "tokens_per_minute": 20_000,
        "models": [
            "google/gemini-2.5-flash-lite",  # primary — платна, швидка
            "deepseek/deepseek-v4-flash",    # fallback1 — платна
            "google/gemma-4-31b-it:free",    # fallback2 — безкоштовна резервна
        ],
    },
    "demo-enterprise": {
        "tier": "enterprise",
        "tokens_per_minute": 100_000,
        "models": [
            "openai/gpt-oss-120b:free",      # primary — потужна модель
            "deepseek/deepseek-v4-flash",    # fallback1 — платна
            "google/gemini-2.5-flash-lite",  # fallback2 — швидка і дешева
        ],
    },
}

# ── RAG налаштування ──────────────────────────────────────────────────────────
# Кількість chunks що повертається при vector search.
# Більше chunks = більше контексту для LLM але більше токенів (= дорожче).
TOP_K = 10

# ── Semantic Cache ────────────────────────────────────────────────────────────
# Поріг cosine similarity для визначення cache HIT.
# Обрано після тестування:
#   "What is B-tree?" vs "Explain B-tree index" → 0.857 → HIT ✓
#   "What is B-tree?" vs "What is BRIN?"         → 0.578 → MISS ✓
#   "What is B-tree?" vs "How to deploy Docker?" → -0.073 → MISS ✓
CACHE_SIMILARITY_THRESHOLD = 0.83

# TTL кешованих відповідей в секундах.
# Після закінчення TTL запис видаляється при наступному lookup.
# Qdrant не має вбудованого TTL — реалізовано через поле created_at в payload.
CACHE_TTL_SECONDS = 3600  # 1 година

# ── Concurrency ───────────────────────────────────────────────────────────────
# Максимальна кількість одночасних LLM викликів через asyncio.Semaphore.
# Захист від спайку трафіку який може вичерпати ліміти OpenRouter або пам'ять.
MAX_CONCURRENT_LLM_CALLS = 20

# Timeout на один LLM виклик в секундах (asyncio.wait_for).
# Якщо модель не відповіла за цей час → TimeoutError → fallback на наступну.
# Без timeout зависший запит блокує юзера нескінченно.
LLM_TIMEOUT_SECONDS = 15

# ── Security ──────────────────────────────────────────────────────────────────
# Максимальна довжина user input в символах.
# Захист від надмірно великих запитів що можуть вичерпати токени або RAM.
MAX_USER_INPUT_CHARS = 4_000

# ── Rate Limiting ─────────────────────────────────────────────────────────────
# Коефіцієнт для першого (легкого) rate limit що стоїть перед embed.
#
# Два рівні rate limiting:
#   Рівень 1 (embed bucket): tokens_per_minute × EMBED_RATE_LIMIT_MULTIPLIER
#     - Кожен запит = 1 умовний токен (незалежно від розміру)
#     - Cache HIT також проходить через цей ліміт
#     - Мета: захист від DDoS flood-у
#     - Приклад: demo-free має 5000 LLM токенів/хв → 500 embed запитів/хв
#
#   Рівень 2 (llm bucket): tokens_per_minute (реальні LLM токени)
#     - Cache HIT не проходить — тільки реальні LLM виклики
#     - Мета: захист від надмірних витрат на LLM
#     - Приклад: demo-free → 5000 токенів/хв (~3-4 важких запити)
EMBED_RATE_LIMIT_MULTIPLIER = 0.1

# ── Qdrant Cloud ──────────────────────────────────────────────────────────────
# Vector DB для зберігання chunks і semantic cache.
# Free tier: 1 cluster, 1GB storage, необмежена кількість запитів.
QDRANT_URL = os.getenv("QDRANT_URL", "")
QDRANT_API_KEY = os.getenv("QDRANT_API_KEY", "")

# Назви колекцій в Qdrant.
# chunks — документи для RAG retrieval (94 chunks з PostgreSQL документації)
# cache  — кешовані відповіді LLM з TTL 1 година
QDRANT_CHUNKS_COLLECTION = "chunks"
QDRANT_CACHE_COLLECTION = "cache"

# Розмірність векторів моделі all-MiniLM-L6-v2.
# Має збігатись з розмірністю при індексації — інакше пошук не працює.
VECTOR_DIM = 384

# ── Circuit Breaker ───────────────────────────────────────────────────────────
# Захист від cascading failures — якщо primary модель постійно падає,
# не витрачаємо час на очікування її відповіді.
#
# Логіка:
#   - Кожна помилка (429, 500, timeout) → INCR лічильника в Redis
#   - Якщо лічильник >= CB_FAILURE_THRESHOLD → circuit OPEN
#   - Поки circuit OPEN → пропускаємо модель без виклику
#   - Після CB_RECOVERY_TIMEOUT секунд → TTL в Redis закінчується → circuit CLOSED
#
# Реалізовано через Redis INCR + EXPIRE (без Lua scripts — Upstash не підтримує).
CB_FAILURE_THRESHOLD = 5   # кількість помилок до відкриття circuit
CB_RECOVERY_TIMEOUT = 60   # секунд до автоматичного закриття circuit

# ── Шляхи ─────────────────────────────────────────────────────────────────────
ROOT = Path(__file__).parent.parent
CACHE_DIR = ROOT / "cache"   # локальний кеш embeddings для scripts/index.py
LOG_DIR = ROOT / "logs"      # логи безпеки (suspicious_requests.log тощо)
LOG_DIR.mkdir(exist_ok=True)

# ── Prompt Injection паттерни ─────────────────────────────────────────────────
# Regex паттерни для виявлення спроб prompt injection.
# Перевіряються case-insensitive перед кожним LLM викликом.
# При виявленні → 400 Bad Request + запис в suspicious_requests.log.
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