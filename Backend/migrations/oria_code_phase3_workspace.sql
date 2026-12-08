-- ORIA CODE WORKSPACE PHASE — persist OpenCode session references per project.
-- Depends on oria_code_phase1_projects_tasks.sql. Review before applying.

alter table public.oria_code_projects
    add column if not exists opencode_session_id text null;

alter table public.oria_code_projects
    drop constraint if exists oria_code_projects_opencode_session_id_check;

alter table public.oria_code_projects
    add constraint oria_code_projects_opencode_session_id_check
    check (
        opencode_session_id is null
        or opencode_session_id ~ '^[A-Za-z0-9_-]{3,128}$'
    );

comment on column public.oria_code_projects.opencode_session_id is
    'Opaque OpenCode session reference for this owner-scoped project; not an authentication token.';

-- RLS and grants from Phase 1 remain unchanged. The backend uses the service
-- role but repeats user_id and project_id predicates for every read/write.
