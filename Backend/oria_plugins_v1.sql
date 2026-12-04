-- ORIA Plugins V1: isolated, encrypted external-provider credentials.
-- Credentials are only read/written by the FastAPI service using service_role.
create table if not exists public.oria_plugin_connections (
    id uuid primary key default gen_random_uuid(),
    user_id uuid not null references auth.users(id) on delete cascade,
    provider text not null check (provider in ('google', 'github', 'supabase', 'render')),
    provider_account_id text not null,
    account_label text not null,
    credential_ciphertext text not null,
    scopes text[] not null default '{}',
    metadata jsonb not null default '{}'::jsonb,
    status text not null default 'connected'
        check (status in ('connected', 'error', 'reauth_required')),
    last_checked_at timestamptz,
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now(),
    unique (user_id, provider)
);

create index if not exists idx_oria_plugin_connections_user
    on public.oria_plugin_connections (user_id, provider);

create table if not exists public.oria_plugin_oauth_states (
    state_hash text primary key,
    user_id uuid not null references auth.users(id) on delete cascade,
    provider text not null check (provider in ('google', 'github', 'supabase')),
    payload_ciphertext text not null,
    expires_at timestamptz not null,
    created_at timestamptz not null default now()
);

create index if not exists idx_oria_plugin_oauth_states_expiry
    on public.oria_plugin_oauth_states (expires_at);

alter table public.oria_plugin_connections enable row level security;
alter table public.oria_plugin_oauth_states enable row level security;

-- No browser/client access. The FastAPI service uses the existing service-role client.
revoke all on table public.oria_plugin_connections from public, anon, authenticated;
revoke all on table public.oria_plugin_oauth_states from public, anon, authenticated;
grant all on table public.oria_plugin_connections to service_role;
grant all on table public.oria_plugin_oauth_states to service_role;

-- Atomic one-time state consumption prevents OAuth callback replay/races.
create or replace function public.oria_plugin_consume_oauth_state(p_state_hash text)
returns setof jsonb
language sql
security definer
set search_path = pg_catalog, public
as $function$
    delete from public.oria_plugin_oauth_states s
    where s.state_hash = p_state_hash
      and s.expires_at > now()
    returning to_jsonb(s);
$function$;

revoke all on function public.oria_plugin_consume_oauth_state(text) from public, anon, authenticated;
grant execute on function public.oria_plugin_consume_oauth_state(text) to service_role;


-- Minimal audit trail for server-executed, read-only plugin tool calls.
-- Never store message bodies, search queries, access tokens or API responses.
create table if not exists public.oria_plugin_action_logs (
    id uuid primary key default gen_random_uuid(),
    user_id uuid not null references auth.users(id) on delete cascade,
    provider text not null check (provider in ('google', 'github', 'supabase', 'render')),
    tool_name text not null,
    status text not null default 'started'
        check (status in ('started', 'success', 'error', 'reauth_required')),
    resource_count integer not null default 0 check (resource_count >= 0),
    error_code text,
    created_at timestamptz not null default now()
);

create index if not exists idx_oria_plugin_action_logs_user_created
    on public.oria_plugin_action_logs (user_id, created_at desc);

alter table public.oria_plugin_action_logs enable row level security;
revoke all on table public.oria_plugin_action_logs from public, anon, authenticated;
grant all on table public.oria_plugin_action_logs to service_role;
