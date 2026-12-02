-- ORIA Commerce C2 : CRM clients, identites de canal et historique.
-- Migration additive. A executer manuellement apres revue, jamais au demarrage.
begin;

create table public.oria_commerce_customers (
    id uuid primary key default gen_random_uuid(),
    business_id uuid not null references public.oria_commerce_businesses(id) on delete restrict,
    display_name text not null,
    company_name text,
    notes text,
    status text not null default 'lead' check (status in ('lead', 'customer', 'inactive', 'archived')),
    source_channel text not null default 'manual' check (
        source_channel in ('manual', 'web', 'whatsapp', 'instagram', 'tiktok', 'phone', 'email', 'in_person', 'other')
    ),
    created_by_user_id uuid not null references auth.users(id) on delete restrict,
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now(),
    constraint oria_commerce_customers_name_valid check (char_length(btrim(display_name)) between 1 and 160),
    constraint oria_commerce_customers_company_valid check (company_name is null or char_length(btrim(company_name)) between 1 and 180),
    constraint oria_commerce_customers_notes_valid check (notes is null or char_length(notes) <= 4000),
    constraint oria_commerce_customers_id_business_unique unique (id, business_id)
);

create table public.oria_commerce_customer_identities (
    id uuid primary key default gen_random_uuid(),
    business_id uuid not null,
    customer_id uuid not null,
    channel text not null check (
        channel in ('manual', 'web', 'whatsapp', 'instagram', 'tiktok', 'phone', 'email', 'in_person', 'other')
    ),
    identity_type text not null check (identity_type in ('email', 'phone', 'handle', 'external_id')),
    value_display text not null,
    value_normalized text not null,
    is_primary boolean not null default false,
    verified_at timestamptz,
    created_by_user_id uuid not null references auth.users(id) on delete restrict,
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now(),
    constraint oria_commerce_customer_identities_customer_fk
        foreign key (customer_id, business_id)
        references public.oria_commerce_customers(id, business_id) on delete restrict,
    constraint oria_commerce_customer_identities_value_valid
        check (char_length(btrim(value_display)) between 1 and 320 and char_length(value_normalized) between 1 and 320),
    constraint oria_commerce_customer_identities_channel_value_unique
        unique (business_id, channel, identity_type, value_normalized)
);

create table public.oria_commerce_customer_activities (
    id uuid primary key default gen_random_uuid(),
    business_id uuid not null,
    customer_id uuid not null,
    activity_type text not null check (
        activity_type in ('system', 'note', 'call', 'email', 'message', 'meeting', 'request', 'status_change', 'other')
    ),
    channel text check (
        channel is null or channel in ('manual', 'web', 'whatsapp', 'instagram', 'tiktok', 'phone', 'email', 'in_person', 'other')
    ),
    direction text not null default 'internal' check (direction in ('inbound', 'outbound', 'internal')),
    subject text,
    content text,
    occurred_at timestamptz not null default now(),
    created_by_user_id uuid not null references auth.users(id) on delete restrict,
    created_at timestamptz not null default now(),
    constraint oria_commerce_customer_activities_customer_fk
        foreign key (customer_id, business_id)
        references public.oria_commerce_customers(id, business_id) on delete restrict,
    constraint oria_commerce_customer_activities_text_valid
        check ((subject is null or char_length(subject) <= 180)
           and (content is null or char_length(content) <= 6000)
           and (nullif(btrim(coalesce(subject, '')), '') is not null
             or nullif(btrim(coalesce(content, '')), '') is not null))
);

create index oria_commerce_customers_business_updated_idx
    on public.oria_commerce_customers (business_id, updated_at desc, created_at desc);
create index oria_commerce_customers_business_status_idx
    on public.oria_commerce_customers (business_id, status, updated_at desc);
create index oria_commerce_customers_name_lower_idx
    on public.oria_commerce_customers (business_id, lower(display_name));
create index oria_commerce_customer_identities_customer_idx
    on public.oria_commerce_customer_identities (business_id, customer_id, identity_type);
create unique index oria_commerce_customer_identities_one_primary_idx
    on public.oria_commerce_customer_identities (business_id, customer_id, identity_type)
    where is_primary = true;
create index oria_commerce_customer_activities_timeline_idx
    on public.oria_commerce_customer_activities (business_id, customer_id, occurred_at desc, created_at desc);

