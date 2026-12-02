-- ORIA Commerce C1 : entreprises, membres et invitations.
-- Migration additive a executer manuellement apres revue. Jamais executee au demarrage.
begin;

create table public.oria_commerce_businesses (
    id uuid primary key default gen_random_uuid(),
    owner_user_id uuid not null references auth.users(id) on delete restrict,
    name text not null,
    legal_name text,
    description text,
    business_type text,
    country_code text not null,
    currency text not null,
    timezone text not null default 'Africa/Libreville',
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now(),
    archived_at timestamptz,
    constraint oria_commerce_businesses_name_valid check (char_length(btrim(name)) between 1 and 140),
    constraint oria_commerce_businesses_legal_name_valid check (legal_name is null or char_length(btrim(legal_name)) between 1 and 180),
    constraint oria_commerce_businesses_description_valid check (description is null or char_length(description) <= 2000),
    constraint oria_commerce_businesses_type_valid check (business_type is null or char_length(btrim(business_type)) between 1 and 80),
    constraint oria_commerce_businesses_country_valid check (country_code ~ '^[A-Z]{2}$'),
    constraint oria_commerce_businesses_currency_valid check (currency ~ '^[A-Z]{3}$'),
    constraint oria_commerce_businesses_owner_pair_unique unique (id, owner_user_id)
);

create table public.oria_commerce_members (
    id uuid primary key default gen_random_uuid(),
    business_id uuid not null references public.oria_commerce_businesses(id) on delete restrict,
    user_id uuid not null references auth.users(id) on delete restrict,
    role text not null check (role in ('owner', 'admin', 'operator', 'reader')),
    status text not null default 'active' check (status in ('active', 'suspended', 'revoked')),
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now(),
    constraint oria_commerce_members_business_user_unique unique (business_id, user_id)
);

