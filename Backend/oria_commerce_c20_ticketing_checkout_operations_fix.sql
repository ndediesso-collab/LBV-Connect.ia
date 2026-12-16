-- C20: repair public payer refresh and organizer validation for ticketing.
begin;

create or replace function public.oria_commerce_public_order_get_v1(p_access_token_sha256 text)
returns jsonb language plpgsql security definer set search_path = pg_catalog, public
as $function$
declare
    v_order public.oria_commerce_ticket_orders%rowtype;
    v_event public.oria_commerce_events%rowtype;
    v_ticket_type public.oria_commerce_ticket_types%rowtype;
    v_tickets jsonb;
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
            'payer_name',v_order.payer_name,'payer_phone',v_order.payer_phone,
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

    -- The payer's verified name and phone are captured at reservation.
    -- A transaction/reference code is optional because Airtel/Moov receipts
    -- are verified directly in the merchant account by the organizer.
    v_reference := nullif(btrim(coalesce(p_payment_reference, v_order.payment_reference)), '');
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

-- Keep these privileged RPCs server-only.
revoke all on function public.oria_commerce_order_validate_payment_v1(uuid,uuid,uuid,text,text)
    from public, anon, authenticated;
grant execute on function public.oria_commerce_order_validate_payment_v1(uuid,uuid,uuid,text,text)
    to service_role;
revoke all on function public.oria_commerce_public_order_get_v1(text)
    from public, anon, authenticated;
grant execute on function public.oria_commerce_public_order_get_v1(text)
    to service_role;

commit;
