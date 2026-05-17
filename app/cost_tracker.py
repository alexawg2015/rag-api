# app/cost_tracker.py
import sqlite3
import uuid
import time
from pathlib import Path
from app.pricing import calculate_cost

DB_PATH = Path(__file__).parent.parent / "data" / "costs.db"


def get_db() -> sqlite3.Connection:
    """Повертає з'єднання з SQLite БД."""
    conn = sqlite3.connect(str(DB_PATH))
    conn.row_factory = sqlite3.Row  # результати як dict
    return conn


def init_db():
    """
    Створюємо таблицю якщо не існує.
    Викликається один раз при старті сервера.
    """
    with get_db() as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS requests (
                request_id   TEXT PRIMARY KEY,
                api_key      TEXT NOT NULL,
                model        TEXT NOT NULL,
                input_tokens INTEGER NOT NULL,
                output_tokens INTEGER NOT NULL,
                cost_usd     REAL NOT NULL,
                latency_ms   INTEGER NOT NULL,
                ttft_ms      INTEGER NOT NULL,
                cache_hit    INTEGER NOT NULL,  -- 0 або 1 (SQLite немає bool)
                fallback_used INTEGER NOT NULL, -- 0 або 1
                output_filtered INTEGER NOT NULL DEFAULT 0,     
                created_at   TEXT NOT NULL      -- ISO timestamp
            )
        """)
        conn.commit()
    print(f"[CostTracker] БД готова: {DB_PATH}")


def log_request(
    api_key: str,
    model: str,
    input_tokens: int,
    output_tokens: int,
    latency_ms: int,
    ttft_ms: int,
    cache_hit: bool,
    fallback_used: bool,
    output_filtered: bool = False,
) -> str:
    """
    Логуємо один запит в БД.
    Повертає request_id для відстеження.
    """
    request_id = str(uuid.uuid4())
    cost = calculate_cost(model, input_tokens, output_tokens)
    created_at = time.strftime("%Y-%m-%dT%H:%M:%S")

    with get_db() as conn:
        conn.execute("""
            INSERT INTO requests VALUES (
                ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?
            )
        """, (
            request_id, api_key, model,
            input_tokens, output_tokens, cost,
            latency_ms, ttft_ms,
            int(cache_hit), int(fallback_used),
            int(output_filtered),
            created_at,
        ))
        conn.commit()

    print(f"[CostTracker] Запис: model={model}, tokens={input_tokens}+{output_tokens}, cost=${cost:.6f}")
    return request_id


def get_usage_today(api_key: str) -> dict:
    """GET /usage/today — витрати за сьогодні для цього ключа."""
    today = time.strftime("%Y-%m-%d")
    with get_db() as conn:
        row = conn.execute("""
            SELECT
                COUNT(*)           as requests,
                SUM(input_tokens + output_tokens) as tokens,
                SUM(cost_usd)      as cost_usd
            FROM requests
            WHERE api_key = ?
              AND created_at LIKE ?
        """, (api_key, f"{today}%")).fetchone()

    return {
        "requests": row["requests"] or 0,
        "tokens":   row["tokens"]   or 0,
        "cost_usd": round(row["cost_usd"] or 0, 6),
    }


def get_usage_breakdown(api_key: str) -> dict:
    """GET /usage/breakdown — детальна статистика."""
    today = time.strftime("%Y-%m-%d")
    with get_db() as conn:
        # Розбивка по моделях
        models = conn.execute("""
            SELECT
                model,
                COUNT(*)            as requests,
                SUM(input_tokens)   as input_tokens,
                SUM(output_tokens)  as output_tokens,
                SUM(cost_usd)       as cost_usd,
                AVG(latency_ms)     as avg_latency_ms,
                MAX(latency_ms)     as p95_latency_ms
            FROM requests
            WHERE api_key = ?
              AND created_at LIKE ?
            GROUP BY model
        """, (api_key, f"{today}%")).fetchall()

        # Загальна статистика
        totals = conn.execute("""
            SELECT
                COUNT(*)                          as total_requests,
                SUM(cache_hit) * 100.0 / COUNT(*) as cache_hit_rate,
                SUM(fallback_used) * 100.0 / COUNT(*) as fallback_rate,
                AVG(latency_ms)                   as avg_latency_ms
            FROM requests
            WHERE api_key = ?
              AND created_at LIKE ?
        """, (api_key, f"{today}%")).fetchone()

    return {
        "models": [dict(m) for m in models],
        "cache_hit_rate":  round(totals["cache_hit_rate"]  or 0, 1),
        "fallback_rate":   round(totals["fallback_rate"]   or 0, 1),
        "avg_latency_ms":  round(totals["avg_latency_ms"]  or 0),
    }