import time

from langchain_ollama import ChatOllama

from app.llm.base import (
    AssessmentResult,
    ClassificationResult,
    LLMProviderError,
    Usage,
)
from app.llm.prompts import (
    ASSESSMENT_PROMPT_VERSION,
    CLASSIFICATION_PROMPT_VERSION,
    assessment_prompt,
    classification_prompt,
    format_clauses_for_prompt,
    format_rules_for_prompt,
)
from app.llm.schemas import (
    ClauseAssessment,
    ClauseClassificationBatch,
    ClauseInput,
    RuleInput,
)


def _usage_from_raw(usage: Usage, raw: object) -> Usage:
    if raw is None:
        return usage
    meta = getattr(raw, "usage_metadata", None) or {}
    response_meta = getattr(raw, "response_metadata", None) or {}
    prompt_tokens = meta.get("input_tokens") or response_meta.get("prompt_eval_count") or 0
    completion_tokens = meta.get("output_tokens") or response_meta.get("eval_count") or 0
    return Usage(
        model=usage.model,
        prompt_tokens=int(prompt_tokens),
        completion_tokens=int(completion_tokens),
        latency_ms=usage.latency_ms,
    )


class OllamaLLMProvider:
    def __init__(self, base_url: str, model: str) -> None:
        self.model_name = model
        self._chat = ChatOllama(
            model=model,
            base_url=base_url,
            temperature=0.1,
            reasoning=False,
            num_ctx=8192,
        )

    async def _structured(self, messages: list, schema: type) -> tuple[object, Usage]:
        structured = self._chat.with_structured_output(schema, include_raw=True)
        started = time.perf_counter()
        try:
            result = await structured.ainvoke(messages)
        except Exception as exc:
            raise LLMProviderError("Model call failed.") from exc
        latency_ms = int((time.perf_counter() - started) * 1000)
        if not isinstance(result, dict) or result.get("parsed") is None:
            raise LLMProviderError("Model returned malformed structured output.")
        usage = Usage(model=self.model_name, latency_ms=latency_ms)
        return result["parsed"], _usage_from_raw(usage, result.get("raw"))

    async def classify_batch(
        self, clauses: list[ClauseInput], clause_types: list[str]
    ) -> ClassificationResult:
        messages = await classification_prompt.aformat_messages(
            clause_types=", ".join(clause_types),
            evidence=format_clauses_for_prompt(clauses),
        )
        parsed, usage = await self._structured(messages, ClauseClassificationBatch)
        assert isinstance(parsed, ClauseClassificationBatch)
        expected = {clause.clause_id for clause in clauses}
        seen: set[str] = set()
        for item in parsed.classifications:
            if item.clause_id not in expected:
                raise LLMProviderError("Model returned an unknown clause_id.")
            if item.clause_type not in clause_types:
                raise LLMProviderError("Model returned an unknown clause_type.")
            if item.clause_id in seen:
                raise LLMProviderError("Model returned a duplicate clause_id.")
            seen.add(item.clause_id)
        if seen != expected:
            raise LLMProviderError("Model did not classify every clause.")
        return ClassificationResult(classifications=parsed.classifications, usage=usage)

    async def assess_clause(self, clause: ClauseInput, rules: list[RuleInput]) -> AssessmentResult:
        messages = await assessment_prompt.aformat_messages(
            clause_id=clause.clause_id,
            section=clause.section_label or "",
            clause_text=clause.text,
            rules_text=format_rules_for_prompt(rules),
        )
        parsed, usage = await self._structured(messages, ClauseAssessment)
        assert isinstance(parsed, ClauseAssessment)
        allowed = {rule.rule_id for rule in rules}
        for draft in parsed.findings:
            if draft.rule_id not in allowed:
                raise LLMProviderError("Model cited a rule outside the candidate set.")
        return AssessmentResult(drafts=parsed.findings, usage=usage)


__all__ = [
    "ASSESSMENT_PROMPT_VERSION",
    "CLASSIFICATION_PROMPT_VERSION",
    "OllamaLLMProvider",
]
