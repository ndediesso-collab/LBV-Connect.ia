-- ORIA CODE PHASE 5.1 — device registry, one-time enrollment and durable WSS messages
-- DEPENDS ON: oria_code_phase1_projects_tasks.sql
-- Apply only after local code review and in the intended Supabase environment.

create table if not exists public.oria_code_runtime_enrollments (
    id uuid primary key default gen_random_uuid(),
    user_id uuid not null references auth.users(id) on delete cascade,
    token_hash text not null unique check (token_hash ~ '^[a-f0-9]{64}$'),
    expires_at timestamptz not null,
    consumed_at timestamptz null,
    created_at timestamptz not null default now(),
    constraint oria_code_runtime_enrollment_expiry check (expires_at > created_at)
);

create table if not exists public.oria_code_runtime_devices (
    id uuid primary key default gen_random_uuid(),
    user_id uuid not null references auth.users(id) on delete cascade,
    device_name text not null check (char_length(btrim(device_name)) between 1 and 80),
    platform text not null check (platform = 'windows'),
    runtime_version text not null check (char_length(runtime_version) between 1 and 40),
    public_key text not null,
    key_fingerprint text not null check (key_fingerprint ~ '^[a-f0-9]{64}$'),
    status text not null default 'active' check (status in ('active', 'revoked')),
    next_cursor bigint not null default 0 check (next_cursor >= 0),
    ack_cursor bigint not null default 0 check (ack_cursor >= 0 and ack_cursor <= next_cursor),
    created_at timestamptz not null default now(),
    last_seen_at timestamptz null,
    revoked_at timestamptz null,
    constraint oria_code_runtime_device_id_user_unique unique (id, user_id),
    constraint oria_code_runtime_device_key_unique unique (user_id, key_fingerprint),
    constraint oria_code_runtime_device_revocation check (
        (status = 'active' and revoked_at is null) or (status = 'revoked' and revoked_at is not null)
    )
);

create table if not exists public.oria_code_runtime_nonces (
    id bigint generated always as identity primary key,
    device_id uuid not null references public.oria_code_runtime_devices(id) on delete cascade,
    nonce text not null check (char_length(nonce) between 16 and 128),
    expires_at timestamptz not null,
    created_at timestamptz not null default now(),
    constraint oria_code_runtime_nonce_unique unique (device_id, nonce)
);

create table if not exists public.oria_code_runtime_messages (
    id uuid primary key,
    device_id uuid not null,
    user_id uuid not null references auth.users(id) on delete cascade,
    project_id uuid null,
    sequence bigint not null check (sequence > 0),
    message_type text not null check (message_type in ('task', 'cancel', 'runtime_config', 'shutdown', 'ping')),
    payload jsonb not null default '{}'::jsonb,
    idempotency_key text not null check (char_length(idempotency_key) between 8 and 128),
    signature text not null,
    created_at timestamptz not null default now(),
    acked_at timestamptz null,
    constraint oria_code_runtime_message_device_owner_fk
        foreign key (device_id, user_id)
        references public.oria_code_runtime_devices(id, user_id) on delete cascade,
    constraint oria_code_runtime_message_project_owner_fk
        foreign key (project_id, user_id)
        references public.oria_code_projects(id, user_id) on delete cascade,
    constraint oria_code_runtime_message_device_seq_unique unique (device_id, sequence),
    constraint oria_code_runtime_message_idempotency_unique unique (device_id, idempotency_key)
);

create index if not exists oria_code_runtime_enrollments_owner_idx
    on public.oria_code_runtime_enrollments(user_id, created_at desc);
create index if not exists oria_code_runtime_devices_owner_idx
    on public.oria_code_runtime_devices(user_id, created_at desc);
create index if not exists oria_code_runtime_nonces_expiry_idx
    on public.oria_code_runtime_nonces(expires_at);
create index if not exists oria_code_runtime_messages_pending_idx
    on public.oria_code_runtime_messages(device_id, sequence)
    where acked_at is null;

alter table public.oria_code_runtime_enrollments enable row level security;
alter table public.oria_code_runtime_devices enable row level security;
alter table public.oria_code_runtime_nonces enable row level security;
alter table public.oria_code_runtime_messages enable row level security;

