# app/semantic_cache.py
import json
import time
import numpy as np
from pathlib import Path
from app.config import CACHE_SIMILARITY_THRESHOLD, CACHE_TTL_SECONDS

CACHE_DIR = Path(__file__).parent.parent / "cache"
CACHE_DIR.mkdir(exist_ok=True)

class SemanticCache:
    """
    In-memory semantic cache з персистентністю на диск.

    Структура запису:
      {
        "query": "original query text",
        "response": "full LLM response",
        "sources": ["chunk_001", "chunk_002"],
        "model": "google/gemma-4-31b-it:free",
        "created_at": 1234567890.0
      }

    Вектори зберігаються окремо як numpy матриця [N, dim].
    При lookup — матричне множення дає cosine similarity для всіх записів одразу.
    """

    VECTORS_FILE = CACHE_DIR / "cache_vectors.npy"
    ENTRIES_FILE = CACHE_DIR / "cache_entries.json"

    def __init__(self):
        self._vectors: np.ndarray | None = None  # [N, dim]
        self._entries: list[dict] = []
        self._load()

    def _load(self):
        """Завантажуємо кеш з диску при старті."""
        if self.VECTORS_FILE.exists() and self.ENTRIES_FILE.exists():
            self._vectors = np.load(str(self.VECTORS_FILE))
            with open(self.ENTRIES_FILE, encoding="utf-8") as f:
                self._entries = json.load(f)
            self._evict_expired()
            print(f"[Cache] Завантажено {len(self._entries)} записів")
        else:
            print("[Cache] Порожній кеш")

    def _save(self):
        """Зберігаємо кеш на диск після кожного запису."""
        if self._vectors is not None and len(self._entries) > 0:
            np.save(str(self.VECTORS_FILE), self._vectors)
            with open(self.ENTRIES_FILE, "w", encoding="utf-8") as f:
                json.dump(self._entries, f, ensure_ascii=False, indent=2)

    def _evict_expired(self):
        """
        Видаляємо записи старші за TTL при завантаженні.
        TTL береться з config.py — централізоване управління.
        """
        now = time.time()
        valid_indices = [
            i for i, e in enumerate(self._entries)
            if now - e["created_at"] < CACHE_TTL_SECONDS
        ]

        if len(valid_indices) < len(self._entries):
            expired = len(self._entries) - len(valid_indices)
            print(f"[Cache] Видалено {expired} застарілих записів")
            self._entries = [self._entries[i] for i in valid_indices]
            if self._vectors is not None and len(valid_indices) > 0:
                self._vectors = self._vectors[valid_indices]
            elif len(valid_indices) == 0:
                self._vectors = None

    def lookup(self, query_vec: np.ndarray) -> dict | None:
        """
        Шукаємо схожий запит в кеші.

        query_vec: нормалізований вектор [dim]
        Повертає entry якщо similarity > CACHE_SIMILARITY_THRESHOLD, інакше None.

        Математика: scores = vectors @ query_vec = cosine similarity
        для нормалізованих векторів (dot product = cos(θ)).
        """
        if self._vectors is None or len(self._entries) == 0:
            return None

        scores = self._vectors @ query_vec.astype(np.float32)
        best_idx = int(np.argmax(scores))
        best_score = float(scores[best_idx])

        print(f"[Cache] Best similarity: {best_score:.3f} (threshold={CACHE_SIMILARITY_THRESHOLD})")

        if best_score >= CACHE_SIMILARITY_THRESHOLD:
            print(f"[Cache] HIT! Query: '{self._entries[best_idx]['query'][:50]}...'")
            return self._entries[best_idx]

        print(f"[Cache] MISS")
        return None

    def store(self, query_vec: np.ndarray, query: str,
              response: str, sources: list[str], model: str):
        """
        Зберігаємо новий запис в кеш після успішної LLM відповіді.
        created_at використовується для TTL eviction при наступному завантаженні.
        """
        entry = {
            "query": query,
            "response": response,
            "sources": sources,
            "model": model,
            "created_at": time.time(),
        }
        self._entries.append(entry)

        vec = query_vec.astype(np.float32).reshape(1, -1)
        if self._vectors is None:
            self._vectors = vec
        else:
            self._vectors = np.vstack([self._vectors, vec])

        self._save()
        print(f"[Cache] Збережено. Всього в кеші: {len(self._entries)}")


_cache: SemanticCache | None = None


def get_semantic_cache() -> SemanticCache:
    global _cache
    if _cache is None:
        _cache = SemanticCache()
    return _cache