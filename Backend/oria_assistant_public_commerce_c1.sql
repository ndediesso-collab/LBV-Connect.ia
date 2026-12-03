-- ORIA Assistant public + Commerce C1
-- Migration additive: link each public assistant to its merchant's Commerce business.
-- Existing Assistant requests remain the unique request records. The link table only
-- associates a request to its CRM customer; it does not duplicate request content.
-- Apply after C1, C2, and the Assistant request schema/RPC migrations.

begin;

alter table public.oria_assistants
    add column if not exists commerce_business_id uuid;

do $block$
begin
    if not exists (
        select 1 from pg_catalog.pg_constraint
         where conname = 'oria_assistants_commerce_business_owner_fk'
           and conrelid = 'public.oria_assistants'::regclass
    ) then
        alter table public.oria_assistants
            add constraint oria_assistants_commerce_business_owner_fk
            foreign key (commerce_business_id, owner_user_id)
            references public.oria_commerce_businesses(id, owner_user_id)
            on delete restrict;
    end if;
end;
$block$;

create index if not exists oria_assistants_commerce_business_idx
    on public.oria_assistants (commerce_business_id)
    where commerce_business_id is not null;

create table if not exists public.oria_commerce_assistant_request_links (
    request_id uuid primary key references public.oria_assistant_requests(id) on delete cascade,
    owner_user_id uuid not null references auth.users(id) on delete restrict,
    assistant_id uuid not null references public.oria_assistants(id) on delete restrict,
    conversation_id uuid not null references public.oria_assistant_conversations(id) on delete restrict,
    business_id uuid not null,
    customer_id uuid not null,
    created_at timestamptz not null default now(),
    constraint oria_commerce_assistant_request_links_business_owner_fk
        foreign key (business_id, owner_user_id)
        references public.oria_commerce_businesses(id, owner_user_id) on delete restrict,
    constraint oria_commerce_assistant_request_links_customer_fk
        foreign key (customer_id, business_id)
        references public.oria_commerce_customers(id, business_id) on delete restrict
);

create index if not exists oria_commerce_assistant_request_links_business_created_idx
    on public.oria_commerce_assistant_request_links (business_id, created_at desc);

alter table public.oria_commerce_assistant_request_links enable row level security;
revoke all on table public.oria_commerce_assistant_request_links
    from public, anon, authenticated, service_role;

create or replace function public.oria_commerce_assistant_request_upsert_v1(
    p_user_id uuid,
    p_assistant_id uuid,
    p_business_id uuid,
    p_request_id uuid
) returns jsonb
language plpgsql
security definer
set search_path = pg_catalog, public
as $function$
declare
    v_assistant public.oria_assistants%rowtype;
    v_business public.oria_commerce_businesses%rowtype;
    v_request public.oria_assistant_requests%rowtype;
    v_link public.oria_commerce_assistant_request_links%rowtype;
    v_customer public.oria_commerce_customers%rowtype;
    v_customer_id uuid;
    v_phone text;
    v_phone_raw text;
    v_phone_digits text;
    v_calling_code text;
    v_email text;
    v_activity_content text;
