-- ORIA CODE PHASE 5.3 — immutable per-file objects and atomic Runtime checkpoints
-- PostgreSQL has no built-in jsonb_object_length(jsonb); define a safe helper.
CREATE OR REPLACE FUNCTION public.oria_code_jsonb_object_length(p_value jsonb)
RETURNS integer
LANGUAGE sql
IMMUTABLE
STRICT
PARALLEL SAFE
SET search_path = pg_catalog
AS $function$
    SELECT count(*)::integer FROM jsonb_object_keys(p_value);
$function$;

REVOKE ALL ON FUNCTION public.oria_code_jsonb_object_length(jsonb) FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.oria_code_jsonb_object_length(jsonb) TO service_role;

-- Additive migration. Requires Phase 1 projects and Phase 5.1 device registry.

create table if not exists public.oria_code_runtime_checkpoints (
    id uuid primary key default gen_random_uuid(),
    project_id uuid not null,
    user_id uuid not null references auth.users(id) on delete cascade,
    device_id uuid not null,
    request_id uuid not null,
    version_no integer not null check (version_no > 0),
    manifest jsonb not null,
    manifest_sha256 text not null check (manifest_sha256 ~ '^[a-f0-9]{64}$'),
    total_bytes bigint not null check (total_bytes >= 0 and total_bytes <= 524288000),
    file_count integer not null check (file_count between 0 and 20000),
    created_at timestamptz not null default now(),
    constraint oria_code_runtime_checkpoints_project_owner_fk
        foreign key (project_id, user_id)
        references public.oria_code_projects(id, user_id) on delete cascade,
    constraint oria_code_runtime_checkpoints_device_owner_fk
        foreign key (device_id, user_id)
        references public.oria_code_runtime_devices(id, user_id) on delete cascade,
    constraint oria_code_runtime_checkpoints_project_version_unique unique (project_id, version_no),
    constraint oria_code_runtime_checkpoints_id_project_owner_unique unique (id, project_id, user_id),
    constraint oria_code_runtime_checkpoints_request_unique unique (device_id, request_id),
    constraint oria_code_runtime_checkpoints_manifest_shape check (
        jsonb_typeof(manifest) = 'object'
        and manifest ->> 'format' = '1'
        and jsonb_typeof(manifest -> 'files') = 'object'
        and public.oria_code_jsonb_object_length(manifest -> 'files') = file_count
        and (not (manifest ? 'tombstones') or jsonb_typeof(manifest -> 'tombstones') = 'array')
    )
);

alter table public.oria_code_projects
    add column if not exists latest_runtime_checkpoint_id uuid null;

alter table public.oria_code_projects
    drop constraint if exists oria_code_projects_latest_runtime_checkpoint_fk;
alter table public.oria_code_projects
    add constraint oria_code_projects_latest_runtime_checkpoint_fk
    foreign key (latest_runtime_checkpoint_id, id, user_id)
    references public.oria_code_runtime_checkpoints(id, project_id, user_id)
    deferrable initially deferred;

create index if not exists oria_code_runtime_checkpoints_project_idx
    on public.oria_code_runtime_checkpoints(user_id, project_id, version_no desc);
create index if not exists oria_code_runtime_checkpoints_device_idx
    on public.oria_code_runtime_checkpoints(device_id, created_at desc);

alter table public.oria_code_runtime_checkpoints enable row level security;
revoke all on public.oria_code_runtime_checkpoints from anon, authenticated;
grant select, insert, update, delete on public.oria_code_runtime_checkpoints to service_role;

create or replace function public.oria_code_runtime_commit_checkpoint(
    p_device_id uuid,
    p_user_id uuid,
    p_project_id uuid,
    p_request_id uuid,
    p_expected_checkpoint_id uuid,
    p_manifest jsonb,
    p_manifest_sha256 text,
    p_total_bytes bigint,
    p_file_count integer
)
returns jsonb
language plpgsql
security definer
set search_path = pg_catalog, public
as $$
declare
    v_project public.oria_code_projects%rowtype;
    v_device public.oria_code_runtime_devices%rowtype;
    v_existing public.oria_code_runtime_checkpoints%rowtype;
    v_checkpoint public.oria_code_runtime_checkpoints%rowtype;
    v_next_version integer;
