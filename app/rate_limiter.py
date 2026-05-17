# app/rate_limiter.py
import os
import time
from app.config import API_KEYS, EMBED_RATE_LIMIT_MULTIPLIER


class TokenBucket:
    """
    In-memory token bucket — використовується як fallback
    коли Redis недоступний (локальна розробка).

    Як працює:
      - Bucket має максимальну ємність (tokens_per_minute)
      - Токени поповнюються рівномірно кожну секунду (lazy refill)
      - Кожна операція витрачає певну кількість токенів
      - Якщо токенів не вистачає → повертаємо (False, retry_after)
    """

    def __init__(self, tokens_per_minute: int):
        self.capacity = tokens_per_minute
        self.tokens = float(tokens_per_minute)
        self.refill_rate = tokens_per_minute / 60.0
        self.last_refill = time.time()

    def _refill(self):
        """Lazy refill — поповнюємо пропорційно до часу що пройшов."""
        now = time.time()
        elapsed = now - self.last_refill
        self.tokens = min(self.capacity, self.tokens + elapsed * self.refill_rate)
        self.last_refill = now

    def consume(self, tokens: int) -> tuple[bool, int]:
        self._refill()
        if self.tokens >= tokens:
            self.tokens -= tokens
            return True, 0
        deficit = tokens - self.tokens
        retry_after = int(deficit / self.refill_rate) + 1
        return False, retry_after

    def available(self) -> int:
        self._refill()
        return int(self.tokens)


class RedisTokenBucket:
    """
    Redis-based token bucket через Upstash REST API.

    Чому Redis а не in-memory?
      При кількох екземплярах сервера in-memory bucket не синхронізований —
      кожен сервер має свій окремий стан. Redis централізований.

    Алгоритм (без Lua scripts, бо Upstash їх не підтримує):
      1. GET поточний стан bucket з Redis
      2. Розрахувати refill на основі часу
      3. Перевірити чи є токени
      4. SET новий стан з TTL

    Ключ в Redis: "rl:{api_key}:{bucket_type}"
    Значення: "tokens:last_refill_timestamp"
    """

    def __init__(self, redis_client, key: str, tokens_per_minute: int):
        self._redis = redis_client
        self._key = key
        self.capacity = tokens_per_minute
        self.refill_rate = tokens_per_minute / 60.0

    def consume(self, tokens: int) -> tuple[bool, int]:
        """
        Атомарна операція: прочитати → оновити → записати.

        Не атомарна в Redis (немає Lua) — можлива race condition
        при дуже великому навантаженні. Для нашого масштабу прийнятно.
        """
        try:
            # Читаємо поточний стан
            raw = self._redis.get(self._key)
            now = time.time()

            if raw is None:
                # Перший запит — ініціалізуємо повний bucket
                current_tokens = float(self.capacity)
                last_refill = now
            else:
                # Парсимо збережений стан
                parts = str(raw).split(":")
                current_tokens = float(parts[0])
                last_refill = float(parts[1])

            # Refill на основі часу що пройшов
            elapsed = now - last_refill
            current_tokens = min(self.capacity, current_tokens + elapsed * self.refill_rate)

            if current_tokens >= tokens:
                current_tokens -= tokens
                allowed = True
                retry_after = 0
            else:
                deficit = tokens - current_tokens
                retry_after = int(deficit / self.refill_rate) + 1
                allowed = False

            # Зберігаємо новий стан з TTL 120 секунд
            # TTL = 2 хвилини — якщо ключ не використовується, він видаляється
            self._redis.set(
                self._key,
                f"{current_tokens}:{now}",
                ex=120,
            )

            return allowed, retry_after

        except Exception as e:
            # Redis недоступний — пропускаємо запит (fail open)
            # Краще пропустити ніж заблокувати всіх юзерів
            print(f"[RateLimiter] Redis error: {e} — allowing request")
            return True, 0

    def available(self) -> int:
        try:
            raw = self._redis.get(self._key)
            if raw is None:
                return self.capacity
            parts = str(raw).split(":")
            current_tokens = float(parts[0])
            last_refill = float(parts[1])
            elapsed = time.time() - last_refill
            current_tokens = min(self.capacity, current_tokens + elapsed * self.refill_rate)
            return int(current_tokens)
        except Exception:
            return self.capacity


