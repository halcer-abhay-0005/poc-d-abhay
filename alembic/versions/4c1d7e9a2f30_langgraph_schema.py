"""langgraph checkpoint schema

Revision ID: 4c1d7e9a2f30
Revises: 9b2f0c7a1d10
Create Date: 2026-12-29 12:10:00
"""
from typing import Sequence, Union

from alembic import op

revision: str = "4c1d7e9a2f30"
down_revision: Union[str, None] = "9b2f0c7a1d10"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute("CREATE SCHEMA IF NOT EXISTS langgraph")
    op.execute("GRANT USAGE, CREATE ON SCHEMA langgraph TO app_worker")


def downgrade() -> None:
    op.execute("DROP SCHEMA IF EXISTS langgraph CASCADE")