begin
    if p_user_id is null or p_assistant_id is null or p_business_id is null or p_request_id is null then
        raise exception 'Missing assistant Commerce link parameters' using errcode = '22023';
    end if;

    -- Serialize retries of the same request before checking whether it is linked.
    perform pg_advisory_xact_lock(hashtext(p_request_id::text), hashtext('oria-assistant-commerce-request'));

    select * into v_assistant
      from public.oria_assistants a
     where a.id = p_assistant_id
       and a.owner_user_id = p_user_id
       and a.commerce_business_id = p_business_id
     for update;
    if not found then
        raise exception 'Assistant Commerce business link mismatch' using errcode = '42501';
    end if;

    select * into v_business
      from public.oria_commerce_businesses b
     where b.id = p_business_id
       and b.owner_user_id = p_user_id
     for update;
    if not found then raise exception 'Commerce business not found for assistant owner' using errcode = '42501'; end if;
    if v_business.archived_at is not null then
        raise exception 'Archived Commerce business is read only' using errcode = '55000';
    end if;

    select * into v_request
      from public.oria_assistant_requests r
     where r.id = p_request_id
       and r.owner_user_id = p_user_id
       and r.assistant_id = p_assistant_id
     for update;
    if not found then raise exception 'Assistant request not found' using errcode = 'P0002'; end if;

    select * into v_link
      from public.oria_commerce_assistant_request_links l
     where l.request_id = p_request_id;
    if found then
        if v_link.business_id <> p_business_id or v_link.assistant_id <> p_assistant_id
           or v_link.owner_user_id <> p_user_id then
            raise exception 'Assistant request is already linked to another Commerce business' using errcode = '42501';
        end if;
        select * into v_customer
          from public.oria_commerce_customers c
         where c.id = v_link.customer_id and c.business_id = v_link.business_id;
        return jsonb_build_object(
            'linked', true, 'already_linked', true,
            'request_id', p_request_id, 'business_id', p_business_id,
            'customer', to_jsonb(v_customer)
        );
    end if;

    -- Accept international format directly. For national-format entries,
    -- normalize using the Commerce business country rather than creating
    -- duplicate CRM contacts under different channel labels.
    v_phone_raw := btrim(coalesce(v_request.customer_phone, ''));
    v_phone_digits := regexp_replace(v_phone_raw, '[^0-9]', '', 'g');
    if left(v_phone_raw, 1) = '+' then
        v_phone := '+' || v_phone_digits;
    elsif left(v_phone_digits, 2) = '00' then
        v_phone := '+' || substring(v_phone_digits from 3);
    else
        v_calling_code := case upper(v_business.country_code)
            when 'GA' then '241'
            when 'CM' then '237'
            when 'CG' then '242'
            when 'CD' then '243'
            when 'GQ' then '240'
            when 'CF' then '236'
            when 'TD' then '235'
            when 'AO' then '244'
            when 'BJ' then '229'
            when 'BF' then '226'
            when 'CI' then '225'
            when 'NE' then '227'
            when 'SN' then '221'
            when 'TG' then '228'
            when 'ML' then '223'
            when 'GH' then '233'
            when 'NG' then '234'
            when 'KE' then '254'
            when 'ZA' then '27'
            when 'FR' then '33'
            when 'US' then '1'
            when 'GB' then '44'
            else null
        end;
        if v_calling_code is null then
            raise exception 'Commerce business country calling code is not supported for local phone normalization' using errcode = '22023';
        end if;
        if left(v_phone_digits, length(v_calling_code)) = v_calling_code then
            v_phone := '+' || v_phone_digits;
        else
            if left(v_phone_digits, 1) = '0' then
                v_phone_digits := substring(v_phone_digits from 2);
            end if;
            v_phone := '+' || v_calling_code || v_phone_digits;
        end if;
    end if;
    if v_phone !~ '^[+][1-9][0-9]{7,14}$' then
        raise exception 'Assistant request phone is invalid after country normalization' using errcode = '22023';
    end if;

    perform pg_advisory_xact_lock(hashtext(p_business_id::text), hashtext(v_phone));

    -- Reuse a customer identity regardless of its original channel so a returning
    -- person is not duplicated when they contact this business through another channel.
    select i.customer_id into v_customer_id
      from public.oria_commerce_customer_identities i
     where i.business_id = p_business_id
       and i.identity_type = 'phone'
       and i.value_normalized = v_phone
     order by i.created_at asc
     limit 1
     for update;

    if v_customer_id is null then
        insert into public.oria_commerce_customers
            (business_id, display_name, source_channel, created_by_user_id)
        values
            (p_business_id, btrim(v_request.customer_name), 'web', p_user_id)
        returning id into v_customer_id;
    end if;

    -- Keep a web-channel identity as the trace of this public-shop contact.
    -- If a primary phone identity already exists from another channel, the web
    -- identity remains secondary.
    if not exists (
        select 1 from public.oria_commerce_customer_identities i
         where i.business_id = p_business_id
           and i.customer_id = v_customer_id
           and i.channel = 'web'
           and i.identity_type = 'phone'
           and i.value_normalized = v_phone
    ) then
        insert into public.oria_commerce_customer_identities
            (business_id, customer_id, channel, identity_type, value_display,
             value_normalized, is_primary, created_by_user_id)
        values
            (p_business_id, v_customer_id, 'web', 'phone', v_phone, v_phone,
             not exists (
                 select 1 from public.oria_commerce_customer_identities i
                  where i.business_id = p_business_id
                    and i.customer_id = v_customer_id
                    and i.identity_type = 'phone'
                    and i.is_primary = true
             ), p_user_id);
    end if;

    v_email := lower(btrim(coalesce(v_request.customer_email, '')));
    if v_email <> '' and v_email ~ '^[^[:space:]@]+@[^[:space:]@]+[.][^[:space:]@]+$'
       and not exists (
           select 1 from public.oria_commerce_customer_identities i
            where i.business_id = p_business_id and i.channel = 'web'
              and i.identity_type = 'email' and i.value_normalized = v_email
       ) then
        insert into public.oria_commerce_customer_identities
            (business_id, customer_id, channel, identity_type, value_display,
             value_normalized, is_primary, created_by_user_id)
        values
            (p_business_id, v_customer_id, 'web', 'email', v_email, v_email, false, p_user_id);
    end if;

    v_activity_content :=
        left(coalesce(v_request.summary, ''), 3500)
        || case
            when v_request.customer_details is not null
                 and v_request.customer_details <> '{}'::jsonb
            then E'\n\nInformations complémentaires : ' || left(v_request.customer_details::text, 1800)
            else ''
           end;

    insert into public.oria_commerce_customer_activities
        (business_id, customer_id, activity_type, channel, direction,
         subject, content, created_by_user_id)
    values
        (p_business_id, v_customer_id, 'request', 'web', 'inbound',
         left(coalesce(v_request.request_type, 'Demande reçue via assistant'), 180),
         left(v_activity_content, 6000), p_user_id);

    insert into public.oria_commerce_assistant_request_links
        (request_id, owner_user_id, assistant_id, conversation_id, business_id, customer_id)
    values
        (p_request_id, p_user_id, p_assistant_id, v_request.conversation_id, p_business_id, v_customer_id)
    returning * into v_link;

    select * into v_customer
      from public.oria_commerce_customers c
     where c.id = v_customer_id and c.business_id = p_business_id;

    return jsonb_build_object(
        'linked', true, 'already_linked', false,
        'request_id', p_request_id, 'business_id', p_business_id,
        'customer', to_jsonb(v_customer)
    );
