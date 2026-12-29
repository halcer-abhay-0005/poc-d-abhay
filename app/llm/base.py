from dataclasses import dataclass

from app.llm.schemas import (
    AssessmentDraft,
    ClauseClassificationItem,
    ClauseInput,
    RuleInput,
)


class LLMProviderError(Exception):
    pass


@dataclass
class Usage:
    model: str
    prompt_tokens: int = 0
    completion_tokens: int = 0
    latency_ms: int = 0


@dataclass
class ClassificationResult:
    classifications: list[ClauseClassificationItem]
    usage: Usage


@dataclass
class AssessmentResult:
    drafts: list[AssessmentDraft]
    usage: Usage


class LLMProvider:
    model_name: str

    async def classify_batch(
        self, clauses: list[ClauseInput], clause_types: list[str]
    ) -> ClassificationResult:
        raise NotImplementedError

    async def assess_clause(self, clause: ClauseInput, rules: list[RuleInput]) -> AssessmentResult:
        raise NotImplementedError
