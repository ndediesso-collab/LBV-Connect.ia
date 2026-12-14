from __future__ import annotations

import base64
import json
import logging
import re
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any
from urllib.parse import quote as url_quote

from app.core.supabase import supabase
from app.services import oria_plugins_service as plugins
from app.services import oria_plugin_actions_service as plugin_actions

logger = logging.getLogger(__name__)

# Les outils sont disponibles uniquement sur demande explicite et après vérification
# des permissions du connecteur. Le seul outil d'écriture prépare un e-mail chiffré
# en attente de confirmation ; l'envoi reste impossible sans clic explicite.
_PROVIDER_INTENTS = {
    "google": re.compile(
        r"\b(gmail|google\s*mail|bo[iî]te\s*mail|mes\s*mails?|courriels?|"
        r"emails?|e-mails?|inbox|messages?\s+re[cç]us)\b",
        re.IGNORECASE,
    ),
    "github": re.compile(
        r"\b(github|git|d[eé]p[oô]ts?|d[eé]p[oô]t|repos?(?:itory)?s?|pull\s*requests?|"
        r"commits?|branches?|fichiers?|code|arborescences?)\b",
        re.IGNORECASE,
    ),
    "supabase": re.compile(
        r"\b(supabase|projets?\s+supabase|mes\s+projets?\s+backend|"
        r"bases?\s+de\s+donn[eé]es|tables?|politiques?\s+rls|requ[eê]tes?\s+sql)\b",
        re.IGNORECASE,
    ),
    "render": re.compile(
        r"\b(render|services?\s+render|instances?\s+render|serveurs?\s+render|"
        r"journaux?|logs?|d[eé]ploiements?|deployments?|h[eé]bergement)\b",
        re.IGNORECASE,
    ),
}


_WRITE_ACTION_INTENT = re.compile(
    r"\b(cr[eé]\w*|ouvr\w*|ajout\w*|modifi\w*|chang\w*|ecri\w*|écri\w*|"
    r"pouss\w*|publ\w*|commit\w*|push|d[eé]plo\w*|lanc\w*|relanc\w*|"
    r"deploy|create|add|change|modify|write|push|commit|deploy|open)\b",
    re.IGNORECASE,
)


def write_action_requested(message: str, provider: str) -> bool:
    text = str(message or "")
    if provider not in _PROVIDER_INTENTS or not _PROVIDER_INTENTS[provider].search(text):
        return False
    educational = bool(re.search(
        r"\b(comment|explique|expliquer|how|what is|qu'est-ce que)\b",
        text,
        re.IGNORECASE,
    ))
    if educational or not _WRITE_ACTION_INTENT.search(text):
        return False
    if provider == "render":
        return bool(re.search(r"\b(d[eé]plo\w*|deploy|relanc\w*)\b", text, re.IGNORECASE))
    if provider == "github":
        return bool(re.search(
            r"\b(github|git|d[eé]p[oô]t|repos?(?:itory)?s?|branche|fichier|"
            r"commit|push|pull\s*request|cr[eé]e|modifi|ajout|publ)\w*\b",
            text, re.IGNORECASE,
        ))
    if provider == "supabase":
        return bool(re.search(
            r"\b(supabase|sql|table|sch[eé]ma|colonne|index|migration|"
            r"ajout|cr[eé]e|modifi|structure)\w*\b",
            text, re.IGNORECASE,
        ))
    return False


_GMAIL_SEND_INTENT = re.compile(
    r"\b(envoi\w*|envoy\w*|transmet\w*|pr[eé]par\w*|r[eé]dig\w*|compos\w*|send)\b",
    re.IGNORECASE,
)


_READ_ACTION_INTENT = re.compile(
    r"\b(consult\w*|recherch\w*|cherch\w*|retrouv\w*|lis\w*|lire|"
    r"ouvr\w*|essaie\w*|essaye\w*|test\w*|utilis\w*|montre\w*|"
    r"affich\w*|list\w*|v[eé]rif\w*|regard\w*|analys\w*|explor\w*|"
    r"inspect\w*|examin\w*|diagnostiqu\w*|d[eé]bogu\w*|"
    r"check|search|read|open|show|list|review|look\s+up|debug)\b",
    re.IGNORECASE,
)


def gmail_send_requested(message: str) -> bool:
    text = str(message or "")
    educational_request = bool(re.search(
        r"\b(comment|explique|expliquer|how|what is|qu'est-ce que)\b",
        text,
        re.IGNORECASE,
    ))
    return (
        bool(_GMAIL_SEND_INTENT.search(text))
        and bool(_PROVIDER_INTENTS["google"].search(text))
        and not educational_request
    )



def plugin_tools_requested(message: str) -> bool:
    text = str(message or "")
    provider_match = any(pattern.search(text) for pattern in _PROVIDER_INTENTS.values())
    read_request = bool(_READ_ACTION_INTENT.search(text)) and provider_match
    write_request = any(write_action_requested(text, provider) for provider in ("github", "supabase", "render"))
    return read_request or write_request or gmail_send_requested(text)



def _tool_schema(
    name: str,
    description: str,
    properties: dict[str, Any],
    required: list[str],
) -> dict[str, Any]:
    return {
        "type": "function",
        "name": name,
        "description": description,
        "strict": True,
        "parameters": {
            "type": "object",
            "properties": properties,
            "required": required,
            "additionalProperties": False,
        },
    }


