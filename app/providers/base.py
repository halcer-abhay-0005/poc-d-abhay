from typing import Protocol

EMBEDDING_DIMENSIONS = 768


class EmbeddingProviderError(Exception):
    pass


class EmbeddingProvider(Protocol):
    model_name: str

    async def embed(self, texts: list[str]) -> list[list[float]]: ...


def validate_embeddings(vectors: list[list[float]], expected_count: int) -> list[list[float]]:
    if len(vectors) != expected_count:
        raise EmbeddingProviderError(
            f"Embedding provider returned {len(vectors)} vectors for {expected_count} inputs."
        )
    for vector in vectors:
        if len(vector) != EMBEDDING_DIMENSIONS:
            raise EmbeddingProviderError(
                f"Embedding provider returned {len(vector)} dimensions, expected {EMBEDDING_DIMENSIONS}."
            )
    return vectors
