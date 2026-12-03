# ORIA Supabase C1-C8 — deployment status

Date: 2026-12-03
Repository: `ndediesso-collab/LBV-Connect.ia`
Supabase production project: `LBV-Connect.ia` (`usxwlaoudcspxbcolnpn`)
Organization: `TRADE MIND`

## Applied migrations

The live Supabase project was inspected before any write. C1-C5 objects already existed, so the original C1-C5 migrations were not replayed. An assertion-only baseline was run first; it validates the pre-existing tables, RPCs, Assistant archive/business/banner columns and refuses to proceed when prerequisites are missing or C6-C8 objects are already present.

The following migrations were then applied successfully to the live project, in this order:

1. `oria_existing_c1_c5_baseline` — 20261203123914
2. `oria_assistant_customer_memory_c6` — 20261203123931
3. `oria_assistant_identity_recovery_c7` — 20261203123946
4. `oria_assistant_identity_email_recovery_c8` — 20261203124000
5. `oria_supabase_security_hardening_post_c8` — 20261203124409
6. `oria_supabase_post_c8_policy_index_followup` — 20261203124630

## Live verification

Verified against the live production project after deployment:

- 111/111 public tables have Row Level Security enabled.
- C6-C8 tables exist and have RLS enabled.
- 30/30 foreign keys in the C6-C8 scope are covered by valid leading indexes.
- 24 existing policies using direct `auth.uid()` expressions were changed to init-plan style expressions.
- The duplicate authenticated SELECT policy on `public.profiles` was removed; one equivalent owner-only SELECT policy remains.
- Trigger-only functions `handle_new_user`, `oria_assistant_commercial_reports_guard_owner_v1`, `oria_assistant_sales_guard_owner_v1`, `oria_v7_updated_at` and `update_updated_at` are not executable by `anon` or `authenticated`; their search paths are pinned.
- `oria_course_audio_import_upload_allowed(text)` remains executable by `authenticated` by design because the existing `oria-course-staging` Storage INSERT policy calls it. Anonymous execution is revoked and its search path is pinned.
- Existing Assistant message rows were preserved: 116 messages remain; the C6 migration reclassified 53 historic `role='user'` messages as `sender_type='visitor'`. No message rows were deleted.
- C6-C8 operational tables/challenge queues are empty after migration, as expected.

## CI validation

GitHub Actions run `47108691133` completed successfully:

- Backend Commerce/Assistant contract tests: PASS
- Complete C1-C8 migration chain and SQL smoke tests on isolated PostgreSQL: PASS
- Post-C8 security/index hardening migrations on isolated PostgreSQL: PASS
- Frontend Next.js build: PASS

Run: https://github.com/ndediesso-collab/LBV-Connect.ia/actions/runs/47108691133

## Known remaining checks

These items are not represented as completed:

- End-to-end email OTP delivery through the existing Brevo worker has not yet been exercised against a real test mailbox.
- Visitor push delivery and human takeover have not yet been validated with a live browser session.
- Real payment/order and ticket check-in flows still require functional tests with designated test accounts and test data.
- Supabase Auth leaked-password protection remains disabled because the current organization is on the Free plan.
- Supabase's global advisor still reports foreign-key/index and unused-index notices outside the C6-C8 scope. Do not mass-create or drop indexes without workload review.
- The `authenticated` execute permission on `oria_course_audio_import_upload_allowed(text)` is intentional as described above.

## Safety notes

- The unrelated Supabase project `TRADE MIND SUPABASE` was identified as a trading-app database and was not modified.
- No production payment, OTP email, or push notification was sent during this deployment.
- No fixture SQL was executed against production.
