-- ORIA Commerce C1 hotfix: PostgreSQL POSIX regex for E.164 phone numbers.
-- Required only on environments where the original C1 migration was already applied.
-- Additive: no existing invitations, businesses or memberships are deleted.
begin;

alter table public.oria_commerce_invitations
    drop constraint if exists oria_commerce_invitations_contact_valid;

alter table public.oria_commerce_invitations
    add constraint oria_commerce_invitations_contact_valid check (
        (contact_type = 'email'
            and contact_normalized = lower(btrim(contact_normalized))
            and contact_normalized ~ '^[^[:space:]@]+@[^[:space:]@]+\\.[^[:space:]@]+$')
        or (contact_type = 'phone'
            and contact_normalized ~ '^[+][1-9][0-9]{7,14}$')
    );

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
       or (p_contact_type = 'phone' and v_contact !~ '^[+][1-9][0-9]{7,14}$') then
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

revoke all on function public.oria_commerce_issue_invitation_v1(uuid,uuid,text,text,text,text,integer)
    from public, anon, authenticated;
grant execute on function public.oria_commerce_issue_invitation_v1(uuid,uuid,text,text,text,text,integer)
    to service_role;

commit;