alter table public.oria_commerce_customers enable row level security;
alter table public.oria_commerce_customer_identities enable row level security;
alter table public.oria_commerce_customer_activities enable row level security;

revoke all on table public.oria_commerce_customers from public, anon, authenticated, service_role;
revoke all on table public.oria_commerce_customer_identities from public, anon, authenticated, service_role;
revoke all on table public.oria_commerce_customer_activities from public, anon, authenticated, service_role;

create or replace function public.oria_commerce_customer_create_v1(
    p_user_id uuid, p_business_id uuid, p_display_name text,
    p_company_name text, p_notes text, p_source_channel text
) returns jsonb language plpgsql security definer set search_path = pg_catalog, public
as $function$
declare
    v_business public.oria_commerce_businesses%rowtype;
    v_role text;
    v_customer public.oria_commerce_customers%rowtype;
begin
    select * into v_business from public.oria_commerce_businesses b
     where b.id = p_business_id for update;
    if not found then raise exception 'Commerce business not found' using errcode = 'P0002'; end if;
    if v_business.archived_at is not null then
        raise exception 'Archived business is read only' using errcode = '55000';
    end if;
    select m.role into v_role from public.oria_commerce_members m
     where m.business_id = p_business_id and m.user_id = p_user_id and m.status = 'active' for update;
    if not found or v_role not in ('owner', 'admin', 'operator') then
        raise exception 'Commerce write membership required' using errcode = '42501';
    end if;
    if p_display_name is null or char_length(btrim(p_display_name)) not between 1 and 160 then
        raise exception 'Invalid customer name' using errcode = '22023';
    end if;
    if p_company_name is not null and char_length(btrim(p_company_name)) not between 1 and 180 then
        raise exception 'Invalid customer company name' using errcode = '22023';
    end if;
    if p_notes is not null and char_length(p_notes) > 4000 then
        raise exception 'Invalid customer notes' using errcode = '22023';
    end if;
    if coalesce(p_source_channel, 'manual') not in
       ('manual', 'web', 'whatsapp', 'instagram', 'tiktok', 'phone', 'email', 'in_person', 'other') then
        raise exception 'Invalid customer source channel' using errcode = '22023';
    end if;

    insert into public.oria_commerce_customers
        (business_id, display_name, company_name, notes, source_channel, created_by_user_id)
    values
        (p_business_id, btrim(p_display_name), nullif(btrim(p_company_name), ''),
         nullif(btrim(p_notes), ''), coalesce(p_source_channel, 'manual'), p_user_id)
    returning * into v_customer;

    insert into public.oria_commerce_customer_activities
        (business_id, customer_id, activity_type, direction, subject, content, created_by_user_id)
    values
        (p_business_id, v_customer.id, 'system', 'internal', 'Fiche client créée',
         'Création de la fiche client.', p_user_id);

    return to_jsonb(v_customer);
end;
$function$;

create or replace function public.oria_commerce_customer_list_v1(
    p_user_id uuid, p_business_id uuid, p_search text, p_status text,
    p_limit integer, p_offset integer
) returns jsonb language plpgsql security definer set search_path = pg_catalog, public
as $function$
declare v_result jsonb;
begin
    if not exists (
        select 1 from public.oria_commerce_members m
         where m.business_id = p_business_id and m.user_id = p_user_id and m.status = 'active'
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
        select c.id, c.business_id, c.display_name, c.company_name, c.status,
               c.source_channel, c.created_by_user_id, c.created_at, c.updated_at,
               (select count(*) from public.oria_commerce_customer_identities i
                 where i.business_id = c.business_id and i.customer_id = c.id) as identity_count,
               (select max(a.occurred_at) from public.oria_commerce_customer_activities a
                 where a.business_id = c.business_id and a.customer_id = c.id) as last_activity_at
          from public.oria_commerce_customers c
         where c.business_id = p_business_id
           and (p_status is null or c.status = p_status)
           and (nullif(btrim(coalesce(p_search, '')), '') is null
                or strpos(lower(c.display_name), lower(btrim(p_search))) > 0
                or strpos(lower(coalesce(c.company_name, '')), lower(btrim(p_search))) > 0
                or exists (
                    select 1 from public.oria_commerce_customer_identities i
                     where i.business_id = c.business_id and i.customer_id = c.id
                       and strpos(lower(i.value_normalized), lower(btrim(p_search))) > 0
                ))
         order by c.updated_at desc, c.created_at desc
         limit p_limit offset p_offset
      ) q;
    return v_result;
