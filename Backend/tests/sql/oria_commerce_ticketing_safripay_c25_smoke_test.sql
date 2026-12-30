-- C25 SAFRIPAY collection smoke test, isolated CI database only.
begin;

do $safripay_c25_smoke$
declare
    v_owner uuid := '28282828-2828-4828-8828-282828282301';
    v_business jsonb;
    v_business_id uuid;
    v_event jsonb;
    v_event_id uuid;
    v_type jsonb;
    v_type_id uuid;
    v_order jsonb;
    v_order_id uuid;
    v_attempt jsonb;
    v_result jsonb;
    v_wallet jsonb;
    v_ref uuid := '8b322cee-13e5-4cc9-bb6c-0c867a999001';
    v_failed_ref uuid := '8b322cee-13e5-4cc9-bb6c-0c867a999003';
    v_duplicate jsonb;
begin
    insert into auth.users (id,email,email_confirmed_at,phone,phone_confirmed_at)
    values (v_owner,'ticketing-safripay-c25@example.invalid',now(),'+24107002301',now());

    select public.oria_commerce_create_business_v1(
        v_owner,'SAFRIPAY C25 smoke',null,null,'event_management','GA','XAF','Africa/Libreville'
    ) into v_business;
    v_business_id := (v_business->>'id')::uuid;

    select public.oria_commerce_ticketing_marketplace_event_create_v1(
        v_owner,v_business_id,'safripay-c25-smoke','SAFRIPAY C25 Test Event',
        'Test encaissement central','Libreville',
        now()+interval '7 days',now()+interval '8 days',
        now()-interval '1 day',now()+interval '6 days',
        null,null,null
    ) into v_event;
    v_event_id := (v_event->>'id')::uuid;

    select public.oria_commerce_ticket_type_create_v1(
        v_owner,v_event_id,'Standard C25',null,3500,10
    ) into v_type;
    v_type_id := (v_type->>'id')::uuid;

    select public.oria_commerce_event_set_status_v1(v_owner,v_event_id,'published')
      into v_event;

    -- SAFRIPAY Checkout receives the ticket price in XAF.
    -- Provider fees are not guessed or baked into the ticket amount.
    select public.oria_commerce_public_order_create_safripay_v1(
        'safripay-c25-smoke',v_type_id,1,
        'Client SAFRIPAY','+24107002302',null,
        'Payeur SAFRIPAY','+24107002303',
        'safripay_checkout',repeat('a',64),3500,0
    ) into v_order;
    v_order_id := (v_order->>'id')::uuid;
    if (v_order->>'total_amount')::bigint <> 3500
       or (v_order->>'checkout_amount')::bigint <> 3500
       or (v_order->>'checkout_fee_amount')::bigint <> 0 then
        raise exception 'Ticket subtotal and checkout surcharge were not kept separate';
    end if;

    select public.oria_commerce_ticketing_safripay_attempt_create_v1(
        v_order_id,v_ref,3500,0
    ) into v_attempt;
    if v_attempt->>'status' <> 'created' then
        raise exception 'SAFRIPAY payment attempt was not created';
    end if;

    select public.oria_commerce_ticketing_safripay_attempt_started_v1(v_ref,'ORD-SAFRIPAY-C25-0001')
      into v_attempt;
    if v_attempt->>'status' <> 'processing' then
        raise exception 'SAFRIPAY payment attempt did not move to processing';
    end if;

    select public.oria_commerce_ticketing_safripay_collection_complete_v1(
        v_ref,'ORD-SAFRIPAY-C25-0001',3500,'XAF'
    ) into v_result;
    if v_result->>'status' <> 'completed' then
        raise exception 'Signed completed collection did not complete the order';
    end if;
    if (v_result->'validation'->>'payment_status') <> 'paid'
       or jsonb_array_length(v_result->'validation'->'tickets') <> 1 then
        raise exception 'Completed SAFRIPAY collection did not issue exactly one ticket';
    end if;

    select public.oria_commerce_ticketing_safripay_collection_complete_v1(
        v_ref,'ORD-SAFRIPAY-C25-0001',3500,'XAF'
    ) into v_duplicate;
    if v_duplicate->>'duplicate' <> 'true' then
        raise exception 'Repeated SAFRIPAY webhook was not idempotent';
    end if;

    select public.oria_commerce_ticketing_wallet_get_v1(v_owner,v_business_id) into v_wallet;
    if (v_wallet->>'gross_sales_total')::bigint <> 3500
       or (v_wallet->>'platform_commission_total')::bigint <> 250
       or (v_wallet->>'organizer_earnings_total')::bigint <> 3250
       or (v_wallet->>'provider_fee_total')::bigint <> 0
       or (v_wallet->>'available_balance')::bigint <> 3250 then
        raise exception 'SAFRIPAY sale did not preserve C21 commission and provider-fee accounting';
    end if;

    -- A failed provider callback rejects the pending order and does not issue tickets.
    select public.oria_commerce_public_order_create_safripay_v1(
        'safripay-c25-smoke',v_type_id,1,
        'Second Client','+24107002304',null,
        'Second Payeur','+24107002305',
        'safripay_checkout',repeat('b',64),3500,0
    ) into v_order;
    v_order_id := (v_order->>'id')::uuid;
    select public.oria_commerce_ticketing_safripay_attempt_create_v1(
        v_order_id,v_failed_ref,3500,0
    ) into v_attempt;
    select public.oria_commerce_ticketing_safripay_attempt_started_v1(v_failed_ref,'ORD-SAFRIPAY-C25-0002')
      into v_attempt;
    select public.oria_commerce_ticketing_safripay_collection_failed_v1(
        v_failed_ref,'SAFRIPAY checkout expired'
    ) into v_result;
    if v_result->>'status' <> 'failed' then
        raise exception 'Failed collection callback was not saved';
    end if;
    if exists (select 1 from public.oria_commerce_tickets t where t.order_id=v_order_id) then
        raise exception 'A failed SAFRIPAY collection must never issue tickets';
    end if;

    raise notice 'C25 SAFRIPAY collection smoke tests passed';
end;
$safripay_c25_smoke$;

rollback;
