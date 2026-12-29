"""allow assigned reviewers to start reviews

Revision ID: 6d3a8b1c4e50
Revises: 4c1d7e9a2f30
Create Date: 2026-12-29 12:25:00
"""
from typing import Sequence, Union

from alembic import op

revision: str = "6d3a8b1c4e50"
down_revision: Union[str, None] = "4c1d7e9a2f30"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute(
        "CREATE POLICY contracts_reviewer_update ON contracts FOR UPDATE TO app_api "
        "USING (app_can_read_contract(id)) WITH CHECK (app_can_read_contract(id))"
    )
    op.execute(
        "CREATE POLICY review_runs_reviewer_insert ON review_runs FOR INSERT TO app_api "
        "WITH CHECK (triggered_by = app_current_user_id() AND app_can_read_contract(contract_id))"
    )
    op.execute(
        "CREATE POLICY review_runs_reviewer_update ON review_runs FOR UPDATE TO app_api "
        "USING (app_can_read_contract(contract_id)) WITH CHECK (app_can_read_contract(contract_id))"
    )
    op.execute(
        "CREATE POLICY run_rule_snapshots_reviewer_insert ON run_rule_snapshots FOR INSERT TO app_api "
        "WITH CHECK (app_can_read_run(run_id))"
    )


def downgrade() -> None:
    op.execute("DROP POLICY IF EXISTS run_rule_snapshots_reviewer_insert ON run_rule_snapshots")
    op.execute("DROP POLICY IF EXISTS review_runs_reviewer_update ON review_runs")
    op.execute("DROP POLICY IF EXISTS review_runs_reviewer_insert ON review_runs")
    op.execute("DROP POLICY IF EXISTS contracts_reviewer_update ON contracts")
