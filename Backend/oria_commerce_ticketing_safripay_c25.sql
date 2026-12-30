-- C25: SAFRIPAY hosted Checkout for ORIA TICKET.
-- Webhook signature and a server-side GET status check are required before issuing tickets.
-- No provider secrets are stored in this migration.

begin;

alter table public.oria_commerce_ticket_orders
    add column if not exists checkout_amount bigint not null default 0,
    add column if not exists checkout_fee_amount bigint not null default 0;

alter table public.oria_commerce_ticket_orders
    drop constraint if exists oria_commerce_ticket_orders_checkout_amount_valid;
alter table public.oria_commerce_ticket_orders
    add constraint oria_commerce_ticket_orders_checkout_amount_valid
    check (checkout_amount >= 0 and checkout_fee_amount >= 0
       and (checkout_amount = 0 or checkout_amount >= total_amount)
       and (checkout_amount = 0 or checkout_amount - checkout_fee_amount = total_amount));

-- C23 may already have created this table. Keep both providers during transition.
create table if not exists public.oria_commerce_ticketing_payment_attempts (
    id uuid primary key default gen_random_uuid(),
    order_id uuid not null unique references public.oria_commerce_ticket_orders(id) on delete restrict,
    provider text not null,
    provider_reference uuid not null unique,
    provider_transaction_uuid uuid unique,
    provider_order_id text,
    status text not null default 'created'
        check (status in ('created','processing','ambiguous','completed','failed','cancelled')),
    checkout_amount bigint not null check (checkout_amount > 0),
    customer_fee_amount bigint not null default 0 check (customer_fee_amount >= 0),
    provider_fee_amount bigint not null default 0 check (provider_fee_amount >= 0),
    provider_net_amount bigint not null default 0 check (provider_net_amount >= 0),
    failure_note text,
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now(),
    constraint oria_commerce_ticketing_payment_attempts_amount_balanced
        check (checkout_amount >= customer_fee_amount)
);

alter table public.oria_commerce_ticketing_payment_attempts
    add column if not exists provider_order_id text;

alter table public.oria_commerce_ticketing_payment_attempts
    drop constraint if exists oria_commerce_ticketing_payment_attempts_provider_check;
alter table public.oria_commerce_ticketing_payment_attempts
    add constraint oria_commerce_ticketing_payment_attempts_provider_check
    check (provider in ('marzpay','safripay'));

create unique index if not exists oria_commerce_ticketing_payment_attempts_provider_order_uidx
    on public.oria_commerce_ticketing_payment_attempts(provider_order_id)
    where provider_order_id is not null;

-- Allow the hosted checkout method on ticket orders without changing legacy methods.
do $drop_payment_method_check$
declare
    c record;
begin
    for c in
        select conname
          from pg_constraint
         where conrelid='public.oria_commerce_ticket_orders'::regclass
           and contype='c'
           and pg_get_constraintdef(oid) ilike '%payment_method%'
    loop
        execute format('alter table public.oria_commerce_ticket_orders drop constraint %I', c.conname);
    end loop;
end;
$drop_payment_method_check$;

alter table public.oria_commerce_ticket_orders
    add constraint oria_commerce_ticket_orders_payment_method_check
    check (payment_method in ('airtel_money','moov_money','cash','other','safripay_checkout'));

-- Keep the downstream Commerce payment mirror compatible with SAFRIPAY Checkout.
-- Ticket order status transitions mirror into oria_commerce_payments.
alter table public.oria_commerce_payments
    drop constraint if exists oria_commerce_payments_payment_method_check;
alter table public.oria_commerce_payments
    add constraint oria_commerce_payments_payment_method_check
    check (payment_method in ('airtel_money','moov_money','cash','bank_transfer','card','cheque','other','safripay_checkout'));

alter table public.oria_commerce_ticketing_payment_attempts enable row level security;
revoke all on table public.oria_commerce_ticketing_payment_attempts
    from public, anon, authenticated, service_role;