create table public.oria_commerce_invitations (
    id uuid primary key default gen_random_uuid(),
    business_id uuid not null references public.oria_commerce_businesses(id) on delete restrict,
    issued_by_user_id uuid not null references auth.users(id) on delete restrict,
    contact_type text not null check (contact_type in ('email', 'phone')),
    contact_normalized text not null,
    secret_sha256 text not null check (secret_sha256 ~ '^[0-9a-f]{64}$'),
    role text not null check (role in ('admin', 'operator', 'reader')),
    status text not null default 'pending' check (status in ('pending', 'accepted', 'revoked', 'expired')),
    expires_at timestamptz not null,
    accepted_user_id uuid references auth.users(id) on delete restrict,
    accepted_at timestamptz,
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now(),
    constraint oria_commerce_invitations_contact_valid check (
        (contact_type = 'email' and contact_normalized = lower(btrim(contact_normalized))
            and contact_normalized ~ '^[^[:space:]@]+@[^[:space:]@]+\.[^[:space:]@]+$')
        or (contact_type = 'phone' and contact_normalized ~ '^[+][1-9][0-9]{7,14})
    ),
    constraint oria_commerce_invitations_acceptance_consistent check (
        (status = 'accepted' and accepted_user_id is not null and accepted_at is not null)
        or (status <> 'accepted' and accepted_user_id is null and accepted_at is null)
    )
);

create index oria_commerce_businesses_owner_created_idx on public.oria_commerce_businesses (owner_user_id, created_at desc);
create index oria_commerce_members_user_status_idx on public.oria_commerce_members (user_id, status, business_id);
create index oria_commerce_members_business_role_status_idx on public.oria_commerce_members (business_id, role, status);
create unique index oria_commerce_members_one_active_owner_idx on public.oria_commerce_members (business_id) where role = 'owner' and status = 'active';
create index oria_commerce_invitations_business_status_created_idx on public.oria_commerce_invitations (business_id, status, created_at desc);
create unique index oria_commerce_invitations_one_pending_contact_idx on public.oria_commerce_invitations (business_id, contact_type, contact_normalized) where status = 'pending';
create unique index oria_commerce_invitations_secret_sha256_uidx on public.oria_commerce_invitations (secret_sha256);
create index oria_commerce_invitations_issued_by_idx on public.oria_commerce_invitations (issued_by_user_id, created_at desc);
create index oria_commerce_invitations_accepted_user_idx on public.oria_commerce_invitations (accepted_user_id) where accepted_user_id is not null;

alter table public.oria_commerce_businesses enable row level security;
alter table public.oria_commerce_members enable row level security;
alter table public.oria_commerce_invitations enable row level security;
revoke all on table public.oria_commerce_businesses from public, anon, authenticated, service_role;
revoke all on table public.oria_commerce_members from public, anon, authenticated, service_role;
revoke all on table public.oria_commerce_invitations from public, anon, authenticated, service_role;

create or replace function public.oria_commerce_create_business_v1(
    p_user_id uuid, p_name text, p_legal_name text, p_description text,
    p_business_type text, p_country_code text, p_currency text, p_timezone text
) returns jsonb language plpgsql security definer set search_path = pg_catalog, public
as $function$
declare
    v_business public.oria_commerce_businesses%rowtype;
    v_country text;
    v_currency text;
    v_timezone text;
begin
    if p_user_id is null or not exists (select 1 from auth.users u where u.id = p_user_id) then
        raise exception 'Commerce user not found' using errcode = '23503';
    end if;
    if p_name is null or char_length(btrim(p_name)) not between 1 and 140 then
        raise exception 'Invalid business name' using errcode = '22023';
    end if;
    if p_legal_name is not null and char_length(btrim(p_legal_name)) not between 1 and 180 then
        raise exception 'Invalid legal name' using errcode = '22023';
    end if;
    if p_description is not null and char_length(p_description) > 2000 then
        raise exception 'Invalid business description' using errcode = '22023';
    end if;
    if p_business_type is not null and char_length(btrim(p_business_type)) not between 1 and 80 then
        raise exception 'Invalid business type' using errcode = '22023';
    end if;
    v_country := upper(btrim(coalesce(p_country_code, '')));
    v_currency := upper(btrim(coalesce(p_currency, '')));
    v_timezone := btrim(coalesce(p_timezone, ''));
    if v_country !~ '^[A-Z]{2}$' or v_currency !~ '^[A-Z]{3}$' then
        raise exception 'Invalid country or currency code' using errcode = '22023';
    end if;
    if not exists (select 1 from pg_catalog.pg_timezone_names tz where tz.name = v_timezone) then
        raise exception 'Invalid timezone' using errcode = '22023';
    end if;

    insert into public.oria_commerce_businesses
        (owner_user_id, name, legal_name, description, business_type, country_code, currency, timezone)
    values (p_user_id, btrim(p_name), nullif(btrim(p_legal_name), ''),
            nullif(btrim(p_description), ''), nullif(btrim(p_business_type), ''),
            v_country, v_currency, v_timezone)
    returning * into v_business;
    -- Creation of the enterprise and its initial owner is atomic.
    insert into public.oria_commerce_members (business_id, user_id, role, status)
    values (v_business.id, p_user_id, 'owner', 'active');
    return to_jsonb(v_business) || jsonb_build_object('role', 'owner', 'membership_status', 'active');
end;
$function$;

create or replace function public.oria_commerce_list_businesses_v1(p_user_id uuid)
returns jsonb language plpgsql security definer set search_path = pg_catalog, public
as $function$
declare v_result jsonb;
begin
    if p_user_id is null then raise exception 'Commerce user required' using errcode = '22023'; end if;
    select coalesce(jsonb_agg(to_jsonb(q) order by q.created_at desc), '[]'::jsonb) into v_result
    from (
        select b.*, m.role as member_role, m.status as membership_status
          from public.oria_commerce_businesses b
          join public.oria_commerce_members m on m.business_id = b.id
         where m.user_id = p_user_id and m.status = 'active'
    ) q;
    return v_result;
end;
$function$;
create or replace function public.oria_commerce_get_context_v1(p_user_id uuid, p_business_id uuid)
returns jsonb language plpgsql security definer set search_path = pg_catalog, public
as $function$
declare v_result jsonb;
begin
    select to_jsonb(b) || jsonb_build_object(
        'member', jsonb_build_object('id', m.id, 'user_id', m.user_id, 'role', m.role, 'status', m.status, 'created_at', m.created_at)
    ) into v_result
    from public.oria_commerce_businesses b
    join public.oria_commerce_members m on m.business_id = b.id
    where b.id = p_business_id and m.user_id = p_user_id and m.status = 'active';
    if not found then raise exception 'Commerce business not found' using errcode = 'P0002'; end if;
    return v_result;
end;
$function$;

create or replace function public.oria_commerce_list_members_v1(p_user_id uuid, p_business_id uuid)
returns jsonb language plpgsql security definer set search_path = pg_catalog, public
as $function$
declare v_result jsonb;
begin
    if not exists (
        select 1 from public.oria_commerce_members actor
         where actor.business_id = p_business_id and actor.user_id = p_user_id and actor.status = 'active'
    ) then
        raise exception 'Commerce membership required' using errcode = '42501';
    end if;
    select coalesce(jsonb_agg(jsonb_build_object(
        'id', m.id, 'user_id', m.user_id, 'role', m.role, 'status', m.status,
        'created_at', m.created_at, 'updated_at', m.updated_at
    ) order by m.created_at), '[]'::jsonb)
    into v_result from public.oria_commerce_members m where m.business_id = p_business_id;
    return v_result;
end;
$function$;

create or replace function public.oria_commerce_issue_invitation_v1(
    p_user_id uuid, p_business_id uuid, p_contact_type text, p_contact_normalized text,
    p_secret_sha256 text, p_role text, p_expires_in_seconds integer
) returns jsonb language plpgsql security definer set search_path = pg_catalog, public
as $function$
declare
    v_business public.oria_commerce_businesses%rowtype;
    v_actor_role text;
    v_contact text;
    v_existing_user uuid;
    v_invitation public.oria_commerce_invitations%rowtype;
begin
    select * into v_business from public.oria_commerce_businesses b where b.id = p_business_id for update;
    if not found then raise exception 'Commerce business not found' using errcode = 'P0002'; end if;
    if v_business.archived_at is not null then raise exception 'Archived business is read only' using errcode = '55000'; end if;
    select m.role into v_actor_role from public.oria_commerce_members m
     where m.business_id = p_business_id and m.user_id = p_user_id and m.status = 'active' for update;
    if not found or v_actor_role not in ('owner', 'admin') then
        raise exception 'Commerce membership required' using errcode = '42501';
    end if;
    if p_role is null or p_role not in ('admin', 'operator', 'reader') then
        raise exception 'Invitation role is not allowed' using errcode = '22023';
    end if;
    if v_actor_role = 'admin' and p_role = 'admin' then
        raise exception 'Admin cannot invite another admin' using errcode = '42501';
    end if;
    if p_contact_type is null or p_contact_type not in ('email', 'phone') or p_contact_normalized is null then
        raise exception 'Invalid invitation contact' using errcode = '22023';
    end if;
    v_contact := case when p_contact_type = 'email' then lower(btrim(p_contact_normalized)) else btrim(p_contact_normalized) end;
    if (p_contact_type = 'email' and v_contact !~ '^[^[:space:]@]+@[^[:space:]@]+\.[^[:space:]@]+$')
       or (p_contact_type = 'phone' and v_contact !~ '^\+[1-9][0-9]{7,14}$') then
        raise exception 'Invalid invitation contact' using errcode = '22023';
    end if;
    if p_secret_sha256 is null or p_secret_sha256 !~ '^[0-9a-f]{64}$' then
        raise exception 'Invalid invitation secret digest' using errcode = '22023';
    end if;
    if p_expires_in_seconds is null or p_expires_in_seconds not between 3600 and 2592000 then
        raise exception 'Invalid invitation expiry' using errcode = '22023';
    end if;
    if p_contact_type = 'email' then
        select u.id into v_existing_user from auth.users u where lower(btrim(u.email)) = v_contact limit 1;
    else
        select u.id into v_existing_user from auth.users u where btrim(u.phone) = v_contact limit 1;
    end if;
    if v_existing_user is not null and exists (
        select 1 from public.oria_commerce_members m
         where m.business_id = p_business_id and m.user_id = v_existing_user and m.status = 'active'
    ) then
        raise exception 'Contact already belongs to an active member' using errcode = '23505';
    end if;
    update public.oria_commerce_invitations
       set status = 'expired', updated_at = now()
     where business_id = p_business_id and contact_type = p_contact_type
       and contact_normalized = v_contact and status = 'pending' and expires_at <= now();
    if exists (
        select 1 from public.oria_commerce_invitations i
         where i.business_id = p_business_id and i.contact_type = p_contact_type
           and i.contact_normalized = v_contact and i.status = 'pending'
    ) then
        raise exception 'Pending invitation already exists' using errcode = '23505';
    end if;
    insert into public.oria_commerce_invitations
        (business_id, issued_by_user_id, contact_type, contact_normalized, secret_sha256, role, status, expires_at)
    values (p_business_id, p_user_id, p_contact_type, v_contact, p_secret_sha256, p_role, 'pending',
            now() + make_interval(secs => p_expires_in_seconds))
    returning * into v_invitation;
    -- secret_sha256 is deliberately excluded from this response.
    return jsonb_build_object(
        'id', v_invitation.id, 'business_id', v_invitation.business_id,
        'issued_by_user_id', v_invitation.issued_by_user_id, 'contact_type', v_invitation.contact_type,
        'contact_normalized', v_invitation.contact_normalized, 'role', v_invitation.role,
        'status', v_invitation.status, 'expires_at', v_invitation.expires_at,
        'accepted_user_id', v_invitation.accepted_user_id, 'accepted_at', v_invitation.accepted_at,
        'created_at', v_invitation.created_at, 'updated_at', v_invitation.updated_at
    );
end;
$function$;
create or replace function public.oria_commerce_accept_invitation_v1(p_user_id uuid, p_secret_sha256 text)
returns jsonb language plpgsql security definer set search_path = pg_catalog, public
as $function$
declare
    v_invitation public.oria_commerce_invitations%rowtype;
    v_invitation_id uuid;
    v_business public.oria_commerce_businesses%rowtype;
    v_business_id uuid;
    v_email text;
    v_email_confirmed_at timestamptz;
    v_phone text;
    v_phone_confirmed_at timestamptz;
    v_member public.oria_commerce_members%rowtype;
begin
    if p_user_id is null or p_secret_sha256 is null or p_secret_sha256 !~ '^[0-9a-f]{64}$' then
        raise exception 'Invalid invitation credentials' using errcode = '22023';
    end if;
    -- Read the business key without locking; all mutators lock business first.
    select i.id, i.business_id into v_invitation_id, v_business_id
      from public.oria_commerce_invitations i
     where i.secret_sha256 = p_secret_sha256;
    if not found then raise exception 'Invitation not found' using errcode = 'P0002'; end if;

    select * into v_business
      from public.oria_commerce_businesses b
     where b.id = v_business_id
     for update;
    if not found then raise exception 'Commerce business not found' using errcode = 'P0002'; end if;

    select * into v_invitation
      from public.oria_commerce_invitations i
     where i.id = v_invitation_id
     for update;
    if not found then raise exception 'Invitation not found' using errcode = 'P0002'; end if;
    if v_invitation.business_id is distinct from v_business_id
       or v_invitation.secret_sha256 is distinct from p_secret_sha256 then
        raise exception 'Invitation not found' using errcode = 'P0002';
    end if;
    if v_invitation.status <> 'pending' then
        if v_invitation.status = 'expired' then return jsonb_build_object('status', 'expired'); end if;
        raise exception 'Invitation is no longer pending' using errcode = '23505';
    end if;
    if v_invitation.expires_at <= clock_timestamp() then
        update public.oria_commerce_invitations
           set status = 'expired', updated_at = clock_timestamp()
         where id = v_invitation.id;
        return jsonb_build_object('status', 'expired');
    end if;
    if v_business.archived_at is not null then
        raise exception 'Archived business is read only' using errcode = '55000';
    end if;
    if v_invitation.role not in ('admin', 'operator', 'reader') then
        raise exception 'Owner cannot be assigned by invitation' using errcode = '42501';
    end if;
    select u.email, u.email_confirmed_at, u.phone, u.phone_confirmed_at
      into v_email, v_email_confirmed_at, v_phone, v_phone_confirmed_at
      from auth.users u where u.id = p_user_id;
    if not found then raise exception 'Commerce user not found' using errcode = 'P0002'; end if;
    if v_invitation.contact_type = 'email'
       and (v_email_confirmed_at is null or lower(btrim(coalesce(v_email, ''))) <> v_invitation.contact_normalized) then
        raise exception 'Confirmed invitation email does not match' using errcode = '42501';
    end if;
    if v_invitation.contact_type = 'phone'
       and (v_phone_confirmed_at is null or btrim(coalesce(v_phone, '')) <> v_invitation.contact_normalized) then
        raise exception 'Confirmed invitation phone does not match' using errcode = '42501';
    end if;

    select * into v_member from public.oria_commerce_members m
     where m.business_id = v_invitation.business_id and m.user_id = p_user_id for update;
    if found then
        if v_member.status = 'active' then raise exception 'User is already an active member' using errcode = '23505'; end if;
        if v_member.role = 'owner' then raise exception 'Owner membership cannot be replaced' using errcode = '42501'; end if;
        update public.oria_commerce_members set role = v_invitation.role, status = 'active', updated_at = now()
         where id = v_member.id returning * into v_member;
    else
        insert into public.oria_commerce_members (business_id, user_id, role, status)
        values (v_invitation.business_id, p_user_id, v_invitation.role, 'active') returning * into v_member;
    end if;
    update public.oria_commerce_invitations
       set status = 'accepted', accepted_user_id = p_user_id, accepted_at = now(), updated_at = now()
     where id = v_invitation.id;
    return jsonb_build_object('status', 'accepted', 'business_id', v_invitation.business_id,
        'member', jsonb_build_object('id', v_member.id, 'user_id', v_member.user_id,
                                     'role', v_member.role, 'status', v_member.status));
end;
$function$;

create or replace function public.oria_commerce_revoke_invitation_v1(
    p_user_id uuid, p_business_id uuid, p_invitation_id uuid
) returns jsonb language plpgsql security definer set search_path = pg_catalog, public
as $function$
declare
    v_business public.oria_commerce_businesses%rowtype;
    v_actor_role text;
    v_invitation public.oria_commerce_invitations%rowtype;
begin
    select * into v_business from public.oria_commerce_businesses b where b.id = p_business_id for update;
    if not found then raise exception 'Commerce business not found' using errcode = 'P0002'; end if;
    if v_business.archived_at is not null then raise exception 'Archived business is read only' using errcode = '55000'; end if;
    select m.role into v_actor_role from public.oria_commerce_members m
     where m.business_id = p_business_id and m.user_id = p_user_id and m.status = 'active' for update;
    if not found or v_actor_role not in ('owner', 'admin') then
        raise exception 'Commerce membership required' using errcode = '42501';
    end if;
    select * into v_invitation from public.oria_commerce_invitations i
     where i.id = p_invitation_id and i.business_id = p_business_id for update;
    if not found then raise exception 'Invitation not found' using errcode = 'P0002'; end if;
    if v_actor_role = 'admin' and v_invitation.role = 'admin' then
        raise exception 'Admin cannot revoke another admin invitation' using errcode = '42501';
    end if;
    if v_invitation.status = 'pending' and v_invitation.expires_at <= now() then
        update public.oria_commerce_invitations set status = 'expired', updated_at = now()
         where id = v_invitation.id returning * into v_invitation;
    elsif v_invitation.status = 'pending' then
        update public.oria_commerce_invitations set status = 'revoked', updated_at = now()
         where id = v_invitation.id returning * into v_invitation;
    else
        raise exception 'Invitation is no longer pending' using errcode = '23505';
    end if;
    return jsonb_build_object('id', v_invitation.id, 'business_id', v_invitation.business_id,
                              'status', v_invitation.status, 'updated_at', v_invitation.updated_at);
end;
$function$;
create or replace function public.oria_commerce_update_member_v1(
    p_user_id uuid, p_business_id uuid, p_member_id uuid, p_role text, p_status text
) returns jsonb language plpgsql security definer set search_path = pg_catalog, public
as $function$
declare
    v_business public.oria_commerce_businesses%rowtype;
    v_actor_role text;
    v_member public.oria_commerce_members%rowtype;
    v_new_role text;
    v_new_status text;
begin
    if p_role is null and p_status is null then raise exception 'Member update is empty' using errcode = '22023'; end if;
    if p_role is not null and p_role not in ('admin', 'operator', 'reader') then
        raise exception 'Member role is not allowed' using errcode = '22023';
    end if;
    if p_status is not null and p_status not in ('active', 'suspended', 'revoked') then
        raise exception 'Member status is not allowed' using errcode = '22023';
    end if;
    select * into v_business from public.oria_commerce_businesses b where b.id = p_business_id for update;
    if not found then raise exception 'Commerce business not found' using errcode = 'P0002'; end if;
    if v_business.archived_at is not null then raise exception 'Archived business is read only' using errcode = '55000'; end if;
    select m.role into v_actor_role from public.oria_commerce_members m
     where m.business_id = p_business_id and m.user_id = p_user_id and m.status = 'active' for update;
    if not found or v_actor_role not in ('owner', 'admin') then
        raise exception 'Commerce membership required' using errcode = '42501';
    end if;
    select * into v_member from public.oria_commerce_members m
     where m.id = p_member_id and m.business_id = p_business_id for update;
    if not found then raise exception 'Commerce member not found' using errcode = 'P0002'; end if;
    if v_member.role = 'owner' then raise exception 'Owner membership cannot be changed' using errcode = '42501'; end if;
    if v_actor_role = 'admin' and v_member.role = 'admin' then
        raise exception 'Admin cannot change another admin' using errcode = '42501';
    end if;
    v_new_role := coalesce(p_role, v_member.role);
    v_new_status := coalesce(p_status, v_member.status);
    if v_actor_role = 'admin' and v_new_role not in ('operator', 'reader') then
        raise exception 'Admin cannot assign admin role' using errcode = '42501';
    end if;
    update public.oria_commerce_members set role = v_new_role, status = v_new_status, updated_at = now()
     where id = v_member.id returning * into v_member;
    return jsonb_build_object('id', v_member.id, 'business_id', v_member.business_id,
        'user_id', v_member.user_id, 'role', v_member.role, 'status', v_member.status,
        'created_at', v_member.created_at, 'updated_at', v_member.updated_at);
end;
$function$;

create or replace function public.oria_commerce_archive_business_v1(p_user_id uuid, p_business_id uuid)
returns jsonb language plpgsql security definer set search_path = pg_catalog, public
as $function$
declare v_business public.oria_commerce_businesses%rowtype;
begin
    select * into v_business from public.oria_commerce_businesses b where b.id = p_business_id for update;
    if not found then raise exception 'Commerce business not found' using errcode = 'P0002'; end if;
    if p_user_id is null or p_user_id is distinct from v_business.owner_user_id then
        raise exception 'Business owner identity required' using errcode = '42501';
    end if;
    if not exists (
        select 1 from public.oria_commerce_members m
         where m.business_id = v_business.id and m.user_id = v_business.owner_user_id
           and m.role = 'owner' and m.status = 'active'
    ) then
        raise exception 'Active owner membership required' using errcode = '42501';
    end if;
    if v_business.archived_at is null then
        update public.oria_commerce_businesses set archived_at = now(), updated_at = now()
         where id = p_business_id returning * into v_business;
    end if;
    return to_jsonb(v_business);
end;
$function$;
revoke all on function public.oria_commerce_create_business_v1(uuid,text,text,text,text,text,text,text) from public, anon, authenticated;
revoke all on function public.oria_commerce_list_businesses_v1(uuid) from public, anon, authenticated;
revoke all on function public.oria_commerce_get_context_v1(uuid,uuid) from public, anon, authenticated;
revoke all on function public.oria_commerce_list_members_v1(uuid,uuid) from public, anon, authenticated;
revoke all on function public.oria_commerce_issue_invitation_v1(uuid,uuid,text,text,text,text,integer) from public, anon, authenticated;
revoke all on function public.oria_commerce_accept_invitation_v1(uuid,text) from public, anon, authenticated;
revoke all on function public.oria_commerce_revoke_invitation_v1(uuid,uuid,uuid) from public, anon, authenticated;
revoke all on function public.oria_commerce_update_member_v1(uuid,uuid,uuid,text,text) from public, anon, authenticated;
revoke all on function public.oria_commerce_archive_business_v1(uuid,uuid) from public, anon, authenticated;

grant execute on function public.oria_commerce_create_business_v1(uuid,text,text,text,text,text,text,text) to service_role;
grant execute on function public.oria_commerce_list_businesses_v1(uuid) to service_role;
grant execute on function public.oria_commerce_get_context_v1(uuid,uuid) to service_role;
grant execute on function public.oria_commerce_list_members_v1(uuid,uuid) to service_role;
grant execute on function public.oria_commerce_issue_invitation_v1(uuid,uuid,text,text,text,text,integer) to service_role;
grant execute on function public.oria_commerce_accept_invitation_v1(uuid,text) to service_role;
grant execute on function public.oria_commerce_revoke_invitation_v1(uuid,uuid,uuid) to service_role;
grant execute on function public.oria_commerce_update_member_v1(uuid,uuid,uuid,text,text) to service_role;
grant execute on function public.oria_commerce_archive_business_v1(uuid,uuid) to service_role;

comment on table public.oria_commerce_businesses is 'ORIA Commerce businesses; retained through archived_at.';
comment on table public.oria_commerce_members is 'ORIA Commerce membership and role state.';
comment on table public.oria_commerce_invitations is 'Only SHA-256 invitation digests are persisted.';
commit;)
    ),
    constraint oria_commerce_invitations_acceptance_consistent check (
        (status = 'accepted' and accepted_user_id is not null and accepted_at is not null)
        or (status <> 'accepted' and accepted_user_id is null and accepted_at is null)
    )
);

