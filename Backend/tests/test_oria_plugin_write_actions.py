import pytest

from app.services import oria_plugin_actions_service as actions


USER_ID = "00000000-0000-0000-0000-000000000010"


def test_action_allowlist_contains_builtin_and_generic_mcp_confirmed_writes():
    assert actions.ACTION_PROVIDER_ALLOWLIST == {
        "gmail.send_email": "google",
        "github.push_branch_changes": "github",
        "github.create_pull_request": "github",
        "supabase.execute_ddl": "supabase",
        "render.deploy_service": "render",
        "mcp.execute_tool": "mcp",
    }


def test_github_branch_changes_are_limited_to_public_repo_scope_and_dedicated_branch(monkeypatch):
    monkeypatch.setattr(
        actions, "_connected_action_token",
        lambda **kwargs: ({"scopes": ["public_repo"]}, "test-token"),
    )
    created = {}
    monkeypatch.setattr(
        actions, "create_pending_action",
        lambda **kwargs: created.update(kwargs) or {"id": "pending-1", "expires_at": "2030-01-01T00:00:00Z"},
    )

    proposal = actions.prepare_github_branch_changes_action(
        user_id=USER_ID,
        arguments={
            "repository": "owner/public-repo",
            "base_branch": "main",
            "new_branch": "oria/fix-login",
            "commit_message": "Fix login flow",
            "files": [{"path": "src/login.ts", "content": "export const ok = true;"}],
        },
    )

    assert proposal["id"] == "pending-1"
    assert created["provider"] == "github"
    assert created["action_name"] == "github.push_branch_changes"
    assert created["preview"]["new_branch"] == "oria/fix-login"
    assert created["preview"]["files"][0]["path"] == "src/login.ts"


@pytest.mark.parametrize("branch", ["main", "master", "production", "prod", "feature/not-prefixed"])
def test_github_write_rejects_protected_or_non_oria_destination_branch(branch):
    with pytest.raises(ValueError, match="branche dédiée"):
        actions._validate_git_branch(branch, new_branch=True)


def test_github_write_rejects_sensitive_file_paths():
    for path in [".env", ".env.production", "config/service-account.json", "keys/id_ed25519", "certs/private.pem"]:
        with pytest.raises(ValueError, match="fichiers contenant des secrets"):
            actions._safe_github_file_path(path)


def test_github_pull_request_is_only_a_proposal_and_never_a_merge(monkeypatch):
    monkeypatch.setattr(
        actions, "_connected_action_token",
        lambda **kwargs: ({"scopes": ["public_repo"]}, "test-token"),
    )
    created = {}
    monkeypatch.setattr(
        actions, "create_pending_action",
        lambda **kwargs: created.update(kwargs) or {"id": "pending-pr", "expires_at": "2030-01-01T00:00:00Z"},
    )

    actions.prepare_github_pull_request_action(
        user_id=USER_ID,
        arguments={
            "repository": "owner/public-repo",
            "head_branch": "oria/fix-login",
            "base_branch": "main",
            "title": "Fix login",
            "body": "Adds safer login validation.",
        },
    )

    assert created["action_name"] == "github.create_pull_request"
    assert "ne fusionne jamais" in created["preview"]["note"]


@pytest.mark.parametrize("query", [
    "DROP TABLE public.customers",
    "DELETE FROM public.customers",
    "UPDATE public.customers SET name = 'x'",
    "ALTER TABLE public.customers DROP COLUMN name",
    "ALTER TABLE public.customers RENAME TO archived",
    "CREATE TABLE private.customers (id uuid)",
    "CREATE TABLE public.customers (id uuid); DROP TABLE public.customers",
    "CREATE TABLE public.customers (id uuid) -- comment",
])
def test_supabase_ddl_rejects_data_writes_destructive_and_non_public_sql(query):
    with pytest.raises(ValueError, match="uniquement|instruction"):
        actions._validate_safe_ddl("abcdefghijklmnopqrst", query)


@pytest.mark.parametrize("query", [
    "CREATE TABLE public.customers (id uuid PRIMARY KEY)",
    "ALTER TABLE public.customers ADD COLUMN phone text",
    "ALTER TABLE public.customers ADD COLUMN IF NOT EXISTS phone text",
    "CREATE INDEX IF NOT EXISTS idx_customers_email ON public.customers (email)",
])
def test_supabase_ddl_accepts_only_non_destructive_public_schema_changes(query):
    project_ref, statement = actions._validate_safe_ddl("abcdefghijklmnopqrst", query)
    assert project_ref == "abcdefghijklmnopqrst"
    assert statement == query


