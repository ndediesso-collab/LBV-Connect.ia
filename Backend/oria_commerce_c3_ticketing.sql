-- ORIA Commerce C3: Event ticketing MVP (shared for manual and assistant-assisted sales).
-- Run once on the existing ORIA Commerce Supabase project after C1 and C2.
begin;

create table public.oria_commerce_events (
    id uuid primary key default gen_random_uuid(),
    business_id uuid not null references public.oria_commerce_businesses(id) on delete restrict,
    slug text not null unique,
    title text not null,
    description text,
    venue text not null,
    starts_at timestamptz not null,
    ends_at timestamptz,
    timezone text not null default 'Africa/Libreville',
    currency text not null,
    sales_open_at timestamptz,
    sales_close_at timestamptz,
    airtel_money_number text,
    moov_money_number text,
    payment_instructions text,
    status text not null default 'draft' check (status in ('draft', 'published', 'cancelled', 'completed')),
    published_at timestamptz,
    created_by_user_id uuid not null references auth.users(id) on delete restrict,
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now(),
    constraint oria_commerce_events_slug_valid check (slug ~ '^[a-z0-9]+([a-z0-9-]{1,98}[a-z0-9])?$'),
    constraint oria_commerce_events_title_valid check (char_length(btrim(title)) between 1 and 180),
    constraint oria_commerce_events_description_valid check (description is null or char_length(description) <= 5000),
    constraint oria_commerce_events_venue_valid check (char_length(btrim(venue)) between 1 and 220),
    constraint oria_commerce_events_dates_valid check (ends_at is null or ends_at > starts_at),
    constraint oria_commerce_events_currency_valid check (currency ~ '^[A-Z]{3}$'),
    constraint oria_commerce_events_sales_window_valid check (
        sales_open_at is null or sales_close_at is null or sales_close_at > sales_open_at
    ),
    constraint oria_commerce_events_airtel_valid check (
        airtel_money_number is null or char_length(btrim(airtel_money_number)) between 6 and 24
    ),
    constraint oria_commerce_events_moov_valid check (
        moov_money_number is null or char_length(btrim(moov_money_number)) between 6 and 24
    ),
    constraint oria_commerce_events_payment_instructions_valid check (
        payment_instructions is null or char_length(payment_instructions) <= 2000
    ),
    constraint oria_commerce_events_id_business_unique unique (id, business_id)
);

create table public.oria_commerce_ticket_types (
    id uuid primary key default gen_random_uuid(),
    event_id uuid not null,
    business_id uuid not null,
    name text not null,
    description text,
    unit_price bigint not null default 0 check (unit_price >= 0),
    quantity_total integer not null check (quantity_total between 1 and 1000000),
    sales_open_at timestamptz,
    sales_close_at timestamptz,
    is_active boolean not null default true,
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now(),
    constraint oria_commerce_ticket_types_event_fk
        foreign key (event_id, business_id)
        references public.oria_commerce_events(id, business_id) on delete restrict,
    constraint oria_commerce_ticket_types_name_valid check (char_length(btrim(name)) between 1 and 100),
    constraint oria_commerce_ticket_types_description_valid check (description is null or char_length(description) <= 2000),
    constraint oria_commerce_ticket_types_sales_window_valid check (
        sales_open_at is null or sales_close_at is null or sales_close_at > sales_open_at
    ),
    constraint oria_commerce_ticket_types_id_event_unique unique (id, event_id, business_id),
    constraint oria_commerce_ticket_types_event_name_unique unique (event_id, name)
);

create table public.oria_commerce_ticket_orders (
    id uuid primary key default gen_random_uuid(),
    business_id uuid not null,
    event_id uuid not null,
    ticket_type_id uuid not null,
    customer_id uuid,
    reference text not null unique,
    access_token_sha256 text unique,
    buyer_name text not null,
    buyer_phone text not null,
    buyer_email text,
    quantity integer not null check (quantity between 1 and 8),
    unit_price bigint not null check (unit_price >= 0),
    total_amount bigint not null check (total_amount >= 0),
    currency text not null,
    payment_method text not null check (payment_method in ('airtel_money', 'moov_money', 'cash', 'other')),
    payment_status text not null default 'pending_payment'
        check (payment_status in ('pending_payment', 'payment_submitted', 'paid', 'rejected', 'cancelled', 'refunded', 'expired')),
    payment_reference text,
    payer_phone text,
    payment_note text,
    payment_submitted_at timestamptz,
    paid_at timestamptz,
    verified_by_user_id uuid references auth.users(id) on delete restrict,
    source text not null default 'web' check (source in ('web', 'assistant', 'manual')),
    expires_at timestamptz,
    created_by_user_id uuid references auth.users(id) on delete restrict,
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now(),
    constraint oria_commerce_ticket_orders_event_fk
        foreign key (event_id, business_id)
        references public.oria_commerce_events(id, business_id) on delete restrict,
    constraint oria_commerce_ticket_orders_ticket_type_fk
        foreign key (ticket_type_id, event_id, business_id)
        references public.oria_commerce_ticket_types(id, event_id, business_id) on delete restrict,
    constraint oria_commerce_ticket_orders_customer_fk
        foreign key (customer_id, business_id)
        references public.oria_commerce_customers(id, business_id) on delete restrict,
    constraint oria_commerce_ticket_orders_buyer_name_valid check (char_length(btrim(buyer_name)) between 1 and 160),
    constraint oria_commerce_ticket_orders_buyer_phone_valid check (buyer_phone ~ '^[+][1-9][0-9]{7,14}$'),
    constraint oria_commerce_ticket_orders_buyer_email_valid check (buyer_email is null or char_length(buyer_email) <= 320),
    constraint oria_commerce_ticket_orders_currency_valid check (currency ~ '^[A-Z]{3}$'),
    constraint oria_commerce_ticket_orders_reference_valid check (reference ~ '^[A-Z0-9-]{6,32}$'),
    constraint oria_commerce_ticket_orders_token_valid check (
        access_token_sha256 is null or access_token_sha256 ~ '^[0-9a-f]{64}$'
    ),
    constraint oria_commerce_ticket_orders_payment_reference_valid check (
        payment_reference is null or char_length(btrim(payment_reference)) between 3 and 120
    ),
    constraint oria_commerce_ticket_orders_payment_note_valid check (
        payment_note is null or char_length(payment_note) <= 1000
    )
);

create table public.oria_commerce_tickets (
    id uuid primary key default gen_random_uuid(),
    business_id uuid not null,
    event_id uuid not null,
    order_id uuid not null references public.oria_commerce_ticket_orders(id) on delete restrict,
    ticket_type_id uuid not null,
    ticket_code text not null unique,
    qr_token uuid not null default gen_random_uuid() unique,
    holder_name text not null,
    holder_phone text not null,
    status text not null default 'valid' check (status in ('valid', 'checked_in', 'cancelled', 'refunded')),
    issued_at timestamptz not null default now(),
    checked_in_at timestamptz,
    checked_in_by_user_id uuid references auth.users(id) on delete restrict,
    constraint oria_commerce_tickets_event_fk
        foreign key (event_id, business_id)
        references public.oria_commerce_events(id, business_id) on delete restrict,
    constraint oria_commerce_tickets_type_fk
        foreign key (ticket_type_id, event_id, business_id)
        references public.oria_commerce_ticket_types(id, event_id, business_id) on delete restrict,
    constraint oria_commerce_tickets_holder_valid check (
        char_length(btrim(holder_name)) between 1 and 160
        and holder_phone ~ '^[+][1-9][0-9]{7,14}$'
    ),
    constraint oria_commerce_tickets_checkin_consistent check (
        (status = 'checked_in' and checked_in_at is not null and checked_in_by_user_id is not null)
        or (status <> 'checked_in' and checked_in_at is null and checked_in_by_user_id is null)
    )
);

create index oria_commerce_events_business_created_idx
    on public.oria_commerce_events (business_id, created_at desc);
create index oria_commerce_events_public_slug_idx
    on public.oria_commerce_events (slug) where status = 'published';
create index oria_commerce_ticket_types_event_active_idx
    on public.oria_commerce_ticket_types (event_id, is_active);
create index oria_commerce_ticket_orders_event_created_idx
    on public.oria_commerce_ticket_orders (event_id, created_at desc);
create index oria_commerce_ticket_orders_payment_review_idx
    on public.oria_commerce_ticket_orders (business_id, payment_status, created_at desc);
create index oria_commerce_ticket_orders_stock_idx
    on public.oria_commerce_ticket_orders (ticket_type_id, payment_status, expires_at);
create index oria_commerce_tickets_event_status_idx
    on public.oria_commerce_tickets (event_id, status);
create index oria_commerce_tickets_order_idx
    on public.oria_commerce_tickets (order_id);

alter table public.oria_commerce_events enable row level security;
alter table public.oria_commerce_ticket_types enable row level security;
alter table public.oria_commerce_ticket_orders enable row level security;
alter table public.oria_commerce_tickets enable row level security;

revoke all on table public.oria_commerce_events from public, anon, authenticated, service_role;
revoke all on table public.oria_commerce_ticket_types from public, anon, authenticated, service_role;
revoke all on table public.oria_commerce_ticket_orders from public, anon, authenticated, service_role;
revoke all on table public.oria_commerce_tickets from public, anon, authenticated, service_role;

-- Create an event in draft mode.
create or replace function public.oria_commerce_event_create_v1(
    p_user_id uuid, p_business_id uuid, p_slug text, p_title text, p_description text,
    p_venue text, p_starts_at timestamptz, p_ends_at timestamptz,
    p_sales_open_at timestamptz, p_sales_close_at timestamptz,
    p_airtel_money_number text, p_moov_money_number text, p_payment_instructions text
) returns jsonb language plpgsql security definer set search_path = pg_catalog, public
as $function$
declare
    v_business public.oria_commerce_businesses%rowtype;
    v_role text;
    v_event public.oria_commerce_events%rowtype;
begin
    select * into v_business from public.oria_commerce_businesses b
     where b.id = p_business_id for update;
    if not found or v_business.archived_at is not null then
        raise exception 'Commerce business unavailable' using errcode = 'P0002';
    end if;
    select m.role into v_role from public.oria_commerce_members m
     where m.business_id = p_business_id and m.user_id = p_user_id and m.status = 'active' for update;
    if not found or v_role not in ('owner', 'admin', 'operator') then
        raise exception 'Commerce write membership required' using errcode = '42501';
    end if;
    if p_slug is null or p_slug !~ '^[a-z0-9]+([a-z0-9-]{1,98}[a-z0-9])?$'
       or p_title is null or char_length(btrim(p_title)) not between 1 and 180
       or p_venue is null or char_length(btrim(p_venue)) not between 1 and 220
       or p_starts_at is null or (p_ends_at is not null and p_ends_at <= p_starts_at)
       or (p_sales_open_at is not null and p_sales_close_at is not null and p_sales_close_at <= p_sales_open_at)
       or (p_description is not null and char_length(p_description) > 5000)
       or (p_payment_instructions is not null and char_length(p_payment_instructions) > 2000) then
        raise exception 'Invalid event details' using errcode = '22023';
    end if;
    insert into public.oria_commerce_events (
        business_id, slug, title, description, venue, starts_at, ends_at, timezone,
        currency, sales_open_at, sales_close_at, airtel_money_number,
        moov_money_number, payment_instructions, created_by_user_id
    ) values (
        p_business_id, p_slug, btrim(p_title), nullif(btrim(p_description), ''),
        btrim(p_venue), p_starts_at, p_ends_at, v_business.timezone,
        v_business.currency, p_sales_open_at, p_sales_close_at,
        nullif(btrim(p_airtel_money_number), ''), nullif(btrim(p_moov_money_number), ''),
        nullif(btrim(p_payment_instructions), ''), p_user_id
    ) returning * into v_event;
    return to_jsonb(v_event);
end;
$function$;

