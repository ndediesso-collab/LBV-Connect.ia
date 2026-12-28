-- ORIA Commerce C11: capture Mobile Money payer identity at reservation time.
-- The payer's full name and wallet phone are persisted with the order before checkout
-- continues. The final "I paid" action only changes the payment state; no second form.
begin;

-- The C3 order table originally stored payer_phone only; C11 also persists the payer's display name.
alter table public.oria_commerce_ticket_orders
    add column if not exists payer_name text;

create or replace function public.oria_commerce_public_order_create_v2(
    p_slug text,
    p_ticket_type_id uuid,
    p_quantity integer,
    p_buyer_name text,
    p_buyer_phone text,
    p_buyer_email text,
    p_payer_name text,
    p_payer_phone text,
    p_payment_method text,
    p_access_token_sha256 text
) returns jsonb
language plpgsql
security definer
set search_path=pg_catalog,public
as $function$
declare
    v_event public.oria_commerce_events%rowtype;
    v_type public.oria_commerce_ticket_types%rowtype;
    v_order public.oria_commerce_ticket_orders%rowtype;
    v_customer_id uuid;
    v_owner uuid;
    v_reference text;
    v_reserved bigint;
begin
    select * into v_event
      from public.oria_commerce_events e
     where e.slug=p_slug and e.status='published'
     for update;
    if not found then raise exception 'Event unavailable' using errcode='P0002'; end if;

    if (v_event.sales_open_at is not null and now()<v_event.sales_open_at)
       or (v_event.sales_close_at is not null and now()>v_event.sales_close_at) then
        raise exception 'Ticket sales are closed' using errcode='55000';
    end if;

    select * into v_type
      from public.oria_commerce_ticket_types t
     where t.id=p_ticket_type_id and t.event_id=v_event.id
       and t.business_id=v_event.business_id and t.is_active=true
     for update;
    if not found then raise exception 'Ticket type unavailable' using errcode='P0002'; end if;

    if p_quantity is null or p_quantity not between 1 and 8
       or p_buyer_name is null or char_length(btrim(p_buyer_name)) not between 2 and 160
       or p_buyer_phone is null or p_buyer_phone !~ '^[+][1-9][0-9]{7,14}$'
       or p_payer_name is null or char_length(btrim(p_payer_name)) not between 2 and 160
       or p_payer_phone is null or p_payer_phone !~ '^[+][1-9][0-9]{7,14}$'
       or (p_buyer_email is not null and char_length(p_buyer_email)>320)
       or p_payment_method not in ('airtel_money','moov_money')
       or (p_payment_method='airtel_money' and v_event.airtel_money_number is null)
       or (p_payment_method='moov_money' and v_event.moov_money_number is null)
       or p_access_token_sha256 is null or p_access_token_sha256 !~ '^[0-9a-f]{64}$' then
        raise exception 'Invalid ticket reservation or Mobile Money payer details' using errcode='22023';
    end if;

    if (v_type.sales_open_at is not null and now()<v_type.sales_open_at)
       or (v_type.sales_close_at is not null and now()>v_type.sales_close_at) then
        raise exception 'Ticket type sales are closed' using errcode='55000';
    end if;

    select coalesce(sum(o.quantity),0) into v_reserved
      from public.oria_commerce_ticket_orders o
     where o.ticket_type_id=v_type.id
       and o.payment_status in ('pending_payment','payment_submitted','paid')
       and (o.payment_status='paid' or o.expires_at>now());
    if v_reserved+p_quantity>v_type.quantity_total then
        raise exception 'Not enough tickets available' using errcode='22023';
    end if;

    select b.owner_user_id into v_owner
      from public.oria_commerce_businesses b
     where b.id=v_event.business_id;
    if v_owner is null then raise exception 'Commerce business owner unavailable' using errcode='P0002'; end if;

    -- Resolve the buyer by phone across web, WhatsApp and other CRM channels.
    v_customer_id:=public.oria_commerce_customer_resolve_identity_internal_v1(
        v_event.business_id,null,'web','phone',btrim(p_buyer_phone),btrim(p_buyer_name),v_owner
    );

    v_reference:='EVT-'||upper(substr(replace(gen_random_uuid()::text,'-',''),1,10));
    insert into public.oria_commerce_ticket_orders (
        business_id,event_id,ticket_type_id,customer_id,reference,
        access_token_sha256,buyer_name,buyer_phone,buyer_email,
        payer_name,payer_phone,quantity,unit_price,total_amount,currency,
        payment_method,payment_status,source,expires_at
    ) values (
        v_event.business_id,v_event.id,v_type.id,v_customer_id,v_reference,
        p_access_token_sha256,btrim(p_buyer_name),btrim(p_buyer_phone),nullif(btrim(p_buyer_email),''),
        btrim(p_payer_name),btrim(p_payer_phone),p_quantity,v_type.unit_price,
        v_type.unit_price*p_quantity,v_event.currency,p_payment_method,
        'pending_payment','web',now()+interval '30 minutes'
    ) returning * into v_order;

    return jsonb_build_object(
        'id',v_order.id,
        'reference',v_order.reference,
        'buyer_name',v_order.buyer_name,
        'buyer_phone',v_order.buyer_phone,
        'payer_name',v_order.payer_name,
        'payer_phone',v_order.payer_phone,
        'quantity',v_order.quantity,
        'unit_price',v_order.unit_price,
        'total_amount',v_order.total_amount,
        'currency',v_order.currency,
        'payment_method',v_order.payment_method,
        'payment_status',v_order.payment_status,
        'expires_at',v_order.expires_at,
        'event_title',v_event.title,
        'ticket_type_name',v_type.name,
        'airtel_money_number',v_event.airtel_money_number,
        'moov_money_number',v_event.moov_money_number,
        'payment_instructions',v_event.payment_instructions
    );