create index oria_commerce_businesses_owner_created_idx on public.oria_commerce_businesses (owner_user_id, created_at desc);
create index oria_commerce_members_user_status_idx on public.oria_commerce_members (user_id, status, business_id);
create index oria_commerce_members_business_role_status_idx on public.oria_commerce_members (business_id, role, status);
create unique index oria_commerce_members_one_active_owner_idx on public.oria_commerce_members (business_id) where role = 'owner' and status = 'active';
create index oria_commerce_invitations_business_status_created_idx on public.oria_commerce_invitations (business_id, status, created_at desc);
create unique index oria_commerce_invitations_one_pending_contact_idx on public.oria_commerce_invitations (business_id, contact_type, contact_normalized) where status = 'pending';
create unique index oria_commerce_invitations_secret_sha256_uidx on public.oria_commerce_invitations (secret_sha256);
create index oria_commerce_invitations_issued_by_idx on public.oria_commerce_invitations (issued_by_user_id, created_at desc);
create index oria_commerce_invitations_accepted_user_idx on public.oria_commerce_invitations (accepted_user_id) where accepted_user_id is not null;

alter table public.oria_commerce_businesses enable row level security;
alter table public.oria_commerce_members enable row level security;
alter table public.oria_commerce_invitations enable row level security;
revoke all on table public.oria_commerce_businesses from public, anon, authenticated, service_role;
revoke all on table public.oria_commerce_members from public, anon, authenticated, service_role;
revoke all on table public.oria_commerce_invitations from public, anon, authenticated, service_role;

