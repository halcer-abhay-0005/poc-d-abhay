"""Deterministic guards applied to model drafts before they become findings."""

import re

STRONG_NEGATIVE_COMPLIANCE_TERMS = (
    "not compliant",
    "non-compliant",
    "does not comply",
    "fails to comply",
    "not satisfy",
    "not acceptable",
    "unacceptable",
    "does not meet",
    "not met",
)

POSITIVE_COMPLIANCE_PATTERNS = (
    r"\bcomplies\b",
    r"\bis compliant\b",
    r"\bclause complies\b",
    r"\bsatisfies the preferred\b",
    r"\bsatisfies the rule\b",
    r"\bmeets the preferred\b",
    r"\bmeets the rule\b",
    r"\bacceptable under the rule\b",
    r"\bwording does not (?:exactly )?match\b",
    r"\bwording differs\b",
    r"\bdifferent wording\b",
    r"\bdoes not match the preferred wording\b",
    r"\bno violation\b",
    r"\bacceptable\b",
    r"\bcompliant with\b",
    r"\bcomplies with\b",
    r"\bmore verbose\b",
    r"\baligns with the preferred\b",
    r"\bpreferred wording\b",
    r"\bnot clearly defined\b",
    r"\bimplicitly\b",
    r"\bby not stating\b",
)

NEGATED_QUOTE = re.compile(r"\b(?:shall|may|will|does|do)\s+not\b", re.IGNORECASE)
ALLOWANCE_REASON = re.compile(r"\b(?:allows?|permits?|entitles?)\b", re.IGNORECASE)


def draft_reason_indicates_compliance(reason: str, quote: str | None = None) -> bool:
    """Return True when the draft is self-contradictory or only a wording difference."""
    normalized = " ".join(reason.lower().split())
    if any(term in normalized for term in STRONG_NEGATIVE_COMPLIANCE_TERMS):
        return False
    if any(re.search(pattern, normalized) for pattern in POSITIVE_COMPLIANCE_PATTERNS):
        return True
    if quote:
        normalized_quote = " ".join(quote.lower().split())
        # Model says the clause allows something, but the quoted evidence says it does not.
        if (
            NEGATED_QUOTE.search(normalized_quote)
            and ALLOWANCE_REASON.search(normalized)
            and any(term in normalized for term in ("reuse", "sell", "disclose", "share"))
        ):
            return True
        # Model claims a fee exists while quoting text that says no fee applies.
        if "termination fee" in normalized and "without any termination fee" in normalized_quote:
            return True
    return False