end;
$function$;

create or replace function public.oria_commerce_customer_get_v1(
    p_user_id uuid, p_business_id uuid, p_customer_id uuid
) returns jsonb language plpgsql security definer set search_path = pg_catalog, public
as $function$
declare
    v_customer public.oria_commerce_customers%rowtype;
    v_identities jsonb;
begin
    if not exists (
        select 1 from public.oria_commerce_members m
         where m.business_id = p_business_id and m.user_id = p_user_id and m.status = 'active'
    ) then
        raise exception 'Commerce membership required' using errcode = '42501';
    end if;
    select * into v_customer from public.oria_commerce_customers c
     where c.id = p_customer_id and c.business_id = p_business_id;
    if not found then raise exception 'Commerce customer not found' using errcode = 'P0002'; end if;

    select coalesce(jsonb_agg(to_jsonb(i) order by i.is_primary desc, i.created_at), '[]'::jsonb)
      into v_identities
      from public.oria_commerce_customer_identities i
     where i.business_id = p_business_id and i.customer_id = p_customer_id;

    return jsonb_build_object('customer', to_jsonb(v_customer), 'identities', v_identities);
end;
$function$;

create or replace function public.oria_commerce_customer_update_v1(
    p_user_id uuid, p_business_id uuid, p_customer_id uuid,
    p_set_display_name boolean, p_display_name text,
    p_set_company_name boolean, p_company_name text,
    p_set_notes boolean, p_notes text,
    p_set_status boolean, p_status text
) returns jsonb language plpgsql security definer set search_path = pg_catalog, public
as $function$
declare
    v_business public.oria_commerce_businesses%rowtype;
    v_role text;
    v_customer public.oria_commerce_customers%rowtype;
    v_old_status text;
begin
    select * into v_business from public.oria_commerce_businesses b
     where b.id = p_business_id for update;
    if not found then raise exception 'Commerce business not found' using errcode = 'P0002'; end if;
    if v_business.archived_at is not null then
        raise exception 'Archived business is read only' using errcode = '55000';
    end if;
    select m.role into v_role from public.oria_commerce_members m
     where m.business_id = p_business_id and m.user_id = p_user_id and m.status = 'active' for update;
    if not found or v_role not in ('owner', 'admin', 'operator') then
        raise exception 'Commerce write membership required' using errcode = '42501';
    end if;
    if coalesce(p_set_display_name, false) and
       (p_display_name is null or char_length(btrim(p_display_name)) not between 1 and 160) then
        raise exception 'Invalid customer name' using errcode = '22023';
    end if;
    if coalesce(p_set_company_name, false) and p_company_name is not null
       and char_length(btrim(p_company_name)) not between 1 and 180 then
        raise exception 'Invalid customer company name' using errcode = '22023';
    end if;
    if coalesce(p_set_notes, false) and p_notes is not null and char_length(p_notes) > 4000 then
        raise exception 'Invalid customer notes' using errcode = '22023';
    end if;
    if coalesce(p_set_status, false) and
       (p_status is null or p_status not in ('lead', 'customer', 'inactive', 'archived')) then
        raise exception 'Invalid customer status' using errcode = '22023';
    end if;

    select * into v_customer from public.oria_commerce_customers c
     where c.id = p_customer_id and c.business_id = p_business_id for update;
    if not found then raise exception 'Commerce customer not found' using errcode = 'P0002'; end if;
    v_old_status := v_customer.status;

    update public.oria_commerce_customers
       set display_name = case when p_set_display_name then btrim(p_display_name) else display_name end,
           company_name = case when p_set_company_name then nullif(btrim(p_company_name), '') else company_name end,
           notes = case when p_set_notes then nullif(btrim(p_notes), '') else notes end,
           status = case when p_set_status then p_status else status end,
           updated_at = now()
     where id = p_customer_id and business_id = p_business_id
     returning * into v_customer;

    if v_old_status is distinct from v_customer.status then
        insert into public.oria_commerce_customer_activities
            (business_id, customer_id, activity_type, direction, subject, content, created_by_user_id)
        values
            (p_business_id, p_customer_id, 'status_change', 'internal', 'Statut client modifié',
             v_old_status || ' → ' || v_customer.status, p_user_id);
    end if;
    return to_jsonb(v_customer);
