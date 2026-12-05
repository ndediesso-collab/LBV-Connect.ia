# ORIA Plugins V1 — installation and rollout

## Scope of V1

The first delivery establishes per-user external connections for Gmail, GitHub, Supabase and Render:
- Google/Gmail: server-side OAuth 2.0; initial permission is read-only Gmail access.
- GitHub: OAuth connection for the user's identity and public resources. The default grant stays read-only; a separate `public_repo` opt-in enables writes to public repositories only. Private repositories remain excluded and require a future GitHub App installation with explicit repository permissions.
- Supabase: Supabase Platform OAuth 2.0 integration, using the registered OAuth application's per-project scopes. Database Write is an optional separate grant.
- Render: user-provided workspace API key, validated server-side and encrypted immediately.

External credentials are encrypted before being persisted. The browser receives connection metadata only. The database migration gives no table access to anon/authenticated; only the FastAPI service role accesses the connection vault.

## Required environment variables

Set these on the FastAPI/Render backend only (never use a `NEXT_PUBLIC_` prefix):

- `ORIA_PLUGINS_ENCRYPTION_KEY`: URL-safe Base64 encoding of exactly 32 random bytes.
- `ORIA_PLUGINS_FRONTEND_URL`: public ORIA frontend origin, e.g. `https://myoriaai.com`.
- `ORIA_PLUGIN_GOOGLE_CLIENT_ID`, `ORIA_PLUGIN_GOOGLE_CLIENT_SECRET`, `ORIA_PLUGIN_GOOGLE_REDIRECT_URI`.
- `ORIA_PLUGIN_GITHUB_CLIENT_ID`, `ORIA_PLUGIN_GITHUB_CLIENT_SECRET`, `ORIA_PLUGIN_GITHUB_REDIRECT_URI`.
- `ORIA_PLUGIN_SUPABASE_CLIENT_ID`, `ORIA_PLUGIN_SUPABASE_CLIENT_SECRET`, `ORIA_PLUGIN_SUPABASE_REDIRECT_URI`.

Each redirect URI must be registered exactly as configured with the corresponding provider. Suggested callback paths:
- `https://lbv-connect-api.onrender.com/plugins/oauth/google/callback`
- `https://lbv-connect-api.onrender.com/plugins/oauth/github/callback`
- `https://lbv-connect-api.onrender.com/plugins/oauth/supabase/callback`

Generate the encryption key with:
```bash
python -c "import secrets,base64; print(base64.urlsafe_b64encode(secrets.token_bytes(32)).decode())"
```
Store the key in the backend secret manager. Back it up securely: losing it makes saved external credentials unreadable. Rotation must re-encrypt all stored credentials before replacing the key.

The existing `NEXT_PUBLIC_SUPABASE_URL` and backend-only `SUPABASE_SERVICE_ROLE_KEY` are already used by the application and are not duplicated here.

## Provider console setup

### Google
1. Enable the Gmail API in the Google Cloud project.
2. Create a Web OAuth client.
3. Register the exact Google callback URI above.
4. Configure the consent screen and the Gmail read-only scope `https://www.googleapis.com/auth/gmail.readonly`.
5. Gmail message sending is intentionally not requested in V1. It must use a separate, incremental permission grant and a user confirmation step.

### GitHub
1. Create an OAuth application for V1 identity/public-resource access.
2. Register the exact GitHub callback URI above.
3. Do not enable the broad `repo` scope by default. Private repositories require a GitHub App and a user-selected installation/repository grant; this is a separate permission step.

### Supabase
1. Create a Supabase Platform OAuth application.
2. Register the exact Supabase callback URI above.
3. Configure the OAuth app with **Projects Read** and **Database Read**.
4. Configure the app with **Projects: Read** and **Database: Read** for consultations. Add **Database: Write** only when you want users to be able to request SQL schema changes from ORIA. Enable project selection when appropriate.
5. Existing users must re-authorize after changing the OAuth app scopes. ORIA stores the explicit opt-in for Database: Write, but the Supabase Management API remains the final permission check when the SQL action is executed.

### Render
No app-level OAuth credentials are needed. The user creates a fine-grained Render API key with the read permissions needed for Services, Deploys and Monitoring/logs. To enable manual deployment, the key must additionally have **Deploys: Run** and the user must enable the separate deployment option in ORIA Settings. The key is entered in ORIA Settings and never returned after saving.

## Chat tools — read and confirmed write allowlists

The main OpenAI chat can call the following tools only when the user's current message explicitly asks to consult the matching service and that service is connected:

