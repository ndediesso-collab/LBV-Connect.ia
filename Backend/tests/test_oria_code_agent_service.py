from __future__ import annotations

import base64
import hashlib
import json
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
from fastapi import HTTPException

from app.repositories.oria_code_agent_repository import OriaCodeInsufficientCreditsError
from app.services.oria_code_agent_service import OriaCodeAgentService


OWNER = str(uuid4())
PROJECT = str(uuid4())
PLAN_ID = str(uuid4())
DEVICE = str(uuid4())


class FakeAgentRepository:
    def __init__(self):
        self.wallet = {"user_id": OWNER, "balance_credits": 1000, "reserved_credits": 0, "total_credited": 1000, "total_spent": 0}
        self.plan = None
        self.reserved = []
        self.settled = []
        self.uncertain = []

    def get_wallet(self, user_id):
        return dict(self.wallet)

    def get_plan_by_request(self, user_id, project_id, request_key):
        if self.plan and self.plan.get("request_key") == request_key:
            return self.plan
        return None

    def reserve(self, user_id, reservation_id, amount, metadata):
        if self.wallet["balance_credits"] < amount:
            raise OriaCodeInsufficientCreditsError()
        self.wallet["balance_credits"] -= amount
        self.wallet["reserved_credits"] += amount
        self.reserved.append((reservation_id, amount, metadata))
        return {"wallet": dict(self.wallet)}

    def settle(self, user_id, reservation_id, actual_credits, api_cost_xaf, metadata):
        self.settled.append((reservation_id, actual_credits, api_cost_xaf, metadata))
        self.wallet["reserved_credits"] = 0
        self.wallet["total_spent"] += actual_credits
        return {"wallet": dict(self.wallet)}

    def mark_uncertain(self, user_id, reservation_id, reason):
        self.uncertain.append((reservation_id, reason))

    def create_plan(self, **kwargs):
        self.plan = {"id": PLAN_ID, **kwargs, "status": "pending_review", "expires_at": kwargs["expires_at"]}
        return self.plan, True

    def get_plan(self, user_id, project_id, plan_id):
        return self.plan

    def get_latest_pending_plan(self, user_id, project_id):
        return self.plan if self.plan and self.plan.get("status") == "pending_review" else None

    def mark_plan_dispatched(self, *args):
        self.plan["status"] = "dispatched"
        return self.plan

    def reset_plan_pending(self, *args):
        self.plan["status"] = "pending_review"
        self.plan["task_id"] = None
        self.plan["device_id"] = None


class FakeCreditRepository:
    def get_wallet(self, user_id):
        return type("Wallet", (), {"pack_id": "pro_pack", "is_pack_active": True})()


class FakeProjectRepository:
    def get_project(self, owner, project):
        return {"id": project, "user_id": owner, "status": "active", "name": "Projet test"}


class FakeSyncRepository:
    def __init__(self, files=None):
        self.files = files or {}

    def get_latest_checkpoint(self, owner, project):
        if not self.files:
            return None
        return {"manifest": {"files": self.files}}

    def download_object(self, storage_path):
        return next(iter(self.files.values()))["_content"]


class FakeModel:
    def __init__(self, response):
        self.response = response
        self.calls = []

    def chat(self, **kwargs):
        self.calls.append(kwargs)
        return self.response


class FakeProjectService:
    def create_task(self, *args):
        return ({"id": str(uuid4()), "project_id": PROJECT, "prompt": args[2], "status": "queued"}, True)

    def cancel_task(self, user_id, task_id):
        return {"id": task_id, "status": "cancelled"}


class FakeRuntimeRepository:
    def list_devices(self, owner):
        return [{"id": DEVICE, "user_id": owner, "status": "active", "device_name": "PC test",
                 "last_seen_at": datetime.now(timezone.utc).isoformat()}]


class FakeRuntimeService:
    def enqueue_message(self, **kwargs):
        self.kwargs = kwargs
        return {"id": str(uuid4()), "sequence": 7}


def make_service(monkeypatch, model, repository=None, sync_repository=None):
    monkeypatch.setenv("ORIA_OPENAI_ENABLED", "1")
    monkeypatch.setenv("ORIA_OPENROUTER_ENABLED", "0")
    monkeypatch.setenv("ORIA_CODE_AGENT_MODEL", "luna")
    monkeypatch.setattr(
        "app.services.oria_code_agent_service.TokenBillingService.estimate_reservation",
        lambda **kwargs: (200, 1.25),
    )
    monkeypatch.setattr(
        "app.services.oria_code_agent_service.TokenBillingService.calculate_from_openai_result",
        lambda payload: type("Bill", (), {
            "credits": 45, "total_cost_xaf": 0.25, "model": "gpt-6-luna",
            "input_tokens": 1000, "output_tokens": 200, "reasoning_tokens": 0,
        })(),
    )
    return OriaCodeAgentService(
        repository=repository or FakeAgentRepository(),
        project_repository=FakeProjectRepository(),
        sync_repository=sync_repository or FakeSyncRepository(),
        runtime_repository=FakeRuntimeRepository(),
        runtime_service=FakeRuntimeService(),
        project_service=FakeProjectService(),
        model_client_factory=lambda: model,
        credit_repository=FakeCreditRepository(),
    )


