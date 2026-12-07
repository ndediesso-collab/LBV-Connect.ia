-- ORIA Commerce C19: editable events and ticket types after publication, safe archival.
begin;

alter table public.oria_commerce_events
    add column if not exists archived_at timestamptz;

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
    select * into v_event
      from public.oria_commerce_events e
     where e.id = p_event_id
     for update;
    if not found then
        raise exception 'Commerce event not found' using errcode = 'P0002';
    end if;

    select m.role into v_role
      from public.oria_commerce_members m
     where m.business_id = v_event.business_id
       and m.user_id = p_user_id
       and m.status = 'active'
     for update;
    if not found or v_role not in ('owner', 'admin', 'operator') then
        raise exception 'Commerce write membership required' using errcode = '42501';
    end if;

    if v_event.archived_at is not null then
        raise exception 'Archived events cannot be edited' using errcode = '55000';
    end if;
    if p_title is null or char_length(btrim(p_title)) not between 1 and 180
       or p_venue is null or char_length(btrim(p_venue)) not between 1 and 220
       or p_starts_at is null
       or (p_ends_at is not null and p_ends_at <= p_starts_at)
       or (p_sales_open_at is not null and p_sales_close_at is not null and p_sales_close_at <= p_sales_open_at)
       or (p_description is not null and char_length(p_description) > 5000)
       or (p_payment_instructions is not null and char_length(p_payment_instructions) > 2000)
       or (p_airtel_money_number is not null and char_length(btrim(p_airtel_money_number)) not between 6 and 24)
       or (p_moov_money_number is not null and char_length(btrim(p_moov_money_number)) not between 6 and 24) then
        raise exception 'Invalid event details' using errcode = '22023';
    end if;

    update public.oria_commerce_events
       set title = btrim(p_title),
           description = nullif(btrim(p_description), ''),
           venue = btrim(p_venue),
           starts_at = p_starts_at,
           ends_at = p_ends_at,
           sales_open_at = p_sales_open_at,
           sales_close_at = p_sales_close_at,
           airtel_money_number = nullif(btrim(p_airtel_money_number), ''),
           moov_money_number = nullif(btrim(p_moov_money_number), ''),
           payment_instructions = nullif(btrim(p_payment_instructions), ''),
           updated_at = now()
     where id = p_event_id
     returning * into v_event;

    return to_jsonb(v_event);
end;
$function$;

create or replace function public.oria_commerce_ticket_type_create_v1(
    p_user_id uuid, p_event_id uuid, p_name text, p_description text,
    p_unit_price bigint, p_quantity_total integer
) returns jsonb language plpgsql security definer set search_path = pg_catalog, public
as $function$
declare
    v_event public.oria_commerce_events%rowtype;
    v_role text;
    v_type public.oria_commerce_ticket_types%rowtype;
begin
    select * into v_event
      from public.oria_commerce_events e
     where e.id = p_event_id
     for update;
    if not found then
        raise exception 'Commerce event not found' using errcode = 'P0002';
    end if;

    select m.role into v_role
      from public.oria_commerce_members m
     where m.business_id = v_event.business_id
       and m.user_id = p_user_id
       and m.status = 'active'
     for update;
    if not found or v_role not in ('owner', 'admin', 'operator') then
        raise exception 'Commerce write membership required' using errcode = '42501';
    end if;

    if v_event.archived_at is not null or v_event.status in ('cancelled', 'completed') then
        raise exception 'Ticket categories cannot be added to a closed event' using errcode = '55000';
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
declare
    v_event public.oria_commerce_events%rowtype;
    v_result jsonb;
begin
    select * into v_event from public.oria_commerce_events e where e.id = p_event_id;
    if not found then
        raise exception 'Commerce event not found' using errcode = 'P0002';
    end if;
    if not exists (
        select 1 from public.oria_commerce_members m
         where m.business_id = v_event.business_id
           and m.user_id = p_user_id and m.status = 'active'
    ) then
        raise exception 'Commerce membership required' using errcode = '42501';
    end if;

    select coalesce(jsonb_agg(
        to_jsonb(t) || jsonb_build_object(
            'sold', (
                select coalesce(sum(o.quantity), 0)
                  from public.oria_commerce_ticket_orders o
                 where o.ticket_type_id = t.id and o.payment_status = 'paid'
            ),
            'order_count', (
                select count(*)
                  from public.oria_commerce_ticket_orders o
                 where o.ticket_type_id = t.id
            )
        ) order by t.created_at
    ), '[]'::jsonb)
      into v_result
      from public.oria_commerce_ticket_types t
     where t.event_id = p_event_id and t.business_id = v_event.business_id;

    return v_result;
end;
$function$;

create or replace function public.oria_commerce_ticket_type_update_v1(
    p_user_id uuid,
    p_event_id uuid,
    p_ticket_type_id uuid,
    p_name text,
    p_description text,
    p_unit_price bigint,
    p_quantity_total integer,
    p_is_active boolean
) returns jsonb language plpgsql security definer set search_path = pg_catalog, public
as $function$
declare
    v_event public.oria_commerce_events%rowtype;
    v_type public.oria_commerce_ticket_types%rowtype;
    v_role text;
    v_order_count bigint;
    v_reserved bigint;
