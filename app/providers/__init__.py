from app.config import Settings
from app.providers.base import EmbeddingProvider
from app.providers.fake import FakeEmbeddingProvider
from app.providers.ollama import OllamaEmbeddingProvider


def build_embedding_provider(settings: Settings) -> EmbeddingProvider:
    if settings.embedding_provider == "fake":
        return FakeEmbeddingProvider()
    return OllamaEmbeddingProvider(settings.ollama_base_url, settings.ollama_embed_model)


def rule_embedding_text(
    *,
    title: str,
    clause_type: str,
    preferred_wording: str,
    unacceptable_wording: str,
    guidance: str | None,
) -> str:
    parts = [
        f"Title: {title}",
        f"Clause type: {clause_type}",
        f"Preferred wording: {preferred_wording}",
        f"Unacceptable wording: {unacceptable_wording}",
    ]
    if guidance:
        parts.append(f"Guidance: {guidance}")
    return "\n".join(parts)