create or replace function public.oria_commerce_create_business_v1(
    p_user_id uuid, p_name text, p_legal_name text, p_description text,
    p_business_type text, p_country_code text, p_currency text, p_timezone text
) returns jsonb language plpgsql security definer set search_path = pg_catalog, public
as $function$
declare
    v_business public.oria_commerce_businesses%rowtype;
    v_country text;
    v_currency text;
    v_timezone text;
begin
    if p_user_id is null or not exists (select 1 from auth.users u where u.id = p_user_id) then
        raise exception 'Commerce user not found' using errcode = '23503';
    end if;
    if p_name is null or char_length(btrim(p_name)) not between 1 and 140 then
        raise exception 'Invalid business name' using errcode = '22023';
    end if;
    if p_legal_name is not null and char_length(btrim(p_legal_name)) not between 1 and 180 then
        raise exception 'Invalid legal name' using errcode = '22023';
    end if;
    if p_description is not null and char_length(p_description) > 2000 then
        raise exception 'Invalid business description' using errcode = '22023';
    end if;
    if p_business_type is not null and char_length(btrim(p_business_type)) not between 1 and 80 then
        raise exception 'Invalid business type' using errcode = '22023';
    end if;
    v_country := upper(btrim(coalesce(p_country_code, '')));
    v_currency := upper(btrim(coalesce(p_currency, '')));
    v_timezone := btrim(coalesce(p_timezone, ''));
    if v_country !~ '^[A-Z]{2}$' or v_currency !~ '^[A-Z]{3}$' then
        raise exception 'Invalid country or currency code' using errcode = '22023';
    end if;
    if not exists (select 1 from pg_catalog.pg_timezone_names tz where tz.name = v_timezone) then
        raise exception 'Invalid timezone' using errcode = '22023';
    end if;

    insert into public.oria_commerce_businesses
        (owner_user_id, name, legal_name, description, business_type, country_code, currency, timezone)
    values (p_user_id, btrim(p_name), nullif(btrim(p_legal_name), ''),
            nullif(btrim(p_description), ''), nullif(btrim(p_business_type), ''),
            v_country, v_currency, v_timezone)
    returning * into v_business;
    -- Creation of the enterprise and its initial owner is atomic.
    insert into public.oria_commerce_members (business_id, user_id, role, status)
    values (v_business.id, p_user_id, 'owner', 'active');
    return to_jsonb(v_business) || jsonb_build_object('role', 'owner', 'membership_status', 'active');
end;
$function$;

create or replace function public.oria_commerce_list_businesses_v1(p_user_id uuid)
returns jsonb language plpgsql security definer set search_path = pg_catalog, public
as $function$
declare v_result jsonb;
begin
    if p_user_id is null then raise exception 'Commerce user required' using errcode = '22023'; end if;
    select coalesce(jsonb_agg(to_jsonb(q) order by q.created_at desc), '[]'::jsonb) into v_result
    from (
        select b.*, m.role as member_role, m.status as membership_status
          from public.oria_commerce_businesses b
          join public.oria_commerce_members m on m.business_id = b.id
         where m.user_id = p_user_id and m.status = 'active'
    ) q;
    return v_result;
end;
$function$;
create or replace function public.oria_commerce_get_context_v1(p_user_id uuid, p_business_id uuid)
returns jsonb language plpgsql security definer set search_path = pg_catalog, public
as $function$
declare v_result jsonb;
begin
    select to_jsonb(b) || jsonb_build_object(
        'member', jsonb_build_object('id', m.id, 'user_id', m.user_id, 'role', m.role, 'status', m.status, 'created_at', m.created_at)
    ) into v_result
    from public.oria_commerce_businesses b
    join public.oria_commerce_members m on m.business_id = b.id
    where b.id = p_business_id and m.user_id = p_user_id and m.status = 'active';
    if not found then raise exception 'Commerce business not found' using errcode = 'P0002'; end if;
    return v_result;
end;
$function$;