-- No direct end-user table policies: all registry access is owner-checked by the
-- authenticated backend and performed with the service-role connection.
grant select, insert, update, delete on public.oria_code_runtime_enrollments to service_role;
grant select, insert, update, delete on public.oria_code_runtime_devices to service_role;
grant select, insert, update, delete on public.oria_code_runtime_nonces to service_role;
grant select, insert, update, delete on public.oria_code_runtime_messages to service_role;
grant usage, select on sequence public.oria_code_runtime_nonces_id_seq to service_role;

create or replace function public.oria_code_runtime_redeem_enrollment(
    p_token_hash text,
    p_device_name text,
    p_platform text,
    p_runtime_version text,
    p_public_key text,
    p_key_fingerprint text
)
returns jsonb
language plpgsql
security definer
set search_path = pg_catalog, public
as $$
declare
    v_enrollment public.oria_code_runtime_enrollments%rowtype;
    v_device public.oria_code_runtime_devices%rowtype;
begin
    if p_token_hash is null or p_token_hash !~ '^[a-f0-9]{64}$'
       or p_platform is distinct from 'windows'
       or p_device_name is null or char_length(btrim(p_device_name)) not between 1 and 80
       or p_runtime_version is null or char_length(p_runtime_version) not between 1 and 40
       or p_public_key is null or char_length(p_public_key) not between 40 and 64
       or p_key_fingerprint is null or p_key_fingerprint !~ '^[a-f0-9]{64}$' then
        raise exception 'invalid_runtime_enrollment_payload';
    end if;

    select * into v_enrollment
      from public.oria_code_runtime_enrollments
     where token_hash = p_token_hash
       and consumed_at is null
       and expires_at > now()
     for update;
    if not found then
        return null;
    end if;

    update public.oria_code_runtime_enrollments
       set consumed_at = now()
     where id = v_enrollment.id;

    insert into public.oria_code_runtime_devices (
        user_id, device_name, platform, runtime_version,
        public_key, key_fingerprint, status
    ) values (
        v_enrollment.user_id, btrim(p_device_name), p_platform, p_runtime_version,
        p_public_key, p_key_fingerprint, 'active'
    ) returning * into v_device;

    return jsonb_build_object(
        'id', v_device.id,
        'user_id', v_device.user_id,
        'device_name', v_device.device_name,
        'platform', v_device.platform,
        'runtime_version', v_device.runtime_version,
        'status', v_device.status,
        'created_at', v_device.created_at,
        'last_seen_at', v_device.last_seen_at,
        'revoked_at', v_device.revoked_at,
        'public_key', v_device.public_key,
        'ack_cursor', v_device.ack_cursor,
        'next_cursor', v_device.next_cursor
    );
end;
$$;

create or replace function public.oria_code_runtime_consume_nonce(
    p_device_id uuid,
    p_nonce text,
    p_expires_at timestamptz
)
returns boolean
language plpgsql
security definer
set search_path = pg_catalog, public
as $$
declare
    v_inserted bigint;
begin
    if p_nonce is null or char_length(p_nonce) not between 16 and 128
       or p_expires_at is null or p_expires_at <= now() then
        return false;
    end if;
    if not exists (
        select 1 from public.oria_code_runtime_devices
         where id = p_device_id and status = 'active'
    ) then
        return false;
    end if;
    delete from public.oria_code_runtime_nonces where expires_at <= now();
    insert into public.oria_code_runtime_nonces(device_id, nonce, expires_at)
    values (p_device_id, p_nonce, p_expires_at)
    on conflict (device_id, nonce) do nothing;
    get diagnostics v_inserted = row_count;
    return v_inserted = 1;
end;
$$;

create or replace function public.oria_code_runtime_enqueue_message(
    p_message_id uuid,
    p_device_id uuid,
    p_user_id uuid,
    p_project_id uuid,
    p_message_type text,
    p_payload jsonb,
    p_idempotency_key text,
    p_signature text
)
returns jsonb
language plpgsql
security definer
set search_path = pg_catalog, public
as $$
declare
    v_device public.oria_code_runtime_devices%rowtype;
    v_existing public.oria_code_runtime_messages%rowtype;
    v_message public.oria_code_runtime_messages%rowtype;
    v_sequence bigint;
