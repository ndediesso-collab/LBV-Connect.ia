from pathlib import Path


def test_mcp_phase_1_3_migration_adds_separate_action_permissions_and_pending_confirmation():
    migration = (
        Path(__file__).resolve().parents[1]
        / "migrations"
        / "oria_mcp_phase1_3_action_permissions.sql"
    ).read_text(encoding="utf-8")

    assert "approved_action_tools" in migration
    assert "direct_action_tools" in migration
    assert "approved_action_tools @> direct_action_tools" in migration
    assert "'mcp.execute_tool'" in migration
    assert "'mcp'" in migration
    assert "'uncertain'" in migration
