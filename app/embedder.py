# app/embedder.py
import os
import pickle
import numpy as np
from pathlib import Path
from abc import ABC, abstractmethod

CACHE_DIR = Path(__file__).parent.parent / "cache"
CACHE_DIR.mkdir(exist_ok=True)


class BaseEmbedder(ABC):
    @abstractmethod
    def embed(self, texts: list[str]) -> np.ndarray:
        pass

    def embed_one(self, text: str) -> np.ndarray:
        return self.embed([text])[0]

    @property
    @abstractmethod
    def dimension(self) -> int:
        pass


class SentenceTransformerEmbedder(BaseEmbedder):
    def __init__(self, model_name: str = "all-MiniLM-L6-v2"):
        from sentence_transformers import SentenceTransformer
        print(f"[Embedder] Loading: {model_name}")
        self._model = SentenceTransformer(model_name)
        self._dim = self._model.get_embedding_dimension()
        print(f"[Embedder] Ready. dim={self._dim}")

    def embed(self, texts: list[str]) -> np.ndarray:
        vecs = self._model.encode(texts, convert_to_numpy=True, show_progress_bar=False)
        norms = np.linalg.norm(vecs, axis=1, keepdims=True)
        return (vecs / np.maximum(norms, 1e-9)).astype(np.float32)

    @property
    def dimension(self) -> int:
        return self._dim


def get_embedder() -> BaseEmbedder:
    model = os.getenv("EMBEDDING_MODEL", "all-MiniLM-L6-v2")
    return SentenceTransformerEmbedder(model_name=model)