end;
$function$;

create or replace function public.oria_commerce_assistant_requests_list_v1(
    p_user_id uuid,
    p_business_id uuid,
    p_status text default null,
    p_limit integer default 25,
    p_offset integer default 0,
    p_search text default null,
    p_assistant_id uuid default null
) returns jsonb
language plpgsql
security definer
set search_path = pg_catalog, public
as $function$
declare
    v_role text;
    v_result jsonb;
begin
    select m.role into v_role
      from public.oria_commerce_members m
     where m.business_id = p_business_id
       and m.user_id = p_user_id
       and m.status = 'active';
    if not found or v_role not in ('owner', 'admin', 'operator', 'reader') then
        raise exception 'Commerce membership required' using errcode = '42501';
    end if;
    if p_limit is null or p_limit not between 1 and 100
       or p_offset is null or p_offset not between 0 and 100000 then
        raise exception 'Invalid assistant request pagination' using errcode = '22023';
    end if;
    if p_status is not null and p_status not in ('pending', 'new', 'in_progress', 'treated', 'cancelled') then
        raise exception 'Invalid assistant request status' using errcode = '22023';
    end if;
    if p_search is not null and char_length(btrim(p_search)) > 120 then
        raise exception 'Assistant request search is too long' using errcode = '22023';
    end if;

    select coalesce(jsonb_agg(
        to_jsonb(q) order by q.created_at desc, q.id desc
    ), '[]'::jsonb)
      into v_result
      from (
        select r.*,
               a.name as assistant_name,
               c.id as commerce_customer_id,
               c.display_name as commerce_customer_name,
               l.merchant_validated_at,
               l.merchant_validated_by_user_id
          from public.oria_assistant_requests r
          join public.oria_commerce_assistant_request_links l on l.request_id = r.id
          join public.oria_assistants a on a.id = l.assistant_id
          join public.oria_commerce_customers c
            on c.id = l.customer_id and c.business_id = l.business_id
         where l.business_id = p_business_id
           and (p_assistant_id is null or l.assistant_id = p_assistant_id)
           and (
               nullif(btrim(p_search), '') is null
               or position(lower(btrim(p_search)) in lower(coalesce(r.customer_name, ''))) > 0
               or position(lower(btrim(p_search)) in lower(coalesce(r.customer_phone, ''))) > 0
               or position(lower(btrim(p_search)) in lower(coalesce(r.customer_email, ''))) > 0
               or position(lower(btrim(p_search)) in lower(coalesce(r.request_type, ''))) > 0
               or position(lower(btrim(p_search)) in lower(coalesce(r.summary, ''))) > 0
               or position(lower(btrim(p_search)) in lower(coalesce(r.access_code, ''))) > 0
           )
           and (
               p_status is null
               or (p_status = 'pending' and r.status in ('new', 'in_progress'))
               or (p_status <> 'pending' and r.status = p_status)
           )
         order by r.created_at desc, r.id desc
         limit p_limit offset p_offset
      ) q;
    return v_result;