create or replace function public.oria_commerce_list_members_v1(p_user_id uuid, p_business_id uuid)
returns jsonb language plpgsql security definer set search_path = pg_catalog, public
as $function$
declare v_result jsonb;
begin
    if not exists (
        select 1 from public.oria_commerce_members actor
         where actor.business_id = p_business_id and actor.user_id = p_user_id and actor.status = 'active'
    ) then
        raise exception 'Commerce membership required' using errcode = '42501';
    end if;
    select coalesce(jsonb_agg(jsonb_build_object(
        'id', m.id, 'user_id', m.user_id, 'role', m.role, 'status', m.status,
        'created_at', m.created_at, 'updated_at', m.updated_at
    ) order by m.created_at), '[]'::jsonb)
    into v_result from public.oria_commerce_members m where m.business_id = p_business_id;
    return v_result;
end;
$function$;

create or replace function public.oria_commerce_issue_invitation_v1(
    p_user_id uuid, p_business_id uuid, p_contact_type text, p_contact_normalized text,
    p_secret_sha256 text, p_role text, p_expires_in_seconds integer
) returns jsonb language plpgsql security definer set search_path = pg_catalog, public
as $function$
declare
    v_business public.oria_commerce_businesses%rowtype;
    v_actor_role text;
    v_contact text;
    v_existing_user uuid;
    v_invitation public.oria_commerce_invitations%rowtype;
