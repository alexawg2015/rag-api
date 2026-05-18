# app/vector_store.py
import os
import numpy as np
from qdrant_client import QdrantClient
from qdrant_client.models import (
    Distance, VectorParams, PointStruct, Filter,
    FieldCondition, MatchValue
)
from app.config import (
    QDRANT_URL, QDRANT_API_KEY,
    QDRANT_CHUNKS_COLLECTION, VECTOR_DIM
)


def _get_client() -> QdrantClient:
    """Створюємо Qdrant клієнт. Singleton не потрібен — клієнт легкий."""
    return QdrantClient(url=QDRANT_URL, api_key=QDRANT_API_KEY)


class VectorStore:
    """
    Vector store на базі Qdrant Cloud.

    Колекція: chunks
    Кожен point = один chunk документу:
      - vector: embedding 384d
      - payload: {id, text}

    Чому Qdrant замість NumPy?
      - Персистентність між рестартами без файлів
      - Масштабується на мільйони chunks
      - Вбудований vector search з фільтрами
      - Cloud-hosted — не залежить від локального диску
    """

    def __init__(self):
        self._client = _get_client()
        self._ensure_collection()
        count = self._client.count(QDRANT_CHUNKS_COLLECTION).count
        print(f"[VectorStore] Qdrant готовий. Chunks: {count}")

    def _ensure_collection(self):
        """Створюємо колекцію якщо не існує."""
        collections = [c.name for c in self._client.get_collections().collections]
        if QDRANT_CHUNKS_COLLECTION not in collections:
            self._client.create_collection(
                collection_name=QDRANT_CHUNKS_COLLECTION,
                vectors_config=VectorParams(
                    size=VECTOR_DIM,
                    distance=Distance.COSINE,
                ),
            )
            print(f"[VectorStore] Створено колекцію: {QDRANT_CHUNKS_COLLECTION}")

    @property
    def is_ready(self) -> bool:
        count = self._client.count(QDRANT_CHUNKS_COLLECTION).count
        return count > 0

    @property
    def _chunks(self) -> list:
        """Для сумісності з /health endpoint."""
        return [None] * self._client.count(QDRANT_CHUNKS_COLLECTION).count

    def add(self, embeddings: np.ndarray, chunks: list[dict]) -> None:
        """Зберігаємо chunks в Qdrant. Спочатку очищаємо колекцію."""
        # Видаляємо старі дані
        self._client.delete_collection(QDRANT_CHUNKS_COLLECTION)
        self._ensure_collection()

        # Додаємо нові points
        points = [
            PointStruct(
                id=i,
                vector=embeddings[i].tolist(),
                payload={"chunk_id": chunks[i]["id"], "text": chunks[i]["text"]},
            )
            for i in range(len(chunks))
        ]
        self._client.upsert(
            collection_name=QDRANT_CHUNKS_COLLECTION,
            points=points,
        )
        print(f"[VectorStore] Збережено {len(chunks)} chunks в Qdrant")

    def search(self, query_vec: np.ndarray, top_k: int = 3) -> list[dict]:
        """
        Шукаємо top_k найближчих chunks за cosine similarity.
        Qdrant повертає results відсортовані за score DESC.
        """
        if not self.is_ready:
            raise RuntimeError("VectorStore порожній. Запусти scripts/index.py")

        results = self._client.query_points(
            collection_name=QDRANT_CHUNKS_COLLECTION,
            query=query_vec.tolist(),
            limit=top_k,
        ).points

        return [
            {
                "chunk": {"id": r.payload["chunk_id"], "text": r.payload["text"]},
                "score": r.score,
            }
            for r in results
        ]


_store: VectorStore | None = None


def get_vector_store() -> VectorStore:
    global _store
    if _store is None:
        _store = VectorStore()
    return _store