end;
$function$;

revoke all on function public.oria_commerce_assistant_request_upsert_v1(uuid,uuid,uuid,uuid)
    from public, anon, authenticated;
revoke all on function public.oria_commerce_assistant_requests_list_v1(uuid,uuid,text,integer,integer,text,uuid)
    from public, anon, authenticated;

grant execute on function public.oria_commerce_assistant_request_upsert_v1(uuid,uuid,uuid,uuid)
    to service_role;
grant execute on function public.oria_commerce_assistant_requests_list_v1(uuid,uuid,text,integer,integer,text,uuid)
    to service_role;

comment on column public.oria_assistants.commerce_business_id is
    'Optional ORIA Commerce business that receives this assistant public shop requests.';
comment on table public.oria_commerce_assistant_request_links is
    'One-to-one links from the existing Assistant request record to the Commerce CRM customer; does not duplicate the request.';

commit;
 then
        raise exception 'Assistant request phone is invalid after country normalization' using errcode = '22023';
    end if;

    perform pg_advisory_xact_lock(hashtext(p_business_id::text), hashtext(v_phone));

    -- Reuse an existing customer regardless of its original channel. This
    -- keeps one CRM person per business when the same phone arrives from web,
    -- WhatsApp, manual entry or another source.
    select i.customer_id into v_customer_id
      from public.oria_commerce_customer_identities i
     where i.business_id = p_business_id
       and i.identity_type = 'phone'
       and i.value_normalized = v_phone
     order by i.created_at asc
     limit 1
     for update;

    if v_customer_id is null then
        insert into public.oria_commerce_customers
            (business_id, display_name, source_channel, created_by_user_id)
        values
            (p_business_id, btrim(v_request.customer_name), 'web', p_user_id)
        returning id into v_customer_id;
    end if;

    -- Keep a web-channel identity as the trace of the public-shop contact,
    -- without duplicating an already stored matching web identity.
    if not exists (
        select 1 from public.oria_commerce_customer_identities i
         where i.business_id = p_business_id
           and i.customer_id = v_customer_id
           and i.channel = 'web'
           and i.identity_type = 'phone'
           and i.value_normalized = v_phone
    ) then
        insert into public.oria_commerce_customer_identities
            (business_id, customer_id, channel, identity_type, value_display,
             value_normalized, is_primary, created_by_user_id)
        values
            (p_business_id, v_customer_id, 'web', 'phone', v_phone, v_phone,
             not exists (
                 select 1 from public.oria_commerce_customer_identities i
                  where i.business_id = p_business_id
                    and i.customer_id = v_customer_id
                    and i.identity_type = 'phone'
                    and i.is_primary = true
             ), p_user_id);
    end if;

    -- Preserve the first web identity as the customer key. Add an email only when
    -- it is not already assigned to another Commerce customer in this business.
    v_email := lower(btrim(coalesce(v_request.customer_email, '')));
    if v_email <> '' and v_email ~ '^[^[:space:]@]+@[^[:space:]@]+[.][^[:space:]@]+$'
       and not exists (
           select 1 from public.oria_commerce_customer_identities i
            where i.business_id = p_business_id and i.channel = 'web'
              and i.identity_type = 'email' and i.value_normalized = v_email
       ) then
        insert into public.oria_commerce_customer_identities
            (business_id, customer_id, channel, identity_type, value_display,
             value_normalized, is_primary, created_by_user_id)
        values
            (p_business_id, v_customer_id, 'web', 'email', v_email, v_email, false, p_user_id);
    end if;

    v_activity_content :=
        left(coalesce(v_request.summary, ''), 3500)
        || case
            when v_request.customer_details is not null
                 and v_request.customer_details <> '{}'::jsonb
            then E'\n\nInformations complémentaires : ' || left(v_request.customer_details::text, 1800)
            else ''
           end;

    insert into public.oria_commerce_customer_activities
        (business_id, customer_id, activity_type, channel, direction,
         subject, content, created_by_user_id)
    values
        (p_business_id, v_customer_id, 'request', 'web', 'inbound',
         left(coalesce(v_request.request_type, 'Demande reçue via assistant'), 180),
         left(v_activity_content, 6000), p_user_id);

    insert into public.oria_commerce_assistant_request_links
        (request_id, owner_user_id, assistant_id, conversation_id, business_id, customer_id)
    values
        (p_request_id, p_user_id, p_assistant_id, v_request.conversation_id, p_business_id, v_customer_id)
    returning * into v_link;

    select * into v_customer
      from public.oria_commerce_customers c
     where c.id = v_customer_id and c.business_id = p_business_id;

    return jsonb_build_object(
        'linked', true, 'already_linked', false,
        'request_id', p_request_id, 'business_id', p_business_id,
        'customer', to_jsonb(v_customer)
    );