create or replace function public.oria_commerce_public_order_create_safripay_v1(
    p_slug text,
    p_ticket_type_id uuid,
    p_quantity integer,
    p_buyer_name text,
    p_buyer_phone text,
    p_buyer_email text,
    p_payer_name text,
    p_payer_phone text,
    p_payment_method text,
    p_access_token_sha256 text,
    p_checkout_amount bigint,
    p_checkout_fee_amount bigint
) returns jsonb
language plpgsql
security definer
set search_path = pg_catalog, public
as $function$
declare
    v_event public.oria_commerce_events%rowtype;
    v_type public.oria_commerce_ticket_types%rowtype;
    v_order public.oria_commerce_ticket_orders%rowtype;
    v_customer_id uuid;
    v_owner uuid;
    v_total bigint;
    v_reserved bigint;
begin
    select * into v_event
      from public.oria_commerce_events e
     where e.slug=p_slug and e.status='published'
     for update;
    if not found then raise exception 'Event unavailable' using errcode='P0002'; end if;

    if not exists (
        select 1 from public.oria_commerce_ticketing_marketplace_events m
         where m.event_id=v_event.id and m.business_id=v_event.business_id
    ) then
        raise exception 'Event is not enabled for the standalone marketplace' using errcode='42501';
    end if;

    select * into v_type
      from public.oria_commerce_ticket_types t
     where t.id=p_ticket_type_id and t.event_id=v_event.id
       and t.business_id=v_event.business_id and t.is_active=true
     for update;
    if not found then raise exception 'Ticket type unavailable' using errcode='P0002'; end if;

    v_total := v_type.unit_price * coalesce(p_quantity,0);
    if p_quantity is null or p_quantity not between 1 and 8
       or p_buyer_name is null or char_length(btrim(p_buyer_name)) not between 2 and 160
       or p_buyer_phone is null or p_buyer_phone !~ '^\+[1-9][0-9]{7,14}$'
       or p_payer_name is null or char_length(btrim(p_payer_name)) not between 2 and 160
       or p_payer_phone is null or p_payer_phone !~ '^\+241[0-9]{8}$'
       or (p_buyer_email is not null and char_length(p_buyer_email)>320)
       or p_payment_method <> 'safripay_checkout'
       or p_access_token_sha256 is null or p_access_token_sha256 !~ '^[0-9a-f]{64}$'
       or p_checkout_amount is null or p_checkout_fee_amount is null
       or p_checkout_fee_amount < 0 or p_checkout_amount <> v_total + p_checkout_fee_amount then
        raise exception 'Invalid SAFRIPAY marketplace order details' using errcode='22023';
    end if;

    if (v_event.sales_open_at is not null and now()<v_event.sales_open_at)
       or (v_event.sales_close_at is not null and now()>v_event.sales_close_at)
       or (v_type.sales_open_at is not null and now()<v_type.sales_open_at)
       or (v_type.sales_close_at is not null and now()>v_type.sales_close_at) then
        raise exception 'Ticket sales are closed' using errcode='55000';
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

    v_customer_id := public.oria_commerce_customer_resolve_identity_internal_v1(
        v_event.business_id,null,'web','phone',btrim(p_buyer_phone),btrim(p_buyer_name),v_owner
    );

    insert into public.oria_commerce_ticket_orders (
        business_id,event_id,ticket_type_id,customer_id,reference,
        access_token_sha256,buyer_name,buyer_phone,buyer_email,
        payer_name,payer_phone,quantity,unit_price,total_amount,currency,
        payment_method,payment_status,source,expires_at,
        checkout_amount,checkout_fee_amount
    ) values (
        v_event.business_id,v_event.id,v_type.id,v_customer_id,
        'EVT-'||upper(substr(replace(gen_random_uuid()::text,'-',''),1,10)),
        p_access_token_sha256,btrim(p_buyer_name),btrim(p_buyer_phone),nullif(btrim(p_buyer_email),''),
        btrim(p_payer_name),btrim(p_payer_phone),p_quantity,v_type.unit_price,
        v_total,v_event.currency,p_payment_method,'pending_payment','web',
        now()+interval '30 minutes',p_checkout_amount,p_checkout_fee_amount
    ) returning * into v_order;

    return jsonb_build_object(
        'id',v_order.id,'reference',v_order.reference,
        'buyer_name',v_order.buyer_name,'buyer_phone',v_order.buyer_phone,
        'payer_name',v_order.payer_name,'payer_phone',v_order.payer_phone,
        'quantity',v_order.quantity,'unit_price',v_order.unit_price,
        'total_amount',v_order.total_amount,'checkout_amount',v_order.checkout_amount,
        'checkout_fee_amount',v_order.checkout_fee_amount,
        'currency',v_order.currency,'payment_method',v_order.payment_method,
        'payment_status',v_order.payment_status,'expires_at',v_order.expires_at,
        'event_title',v_event.title,'ticket_type_name',v_type.name
    );
