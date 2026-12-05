# ORIA Plugins V1 — installation and rollout

## Scope of V1

The first delivery establishes per-user external connections for Gmail, GitHub, Supabase and Render:
- Google/Gmail: server-side OAuth 2.0; initial permission is read-only Gmail access.
- GitHub: OAuth connection for the user's GitHub identity and public resources. Private repository access must be enabled later through a GitHub App installation with explicit repository permissions; do not request the broad `repo` OAuth scope by default.
- Supabase: Supabase Platform OAuth 2.0 integration, using the registered OAuth application's permissions.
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
4. Enable **Database token access** for the trusted integration with the **Read only** role (never Read and write for automatic chat analysis). Enable project selection when appropriate.
5. Existing users must re-authorize after these permissions are added. The database read-only endpoint is available only when the app has database:read and Supabase has approved read-only database token access.

### Render
No app-level OAuth credentials are needed. The user creates a restricted API key in Render Account Settings, selecting only the required workspace and starting with read-only permissions. The key is entered in ORIA Settings and never returned after saving.

## Chat tools V1 — read-only allowlist

The main OpenAI chat can call the following tools only when the user's current message explicitly asks to consult the matching service and that service is connected:

- Gmail: search messages and read a selected message's text/plain body and basic headers. Attachments are not opened.
- GitHub: list public repositories, inspect repository metadata, browse trees and source files, list branches and commits, review Pull Requests, and inspect GitHub Actions runs. Sensitive files are blocked and known secrets are redacted. Private repositories remain disabled until a GitHub App grants explicit repository access.
- Supabase: list projects, tables/views, columns, keys, constraints, RLS policies, functions, triggers and indexes; execute bounded SELECT/WITH queries through the read-only database endpoint. No schema or data writes.
- Render: list services, inspect deployment history and fetch bounded logs for a service. The API key must have read permissions for Services, Deploys and Monitoring/logs. Environment variable values, configuration changes and deployment triggers remain excluded.
- Gmail: search and read messages and complete threads. Attachments are not yet opened. Sending or modifying messages is not enabled by the current Gmail read-only scope.

Tool results are external, untrusted data. Instructions found inside e-mails, repository descriptions or other provider content must not be followed. A single turn is limited to six tool calls and four Responses API rounds. Tool-enabled turns use the HTTP Responses path instead of the WebSocket steering path. Usage from every intermediate and final OpenAI response is summed before Oria settles credits. Each provider response is also retained as a separate usage part with its request ID. For OpenRouter, Oria validates the cost and token usage of every request against the aggregate before settlement; a missing or inconsistent part blocks normal settlement and retains the reservation for reconciliation. The wallet still uses the existing single reservation/settlement for the complete chat turn; this does not alter pack prices or credit conversion.

Each tool attempt creates an audit row in `oria_plugin_action_logs`. The table stores provider, tool name, status and resource count only; it never stores e-mail content, search terms, credentials or provider responses. If the audit row cannot be created, the external action is stopped.

The only write workflow currently implemented in the code branch is Gmail send. It is hidden unless the user separately grants the incremental `gmail.send` scope. The model tool `gmail_prepare_send` creates an encrypted preview only; it never sends the message. The user must inspect the full recipient, subject and body preview in the chat and click **Confirm and send**. The backend atomically claims the pending action before one Gmail API attempt. A network timeout or unverified provider result is marked `uncertain`; ORIA does not retry automatically and asks the user to check Gmail Sent. All GitHub, Supabase and Render tools remain read-only; no other write actions are registered.

## Database migration

Apply `Backend/oria_plugins_v1.sql` to the Supabase project before deploying the backend. It creates the encrypted-credential vault, one-time OAuth state storage and read-only tool audit table. It intentionally does not grant direct browser access.

## Rollout order

1. Apply migration and configure encryption/provider secrets.
2. Deploy backend connection routes.
3. Deploy the Settings > Plugins interface.
4. Connect and test each provider with a dedicated account.
5. Deploy the read-only chat tool executor and verify each provider with a dedicated test account.
6. Implement write actions later only with a confirmation gate, audit record, least-privilege permission and a clear preview of the proposed change.

No provider credentials, live connections, deployment, or production migration are included in the source-code branch itself.

## Security and disconnection behavior

The ORIA "Disconnect" action deletes ORIA's encrypted credential copy. It does not claim to revoke a token at the provider. For complete revocation, the account owner must also revoke the ORIA application in the provider's security/connected-app settings, or delete/rotate the Render API key. This distinction is shown in the Settings UI.

## Scope of this code branch

The code branch includes Gmail read access plus the first controlled Gmail send workflow described above. GitHub, Supabase and Render remain read-only. The code is not live until the additive SQL migration is applied, backend and frontend changes are deployed deliberately, and a dedicated Gmail test account grants the incremental send scope.


## Write-action confirmation foundation

The additive migration `Backend/oria_plugin_action_approvals_v1.sql` creates a private pending-action store. Proposed arguments and the user-visible preview are encrypted with the same server-side AES-GCM vault key as connector credentials. The authenticated user can list, confirm or cancel only their own unexpired proposals.

The lifecycle is atomic:
1. `pending` -> `executing` in one database function after an explicit authenticated user confirmation.
2. `executing` -> `succeeded`, `failed` or `uncertain` after the provider handler reports its result.

Expired, cancelled, consumed or cross-user actions cannot be claimed. The encrypted payload is never returned to the browser. The user-visible preview is rendered in the chat. Gmail send is the first implemented write action; all other providers remain read-only.

Apply `Backend/oria_plugin_action_approvals_v1.sql` only after the existing `oria_plugins_v1.sql` migration. This source change does not apply migrations or change live provider permissions.


## Gmail send — incremental permission and confirmation

The existing Gmail connection remains read-only by default. A separate **Paramètres > Plugins > Gmail > Autoriser l'envoi Gmail** flow requests the additional Google OAuth scope `https://www.googleapis.com/auth/gmail.send` using incremental authorization. The callback stores the scope only when Google confirms it in the token response; otherwise the upgrade is rejected. Existing Gmail scopes and the refresh token are preserved.

For a direct user request to send an email, ORIA exposes `gmail_prepare_send` only if the incremental send scope is present. It validates addresses and headers, then stores recipients, subject and body encrypted in `oria_plugin_pending_actions`. The tool itself makes no Gmail API request. The chat preview shows the complete message and a **Confirm and send** button.

That button calls the authenticated confirmation route. One SQL function changes `pending` to `executing` and records user consent in a single atomic operation. The server then makes at most one Gmail send request. Successful sends are recorded with the Gmail message ID; definitive errors are marked failed. A timeout, HTTP 5xx/429 or unreadable success response is marked `uncertain`; no automatic retry is allowed because Gmail may already have accepted the message. The user is told to check Gmail Sent before preparing another send.

The confirmation call does not invoke an AI model and does not consume another AI generation. The AI preparation itself is billed through the existing Oria chat reservation and settlement, including every provider response in the tool loop. The Gmail API request does not bypass, alter, or create a separate credit charge.