end;
$function$;

create or replace function public.oria_commerce_public_order_mark_payment_submitted_v3(
    p_access_token_sha256 text
) returns jsonb
language plpgsql
security definer
set search_path=pg_catalog,public
as $function$
declare
    v_order public.oria_commerce_ticket_orders%rowtype;
begin
    if p_access_token_sha256 is null or p_access_token_sha256 !~ '^[0-9a-f]{64}$' then
        raise exception 'Order access token invalid' using errcode='22023';
    end if;

    select * into v_order
      from public.oria_commerce_ticket_orders o
     where o.access_token_sha256=p_access_token_sha256
     for update;
    if not found then raise exception 'Order not found' using errcode='P0002'; end if;

    if v_order.payment_method not in ('airtel_money','moov_money')
       or nullif(btrim(coalesce(v_order.payer_name,'')),'') is null
       or v_order.payer_phone is null
       or v_order.payer_phone !~ '^[+][1-9][0-9]{7,14}$' then
        raise exception 'Le nom et le numéro du compte payeur doivent être renseignés à la réservation.' using errcode='22023';
    end if;

    if v_order.payment_status not in ('pending_payment','rejected') then
        raise exception 'Payment submission is not available in the current state' using errcode='55000';
    end if;

    if v_order.expires_at is not null and v_order.expires_at<now() then
        update public.oria_commerce_ticket_orders
           set payment_status='expired',updated_at=now()
         where id=v_order.id;
        raise exception 'Order payment window expired' using errcode='55000';
    end if;

    update public.oria_commerce_ticket_orders
       set payment_status='payment_submitted',
           payment_submitted_at=now(),
           expires_at=now()+interval '24 hours',
           updated_at=now()
     where id=v_order.id
     returning * into v_order;

    return jsonb_build_object(
        'id',v_order.id,
        'reference',v_order.reference,
        'payment_status',v_order.payment_status,
        'payer_name',v_order.payer_name,
        'payer_phone',v_order.payer_phone,
        'payment_submitted_at',v_order.payment_submitted_at,
        'expires_at',v_order.expires_at
    );
end;
$function$;

revoke all on function public.oria_commerce_public_order_create_v2(text,uuid,integer,text,text,text,text,text,text,text)
    from public,anon,authenticated;
grant execute on function public.oria_commerce_public_order_create_v2(text,uuid,integer,text,text,text,text,text,text,text)
    to service_role;

revoke all on function public.oria_commerce_public_order_mark_payment_submitted_v3(text)
    from public,anon,authenticated;
grant execute on function public.oria_commerce_public_order_mark_payment_submitted_v3(text)
    to service_role;

commit;