end;
$function$;

create or replace function public.oria_commerce_assistant_requests_list_v1(
    p_user_id uuid,
    p_business_id uuid,
    p_status text default null,
    p_limit integer default 25,
    p_offset integer default 0
) returns jsonb
language plpgsql
security definer
set search_path = pg_catalog, public
as $function$
declare
    v_role text;
    v_result jsonb;
begin
    select m.role into v_role
      from public.oria_commerce_members m
     where m.business_id = p_business_id
       and m.user_id = p_user_id
       and m.status = 'active';
    if not found or v_role not in ('owner', 'admin', 'operator', 'reader') then
        raise exception 'Commerce membership required' using errcode = '42501';
    end if;
    if p_limit is null or p_limit not between 1 and 100
       or p_offset is null or p_offset not between 0 and 100000 then
        raise exception 'Invalid assistant request pagination' using errcode = '22023';
    end if;
    if p_status is not null and p_status not in ('pending', 'new', 'in_progress', 'treated', 'cancelled') then
        raise exception 'Invalid assistant request status' using errcode = '22023';
    end if;

    select coalesce(jsonb_agg(
        to_jsonb(q) order by q.created_at desc, q.id desc
    ), '[]'::jsonb)
      into v_result
      from (
        select r.*,
               a.name as assistant_name,
               c.id as commerce_customer_id,
               c.display_name as commerce_customer_name
          from public.oria_assistant_requests r
          join public.oria_commerce_assistant_request_links l on l.request_id = r.id
          join public.oria_assistants a on a.id = l.assistant_id
          join public.oria_commerce_customers c
            on c.id = l.customer_id and c.business_id = l.business_id
         where l.business_id = p_business_id
           and (
               p_status is null
               or (p_status = 'pending' and r.status in ('new', 'in_progress'))
               or (p_status <> 'pending' and r.status = p_status)
           )
         order by r.created_at desc, r.id desc
         limit p_limit offset p_offset
      ) q;
    return v_result;
end;
$function$;

revoke all on function public.oria_commerce_assistant_request_upsert_v1(uuid,uuid,uuid,uuid)
    from public, anon, authenticated;
revoke all on function public.oria_commerce_assistant_requests_list_v1(uuid,uuid,text,integer,integer,text,uuid)
    from public, anon, authenticated;

grant execute on function public.oria_commerce_assistant_request_upsert_v1(uuid,uuid,uuid,uuid)
    to service_role;
grant execute on function public.oria_commerce_assistant_requests_list_v1(uuid,uuid,text,integer,integer,text,uuid)
    to service_role;

comment on column public.oria_assistants.commerce_business_id is
    'Optional ORIA Commerce business that receives this assistant public shop requests.';
comment on table public.oria_commerce_assistant_request_links is
    'One-to-one links from the existing Assistant request record to the Commerce CRM customer; does not duplicate the request.';