end;
$function$;


create or replace function public.oria_commerce_ticketing_safripay_attempt_create_v1(
    p_order_id uuid,
    p_provider_reference uuid,
    p_checkout_amount bigint,
    p_customer_fee_amount bigint
) returns jsonb
language plpgsql
security definer
set search_path = pg_catalog, public
as $function$
declare
    v_order public.oria_commerce_ticket_orders%rowtype;
    v_attempt public.oria_commerce_ticketing_payment_attempts%rowtype;
begin
    select * into v_order from public.oria_commerce_ticket_orders o
     where o.id=p_order_id for update;
    if not found then raise exception 'Ticket order not found' using errcode='P0002'; end if;
    if not exists (
        select 1 from public.oria_commerce_ticketing_marketplace_events m
         where m.event_id=v_order.event_id and m.business_id=v_order.business_id
    ) then
        raise exception 'Order is outside the standalone marketplace' using errcode='42501';
    end if;
    if v_order.payment_status<>'pending_payment'
       or v_order.checkout_amount<>p_checkout_amount
       or v_order.checkout_fee_amount<>p_customer_fee_amount then
        raise exception 'Order is not ready for a SAFRIPAY collection' using errcode='55000';
    end if;

    insert into public.oria_commerce_ticketing_payment_attempts (
        order_id,provider,provider_reference,checkout_amount,customer_fee_amount
    ) values (
        p_order_id,'safripay',p_provider_reference,p_checkout_amount,p_customer_fee_amount
    ) returning * into v_attempt;

    return to_jsonb(v_attempt);
end;
$function$;


create or replace function public.oria_commerce_ticketing_safripay_attempt_started_v1(
    p_provider_reference uuid,
    p_provider_order_id text
) returns jsonb
language plpgsql
security definer
set search_path = pg_catalog, public
as $function$
declare
    v_attempt public.oria_commerce_ticketing_payment_attempts%rowtype;
begin
    if p_provider_order_id is null or char_length(btrim(p_provider_order_id)) not between 1 and 160 then
        raise exception 'Invalid SAFRIPAY order id' using errcode='22023';
    end if;
    select * into v_attempt
      from public.oria_commerce_ticketing_payment_attempts a
     where a.provider_reference=p_provider_reference and a.provider='safripay'
     for update;
    if not found then raise exception 'SAFRIPAY payment attempt not found' using errcode='P0002'; end if;

    if v_attempt.status not in ('completed','failed','cancelled') then
        update public.oria_commerce_ticketing_payment_attempts
           set provider_order_id=coalesce(provider_order_id,p_provider_order_id),
               status='processing',updated_at=now()
         where id=v_attempt.id returning * into v_attempt;
        if v_attempt.provider_order_id<>p_provider_order_id then
            raise exception 'SAFRIPAY order id mismatch' using errcode='23505';
        end if;
        update public.oria_commerce_ticket_orders
           set payment_status='payment_submitted',
               payment_reference=p_provider_reference::text,
               payment_submitted_at=coalesce(payment_submitted_at,now()),
               expires_at=greatest(coalesce(expires_at,now()),now()+interval '24 hours'),
               updated_at=now()
         where id=v_attempt.order_id and payment_status='pending_payment';
    end if;
    return to_jsonb(v_attempt);
end;
$function$;

create or replace function public.oria_commerce_ticketing_safripay_attempt_ambiguous_v1(
    p_provider_reference uuid,
    p_failure_note text
) returns jsonb
language plpgsql
security definer
set search_path = pg_catalog, public
as $function$
declare
    v_attempt public.oria_commerce_ticketing_payment_attempts%rowtype;
