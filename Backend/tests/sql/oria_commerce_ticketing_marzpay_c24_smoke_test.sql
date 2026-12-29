-- C24 MarzPay PAYOUT smoke test, isolated PostgreSQL CI only.
begin;

do $marzpay_c24_smoke$
declare
    v_owner uuid := '28282828-2828-4828-8828-282828282401';
    v_business jsonb;
    v_business_id uuid;
    v_event jsonb;
    v_event_id uuid;
    v_type jsonb;
    v_type_id uuid;
    v_order jsonb;
    v_order_id uuid;
    v_validation jsonb;
    v_wallet jsonb;
    v_request jsonb;
    v_request_id uuid;
    v_completed jsonb;
    v_admin_result jsonb;
    v_reference uuid := '9c433dee-13e5-4cc9-bb6c-0c867a999001';
    v_transaction uuid := '9c433dee-13e5-4cc9-bb6c-0c867a999002';
    v_failed_reference uuid := '9c433dee-13e5-4cc9-bb6c-0c867a999003';
    v_failed_transaction uuid := '9c433dee-13e5-4cc9-bb6c-0c867a999004';
begin
    insert into auth.users (id,email,email_confirmed_at,phone,phone_confirmed_at)
    values (v_owner,'ticketing-marzpay-c24@example.invalid',now(),'+24107002401',now());

    select public.oria_commerce_create_business_v1(
        v_owner,'MarzPay C24 payout smoke',null,null,'event_management','GA','XAF','Africa/Libreville'
    ) into v_business;
    v_business_id := (v_business->>'id')::uuid;

    select public.oria_commerce_ticketing_marketplace_event_create_v1(
        v_owner,v_business_id,'marzpay-c24-smoke','MarzPay C24 Test Event',
        'Test reversement organisateur','Libreville',
        now()+interval '7 days',now()+interval '8 days',
        now()-interval '1 day',now()+interval '6 days',
        null,null,null
    ) into v_event;
    v_event_id := (v_event->>'id')::uuid;

    select public.oria_commerce_ticket_type_create_v1(
        v_owner,v_event_id,'Standard C24',null,3500,10
    ) into v_type;
    v_type_id := (v_type->>'id')::uuid;
    select public.oria_commerce_event_set_status_v1(v_owner,v_event_id,'published') into v_event;

    select public.oria_commerce_public_order_create_v3(
        'marzpay-c24-smoke',v_type_id,1,'Client C24','+24107002402',null,
        'Payeur C24','+24107002403','airtel_money',repeat('c',64),3600,100
    ) into v_order;
    v_order_id := (v_order->>'id')::uuid;
    select public.oria_commerce_ticketing_payment_attempt_create_v1(
        v_order_id,'9c433dee-13e5-4cc9-bb6c-0c867a999005',3600,100
    ) into v_request;
    select public.oria_commerce_ticketing_payment_attempt_started_v1(
        '9c433dee-13e5-4cc9-bb6c-0c867a999005','9c433dee-13e5-4cc9-bb6c-0c867a999006'
    ) into v_request;
    select public.oria_commerce_ticketing_marzpay_collection_complete_v1(
        '9c433dee-13e5-4cc9-bb6c-0c867a999005',
        '9c433dee-13e5-4cc9-bb6c-0c867a999006',3600,100,3500
    ) into v_validation;

    select public.oria_commerce_ticketing_wallet_get_v1(v_owner,v_business_id) into v_wallet;
    if (v_wallet->>'available_balance')::bigint <> 3250 then
        raise exception 'Unexpected organizer opening balance for C24 payout test';
    end if;

    -- Organizer receives 3,000 XAF; provider fee 60 XAF is additionally reserved.
    select public.oria_commerce_ticketing_marzpay_payout_prepare_v1(
        v_owner,v_business_id,3000,60,3060,'airtel_money','+24107002407',v_reference
    ) into v_request;
    v_request_id := (v_request->'request'->>'id')::uuid;
    if (v_request->>'available_balance')::bigint <> 190
       or (v_request->'request'->>'total_debit_amount')::bigint <> 3060
       or v_request->'request'->>'provider' <> 'marzpay' then
        raise exception 'C24 did not reserve withdrawal amount plus provider fee';
    end if;

    begin
        select public.oria_commerce_ticketing_payout_admin_update_v1(
            v_request_id,'failed',null,'Manual failure must not override MarzPay'
        ) into v_admin_result;
        raise exception 'C24 allowed an administrator to override an automatic MarzPay payout';
    exception when sqlstate '55000' then
        null;
    end;

    select public.oria_commerce_ticketing_marzpay_payout_started_v1(v_reference,v_transaction)
      into v_request;
    select public.oria_commerce_ticketing_wallet_get_v1(v_owner,v_business_id) into v_wallet;
    if (v_wallet->>'available_balance')::bigint <> 190
       or (v_wallet->>'reserved_payout_total')::bigint <> 3060 then
        raise exception 'C24 payout processing should remain fully reserved';
    end if;

    select public.oria_commerce_ticketing_marzpay_payout_complete_v1(
        v_reference,v_transaction,3000
    ) into v_completed;
    if v_completed->>'status' <> 'completed'
       or (v_completed->>'total_debit_amount')::bigint <> 3060 then
        raise exception 'C24 payout did not settle amount and fee';
    end if;

    select public.oria_commerce_ticketing_marzpay_payout_complete_v1(
        v_reference,v_transaction,3000
    ) into v_completed;
    if v_completed->>'duplicate' <> 'true' then
        raise exception 'C24 payout completion webhook is not idempotent';
    end if;

    if not exists (
        select 1 from public.oria_commerce_ticketing_ledger_entries e
         where e.entry_key='payout:'||v_request_id::text||':clearing'
           and e.entry_type='payout_clearing' and e.amount=3060
    ) then
        raise exception 'C24 clearing entry must include the payout fee';
    end if;

    -- An ambiguous payout remains reserved, then a definitive failure releases all.
    select public.oria_commerce_ticketing_marzpay_payout_prepare_v1(
        v_owner,v_business_id,100,2,102,'airtel_money','+24107002408',v_failed_reference
    ) into v_request;
    v_request_id := (v_request->'request'->>'id')::uuid;
    select public.oria_commerce_ticketing_marzpay_payout_started_v1(v_failed_reference,v_failed_transaction)
      into v_request;
    select public.oria_commerce_ticketing_marzpay_payout_ambiguous_v1(
        v_failed_reference,'Callback de test encore attendu'
    ) into v_request;
    select public.oria_commerce_ticketing_wallet_get_v1(v_owner,v_business_id) into v_wallet;
    if (v_wallet->>'available_balance')::bigint <> 88
       or (v_wallet->>'reserved_payout_total')::bigint <> 102 then
        raise exception 'C24 ambiguous payout must keep amount plus fee reserved';
    end if;

    select public.oria_commerce_ticketing_marzpay_payout_failed_v1(
        v_failed_reference,'failed','Échec définitif de test'
    ) into v_request;
    select public.oria_commerce_ticketing_wallet_get_v1(v_owner,v_business_id) into v_wallet;
    if (v_wallet->>'available_balance')::bigint <> 190
       or (v_wallet->>'reserved_payout_total')::bigint <> 0 then
        raise exception 'C24 definitive failure did not release the full reserved amount';
    end if;

    raise notice 'C24 MarzPay payout smoke tests passed';
end;
$marzpay_c24_smoke$;

rollback;
