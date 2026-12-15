-- ORIA MCP: tool-level action permissions and generic one-time action confirmations.
-- Additive only. Apply after:
--   1) Backend/migrations/oria_mcp_phase1.sql
--   2) Backend/migrations/oria_mcp_phase1_1.sql
--   3) Backend/oria_plugin_action_approvals_v1.sql
-- Review and apply manually in Supabase; never run automatically at app startup.

alter table public.oria_mcp_connections
    add column if not exists approved_action_tools jsonb not null default '[]'::jsonb,
    add column if not exists direct_action_tools jsonb not null default '[]'::jsonb;

alter table public.oria_mcp_connections
    drop constraint if exists oria_mcp_connections_approved_action_tools_check,
    drop constraint if exists oria_mcp_connections_direct_action_tools_check;

alter table public.oria_mcp_connections
    add constraint oria_mcp_connections_approved_action_tools_check
        check (
            case
                when jsonb_typeof(approved_action_tools) = 'array'
                then jsonb_array_length(approved_action_tools) <= 60
                else false
            end
        ),
    add constraint oria_mcp_connections_direct_action_tools_check
        check (
            case
                when jsonb_typeof(direct_action_tools) = 'array'
                    and jsonb_typeof(approved_action_tools) = 'array'
                then jsonb_array_length(direct_action_tools) <= 60
                    and approved_action_tools @> direct_action_tools
                else false
            end
        );

comment on column public.oria_mcp_connections.approved_action_tools is
    'MCP write/action tools explicitly approved by the connection owner; reset after every discovery.';
comment on column public.oria_mcp_connections.direct_action_tools is
    'Subset of approved_action_tools explicitly allowed to run directly. Sensitive and unclassified tools are never eligible for direct execution.';

-- Generic MCP write actions reuse ORIA's encrypted, expiring, one-time confirmation lifecycle.
alter table public.oria_plugin_pending_actions
    drop constraint if exists oria_plugin_pending_actions_provider_check,
    drop constraint if exists oria_plugin_pending_actions_action_name_check;

alter table public.oria_plugin_pending_actions
    add constraint oria_plugin_pending_actions_provider_check
        check (provider in ('google', 'github', 'supabase', 'render', 'mcp')),
    add constraint oria_plugin_pending_actions_action_name_check
        check (
            action_name in (
                'gmail.send_email',
                'github.push_branch_changes',
                'github.create_pull_request',
                'supabase.execute_ddl',
                'render.deploy_service',
                'mcp.execute_tool'
            )
        );

-- Preserve an explicit audit distinction when an MCP transport fails after a call
-- may already have reached the remote server. Such actions must not be retried blindly.
alter table public.oria_mcp_tool_action_logs
    drop constraint if exists oria_mcp_tool_action_logs_status_check;

alter table public.oria_mcp_tool_action_logs
    add constraint oria_mcp_tool_action_logs_status_check
        check (status in ('started', 'success', 'error', 'uncertain'));