def _create_redis_client():
    """
    Створюємо Upstash Redis клієнт якщо є змінні середовища.
    Повертає None якщо Redis не налаштований.
    """
    url = os.getenv("UPSTASH_REDIS_REST_URL")
    token = os.getenv("UPSTASH_REDIS_REST_TOKEN")

    if not url or not token:
        return None

    try:
        from upstash_redis import Redis
        client = Redis(url=url, token=token)
        # Тест з'єднання
        client.ping()
        print(f"[RateLimiter] Redis підключено: {url[:30]}...")
        return client
    except Exception as e:
        print(f"[RateLimiter] Redis недоступний: {e} — використовуємо in-memory")
        return None


class RateLimiter:
    """
    Менеджер rate limits для всіх API ключів.

    Два незалежних bucket на кожен ключ:
      - embed_bucket: великий ліміт (×EMBED_RATE_LIMIT_MULTIPLIER)
        Захист від DDoS перед embed — кожен запит = 1 умовний токен
      - llm_bucket: малий ліміт (tokens_per_minute з config)
        Захист від дорогих LLM викликів — реальні токени

    Backend автоматично вибирається:
      - Redis (Upstash) якщо UPSTASH_REDIS_REST_URL є в env
      - In-memory TokenBucket як fallback
    """

    def __init__(self):
        self._redis = _create_redis_client()
        self._embed_buckets: dict = {}
        self._llm_buckets: dict = {}

        for key, meta in API_KEYS.items():
            llm_limit = meta["tokens_per_minute"]
            embed_limit = llm_limit * EMBED_RATE_LIMIT_MULTIPLIER

            if self._redis:
                # Redis backend — стан зберігається централізовано
                self._embed_buckets[key] = RedisTokenBucket(
                    self._redis, f"rl:{key}:embed", embed_limit
                )
                self._llm_buckets[key] = RedisTokenBucket(
                    self._redis, f"rl:{key}:llm", llm_limit
                )
            else:
                # In-memory fallback
                self._embed_buckets[key] = TokenBucket(embed_limit)
                self._llm_buckets[key] = TokenBucket(llm_limit)

        backend = "Redis" if self._redis else "in-memory"
        print(f"[RateLimiter] Готово. Backend: {backend}. Ключів: {len(self._embed_buckets)}")
        print(f"[RateLimiter] Embed multiplier: x{EMBED_RATE_LIMIT_MULTIPLIER}")

    def consume_embed(self, api_key: str) -> tuple[bool, int]:
        """
        Перший rate limit — перед embed.
        Кожен запит = 1 умовний токен.
        Cache HIT теж проходить через цей ліміт.
        """
        if api_key not in self._embed_buckets:
            return False, 0
        return self._embed_buckets[api_key].consume(1)

    def consume_llm(self, api_key: str, tokens: int) -> tuple[bool, int]:
        """
        Другий rate limit — перед LLM викликом.
        Cache HIT не проходить через цей ліміт.
        """
        if api_key not in self._llm_buckets:
            return False, 0
        return self._llm_buckets[api_key].consume(tokens)

    def consume_llm_actual(self, api_key: str, tokens: int):
        """Списуємо реальні токени після LLM відповіді."""
        if api_key in self._llm_buckets:
            self._llm_buckets[api_key].consume(tokens)

    def available_llm(self, api_key: str) -> int:
        if api_key not in self._llm_buckets:
            return 0
        return self._llm_buckets[api_key].available()

    def available_embed(self, api_key: str) -> int:
        if api_key not in self._embed_buckets:
            return 0
        return self._embed_buckets[api_key].available()


_limiter: RateLimiter | None = None


def get_rate_limiter() -> RateLimiter:
    global _limiter
    if _limiter is None:
        _limiter = RateLimiter()
    return _limiter