begin
    select * into v_business from public.oria_commerce_businesses b where b.id = p_business_id for update;
    if not found then raise exception 'Commerce business not found' using errcode = 'P0002'; end if;
    if v_business.archived_at is not null then raise exception 'Archived business is read only' using errcode = '55000'; end if;
    select m.role into v_actor_role from public.oria_commerce_members m
     where m.business_id = p_business_id and m.user_id = p_user_id and m.status = 'active' for update;
    if not found or v_actor_role not in ('owner', 'admin') then
        raise exception 'Commerce membership required' using errcode = '42501';
    end if;
    if p_role is null or p_role not in ('admin', 'operator', 'reader') then
        raise exception 'Invitation role is not allowed' using errcode = '22023';
    end if;
    if v_actor_role = 'admin' and p_role = 'admin' then
        raise exception 'Admin cannot invite another admin' using errcode = '42501';
    end if;
    if p_contact_type is null or p_contact_type not in ('email', 'phone') or p_contact_normalized is null then
        raise exception 'Invalid invitation contact' using errcode = '22023';
    end if;
    v_contact := case when p_contact_type = 'email' then lower(btrim(p_contact_normalized)) else btrim(p_contact_normalized) end;
    if (p_contact_type = 'email' and v_contact !~ '^[^[:space:]@]+@[^[:space:]@]+\.[^[:space:]@]+$')
       or (p_contact_type = 'phone' and v_contact !~ '^[+][1-9][0-9]{7,14}) then
        raise exception 'Invalid invitation contact' using errcode = '22023';
    end if;
    if p_secret_sha256 is null or p_secret_sha256 !~ '^[0-9a-f]{64}$' then
        raise exception 'Invalid invitation secret digest' using errcode = '22023';
    end if;
    if p_expires_in_seconds is null or p_expires_in_seconds not between 3600 and 2592000 then
        raise exception 'Invalid invitation expiry' using errcode = '22023';
    end if;
    if p_contact_type = 'email' then
        select u.id into v_existing_user from auth.users u where lower(btrim(u.email)) = v_contact limit 1;
    else
        select u.id into v_existing_user from auth.users u where btrim(u.phone) = v_contact limit 1;
    end if;
    if v_existing_user is not null and exists (
        select 1 from public.oria_commerce_members m
         where m.business_id = p_business_id and m.user_id = v_existing_user and m.status = 'active'
    ) then
        raise exception 'Contact already belongs to an active member' using errcode = '23505';
    end if;
    update public.oria_commerce_invitations
       set status = 'expired', updated_at = now()
     where business_id = p_business_id and contact_type = p_contact_type
       and contact_normalized = v_contact and status = 'pending' and expires_at <= now();
    if exists (
        select 1 from public.oria_commerce_invitations i
         where i.business_id = p_business_id and i.contact_type = p_contact_type
           and i.contact_normalized = v_contact and i.status = 'pending'
    ) then
        raise exception 'Pending invitation already exists' using errcode = '23505';
    end if;
    insert into public.oria_commerce_invitations
        (business_id, issued_by_user_id, contact_type, contact_normalized, secret_sha256, role, status, expires_at)
    values (p_business_id, p_user_id, p_contact_type, v_contact, p_secret_sha256, p_role, 'pending',
            now() + make_interval(secs => p_expires_in_seconds))
    returning * into v_invitation;
    -- secret_sha256 is deliberately excluded from this response.
    return jsonb_build_object(
        'id', v_invitation.id, 'business_id', v_invitation.business_id,
        'issued_by_user_id', v_invitation.issued_by_user_id, 'contact_type', v_invitation.contact_type,
        'contact_normalized', v_invitation.contact_normalized, 'role', v_invitation.role,
        'status', v_invitation.status, 'expires_at', v_invitation.expires_at,
        'accepted_user_id', v_invitation.accepted_user_id, 'accepted_at', v_invitation.accepted_at,
        'created_at', v_invitation.created_at, 'updated_at', v_invitation.updated_at
    );
end;
$function$;
create or replace function public.oria_commerce_accept_invitation_v1(p_user_id uuid, p_secret_sha256 text)
returns jsonb language plpgsql security definer set search_path = pg_catalog, public
as $function$
declare
    v_invitation public.oria_commerce_invitations%rowtype;
    v_invitation_id uuid;
    v_business public.oria_commerce_businesses%rowtype;
    v_business_id uuid;
    v_email text;
    v_email_confirmed_at timestamptz;
    v_phone text;
    v_phone_confirmed_at timestamptz;
    v_member public.oria_commerce_members%rowtype;
begin
    if p_user_id is null or p_secret_sha256 is null or p_secret_sha256 !~ '^[0-9a-f]{64}$' then
        raise exception 'Invalid invitation credentials' using errcode = '22023';
    end if;
    -- Read the business key without locking; all mutators lock business first.
    select i.id, i.business_id into v_invitation_id, v_business_id
      from public.oria_commerce_invitations i
     where i.secret_sha256 = p_secret_sha256;
    if not found then raise exception 'Invitation not found' using errcode = 'P0002'; end if;

    select * into v_business
      from public.oria_commerce_businesses b
     where b.id = v_business_id
     for update;
    if not found then raise exception 'Commerce business not found' using errcode = 'P0002'; end if;

    select * into v_invitation
      from public.oria_commerce_invitations i
     where i.id = v_invitation_id
     for update;
    if not found then raise exception 'Invitation not found' using errcode = 'P0002'; end if;
    if v_invitation.business_id is distinct from v_business_id
       or v_invitation.secret_sha256 is distinct from p_secret_sha256 then
        raise exception 'Invitation not found' using errcode = 'P0002';
    end if;
    if v_invitation.status <> 'pending' then
        if v_invitation.status = 'expired' then return jsonb_build_object('status', 'expired'); end if;
        raise exception 'Invitation is no longer pending' using errcode = '23505';
    end if;
    if v_invitation.expires_at <= clock_timestamp() then
        update public.oria_commerce_invitations
           set status = 'expired', updated_at = clock_timestamp()
         where id = v_invitation.id;
        return jsonb_build_object('status', 'expired');
    end if;
    if v_business.archived_at is not null then
        raise exception 'Archived business is read only' using errcode = '55000';
    end if;
    if v_invitation.role not in ('admin', 'operator', 'reader') then
        raise exception 'Owner cannot be assigned by invitation' using errcode = '42501';
    end if;
    select u.email, u.email_confirmed_at, u.phone, u.phone_confirmed_at
      into v_email, v_email_confirmed_at, v_phone, v_phone_confirmed_at
      from auth.users u where u.id = p_user_id;
    if not found then raise exception 'Commerce user not found' using errcode = 'P0002'; end if;
    if v_invitation.contact_type = 'email'
       and (v_email_confirmed_at is null or lower(btrim(coalesce(v_email, ''))) <> v_invitation.contact_normalized) then
        raise exception 'Confirmed invitation email does not match' using errcode = '42501';
    end if;
    if v_invitation.contact_type = 'phone'
       and (v_phone_confirmed_at is null or btrim(coalesce(v_phone, '')) <> v_invitation.contact_normalized) then
        raise exception 'Confirmed invitation phone does not match' using errcode = '42501';
    end if;

    select * into v_member from public.oria_commerce_members m
     where m.business_id = v_invitation.business_id and m.user_id = p_user_id for update;
    if found then
        if v_member.status = 'active' then raise exception 'User is already an active member' using errcode = '23505'; end if;
        if v_member.role = 'owner' then raise exception 'Owner membership cannot be replaced' using errcode = '42501'; end if;
        update public.oria_commerce_members set role = v_invitation.role, status = 'active', updated_at = now()
         where id = v_member.id returning * into v_member;
    else
        insert into public.oria_commerce_members (business_id, user_id, role, status)
        values (v_invitation.business_id, p_user_id, v_invitation.role, 'active') returning * into v_member;
    end if;
    update public.oria_commerce_invitations
       set status = 'accepted', accepted_user_id = p_user_id, accepted_at = now(), updated_at = now()
     where id = v_invitation.id;
    return jsonb_build_object('status', 'accepted', 'business_id', v_invitation.business_id,
        'member', jsonb_build_object('id', v_member.id, 'user_id', v_member.user_id,
                                     'role', v_member.role, 'status', v_member.status));
end;
$function$;

create or replace function public.oria_commerce_revoke_invitation_v1(
    p_user_id uuid, p_business_id uuid, p_invitation_id uuid
) returns jsonb language plpgsql security definer set search_path = pg_catalog, public
as $function$
declare
    v_business public.oria_commerce_businesses%rowtype;
    v_actor_role text;
    v_invitation public.oria_commerce_invitations%rowtype;
begin
    select * into v_business from public.oria_commerce_businesses b where b.id = p_business_id for update;
    if not found then raise exception 'Commerce business not found' using errcode = 'P0002'; end if;
    if v_business.archived_at is not null then raise exception 'Archived business is read only' using errcode = '55000'; end if;
    select m.role into v_actor_role from public.oria_commerce_members m
     where m.business_id = p_business_id and m.user_id = p_user_id and m.status = 'active' for update;
    if not found or v_actor_role not in ('owner', 'admin') then
        raise exception 'Commerce membership required' using errcode = '42501';
    end if;
    select * into v_invitation from public.oria_commerce_invitations i
     where i.id = p_invitation_id and i.business_id = p_business_id for update;
    if not found then raise exception 'Invitation not found' using errcode = 'P0002'; end if;
    if v_actor_role = 'admin' and v_invitation.role = 'admin' then
        raise exception 'Admin cannot revoke another admin invitation' using errcode = '42501';
    end if;
    if v_invitation.status = 'pending' and v_invitation.expires_at <= now() then
        update public.oria_commerce_invitations set status = 'expired', updated_at = now()
         where id = v_invitation.id returning * into v_invitation;
    elsif v_invitation.status = 'pending' then
        update public.oria_commerce_invitations set status = 'revoked', updated_at = now()
         where id = v_invitation.id returning * into v_invitation;
    else
        raise exception 'Invitation is no longer pending' using errcode = '23505';
    end if;
    return jsonb_build_object('id', v_invitation.id, 'business_id', v_invitation.business_id,
                              'status', v_invitation.status, 'updated_at', v_invitation.updated_at);
end;
$function$;
create or replace function public.oria_commerce_update_member_v1(
    p_user_id uuid, p_business_id uuid, p_member_id uuid, p_role text, p_status text
) returns jsonb language plpgsql security definer set search_path = pg_catalog, public
as $function$
declare
    v_business public.oria_commerce_businesses%rowtype;
    v_actor_role text;
    v_member public.oria_commerce_members%rowtype;
    v_new_role text;
    v_new_status text;
begin
    if p_role is null and p_status is null then raise exception 'Member update is empty' using errcode = '22023'; end if;
    if p_role is not null and p_role not in ('admin', 'operator', 'reader') then
        raise exception 'Member role is not allowed' using errcode = '22023';
    end if;
    if p_status is not null and p_status not in ('active', 'suspended', 'revoked') then
        raise exception 'Member status is not allowed' using errcode = '22023';
    end if;
    select * into v_business from public.oria_commerce_businesses b where b.id = p_business_id for update;
    if not found then raise exception 'Commerce business not found' using errcode = 'P0002'; end if;
    if v_business.archived_at is not null then raise exception 'Archived business is read only' using errcode = '55000'; end if;
    select m.role into v_actor_role from public.oria_commerce_members m
     where m.business_id = p_business_id and m.user_id = p_user_id and m.status = 'active' for update;
    if not found or v_actor_role not in ('owner', 'admin') then
        raise exception 'Commerce membership required' using errcode = '42501';
    end if;
    select * into v_member from public.oria_commerce_members m
     where m.id = p_member_id and m.business_id = p_business_id for update;
    if not found then raise exception 'Commerce member not found' using errcode = 'P0002'; end if;
    if v_member.role = 'owner' then raise exception 'Owner membership cannot be changed' using errcode = '42501'; end if;
    if v_actor_role = 'admin' and v_member.role = 'admin' then
        raise exception 'Admin cannot change another admin' using errcode = '42501';
    end if;
    v_new_role := coalesce(p_role, v_member.role);
    v_new_status := coalesce(p_status, v_member.status);
    if v_actor_role = 'admin' and v_new_role not in ('operator', 'reader') then
        raise exception 'Admin cannot assign admin role' using errcode = '42501';
    end if;
    update public.oria_commerce_members set role = v_new_role, status = v_new_status, updated_at = now()
     where id = v_member.id returning * into v_member;
    return jsonb_build_object('id', v_member.id, 'business_id', v_member.business_id,
        'user_id', v_member.user_id, 'role', v_member.role, 'status', v_member.status,
        'created_at', v_member.created_at, 'updated_at', v_member.updated_at);
end;
$function$;

create or replace function public.oria_commerce_archive_business_v1(p_user_id uuid, p_business_id uuid)
returns jsonb language plpgsql security definer set search_path = pg_catalog, public
as $function$
declare v_business public.oria_commerce_businesses%rowtype;
begin
    select * into v_business from public.oria_commerce_businesses b where b.id = p_business_id for update;
    if not found then raise exception 'Commerce business not found' using errcode = 'P0002'; end if;
    if p_user_id is null or p_user_id is distinct from v_business.owner_user_id then
        raise exception 'Business owner identity required' using errcode = '42501';
    end if;
    if not exists (
        select 1 from public.oria_commerce_members m
         where m.business_id = v_business.id and m.user_id = v_business.owner_user_id
           and m.role = 'owner' and m.status = 'active'
    ) then
        raise exception 'Active owner membership required' using errcode = '42501';
    end if;
    if v_business.archived_at is null then
        update public.oria_commerce_businesses set archived_at = now(), updated_at = now()
         where id = p_business_id returning * into v_business;
    end if;
    return to_jsonb(v_business);
end;
$function$;
revoke all on function public.oria_commerce_create_business_v1(uuid,text,text,text,text,text,text,text) from public, anon, authenticated;
revoke all on function public.oria_commerce_list_businesses_v1(uuid) from public, anon, authenticated;
revoke all on function public.oria_commerce_get_context_v1(uuid,uuid) from public, anon, authenticated;
revoke all on function public.oria_commerce_list_members_v1(uuid,uuid) from public, anon, authenticated;
revoke all on function public.oria_commerce_issue_invitation_v1(uuid,uuid,text,text,text,text,integer) from public, anon, authenticated;
revoke all on function public.oria_commerce_accept_invitation_v1(uuid,text) from public, anon, authenticated;
revoke all on function public.oria_commerce_revoke_invitation_v1(uuid,uuid,uuid) from public, anon, authenticated;
revoke all on function public.oria_commerce_update_member_v1(uuid,uuid,uuid,text,text) from public, anon, authenticated;
revoke all on function public.oria_commerce_archive_business_v1(uuid,uuid) from public, anon, authenticated;

grant execute on function public.oria_commerce_create_business_v1(uuid,text,text,text,text,text,text,text) to service_role;
grant execute on function public.oria_commerce_list_businesses_v1(uuid) to service_role;
grant execute on function public.oria_commerce_get_context_v1(uuid,uuid) to service_role;
grant execute on function public.oria_commerce_list_members_v1(uuid,uuid) to service_role;
grant execute on function public.oria_commerce_issue_invitation_v1(uuid,uuid,text,text,text,text,integer) to service_role;
grant execute on function public.oria_commerce_accept_invitation_v1(uuid,text) to service_role;
grant execute on function public.oria_commerce_revoke_invitation_v1(uuid,uuid,uuid) to service_role;
grant execute on function public.oria_commerce_update_member_v1(uuid,uuid,uuid,text,text) to service_role;
grant execute on function public.oria_commerce_archive_business_v1(uuid,uuid) to service_role;

comment on table public.oria_commerce_businesses is 'ORIA Commerce businesses; retained through archived_at.';
comment on table public.oria_commerce_members is 'ORIA Commerce membership and role state.';
comment on table public.oria_commerce_invitations is 'Only SHA-256 invitation digests are persisted.';
commit;) then
        raise exception 'Invalid invitation contact' using errcode = '22023';
    end if;
    if p_secret_sha256 is null or p_secret_sha256 !~ '^[0-9a-f]{64}$' then
        raise exception 'Invalid invitation secret digest' using errcode = '22023';
    end if;
    if p_expires_in_seconds is null or p_expires_in_seconds not between 3600 and 2592000 then
        raise exception 'Invalid invitation expiry' using errcode = '22023';
    end if;
    if p_contact_type = 'email' then
        select u.id into v_existing_user from auth.users u where lower(btrim(u.email)) = v_contact limit 1;
    else
        select u.id into v_existing_user from auth.users u where btrim(u.phone) = v_contact limit 1;
    end if;
    if v_existing_user is not null and exists (
        select 1 from public.oria_commerce_members m
         where m.business_id = p_business_id and m.user_id = v_existing_user and m.status = 'active'
    ) then
        raise exception 'Contact already belongs to an active member' using errcode = '23505';
    end if;
    update public.oria_commerce_invitations
       set status = 'expired', updated_at = now()
     where business_id = p_business_id and contact_type = p_contact_type
       and contact_normalized = v_contact and status = 'pending' and expires_at <= now();
    if exists (
        select 1 from public.oria_commerce_invitations i
         where i.business_id = p_business_id and i.contact_type = p_contact_type
           and i.contact_normalized = v_contact and i.status = 'pending'
    ) then
        raise exception 'Pending invitation already exists' using errcode = '23505';
    end if;
    insert into public.oria_commerce_invitations
        (business_id, issued_by_user_id, contact_type, contact_normalized, secret_sha256, role, status, expires_at)
    values (p_business_id, p_user_id, p_contact_type, v_contact, p_secret_sha256, p_role, 'pending',
            now() + make_interval(secs => p_expires_in_seconds))
    returning * into v_invitation;
    -- secret_sha256 is deliberately excluded from this response.
    return jsonb_build_object(
        'id', v_invitation.id, 'business_id', v_invitation.business_id,
        'issued_by_user_id', v_invitation.issued_by_user_id, 'contact_type', v_invitation.contact_type,
        'contact_normalized', v_invitation.contact_normalized, 'role', v_invitation.role,
        'status', v_invitation.status, 'expires_at', v_invitation.expires_at,
        'accepted_user_id', v_invitation.accepted_user_id, 'accepted_at', v_invitation.accepted_at,
        'created_at', v_invitation.created_at, 'updated_at', v_invitation.updated_at
    );