commit;
 then
        raise exception 'Assistant request phone is invalid after country normalization' using errcode = '22023';
    end if;

    perform pg_advisory_xact_lock(hashtext(p_business_id::text), hashtext(v_phone));

    -- Reuse a customer identity regardless of its original channel so the same
    -- person does not get duplicated when they return via another channel.
    select i.customer_id into v_customer_id
      from public.oria_commerce_customer_identities i
     where i.business_id = p_business_id
       and i.identity_type = 'phone'
       and i.value_normalized = v_phone
     order by i.created_at asc
     limit 1
     for update;

    if v_customer_id is null then
        insert into public.oria_commerce_customers
            (business_id, display_name, source_channel, created_by_user_id)
        values
            (p_business_id, btrim(v_request.customer_name), 'web', p_user_id)
        returning id into v_customer_id;
    end if;

    -- Keep a web-channel identity as the trace of the public-shop contact.
    -- If this customer already has a primary phone identity from another
    -- channel, the new web identity remains secondary.
    if not exists (
        select 1 from public.oria_commerce_customer_identities i
         where i.business_id = p_business_id
           and i.customer_id = v_customer_id
           and i.channel = 'web'
           and i.identity_type = 'phone'
           and i.value_normalized = v_phone
    ) then
        insert into public.oria_commerce_customer_identities
            (business_id, customer_id, channel, identity_type, value_display,
             value_normalized, is_primary, created_by_user_id)
        values
            (p_business_id, v_customer_id, 'web', 'phone', v_phone, v_phone,
             not exists (
                 select 1 from public.oria_commerce_customer_identities i
                  where i.business_id = p_business_id
                    and i.customer_id = v_customer_id
                    and i.identity_type = 'phone'
                    and i.is_primary = true
             ), p_user_id);
    end if;

    -- Preserve the first web identity as the customer key. Add an email only when
    -- it is not already assigned to another Commerce customer in this business.
    v_email := lower(btrim(coalesce(v_request.customer_email, '')));
    if v_email <> '' and v_email ~ '^[^[:space:]@]+@[^[:space:]@]+[.][^[:space:]@]+$'
       and not exists (
           select 1 from public.oria_commerce_customer_identities i
            where i.business_id = p_business_id and i.channel = 'web'
              and i.identity_type = 'email' and i.value_normalized = v_email
       ) then
        insert into public.oria_commerce_customer_identities
            (business_id, customer_id, channel, identity_type, value_display,
             value_normalized, is_primary, created_by_user_id)
        values
            (p_business_id, v_customer_id, 'web', 'email', v_email, v_email, false, p_user_id);
    end if;

    v_activity_content :=
        left(coalesce(v_request.summary, ''), 3500)
        || case
            when v_request.customer_details is not null
                 and v_request.customer_details <> '{}'::jsonb
            then E'\n\nInformations complémentaires : ' || left(v_request.customer_details::text, 1800)
            else ''
           end;

    insert into public.oria_commerce_customer_activities
        (business_id, customer_id, activity_type, channel, direction,
         subject, content, created_by_user_id)
    values
        (p_business_id, v_customer_id, 'request', 'web', 'inbound',
         left(coalesce(v_request.request_type, 'Demande reçue via assistant'), 180),
         left(v_activity_content, 6000), p_user_id);

    insert into public.oria_commerce_assistant_request_links
        (request_id, owner_user_id, assistant_id, conversation_id, business_id, customer_id)
    values
        (p_request_id, p_user_id, p_assistant_id, v_request.conversation_id, p_business_id, v_customer_id)
    returning * into v_link;

    select * into v_customer
      from public.oria_commerce_customers c
     where c.id = v_customer_id and c.business_id = p_business_id;

    return jsonb_build_object(
        'linked', true, 'already_linked', false,
        'request_id', p_request_id, 'business_id', p_business_id,
        'customer', to_jsonb(v_customer)
    );
end;
$function$;

create or replace function public.oria_commerce_assistant_requests_list_v1(
    p_user_id uuid,
    p_business_id uuid,
    p_status text default null,
    p_limit integer default 25,
    p_offset integer default 0,
    p_search text default null,
    p_assistant_id uuid default null
) returns jsonb
language plpgsql
security definer
set search_path = pg_catalog, public
as $function$
declare
    v_role text;
    v_result jsonb;
