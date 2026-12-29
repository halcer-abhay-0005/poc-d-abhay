"""initial schema

Revision ID: 42daa489fa16
Revises: 
Create Date: 2026-12-29 11:22:17.705774
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql
import pgvector.sqlalchemy

revision: str = '42daa489fa16'
down_revision: Union[str, None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS vector")
    postgresql.ENUM('admin', 'reviewer', name='user_role').create(op.get_bind(), checkfirst=True)
    postgresql.ENUM('uploaded', 'in_review', 'review_complete', name='contract_status').create(op.get_bind(), checkfirst=True)
    postgresql.ENUM('queued', 'running', 'awaiting_review', 'building_report', 'completed', 'failed', 'cancelled', name='run_status').create(op.get_bind(), checkfirst=True)
    postgresql.ENUM('low', 'medium', 'high', 'critical', 'unknown', name='risk_level').create(op.get_bind(), checkfirst=True)
    postgresql.ENUM('clause_risk', 'missing_clause', name='finding_type').create(op.get_bind(), checkfirst=True)
    postgresql.ENUM('accept', 'reject', 'edit', name='decision_action').create(op.get_bind(), checkfirst=True)
    op.create_table('clause_types',
    sa.Column('code', sa.String(length=50), nullable=False),
    sa.Column('label', sa.String(length=100), nullable=False),
    sa.Column('description', sa.Text(), nullable=True),
    sa.Column('sort_order', sa.SmallInteger(), nullable=False),
    sa.PrimaryKeyConstraint('code', name=op.f('pk_clause_types'))
    )
    op.create_table('login_attempts',
    sa.Column('id', sa.BigInteger(), autoincrement=True, nullable=False),
    sa.Column('email_hash', sa.CHAR(length=64), nullable=False),
    sa.Column('ip', postgresql.INET(), nullable=False),
    sa.Column('succeeded', sa.Boolean(), nullable=False),
    sa.Column('attempted_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_login_attempts'))
    )
    op.create_index('ix_login_attempts_email_time', 'login_attempts', ['email_hash', sa.literal_column('attempted_at DESC')], unique=False)
    op.create_index('ix_login_attempts_ip_time', 'login_attempts', ['ip', sa.literal_column('attempted_at DESC')], unique=False)
    op.create_table('users',
    sa.Column('id', sa.UUID(), server_default=sa.text('gen_random_uuid()'), nullable=False),
    sa.Column('email', sa.String(length=320), nullable=False),
    sa.Column('password_hash', sa.Text(), nullable=False),
    sa.Column('full_name', sa.String(length=200), nullable=False),
    sa.Column('role', postgresql.ENUM('admin', 'reviewer', name='user_role', create_type=False), nullable=False),
    sa.Column('is_active', sa.Boolean(), server_default=sa.text('true'), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_users'))
    )
    op.create_index('uq_users_email_lower', 'users', [sa.literal_column('lower(email)')], unique=True)
    op.create_table('contracts',
    sa.Column('id', sa.UUID(), server_default=sa.text('gen_random_uuid()'), nullable=False),
    sa.Column('title', sa.String(length=300), nullable=False),
    sa.Column('vendor_name', sa.String(length=200), nullable=False),
    sa.Column('effective_date', sa.Date(), nullable=True),
    sa.Column('expiry_date', sa.Date(), nullable=True),
    sa.Column('status', postgresql.ENUM('uploaded', 'in_review', 'review_complete', name='contract_status', create_type=False), server_default=sa.text("'uploaded'"), nullable=False),
    sa.Column('created_by', sa.UUID(), nullable=False),
    sa.Column('original_filename', sa.Text(), nullable=False),
    sa.Column('storage_key', sa.Text(), nullable=False),
    sa.Column('canonical_key', sa.Text(), nullable=True),
    sa.Column('mime_type', sa.String(length=100), nullable=False),
    sa.Column('size_bytes', sa.BigInteger(), nullable=False),
    sa.Column('sha256', sa.CHAR(length=64), nullable=False),
    sa.Column('page_count', sa.Integer(), nullable=True),
    sa.Column('deleted_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint('effective_date IS NULL OR expiry_date IS NULL OR effective_date <= expiry_date', name=op.f('ck_contracts_date_order')),
    sa.CheckConstraint('page_count IS NULL OR page_count > 0', name=op.f('ck_contracts_page_count_positive')),
    sa.CheckConstraint('size_bytes > 0', name=op.f('ck_contracts_size_positive')),
    sa.ForeignKeyConstraint(['created_by'], ['users.id'], name=op.f('fk_contracts_created_by_users'), ondelete='RESTRICT'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_contracts')),
    sa.UniqueConstraint('canonical_key', name=op.f('uq_contracts_canonical_key')),
    sa.UniqueConstraint('storage_key', name=op.f('uq_contracts_storage_key'))
    )
    op.create_index('ix_contracts_active', 'contracts', [sa.literal_column('created_at DESC'), sa.literal_column('id DESC')], unique=False, postgresql_where=sa.text('deleted_at IS NULL'))
    op.create_index('ix_contracts_created_by', 'contracts', ['created_by'], unique=False)
    op.create_table('rules',
    sa.Column('id', sa.UUID(), server_default=sa.text('gen_random_uuid()'), nullable=False),
    sa.Column('created_by', sa.UUID(), nullable=False),
    sa.Column('current_version_id', sa.UUID(), nullable=True),
    sa.Column('is_active', sa.Boolean(), server_default=sa.text('true'), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.ForeignKeyConstraint(['created_by'], ['users.id'], name=op.f('fk_rules_created_by_users'), ondelete='RESTRICT'),
    sa.ForeignKeyConstraint(['current_version_id'], ['rule_versions.id'], name='fk_rules_current_version_id_rule_versions', ondelete='RESTRICT', use_alter=True),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_rules'))
    )
    op.create_index('ix_rules_active', 'rules', ['is_active'], unique=False, postgresql_where=sa.text('is_active = true'))
    op.create_table('assignments',
    sa.Column('contract_id', sa.UUID(), nullable=False),
    sa.Column('reviewer_id', sa.UUID(), nullable=False),
    sa.Column('assigned_by', sa.UUID(), nullable=False),
    sa.Column('assigned_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.ForeignKeyConstraint(['assigned_by'], ['users.id'], name=op.f('fk_assignments_assigned_by_users'), ondelete='RESTRICT'),
    sa.ForeignKeyConstraint(['contract_id'], ['contracts.id'], name=op.f('fk_assignments_contract_id_contracts'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['reviewer_id'], ['users.id'], name=op.f('fk_assignments_reviewer_id_users'), ondelete='RESTRICT'),
    sa.PrimaryKeyConstraint('contract_id', 'reviewer_id', name=op.f('pk_assignments'))
    )
    op.create_index('ix_assignments_reviewer_contract', 'assignments', ['reviewer_id', 'contract_id'], unique=False)
    op.create_table('clauses',
    sa.Column('id', sa.UUID(), server_default=sa.text('gen_random_uuid()'), nullable=False),
    sa.Column('contract_id', sa.UUID(), nullable=False),
    sa.Column('clause_index', sa.Integer(), nullable=False),
    sa.Column('section_label', sa.String(length=300), nullable=True),
    sa.Column('text', sa.Text(), nullable=False),
    sa.Column('page_start', sa.Integer(), nullable=False),
    sa.Column('page_end', sa.Integer(), nullable=False),
    sa.Column('char_start', sa.Integer(), nullable=False),
    sa.Column('char_end', sa.Integer(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint('char_end > char_start', name=op.f('ck_clauses_char_range')),
    sa.CheckConstraint('char_start >= 0', name=op.f('ck_clauses_char_start_non_negative')),
    sa.CheckConstraint('clause_index >= 0', name=op.f('ck_clauses_clause_index_non_negative')),
    sa.CheckConstraint('page_end >= page_start', name=op.f('ck_clauses_page_range')),
    sa.CheckConstraint('page_start >= 1', name=op.f('ck_clauses_page_start_positive')),
    sa.ForeignKeyConstraint(['contract_id'], ['contracts.id'], name=op.f('fk_clauses_contract_id_contracts'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_clauses')),
    sa.UniqueConstraint('contract_id', 'clause_index', name='uq_clauses_contract_index'),
    sa.UniqueConstraint('contract_id', 'id', name='uq_clauses_contract_id_id')
    )
    op.create_index('ix_clauses_contract_id', 'clauses', ['contract_id'], unique=False)
    op.create_table('review_runs',
    sa.Column('id', sa.UUID(), server_default=sa.text('gen_random_uuid()'), nullable=False),
    sa.Column('contract_id', sa.UUID(), nullable=False),
    sa.Column('run_no', sa.Integer(), nullable=False),
    sa.Column('triggered_by', sa.UUID(), nullable=False),
    sa.Column('status', postgresql.ENUM('queued', 'running', 'awaiting_review', 'building_report', 'completed', 'failed', 'cancelled', name='run_status', create_type=False), server_default=sa.text("'queued'"), nullable=False),
    sa.Column('thread_id', sa.Text(), nullable=False),
    sa.Column('graph_version', sa.String(length=50), nullable=False),
    sa.Column('llm_model', sa.String(length=100), nullable=False),
    sa.Column('embedding_model', sa.String(length=100), nullable=False),
    sa.Column('prompt_version', sa.String(length=50), nullable=False),
    sa.Column('resume_requested_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('error_code', sa.String(length=80), nullable=True),
    sa.Column('error_message', sa.Text(), nullable=True),
    sa.Column('started_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('completed_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint('run_no >= 1', name=op.f('ck_review_runs_run_no_positive')),
    sa.ForeignKeyConstraint(['contract_id'], ['contracts.id'], name=op.f('fk_review_runs_contract_id_contracts'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['triggered_by'], ['users.id'], name=op.f('fk_review_runs_triggered_by_users'), ondelete='RESTRICT'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_review_runs')),
    sa.UniqueConstraint('contract_id', 'run_no', name='uq_review_runs_contract_run_no'),
    sa.UniqueConstraint('thread_id', name='uq_review_runs_thread_id')
    )
    op.create_index('ix_review_runs_contract_created_at', 'review_runs', [sa.literal_column('contract_id'), sa.literal_column('created_at DESC')], unique=False)
    op.create_index('ix_review_runs_status_created_at', 'review_runs', ['status', 'created_at'], unique=False)
    op.create_index('uq_review_runs_one_active_per_contract', 'review_runs', ['contract_id'], unique=True, postgresql_where=sa.text("status IN ('queued', 'running', 'awaiting_review', 'building_report')"))
    op.create_table('rule_versions',
    sa.Column('id', sa.UUID(), server_default=sa.text('gen_random_uuid()'), nullable=False),
    sa.Column('rule_id', sa.UUID(), nullable=False),
    sa.Column('version_no', sa.Integer(), nullable=False),
    sa.Column('clause_type', sa.String(length=50), nullable=False),
    sa.Column('title', sa.String(length=200), nullable=False),
    sa.Column('preferred_wording', sa.Text(), nullable=False),
    sa.Column('unacceptable_wording', sa.Text(), nullable=False),
    sa.Column('guidance', sa.Text(), nullable=True),
    sa.Column('severity', postgresql.ENUM('low', 'medium', 'high', 'critical', 'unknown', name='risk_level', create_type=False), nullable=False),
    sa.Column('is_required', sa.Boolean(), server_default=sa.text('false'), nullable=False),
    sa.Column('embedding', pgvector.sqlalchemy.vector.VECTOR(dim=768), nullable=False),
    sa.Column('embedding_model', sa.String(length=100), nullable=False),
    sa.Column('created_by', sa.UUID(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("severity <> 'unknown'", name=op.f('ck_rule_versions_severity_known')),
    sa.CheckConstraint('version_no >= 1', name=op.f('ck_rule_versions_version_no_positive')),
    sa.ForeignKeyConstraint(['clause_type'], ['clause_types.code'], name=op.f('fk_rule_versions_clause_type_clause_types'), ondelete='RESTRICT'),
    sa.ForeignKeyConstraint(['created_by'], ['users.id'], name=op.f('fk_rule_versions_created_by_users'), ondelete='RESTRICT'),
    sa.ForeignKeyConstraint(['rule_id'], ['rules.id'], name=op.f('fk_rule_versions_rule_id_rules'), ondelete='RESTRICT'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_rule_versions')),
    sa.UniqueConstraint('id', 'rule_id', name='uq_rule_versions_id_rule_id'),
    sa.UniqueConstraint('rule_id', 'version_no', name='uq_rule_versions_rule_version')
    )
    op.create_index('ix_rule_versions_clause_type', 'rule_versions', ['clause_type'], unique=False)
    op.create_index('ix_rule_versions_embedding_hnsw', 'rule_versions', ['embedding'], unique=False, postgresql_using='hnsw', postgresql_ops={'embedding': 'vector_cosine_ops'}, postgresql_with={'m': 16, 'ef_construction': 64})
    op.create_table('clause_chunks',
    sa.Column('id', sa.UUID(), server_default=sa.text('gen_random_uuid()'), nullable=False),
    sa.Column('clause_id', sa.UUID(), nullable=False),
    sa.Column('contract_id', sa.UUID(), nullable=False),
    sa.Column('chunk_index', sa.Integer(), nullable=False),
    sa.Column('text', sa.Text(), nullable=False),
    sa.Column('page_start', sa.Integer(), nullable=False),
    sa.Column('page_end', sa.Integer(), nullable=False),
    sa.Column('char_start', sa.Integer(), nullable=False),
    sa.Column('char_end', sa.Integer(), nullable=False),
    sa.Column('token_count', sa.Integer(), nullable=False),
    sa.Column('embedding', pgvector.sqlalchemy.vector.VECTOR(dim=768), nullable=False),
    sa.Column('embedding_model', sa.String(length=100), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint('char_end > char_start', name=op.f('ck_clause_chunks_char_range')),
    sa.CheckConstraint('char_start >= 0', name=op.f('ck_clause_chunks_char_start_non_negative')),
    sa.CheckConstraint('page_end >= page_start', name=op.f('ck_clause_chunks_page_range')),
    sa.CheckConstraint('page_start >= 1', name=op.f('ck_clause_chunks_page_start_positive')),
    sa.CheckConstraint('token_count > 0', name=op.f('ck_clause_chunks_token_count_positive')),
    sa.ForeignKeyConstraint(['clause_id'], ['clauses.id'], name=op.f('fk_clause_chunks_clause_id_clauses'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['contract_id'], ['contracts.id'], name=op.f('fk_clause_chunks_contract_id_contracts'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_clause_chunks')),
    sa.UniqueConstraint('clause_id', 'chunk_index', name='uq_clause_chunks_clause_index')
    )
    op.create_index('ix_clause_chunks_contract_id', 'clause_chunks', ['contract_id'], unique=False)
    op.create_index('ix_clause_chunks_embedding_hnsw', 'clause_chunks', ['embedding'], unique=False, postgresql_using='hnsw', postgresql_ops={'embedding': 'vector_cosine_ops'}, postgresql_with={'m': 16, 'ef_construction': 64})
    op.create_table('llm_calls',
    sa.Column('id', sa.BigInteger(), autoincrement=True, nullable=False),
    sa.Column('run_id', sa.UUID(), nullable=False),
    sa.Column('node', sa.String(length=50), nullable=False),
    sa.Column('model', sa.String(length=100), nullable=False),
    sa.Column('attempt', sa.SmallInteger(), server_default=sa.text('1'), nullable=False),
    sa.Column('prompt_tokens', sa.Integer(), server_default=sa.text('0'), nullable=False),
    sa.Column('completion_tokens', sa.Integer(), server_default=sa.text('0'), nullable=False),
    sa.Column('latency_ms', sa.Integer(), nullable=False),
    sa.Column('cost_usd', sa.Numeric(precision=12, scale=6), server_default=sa.text('0'), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.ForeignKeyConstraint(['run_id'], ['review_runs.id'], name=op.f('fk_llm_calls_run_id_review_runs'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_llm_calls'))
    )
    op.create_index('ix_llm_calls_run_node', 'llm_calls', ['run_id', 'node'], unique=False)
    op.create_table('reports',
    sa.Column('id', sa.UUID(), server_default=sa.text('gen_random_uuid()'), nullable=False),
    sa.Column('run_id', sa.UUID(), nullable=False),
    sa.Column('contract_id', sa.UUID(), nullable=False),
    sa.Column('schema_version', sa.String(length=20), nullable=False),
    sa.Column('payload', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
    sa.Column('generated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.ForeignKeyConstraint(['contract_id'], ['contracts.id'], name=op.f('fk_reports_contract_id_contracts'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['run_id'], ['review_runs.id'], name=op.f('fk_reports_run_id_review_runs'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_reports')),
    sa.UniqueConstraint('run_id', name='uq_reports_run_id')
    )
    op.create_index('ix_reports_contract_generated_at', 'reports', ['contract_id', sa.literal_column('generated_at DESC')], unique=False)
    op.create_table('run_clause_classifications',
    sa.Column('run_id', sa.UUID(), nullable=False),
    sa.Column('clause_id', sa.UUID(), nullable=False),
    sa.Column('clause_type', sa.String(length=50), nullable=False),
    sa.Column('confidence', sa.Numeric(precision=4, scale=3), nullable=True),
    sa.Column('needs_manual_review', sa.Boolean(), server_default=sa.text('false'), nullable=False),
    sa.Column('classifier_model', sa.String(length=100), nullable=False),
    sa.Column('classifier_prompt_version', sa.String(length=50), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint('confidence IS NULL OR (confidence >= 0 AND confidence <= 1)', name=op.f('ck_run_clause_classifications_confidence_range')),
    sa.ForeignKeyConstraint(['clause_id'], ['clauses.id'], name=op.f('fk_run_clause_classifications_clause_id_clauses'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['clause_type'], ['clause_types.code'], name=op.f('fk_run_clause_classifications_clause_type_clause_types'), ondelete='RESTRICT'),
    sa.ForeignKeyConstraint(['run_id'], ['review_runs.id'], name=op.f('fk_run_clause_classifications_run_id_review_runs'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('run_id', 'clause_id', name=op.f('pk_run_clause_classifications'))
    )
    op.create_index('ix_run_clause_classifications_run_type', 'run_clause_classifications', ['run_id', 'clause_type'], unique=False)
    op.create_table('run_rule_snapshots',
    sa.Column('run_id', sa.UUID(), nullable=False),
    sa.Column('rule_id', sa.UUID(), nullable=False),
    sa.Column('rule_version_id', sa.UUID(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.ForeignKeyConstraint(['rule_id'], ['rules.id'], name=op.f('fk_run_rule_snapshots_rule_id_rules'), ondelete='RESTRICT'),
    sa.ForeignKeyConstraint(['rule_version_id'], ['rule_versions.id'], name=op.f('fk_run_rule_snapshots_rule_version_id_rule_versions'), ondelete='RESTRICT'),
    sa.ForeignKeyConstraint(['run_id'], ['review_runs.id'], name=op.f('fk_run_rule_snapshots_run_id_review_runs'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('run_id', 'rule_version_id', name=op.f('pk_run_rule_snapshots')),
    sa.UniqueConstraint('run_id', 'rule_id', name='uq_run_rule_snapshots_run_rule')
    )
    op.create_table('findings',
    sa.Column('id', sa.UUID(), server_default=sa.text('gen_random_uuid()'), nullable=False),
    sa.Column('run_id', sa.UUID(), nullable=False),
    sa.Column('contract_id', sa.UUID(), nullable=False),
    sa.Column('rule_version_id', sa.UUID(), nullable=False),
    sa.Column('clause_id', sa.UUID(), nullable=True),
    sa.Column('finding_type', postgresql.ENUM('clause_risk', 'missing_clause', name='finding_type', create_type=False), nullable=False),
    sa.Column('risk_level', postgresql.ENUM('low', 'medium', 'high', 'critical', 'unknown', name='risk_level', create_type=False), nullable=False),
    sa.Column('reason', sa.Text(), nullable=False),
    sa.Column('quote', sa.Text(), nullable=True),
    sa.Column('quote_char_start', sa.Integer(), nullable=True),
    sa.Column('quote_char_end', sa.Integer(), nullable=True),
    sa.Column('page_start', sa.Integer(), nullable=True),
    sa.Column('page_end', sa.Integer(), nullable=True),
    sa.Column('suggested_wording', sa.Text(), nullable=True),
    sa.Column('needs_manual_review', sa.Boolean(), server_default=sa.text('false'), nullable=False),
    sa.Column('confidence', sa.Numeric(precision=4, scale=3), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("finding_type <> 'clause_risk' OR (clause_id IS NOT NULL AND page_start IS NOT NULL)", name=op.f('ck_findings_clause_risk_requires_clause_and_page')),
    sa.CheckConstraint("finding_type <> 'clause_risk' OR needs_manual_review OR quote IS NOT NULL", name=op.f('ck_findings_verified_clause_risk_requires_quote')),
    sa.CheckConstraint("finding_type <> 'clause_risk' OR quote IS NOT NULL OR (needs_manual_review AND risk_level = 'unknown')", name=op.f('ck_findings_unquoted_clause_risk_is_manual_unknown')),
    sa.CheckConstraint("finding_type <> 'missing_clause' OR (clause_id IS NULL AND quote IS NULL AND page_start IS NULL AND risk_level <> 'unknown')", name=op.f('ck_findings_missing_clause_shape')),
    sa.CheckConstraint('(quote IS NULL AND quote_char_start IS NULL AND quote_char_end IS NULL) OR (quote IS NOT NULL AND quote_char_start IS NOT NULL AND quote_char_end IS NOT NULL AND quote_char_end > quote_char_start)', name=op.f('ck_findings_quote_offsets_consistent')),
    sa.ForeignKeyConstraint(['contract_id', 'clause_id'], ['clauses.contract_id', 'clauses.id'], name='fk_findings_contract_clause', ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['contract_id'], ['contracts.id'], name=op.f('fk_findings_contract_id_contracts'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['run_id', 'rule_version_id'], ['run_rule_snapshots.run_id', 'run_rule_snapshots.rule_version_id'], name='fk_findings_run_snapshot', ondelete='RESTRICT'),
    sa.ForeignKeyConstraint(['run_id'], ['review_runs.id'], name=op.f('fk_findings_run_id_review_runs'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_findings'))
    )
    op.create_index('ix_findings_contract_run', 'findings', ['contract_id', 'run_id'], unique=False)
    op.create_index('ix_findings_run_created_at', 'findings', ['run_id', 'created_at'], unique=False)
    op.create_index('uq_findings_dedupe', 'findings', ['run_id', 'rule_version_id', 'finding_type', 'clause_id'], unique=True, postgresql_nulls_not_distinct=True)
    op.create_table('finding_decisions',
    sa.Column('id', sa.UUID(), server_default=sa.text('gen_random_uuid()'), nullable=False),
    sa.Column('finding_id', sa.UUID(), nullable=False),
    sa.Column('reviewer_id', sa.UUID(), nullable=False),
    sa.Column('action', postgresql.ENUM('accept', 'reject', 'edit', name='decision_action', create_type=False), nullable=False),
    sa.Column('comment', sa.Text(), nullable=False),
    sa.Column('edited_risk_level', postgresql.ENUM('low', 'medium', 'high', 'critical', 'unknown', name='risk_level', create_type=False), nullable=True),
    sa.Column('edited_reason', sa.Text(), nullable=True),
    sa.Column('edited_suggested_wording', sa.Text(), nullable=True),
    sa.Column('decided_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("action <> 'edit' OR (edited_risk_level IS NOT NULL OR edited_reason IS NOT NULL OR edited_suggested_wording IS NOT NULL)", name=op.f('ck_finding_decisions_edit_has_edited_field')),
    sa.CheckConstraint("action = 'edit' OR (edited_risk_level IS NULL AND edited_reason IS NULL AND edited_suggested_wording IS NULL)", name=op.f('ck_finding_decisions_non_edit_has_no_edited_fields')),
    sa.CheckConstraint("edited_risk_level IS NULL OR edited_risk_level <> 'unknown'", name=op.f('ck_finding_decisions_edited_risk_known')),
    sa.CheckConstraint('length(btrim(comment)) > 0', name=op.f('ck_finding_decisions_comment_non_blank')),
    sa.ForeignKeyConstraint(['finding_id'], ['findings.id'], name=op.f('fk_finding_decisions_finding_id_findings'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['reviewer_id'], ['users.id'], name=op.f('fk_finding_decisions_reviewer_id_users'), ondelete='RESTRICT'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_finding_decisions')),
    sa.UniqueConstraint('finding_id', name=op.f('uq_finding_decisions_finding_id'))
    )
    op.create_index('ix_finding_decisions_reviewer_id', 'finding_decisions', ['reviewer_id'], unique=False)

    op.bulk_insert(
        sa.table(
            'clause_types',
            sa.column('code', sa.String),
            sa.column('label', sa.String),
            sa.column('description', sa.Text),
            sa.column('sort_order', sa.SmallInteger),
        ),
        [
            {'code': 'liability_cap', 'label': 'Liability cap', 'description': 'Limits on aggregate and indemnity liability.', 'sort_order': 1},
            {'code': 'payment_terms', 'label': 'Payment terms', 'description': 'Invoicing, payment timing and disputed amounts.', 'sort_order': 2},
            {'code': 'termination', 'label': 'Termination', 'description': 'Termination rights, cure periods and refunds.', 'sort_order': 3},
            {'code': 'confidentiality', 'label': 'Confidentiality', 'description': 'Confidentiality obligations and return or destruction.', 'sort_order': 4},
            {'code': 'data_protection', 'label': 'Data protection', 'description': 'Security, privacy and breach notification.', 'sort_order': 5},
            {'code': 'renewal', 'label': 'Renewal', 'description': 'Auto-renewal notice and price caps.', 'sort_order': 6},
            {'code': 'other', 'label': 'Other', 'description': 'Clauses that do not fit another type; not a rule target.', 'sort_order': 7},
        ],
    )
    # ### end Alembic commands ###


def downgrade() -> None:
    op.execute(
        """
        DROP TABLE IF EXISTS
            finding_decisions, findings, run_clause_classifications, run_rule_snapshots,
            reports, llm_calls, clause_chunks, rule_versions, rules, review_runs,
            assignments, clauses, contracts, users, login_attempts, clause_types
        CASCADE
        """
    )
    op.execute("DROP TYPE IF EXISTS decision_action")
    op.execute("DROP TYPE IF EXISTS finding_type")
    op.execute("DROP TYPE IF EXISTS risk_level")
    op.execute("DROP TYPE IF EXISTS run_status")
    op.execute("DROP TYPE IF EXISTS contract_status")
    op.execute("DROP TYPE IF EXISTS user_role")
