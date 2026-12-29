import asyncio

from langchain_ollama import OllamaEmbeddings

from app.providers.base import EmbeddingProviderError, validate_embeddings


class OllamaEmbeddingProvider:
    def __init__(self, base_url: str, model: str) -> None:
        self.model_name = model
        self._embeddings = OllamaEmbeddings(base_url=base_url, model=model)

    async def embed(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            return []
        try:
            vectors = await asyncio.to_thread(self._embeddings.embed_documents, texts)
        except Exception as exc:  # provider/network failure is surfaced as a stable error
            raise EmbeddingProviderError("Embedding provider is unavailable.") from exc
        return validate_embeddings(vectors, len(texts))