begin
    if p_message_type not in ('task', 'cancel', 'runtime_config', 'shutdown', 'ping')
       or p_idempotency_key is null or char_length(p_idempotency_key) not between 8 and 128
       or p_signature is null or char_length(p_signature) < 40 then
        raise exception 'invalid_runtime_message';
    end if;
    if p_project_id is not null and not exists (
        select 1 from public.oria_code_projects
         where id = p_project_id and user_id = p_user_id and status = 'active'
    ) then
        raise exception 'oria_code_project_not_found_or_archived';
    end if;

    select * into v_device
      from public.oria_code_runtime_devices
     where id = p_device_id and user_id = p_user_id and status = 'active'
     for update;
    if not found then
        raise exception 'oria_code_runtime_device_not_active';
    end if;

    select * into v_existing
      from public.oria_code_runtime_messages
     where device_id = p_device_id and idempotency_key = p_idempotency_key;
    if found then
        if v_existing.project_id is distinct from p_project_id
           or v_existing.message_type is distinct from p_message_type
           or v_existing.payload is distinct from coalesce(p_payload, '{}'::jsonb) then
            raise exception 'runtime_idempotency_conflict';
        end if;
        return to_jsonb(v_existing);
    end if;

    v_sequence := v_device.next_cursor + 1;
    update public.oria_code_runtime_devices
       set next_cursor = v_sequence
     where id = p_device_id and user_id = p_user_id;

    insert into public.oria_code_runtime_messages (
        id, device_id, user_id, project_id, sequence,
        message_type, payload, idempotency_key, signature
    ) values (
        p_message_id, p_device_id, p_user_id, p_project_id, v_sequence,
        p_message_type, coalesce(p_payload, '{}'::jsonb), p_idempotency_key, p_signature
    ) returning * into v_message;

    return to_jsonb(v_message);
end;
$$;

create or replace function public.oria_code_runtime_ack_message(
    p_device_id uuid,
    p_user_id uuid,
    p_sequence bigint
)
returns jsonb
language plpgsql
security definer
set search_path = pg_catalog, public
as $$
declare
    v_ack_cursor bigint;
begin
    if p_sequence is null or p_sequence <= 0 then
        raise exception 'invalid_runtime_ack_sequence';
    end if;
    update public.oria_code_runtime_messages
       set acked_at = coalesce(acked_at, now())
     where device_id = p_device_id and user_id = p_user_id and sequence = p_sequence;
    if not found then
        raise exception 'runtime_message_not_found';
    end if;

    select ack_cursor into v_ack_cursor
      from public.oria_code_runtime_devices
     where id = p_device_id and user_id = p_user_id and status = 'active'
     for update;
    if not found then
        raise exception 'oria_code_runtime_device_not_active';
    end if;

    loop
        exit when not exists (
            select 1 from public.oria_code_runtime_messages
             where device_id = p_device_id and user_id = p_user_id
               and sequence = v_ack_cursor + 1 and acked_at is not null
        );
        v_ack_cursor := v_ack_cursor + 1;
    end loop;

    update public.oria_code_runtime_devices
       set ack_cursor = v_ack_cursor, last_seen_at = now()
     where id = p_device_id and user_id = p_user_id;

    return jsonb_build_object('ack_cursor', v_ack_cursor);
end;
$$;

revoke all on function public.oria_code_runtime_redeem_enrollment(text, text, text, text, text, text)
    from public, anon, authenticated;
revoke all on function public.oria_code_runtime_consume_nonce(uuid, text, timestamptz)
    from public, anon, authenticated;
revoke all on function public.oria_code_runtime_enqueue_message(uuid, uuid, uuid, uuid, text, jsonb, text, text)
    from public, anon, authenticated;
revoke all on function public.oria_code_runtime_ack_message(uuid, uuid, bigint)
    from public, anon, authenticated;
grant execute on function public.oria_code_runtime_redeem_enrollment(text, text, text, text, text, text) to service_role;
grant execute on function public.oria_code_runtime_consume_nonce(uuid, text, timestamptz) to service_role;
grant execute on function public.oria_code_runtime_enqueue_message(uuid, uuid, uuid, uuid, text, jsonb, text, text) to service_role;
grant execute on function public.oria_code_runtime_ack_message(uuid, uuid, bigint) to service_role;

comment on table public.oria_code_runtime_devices is
    'Owner-scoped Windows Runtime registry; stores public device keys only, never private keys or long-lived bearer tokens.';
comment on table public.oria_code_runtime_messages is
    'Durable per-device ordered message queue; unacknowledged messages are replayed after Runtime reconnects.';
