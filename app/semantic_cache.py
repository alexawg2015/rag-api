# app/semantic_cache.py
import time
import uuid
import numpy as np
from qdrant_client import QdrantClient
from qdrant_client.models import (
    Distance, VectorParams, PointStruct, Filter,
    FieldCondition, Range
)
from app.config import (
    QDRANT_URL, QDRANT_API_KEY,
    QDRANT_CACHE_COLLECTION, VECTOR_DIM,
    CACHE_SIMILARITY_THRESHOLD, CACHE_TTL_SECONDS
)


def _get_client() -> QdrantClient:
    return QdrantClient(url=QDRANT_URL, api_key=QDRANT_API_KEY)


class SemanticCache:
    """
    Semantic cache на базі Qdrant Cloud.

    Колекція: cache
    Кожен point = один кешований запит:
      - vector: embedding запиту 384d
      - payload: {query, response, sources, model, created_at}

    TTL реалізовано через поле created_at в payload —
    Qdrant не має вбудованого TTL, тому фільтруємо при lookup.

    Кеш глобальний — всі API ключі бачать один кеш
    (це публічний Q&A bot, не приватні дані).

    Чому Qdrant замість NumPy файлів?
      - Персистентність між рестартами без локальних файлів
      - Cloud-hosted — працює на будь-якому сервері
      - Вбудований vector search — не треба рахувати cosine вручну
    """

    def __init__(self):
        self._client = _get_client()
        self._ensure_collection()
        self._evict_expired()
        count = self._client.count(QDRANT_CACHE_COLLECTION).count
        print(f"[Cache] Qdrant cache готовий. Записів: {count}")

    def _ensure_collection(self):
        """Створюємо колекцію і індекс для TTL фільтрації."""
        from qdrant_client.models import PayloadSchemaType
        
        collections = [c.name for c in self._client.get_collections().collections]
        if QDRANT_CACHE_COLLECTION not in collections:
            self._client.create_collection(
                collection_name=QDRANT_CACHE_COLLECTION,
                vectors_config=VectorParams(
                    size=VECTOR_DIM,
                    distance=Distance.COSINE,
                ),
            )
            print(f"[Cache] Створено колекцію: {QDRANT_CACHE_COLLECTION}")

        # індекс для фільтрації по created_at (потрібен для Range filter)
        try:
            self._client.create_payload_index(
                collection_name=QDRANT_CACHE_COLLECTION,
                field_name="created_at",
                field_schema=PayloadSchemaType.FLOAT,
            )
        except Exception:
            pass  # індекс вже існує

    def _evict_expired(self):
        """
        Видаляємо записи старші за TTL.
        Qdrant не має вбудованого TTL — фільтруємо по created_at.
        """
        cutoff = time.time() - CACHE_TTL_SECONDS
        try:
            self._client.delete(
                collection_name=QDRANT_CACHE_COLLECTION,
                points_selector=Filter(
                    must=[
                        FieldCondition(
                            key="created_at",
                            range=Range(lt=cutoff),
                        )
                    ]
                ),
            )
        except Exception as e:
            print(f"[Cache] Eviction error: {e}")

    @property
    def _entries(self) -> list:
        """Для сумісності з /health endpoint."""
        return [None] * self._client.count(QDRANT_CACHE_COLLECTION).count

    def lookup(self, query_vec: np.ndarray) -> dict | None:
        """
        Шукаємо схожий запит в кеші.
        Фільтруємо тільки свіжі записи (TTL).
        """
        cutoff = time.time() - CACHE_TTL_SECONDS
        try:
            results = self._client.query_points(
                collection_name=QDRANT_CACHE_COLLECTION,
                query=query_vec.tolist(),
                limit=1,
                query_filter=Filter(
                    must=[
                        FieldCondition(
                            key="created_at",
                            range=Range(gte=cutoff),
                        )
                    ]
                ),
            ).points
        except Exception as e:
            print(f"[Cache] Lookup error: {e}")
            return None

        if not results:
            print(f"[Cache] MISS")
            return None

        best = results[0]
        best_score = best.score
        print(f"[Cache] Best similarity: {best_score:.3f} (threshold={CACHE_SIMILARITY_THRESHOLD})")

        if best_score >= CACHE_SIMILARITY_THRESHOLD:
            print(f"[Cache] HIT! Query: '{best.payload['query'][:50]}...'")
            return best.payload

        print(f"[Cache] MISS")
        return None

    def store(self, query_vec: np.ndarray, query: str,
            response: str, sources: list[str], model: str):
        """Зберігаємо новий запис в кеш після успішної LLM відповіді."""
        try:
            point = PointStruct(
                id=str(uuid.uuid4()),
                vector=query_vec.tolist(),
                payload={
                    "query": query,
                    "response": response,
                    "sources": sources,
                    "model": model,
                    "created_at": time.time(),
                },
            )
            self._client.upsert(
                collection_name=QDRANT_CACHE_COLLECTION,
                points=[point],
            )
            count = self._client.count(QDRANT_CACHE_COLLECTION).count
            print(f"[Cache] Збережено. Всього в кеші: {count}")
        except Exception as e:
            print(f"[Cache] Store error: {e}")
            # Спробуємо відновити колекцію
            try:
                self._ensure_collection()
            except Exception:
                pass


_cache: SemanticCache | None = None


def get_semantic_cache() -> SemanticCache:
    global _cache
    if _cache is None:
        _cache = SemanticCache()
    return _cache