begin
    select * into v_attempt
      from public.oria_commerce_ticketing_payment_attempts a
     where a.provider_reference=p_provider_reference
     for update;
    if not found then raise exception 'Payment attempt not found' using errcode='P0002'; end if;
    if v_attempt.status<>'completed' then
        update public.oria_commerce_ticketing_payment_attempts
           set status='ambiguous',
               failure_note=left(coalesce(nullif(btrim(p_failure_note),''),'Provider response is ambiguous'),1000),
               updated_at=now()
         where id=v_attempt.id returning * into v_attempt;
        update public.oria_commerce_ticket_orders
           set payment_status='payment_submitted',
               payment_submitted_at=coalesce(payment_submitted_at,now()),
               expires_at=greatest(coalesce(expires_at,now()),now()+interval '24 hours'),
               updated_at=now()
         where id=v_attempt.order_id and payment_status='pending_payment';
    end if;
    return to_jsonb(v_attempt);
end;
$function$;


create or replace function public.oria_commerce_ticketing_safripay_collection_failed_v1(
    p_provider_reference uuid,
    p_failure_note text
) returns jsonb
language plpgsql
security definer
set search_path = pg_catalog, public
as $function$
declare
    v_attempt public.oria_commerce_ticketing_payment_attempts%rowtype;
begin
    select * into v_attempt
      from public.oria_commerce_ticketing_payment_attempts a
     where a.provider_reference=p_provider_reference and a.provider='safripay'
     for update;
    if not found then raise exception 'SAFRIPAY collection reference not found' using errcode='P0002'; end if;
    if v_attempt.status='completed' then
        return jsonb_build_object('status','completed','ignored',true);
    end if;

    update public.oria_commerce_ticketing_payment_attempts
       set status='failed',
           failure_note=left(coalesce(nullif(btrim(p_failure_note),''),'SAFRIPAY checkout expired'),1000),
           updated_at=now()
     where id=v_attempt.id;

    update public.oria_commerce_ticket_orders
       set payment_status='rejected',updated_at=now()
     where id=v_attempt.order_id
       and payment_status in ('pending_payment','payment_submitted');

    return jsonb_build_object('status','failed','order_id',v_attempt.order_id);
end;
$function$;

create or replace function public.oria_commerce_ticketing_safripay_attempt_reference_v1(
    p_provider_order_id text
) returns jsonb
language plpgsql
security definer
set search_path = pg_catalog, public
as $function$
declare
    v_reference uuid;
begin
    select a.provider_reference into v_reference
      from public.oria_commerce_ticketing_payment_attempts a
     where a.provider='safripay' and a.provider_order_id=p_provider_order_id;
    if v_reference is null then
        raise exception 'SAFRIPAY order not found' using errcode='P0002';
    end if;
    return jsonb_build_object('provider_reference',v_reference);
end;
$function$;

create or replace function public.oria_commerce_ticketing_safripay_collection_complete_v1(
    p_provider_reference uuid,
    p_provider_order_id text,
    p_paid_amount bigint,
    p_currency text
) returns jsonb
language plpgsql
security definer
set search_path = pg_catalog, public
as $function$
declare
    v_attempt public.oria_commerce_ticketing_payment_attempts%rowtype;
    v_order public.oria_commerce_ticket_orders%rowtype;
    v_owner uuid;
    v_validation jsonb;