def test_supabase_ddl_proposal_is_bound_to_the_authorized_project(monkeypatch):
    connection = {"metadata": {"project_refs": ["abcdefghijklmnopqrst"]}}
    monkeypatch.setattr(
        actions, "_connected_action_token",
        lambda **kwargs: (connection, "test-token"),
    )
    created = {}
    monkeypatch.setattr(
        actions, "create_pending_action",
        lambda **kwargs: created.update(kwargs) or {"id": "pending-sql", "expires_at": "2030-01-01T00:00:00Z"},
    )

    actions.prepare_supabase_ddl_action(
        user_id=USER_ID,
        arguments={
            "project_ref": "abcdefghijklmnopqrst",
            "query": "ALTER TABLE public.customers ADD COLUMN phone text",
        },
    )

    assert created["action_name"] == "supabase.execute_ddl"
    assert created["preview"]["operation"] == "DDL non destructif"


def test_supabase_ddl_rejects_projects_outside_the_grant(monkeypatch):
    monkeypatch.setattr(
        actions, "_connected_action_token",
        lambda **kwargs: ({"metadata": {"project_refs": ["abcdefghijklmnopqrst"]}}, "test-token"),
    )
    monkeypatch.setattr(
        actions, "create_pending_action",
        lambda **kwargs: pytest.fail("No proposal should be created for an unauthorized project"),
    )

    with pytest.raises(actions.PluginActionExecutionError, match="pas inclus"):
        actions.prepare_supabase_ddl_action(
            user_id=USER_ID,
            arguments={
                "project_ref": "bcdefghijklmnopqrstu",
                "query": "CREATE TABLE public.test_table (id uuid)",
            },
        )


def test_render_deploy_proposal_requires_the_deploy_permission_and_sets_no_config(monkeypatch):
    required = {}
    monkeypatch.setattr(
        actions, "_connected_action_token",
        lambda **kwargs: required.update(kwargs) or ({"scopes": ["deploys:run"]}, "test-token"),
    )
    created = {}
    monkeypatch.setattr(
        actions, "create_pending_action",
        lambda **kwargs: created.update(kwargs) or {"id": "pending-deploy", "expires_at": "2030-01-01T00:00:00Z"},
    )

    actions.prepare_render_deploy_action(
        user_id=USER_ID,
        arguments={"service_id": "srv_123456", "commit_id": None},
    )

    assert required["required_scope"] == "deploys:run"
    assert created["action_name"] == "render.deploy_service"
    assert "variables" in created["preview"]["note"].lower() or "configuration" in created["preview"]["note"].lower()


def test_render_deploy_rejects_invalid_service_ids():
    with pytest.raises(ValueError, match="identifiant du service"):
        actions.prepare_render_deploy_action(
            user_id=USER_ID,
            arguments={"service_id": "x", "commit_id": None},
        )


@pytest.mark.parametrize("path", [
    ".github/workflows/publish.yml",
    ".github/actions/deploy/action.yml",
])
def test_github_writes_block_automatically_executed_workflow_files(path):
    with pytest.raises(ValueError, match="workflows et actions GitHub"):
        actions._safe_github_file_path(path)

def test_github_executor_publishes_commit_to_dedicated_oria_branch(monkeypatch):
    base_sha = "a" * 40
    base_tree_sha = "b" * 40
    blob_sha = "c" * 40
    tree_sha = "d" * 40
    commit_sha = "e" * 40
    calls = []

    def fake_provider_request(client, method, url, **kwargs):
        calls.append((method, url, kwargs.get("json_body")))
        if method == "GET" and url.endswith("/repos/owner/repo"):
            return {"private": False, "archived": False, "permissions": {"push": True}}
        if method == "GET" and url.endswith("/git/ref/heads/main"):
            return {"object": {"sha": base_sha}}
        if method == "GET" and url.endswith(f"/git/commits/{base_sha}"):
            return {"tree": {"sha": base_tree_sha}}
        if method == "POST" and url.endswith("/git/blobs"):
            return {"sha": blob_sha}
        if method == "POST" and url.endswith("/git/trees"):
            return {"sha": tree_sha}
        if method == "POST" and url.endswith("/git/commits"):
            return {"sha": commit_sha}
        if method == "POST" and url.endswith("/git/refs"):
            return {"object": {"sha": commit_sha}}
        pytest.fail(f"Unexpected GitHub API request: {method} {url}")

    monkeypatch.setattr(actions, "_provider_json_request", fake_provider_request)

    result = actions._execute_github_branch_changes(
        client=object(),
        token="test-token",
        user_id=USER_ID,
        arguments={
            "repository": "owner/repo",
            "base_branch": "main",
            "new_branch": "oria/secure-fix",
            "commit_message": "Harden plugin integration",
            "files": [{"path": "src/plugin.ts", "content": "export const enabled = true;"}],
        },
    )

    assert result["branch"] == "oria/secure-fix"
    assert result["commit_sha"] == commit_sha
    ref_calls = [call for call in calls if call[0] == "POST" and call[1].endswith("/git/refs")]
    assert len(ref_calls) == 1
    assert ref_calls[0][2] == {"ref": "refs/heads/oria/secure-fix", "sha": commit_sha}
    assert not any("/git/refs/heads/main" in call[1] and call[0] == "POST" for call in calls)


