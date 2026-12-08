-- ORIA CODE PHASE 2 — snapshot metadata and atomic version commit
-- DEPENDS ON: oria_code_phase1_projects_tasks.sql
-- Review and apply only in the intended Supabase environment.

alter table public.oria_code_versions
    add column if not exists comment text null;

alter table public.oria_code_versions
    drop constraint if exists oria_code_versions_comment_check;
alter table public.oria_code_versions
    add constraint oria_code_versions_comment_check
    check (comment is null or char_length(comment) <= 500);

-- One transaction per project assigns the next version number, inserts the
-- uploaded immutable object metadata, and advances latest_version_id together.
-- The backend calls this RPC only after validating the JWT and project owner.
create or replace function public.oria_code_commit_version(
    p_user_id uuid,
    p_project_id uuid,
    p_storage_bucket text,
    p_storage_path text,
    p_archive_size bigint,
    p_sha256 text,
    p_manifest jsonb,
    p_reason text,
    p_comment text default null
)
returns jsonb
language plpgsql
security invoker
set search_path = public
as $$
declare
    v_project public.oria_code_projects%rowtype;
    v_version public.oria_code_versions%rowtype;
    v_next_version integer;
    v_manifest jsonb;
begin
    if p_user_id is null or p_project_id is null then
        raise exception 'invalid_owner_or_project';
    end if;
    if p_storage_bucket is distinct from 'oria-code' then
        raise exception 'invalid_snapshot_bucket';
    end if;
    if p_storage_path is null
       or p_storage_path not like p_user_id::text || '/' || p_project_id::text || '/%' then
        raise exception 'invalid_snapshot_path';
    end if;
    if p_archive_size is null or p_archive_size <= 0 then
        raise exception 'invalid_snapshot_size';
    end if;
    if p_sha256 is null or p_sha256 !~ '^[a-f0-9]{64}$' then
        raise exception 'invalid_snapshot_hash';
    end if;
    if p_reason is null or p_reason not in ('task_completed', 'checkpoint', 'before_restore', 'manual') then
        raise exception 'invalid_snapshot_reason';
    end if;
    if p_comment is not null and char_length(p_comment) > 500 then
        raise exception 'snapshot_comment_too_long';
    end if;

    select * into v_project
      from public.oria_code_projects
     where id = p_project_id and user_id = p_user_id
     for update;

    if not found then
        raise exception 'oria_code_project_not_found';
    end if;
    if v_project.status <> 'active' then
        raise exception 'oria_code_project_archived';
    end if;

    select coalesce(max(version_no), 0) + 1
      into v_next_version
      from public.oria_code_versions
     where project_id = p_project_id and user_id = p_user_id;

    v_manifest := coalesce(p_manifest, '{}'::jsonb)
                  || jsonb_build_object('version_no', v_next_version);

    insert into public.oria_code_versions (
        project_id, user_id, version_no, storage_bucket, storage_path,
        archive_size, sha256, manifest, reason, comment
    ) values (
        p_project_id, p_user_id, v_next_version, p_storage_bucket, p_storage_path,
        p_archive_size, p_sha256, v_manifest, p_reason, p_comment
    )
    returning * into v_version;

    update public.oria_code_projects
       set latest_version_id = v_version.id,
           updated_at = now()
     where id = p_project_id and user_id = p_user_id;

    return to_jsonb(v_version);
end;
$$;

revoke all on function public.oria_code_commit_version(
    uuid, uuid, text, text, bigint, text, jsonb, text, text
) from public, anon, authenticated;
grant execute on function public.oria_code_commit_version(
    uuid, uuid, text, text, bigint, text, jsonb, text, text
) to service_role;

comment on function public.oria_code_commit_version(
    uuid, uuid, text, text, bigint, text, jsonb, text, text
) is 'Atomically commits an uploaded ORIA Code snapshot and updates the project latest_version_id.';