create or replace function public.oria_commerce_event_list_v1(
    p_user_id uuid, p_business_id uuid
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
    select coalesce(jsonb_agg(to_jsonb(q) order by q.created_at desc), '[]'::jsonb)
      into v_result
      from (
        select e.*,
            (select count(*) from public.oria_commerce_ticket_orders o
              where o.event_id = e.id and o.payment_status = 'paid') as paid_orders,
            (select coalesce(sum(o.quantity), 0) from public.oria_commerce_ticket_orders o
              where o.event_id = e.id and o.payment_status = 'paid') as tickets_sold
        from public.oria_commerce_events e
        where e.business_id = p_business_id
      ) q;
    return v_result;
end;
$function$;

create or replace function public.oria_commerce_event_get_v1(
    p_user_id uuid, p_event_id uuid
) returns jsonb language plpgsql security definer set search_path = pg_catalog, public
as $function$
declare v_event public.oria_commerce_events%rowtype;
begin
    select * into v_event from public.oria_commerce_events e where e.id = p_event_id;
    if not found then raise exception 'Commerce event not found' using errcode = 'P0002'; end if;
    if not exists (
        select 1 from public.oria_commerce_members m
         where m.business_id = v_event.business_id and m.user_id = p_user_id and m.status = 'active'
    ) then
        raise exception 'Commerce membership required' using errcode = '42501';
    end if;
    return to_jsonb(v_event);
end;
$function$;

create or replace function public.oria_commerce_event_update_v1(
    p_user_id uuid, p_event_id uuid, p_title text, p_description text, p_venue text,
    p_starts_at timestamptz, p_ends_at timestamptz, p_sales_open_at timestamptz,
    p_sales_close_at timestamptz, p_airtel_money_number text, p_moov_money_number text,
    p_payment_instructions text
) returns jsonb language plpgsql security definer set search_path = pg_catalog, public
as $function$
declare
    v_event public.oria_commerce_events%rowtype;
    v_role text;
begin
    select * into v_event from public.oria_commerce_events e where e.id = p_event_id for update;
    if not found then raise exception 'Commerce event not found' using errcode = 'P0002'; end if;
    select m.role into v_role from public.oria_commerce_members m
     where m.business_id = v_event.business_id and m.user_id = p_user_id and m.status = 'active' for update;
    if not found or v_role not in ('owner', 'admin', 'operator') then
        raise exception 'Commerce write membership required' using errcode = '42501';
    end if;
    if v_event.status <> 'draft' then
        raise exception 'Only draft events can be edited in MVP' using errcode = '55000';
    end if;
    if p_title is null or char_length(btrim(p_title)) not between 1 and 180
       or p_venue is null or char_length(btrim(p_venue)) not between 1 and 220
       or p_starts_at is null or (p_ends_at is not null and p_ends_at <= p_starts_at)
       or (p_sales_open_at is not null and p_sales_close_at is not null and p_sales_close_at <= p_sales_open_at)
       or (p_description is not null and char_length(p_description) > 5000)
       or (p_payment_instructions is not null and char_length(p_payment_instructions) > 2000) then
        raise exception 'Invalid event details' using errcode = '22023';
    end if;
    update public.oria_commerce_events set
        title = btrim(p_title), description = nullif(btrim(p_description), ''),
        venue = btrim(p_venue), starts_at = p_starts_at, ends_at = p_ends_at,
        sales_open_at = p_sales_open_at, sales_close_at = p_sales_close_at,
        airtel_money_number = nullif(btrim(p_airtel_money_number), ''),
        moov_money_number = nullif(btrim(p_moov_money_number), ''),
        payment_instructions = nullif(btrim(p_payment_instructions), ''),
        updated_at = now()
    where id = p_event_id returning * into v_event;
    return to_jsonb(v_event);
end;
$function$;

create or replace function public.oria_commerce_event_set_status_v1(
    p_user_id uuid, p_event_id uuid, p_status text
) returns jsonb language plpgsql security definer set search_path = pg_catalog, public
as $function$
declare v_event public.oria_commerce_events%rowtype; v_role text;
begin
    select * into v_event from public.oria_commerce_events e where e.id = p_event_id for update;
    if not found then raise exception 'Commerce event not found' using errcode = 'P0002'; end if;
    select m.role into v_role from public.oria_commerce_members m
     where m.business_id = v_event.business_id and m.user_id = p_user_id and m.status = 'active' for update;
    if not found or v_role not in ('owner', 'admin', 'operator') then
        raise exception 'Commerce write membership required' using errcode = '42501';
    end if;
    if p_status not in ('published', 'cancelled', 'completed', 'draft') then
        raise exception 'Invalid event status' using errcode = '22023';
    end if;
    if p_status = 'published' and not exists (
        select 1 from public.oria_commerce_ticket_types t
         where t.event_id = p_event_id and t.business_id = v_event.business_id
           and t.is_active = true and t.quantity_total > 0
    ) then
        raise exception 'At least one active ticket type is required' using errcode = '22023';
    end if;
    if p_status = 'published'
       and v_event.airtel_money_number is null
       and v_event.moov_money_number is null then
        raise exception 'Configure at least one Airtel Money or Moov Money number before publishing' using errcode = '22023';
    end if;
    if v_event.status = 'cancelled' and p_status <> 'cancelled' then
        raise exception 'Cancelled event cannot be reopened in MVP' using errcode = '55000';
    end if;
    update public.oria_commerce_events set
        status = p_status,
        published_at = case when p_status = 'published' then coalesce(published_at, now()) else published_at end,
        updated_at = now()
    where id = p_event_id returning * into v_event;
    return to_jsonb(v_event);
end;
$function$;

create or replace function public.oria_commerce_ticket_type_create_v1(
    p_user_id uuid, p_event_id uuid, p_name text, p_description text,
    p_unit_price bigint, p_quantity_total integer
) returns jsonb language plpgsql security definer set search_path = pg_catalog, public
as $function$
declare v_event public.oria_commerce_events%rowtype; v_role text; v_type public.oria_commerce_ticket_types%rowtype;
begin
    select * into v_event from public.oria_commerce_events e where e.id = p_event_id for update;
    if not found then raise exception 'Commerce event not found' using errcode = 'P0002'; end if;
    select m.role into v_role from public.oria_commerce_members m
     where m.business_id = v_event.business_id and m.user_id = p_user_id and m.status = 'active' for update;
    if not found or v_role not in ('owner', 'admin', 'operator') then
        raise exception 'Commerce write membership required' using errcode = '42501';
    end if;
    if v_event.status <> 'draft' then
        raise exception 'Ticket types are locked after event publication in MVP' using errcode = '55000';
    end if;
    if p_name is null or char_length(btrim(p_name)) not between 1 and 100
       or p_unit_price is null or p_unit_price < 0
       or p_quantity_total is null or p_quantity_total not between 1 and 1000000
       or (p_description is not null and char_length(p_description) > 2000) then
        raise exception 'Invalid ticket type details' using errcode = '22023';
    end if;
    insert into public.oria_commerce_ticket_types (
        event_id, business_id, name, description, unit_price, quantity_total
    ) values (
        p_event_id, v_event.business_id, btrim(p_name), nullif(btrim(p_description), ''),
        p_unit_price, p_quantity_total
    ) returning * into v_type;
    return to_jsonb(v_type);
end;
$function$;

create or replace function public.oria_commerce_ticket_types_list_v1(
    p_user_id uuid, p_event_id uuid
) returns jsonb language plpgsql security definer set search_path = pg_catalog, public
as $function$
declare v_event public.oria_commerce_events%rowtype; v_result jsonb;
begin
    select * into v_event from public.oria_commerce_events e where e.id = p_event_id;
    if not found then raise exception 'Commerce event not found' using errcode = 'P0002'; end if;
    if not exists (
        select 1 from public.oria_commerce_members m
         where m.business_id = v_event.business_id and m.user_id = p_user_id and m.status = 'active'
    ) then
        raise exception 'Commerce membership required' using errcode = '42501';
    end if;
    select coalesce(jsonb_agg(
        to_jsonb(t) || jsonb_build_object('sold', (
            select coalesce(sum(o.quantity),0) from public.oria_commerce_ticket_orders o
             where o.ticket_type_id = t.id and o.payment_status = 'paid'
        ))
        order by t.created_at
    ), '[]'::jsonb) into v_result
    from public.oria_commerce_ticket_types t
    where t.event_id = p_event_id and t.business_id = v_event.business_id;
    return v_result;
end;
$function$;

create or replace function public.oria_commerce_event_public_get_v1(p_slug text)
returns jsonb language plpgsql security definer set search_path = pg_catalog, public
as $function$
declare v_event public.oria_commerce_events%rowtype; v_result jsonb;
begin
    select * into v_event from public.oria_commerce_events e
     where e.slug = p_slug and e.status = 'published';
    if not found then raise exception 'Event unavailable' using errcode = 'P0002'; end if;
    select jsonb_build_object(
        'id', v_event.id,
        'slug', v_event.slug,
        'title', v_event.title,
        'description', v_event.description,
        'venue', v_event.venue,
        'starts_at', v_event.starts_at,
        'ends_at', v_event.ends_at,
        'timezone', v_event.timezone,
        'currency', v_event.currency,
        'sales_open_at', v_event.sales_open_at,
        'sales_close_at', v_event.sales_close_at,
        'airtel_money_number', v_event.airtel_money_number,
        'moov_money_number', v_event.moov_money_number,
        'payment_instructions', v_event.payment_instructions,
        'ticket_types', coalesce((
            select jsonb_agg(
                jsonb_build_object(
                    'id', t.id,
                    'name', t.name,
                    'description', t.description,
                    'unit_price', t.unit_price,
                    'available', greatest(
                        t.quantity_total - coalesce((
                            select sum(o.quantity) from public.oria_commerce_ticket_orders o
                             where o.ticket_type_id = t.id
                               and o.payment_status in ('pending_payment', 'payment_submitted', 'paid')
                               and (o.payment_status = 'paid' or o.expires_at > now())
                        ),0),0
                    )
                )
                order by t.unit_price, t.created_at
            )
            from public.oria_commerce_ticket_types t
            where t.event_id = v_event.id and t.is_active = true
        ), '[]'::jsonb)
    ) into v_result;
    return v_result;
end;
$function$;

create or replace function public.oria_commerce_public_order_create_v1(
    p_slug text, p_ticket_type_id uuid, p_quantity integer, p_buyer_name text,
    p_buyer_phone text, p_buyer_email text, p_payment_method text,
    p_access_token_sha256 text
) returns jsonb language plpgsql security definer set search_path = pg_catalog, public
as $function$
declare
    v_event public.oria_commerce_events%rowtype;
    v_type public.oria_commerce_ticket_types%rowtype;
    v_order public.oria_commerce_ticket_orders%rowtype;
    v_customer_id uuid;
    v_phone text;
    v_reserved bigint;
    v_owner uuid;
    v_reference text;
begin
    select * into v_event from public.oria_commerce_events e
     where e.slug = p_slug and e.status = 'published' for update;
    if not found then raise exception 'Event unavailable' using errcode = 'P0002'; end if;
    if (v_event.sales_open_at is not null and now() < v_event.sales_open_at)
       or (v_event.sales_close_at is not null and now() > v_event.sales_close_at) then
        raise exception 'Ticket sales are closed' using errcode = '55000';
    end if;
    select * into v_type from public.oria_commerce_ticket_types t
     where t.id = p_ticket_type_id and t.event_id = v_event.id
       and t.business_id = v_event.business_id and t.is_active = true for update;
    if not found then raise exception 'Ticket type unavailable' using errcode = 'P0002'; end if;
    if p_quantity is null or p_quantity not between 1 and 8
       or p_buyer_name is null or char_length(btrim(p_buyer_name)) not between 1 and 160
       or p_buyer_phone is null or p_buyer_phone !~ '^[+][1-9][0-9]{7,14}$'
       or (p_buyer_email is not null and char_length(p_buyer_email) > 320)
       or p_payment_method not in ('airtel_money', 'moov_money')
       or (p_payment_method = 'airtel_money' and v_event.airtel_money_number is null)
       or (p_payment_method = 'moov_money' and v_event.moov_money_number is null)
       or p_access_token_sha256 is null or p_access_token_sha256 !~ '^[0-9a-f]{64}$' then
        raise exception 'Invalid ticket order details' using errcode = '22023';
    end if;
    if v_type.sales_open_at is not null and now() < v_type.sales_open_at
       or v_type.sales_close_at is not null and now() > v_type.sales_close_at then
        raise exception 'Ticket type sales are closed' using errcode = '55000';
    end if;
    select coalesce(sum(o.quantity),0) into v_reserved
      from public.oria_commerce_ticket_orders o
     where o.ticket_type_id = v_type.id
       and o.payment_status in ('pending_payment','payment_submitted','paid')
       and (o.payment_status = 'paid' or o.expires_at > now());
    if v_reserved + p_quantity > v_type.quantity_total then
        raise exception 'Not enough tickets available' using errcode = '22023';
    end if;

    -- Keep the event buyer in the CRM using a web-channel identity. This deliberately
    -- does not merge WhatsApp and web identities automatically.
    v_phone := btrim(p_buyer_phone);
    perform pg_advisory_xact_lock(hashtext(v_event.business_id::text), hashtext(v_phone));
    select i.customer_id into v_customer_id
      from public.oria_commerce_customer_identities i
     where i.business_id = v_event.business_id and i.channel = 'web'
       and i.identity_type = 'phone' and i.value_normalized = v_phone
     limit 1 for update;
    select b.owner_user_id into v_owner from public.oria_commerce_businesses b
     where b.id = v_event.business_id;
    if v_customer_id is null then
        insert into public.oria_commerce_customers (
            business_id, display_name, source_channel, created_by_user_id
        ) values (
            v_event.business_id, btrim(p_buyer_name), 'web', v_owner
        ) returning id into v_customer_id;
        insert into public.oria_commerce_customer_identities (
            business_id, customer_id, channel, identity_type,
            value_display, value_normalized, is_primary, created_by_user_id
        ) values (
            v_event.business_id, v_customer_id, 'web', 'phone',
            v_phone, v_phone, true, v_owner
        );
    else
        update public.oria_commerce_customers
           set display_name = case when char_length(btrim(display_name)) = 0 then btrim(p_buyer_name) else display_name end,
               updated_at = now()
         where id = v_customer_id and business_id = v_event.business_id;
    end if;

    v_reference := 'EVT-' || upper(substr(replace(gen_random_uuid()::text, '-', ''), 1, 10));
    insert into public.oria_commerce_ticket_orders (
        business_id, event_id, ticket_type_id, customer_id, reference,
        access_token_sha256, buyer_name, buyer_phone, buyer_email,
        quantity, unit_price, total_amount, currency, payment_method,
        payment_status, source, expires_at
    ) values (
        v_event.business_id, v_event.id, v_type.id, v_customer_id, v_reference,
        p_access_token_sha256, btrim(p_buyer_name), v_phone, nullif(btrim(p_buyer_email), ''),
        p_quantity, v_type.unit_price, v_type.unit_price * p_quantity, v_event.currency,
        p_payment_method, 'pending_payment', 'web', now() + interval '30 minutes'
    ) returning * into v_order;

    return jsonb_build_object(
        'id', v_order.id,
        'reference', v_order.reference,
        'buyer_name', v_order.buyer_name,
        'buyer_phone', v_order.buyer_phone,
        'quantity', v_order.quantity,
        'unit_price', v_order.unit_price,
        'total_amount', v_order.total_amount,
        'currency', v_order.currency,
        'payment_method', v_order.payment_method,
        'payment_status', v_order.payment_status,
        'expires_at', v_order.expires_at,
        'event_title', v_event.title,
        'ticket_type_name', v_type.name,
        'airtel_money_number', v_event.airtel_money_number,
        'moov_money_number', v_event.moov_money_number,
        'payment_instructions', v_event.payment_instructions
    );
end;
$function$;

create or replace function public.oria_commerce_public_order_submit_payment_v1(
    p_access_token_sha256 text, p_payment_reference text, p_payer_phone text
) returns jsonb language plpgsql security definer set search_path = pg_catalog, public
as $function$
declare v_order public.oria_commerce_ticket_orders%rowtype;
begin
    select * into v_order from public.oria_commerce_ticket_orders o
     where o.access_token_sha256 = p_access_token_sha256 for update;
    if not found then raise exception 'Order not found' using errcode = 'P0002'; end if;
    if v_order.payment_status not in ('pending_payment','rejected') then
        raise exception 'Payment details already submitted or order closed' using errcode = '55000';
    end if;
    if v_order.expires_at is not null and v_order.expires_at < now() then
        update public.oria_commerce_ticket_orders set payment_status = 'expired', updated_at = now()
         where id = v_order.id;
        raise exception 'Order payment window expired' using errcode = '55000';
    end if;
    if p_payment_reference is null or char_length(btrim(p_payment_reference)) not between 3 and 120
       or (p_payer_phone is not null and p_payer_phone !~ '^[+][1-9][0-9]{7,14}$') then
        raise exception 'Invalid payment reference' using errcode = '22023';
    end if;
    update public.oria_commerce_ticket_orders set
        payment_status = 'payment_submitted',
        payment_reference = btrim(p_payment_reference),
        payer_phone = nullif(btrim(p_payer_phone), ''),
        payment_submitted_at = now(),
        expires_at = now() + interval '24 hours',
        updated_at = now()
    where id = v_order.id returning * into v_order;
    return jsonb_build_object(
        'id', v_order.id,
        'reference', v_order.reference,
        'payment_status', v_order.payment_status,
        'payment_reference', v_order.payment_reference,
        'payment_submitted_at', v_order.payment_submitted_at,
        'expires_at', v_order.expires_at
    );
end;
$function$;

create or replace function public.oria_commerce_order_list_v1(
    p_user_id uuid, p_event_id uuid
) returns jsonb language plpgsql security definer set search_path = pg_catalog, public
as $function$
declare v_event public.oria_commerce_events%rowtype; v_result jsonb;
begin
    select * into v_event from public.oria_commerce_events e where e.id = p_event_id;
    if not found then raise exception 'Commerce event not found' using errcode = 'P0002'; end if;
    if not exists (
        select 1 from public.oria_commerce_members m
         where m.business_id = v_event.business_id and m.user_id = p_user_id and m.status = 'active'
    ) then
        raise exception 'Commerce membership required' using errcode = '42501';
    end if;
    select coalesce(jsonb_agg(
        (to_jsonb(o) - ARRAY['access_token_sha256']) || jsonb_build_object(
            'ticket_type_name', t.name,
            'tickets', (select count(*) from public.oria_commerce_tickets k where k.order_id = o.id)
        ) order by o.created_at desc
    ), '[]'::jsonb) into v_result
    from public.oria_commerce_ticket_orders o
    join public.oria_commerce_ticket_types t on t.id = o.ticket_type_id
    where o.event_id = p_event_id;
    return v_result;
end;
$function$;

create or replace function public.oria_commerce_order_create_manual_v1(
    p_user_id uuid, p_event_id uuid, p_ticket_type_id uuid, p_quantity integer,
    p_buyer_name text, p_buyer_phone text, p_payment_method text, p_payment_note text
) returns jsonb language plpgsql security definer set search_path = pg_catalog, public
as $function$
declare
    v_event public.oria_commerce_events%rowtype;
    v_type public.oria_commerce_ticket_types%rowtype;
    v_order public.oria_commerce_ticket_orders%rowtype;
    v_role text;
    v_reserved bigint;
    v_reference text;
    v_customer_id uuid;
    v_phone text;
begin
    select * into v_event from public.oria_commerce_events e where e.id = p_event_id for update;
    if not found then raise exception 'Commerce event not found' using errcode = 'P0002'; end if;
    select m.role into v_role from public.oria_commerce_members m
     where m.business_id = v_event.business_id and m.user_id = p_user_id and m.status = 'active' for update;
    if not found or v_role not in ('owner','admin','operator') then
        raise exception 'Commerce write membership required' using errcode = '42501';
    end if;
    if v_event.status not in ('draft','published') then
        raise exception 'Event not available for sales' using errcode = '55000';
    end if;
    select * into v_type from public.oria_commerce_ticket_types t
     where t.id = p_ticket_type_id and t.event_id = p_event_id and t.business_id = v_event.business_id
       and t.is_active = true for update;
    if not found then raise exception 'Ticket type not found' using errcode = 'P0002'; end if;
    if p_quantity is null or p_quantity not between 1 and 8
       or p_buyer_name is null or char_length(btrim(p_buyer_name)) not between 1 and 160
       or p_buyer_phone is null or p_buyer_phone !~ '^[+][1-9][0-9]{7,14}$'
       or p_payment_method not in ('airtel_money','moov_money','cash','other')
       or (p_payment_note is not null and char_length(p_payment_note) > 1000) then
        raise exception 'Invalid manual order details' using errcode = '22023';
    end if;
    select coalesce(sum(o.quantity),0) into v_reserved from public.oria_commerce_ticket_orders o
     where o.ticket_type_id = v_type.id
       and o.payment_status in ('pending_payment','payment_submitted','paid')
       and (o.payment_status = 'paid' or o.expires_at > now());
    if v_reserved + p_quantity > v_type.quantity_total then
        raise exception 'Not enough tickets available' using errcode = '22023';
    end if;
    -- Link manual/event-team sales to a CRM record through the manual channel.
    -- We do not auto-merge this identity with WhatsApp or web identities.
    v_phone := btrim(p_buyer_phone);
    perform pg_advisory_xact_lock(hashtext(v_event.business_id::text), hashtext(v_phone));
    select i.customer_id into v_customer_id
      from public.oria_commerce_customer_identities i
     where i.business_id = v_event.business_id and i.channel = 'manual'
       and i.identity_type = 'phone' and i.value_normalized = v_phone
     limit 1 for update;
    if v_customer_id is null then
        insert into public.oria_commerce_customers (
            business_id, display_name, source_channel, created_by_user_id
        ) values (
            v_event.business_id, btrim(p_buyer_name), 'manual', p_user_id
        ) returning id into v_customer_id;
        insert into public.oria_commerce_customer_identities (
            business_id, customer_id, channel, identity_type,
            value_display, value_normalized, is_primary, created_by_user_id
        ) values (
            v_event.business_id, v_customer_id, 'manual', 'phone',
            v_phone, v_phone, true, p_user_id
        );
    end if;

    v_reference := 'EVT-' || upper(substr(replace(gen_random_uuid()::text, '-', ''), 1, 10));
    insert into public.oria_commerce_ticket_orders (
        business_id,event_id,ticket_type_id,customer_id,reference,buyer_name,buyer_phone,
        quantity,unit_price,total_amount,currency,payment_method,payment_status,
        payment_reference,payment_note,source,created_by_user_id,expires_at
    ) values (
        v_event.business_id,v_event.id,v_type.id,v_customer_id,v_reference,btrim(p_buyer_name),v_phone,
        p_quantity,v_type.unit_price,v_type.unit_price*p_quantity,v_event.currency,
        p_payment_method,
        case when p_payment_method in ('airtel_money','moov_money') and nullif(btrim(p_payment_note),'') is not null
             then 'payment_submitted' else 'pending_payment' end,
        case when p_payment_method in ('airtel_money','moov_money') then nullif(btrim(p_payment_note),'') else null end,
        case when p_payment_method in ('airtel_money','moov_money') then null else nullif(btrim(p_payment_note),'') end,
        'manual',p_user_id,now()+interval '24 hours'
    ) returning * into v_order;
    return (to_jsonb(v_order) - ARRAY['access_token_sha256']) || jsonb_build_object('ticket_type_name',v_type.name,'event_title',v_event.title);
end;
$function$;

create or replace function public.oria_commerce_order_validate_payment_v1(
    p_user_id uuid, p_event_id uuid, p_order_id uuid,
    p_payment_reference text, p_payment_note text
) returns jsonb language plpgsql security definer set search_path = pg_catalog, public
as $function$
declare
    v_order public.oria_commerce_ticket_orders%rowtype;
    v_role text;
    v_tickets jsonb;
    v_index integer;
    v_reference text;
    v_ticket public.oria_commerce_tickets%rowtype;
begin
    select * into v_order from public.oria_commerce_ticket_orders o where o.id = p_order_id for update;
    if not found or v_order.event_id <> p_event_id then raise exception 'Ticket order not found' using errcode = 'P0002'; end if;
    select m.role into v_role from public.oria_commerce_members m
     where m.business_id = v_order.business_id and m.user_id = p_user_id and m.status = 'active' for update;
    if not found or v_role not in ('owner','admin','operator') then
        raise exception 'Commerce write membership required' using errcode = '42501';
    end if;
    if v_order.payment_status in ('cancelled','refunded','expired','rejected') then
        raise exception 'Order cannot be confirmed in its current state' using errcode = '55000';
    end if;
    v_reference := nullif(btrim(coalesce(p_payment_reference, v_order.payment_reference)), '');
    if v_order.payment_method in ('airtel_money','moov_money') and v_reference is null then
        raise exception 'Airtel/Moov payment reference is required before confirmation' using errcode = '22023';
    end if;
    if v_reference is not null and char_length(v_reference) not between 3 and 120 then
        raise exception 'Invalid payment reference' using errcode = '22023';
    end if;
    if v_order.payment_status <> 'paid' then
        if v_order.expires_at is not null and v_order.expires_at < now() then
            update public.oria_commerce_ticket_orders set payment_status = 'expired', updated_at = now()
             where id = v_order.id;
            raise exception 'Order reservation expired' using errcode = '55000';
        end if;
        update public.oria_commerce_ticket_orders set
            payment_status = 'paid', paid_at = now(),
            verified_by_user_id = p_user_id,
            payment_reference = v_reference,
            payment_note = coalesce(nullif(btrim(p_payment_note),''), payment_note),
            updated_at = now()
        where id = v_order.id returning * into v_order;
    end if;
    if not exists (select 1 from public.oria_commerce_tickets t where t.order_id = v_order.id) then
        for v_index in 1..v_order.quantity loop
            insert into public.oria_commerce_tickets (
                business_id,event_id,order_id,ticket_type_id,ticket_code,holder_name,holder_phone
            ) values (
                v_order.business_id,v_order.event_id,v_order.id,v_order.ticket_type_id,
                'TKT-' || upper(substr(replace(gen_random_uuid()::text, '-', ''), 1, 10)),
                v_order.buyer_name,v_order.buyer_phone
            ) returning * into v_ticket;
        end loop;
    end if;
    select coalesce(jsonb_agg(to_jsonb(t) order by t.issued_at,t.ticket_code),'[]'::jsonb)
      into v_tickets from public.oria_commerce_tickets t where t.order_id = v_order.id;
    return (to_jsonb(v_order) - ARRAY['access_token_sha256']) || jsonb_build_object(
        'tickets', v_tickets,
        'event_title', (select e.title from public.oria_commerce_events e where e.id = v_order.event_id),
        'ticket_type_name', (select t.name from public.oria_commerce_ticket_types t where t.id = v_order.ticket_type_id)
    );
end;
$function$;

create or replace function public.oria_commerce_public_order_get_v1(p_access_token_sha256 text)
returns jsonb language plpgsql security definer set search_path = pg_catalog, public
as $function$
declare v_order public.oria_commerce_ticket_orders%rowtype; v_event public.oria_commerce_events%rowtype;
    v_ticket_type public.oria_commerce_ticket_types%rowtype; v_tickets jsonb;
begin
    select * into v_order from public.oria_commerce_ticket_orders o
     where o.access_token_sha256 = p_access_token_sha256;
    if not found then raise exception 'Order not found' using errcode = 'P0002'; end if;
    select * into v_event from public.oria_commerce_events e where e.id = v_order.event_id;
    select * into v_ticket_type from public.oria_commerce_ticket_types t where t.id = v_order.ticket_type_id;
    select coalesce(jsonb_agg(jsonb_build_object(
        'id',t.id,'ticket_code',t.ticket_code,'qr_token',t.qr_token,'holder_name',t.holder_name,
        'status',t.status,'checked_in_at',t.checked_in_at
    ) order by t.ticket_code),'[]'::jsonb) into v_tickets
      from public.oria_commerce_tickets t where t.order_id = v_order.id;
    return jsonb_build_object(
        'order', jsonb_build_object(
            'reference',v_order.reference,'buyer_name',v_order.buyer_name,'buyer_phone',v_order.buyer_phone,
            'quantity',v_order.quantity,'total_amount',v_order.total_amount,
            'currency',v_order.currency,'payment_method',v_order.payment_method,
            'payment_status',v_order.payment_status,'payment_reference',v_order.payment_reference,
            'created_at',v_order.created_at
        ),
        'event', jsonb_build_object(
            'title',v_event.title,'slug',v_event.slug,'venue',v_event.venue,
            'starts_at',v_event.starts_at,'timezone',v_event.timezone
        ),
        'ticket_type',jsonb_build_object('name',v_ticket_type.name),
        'tickets',case when v_order.payment_status = 'paid' then v_tickets else '[]'::jsonb end
    );
end;
$function$;

create or replace function public.oria_commerce_order_get_v1(
    p_user_id uuid, p_event_id uuid, p_order_id uuid
) returns jsonb language plpgsql security definer set search_path = pg_catalog, public
as $function$
declare
    v_event public.oria_commerce_events%rowtype;
    v_order public.oria_commerce_ticket_orders%rowtype;
    v_type public.oria_commerce_ticket_types%rowtype;
    v_tickets jsonb;
begin
    select * into v_event from public.oria_commerce_events e where e.id = p_event_id;
    if not found then raise exception 'Event not found' using errcode = 'P0002'; end if;
    if not exists (
        select 1 from public.oria_commerce_members m
         where m.business_id = v_event.business_id and m.user_id = p_user_id and m.status = 'active'
    ) then
        raise exception 'Commerce membership required' using errcode = '42501';
    end if;
    select * into v_order from public.oria_commerce_ticket_orders o
     where o.id = p_order_id and o.event_id = p_event_id and o.business_id = v_event.business_id;
    if not found then raise exception 'Ticket order not found' using errcode = 'P0002'; end if;
    select * into v_type from public.oria_commerce_ticket_types t where t.id = v_order.ticket_type_id;
    select coalesce(jsonb_agg(to_jsonb(t) order by t.ticket_code),'[]'::jsonb)
      into v_tickets from public.oria_commerce_tickets t where t.order_id = v_order.id;
    return jsonb_build_object(
        'order', to_jsonb(v_order) - ARRAY['access_token_sha256'],
        'event', jsonb_build_object(
            'title',v_event.title,'slug',v_event.slug,'venue',v_event.venue,
            'starts_at',v_event.starts_at,'timezone',v_event.timezone
        ),
        'ticket_type', jsonb_build_object('name',v_type.name),
        'tickets',v_tickets
    );
end;
$function$;

create or replace function public.oria_commerce_order_reject_payment_v1(
    p_user_id uuid, p_event_id uuid, p_order_id uuid, p_note text
) returns jsonb language plpgsql security definer set search_path = pg_catalog, public
as $function$
declare
    v_event public.oria_commerce_events%rowtype;
    v_order public.oria_commerce_ticket_orders%rowtype;
    v_role text;
begin
    select * into v_event from public.oria_commerce_events e where e.id = p_event_id;
    if not found then raise exception 'Event not found' using errcode = 'P0002'; end if;
    select * into v_order from public.oria_commerce_ticket_orders o
     where o.id = p_order_id and o.event_id = p_event_id and o.business_id = v_event.business_id
     for update;
    if not found then raise exception 'Ticket order not found' using errcode = 'P0002'; end if;
    select m.role into v_role from public.oria_commerce_members m
     where m.business_id = v_order.business_id and m.user_id = p_user_id and m.status = 'active' for update;
    if not found or v_role not in ('owner','admin','operator') then
        raise exception 'Commerce write membership required' using errcode = '42501';
    end if;
    if v_order.payment_status not in ('pending_payment','payment_submitted') then
        raise exception 'Order cannot be rejected in its current state' using errcode = '55000';
    end if;
    update public.oria_commerce_ticket_orders set
        payment_status = 'rejected',
        payment_note = coalesce(nullif(btrim(p_note),''), payment_note),
        expires_at = now() + interval '24 hours',
        updated_at = now()
    where id = v_order.id returning * into v_order;
    return to_jsonb(v_order) - ARRAY['access_token_sha256'];
end;
$function$;

create or replace function public.oria_commerce_ticket_checkin_v1(
    p_user_id uuid, p_event_id uuid, p_qr_token uuid
) returns jsonb language plpgsql security definer set search_path = pg_catalog, public
as $function$
declare
    v_event public.oria_commerce_events%rowtype;
    v_ticket public.oria_commerce_tickets%rowtype;
    v_role text;
begin
    select * into v_event from public.oria_commerce_events e where e.id = p_event_id;
    if not found then raise exception 'Event not found' using errcode = 'P0002'; end if;
    select m.role into v_role from public.oria_commerce_members m
     where m.business_id = v_event.business_id and m.user_id = p_user_id and m.status = 'active' for update;
    if not found or v_role not in ('owner','admin','operator') then
        raise exception 'Commerce check-in permission required' using errcode = '42501';
    end if;
    select * into v_ticket from public.oria_commerce_tickets t
     where t.event_id = p_event_id and t.qr_token = p_qr_token for update;
    if not found then return jsonb_build_object('result','invalid'); end if;
    if v_ticket.status = 'checked_in' then
        return jsonb_build_object(
            'result','already_used','ticket_code',v_ticket.ticket_code,
            'holder_name',v_ticket.holder_name,'checked_in_at',v_ticket.checked_in_at
        );
    end if;
    if v_ticket.status <> 'valid' then
        return jsonb_build_object('result','invalidated','ticket_code',v_ticket.ticket_code,'status',v_ticket.status);
    end if;
    update public.oria_commerce_tickets set
        status = 'checked_in', checked_in_at = now(), checked_in_by_user_id = p_user_id
    where id = v_ticket.id returning * into v_ticket;
    return jsonb_build_object(
        'result','accepted','ticket_code',v_ticket.ticket_code,
        'holder_name',v_ticket.holder_name,'checked_in_at',v_ticket.checked_in_at
    );
end;
$function$;

-- Private RPC execution: backend only.
revoke all on function public.oria_commerce_event_create_v1(uuid,uuid,text,text,text,text,timestamptz,timestamptz,timestamptz,timestamptz,text,text,text) from public, anon, authenticated;
revoke all on function public.oria_commerce_event_list_v1(uuid,uuid) from public, anon, authenticated;
revoke all on function public.oria_commerce_event_get_v1(uuid,uuid) from public, anon, authenticated;
revoke all on function public.oria_commerce_event_update_v1(uuid,uuid,text,text,text,timestamptz,timestamptz,timestamptz,timestamptz,text,text,text) from public, anon, authenticated;
revoke all on function public.oria_commerce_event_set_status_v1(uuid,uuid,text) from public, anon, authenticated;
revoke all on function public.oria_commerce_ticket_type_create_v1(uuid,uuid,text,text,bigint,integer) from public, anon, authenticated;
revoke all on function public.oria_commerce_ticket_types_list_v1(uuid,uuid) from public, anon, authenticated;
revoke all on function public.oria_commerce_event_public_get_v1(text) from public, anon, authenticated;
revoke all on function public.oria_commerce_public_order_create_v1(text,uuid,integer,text,text,text,text,text) from public, anon, authenticated;
revoke all on function public.oria_commerce_public_order_submit_payment_v1(text,text,text) from public, anon, authenticated;
revoke all on function public.oria_commerce_order_list_v1(uuid,uuid) from public, anon, authenticated;
revoke all on function public.oria_commerce_order_create_manual_v1(uuid,uuid,uuid,integer,text,text,text,text) from public, anon, authenticated;
revoke all on function public.oria_commerce_order_validate_payment_v1(uuid,uuid,uuid,text,text) from public, anon, authenticated;
revoke all on function public.oria_commerce_order_get_v1(uuid,uuid,uuid) from public, anon, authenticated;
revoke all on function public.oria_commerce_order_reject_payment_v1(uuid,uuid,uuid,text) from public, anon, authenticated;
revoke all on function public.oria_commerce_public_order_get_v1(text) from public, anon, authenticated;
revoke all on function public.oria_commerce_ticket_checkin_v1(uuid,uuid,uuid) from public, anon, authenticated;

grant execute on function public.oria_commerce_event_create_v1(uuid,uuid,text,text,text,text,timestamptz,timestamptz,timestamptz,timestamptz,text,text,text) to service_role;
grant execute on function public.oria_commerce_event_list_v1(uuid,uuid) to service_role;
grant execute on function public.oria_commerce_event_get_v1(uuid,uuid) to service_role;
grant execute on function public.oria_commerce_event_update_v1(uuid,uuid,text,text,text,timestamptz,timestamptz,timestamptz,timestamptz,text,text,text) to service_role;
grant execute on function public.oria_commerce_event_set_status_v1(uuid,uuid,text) to service_role;
grant execute on function public.oria_commerce_ticket_type_create_v1(uuid,uuid,text,text,bigint,integer) to service_role;
grant execute on function public.oria_commerce_ticket_types_list_v1(uuid,uuid) to service_role;
grant execute on function public.oria_commerce_event_public_get_v1(text) to service_role;
grant execute on function public.oria_commerce_public_order_create_v1(text,uuid,integer,text,text,text,text,text) to service_role;
grant execute on function public.oria_commerce_public_order_submit_payment_v1(text,text,text) to service_role;
grant execute on function public.oria_commerce_order_list_v1(uuid,uuid) to service_role;
grant execute on function public.oria_commerce_order_create_manual_v1(uuid,uuid,uuid,integer,text,text,text,text) to service_role;
grant execute on function public.oria_commerce_order_validate_payment_v1(uuid,uuid,uuid,text,text) to service_role;
grant execute on function public.oria_commerce_order_get_v1(uuid,uuid,uuid) to service_role;
grant execute on function public.oria_commerce_order_reject_payment_v1(uuid,uuid,uuid,text) to service_role;
grant execute on function public.oria_commerce_public_order_get_v1(text) to service_role;
grant execute on function public.oria_commerce_ticket_checkin_v1(uuid,uuid,uuid) to service_role;

commit;
 then
        raise exception 'Invalid ticket order details' using errcode = '22023';
    end if;
    if v_type.sales_open_at is not null and now() < v_type.sales_open_at
       or v_type.sales_close_at is not null and now() > v_type.sales_close_at then
        raise exception 'Ticket type sales are closed' using errcode = '55000';
    end if;
    select coalesce(sum(o.quantity),0) into v_reserved
      from public.oria_commerce_ticket_orders o
     where o.ticket_type_id = v_type.id
       and o.payment_status in ('pending_payment','payment_submitted','paid')
       and (o.payment_status = 'paid' or o.expires_at > now());
    if v_reserved + p_quantity > v_type.quantity_total then
        raise exception 'Not enough tickets available' using errcode = '22023';
    end if;

    -- Keep the event buyer in the CRM using a web-channel identity. This deliberately
    -- does not merge WhatsApp and web identities automatically.
    v_phone := btrim(p_buyer_phone);
    perform pg_advisory_xact_lock(hashtext(v_event.business_id::text), hashtext(v_phone));
    select i.customer_id into v_customer_id
      from public.oria_commerce_customer_identities i
     where i.business_id = v_event.business_id and i.channel = 'web'
       and i.identity_type = 'phone' and i.value_normalized = v_phone
     limit 1 for update;
    select b.owner_user_id into v_owner from public.oria_commerce_businesses b
     where b.id = v_event.business_id;
    if v_customer_id is null then
        insert into public.oria_commerce_customers (
            business_id, display_name, source_channel, created_by_user_id
        ) values (
            v_event.business_id, btrim(p_buyer_name), 'web', v_owner
        ) returning id into v_customer_id;
        insert into public.oria_commerce_customer_identities (
            business_id, customer_id, channel, identity_type,
            value_display, value_normalized, is_primary, created_by_user_id
        ) values (
            v_event.business_id, v_customer_id, 'web', 'phone',
            v_phone, v_phone, true, v_owner
        );
    else
        update public.oria_commerce_customers
           set display_name = case when char_length(btrim(display_name)) = 0 then btrim(p_buyer_name) else display_name end,
               updated_at = now()
         where id = v_customer_id and business_id = v_event.business_id;
    end if;

    v_reference := 'EVT-' || upper(substr(replace(gen_random_uuid()::text, '-', ''), 1, 10));
    insert into public.oria_commerce_ticket_orders (
        business_id, event_id, ticket_type_id, customer_id, reference,
        access_token_sha256, buyer_name, buyer_phone, buyer_email,
        quantity, unit_price, total_amount, currency, payment_method,
        payment_status, source, expires_at
    ) values (
        v_event.business_id, v_event.id, v_type.id, v_customer_id, v_reference,
        p_access_token_sha256, btrim(p_buyer_name), v_phone, nullif(btrim(p_buyer_email), ''),
        p_quantity, v_type.unit_price, v_type.unit_price * p_quantity, v_event.currency,
        p_payment_method, 'pending_payment', 'web', now() + interval '30 minutes'
    ) returning * into v_order;

    return jsonb_build_object(
        'id', v_order.id,
        'reference', v_order.reference,
        'buyer_name', v_order.buyer_name,
        'buyer_phone', v_order.buyer_phone,
        'quantity', v_order.quantity,
        'unit_price', v_order.unit_price,
        'total_amount', v_order.total_amount,
        'currency', v_order.currency,
        'payment_method', v_order.payment_method,
        'payment_status', v_order.payment_status,
        'expires_at', v_order.expires_at,
        'event_title', v_event.title,
        'ticket_type_name', v_type.name,
        'airtel_money_number', v_event.airtel_money_number,
        'moov_money_number', v_event.moov_money_number,
        'payment_instructions', v_event.payment_instructions
    );
end;
$function$;

create or replace function public.oria_commerce_public_order_submit_payment_v1(
    p_access_token_sha256 text, p_payment_reference text, p_payer_phone text
) returns jsonb language plpgsql security definer set search_path = pg_catalog, public
as $function$
declare v_order public.oria_commerce_ticket_orders%rowtype;
begin
    select * into v_order from public.oria_commerce_ticket_orders o
     where o.access_token_sha256 = p_access_token_sha256 for update;
    if not found then raise exception 'Order not found' using errcode = 'P0002'; end if;
    if v_order.payment_status not in ('pending_payment','rejected') then
        raise exception 'Payment details already submitted or order closed' using errcode = '55000';
    end if;
    if v_order.expires_at is not null and v_order.expires_at < now() then
        update public.oria_commerce_ticket_orders set payment_status = 'expired', updated_at = now()
         where id = v_order.id;
        raise exception 'Order payment window expired' using errcode = '55000';
    end if;
    if p_payment_reference is null or char_length(btrim(p_payment_reference)) not between 3 and 120
       or (p_payer_phone is not null and p_payer_phone !~ '^[+][1-9][0-9]{7,14}$') then
        raise exception 'Invalid payment reference' using errcode = '22023';
    end if;
    update public.oria_commerce_ticket_orders set
        payment_status = 'payment_submitted',
        payment_reference = btrim(p_payment_reference),
        payer_phone = nullif(btrim(p_payer_phone), ''),
        payment_submitted_at = now(),
        expires_at = now() + interval '24 hours',
        updated_at = now()
    where id = v_order.id returning * into v_order;
    return jsonb_build_object(
        'id', v_order.id,
        'reference', v_order.reference,
        'payment_status', v_order.payment_status,
        'payment_reference', v_order.payment_reference,
        'payment_submitted_at', v_order.payment_submitted_at,
        'expires_at', v_order.expires_at
    );
end;
$function$;

create or replace function public.oria_commerce_order_list_v1(
    p_user_id uuid, p_event_id uuid
) returns jsonb language plpgsql security definer set search_path = pg_catalog, public
as $function$
declare v_event public.oria_commerce_events%rowtype; v_result jsonb;
begin
    select * into v_event from public.oria_commerce_events e where e.id = p_event_id;
    if not found then raise exception 'Commerce event not found' using errcode = 'P0002'; end if;
    if not exists (
        select 1 from public.oria_commerce_members m
         where m.business_id = v_event.business_id and m.user_id = p_user_id and m.status = 'active'
    ) then
        raise exception 'Commerce membership required' using errcode = '42501';
    end if;
    select coalesce(jsonb_agg(
        (to_jsonb(o) - ARRAY['access_token_sha256']) || jsonb_build_object(
            'ticket_type_name', t.name,
            'tickets', (select count(*) from public.oria_commerce_tickets k where k.order_id = o.id)
        ) order by o.created_at desc
    ), '[]'::jsonb) into v_result
    from public.oria_commerce_ticket_orders o
    join public.oria_commerce_ticket_types t on t.id = o.ticket_type_id
    where o.event_id = p_event_id;
    return v_result;
end;
$function$;

create or replace function public.oria_commerce_order_create_manual_v1(
    p_user_id uuid, p_event_id uuid, p_ticket_type_id uuid, p_quantity integer,
    p_buyer_name text, p_buyer_phone text, p_payment_method text, p_payment_note text
) returns jsonb language plpgsql security definer set search_path = pg_catalog, public
as $function$
declare
    v_event public.oria_commerce_events%rowtype;
    v_type public.oria_commerce_ticket_types%rowtype;
    v_order public.oria_commerce_ticket_orders%rowtype;
    v_role text;
    v_reserved bigint;
    v_reference text;
    v_customer_id uuid;
    v_phone text;
begin
    select * into v_event from public.oria_commerce_events e where e.id = p_event_id for update;
    if not found then raise exception 'Commerce event not found' using errcode = 'P0002'; end if;
    select m.role into v_role from public.oria_commerce_members m
     where m.business_id = v_event.business_id and m.user_id = p_user_id and m.status = 'active' for update;
    if not found or v_role not in ('owner','admin','operator') then
        raise exception 'Commerce write membership required' using errcode = '42501';
    end if;
    if v_event.status not in ('draft','published') then
        raise exception 'Event not available for sales' using errcode = '55000';
    end if;
    select * into v_type from public.oria_commerce_ticket_types t
     where t.id = p_ticket_type_id and t.event_id = p_event_id and t.business_id = v_event.business_id
       and t.is_active = true for update;
    if not found then raise exception 'Ticket type not found' using errcode = 'P0002'; end if;
    if p_quantity is null or p_quantity not between 1 and 8
       or p_buyer_name is null or char_length(btrim(p_buyer_name)) not between 1 and 160
       or p_buyer_phone is null or p_buyer_phone !~ '^[+][1-9][0-9]{7,14}$'
       or p_payment_method not in ('airtel_money','moov_money','cash','other')
       or (p_payment_note is not null and char_length(p_payment_note) > 1000) then
        raise exception 'Invalid manual order details' using errcode = '22023';
    end if;
    select coalesce(sum(o.quantity),0) into v_reserved from public.oria_commerce_ticket_orders o
     where o.ticket_type_id = v_type.id
       and o.payment_status in ('pending_payment','payment_submitted','paid')
       and (o.payment_status = 'paid' or o.expires_at > now());
    if v_reserved + p_quantity > v_type.quantity_total then
        raise exception 'Not enough tickets available' using errcode = '22023';
    end if;
    -- Link manual/event-team sales to a CRM record through the manual channel.
    -- We do not auto-merge this identity with WhatsApp or web identities.
    v_phone := btrim(p_buyer_phone);
    perform pg_advisory_xact_lock(hashtext(v_event.business_id::text), hashtext(v_phone));
    select i.customer_id into v_customer_id
      from public.oria_commerce_customer_identities i
     where i.business_id = v_event.business_id and i.channel = 'manual'
       and i.identity_type = 'phone' and i.value_normalized = v_phone
     limit 1 for update;
    if v_customer_id is null then
        insert into public.oria_commerce_customers (
            business_id, display_name, source_channel, created_by_user_id
        ) values (
            v_event.business_id, btrim(p_buyer_name), 'manual', p_user_id
        ) returning id into v_customer_id;
        insert into public.oria_commerce_customer_identities (
            business_id, customer_id, channel, identity_type,
            value_display, value_normalized, is_primary, created_by_user_id
        ) values (
            v_event.business_id, v_customer_id, 'manual', 'phone',
            v_phone, v_phone, true, p_user_id
        );
    end if;

    v_reference := 'EVT-' || upper(substr(replace(gen_random_uuid()::text, '-', ''), 1, 10));
    insert into public.oria_commerce_ticket_orders (
        business_id,event_id,ticket_type_id,customer_id,reference,buyer_name,buyer_phone,
        quantity,unit_price,total_amount,currency,payment_method,payment_status,
        payment_reference,payment_note,source,created_by_user_id,expires_at
    ) values (
        v_event.business_id,v_event.id,v_type.id,v_customer_id,v_reference,btrim(p_buyer_name),v_phone,
        p_quantity,v_type.unit_price,v_type.unit_price*p_quantity,v_event.currency,
        p_payment_method,
        case when p_payment_method in ('airtel_money','moov_money') and nullif(btrim(p_payment_note),'') is not null
             then 'payment_submitted' else 'pending_payment' end,
        case when p_payment_method in ('airtel_money','moov_money') then nullif(btrim(p_payment_note),'') else null end,
        case when p_payment_method in ('airtel_money','moov_money') then null else nullif(btrim(p_payment_note),'') end,
        'manual',p_user_id,now()+interval '24 hours'
    ) returning * into v_order;
    return (to_jsonb(v_order) - ARRAY['access_token_sha256']) || jsonb_build_object('ticket_type_name',v_type.name,'event_title',v_event.title);
end;
$function$;

create or replace function public.oria_commerce_order_validate_payment_v1(
    p_user_id uuid, p_event_id uuid, p_order_id uuid,
    p_payment_reference text, p_payment_note text
) returns jsonb language plpgsql security definer set search_path = pg_catalog, public
as $function$
declare
    v_order public.oria_commerce_ticket_orders%rowtype;
    v_role text;
    v_tickets jsonb;
    v_index integer;
    v_reference text;
    v_ticket public.oria_commerce_tickets%rowtype;
begin
    select * into v_order from public.oria_commerce_ticket_orders o where o.id = p_order_id for update;
    if not found or v_order.event_id <> p_event_id then raise exception 'Ticket order not found' using errcode = 'P0002'; end if;
    select m.role into v_role from public.oria_commerce_members m
     where m.business_id = v_order.business_id and m.user_id = p_user_id and m.status = 'active' for update;
    if not found or v_role not in ('owner','admin','operator') then
        raise exception 'Commerce write membership required' using errcode = '42501';
    end if;
    if v_order.payment_status in ('cancelled','refunded','expired','rejected') then
        raise exception 'Order cannot be confirmed in its current state' using errcode = '55000';
    end if;
    v_reference := nullif(btrim(coalesce(p_payment_reference, v_order.payment_reference)), '');
    if v_order.payment_method in ('airtel_money','moov_money') and v_reference is null then
        raise exception 'Airtel/Moov payment reference is required before confirmation' using errcode = '22023';
    end if;
    if v_reference is not null and char_length(v_reference) not between 3 and 120 then
        raise exception 'Invalid payment reference' using errcode = '22023';
    end if;
    if v_order.payment_status <> 'paid' then
        if v_order.expires_at is not null and v_order.expires_at < now() then
            update public.oria_commerce_ticket_orders set payment_status = 'expired', updated_at = now()
             where id = v_order.id;
            raise exception 'Order reservation expired' using errcode = '55000';
        end if;
        update public.oria_commerce_ticket_orders set
            payment_status = 'paid', paid_at = now(),
            verified_by_user_id = p_user_id,
            payment_reference = v_reference,
            payment_note = coalesce(nullif(btrim(p_payment_note),''), payment_note),
            updated_at = now()
        where id = v_order.id returning * into v_order;
    end if;
    if not exists (select 1 from public.oria_commerce_tickets t where t.order_id = v_order.id) then
        for v_index in 1..v_order.quantity loop
            insert into public.oria_commerce_tickets (
                business_id,event_id,order_id,ticket_type_id,ticket_code,holder_name,holder_phone
            ) values (
                v_order.business_id,v_order.event_id,v_order.id,v_order.ticket_type_id,
                'TKT-' || upper(substr(replace(gen_random_uuid()::text, '-', ''), 1, 10)),
                v_order.buyer_name,v_order.buyer_phone
            ) returning * into v_ticket;
        end loop;
    end if;
    select coalesce(jsonb_agg(to_jsonb(t) order by t.issued_at,t.ticket_code),'[]'::jsonb)
      into v_tickets from public.oria_commerce_tickets t where t.order_id = v_order.id;
    return (to_jsonb(v_order) - ARRAY['access_token_sha256']) || jsonb_build_object(
        'tickets', v_tickets,
        'event_title', (select e.title from public.oria_commerce_events e where e.id = v_order.event_id),
        'ticket_type_name', (select t.name from public.oria_commerce_ticket_types t where t.id = v_order.ticket_type_id)
    );
end;
$function$;

create or replace function public.oria_commerce_public_order_get_v1(p_access_token_sha256 text)
returns jsonb language plpgsql security definer set search_path = pg_catalog, public
as $function$
declare v_order public.oria_commerce_ticket_orders%rowtype; v_event public.oria_commerce_events%rowtype;
    v_ticket_type public.oria_commerce_ticket_types%rowtype; v_tickets jsonb;
begin
    select * into v_order from public.oria_commerce_ticket_orders o
     where o.access_token_sha256 = p_access_token_sha256;
    if not found then raise exception 'Order not found' using errcode = 'P0002'; end if;
    select * into v_event from public.oria_commerce_events e where e.id = v_order.event_id;
    select * into v_ticket_type from public.oria_commerce_ticket_types t where t.id = v_order.ticket_type_id;
    select coalesce(jsonb_agg(jsonb_build_object(
        'id',t.id,'ticket_code',t.ticket_code,'qr_token',t.qr_token,'holder_name',t.holder_name,
        'status',t.status,'checked_in_at',t.checked_in_at
    ) order by t.ticket_code),'[]'::jsonb) into v_tickets
      from public.oria_commerce_tickets t where t.order_id = v_order.id;
    return jsonb_build_object(
        'order', jsonb_build_object(
            'reference',v_order.reference,'buyer_name',v_order.buyer_name,'buyer_phone',v_order.buyer_phone,
            'quantity',v_order.quantity,'total_amount',v_order.total_amount,
            'currency',v_order.currency,'payment_method',v_order.payment_method,
            'payment_status',v_order.payment_status,'payment_reference',v_order.payment_reference,
            'created_at',v_order.created_at
        ),
        'event', jsonb_build_object(
            'title',v_event.title,'slug',v_event.slug,'venue',v_event.venue,
            'starts_at',v_event.starts_at,'timezone',v_event.timezone
        ),
        'ticket_type',jsonb_build_object('name',v_ticket_type.name),
        'tickets',case when v_order.payment_status = 'paid' then v_tickets else '[]'::jsonb end
    );
end;
$function$;

create or replace function public.oria_commerce_order_get_v1(
    p_user_id uuid, p_event_id uuid, p_order_id uuid
) returns jsonb language plpgsql security definer set search_path = pg_catalog, public
as $function$
declare
    v_event public.oria_commerce_events%rowtype;
    v_order public.oria_commerce_ticket_orders%rowtype;
    v_type public.oria_commerce_ticket_types%rowtype;
    v_tickets jsonb;
begin
    select * into v_event from public.oria_commerce_events e where e.id = p_event_id;
    if not found then raise exception 'Event not found' using errcode = 'P0002'; end if;
    if not exists (
        select 1 from public.oria_commerce_members m
         where m.business_id = v_event.business_id and m.user_id = p_user_id and m.status = 'active'
    ) then
        raise exception 'Commerce membership required' using errcode = '42501';
    end if;
    select * into v_order from public.oria_commerce_ticket_orders o
     where o.id = p_order_id and o.event_id = p_event_id and o.business_id = v_event.business_id;
    if not found then raise exception 'Ticket order not found' using errcode = 'P0002'; end if;
    select * into v_type from public.oria_commerce_ticket_types t where t.id = v_order.ticket_type_id;
    select coalesce(jsonb_agg(to_jsonb(t) order by t.ticket_code),'[]'::jsonb)
      into v_tickets from public.oria_commerce_tickets t where t.order_id = v_order.id;
    return jsonb_build_object(
        'order', to_jsonb(v_order) - ARRAY['access_token_sha256'],
        'event', jsonb_build_object(
            'title',v_event.title,'slug',v_event.slug,'venue',v_event.venue,
            'starts_at',v_event.starts_at,'timezone',v_event.timezone
        ),
        'ticket_type', jsonb_build_object('name',v_type.name),
        'tickets',v_tickets
    );
end;
$function$;

create or replace function public.oria_commerce_order_reject_payment_v1(
    p_user_id uuid, p_event_id uuid, p_order_id uuid, p_note text
) returns jsonb language plpgsql security definer set search_path = pg_catalog, public
as $function$
declare
    v_event public.oria_commerce_events%rowtype;
    v_order public.oria_commerce_ticket_orders%rowtype;
    v_role text;
begin
    select * into v_event from public.oria_commerce_events e where e.id = p_event_id;
    if not found then raise exception 'Event not found' using errcode = 'P0002'; end if;
    select * into v_order from public.oria_commerce_ticket_orders o
     where o.id = p_order_id and o.event_id = p_event_id and o.business_id = v_event.business_id
     for update;
    if not found then raise exception 'Ticket order not found' using errcode = 'P0002'; end if;
    select m.role into v_role from public.oria_commerce_members m
     where m.business_id = v_order.business_id and m.user_id = p_user_id and m.status = 'active' for update;
    if not found or v_role not in ('owner','admin','operator') then
        raise exception 'Commerce write membership required' using errcode = '42501';
    end if;
    if v_order.payment_status not in ('pending_payment','payment_submitted') then
        raise exception 'Order cannot be rejected in its current state' using errcode = '55000';
    end if;
    update public.oria_commerce_ticket_orders set
        payment_status = 'rejected',
        payment_note = coalesce(nullif(btrim(p_note),''), payment_note),
        expires_at = now() + interval '24 hours',
        updated_at = now()
    where id = v_order.id returning * into v_order;
    return to_jsonb(v_order) - ARRAY['access_token_sha256'];
end;
$function$;

create or replace function public.oria_commerce_ticket_checkin_v1(
    p_user_id uuid, p_event_id uuid, p_qr_token uuid
) returns jsonb language plpgsql security definer set search_path = pg_catalog, public
as $function$
declare
    v_event public.oria_commerce_events%rowtype;
    v_ticket public.oria_commerce_tickets%rowtype;
    v_role text;
begin
    select * into v_event from public.oria_commerce_events e where e.id = p_event_id;
    if not found then raise exception 'Event not found' using errcode = 'P0002'; end if;
    select m.role into v_role from public.oria_commerce_members m
     where m.business_id = v_event.business_id and m.user_id = p_user_id and m.status = 'active' for update;
    if not found or v_role not in ('owner','admin','operator') then
        raise exception 'Commerce check-in permission required' using errcode = '42501';
    end if;
    select * into v_ticket from public.oria_commerce_tickets t
     where t.event_id = p_event_id and t.qr_token = p_qr_token for update;
    if not found then return jsonb_build_object('result','invalid'); end if;
    if v_ticket.status = 'checked_in' then
        return jsonb_build_object(
            'result','already_used','ticket_code',v_ticket.ticket_code,
            'holder_name',v_ticket.holder_name,'checked_in_at',v_ticket.checked_in_at
        );
    end if;
    if v_ticket.status <> 'valid' then
        return jsonb_build_object('result','invalidated','ticket_code',v_ticket.ticket_code,'status',v_ticket.status);
    end if;
    update public.oria_commerce_tickets set
        status = 'checked_in', checked_in_at = now(), checked_in_by_user_id = p_user_id
    where id = v_ticket.id returning * into v_ticket;
    return jsonb_build_object(
        'result','accepted','ticket_code',v_ticket.ticket_code,
        'holder_name',v_ticket.holder_name,'checked_in_at',v_ticket.checked_in_at
    );
end;
$function$;

-- Private RPC execution: backend only.
revoke all on function public.oria_commerce_event_create_v1(uuid,uuid,text,text,text,text,timestamptz,timestamptz,timestamptz,timestamptz,text,text,text) from public, anon, authenticated;
revoke all on function public.oria_commerce_event_list_v1(uuid,uuid) from public, anon, authenticated;
revoke all on function public.oria_commerce_event_get_v1(uuid,uuid) from public, anon, authenticated;
revoke all on function public.oria_commerce_event_update_v1(uuid,uuid,text,text,text,timestamptz,timestamptz,timestamptz,timestamptz,text,text,text) from public, anon, authenticated;
revoke all on function public.oria_commerce_event_set_status_v1(uuid,uuid,text) from public, anon, authenticated;
revoke all on function public.oria_commerce_ticket_type_create_v1(uuid,uuid,text,text,bigint,integer) from public, anon, authenticated;
revoke all on function public.oria_commerce_ticket_types_list_v1(uuid,uuid) from public, anon, authenticated;
revoke all on function public.oria_commerce_event_public_get_v1(text) from public, anon, authenticated;
revoke all on function public.oria_commerce_public_order_create_v1(text,uuid,integer,text,text,text,text,text) from public, anon, authenticated;
revoke all on function public.oria_commerce_public_order_submit_payment_v1(text,text,text) from public, anon, authenticated;
revoke all on function public.oria_commerce_order_list_v1(uuid,uuid) from public, anon, authenticated;
revoke all on function public.oria_commerce_order_create_manual_v1(uuid,uuid,uuid,integer,text,text,text,text) from public, anon, authenticated;
revoke all on function public.oria_commerce_order_validate_payment_v1(uuid,uuid,uuid,text,text) from public, anon, authenticated;
revoke all on function public.oria_commerce_order_get_v1(uuid,uuid,uuid) from public, anon, authenticated;
revoke all on function public.oria_commerce_order_reject_payment_v1(uuid,uuid,uuid,text) from public, anon, authenticated;
revoke all on function public.oria_commerce_public_order_get_v1(text) from public, anon, authenticated;
revoke all on function public.oria_commerce_ticket_checkin_v1(uuid,uuid,uuid) from public, anon, authenticated;

grant execute on function public.oria_commerce_event_create_v1(uuid,uuid,text,text,text,text,timestamptz,timestamptz,timestamptz,timestamptz,text,text,text) to service_role;
grant execute on function public.oria_commerce_event_list_v1(uuid,uuid) to service_role;
grant execute on function public.oria_commerce_event_get_v1(uuid,uuid) to service_role;
grant execute on function public.oria_commerce_event_update_v1(uuid,uuid,text,text,text,timestamptz,timestamptz,timestamptz,timestamptz,text,text,text) to service_role;
grant execute on function public.oria_commerce_event_set_status_v1(uuid,uuid,text) to service_role;
grant execute on function public.oria_commerce_ticket_type_create_v1(uuid,uuid,text,text,bigint,integer) to service_role;
grant execute on function public.oria_commerce_ticket_types_list_v1(uuid,uuid) to service_role;
grant execute on function public.oria_commerce_event_public_get_v1(text) to service_role;
grant execute on function public.oria_commerce_public_order_create_v1(text,uuid,integer,text,text,text,text,text) to service_role;
grant execute on function public.oria_commerce_public_order_submit_payment_v1(text,text,text) to service_role;
grant execute on function public.oria_commerce_order_list_v1(uuid,uuid) to service_role;
grant execute on function public.oria_commerce_order_create_manual_v1(uuid,uuid,uuid,integer,text,text,text,text) to service_role;
grant execute on function public.oria_commerce_order_validate_payment_v1(uuid,uuid,uuid,text,text) to service_role;
grant execute on function public.oria_commerce_order_get_v1(uuid,uuid,uuid) to service_role;
grant execute on function public.oria_commerce_order_reject_payment_v1(uuid,uuid,uuid,text) to service_role;
grant execute on function public.oria_commerce_public_order_get_v1(text) to service_role;
grant execute on function public.oria_commerce_ticket_checkin_v1(uuid,uuid,uuid) to service_role;

commit;
 then
        raise exception 'Invalid ticket order details' using errcode = '22023';
    end if;
    if v_type.sales_open_at is not null and now() < v_type.sales_open_at
       or v_type.sales_close_at is not null and now() > v_type.sales_close_at then
        raise exception 'Ticket type sales are closed' using errcode = '55000';
    end if;
    select coalesce(sum(o.quantity),0) into v_reserved
      from public.oria_commerce_ticket_orders o
     where o.ticket_type_id = v_type.id
       and o.payment_status in ('pending_payment','payment_submitted','paid')
       and (o.payment_status = 'paid' or o.expires_at > now());
    if v_reserved + p_quantity > v_type.quantity_total then
        raise exception 'Not enough tickets available' using errcode = '22023';
    end if;

    -- Keep the event buyer in the CRM using a web-channel identity. This deliberately
    -- does not merge WhatsApp and web identities automatically.
    v_phone := btrim(p_buyer_phone);
    perform pg_advisory_xact_lock(hashtext(v_event.business_id::text), hashtext(v_phone));
    select i.customer_id into v_customer_id
      from public.oria_commerce_customer_identities i
     where i.business_id = v_event.business_id and i.channel = 'web'
       and i.identity_type = 'phone' and i.value_normalized = v_phone
     limit 1 for update;
    select b.owner_user_id into v_owner from public.oria_commerce_businesses b
     where b.id = v_event.business_id;
    if v_customer_id is null then
        insert into public.oria_commerce_customers (
            business_id, display_name, source_channel, created_by_user_id
        ) values (
            v_event.business_id, btrim(p_buyer_name), 'web', v_owner
        ) returning id into v_customer_id;
        insert into public.oria_commerce_customer_identities (
            business_id, customer_id, channel, identity_type,
            value_display, value_normalized, is_primary, created_by_user_id
        ) values (
            v_event.business_id, v_customer_id, 'web', 'phone',
            v_phone, v_phone, true, v_owner
        );
    else
        update public.oria_commerce_customers
           set display_name = case when char_length(btrim(display_name)) = 0 then btrim(p_buyer_name) else display_name end,
               updated_at = now()
         where id = v_customer_id and business_id = v_event.business_id;
    end if;

    v_reference := 'EVT-' || upper(substr(replace(gen_random_uuid()::text, '-', ''), 1, 10));
    insert into public.oria_commerce_ticket_orders (
        business_id, event_id, ticket_type_id, customer_id, reference,
        access_token_sha256, buyer_name, buyer_phone, buyer_email,
        quantity, unit_price, total_amount, currency, payment_method,
        payment_status, source, expires_at
    ) values (
        v_event.business_id, v_event.id, v_type.id, v_customer_id, v_reference,
        p_access_token_sha256, btrim(p_buyer_name), v_phone, nullif(btrim(p_buyer_email), ''),
        p_quantity, v_type.unit_price, v_type.unit_price * p_quantity, v_event.currency,
        p_payment_method, 'pending_payment', 'web', now() + interval '30 minutes'
    ) returning * into v_order;

    return jsonb_build_object(
        'id', v_order.id,
        'reference', v_order.reference,
        'buyer_name', v_order.buyer_name,
        'buyer_phone', v_order.buyer_phone,
        'quantity', v_order.quantity,
        'unit_price', v_order.unit_price,
        'total_amount', v_order.total_amount,
        'currency', v_order.currency,
        'payment_method', v_order.payment_method,
        'payment_status', v_order.payment_status,
        'expires_at', v_order.expires_at,
        'event_title', v_event.title,
        'ticket_type_name', v_type.name,
        'airtel_money_number', v_event.airtel_money_number,
        'moov_money_number', v_event.moov_money_number,
        'payment_instructions', v_event.payment_instructions
    );
end;
$function$;

create or replace function public.oria_commerce_public_order_submit_payment_v1(
    p_access_token_sha256 text, p_payment_reference text, p_payer_phone text
) returns jsonb language plpgsql security definer set search_path = pg_catalog, public
as $function$
declare v_order public.oria_commerce_ticket_orders%rowtype;
begin
    select * into v_order from public.oria_commerce_ticket_orders o
     where o.access_token_sha256 = p_access_token_sha256 for update;
    if not found then raise exception 'Order not found' using errcode = 'P0002'; end if;
    if v_order.payment_status not in ('pending_payment','rejected') then
        raise exception 'Payment details already submitted or order closed' using errcode = '55000';
    end if;
    if v_order.expires_at is not null and v_order.expires_at < now() then
        update public.oria_commerce_ticket_orders set payment_status = 'expired', updated_at = now()
         where id = v_order.id;
        raise exception 'Order payment window expired' using errcode = '55000';
    end if;
    if p_payment_reference is null or char_length(btrim(p_payment_reference)) not between 3 and 120
       or (p_payer_phone is not null and p_payer_phone !~ '^[+][1-9][0-9]{7,14}$') then
        raise exception 'Invalid payment reference' using errcode = '22023';
    end if;
    update public.oria_commerce_ticket_orders set
        payment_status = 'payment_submitted',
        payment_reference = btrim(p_payment_reference),
        payer_phone = nullif(btrim(p_payer_phone), ''),
        payment_submitted_at = now(),
        expires_at = now() + interval '24 hours',
        updated_at = now()
    where id = v_order.id returning * into v_order;
    return jsonb_build_object(
        'id', v_order.id,
        'reference', v_order.reference,
        'payment_status', v_order.payment_status,
        'payment_reference', v_order.payment_reference,
        'payment_submitted_at', v_order.payment_submitted_at,
        'expires_at', v_order.expires_at
    );
end;
$function$;

create or replace function public.oria_commerce_order_list_v1(
    p_user_id uuid, p_event_id uuid
) returns jsonb language plpgsql security definer set search_path = pg_catalog, public
as $function$
declare v_event public.oria_commerce_events%rowtype; v_result jsonb;
begin
    select * into v_event from public.oria_commerce_events e where e.id = p_event_id;
    if not found then raise exception 'Commerce event not found' using errcode = 'P0002'; end if;
    if not exists (
        select 1 from public.oria_commerce_members m
         where m.business_id = v_event.business_id and m.user_id = p_user_id and m.status = 'active'
    ) then
        raise exception 'Commerce membership required' using errcode = '42501';
    end if;
    select coalesce(jsonb_agg(
        (to_jsonb(o) - ARRAY['access_token_sha256']) || jsonb_build_object(
            'ticket_type_name', t.name,
            'tickets', (select count(*) from public.oria_commerce_tickets k where k.order_id = o.id)
        ) order by o.created_at desc
    ), '[]'::jsonb) into v_result
    from public.oria_commerce_ticket_orders o
    join public.oria_commerce_ticket_types t on t.id = o.ticket_type_id
    where o.event_id = p_event_id;
    return v_result;
end;
$function$;

create or replace function public.oria_commerce_order_create_manual_v1(
    p_user_id uuid, p_event_id uuid, p_ticket_type_id uuid, p_quantity integer,
    p_buyer_name text, p_buyer_phone text, p_payment_method text, p_payment_note text
) returns jsonb language plpgsql security definer set search_path = pg_catalog, public
as $function$
declare
    v_event public.oria_commerce_events%rowtype;
    v_type public.oria_commerce_ticket_types%rowtype;
    v_order public.oria_commerce_ticket_orders%rowtype;
    v_role text;
    v_reserved bigint;
    v_reference text;
    v_customer_id uuid;
    v_phone text;
begin
    select * into v_event from public.oria_commerce_events e where e.id = p_event_id for update;
    if not found then raise exception 'Commerce event not found' using errcode = 'P0002'; end if;
    select m.role into v_role from public.oria_commerce_members m
     where m.business_id = v_event.business_id and m.user_id = p_user_id and m.status = 'active' for update;
    if not found or v_role not in ('owner','admin','operator') then
        raise exception 'Commerce write membership required' using errcode = '42501';
    end if;
    if v_event.status not in ('draft','published') then
        raise exception 'Event not available for sales' using errcode = '55000';
    end if;
    select * into v_type from public.oria_commerce_ticket_types t
     where t.id = p_ticket_type_id and t.event_id = p_event_id and t.business_id = v_event.business_id
       and t.is_active = true for update;
    if not found then raise exception 'Ticket type not found' using errcode = 'P0002'; end if;
    if p_quantity is null or p_quantity not between 1 and 8
       or p_buyer_name is null or char_length(btrim(p_buyer_name)) not between 1 and 160
       or p_buyer_phone is null or p_buyer_phone !~ '^[+][1-9][0-9]{7,14}$'
       or p_payment_method not in ('airtel_money','moov_money','cash','other')
       or (p_payment_note is not null and char_length(p_payment_note) > 1000) then
        raise exception 'Invalid manual order details' using errcode = '22023';
    end if;
    select coalesce(sum(o.quantity),0) into v_reserved from public.oria_commerce_ticket_orders o
     where o.ticket_type_id = v_type.id
       and o.payment_status in ('pending_payment','payment_submitted','paid')
       and (o.payment_status = 'paid' or o.expires_at > now());
    if v_reserved + p_quantity > v_type.quantity_total then
        raise exception 'Not enough tickets available' using errcode = '22023';
    end if;
    -- Link manual/event-team sales to a CRM record through the manual channel.
    -- We do not auto-merge this identity with WhatsApp or web identities.
    v_phone := btrim(p_buyer_phone);
    perform pg_advisory_xact_lock(hashtext(v_event.business_id::text), hashtext(v_phone));
    select i.customer_id into v_customer_id
      from public.oria_commerce_customer_identities i
     where i.business_id = v_event.business_id and i.channel = 'manual'
       and i.identity_type = 'phone' and i.value_normalized = v_phone
     limit 1 for update;
    if v_customer_id is null then
        insert into public.oria_commerce_customers (
            business_id, display_name, source_channel, created_by_user_id
        ) values (
            v_event.business_id, btrim(p_buyer_name), 'manual', p_user_id
        ) returning id into v_customer_id;
        insert into public.oria_commerce_customer_identities (
            business_id, customer_id, channel, identity_type,
            value_display, value_normalized, is_primary, created_by_user_id
        ) values (
            v_event.business_id, v_customer_id, 'manual', 'phone',
            v_phone, v_phone, true, p_user_id
        );
    end if;

    v_reference := 'EVT-' || upper(substr(replace(gen_random_uuid()::text, '-', ''), 1, 10));
    insert into public.oria_commerce_ticket_orders (
        business_id,event_id,ticket_type_id,customer_id,reference,buyer_name,buyer_phone,
        quantity,unit_price,total_amount,currency,payment_method,payment_status,
        payment_reference,payment_note,source,created_by_user_id,expires_at
    ) values (
        v_event.business_id,v_event.id,v_type.id,v_customer_id,v_reference,btrim(p_buyer_name),v_phone,
        p_quantity,v_type.unit_price,v_type.unit_price*p_quantity,v_event.currency,
        p_payment_method,
        case when p_payment_method in ('airtel_money','moov_money') and nullif(btrim(p_payment_note),'') is not null
             then 'payment_submitted' else 'pending_payment' end,
        case when p_payment_method in ('airtel_money','moov_money') then nullif(btrim(p_payment_note),'') else null end,
        case when p_payment_method in ('airtel_money','moov_money') then null else nullif(btrim(p_payment_note),'') end,
        'manual',p_user_id,now()+interval '24 hours'
    ) returning * into v_order;
    return (to_jsonb(v_order) - ARRAY['access_token_sha256']) || jsonb_build_object('ticket_type_name',v_type.name,'event_title',v_event.title);
end;
$function$;

create or replace function public.oria_commerce_order_validate_payment_v1(
    p_user_id uuid, p_event_id uuid, p_order_id uuid,
    p_payment_reference text, p_payment_note text
) returns jsonb language plpgsql security definer set search_path = pg_catalog, public
as $function$
declare
    v_order public.oria_commerce_ticket_orders%rowtype;
    v_role text;
    v_tickets jsonb;
    v_index integer;
    v_reference text;
    v_ticket public.oria_commerce_tickets%rowtype;
begin
    select * into v_order from public.oria_commerce_ticket_orders o where o.id = p_order_id for update;
    if not found or v_order.event_id <> p_event_id then raise exception 'Ticket order not found' using errcode = 'P0002'; end if;
    select m.role into v_role from public.oria_commerce_members m
     where m.business_id = v_order.business_id and m.user_id = p_user_id and m.status = 'active' for update;
    if not found or v_role not in ('owner','admin','operator') then
        raise exception 'Commerce write membership required' using errcode = '42501';
    end if;
    if v_order.payment_status in ('cancelled','refunded','expired','rejected') then
        raise exception 'Order cannot be confirmed in its current state' using errcode = '55000';
    end if;
    v_reference := nullif(btrim(coalesce(p_payment_reference, v_order.payment_reference)), '');
    if v_order.payment_method in ('airtel_money','moov_money') and v_reference is null then
        raise exception 'Airtel/Moov payment reference is required before confirmation' using errcode = '22023';
    end if;
    if v_reference is not null and char_length(v_reference) not between 3 and 120 then
        raise exception 'Invalid payment reference' using errcode = '22023';
    end if;
    if v_order.payment_status <> 'paid' then
        if v_order.expires_at is not null and v_order.expires_at < now() then
            update public.oria_commerce_ticket_orders set payment_status = 'expired', updated_at = now()
             where id = v_order.id;
            raise exception 'Order reservation expired' using errcode = '55000';
        end if;
        update public.oria_commerce_ticket_orders set
            payment_status = 'paid', paid_at = now(),
            verified_by_user_id = p_user_id,
            payment_reference = v_reference,
            payment_note = coalesce(nullif(btrim(p_payment_note),''), payment_note),
            updated_at = now()
        where id = v_order.id returning * into v_order;
    end if;
    if not exists (select 1 from public.oria_commerce_tickets t where t.order_id = v_order.id) then
        for v_index in 1..v_order.quantity loop
            insert into public.oria_commerce_tickets (
                business_id,event_id,order_id,ticket_type_id,ticket_code,holder_name,holder_phone
            ) values (
                v_order.business_id,v_order.event_id,v_order.id,v_order.ticket_type_id,
                'TKT-' || upper(substr(replace(gen_random_uuid()::text, '-', ''), 1, 10)),
                v_order.buyer_name,v_order.buyer_phone
            ) returning * into v_ticket;
        end loop;
    end if;
    select coalesce(jsonb_agg(to_jsonb(t) order by t.issued_at,t.ticket_code),'[]'::jsonb)
      into v_tickets from public.oria_commerce_tickets t where t.order_id = v_order.id;
    return (to_jsonb(v_order) - ARRAY['access_token_sha256']) || jsonb_build_object(
        'tickets', v_tickets,
        'event_title', (select e.title from public.oria_commerce_events e where e.id = v_order.event_id),
        'ticket_type_name', (select t.name from public.oria_commerce_ticket_types t where t.id = v_order.ticket_type_id)
    );
end;
$function$;

create or replace function public.oria_commerce_public_order_get_v1(p_access_token_sha256 text)
returns jsonb language plpgsql security definer set search_path = pg_catalog, public
as $function$
declare v_order public.oria_commerce_ticket_orders%rowtype; v_event public.oria_commerce_events%rowtype;
    v_ticket_type public.oria_commerce_ticket_types%rowtype; v_tickets jsonb;
begin
    select * into v_order from public.oria_commerce_ticket_orders o
     where o.access_token_sha256 = p_access_token_sha256;
    if not found then raise exception 'Order not found' using errcode = 'P0002'; end if;
    select * into v_event from public.oria_commerce_events e where e.id = v_order.event_id;
    select * into v_ticket_type from public.oria_commerce_ticket_types t where t.id = v_order.ticket_type_id;
    select coalesce(jsonb_agg(jsonb_build_object(
        'id',t.id,'ticket_code',t.ticket_code,'qr_token',t.qr_token,'holder_name',t.holder_name,
        'status',t.status,'checked_in_at',t.checked_in_at
    ) order by t.ticket_code),'[]'::jsonb) into v_tickets
      from public.oria_commerce_tickets t where t.order_id = v_order.id;
    return jsonb_build_object(
        'order', jsonb_build_object(
            'reference',v_order.reference,'buyer_name',v_order.buyer_name,'buyer_phone',v_order.buyer_phone,
            'quantity',v_order.quantity,'total_amount',v_order.total_amount,
            'currency',v_order.currency,'payment_method',v_order.payment_method,
            'payment_status',v_order.payment_status,'payment_reference',v_order.payment_reference,
            'created_at',v_order.created_at
        ),
        'event', jsonb_build_object(
            'title',v_event.title,'slug',v_event.slug,'venue',v_event.venue,
            'starts_at',v_event.starts_at,'timezone',v_event.timezone
        ),
        'ticket_type',jsonb_build_object('name',v_ticket_type.name),
        'tickets',case when v_order.payment_status = 'paid' then v_tickets else '[]'::jsonb end
    );
end;
$function$;

create or replace function public.oria_commerce_order_get_v1(
    p_user_id uuid, p_event_id uuid, p_order_id uuid
) returns jsonb language plpgsql security definer set search_path = pg_catalog, public
as $function$
declare
    v_event public.oria_commerce_events%rowtype;
    v_order public.oria_commerce_ticket_orders%rowtype;
    v_type public.oria_commerce_ticket_types%rowtype;
    v_tickets jsonb;
begin
    select * into v_event from public.oria_commerce_events e where e.id = p_event_id;
    if not found then raise exception 'Event not found' using errcode = 'P0002'; end if;
    if not exists (
        select 1 from public.oria_commerce_members m
         where m.business_id = v_event.business_id and m.user_id = p_user_id and m.status = 'active'
    ) then
        raise exception 'Commerce membership required' using errcode = '42501';
    end if;
    select * into v_order from public.oria_commerce_ticket_orders o
     where o.id = p_order_id and o.event_id = p_event_id and o.business_id = v_event.business_id;
    if not found then raise exception 'Ticket order not found' using errcode = 'P0002'; end if;
    select * into v_type from public.oria_commerce_ticket_types t where t.id = v_order.ticket_type_id;
    select coalesce(jsonb_agg(to_jsonb(t) order by t.ticket_code),'[]'::jsonb)
      into v_tickets from public.oria_commerce_tickets t where t.order_id = v_order.id;
    return jsonb_build_object(
        'order', to_jsonb(v_order) - ARRAY['access_token_sha256'],
        'event', jsonb_build_object(
            'title',v_event.title,'slug',v_event.slug,'venue',v_event.venue,
            'starts_at',v_event.starts_at,'timezone',v_event.timezone
        ),
        'ticket_type', jsonb_build_object('name',v_type.name),
        'tickets',v_tickets
    );
end;
$function$;

create or replace function public.oria_commerce_order_reject_payment_v1(
    p_user_id uuid, p_event_id uuid, p_order_id uuid, p_note text
) returns jsonb language plpgsql security definer set search_path = pg_catalog, public
as $function$
declare
    v_event public.oria_commerce_events%rowtype;
    v_order public.oria_commerce_ticket_orders%rowtype;
    v_role text;
begin
    select * into v_event from public.oria_commerce_events e where e.id = p_event_id;
    if not found then raise exception 'Event not found' using errcode = 'P0002'; end if;
    select * into v_order from public.oria_commerce_ticket_orders o
     where o.id = p_order_id and o.event_id = p_event_id and o.business_id = v_event.business_id
     for update;
    if not found then raise exception 'Ticket order not found' using errcode = 'P0002'; end if;
    select m.role into v_role from public.oria_commerce_members m
     where m.business_id = v_order.business_id and m.user_id = p_user_id and m.status = 'active' for update;
    if not found or v_role not in ('owner','admin','operator') then
        raise exception 'Commerce write membership required' using errcode = '42501';
    end if;
    if v_order.payment_status not in ('pending_payment','payment_submitted') then
        raise exception 'Order cannot be rejected in its current state' using errcode = '55000';
    end if;
    update public.oria_commerce_ticket_orders set
        payment_status = 'rejected',
        payment_note = coalesce(nullif(btrim(p_note),''), payment_note),
        expires_at = now() + interval '24 hours',
        updated_at = now()
    where id = v_order.id returning * into v_order;
    return to_jsonb(v_order) - ARRAY['access_token_sha256'];
end;
$function$;

create or replace function public.oria_commerce_ticket_checkin_v1(
    p_user_id uuid, p_event_id uuid, p_qr_token uuid
) returns jsonb language plpgsql security definer set search_path = pg_catalog, public
as $function$
declare
    v_event public.oria_commerce_events%rowtype;
    v_ticket public.oria_commerce_tickets%rowtype;
    v_role text;
begin
    select * into v_event from public.oria_commerce_events e where e.id = p_event_id;
    if not found then raise exception 'Event not found' using errcode = 'P0002'; end if;
    select m.role into v_role from public.oria_commerce_members m
     where m.business_id = v_event.business_id and m.user_id = p_user_id and m.status = 'active' for update;
    if not found or v_role not in ('owner','admin','operator') then
        raise exception 'Commerce check-in permission required' using errcode = '42501';
    end if;
    select * into v_ticket from public.oria_commerce_tickets t
     where t.event_id = p_event_id and t.qr_token = p_qr_token for update;
    if not found then return jsonb_build_object('result','invalid'); end if;
    if v_ticket.status = 'checked_in' then
        return jsonb_build_object(
            'result','already_used','ticket_code',v_ticket.ticket_code,
            'holder_name',v_ticket.holder_name,'checked_in_at',v_ticket.checked_in_at
        );
    end if;
    if v_ticket.status <> 'valid' then
        return jsonb_build_object('result','invalidated','ticket_code',v_ticket.ticket_code,'status',v_ticket.status);
    end if;
    update public.oria_commerce_tickets set
        status = 'checked_in', checked_in_at = now(), checked_in_by_user_id = p_user_id
    where id = v_ticket.id returning * into v_ticket;
    return jsonb_build_object(
        'result','accepted','ticket_code',v_ticket.ticket_code,
        'holder_name',v_ticket.holder_name,'checked_in_at',v_ticket.checked_in_at
    );
end;
$function$;

-- Private RPC execution: backend only.
revoke all on function public.oria_commerce_event_create_v1(uuid,uuid,text,text,text,text,timestamptz,timestamptz,timestamptz,timestamptz,text,text,text) from public, anon, authenticated;
revoke all on function public.oria_commerce_event_list_v1(uuid,uuid) from public, anon, authenticated;
revoke all on function public.oria_commerce_event_get_v1(uuid,uuid) from public, anon, authenticated;
revoke all on function public.oria_commerce_event_update_v1(uuid,uuid,text,text,text,timestamptz,timestamptz,timestamptz,timestamptz,text,text,text) from public, anon, authenticated;
revoke all on function public.oria_commerce_event_set_status_v1(uuid,uuid,text) from public, anon, authenticated;
revoke all on function public.oria_commerce_ticket_type_create_v1(uuid,uuid,text,text,bigint,integer) from public, anon, authenticated;
revoke all on function public.oria_commerce_ticket_types_list_v1(uuid,uuid) from public, anon, authenticated;
revoke all on function public.oria_commerce_event_public_get_v1(text) from public, anon, authenticated;
revoke all on function public.oria_commerce_public_order_create_v1(text,uuid,integer,text,text,text,text,text) from public, anon, authenticated;
revoke all on function public.oria_commerce_public_order_submit_payment_v1(text,text,text) from public, anon, authenticated;
revoke all on function public.oria_commerce_order_list_v1(uuid,uuid) from public, anon, authenticated;
revoke all on function public.oria_commerce_order_create_manual_v1(uuid,uuid,uuid,integer,text,text,text,text) from public, anon, authenticated;
revoke all on function public.oria_commerce_order_validate_payment_v1(uuid,uuid,uuid,text,text) from public, anon, authenticated;
revoke all on function public.oria_commerce_order_get_v1(uuid,uuid,uuid) from public, anon, authenticated;
revoke all on function public.oria_commerce_order_reject_payment_v1(uuid,uuid,uuid,text) from public, anon, authenticated;
revoke all on function public.oria_commerce_public_order_get_v1(text) from public, anon, authenticated;
revoke all on function public.oria_commerce_ticket_checkin_v1(uuid,uuid,uuid) from public, anon, authenticated;

grant execute on function public.oria_commerce_event_create_v1(uuid,uuid,text,text,text,text,timestamptz,timestamptz,timestamptz,timestamptz,text,text,text) to service_role;
grant execute on function public.oria_commerce_event_list_v1(uuid,uuid) to service_role;
grant execute on function public.oria_commerce_event_get_v1(uuid,uuid) to service_role;
grant execute on function public.oria_commerce_event_update_v1(uuid,uuid,text,text,text,timestamptz,timestamptz,timestamptz,timestamptz,text,text,text) to service_role;
grant execute on function public.oria_commerce_event_set_status_v1(uuid,uuid,text) to service_role;
grant execute on function public.oria_commerce_ticket_type_create_v1(uuid,uuid,text,text,bigint,integer) to service_role;
grant execute on function public.oria_commerce_ticket_types_list_v1(uuid,uuid) to service_role;
grant execute on function public.oria_commerce_event_public_get_v1(text) to service_role;
grant execute on function public.oria_commerce_public_order_create_v1(text,uuid,integer,text,text,text,text,text) to service_role;
grant execute on function public.oria_commerce_public_order_submit_payment_v1(text,text,text) to service_role;
grant execute on function public.oria_commerce_order_list_v1(uuid,uuid) to service_role;
grant execute on function public.oria_commerce_order_create_manual_v1(uuid,uuid,uuid,integer,text,text,text,text) to service_role;
grant execute on function public.oria_commerce_order_validate_payment_v1(uuid,uuid,uuid,text,text) to service_role;
grant execute on function public.oria_commerce_order_get_v1(uuid,uuid,uuid) to service_role;
grant execute on function public.oria_commerce_order_reject_payment_v1(uuid,uuid,uuid,text) to service_role;
grant execute on function public.oria_commerce_public_order_get_v1(text) to service_role;
grant execute on function public.oria_commerce_ticket_checkin_v1(uuid,uuid,uuid) to service_role;

commit;
 then
        raise exception 'Invalid ticket order details' using errcode = '22023';
    end if;
    if v_type.sales_open_at is not null and now() < v_type.sales_open_at
       or v_type.sales_close_at is not null and now() > v_type.sales_close_at then
        raise exception 'Ticket type sales are closed' using errcode = '55000';
    end if;
    select coalesce(sum(o.quantity),0) into v_reserved
      from public.oria_commerce_ticket_orders o
     where o.ticket_type_id = v_type.id
       and o.payment_status in ('pending_payment','payment_submitted','paid')
       and (o.payment_status = 'paid' or o.expires_at > now());
    if v_reserved + p_quantity > v_type.quantity_total then
        raise exception 'Not enough tickets available' using errcode = '22023';
    end if;

    -- Keep the event buyer in the CRM using a web-channel identity. This deliberately
    -- does not merge WhatsApp and web identities automatically.
    v_phone := btrim(p_buyer_phone);
    perform pg_advisory_xact_lock(hashtext(v_event.business_id::text), hashtext(v_phone));
    select i.customer_id into v_customer_id
      from public.oria_commerce_customer_identities i
     where i.business_id = v_event.business_id and i.channel = 'web'
       and i.identity_type = 'phone' and i.value_normalized = v_phone
     limit 1 for update;
    select b.owner_user_id into v_owner from public.oria_commerce_businesses b
     where b.id = v_event.business_id;
    if v_customer_id is null then
        insert into public.oria_commerce_customers (
            business_id, display_name, source_channel, created_by_user_id
        ) values (
            v_event.business_id, btrim(p_buyer_name), 'web', v_owner
        ) returning id into v_customer_id;
        insert into public.oria_commerce_customer_identities (
            business_id, customer_id, channel, identity_type,
            value_display, value_normalized, is_primary, created_by_user_id
        ) values (
            v_event.business_id, v_customer_id, 'web', 'phone',
            v_phone, v_phone, true, v_owner
        );
    else
        update public.oria_commerce_customers
           set display_name = case when char_length(btrim(display_name)) = 0 then btrim(p_buyer_name) else display_name end,
               updated_at = now()
         where id = v_customer_id and business_id = v_event.business_id;
    end if;

    v_reference := 'EVT-' || upper(substr(replace(gen_random_uuid()::text, '-', ''), 1, 10));
    insert into public.oria_commerce_ticket_orders (
        business_id, event_id, ticket_type_id, customer_id, reference,
        access_token_sha256, buyer_name, buyer_phone, buyer_email,
        quantity, unit_price, total_amount, currency, payment_method,
        payment_status, source, expires_at
    ) values (
        v_event.business_id, v_event.id, v_type.id, v_customer_id, v_reference,
        p_access_token_sha256, btrim(p_buyer_name), v_phone, nullif(btrim(p_buyer_email), ''),
        p_quantity, v_type.unit_price, v_type.unit_price * p_quantity, v_event.currency,
        p_payment_method, 'pending_payment', 'web', now() + interval '30 minutes'
    ) returning * into v_order;

    return jsonb_build_object(
        'id', v_order.id,
        'reference', v_order.reference,
        'buyer_name', v_order.buyer_name,
        'buyer_phone', v_order.buyer_phone,
        'quantity', v_order.quantity,
        'unit_price', v_order.unit_price,
        'total_amount', v_order.total_amount,
        'currency', v_order.currency,
        'payment_method', v_order.payment_method,
        'payment_status', v_order.payment_status,
        'expires_at', v_order.expires_at,
        'event_title', v_event.title,
        'ticket_type_name', v_type.name,
        'airtel_money_number', v_event.airtel_money_number,
        'moov_money_number', v_event.moov_money_number,
        'payment_instructions', v_event.payment_instructions
    );
end;
$function$;

create or replace function public.oria_commerce_public_order_submit_payment_v1(
    p_access_token_sha256 text, p_payment_reference text, p_payer_phone text
) returns jsonb language plpgsql security definer set search_path = pg_catalog, public
as $function$
declare v_order public.oria_commerce_ticket_orders%rowtype;
begin
    select * into v_order from public.oria_commerce_ticket_orders o
     where o.access_token_sha256 = p_access_token_sha256 for update;
    if not found then raise exception 'Order not found' using errcode = 'P0002'; end if;
    if v_order.payment_status not in ('pending_payment','rejected') then
        raise exception 'Payment details already submitted or order closed' using errcode = '55000';
    end if;
    if v_order.expires_at is not null and v_order.expires_at < now() then
        update public.oria_commerce_ticket_orders set payment_status = 'expired', updated_at = now()
         where id = v_order.id;
        raise exception 'Order payment window expired' using errcode = '55000';
    end if;
    if p_payment_reference is null or char_length(btrim(p_payment_reference)) not between 3 and 120
       or (p_payer_phone is not null and p_payer_phone !~ '^[+][1-9][0-9]{7,14}$') then
        raise exception 'Invalid payment reference' using errcode = '22023';
    end if;
    update public.oria_commerce_ticket_orders set
        payment_status = 'payment_submitted',
        payment_reference = btrim(p_payment_reference),
        payer_phone = nullif(btrim(p_payer_phone), ''),
        payment_submitted_at = now(),
        expires_at = now() + interval '24 hours',
        updated_at = now()
    where id = v_order.id returning * into v_order;
    return jsonb_build_object(
        'id', v_order.id,
        'reference', v_order.reference,
        'payment_status', v_order.payment_status,
        'payment_reference', v_order.payment_reference,
        'payment_submitted_at', v_order.payment_submitted_at,
        'expires_at', v_order.expires_at
    );
end;
$function$;

create or replace function public.oria_commerce_order_list_v1(
    p_user_id uuid, p_event_id uuid
) returns jsonb language plpgsql security definer set search_path = pg_catalog, public
as $function$
declare v_event public.oria_commerce_events%rowtype; v_result jsonb;
begin
    select * into v_event from public.oria_commerce_events e where e.id = p_event_id;
    if not found then raise exception 'Commerce event not found' using errcode = 'P0002'; end if;
    if not exists (
        select 1 from public.oria_commerce_members m
         where m.business_id = v_event.business_id and m.user_id = p_user_id and m.status = 'active'
    ) then
        raise exception 'Commerce membership required' using errcode = '42501';
    end if;
    select coalesce(jsonb_agg(
        (to_jsonb(o) - ARRAY['access_token_sha256']) || jsonb_build_object(
            'ticket_type_name', t.name,
            'tickets', (select count(*) from public.oria_commerce_tickets k where k.order_id = o.id)
        ) order by o.created_at desc
    ), '[]'::jsonb) into v_result
    from public.oria_commerce_ticket_orders o
    join public.oria_commerce_ticket_types t on t.id = o.ticket_type_id
    where o.event_id = p_event_id;
    return v_result;
end;
$function$;

create or replace function public.oria_commerce_order_create_manual_v1(
    p_user_id uuid, p_event_id uuid, p_ticket_type_id uuid, p_quantity integer,
    p_buyer_name text, p_buyer_phone text, p_payment_method text, p_payment_note text
) returns jsonb language plpgsql security definer set search_path = pg_catalog, public
as $function$
declare
    v_event public.oria_commerce_events%rowtype;
    v_type public.oria_commerce_ticket_types%rowtype;
    v_order public.oria_commerce_ticket_orders%rowtype;
    v_role text;
    v_reserved bigint;
    v_reference text;
    v_customer_id uuid;
    v_phone text;
begin
    select * into v_event from public.oria_commerce_events e where e.id = p_event_id for update;
    if not found then raise exception 'Commerce event not found' using errcode = 'P0002'; end if;
    select m.role into v_role from public.oria_commerce_members m
     where m.business_id = v_event.business_id and m.user_id = p_user_id and m.status = 'active' for update;
    if not found or v_role not in ('owner','admin','operator') then
        raise exception 'Commerce write membership required' using errcode = '42501';
    end if;
    if v_event.status not in ('draft','published') then
        raise exception 'Event not available for sales' using errcode = '55000';
    end if;
    select * into v_type from public.oria_commerce_ticket_types t
     where t.id = p_ticket_type_id and t.event_id = p_event_id and t.business_id = v_event.business_id
       and t.is_active = true for update;
    if not found then raise exception 'Ticket type not found' using errcode = 'P0002'; end if;
    if p_quantity is null or p_quantity not between 1 and 8
       or p_buyer_name is null or char_length(btrim(p_buyer_name)) not between 1 and 160
       or p_buyer_phone is null or p_buyer_phone !~ '^[+][1-9][0-9]{7,14}$'
       or p_payment_method not in ('airtel_money','moov_money','cash','other')
       or (p_payment_note is not null and char_length(p_payment_note) > 1000) then
        raise exception 'Invalid manual order details' using errcode = '22023';
    end if;
    select coalesce(sum(o.quantity),0) into v_reserved from public.oria_commerce_ticket_orders o
     where o.ticket_type_id = v_type.id
       and o.payment_status in ('pending_payment','payment_submitted','paid')
       and (o.payment_status = 'paid' or o.expires_at > now());
    if v_reserved + p_quantity > v_type.quantity_total then
        raise exception 'Not enough tickets available' using errcode = '22023';
    end if;
    -- Link manual/event-team sales to a CRM record through the manual channel.
    -- We do not auto-merge this identity with WhatsApp or web identities.
    v_phone := btrim(p_buyer_phone);
    perform pg_advisory_xact_lock(hashtext(v_event.business_id::text), hashtext(v_phone));
    select i.customer_id into v_customer_id
      from public.oria_commerce_customer_identities i
     where i.business_id = v_event.business_id and i.channel = 'manual'
       and i.identity_type = 'phone' and i.value_normalized = v_phone
     limit 1 for update;
    if v_customer_id is null then
        insert into public.oria_commerce_customers (
            business_id, display_name, source_channel, created_by_user_id
        ) values (
            v_event.business_id, btrim(p_buyer_name), 'manual', p_user_id
        ) returning id into v_customer_id;
        insert into public.oria_commerce_customer_identities (
            business_id, customer_id, channel, identity_type,
            value_display, value_normalized, is_primary, created_by_user_id
        ) values (
            v_event.business_id, v_customer_id, 'manual', 'phone',
            v_phone, v_phone, true, p_user_id
        );
    end if;

    v_reference := 'EVT-' || upper(substr(replace(gen_random_uuid()::text, '-', ''), 1, 10));
    insert into public.oria_commerce_ticket_orders (
        business_id,event_id,ticket_type_id,customer_id,reference,buyer_name,buyer_phone,
        quantity,unit_price,total_amount,currency,payment_method,payment_status,
        payment_reference,payment_note,source,created_by_user_id,expires_at
    ) values (
        v_event.business_id,v_event.id,v_type.id,v_customer_id,v_reference,btrim(p_buyer_name),v_phone,
        p_quantity,v_type.unit_price,v_type.unit_price*p_quantity,v_event.currency,
        p_payment_method,
        case when p_payment_method in ('airtel_money','moov_money') and nullif(btrim(p_payment_note),'') is not null
             then 'payment_submitted' else 'pending_payment' end,
        case when p_payment_method in ('airtel_money','moov_money') then nullif(btrim(p_payment_note),'') else null end,
        case when p_payment_method in ('airtel_money','moov_money') then null else nullif(btrim(p_payment_note),'') end,
        'manual',p_user_id,now()+interval '24 hours'
    ) returning * into v_order;
    return (to_jsonb(v_order) - ARRAY['access_token_sha256']) || jsonb_build_object('ticket_type_name',v_type.name,'event_title',v_event.title);
end;
$function$;

create or replace function public.oria_commerce_order_validate_payment_v1(
    p_user_id uuid, p_event_id uuid, p_order_id uuid,
    p_payment_reference text, p_payment_note text
) returns jsonb language plpgsql security definer set search_path = pg_catalog, public
as $function$
declare
    v_order public.oria_commerce_ticket_orders%rowtype;
    v_role text;
    v_tickets jsonb;
    v_index integer;
    v_reference text;
    v_ticket public.oria_commerce_tickets%rowtype;
begin
    select * into v_order from public.oria_commerce_ticket_orders o where o.id = p_order_id for update;
    if not found or v_order.event_id <> p_event_id then raise exception 'Ticket order not found' using errcode = 'P0002'; end if;
    select m.role into v_role from public.oria_commerce_members m
     where m.business_id = v_order.business_id and m.user_id = p_user_id and m.status = 'active' for update;
    if not found or v_role not in ('owner','admin','operator') then
        raise exception 'Commerce write membership required' using errcode = '42501';
    end if;
    if v_order.payment_status in ('cancelled','refunded','expired','rejected') then
        raise exception 'Order cannot be confirmed in its current state' using errcode = '55000';
    end if;
    v_reference := nullif(btrim(coalesce(p_payment_reference, v_order.payment_reference)), '');
    if v_order.payment_method in ('airtel_money','moov_money') and v_reference is null then
        raise exception 'Airtel/Moov payment reference is required before confirmation' using errcode = '22023';
    end if;
    if v_reference is not null and char_length(v_reference) not between 3 and 120 then
        raise exception 'Invalid payment reference' using errcode = '22023';
    end if;
    if v_order.payment_status <> 'paid' then
        if v_order.expires_at is not null and v_order.expires_at < now() then
            update public.oria_commerce_ticket_orders set payment_status = 'expired', updated_at = now()
             where id = v_order.id;
            raise exception 'Order reservation expired' using errcode = '55000';
        end if;
        update public.oria_commerce_ticket_orders set
            payment_status = 'paid', paid_at = now(),
            verified_by_user_id = p_user_id,
            payment_reference = v_reference,
            payment_note = coalesce(nullif(btrim(p_payment_note),''), payment_note),
            updated_at = now()
        where id = v_order.id returning * into v_order;
    end if;
    if not exists (select 1 from public.oria_commerce_tickets t where t.order_id = v_order.id) then
        for v_index in 1..v_order.quantity loop
            insert into public.oria_commerce_tickets (
                business_id,event_id,order_id,ticket_type_id,ticket_code,holder_name,holder_phone
            ) values (
                v_order.business_id,v_order.event_id,v_order.id,v_order.ticket_type_id,
                'TKT-' || upper(substr(replace(gen_random_uuid()::text, '-', ''), 1, 10)),
                v_order.buyer_name,v_order.buyer_phone
            ) returning * into v_ticket;
        end loop;
    end if;
    select coalesce(jsonb_agg(to_jsonb(t) order by t.issued_at,t.ticket_code),'[]'::jsonb)
      into v_tickets from public.oria_commerce_tickets t where t.order_id = v_order.id;
    return (to_jsonb(v_order) - ARRAY['access_token_sha256']) || jsonb_build_object(
        'tickets', v_tickets,
        'event_title', (select e.title from public.oria_commerce_events e where e.id = v_order.event_id),
        'ticket_type_name', (select t.name from public.oria_commerce_ticket_types t where t.id = v_order.ticket_type_id)
    );
end;
$function$;

create or replace function public.oria_commerce_public_order_get_v1(p_access_token_sha256 text)
returns jsonb language plpgsql security definer set search_path = pg_catalog, public
as $function$
declare v_order public.oria_commerce_ticket_orders%rowtype; v_event public.oria_commerce_events%rowtype;
    v_ticket_type public.oria_commerce_ticket_types%rowtype; v_tickets jsonb;
begin
    select * into v_order from public.oria_commerce_ticket_orders o
     where o.access_token_sha256 = p_access_token_sha256;
    if not found then raise exception 'Order not found' using errcode = 'P0002'; end if;
    select * into v_event from public.oria_commerce_events e where e.id = v_order.event_id;
    select * into v_ticket_type from public.oria_commerce_ticket_types t where t.id = v_order.ticket_type_id;
    select coalesce(jsonb_agg(jsonb_build_object(
        'id',t.id,'ticket_code',t.ticket_code,'qr_token',t.qr_token,'holder_name',t.holder_name,
        'status',t.status,'checked_in_at',t.checked_in_at
    ) order by t.ticket_code),'[]'::jsonb) into v_tickets
      from public.oria_commerce_tickets t where t.order_id = v_order.id;
    return jsonb_build_object(
        'order', jsonb_build_object(
            'reference',v_order.reference,'buyer_name',v_order.buyer_name,'buyer_phone',v_order.buyer_phone,
            'quantity',v_order.quantity,'total_amount',v_order.total_amount,
            'currency',v_order.currency,'payment_method',v_order.payment_method,
            'payment_status',v_order.payment_status,'payment_reference',v_order.payment_reference,
            'created_at',v_order.created_at
        ),
        'event', jsonb_build_object(
            'title',v_event.title,'slug',v_event.slug,'venue',v_event.venue,
            'starts_at',v_event.starts_at,'timezone',v_event.timezone
        ),
        'ticket_type',jsonb_build_object('name',v_ticket_type.name),
        'tickets',case when v_order.payment_status = 'paid' then v_tickets else '[]'::jsonb end
    );
end;
$function$;

create or replace function public.oria_commerce_order_get_v1(
    p_user_id uuid, p_event_id uuid, p_order_id uuid
) returns jsonb language plpgsql security definer set search_path = pg_catalog, public
as $function$
declare
    v_event public.oria_commerce_events%rowtype;
    v_order public.oria_commerce_ticket_orders%rowtype;
    v_type public.oria_commerce_ticket_types%rowtype;
    v_tickets jsonb;
begin
    select * into v_event from public.oria_commerce_events e where e.id = p_event_id;
    if not found then raise exception 'Event not found' using errcode = 'P0002'; end if;
    if not exists (
        select 1 from public.oria_commerce_members m
         where m.business_id = v_event.business_id and m.user_id = p_user_id and m.status = 'active'
    ) then
        raise exception 'Commerce membership required' using errcode = '42501';
    end if;
    select * into v_order from public.oria_commerce_ticket_orders o
     where o.id = p_order_id and o.event_id = p_event_id and o.business_id = v_event.business_id;
    if not found then raise exception 'Ticket order not found' using errcode = 'P0002'; end if;
    select * into v_type from public.oria_commerce_ticket_types t where t.id = v_order.ticket_type_id;
    select coalesce(jsonb_agg(to_jsonb(t) order by t.ticket_code),'[]'::jsonb)
      into v_tickets from public.oria_commerce_tickets t where t.order_id = v_order.id;
    return jsonb_build_object(
        'order', to_jsonb(v_order) - ARRAY['access_token_sha256'],
        'event', jsonb_build_object(
            'title',v_event.title,'slug',v_event.slug,'venue',v_event.venue,
            'starts_at',v_event.starts_at,'timezone',v_event.timezone
        ),
        'ticket_type', jsonb_build_object('name',v_type.name),
        'tickets',v_tickets
    );
end;
$function$;

create or replace function public.oria_commerce_order_reject_payment_v1(
    p_user_id uuid, p_event_id uuid, p_order_id uuid, p_note text
) returns jsonb language plpgsql security definer set search_path = pg_catalog, public
as $function$
declare
    v_event public.oria_commerce_events%rowtype;
    v_order public.oria_commerce_ticket_orders%rowtype;
    v_role text;
begin
    select * into v_event from public.oria_commerce_events e where e.id = p_event_id;
    if not found then raise exception 'Event not found' using errcode = 'P0002'; end if;
    select * into v_order from public.oria_commerce_ticket_orders o
     where o.id = p_order_id and o.event_id = p_event_id and o.business_id = v_event.business_id
     for update;
    if not found then raise exception 'Ticket order not found' using errcode = 'P0002'; end if;
    select m.role into v_role from public.oria_commerce_members m
     where m.business_id = v_order.business_id and m.user_id = p_user_id and m.status = 'active' for update;
    if not found or v_role not in ('owner','admin','operator') then
        raise exception 'Commerce write membership required' using errcode = '42501';
    end if;
    if v_order.payment_status not in ('pending_payment','payment_submitted') then
        raise exception 'Order cannot be rejected in its current state' using errcode = '55000';
    end if;
    update public.oria_commerce_ticket_orders set
        payment_status = 'rejected',
        payment_note = coalesce(nullif(btrim(p_note),''), payment_note),
        expires_at = now() + interval '24 hours',
        updated_at = now()
    where id = v_order.id returning * into v_order;
    return to_jsonb(v_order) - ARRAY['access_token_sha256'];
end;
$function$;

create or replace function public.oria_commerce_ticket_checkin_v1(
    p_user_id uuid, p_event_id uuid, p_qr_token uuid
) returns jsonb language plpgsql security definer set search_path = pg_catalog, public
as $function$
declare
    v_event public.oria_commerce_events%rowtype;
    v_ticket public.oria_commerce_tickets%rowtype;
    v_role text;
begin
    select * into v_event from public.oria_commerce_events e where e.id = p_event_id;
    if not found then raise exception 'Event not found' using errcode = 'P0002'; end if;
    select m.role into v_role from public.oria_commerce_members m
     where m.business_id = v_event.business_id and m.user_id = p_user_id and m.status = 'active' for update;
    if not found or v_role not in ('owner','admin','operator') then
        raise exception 'Commerce check-in permission required' using errcode = '42501';
    end if;
    select * into v_ticket from public.oria_commerce_tickets t
     where t.event_id = p_event_id and t.qr_token = p_qr_token for update;
    if not found then return jsonb_build_object('result','invalid'); end if;
    if v_ticket.status = 'checked_in' then
        return jsonb_build_object(
            'result','already_used','ticket_code',v_ticket.ticket_code,
            'holder_name',v_ticket.holder_name,'checked_in_at',v_ticket.checked_in_at
        );
    end if;
    if v_ticket.status <> 'valid' then
        return jsonb_build_object('result','invalidated','ticket_code',v_ticket.ticket_code,'status',v_ticket.status);
    end if;
    update public.oria_commerce_tickets set
        status = 'checked_in', checked_in_at = now(), checked_in_by_user_id = p_user_id
    where id = v_ticket.id returning * into v_ticket;
    return jsonb_build_object(
        'result','accepted','ticket_code',v_ticket.ticket_code,
        'holder_name',v_ticket.holder_name,'checked_in_at',v_ticket.checked_in_at
    );
end;
$function$;

-- Private RPC execution: backend only.
revoke all on function public.oria_commerce_event_create_v1(uuid,uuid,text,text,text,text,timestamptz,timestamptz,timestamptz,timestamptz,text,text,text) from public, anon, authenticated;
revoke all on function public.oria_commerce_event_list_v1(uuid,uuid) from public, anon, authenticated;
revoke all on function public.oria_commerce_event_get_v1(uuid,uuid) from public, anon, authenticated;
revoke all on function public.oria_commerce_event_update_v1(uuid,uuid,text,text,text,timestamptz,timestamptz,timestamptz,timestamptz,text,text,text) from public, anon, authenticated;
revoke all on function public.oria_commerce_event_set_status_v1(uuid,uuid,text) from public, anon, authenticated;
revoke all on function public.oria_commerce_ticket_type_create_v1(uuid,uuid,text,text,bigint,integer) from public, anon, authenticated;
revoke all on function public.oria_commerce_ticket_types_list_v1(uuid,uuid) from public, anon, authenticated;
revoke all on function public.oria_commerce_event_public_get_v1(text) from public, anon, authenticated;
revoke all on function public.oria_commerce_public_order_create_v1(text,uuid,integer,text,text,text,text,text) from public, anon, authenticated;
revoke all on function public.oria_commerce_public_order_submit_payment_v1(text,text,text) from public, anon, authenticated;
revoke all on function public.oria_commerce_order_list_v1(uuid,uuid) from public, anon, authenticated;
revoke all on function public.oria_commerce_order_create_manual_v1(uuid,uuid,uuid,integer,text,text,text,text) from public, anon, authenticated;
revoke all on function public.oria_commerce_order_validate_payment_v1(uuid,uuid,uuid,text,text) from public, anon, authenticated;
revoke all on function public.oria_commerce_order_get_v1(uuid,uuid,uuid) from public, anon, authenticated;
revoke all on function public.oria_commerce_order_reject_payment_v1(uuid,uuid,uuid,text) from public, anon, authenticated;
revoke all on function public.oria_commerce_public_order_get_v1(text) from public, anon, authenticated;
revoke all on function public.oria_commerce_ticket_checkin_v1(uuid,uuid,uuid) from public, anon, authenticated;

grant execute on function public.oria_commerce_event_create_v1(uuid,uuid,text,text,text,text,timestamptz,timestamptz,timestamptz,timestamptz,text,text,text) to service_role;
grant execute on function public.oria_commerce_event_list_v1(uuid,uuid) to service_role;
grant execute on function public.oria_commerce_event_get_v1(uuid,uuid) to service_role;
grant execute on function public.oria_commerce_event_update_v1(uuid,uuid,text,text,text,timestamptz,timestamptz,timestamptz,timestamptz,text,text,text) to service_role;
grant execute on function public.oria_commerce_event_set_status_v1(uuid,uuid,text) to service_role;
grant execute on function public.oria_commerce_ticket_type_create_v1(uuid,uuid,text,text,bigint,integer) to service_role;
grant execute on function public.oria_commerce_ticket_types_list_v1(uuid,uuid) to service_role;
grant execute on function public.oria_commerce_event_public_get_v1(text) to service_role;
grant execute on function public.oria_commerce_public_order_create_v1(text,uuid,integer,text,text,text,text,text) to service_role;
grant execute on function public.oria_commerce_public_order_submit_payment_v1(text,text,text) to service_role;
grant execute on function public.oria_commerce_order_list_v1(uuid,uuid) to service_role;
grant execute on function public.oria_commerce_order_create_manual_v1(uuid,uuid,uuid,integer,text,text,text,text) to service_role;
grant execute on function public.oria_commerce_order_validate_payment_v1(uuid,uuid,uuid,text,text) to service_role;
grant execute on function public.oria_commerce_order_get_v1(uuid,uuid,uuid) to service_role;
grant execute on function public.oria_commerce_order_reject_payment_v1(uuid,uuid,uuid,text) to service_role;
grant execute on function public.oria_commerce_public_order_get_v1(text) to service_role;
grant execute on function public.oria_commerce_ticket_checkin_v1(uuid,uuid,uuid) to service_role;

commit;
 then
        raise exception 'Invalid ticket order details' using errcode = '22023';
    end if;
    if v_type.sales_open_at is not null and now() < v_type.sales_open_at
       or v_type.sales_close_at is not null and now() > v_type.sales_close_at then
        raise exception 'Ticket type sales are closed' using errcode = '55000';
    end if;
    select coalesce(sum(o.quantity),0) into v_reserved
      from public.oria_commerce_ticket_orders o
     where o.ticket_type_id = v_type.id
       and o.payment_status in ('pending_payment','payment_submitted','paid')
       and (o.payment_status = 'paid' or o.expires_at > now());
    if v_reserved + p_quantity > v_type.quantity_total then
        raise exception 'Not enough tickets available' using errcode = '22023';
    end if;

    -- Keep the event buyer in the CRM using a web-channel identity. This deliberately
    -- does not merge WhatsApp and web identities automatically.
    v_phone := btrim(p_buyer_phone);
    perform pg_advisory_xact_lock(hashtext(v_event.business_id::text), hashtext(v_phone));
    select i.customer_id into v_customer_id
      from public.oria_commerce_customer_identities i
     where i.business_id = v_event.business_id and i.channel = 'web'
       and i.identity_type = 'phone' and i.value_normalized = v_phone
     limit 1 for update;
    select b.owner_user_id into v_owner from public.oria_commerce_businesses b
     where b.id = v_event.business_id;
    if v_customer_id is null then
        insert into public.oria_commerce_customers (
            business_id, display_name, source_channel, created_by_user_id
        ) values (
            v_event.business_id, btrim(p_buyer_name), 'web', v_owner
        ) returning id into v_customer_id;
        insert into public.oria_commerce_customer_identities (
            business_id, customer_id, channel, identity_type,
            value_display, value_normalized, is_primary, created_by_user_id
        ) values (
            v_event.business_id, v_customer_id, 'web', 'phone',
            v_phone, v_phone, true, v_owner
        );
    else
        update public.oria_commerce_customers
           set display_name = case when char_length(btrim(display_name)) = 0 then btrim(p_buyer_name) else display_name end,
               updated_at = now()
         where id = v_customer_id and business_id = v_event.business_id;
    end if;

    v_reference := 'EVT-' || upper(substr(replace(gen_random_uuid()::text, '-', ''), 1, 10));
    insert into public.oria_commerce_ticket_orders (
        business_id, event_id, ticket_type_id, customer_id, reference,
        access_token_sha256, buyer_name, buyer_phone, buyer_email,
        quantity, unit_price, total_amount, currency, payment_method,
        payment_status, source, expires_at
    ) values (
        v_event.business_id, v_event.id, v_type.id, v_customer_id, v_reference,
        p_access_token_sha256, btrim(p_buyer_name), v_phone, nullif(btrim(p_buyer_email), ''),
        p_quantity, v_type.unit_price, v_type.unit_price * p_quantity, v_event.currency,
        p_payment_method, 'pending_payment', 'web', now() + interval '30 minutes'
    ) returning * into v_order;

    return jsonb_build_object(
        'id', v_order.id,
        'reference', v_order.reference,
        'buyer_name', v_order.buyer_name,
        'buyer_phone', v_order.buyer_phone,
        'quantity', v_order.quantity,
        'unit_price', v_order.unit_price,
        'total_amount', v_order.total_amount,
        'currency', v_order.currency,
        'payment_method', v_order.payment_method,
        'payment_status', v_order.payment_status,
        'expires_at', v_order.expires_at,
        'event_title', v_event.title,
        'ticket_type_name', v_type.name,
        'airtel_money_number', v_event.airtel_money_number,
        'moov_money_number', v_event.moov_money_number,
        'payment_instructions', v_event.payment_instructions
    );
end;
$function$;

create or replace function public.oria_commerce_public_order_submit_payment_v1(
    p_access_token_sha256 text, p_payment_reference text, p_payer_phone text
) returns jsonb language plpgsql security definer set search_path = pg_catalog, public
as $function$
declare v_order public.oria_commerce_ticket_orders%rowtype;
begin
    select * into v_order from public.oria_commerce_ticket_orders o
     where o.access_token_sha256 = p_access_token_sha256 for update;
    if not found then raise exception 'Order not found' using errcode = 'P0002'; end if;
    if v_order.payment_status not in ('pending_payment','rejected') then
        raise exception 'Payment details already submitted or order closed' using errcode = '55000';
    end if;
    if v_order.expires_at is not null and v_order.expires_at < now() then
        update public.oria_commerce_ticket_orders set payment_status = 'expired', updated_at = now()
         where id = v_order.id;
        raise exception 'Order payment window expired' using errcode = '55000';
    end if;
    if p_payment_reference is null or char_length(btrim(p_payment_reference)) not between 3 and 120
       or (p_payer_phone is not null and p_payer_phone !~ '^[+][1-9][0-9]{7,14}$') then
        raise exception 'Invalid payment reference' using errcode = '22023';
    end if;
    update public.oria_commerce_ticket_orders set
        payment_status = 'payment_submitted',
        payment_reference = btrim(p_payment_reference),
        payer_phone = nullif(btrim(p_payer_phone), ''),
        payment_submitted_at = now(),
        expires_at = now() + interval '24 hours',
        updated_at = now()
    where id = v_order.id returning * into v_order;
    return jsonb_build_object(
        'id', v_order.id,
        'reference', v_order.reference,
        'payment_status', v_order.payment_status,
        'payment_reference', v_order.payment_reference,
        'payment_submitted_at', v_order.payment_submitted_at,
        'expires_at', v_order.expires_at
    );
end;
$function$;

create or replace function public.oria_commerce_order_list_v1(
    p_user_id uuid, p_event_id uuid
) returns jsonb language plpgsql security definer set search_path = pg_catalog, public
as $function$
declare v_event public.oria_commerce_events%rowtype; v_result jsonb;
begin
    select * into v_event from public.oria_commerce_events e where e.id = p_event_id;
    if not found then raise exception 'Commerce event not found' using errcode = 'P0002'; end if;
    if not exists (
        select 1 from public.oria_commerce_members m
         where m.business_id = v_event.business_id and m.user_id = p_user_id and m.status = 'active'
    ) then
        raise exception 'Commerce membership required' using errcode = '42501';
    end if;
    select coalesce(jsonb_agg(
        (to_jsonb(o) - ARRAY['access_token_sha256']) || jsonb_build_object(
            'ticket_type_name', t.name,
            'tickets', (select count(*) from public.oria_commerce_tickets k where k.order_id = o.id)
        ) order by o.created_at desc
    ), '[]'::jsonb) into v_result
    from public.oria_commerce_ticket_orders o
    join public.oria_commerce_ticket_types t on t.id = o.ticket_type_id
    where o.event_id = p_event_id;
    return v_result;
end;
$function$;

create or replace function public.oria_commerce_order_create_manual_v1(
    p_user_id uuid, p_event_id uuid, p_ticket_type_id uuid, p_quantity integer,
    p_buyer_name text, p_buyer_phone text, p_payment_method text, p_payment_note text
) returns jsonb language plpgsql security definer set search_path = pg_catalog, public
as $function$
declare
    v_event public.oria_commerce_events%rowtype;
    v_type public.oria_commerce_ticket_types%rowtype;
    v_order public.oria_commerce_ticket_orders%rowtype;
    v_role text;
    v_reserved bigint;
    v_reference text;
    v_customer_id uuid;
    v_phone text;
begin
    select * into v_event from public.oria_commerce_events e where e.id = p_event_id for update;
    if not found then raise exception 'Commerce event not found' using errcode = 'P0002'; end if;
    select m.role into v_role from public.oria_commerce_members m
     where m.business_id = v_event.business_id and m.user_id = p_user_id and m.status = 'active' for update;
    if not found or v_role not in ('owner','admin','operator') then
        raise exception 'Commerce write membership required' using errcode = '42501';
    end if;
    if v_event.status not in ('draft','published') then
        raise exception 'Event not available for sales' using errcode = '55000';
    end if;
    select * into v_type from public.oria_commerce_ticket_types t
     where t.id = p_ticket_type_id and t.event_id = p_event_id and t.business_id = v_event.business_id
       and t.is_active = true for update;
    if not found then raise exception 'Ticket type not found' using errcode = 'P0002'; end if;
    if p_quantity is null or p_quantity not between 1 and 8
       or p_buyer_name is null or char_length(btrim(p_buyer_name)) not between 1 and 160
       or p_buyer_phone is null or p_buyer_phone !~ '^[+][1-9][0-9]{7,14}$'
       or p_payment_method not in ('airtel_money','moov_money','cash','other')
       or (p_payment_note is not null and char_length(p_payment_note) > 1000) then
        raise exception 'Invalid manual order details' using errcode = '22023';
    end if;
    select coalesce(sum(o.quantity),0) into v_reserved from public.oria_commerce_ticket_orders o
     where o.ticket_type_id = v_type.id
       and o.payment_status in ('pending_payment','payment_submitted','paid')
       and (o.payment_status = 'paid' or o.expires_at > now());
    if v_reserved + p_quantity > v_type.quantity_total then
        raise exception 'Not enough tickets available' using errcode = '22023';
    end if;
    -- Link manual/event-team sales to a CRM record through the manual channel.
    -- We do not auto-merge this identity with WhatsApp or web identities.
    v_phone := btrim(p_buyer_phone);
    perform pg_advisory_xact_lock(hashtext(v_event.business_id::text), hashtext(v_phone));
    select i.customer_id into v_customer_id
      from public.oria_commerce_customer_identities i
     where i.business_id = v_event.business_id and i.channel = 'manual'
       and i.identity_type = 'phone' and i.value_normalized = v_phone
     limit 1 for update;
    if v_customer_id is null then
        insert into public.oria_commerce_customers (
            business_id, display_name, source_channel, created_by_user_id
        ) values (
            v_event.business_id, btrim(p_buyer_name), 'manual', p_user_id
        ) returning id into v_customer_id;
        insert into public.oria_commerce_customer_identities (
            business_id, customer_id, channel, identity_type,
            value_display, value_normalized, is_primary, created_by_user_id
        ) values (
            v_event.business_id, v_customer_id, 'manual', 'phone',
            v_phone, v_phone, true, p_user_id
        );
    end if;

    v_reference := 'EVT-' || upper(substr(replace(gen_random_uuid()::text, '-', ''), 1, 10));
    insert into public.oria_commerce_ticket_orders (
        business_id,event_id,ticket_type_id,customer_id,reference,buyer_name,buyer_phone,
        quantity,unit_price,total_amount,currency,payment_method,payment_status,
        payment_reference,payment_note,source,created_by_user_id,expires_at
    ) values (
        v_event.business_id,v_event.id,v_type.id,v_customer_id,v_reference,btrim(p_buyer_name),v_phone,
        p_quantity,v_type.unit_price,v_type.unit_price*p_quantity,v_event.currency,
        p_payment_method,
        case when p_payment_method in ('airtel_money','moov_money') and nullif(btrim(p_payment_note),'') is not null
             then 'payment_submitted' else 'pending_payment' end,
        case when p_payment_method in ('airtel_money','moov_money') then nullif(btrim(p_payment_note),'') else null end,
        case when p_payment_method in ('airtel_money','moov_money') then null else nullif(btrim(p_payment_note),'') end,
        'manual',p_user_id,now()+interval '24 hours'
    ) returning * into v_order;
    return (to_jsonb(v_order) - ARRAY['access_token_sha256']) || jsonb_build_object('ticket_type_name',v_type.name,'event_title',v_event.title);
end;
$function$;

create or replace function public.oria_commerce_order_validate_payment_v1(
    p_user_id uuid, p_event_id uuid, p_order_id uuid,
    p_payment_reference text, p_payment_note text
) returns jsonb language plpgsql security definer set search_path = pg_catalog, public
as $function$
declare
    v_order public.oria_commerce_ticket_orders%rowtype;
    v_role text;
    v_tickets jsonb;
    v_index integer;
    v_reference text;
    v_ticket public.oria_commerce_tickets%rowtype;
begin
    select * into v_order from public.oria_commerce_ticket_orders o where o.id = p_order_id for update;
    if not found or v_order.event_id <> p_event_id then raise exception 'Ticket order not found' using errcode = 'P0002'; end if;
    select m.role into v_role from public.oria_commerce_members m
     where m.business_id = v_order.business_id and m.user_id = p_user_id and m.status = 'active' for update;
    if not found or v_role not in ('owner','admin','operator') then
        raise exception 'Commerce write membership required' using errcode = '42501';
    end if;
    if v_order.payment_status in ('cancelled','refunded','expired','rejected') then
        raise exception 'Order cannot be confirmed in its current state' using errcode = '55000';
    end if;
    v_reference := nullif(btrim(coalesce(p_payment_reference, v_order.payment_reference)), '');
    if v_order.payment_method in ('airtel_money','moov_money') and v_reference is null then
        raise exception 'Airtel/Moov payment reference is required before confirmation' using errcode = '22023';
    end if;
    if v_reference is not null and char_length(v_reference) not between 3 and 120 then
        raise exception 'Invalid payment reference' using errcode = '22023';
    end if;
    if v_order.payment_status <> 'paid' then
        if v_order.expires_at is not null and v_order.expires_at < now() then
            update public.oria_commerce_ticket_orders set payment_status = 'expired', updated_at = now()
             where id = v_order.id;
            raise exception 'Order reservation expired' using errcode = '55000';
        end if;
        update public.oria_commerce_ticket_orders set
            payment_status = 'paid', paid_at = now(),
            verified_by_user_id = p_user_id,
            payment_reference = v_reference,
            payment_note = coalesce(nullif(btrim(p_payment_note),''), payment_note),
            updated_at = now()
        where id = v_order.id returning * into v_order;
    end if;
    if not exists (select 1 from public.oria_commerce_tickets t where t.order_id = v_order.id) then
        for v_index in 1..v_order.quantity loop
            insert into public.oria_commerce_tickets (
                business_id,event_id,order_id,ticket_type_id,ticket_code,holder_name,holder_phone
            ) values (
                v_order.business_id,v_order.event_id,v_order.id,v_order.ticket_type_id,
                'TKT-' || upper(substr(replace(gen_random_uuid()::text, '-', ''), 1, 10)),
                v_order.buyer_name,v_order.buyer_phone
            ) returning * into v_ticket;
        end loop;
    end if;
    select coalesce(jsonb_agg(to_jsonb(t) order by t.issued_at,t.ticket_code),'[]'::jsonb)
      into v_tickets from public.oria_commerce_tickets t where t.order_id = v_order.id;
    return (to_jsonb(v_order) - ARRAY['access_token_sha256']) || jsonb_build_object(
        'tickets', v_tickets,
        'event_title', (select e.title from public.oria_commerce_events e where e.id = v_order.event_id),
        'ticket_type_name', (select t.name from public.oria_commerce_ticket_types t where t.id = v_order.ticket_type_id)
    );
end;
$function$;

create or replace function public.oria_commerce_public_order_get_v1(p_access_token_sha256 text)
returns jsonb language plpgsql security definer set search_path = pg_catalog, public
as $function$
declare v_order public.oria_commerce_ticket_orders%rowtype; v_event public.oria_commerce_events%rowtype;
    v_ticket_type public.oria_commerce_ticket_types%rowtype; v_tickets jsonb;
begin
    select * into v_order from public.oria_commerce_ticket_orders o
     where o.access_token_sha256 = p_access_token_sha256;
    if not found then raise exception 'Order not found' using errcode = 'P0002'; end if;
    select * into v_event from public.oria_commerce_events e where e.id = v_order.event_id;
    select * into v_ticket_type from public.oria_commerce_ticket_types t where t.id = v_order.ticket_type_id;
    select coalesce(jsonb_agg(jsonb_build_object(
        'id',t.id,'ticket_code',t.ticket_code,'qr_token',t.qr_token,'holder_name',t.holder_name,
        'status',t.status,'checked_in_at',t.checked_in_at
    ) order by t.ticket_code),'[]'::jsonb) into v_tickets
      from public.oria_commerce_tickets t where t.order_id = v_order.id;
    return jsonb_build_object(
        'order', jsonb_build_object(
            'reference',v_order.reference,'buyer_name',v_order.buyer_name,'buyer_phone',v_order.buyer_phone,
            'quantity',v_order.quantity,'total_amount',v_order.total_amount,
            'currency',v_order.currency,'payment_method',v_order.payment_method,
            'payment_status',v_order.payment_status,'payment_reference',v_order.payment_reference,
            'created_at',v_order.created_at
        ),
        'event', jsonb_build_object(
            'title',v_event.title,'slug',v_event.slug,'venue',v_event.venue,
            'starts_at',v_event.starts_at,'timezone',v_event.timezone
        ),
        'ticket_type',jsonb_build_object('name',v_ticket_type.name),
        'tickets',case when v_order.payment_status = 'paid' then v_tickets else '[]'::jsonb end
    );
end;
$function$;

create or replace function public.oria_commerce_order_get_v1(
    p_user_id uuid, p_event_id uuid, p_order_id uuid
) returns jsonb language plpgsql security definer set search_path = pg_catalog, public
as $function$
declare
    v_event public.oria_commerce_events%rowtype;
    v_order public.oria_commerce_ticket_orders%rowtype;
    v_type public.oria_commerce_ticket_types%rowtype;
    v_tickets jsonb;
begin
    select * into v_event from public.oria_commerce_events e where e.id = p_event_id;
    if not found then raise exception 'Event not found' using errcode = 'P0002'; end if;
    if not exists (
        select 1 from public.oria_commerce_members m
         where m.business_id = v_event.business_id and m.user_id = p_user_id and m.status = 'active'
    ) then
        raise exception 'Commerce membership required' using errcode = '42501';
    end if;
    select * into v_order from public.oria_commerce_ticket_orders o
     where o.id = p_order_id and o.event_id = p_event_id and o.business_id = v_event.business_id;
    if not found then raise exception 'Ticket order not found' using errcode = 'P0002'; end if;
    select * into v_type from public.oria_commerce_ticket_types t where t.id = v_order.ticket_type_id;
    select coalesce(jsonb_agg(to_jsonb(t) order by t.ticket_code),'[]'::jsonb)
      into v_tickets from public.oria_commerce_tickets t where t.order_id = v_order.id;
    return jsonb_build_object(
        'order', to_jsonb(v_order) - ARRAY['access_token_sha256'],
        'event', jsonb_build_object(
            'title',v_event.title,'slug',v_event.slug,'venue',v_event.venue,
            'starts_at',v_event.starts_at,'timezone',v_event.timezone
        ),
        'ticket_type', jsonb_build_object('name',v_type.name),
        'tickets',v_tickets
    );
end;
$function$;

create or replace function public.oria_commerce_order_reject_payment_v1(
    p_user_id uuid, p_event_id uuid, p_order_id uuid, p_note text
) returns jsonb language plpgsql security definer set search_path = pg_catalog, public
as $function$
declare
    v_event public.oria_commerce_events%rowtype;
    v_order public.oria_commerce_ticket_orders%rowtype;
    v_role text;
begin
    select * into v_event from public.oria_commerce_events e where e.id = p_event_id;
    if not found then raise exception 'Event not found' using errcode = 'P0002'; end if;
    select * into v_order from public.oria_commerce_ticket_orders o
     where o.id = p_order_id and o.event_id = p_event_id and o.business_id = v_event.business_id
     for update;
    if not found then raise exception 'Ticket order not found' using errcode = 'P0002'; end if;
    select m.role into v_role from public.oria_commerce_members m
     where m.business_id = v_order.business_id and m.user_id = p_user_id and m.status = 'active' for update;
    if not found or v_role not in ('owner','admin','operator') then
        raise exception 'Commerce write membership required' using errcode = '42501';
    end if;
    if v_order.payment_status not in ('pending_payment','payment_submitted') then
        raise exception 'Order cannot be rejected in its current state' using errcode = '55000';
    end if;
    update public.oria_commerce_ticket_orders set
        payment_status = 'rejected',
        payment_note = coalesce(nullif(btrim(p_note),''), payment_note),
        expires_at = now() + interval '24 hours',
        updated_at = now()
    where id = v_order.id returning * into v_order;
    return to_jsonb(v_order) - ARRAY['access_token_sha256'];
end;
$function$;

create or replace function public.oria_commerce_ticket_checkin_v1(
    p_user_id uuid, p_event_id uuid, p_qr_token uuid
) returns jsonb language plpgsql security definer set search_path = pg_catalog, public
as $function$
declare
    v_event public.oria_commerce_events%rowtype;
    v_ticket public.oria_commerce_tickets%rowtype;
    v_role text;
begin
    select * into v_event from public.oria_commerce_events e where e.id = p_event_id;
    if not found then raise exception 'Event not found' using errcode = 'P0002'; end if;
    select m.role into v_role from public.oria_commerce_members m
     where m.business_id = v_event.business_id and m.user_id = p_user_id and m.status = 'active' for update;
    if not found or v_role not in ('owner','admin','operator') then
        raise exception 'Commerce check-in permission required' using errcode = '42501';
    end if;
    select * into v_ticket from public.oria_commerce_tickets t
     where t.event_id = p_event_id and t.qr_token = p_qr_token for update;
    if not found then return jsonb_build_object('result','invalid'); end if;
    if v_ticket.status = 'checked_in' then
        return jsonb_build_object(
            'result','already_used','ticket_code',v_ticket.ticket_code,
            'holder_name',v_ticket.holder_name,'checked_in_at',v_ticket.checked_in_at
        );
    end if;
    if v_ticket.status <> 'valid' then
        return jsonb_build_object('result','invalidated','ticket_code',v_ticket.ticket_code,'status',v_ticket.status);
    end if;
    update public.oria_commerce_tickets set
        status = 'checked_in', checked_in_at = now(), checked_in_by_user_id = p_user_id
    where id = v_ticket.id returning * into v_ticket;
    return jsonb_build_object(
        'result','accepted','ticket_code',v_ticket.ticket_code,
        'holder_name',v_ticket.holder_name,'checked_in_at',v_ticket.checked_in_at
    );
end;
$function$;

-- Private RPC execution: backend only.
revoke all on function public.oria_commerce_event_create_v1(uuid,uuid,text,text,text,text,timestamptz,timestamptz,timestamptz,timestamptz,text,text,text) from public, anon, authenticated;
revoke all on function public.oria_commerce_event_list_v1(uuid,uuid) from public, anon, authenticated;
revoke all on function public.oria_commerce_event_get_v1(uuid,uuid) from public, anon, authenticated;
revoke all on function public.oria_commerce_event_update_v1(uuid,uuid,text,text,text,timestamptz,timestamptz,timestamptz,timestamptz,text,text,text) from public, anon, authenticated;
revoke all on function public.oria_commerce_event_set_status_v1(uuid,uuid,text) from public, anon, authenticated;
revoke all on function public.oria_commerce_ticket_type_create_v1(uuid,uuid,text,text,bigint,integer) from public, anon, authenticated;
revoke all on function public.oria_commerce_ticket_types_list_v1(uuid,uuid) from public, anon, authenticated;
revoke all on function public.oria_commerce_event_public_get_v1(text) from public, anon, authenticated;
revoke all on function public.oria_commerce_public_order_create_v1(text,uuid,integer,text,text,text,text,text) from public, anon, authenticated;
revoke all on function public.oria_commerce_public_order_submit_payment_v1(text,text,text) from public, anon, authenticated;
revoke all on function public.oria_commerce_order_list_v1(uuid,uuid) from public, anon, authenticated;
revoke all on function public.oria_commerce_order_create_manual_v1(uuid,uuid,uuid,integer,text,text,text,text) from public, anon, authenticated;
revoke all on function public.oria_commerce_order_validate_payment_v1(uuid,uuid,uuid,text,text) from public, anon, authenticated;
revoke all on function public.oria_commerce_order_get_v1(uuid,uuid,uuid) from public, anon, authenticated;
revoke all on function public.oria_commerce_order_reject_payment_v1(uuid,uuid,uuid,text) from public, anon, authenticated;
revoke all on function public.oria_commerce_public_order_get_v1(text) from public, anon, authenticated;
revoke all on function public.oria_commerce_ticket_checkin_v1(uuid,uuid,uuid) from public, anon, authenticated;

grant execute on function public.oria_commerce_event_create_v1(uuid,uuid,text,text,text,text,timestamptz,timestamptz,timestamptz,timestamptz,text,text,text) to service_role;
grant execute on function public.oria_commerce_event_list_v1(uuid,uuid) to service_role;
grant execute on function public.oria_commerce_event_get_v1(uuid,uuid) to service_role;
grant execute on function public.oria_commerce_event_update_v1(uuid,uuid,text,text,text,timestamptz,timestamptz,timestamptz,timestamptz,text,text,text) to service_role;
grant execute on function public.oria_commerce_event_set_status_v1(uuid,uuid,text) to service_role;
grant execute on function public.oria_commerce_ticket_type_create_v1(uuid,uuid,text,text,bigint,integer) to service_role;
grant execute on function public.oria_commerce_ticket_types_list_v1(uuid,uuid) to service_role;
grant execute on function public.oria_commerce_event_public_get_v1(text) to service_role;
grant execute on function public.oria_commerce_public_order_create_v1(text,uuid,integer,text,text,text,text,text) to service_role;
grant execute on function public.oria_commerce_public_order_submit_payment_v1(text,text,text) to service_role;
grant execute on function public.oria_commerce_order_list_v1(uuid,uuid) to service_role;
grant execute on function public.oria_commerce_order_create_manual_v1(uuid,uuid,uuid,integer,text,text,text,text) to service_role;
grant execute on function public.oria_commerce_order_validate_payment_v1(uuid,uuid,uuid,text,text) to service_role;
grant execute on function public.oria_commerce_order_get_v1(uuid,uuid,uuid) to service_role;
grant execute on function public.oria_commerce_order_reject_payment_v1(uuid,uuid,uuid,text) to service_role;
grant execute on function public.oria_commerce_public_order_get_v1(text) to service_role;
grant execute on function public.oria_commerce_ticket_checkin_v1(uuid,uuid,uuid) to service_role;

commit;
 then
        raise exception 'Invalid ticket order details' using errcode = '22023';
    end if;
    if v_type.sales_open_at is not null and now() < v_type.sales_open_at
       or v_type.sales_close_at is not null and now() > v_type.sales_close_at then
        raise exception 'Ticket type sales are closed' using errcode = '55000';
    end if;
    select coalesce(sum(o.quantity),0) into v_reserved
      from public.oria_commerce_ticket_orders o
     where o.ticket_type_id = v_type.id
       and o.payment_status in ('pending_payment','payment_submitted','paid')
       and (o.payment_status = 'paid' or o.expires_at > now());
    if v_reserved + p_quantity > v_type.quantity_total then
        raise exception 'Not enough tickets available' using errcode = '22023';
    end if;

    -- Keep the event buyer in the CRM using a web-channel identity. This deliberately
    -- does not merge WhatsApp and web identities automatically.
    v_phone := btrim(p_buyer_phone);
    perform pg_advisory_xact_lock(hashtext(v_event.business_id::text), hashtext(v_phone));
    select i.customer_id into v_customer_id
      from public.oria_commerce_customer_identities i
     where i.business_id = v_event.business_id and i.channel = 'web'
       and i.identity_type = 'phone' and i.value_normalized = v_phone
     limit 1 for update;
    select b.owner_user_id into v_owner from public.oria_commerce_businesses b
     where b.id = v_event.business_id;
    if v_customer_id is null then
        insert into public.oria_commerce_customers (
            business_id, display_name, source_channel, created_by_user_id
        ) values (
            v_event.business_id, btrim(p_buyer_name), 'web', v_owner
        ) returning id into v_customer_id;
        insert into public.oria_commerce_customer_identities (
            business_id, customer_id, channel, identity_type,
            value_display, value_normalized, is_primary, created_by_user_id
        ) values (
            v_event.business_id, v_customer_id, 'web', 'phone',
            v_phone, v_phone, true, v_owner
        );
    else
        update public.oria_commerce_customers
           set display_name = case when char_length(btrim(display_name)) = 0 then btrim(p_buyer_name) else display_name end,
               updated_at = now()
         where id = v_customer_id and business_id = v_event.business_id;
    end if;

    v_reference := 'EVT-' || upper(substr(replace(gen_random_uuid()::text, '-', ''), 1, 10));
    insert into public.oria_commerce_ticket_orders (
        business_id, event_id, ticket_type_id, customer_id, reference,
        access_token_sha256, buyer_name, buyer_phone, buyer_email,
        quantity, unit_price, total_amount, currency, payment_method,
        payment_status, source, expires_at
    ) values (
        v_event.business_id, v_event.id, v_type.id, v_customer_id, v_reference,
        p_access_token_sha256, btrim(p_buyer_name), v_phone, nullif(btrim(p_buyer_email), ''),
        p_quantity, v_type.unit_price, v_type.unit_price * p_quantity, v_event.currency,
        p_payment_method, 'pending_payment', 'web', now() + interval '30 minutes'
    ) returning * into v_order;

    return jsonb_build_object(
        'id', v_order.id,
        'reference', v_order.reference,
        'buyer_name', v_order.buyer_name,
        'buyer_phone', v_order.buyer_phone,
        'quantity', v_order.quantity,
        'unit_price', v_order.unit_price,
        'total_amount', v_order.total_amount,
        'currency', v_order.currency,
        'payment_method', v_order.payment_method,
        'payment_status', v_order.payment_status,
        'expires_at', v_order.expires_at,
        'event_title', v_event.title,
        'ticket_type_name', v_type.name,
        'airtel_money_number', v_event.airtel_money_number,
        'moov_money_number', v_event.moov_money_number,
        'payment_instructions', v_event.payment_instructions
    );
end;
$function$;

create or replace function public.oria_commerce_public_order_submit_payment_v1(
    p_access_token_sha256 text, p_payment_reference text, p_payer_phone text
) returns jsonb language plpgsql security definer set search_path = pg_catalog, public
as $function$
declare v_order public.oria_commerce_ticket_orders%rowtype;
begin
    select * into v_order from public.oria_commerce_ticket_orders o
     where o.access_token_sha256 = p_access_token_sha256 for update;
    if not found then raise exception 'Order not found' using errcode = 'P0002'; end if;
    if v_order.payment_status not in ('pending_payment','rejected') then
        raise exception 'Payment details already submitted or order closed' using errcode = '55000';
    end if;
    if v_order.expires_at is not null and v_order.expires_at < now() then
        update public.oria_commerce_ticket_orders set payment_status = 'expired', updated_at = now()
         where id = v_order.id;
        raise exception 'Order payment window expired' using errcode = '55000';
    end if;
    if p_payment_reference is null or char_length(btrim(p_payment_reference)) not between 3 and 120
       or (p_payer_phone is not null and p_payer_phone !~ '^[+][1-9][0-9]{7,14}$') then
        raise exception 'Invalid payment reference' using errcode = '22023';
    end if;
    update public.oria_commerce_ticket_orders set
        payment_status = 'payment_submitted',
        payment_reference = btrim(p_payment_reference),
        payer_phone = nullif(btrim(p_payer_phone), ''),
        payment_submitted_at = now(),
        expires_at = now() + interval '24 hours',
        updated_at = now()
    where id = v_order.id returning * into v_order;
    return jsonb_build_object(
        'id', v_order.id,
        'reference', v_order.reference,
        'payment_status', v_order.payment_status,
        'payment_reference', v_order.payment_reference,
        'payment_submitted_at', v_order.payment_submitted_at,
        'expires_at', v_order.expires_at
    );
end;
$function$;

create or replace function public.oria_commerce_order_list_v1(
    p_user_id uuid, p_event_id uuid
) returns jsonb language plpgsql security definer set search_path = pg_catalog, public
as $function$
declare v_event public.oria_commerce_events%rowtype; v_result jsonb;
begin
    select * into v_event from public.oria_commerce_events e where e.id = p_event_id;
    if not found then raise exception 'Commerce event not found' using errcode = 'P0002'; end if;
    if not exists (
        select 1 from public.oria_commerce_members m
         where m.business_id = v_event.business_id and m.user_id = p_user_id and m.status = 'active'
    ) then
        raise exception 'Commerce membership required' using errcode = '42501';
    end if;
    select coalesce(jsonb_agg(
        (to_jsonb(o) - ARRAY['access_token_sha256']) || jsonb_build_object(
            'ticket_type_name', t.name,
            'tickets', (select count(*) from public.oria_commerce_tickets k where k.order_id = o.id)
        ) order by o.created_at desc
    ), '[]'::jsonb) into v_result
    from public.oria_commerce_ticket_orders o
    join public.oria_commerce_ticket_types t on t.id = o.ticket_type_id
    where o.event_id = p_event_id;
    return v_result;
end;
$function$;

create or replace function public.oria_commerce_order_create_manual_v1(
    p_user_id uuid, p_event_id uuid, p_ticket_type_id uuid, p_quantity integer,
    p_buyer_name text, p_buyer_phone text, p_payment_method text, p_payment_note text
) returns jsonb language plpgsql security definer set search_path = pg_catalog, public
as $function$
declare
    v_event public.oria_commerce_events%rowtype;
    v_type public.oria_commerce_ticket_types%rowtype;
    v_order public.oria_commerce_ticket_orders%rowtype;
    v_role text;
    v_reserved bigint;
    v_reference text;
    v_customer_id uuid;
    v_phone text;
begin
    select * into v_event from public.oria_commerce_events e where e.id = p_event_id for update;
    if not found then raise exception 'Commerce event not found' using errcode = 'P0002'; end if;
    select m.role into v_role from public.oria_commerce_members m
     where m.business_id = v_event.business_id and m.user_id = p_user_id and m.status = 'active' for update;
    if not found or v_role not in ('owner','admin','operator') then
        raise exception 'Commerce write membership required' using errcode = '42501';
    end if;
    if v_event.status not in ('draft','published') then
        raise exception 'Event not available for sales' using errcode = '55000';
    end if;
    select * into v_type from public.oria_commerce_ticket_types t
     where t.id = p_ticket_type_id and t.event_id = p_event_id and t.business_id = v_event.business_id
       and t.is_active = true for update;
    if not found then raise exception 'Ticket type not found' using errcode = 'P0002'; end if;
    if p_quantity is null or p_quantity not between 1 and 8
       or p_buyer_name is null or char_length(btrim(p_buyer_name)) not between 1 and 160
       or p_buyer_phone is null or p_buyer_phone !~ '^[+][1-9][0-9]{7,14}$'
       or p_payment_method not in ('airtel_money','moov_money','cash','other')
       or (p_payment_note is not null and char_length(p_payment_note) > 1000) then
        raise exception 'Invalid manual order details' using errcode = '22023';
    end if;
    select coalesce(sum(o.quantity),0) into v_reserved from public.oria_commerce_ticket_orders o
     where o.ticket_type_id = v_type.id
       and o.payment_status in ('pending_payment','payment_submitted','paid')
       and (o.payment_status = 'paid' or o.expires_at > now());
    if v_reserved + p_quantity > v_type.quantity_total then
        raise exception 'Not enough tickets available' using errcode = '22023';
    end if;
    -- Link manual/event-team sales to a CRM record through the manual channel.
    -- We do not auto-merge this identity with WhatsApp or web identities.
    v_phone := btrim(p_buyer_phone);
    perform pg_advisory_xact_lock(hashtext(v_event.business_id::text), hashtext(v_phone));
    select i.customer_id into v_customer_id
      from public.oria_commerce_customer_identities i
     where i.business_id = v_event.business_id and i.channel = 'manual'
       and i.identity_type = 'phone' and i.value_normalized = v_phone
     limit 1 for update;
    if v_customer_id is null then
        insert into public.oria_commerce_customers (
            business_id, display_name, source_channel, created_by_user_id
        ) values (
            v_event.business_id, btrim(p_buyer_name), 'manual', p_user_id
        ) returning id into v_customer_id;
        insert into public.oria_commerce_customer_identities (
            business_id, customer_id, channel, identity_type,
            value_display, value_normalized, is_primary, created_by_user_id
        ) values (
            v_event.business_id, v_customer_id, 'manual', 'phone',
            v_phone, v_phone, true, p_user_id
        );
    end if;

    v_reference := 'EVT-' || upper(substr(replace(gen_random_uuid()::text, '-', ''), 1, 10));
    insert into public.oria_commerce_ticket_orders (
        business_id,event_id,ticket_type_id,customer_id,reference,buyer_name,buyer_phone,
        quantity,unit_price,total_amount,currency,payment_method,payment_status,
        payment_reference,payment_note,source,created_by_user_id,expires_at
    ) values (
        v_event.business_id,v_event.id,v_type.id,v_customer_id,v_reference,btrim(p_buyer_name),v_phone,
        p_quantity,v_type.unit_price,v_type.unit_price*p_quantity,v_event.currency,
        p_payment_method,
        case when p_payment_method in ('airtel_money','moov_money') and nullif(btrim(p_payment_note),'') is not null
             then 'payment_submitted' else 'pending_payment' end,
        case when p_payment_method in ('airtel_money','moov_money') then nullif(btrim(p_payment_note),'') else null end,
        case when p_payment_method in ('airtel_money','moov_money') then null else nullif(btrim(p_payment_note),'') end,
        'manual',p_user_id,now()+interval '24 hours'
    ) returning * into v_order;
    return (to_jsonb(v_order) - ARRAY['access_token_sha256']) || jsonb_build_object('ticket_type_name',v_type.name,'event_title',v_event.title);
end;
$function$;

create or replace function public.oria_commerce_order_validate_payment_v1(
    p_user_id uuid, p_event_id uuid, p_order_id uuid,
    p_payment_reference text, p_payment_note text
) returns jsonb language plpgsql security definer set search_path = pg_catalog, public
as $function$
declare
    v_order public.oria_commerce_ticket_orders%rowtype;
    v_role text;
    v_tickets jsonb;
    v_index integer;
    v_reference text;
    v_ticket public.oria_commerce_tickets%rowtype;
begin
    select * into v_order from public.oria_commerce_ticket_orders o where o.id = p_order_id for update;
    if not found or v_order.event_id <> p_event_id then raise exception 'Ticket order not found' using errcode = 'P0002'; end if;
    select m.role into v_role from public.oria_commerce_members m
     where m.business_id = v_order.business_id and m.user_id = p_user_id and m.status = 'active' for update;
    if not found or v_role not in ('owner','admin','operator') then
        raise exception 'Commerce write membership required' using errcode = '42501';
    end if;
    if v_order.payment_status in ('cancelled','refunded','expired','rejected') then
        raise exception 'Order cannot be confirmed in its current state' using errcode = '55000';
    end if;
    v_reference := nullif(btrim(coalesce(p_payment_reference, v_order.payment_reference)), '');
    if v_order.payment_method in ('airtel_money','moov_money') and v_reference is null then
        raise exception 'Airtel/Moov payment reference is required before confirmation' using errcode = '22023';
    end if;
    if v_reference is not null and char_length(v_reference) not between 3 and 120 then
        raise exception 'Invalid payment reference' using errcode = '22023';
    end if;
    if v_order.payment_status <> 'paid' then
        if v_order.expires_at is not null and v_order.expires_at < now() then
            update public.oria_commerce_ticket_orders set payment_status = 'expired', updated_at = now()
             where id = v_order.id;
            raise exception 'Order reservation expired' using errcode = '55000';
        end if;
        update public.oria_commerce_ticket_orders set
            payment_status = 'paid', paid_at = now(),
            verified_by_user_id = p_user_id,
            payment_reference = v_reference,
            payment_note = coalesce(nullif(btrim(p_payment_note),''), payment_note),
            updated_at = now()
        where id = v_order.id returning * into v_order;
    end if;
    if not exists (select 1 from public.oria_commerce_tickets t where t.order_id = v_order.id) then
        for v_index in 1..v_order.quantity loop
            insert into public.oria_commerce_tickets (
                business_id,event_id,order_id,ticket_type_id,ticket_code,holder_name,holder_phone
            ) values (
                v_order.business_id,v_order.event_id,v_order.id,v_order.ticket_type_id,
                'TKT-' || upper(substr(replace(gen_random_uuid()::text, '-', ''), 1, 10)),
                v_order.buyer_name,v_order.buyer_phone
            ) returning * into v_ticket;
        end loop;
    end if;
    select coalesce(jsonb_agg(to_jsonb(t) order by t.issued_at,t.ticket_code),'[]'::jsonb)
      into v_tickets from public.oria_commerce_tickets t where t.order_id = v_order.id;
    return (to_jsonb(v_order) - ARRAY['access_token_sha256']) || jsonb_build_object(
        'tickets', v_tickets,
        'event_title', (select e.title from public.oria_commerce_events e where e.id = v_order.event_id),
        'ticket_type_name', (select t.name from public.oria_commerce_ticket_types t where t.id = v_order.ticket_type_id)
    );
end;
$function$;

create or replace function public.oria_commerce_public_order_get_v1(p_access_token_sha256 text)
returns jsonb language plpgsql security definer set search_path = pg_catalog, public
as $function$
declare v_order public.oria_commerce_ticket_orders%rowtype; v_event public.oria_commerce_events%rowtype;
    v_ticket_type public.oria_commerce_ticket_types%rowtype; v_tickets jsonb;
begin
    select * into v_order from public.oria_commerce_ticket_orders o
     where o.access_token_sha256 = p_access_token_sha256;
    if not found then raise exception 'Order not found' using errcode = 'P0002'; end if;
    select * into v_event from public.oria_commerce_events e where e.id = v_order.event_id;
    select * into v_ticket_type from public.oria_commerce_ticket_types t where t.id = v_order.ticket_type_id;
    select coalesce(jsonb_agg(jsonb_build_object(
        'id',t.id,'ticket_code',t.ticket_code,'qr_token',t.qr_token,'holder_name',t.holder_name,
        'status',t.status,'checked_in_at',t.checked_in_at
    ) order by t.ticket_code),'[]'::jsonb) into v_tickets
      from public.oria_commerce_tickets t where t.order_id = v_order.id;
    return jsonb_build_object(
        'order', jsonb_build_object(
            'reference',v_order.reference,'buyer_name',v_order.buyer_name,'buyer_phone',v_order.buyer_phone,
            'quantity',v_order.quantity,'total_amount',v_order.total_amount,
            'currency',v_order.currency,'payment_method',v_order.payment_method,
            'payment_status',v_order.payment_status,'payment_reference',v_order.payment_reference,
            'created_at',v_order.created_at
        ),
        'event', jsonb_build_object(
            'title',v_event.title,'slug',v_event.slug,'venue',v_event.venue,
            'starts_at',v_event.starts_at,'timezone',v_event.timezone
        ),
        'ticket_type',jsonb_build_object('name',v_ticket_type.name),
        'tickets',case when v_order.payment_status = 'paid' then v_tickets else '[]'::jsonb end
    );
end;
$function$;

create or replace function public.oria_commerce_order_get_v1(
    p_user_id uuid, p_event_id uuid, p_order_id uuid
) returns jsonb language plpgsql security definer set search_path = pg_catalog, public
as $function$
declare
    v_event public.oria_commerce_events%rowtype;
    v_order public.oria_commerce_ticket_orders%rowtype;
    v_type public.oria_commerce_ticket_types%rowtype;
    v_tickets jsonb;
begin
    select * into v_event from public.oria_commerce_events e where e.id = p_event_id;
    if not found then raise exception 'Event not found' using errcode = 'P0002'; end if;
    if not exists (
        select 1 from public.oria_commerce_members m
         where m.business_id = v_event.business_id and m.user_id = p_user_id and m.status = 'active'
    ) then
        raise exception 'Commerce membership required' using errcode = '42501';
    end if;
    select * into v_order from public.oria_commerce_ticket_orders o
     where o.id = p_order_id and o.event_id = p_event_id and o.business_id = v_event.business_id;
    if not found then raise exception 'Ticket order not found' using errcode = 'P0002'; end if;
    select * into v_type from public.oria_commerce_ticket_types t where t.id = v_order.ticket_type_id;
    select coalesce(jsonb_agg(to_jsonb(t) order by t.ticket_code),'[]'::jsonb)
      into v_tickets from public.oria_commerce_tickets t where t.order_id = v_order.id;
    return jsonb_build_object(
        'order', to_jsonb(v_order) - ARRAY['access_token_sha256'],
        'event', jsonb_build_object(
            'title',v_event.title,'slug',v_event.slug,'venue',v_event.venue,
            'starts_at',v_event.starts_at,'timezone',v_event.timezone
        ),
        'ticket_type', jsonb_build_object('name',v_type.name),
        'tickets',v_tickets
    );
end;
$function$;

create or replace function public.oria_commerce_order_reject_payment_v1(
    p_user_id uuid, p_event_id uuid, p_order_id uuid, p_note text
) returns jsonb language plpgsql security definer set search_path = pg_catalog, public
as $function$
declare
    v_event public.oria_commerce_events%rowtype;
    v_order public.oria_commerce_ticket_orders%rowtype;
    v_role text;
begin
    select * into v_event from public.oria_commerce_events e where e.id = p_event_id;
    if not found then raise exception 'Event not found' using errcode = 'P0002'; end if;
    select * into v_order from public.oria_commerce_ticket_orders o
     where o.id = p_order_id and o.event_id = p_event_id and o.business_id = v_event.business_id
     for update;
    if not found then raise exception 'Ticket order not found' using errcode = 'P0002'; end if;
    select m.role into v_role from public.oria_commerce_members m
     where m.business_id = v_order.business_id and m.user_id = p_user_id and m.status = 'active' for update;
    if not found or v_role not in ('owner','admin','operator') then
        raise exception 'Commerce write membership required' using errcode = '42501';
    end if;
    if v_order.payment_status not in ('pending_payment','payment_submitted') then
        raise exception 'Order cannot be rejected in its current state' using errcode = '55000';
    end if;
    update public.oria_commerce_ticket_orders set
        payment_status = 'rejected',
        payment_note = coalesce(nullif(btrim(p_note),''), payment_note),
        expires_at = now() + interval '24 hours',
        updated_at = now()
    where id = v_order.id returning * into v_order;
    return to_jsonb(v_order) - ARRAY['access_token_sha256'];
end;
$function$;

create or replace function public.oria_commerce_ticket_checkin_v1(
    p_user_id uuid, p_event_id uuid, p_qr_token uuid
) returns jsonb language plpgsql security definer set search_path = pg_catalog, public
as $function$
declare
    v_event public.oria_commerce_events%rowtype;
    v_ticket public.oria_commerce_tickets%rowtype;
    v_role text;
begin
    select * into v_event from public.oria_commerce_events e where e.id = p_event_id;
    if not found then raise exception 'Event not found' using errcode = 'P0002'; end if;
    select m.role into v_role from public.oria_commerce_members m
     where m.business_id = v_event.business_id and m.user_id = p_user_id and m.status = 'active' for update;
    if not found or v_role not in ('owner','admin','operator') then
        raise exception 'Commerce check-in permission required' using errcode = '42501';
    end if;
    select * into v_ticket from public.oria_commerce_tickets t
     where t.event_id = p_event_id and t.qr_token = p_qr_token for update;
    if not found then return jsonb_build_object('result','invalid'); end if;
    if v_ticket.status = 'checked_in' then
        return jsonb_build_object(
            'result','already_used','ticket_code',v_ticket.ticket_code,
            'holder_name',v_ticket.holder_name,'checked_in_at',v_ticket.checked_in_at
        );
    end if;
    if v_ticket.status <> 'valid' then
        return jsonb_build_object('result','invalidated','ticket_code',v_ticket.ticket_code,'status',v_ticket.status);
    end if;
    update public.oria_commerce_tickets set
        status = 'checked_in', checked_in_at = now(), checked_in_by_user_id = p_user_id
    where id = v_ticket.id returning * into v_ticket;
    return jsonb_build_object(
        'result','accepted','ticket_code',v_ticket.ticket_code,
        'holder_name',v_ticket.holder_name,'checked_in_at',v_ticket.checked_in_at
    );
end;
$function$;

-- Private RPC execution: backend only.
revoke all on function public.oria_commerce_event_create_v1(uuid,uuid,text,text,text,text,timestamptz,timestamptz,timestamptz,timestamptz,text,text,text) from public, anon, authenticated;
revoke all on function public.oria_commerce_event_list_v1(uuid,uuid) from public, anon, authenticated;
revoke all on function public.oria_commerce_event_get_v1(uuid,uuid) from public, anon, authenticated;
revoke all on function public.oria_commerce_event_update_v1(uuid,uuid,text,text,text,timestamptz,timestamptz,timestamptz,timestamptz,text,text,text) from public, anon, authenticated;
revoke all on function public.oria_commerce_event_set_status_v1(uuid,uuid,text) from public, anon, authenticated;
revoke all on function public.oria_commerce_ticket_type_create_v1(uuid,uuid,text,text,bigint,integer) from public, anon, authenticated;
revoke all on function public.oria_commerce_ticket_types_list_v1(uuid,uuid) from public, anon, authenticated;
revoke all on function public.oria_commerce_event_public_get_v1(text) from public, anon, authenticated;
revoke all on function public.oria_commerce_public_order_create_v1(text,uuid,integer,text,text,text,text,text) from public, anon, authenticated;
revoke all on function public.oria_commerce_public_order_submit_payment_v1(text,text,text) from public, anon, authenticated;
revoke all on function public.oria_commerce_order_list_v1(uuid,uuid) from public, anon, authenticated;
revoke all on function public.oria_commerce_order_create_manual_v1(uuid,uuid,uuid,integer,text,text,text,text) from public, anon, authenticated;
revoke all on function public.oria_commerce_order_validate_payment_v1(uuid,uuid,uuid,text,text) from public, anon, authenticated;
revoke all on function public.oria_commerce_order_get_v1(uuid,uuid,uuid) from public, anon, authenticated;
revoke all on function public.oria_commerce_order_reject_payment_v1(uuid,uuid,uuid,text) from public, anon, authenticated;
revoke all on function public.oria_commerce_public_order_get_v1(text) from public, anon, authenticated;
revoke all on function public.oria_commerce_ticket_checkin_v1(uuid,uuid,uuid) from public, anon, authenticated;

grant execute on function public.oria_commerce_event_create_v1(uuid,uuid,text,text,text,text,timestamptz,timestamptz,timestamptz,timestamptz,text,text,text) to service_role;
grant execute on function public.oria_commerce_event_list_v1(uuid,uuid) to service_role;
grant execute on function public.oria_commerce_event_get_v1(uuid,uuid) to service_role;
grant execute on function public.oria_commerce_event_update_v1(uuid,uuid,text,text,text,timestamptz,timestamptz,timestamptz,timestamptz,text,text,text) to service_role;
grant execute on function public.oria_commerce_event_set_status_v1(uuid,uuid,text) to service_role;
grant execute on function public.oria_commerce_ticket_type_create_v1(uuid,uuid,text,text,bigint,integer) to service_role;
grant execute on function public.oria_commerce_ticket_types_list_v1(uuid,uuid) to service_role;
grant execute on function public.oria_commerce_event_public_get_v1(text) to service_role;
grant execute on function public.oria_commerce_public_order_create_v1(text,uuid,integer,text,text,text,text,text) to service_role;
grant execute on function public.oria_commerce_public_order_submit_payment_v1(text,text,text) to service_role;
grant execute on function public.oria_commerce_order_list_v1(uuid,uuid) to service_role;
grant execute on function public.oria_commerce_order_create_manual_v1(uuid,uuid,uuid,integer,text,text,text,text) to service_role;
grant execute on function public.oria_commerce_order_validate_payment_v1(uuid,uuid,uuid,text,text) to service_role;
grant execute on function public.oria_commerce_order_get_v1(uuid,uuid,uuid) to service_role;
grant execute on function public.oria_commerce_order_reject_payment_v1(uuid,uuid,uuid,text) to service_role;
grant execute on function public.oria_commerce_public_order_get_v1(text) to service_role;
grant execute on function public.oria_commerce_ticket_checkin_v1(uuid,uuid,uuid) to service_role;

commit;
 then
        raise exception 'Invalid ticket order details' using errcode = '22023';
    end if;
    if v_type.sales_open_at is not null and now() < v_type.sales_open_at
       or v_type.sales_close_at is not null and now() > v_type.sales_close_at then
        raise exception 'Ticket type sales are closed' using errcode = '55000';
    end if;
    select coalesce(sum(o.quantity),0) into v_reserved
      from public.oria_commerce_ticket_orders o
     where o.ticket_type_id = v_type.id
       and o.payment_status in ('pending_payment','payment_submitted','paid')
       and (o.payment_status = 'paid' or o.expires_at > now());
    if v_reserved + p_quantity > v_type.quantity_total then
        raise exception 'Not enough tickets available' using errcode = '22023';
    end if;

    -- Keep the event buyer in the CRM using a web-channel identity. This deliberately
    -- does not merge WhatsApp and web identities automatically.
    v_phone := btrim(p_buyer_phone);
    perform pg_advisory_xact_lock(hashtext(v_event.business_id::text), hashtext(v_phone));
    select i.customer_id into v_customer_id
      from public.oria_commerce_customer_identities i
     where i.business_id = v_event.business_id and i.channel = 'web'
       and i.identity_type = 'phone' and i.value_normalized = v_phone
     limit 1 for update;
    select b.owner_user_id into v_owner from public.oria_commerce_businesses b
     where b.id = v_event.business_id;
    if v_customer_id is null then
        insert into public.oria_commerce_customers (
            business_id, display_name, source_channel, created_by_user_id
        ) values (
            v_event.business_id, btrim(p_buyer_name), 'web', v_owner
        ) returning id into v_customer_id;
        insert into public.oria_commerce_customer_identities (
            business_id, customer_id, channel, identity_type,
            value_display, value_normalized, is_primary, created_by_user_id
        ) values (
            v_event.business_id, v_customer_id, 'web', 'phone',
            v_phone, v_phone, true, v_owner
        );
    else
        update public.oria_commerce_customers
           set display_name = case when char_length(btrim(display_name)) = 0 then btrim(p_buyer_name) else display_name end,
               updated_at = now()
         where id = v_customer_id and business_id = v_event.business_id;
    end if;

    v_reference := 'EVT-' || upper(substr(replace(gen_random_uuid()::text, '-', ''), 1, 10));
    insert into public.oria_commerce_ticket_orders (
        business_id, event_id, ticket_type_id, customer_id, reference,
        access_token_sha256, buyer_name, buyer_phone, buyer_email,
        quantity, unit_price, total_amount, currency, payment_method,
        payment_status, source, expires_at
    ) values (
        v_event.business_id, v_event.id, v_type.id, v_customer_id, v_reference,
        p_access_token_sha256, btrim(p_buyer_name), v_phone, nullif(btrim(p_buyer_email), ''),
        p_quantity, v_type.unit_price, v_type.unit_price * p_quantity, v_event.currency,
        p_payment_method, 'pending_payment', 'web', now() + interval '30 minutes'
    ) returning * into v_order;

    return jsonb_build_object(
        'id', v_order.id,
        'reference', v_order.reference,
        'buyer_name', v_order.buyer_name,
        'buyer_phone', v_order.buyer_phone,
        'quantity', v_order.quantity,
        'unit_price', v_order.unit_price,
        'total_amount', v_order.total_amount,
        'currency', v_order.currency,
        'payment_method', v_order.payment_method,
        'payment_status', v_order.payment_status,
        'expires_at', v_order.expires_at,
        'event_title', v_event.title,
        'ticket_type_name', v_type.name,
        'airtel_money_number', v_event.airtel_money_number,
        'moov_money_number', v_event.moov_money_number,
        'payment_instructions', v_event.payment_instructions
    );
end;
$function$;

create or replace function public.oria_commerce_public_order_submit_payment_v1(
    p_access_token_sha256 text, p_payment_reference text, p_payer_phone text
) returns jsonb language plpgsql security definer set search_path = pg_catalog, public
as $function$
declare v_order public.oria_commerce_ticket_orders%rowtype;
begin
    select * into v_order from public.oria_commerce_ticket_orders o
     where o.access_token_sha256 = p_access_token_sha256 for update;
    if not found then raise exception 'Order not found' using errcode = 'P0002'; end if;
    if v_order.payment_status not in ('pending_payment','rejected') then
        raise exception 'Payment details already submitted or order closed' using errcode = '55000';
    end if;
    if v_order.expires_at is not null and v_order.expires_at < now() then
        update public.oria_commerce_ticket_orders set payment_status = 'expired', updated_at = now()
         where id = v_order.id;
        raise exception 'Order payment window expired' using errcode = '55000';
    end if;
    if p_payment_reference is null or char_length(btrim(p_payment_reference)) not between 3 and 120
       or (p_payer_phone is not null and p_payer_phone !~ '^[+][1-9][0-9]{7,14}$') then
        raise exception 'Invalid payment reference' using errcode = '22023';
    end if;
    update public.oria_commerce_ticket_orders set
        payment_status = 'payment_submitted',
        payment_reference = btrim(p_payment_reference),
        payer_phone = nullif(btrim(p_payer_phone), ''),
        payment_submitted_at = now(),
        expires_at = now() + interval '24 hours',
        updated_at = now()
    where id = v_order.id returning * into v_order;
    return jsonb_build_object(
        'id', v_order.id,
        'reference', v_order.reference,
        'payment_status', v_order.payment_status,
        'payment_reference', v_order.payment_reference,
        'payment_submitted_at', v_order.payment_submitted_at,
        'expires_at', v_order.expires_at
    );
end;
$function$;

create or replace function public.oria_commerce_order_list_v1(
    p_user_id uuid, p_event_id uuid
) returns jsonb language plpgsql security definer set search_path = pg_catalog, public
as $function$
declare v_event public.oria_commerce_events%rowtype; v_result jsonb;
begin
    select * into v_event from public.oria_commerce_events e where e.id = p_event_id;
    if not found then raise exception 'Commerce event not found' using errcode = 'P0002'; end if;
    if not exists (
        select 1 from public.oria_commerce_members m
         where m.business_id = v_event.business_id and m.user_id = p_user_id and m.status = 'active'
    ) then
        raise exception 'Commerce membership required' using errcode = '42501';
    end if;
    select coalesce(jsonb_agg(
        (to_jsonb(o) - ARRAY['access_token_sha256']) || jsonb_build_object(
            'ticket_type_name', t.name,
            'tickets', (select count(*) from public.oria_commerce_tickets k where k.order_id = o.id)
        ) order by o.created_at desc
    ), '[]'::jsonb) into v_result
    from public.oria_commerce_ticket_orders o
    join public.oria_commerce_ticket_types t on t.id = o.ticket_type_id
    where o.event_id = p_event_id;
    return v_result;
end;
$function$;

create or replace function public.oria_commerce_order_create_manual_v1(
    p_user_id uuid, p_event_id uuid, p_ticket_type_id uuid, p_quantity integer,
    p_buyer_name text, p_buyer_phone text, p_payment_method text, p_payment_note text
) returns jsonb language plpgsql security definer set search_path = pg_catalog, public
as $function$
declare
    v_event public.oria_commerce_events%rowtype;
    v_type public.oria_commerce_ticket_types%rowtype;
    v_order public.oria_commerce_ticket_orders%rowtype;
    v_role text;
    v_reserved bigint;
    v_reference text;
    v_customer_id uuid;
    v_phone text;
begin
    select * into v_event from public.oria_commerce_events e where e.id = p_event_id for update;
    if not found then raise exception 'Commerce event not found' using errcode = 'P0002'; end if;
    select m.role into v_role from public.oria_commerce_members m
     where m.business_id = v_event.business_id and m.user_id = p_user_id and m.status = 'active' for update;
    if not found or v_role not in ('owner','admin','operator') then
        raise exception 'Commerce write membership required' using errcode = '42501';
    end if;
    if v_event.status not in ('draft','published') then
        raise exception 'Event not available for sales' using errcode = '55000';
    end if;
    select * into v_type from public.oria_commerce_ticket_types t
     where t.id = p_ticket_type_id and t.event_id = p_event_id and t.business_id = v_event.business_id
       and t.is_active = true for update;
    if not found then raise exception 'Ticket type not found' using errcode = 'P0002'; end if;
    if p_quantity is null or p_quantity not between 1 and 8
       or p_buyer_name is null or char_length(btrim(p_buyer_name)) not between 1 and 160
       or p_buyer_phone is null or p_buyer_phone !~ '^[+][1-9][0-9]{7,14}$'
       or p_payment_method not in ('airtel_money','moov_money','cash','other')
       or (p_payment_note is not null and char_length(p_payment_note) > 1000) then
        raise exception 'Invalid manual order details' using errcode = '22023';
    end if;
    select coalesce(sum(o.quantity),0) into v_reserved from public.oria_commerce_ticket_orders o
     where o.ticket_type_id = v_type.id
       and o.payment_status in ('pending_payment','payment_submitted','paid')
       and (o.payment_status = 'paid' or o.expires_at > now());
    if v_reserved + p_quantity > v_type.quantity_total then
        raise exception 'Not enough tickets available' using errcode = '22023';
    end if;
    -- Link manual/event-team sales to a CRM record through the manual channel.
    -- We do not auto-merge this identity with WhatsApp or web identities.
    v_phone := btrim(p_buyer_phone);
    perform pg_advisory_xact_lock(hashtext(v_event.business_id::text), hashtext(v_phone));
    select i.customer_id into v_customer_id
      from public.oria_commerce_customer_identities i
     where i.business_id = v_event.business_id and i.channel = 'manual'
       and i.identity_type = 'phone' and i.value_normalized = v_phone
     limit 1 for update;
    if v_customer_id is null then
        insert into public.oria_commerce_customers (
            business_id, display_name, source_channel, created_by_user_id
        ) values (
            v_event.business_id, btrim(p_buyer_name), 'manual', p_user_id
        ) returning id into v_customer_id;
        insert into public.oria_commerce_customer_identities (
            business_id, customer_id, channel, identity_type,
            value_display, value_normalized, is_primary, created_by_user_id
        ) values (
            v_event.business_id, v_customer_id, 'manual', 'phone',
            v_phone, v_phone, true, p_user_id
        );
    end if;

    v_reference := 'EVT-' || upper(substr(replace(gen_random_uuid()::text, '-', ''), 1, 10));
    insert into public.oria_commerce_ticket_orders (
        business_id,event_id,ticket_type_id,customer_id,reference,buyer_name,buyer_phone,
        quantity,unit_price,total_amount,currency,payment_method,payment_status,
        payment_reference,payment_note,source,created_by_user_id,expires_at
    ) values (
        v_event.business_id,v_event.id,v_type.id,v_customer_id,v_reference,btrim(p_buyer_name),v_phone,
        p_quantity,v_type.unit_price,v_type.unit_price*p_quantity,v_event.currency,
        p_payment_method,
        case when p_payment_method in ('airtel_money','moov_money') and nullif(btrim(p_payment_note),'') is not null
             then 'payment_submitted' else 'pending_payment' end,
        case when p_payment_method in ('airtel_money','moov_money') then nullif(btrim(p_payment_note),'') else null end,
        case when p_payment_method in ('airtel_money','moov_money') then null else nullif(btrim(p_payment_note),'') end,
        'manual',p_user_id,now()+interval '24 hours'
    ) returning * into v_order;
    return (to_jsonb(v_order) - ARRAY['access_token_sha256']) || jsonb_build_object('ticket_type_name',v_type.name,'event_title',v_event.title);
end;
$function$;

create or replace function public.oria_commerce_order_validate_payment_v1(
    p_user_id uuid, p_event_id uuid, p_order_id uuid,
    p_payment_reference text, p_payment_note text
) returns jsonb language plpgsql security definer set search_path = pg_catalog, public
as $function$
declare
    v_order public.oria_commerce_ticket_orders%rowtype;
    v_role text;
    v_tickets jsonb;
    v_index integer;
    v_reference text;
    v_ticket public.oria_commerce_tickets%rowtype;
begin
    select * into v_order from public.oria_commerce_ticket_orders o where o.id = p_order_id for update;
    if not found or v_order.event_id <> p_event_id then raise exception 'Ticket order not found' using errcode = 'P0002'; end if;
    select m.role into v_role from public.oria_commerce_members m
     where m.business_id = v_order.business_id and m.user_id = p_user_id and m.status = 'active' for update;
    if not found or v_role not in ('owner','admin','operator') then
        raise exception 'Commerce write membership required' using errcode = '42501';
    end if;
    if v_order.payment_status in ('cancelled','refunded','expired','rejected') then
        raise exception 'Order cannot be confirmed in its current state' using errcode = '55000';
    end if;
    v_reference := nullif(btrim(coalesce(p_payment_reference, v_order.payment_reference)), '');
    if v_order.payment_method in ('airtel_money','moov_money') and v_reference is null then
        raise exception 'Airtel/Moov payment reference is required before confirmation' using errcode = '22023';
    end if;
    if v_reference is not null and char_length(v_reference) not between 3 and 120 then
        raise exception 'Invalid payment reference' using errcode = '22023';
    end if;
    if v_order.payment_status <> 'paid' then
        if v_order.expires_at is not null and v_order.expires_at < now() then
            update public.oria_commerce_ticket_orders set payment_status = 'expired', updated_at = now()
             where id = v_order.id;
            raise exception 'Order reservation expired' using errcode = '55000';
        end if;
        update public.oria_commerce_ticket_orders set
            payment_status = 'paid', paid_at = now(),
            verified_by_user_id = p_user_id,
            payment_reference = v_reference,
            payment_note = coalesce(nullif(btrim(p_payment_note),''), payment_note),
            updated_at = now()
        where id = v_order.id returning * into v_order;
    end if;
    if not exists (select 1 from public.oria_commerce_tickets t where t.order_id = v_order.id) then
        for v_index in 1..v_order.quantity loop
            insert into public.oria_commerce_tickets (
                business_id,event_id,order_id,ticket_type_id,ticket_code,holder_name,holder_phone
            ) values (
                v_order.business_id,v_order.event_id,v_order.id,v_order.ticket_type_id,
                'TKT-' || upper(substr(replace(gen_random_uuid()::text, '-', ''), 1, 10)),
                v_order.buyer_name,v_order.buyer_phone
            ) returning * into v_ticket;
        end loop;
    end if;
    select coalesce(jsonb_agg(to_jsonb(t) order by t.issued_at,t.ticket_code),'[]'::jsonb)
      into v_tickets from public.oria_commerce_tickets t where t.order_id = v_order.id;
    return (to_jsonb(v_order) - ARRAY['access_token_sha256']) || jsonb_build_object(
        'tickets', v_tickets,
        'event_title', (select e.title from public.oria_commerce_events e where e.id = v_order.event_id),
        'ticket_type_name', (select t.name from public.oria_commerce_ticket_types t where t.id = v_order.ticket_type_id)
    );
end;
$function$;

create or replace function public.oria_commerce_public_order_get_v1(p_access_token_sha256 text)
returns jsonb language plpgsql security definer set search_path = pg_catalog, public
as $function$
declare v_order public.oria_commerce_ticket_orders%rowtype; v_event public.oria_commerce_events%rowtype;
    v_ticket_type public.oria_commerce_ticket_types%rowtype; v_tickets jsonb;
begin
    select * into v_order from public.oria_commerce_ticket_orders o
     where o.access_token_sha256 = p_access_token_sha256;
    if not found then raise exception 'Order not found' using errcode = 'P0002'; end if;
    select * into v_event from public.oria_commerce_events e where e.id = v_order.event_id;
    select * into v_ticket_type from public.oria_commerce_ticket_types t where t.id = v_order.ticket_type_id;
    select coalesce(jsonb_agg(jsonb_build_object(
        'id',t.id,'ticket_code',t.ticket_code,'qr_token',t.qr_token,'holder_name',t.holder_name,
        'status',t.status,'checked_in_at',t.checked_in_at
    ) order by t.ticket_code),'[]'::jsonb) into v_tickets
      from public.oria_commerce_tickets t where t.order_id = v_order.id;
    return jsonb_build_object(
        'order', jsonb_build_object(
            'reference',v_order.reference,'buyer_name',v_order.buyer_name,'buyer_phone',v_order.buyer_phone,
            'quantity',v_order.quantity,'total_amount',v_order.total_amount,
            'currency',v_order.currency,'payment_method',v_order.payment_method,
            'payment_status',v_order.payment_status,'payment_reference',v_order.payment_reference,
            'created_at',v_order.created_at
        ),
        'event', jsonb_build_object(
            'title',v_event.title,'slug',v_event.slug,'venue',v_event.venue,
            'starts_at',v_event.starts_at,'timezone',v_event.timezone
        ),
        'ticket_type',jsonb_build_object('name',v_ticket_type.name),
        'tickets',case when v_order.payment_status = 'paid' then v_tickets else '[]'::jsonb end
    );
end;
$function$;

create or replace function public.oria_commerce_order_get_v1(
    p_user_id uuid, p_event_id uuid, p_order_id uuid
) returns jsonb language plpgsql security definer set search_path = pg_catalog, public
as $function$
declare
    v_event public.oria_commerce_events%rowtype;
    v_order public.oria_commerce_ticket_orders%rowtype;
    v_type public.oria_commerce_ticket_types%rowtype;
    v_tickets jsonb;
begin
    select * into v_event from public.oria_commerce_events e where e.id = p_event_id;
    if not found then raise exception 'Event not found' using errcode = 'P0002'; end if;
    if not exists (
        select 1 from public.oria_commerce_members m
         where m.business_id = v_event.business_id and m.user_id = p_user_id and m.status = 'active'
    ) then
        raise exception 'Commerce membership required' using errcode = '42501';
    end if;
    select * into v_order from public.oria_commerce_ticket_orders o
     where o.id = p_order_id and o.event_id = p_event_id and o.business_id = v_event.business_id;
    if not found then raise exception 'Ticket order not found' using errcode = 'P0002'; end if;
    select * into v_type from public.oria_commerce_ticket_types t where t.id = v_order.ticket_type_id;
    select coalesce(jsonb_agg(to_jsonb(t) order by t.ticket_code),'[]'::jsonb)
      into v_tickets from public.oria_commerce_tickets t where t.order_id = v_order.id;
    return jsonb_build_object(
        'order', to_jsonb(v_order) - ARRAY['access_token_sha256'],
        'event', jsonb_build_object(
            'title',v_event.title,'slug',v_event.slug,'venue',v_event.venue,
            'starts_at',v_event.starts_at,'timezone',v_event.timezone
        ),
        'ticket_type', jsonb_build_object('name',v_type.name),
        'tickets',v_tickets
    );
end;
$function$;

create or replace function public.oria_commerce_order_reject_payment_v1(
    p_user_id uuid, p_event_id uuid, p_order_id uuid, p_note text
) returns jsonb language plpgsql security definer set search_path = pg_catalog, public
as $function$
declare
    v_event public.oria_commerce_events%rowtype;
    v_order public.oria_commerce_ticket_orders%rowtype;
    v_role text;
begin
    select * into v_event from public.oria_commerce_events e where e.id = p_event_id;
    if not found then raise exception 'Event not found' using errcode = 'P0002'; end if;
    select * into v_order from public.oria_commerce_ticket_orders o
     where o.id = p_order_id and o.event_id = p_event_id and o.business_id = v_event.business_id
     for update;
    if not found then raise exception 'Ticket order not found' using errcode = 'P0002'; end if;
    select m.role into v_role from public.oria_commerce_members m
     where m.business_id = v_order.business_id and m.user_id = p_user_id and m.status = 'active' for update;
    if not found or v_role not in ('owner','admin','operator') then
        raise exception 'Commerce write membership required' using errcode = '42501';
    end if;
    if v_order.payment_status not in ('pending_payment','payment_submitted') then
        raise exception 'Order cannot be rejected in its current state' using errcode = '55000';
    end if;
    update public.oria_commerce_ticket_orders set
        payment_status = 'rejected',
        payment_note = coalesce(nullif(btrim(p_note),''), payment_note),
        expires_at = now() + interval '24 hours',
        updated_at = now()
    where id = v_order.id returning * into v_order;
    return to_jsonb(v_order) - ARRAY['access_token_sha256'];
end;
$function$;

create or replace function public.oria_commerce_ticket_checkin_v1(
    p_user_id uuid, p_event_id uuid, p_qr_token uuid
) returns jsonb language plpgsql security definer set search_path = pg_catalog, public
as $function$
declare
    v_event public.oria_commerce_events%rowtype;
    v_ticket public.oria_commerce_tickets%rowtype;
    v_role text;
begin
    select * into v_event from public.oria_commerce_events e where e.id = p_event_id;
    if not found then raise exception 'Event not found' using errcode = 'P0002'; end if;
    select m.role into v_role from public.oria_commerce_members m
     where m.business_id = v_event.business_id and m.user_id = p_user_id and m.status = 'active' for update;
    if not found or v_role not in ('owner','admin','operator') then
        raise exception 'Commerce check-in permission required' using errcode = '42501';
    end if;
    select * into v_ticket from public.oria_commerce_tickets t
     where t.event_id = p_event_id and t.qr_token = p_qr_token for update;
    if not found then return jsonb_build_object('result','invalid'); end if;
    if v_ticket.status = 'checked_in' then
        return jsonb_build_object(
            'result','already_used','ticket_code',v_ticket.ticket_code,
            'holder_name',v_ticket.holder_name,'checked_in_at',v_ticket.checked_in_at
        );
    end if;
    if v_ticket.status <> 'valid' then
        return jsonb_build_object('result','invalidated','ticket_code',v_ticket.ticket_code,'status',v_ticket.status);
    end if;
    update public.oria_commerce_tickets set
        status = 'checked_in', checked_in_at = now(), checked_in_by_user_id = p_user_id
    where id = v_ticket.id returning * into v_ticket;
    return jsonb_build_object(
        'result','accepted','ticket_code',v_ticket.ticket_code,
        'holder_name',v_ticket.holder_name,'checked_in_at',v_ticket.checked_in_at
    );
end;
$function$;

-- Private RPC execution: backend only.
revoke all on function public.oria_commerce_event_create_v1(uuid,uuid,text,text,text,text,timestamptz,timestamptz,timestamptz,timestamptz,text,text,text) from public, anon, authenticated;
revoke all on function public.oria_commerce_event_list_v1(uuid,uuid) from public, anon, authenticated;
revoke all on function public.oria_commerce_event_get_v1(uuid,uuid) from public, anon, authenticated;
revoke all on function public.oria_commerce_event_update_v1(uuid,uuid,text,text,text,timestamptz,timestamptz,timestamptz,timestamptz,text,text,text) from public, anon, authenticated;
revoke all on function public.oria_commerce_event_set_status_v1(uuid,uuid,text) from public, anon, authenticated;
revoke all on function public.oria_commerce_ticket_type_create_v1(uuid,uuid,text,text,bigint,integer) from public, anon, authenticated;
revoke all on function public.oria_commerce_ticket_types_list_v1(uuid,uuid) from public, anon, authenticated;
revoke all on function public.oria_commerce_event_public_get_v1(text) from public, anon, authenticated;
revoke all on function public.oria_commerce_public_order_create_v1(text,uuid,integer,text,text,text,text,text) from public, anon, authenticated;
revoke all on function public.oria_commerce_public_order_submit_payment_v1(text,text,text) from public, anon, authenticated;
revoke all on function public.oria_commerce_order_list_v1(uuid,uuid) from public, anon, authenticated;
revoke all on function public.oria_commerce_order_create_manual_v1(uuid,uuid,uuid,integer,text,text,text,text) from public, anon, authenticated;
revoke all on function public.oria_commerce_order_validate_payment_v1(uuid,uuid,uuid,text,text) from public, anon, authenticated;
revoke all on function public.oria_commerce_order_get_v1(uuid,uuid,uuid) from public, anon, authenticated;
revoke all on function public.oria_commerce_order_reject_payment_v1(uuid,uuid,uuid,text) from public, anon, authenticated;
revoke all on function public.oria_commerce_public_order_get_v1(text) from public, anon, authenticated;
revoke all on function public.oria_commerce_ticket_checkin_v1(uuid,uuid,uuid) from public, anon, authenticated;

grant execute on function public.oria_commerce_event_create_v1(uuid,uuid,text,text,text,text,timestamptz,timestamptz,timestamptz,timestamptz,text,text,text) to service_role;
grant execute on function public.oria_commerce_event_list_v1(uuid,uuid) to service_role;
grant execute on function public.oria_commerce_event_get_v1(uuid,uuid) to service_role;
grant execute on function public.oria_commerce_event_update_v1(uuid,uuid,text,text,text,timestamptz,timestamptz,timestamptz,timestamptz,text,text,text) to service_role;
grant execute on function public.oria_commerce_event_set_status_v1(uuid,uuid,text) to service_role;
grant execute on function public.oria_commerce_ticket_type_create_v1(uuid,uuid,text,text,bigint,integer) to service_role;
grant execute on function public.oria_commerce_ticket_types_list_v1(uuid,uuid) to service_role;
grant execute on function public.oria_commerce_event_public_get_v1(text) to service_role;
grant execute on function public.oria_commerce_public_order_create_v1(text,uuid,integer,text,text,text,text,text) to service_role;
grant execute on function public.oria_commerce_public_order_submit_payment_v1(text,text,text) to service_role;
grant execute on function public.oria_commerce_order_list_v1(uuid,uuid) to service_role;
grant execute on function public.oria_commerce_order_create_manual_v1(uuid,uuid,uuid,integer,text,text,text,text) to service_role;
grant execute on function public.oria_commerce_order_validate_payment_v1(uuid,uuid,uuid,text,text) to service_role;
grant execute on function public.oria_commerce_order_get_v1(uuid,uuid,uuid) to service_role;
grant execute on function public.oria_commerce_order_reject_payment_v1(uuid,uuid,uuid,text) to service_role;
grant execute on function public.oria_commerce_public_order_get_v1(text) to service_role;
grant execute on function public.oria_commerce_ticket_checkin_v1(uuid,uuid,uuid) to service_role;

commit;
 then
        raise exception 'Invalid ticket order details' using errcode = '22023';
    end if;
    if v_type.sales_open_at is not null and now() < v_type.sales_open_at
       or v_type.sales_close_at is not null and now() > v_type.sales_close_at then
        raise exception 'Ticket type sales are closed' using errcode = '55000';
    end if;
    select coalesce(sum(o.quantity),0) into v_reserved
      from public.oria_commerce_ticket_orders o
     where o.ticket_type_id = v_type.id
       and o.payment_status in ('pending_payment','payment_submitted','paid')
       and (o.payment_status = 'paid' or o.expires_at > now());
    if v_reserved + p_quantity > v_type.quantity_total then
        raise exception 'Not enough tickets available' using errcode = '22023';
    end if;

    -- Keep the event buyer in the CRM using a web-channel identity. This deliberately
    -- does not merge WhatsApp and web identities automatically.
    v_phone := btrim(p_buyer_phone);
    perform pg_advisory_xact_lock(hashtext(v_event.business_id::text), hashtext(v_phone));
    select i.customer_id into v_customer_id
      from public.oria_commerce_customer_identities i
     where i.business_id = v_event.business_id and i.channel = 'web'
       and i.identity_type = 'phone' and i.value_normalized = v_phone
     limit 1 for update;
    select b.owner_user_id into v_owner from public.oria_commerce_businesses b
     where b.id = v_event.business_id;
    if v_customer_id is null then
        insert into public.oria_commerce_customers (
            business_id, display_name, source_channel, created_by_user_id
        ) values (
            v_event.business_id, btrim(p_buyer_name), 'web', v_owner
        ) returning id into v_customer_id;
        insert into public.oria_commerce_customer_identities (
            business_id, customer_id, channel, identity_type,
            value_display, value_normalized, is_primary, created_by_user_id
        ) values (
            v_event.business_id, v_customer_id, 'web', 'phone',
            v_phone, v_phone, true, v_owner
        );
    else
        update public.oria_commerce_customers
           set display_name = case when char_length(btrim(display_name)) = 0 then btrim(p_buyer_name) else display_name end,
               updated_at = now()
         where id = v_customer_id and business_id = v_event.business_id;
    end if;

    v_reference := 'EVT-' || upper(substr(replace(gen_random_uuid()::text, '-', ''), 1, 10));
    insert into public.oria_commerce_ticket_orders (
        business_id, event_id, ticket_type_id, customer_id, reference,
        access_token_sha256, buyer_name, buyer_phone, buyer_email,
        quantity, unit_price, total_amount, currency, payment_method,
        payment_status, source, expires_at
    ) values (
        v_event.business_id, v_event.id, v_type.id, v_customer_id, v_reference,
        p_access_token_sha256, btrim(p_buyer_name), v_phone, nullif(btrim(p_buyer_email), ''),
        p_quantity, v_type.unit_price, v_type.unit_price * p_quantity, v_event.currency,
        p_payment_method, 'pending_payment', 'web', now() + interval '30 minutes'
    ) returning * into v_order;

    return jsonb_build_object(
        'id', v_order.id,
        'reference', v_order.reference,
        'buyer_name', v_order.buyer_name,
        'buyer_phone', v_order.buyer_phone,
        'quantity', v_order.quantity,
        'unit_price', v_order.unit_price,
        'total_amount', v_order.total_amount,
        'currency', v_order.currency,
        'payment_method', v_order.payment_method,
        'payment_status', v_order.payment_status,
        'expires_at', v_order.expires_at,
        'event_title', v_event.title,
        'ticket_type_name', v_type.name,
        'airtel_money_number', v_event.airtel_money_number,
        'moov_money_number', v_event.moov_money_number,
        'payment_instructions', v_event.payment_instructions
    );
end;
$function$;

create or replace function public.oria_commerce_public_order_submit_payment_v1(
    p_access_token_sha256 text, p_payment_reference text, p_payer_phone text
) returns jsonb language plpgsql security definer set search_path = pg_catalog, public
as $function$
declare v_order public.oria_commerce_ticket_orders%rowtype;
begin
    select * into v_order from public.oria_commerce_ticket_orders o
     where o.access_token_sha256 = p_access_token_sha256 for update;
    if not found then raise exception 'Order not found' using errcode = 'P0002'; end if;
    if v_order.payment_status not in ('pending_payment','rejected') then
        raise exception 'Payment details already submitted or order closed' using errcode = '55000';
    end if;
    if v_order.expires_at is not null and v_order.expires_at < now() then
        update public.oria_commerce_ticket_orders set payment_status = 'expired', updated_at = now()
         where id = v_order.id;
        raise exception 'Order payment window expired' using errcode = '55000';
    end if;
    if p_payment_reference is null or char_length(btrim(p_payment_reference)) not between 3 and 120
       or (p_payer_phone is not null and p_payer_phone !~ '^[+][1-9][0-9]{7,14}$') then
        raise exception 'Invalid payment reference' using errcode = '22023';
    end if;
    update public.oria_commerce_ticket_orders set
        payment_status = 'payment_submitted',
        payment_reference = btrim(p_payment_reference),
        payer_phone = nullif(btrim(p_payer_phone), ''),
        payment_submitted_at = now(),
        expires_at = now() + interval '24 hours',
        updated_at = now()
    where id = v_order.id returning * into v_order;
    return jsonb_build_object(
        'id', v_order.id,
        'reference', v_order.reference,
        'payment_status', v_order.payment_status,
        'payment_reference', v_order.payment_reference,
        'payment_submitted_at', v_order.payment_submitted_at,
        'expires_at', v_order.expires_at
    );
end;
$function$;

create or replace function public.oria_commerce_order_list_v1(
    p_user_id uuid, p_event_id uuid
) returns jsonb language plpgsql security definer set search_path = pg_catalog, public
as $function$
declare v_event public.oria_commerce_events%rowtype; v_result jsonb;
begin
    select * into v_event from public.oria_commerce_events e where e.id = p_event_id;
    if not found then raise exception 'Commerce event not found' using errcode = 'P0002'; end if;
    if not exists (
        select 1 from public.oria_commerce_members m
         where m.business_id = v_event.business_id and m.user_id = p_user_id and m.status = 'active'
    ) then
        raise exception 'Commerce membership required' using errcode = '42501';
    end if;
    select coalesce(jsonb_agg(
        (to_jsonb(o) - ARRAY['access_token_sha256']) || jsonb_build_object(
            'ticket_type_name', t.name,
            'tickets', (select count(*) from public.oria_commerce_tickets k where k.order_id = o.id)
        ) order by o.created_at desc
    ), '[]'::jsonb) into v_result
    from public.oria_commerce_ticket_orders o
    join public.oria_commerce_ticket_types t on t.id = o.ticket_type_id
    where o.event_id = p_event_id;
    return v_result;
end;
$function$;

create or replace function public.oria_commerce_order_create_manual_v1(
    p_user_id uuid, p_event_id uuid, p_ticket_type_id uuid, p_quantity integer,
    p_buyer_name text, p_buyer_phone text, p_payment_method text, p_payment_note text
) returns jsonb language plpgsql security definer set search_path = pg_catalog, public
as $function$
declare
    v_event public.oria_commerce_events%rowtype;
    v_type public.oria_commerce_ticket_types%rowtype;
    v_order public.oria_commerce_ticket_orders%rowtype;
    v_role text;
    v_reserved bigint;
    v_reference text;
    v_customer_id uuid;
    v_phone text;
begin
    select * into v_event from public.oria_commerce_events e where e.id = p_event_id for update;
    if not found then raise exception 'Commerce event not found' using errcode = 'P0002'; end if;
    select m.role into v_role from public.oria_commerce_members m
     where m.business_id = v_event.business_id and m.user_id = p_user_id and m.status = 'active' for update;
    if not found or v_role not in ('owner','admin','operator') then
        raise exception 'Commerce write membership required' using errcode = '42501';
    end if;
    if v_event.status not in ('draft','published') then
        raise exception 'Event not available for sales' using errcode = '55000';
    end if;
    select * into v_type from public.oria_commerce_ticket_types t
     where t.id = p_ticket_type_id and t.event_id = p_event_id and t.business_id = v_event.business_id
       and t.is_active = true for update;
    if not found then raise exception 'Ticket type not found' using errcode = 'P0002'; end if;
    if p_quantity is null or p_quantity not between 1 and 8
       or p_buyer_name is null or char_length(btrim(p_buyer_name)) not between 1 and 160
       or p_buyer_phone is null or p_buyer_phone !~ '^[+][1-9][0-9]{7,14}$'
       or p_payment_method not in ('airtel_money','moov_money','cash','other')
       or (p_payment_note is not null and char_length(p_payment_note) > 1000) then
        raise exception 'Invalid manual order details' using errcode = '22023';
    end if;
    select coalesce(sum(o.quantity),0) into v_reserved from public.oria_commerce_ticket_orders o
     where o.ticket_type_id = v_type.id
       and o.payment_status in ('pending_payment','payment_submitted','paid')
       and (o.payment_status = 'paid' or o.expires_at > now());
    if v_reserved + p_quantity > v_type.quantity_total then
        raise exception 'Not enough tickets available' using errcode = '22023';
    end if;
    -- Link manual/event-team sales to a CRM record through the manual channel.
    -- We do not auto-merge this identity with WhatsApp or web identities.
    v_phone := btrim(p_buyer_phone);
    perform pg_advisory_xact_lock(hashtext(v_event.business_id::text), hashtext(v_phone));
    select i.customer_id into v_customer_id
      from public.oria_commerce_customer_identities i
     where i.business_id = v_event.business_id and i.channel = 'manual'
       and i.identity_type = 'phone' and i.value_normalized = v_phone
     limit 1 for update;
    if v_customer_id is null then
        insert into public.oria_commerce_customers (
            business_id, display_name, source_channel, created_by_user_id
        ) values (
            v_event.business_id, btrim(p_buyer_name), 'manual', p_user_id
        ) returning id into v_customer_id;
        insert into public.oria_commerce_customer_identities (
            business_id, customer_id, channel, identity_type,
            value_display, value_normalized, is_primary, created_by_user_id
        ) values (
            v_event.business_id, v_customer_id, 'manual', 'phone',
            v_phone, v_phone, true, p_user_id
        );
    end if;

    v_reference := 'EVT-' || upper(substr(replace(gen_random_uuid()::text, '-', ''), 1, 10));
    insert into public.oria_commerce_ticket_orders (
        business_id,event_id,ticket_type_id,customer_id,reference,buyer_name,buyer_phone,
        quantity,unit_price,total_amount,currency,payment_method,payment_status,
        payment_reference,payment_note,source,created_by_user_id,expires_at
    ) values (
        v_event.business_id,v_event.id,v_type.id,v_customer_id,v_reference,btrim(p_buyer_name),v_phone,
        p_quantity,v_type.unit_price,v_type.unit_price*p_quantity,v_event.currency,
        p_payment_method,
        case when p_payment_method in ('airtel_money','moov_money') and nullif(btrim(p_payment_note),'') is not null
             then 'payment_submitted' else 'pending_payment' end,
        case when p_payment_method in ('airtel_money','moov_money') then nullif(btrim(p_payment_note),'') else null end,
        case when p_payment_method in ('airtel_money','moov_money') then null else nullif(btrim(p_payment_note),'') end,
        'manual',p_user_id,now()+interval '24 hours'
    ) returning * into v_order;
    return (to_jsonb(v_order) - ARRAY['access_token_sha256']) || jsonb_build_object('ticket_type_name',v_type.name,'event_title',v_event.title);
end;
$function$;

create or replace function public.oria_commerce_order_validate_payment_v1(
    p_user_id uuid, p_event_id uuid, p_order_id uuid,
    p_payment_reference text, p_payment_note text
) returns jsonb language plpgsql security definer set search_path = pg_catalog, public
as $function$
declare
    v_order public.oria_commerce_ticket_orders%rowtype;
    v_role text;
    v_tickets jsonb;
    v_index integer;
    v_reference text;
    v_ticket public.oria_commerce_tickets%rowtype;
begin
    select * into v_order from public.oria_commerce_ticket_orders o where o.id = p_order_id for update;
    if not found or v_order.event_id <> p_event_id then raise exception 'Ticket order not found' using errcode = 'P0002'; end if;
    select m.role into v_role from public.oria_commerce_members m
     where m.business_id = v_order.business_id and m.user_id = p_user_id and m.status = 'active' for update;
    if not found or v_role not in ('owner','admin','operator') then
        raise exception 'Commerce write membership required' using errcode = '42501';
    end if;
    if v_order.payment_status in ('cancelled','refunded','expired','rejected') then
        raise exception 'Order cannot be confirmed in its current state' using errcode = '55000';
    end if;
    v_reference := nullif(btrim(coalesce(p_payment_reference, v_order.payment_reference)), '');
    if v_order.payment_method in ('airtel_money','moov_money') and v_reference is null then
        raise exception 'Airtel/Moov payment reference is required before confirmation' using errcode = '22023';
    end if;
    if v_reference is not null and char_length(v_reference) not between 3 and 120 then
        raise exception 'Invalid payment reference' using errcode = '22023';
    end if;
    if v_order.payment_status <> 'paid' then
        if v_order.expires_at is not null and v_order.expires_at < now() then
            update public.oria_commerce_ticket_orders set payment_status = 'expired', updated_at = now()
             where id = v_order.id;
            raise exception 'Order reservation expired' using errcode = '55000';
        end if;
        update public.oria_commerce_ticket_orders set
            payment_status = 'paid', paid_at = now(),
            verified_by_user_id = p_user_id,
            payment_reference = v_reference,
            payment_note = coalesce(nullif(btrim(p_payment_note),''), payment_note),
            updated_at = now()
        where id = v_order.id returning * into v_order;
    end if;
    if not exists (select 1 from public.oria_commerce_tickets t where t.order_id = v_order.id) then
        for v_index in 1..v_order.quantity loop
            insert into public.oria_commerce_tickets (
                business_id,event_id,order_id,ticket_type_id,ticket_code,holder_name,holder_phone
            ) values (
                v_order.business_id,v_order.event_id,v_order.id,v_order.ticket_type_id,
                'TKT-' || upper(substr(replace(gen_random_uuid()::text, '-', ''), 1, 10)),
                v_order.buyer_name,v_order.buyer_phone
            ) returning * into v_ticket;
        end loop;
    end if;
    select coalesce(jsonb_agg(to_jsonb(t) order by t.issued_at,t.ticket_code),'[]'::jsonb)
      into v_tickets from public.oria_commerce_tickets t where t.order_id = v_order.id;
    return (to_jsonb(v_order) - ARRAY['access_token_sha256']) || jsonb_build_object(
        'tickets', v_tickets,
        'event_title', (select e.title from public.oria_commerce_events e where e.id = v_order.event_id),
        'ticket_type_name', (select t.name from public.oria_commerce_ticket_types t where t.id = v_order.ticket_type_id)
    );
end;
$function$;

create or replace function public.oria_commerce_public_order_get_v1(p_access_token_sha256 text)
returns jsonb language plpgsql security definer set search_path = pg_catalog, public
as $function$
declare v_order public.oria_commerce_ticket_orders%rowtype; v_event public.oria_commerce_events%rowtype;
    v_ticket_type public.oria_commerce_ticket_types%rowtype; v_tickets jsonb;
begin
    select * into v_order from public.oria_commerce_ticket_orders o
     where o.access_token_sha256 = p_access_token_sha256;
    if not found then raise exception 'Order not found' using errcode = 'P0002'; end if;
    select * into v_event from public.oria_commerce_events e where e.id = v_order.event_id;
    select * into v_ticket_type from public.oria_commerce_ticket_types t where t.id = v_order.ticket_type_id;
    select coalesce(jsonb_agg(jsonb_build_object(
        'id',t.id,'ticket_code',t.ticket_code,'qr_token',t.qr_token,'holder_name',t.holder_name,
        'status',t.status,'checked_in_at',t.checked_in_at
    ) order by t.ticket_code),'[]'::jsonb) into v_tickets
      from public.oria_commerce_tickets t where t.order_id = v_order.id;
    return jsonb_build_object(
        'order', jsonb_build_object(
            'reference',v_order.reference,'buyer_name',v_order.buyer_name,'buyer_phone',v_order.buyer_phone,
            'quantity',v_order.quantity,'total_amount',v_order.total_amount,
            'currency',v_order.currency,'payment_method',v_order.payment_method,
            'payment_status',v_order.payment_status,'payment_reference',v_order.payment_reference,
            'created_at',v_order.created_at
        ),
        'event', jsonb_build_object(
            'title',v_event.title,'slug',v_event.slug,'venue',v_event.venue,
            'starts_at',v_event.starts_at,'timezone',v_event.timezone
        ),
        'ticket_type',jsonb_build_object('name',v_ticket_type.name),
        'tickets',case when v_order.payment_status = 'paid' then v_tickets else '[]'::jsonb end
    );
end;
$function$;

create or replace function public.oria_commerce_order_get_v1(
    p_user_id uuid, p_event_id uuid, p_order_id uuid
) returns jsonb language plpgsql security definer set search_path = pg_catalog, public
as $function$
declare
    v_event public.oria_commerce_events%rowtype;
    v_order public.oria_commerce_ticket_orders%rowtype;
    v_type public.oria_commerce_ticket_types%rowtype;
    v_tickets jsonb;
begin
    select * into v_event from public.oria_commerce_events e where e.id = p_event_id;
    if not found then raise exception 'Event not found' using errcode = 'P0002'; end if;
    if not exists (
        select 1 from public.oria_commerce_members m
         where m.business_id = v_event.business_id and m.user_id = p_user_id and m.status = 'active'
    ) then
        raise exception 'Commerce membership required' using errcode = '42501';
    end if;
    select * into v_order from public.oria_commerce_ticket_orders o
     where o.id = p_order_id and o.event_id = p_event_id and o.business_id = v_event.business_id;
    if not found then raise exception 'Ticket order not found' using errcode = 'P0002'; end if;
    select * into v_type from public.oria_commerce_ticket_types t where t.id = v_order.ticket_type_id;
    select coalesce(jsonb_agg(to_jsonb(t) order by t.ticket_code),'[]'::jsonb)
      into v_tickets from public.oria_commerce_tickets t where t.order_id = v_order.id;
    return jsonb_build_object(
        'order', to_jsonb(v_order) - ARRAY['access_token_sha256'],
        'event', jsonb_build_object(
            'title',v_event.title,'slug',v_event.slug,'venue',v_event.venue,
            'starts_at',v_event.starts_at,'timezone',v_event.timezone
        ),
        'ticket_type', jsonb_build_object('name',v_type.name),
        'tickets',v_tickets
    );
end;
$function$;

create or replace function public.oria_commerce_order_reject_payment_v1(
    p_user_id uuid, p_event_id uuid, p_order_id uuid, p_note text
) returns jsonb language plpgsql security definer set search_path = pg_catalog, public
as $function$
declare
    v_event public.oria_commerce_events%rowtype;
    v_order public.oria_commerce_ticket_orders%rowtype;
    v_role text;
begin
    select * into v_event from public.oria_commerce_events e where e.id = p_event_id;
    if not found then raise exception 'Event not found' using errcode = 'P0002'; end if;
    select * into v_order from public.oria_commerce_ticket_orders o
     where o.id = p_order_id and o.event_id = p_event_id and o.business_id = v_event.business_id
     for update;
    if not found then raise exception 'Ticket order not found' using errcode = 'P0002'; end if;
    select m.role into v_role from public.oria_commerce_members m
     where m.business_id = v_order.business_id and m.user_id = p_user_id and m.status = 'active' for update;
    if not found or v_role not in ('owner','admin','operator') then
        raise exception 'Commerce write membership required' using errcode = '42501';
    end if;
    if v_order.payment_status not in ('pending_payment','payment_submitted') then
        raise exception 'Order cannot be rejected in its current state' using errcode = '55000';
    end if;
    update public.oria_commerce_ticket_orders set
        payment_status = 'rejected',
        payment_note = coalesce(nullif(btrim(p_note),''), payment_note),
        expires_at = now() + interval '24 hours',
        updated_at = now()
    where id = v_order.id returning * into v_order;
    return to_jsonb(v_order) - ARRAY['access_token_sha256'];
end;
$function$;

create or replace function public.oria_commerce_ticket_checkin_v1(
    p_user_id uuid, p_event_id uuid, p_qr_token uuid
) returns jsonb language plpgsql security definer set search_path = pg_catalog, public
as $function$
declare
    v_event public.oria_commerce_events%rowtype;
    v_ticket public.oria_commerce_tickets%rowtype;
    v_role text;
begin
    select * into v_event from public.oria_commerce_events e where e.id = p_event_id;
    if not found then raise exception 'Event not found' using errcode = 'P0002'; end if;
    select m.role into v_role from public.oria_commerce_members m
     where m.business_id = v_event.business_id and m.user_id = p_user_id and m.status = 'active' for update;
    if not found or v_role not in ('owner','admin','operator') then
        raise exception 'Commerce check-in permission required' using errcode = '42501';
    end if;
    select * into v_ticket from public.oria_commerce_tickets t
     where t.event_id = p_event_id and t.qr_token = p_qr_token for update;
    if not found then return jsonb_build_object('result','invalid'); end if;
    if v_ticket.status = 'checked_in' then
        return jsonb_build_object(
            'result','already_used','ticket_code',v_ticket.ticket_code,
            'holder_name',v_ticket.holder_name,'checked_in_at',v_ticket.checked_in_at
        );
    end if;
    if v_ticket.status <> 'valid' then
        return jsonb_build_object('result','invalidated','ticket_code',v_ticket.ticket_code,'status',v_ticket.status);
    end if;
    update public.oria_commerce_tickets set
        status = 'checked_in', checked_in_at = now(), checked_in_by_user_id = p_user_id
    where id = v_ticket.id returning * into v_ticket;
    return jsonb_build_object(
        'result','accepted','ticket_code',v_ticket.ticket_code,
        'holder_name',v_ticket.holder_name,'checked_in_at',v_ticket.checked_in_at
    );
end;
$function$;

-- Private RPC execution: backend only.
revoke all on function public.oria_commerce_event_create_v1(uuid,uuid,text,text,text,text,timestamptz,timestamptz,timestamptz,timestamptz,text,text,text) from public, anon, authenticated;
revoke all on function public.oria_commerce_event_list_v1(uuid,uuid) from public, anon, authenticated;
revoke all on function public.oria_commerce_event_get_v1(uuid,uuid) from public, anon, authenticated;
revoke all on function public.oria_commerce_event_update_v1(uuid,uuid,text,text,text,timestamptz,timestamptz,timestamptz,timestamptz,text,text,text) from public, anon, authenticated;
revoke all on function public.oria_commerce_event_set_status_v1(uuid,uuid,text) from public, anon, authenticated;
revoke all on function public.oria_commerce_ticket_type_create_v1(uuid,uuid,text,text,bigint,integer) from public, anon, authenticated;
revoke all on function public.oria_commerce_ticket_types_list_v1(uuid,uuid) from public, anon, authenticated;
revoke all on function public.oria_commerce_event_public_get_v1(text) from public, anon, authenticated;
revoke all on function public.oria_commerce_public_order_create_v1(text,uuid,integer,text,text,text,text,text) from public, anon, authenticated;
revoke all on function public.oria_commerce_public_order_submit_payment_v1(text,text,text) from public, anon, authenticated;
revoke all on function public.oria_commerce_order_list_v1(uuid,uuid) from public, anon, authenticated;
revoke all on function public.oria_commerce_order_create_manual_v1(uuid,uuid,uuid,integer,text,text,text,text) from public, anon, authenticated;
revoke all on function public.oria_commerce_order_validate_payment_v1(uuid,uuid,uuid,text,text) from public, anon, authenticated;
revoke all on function public.oria_commerce_order_get_v1(uuid,uuid,uuid) from public, anon, authenticated;
revoke all on function public.oria_commerce_order_reject_payment_v1(uuid,uuid,uuid,text) from public, anon, authenticated;
revoke all on function public.oria_commerce_public_order_get_v1(text) from public, anon, authenticated;
revoke all on function public.oria_commerce_ticket_checkin_v1(uuid,uuid,uuid) from public, anon, authenticated;

grant execute on function public.oria_commerce_event_create_v1(uuid,uuid,text,text,text,text,timestamptz,timestamptz,timestamptz,timestamptz,text,text,text) to service_role;
grant execute on function public.oria_commerce_event_list_v1(uuid,uuid) to service_role;
grant execute on function public.oria_commerce_event_get_v1(uuid,uuid) to service_role;
grant execute on function public.oria_commerce_event_update_v1(uuid,uuid,text,text,text,timestamptz,timestamptz,timestamptz,timestamptz,text,text,text) to service_role;
grant execute on function public.oria_commerce_event_set_status_v1(uuid,uuid,text) to service_role;
grant execute on function public.oria_commerce_ticket_type_create_v1(uuid,uuid,text,text,bigint,integer) to service_role;
grant execute on function public.oria_commerce_ticket_types_list_v1(uuid,uuid) to service_role;
grant execute on function public.oria_commerce_event_public_get_v1(text) to service_role;
grant execute on function public.oria_commerce_public_order_create_v1(text,uuid,integer,text,text,text,text,text) to service_role;
grant execute on function public.oria_commerce_public_order_submit_payment_v1(text,text,text) to service_role;
grant execute on function public.oria_commerce_order_list_v1(uuid,uuid) to service_role;
grant execute on function public.oria_commerce_order_create_manual_v1(uuid,uuid,uuid,integer,text,text,text,text) to service_role;
grant execute on function public.oria_commerce_order_validate_payment_v1(uuid,uuid,uuid,text,text) to service_role;
grant execute on function public.oria_commerce_order_get_v1(uuid,uuid,uuid) to service_role;
grant execute on function public.oria_commerce_order_reject_payment_v1(uuid,uuid,uuid,text) to service_role;
grant execute on function public.oria_commerce_public_order_get_v1(text) to service_role;
grant execute on function public.oria_commerce_ticket_checkin_v1(uuid,uuid,uuid) to service_role;

commit;
