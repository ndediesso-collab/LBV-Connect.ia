from app.services.prompt_service import (
    ORIA_DEEP_ANALYSIS_INSTRUCTIONS,
    ORIA_TEXT_WRITING_INSTRUCTIONS,
    build_output_prompt,
)


def test_explicit_analysis_requests_receive_broad_review_protocol():
    prompt = build_output_prompt("Fais un audit complet de tout le module ORIA Activité.")
    assert ORIA_DEEP_ANALYSIS_INSTRUCTIONS in prompt
    assert "ne conclus pas à partir du premier écran" in prompt
    assert "présent mais conditionnel" in prompt


def test_analysis_requests_are_not_restricted_to_single_source():
    prompt = build_output_prompt("Analyse ce fichier et les autres composants qui en dépendent.")
    assert ORIA_DEEP_ANALYSIS_INSTRUCTIONS in prompt


def test_explicit_writing_requests_receive_complete_draft_protocol():
    prompt = build_output_prompt("Rédige un message professionnel pour annoncer notre événement.")
    assert ORIA_TEXT_WRITING_INSTRUCTIONS in prompt
    assert "version complète" in prompt
    assert "Ne raccourcis pas" in prompt


def test_plain_questions_do_not_receive_specialized_writing_or_audit_prompts():
    prompt = build_output_prompt("Combien font 18 multiplié par 7 ?")
    assert ORIA_DEEP_ANALYSIS_INSTRUCTIONS not in prompt
    assert ORIA_TEXT_WRITING_INSTRUCTIONS not in prompt


def test_document_generation_keeps_its_dedicated_composition_contract():
    prompt = build_output_prompt(
        "Rédige un rapport complet sur notre activité et crée un PDF.",
        artifact_types=("pdf",),
    )
    assert "CRÉATION PROGRAMMATIQUE ADAPTATIVE" in prompt
    # Le contrat documentaire contient déjà ses propres règles de rédaction.
    assert ORIA_TEXT_WRITING_INSTRUCTIONS not in prompt

def test_end_to_end_verification_requests_receive_broad_analysis_protocol():
    prompt = build_output_prompt("Vérifie tout le dépôt de bout en bout.")
    assert ORIA_DEEP_ANALYSIS_INSTRUCTIONS in prompt


def test_short_contextual_text_revision_receives_writing_protocol():
    prompt = build_output_prompt("Reprends ça dans un ton plus professionnel.")
    assert ORIA_TEXT_WRITING_INSTRUCTIONS in prompt

def test_github_repository_work_requests_receive_four_level_execution_protocol():
    prompt = build_output_prompt(
        "Inspecte mon dépôt GitHub, corrige le problème et vérifie les tests."
    )
    assert "PROTOCOLE D'EXÉCUTION GITHUB — ORIA" in prompt
    assert "NIVEAU 1 — INSPECTION" in prompt
    assert "NIVEAU 2 — MODIFICATION" in prompt
    assert "NIVEAU 3 — VALIDATION" in prompt
    assert "NIVEAU 4 — LIVRAISON" in prompt
    assert "github_prepare_branch_changes" in prompt
    assert "action_prepared" in prompt


def test_git_repository_work_protocol_covers_real_connector_boundaries():
    prompt = build_output_prompt("Travaille directement dans le dépôt Git et prépare le correctif.")
    assert "dépôts publics" in prompt
    assert "public_repo" in prompt
    assert "15 fichiers" in prompt
    assert "ne fusionne jamais" in prompt
    assert "déploiements Preview" in prompt
    assert "ne fournissent pas" in prompt


def test_generic_programming_questions_do_not_receive_github_work_protocol():
    prompt = build_output_prompt("Explique comment écrire une fonction Python propre.")
    assert "PROTOCOLE D'EXÉCUTION GITHUB — ORIA" not in prompt


def test_document_generation_does_not_receive_github_repository_agent_protocol():
    prompt = build_output_prompt(
        "Rédige un guide sur GitHub et crée un PDF.",
        artifact_types=("pdf",),
    )
    assert "PROTOCOLE D'EXÉCUTION GITHUB — ORIA" not in prompt

