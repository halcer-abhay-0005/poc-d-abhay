"""rls policies and role grants

Revision ID: 9b2f0c7a1d10
Revises: 42daa489fa16
Create Date: 2026-12-29 11:30:00
"""
from typing import Sequence, Union

from alembic import op

revision: str = "9b2f0c7a1d10"
down_revision: Union[str, None] = "42daa489fa16"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

CONTRACT_TABLES = (
    "contracts",
    "assignments",
    "clauses",
    "clause_chunks",
    "review_runs",
    "run_rule_snapshots",
    "run_clause_classifications",
    "findings",
    "reports",
)


def upgrade() -> None:
    op.execute(
        """CREATE OR REPLACE FUNCTION app_current_user_id() RETURNS uuid
        LANGUAGE sql STABLE
        AS $$
            SELECT NULLIF(current_setting('app.user_id', true), '')::uuid
        $$"""
    )
    op.execute(
        """CREATE OR REPLACE FUNCTION app_is_admin() RETURNS boolean
        LANGUAGE sql STABLE SECURITY DEFINER
        SET search_path = public, pg_temp
        AS $$
            SELECT EXISTS (
                SELECT 1 FROM public.users u
                WHERE u.id = app_current_user_id()
                  AND u.role = 'admin'
                  AND u.is_active
            )
        $$"""
    )
    op.execute(
        """CREATE OR REPLACE FUNCTION app_can_read_contract(cid uuid) RETURNS boolean
        LANGUAGE sql STABLE SECURITY DEFINER
        SET search_path = public, pg_temp
        AS $$
            SELECT app_is_admin() OR EXISTS (
                SELECT 1
                FROM public.contracts c
                JOIN public.assignments a ON a.contract_id = c.id
                WHERE c.id = cid
                  AND c.deleted_at IS NULL
                  AND a.reviewer_id = app_current_user_id()
            )
        $$"""
    )
    op.execute(
        """CREATE OR REPLACE FUNCTION app_can_read_run(rid uuid) RETURNS boolean
        LANGUAGE sql STABLE SECURITY DEFINER
        SET search_path = public, pg_temp
        AS $$
            SELECT app_is_admin() OR EXISTS (
                SELECT 1 FROM public.review_runs rr
                WHERE rr.id = rid AND app_can_read_contract(rr.contract_id)
            )
        $$"""
    )
    op.execute(
        """CREATE OR REPLACE FUNCTION app_can_read_finding(fid uuid) RETURNS boolean
        LANGUAGE sql STABLE SECURITY DEFINER
        SET search_path = public, pg_temp
        AS $$
            SELECT app_is_admin() OR EXISTS (
                SELECT 1 FROM public.findings f
                WHERE f.id = fid AND app_can_read_contract(f.contract_id)
            )
        $$"""
    )

    for table in CONTRACT_TABLES:
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE rules ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE rule_versions ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE finding_decisions ENABLE ROW LEVEL SECURITY")

    # contracts
    op.execute(
        "CREATE POLICY contracts_admin_all ON contracts FOR ALL TO app_api "
        "USING (app_is_admin()) WITH CHECK (app_is_admin())"
    )
    op.execute(
        "CREATE POLICY contracts_reviewer_select ON contracts FOR SELECT TO app_api "
        "USING (app_can_read_contract(id))"
    )
    op.execute(
        "CREATE POLICY contracts_worker_all ON contracts FOR ALL TO app_worker "
        "USING (true) WITH CHECK (true)"
    )

    # assignments
    op.execute(
        "CREATE POLICY assignments_admin_all ON assignments FOR ALL TO app_api "
        "USING (app_is_admin()) WITH CHECK (app_is_admin())"
    )
    op.execute(
        "CREATE POLICY assignments_reviewer_select ON assignments FOR SELECT TO app_api "
        "USING (reviewer_id = app_current_user_id() AND app_can_read_contract(contract_id))"
    )
    op.execute(
        "CREATE POLICY assignments_worker_all ON assignments FOR ALL TO app_worker "
        "USING (true) WITH CHECK (true)"
    )

    for table in ("clauses", "clause_chunks", "findings"):
        op.execute(
            f"CREATE POLICY {table}_admin_all ON {table} FOR ALL TO app_api "
            "USING (app_is_admin()) WITH CHECK (app_is_admin())"
        )
        op.execute(
            f"CREATE POLICY {table}_reviewer_select ON {table} FOR SELECT TO app_api "
            "USING (app_can_read_contract(contract_id))"
        )
        op.execute(
            f"CREATE POLICY {table}_worker_all ON {table} FOR ALL TO app_worker "
            "USING (true) WITH CHECK (true)"
        )

    # review_runs
    op.execute(
        "CREATE POLICY review_runs_admin_all ON review_runs FOR ALL TO app_api "
        "USING (app_is_admin()) WITH CHECK (app_is_admin())"
    )
    op.execute(
        "CREATE POLICY review_runs_reviewer_select ON review_runs FOR SELECT TO app_api "
        "USING (app_can_read_contract(contract_id))"
    )
    op.execute(
        "CREATE POLICY review_runs_worker_all ON review_runs FOR ALL TO app_worker "
        "USING (true) WITH CHECK (true)"
    )

    for table in ("run_rule_snapshots", "run_clause_classifications"):
        op.execute(
            f"CREATE POLICY {table}_admin_all ON {table} FOR ALL TO app_api "
            "USING (app_is_admin()) WITH CHECK (app_is_admin())"
        )
        op.execute(
            f"CREATE POLICY {table}_reviewer_select ON {table} FOR SELECT TO app_api "
            "USING (app_can_read_run(run_id))"
        )
        op.execute(
            f"CREATE POLICY {table}_worker_all ON {table} FOR ALL TO app_worker "
            "USING (true) WITH CHECK (true)"
        )

    # finding_decisions: admin read-only, assigned reviewer may insert/update own decision
    op.execute(
        "CREATE POLICY finding_decisions_admin_select ON finding_decisions FOR SELECT TO app_api "
        "USING (app_is_admin())"
    )
    op.execute(
        "CREATE POLICY finding_decisions_reviewer_select ON finding_decisions FOR SELECT TO app_api "
        "USING (app_can_read_finding(finding_id))"
    )
    op.execute(
        "CREATE POLICY finding_decisions_reviewer_insert ON finding_decisions FOR INSERT TO app_api "
        "WITH CHECK (reviewer_id = app_current_user_id() AND app_can_read_finding(finding_id))"
    )
    op.execute(
        "CREATE POLICY finding_decisions_reviewer_update ON finding_decisions FOR UPDATE TO app_api "
        "USING (reviewer_id = app_current_user_id() AND app_can_read_finding(finding_id)) "
        "WITH CHECK (reviewer_id = app_current_user_id() AND app_can_read_finding(finding_id))"
    )
    op.execute(
        "CREATE POLICY finding_decisions_worker_all ON finding_decisions FOR ALL TO app_worker "
        "USING (true) WITH CHECK (true)"
    )

    # reports: admin/reviewer read, worker writes
    op.execute(
        "CREATE POLICY reports_admin_select ON reports FOR SELECT TO app_api "
        "USING (app_is_admin())"
    )
    op.execute(
        "CREATE POLICY reports_reviewer_select ON reports FOR SELECT TO app_api "
        "USING (app_can_read_contract(contract_id))"
    )
    op.execute(
        "CREATE POLICY reports_worker_all ON reports FOR ALL TO app_worker "
        "USING (true) WITH CHECK (true)"
    )

    # rules and rule_versions
    for table in ("rules", "rule_versions"):
        op.execute(
            f"CREATE POLICY {table}_authenticated_select ON {table} FOR SELECT TO app_api "
            "USING (app_current_user_id() IS NOT NULL)"
        )
        op.execute(
            f"CREATE POLICY {table}_admin_all ON {table} FOR ALL TO app_api "
            "USING (app_is_admin()) WITH CHECK (app_is_admin())"
        )
        op.execute(
            f"CREATE POLICY {table}_worker_select ON {table} FOR SELECT TO app_worker USING (true)"
        )

    # ---------- grants ----------
    op.execute("REVOKE ALL ON SCHEMA public FROM PUBLIC")
    op.execute("GRANT USAGE ON SCHEMA public TO app_api, app_worker")
    op.execute("REVOKE ALL ON ALL TABLES IN SCHEMA public FROM PUBLIC")
    op.execute("REVOKE ALL ON ALL TABLES IN SCHEMA public FROM app_api, app_worker")

    for stmt in [
        "GRANT SELECT, INSERT ON users TO app_api",
        "GRANT SELECT ON clause_types TO app_api",
        "GRANT SELECT, INSERT ON login_attempts TO app_api",
        "GRANT SELECT, INSERT, UPDATE, DELETE ON contracts TO app_api",
        "GRANT SELECT, INSERT, UPDATE, DELETE ON assignments TO app_api",
        "GRANT SELECT, INSERT, UPDATE ON rules TO app_api",
        "GRANT SELECT, INSERT ON rule_versions TO app_api",
        "GRANT SELECT ON clauses TO app_api",
        "GRANT SELECT ON clause_chunks TO app_api",
        "GRANT SELECT, INSERT, UPDATE ON review_runs TO app_api",
        "GRANT SELECT, INSERT ON run_rule_snapshots TO app_api",
        "GRANT SELECT ON run_clause_classifications TO app_api",
        "GRANT SELECT ON findings TO app_api",
        "GRANT SELECT, INSERT, UPDATE ON finding_decisions TO app_api",
        "GRANT SELECT ON reports TO app_api",
        "GRANT SELECT ON llm_calls TO app_api",
        "GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO app_api",
        "GRANT SELECT ON users, clause_types, rules, rule_versions, assignments TO app_worker",
        "GRANT SELECT, UPDATE ON contracts TO app_worker",
        "GRANT SELECT, INSERT, UPDATE, DELETE ON clauses, clause_chunks, review_runs, run_rule_snapshots, run_clause_classifications, findings, finding_decisions, reports, llm_calls TO app_worker",
        "GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO app_worker",
    ]:
        op.execute(stmt)


def downgrade() -> None:
    op.execute(
        """
        DO $$
        DECLARE p record;
        BEGIN
            FOR p IN
                SELECT schemaname, tablename, policyname FROM pg_policies
                WHERE schemaname = 'public'
            LOOP
                EXECUTE format('DROP POLICY IF EXISTS %I ON %I.%I', p.policyname, p.schemaname, p.tablename);
            END LOOP;
        END $$;
        """
    )
    for table in (
        *CONTRACT_TABLES,
        "finding_decisions",
        "rules",
        "rule_versions",
    ):
        op.execute(f"ALTER TABLE {table} DISABLE ROW LEVEL SECURITY")
    op.execute("DROP FUNCTION IF EXISTS app_can_read_finding(uuid)")
    op.execute("DROP FUNCTION IF EXISTS app_can_read_run(uuid)")
    op.execute("DROP FUNCTION IF EXISTS app_can_read_contract(uuid)")
    op.execute("DROP FUNCTION IF EXISTS app_is_admin()")
    op.execute("DROP FUNCTION IF EXISTS app_current_user_id()")
