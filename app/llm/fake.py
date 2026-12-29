"""Deterministic model provider for tests and offline pipeline checks."""

from collections.abc import Callable

from app.llm.base import (
    AssessmentResult,
    ClassificationResult,
    LLMProviderError,
    Usage,
)
from app.llm.schemas import (
    AssessmentDraft,
    ClauseClassificationItem,
    ClauseInput,
    RuleInput,
)

VALID_TYPES = (
    "liability_cap",
    "payment_terms",
    "termination",
    "confidentiality",
    "data_protection",
    "renewal",
    "other",
)

TRIGGERS: dict[str, list[str]] = {
    "Minimum liability cap": ["capped at one month of fees"],
    "Liability carve-outs": ["no carve-outs from this liability cap"],
    "Indemnity cap": ["without any cap"],
    "Payment terms": ["within fifteen (15) days", "prepay the first year of fees"],
    "Late-payment interest": ["3% per month compounded monthly"],
    "Invoice disputes": ["no right to dispute invoices"],
    "Termination for convenience": ["may not terminate for convenience"],
    "Termination for cause and cure": ["without a cure period"],
    "Refund of prepaid fees": ["non-refundable in all cases"],
    "Confidentiality obligations": ["may disclose Customer information freely"],
    "Return or destruction": ["no obligation to return or destroy"],
    "Data protection and security": ["may sell or reuse personal data"],
    "Data breach notification": ["within 15 days of discovering"],
    "Auto-renewal notice": ["no opt-out notice right"],
    "Renewal price cap": ["increase without limit"],
}

HEADING_KEYWORDS: list[tuple[str, str]] = [
    ("liability", "liability_cap"),
    ("payment", "payment_terms"),
    ("termination", "termination"),
    ("confidential", "confidentiality"),
    ("data protection", "data_protection"),
    ("renewal", "renewal"),
]

ClassifierHook = Callable[[list[ClauseInput], list[str]], list[ClauseClassificationItem]]
AssessorHook = Callable[[ClauseInput, list[RuleInput]], list[AssessmentDraft]]


class FakeLLMProvider:
    model_name = "fake-chat"

    def __init__(
        self,
        classifier: ClassifierHook | None = None,
        assessor: AssessorHook | None = None,
        *,
        fail_assess_times: int = 0,
    ) -> None:
        self.classifier = classifier
        self.assessor = assessor
        self.fail_assess_times = fail_assess_times
        self.classify_calls = 0
        self.assess_calls = 0

    async def classify_batch(
        self, clauses: list[ClauseInput], clause_types: list[str]
    ) -> ClassificationResult:
        self.classify_calls += 1
        if self.classifier is not None:
            items = self.classifier(clauses, clause_types)
            return ClassificationResult(
                classifications=items,
                usage=Usage(model=self.model_name, prompt_tokens=50 * len(clauses)),
            )
        results: list[ClauseClassificationItem] = []
        for clause in clauses:
            first_line = clause.text.split("\n", 1)[0].lower()
            label = (clause.section_label or "").lower()
            clause_type = None
            if "other" in first_line or "other" in label:
                clause_type = "other"
            else:
                haystack = first_line or clause.text.lower()
                for keyword, mapped in HEADING_KEYWORDS:
                    if keyword in haystack:
                        clause_type = mapped
                        break
                if clause_type is None:
                    for keyword, mapped in HEADING_KEYWORDS:
                        if keyword in clause.text.lower() and clause.section_label:
                            clause_type = mapped
                            break
                clause_type = clause_type or "other"
            if clause_type not in clause_types:
                clause_type = "other"
            results.append(
                ClauseClassificationItem(
                    clause_id=clause.clause_id,
                    clause_type=clause_type,
                    confidence=0.95,
                    needs_manual_review=False,
                )
            )
        return ClassificationResult(
            classifications=results,
            usage=Usage(
                model=self.model_name,
                prompt_tokens=60 * len(clauses),
                completion_tokens=10 * len(clauses),
            ),
        )

    async def assess_clause(self, clause: ClauseInput, rules: list[RuleInput]) -> AssessmentResult:
        self.assess_calls += 1
        if self.fail_assess_times > 0:
            self.fail_assess_times -= 1
            raise LLMProviderError("Simulated assessment failure.")
        if self.assessor is not None:
            drafts = self.assessor(clause, rules)
            return AssessmentResult(
                drafts=drafts,
                usage=Usage(model=self.model_name, prompt_tokens=80, completion_tokens=20),
            )
        drafts: list[AssessmentDraft] = []
        for rule in rules:
            for trigger in TRIGGERS.get(rule.title, []):
                if trigger in clause.text:
                    drafts.append(
                        AssessmentDraft(
                            rule_id=rule.rule_id,
                            risk_level=rule.severity,
                            reason=f"Clause conflicts with rule '{rule.title}': {rule.unacceptable_wording}",
                            quote=trigger,
                            suggested_wording=rule.preferred_wording,
                            confidence=0.9,
                            needs_manual_review=False,
                        )
                    )
                    break
        return AssessmentResult(
            drafts=drafts,
            usage=Usage(
                model=self.model_name, prompt_tokens=80, completion_tokens=20 * max(1, len(drafts))
            ),
        )


__all__ = ["FakeLLMProvider", "VALID_TYPES", "TRIGGERS"]