end;
$function$;
create or replace function public.oria_commerce_accept_invitation_v1(p_user_id uuid, p_secret_sha256 text)
returns jsonb language plpgsql security definer set search_path = pg_catalog, public
as $function$
declare
    v_invitation public.oria_commerce_invitations%rowtype;
    v_invitation_id uuid;
    v_business public.oria_commerce_businesses%rowtype;
    v_business_id uuid;
    v_email text;
    v_email_confirmed_at timestamptz;
    v_phone text;
    v_phone_confirmed_at timestamptz;
    v_member public.oria_commerce_members%rowtype;
begin
    if p_user_id is null or p_secret_sha256 is null or p_secret_sha256 !~ '^[0-9a-f]{64}$' then
        raise exception 'Invalid invitation credentials' using errcode = '22023';
    end if;
    -- Read the business key without locking; all mutators lock business first.
    select i.id, i.business_id into v_invitation_id, v_business_id
      from public.oria_commerce_invitations i
     where i.secret_sha256 = p_secret_sha256;
    if not found then raise exception 'Invitation not found' using errcode = 'P0002'; end if;

    select * into v_business
      from public.oria_commerce_businesses b
     where b.id = v_business_id
     for update;
    if not found then raise exception 'Commerce business not found' using errcode = 'P0002'; end if;

    select * into v_invitation
      from public.oria_commerce_invitations i
     where i.id = v_invitation_id
     for update;
    if not found then raise exception 'Invitation not found' using errcode = 'P0002'; end if;
    if v_invitation.business_id is distinct from v_business_id
       or v_invitation.secret_sha256 is distinct from p_secret_sha256 then
        raise exception 'Invitation not found' using errcode = 'P0002';
    end if;
    if v_invitation.status <> 'pending' then
        if v_invitation.status = 'expired' then return jsonb_build_object('status', 'expired'); end if;
        raise exception 'Invitation is no longer pending' using errcode = '23505';
    end if;
    if v_invitation.expires_at <= clock_timestamp() then
        update public.oria_commerce_invitations
           set status = 'expired', updated_at = clock_timestamp()
         where id = v_invitation.id;
        return jsonb_build_object('status', 'expired');
    end if;
    if v_business.archived_at is not null then
        raise exception 'Archived business is read only' using errcode = '55000';
    end if;
    if v_invitation.role not in ('admin', 'operator', 'reader') then
        raise exception 'Owner cannot be assigned by invitation' using errcode = '42501';
    end if;
    select u.email, u.email_confirmed_at, u.phone, u.phone_confirmed_at
      into v_email, v_email_confirmed_at, v_phone, v_phone_confirmed_at
      from auth.users u where u.id = p_user_id;
    if not found then raise exception 'Commerce user not found' using errcode = 'P0002'; end if;
    if v_invitation.contact_type = 'email'
       and (v_email_confirmed_at is null or lower(btrim(coalesce(v_email, ''))) <> v_invitation.contact_normalized) then
        raise exception 'Confirmed invitation email does not match' using errcode = '42501';
    end if;
    if v_invitation.contact_type = 'phone'
       and (v_phone_confirmed_at is null or btrim(coalesce(v_phone, '')) <> v_invitation.contact_normalized) then
        raise exception 'Confirmed invitation phone does not match' using errcode = '42501';
    end if;

    select * into v_member from public.oria_commerce_members m
     where m.business_id = v_invitation.business_id and m.user_id = p_user_id for update;
    if found then
        if v_member.status = 'active' then raise exception 'User is already an active member' using errcode = '23505'; end if;
        if v_member.role = 'owner' then raise exception 'Owner membership cannot be replaced' using errcode = '42501'; end if;
        update public.oria_commerce_members set role = v_invitation.role, status = 'active', updated_at = now()
         where id = v_member.id returning * into v_member;
    else
        insert into public.oria_commerce_members (business_id, user_id, role, status)
        values (v_invitation.business_id, p_user_id, v_invitation.role, 'active') returning * into v_member;
    end if;
    update public.oria_commerce_invitations
       set status = 'accepted', accepted_user_id = p_user_id, accepted_at = now(), updated_at = now()
     where id = v_invitation.id;
    return jsonb_build_object('status', 'accepted', 'business_id', v_invitation.business_id,
        'member', jsonb_build_object('id', v_member.id, 'user_id', v_member.user_id,
                                     'role', v_member.role, 'status', v_member.status));
