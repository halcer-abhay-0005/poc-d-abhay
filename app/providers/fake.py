import hashlib
import math
import random

from app.providers.base import EMBEDDING_DIMENSIONS, validate_embeddings


class FakeEmbeddingProvider:
    """Deterministic local provider for tests: same text -> same unit vector."""

    def __init__(self, model: str = "fake-embedding-768") -> None:
        self.model_name = model
        self.calls: list[list[str]] = []

    async def embed(self, texts: list[str]) -> list[list[float]]:
        self.calls.append(list(texts))
        vectors: list[list[float]] = []
        for text in texts:
            seed = int.from_bytes(hashlib.sha256(text.encode("utf-8")).digest()[:8], "big")
            rng = random.Random(seed)
            vector = [rng.uniform(-1.0, 1.0) for _ in range(EMBEDDING_DIMENSIONS)]
            norm = math.sqrt(sum(v * v for v in vector)) or 1.0
            vectors.append([v / norm for v in vector])
        return validate_embeddings(vectors, len(texts))
