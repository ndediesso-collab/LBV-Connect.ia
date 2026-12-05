-- ORIA Plugins: persistent, one-time approval lifecycle for confirmed write actions.
-- Apply after Backend/oria_plugins_v1.sql. The existing read-only tools are unchanged.

create table if not exists public.oria_plugin_pending_actions (
    id uuid primary key default gen_random_uuid(),
    user_id uuid not null references auth.users(id) on delete cascade,
    provider text not null check (provider in ('google', 'github', 'supabase', 'render')),
    action_name text not null check (action_name in ('gmail.send_email', 'github.push_branch_changes', 'github.create_pull_request', 'supabase.execute_ddl', 'render.deploy_service')),
    payload_ciphertext text not null,
    status text not null default 'pending' check (
        status in ('pending', 'approved', 'executing', 'succeeded',
                   'failed', 'cancelled', 'expired')
    ),
    result_summary jsonb,
    expires_at timestamptz not null,
    approved_at timestamptz,
    claimed_at timestamptz,
    completed_at timestamptz,
    created_at timestamptz not null default now(),
    constraint oria_plugin_action_expiry_valid check (expires_at > created_at)
);

create index if not exists idx_oria_plugin_pending_actions_user_status
    on public.oria_plugin_pending_actions (user_id, status, created_at desc);

create index if not exists idx_oria_plugin_pending_actions_expiry
    on public.oria_plugin_pending_actions (expires_at)
    where status in ('pending', 'approved');

alter table public.oria_plugin_pending_actions enable row level security;
revoke all on table public.oria_plugin_pending_actions from public, anon, authenticated;
grant all on table public.oria_plugin_pending_actions to service_role;

-- Confirmation is atomic and can only transition a still-pending, unexpired
-- action belonging to the authenticated user ID passed by the trusted API.
create or replace function public.oria_plugin_approve_pending_action(
    p_action_id uuid,
    p_user_id uuid
)
returns setof jsonb
language sql
security definer
set search_path = pg_catalog, public
as $function$
    update public.oria_plugin_pending_actions a
       set status = 'approved',
           approved_at = now()
     where a.id = p_action_id
       and a.user_id = p_user_id
       and a.status = 'pending'
       and a.expires_at > now()
    returning to_jsonb(a);
$function$;

-- Claim is a second one-time transition. It prevents concurrent requests or
-- replayed HTTP requests from executing the same approved action twice.
create or replace function public.oria_plugin_claim_pending_action(
    p_action_id uuid,
    p_user_id uuid
)
returns setof jsonb
language sql
security definer
set search_path = pg_catalog, public
as $function$
    update public.oria_plugin_pending_actions a
       set status = 'executing',
           claimed_at = now()
     where a.id = p_action_id
       and a.user_id = p_user_id
       and a.status = 'approved'
       and a.expires_at > now()
    returning to_jsonb(a);
$function$;

revoke all on function public.oria_plugin_approve_pending_action(uuid, uuid)
    from public, anon, authenticated;
revoke all on function public.oria_plugin_claim_pending_action(uuid, uuid)
    from public, anon, authenticated;
grant execute on function public.oria_plugin_approve_pending_action(uuid, uuid)
    to service_role;
grant execute on function public.oria_plugin_claim_pending_action(uuid, uuid)
    to service_role;

-- Gmail send, GitHub writes, Supabase DDL and Render manual deploys all require
-- explicit user confirmation and preserve uncertain provider outcomes without retrying.
alter table public.oria_plugin_pending_actions
    drop constraint if exists oria_plugin_pending_actions_status_check;
alter table public.oria_plugin_pending_actions
    add constraint oria_plugin_pending_actions_status_check
    check (status in ('pending', 'approved', 'executing', 'succeeded',
                      'failed', 'cancelled', 'expired', 'uncertain'));
alter table public.oria_plugin_pending_actions
    drop constraint if exists oria_plugin_pending_actions_action_name_check;
alter table public.oria_plugin_pending_actions
    add constraint oria_plugin_pending_actions_action_name_check
    check (action_name in ('gmail.send_email', 'github.push_branch_changes', 'github.create_pull_request', 'supabase.execute_ddl', 'render.deploy_service'));


-- A single atomic transition both records explicit consent and claims execution.
-- If the worker crashes after this transition, the action cannot be replayed.
create or replace function public.oria_plugin_confirm_and_claim_action(
    p_action_id uuid,
    p_user_id uuid
)
returns setof jsonb
language sql
security definer
set search_path = pg_catalog, public
as $function$
    update public.oria_plugin_pending_actions a
       set status = 'executing',
           approved_at = now(),
           claimed_at = now()
     where a.id = p_action_id
       and a.user_id = p_user_id
       and a.status = 'pending'
       and a.expires_at > now()
    returning to_jsonb(a);
$function$;

revoke all on function public.oria_plugin_confirm_and_claim_action(uuid, uuid)
    from public, anon, authenticated;
grant execute on function public.oria_plugin_confirm_and_claim_action(uuid, uuid)
    to service_role;