begin
    select * into v_event
      from public.oria_commerce_events e
     where e.id = p_event_id
     for update;
    if not found then
        raise exception 'Commerce event not found' using errcode = 'P0002';
    end if;

    select m.role into v_role
      from public.oria_commerce_members m
     where m.business_id = v_event.business_id
       and m.user_id = p_user_id
       and m.status = 'active'
     for update;
    if not found or v_role not in ('owner', 'admin', 'operator') then
        raise exception 'Commerce write membership required' using errcode = '42501';
    end if;
    if v_event.archived_at is not null or v_event.status in ('cancelled', 'completed') then
        raise exception 'Closed events cannot be edited' using errcode = '55000';
    end if;

    select * into v_type
      from public.oria_commerce_ticket_types t
     where t.id = p_ticket_type_id
       and t.event_id = p_event_id
       and t.business_id = v_event.business_id
     for update;
    if not found then
        raise exception 'Ticket type not found' using errcode = 'P0002';
    end if;

    if p_name is null or char_length(btrim(p_name)) not between 1 and 100
       or p_unit_price is null or p_unit_price < 0
       or p_quantity_total is null or p_quantity_total not between 1 and 1000000
       or p_is_active is null
       or (p_description is not null and char_length(p_description) > 2000) then
        raise exception 'Invalid ticket type details' using errcode = '22023';
    end if;

    select count(*) into v_order_count
      from public.oria_commerce_ticket_orders o
     where o.ticket_type_id = v_type.id;
    if v_order_count > 0 and btrim(p_name) <> v_type.name then
        raise exception 'The ticket category name is locked after the first order to preserve sales history' using errcode = '55000';
    end if;

    select coalesce(sum(o.quantity), 0) into v_reserved
      from public.oria_commerce_ticket_orders o
     where o.ticket_type_id = v_type.id
       and o.payment_status in ('pending_payment', 'payment_submitted', 'paid')
       and (o.payment_status = 'paid' or o.expires_at > now());
    if p_quantity_total < v_reserved then
        raise exception 'Ticket quantity cannot be lower than sold tickets and active reservations' using errcode = '22023';
    end if;

    update public.oria_commerce_ticket_types
       set name = btrim(p_name),
           description = nullif(btrim(p_description), ''),
           unit_price = p_unit_price,
           quantity_total = p_quantity_total,
           is_active = p_is_active,
           updated_at = now()
     where id = v_type.id
     returning * into v_type;

    return to_jsonb(v_type) || jsonb_build_object(
        'sold', (select coalesce(sum(o.quantity), 0)
                   from public.oria_commerce_ticket_orders o
                  where o.ticket_type_id = v_type.id and o.payment_status = 'paid'),
        'order_count', v_order_count
    );
end;
$function$;

create or replace function public.oria_commerce_event_archive_v1(
    p_user_id uuid,
    p_event_id uuid
) returns jsonb language plpgsql security definer set search_path = pg_catalog, public
as $function$
declare
    v_event public.oria_commerce_events%rowtype;
    v_role text;
    v_payment_submitted bigint;
    v_cancelled_orders bigint;
begin
    select * into v_event
      from public.oria_commerce_events e
     where e.id = p_event_id
     for update;
    if not found then
        raise exception 'Commerce event not found' using errcode = 'P0002';
    end if;

    select m.role into v_role
      from public.oria_commerce_members m
     where m.business_id = v_event.business_id
       and m.user_id = p_user_id
       and m.status = 'active'
     for update;
    if not found or v_role not in ('owner', 'admin', 'operator') then
        raise exception 'Commerce write membership required' using errcode = '42501';
    end if;

    if v_event.archived_at is not null then
        return jsonb_build_object('id', v_event.id, 'archived_at', v_event.archived_at, 'already_archived', true);
    end if;

    select count(*) into v_payment_submitted
      from public.oria_commerce_ticket_orders o
     where o.event_id = p_event_id
       and o.payment_status = 'payment_submitted'
       and (o.expires_at is null or o.expires_at > now());
    if v_payment_submitted > 0 then
        raise exception 'Review or reject submitted payments before archiving this event' using errcode = '55000';
    end if;

    update public.oria_commerce_ticket_orders
       set payment_status = case
               when payment_status = 'payment_submitted' then 'expired'
               else 'cancelled'
           end,
           updated_at = now()
     where event_id = p_event_id
       and payment_status in ('pending_payment', 'rejected', 'payment_submitted');

    update public.oria_commerce_events
       set status = 'cancelled',
           archived_at = now(),
           updated_at = now()
     where id = p_event_id
     returning * into v_event;

    select count(*) into v_cancelled_orders
      from public.oria_commerce_ticket_orders o
     where o.event_id = p_event_id and o.payment_status = 'cancelled';

    return jsonb_build_object(
        'id', v_event.id,
        'status', v_event.status,
        'archived_at', v_event.archived_at,
        'cancelled_orders', v_cancelled_orders
    );
end;
$function$;

revoke all on function public.oria_commerce_ticket_type_update_v1(uuid,uuid,uuid,text,text,bigint,integer,boolean) from public, anon, authenticated;
revoke all on function public.oria_commerce_event_archive_v1(uuid,uuid) from public, anon, authenticated;
grant execute on function public.oria_commerce_ticket_type_update_v1(uuid,uuid,uuid,text,text,bigint,integer,boolean) to service_role;
grant execute on function public.oria_commerce_event_archive_v1(uuid,uuid) to service_role;

commit;