def test_validate_plan_rejects_secret_paths():
    service = OriaCodeAgentService.__new__(OriaCodeAgentService)
    with pytest.raises(ValueError, match="secret"):
        service._validate_plan({
            "summary": "Write env", "files": [{"path": ".env", "content": "SECRET=x"}],
            "delete_files": [], "commands": [], "notes": [],
        })


def test_validate_plan_rejects_unapproved_command():
    service = OriaCodeAgentService.__new__(OriaCodeAgentService)
    with pytest.raises(ValueError, match="programme non autorisé"):
        service._validate_plan({
            "summary": "Unsafe", "files": [], "delete_files": [],
            "commands": [{"command": "powershell", "args": ["-Command", "whoami"], "working_directory": ".", "timeout_seconds": 30}],
            "notes": [],
        })


def test_validate_plan_accepts_minimal_valid_file_and_safe_build_command():
    result = OriaCodeAgentService._validate_plan({
        "summary": "Ajouter une page.",
        "files": [{"path": "app/page.tsx", "content": "export default function Page(){return <main>OK</main>}"}],
        "delete_files": [],
        "commands": [{"command": "npm", "args": ["run", "build"], "working_directory": ".", "timeout_seconds": 300}],
        "notes": [],
    })
    assert result["files"][0]["path"] == "app/page.tsx"
    assert result["commands"][0]["command"] == "npm"


def test_create_plan_reserves_and_settles_code_wallet(monkeypatch):
    plan = {
        "summary": "Créer une page.",
        "files": [{"path": "app/page.tsx", "content": "export default function Page(){return <main>Bonjour</main>}"}],
        "delete_files": [], "commands": [], "notes": [],
    }
    model = FakeModel({"message": json.dumps(plan), "model": "gpt-6-luna", "usage": {"input_tokens": 1000, "output_tokens": 200}})
    repository = FakeAgentRepository()
    service = make_service(monkeypatch, model, repository=repository)
    result = service.create_plan(OWNER, PROJECT, "Crée une page", "request-123456")
    assert result["plan"]["summary"] == "Créer une page."
    assert result["billing"]["credits_consumed"] == 45
    assert len(repository.reserved) == 1
    assert len(repository.settled) == 1
    assert repository.uncertain == []
    assert model.calls[0]["plugin_billing"] is None


def test_create_plan_marks_reservation_uncertain_when_provider_fails(monkeypatch):
    class BrokenModel:
        def chat(self, **kwargs):
            raise RuntimeError("provider failed")
    repository = FakeAgentRepository()
    service = make_service(monkeypatch, BrokenModel(), repository=repository)
    with pytest.raises(HTTPException) as error:
        service.create_plan(OWNER, PROJECT, "Crée une page", "request-123456")
    assert error.value.status_code == 503
    assert len(repository.uncertain) == 1
    assert repository.wallet["reserved_credits"] == 200