_TOOL_DEFINITIONS: dict[str, dict[str, Any]] = {
    "gmail_search_messages": _tool_schema(
        "gmail_search_messages",
        "Recherche des messages Gmail de l'utilisateur connecté. Lecture seule. "
        "À utiliser uniquement si l'utilisateur demande explicitement de consulter ses e-mails.",
        {
            "query": {"type": "string", "description": "Requête de recherche Gmail."},
            "max_results": {
                "type": "integer", "minimum": 1, "maximum": 10,
                "description": "Nombre maximal de messages à retourner, entre 1 et 10.",
            },
        },
        ["query", "max_results"],
    ),
    "gmail_read_message": _tool_schema(
        "gmail_read_message",
        "Lit le contenu texte et les en-têtes d'un message Gmail déjà identifié. "
        "Lecture seule. N'ouvre pas les pièces jointes.",
        {
            "message_id": {"type": "string", "description": "Identifiant Gmail du message."},
        },
        ["message_id"],
    ),
    "gmail_read_thread": _tool_schema(
        "gmail_read_thread",
        "Lit une conversation Gmail complète avec les messages, expéditeurs, dates, objets et contenus texte. "
        "Lecture seule ; retourne au maximum 25 messages.",
        {
            "thread_id": {"type": "string", "description": "Identifiant Gmail du fil de discussion."},
        },
        ["thread_id"],
    ),
    "gmail_prepare_send": _tool_schema(
        "gmail_prepare_send",
        "Prépare un e-mail à envoyer avec Gmail et crée une proposition chiffrée en attente de confirmation. "
        "Cet outil N'ENVOIE JAMAIS l'e-mail. Il ne doit être utilisé que si l'utilisateur demande explicitement "
        "d'envoyer ou de préparer l'envoi d'un e-mail. Après le résultat, indique que le message attend la "
        "confirmation visible dans ORIA ; ne prétends jamais qu'il a été envoyé.",
        {
            "to": {"type": "string", "description": "Un ou plusieurs destinataires séparés par une virgule."},
            "cc": {"type": ["string", "null"], "description": "Destinataires en copie, ou null."},
            "bcc": {"type": ["string", "null"], "description": "Destinataires en copie cachée, ou null."},
            "subject": {"type": "string", "description": "Objet exact de l'e-mail."},
            "body": {"type": "string", "description": "Corps texte de l'e-mail, sans pièce jointe."},
        },
        ["to", "cc", "bcc", "subject", "body"],
    ),

    "github_prepare_branch_changes": _tool_schema(
        "github_prepare_branch_changes",
        "Prépare une proposition chiffrée pour publier des fichiers sur une nouvelle branche GitHub dédiée. Cet outil ne pousse rien avant confirmation explicite dans ORIA. Les branches main, master, production et prod sont interdites comme branches de destination.",
        {
            "repository": {"type": "string", "description": "Dépôt GitHub propriétaire/nom."},
            "base_branch": {"type": "string", "description": "Branche existante servant de base."},
            "new_branch": {"type": "string", "description": "Nouvelle branche dédiée commençant par oria/."},
            "commit_message": {"type": "string", "description": "Message du commit."},
            "files": {
                "type": "array", "minItems": 1, "maxItems": 15,
                "items": {
                    "type": "object",
                    "properties": {
                        "path": {"type": "string"},
                        "content": {"type": "string"}
                    },
                    "required": ["path", "content"],
                    "additionalProperties": False
                }
            }
        },
        ["repository", "base_branch", "new_branch", "commit_message", "files"],
    ),
    "github_prepare_pull_request": _tool_schema(
        "github_prepare_pull_request",
        "Prépare une Pull Request GitHub depuis une branche source vers une branche cible. La PR n'est ouverte qu'après confirmation explicite. Cet outil ne fusionne jamais les branches.",
        {
            "repository": {"type": "string", "description": "Dépôt GitHub propriétaire/nom."},
            "head_branch": {"type": "string", "description": "Branche source déjà publiée."},
            "base_branch": {"type": "string", "description": "Branche cible de la Pull Request."},
            "title": {"type": "string", "description": "Titre de la Pull Request."},
            "body": {"type": "string", "description": "Description de la Pull Request."}
        },
        ["repository", "head_branch", "base_branch", "title", "body"],
    ),
    "supabase_prepare_ddl": _tool_schema(
        "supabase_prepare_ddl",
        "Prépare une opération SQL de structure dans Supabase. Seuls CREATE TABLE, ALTER TABLE ADD COLUMN et CREATE INDEX dans public sont autorisés. Les écritures de données, suppressions, modifications destructrices et transactions manuelles sont bloquées. Aucun SQL n'est exécuté avant confirmation.",
        {
            "project_ref": {"type": "string", "description": "Référence du projet Supabase autorisé."},
            "query": {"type": "string", "description": "Une seule instruction DDL non destructive."}
        },
        ["project_ref", "query"],
    ),
    "render_prepare_deploy": _tool_schema(
        "render_prepare_deploy",
        "Prépare une demande de déploiement manuel Render. Le déploiement ne démarre qu'après confirmation explicite dans ORIA. Aucun paramètre de service ni aucune variable d'environnement ne sera modifié.",
        {
            "service_id": {"type": "string", "description": "Identifiant d'un service Render."},
            "commit_id": {"type": ["string", "null"], "description": "SHA de commit à déployer, ou null pour le dernier commit."}
        },
        ["service_id", "commit_id"],
    ),

    "github_list_public_repositories": _tool_schema(
        "github_list_public_repositories",
        "Liste au maximum 10 dépôts GitHub publics récemment mis à jour. "
        "N'accède jamais aux dépôts privés. Lorsqu'un utilisateur demande de tester, "
        "vérifier, ouvrir ou lister Git/GitHub, appelle cet outil avant de répondre.",
        {
            "username": {
                "type": ["string", "null"],
                "description": "Nom d'utilisateur GitHub public à consulter, ou null pour le compte connecté.",
            },
        },
        ["username"],
    ),
    "github_get_repository": _tool_schema(
        "github_get_repository",
        "Inspecte les métadonnées d'un dépôt GitHub public. Lecture seule.",
        {"repository": {"type": "string", "description": "Dépôt au format propriétaire/nom."}},
        ["repository"],
    ),
    "github_list_repository_files": _tool_schema(
        "github_list_repository_files",
        "Explore l'arborescence des fichiers d'un dépôt GitHub public. Retourne au plus 100 entrées.",
        {
            "repository": {"type": "string", "description": "Dépôt au format propriétaire/nom."},
            "ref": {"type": ["string", "null"], "description": "Branche, tag ou commit ; null utilise la branche par défaut."},
            "path": {"type": ["string", "null"], "description": "Dossier à explorer ; null liste la racine."},
        },
        ["repository", "ref", "path"],
    ),
    "github_read_repository_file": _tool_schema(
        "github_read_repository_file",
        "Lit un fichier source d'un dépôt GitHub public. Les fichiers sensibles sont bloqués et les secrets connus expurgés.",
        {
            "repository": {"type": "string", "description": "Dépôt au format propriétaire/nom."},
            "path": {"type": "string", "description": "Chemin du fichier dans le dépôt."},
            "ref": {"type": ["string", "null"], "description": "Branche, tag ou commit ; null utilise la branche par défaut."},
        },
        ["repository", "path", "ref"],
    ),
    "github_list_branches": _tool_schema(
        "github_list_branches",
        "Liste les branches d'un dépôt GitHub public, avec le commit de tête et la protection de branche. Lecture seule.",
        {"repository": {"type": "string", "description": "Dépôt au format propriétaire/nom."}},
        ["repository"],
    ),
    "github_list_commits": _tool_schema(
        "github_list_commits",
        "Liste les commits récents d'un dépôt public, éventuellement filtrés par branche ou chemin.",
        {
            "repository": {"type": "string", "description": "Dépôt au format propriétaire/nom."},
            "ref": {"type": ["string", "null"], "description": "Branche ou commit ; null utilise la branche par défaut."},
            "path": {"type": ["string", "null"], "description": "Chemin à filtrer ; null retourne le dépôt entier."},
            "limit": {"type": "integer", "minimum": 1, "maximum": 20, "description": "Nombre maximal de commits, de 1 à 20."},
        },
        ["repository", "ref", "path", "limit"],
    ),
    "github_list_pull_requests": _tool_schema(
        "github_list_pull_requests",
        "Liste les Pull Requests d'un dépôt public, ouvertes, fermées ou toutes, et leurs branches source/cible. Lecture seule.",
        {
            "repository": {"type": "string", "description": "Dépôt au format propriétaire/nom."},
            "state": {"type": "string", "enum": ["open", "closed", "all"], "description": "État des Pull Requests."},
            "limit": {"type": "integer", "minimum": 1, "maximum": 20, "description": "Nombre maximal de Pull Requests, de 1 à 20."},
        },
        ["repository", "state", "limit"],
    ),
    "github_list_workflow_runs": _tool_schema(
        "github_list_workflow_runs",
        "Liste les exécutions GitHub Actions récentes d'un dépôt public, avec leur workflow, branche, statut et résultat. Lecture seule.",
        {
            "repository": {"type": "string", "description": "Dépôt au format propriétaire/nom."},
            "branch": {"type": ["string", "null"], "description": "Filtre optionnel par branche."},
            "limit": {"type": "integer", "minimum": 1, "maximum": 20, "description": "Nombre maximal d'exécutions, de 1 à 20."},
        },
        ["repository", "branch", "limit"],
    ),
    "supabase_list_projects": _tool_schema(
        "supabase_list_projects",
        "Liste les projets Supabase auxquels le compte connecté a accès. "
        "Ne lit aucune table et n'exécute aucune requête SQL. Lorsqu'un utilisateur "
        "demande de tester, vérifier ou lister Supabase, appelle cet outil avant de répondre.",
        {},
        [],
    ),
    "supabase_list_tables": _tool_schema(
        "supabase_list_tables",
        "Liste les tables et vues d'un schéma PostgreSQL Supabase au moyen du rôle read-only.",
        {
            "project_ref": {"type": "string", "description": "Référence du projet Supabase."},
            "schema": {"type": ["string", "null"], "description": "Schéma PostgreSQL ; null utilise public."},
        },
        ["project_ref", "schema"],
    ),
    "supabase_inspect_table": _tool_schema(
        "supabase_inspect_table",
        "Inspecte les colonnes, types, clés, contraintes, état RLS et politiques d'une table. Lecture seule.",
        {
            "project_ref": {"type": "string", "description": "Référence du projet Supabase."},
            "schema": {"type": "string", "description": "Schéma PostgreSQL."},
            "table_name": {"type": "string", "description": "Nom de la table."},
        },
        ["project_ref", "schema", "table_name"],
    ),
    "supabase_list_functions": _tool_schema(
        "supabase_list_functions",
        "Liste les fonctions et procédures d'un schéma PostgreSQL : signature, résultat, langage et indicateur SECURITY DEFINER. Lecture seule.",
        {
            "project_ref": {"type": "string", "description": "Référence du projet Supabase."},
            "schema": {"type": ["string", "null"], "description": "Schéma PostgreSQL ; null utilise public."},
        },
        ["project_ref", "schema"],
    ),
    "supabase_read_function": _tool_schema(
        "supabase_read_function",
        "Lit la définition SQL d'une fonction ou procédure PostgreSQL. Les définitions sont limitées et ne sont jamais exécutées.",
        {
            "project_ref": {"type": "string", "description": "Référence du projet Supabase."},
            "schema": {"type": "string", "description": "Schéma PostgreSQL."},
            "function_name": {"type": "string", "description": "Nom de la fonction ou procédure."},
            "arguments_signature": {"type": ["string", "null"], "description": "Signature des arguments pour distinguer les surcharges ; null retourne les premières définitions."},
        },
        ["project_ref", "schema", "function_name", "arguments_signature"],
    ),
    "supabase_list_triggers": _tool_schema(
        "supabase_list_triggers",
        "Liste les triggers d'un schéma PostgreSQL avec table, événement, timing et instruction d'action. Lecture seule.",
        {
            "project_ref": {"type": "string", "description": "Référence du projet Supabase."},
            "schema": {"type": ["string", "null"], "description": "Schéma PostgreSQL ; null utilise public."},
        },
        ["project_ref", "schema"],
    ),
    "supabase_list_indexes": _tool_schema(
        "supabase_list_indexes",
        "Liste les index d'un schéma PostgreSQL avec leur définition et leur table. Lecture seule.",
        {
            "project_ref": {"type": "string", "description": "Référence du projet Supabase."},
            "schema": {"type": ["string", "null"], "description": "Schéma PostgreSQL ; null utilise public."},
        },
        ["project_ref", "schema"],
    ),
    "supabase_readonly_query": _tool_schema(
        "supabase_readonly_query",
        "Exécute une requête SELECT ou WITH via l'endpoint Supabase read-only. Une seule instruction, 100 lignes maximum.",
        {
            "project_ref": {"type": "string", "description": "Référence du projet Supabase."},
            "query": {"type": "string", "description": "Une seule requête SELECT ou WITH, tables qualifiées par schéma."},
        },
        ["project_ref", "query"],
    ),
    "render_list_deploys": _tool_schema(
        "render_list_deploys",
        "Liste l'historique des déploiements d'un service Render et retourne leur statut, leur commit et leurs dates. Lecture seule.",
        {
            "service_id": {"type": "string", "description": "Identifiant du service Render obtenu depuis la liste des services."},
            "limit": {"type": "integer", "minimum": 1, "maximum": 20, "description": "Nombre de déploiements à retourner, de 1 à 20."},
        },
        ["service_id", "limit"],
    ),
    "render_list_logs": _tool_schema(
        "render_list_logs",
        "Récupère les journaux récents d'un service Render. Le propriétaire et l'identifiant du service doivent provenir de la connexion Render. Les secrets connus sont expurgés.",
        {
            "owner_id": {"type": "string", "description": "Identifiant du workspace Render retourné avec le service."},
            "service_id": {"type": "string", "description": "Identifiant du service Render."},
            "lookback_minutes": {"type": "integer", "minimum": 1, "maximum": 240, "description": "Période récente à consulter, en minutes (1 à 240)."},
            "limit": {"type": "integer", "minimum": 1, "maximum": 100, "description": "Nombre maximal de lignes, de 1 à 100."},
        },
        ["owner_id", "service_id", "lookback_minutes", "limit"],
    ),
    "render_list_services": _tool_schema(
        "render_list_services",
        "Liste les services du compte Render connecté et leur état non sensible. "
        "Ne déclenche aucun déploiement et ne modifie aucune configuration.",
        {},
        [],
    ),
}