end;
$function$;

create or replace function public.oria_commerce_revoke_invitation_v1(
    p_user_id uuid, p_business_id uuid, p_invitation_id uuid
) returns jsonb language plpgsql security definer set search_path = pg_catalog, public
as $function$
declare
    v_business public.oria_commerce_businesses%rowtype;
    v_actor_role text;
    v_invitation public.oria_commerce_invitations%rowtype;
begin
    select * into v_business from public.oria_commerce_businesses b where b.id = p_business_id for update;
    if not found then raise exception 'Commerce business not found' using errcode = 'P0002'; end if;
    if v_business.archived_at is not null then raise exception 'Archived business is read only' using errcode = '55000'; end if;
    select m.role into v_actor_role from public.oria_commerce_members m
     where m.business_id = p_business_id and m.user_id = p_user_id and m.status = 'active' for update;
    if not found or v_actor_role not in ('owner', 'admin') then
        raise exception 'Commerce membership required' using errcode = '42501';
    end if;
    select * into v_invitation from public.oria_commerce_invitations i
     where i.id = p_invitation_id and i.business_id = p_business_id for update;
    if not found then raise exception 'Invitation not found' using errcode = 'P0002'; end if;
    if v_actor_role = 'admin' and v_invitation.role = 'admin' then
        raise exception 'Admin cannot revoke another admin invitation' using errcode = '42501';
    end if;
    if v_invitation.status = 'pending' and v_invitation.expires_at <= now() then
        update public.oria_commerce_invitations set status = 'expired', updated_at = now()
         where id = v_invitation.id returning * into v_invitation;
    elsif v_invitation.status = 'pending' then
        update public.oria_commerce_invitations set status = 'revoked', updated_at = now()
         where id = v_invitation.id returning * into v_invitation;
    else
        raise exception 'Invitation is no longer pending' using errcode = '23505';
    end if;
    return jsonb_build_object('id', v_invitation.id, 'business_id', v_invitation.business_id,
                              'status', v_invitation.status, 'updated_at', v_invitation.updated_at);
end;
$function$;
create or replace function public.oria_commerce_update_member_v1(
    p_user_id uuid, p_business_id uuid, p_member_id uuid, p_role text, p_status text
) returns jsonb language plpgsql security definer set search_path = pg_catalog, public
as $function$
declare
    v_business public.oria_commerce_businesses%rowtype;
    v_actor_role text;
    v_member public.oria_commerce_members%rowtype;
    v_new_role text;
    v_new_status text;
begin
    if p_role is null and p_status is null then raise exception 'Member update is empty' using errcode = '22023'; end if;
    if p_role is not null and p_role not in ('admin', 'operator', 'reader') then
        raise exception 'Member role is not allowed' using errcode = '22023';
    end if;
    if p_status is not null and p_status not in ('active', 'suspended', 'revoked') then
        raise exception 'Member status is not allowed' using errcode = '22023';
    end if;
    select * into v_business from public.oria_commerce_businesses b where b.id = p_business_id for update;
    if not found then raise exception 'Commerce business not found' using errcode = 'P0002'; end if;
    if v_business.archived_at is not null then raise exception 'Archived business is read only' using errcode = '55000'; end if;
    select m.role into v_actor_role from public.oria_commerce_members m
     where m.business_id = p_business_id and m.user_id = p_user_id and m.status = 'active' for update;
    if not found or v_actor_role not in ('owner', 'admin') then
        raise exception 'Commerce membership required' using errcode = '42501';
    end if;
    select * into v_member from public.oria_commerce_members m
     where m.id = p_member_id and m.business_id = p_business_id for update;
    if not found then raise exception 'Commerce member not found' using errcode = 'P0002'; end if;
    if v_member.role = 'owner' then raise exception 'Owner membership cannot be changed' using errcode = '42501'; end if;
    if v_actor_role = 'admin' and v_member.role = 'admin' then
        raise exception 'Admin cannot change another admin' using errcode = '42501';
    end if;
    v_new_role := coalesce(p_role, v_member.role);
    v_new_status := coalesce(p_status, v_member.status);
    if v_actor_role = 'admin' and v_new_role not in ('operator', 'reader') then
        raise exception 'Admin cannot assign admin role' using errcode = '42501';
    end if;
    update public.oria_commerce_members set role = v_new_role, status = v_new_status, updated_at = now()
     where id = v_member.id returning * into v_member;
    return jsonb_build_object('id', v_member.id, 'business_id', v_member.business_id,
        'user_id', v_member.user_id, 'role', v_member.role, 'status', v_member.status,
        'created_at', v_member.created_at, 'updated_at', v_member.updated_at);
end;
$function$;

create or replace function public.oria_commerce_archive_business_v1(p_user_id uuid, p_business_id uuid)
returns jsonb language plpgsql security definer set search_path = pg_catalog, public
as $function$
declare v_business public.oria_commerce_businesses%rowtype;
begin
    select * into v_business from public.oria_commerce_businesses b where b.id = p_business_id for update;
    if not found then raise exception 'Commerce business not found' using errcode = 'P0002'; end if;
    if p_user_id is null or p_user_id is distinct from v_business.owner_user_id then
        raise exception 'Business owner identity required' using errcode = '42501';
    end if;
    if not exists (
        select 1 from public.oria_commerce_members m
         where m.business_id = v_business.id and m.user_id = v_business.owner_user_id
           and m.role = 'owner' and m.status = 'active'
    ) then
        raise exception 'Active owner membership required' using errcode = '42501';
    end if;
    if v_business.archived_at is null then
        update public.oria_commerce_businesses set archived_at = now(), updated_at = now()
         where id = p_business_id returning * into v_business;
    end if;
    return to_jsonb(v_business);
end;
$function$;
revoke all on function public.oria_commerce_create_business_v1(uuid,text,text,text,text,text,text,text) from public, anon, authenticated;
revoke all on function public.oria_commerce_list_businesses_v1(uuid) from public, anon, authenticated;
revoke all on function public.oria_commerce_get_context_v1(uuid,uuid) from public, anon, authenticated;
revoke all on function public.oria_commerce_list_members_v1(uuid,uuid) from public, anon, authenticated;
revoke all on function public.oria_commerce_issue_invitation_v1(uuid,uuid,text,text,text,text,integer) from public, anon, authenticated;
revoke all on function public.oria_commerce_accept_invitation_v1(uuid,text) from public, anon, authenticated;
revoke all on function public.oria_commerce_revoke_invitation_v1(uuid,uuid,uuid) from public, anon, authenticated;
revoke all on function public.oria_commerce_update_member_v1(uuid,uuid,uuid,text,text) from public, anon, authenticated;
revoke all on function public.oria_commerce_archive_business_v1(uuid,uuid) from public, anon, authenticated;

grant execute on function public.oria_commerce_create_business_v1(uuid,text,text,text,text,text,text,text) to service_role;
grant execute on function public.oria_commerce_list_businesses_v1(uuid) to service_role;
grant execute on function public.oria_commerce_get_context_v1(uuid,uuid) to service_role;
grant execute on function public.oria_commerce_list_members_v1(uuid,uuid) to service_role;
grant execute on function public.oria_commerce_issue_invitation_v1(uuid,uuid,text,text,text,text,integer) to service_role;
grant execute on function public.oria_commerce_accept_invitation_v1(uuid,text) to service_role;
grant execute on function public.oria_commerce_revoke_invitation_v1(uuid,uuid,uuid) to service_role;
grant execute on function public.oria_commerce_update_member_v1(uuid,uuid,uuid,text,text) to service_role;
grant execute on function public.oria_commerce_archive_business_v1(uuid,uuid) to service_role;

comment on table public.oria_commerce_businesses is 'ORIA Commerce businesses; retained through archived_at.';
comment on table public.oria_commerce_members is 'ORIA Commerce membership and role state.';
comment on table public.oria_commerce_invitations is 'Only SHA-256 invitation digests are persisted.';
commit;