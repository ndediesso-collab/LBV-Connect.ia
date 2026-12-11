from app.services.oria_code_agent_registry import (
    get_oria_code_agent,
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
