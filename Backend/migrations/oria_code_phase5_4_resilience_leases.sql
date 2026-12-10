-- ORIA CODE PHASE 5.4 — durable single-writer project leases
-- Additive migration. Requires the Phase 5.1 project/device registry and Phase 5.3 checkpoints.

create table if not exists public.oria_code_runtime_project_leases (
    project_id uuid primary key,
    user_id uuid not null references auth.users(id) on delete cascade,
    device_id uuid not null,
    lease_token uuid not null,
    acquired_at timestamptz not null default now(),
    expires_at timestamptz not null,
    updated_at timestamptz not null default now(),
    constraint oria_code_runtime_project_leases_project_owner_fk
        foreign key (project_id, user_id)
        references public.oria_code_projects(id, user_id) on delete cascade,
    constraint oria_code_runtime_project_leases_device_owner_fk
        foreign key (device_id, user_id)
        references public.oria_code_runtime_devices(id, user_id) on delete cascade,
    constraint oria_code_runtime_project_leases_expiry_check
        check (expires_at > acquired_at)
);

create index if not exists oria_code_runtime_project_leases_expiry_idx
    on public.oria_code_runtime_project_leases(expires_at);

alter table public.oria_code_runtime_project_leases enable row level security;
revoke all on public.oria_code_runtime_project_leases from anon, authenticated;
grant select, insert, update, delete on public.oria_code_runtime_project_leases to service_role;

create or replace function public.oria_code_runtime_acquire_project_lease(
    p_user_id uuid,
    p_project_id uuid,
    p_device_id uuid,
    p_lease_token uuid,
    p_ttl_seconds integer default 90
)
returns jsonb
language plpgsql
security definer
set search_path = pg_catalog, public
as $$
declare
    v_project public.oria_code_projects%rowtype;
    v_device public.oria_code_runtime_devices%rowtype;
    v_lease public.oria_code_runtime_project_leases%rowtype;
begin
    if p_user_id is null or p_project_id is null or p_device_id is null or p_lease_token is null
       or p_ttl_seconds is null or p_ttl_seconds < 45 or p_ttl_seconds > 300 then
        raise exception 'invalid_runtime_project_lease_request';
    end if;

    select * into v_project
      from public.oria_code_projects
     where id = p_project_id and user_id = p_user_id and status = 'active';
    if not found then
        raise exception 'oria_code_project_not_found_or_archived';
    end if;

    select * into v_device
      from public.oria_code_runtime_devices
     where id = p_device_id and user_id = p_user_id and status = 'active';
    if not found then
        raise exception 'oria_code_runtime_device_not_active';
    end if;

    insert into public.oria_code_runtime_project_leases (
        project_id, user_id, device_id, lease_token, acquired_at, expires_at, updated_at
    ) values (
        p_project_id, p_user_id, p_device_id, p_lease_token,
        now(), now() + make_interval(secs => p_ttl_seconds), now()
    )
    on conflict (project_id) do update
       set user_id = excluded.user_id,
           device_id = excluded.device_id,
           lease_token = excluded.lease_token,
           acquired_at = now(),
           expires_at = now() + make_interval(secs => p_ttl_seconds),
           updated_at = now()
     where public.oria_code_runtime_project_leases.expires_at <= now()
        or (public.oria_code_runtime_project_leases.device_id = p_device_id
            and public.oria_code_runtime_project_leases.lease_token = p_lease_token)
    returning * into v_lease;

    if not found then
        raise exception 'runtime_project_lease_held';
    end if;
    return to_jsonb(v_lease);
end;
$$;

create or replace function public.oria_code_runtime_renew_project_lease(
    p_user_id uuid,
    p_project_id uuid,
    p_device_id uuid,
    p_lease_token uuid,
    p_ttl_seconds integer default 90
)
returns jsonb
language plpgsql
security definer
set search_path = pg_catalog, public
as $$
declare
    v_lease public.oria_code_runtime_project_leases%rowtype;
begin
    if p_user_id is null or p_project_id is null or p_device_id is null or p_lease_token is null
       or p_ttl_seconds is null or p_ttl_seconds < 45 or p_ttl_seconds > 300 then
        raise exception 'invalid_runtime_project_lease_request';
    end if;
    update public.oria_code_runtime_project_leases
       set expires_at = now() + make_interval(secs => p_ttl_seconds),
           updated_at = now()
     where project_id = p_project_id and user_id = p_user_id
       and device_id = p_device_id and lease_token = p_lease_token
       and expires_at > now()
    returning * into v_lease;
    if not found then
        raise exception 'runtime_project_lease_lost';
    end if;
    return to_jsonb(v_lease);
end;
$$;

create or replace function public.oria_code_runtime_release_project_lease(
    p_user_id uuid,
    p_project_id uuid,
    p_device_id uuid,
    p_lease_token uuid
)
returns jsonb
language plpgsql
security definer
set search_path = pg_catalog, public
as $$
declare
    v_deleted integer;
begin
    delete from public.oria_code_runtime_project_leases
     where project_id = p_project_id and user_id = p_user_id
       and device_id = p_device_id and lease_token = p_lease_token;
    get diagnostics v_deleted = row_count;
    return jsonb_build_object('released', v_deleted = 1);
end;
$$;

revoke all on function public.oria_code_runtime_acquire_project_lease(uuid, uuid, uuid, uuid, integer) from public, anon, authenticated;
revoke all on function public.oria_code_runtime_renew_project_lease(uuid, uuid, uuid, uuid, integer) from public, anon, authenticated;
revoke all on function public.oria_code_runtime_release_project_lease(uuid, uuid, uuid, uuid) from public, anon, authenticated;
grant execute on function public.oria_code_runtime_acquire_project_lease(uuid, uuid, uuid, uuid, integer) to service_role;
grant execute on function public.oria_code_runtime_renew_project_lease(uuid, uuid, uuid, uuid, integer) to service_role;
grant execute on function public.oria_code_runtime_release_project_lease(uuid, uuid, uuid, uuid) to service_role;

-- Defense in depth: even a stale/buggy Runtime cannot publish a cloud checkpoint
-- without holding the active lease for this exact project and device.
create or replace function public.oria_code_runtime_require_project_lease()
returns trigger
language plpgsql
security definer
set search_path = pg_catalog, public
as $$
declare
    v_lease public.oria_code_runtime_project_leases%rowtype;
begin
    select * into v_lease
      from public.oria_code_runtime_project_leases l
     where l.project_id = new.project_id
       and l.user_id = new.user_id
       and l.device_id = new.device_id
     for update;
    if not found or v_lease.expires_at <= clock_timestamp() then
        raise exception 'runtime_project_lease_required';
    end if;
    return new;
end;
$$;

drop trigger if exists oria_code_runtime_checkpoint_lease_guard
    on public.oria_code_runtime_checkpoints;
create trigger oria_code_runtime_checkpoint_lease_guard
    before insert on public.oria_code_runtime_checkpoints
    for each row execute function public.oria_code_runtime_require_project_lease();

revoke all on function public.oria_code_runtime_require_project_lease() from public, anon, authenticated;

comment on table public.oria_code_runtime_project_leases is
    'Short-lived server-enforced single-writer leases for Oria Code project workspaces. A disconnected Runtime loses write permission when its lease expires.';
