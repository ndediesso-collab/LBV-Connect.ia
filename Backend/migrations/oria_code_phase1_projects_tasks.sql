-- ORIA CODE PHASE 1 — projects, task queue, version metadata and private storage
-- Apply only after review in the intended Supabase environment.

create table if not exists public.oria_code_projects (
    id uuid primary key default gen_random_uuid(),
    user_id uuid not null references auth.users(id) on delete cascade,
    name text not null check (char_length(btrim(name)) between 2 and 80),
    description text null check (description is null or char_length(description) <= 1000),
    status text not null default 'active' check (status in ('active', 'archived')),
    opencode_project_ref text null,
    workspace_ref text null,
    latest_version_id uuid null,
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now(),
    archived_at timestamptz null,
    constraint oria_code_projects_id_user_unique unique (id, user_id),
    constraint oria_code_projects_archive_consistency check (
        (status = 'archived' and archived_at is not null)
        or (status = 'active' and archived_at is null)
    )
);

create table if not exists public.oria_code_tasks (
    id uuid primary key default gen_random_uuid(),
    project_id uuid not null,
    user_id uuid not null references auth.users(id) on delete cascade,
    request_key text not null check (char_length(request_key) between 8 and 120),
    prompt text not null check (char_length(btrim(prompt)) between 1 and 8000),
    status text not null default 'queued' check (status in (
        'queued', 'preparing', 'running', 'verifying', 'saving',
        'completed', 'action_required', 'insufficient_credits', 'failed', 'cancelled'
    )),
    opencode_session_id text null,
    result_summary text null,
    error_code text null,
    started_at timestamptz null,
    finished_at timestamptz null,
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now(),
    metadata jsonb not null default '{}'::jsonb,
    constraint oria_code_tasks_project_owner_fk
        foreign key (project_id, user_id)
        references public.oria_code_projects(id, user_id) on delete cascade,
    constraint oria_code_tasks_user_request_unique unique (user_id, request_key)
);

create table if not exists public.oria_code_versions (
    id uuid primary key default gen_random_uuid(),
    project_id uuid not null,
    user_id uuid not null references auth.users(id) on delete cascade,
    version_no integer not null check (version_no > 0),
    storage_bucket text not null default 'oria-code' check (storage_bucket = 'oria-code'),
    storage_path text not null,
    archive_size bigint not null check (archive_size > 0),
    sha256 text not null check (sha256 ~ '^[a-f0-9]{64}$'),
    manifest jsonb not null default '{}'::jsonb,
    reason text not null default 'task_completed' check (reason in ('task_completed', 'checkpoint', 'before_restore', 'manual')),
    created_at timestamptz not null default now(),
    constraint oria_code_versions_project_owner_fk
        foreign key (project_id, user_id)
        references public.oria_code_projects(id, user_id) on delete cascade,
    constraint oria_code_versions_project_version_unique unique (project_id, version_no),
    constraint oria_code_versions_id_project_owner_unique unique (id, project_id, user_id),
    constraint oria_code_versions_path_unique unique (storage_bucket, storage_path),
    constraint oria_code_versions_owner_path check (
        storage_path like user_id::text || '/' || project_id::text || '/%'
    )
);

-- Keep latest_version_id within the same project and owner.
alter table public.oria_code_projects
    drop constraint if exists oria_code_projects_latest_version_fk;
alter table public.oria_code_projects
    add constraint oria_code_projects_latest_version_fk
    foreign key (latest_version_id, id, user_id)
    references public.oria_code_versions(id, project_id, user_id)
    deferrable initially deferred;

create index if not exists oria_code_projects_user_updated_idx
    on public.oria_code_projects(user_id, updated_at desc);
create index if not exists oria_code_tasks_project_created_idx
    on public.oria_code_tasks(user_id, project_id, created_at desc);
create index if not exists oria_code_tasks_queue_idx
    on public.oria_code_tasks(status, created_at)
    where status in ('queued', 'preparing', 'running', 'verifying', 'saving');
create index if not exists oria_code_versions_project_idx
    on public.oria_code_versions(user_id, project_id, version_no desc);

alter table public.oria_code_projects enable row level security;
alter table public.oria_code_tasks enable row level security;
alter table public.oria_code_versions enable row level security;

-- Policies are restrictive to the authenticated owner. The backend repeats
-- owner filters because its current service-role Supabase client bypasses RLS.
drop policy if exists oria_code_projects_select_own on public.oria_code_projects;
create policy oria_code_projects_select_own on public.oria_code_projects
    for select to authenticated using ((select auth.uid()) = user_id);

drop policy if exists oria_code_tasks_select_own on public.oria_code_tasks;
create policy oria_code_tasks_select_own on public.oria_code_tasks
    for select to authenticated using ((select auth.uid()) = user_id);

drop policy if exists oria_code_versions_select_own on public.oria_code_versions;
create policy oria_code_versions_select_own on public.oria_code_versions
    for select to authenticated using ((select auth.uid()) = user_id);

grant select on public.oria_code_projects to authenticated;
grant select on public.oria_code_tasks to authenticated;
grant select on public.oria_code_versions to authenticated;
grant select, insert, update, delete on public.oria_code_projects to service_role;
grant select, insert, update, delete on public.oria_code_tasks to service_role;
grant select, insert, update, delete on public.oria_code_versions to service_role;

-- Dedicated private bucket. Snapshots use immutable paths and ZIP archives;
-- 100 MiB is the initial application guard and can be raised after plan review.
insert into storage.buckets (id, name, public, file_size_limit)
values ('oria-code', 'oria-code', false, 104857600)
on conflict (id) do update set public = false;

drop policy if exists oria_code_storage_select_own on storage.objects;
create policy oria_code_storage_select_own on storage.objects
    for select to authenticated
    using (
        bucket_id = 'oria-code'
        and (storage.foldername(name))[1] = (select auth.uid())::text
        and exists (
            select 1 from public.oria_code_projects p
            where p.id::text = (storage.foldername(name))[2]
              and p.user_id = (select auth.uid())
        )
    );

comment on table public.oria_code_projects is 'ORIA Code projects; every row belongs to one authenticated ORIA user.';
comment on table public.oria_code_tasks is 'ORIA Code task queue and task lifecycle.';
comment on table public.oria_code_versions is 'Immutable version metadata for ORIA Code project ZIP snapshots in private Supabase Storage.';
