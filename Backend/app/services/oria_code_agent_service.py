"""Oria-led coding agent: reviewable plans, Code-wallet billing and Runtime dispatch."""
from __future__ import annotations

import hashlib
import json
import os
import re
from datetime import datetime, timedelta, timezone
from pathlib import PurePosixPath
from typing import Any
from uuid import UUID, uuid4

from fastapi import HTTPException

from app.repositories.oria_code_agent_repository import (
    OriaCodeAgentRepository, OriaCodeAgentRepositoryError,
    OriaCodeInsufficientCreditsError,
)
from app.repositories.oria_code_repository import OriaCodeRepository
from app.repositories.oria_code_runtime_repository import OriaCodeRuntimeRepository
from app.repositories.oria_code_runtime_sync_repository import OriaCodeRuntimeSyncRepository
from app.services.oria_code_project_service import OriaCodeProjectService
from app.services.oria_code_runtime_service import OriaCodeRuntimeService
from app.services.token_billing_service import TokenBillingService, TokenBillingError
from app.services.token_billing_service import OpenRouterTokenBillingService
from app.services.oria_code_agent_registry import select_oria_code_agent
from app.services.oria_code_provider_service import (
    CodeProviderConfigurationError, make_openrouter_client, resolve_code_model,
)

_ALLOWED_COMMANDS = {"node", "npm", "pnpm", "yarn", "python", "py", "pytest", "pip", "uv", "git", "dotnet", "cargo", "go", "java", "javac", "php", "composer"}
_BLOCKED_PATH_PARTS = {".git", ".ssh", ".aws", ".azure", ".kube", ".docker", "node_modules", "vendor", ".venv", "venv", "env"}
_SECRET_NAMES = {".env", ".npmrc", ".netrc", ".pypirc", "id_rsa", "id_ed25519", "credentials.json", "service-account.json", "secrets.json"}
_SECRET_EXTENSIONS = {".pem", ".key", ".p12", ".pfx", ".keystore", ".jks"}
_TEXT_EXTENSIONS = {".py", ".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs", ".json", ".md", ".mdx", ".css", ".scss", ".html", ".htm", ".sql", ".yaml", ".yml", ".toml", ".ini", ".txt", ".sh", ".ps1", ".bat", ".xml", ".svg", ".java", ".go", ".rs", ".php", ".vue", ".svelte", ".graphql"}


def _safe_path(value: Any) -> str:
    raw = str(value or "").replace("\\", "/")
    if not raw or raw.startswith("/") or re.match(r"^[A-Za-z]:", raw) or "\x00" in raw:
        raise ValueError("Chemin de fichier non relatif.")
    parts = raw.split("/")
    if any(p in {"", ".", ".."} or p.endswith((".", " ")) for p in parts):
        raise ValueError("Chemin de fichier invalide.")
    lower = [p.lower() for p in parts]
    if any(p in _BLOCKED_PATH_PARTS for p in lower):
        raise ValueError("Le plan ne peut pas modifier un dossier système ou une dépendance.")
    filename = lower[-1]
    if filename in _SECRET_NAMES or filename.startswith(".env.") and filename not in {".env.example", ".env.sample", ".env.template"}:
        raise ValueError("Le plan ne peut pas lire ou modifier un secret de configuration.")
    if PurePosixPath(filename).suffix.lower() in _SECRET_EXTENSIONS:
        raise ValueError("Le plan ne peut pas modifier une clé ou un certificat privé.")
    if any(token in filename for token in ("access_token", "refresh_token", "private_key", "private-key", "credential")):
        raise ValueError("Le plan vise un nom de fichier sensible.")
    return PurePosixPath(*parts).as_posix()


def _parse_json_object(raw: str) -> dict[str, Any]:
    value = raw.strip()
    if value.startswith("```") and value.endswith("```"):
        value = re.sub(r"^```(?:json)?\s*|\s*```$", "", value, flags=re.IGNORECASE).strip()
    def no_duplicates(pairs):
        result = {}
        for key, item in pairs:
            if key in result:
                raise ValueError("Clé JSON dupliquée dans le plan.")
            result[key] = item
        return result
    parsed = json.loads(value, object_pairs_hook=no_duplicates)
    if not isinstance(parsed, dict):
        raise ValueError("Le plan doit être un objet JSON.")
    return parsed