begin
    select * into v_attempt
      from public.oria_commerce_ticketing_payment_attempts a
     where a.provider_reference=p_provider_reference and a.provider='safripay'
     for update;
    if not found then raise exception 'SAFRIPAY collection reference not found' using errcode='P0002'; end if;

    if v_attempt.status='completed' then
        return jsonb_build_object('status','completed','duplicate',true,'order_id',v_attempt.order_id);
    end if;
    if v_attempt.status in ('failed','cancelled') then
        return jsonb_build_object('status',v_attempt.status,'ignored',true,'order_id',v_attempt.order_id);
    end if;

    select * into v_order from public.oria_commerce_ticket_orders o
     where o.id=v_attempt.order_id for update;
    if not found then raise exception 'Ticket order not found' using errcode='P0002'; end if;

    if p_provider_order_id is null
       or (v_attempt.provider_order_id is not null and v_attempt.provider_order_id<>p_provider_order_id)
       or p_paid_amount is null or p_paid_amount<>v_attempt.checkout_amount
       or upper(coalesce(p_currency,''))<>v_order.currency
       or v_order.currency<>'XAF' then
        update public.oria_commerce_ticketing_payment_attempts
           set status='ambiguous',
               failure_note='La commande, le montant ou la devise SAFRIPAY ne correspond pas à ORIA TICKET.',
               updated_at=now()
         where id=v_attempt.id;
        return jsonb_build_object('status','ambiguous','reason','amount_or_order_mismatch','order_id',v_order.id);
    end if;

    if v_order.payment_status not in ('pending_payment','payment_submitted')
       or (v_order.expires_at is not null and v_order.expires_at<now()) then
        update public.oria_commerce_ticketing_payment_attempts
           set status='ambiguous',failure_note='Paiement SAFRIPAY confirmé après expiration ou changement d’état.',
               updated_at=now()
         where id=v_attempt.id;
        return jsonb_build_object('status','ambiguous','reason','order_not_fulfillable','order_id',v_order.id);
    end if;

    select b.owner_user_id into v_owner
      from public.oria_commerce_businesses b
     where b.id=v_order.business_id;
    if v_owner is null then raise exception 'Organizer owner not found' using errcode='P0002'; end if;

    select public.oria_commerce_order_validate_payment_v1(
        v_owner,v_order.event_id,v_order.id,p_provider_order_id,
        'Paiement SAFRIPAY confirmé par webhook signé et statut serveur'
    ) into v_validation;

    -- The hosted Checkout documentation does not expose a fee field in its order
    -- status response. Do not invent a fee; it remains separately reconcilable.
    perform public.oria_commerce_ticketing_provider_fee_set_v1(v_order.id,0);

    update public.oria_commerce_ticketing_payment_attempts
       set provider_order_id=coalesce(provider_order_id,p_provider_order_id),
           provider_net_amount=p_paid_amount,
           status='completed',failure_note=null,updated_at=now()
     where id=v_attempt.id;

    return jsonb_build_object(
        'status','completed','duplicate',false,
        'order_id',v_order.id,'event_id',v_order.event_id,
        'owner_user_id',v_owner,'validation',v_validation
    );
end;
$function$;

revoke all on function public.oria_commerce_public_order_create_safripay_v1(text,uuid,integer,text,text,text,text,text,text,text,bigint,bigint) from public,anon,authenticated;
revoke all on function public.oria_commerce_ticketing_safripay_attempt_create_v1(uuid,uuid,bigint,bigint) from public,anon,authenticated;
revoke all on function public.oria_commerce_ticketing_safripay_attempt_started_v1(uuid,text) from public,anon,authenticated;
revoke all on function public.oria_commerce_ticketing_safripay_attempt_ambiguous_v1(uuid,text) from public,anon,authenticated;
revoke all on function public.oria_commerce_ticketing_safripay_collection_failed_v1(uuid,text) from public,anon,authenticated;
revoke all on function public.oria_commerce_ticketing_safripay_attempt_reference_v1(text) from public,anon,authenticated;
revoke all on function public.oria_commerce_ticketing_safripay_collection_complete_v1(uuid,text,bigint,text) from public,anon,authenticated;

grant execute on function public.oria_commerce_public_order_create_safripay_v1(text,uuid,integer,text,text,text,text,text,text,text,bigint,bigint) to service_role;
grant execute on function public.oria_commerce_ticketing_safripay_attempt_create_v1(uuid,uuid,bigint,bigint) to service_role;
grant execute on function public.oria_commerce_ticketing_safripay_attempt_started_v1(uuid,text) to service_role;
grant execute on function public.oria_commerce_ticketing_safripay_attempt_ambiguous_v1(uuid,text) to service_role;
grant execute on function public.oria_commerce_ticketing_safripay_collection_failed_v1(uuid,text) to service_role;
grant execute on function public.oria_commerce_ticketing_safripay_attempt_reference_v1(text) to service_role;
grant execute on function public.oria_commerce_ticketing_safripay_collection_complete_v1(uuid,text,bigint,text) to service_role;

commit;