end;
$function$;

create or replace function public.oria_commerce_customer_identity_add_v1(
    p_user_id uuid, p_business_id uuid, p_customer_id uuid,
    p_channel text, p_identity_type text, p_value text, p_is_primary boolean
) returns jsonb language plpgsql security definer set search_path = pg_catalog, public
as $function$
declare
    v_business public.oria_commerce_businesses%rowtype;
    v_role text;
    v_customer public.oria_commerce_customers%rowtype;
    v_display text;
    v_normalized text;
    v_identity public.oria_commerce_customer_identities%rowtype;
begin
    select * into v_business from public.oria_commerce_businesses b
     where b.id = p_business_id for update;
    if not found then raise exception 'Commerce business not found' using errcode = 'P0002'; end if;
    if v_business.archived_at is not null then
        raise exception 'Archived business is read only' using errcode = '55000';
    end if;
    select m.role into v_role from public.oria_commerce_members m
     where m.business_id = p_business_id and m.user_id = p_user_id and m.status = 'active' for update;
    if not found or v_role not in ('owner', 'admin', 'operator') then
        raise exception 'Commerce write membership required' using errcode = '42501';
    end if;
    select * into v_customer from public.oria_commerce_customers c
     where c.id = p_customer_id and c.business_id = p_business_id for update;
    if not found then raise exception 'Commerce customer not found' using errcode = 'P0002'; end if;
    if v_customer.status = 'archived' then
        raise exception 'Archived customer is read only' using errcode = '55000';
    end if;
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
    if p_identity_type = 'email' and v_normalized !~ '^[^[:space:]@]+@[^[:space:]@]+.[^[:space:]@]+$' then
        raise exception 'Invalid identity email' using errcode = '22023';
    end if;
    if p_identity_type = 'phone' and v_normalized !~ '^[+][1-9][0-9]{7,14} then
        raise exception 'Invalid identity phone' using errcode = '22023';
    end if;

    if coalesce(p_is_primary, false) then
        update public.oria_commerce_customer_identities
           set is_primary = false, updated_at = now()
         where business_id = p_business_id and customer_id = p_customer_id
           and identity_type = p_identity_type and is_primary = true;
    end if;

    insert into public.oria_commerce_customer_identities
        (business_id, customer_id, channel, identity_type, value_display,
         value_normalized, is_primary, created_by_user_id)
    values
        (p_business_id, p_customer_id, p_channel, p_identity_type, v_display,
         v_normalized, coalesce(p_is_primary, false), p_user_id)
    returning * into v_identity;
    return to_jsonb(v_identity);
end;
$function$;

create or replace function public.oria_commerce_customer_activities_list_v1(
    p_user_id uuid, p_business_id uuid, p_customer_id uuid, p_limit integer, p_offset integer
) returns jsonb language plpgsql security definer set search_path = pg_catalog, public
as $function$
declare v_result jsonb;
begin
    if not exists (
        select 1 from public.oria_commerce_members m
         where m.business_id = p_business_id and m.user_id = p_user_id and m.status = 'active'
    ) then
        raise exception 'Commerce membership required' using errcode = '42501';
    end if;
    if p_limit is null or p_limit not between 1 and 100
       or p_offset is null or p_offset not between 0 and 100000 then
        raise exception 'Invalid activity pagination' using errcode = '22023';
    end if;
    if not exists (
        select 1 from public.oria_commerce_customers c
         where c.id = p_customer_id and c.business_id = p_business_id
    ) then
        raise exception 'Commerce customer not found' using errcode = 'P0002';
    end if;
    select coalesce(jsonb_agg(to_jsonb(q) order by q.occurred_at desc, q.created_at desc), '[]'::jsonb)
      into v_result
      from (
        select a.* from public.oria_commerce_customer_activities a
         where a.business_id = p_business_id and a.customer_id = p_customer_id
         order by a.occurred_at desc, a.created_at desc
         limit p_limit offset p_offset
      ) q;
    return v_result;
end;
$function$;