begin
    if p_device_id is null or p_user_id is null or p_project_id is null or p_request_id is null then
        raise exception 'invalid_runtime_checkpoint_identity';
    end if;
    if p_manifest is null or jsonb_typeof(p_manifest) <> 'object'
       or p_manifest ->> 'format' <> '1'
       or jsonb_typeof(p_manifest -> 'files') <> 'object'
       or (p_manifest ? 'tombstones' and jsonb_typeof(p_manifest -> 'tombstones') <> 'array') then
        raise exception 'invalid_runtime_checkpoint_manifest';
    end if;
    if p_manifest_sha256 is null or p_manifest_sha256 !~ '^[a-f0-9]{64}$'
       or p_total_bytes is null or p_total_bytes < 0 or p_total_bytes > 524288000
       or p_file_count is null or p_file_count < 0 or p_file_count > 20000
       or public.oria_code_jsonb_object_length(p_manifest -> 'files') <> p_file_count then
        raise exception 'invalid_runtime_checkpoint_metadata';
    end if;

    -- Idempotent replay is checked before the latest-cursor comparison because
    -- the first commit may have succeeded while its HTTP response was lost.
    select * into v_existing
      from public.oria_code_runtime_checkpoints
     where device_id = p_device_id and request_id = p_request_id;
    if found then
        if v_existing.user_id <> p_user_id
           or v_existing.project_id <> p_project_id
           or v_existing.manifest_sha256 <> p_manifest_sha256 then
            raise exception 'runtime_checkpoint_idempotency_conflict';
        end if;
        select * into v_project
          from public.oria_code_projects
         where id = p_project_id and user_id = p_user_id
         for update;
        if not found or v_project.status <> 'active' then
            raise exception 'oria_code_project_not_found_or_archived';
        end if;
        if v_project.latest_runtime_checkpoint_id is distinct from v_existing.id then
            raise exception 'runtime_checkpoint_conflict';
        end if;
        return to_jsonb(v_existing);
    end if;

    select * into v_project
      from public.oria_code_projects
     where id = p_project_id and user_id = p_user_id
     for update;
    if not found or v_project.status <> 'active' then
        raise exception 'oria_code_project_not_found_or_archived';
    end if;
    if v_project.latest_runtime_checkpoint_id is distinct from p_expected_checkpoint_id then
        raise exception 'runtime_checkpoint_conflict';
    end if;

    select * into v_device
      from public.oria_code_runtime_devices
     where id = p_device_id and user_id = p_user_id and status = 'active'
     for update;
    if not found then
        raise exception 'oria_code_runtime_device_not_active';
    end if;

    select coalesce(max(version_no), 0) + 1
      into v_next_version
      from public.oria_code_runtime_checkpoints
     where project_id = p_project_id and user_id = p_user_id;

    insert into public.oria_code_runtime_checkpoints (
        project_id, user_id, device_id, request_id, version_no,
        manifest, manifest_sha256, total_bytes, file_count
    ) values (
        p_project_id, p_user_id, p_device_id, p_request_id, v_next_version,
        p_manifest, p_manifest_sha256, p_total_bytes, p_file_count
    ) returning * into v_checkpoint;

    update public.oria_code_projects
       set latest_runtime_checkpoint_id = v_checkpoint.id,
           updated_at = now()
     where id = p_project_id and user_id = p_user_id;

    return to_jsonb(v_checkpoint);
end;
$$;

revoke all on function public.oria_code_runtime_commit_checkpoint(
    uuid, uuid, uuid, uuid, uuid, jsonb, text, bigint, integer
) from public, anon, authenticated;
grant execute on function public.oria_code_runtime_commit_checkpoint(
    uuid, uuid, uuid, uuid, uuid, jsonb, text, bigint, integer
) to service_role;

comment on table public.oria_code_runtime_checkpoints is
    'Immutable confirmed file manifests for Oria Runtime. File bodies live in the private oria-code Storage bucket.';
comment on column public.oria_code_projects.latest_runtime_checkpoint_id is
    'Latest atomically confirmed local Runtime checkpoint; distinct from legacy ZIP snapshots.';