begin
    select m.role into v_role
      from public.oria_commerce_members m
     where m.business_id = p_business_id
       and m.user_id = p_user_id
       and m.status = 'active';
    if not found or v_role not in ('owner', 'admin', 'operator', 'reader') then
        raise exception 'Commerce membership required' using errcode = '42501';
    end if;
    if p_limit is null or p_limit not between 1 and 100
       or p_offset is null or p_offset not between 0 and 100000 then
        raise exception 'Invalid assistant request pagination' using errcode = '22023';
    end if;
    if p_status is not null and p_status not in ('pending', 'new', 'in_progress', 'treated', 'cancelled') then
        raise exception 'Invalid assistant request status' using errcode = '22023';
    end if;
    if p_search is not null and char_length(btrim(p_search)) > 120 then
        raise exception 'Assistant request search is too long' using errcode = '22023';
    end if;

    select coalesce(jsonb_agg(
        to_jsonb(q) order by q.created_at desc, q.id desc
    ), '[]'::jsonb)
      into v_result
      from (
        select r.*,
               a.name as assistant_name,
               c.id as commerce_customer_id,
               c.display_name as commerce_customer_name,
               l.merchant_validated_at,
               l.merchant_validated_by_user_id
          from public.oria_assistant_requests r
          join public.oria_commerce_assistant_request_links l on l.request_id = r.id
          join public.oria_assistants a on a.id = l.assistant_id
          join public.oria_commerce_customers c
            on c.id = l.customer_id and c.business_id = l.business_id
         where l.business_id = p_business_id
           and (p_assistant_id is null or l.assistant_id = p_assistant_id)
           and (
               nullif(btrim(p_search), '') is null
               or position(lower(btrim(p_search)) in lower(coalesce(r.customer_name, ''))) > 0
               or position(lower(btrim(p_search)) in lower(coalesce(r.customer_phone, ''))) > 0
               or position(lower(btrim(p_search)) in lower(coalesce(r.customer_email, ''))) > 0
               or position(lower(btrim(p_search)) in lower(coalesce(r.request_type, ''))) > 0
               or position(lower(btrim(p_search)) in lower(coalesce(r.summary, ''))) > 0
               or position(lower(btrim(p_search)) in lower(coalesce(r.access_code, ''))) > 0
           )
           and (
               p_status is null
               or (p_status = 'pending' and r.status in ('new', 'in_progress'))
               or (p_status <> 'pending' and r.status = p_status)
           )
         order by r.created_at desc, r.id desc
         limit p_limit offset p_offset
      ) q;
    return v_result;
end;
$function$;

revoke all on function public.oria_commerce_assistant_request_upsert_v1(uuid,uuid,uuid,uuid)
    from public, anon, authenticated;
revoke all on function public.oria_commerce_assistant_requests_list_v1(uuid,uuid,text,integer,integer,text,uuid)
    from public, anon, authenticated;

grant execute on function public.oria_commerce_assistant_request_upsert_v1(uuid,uuid,uuid,uuid)
    to service_role;
grant execute on function public.oria_commerce_assistant_requests_list_v1(uuid,uuid,text,integer,integer,text,uuid)
    to service_role;

comment on column public.oria_assistants.commerce_business_id is
    'Optional ORIA Commerce business that receives this assistant public shop requests.';
comment on table public.oria_commerce_assistant_request_links is
    'One-to-one links from the existing Assistant request record to the Commerce CRM customer; does not duplicate the request.';

commit;
 then
        raise exception 'Assistant request phone is invalid after country normalization' using errcode = '22023';
    end if;

    perform pg_advisory_xact_lock(hashtext(p_business_id::text), hashtext(v_phone));

    -- Reuse an existing customer regardless of its original channel. This
    -- keeps one CRM person per business when the same phone arrives from web,
    -- WhatsApp, manual entry or another source.
    select i.customer_id into v_customer_id
      from public.oria_commerce_customer_identities i
     where i.business_id = p_business_id
       and i.identity_type = 'phone'
       and i.value_normalized = v_phone
     order by i.created_at asc
     limit 1
     for update;

    if v_customer_id is null then
        insert into public.oria_commerce_customers
            (business_id, display_name, source_channel, created_by_user_id)
        values
            (p_business_id, btrim(v_request.customer_name), 'web', p_user_id)
        returning id into v_customer_id;
    end if;

    -- Keep a web-channel identity as the trace of the public-shop contact,
    -- without duplicating an already stored matching web identity.
    if not exists (
        select 1 from public.oria_commerce_customer_identities i
         where i.business_id = p_business_id
           and i.customer_id = v_customer_id
           and i.channel = 'web'
           and i.identity_type = 'phone'
           and i.value_normalized = v_phone
    ) then
        insert into public.oria_commerce_customer_identities
            (business_id, customer_id, channel, identity_type, value_display,
             value_normalized, is_primary, created_by_user_id)
        values
            (p_business_id, v_customer_id, 'web', 'phone', v_phone, v_phone,
             not exists (
                 select 1 from public.oria_commerce_customer_identities i
                  where i.business_id = p_business_id
                    and i.customer_id = v_customer_id
                    and i.identity_type = 'phone'
                    and i.is_primary = true
             ), p_user_id);
    end if;

    -- Preserve the first web identity as the customer key. Add an email only when
    -- it is not already assigned to another Commerce customer in this business.
    v_email := lower(btrim(coalesce(v_request.customer_email, '')));
    if v_email <> '' and v_email ~ '^[^[:space:]@]+@[^[:space:]@]+[.][^[:space:]@]+$'
       and not exists (
           select 1 from public.oria_commerce_customer_identities i
            where i.business_id = p_business_id and i.channel = 'web'
              and i.identity_type = 'email' and i.value_normalized = v_email
       ) then
        insert into public.oria_commerce_customer_identities
            (business_id, customer_id, channel, identity_type, value_display,
             value_normalized, is_primary, created_by_user_id)
        values
            (p_business_id, v_customer_id, 'web', 'email', v_email, v_email, false, p_user_id);
    end if;

    v_activity_content :=
        left(coalesce(v_request.summary, ''), 3500)
        || case
            when v_request.customer_details is not null
                 and v_request.customer_details <> '{}'::jsonb
            then E'\n\nInformations complémentaires : ' || left(v_request.customer_details::text, 1800)
            else ''
           end;

    insert into public.oria_commerce_customer_activities
        (business_id, customer_id, activity_type, channel, direction,
         subject, content, created_by_user_id)
    values
        (p_business_id, v_customer_id, 'request', 'web', 'inbound',
         left(coalesce(v_request.request_type, 'Demande reçue via assistant'), 180),
         left(v_activity_content, 6000), p_user_id);

    insert into public.oria_commerce_assistant_request_links
        (request_id, owner_user_id, assistant_id, conversation_id, business_id, customer_id)
    values
        (p_request_id, p_user_id, p_assistant_id, v_request.conversation_id, p_business_id, v_customer_id)
    returning * into v_link;

    select * into v_customer
      from public.oria_commerce_customers c
     where c.id = v_customer_id and c.business_id = p_business_id;

    return jsonb_build_object(
        'linked', true, 'already_linked', false,
        'request_id', p_request_id, 'business_id', p_business_id,
        'customer', to_jsonb(v_customer)
    );
