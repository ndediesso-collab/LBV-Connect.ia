from app.services.oria_code_agent_registry import (
    get_oria_code_agent,
    open_code_agent_config,
    select_oria_code_agent,
)


def test_agent_registry_selects_frontend_backend_qa_and_reviewers():
    assert select_oria_code_agent("Améliore le responsive et le design CSS").id == "oria-frontend"
    assert select_oria_code_agent("Ajoute un endpoint API et une table SQL").id == "oria-backend"
    assert select_oria_code_agent("Reproduis ce bug et ajoute des tests pytest").id == "oria-tester"
    assert select_oria_code_agent("Fais une revue de sécurité du code").id == "oria-reviewer"
    assert select_oria_code_agent("Crée une application de gestion commerciale").id == "oria-developer"


def test_agent_registry_rejects_unknown_profile():
    try:
        get_oria_code_agent("untrusted-agent")
    except ValueError as exc:
        assert "inconnu" in str(exc)
    else:
        raise AssertionError("Un profil non enregistré ne doit pas être accepté.")


def test_reviewer_policy_is_read_only_and_blocks_secret_reads():
    reviewer = open_code_agent_config(get_oria_code_agent("oria-reviewer"))
    rules = reviewer["permissions"]
    assert rules[0] == {"action": "*", "resource": "*", "effect": "deny"}
    assert not any(
        rule["action"] in {"edit", "shell"} and rule["effect"] == "allow"
        for rule in rules
    )
    assert {"action": "read", "resource": "**/.env*", "effect": "deny"} in rules
    assert {"action": "read", "resource": "**/*credentials*", "effect": "deny"} in rules


def test_developer_shell_policy_denies_unknown_and_remote_publish_commands():
    developer = open_code_agent_config(get_oria_code_agent("oria-developer"))
    rules = developer["permissions"]
    assert {"action": "shell", "resource": "*", "effect": "deny"} in rules
    assert {"action": "shell", "resource": "npm run *", "effect": "allow"} in rules
    assert not any(
        rule["action"] == "shell" and rule["resource"].startswith("git push")
        and rule["effect"] == "allow"
        for rule in rules
    )