class OriaCodeAgentService:
    MAX_CONTEXT_FILES = 24
    MAX_CONTEXT_CHARS = 65_000
    MAX_PLAN_BYTES = 240_000
    MAX_FILE_CHARS = 65_000
    MAX_FILES = 12
    MAX_DELETES = 8
    MAX_COMMANDS = 4

    def __init__(self, *, repository: Any | None = None, project_repository: Any | None = None,
                 sync_repository: Any | None = None, runtime_repository: Any | None = None,
                 runtime_service: Any | None = None, project_service: Any | None = None,
                 model_client_factory=None, openrouter_client_factory=None,
                 credit_repository=None, clock=None):
        self.repository = repository or OriaCodeAgentRepository()
        self.project_repository = project_repository or OriaCodeRepository()
        self.sync_repository = sync_repository or OriaCodeRuntimeSyncRepository()
        self.runtime_repository = runtime_repository or OriaCodeRuntimeRepository()
        self.runtime_service = runtime_service or OriaCodeRuntimeService(repository=self.runtime_repository)
        self.project_service = project_service or OriaCodeProjectService(repository=self.project_repository)
        self.model_client_factory = model_client_factory  # OpenAI adapter / test seam
        self.openrouter_client_factory = openrouter_client_factory
        self.credit_repository = credit_repository  # resolved lazily in production
        self.clock = clock or (lambda: datetime.now(timezone.utc))

    @staticmethod
    def _uuid(value: Any, label: str) -> str:
        try:
            return str(UUID(str(value)))
        except (ValueError, TypeError, AttributeError) as exc:
            raise HTTPException(422, f"Identifiant {label} invalide.") from exc

    def _project(self, owner: str, project_id: str) -> dict[str, Any]:
        try:
            row = self.project_repository.get_project(owner, project_id)
        except Exception as exc:
            raise HTTPException(503, "Le projet Oria Code est temporairement indisponible.") from exc
        if row is None:
            raise HTTPException(404, "Projet Oria Code introuvable.")
        if row.get("status") == "archived":
            raise HTTPException(409, "Ce projet est archivé.")
        return row

    def _load_context(self, owner: str, project: str) -> list[dict[str, str]]:
        try:
            checkpoint = self.sync_repository.get_latest_checkpoint(owner, project)
        except Exception as exc:
            raise HTTPException(503, "Impossible de lire le dernier checkpoint confirmé du projet.") from exc
        if not checkpoint:
            return []
        manifest = checkpoint.get("manifest") if isinstance(checkpoint.get("manifest"), dict) else {}
        entries = manifest.get("files") if isinstance(manifest.get("files"), dict) else {}
        selected: list[dict[str, str]] = []
        used = 0
        for path, item in sorted(entries.items(), key=lambda pair: (0 if PurePosixPath(pair[0]).name.lower() in {"package.json", "pyproject.toml", "readme.md", "tsconfig.json"} else 1, pair[0])):
            if len(selected) >= self.MAX_CONTEXT_FILES or not isinstance(item, dict):
                continue
            try:
                safe = _safe_path(path)
                ext = PurePosixPath(safe).suffix.lower()
                size = int(item.get("size") or 0)
                if ext not in _TEXT_EXTENSIONS or size < 0 or size > 24_000:
                    continue
                storage_path = str(item.get("storage_path") or "")
                if not storage_path.startswith(f"{owner}/{project}/objects/"):
                    continue
                content = self.sync_repository.download_object(storage_path)
                digest = hashlib.sha256(content).hexdigest()
                if len(content) != size or digest != str(item.get("sha256") or ""):
                    continue
                decoded = content.decode("utf-8")
            except (ValueError, UnicodeError, OSError):
                continue
            except Exception:
                continue
            remaining = self.MAX_CONTEXT_CHARS - used
            if remaining <= 0:
                break
            decoded = decoded[:remaining]
            selected.append({"path": safe, "content": decoded})
            used += len(decoded)
        return selected

    @staticmethod
    def _validate_plan(value: dict[str, Any]) -> dict[str, Any]:
        expected = {"summary", "files", "delete_files", "commands", "notes"}
        if set(value) != expected:
            raise ValueError("Le plan Oria Code ne respecte pas le contrat attendu.")
        summary = value.get("summary")
        if not isinstance(summary, str) or not summary.strip() or len(summary) > 1200:
            raise ValueError("Résumé du plan invalide.")
        files = value.get("files")
        deletes = value.get("delete_files")
        commands = value.get("commands")
        notes = value.get("notes")
        if not isinstance(files, list) or len(files) > OriaCodeAgentService.MAX_FILES:
            raise ValueError("Nombre de fichiers du plan hors limites.")
        if not isinstance(deletes, list) or len(deletes) > OriaCodeAgentService.MAX_DELETES:
            raise ValueError("Nombre de suppressions du plan hors limites.")
        if not isinstance(commands, list) or len(commands) > OriaCodeAgentService.MAX_COMMANDS:
            raise ValueError("Nombre de commandes du plan hors limites.")
        if not isinstance(notes, list) or len(notes) > 8 or any(not isinstance(x, str) or len(x) > 500 for x in notes):
            raise ValueError("Notes du plan invalides.")
        normalized_files = []
        seen = set()
        for entry in files:
            if not isinstance(entry, dict) or set(entry) != {"path", "content"}:
                raise ValueError("Entrée de fichier invalide dans le plan.")
            path = _safe_path(entry["path"])
            content = entry["content"]
            if not isinstance(content, str) or len(content) > OriaCodeAgentService.MAX_FILE_CHARS:
                raise ValueError("Contenu de fichier vide, invalide ou trop volumineux.")
            if path in seen:
                raise ValueError("Le plan contient deux écritures sur le même fichier.")
            seen.add(path)
            normalized_files.append({"path": path, "content": content})
        normalized_deletes = []
        for item in deletes:
            path = _safe_path(item)
            if path in seen or path in normalized_deletes:
                raise ValueError("Le plan contient un chemin dupliqué.")
            normalized_deletes.append(path)
        normalized_commands = []
        for item in commands:
            if not isinstance(item, dict) or set(item) != {"command", "args", "working_directory", "timeout_seconds"}:
                raise ValueError("Commande invalide dans le plan.")
            command = item.get("command")
            args = item.get("args")
            cwd = item.get("working_directory")
            timeout = item.get("timeout_seconds")
            if not isinstance(command, str) or command.lower() not in _ALLOWED_COMMANDS:
                raise ValueError("Le plan demande un programme non autorisé.")
            if not isinstance(args, list) or len(args) > 50 or any(not isinstance(x, str) or len(x) > 500 for x in args):
                raise ValueError("Arguments de commande invalides.")
            if any(re.search(r"[\r\n&|<>^()%!\"]", arg) for arg in args):
                raise ValueError("Caractère de commande interdit dans les arguments.")
            normalized_args = [arg.strip().lower() for arg in args]
            if command.lower() == "git" and normalized_args and normalized_args[0] in {
                "push", "commit", "clone", "fetch", "pull", "checkout", "switch",
                "reset", "rebase", "merge", "tag", "clean", "branch",
            }:
                raise ValueError("Les opérations Git modifiant ou publiant le dépôt sont interdites depuis Oria Code.")
            if command.lower() in {"npm", "pnpm", "yarn"}:
                allowed_package_actions = {"test", "run"}
                if not normalized_args or normalized_args[0] not in allowed_package_actions:
                    raise ValueError("Seuls les scripts de test ou de vérification autorisés peuvent être lancés.")
                if normalized_args[0] == "run" and (len(normalized_args) < 2 or normalized_args[1] not in {"build", "lint", "typecheck", "check", "test"}):
                    raise ValueError("Ce script de package n'est pas autorisé par Oria Code.")
            if command.lower() in {"pip", "uv", "composer"} and normalized_args and normalized_args[0] in {
                "install", "uninstall", "add", "remove", "sync", "publish",
            }:
                raise ValueError("Les installations et publications de dépendances sont désactivées dans ce lot Oria Code.")
            if not isinstance(cwd, str) or (cwd != "." and _safe_path(cwd) != cwd.replace("\\", "/")):
                raise ValueError("Répertoire de travail invalide.")
            if type(timeout) is not int or not 1 <= timeout <= 900:
                raise ValueError("Durée de commande invalide.")
            normalized_commands.append({
                "command": command.lower(), "args": args,
                "working_directory": cwd, "timeout_seconds": timeout,
            })
        normalized = {
            "summary": summary.strip(), "files": normalized_files,
            "delete_files": normalized_deletes,
            "commands": normalized_commands,
            "notes": [x.strip() for x in notes if x.strip()],
        }
        if len(json.dumps(normalized, ensure_ascii=False).encode("utf-8")) > OriaCodeAgentService.MAX_PLAN_BYTES:
            raise ValueError("Le plan dépasse la limite de transfert Runtime.")
        return normalized

    def get_latest_pending_plan(self, user_id: str, project_id: str) -> dict[str, Any] | None:
        owner = self._uuid(user_id, "utilisateur")
        project = self._uuid(project_id, "projet")
        self._project(owner, project)
        try:
            row = self.repository.get_latest_pending_plan(owner, project)
        except Exception as exc:
            raise HTTPException(503, "Le dernier plan Oria est temporairement indisponible.") from exc
        if not row or row.get("status") != "pending_review":
            return None
        try:
            expires = datetime.fromisoformat(str(row.get("expires_at") or "").replace("Z", "+00:00"))
            if expires <= self.clock():
                return None
        except ValueError:
            return None
        plan = row.get("plan") if isinstance(row.get("plan"), dict) else {}
        digest = hashlib.sha256(json.dumps(plan, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()
        if digest != str(row.get("plan_sha256") or ""):
            raise HTTPException(409, "L'intégrité du dernier plan Oria n'a pas pu être confirmée.")
        return {
            "id": row.get("id"), **plan, "status": "pending_review",
            "expires_at": row.get("expires_at"), "plan_sha256": digest,
        }

    def _active_pack_id(self, owner: str) -> str:
        """Read the real active subscription wallet; Code credits are separate."""
        repository = self.credit_repository
        if repository is None:
            try:
                from app.core.supabase import supabase
                from app.repositories.supabase_credit_repository import SupabaseCreditRepository
                repository = SupabaseCreditRepository(supabase)
                self.credit_repository = repository
            except Exception as exc:
                raise HTTPException(503, "Impossible de vérifier le pack ORIA actif.") from exc
        try:
            wallet = repository.get_wallet(owner)
        except Exception as exc:
            raise HTTPException(503, "Le portefeuille du pack ORIA est temporairement indisponible.") from exc
        if isinstance(wallet, dict):
            active = wallet.get("is_pack_active", wallet.get("pack_active", False))
            pack_id = wallet.get("pack_id")
        else:
            active = getattr(wallet, "is_pack_active", False)
            pack_id = getattr(wallet, "pack_id", None)
        if not active or not isinstance(pack_id, str) or not pack_id.strip():
            raise HTTPException(403, "Un pack ORIA actif est nécessaire pour utiliser Oria Code.")
        return pack_id.strip()

    def create_plan(self, user_id: str, project_id: str, prompt: str, request_key: str) -> dict[str, Any]:
        owner = self._uuid(user_id, "utilisateur")
        project = self._uuid(project_id, "projet")
        self._project(owner, project)
        clean_prompt = str(prompt or "").strip()
        if not 1 <= len(clean_prompt) <= 32000:
            raise HTTPException(422, "La demande doit contenir entre 1 et 32 000 caractères.")
        key = str(request_key or "").strip()
        if not re.fullmatch(r"[A-Za-z0-9._:-]{8,120}", key):
            raise HTTPException(422, "Clé d'idempotence invalide.")
        try:
            existing = self.repository.get_plan_by_request(owner, project, key)
        except Exception as exc:
            raise HTTPException(503, "Impossible de vérifier la demande précédente Oria Code.") from exc
        if existing:
            if existing.get("status") != "pending_review":
                raise HTTPException(409, "Cette clé de demande a déjà été utilisée.")
            stored_plan = existing.get("plan") if isinstance(existing.get("plan"), dict) else {}
            return {
                "success": True, "created": False,
                "plan": {"id": existing.get("id"), **stored_plan,
                         "status": existing.get("status"), "expires_at": existing.get("expires_at"),
                         "plan_sha256": existing.get("plan_sha256")},
                "billing": None, "wallet": self.repository.get_wallet(owner),
                "context": {"source": "latest_confirmed_cloud_checkpoint", "files_included": None},
            }
        pack_id = self._active_pack_id(owner)
        try:
            selection = resolve_code_model(pack_id)
        except CodeProviderConfigurationError as exc:
            raise HTTPException(403, str(exc)) from exc

        context = self._load_context(owner, project)
        context_text = "\n\n".join(f"--- FILE: {item['path']} ---\n{item['content']}" for item in context)
        model = selection.oria_model
        api_model = selection.api_model
        provider = selection.provider.value
        max_output = 6000
        agent_prompt = (
            "Tu es l'agent de développement Oria Code. Oria reste l'unique cerveau et choisit cet agent "
            "selon le fournisseur actif et le pack de l'utilisateur. OpenCode est uniquement l'environnement "
            "d'exécution local piloté par le Runtime ; ne lui délègue jamais le choix des modèles, fournisseurs "
            "ou agents. Tu analyses la demande et proposes un plan de modifications ; tu ne prétends jamais "
            "avoir modifié le PC. Le Runtime local n'exécutera le plan qu'après validation explicite de l'utilisateur.\n"
            "Retourne UNIQUEMENT un objet JSON valide de forme exacte : "
            '{"summary":"...","files":[{"path":"relative/path","content":"CONTENU COMPLET"}],'
            '"delete_files":["relative/path"],"commands":[{"command":"npm","args":["run","build"],'
            '"working_directory":".","timeout_seconds":300}],"notes":["..."]}.\n'
            "Règles : écris le contenu COMPLET de chaque fichier modifié ; n'inclus jamais .env, clés, secrets, "
            "données privées, .git, node_modules, venv ou dépendances ; ne modifie pas l'environnement global du PC ; "
            "limite les commandes au strict nécessaire parmi node,npm,pnpm,yarn,python,py,pytest,pip,uv,git,dotnet,cargo,go,java,javac,php,composer ; "
            "n'utilise jamais de shell, powershell, cmd, scripts d'installation globaux, sudo ou accès réseau arbitraire ; "
            "les suppressions doivent être indispensables ; préfère les modifications minimales ; si la demande manque de contexte, "
            "retourne files=[], delete_files=[], commands=[] et explique dans notes ce qu'il faut préciser.\n\n"
            f"PROJET : {project}\nPACK ORIA ACTIF : {pack_id}\nFOURNISSEUR : {provider}\n"
            f"AGENT ORIA : développeur ({model})\nDEMANDE UTILISATEUR :\n{clean_prompt}\n\n"
            f"DERNIER CONTEXTE DU CHECKPOINT CLOUD CONFIRMÉ ({len(context)} fichiers maximum) :\n"
            f"{context_text or '[Aucun checkpoint de code lisible. Projet vide ou première synchronisation non effectuée.]'}"
        )
        estimate_input = max(1, (len(agent_prompt) + 2) // 3)
        if estimate_input > 50000:
            raise HTTPException(413, "Le contexte du projet dépasse la limite de planification Oria Code.")

        # Validate provider configuration before reserving any Code credits.
        try:
            if provider == "openai":
                if self.model_client_factory is None:
                    from app.services.openai_service import OpenAIService
                    client = OpenAIService()
                else:
                    client = self.model_client_factory()
            else:
                client = (
                    self.openrouter_client_factory(selection)
                    if self.openrouter_client_factory is not None
                    else make_openrouter_client(selection)
                )
        except Exception as exc:
            raise HTTPException(503, "Le fournisseur IA Oria Code actif n'est pas correctement configuré.") from exc

        try:
            if provider == "openai":
                reserved, api_cost = TokenBillingService.estimate_reservation(
                    model=model, estimated_input_tokens=estimate_input,
                    max_output_tokens=max_output, web_enabled=False, include_api_cost=True,
                )
                quote = None
            else:
                quote = OpenRouterTokenBillingService.estimate_reservation(
                    provider_model=api_model,
                    estimated_input_tokens=estimate_input,
                    max_output_tokens=max_output,
                    web_enabled=False,
                )
                reserved = quote.reserved_credits
                api_cost = quote.reserved_api_cost_xaf
        except TokenBillingError as exc:
            raise HTTPException(503, "Le devis IA Oria Code est indisponible pour le fournisseur actif.") from exc

        reservation_id = str(uuid4())
        reservation_metadata = {
            "project_id": project, "request_key": key,
            "provider": provider, "pack_id": pack_id,
            "oria_model": model, "api_model": api_model,
            "estimated_api_cost_xaf": str(api_cost),
        }
        try:
            self.repository.reserve(owner, reservation_id, reserved, reservation_metadata)
        except OriaCodeInsufficientCreditsError as exc:
            raise HTTPException(402, "Crédits Oria Code insuffisants. Recharge le portefeuille Code pour lancer un agent.") from exc
        except Exception as exc:
            raise HTTPException(503, "Le portefeuille Oria Code est indisponible.") from exc

        try:
            if provider == "openai":
                response = client.chat(
                    model=api_model, message=agent_prompt, web=False, attachments=[], history=[],
                    reasoning_mode="balanced", visual_mode=False, artifact_types=None,
                    max_output_tokens=max_output, plugin_user_id=None, plugin_billing=None,
                )
            else:
                response = client.chat(
                    model=api_model, message=agent_prompt, web=False, attachments=[], history=[],
                    reasoning_mode="balanced", visual_mode=False, artifact_types=None,
                    max_completion_tokens=max_output, plugin_user_id=None, plugin_billing=None,
                )
        except Exception as exc:
            try:
                self.repository.mark_uncertain(owner, reservation_id, f"{provider}_provider_error:{type(exc).__name__}")
            except Exception:
                pass
            raise HTTPException(503, "La génération Oria Code est interrompue. La réservation reste en rapprochement pour éviter un double débit.") from exc

        if not isinstance(response, dict) or not isinstance(response.get("usage"), dict):
            try:
                self.repository.mark_uncertain(owner, reservation_id, "missing_provider_usage")
            except Exception:
                pass
            raise HTTPException(503, "Usage IA incomplet : la réservation Code est conservée pour rapprochement.")

        try:
            if provider == "openai":
                billing = TokenBillingService.calculate_from_openai_result({
                    "model": model,
                    "openai_model": response.get("openai_model") or api_model,
                    "usage": response.get("usage"), "web_search_calls": 0,
                })
            else:
                billing = OpenRouterTokenBillingService.calculate(response)
            if billing.credits > reserved:
                raise TokenBillingError("Le coût réel dépasse la réservation Oria Code.")
            settlement_metadata = {
                **reservation_metadata,
                "model": billing.model,
                "input_tokens": billing.input_tokens,
                "output_tokens": billing.output_tokens,
                "reasoning_tokens": billing.reasoning_tokens,
                "response_id": response.get("response_id"),
            }
            self.repository.settle(
                owner, reservation_id, billing.credits,
                str(billing.total_cost_xaf), settlement_metadata,
            )
        except Exception as exc:
            try:
                self.repository.mark_uncertain(owner, reservation_id, f"settlement_error:{type(exc).__name__}")
            except Exception:
                pass
            raise HTTPException(503, "La consommation IA doit être rapprochée avant de poursuivre.") from exc
        raw = str(response.get("message") or response.get("output_text") or "")
        try:
            plan = self._validate_plan(_parse_json_object(raw))
        except (ValueError, TypeError, json.JSONDecodeError) as exc:
            raise HTTPException(502, "L'agent Oria n'a pas produit un plan structuré sûr. Les crédits consommés correspondent à l'appel IA effectué.") from exc
        digest = hashlib.sha256(json.dumps(plan, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()
        expires = (self.clock() + timedelta(minutes=45)).isoformat()
        try:
            row, created = self.repository.create_plan(
                user_id=owner, project_id=project, request_key=key,
                prompt=clean_prompt, plan=plan, plan_sha256=digest, expires_at=expires,
            )
        except Exception as exc:
            raise HTTPException(503, "Le plan Oria a été généré mais n'a pas pu être enregistré.") from exc
        wallet = self.repository.get_wallet(owner)
        return {
            "success": True, "created": created,
            "plan": {"id": row.get("id"), "summary": plan["summary"], "files": plan["files"],
                     "delete_files": plan["delete_files"], "commands": plan["commands"], "notes": plan["notes"],
                     "status": row.get("status"), "expires_at": row.get("expires_at"), "plan_sha256": digest},
            "billing": {"provider": provider, "pack_id": pack_id,
                        "model": model, "api_model": api_model,
                        "credits_consumed": billing.credits, "api_cost_xaf": str(billing.total_cost_xaf),
                        "provider_model": billing.model, "input_tokens": billing.input_tokens,
                        "output_tokens": billing.output_tokens},
            "wallet": wallet,
            "context": {"source": "latest_confirmed_cloud_checkpoint", "files_included": len(context)},
        }

    @staticmethod
    def _device_is_online(device: dict[str, Any], now: datetime) -> bool:
        if device.get("status") != "active" or not device.get("last_seen_at"):
            return False
        try:
            seen = datetime.fromisoformat(str(device["last_seen_at"]).replace("Z", "+00:00"))
            if seen.tzinfo is None:
                seen = seen.replace(tzinfo=timezone.utc)
            return (now - seen.astimezone(timezone.utc)).total_seconds() <= 180
        except (ValueError, TypeError):
            return False

    def apply_plan(self, user_id: str, project_id: str, plan_id: str) -> dict[str, Any]:
        owner = self._uuid(user_id, "utilisateur")
        project = self._uuid(project_id, "projet")
        plan_key = self._uuid(plan_id, "plan")
        self._project(owner, project)
        row = self.repository.get_plan(owner, project, plan_key)
        if not row:
            raise HTTPException(404, "Plan Oria introuvable.")
        if row.get("status") != "pending_review":
            raise HTTPException(409, "Ce plan a déjà été appliqué, annulé ou n'est plus disponible.")
        stored_plan = row.get("plan") if isinstance(row.get("plan"), dict) else None
        if stored_plan is None:
            raise HTTPException(409, "Le plan enregistré est invalide.")
        calculated_hash = hashlib.sha256(
            json.dumps(stored_plan, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
        ).hexdigest()
        if calculated_hash != str(row.get("plan_sha256") or ""):
            raise HTTPException(409, "L'intégrité du plan Oria n'a pas pu être confirmée.")
        try:
            expires = datetime.fromisoformat(str(row.get("expires_at")).replace("Z", "+00:00"))
            if expires <= self.clock():
                raise HTTPException(410, "Ce plan a expiré. Génère une nouvelle proposition Oria.")
        except ValueError:
            raise HTTPException(503, "La date d'expiration du plan est invalide.")
        try:
            devices = self.runtime_repository.list_devices(owner)
        except Exception as exc:
            raise HTTPException(503, "Le registre des appareils Oria est indisponible.") from exc
        online = [item for item in devices if self._device_is_online(item, self.clock())]
        if not online:
            raise HTTPException(409, "Aucun Runtime Oria n'est connecté. Démarre Oria Runtime sur ton PC et réessaie.")
        online.sort(key=lambda item: str(item.get("last_seen_at") or ""), reverse=True)
        device = online[0]
        try:
            task, _created = self.project_service.create_task(
                owner, project, str(row.get("prompt") or "Demande Oria Code"),
                f"oria-code-agent-{plan_key}",
            )
            lease_token = str(uuid4())
            updated = self.repository.mark_plan_dispatched(owner, project, plan_key, str(task["id"]), str(device["id"]))
            if updated is None:
                try:
                    self.project_service.cancel_task(owner, str(task["id"]))
                except Exception:
                    pass
                raise HTTPException(409, "Le plan a été pris en charge par une autre demande.")
            try:
                message = self.runtime_service.enqueue_message(
                    device_id=str(device["id"]), user_id=owner, project_id=project,
                    message_type="task", idempotency_key=f"oria-code-agent-{plan_key}",
                    payload={
                        "task_id": str(task["id"]), "operation": "workspace.apply_plan",
                        "plan_id": plan_key, "plan_sha256": row.get("plan_sha256"),
                        "plan": row.get("plan") if isinstance(row.get("plan"), dict) else {},
                        "lease_token": lease_token,
                    },
                )
            except Exception:
                # Mark the queued task cancelled and make the reviewed plan retryable.
                try:
                    self.project_service.cancel_task(owner, str(task["id"]))
                except Exception:
                    pass
                try:
                    self.repository.reset_plan_pending(owner, project, plan_key, str(task["id"]))
                except Exception:
                    pass
                raise
        except HTTPException:
            raise
        except Exception as exc:
            raise HTTPException(503, "La demande n'a pas pu être transmise au Runtime. Le projet n'a pas été modifié.") from exc
        return {
            "success": True,
            "task": task,
            "device": {"id": device.get("id"), "device_name": device.get("device_name")},
            "message": {"id": message.get("id"), "sequence": message.get("sequence")},
            "status": "queued",
        }

    def dispatch_task(
        self, user_id: str, project_id: str, prompt: str, request_key: str
    ) -> dict[str, Any]:
        """Create an idempotent task and send it to the owner's local OpenCode Runtime."""
        owner = self._uuid(user_id, "utilisateur")
        project = self._uuid(project_id, "projet")
        self._project(owner, project)
        clean_prompt = str(prompt or "").strip()
        if not 1 <= len(clean_prompt) <= 32000:
            raise HTTPException(422, "La demande doit contenir entre 1 et 32 000 caractères.")
        key = str(request_key or "").strip()
        if not re.fullmatch(r"[A-Za-z0-9._:-]{8,120}", key):
            raise HTTPException(422, "Clé d'idempotence invalide.")

        pack_id = self._active_pack_id(owner)
        try:
            selection = resolve_code_model(pack_id)
        except CodeProviderConfigurationError as exc:
            raise HTTPException(403, str(exc)) from exc
        profile = select_oria_code_agent(clean_prompt)

        try:
            devices = self.runtime_repository.list_devices(owner)
        except Exception as exc:
            raise HTTPException(503, "Le registre des appareils Oria est indisponible.") from exc
        online = [item for item in devices if self._device_is_online(item, self.clock())]
        if not online:
            raise HTTPException(
                409,
                "Aucun Runtime Oria n'est connecté. Démarre Oria Runtime sur ton PC.",
            )
        online.sort(key=lambda item: str(item.get("last_seen_at") or ""), reverse=True)
        device = online[0]

        try:
            task, created = self.project_service.create_task(
                owner, project, clean_prompt, key
            )
            if not created and str(task.get("status") or "") != "queued":
                return {
                    "success": True,
                    "created": False,
                    "task": task,
                    "device": {
                        "id": device.get("id"),
                        "device_name": device.get("device_name"),
                    },
                    "status": task.get("status", "unknown"),
                }

            # Re-enqueue an existing queued task on retry. The Runtime inbox's
            # idempotency key prevents duplicate local executions.
            message = self.runtime_service.enqueue_message(
                device_id=str(device["id"]),
                user_id=owner,
                project_id=project,
                message_type="task",
                idempotency_key=f"oc-{key}",
                payload={
                    "task_id": str(task["id"]),
                    "operation": "opencode.run",
                    "prompt": clean_prompt,
                    "agent": profile.to_runtime_dict(),
                    "selection": {
                        "provider": selection.provider.value,
                        "pack_id": pack_id,
                        "oria_model": selection.oria_model,
                        "api_model": selection.api_model,
                    },
                },
            )
        except HTTPException:
            raise
        except Exception as exc:
            raise HTTPException(
                503, "La mission n'a pas pu être transmise au Runtime."
            ) from exc

        return {
            "success": True,
            "created": created,
            "task": task,
            "device": {
                "id": device.get("id"),
                "device_name": device.get("device_name"),
            },
            "message": {
                "id": message.get("id"),
                "sequence": message.get("sequence"),
            },
            "agent": {"id": profile.id, "name": profile.name},
            "model": {
                "provider": selection.provider.value,
                "name": selection.oria_model,
            },
            "status": "queued",
        }

    def request_checkpoint(self, user_id: str, project_id: str) -> dict[str, Any]:
        owner = self._uuid(user_id, "utilisateur")
        project = self._uuid(project_id, "projet")
        self._project(owner, project)
        try:
            devices = self.runtime_repository.list_devices(owner)
        except Exception as exc:
            raise HTTPException(503, "Le registre des appareils Oria est indisponible.") from exc
        online = [item for item in devices if self._device_is_online(item, self.clock())]
        if not online:
            raise HTTPException(409, "Aucun Runtime Oria n'est connecté. Démarre Oria Runtime sur ton PC et réessaie.")
        online.sort(key=lambda item: str(item.get("last_seen_at") or ""), reverse=True)
        device = online[0]
        request_id = str(uuid4())
        lease_token = str(uuid4())
        task, _created = self.project_service.create_task(
            owner, project, "Sauvegarde manuelle du checkpoint cloud", f"oria-code-checkpoint-{request_id}"
        )
        try:
            message = self.runtime_service.enqueue_message(
                device_id=str(device["id"]), user_id=owner, project_id=project,
                message_type="task", idempotency_key=f"oria-code-checkpoint-{request_id}",
                payload={
                    "task_id": str(task["id"]), "operation": "workspace.ensure",
                    "checkpoint_reason": "manual", "lease_token": lease_token,
                },
            )
        except Exception as exc:
            raise HTTPException(503, "La demande de checkpoint n'a pas pu être transmise au Runtime.") from exc
        return {
            "success": True, "task": task,
            "device": {"id": device.get("id"), "device_name": device.get("device_name")},
            "message": {"id": message.get("id"), "sequence": message.get("sequence")},
            "status": "queued",
        }