end;
$function$;

create or replace function public.oria_commerce_assistant_requests_list_v1(
    p_user_id uuid,
    p_business_id uuid,
    p_status text default null,
    p_limit integer default 25,
    p_offset integer default 0
) returns jsonb
language plpgsql
security definer
set search_path = pg_catalog, public
as $function$
declare
    v_role text;
    v_result jsonb;
begin
    select m.role into v_role
      from public.oria_commerce_members m
     where m.business_id = p_business_id
       and m.user_id = p_user_id
       and m.status = 'active';
    if not found or v_role not in ('owner', 'admin', 'operator', 'reader') then
        raise exception 'Commerce membership required' using errcode = '42501';
    end if;
    if p_limit is null or p_limit not between 1 and 100
       or p_offset is null or p_offset not between 0 and 100000 then
        raise exception 'Invalid assistant request pagination' using errcode = '22023';
    end if;
    if p_status is not null and p_status not in ('pending', 'new', 'in_progress', 'treated', 'cancelled') then
        raise exception 'Invalid assistant request status' using errcode = '22023';
    end if;

    select coalesce(jsonb_agg(
        to_jsonb(q) order by q.created_at desc, q.id desc
    ), '[]'::jsonb)
      into v_result
      from (
        select r.*,
               a.name as assistant_name,
               c.id as commerce_customer_id,
               c.display_name as commerce_customer_name
          from public.oria_assistant_requests r
          join public.oria_commerce_assistant_request_links l on l.request_id = r.id
          join public.oria_assistants a on a.id = l.assistant_id
          join public.oria_commerce_customers c
            on c.id = l.customer_id and c.business_id = l.business_id
         where l.business_id = p_business_id
           and (
               p_status is null
               or (p_status = 'pending' and r.status in ('new', 'in_progress'))
               or (p_status <> 'pending' and r.status = p_status)
           )
         order by r.created_at desc, r.id desc
         limit p_limit offset p_offset
      ) q;
    return v_result;
end;
$function$;

revoke all on function public.oria_commerce_assistant_request_upsert_v1(uuid,uuid,uuid,uuid)
    from public, anon, authenticated;
revoke all on function public.oria_commerce_assistant_requests_list_v1(uuid,uuid,text,integer,integer,text,uuid)
    from public, anon, authenticated;

grant execute on function public.oria_commerce_assistant_request_upsert_v1(uuid,uuid,uuid,uuid)
    to service_role;
grant execute on function public.oria_commerce_assistant_requests_list_v1(uuid,uuid,text,integer,integer,text,uuid)
    to service_role;

comment on column public.oria_assistants.commerce_business_id is
    'Optional ORIA Commerce business that receives this assistant public shop requests.';
comment on table public.oria_commerce_assistant_request_links is
    'One-to-one links from the existing Assistant request record to the Commerce CRM customer; does not duplicate the request.';

commit;