create or replace function public.oria_commerce_customer_activity_create_v1(
    p_user_id uuid, p_business_id uuid, p_customer_id uuid,
    p_activity_type text, p_channel text, p_direction text,
    p_subject text, p_content text, p_occurred_at timestamptz
) returns jsonb language plpgsql security definer set search_path = pg_catalog, public
as $function$
declare
    v_business public.oria_commerce_businesses%rowtype;
    v_role text;
    v_customer public.oria_commerce_customers%rowtype;
    v_activity public.oria_commerce_customer_activities%rowtype;
begin
    select * into v_business from public.oria_commerce_businesses b
     where b.id = p_business_id for update;
    if not found then raise exception 'Commerce business not found' using errcode = 'P0002'; end if;
    if v_business.archived_at is not null then
        raise exception 'Archived business is read only' using errcode = '55000';
    end if;
    select m.role into v_role from public.oria_commerce_members m
     where m.business_id = p_business_id and m.user_id = p_user_id and m.status = 'active' for update;
    if not found or v_role not in ('owner', 'admin', 'operator') then
        raise exception 'Commerce write membership required' using errcode = '42501';
    end if;
    select * into v_customer from public.oria_commerce_customers c
     where c.id = p_customer_id and c.business_id = p_business_id for update;
    if not found then raise exception 'Commerce customer not found' using errcode = 'P0002'; end if;
    if v_customer.status = 'archived' then
        raise exception 'Archived customer is read only' using errcode = '55000';
    end if;
    if p_activity_type is null or p_activity_type not in
       ('note', 'call', 'email', 'message', 'meeting', 'request', 'other') then
        raise exception 'Invalid activity type' using errcode = '22023';
    end if;
    if p_channel is not null and p_channel not in
       ('manual', 'web', 'whatsapp', 'instagram', 'tiktok', 'phone', 'email', 'in_person', 'other') then
        raise exception 'Invalid activity channel' using errcode = '22023';
    end if;
    if p_direction is null or p_direction not in ('inbound', 'outbound', 'internal') then
        raise exception 'Invalid activity direction' using errcode = '22023';
    end if;
    if (p_subject is not null and char_length(p_subject) > 180)
       or (p_content is not null and char_length(p_content) > 6000)
       or (nullif(btrim(coalesce(p_subject, '')), '') is null
           and nullif(btrim(coalesce(p_content, '')), '') is null) then
        raise exception 'Invalid activity content' using errcode = '22023';
    end if;

    insert into public.oria_commerce_customer_activities
        (business_id, customer_id, activity_type, channel, direction,
         subject, content, occurred_at, created_by_user_id)
    values
        (p_business_id, p_customer_id, p_activity_type, p_channel, p_direction,
         nullif(btrim(p_subject), ''), nullif(btrim(p_content), ''),
         coalesce(p_occurred_at, now()), p_user_id)
    returning * into v_activity;
    update public.oria_commerce_customers set updated_at = now()
     where id = p_customer_id and business_id = p_business_id;
    return to_jsonb(v_activity);
end;
$function$;

revoke all on function public.oria_commerce_customer_create_v1(uuid,uuid,text,text,text,text) from public, anon, authenticated;
revoke all on function public.oria_commerce_customer_list_v1(uuid,uuid,text,text,integer,integer) from public, anon, authenticated;
revoke all on function public.oria_commerce_customer_get_v1(uuid,uuid,uuid) from public, anon, authenticated;
revoke all on function public.oria_commerce_customer_update_v1(uuid,uuid,uuid,boolean,text,boolean,text,boolean,text,boolean,text) from public, anon, authenticated;
revoke all on function public.oria_commerce_customer_identity_add_v1(uuid,uuid,uuid,text,text,text,boolean) from public, anon, authenticated;
revoke all on function public.oria_commerce_customer_activities_list_v1(uuid,uuid,uuid,integer,integer) from public, anon, authenticated;
revoke all on function public.oria_commerce_customer_activity_create_v1(uuid,uuid,uuid,text,text,text,text,text,timestamptz) from public, anon, authenticated;

