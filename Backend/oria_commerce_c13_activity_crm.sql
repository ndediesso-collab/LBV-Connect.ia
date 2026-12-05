-- ORIA Activite C13: activity profile editing and fast CRM maintenance.
-- Additive migration. Keeps business_id and all existing C1-C12 relationships intact.
begin;

create or replace function public.oria_commerce_activity_update_v1(
    p_user_id uuid,
    p_business_id uuid,
    p_name text,
    p_description text,
    p_business_type text,
    p_country_code text,
    p_currency text,
    p_timezone text
) returns jsonb
language plpgsql
security definer
set search_path = pg_catalog, public
as $function$
declare
    v_business public.oria_commerce_businesses%rowtype;
    v_role text;
    v_country text;
    v_currency text;
    v_timezone text;
begin
    select * into v_business
      from public.oria_commerce_businesses b
     where b.id = p_business_id
     for update;
    if not found then
        raise exception 'Commerce activity not found' using errcode = 'P0002';
    end if;
    if v_business.archived_at is not null then
        raise exception 'Archived activity is read only' using errcode = '55000';
    end if;

    select m.role into v_role
      from public.oria_commerce_members m
     where m.business_id = p_business_id
       and m.user_id = p_user_id
       and m.status = 'active'
     for update;
    if not found or v_role not in ('owner', 'admin') then
        raise exception 'Activity administration membership required' using errcode = '42501';
    end if;

    if p_name is null or char_length(btrim(p_name)) not between 1 and 140 then
        raise exception 'Invalid activity name' using errcode = '22023';
    end if;
    if p_description is not null and char_length(p_description) > 2000 then
        raise exception 'Invalid activity description' using errcode = '22023';
    end if;
    if p_business_type is not null and char_length(btrim(p_business_type)) not between 1 and 80 then
        raise exception 'Invalid activity type' using errcode = '22023';
    end if;

    v_country := upper(btrim(coalesce(p_country_code, '')));
    v_currency := upper(btrim(coalesce(p_currency, '')));
    v_timezone := btrim(coalesce(p_timezone, ''));
    if v_country !~ '^[A-Z]{2}$' or v_currency !~ '^[A-Z]{3}$' then
        raise exception 'Invalid country or currency code' using errcode = '22023';
    end if;
    if not exists (
        select 1 from pg_catalog.pg_timezone_names tz where tz.name = v_timezone
    ) then
        raise exception 'Invalid timezone' using errcode = '22023';
    end if;

    update public.oria_commerce_businesses
       set name = btrim(p_name),
           description = nullif(btrim(p_description), ''),
           business_type = nullif(btrim(p_business_type), ''),
           country_code = v_country,
           currency = v_currency,
           timezone = v_timezone,
           updated_at = now()
     where id = p_business_id
     returning * into v_business;

    return to_jsonb(v_business) || jsonb_build_object(
        'member', jsonb_build_object(
            'user_id', p_user_id,
            'role', v_role,
            'status', 'active'
        )
    );
end;
$function$;

-- The CRM table view needs a concise, editable row with primary contact details.
-- This replaces the existing function body without changing its public signature.
create or replace function public.oria_commerce_customer_list_v1(
    p_user_id uuid, p_business_id uuid, p_search text, p_status text,
    p_limit integer, p_offset integer
) returns jsonb
language plpgsql
security definer
set search_path = pg_catalog, public
as $function$
declare
    v_result jsonb;
