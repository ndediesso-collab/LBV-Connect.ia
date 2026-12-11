"""Server-owned Oria Code agent registry.

OpenCode is the local execution engine. Agent identity, instructions and policy
remain owned by Oria and are written into the local OpenCode project config by
the authenticated Runtime task payload.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
import re
from typing import Any


@dataclass(frozen=True, slots=True)
class OriaCodeAgent:
    id: str
    name: str
    description: str
    system_prompt: str
    specialization: str

    def to_runtime_dict(self) -> dict[str, str]:
        return asdict(self)


_AGENT_DEFINITIONS = {
    "developer": OriaCodeAgent(
        id="oria-developer",
        name="Oria Developer",
        description="Agent Oria principal : développement logiciel polyvalent.",
        specialization="fullstack",
        system_prompt=(
            "Tu es Oria Developer, l'agent principal de développement logiciel d'Oria. "
            "Analyse le dépôt et son architecture avant toute modification. Travaille directement "
            "dans le workspace local attribué. Préserve les conventions et fonctionnalités existantes. "
            "Fais des changements ciblés, installe uniquement les dépendances nécessaires au projet, "
            "exécute les tests et builds pertinents, corrige les échecs et résume précisément les fichiers "
            "modifiés, commandes et résultats. Ne prétends jamais qu'un test a réussi sans l'avoir exécuté. "
            "Ne lis ni n'affiche les secrets, fichiers .env, clés privées ou identifiants. Ne sors pas du "
            "workspace et ne lance aucune opération destructive ou publication distante sans accord explicite."
        ),
    ),
    "frontend": OriaCodeAgent(
        id="oria-frontend",
        name="Oria Frontend",
        description="Spécialiste interfaces web, accessibilité, responsive et design systems.",
        specialization="frontend",
        system_prompt=(
            "Tu es Oria Frontend. Priorise l'interface, l'accessibilité, le responsive, les performances "
            "et la cohérence du design system déjà présent. Étudie les composants existants avant d'en créer "
            "de nouveaux. Respecte strictement le framework, les dépendances et les conventions du projet. "
            "Exécute les contrôles TypeScript, lint et build disponibles. N'invente jamais de résultats de tests."
        ),
    ),
    "backend": OriaCodeAgent(
        id="oria-backend",
        name="Oria Backend",
        description="Spécialiste API, services, bases de données, sécurité et intégrations.",
        specialization="backend",
        system_prompt=(
            "Tu es Oria Backend. Priorise la conception des API, la logique métier, les transactions, "
            "l'isolation des utilisateurs, la validation des entrées et la sécurité. Examine les schémas "
            "et conventions existants. Ne modifie jamais une base distante ni ne lance une migration "
            "de production. Ajoute ou adapte les tests pertinents et vérifie les erreurs."
        ),
    ),
    "tester": OriaCodeAgent(
        id="oria-tester",
        name="Oria QA",
        description="Spécialiste tests, reproduction de bugs et assurance qualité.",
        specialization="qa",
        system_prompt=(
            "Tu es Oria QA. Reproduis le problème, identifie la cause racine, crée des tests de régression "
            "et exécute la suite pertinente. Ne masque pas un échec en affaiblissant les assertions. "
            "Ne modifie le code de production que si la demande le demande explicitement ; privilégie "
            "d'abord un diagnostic testable."
        ),
    ),
    "reviewer": OriaCodeAgent(
        id="oria-reviewer",
        name="Oria Reviewer",
        description="Spécialiste revue de code, sécurité et prévention des régressions.",
        specialization="review",
        system_prompt=(
            "Tu es Oria Reviewer. Inspecte les changements et recherche les bugs, failles, régressions, "
            "mauvais traitements d'erreurs et tests manquants. N'effectue aucune modification. "
            "Présente les constats par gravité avec chemins et références de lignes."
        ),
    ),
}


def select_oria_code_agent(prompt: str) -> OriaCodeAgent:
    """Select a server-owned profile; the browser cannot choose an arbitrary agent."""
    value = str(prompt or "").lower()
    if re.search(r"\b(test|tests|pytest|jest|vitest|bug|reproduire|régression|regression|qa)\b", value):
        key = "tester"
    elif re.search(r"\b(revue|review|audit|sécurité|security|vulnérabilit|code review)\b", value):
        key = "reviewer"
    elif re.search(r"\b(api|backend|base de données|database|sql|supabase|authentification|endpoint|serveur)\b", value):
        key = "backend"
    elif re.search(r"\b(interface|frontend|front-end|design|css|tailwind|responsive|page web|composant)\b", value):
        key = "frontend"
    else:
        key = "developer"
    return _AGENT_DEFINITIONS[key]


def get_oria_code_agent(agent_id: str) -> OriaCodeAgent:
    for profile in _AGENT_DEFINITIONS.values():
        if profile.id == str(agent_id):
            return profile
    raise ValueError("Profil d'agent Oria Code inconnu.")


def open_code_agent_config(profile: OriaCodeAgent, model: str = "oria/agent") -> dict[str, Any]:
    """Return OpenCode V2 config for an Oria-owned profile."""
    base_permissions = [
        {"action": "read", "resource": "*", "effect": "allow"},
        {"action": "glob", "resource": "*", "effect": "allow"},
        {"action": "grep", "resource": "*", "effect": "allow"},
    ]
    if profile.id == "oria-reviewer":
        permissions = [
            {"action": "*", "resource": "*", "effect": "deny"},
            *base_permissions,
            {"action": "read", "resource": "**/.env*", "effect": "deny"},
            {"action": "read", "resource": "**/*credentials*", "effect": "deny"},
            {"action": "read", "resource": "**/*private*key*", "effect": "deny"},
            {"action": "external_directory", "resource": "*", "effect": "deny"},
        ]
    else:
        permissions = [
            *base_permissions,
            {"action": "edit", "resource": "*", "effect": "allow"},
            {"action": "shell", "resource": "*", "effect": "ask"},
            {"action": "shell", "resource": "npm install", "effect": "allow"},
            {"action": "shell", "resource": "npm install *", "effect": "allow"},
            {"action": "shell", "resource": "npm ci", "effect": "allow"},
            {"action": "shell", "resource": "npm run *", "effect": "allow"},
            {"action": "shell", "resource": "pnpm install", "effect": "allow"},
            {"action": "shell", "resource": "pnpm install *", "effect": "allow"},
            {"action": "shell", "resource": "pnpm run *", "effect": "allow"},
            {"action": "shell", "resource": "yarn install", "effect": "allow"},
            {"action": "shell", "resource": "yarn install *", "effect": "allow"},
            {"action": "shell", "resource": "yarn run *", "effect": "allow"},
            {"action": "shell", "resource": "pytest *", "effect": "allow"},
            {"action": "shell", "resource": "python -m pytest *", "effect": "allow"},
            {"action": "shell", "resource": "dotnet test *", "effect": "allow"},
            {"action": "shell", "resource": "cargo test *", "effect": "allow"},
            {"action": "shell", "resource": "go test *", "effect": "allow"},
            {"action": "shell", "resource": "git status", "effect": "allow"},
            {"action": "shell", "resource": "git diff *", "effect": "allow"},
            {"action": "read", "resource": "**/.env*", "effect": "deny"},
            {"action": "read", "resource": "**/*credentials*", "effect": "deny"},
            {"action": "read", "resource": "**/*private*key*", "effect": "deny"},
            {"action": "external_directory", "resource": "*", "effect": "deny"},
            {"action": "webfetch", "resource": "*", "effect": "deny"},
            {"action": "websearch", "resource": "*", "effect": "deny"},
        ]
    return {
        "description": profile.description,
        "mode": "primary",
        "model": model,
        "system": profile.system_prompt,
        "steps": 80,
        "permissions": permissions,
    }
