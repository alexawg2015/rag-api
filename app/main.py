# app/main.py
import json
import asyncio
import time
from fastapi import FastAPI, Request, Depends, HTTPException
from fastapi.responses import StreamingResponse, JSONResponse
from pydantic import BaseModel
from contextlib import asynccontextmanager

from app.embedder import get_embedder
from app.vector_store import get_vector_store
from app.semantic_cache import get_semantic_cache
from app.auth import verify_key
from app.config import TOP_K
from app.llm import stream_llm
from app.cost_tracker import init_db, log_request
from app.security import validate_input, check_output, setup_security_logging
from app.pricing import calculate_cost
from app.rate_limiter import get_rate_limiter
from app.observability import init_langfuse, trace_request
import uuid

# ── Глобальні лічильники для /health ─────────────────────────────────────────
_active_streams = 0
_aborted_streams = 0

# Semaphore — не більше MAX_CONCURRENT_LLM_CALLS одночасних LLM викликів.
# Захист від спайку трафіку який може вичерпати пам'ять або ліміти OpenRouter.
_semaphore = asyncio.Semaphore(20)

# ── Завантаження при старті модуля ───────────────────────────────────────────
# Чому не в lifespan? PyTorch на Windows конфліктує з async event loop —
# блокує його і сервер зависає. Завантаження при імпорті відбувається
# в звичайному синхронному контексті — без проблем.
# На Linux (production) lifespan працює нормально.
print("[App] Loading embedder...")
_embedder = get_embedder()

print("[App] Loading vector store...")
_store = get_vector_store()

print("[App] Loading semantic cache...")
_cache = get_semantic_cache()

print("[App] Loading rate limiter...")
_rate_limiter = get_rate_limiter()

print("[App] Initializing cost tracker DB...")
init_db()

print("[App] Initializing security logging...")
setup_security_logging()

print("[App] Connecting to Langfuse...")
init_langfuse()  # ініціалізуємо при старті

print("[App] Ready!")


@asynccontextmanager
async def lifespan(app: FastAPI):
    yield


app_api = FastAPI(lifespan=lifespan)


class ChatRequest(BaseModel):
    message: str


@app_api.get("/health")
async def health():
    """
    Liveness probe — без auth щоб Fly.io міг перевіряти без ключа.
    Показує метрики поточного стану сервера.
    """
    return {
        "status": "ok",
        "active_streams": _active_streams,
        "aborted_streams": _aborted_streams,
        "cache_entries": len(_cache._entries),
        "vector_store_chunks": len(_store._chunks),
    }