begin
    if not exists (
        select 1 from public.oria_commerce_members m
         where m.business_id = p_business_id
           and m.user_id = p_user_id
           and m.status = 'active'
    ) then
        raise exception 'Commerce membership required' using errcode = '42501';
    end if;
    if p_limit is null or p_limit not between 1 and 100
       or p_offset is null or p_offset not between 0 and 100000 then
        raise exception 'Invalid customer pagination' using errcode = '22023';
    end if;
    if p_search is not null and char_length(btrim(p_search)) > 120 then
        raise exception 'Customer search is too long' using errcode = '22023';
    end if;
    if p_status is not null and p_status not in ('lead', 'customer', 'inactive', 'archived') then
        raise exception 'Invalid customer status filter' using errcode = '22023';
    end if;

    select coalesce(jsonb_agg(to_jsonb(q) order by q.updated_at desc, q.created_at desc), '[]'::jsonb)
      into v_result
      from (
        select
            c.id,
            c.business_id,
            c.display_name,
            c.company_name,
            c.notes,
            c.status,
            c.source_channel,
            c.created_by_user_id,
            c.created_at,
            c.updated_at,
            (select count(*)
               from public.oria_commerce_customer_identities i
              where i.business_id = c.business_id and i.customer_id = c.id) as identity_count,
            (select i.value_display
               from public.oria_commerce_customer_identities i
              where i.business_id = c.business_id
                and i.customer_id = c.id
                and i.identity_type = 'phone'
              order by i.is_primary desc, i.created_at desc
              limit 1) as primary_phone,
            (select i.value_display
               from public.oria_commerce_customer_identities i
              where i.business_id = c.business_id
                and i.customer_id = c.id
                and i.identity_type = 'email'
              order by i.is_primary desc, i.created_at desc
              limit 1) as primary_email,
            (select max(a.occurred_at)
               from public.oria_commerce_customer_activities a
              where a.business_id = c.business_id and a.customer_id = c.id) as last_activity_at
        from public.oria_commerce_customers c
        where c.business_id = p_business_id
          and (p_status is null or c.status = p_status)
          and (
              nullif(btrim(coalesce(p_search, '')), '') is null
              or strpos(lower(c.display_name), lower(btrim(p_search))) > 0
              or strpos(lower(coalesce(c.company_name, '')), lower(btrim(p_search))) > 0
              or strpos(lower(coalesce(c.notes, '')), lower(btrim(p_search))) > 0
              or exists (
                  select 1 from public.oria_commerce_customer_identities i
                   where i.business_id = c.business_id
                     and i.customer_id = c.id
                     and strpos(lower(i.value_normalized), lower(btrim(p_search))) > 0
              )
          )
        order by c.updated_at desc, c.created_at desc
        limit p_limit offset p_offset
      ) q;
    return v_result;
end;
$function$;

create or replace function public.oria_commerce_customer_identity_update_v1(
    p_user_id uuid,
    p_business_id uuid,
    p_customer_id uuid,
    p_identity_id uuid,
    p_channel text,
    p_identity_type text,
    p_value text,
    p_is_primary boolean
) returns jsonb
language plpgsql
security definer
set search_path = pg_catalog, public
as $function$
declare
    v_business public.oria_commerce_businesses%rowtype;
    v_customer public.oria_commerce_customers%rowtype;
    v_identity public.oria_commerce_customer_identities%rowtype;
    v_role text;
    v_display text;
    v_normalized text;
begin
    select * into v_business
      from public.oria_commerce_businesses b
     where b.id = p_business_id
     for update;
    if not found then raise exception 'Commerce business not found' using errcode = 'P0002'; end if;
    if v_business.archived_at is not null then
        raise exception 'Archived business is read only' using errcode = '55000';
    end if;

    select m.role into v_role
      from public.oria_commerce_members m
     where m.business_id = p_business_id
       and m.user_id = p_user_id
       and m.status = 'active'
     for update;
    if not found or v_role not in ('owner', 'admin', 'operator') then
        raise exception 'Commerce write membership required' using errcode = '42501';
    end if;

    select * into v_customer
      from public.oria_commerce_customers c
     where c.id = p_customer_id and c.business_id = p_business_id
     for update;
    if not found then raise exception 'Commerce customer not found' using errcode = 'P0002'; end if;
    if v_customer.status = 'archived' then
        raise exception 'Archived customer is read only' using errcode = '55000';
    end if;

    select * into v_identity
      from public.oria_commerce_customer_identities i
     where i.id = p_identity_id
       and i.business_id = p_business_id
       and i.customer_id = p_customer_id
     for update;
    if not found then raise exception 'Customer identity not found' using errcode = 'P0002'; end if;

    if p_channel is null or p_channel not in
       ('manual', 'web', 'whatsapp', 'instagram', 'tiktok', 'phone', 'email', 'in_person', 'other') then
        raise exception 'Invalid identity channel' using errcode = '22023';
    end if;
    if p_identity_type is null or p_identity_type not in ('email', 'phone', 'handle', 'external_id') then
        raise exception 'Invalid identity type' using errcode = '22023';
    end if;

    v_display := btrim(coalesce(p_value, ''));
    if char_length(v_display) not between 1 and 320 then
        raise exception 'Invalid identity value' using errcode = '22023';
    end if;
    v_normalized := case
        when p_identity_type in ('email', 'handle') then lower(v_display)
        else v_display
    end;
    if p_identity_type = 'email' and v_normalized !~ '^[^[:space:]@]+@[^[:space:]@]+[.][^[:space:]@]+$' then
        raise exception 'Invalid identity email' using errcode = '22023';
    end if;
    if p_identity_type = 'phone' and v_normalized !~ '^[+][1-9][0-9]{7,14}$' then
        raise exception 'Invalid identity phone' using errcode = '22023';
    end if;

    if coalesce(p_is_primary, false) then
        update public.oria_commerce_customer_identities
           set is_primary = false, updated_at = now()
         where business_id = p_business_id
           and customer_id = p_customer_id
           and identity_type = p_identity_type
           and is_primary = true
           and id <> p_identity_id;
    end if;

    update public.oria_commerce_customer_identities
       set channel = p_channel,
           identity_type = p_identity_type,
           value_display = v_display,
           value_normalized = v_normalized,
           is_primary = coalesce(p_is_primary, false),
           updated_at = now()
     where id = p_identity_id
       and business_id = p_business_id
       and customer_id = p_customer_id
     returning * into v_identity;

    insert into public.oria_commerce_customer_activities
        (business_id, customer_id, activity_type, channel, direction, subject, content, created_by_user_id)
    values (
        p_business_id, p_customer_id, 'other', v_identity.channel, 'internal',
        'Coordonnée client mise à jour',
        'Une coordonnée de type ' || v_identity.identity_type || ' a été modifiée.',
        p_user_id
    );

    return to_jsonb(v_identity);
