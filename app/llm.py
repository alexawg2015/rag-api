# app/llm.py
import os
import time
import asyncio
from openai import AsyncOpenAI, RateLimitError, APIStatusError
from app.config import OPENROUTER_API_KEY, OPENROUTER_BASE_URL, LLM_TIMEOUT_SECONDS


def log(msg: str):
    """Логування з поточним часом. flush=True щоб одразу виводилось в термінал."""
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)


async def stream_llm(messages: list[dict], models: list[str]):
    """
    Стрімить відповідь від LLM з автоматичним fallback по списку моделей.

    Yields:
      - str: токени відповіді (звичайний текст)
      - dict з {"__meta__": True, ...}: службове повідомлення в кінці.
        Містить яка модель відповіла і чи був fallback.
        Отримувач має перевіряти isinstance(chunk, dict) і обробляти окремо.

    Логіка fallback (тригерять перехід на наступну модель):
      - 429 Rate Limit → модель перевантажена
      - 500/502/503/504 → сервер провайдера впав
      - asyncio.TimeoutError → модель не відповіла за LLM_TIMEOUT_SECONDS
      - НЕ fallback: 400/401/422 → помилка нашого запиту

    Чому службовий yield а не return value?
      Бо це async generator — він не може повертати значення через return.
      Останній yield з dict є способом передати метадані після стріму.
    """
    last_error = None

    for i, model in enumerate(models):
        try:
            log(f"[LLM] Trying: {model}")
            t0 = time.time()

            # Створюємо клієнт всередині функції щоб уникнути
            # конфлікту AsyncOpenAI з PyTorch при імпорті модуля
            client = AsyncOpenAI(
                base_url=OPENROUTER_BASE_URL,
                api_key=OPENROUTER_API_KEY,
            )

            # asyncio.wait_for з timeout — вимога ТЗ §7
            # Якщо модель не відповіла за LLM_TIMEOUT_SECONDS → TimeoutError → fallback
            # Без цього один зависший запит блокує юзера назавжди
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

            # Службовий yield з метаданими — останній.
            # i > 0 означає що використали не primary модель → fallback_used=True
            yield {"__meta__": True, "model": model, "fallback_used": i > 0}
            return

        except asyncio.TimeoutError:
            # НОВЕ: timeout → пробуємо наступну модель
            log(f"[LLM] {model} → Timeout ({LLM_TIMEOUT_SECONDS}s), trying next...")
            last_error = Exception(f"Timeout after {LLM_TIMEOUT_SECONDS}s")
            continue

        except RateLimitError as e:
            log(f"[LLM] {model} → 429 Rate Limited, trying next...")
            last_error = e
            continue

        except APIStatusError as e:
            if e.status_code in (500, 502, 503, 504):
                log(f"[LLM] {model} → {e.status_code} Server Error, trying next...")
                last_error = e
                continue
            else:
                # 400/401/422 — помилка нашого запиту, fallback не допоможе
                log(f"[LLM] {model} → {e.status_code} (no fallback, raising)")
                raise

    log(f"[LLM] All models failed!")
    raise last_error or Exception("All models failed")