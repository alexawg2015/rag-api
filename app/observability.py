# app/observability.py
import os
from langfuse import get_client


def init_langfuse():
    """
    Ініціалізуємо Langfuse при старті.
    get_client() автоматично бере ключі з env:
    LANGFUSE_PUBLIC_KEY, LANGFUSE_SECRET_KEY, LANGFUSE_HOST
    """
    public_key = os.getenv("LANGFUSE_PUBLIC_KEY")
    secret_key = os.getenv("LANGFUSE_SECRET_KEY")

    if not public_key or not secret_key:
        print("[Langfuse] ⚠️  Ключі не налаштовані — трейсинг вимкнено")
        return False

    # get_client() ініціалізує singleton клієнт
    get_client()
    print("[Langfuse] ✓ Підключено")
    return True


def trace_request(
    api_key: str,
    tier: str,
    message: str,
    response: str,
    model: str,
    cache_hit: bool,
    fallback_used: bool,
    sources: list[str],
    input_tokens: int,
    output_tokens: int,
    cost_usd: float,
    latency_ms: int,
    ttft_ms: int,
    system_prompt: str,
):
    """
    Логуємо повний pipeline запиту в Langfuse v4.

    Структура trace (context manager підхід):
      span: rag-request (весь запит)
        ├── span: embed
        ├── span: cache
        ├── span: vector-search
        └── generation: llm-call

    В Langfuse v4 використовується start_as_current_observation()
    замість застарілого lf.trace() з v2/v3.
    """
    if not os.getenv("LANGFUSE_PUBLIC_KEY"):
        return  # трейсинг вимкнено

    try:
        lf = get_client()

        # Головний span — охоплює весь запит
        with lf.start_as_current_observation(
            as_type="span",
            name="rag-request",
            input=message,
            metadata={
                "api_key": api_key,
                "tier": tier,
                "cache_hit": cache_hit,
                "fallback_used": fallback_used,
                "sources": sources,
                "cost_usd": cost_usd,
                "latency_ms": latency_ms,
            },
        ) as root_span:

            # Span: embed
            with lf.start_as_current_observation(
                as_type="span",
                name="embed-query",
                input=message,
                metadata={"model": "all-MiniLM-L6-v2"},
            ) as embed_span:
                embed_span.update(output="Vector dim=384")

            # Span: cache
            with lf.start_as_current_observation(
                as_type="span",
                name="semantic-cache",
                input=message,
            ) as cache_span:
                cache_span.update(
                    output="HIT" if cache_hit else "MISS",
                    metadata={"cache_hit": cache_hit},
                )

            if not cache_hit:
                # Span: vector search
                with lf.start_as_current_observation(
                    as_type="span",
                    name="vector-search",
                    input=message,
                ) as search_span:
                    search_span.update(
                        output=f"Found {len(sources)} chunks",
                        metadata={"sources": sources},
                    )

                # Generation: LLM виклик
                # Langfuse показує prompt/completion окремо в UI
                with lf.start_as_current_observation(
                    as_type="generation",
                    name="llm-call",
                    model=model,
                    input=[
                        {"role": "system", "content": system_prompt},
                        {"role": "user", "content": message},
                    ],
                    metadata={
                        "fallback_used": fallback_used,
                        "ttft_ms": ttft_ms,
                        "cost_usd": cost_usd,
                    },
                ) as generation:
                    generation.update(
                        output=response,
                        usage={
                            "input": input_tokens,
                            "output": output_tokens,
                            "total": input_tokens + output_tokens,
                        },
                    )

            # Оновлюємо головний span фінальними даними
            root_span.update(output=response[:500])

        # Відправляємо дані в Langfuse
        lf.flush()

    except Exception as e:
        # Langfuse помилки не повинні ламати основний pipeline
        print(f"[Langfuse] ⚠️  Помилка трейсингу: {e}")