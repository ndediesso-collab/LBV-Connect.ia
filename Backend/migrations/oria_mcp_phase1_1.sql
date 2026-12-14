-- ORIA Universal MCP Connect — Phase 1.1
-- Additive migration. Review and apply manually on a non-production environment first.
-- Every discovered tool starts unapproved; a user must explicitly select tools.

alter table public.oria_mcp_connections
    add column if not exists approved_tools jsonb not null default '[]'::jsonb;

do $$
begin
    if not exists (
        select 1
        from pg_constraint
        where conname = 'oria_mcp_connections_approved_tools_check'
          and conrelid = 'public.oria_mcp_connections'::regclass
    ) then
        alter table public.oria_mcp_connections
            add constraint oria_mcp_connections_approved_tools_check
            check (
                case
                    when jsonb_typeof(approved_tools) = 'array'
                    then jsonb_array_length(approved_tools) <= 60
                    else false
                end
            );
    end if;
end $$;

comment on column public.oria_mcp_connections.approved_tools is
    'Tool names explicitly approved by the connection owner; discovery resets this list.';

-- Existing RLS and service_role-only grants from Phase 1 remain unchanged.