@app_api.post("/chat/stream")
async def chat_stream(req: ChatRequest, request: Request, auth=Depends(verify_key)):
    global _active_streams, _aborted_streams
    api_key, tier = auth

    # ── 1. Security ───────────────────────────────────────────────────────────
    # Валідація input ПЕРЕД усім іншим — якщо підозрілий запит,
    # відхиляємо одразу не витрачаючи жодних ресурсів.
    is_valid, reason = validate_input(req.message)
    if not is_valid:
        return JSONResponse(status_code=400, content={"detail": reason})

    # ── 2. Rate limit #1 — легкий, перед embed ────────────────────────────────
    # захист від DDoS на рівні embed.
    # Embed дешевий (~0 LLM токенів) але все одно потребує CPU.
    # Кожен запит витрачає 1 умовний токен з великого bucket.
    # Cache HIT теж проходить через цей ліміт — захист від flood-у.
    # Ліміт = tokens_per_minute × EMBED_RATE_LIMIT_MULTIPLIER (x10)
    allowed, retry_after = _rate_limiter.consume_embed(api_key)
    if not allowed:
        return JSONResponse(
            status_code=429,
            content={"detail": "Request rate limit exceeded. Try again later."},
            headers={"Retry-After": str(retry_after)}
        )

    # ── 3. Embed ──────────────────────────────────────────────────────────────
    # Один виклик embed — вектор використовується і для cache і для RAG.
    # Якби викликали embed двічі — подвоїли б час і витрати на CPU.
    q_vec = _embedder.embed_one(req.message)

    print(f"[Request] Query: '{req.message[:80]}...' " if len(req.message) > 80 else f"[Request] Query: '{req.message}'", flush=True)

    # ── 4. Semantic cache ─────────────────────────────────────────────────────
    # Cache check ПЕРЕД rate limit #2 і LLM.
    # Cache HIT не витрачає LLM токени — не рахуємо в LLM ліміт.
    cached = _cache.lookup(q_vec)
    if cached:
        # Cache HIT — стрімимо збережену відповідь по словах для UX consistency.
        # Користувач бачить той самий streaming ефект, але відповідь з кешу.
        async def stream_cached():
            t_start = time.time()

            # логуємо який запит взяли з кешу
            print(f"[Cache] HIT — original query: '{cached['query'][:80]}'", flush=True)

            for word in cached["response"].split(" "):
                yield f"data: {json.dumps({'type': 'token', 'content': word + ' '})}\n\n"

                
            latency_ms = int((time.time() - t_start) * 1000)
            print(f"[Cache] HIT served in {latency_ms}ms (vs LLM ~10-80s)", flush=True)
    

            # Трейсинг cache HIT
            trace_request(
                api_key=api_key,
                tier=tier["tier"],
                message=req.message,
                response=cached["response"],
                model=cached.get("model", "cache"),
                cache_hit=True,
                fallback_used=False,
                sources=cached["sources"],
                input_tokens=0,
                output_tokens=0,
                cost_usd=0.0,
                latency_ms=0,
                ttft_ms=0,
                system_prompt="",
            )

            yield f"data: {json.dumps({'type': 'done', 'usage': {'input_tokens': 0, 'output_tokens': 0}, 'cost_usd': 0.0, 'sources': cached['sources'], 'cache_hit': True})}\n\n"

        return StreamingResponse(stream_cached(), media_type="text/event-stream")

    # ── 5. Rate limit #2 — важкий, перед LLM ─────────────────────────────────
    # захист від дорогих LLM викликів.
    # 100 токенів — мінімальний резерв (реальне списання після LLM відповіді).
    # Cache HIT не доходить сюди — тільки реальні LLM виклики.
    allowed, retry_after = _rate_limiter.consume_llm(api_key, 100)
    if not allowed:
        return JSONResponse(
            status_code=429,
            content={"detail": "Token rate limit exceeded. Try again later."},
            headers={"Retry-After": str(retry_after)}
        )

    # ── 6. Vector search ──────────────────────────────────────────────────────
    # Знаходимо TOP_K найближчих chunks у vector store.
    # results = [{"chunk": {...}, "score": 0.75}, ...]
    results = _store.search(q_vec, top_k=TOP_K)
    sources = [r["chunk"]["id"] for r in results]
    context = "\n\n".join(r["chunk"]["text"] for r in results)

    # ── 7. Prompt ─────────────────────────────────────────────────────────────
    # user input в окремому role — захист від prompt injection через role separation.
    # System prompt містить контекст з документу, user — тільки питання.
    messages = [
        {
            "role": "system",
            "content": f"You are a helpful assistant. Answer based on this context:\n\n{context}",
        },
        {
            "role": "user",
            "content": req.message,
        },
    ]

    accumulated = []

    async def generate():
        """
        Async generator що стрімить відповідь LLM до клієнта.

        Порядок дій:
          1. Semaphore — обмежує кількість одночасних LLM викликів
          2. Disconnect check — якщо клієнт відключився, скасовуємо запит
          3. Стрімимо токени від LLM по одному
          4. Після завершення:
             - Списуємо реальні токени з LLM bucket
             - Логуємо в SQLite (cost tracking)
             - Зберігаємо в semantic cache
             - Відправляємо done подію з usage і cost_usd
        """
        global _active_streams, _aborted_streams

        async with _semaphore:
            _active_streams += 1
            try:
                t_start = time.time()
                t_first_token = None
                used_model = tier["models"][0]
                fallback_used = False

                async for chunk in stream_llm(messages, tier["models"]):
                    # Disconnect check — токени не списуємо, не логуємо.
                    if await request.is_disconnected():
                        _aborted_streams += 1
                        print(f"[Stream] Client disconnected — aborting. Total aborted: {_aborted_streams}")
                        return

                    # Службове повідомлення — метадані про модель.
                    # НЕ передаємо клієнту.
                    if isinstance(chunk, dict) and chunk.get("__meta__"):
                        used_model = chunk["model"]
                        fallback_used = chunk["fallback_used"]
                        continue

                    # Звичайний токен — фіксуємо TTFT і передаємо клієнту.
                    if t_first_token is None:
                        t_first_token = time.time()
                    accumulated.append(chunk)
                    yield f"data: {json.dumps({'type': 'token', 'content': chunk})}\n\n"

                t_end = time.time()
                full_response = "".join(accumulated)

                # Перевірка відповіді на витік system prompt.
                output_filtered = check_output(full_response, api_key)
                if output_filtered:
                    print(f"[Security] ⚠️  Підозріла відповідь для {api_key}")

                # Рахуємо токени приблизно: ~4 символи на токен.
                input_tokens = len(" ".join(m["content"] for m in messages)) // 4
                output_tokens = len(full_response) // 4
                cost_usd = calculate_cost(used_model, input_tokens, output_tokens)

                # списуємо реальні токени з LLM bucket.
                # -100 бо вже списали наперед при перевірці rate limit #2.
                additional = max(0, (input_tokens + output_tokens) - 100)
                _rate_limiter.consume_llm_actual(api_key, additional)
                print(f"[RateLimit] {api_key}: витрачено {input_tokens+output_tokens} LLM токенів, залишок: {_rate_limiter.available_llm(api_key)}")

                # Логуємо в SQLite.
                log_request(
                    api_key=api_key,
                    model=used_model,
                    input_tokens=input_tokens,
                    output_tokens=output_tokens,
                    latency_ms=int((t_end - t_start) * 1000),
                    ttft_ms=int((t_first_token - t_start) * 1000) if t_first_token else 0,
                    cache_hit=False,
                    fallback_used=fallback_used,
                    output_filtered=output_filtered,
                )

                # Трейсинг в Langfuse — логуємо повний pipeline
                # request_id генерується тут щоб прив'язати trace до cost record
                trace_request(
                    api_key=api_key,
                    tier=tier["tier"],
                    message=req.message,
                    response=full_response,
                    model=used_model,
                    cache_hit=False,
                    fallback_used=fallback_used,
                    sources=sources,
                    input_tokens=input_tokens,
                    output_tokens=output_tokens,
                    cost_usd=cost_usd,
                    latency_ms=int((t_end - t_start) * 1000),
                    ttft_ms=int((t_first_token - t_start) * 1000) if t_first_token else 0,
                    system_prompt=messages[0]["content"],
                )

                # Зберігаємо в semantic cache.
                _cache.store(q_vec, req.message, full_response, sources, used_model)

                # ЗМІНЕНО: done подія тепер містить usage і cost_usd як вимагає ТЗ §2
                yield f"data: {json.dumps({'type': 'done', 'usage': {'input_tokens': input_tokens, 'output_tokens': output_tokens}, 'cost_usd': cost_usd, 'sources': sources, 'cache_hit': False})}\n\n"

            finally:
                # finally гарантує зменшення лічильника навіть при помилці.
                _active_streams -= 1

    return StreamingResponse(generate(), media_type="text/event-stream")


@app_api.get("/usage/today")
async def usage_today(auth=Depends(verify_key)):
    api_key, _ = auth
    from app.cost_tracker import get_usage_today
    return get_usage_today(api_key)


@app_api.get("/usage/breakdown")
async def usage_breakdown(auth=Depends(verify_key)):
    api_key, _ = auth
    from app.cost_tracker import get_usage_breakdown
    return get_usage_breakdown(api_key)


@app_api.post("/index/rebuild")
async def index_rebuild(auth=Depends(verify_key)):
    api_key, tier = auth

    # Тільки enterprise tier може переіндексовувати.
    # Захист від випадкового або зловмисного перезапису індексу.
    if tier["tier"] != "enterprise":
        raise HTTPException(status_code=403, detail="Enterprise tier required")

    import subprocess
    result = subprocess.run(
        ["python", "scripts/index.py", "--force-reembed"],
        capture_output=True,
        text=True
    )

    if result.returncode != 0:
        raise HTTPException(status_code=500, detail=result.stderr)

    # Перезавантажуємо vector store в пам'яті після переіндексації.
    global _store
    from app.vector_store import VectorStore
    _store = VectorStore()

    return {
        "status": "ok",
        "message": "Reindexed successfully",
        "output": result.stdout[-500:],
    }