# scripts/index.py
import sys
import json
import pickle
import hashlib
import time
from pathlib import Path

import numpy as np

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT))

from app.embedder import get_embedder
from app.vector_store import VectorStore

DATA_DIR = ROOT / "data"
CACHE_DIR = ROOT / "cache"
CACHE_DIR.mkdir(exist_ok=True)

CHUNK_SIZE = 500
OVERLAP = 50
EMBEDDINGS_CACHE = CACHE_DIR / "embeddings_cache.pkl"


def read_document(path: Path) -> str:
    print(f"Reading: {path.name}")
    text = path.read_text(encoding="utf-8")
    # Прибираємо Windows line endings
    text = text.replace('\r\n', '\n').replace('\r', '\n')
    print(f"  {len(text)} chars / ~{len(text.split())} words")
    return text


def chunk_text(text: str) -> list[dict]:
    chunks = []
    start = 0

    while start < len(text):
        end = start + CHUNK_SIZE
        chunk = text[start:end].strip()
        if chunk:
            chunks.append({
                "id": f"chunk_{len(chunks):03d}",
                "text": chunk,
            })
        start = end - OVERLAP

    print(f"Chunks: {len(chunks)}")
    return chunks


def get_cache_key(chunks: list[dict]) -> str:
    content = json.dumps([c["text"] for c in chunks])
    return hashlib.md5(content.encode()).hexdigest()


def embed_with_cache(chunks: list[dict], embedder) -> np.ndarray:
    cache_key = get_cache_key(chunks)

    if EMBEDDINGS_CACHE.exists():
        with open(EMBEDDINGS_CACHE, "rb") as f:
            cached = pickle.load(f)
        if cached.get("key") == cache_key:
            print("Embeddings from cache")
            return np.array(cached["embeddings"], dtype=np.float32)
        print("Cache invalidated -> recomputing")

    texts = [c["text"] for c in chunks]
    print(f"Computing embeddings for {len(texts)} chunks...")
    t0 = time.time()
    embeddings = embedder.embed(texts)
    print(f"Done in {time.time() - t0:.2f}s")

    with open(EMBEDDINGS_CACHE, "wb") as f:
        pickle.dump({"key": cache_key, "embeddings": embeddings.tolist()}, f)

    return embeddings


def main():
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("--force-reembed", action="store_true")
    args = parser.parse_args()

    # Якщо force-reembed — видаляємо кеш embeddings
    if args.force_reembed and EMBEDDINGS_CACHE.exists():
        EMBEDDINGS_CACHE.unlink()
        print("Embeddings cache cleared")

    text = read_document(DATA_DIR / "source.md")
    chunks = chunk_text(text)
    embedder = get_embedder()
    embeddings = embed_with_cache(chunks, embedder)

    store = VectorStore()
    store.add(embeddings, chunks)

    print("\nTest search:")
    q_vec = embedder.embed_one("How do indexes work in PostgreSQL?")
    results = store.search(q_vec, top_k=3)
    for r in results:
        print(f"  [{r['chunk']['id']}] score={r['score']:.3f} | {r['chunk']['text'][:60]}...")


if __name__ == "__main__":
    main()