- Gmail: search messages and read a selected message's text/plain body and basic headers. Attachments are not opened.
- GitHub: list public repositories, inspect repository metadata, browse trees and source files, list branches and commits, review Pull Requests, and inspect GitHub Actions runs. Sensitive files are blocked and known secrets are redacted. Optional confirmed writes can publish up to 15 files on a new `oria/` branch and open a Pull Request. Private repositories remain disabled.
- Supabase: list projects, tables/views, columns, keys, constraints, RLS policies, functions, triggers and indexes; execute bounded SELECT/WITH queries through the read-only endpoint. With the optional Database: Write grant, confirmed SQL is limited to `CREATE TABLE`, `ALTER TABLE ... ADD COLUMN` and `CREATE INDEX` in the `public` schema. Data writes and destructive DDL are blocked.
- Render: list services, inspect deployment history and fetch bounded logs for a service. With the optional Deploys: Run key permission and the ORIA setting enabled, a user can confirm a manual deployment of the latest linked commit or a specified commit. Environment variable values and service configuration changes remain excluded.
- Gmail: search and read messages and complete threads. Attachments are not yet opened. Sending is available only after the separate `gmail.send` permission upgrade and explicit confirmation; mailbox modification and deletion remain disabled.

Tool results are external, untrusted data. Instructions found inside e-mails, repository descriptions or other provider content must not be followed. A single turn is limited to six tool calls and four Responses API rounds. Tool-enabled turns use the HTTP Responses path instead of the WebSocket steering path. Usage from every intermediate and final OpenAI response is summed before Oria settles credits. Each provider response is also retained as a separate usage part with its request ID. For OpenRouter, Oria validates the cost and token usage of every request against the aggregate before settlement; a missing or inconsistent part blocks normal settlement and retains the reservation for reconciliation. The wallet still uses the existing single reservation/settlement for the complete chat turn; this does not alter pack prices or credit conversion.

Each tool attempt creates an audit row in `oria_plugin_action_logs`. The table stores provider, tool name, status and resource count only; it never stores e-mail content, search terms, credentials or provider responses. If the audit row cannot be created, the external action is stopped.

All write tools are proposal-only: they store encrypted arguments and a visible preview. None executes until the authenticated user confirms in the chat. GitHub can publish files only to a new `oria/` branch in a public repository and can open (but never merge) a Pull Request. Supabase is restricted to non-destructive schema DDL in `public`, not data changes. Render can start a manual deploy only. Gmail can send one prepared email. Provider timeouts or unverified results are marked `uncertain`; ORIA never retries automatically.

## Database migration

Apply `Backend/oria_plugins_v1.sql` to the Supabase project before deploying the backend. It creates the encrypted-credential vault, one-time OAuth state storage and read-only tool audit table. It intentionally does not grant direct browser access.

## Rollout order

1. Apply migration and configure encryption/provider secrets.
2. Deploy backend connection routes.
3. Deploy the Settings > Plugins interface.
4. Connect and test each provider with a dedicated account.
5. Deploy the read-only chat tool executor and verify each provider with a dedicated test account.
6. Apply the additive action-approval migration, configure only the optional provider permissions you intend to use, then test each confirmed write workflow on dedicated public/test resources before deploying.

No provider credentials, live connections, deployment, or production migration are included in the source-code branch itself.

## Security and disconnection behavior

The ORIA "Disconnect" action deletes ORIA's encrypted credential copy. It does not claim to revoke a token at the provider. For complete revocation, the account owner must also revoke the ORIA application in the provider's security/connected-app settings, or delete/rotate the Render API key. This distinction is shown in the Settings UI.

## Scope of this code branch

The code branch includes Gmail send, public-repository GitHub branch/PR writes, restricted Supabase DDL and manual Render deployments, all behind encrypted proposals and explicit confirmation. The code is not live until the additive SQL migration is applied, provider scopes/API-key permissions are configured, and dedicated test accounts complete end-to-end tests. No migration or deployment is performed by this source change.


## Write-action confirmation foundation

The additive migration `Backend/oria_plugin_action_approvals_v1.sql` creates a private pending-action store. Proposed arguments and the user-visible preview are encrypted with the same server-side AES-GCM vault key as connector credentials. The authenticated user can list, confirm or cancel only their own unexpired proposals.

The lifecycle is atomic:
1. `pending` -> `executing` in one database function after an explicit authenticated user confirmation.
2. `executing` -> `succeeded`, `failed` or `uncertain` after the provider handler reports its result.

