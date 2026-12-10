# Oria Code — Phase 5.1 Runtime Registry

## Routes

All routes are under `/oria-code`.

| Method | Path | Auth | Purpose |
|---|---|---|---|
| POST | `/runtime/enrollments` | Supabase user bearer + `user-id` | Create a single-use, 15-minute enrollment token |
| POST | `/runtime/enroll` | One-time enrollment token in body | Register a Windows device public key |
| POST | `/runtime/token` | Ed25519 device proof | Issue a 5-minute Runtime access token |
| GET | `/runtime/devices` | Supabase user bearer + `user-id` | List the user's devices |
| POST | `/runtime/devices/{device_id}/revoke` | Supabase user bearer + `user-id` | Revoke a device |
| WS | `/runtime/ws` | First WebSocket frame contains short-lived access token | Heartbeat, durable message delivery, ack and reconnect cursor |

## Device authentication

The Runtime generates its own Ed25519 key pair locally. Only the raw public key and its
SHA-256 fingerprint are stored server-side. The one-time enrollment token is stored as a
SHA-256 hash. The Runtime proves possession of its private key by signing this canonical
UTF-8 payload:

```text
oria-code-runtime-token-v1\n{device_id}\n{unix_timestamp}\n{nonce}
```

The nonce is single-use. The resulting JWT is scoped to `runtime:connect` and expires after
five minutes. Revocation is checked on each new WebSocket authentication; an established
socket also stops accepting work once its token expires.

## WebSocket protocol v1

First frame:

```json
{"type":"authenticate","access_token":"..."}
```

Ready frame:

```json
{"type":"ready","protocol":1,"device_id":"...","resume_cursor":0,"heartbeat_interval_seconds":20}
```

Runtime frames:

```json
{"type":"heartbeat"}
{"type":"ack","cursor":1}
```

Server message frame:

```json
{"type":"message","protocol":1,"id":"...","cursor":1,"message_type":"task","project_id":"...","payload":{},"signature":"...","created_at":"..."}
```

Messages are stored in PostgreSQL before delivery. The sequence is monotonic per device.
Unacknowledged messages are delivered again after reconnect. Acknowledging a later sequence
does not advance the durable cursor over a missing earlier acknowledgement. The message
content signature is Ed25519 over canonical JSON containing `message_id`, `device_id`,
`project_id`, `message_type`, `payload`, and protocol version 1.

## Internal dispatch API

`OriaCodeRuntimeService.enqueue_message(...)` is the backend dispatch seam for future Oria
agent orchestration. It validates device ownership, checks an active project owner relation
in the SQL RPC, signs the message, and inserts an idempotent per-device message. It is not
exposed as a user-facing HTTP endpoint.

## Environment

- `ORIA_CODE_RUNTIME_JWT_SECRET`: random secret with at least 32 characters.
- `ORIA_CODE_RUNTIME_MESSAGE_SIGNING_KEY`: base64url-encoded 32-byte Ed25519 private seed.

The private signing key belongs only in Render's secret environment. The corresponding
public key is returned during token exchange and will be pinned in the Windows Runtime
bootstrap during Phase 5.2. Do not commit either secret into the repository.

## Scope boundary

This phase adds the device registry and WSS transport foundation only. It does not yet
install the Windows Runtime, assign tasks from the Oria agent UI, synchronize project files,
or create cloud checkpoints. Those remain in Phases 5.2–5.4 and 5.5.
