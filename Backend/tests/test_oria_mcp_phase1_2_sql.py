from pathlib import Path


MIGRATION = (
    Path(__file__).resolve().parents[1]
    / "migrations"
    / "oria_mcp_phase1_2.sql"
)


def test_phase_1_2_adds_owner_bound_composite_foreign_key():
    sql = MIGRATION.read_text(encoding="utf-8").lower()
    assert "unique (id, user_id)" in sql
    assert "foreign key (connection_id, user_id)" in sql
    assert "references public.oria_mcp_connections (id, user_id)" in sql
    assert "oria_mcp_tool_logs_connection_owner_fkey" in sql
    assert "validate constraint oria_mcp_tool_logs_connection_owner_fkey" in sql
    assert "idx_oria_mcp_tool_logs_connection_owner" in sql


def test_phase_1_2_fails_closed_when_phase_1_tables_are_missing():
    sql = MIGRATION.read_text(encoding="utf-8").lower()
    assert "to_regclass('public.oria_mcp_connections')" in sql
    assert "to_regclass('public.oria_mcp_tool_action_logs')" in sql
    assert "apply oria_mcp_phase1.sql first" in sql


def test_phase_1_2_checks_existing_log_ownership_before_adding_constraint():
    sql = MIGRATION.read_text(encoding="utf-8").lower()
    assert "left join public.oria_mcp_connections as connections" in sql
    assert "connections.user_id = logs.user_id" in sql
    assert "reconcile these rows before applying phase 1.2" in sql