grant execute on function public.oria_commerce_customer_create_v1(uuid,uuid,text,text,text,text) to service_role;
grant execute on function public.oria_commerce_customer_list_v1(uuid,uuid,text,text,integer,integer) to service_role;
grant execute on function public.oria_commerce_customer_get_v1(uuid,uuid,uuid) to service_role;
grant execute on function public.oria_commerce_customer_update_v1(uuid,uuid,uuid,boolean,text,boolean,text,boolean,text,boolean,text) to service_role;
grant execute on function public.oria_commerce_customer_identity_add_v1(uuid,uuid,uuid,text,text,text,boolean) to service_role;
grant execute on function public.oria_commerce_customer_activities_list_v1(uuid,uuid,uuid,integer,integer) to service_role;
grant execute on function public.oria_commerce_customer_activity_create_v1(uuid,uuid,uuid,text,text,text,text,text,timestamptz) to service_role;

comment on table public.oria_commerce_customers is 'ORIA Commerce CRM customer records, scoped to one business.';
comment on table public.oria_commerce_customer_identities is 'Channel-scoped identifiers. Identifiers across channels are never auto-merged.';
comment on table public.oria_commerce_customer_activities is 'Append-only CRM timeline of notes and commercial interactions.';

commit;
 then
        raise exception 'Invalid identity phone' using errcode = '22023';
    end if;

    if coalesce(p_is_primary, false) then
        update public.oria_commerce_customer_identities
           set is_primary = false, updated_at = now()
         where business_id = p_business_id and customer_id = p_customer_id
           and identity_type = p_identity_type and is_primary = true;
    end if;

    insert into public.oria_commerce_customer_identities
        (business_id, customer_id, channel, identity_type, value_display,
         value_normalized, is_primary, created_by_user_id)
    values
        (p_business_id, p_customer_id, p_channel, p_identity_type, v_display,
         v_normalized, coalesce(p_is_primary, false), p_user_id)
    returning * into v_identity;
    return to_jsonb(v_identity);
end;
$function$;

create or replace function public.oria_commerce_customer_activities_list_v1(
    p_user_id uuid, p_business_id uuid, p_customer_id uuid, p_limit integer, p_offset integer
) returns jsonb language plpgsql security definer set search_path = pg_catalog, public
as $function$
declare v_result jsonb;
begin
    if not exists (
        select 1 from public.oria_commerce_members m
         where m.business_id = p_business_id and m.user_id = p_user_id and m.status = 'active'
    ) then
        raise exception 'Commerce membership required' using errcode = '42501';
    end if;
    if p_limit is null or p_limit not between 1 and 100
       or p_offset is null or p_offset not between 0 and 100000 then
        raise exception 'Invalid activity pagination' using errcode = '22023';
    end if;
    if not exists (
        select 1 from public.oria_commerce_customers c
         where c.id = p_customer_id and c.business_id = p_business_id
    ) then
        raise exception 'Commerce customer not found' using errcode = 'P0002';
    end if;
    select coalesce(jsonb_agg(to_jsonb(q) order by q.occurred_at desc, q.created_at desc), '[]'::jsonb)
      into v_result
      from (
        select a.* from public.oria_commerce_customer_activities a
         where a.business_id = p_business_id and a.customer_id = p_customer_id
         order by a.occurred_at desc, a.created_at desc
         limit p_limit offset p_offset
      ) q;
    return v_result;
end;
$function$;

create or replace function public.oria_commerce_customer_activity_create_v1(
    p_user_id uuid, p_business_id uuid, p_customer_id uuid,
    p_activity_type text, p_channel text, p_direction text,
    p_subject text, p_content text, p_occurred_at timestamptz
) returns jsonb language plpgsql security definer set search_path = pg_catalog, public
as $function$
declare
    v_business public.oria_commerce_businesses%rowtype;
    v_role text;
    v_customer public.oria_commerce_customers%rowtype;
    v_activity public.oria_commerce_customer_activities%rowtype;