end;
$function$;

create or replace function public.oria_commerce_customer_identity_delete_v1(
    p_user_id uuid,
    p_business_id uuid,
    p_customer_id uuid,
    p_identity_id uuid
) returns jsonb
language plpgsql
security definer
set search_path = pg_catalog, public
as $function$
declare
    v_business public.oria_commerce_businesses%rowtype;
    v_customer public.oria_commerce_customers%rowtype;
    v_identity public.oria_commerce_customer_identities%rowtype;
    v_role text;
begin
    select * into v_business
      from public.oria_commerce_businesses b
     where b.id = p_business_id
     for update;
    if not found then raise exception 'Commerce business not found' using errcode = 'P0002'; end if;
    if v_business.archived_at is not null then
        raise exception 'Archived business is read only' using errcode = '55000';
    end if;

    select m.role into v_role
      from public.oria_commerce_members m
     where m.business_id = p_business_id
       and m.user_id = p_user_id
       and m.status = 'active'
     for update;
    if not found or v_role not in ('owner', 'admin', 'operator') then
        raise exception 'Commerce write membership required' using errcode = '42501';
    end if;

    select * into v_customer
      from public.oria_commerce_customers c
     where c.id = p_customer_id and c.business_id = p_business_id
     for update;
    if not found then raise exception 'Commerce customer not found' using errcode = 'P0002'; end if;
    if v_customer.status = 'archived' then
        raise exception 'Archived customer is read only' using errcode = '55000';
    end if;

    delete from public.oria_commerce_customer_identities i
     where i.id = p_identity_id
       and i.business_id = p_business_id
       and i.customer_id = p_customer_id
     returning * into v_identity;
    if not found then raise exception 'Customer identity not found' using errcode = 'P0002'; end if;

    insert into public.oria_commerce_customer_activities
        (business_id, customer_id, activity_type, channel, direction, subject, content, created_by_user_id)
    values (
        p_business_id, p_customer_id, 'other', v_identity.channel, 'internal',
        'Coordonnée client supprimée',
        'Une coordonnée de type ' || v_identity.identity_type || ' a été supprimée.',
        p_user_id
    );

    return jsonb_build_object(
        'id', v_identity.id,
        'channel', v_identity.channel,
        'identity_type', v_identity.identity_type,
        'deleted', true
    );
end;
$function$;

revoke all on function public.oria_commerce_activity_update_v1(uuid,uuid,text,text,text,text,text,text) from public, anon, authenticated;
revoke all on function public.oria_commerce_customer_identity_update_v1(uuid,uuid,uuid,uuid,text,text,text,boolean) from public, anon, authenticated;
revoke all on function public.oria_commerce_customer_identity_delete_v1(uuid,uuid,uuid,uuid) from public, anon, authenticated;

grant execute on function public.oria_commerce_activity_update_v1(uuid,uuid,text,text,text,text,text,text) to service_role;
grant execute on function public.oria_commerce_customer_identity_update_v1(uuid,uuid,uuid,uuid,text,text,text,boolean) to service_role;
grant execute on function public.oria_commerce_customer_identity_delete_v1(uuid,uuid,uuid,uuid) to service_role;

comment on function public.oria_commerce_activity_update_v1(uuid,uuid,text,text,text,text,text,text)
    is 'Updates an ORIA Activity profile through the active owner/admin membership, preserving business_id compatibility.';
comment on function public.oria_commerce_customer_list_v1(uuid,uuid,text,text,integer,integer)
    is 'Tenant-scoped CRM list including safe primary contact hints and notes for editable CRM grid.';
comment on function public.oria_commerce_customer_identity_update_v1(uuid,uuid,uuid,uuid,text,text,text,boolean)
    is 'Updates one channel-scoped customer identity and records a metadata-only timeline entry.';
comment on function public.oria_commerce_customer_identity_delete_v1(uuid,uuid,uuid,uuid)
    is 'Deletes one channel-scoped customer identity and records a metadata-only timeline entry.';

commit;
