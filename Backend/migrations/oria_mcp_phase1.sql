-- ORIA Universal MCP Connect — Phase 1
-- Additive only. Apply manually after reviewing the migration; never run at app startup.

create table if not exists public.oria_mcp_connections (
    id uuid primary key default gen_random_uuid(),
    user_id uuid not null references auth.users(id) on delete cascade,
    name text not null check (char_length(name) between 2 and 80),
    slug text not null check (slug ~ '^[a-z0-9]([a-z0-9-]{0,46}[a-z0-9])?$'),
    server_url text not null,
    auth_type text not null check (auth_type in ('none', 'bearer', 'github_oauth', 'google_oauth')),
    credential_ciphertext text,
    tool_cache jsonb not null default '[]'::jsonb,
    server_info jsonb not null default '{}'::jsonb,
    status text not null default 'pending_test'
        check (status in ('pending_test', 'connected', 'connected_no_read_tools', 'error')),
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now(),
    unique (user_id, slug),
    check ((auth_type = 'bearer' and credential_ciphertext is not null)
        or (auth_type <> 'bearer' and credential_ciphertext is null))
);

create index if not exists idx_oria_mcp_connections_user_status
    on public.oria_mcp_connections(user_id, status);

create table if not exists public.oria_mcp_tool_action_logs (
    id uuid primary key default gen_random_uuid(),
    user_id uuid not null references auth.users(id) on delete cascade,
    connection_id uuid not null references public.oria_mcp_connections(id) on delete cascade,
    tool_name text not null check (char_length(tool_name) between 1 and 128),
    status text not null check (status in ('started', 'success', 'error')),
    error_code text,
    created_at timestamptz not null default now(),
    finished_at timestamptz
);

create index if not exists idx_oria_mcp_tool_logs_user_created
    on public.oria_mcp_tool_action_logs(user_id, created_at desc);

alter table public.oria_mcp_connections enable row level security;
alter table public.oria_mcp_tool_action_logs enable row level security;

revoke all on table public.oria_mcp_connections from anon, authenticated;
revoke all on table public.oria_mcp_tool_action_logs from anon, authenticated;
grant all on table public.oria_mcp_connections to service_role;
grant all on table public.oria_mcp_tool_action_logs to service_role;