begin
    select * into v_business from public.oria_commerce_businesses b
     where b.id = p_business_id for update;
    if not found then raise exception 'Commerce business not found' using errcode = 'P0002'; end if;
    if v_business.archived_at is not null then
        raise exception 'Archived business is read only' using errcode = '55000';
    end if;
    select m.role into v_role from public.oria_commerce_members m
     where m.business_id = p_business_id and m.user_id = p_user_id and m.status = 'active' for update;
    if not found or v_role not in ('owner', 'admin', 'operator') then
        raise exception 'Commerce write membership required' using errcode = '42501';
    end if;
    select * into v_customer from public.oria_commerce_customers c
     where c.id = p_customer_id and c.business_id = p_business_id for update;
    if not found then raise exception 'Commerce customer not found' using errcode = 'P0002'; end if;
    if v_customer.status = 'archived' then
        raise exception 'Archived customer is read only' using errcode = '55000';
    end if;
    if p_activity_type is null or p_activity_type not in
       ('note', 'call', 'email', 'message', 'meeting', 'request', 'other') then
        raise exception 'Invalid activity type' using errcode = '22023';
    end if;
    if p_channel is not null and p_channel not in
       ('manual', 'web', 'whatsapp', 'instagram', 'tiktok', 'phone', 'email', 'in_person', 'other') then
        raise exception 'Invalid activity channel' using errcode = '22023';
    end if;
    if p_direction is null or p_direction not in ('inbound', 'outbound', 'internal') then
        raise exception 'Invalid activity direction' using errcode = '22023';
    end if;
    if (p_subject is not null and char_length(p_subject) > 180)
       or (p_content is not null and char_length(p_content) > 6000)
       or (nullif(btrim(coalesce(p_subject, '')), '') is null
           and nullif(btrim(coalesce(p_content, '')), '') is null) then
        raise exception 'Invalid activity content' using errcode = '22023';
    end if;

    insert into public.oria_commerce_customer_activities
        (business_id, customer_id, activity_type, channel, direction,
         subject, content, occurred_at, created_by_user_id)
    values
        (p_business_id, p_customer_id, p_activity_type, p_channel, p_direction,
         nullif(btrim(p_subject), ''), nullif(btrim(p_content), ''),
         coalesce(p_occurred_at, now()), p_user_id)
    returning * into v_activity;
    update public.oria_commerce_customers set updated_at = now()
     where id = p_customer_id and business_id = p_business_id;
    return to_jsonb(v_activity);
end;
$function$;

revoke all on function public.oria_commerce_customer_create_v1(uuid,uuid,text,text,text,text) from public, anon, authenticated;
revoke all on function public.oria_commerce_customer_list_v1(uuid,uuid,text,text,integer,integer) from public, anon, authenticated;
revoke all on function public.oria_commerce_customer_get_v1(uuid,uuid,uuid) from public, anon, authenticated;
revoke all on function public.oria_commerce_customer_update_v1(uuid,uuid,uuid,boolean,text,boolean,text,boolean,text,boolean,text) from public, anon, authenticated;
revoke all on function public.oria_commerce_customer_identity_add_v1(uuid,uuid,uuid,text,text,text,boolean) from public, anon, authenticated;
revoke all on function public.oria_commerce_customer_activities_list_v1(uuid,uuid,uuid,integer,integer) from public, anon, authenticated;
revoke all on function public.oria_commerce_customer_activity_create_v1(uuid,uuid,uuid,text,text,text,text,text,timestamptz) from public, anon, authenticated;

grant execute on function public.oria_commerce_customer_create_v1(uuid,uuid,text,text,text,text) to service_role;
grant execute on function public.oria_commerce_customer_list_v1(uuid,uuid,text,text,integer,integer) to service_role;
grant execute on function public.oria_commerce_customer_get_v1(uuid,uuid,uuid) to service_role;
grant execute on function public.oria_commerce_customer_update_v1(uuid,uuid,uuid,boolean,text,boolean,text,boolean,text,boolean,text) to service_role;
grant execute on function public.oria_commerce_customer_identity_add_v1(uuid,uuid,uuid,text,text,text,boolean) to service_role;
grant execute on function public.oria_commerce_customer_activities_list_v1(uuid,uuid,uuid,integer,integer) to service_role;
grant execute on function public.oria_commerce_customer_activity_create_v1(uuid,uuid,uuid,text,text,text,text,text,timestamptz) to service_role;

comment on table public.oria_commerce_customers is 'ORIA Commerce CRM customer records, scoped to one business.';
comment on table public.oria_commerce_customer_identities is 'Channel-scoped identifiers. Identifiers across channels are never auto-merged.';
comment on table public.oria_commerce_customer_activities is 'Append-only CRM timeline of notes and commercial interactions.';

commit;