_TOOL_PROVIDER = {
    "gmail_search_messages": "google",
    "gmail_read_message": "google",
    "gmail_read_thread": "google",
    "gmail_prepare_send": "google",
    "github_prepare_branch_changes": "github",
    "github_prepare_pull_request": "github",
    "github_list_public_repositories": "github",
    "github_get_repository": "github",
    "github_list_repository_files": "github",
    "github_read_repository_file": "github",
    "github_list_branches": "github",
    "github_list_commits": "github",
    "github_list_pull_requests": "github",
    "github_list_workflow_runs": "github",
    "supabase_prepare_ddl": "supabase",
    "supabase_list_projects": "supabase",
    "supabase_list_tables": "supabase",
    "supabase_inspect_table": "supabase",
    "supabase_list_functions": "supabase",
    "supabase_read_function": "supabase",
    "supabase_list_triggers": "supabase",
    "supabase_list_indexes": "supabase",
    "supabase_readonly_query": "supabase",
    "render_prepare_deploy": "render",
    "render_list_services": "render",
    "render_list_deploys": "render",
    "render_list_logs": "render",
}


class OriaPluginToolExecutor:
    """Exécuteur des lectures externes et de la préparation d'e-mails confirmables."""

    # Hard per-message ceiling shared by OpenAI and OpenRouter tool loops.
    # Keep this bounded; provider continuations are separately credit-reserved.
    MAX_CALLS_PER_TURN = 20
    MAX_MODEL_RESULT_CHARS = 24_000

    def __init__(self, user_id: str):
        self.user_id = str(user_id)

    @staticmethod
    def provider_intents(message: str) -> set[str]:
        text = str(message or "")
        return {
            provider
            for provider, pattern in _PROVIDER_INTENTS.items()
            if pattern.search(text)
        }

    def tools_for_message(self, message: str) -> list[dict[str, Any]]:
        requested = self.provider_intents(message)
        if not requested:
            return []
        connections = plugins.list_connections(user_id=self.user_id)
        by_provider = {
            str(row.get("provider")): row
            for row in connections
            if row.get("status") == "connected"
        }
        enabled = requested & set(by_provider)
        send_requested = gmail_send_requested(message)
        google_scopes = set(by_provider.get("google", {}).get("scopes") or [])
        gmail_send_allowed = (
            "https://www.googleapis.com/auth/gmail.send" in google_scopes
        )
        if send_requested and not gmail_send_allowed:
            enabled.discard("google")
        return [
            definition
            for name, definition in _TOOL_DEFINITIONS.items()
            if _TOOL_PROVIDER[name] in enabled
            and (
                name not in {
                    "github_prepare_branch_changes", "github_prepare_pull_request",
                    "supabase_prepare_ddl", "render_prepare_deploy",
                }
                or write_action_requested(
                    message,
                    _TOOL_PROVIDER[name],
                )
            )
            and not (
                name == "gmail_prepare_send"
                and not (send_requested and gmail_send_allowed)
            )
        ]

    def _connection_credentials(self, provider: str) -> dict[str, Any]:
        row = plugins._connection_row(self.user_id, provider)
        if not row or row.get("status") != "connected":
            raise plugins.PluginCredentialError(
                "Ce service n'est pas connecté ou doit être reconnecté dans ORIA Plugins."
            )
        credentials = plugins._decode_connection(row)
        return plugins._refresh_if_needed(row, credentials)

    def _audit_start(self, provider: str, tool_name: str) -> str:
        audit_id = str(uuid.uuid4())
        try:
            supabase.table("oria_plugin_action_logs").insert({
                "id": audit_id,
                "user_id": self.user_id,
                "provider": provider,
                "tool_name": tool_name,
                "status": "started",
            }).execute()
        except Exception as exc:
            # Pas d'action externe si la traçabilité ne peut pas être créée.
            raise RuntimeError(
                "La journalisation ORIA Plugins est indisponible ; action annulée."
            ) from exc
        return audit_id

    def _audit_finish(
        self,
        audit_id: str,
        *,
        status: str,
        resource_count: int = 0,
        error_code: str | None = None,
    ) -> None:
        try:
            supabase.table("oria_plugin_action_logs").update({
                "status": status,
                "resource_count": max(0, min(int(resource_count), 1000)),
                "error_code": (error_code or None),
            }).eq("id", audit_id).eq("user_id", self.user_id).execute()
        except Exception:
            # La tentative reste au statut "started", ce qui signale un
            # rapprochement nécessaire sans masquer le résultat utilisateur.
            logger.exception("ORIA_PLUGIN_AUDIT_UPDATE_FAILED tool_audit_id=%s", audit_id)

    @classmethod
    def _limit_model_result(cls, result: dict[str, Any]) -> dict[str, Any]:
        serialized = json.dumps(result, ensure_ascii=False, separators=(",", ":"))
        if len(serialized) <= cls.MAX_MODEL_RESULT_CHARS:
            return result
        return {
            "success": bool(result.get("success")),
            "truncated": True,
            "original_characters": len(serialized),
            "preview": serialized[: cls.MAX_MODEL_RESULT_CHARS - 500],
            "note": (
                "Le résultat complet dépassait la limite de sécurité du contexte. "
                "Cette prévisualisation est partielle ; réduisez le périmètre de la demande "
                "pour analyser un sous-ensemble."
            ),
        }

    @staticmethod
    def _headers(provider: str, token: str) -> dict[str, str]:
        headers = {"Authorization": f"Bearer {token}"}
        if provider == "github":
            headers.update({
                "Accept": "application/vnd.github+json",
                "X-GitHub-Api-Version": "2022-11-28",
            })
        return headers

    @staticmethod
    def _decode_gmail_body(payload: Any) -> str:
        pieces: list[str] = []

        def walk(part: Any) -> None:
            if not isinstance(part, dict):
                return
            mime_type = str(part.get("mimeType") or "").lower()
            body = part.get("body") if isinstance(part.get("body"), dict) else {}
            data = body.get("data")
            if mime_type == "text/plain" and isinstance(data, str):
                try:
                    padded = data + ("=" * (-len(data) % 4))
                    decoded = base64.urlsafe_b64decode(padded.encode("ascii"))
                    pieces.append(decoded.decode("utf-8", errors="replace"))
                except Exception:
                    pass
            for child in part.get("parts") or []:
                walk(child)

        walk(payload)
        return "\n".join(pieces).strip()[:8000]

    def _gmail_search(self, token: str, arguments: dict[str, Any]) -> dict[str, Any]:
        query = arguments.get("query")
        max_results = arguments.get("max_results")
        if not isinstance(query, str) or not query.strip() or len(query) > 500:
            raise ValueError("La requête Gmail est invalide.")
        if type(max_results) is not int or not 1 <= max_results <= 10:
            raise ValueError("max_results doit être compris entre 1 et 10.")
        result = plugins._http_json(
            "GET",
            "https://gmail.googleapis.com/gmail/v1/users/me/messages",
            headers=self._headers("google", token),
            params={"q": query.strip(), "maxResults": max_results},
        )
        messages = result.get("messages", []) if isinstance(result, dict) else []
        safe_messages = [
            {
                "id": str(item.get("id") or ""),
                "thread_id": str(item.get("threadId") or ""),
            }
            for item in messages[:10]
            if isinstance(item, dict) and item.get("id")
        ]
        return {"success": True, "count": len(safe_messages), "messages": safe_messages}

    def _gmail_read(self, token: str, arguments: dict[str, Any]) -> dict[str, Any]:
        message_id = arguments.get("message_id")
        if not isinstance(message_id, str) or re.fullmatch(r"[A-Za-z0-9_-]{1,200}", message_id) is None:
            raise ValueError("L'identifiant Gmail est invalide.")
        result = plugins._http_json(
            "GET",
            f"https://gmail.googleapis.com/gmail/v1/users/me/messages/{message_id}",
            headers=self._headers("google", token),
            params={"format": "full"},
        )
        if not isinstance(result, dict):
            raise RuntimeError("Gmail n'a pas retourné de message valide.")
        payload = result.get("payload") if isinstance(result.get("payload"), dict) else {}
        headers = payload.get("headers") if isinstance(payload.get("headers"), list) else []
        wanted = {"subject", "from", "to", "date"}
        safe_headers = {
            str(item.get("name") or "").lower(): str(item.get("value") or "")[:500]
            for item in headers
            if isinstance(item, dict) and str(item.get("name") or "").lower() in wanted
        }
        return {
            "success": True,
            "id": str(result.get("id") or message_id),
            "thread_id": str(result.get("threadId") or ""),
            "snippet": str(result.get("snippet") or "")[:1000],
            "headers": safe_headers,
            "body_text": self._decode_gmail_body(payload),
        }

    def _gmail_read_thread(self, token: str, arguments: dict[str, Any]) -> dict[str, Any]:
        thread_id = arguments.get("thread_id")
        if not isinstance(thread_id, str) or re.fullmatch(r"[A-Za-z0-9_-]{1,200}", thread_id) is None:
            raise ValueError("L'identifiant Gmail du fil est invalide.")
        result = plugins._http_json(
            "GET",
            f"https://gmail.googleapis.com/gmail/v1/users/me/threads/{thread_id}",
            headers=self._headers("google", token),
            params={"format": "full"},
        )
        if not isinstance(result, dict):
            raise RuntimeError("Gmail n'a pas retourné de conversation valide.")
        raw_messages = result.get("messages") or []
        messages = []
        for message in raw_messages[:25]:
            if not isinstance(message, dict):
                continue
            payload = message.get("payload") if isinstance(message.get("payload"), dict) else {}
            raw_headers = payload.get("headers") if isinstance(payload.get("headers"), list) else []
            wanted = {"subject", "from", "to", "cc", "date"}
            headers = {
                str(item.get("name") or "").lower(): str(item.get("value") or "")[:500]
                for item in raw_headers
                if isinstance(item, dict) and str(item.get("name") or "").lower() in wanted
            }
            messages.append({
                "id": str(message.get("id") or "")[:200],
                "internal_date": message.get("internalDate"),
                "snippet": str(message.get("snippet") or "")[:1000],
                "headers": headers,
                "body_text": self._decode_gmail_body(payload),
            })
        return {
            "success": True,
            "thread_id": str(result.get("id") or thread_id),
            "history_id": str(result.get("historyId") or "")[:100],
            "message_count": len(messages),
            "truncated": len(raw_messages) > 25,
            "messages": messages,
        }

    def _github_repositories(self, token: str, arguments: dict[str, Any]) -> dict[str, Any]:
        username = arguments.get("username")
        if username is None:
            identity = plugins._http_json(
                "GET", "https://api.github.com/user",
                headers=self._headers("github", token),
            )
            username = identity.get("login") if isinstance(identity, dict) else None
        if not isinstance(username, str) or re.fullmatch(r"[A-Za-z0-9-]{1,39}", username) is None:
            raise ValueError("Le nom d'utilisateur GitHub est invalide.")
        result = plugins._http_json(
            "GET",
            f"https://api.github.com/users/{username}/repos",
            headers=self._headers("github", token),
            params={"sort": "updated", "direction": "desc", "per_page": 10, "type": "public"},
        )
        repositories = result if isinstance(result, list) else []
        safe_repositories = []
        for repo in repositories[:10]:
            if not isinstance(repo, dict) or repo.get("private") is True:
                continue
            safe_repositories.append({
                "name": str(repo.get("full_name") or repo.get("name") or "")[:200],
                "description": str(repo.get("description") or "")[:500],
                "url": str(repo.get("html_url") or "")[:500],
                "language": str(repo.get("language") or "")[:80],
                "stars": int(repo.get("stargazers_count") or 0),
                "updated_at": repo.get("updated_at"),
            })
        return {"success": True, "username": username, "count": len(safe_repositories), "repositories": safe_repositories}

    @staticmethod
    def _github_repository_parts(value: Any) -> tuple[str, str]:
        if not isinstance(value, str) or len(value) > 120:
            raise ValueError("Le dépôt GitHub doit être au format propriétaire/nom.")
        parts = value.strip().split("/")
        if len(parts) != 2 or any(re.fullmatch(r"[A-Za-z0-9_.-]{1,100}", part) is None for part in parts):
            raise ValueError("Le dépôt GitHub doit être au format propriétaire/nom.")
        return parts[0], parts[1]

    @staticmethod
    def _github_sensitive_path(path: str) -> bool:
        blocked_names = {
            ".env", ".env.local", ".env.production", ".env.development",
            "id_rsa", "id_ed25519", "credentials.json", "service-account.json",
            "secrets.json", ".npmrc", ".pypirc", "known_hosts",
        }
        parts = [part.lower() for part in path.replace("\\", "/").split("/") if part]
        return any(
            part in blocked_names or part.startswith(".env.")
            or part.endswith((".pem", ".key", ".p12", ".pfx", ".jks"))
            for part in parts
        )

    @staticmethod
    def _redact_repository_content(content: str) -> str:
        patterns = [
            (r"-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z ]*PRIVATE KEY-----", "[REDACTED_PRIVATE_KEY]"),
            (r"\bsk-(?:proj-)?[A-Za-z0-9_-]{20,}\b", "[REDACTED_OPENAI_KEY]"),
            (r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{20,}\b", "[REDACTED_GITHUB_TOKEN]"),
            (r"\bgithub_pat_[A-Za-z0-9_]{20,}\b", "[REDACTED_GITHUB_TOKEN]"),
            (r"\bAKIA[0-9A-Z]{16}\b", "[REDACTED_AWS_KEY]"),
            (r"""(?i)(\b(?:service_role|client_secret|api_key|access_token|refresh_token|password)\b\s*[:=]\s*['"])[^'"]{8,}(['"])""", r"\1[REDACTED]\2"),
        ]
        redacted = content
        for pattern, replacement in patterns:
            redacted = re.sub(pattern, replacement, redacted)
        return redacted[:40_000]

    def _github_get_repository(self, token: str, arguments: dict[str, Any]) -> dict[str, Any]:
        owner, name = self._github_repository_parts(arguments.get("repository"))
        result = plugins._http_json(
            "GET", f"https://api.github.com/repos/{owner}/{name}",
            headers=self._headers("github", token),
        )
        if not isinstance(result, dict) or result.get("private") is True:
            raise ValueError("Ce connecteur GitHub V2 donne accès uniquement aux dépôts publics.")
        return {
            "success": True,
            "repository": str(result.get("full_name") or f"{owner}/{name}")[:200],
            "description": str(result.get("description") or "")[:1000],
            "url": str(result.get("html_url") or "")[:500],
            "default_branch": str(result.get("default_branch") or "main")[:200],
            "language": str(result.get("language") or "")[:100],
            "visibility": str(result.get("visibility") or "public")[:40],
            "archived": result.get("archived") is True,
            "stars": int(result.get("stargazers_count") or 0),
            "updated_at": result.get("updated_at"),
            "topics": [str(item)[:80] for item in (result.get("topics") or [])[:20]],
        }

    def _github_list_repository_files(self, token: str, arguments: dict[str, Any]) -> dict[str, Any]:
        owner, name = self._github_repository_parts(arguments.get("repository"))
        repo = plugins._http_json(
            "GET", f"https://api.github.com/repos/{owner}/{name}",
            headers=self._headers("github", token),
        )
        if not isinstance(repo, dict) or repo.get("private") is True:
            raise ValueError("Ce connecteur GitHub V2 donne accès uniquement aux dépôts publics.")
        ref = arguments.get("ref") or repo.get("default_branch") or "main"
        path = arguments.get("path") or ""
        if not isinstance(ref, str) or len(ref) > 200 or re.search(r"[\x00-\x20]", ref):
            raise ValueError("La référence GitHub est invalide.")
        if not isinstance(path, str) or len(path) > 500 or path.startswith("/") or ".." in path.split("/"):
            raise ValueError("Le chemin de dossier GitHub est invalide.")
        tree = plugins._http_json(
            "GET",
            f"https://api.github.com/repos/{owner}/{name}/git/trees/{url_quote(ref, safe='')}",
            headers=self._headers("github", token),
            params={"recursive": "1"},
        )
        if not isinstance(tree, dict):
            raise ValueError("L'arborescence GitHub est indisponible.")
        prefix = path.strip("/")
        entries = []
        for item in tree.get("tree") or []:
            if not isinstance(item, dict):
                continue
            item_path = str(item.get("path") or "")
            if prefix and not (item_path == prefix or item_path.startswith(prefix + "/")):
                continue
            if self._github_sensitive_path(item_path):
                continue
            entries.append({
                "path": item_path[:500],
                "type": str(item.get("type") or "")[:20],
                "size": int(item.get("size") or 0),
            })
        total = len(entries)
        return {
            "success": True, "repository": f"{owner}/{name}",
            "ref": str(ref)[:200], "path": prefix or "/",
            "count": min(total, 100),
            "truncated": bool(tree.get("truncated")) or total > 100,
            "files": entries[:100],
        }

    def _github_read_repository_file(self, token: str, arguments: dict[str, Any]) -> dict[str, Any]:
        owner, name = self._github_repository_parts(arguments.get("repository"))
        path, ref = arguments.get("path"), arguments.get("ref")
        if not isinstance(path, str) or not path.strip() or len(path) > 500 or path.startswith("/") or ".." in path.split("/"):
            raise ValueError("Le chemin du fichier GitHub est invalide.")
        if self._github_sensitive_path(path):
            raise ValueError("Ce type de fichier sensible ne peut pas être transmis au modèle.")
        repo = plugins._http_json(
            "GET", f"https://api.github.com/repos/{owner}/{name}",
            headers=self._headers("github", token),
        )
        if not isinstance(repo, dict) or repo.get("private") is True:
            raise ValueError("Ce connecteur GitHub V2 donne accès uniquement aux dépôts publics.")
        resolved_ref = ref or repo.get("default_branch") or "main"
        if not isinstance(resolved_ref, str) or len(resolved_ref) > 200 or re.search(r"[\x00-\x20]", resolved_ref):
            raise ValueError("La référence GitHub est invalide.")
        result = plugins._http_json(
            "GET",
            f"https://api.github.com/repos/{owner}/{name}/contents/{url_quote(path, safe='/')}",
            headers=self._headers("github", token),
            params={"ref": resolved_ref},
        )
        if not isinstance(result, dict) or result.get("type") != "file":
            raise ValueError("Le chemin demandé ne désigne pas un fichier.")
        size = int(result.get("size") or 0)
        if size > 512_000:
            raise ValueError("Le fichier dépasse la limite de lecture de 512 Ko.")
        if result.get("encoding") != "base64" or not isinstance(result.get("content"), str):
            raise ValueError("GitHub n'a pas fourni un contenu texte décodable.")
        try:
            raw = base64.b64decode(result["content"].replace("\n", ""))
            decoded = raw.decode("utf-8")
        except (ValueError, UnicodeDecodeError) as exc:
            raise ValueError("Le fichier demandé n'est pas un fichier texte UTF-8.") from exc
        safe_content = self._redact_repository_content(decoded)
        return {
            "success": True, "repository": f"{owner}/{name}",
            "path": str(result.get("path") or path)[:500],
            "ref": str(resolved_ref)[:200], "size_bytes": size,
            "content": safe_content, "truncated": len(decoded) > len(safe_content),
        }

    def _github_list_branches(self, token: str, arguments: dict[str, Any]) -> dict[str, Any]:
        owner, name = self._github_repository_parts(arguments.get("repository"))
        rows = plugins._http_json(
            "GET", f"https://api.github.com/repos/{owner}/{name}/branches",
            headers=self._headers("github", token),
            params={"per_page": 100},
        )
        branches = []
        for row in (rows if isinstance(rows, list) else [])[:100]:
            if not isinstance(row, dict):
                continue
            commit = row.get("commit") if isinstance(row.get("commit"), dict) else {}
            branches.append({
                "name": str(row.get("name") or "")[:200],
                "commit_sha": str(commit.get("sha") or "")[:100],
                "protected": row.get("protected") is True,
            })
        return {"success": True, "repository": f"{owner}/{name}", "count": len(branches), "branches": branches}

    def _github_list_commits(self, token: str, arguments: dict[str, Any]) -> dict[str, Any]:
        owner, name = self._github_repository_parts(arguments.get("repository"))
        ref = arguments.get("ref")
        path = arguments.get("path")
        limit = arguments.get("limit")
        if ref is not None and (not isinstance(ref, str) or len(ref) > 200 or re.search(r"[\x00-\x20]", ref)):
            raise ValueError("La référence GitHub est invalide.")
        if path is not None and (not isinstance(path, str) or len(path) > 500 or path.startswith("/") or ".." in path.split("/")):
            raise ValueError("Le chemin de commit GitHub est invalide.")
        if type(limit) is not int or not 1 <= limit <= 20:
            raise ValueError("La limite des commits doit être comprise entre 1 et 20.")
        params: dict[str, Any] = {"per_page": limit}
        if ref:
            params["sha"] = ref
        if path:
            params["path"] = path
        rows = plugins._http_json(
            "GET", f"https://api.github.com/repos/{owner}/{name}/commits",
            headers=self._headers("github", token), params=params,
        )
        commits = []
        for row in (rows if isinstance(rows, list) else [])[:20]:
            if not isinstance(row, dict):
                continue
            commit = row.get("commit") if isinstance(row.get("commit"), dict) else {}
            author = commit.get("author") if isinstance(commit.get("author"), dict) else {}
            commits.append({
                "sha": str(row.get("sha") or "")[:100],
                "short_sha": str(row.get("sha") or "")[:12],
                "message": str(commit.get("message") or "")[:1000],
                "author": str(author.get("name") or "")[:200],
                "date": author.get("date"),
                "url": str(row.get("html_url") or "")[:500],
            })
        return {
            "success": True, "repository": f"{owner}/{name}",
            "ref": ref, "path": path, "count": len(commits), "commits": commits,
        }

    def _github_list_pull_requests(self, token: str, arguments: dict[str, Any]) -> dict[str, Any]:
        owner, name = self._github_repository_parts(arguments.get("repository"))
        state = arguments.get("state")
        limit = arguments.get("limit")
        if state not in {"open", "closed", "all"}:
            raise ValueError("L'état des Pull Requests doit être open, closed ou all.")
        if type(limit) is not int or not 1 <= limit <= 20:
            raise ValueError("La limite des Pull Requests doit être comprise entre 1 et 20.")
        rows = plugins._http_json(
            "GET", f"https://api.github.com/repos/{owner}/{name}/pulls",
            headers=self._headers("github", token),
            params={"state": state, "sort": "updated", "direction": "desc", "per_page": limit},
        )
        pull_requests = []
        for row in (rows if isinstance(rows, list) else [])[:20]:
            if not isinstance(row, dict):
                continue
            head = row.get("head") if isinstance(row.get("head"), dict) else {}
            base = row.get("base") if isinstance(row.get("base"), dict) else {}
            user = row.get("user") if isinstance(row.get("user"), dict) else {}
            pull_requests.append({
                "number": row.get("number"),
                "title": str(row.get("title") or "")[:500],
                "state": str(row.get("state") or "")[:40],
                "draft": row.get("draft") is True,
                "author": str(user.get("login") or "")[:100],
                "head_branch": str(head.get("ref") or "")[:200],
                "base_branch": str(base.get("ref") or "")[:200],
                "updated_at": row.get("updated_at"),
                "url": str(row.get("html_url") or "")[:500],
            })
        return {"success": True, "repository": f"{owner}/{name}", "state": state, "count": len(pull_requests), "pull_requests": pull_requests}

    def _github_list_workflow_runs(self, token: str, arguments: dict[str, Any]) -> dict[str, Any]:
        owner, name = self._github_repository_parts(arguments.get("repository"))
        branch = arguments.get("branch")
        limit = arguments.get("limit")
        if branch is not None and (not isinstance(branch, str) or len(branch) > 200 or re.search(r"[\x00-\x20]", branch)):
            raise ValueError("La branche GitHub est invalide.")
        if type(limit) is not int or not 1 <= limit <= 20:
            raise ValueError("La limite des exécutions doit être comprise entre 1 et 20.")
        params: dict[str, Any] = {"per_page": limit}
        if branch:
            params["branch"] = branch
        result = plugins._http_json(
            "GET", f"https://api.github.com/repos/{owner}/{name}/actions/runs",
            headers=self._headers("github", token), params=params,
        )
        rows = result.get("workflow_runs", []) if isinstance(result, dict) else []
        runs = []
        for row in (rows if isinstance(rows, list) else [])[:20]:
            if not isinstance(row, dict):
                continue
            runs.append({
                "id": row.get("id"),
                "name": str(row.get("name") or "")[:200],
                "workflow_id": row.get("workflow_id"),
                "status": str(row.get("status") or "")[:80],
                "conclusion": str(row.get("conclusion") or "")[:80],
                "event": str(row.get("event") or "")[:80],
                "branch": str(row.get("head_branch") or "")[:200],
                "run_number": row.get("run_number"),
                "head_sha": str(row.get("head_sha") or "")[:100],
                "created_at": row.get("created_at"),
                "updated_at": row.get("updated_at"),
                "url": str(row.get("html_url") or "")[:500],
            })
        return {"success": True, "repository": f"{owner}/{name}", "count": len(runs), "workflow_runs": runs}

    def _supabase_projects(self, token: str) -> dict[str, Any]:
        result = plugins._http_json(
            "GET", "https://api.supabase.com/v1/projects",
            headers=self._headers("supabase", token),
        )
        projects = result if isinstance(result, list) else []
        safe_projects = []
        for project in projects[:20]:
            if not isinstance(project, dict):
                continue
            safe_projects.append({
                "id": str(project.get("id") or project.get("ref") or "")[:100],
                "name": str(project.get("name") or "")[:200],
                "region": str(project.get("region") or "")[:100],
                "status": str(project.get("status") or project.get("status_label") or "")[:100],
                "created_at": project.get("created_at"),
            })
        return {"success": True, "count": len(safe_projects), "projects": safe_projects}

    @staticmethod
    def _supabase_project_ref(value: Any) -> str:
        if not isinstance(value, str) or re.fullmatch(r"[a-z0-9]{10,30}", value) is None:
            raise ValueError("La référence du projet Supabase est invalide.")
        return value

    @staticmethod
    def _supabase_identifier(value: Any, label: str) -> str:
        if not isinstance(value, str) or re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]{0,62}", value) is None:
            raise ValueError(f"Le nom de {label} est invalide.")
        return value

    def _supabase_readonly_query(self, token: str, project_ref: str, query: str) -> list[dict[str, Any]]:
        project_ref = self._supabase_project_ref(project_ref)
        if not isinstance(query, str) or not query.strip() or len(query) > 12_000:
            raise ValueError("La requête SQL est vide ou trop volumineuse.")
        statement = query.strip()
        if statement.endswith(";"):
            statement = statement[:-1].rstrip()
        if ";" in statement:
            raise ValueError("Une seule instruction SQL est autorisée.")
        if re.match(r"(?is)^(select|with)\b", statement) is None:
            raise ValueError("Seules les requêtes SELECT et WITH en lecture seule sont autorisées.")
        forbidden = r"(?i)\b(insert|update|delete|merge|drop|alter|create|truncate|copy|grant|revoke|call|do|vacuum|analyze|refresh|comment|set|reset|discard|prepare|execute|into)\b"
        if re.search(forbidden, statement):
            raise ValueError("La requête contient une instruction interdite en mode lecture seule.")
        dangerous_functions = r"(?i)\b(pg_sleep|pg_notify|nextval|setval|dblink|lo_import|lo_export)\s*\("
        if re.search(dangerous_functions, statement):
            raise ValueError("Cette fonction PostgreSQL n'est pas autorisée depuis Oria Plugins.")
        bounded_query = f"SELECT * FROM ({statement}) AS oria_readonly_result LIMIT 100"
        result = plugins._http_json(
            "POST",
            f"https://api.supabase.com/v1/projects/{project_ref}/database/query/read-only",
            headers=self._headers("supabase", token),
            json={"query": bounded_query},
        )
        if isinstance(result, list):
            rows = result
        elif isinstance(result, dict):
            rows = result.get("data") or result.get("rows") or result.get("result") or []
        else:
            rows = []
        if isinstance(rows, dict):
            rows = [rows]
        return [item for item in rows[:100] if isinstance(item, dict)] if isinstance(rows, list) else []

    def _supabase_list_tables(self, token: str, arguments: dict[str, Any]) -> dict[str, Any]:
        project_ref = self._supabase_project_ref(arguments.get("project_ref"))
        schema = arguments.get("schema") or "public"
        schema = self._supabase_identifier(schema, "schéma")
        escaped_schema = schema.replace("'", "''")
        rows = self._supabase_readonly_query(
            token, project_ref,
            "SELECT table_schema, table_name, table_type "
            "FROM information_schema.tables "
            f"WHERE table_schema = '{escaped_schema}' "
            "AND table_type IN ('BASE TABLE', 'VIEW') "
            "ORDER BY table_name LIMIT 100",
        )
        tables = [{
            "schema": str(row.get("table_schema") or schema)[:63],
            "name": str(row.get("table_name") or "")[:63],
            "type": str(row.get("table_type") or "")[:40],
        } for row in rows]
        return {"success": True, "project_ref": project_ref, "schema": schema, "count": len(tables), "tables": tables}

    def _supabase_inspect_table(self, token: str, arguments: dict[str, Any]) -> dict[str, Any]:
        project_ref = self._supabase_project_ref(arguments.get("project_ref"))
        schema = self._supabase_identifier(arguments.get("schema"), "schéma")
        table = self._supabase_identifier(arguments.get("table_name"), "table")
        esc_schema, esc_table = schema.replace("'", "''"), table.replace("'", "''")
        columns = self._supabase_readonly_query(
            token, project_ref,
            "SELECT column_name, data_type, udt_name, is_nullable, column_default, "
            "character_maximum_length, ordinal_position "
            "FROM information_schema.columns "
            f"WHERE table_schema = '{esc_schema}' AND table_name = '{esc_table}' "
            "ORDER BY ordinal_position LIMIT 100",
        )
        constraints = self._supabase_readonly_query(
            token, project_ref,
            "SELECT c.conname AS name, c.contype AS type, pg_get_constraintdef(c.oid) AS definition "
            "FROM pg_catalog.pg_constraint c "
            "JOIN pg_catalog.pg_class t ON t.oid = c.conrelid "
            "JOIN pg_catalog.pg_namespace n ON n.oid = t.relnamespace "
            f"WHERE n.nspname = '{esc_schema}' AND t.relname = '{esc_table}' "
            "ORDER BY c.conname LIMIT 100",
        )
        policies = self._supabase_readonly_query(
            token, project_ref,
            "SELECT policyname, permissive, roles, cmd, qual AS using_expression, "
            "with_check AS check_expression FROM pg_catalog.pg_policies "
            f"WHERE schemaname = '{esc_schema}' AND tablename = '{esc_table}' "
            "ORDER BY policyname LIMIT 100",
        )
        rls_rows = self._supabase_readonly_query(
            token, project_ref,
            "SELECT c.relrowsecurity AS rls_enabled, c.relforcerowsecurity AS force_rls "
            "FROM pg_catalog.pg_class c "
            "JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace "
            f"WHERE n.nspname = '{esc_schema}' AND c.relname = '{esc_table}' LIMIT 1",
        )
        return {
            "success": True, "project_ref": project_ref,
            "schema": schema, "table": table,
            "exists": bool(columns or constraints or rls_rows),
            "rls": rls_rows[0] if rls_rows else {"rls_enabled": False, "force_rls": False},
            "columns": columns, "constraints": constraints, "policies": policies,
        }

    def _supabase_list_functions(self, token: str, arguments: dict[str, Any]) -> dict[str, Any]:
        project_ref = self._supabase_project_ref(arguments.get("project_ref"))
        schema = self._supabase_identifier(arguments.get("schema") or "public", "schéma")
        escaped_schema = schema.replace("'", "''")
        rows = self._supabase_readonly_query(
            token, project_ref,
            "SELECT p.proname AS name, "
            "pg_get_function_identity_arguments(p.oid) AS arguments, "
            "pg_get_function_result(p.oid) AS returns, "
            "l.lanname AS language, p.prosecdef AS security_definer, "
            "p.prokind AS kind "
            "FROM pg_catalog.pg_proc p "
            "JOIN pg_catalog.pg_namespace n ON n.oid = p.pronamespace "
            "JOIN pg_catalog.pg_language l ON l.oid = p.prolang "
            f"WHERE n.nspname = '{escaped_schema}' AND p.prokind IN ('f', 'p') "
            "ORDER BY p.proname LIMIT 50",
        )
        functions = [{
            "name": str(row.get("name") or "")[:128],
            "arguments": str(row.get("arguments") or "")[:1000],
            "returns": str(row.get("returns") or "")[:1000],
            "language": str(row.get("language") or "")[:40],
            "security_definer": row.get("security_definer") is True,
            "kind": str(row.get("kind") or "")[:5],
        } for row in rows]
        return {"success": True, "project_ref": project_ref, "schema": schema, "count": len(functions), "functions": functions}

    def _supabase_read_function(self, token: str, arguments: dict[str, Any]) -> dict[str, Any]:
        project_ref = self._supabase_project_ref(arguments.get("project_ref"))
        schema = self._supabase_identifier(arguments.get("schema"), "schéma")
        name = self._supabase_identifier(arguments.get("function_name"), "fonction")
        signature = arguments.get("arguments_signature")
        if signature is not None and (not isinstance(signature, str) or len(signature) > 1000):
            raise ValueError("La signature de fonction est invalide.")
        escaped_schema = schema.replace("'", "''")
        escaped_name = name.replace("'", "''")
        signature_filter = ""
        if signature is not None:
            escaped_signature = signature.replace("'", "''")
            signature_filter = f" AND pg_get_function_identity_arguments(p.oid) = '{escaped_signature}'"
        rows = self._supabase_readonly_query(
            token, project_ref,
            "SELECT p.proname AS name, "
            "pg_get_function_identity_arguments(p.oid) AS arguments, "
            "p.prosecdef AS security_definer, "
            "left(pg_get_functiondef(p.oid), 12000) AS definition "
            "FROM pg_catalog.pg_proc p "
            "JOIN pg_catalog.pg_namespace n ON n.oid = p.pronamespace "
            f"WHERE n.nspname = '{escaped_schema}' AND p.proname = '{escaped_name}'"
            f"{signature_filter} ORDER BY p.oid LIMIT 2",
        )
        functions = [{
            "name": str(row.get("name") or "")[:128],
            "arguments": str(row.get("arguments") or "")[:1000],
            "security_definer": row.get("security_definer") is True,
            "definition": self._redact_repository_content(str(row.get("definition") or ""))[:12_000],
        } for row in rows]
        return {
            "success": True, "project_ref": project_ref,
            "schema": schema, "function_name": name,
            "count": len(functions), "functions": functions,
            "truncated": len(functions) == 2 and signature is None,
        }

    def _supabase_list_triggers(self, token: str, arguments: dict[str, Any]) -> dict[str, Any]:
        project_ref = self._supabase_project_ref(arguments.get("project_ref"))
        schema = self._supabase_identifier(arguments.get("schema") or "public", "schéma")
        escaped_schema = schema.replace("'", "''")
        rows = self._supabase_readonly_query(
            token, project_ref,
            "SELECT trigger_name, event_object_table, event_manipulation, action_timing, "
            "action_orientation, action_statement "
            "FROM information_schema.triggers "
            f"WHERE trigger_schema = '{escaped_schema}' "
            "ORDER BY event_object_table, trigger_name LIMIT 100",
        )
        triggers = [{
            "name": str(row.get("trigger_name") or "")[:128],
            "table": str(row.get("event_object_table") or "")[:128],
            "event": str(row.get("event_manipulation") or "")[:40],
            "timing": str(row.get("action_timing") or "")[:40],
            "orientation": str(row.get("action_orientation") or "")[:40],
            "statement": self._redact_repository_content(str(row.get("action_statement") or ""))[:2000],
        } for row in rows]
        return {"success": True, "project_ref": project_ref, "schema": schema, "count": len(triggers), "triggers": triggers}

    def _supabase_list_indexes(self, token: str, arguments: dict[str, Any]) -> dict[str, Any]:
        project_ref = self._supabase_project_ref(arguments.get("project_ref"))
        schema = self._supabase_identifier(arguments.get("schema") or "public", "schéma")
        escaped_schema = schema.replace("'", "''")
        rows = self._supabase_readonly_query(
            token, project_ref,
            "SELECT schemaname, tablename, indexname, indexdef "
            "FROM pg_catalog.pg_indexes "
            f"WHERE schemaname = '{escaped_schema}' "
            "ORDER BY tablename, indexname LIMIT 100",
        )
        indexes = [{
            "schema": str(row.get("schemaname") or schema)[:63],
            "table": str(row.get("tablename") or "")[:128],
            "name": str(row.get("indexname") or "")[:128],
            "definition": self._redact_repository_content(str(row.get("indexdef") or ""))[:2000],
        } for row in rows]
        return {"success": True, "project_ref": project_ref, "schema": schema, "count": len(indexes), "indexes": indexes}

    def _render_services(self, token: str) -> dict[str, Any]:
        result = plugins._http_json(
            "GET", "https://api.render.com/v1/services",
            headers=self._headers("render", token),
            params={"limit": 20},
        )
        rows = result if isinstance(result, list) else []
        services = []
        for entry in rows[:20]:
            item = entry.get("service") if isinstance(entry, dict) and isinstance(entry.get("service"), dict) else entry
            if not isinstance(item, dict):
                continue
            details = item.get("serviceDetails") if isinstance(item.get("serviceDetails"), dict) else {}
            services.append({
                "id": str(item.get("id") or "")[:100],
                "name": str(item.get("name") or "")[:200],
                "type": str(item.get("type") or "")[:80],
                "region": str(details.get("region") or "")[:80],
                "plan": str(details.get("plan") or "")[:80],
                "owner_id": str(item.get("ownerId") or "")[:100],
                "suspended": item.get("suspended"),
                "updated_at": item.get("updatedAt"),
            })
        return {"success": True, "count": len(services), "services": services}

    @staticmethod
    def _render_identifier(value: Any, label: str) -> str:
        if not isinstance(value, str) or re.fullmatch(r"[A-Za-z0-9_-]{5,128}", value) is None:
            raise ValueError(f"L'identifiant {label} Render est invalide.")
        return value

    def _render_deploys(self, token: str, arguments: dict[str, Any]) -> dict[str, Any]:
        service_id = self._render_identifier(arguments.get("service_id"), "du service")
        limit = arguments.get("limit")
        if type(limit) is not int or not 1 <= limit <= 20:
            raise ValueError("La limite de déploiements doit être comprise entre 1 et 20.")
        rows = plugins._http_json(
            "GET", f"https://api.render.com/v1/services/{service_id}/deploys",
            headers=self._headers("render", token), params={"limit": limit},
        )
        deploys = []
        for row in (rows if isinstance(rows, list) else [])[:20]:
            item = row.get("deploy") if isinstance(row, dict) and isinstance(row.get("deploy"), dict) else row
            if not isinstance(item, dict):
                continue
            commit = item.get("commit") if isinstance(item.get("commit"), dict) else {}
            deploys.append({
                "id": str(item.get("id") or "")[:100],
                "status": str(item.get("status") or "")[:80],
                "trigger": str(item.get("trigger") or "")[:80],
                "commit_id": str(commit.get("id") or "")[:80],
                "commit_message": str(commit.get("message") or "")[:500],
                "started_at": item.get("startedAt"),
                "finished_at": item.get("finishedAt"),
                "created_at": item.get("createdAt"),
                "updated_at": item.get("updatedAt"),
            })
        return {"success": True, "service_id": service_id, "count": len(deploys), "deploys": deploys}

    def _render_logs(self, token: str, arguments: dict[str, Any]) -> dict[str, Any]:
        owner_id = self._render_identifier(arguments.get("owner_id"), "du workspace")
        service_id = self._render_identifier(arguments.get("service_id"), "du service")
        lookback = arguments.get("lookback_minutes")
        limit = arguments.get("limit")
        if type(lookback) is not int or not 1 <= lookback <= 240:
            raise ValueError("La période des journaux doit être comprise entre 1 et 240 minutes.")
        if type(limit) is not int or not 1 <= limit <= 100:
            raise ValueError("La limite des journaux doit être comprise entre 1 et 100.")
        end_time = datetime.now(timezone.utc)
        start_time = end_time - timedelta(minutes=lookback)
        result = plugins._http_json(
            "GET", "https://api.render.com/v1/logs",
            headers=self._headers("render", token),
            params={
                "ownerId": owner_id,
                "resource": [service_id],
                "startTime": start_time.isoformat(),
                "endTime": end_time.isoformat(),
                "direction": "backward",
                "limit": limit,
            },
        )
        rows = result.get("logs", []) if isinstance(result, dict) else []
        logs = []
        for row in (rows if isinstance(rows, list) else [])[:100]:
            if not isinstance(row, dict):
                continue
            raw_labels = row.get("labels") if isinstance(row.get("labels"), list) else []
            labels = [
                {"name": str(label.get("name") or "")[:80],
                 "value": str(label.get("value") or "")[:300]}
                for label in raw_labels[:20] if isinstance(label, dict)
            ]
            message = self._redact_repository_content(str(row.get("message") or ""))
            logs.append({
                "id": str(row.get("id") or "")[:100],
                "timestamp": row.get("timestamp"),
                "message": message[:3000],
                "labels": labels,
            })
        return {
            "success": True,
            "service_id": service_id,
            "count": len(logs),
            "has_more": bool(result.get("hasMore")) if isinstance(result, dict) else False,
            "logs": logs,
        }

    def execute(self, tool_name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        provider = _TOOL_PROVIDER.get(tool_name)
        if provider is None or tool_name not in _TOOL_DEFINITIONS:
            raise ValueError("Outil ORIA Plugins non autorisé.")
        if not isinstance(arguments, dict):
            raise ValueError("Arguments d'outil invalides.")

        audit_id = self._audit_start(provider, tool_name)
        try:
            credentials = self._connection_credentials(provider)
            token = str(credentials.get("access_token") or "")
            if not token:
                raise plugins.PluginCredentialError("La connexion doit être renouvelée.")

            if tool_name == "github_prepare_branch_changes":
                proposal = plugin_actions.prepare_github_branch_changes_action(
                    user_id=self.user_id, arguments=arguments
                )
                result = {
                    "success": True, "action_prepared": True,
                    "action_id": proposal["id"], "expires_at": proposal["expires_at"],
                    "next_step": "Une proposition complète est visible dans ORIA. Attends la confirmation explicite avant toute écriture GitHub.",
                }
            elif tool_name == "github_prepare_pull_request":
                proposal = plugin_actions.prepare_github_pull_request_action(
                    user_id=self.user_id, arguments=arguments
                )
                result = {
                    "success": True, "action_prepared": True,
                    "action_id": proposal["id"], "expires_at": proposal["expires_at"],
                    "next_step": "La Pull Request sera ouverte uniquement après confirmation explicite dans ORIA. Aucune fusion n'est effectuée.",
                }
            elif tool_name == "supabase_prepare_ddl":
                proposal = plugin_actions.prepare_supabase_ddl_action(
                    user_id=self.user_id, arguments=arguments
                )
                result = {
                    "success": True, "action_prepared": True,
                    "action_id": proposal["id"], "expires_at": proposal["expires_at"],
                    "next_step": "La requête DDL est en attente. Elle ne sera exécutée qu'après confirmation explicite dans ORIA.",
                }
            elif tool_name == "render_prepare_deploy":
                proposal = plugin_actions.prepare_render_deploy_action(
                    user_id=self.user_id, arguments=arguments
                )
                result = {
                    "success": True, "action_prepared": True,
                    "action_id": proposal["id"], "expires_at": proposal["expires_at"],
                    "next_step": "Le déploiement Render est en attente. Il ne démarrera qu'après confirmation explicite dans ORIA.",
                }
            elif tool_name == "gmail_prepare_send":
                connection = plugins._connection_row(self.user_id, "google")
                scopes = set(str(item) for item in ((connection or {}).get("scopes") or []))
                if "https://www.googleapis.com/auth/gmail.send" not in scopes:
                    raise ValueError("Autorise d'abord l'envoi Gmail dans Paramètres > Plugins.")
                proposal = plugin_actions.prepare_gmail_send_action(
                    user_id=self.user_id,
                    arguments=arguments,
                )
                result = {
                    "success": True,
                    "action_prepared": True,
                    "action_id": proposal["id"],
                    "expires_at": proposal["expires_at"],
                    "next_step": "Un aperçu a été créé dans ORIA. Attends la confirmation explicite de l'utilisateur avant tout envoi.",
                }
            elif tool_name == "gmail_search_messages":
                result = self._gmail_search(token, arguments)
            elif tool_name == "gmail_read_message":
                result = self._gmail_read(token, arguments)
            elif tool_name == "gmail_read_thread":
                result = self._gmail_read_thread(token, arguments)
            elif tool_name == "github_list_public_repositories":
                result = self._github_repositories(token, arguments)
            elif tool_name == "github_get_repository":
                result = self._github_get_repository(token, arguments)
            elif tool_name == "github_list_repository_files":
                result = self._github_list_repository_files(token, arguments)
            elif tool_name == "github_read_repository_file":
                result = self._github_read_repository_file(token, arguments)
            elif tool_name == "github_list_branches":
                result = self._github_list_branches(token, arguments)
            elif tool_name == "github_list_commits":
                result = self._github_list_commits(token, arguments)
            elif tool_name == "github_list_pull_requests":
                result = self._github_list_pull_requests(token, arguments)
            elif tool_name == "github_list_workflow_runs":
                result = self._github_list_workflow_runs(token, arguments)
            elif tool_name == "supabase_list_projects":
                result = self._supabase_projects(token)
            elif tool_name == "supabase_list_tables":
                result = self._supabase_list_tables(token, arguments)
            elif tool_name == "supabase_inspect_table":
                result = self._supabase_inspect_table(token, arguments)
            elif tool_name == "supabase_list_functions":
                result = self._supabase_list_functions(token, arguments)
            elif tool_name == "supabase_read_function":
                result = self._supabase_read_function(token, arguments)
            elif tool_name == "supabase_list_triggers":
                result = self._supabase_list_triggers(token, arguments)
            elif tool_name == "supabase_list_indexes":
                result = self._supabase_list_indexes(token, arguments)
            elif tool_name == "supabase_readonly_query":
                rows = self._supabase_readonly_query(
                    token, arguments.get("project_ref"), arguments.get("query")
                )
                result = {"success": True, "count": len(rows), "rows": rows}
            elif tool_name == "render_list_services":
                result = self._render_services(token)
            elif tool_name == "render_list_deploys":
                result = self._render_deploys(token, arguments)
            elif tool_name == "render_list_logs":
                result = self._render_logs(token, arguments)
            else:
                raise ValueError("Outil non autorisé.")

            count = int(result.get("count") or 1)
            self._audit_finish(audit_id, status="success", resource_count=count)
            return self._limit_model_result(result)
        except plugins.PluginReauthenticationRequired as exc:
            plugins.mark_connection_status(
                user_id=self.user_id, provider=provider, status="reauth_required"
            )
            self._audit_finish(audit_id, status="reauth_required", error_code="reauth_required")
            return {"success": False, "error": "La connexion a expiré ; reconnectez ce service dans ORIA Plugins."}
        except (plugins.PluginCredentialError, plugin_actions.PluginActionExecutionError, ValueError) as exc:
            self._audit_finish(
                audit_id, status="error",
                error_code=type(exc).__name__[:80],
            )
            return {"success": False, "error": str(exc)[:300]}
        except Exception as exc:
            self._audit_finish(
                audit_id, status="error",
                error_code=type(exc).__name__[:80],
            )
            logger.exception("ORIA_PLUGIN_TOOL_FAILED user_id=%s provider=%s tool=%s", self.user_id, provider, tool_name)
            return {"success": False, "error": "Le service externe n'a pas pu répondre à la demande."}
