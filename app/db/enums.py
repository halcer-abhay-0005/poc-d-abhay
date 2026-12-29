from enum import StrEnum


class UserRole(StrEnum):
    admin = "admin"
    reviewer = "reviewer"


class ContractStatus(StrEnum):
    uploaded = "uploaded"
    in_review = "in_review"
    review_complete = "review_complete"


class RunStatus(StrEnum):
    queued = "queued"
    running = "running"
    awaiting_review = "awaiting_review"
    building_report = "building_report"
    completed = "completed"
    failed = "failed"
    cancelled = "cancelled"


ACTIVE_RUN_STATUSES = (
    RunStatus.queued.value,
    RunStatus.running.value,
    RunStatus.awaiting_review.value,
    RunStatus.building_report.value,
)


class RiskLevel(StrEnum):
    low = "low"
    medium = "medium"
    high = "high"
    critical = "critical"
    unknown = "unknown"


DECISION_RISK_LEVELS = (
    RiskLevel.low.value,
    RiskLevel.medium.value,
    RiskLevel.high.value,
    RiskLevel.critical.value,
)


class FindingType(StrEnum):
    clause_risk = "clause_risk"
    missing_clause = "missing_clause"


class DecisionAction(StrEnum):
    accept = "accept"
    reject = "reject"
    edit = "edit"