def test_latest_pending_plan_is_recoverable_after_refresh():
    plan = {"summary": "Plan", "files": [], "delete_files": [], "commands": [], "notes": []}
    repo = FakeAgentRepository()
    repo.plan = {"id": PLAN_ID, "user_id": OWNER, "project_id": PROJECT,
                 "status": "pending_review", "expires_at": (datetime.now(timezone.utc)+timedelta(minutes=20)).isoformat(),
                 "plan": plan, "plan_sha256": hashlib.sha256(json.dumps(plan, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()}
    service = OriaCodeAgentService(
        repository=repo, project_repository=FakeProjectRepository(), sync_repository=FakeSyncRepository(),
        runtime_repository=FakeRuntimeRepository(), runtime_service=FakeRuntimeService(),
        project_service=FakeProjectService(), clock=lambda: datetime.now(timezone.utc),
    )
    recovered = service.get_latest_pending_plan(OWNER, PROJECT)
    assert recovered["id"] == PLAN_ID
    assert recovered["summary"] == "Plan"


def test_apply_plan_dispatches_only_to_recent_active_device(monkeypatch):
    plan = {"summary": "Plan", "files": [], "delete_files": [], "commands": [], "notes": []}
    repo = FakeAgentRepository()
    repo.plan = {"id": PLAN_ID, "user_id": OWNER, "project_id": PROJECT,
                 "status": "pending_review", "expires_at": (datetime.now(timezone.utc)+timedelta(minutes=20)).isoformat(),
                 "prompt": "Demande", "plan": plan, "plan_sha256": hashlib.sha256(json.dumps(plan, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()}
    service = OriaCodeAgentService(
        repository=repo, project_repository=FakeProjectRepository(),
        sync_repository=FakeSyncRepository(), runtime_repository=FakeRuntimeRepository(),
        runtime_service=FakeRuntimeService(), project_service=FakeProjectService(),
        clock=lambda: datetime.now(timezone.utc),
    )
    result = service.apply_plan(OWNER, PROJECT, PLAN_ID)
    assert result["status"] == "queued"
    assert result["device"]["id"] == DEVICE
    assert repo.plan["status"] == "dispatched"


def test_apply_plan_claims_review_before_runtime_message(monkeypatch):
    plan = {"summary": "Plan", "files": [], "delete_files": [], "commands": [], "notes": []}
    repo = FakeAgentRepository()
    repo.plan = {"id": PLAN_ID, "user_id": OWNER, "project_id": PROJECT,
                 "status": "pending_review", "expires_at": (datetime.now(timezone.utc)+timedelta(minutes=20)).isoformat(),
                 "prompt": "Demande", "plan": plan,
                 "plan_sha256": hashlib.sha256(json.dumps(plan, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()}

    class ClaimCheckingRuntimeService:
        def enqueue_message(self, **kwargs):
            assert repo.plan["status"] == "dispatched"
            return {"id": str(uuid4()), "sequence": 8}

    service = OriaCodeAgentService(
        repository=repo, project_repository=FakeProjectRepository(), sync_repository=FakeSyncRepository(),
        runtime_repository=FakeRuntimeRepository(), runtime_service=ClaimCheckingRuntimeService(),
        project_service=FakeProjectService(), clock=lambda: datetime.now(timezone.utc),
    )
    result = service.apply_plan(OWNER, PROJECT, PLAN_ID)
    assert result["status"] == "queued"


def test_apply_plan_restores_review_state_when_runtime_queue_fails():
    plan = {"summary": "Plan", "files": [], "delete_files": [], "commands": [], "notes": []}
    repo = FakeAgentRepository()
    repo.plan = {"id": PLAN_ID, "user_id": OWNER, "project_id": PROJECT,
                 "status": "pending_review", "expires_at": (datetime.now(timezone.utc)+timedelta(minutes=20)).isoformat(),
                 "prompt": "Demande", "plan": plan,
                 "plan_sha256": hashlib.sha256(json.dumps(plan, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()}

    class BrokenRuntimeService:
        def enqueue_message(self, **kwargs):
            raise RuntimeError("queue unavailable")

    service = OriaCodeAgentService(
        repository=repo, project_repository=FakeProjectRepository(), sync_repository=FakeSyncRepository(),
        runtime_repository=FakeRuntimeRepository(), runtime_service=BrokenRuntimeService(),
        project_service=FakeProjectService(), clock=lambda: datetime.now(timezone.utc),
    )
    with pytest.raises(HTTPException) as error:
        service.apply_plan(OWNER, PROJECT, PLAN_ID)
    assert error.value.status_code == 503
    assert repo.plan["status"] == "pending_review"


def test_apply_plan_rejects_tampered_stored_plan():
    plan = {"summary": "Plan", "files": [], "delete_files": [], "commands": [], "notes": []}
    repo = FakeAgentRepository()
    repo.plan = {"id": PLAN_ID, "user_id": OWNER, "project_id": PROJECT,
                 "status": "pending_review", "expires_at": (datetime.now(timezone.utc)+timedelta(minutes=20)).isoformat(),
                 "prompt": "Demande", "plan": plan, "plan_sha256": "0" * 64}
    service = OriaCodeAgentService(
        repository=repo, project_repository=FakeProjectRepository(),
        sync_repository=FakeSyncRepository(), runtime_repository=FakeRuntimeRepository(),
        runtime_service=FakeRuntimeService(), project_service=FakeProjectService(),
        clock=lambda: datetime.now(timezone.utc),
    )
    with pytest.raises(HTTPException) as error:
        service.apply_plan(OWNER, PROJECT, PLAN_ID)
    assert error.value.status_code == 409


def test_validate_plan_rejects_git_push_and_dependency_install():
    service = OriaCodeAgentService.__new__(OriaCodeAgentService)
    for command, args in (("git", ["push", "origin", "main"]), ("npm", ["install", "left-pad"])):
        with pytest.raises(ValueError):
            service._validate_plan({
                "summary": "Unsafe external operation", "files": [], "delete_files": [],
                "commands": [{"command": command, "args": args, "working_directory": ".", "timeout_seconds": 30}],
                "notes": [],
            })

def test_dispatch_task_accepts_prompt_above_legacy_8000_limit(monkeypatch):
    model = FakeModel({})
    service = make_service(monkeypatch, model)
    prompt = "Crée un site vitrine accessible et responsive. " + ("Détail de conception. " * 500)

    result = service.dispatch_task(OWNER, PROJECT, prompt, "request-long-123")

    assert result["status"] == "queued"
    assert service.runtime_service.kwargs["payload"]["prompt"] == prompt