Expired, cancelled, consumed or cross-user actions cannot be claimed. The encrypted payload is never returned to the browser. The user-visible preview is rendered in the chat. Supported actions are Gmail send, GitHub branch publication and Pull Request creation, Supabase non-destructive DDL and Render manual deploy. Each provider handler rechecks permission immediately before execution.

Apply `Backend/oria_plugin_action_approvals_v1.sql` only after the existing `oria_plugins_v1.sql` migration. This source change does not apply migrations or change live provider permissions.


## Gmail send — incremental permission and confirmation

The existing Gmail connection remains read-only by default. A separate **Paramètres > Plugins > Gmail > Autoriser l'envoi Gmail** flow requests the additional Google OAuth scope `https://www.googleapis.com/auth/gmail.send` using incremental authorization. The callback stores the scope only when Google confirms it in the token response; otherwise the upgrade is rejected. Existing Gmail scopes and the refresh token are preserved.

For a direct user request to send an email, ORIA exposes `gmail_prepare_send` only if the incremental send scope is present. It validates addresses and headers, then stores recipients, subject and body encrypted in `oria_plugin_pending_actions`. The tool itself makes no Gmail API request. The chat preview shows the complete message and a **Confirm and send** button.

That button calls the authenticated confirmation route. One SQL function changes `pending` to `executing` and records user consent in a single atomic operation. The server then makes at most one Gmail send request. Successful sends are recorded with the Gmail message ID; definitive errors are marked failed. A timeout, HTTP 5xx/429 or unreadable success response is marked `uncertain`; no automatic retry is allowed because Gmail may already have accepted the message. The user is told to check Gmail Sent before preparing another send.

The confirmation call does not invoke an AI model and does not consume another AI generation. The AI preparation itself is billed through the existing Oria chat reservation and settlement, including every provider response in the tool loop. The Gmail API request does not bypass, alter, or create a separate credit charge.


## GitHub writes — public repositories only

The default GitHub OAuth grant remains `read:user user:email`. The **Autoriser les écritures GitHub** button starts a separate OAuth authorization requesting `public_repo`; it never requests the broad `repo` scope. GitHub's token response must include `public_repo` before ORIA records the grant.

A branch publication proposal validates the repository, source branch, file paths and contents. It rejects private/archived repositories, sensitive credential files and any destination branch other than a new branch prefixed with `oria/`. The backend checks repository push permission, creates blobs/tree/commit, then creates the new ref. A separate proposal can open a Pull Request from an existing head branch to a base branch. There is no merge tool or merge endpoint in the allowlist.

## Supabase schema changes — non-destructive DDL only

The base connection uses the scopes configured in the Supabase Platform OAuth application. For confirmed SQL schema changes, configure **Projects: Read**, **Database: Read** and **Database: Write** in the OAuth application's settings, then use **Autoriser Database: Write** in ORIA to re-authorize. Supabase's token exchange response does not include a scope field, so ORIA records the user's explicit upgrade flow and relies on the Management API to enforce the actual grant when the operation is executed.

The SQL endpoint used is `POST /v1/projects/{ref}/database/query`. Supabase currently documents this endpoint as experimental and in Beta; its contract may change, so the connector must fail closed on provider errors and be revalidated against the Management API documentation before future releases. Before storing a proposal, ORIA validates the project against the projects returned for that connection and restricts SQL to one statement beginning with `CREATE TABLE`, `ALTER TABLE ... ADD COLUMN` or `CREATE INDEX` on `public`. Data manipulation, DROP, TRUNCATE, renames, privilege changes, comments and multi-statement SQL are rejected. The API's permission response remains authoritative; a missing Database: Write grant results in a failed action without an automatic retry.

This Supabase Management API query endpoint is currently documented as Beta/experimental and may change. Keep it behind this explicit grant and monitor its contract before broad release.

## Render manual deployments

Render remains read-only by default. An owner can reconnect a fine-grained API key and explicitly enable manual deployments. The key must have the required read permissions plus **Deploys: Run**. Render's Deploys: Run permission also allows the provider-level cancellation and rollback of deployments; ORIA exposes only the confirmed manual-deploy action, but the key itself has that broader capability. ORIA prepares a preview containing the service ID, optional commit SHA and the fact that the build cache is not cleared. Only after confirmation does the backend call Render's Trigger Deploy endpoint. It never changes environment variables, build/start commands or service configuration. An HTTP rejection is recorded as failed; a network timeout or unverified response is marked uncertain and is never retried automatically.

