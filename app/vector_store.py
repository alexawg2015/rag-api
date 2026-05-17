# app/vector_store.py
import json
import numpy as np
from pathlib import Path

CACHE_DIR = Path(__file__).parent.parent / "cache"


class VectorStore:
    INDEX_FILE = CACHE_DIR / "vectors.npy"
    CHUNKS_FILE = CACHE_DIR / "chunks.json"

    def __init__(self):
        self._vectors: np.ndarray | None = None
        self._chunks: list[dict] = []

        if self.INDEX_FILE.exists() and self.CHUNKS_FILE.exists():
            self._vectors = np.load(str(self.INDEX_FILE))
            with open(self.CHUNKS_FILE, encoding="utf-8") as f:
                self._chunks = json.load(f)
            print(f"[VectorStore] Loaded: {len(self._chunks)} chunks, dim={self._vectors.shape[1]}")

    @property
    def is_ready(self) -> bool:
        return self._vectors is not None and len(self._chunks) > 0

    def add(self, embeddings: np.ndarray, chunks: list[dict]) -> None:
        self._vectors = embeddings.astype(np.float32)
        self._chunks = chunks
        np.save(str(self.INDEX_FILE), self._vectors)
        with open(self.CHUNKS_FILE, "w", encoding="utf-8") as f:
            json.dump(chunks, f, ensure_ascii=False, indent=2)
        print(f"[VectorStore] Saved: {len(chunks)} chunks")

    def search(self, query_vec: np.ndarray, top_k: int = 3) -> list[dict]:
        if not self.is_ready:
            raise RuntimeError("VectorStore is empty. Run scripts/index.py first.")

        scores = self._vectors @ query_vec.astype(np.float32)
        top_indices = np.argsort(scores)[::-1][:top_k]

        return [
            {"chunk": self._chunks[i], "score": float(scores[i])}
            for i in top_indices
            if scores[i] > 0
        ]


_store: VectorStore | None = None

def get_vector_store() -> VectorStore:
    global _store
    if _store is None:
        _store = VectorStore()
    return _store