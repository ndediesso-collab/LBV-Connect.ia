-- ORIA Universal MCP Connect — Phase 1.2
-- Integrity hardening: ensure a tool-action log belongs to the same user
-- as the MCP connection it references.
-- Apply manually, after Phase 1 and Phase 1.1, on a development database first.
-- This migration is additive and idempotent. It is never run at app startup.

DO $$
BEGIN
    IF to_regclass('public.oria_mcp_connections') IS NULL THEN
        RAISE EXCEPTION 'Missing public.oria_mcp_connections; apply oria_mcp_phase1.sql first.';
    END IF;

    IF to_regclass('public.oria_mcp_tool_action_logs') IS NULL THEN
        RAISE EXCEPTION 'Missing public.oria_mcp_tool_action_logs; apply oria_mcp_phase1.sql first.';
    END IF;
END $$;

-- A composite unique key is required as the target of the composite FK.
-- id remains the primary key; this additionally binds id to its owner.
DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1
        FROM pg_constraint
        WHERE conrelid = 'public.oria_mcp_connections'::regclass
          AND conname = 'oria_mcp_connections_id_user_id_key'
          AND contype = 'u'
    ) THEN
        ALTER TABLE public.oria_mcp_connections
            ADD CONSTRAINT oria_mcp_connections_id_user_id_key UNIQUE (id, user_id);
    END IF;
END $$;

-- Refuse to install the constraint silently over inconsistent historical rows.
DO $$
BEGIN
    IF EXISTS (
        SELECT 1
        FROM public.oria_mcp_tool_action_logs AS logs
        LEFT JOIN public.oria_mcp_connections AS connections
          ON connections.id = logs.connection_id
         AND connections.user_id = logs.user_id
        WHERE connections.id IS NULL
    ) THEN
        RAISE EXCEPTION
            'MCP action logs contain connection/user mismatches. Reconcile these rows before applying Phase 1.2.';
    END IF;
END $$;

DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1
        FROM pg_constraint
        WHERE conrelid = 'public.oria_mcp_tool_action_logs'::regclass
          AND conname = 'oria_mcp_tool_logs_connection_owner_fkey'
          AND contype = 'f'
    ) THEN
        ALTER TABLE public.oria_mcp_tool_action_logs
            ADD CONSTRAINT oria_mcp_tool_logs_connection_owner_fkey
            FOREIGN KEY (connection_id, user_id)
            REFERENCES public.oria_mcp_connections (id, user_id)
            ON DELETE CASCADE
            NOT VALID;
    END IF;
END $$;

ALTER TABLE public.oria_mcp_tool_action_logs
    VALIDATE CONSTRAINT oria_mcp_tool_logs_connection_owner_fkey;

CREATE INDEX IF NOT EXISTS idx_oria_mcp_tool_logs_connection_owner
    ON public.oria_mcp_tool_action_logs (connection_id, user_id);

COMMENT ON CONSTRAINT oria_mcp_tool_logs_connection_owner_fkey
    ON public.oria_mcp_tool_action_logs IS
    'Ensures each MCP audit record belongs to the owner of its referenced connection.';

-- Keep the Phase 1 RLS and service_role-only grants unchanged.
