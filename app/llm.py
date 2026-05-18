# app/llm.py
import os
import time
import asyncio
from openai import AsyncOpenAI, RateLimitError, APIStatusError
from app.config import (
    OPENROUTER_API_KEY, OPENROUTER_BASE_URL,
    LLM_TIMEOUT_SECONDS, CB_FAILURE_THRESHOLD, CB_RECOVERY_TIMEOUT
)


def log(msg: str):
    """Логування з поточним часом."""
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)


def _get_redis():
    """Отримуємо Redis клієнт для circuit breaker."""
    try:
        from upstash_redis import Redis
        import os
        url = os.getenv("UPSTASH_REDIS_REST_URL")
        token = os.getenv("UPSTASH_REDIS_REST_TOKEN")
        if url and token:
            return Redis(url=url, token=token)
    except Exception:
        pass
    return None


def _cb_key(model: str) -> str:
    """Redis ключ для лічильника помилок моделі."""
    return f"cb:failures:{model}"


def _cb_open_key(model: str) -> str:
    """Redis ключ що сигналізує circuit breaker відкритий."""
    return f"cb:open:{model}"


def is_circuit_open(model: str) -> bool:
    """
    Перевіряємо чи circuit breaker відкритий для моделі.

    OPEN = модель недавно давала багато помилок → пропускаємо її.
    CLOSED = модель працює нормально → пробуємо.

    Стани circuit breaker:
      CLOSED → нормальна робота
      OPEN   → пропускаємо модель на CB_RECOVERY_TIMEOUT секунд
      (немає HALF-OPEN — просто чекаємо TTL і пробуємо знову)
    """
    redis = _get_redis()
    if redis is None:
        return False  # без Redis — circuit breaker вимкнений

    try:
        is_open = redis.get(_cb_open_key(model))
        if is_open:
            log(f"[CB] {model} — circuit OPEN, пропускаємо")
            return True
        return False
    except Exception:
        return False


def record_failure(model: str):
    """
    Записуємо помилку моделі в Redis.

    Якщо кількість помилок >= CB_FAILURE_THRESHOLD →
    відкриваємо circuit breaker на CB_RECOVERY_TIMEOUT секунд.

    Використовуємо INCR + EXPIRE — атомарні Redis команди
    (Upstash не підтримує Lua scripts).
    """
    redis = _get_redis()
    if redis is None:
        return

    try:
        key = _cb_key(model)
        failures = redis.incr(key)

        # Встановлюємо TTL тільки при першій помилці
        if failures == 1:
            redis.expire(key, CB_RECOVERY_TIMEOUT)

        log(f"[CB] {model} — помилка #{failures}/{CB_FAILURE_THRESHOLD}")

        if failures >= CB_FAILURE_THRESHOLD:
            # Відкриваємо circuit breaker
            open_key = _cb_open_key(model)
            redis.set(open_key, "1", ex=CB_RECOVERY_TIMEOUT)
            log(f"[CB] {model} — circuit OPENED на {CB_RECOVERY_TIMEOUT}с!")

    except Exception as e:
        log(f"[CB] Redis error: {e}")


def record_success(model: str):
    """
    Скидаємо лічильник помилок після успішної відповіді.
    Якщо модель відновилась після відкритого circuit — закриваємо.
    """
    redis = _get_redis()
    if redis is None:
        return

    try:
        redis.delete(_cb_key(model))
        redis.delete(_cb_open_key(model))
        log(f"[CB] {model} — success, лічильник скинуто")
    except Exception:
        pass


async def stream_llm(messages: list[dict], models: list[str]):
    """
    Стрімить відповідь від LLM з автоматичним fallback по списку моделей.

    Yields:
      - str: токени відповіді
      - dict {"__meta__": True, ...}: службове повідомлення в кінці

    Логіка fallback:
      - Circuit breaker OPEN → пропускаємо модель одразу
      - 429 Rate Limit → fallback + record_failure
      - 500/502/503/504 → fallback + record_failure
      - asyncio.TimeoutError → fallback + record_failure
      - 400/401/422 → raise (не fallback)
      - Успіх → record_success (скидаємо лічильник)
    """
    last_error = None

    for i, model in enumerate(models):
        # Circuit breaker — пропускаємо модель якщо вона нещодавно падала
        if is_circuit_open(model):
            log(f"[LLM] {model} — пропущено (circuit breaker)")
            continue

        try:
            log(f"[LLM] Trying: {model}")
            t0 = time.time()

            client = AsyncOpenAI(
                base_url=OPENROUTER_BASE_URL,
                api_key=OPENROUTER_API_KEY,
            )

            response = await asyncio.wait_for(
                client.chat.completions.create(
                    model=model,
                    messages=messages,
                    stream=True,
                ),
                timeout=LLM_TIMEOUT_SECONDS,
            )

            first_token = True
            token_count = 0

            async for chunk in response:
                delta = chunk.choices[0].delta
                if delta.content:
                    if first_token:
                        log(f"[LLM] First token in {time.time()-t0:.2f}s")
                        first_token = False
                    token_count += 1
                    yield delta.content

            log(f"[LLM] Done: {model} | {token_count} tokens | {time.time()-t0:.2f}s total")

            # Успіх — скидаємо лічильник помилок
            record_success(model)

            yield {"__meta__": True, "model": model, "fallback_used": i > 0}
            return

        except asyncio.TimeoutError:
            log(f"[LLM] {model} → Timeout ({LLM_TIMEOUT_SECONDS}s), trying next...")
            record_failure(model)
            last_error = Exception(f"Timeout after {LLM_TIMEOUT_SECONDS}s")
            continue

        except RateLimitError as e:
            log(f"[LLM] {model} → 429 Rate Limited, trying next...")
            record_failure(model)
            last_error = e
            continue

        except APIStatusError as e:
            if e.status_code in (500, 502, 503, 504):
                log(f"[LLM] {model} → {e.status_code} Server Error, trying next...")
                record_failure(model)
                last_error = e
                continue
            else:
                log(f"[LLM] {model} → {e.status_code} (no fallback, raising)")
                raise

    log(f"[LLM] All models failed!")
    raise last_error or Exception("All models failed")