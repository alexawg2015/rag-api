import sys
sys.path.insert(0, '.')
from app.embedder import get_embedder
import numpy as np

e = get_embedder()
v1 = e.embed_one("What is a B-tree index?")
v2 = e.embed_one("Explain B-tree index in PostgreSQL")
v3 = e.embed_one("What is BRIN index?")
v4 = e.embed_one("How to deploy with Docker?")
v5 = e.embed_one("What types of indexes does PostgreSQL support?")

print(f"B-tree vs Explain B-tree:     {float(v1 @ v2):.3f}")
print(f"B-tree vs BRIN:               {float(v1 @ v3):.3f}")
print(f"B-tree vs Docker:             {float(v1 @ v4):.3f}")
print(f"B-tree vs index types:        {float(v1 @ v5):.3f}")