def test_github_executor_opens_pull_request_without_merging(monkeypatch):
    calls = []

    def fake_provider_request(client, method, url, **kwargs):
        calls.append((method, url, kwargs.get("json_body")))
        return {
            "number": 42,
            "html_url": "https://github.com/owner/repo/pull/42",
            "state": "open",
            "merged": False,
        }

    monkeypatch.setattr(actions, "_provider_json_request", fake_provider_request)

    result = actions._execute_github_pull_request(
        client=object(),
        token="test-token",
        user_id=USER_ID,
        arguments={
            "repository": "owner/repo",
            "head_branch": "oria/secure-fix",
            "base_branch": "main",
            "title": "Harden plugin integration",
            "body": "Validated changes.",
        },
    )

    assert result["pull_request_number"] == 42
    assert result["merged"] is False
    assert calls[0][0] == "POST"
    assert calls[0][1].endswith("/repos/owner/repo/pulls")
    assert not any("/merge" in call[1] for call in calls)


def test_supabase_executor_calls_management_api_with_confirmed_non_readonly_ddl(monkeypatch):
    project_ref = "abcdefghijklmnopqrst"
    monkeypatch.setattr(
        actions.credentials,
        "_connection_row",
        lambda user_id, provider: {"metadata": {"project_refs": [project_ref]}},
    )
    calls = []

    def fake_provider_request(client, method, url, **kwargs):
        calls.append((method, url, kwargs.get("json_body")))
        return {"result": "ok"}

    monkeypatch.setattr(actions, "_provider_json_request", fake_provider_request)

    result = actions._execute_supabase_ddl(
        client=object(),
        token="test-token",
        user_id=USER_ID,
        arguments={
            "project_ref": project_ref,
            "query": "ALTER TABLE public.customers ADD COLUMN phone text",
        },
    )

    assert result["operation"] == "ddl_executed"
    assert calls == [(
        "POST",
        f"https://api.supabase.com/v1/projects/{project_ref}/database/query",
        {"query": "ALTER TABLE public.customers ADD COLUMN phone text", "read_only": False},
    )]


def test_render_executor_triggers_manual_deploy_without_clearing_cache(monkeypatch):
    calls = []

    def fake_provider_request(client, method, url, **kwargs):
        calls.append((method, url, kwargs.get("json_body")))
        return {"id": "dep_12345", "status": "created", "commit": {"id": "f" * 40}}

    monkeypatch.setattr(actions, "_provider_json_request", fake_provider_request)

    result = actions._execute_render_deploy(
        client=object(),
        token="test-token",
        user_id=USER_ID,
        arguments={"service_id": "srv_123456", "commit_id": "f" * 40},
    )

    assert result["deploy_id"] == "dep_12345"
    assert result["status"] == "created"
    assert calls == [(
        "POST",
        "https://api.render.com/v1/services/srv_123456/deploys",
        {"clearCache": "do_not_clear", "commitId": "f" * 40},
    )]

def test_external_action_audit_failure_closes_claim_without_calling_provider(monkeypatch):
    finished = {}

    def fail_audit_start(**kwargs):
        raise actions.PluginActionConfigurationError("audit unavailable")

    monkeypatch.setattr(actions, "_external_audit_start", fail_audit_start)
    monkeypatch.setattr(
        actions,
        "finish_claimed_action",
        lambda **kwargs: finished.update(kwargs),
    )
    monkeypatch.setattr(
        actions,
        "_connected_action_token",
        lambda **kwargs: pytest.fail("Provider credentials must not be read when audit start fails"),
    )

    with pytest.raises(actions.PluginActionConfigurationError, match="audit unavailable"):
        actions._execute_external_claimed_action(
            action={
                "id": "pending-audit-failure",
                "status": "executing",
                "action_name": "github.create_pull_request",
                "_arguments": {"repository": "owner/repo"},
            },
            user_id=USER_ID,
        )

    assert finished["action_id"] == "pending-audit-failure"
    assert finished["succeeded"] is False
    assert finished["uncertain"] is False
    assert finished["result_summary"] == {"error_code": "PluginActionConfigurationError"}
