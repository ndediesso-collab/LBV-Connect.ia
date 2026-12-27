-- C21 ticketing wallet smoke test: idempotent commission, refunds and payout reservation.
-- Executed only against disposable PostgreSQL CI; all test rows are rolled back.
begin;

do $ticketing_wallet_smoke$
declare
    v_owner uuid := '29292929-2929-4292-8292-292929292901';
    v_business jsonb;
    v_business_id uuid;
    v_event jsonb;
    v_event_id uuid;
    v_type jsonb;
    v_type_id uuid;
    v_order jsonb;
    v_order_id uuid;
    v_token_hash text := repeat('d',64);
    v_confirmed jsonb;
    v_refunded jsonb;
    v_wallet jsonb;
    v_payout jsonb;
    v_payout_id uuid;
    v_replayed_count bigint;
    v_organizer_balance bigint;
    v_platform_balance bigint;
    v_clearing_balance bigint;
    v_reject_overdraft boolean := false;
    v_reject_low_ticket_price boolean := false;
begin
    insert into auth.users (id,email,email_confirmed_at,phone,phone_confirmed_at)
    values (v_owner,'ticketing-wallet-c21@example.invalid',now(),'+24106000991',now());

    select public.oria_commerce_create_business_v1(
        v_owner,'Ticketing C21 wallet smoke',null,null,'event_management','GA','XAF','Africa/Libreville'
    ) into v_business;
    v_business_id := (v_business->>'id')::uuid;

    select public.oria_commerce_ticketing_marketplace_event_create_v1(
        v_owner,v_business_id,'c21-wallet-smoke','C21 Wallet Test Event',
        'Test du portefeuille billetterie','Libreville',
        now()+interval '7 days',now()+interval '8 days',
        now()-interval '1 day',now()+interval '6 days',
        '+24107000991','+24106000991','Test uniquement'
    ) into v_event;
    v_event_id := (v_event->>'id')::uuid;
    if v_event->>'marketplace_enabled' <> 'true' then
        raise exception 'Marketplace event creation did not atomically mark the event';
    end if;

    select public.oria_commerce_ticket_type_create_v1(
        v_owner,v_event_id,'Standard C21',null,3500,10
    ) into v_type;
    v_type_id := (v_type->>'id')::uuid;

    begin
        perform public.oria_commerce_ticket_type_create_v1(
            v_owner,v_event_id,'Invalid 249 XAF',null,249,10
        );
        raise exception using errcode='P0001', message='Marketplace ticket below minimum was incorrectly accepted';
    exception when sqlstate '22023' then
        v_reject_low_ticket_price := true;
    end;
    if not v_reject_low_ticket_price then
        raise exception 'Marketplace must reject paid ticket prices below 250 XAF';
    end if;

    select public.oria_commerce_event_set_status_v1(v_owner,v_event_id,'published')
      into v_event;

    select public.oria_commerce_public_order_create_v2(
        'c21-wallet-smoke',v_type_id,2,'Client C21','+24106000992',null,
        'Payeur C21','+24106000993','airtel_money',v_token_hash
    ) into v_order;
    v_order_id := (v_order->>'id')::uuid;

    -- The normal ticket validation RPC marks the sale paid and issues its QR tickets.
    select public.oria_commerce_order_validate_payment_v1(
        v_owner,v_event_id,v_order_id,'C21-TEST-REF','Paiement test confirmé'
    ) into v_confirmed;
    if v_confirmed->>'payment_status' <> 'paid'
       or jsonb_array_length(v_confirmed->'tickets') <> 2 then
        raise exception 'C21 test order was not validated and ticketed';
    end if;

    select public.oria_commerce_ticketing_wallet_get_v1(v_owner,v_business_id) into v_wallet;
    if (v_wallet->>'gross_sales_total')::bigint <> 7000
       or (v_wallet->>'platform_commission_total')::bigint <> 500
       or (v_wallet->>'organizer_earnings_total')::bigint <> 6500
       or (v_wallet->>'available_balance')::bigint <> 6500 then
        raise exception 'C21 split incorrect: gross 7000, commission 500, organizer net 6500';
    end if;

    -- A legacy Oria event using the same engine must not incur marketplace commission.
    select public.oria_commerce_event_create_v1(
        v_owner,v_business_id,'c21-legacy-smoke','Legacy Oria Test Event',
        'Événement Oria classique','Libreville',
        now()+interval '9 days',now()+interval '9 days 4 hours',
        now()-interval '1 day',now()+interval '8 days',
        '+24107000991','+24106000991','Test classique'
    ) into v_event;
    select public.oria_commerce_ticket_type_create_v1(
        v_owner,(v_event->>'id')::uuid,'Legacy 100 XAF',null,100,10
    ) into v_type;
    select public.oria_commerce_event_set_status_v1(
        v_owner,(v_event->>'id')::uuid,'published'
    ) into v_event;
    select public.oria_commerce_public_order_create_v2(
        'c21-legacy-smoke',(v_type->>'id')::uuid,1,'Client Oria','+24106000995',null,
        'Payeur Oria','+24106000996','moov_money',repeat('e',64)
    ) into v_order;
    select public.oria_commerce_order_validate_payment_v1(
        v_owner,(v_event->>'id')::uuid,(v_order->>'id')::uuid,
        'C21-LEGACY-REF','Paiement test Oria classique'
    ) into v_confirmed;
    select public.oria_commerce_ticketing_wallet_get_v1(v_owner,v_business_id) into v_wallet;
    if (v_wallet->>'gross_sales_total')::bigint <> 7000
       or (v_wallet->>'platform_commission_total')::bigint <> 500
       or (v_wallet->>'available_balance')::bigint <> 6500 then
        raise exception 'Oria legacy event was incorrectly included in the marketplace wallet';
    end if;

    -- Replaying an update with the same paid status must not double-post the sale.
    update public.oria_commerce_ticket_orders
       set payment_status='paid',updated_at=now()
     where id=v_order_id;
    select count(*) into v_replayed_count
      from public.oria_commerce_ticketing_allocations a where a.order_id=v_order_id;
    if v_replayed_count <> 1 then
        raise exception 'C21 sale allocation is not idempotent';
    end if;

    select public.oria_commerce_ticketing_provider_fee_set_v1(v_order_id,110) into v_order;
    select public.oria_commerce_ticketing_wallet_get_v1(v_owner,v_business_id) into v_wallet;
    if (v_wallet->>'provider_fee_total')::bigint <> 110 then
        raise exception 'Provider fees must be tracked separately from platform commission';
    end if;

    -- Request reservation is atomic: it removes spendable balance before transfer.
    select public.oria_commerce_ticketing_payout_request_create_v1(
        v_owner,v_business_id,3000,'airtel_money','+24106000994'
    ) into v_payout;
    v_payout_id := (v_payout->'request'->>'id')::uuid;
    if (v_payout->>'available_balance')::bigint <> 3500 then
        raise exception 'Payout request did not reserve the requested amount';
    end if;

    select public.oria_commerce_ticketing_payout_cancel_v1(v_owner,v_payout_id) into v_payout;
    if v_payout->>'status' <> 'cancelled' then
        raise exception 'Pending payout request was not cancelled';
    end if;
    select public.oria_commerce_ticketing_wallet_get_v1(v_owner,v_business_id) into v_wallet;
    if (v_wallet->>'available_balance')::bigint <> 6500 then
        raise exception 'Cancelled payout did not release the reserved balance';
    end if;

    begin
        perform public.oria_commerce_ticketing_payout_request_create_v1(
            v_owner,v_business_id,7000,'moov_money','+24106000994'
        );
        raise exception using errcode='P0001', message='Payout overdraft was incorrectly accepted';
    exception when sqlstate '22023' then
        v_reject_overdraft := true;
    end;
    if not v_reject_overdraft then
        raise exception 'C21 payout must reject amounts above available balance';
    end if;

    -- Admin workflow: an ambiguous payout stays reserved until a definitive result.
    select public.oria_commerce_ticketing_payout_request_create_v1(
        v_owner,v_business_id,1000,'moov_money','+24106000994'
    ) into v_payout;
    v_payout_id := (v_payout->'request'->>'id')::uuid;
    select public.oria_commerce_ticketing_payout_admin_update_v1(
        v_payout_id,'processing',null,'Prise en charge par l’administration'
    ) into v_payout;
    select public.oria_commerce_ticketing_payout_admin_update_v1(
        v_payout_id,'ambiguous',null,'Réponse opérateur incertaine, rapprochement requis'
    ) into v_payout;
    if v_payout->>'status' <> 'ambiguous' then
        raise exception 'Ambiguous payout status was not saved';
    end if;
    select public.oria_commerce_ticketing_wallet_get_v1(v_owner,v_business_id) into v_wallet;
    if (v_wallet->>'available_balance')::bigint <> 5500
       or (v_wallet->>'reserved_payout_total')::bigint <> 1000 then
        raise exception 'An ambiguous payout must keep its reservation';
    end if;
    select public.oria_commerce_ticketing_payout_admin_update_v1(
        v_payout_id,'processing',null,'Le contrôle est repris'
    ) into v_payout;
    select public.oria_commerce_ticketing_payout_admin_update_v1(
        v_payout_id,'failed',null,'Échec définitif confirmé par l’opérateur'
    ) into v_payout;
    if v_payout->>'status' <> 'failed' then
        raise exception 'Definitive payout failure was not saved';
    end if;
    select public.oria_commerce_ticketing_wallet_get_v1(v_owner,v_business_id) into v_wallet;
    if (v_wallet->>'available_balance')::bigint <> 6500
       or (v_wallet->>'reserved_payout_total')::bigint <> 0 then
        raise exception 'Definitive payout failure did not release its reservation';
    end if;

    select public.oria_commerce_order_refund_v1(
        v_owner,v_event_id,v_order_id,'Remboursement de test C21'
    ) into v_refunded;
    if v_refunded->>'payment_status' <> 'refunded' then
        raise exception 'Ticket order refund did not complete';
    end if;

    -- A fresh marketplace sale tests a fully reconciled payout without hiding
    -- the negative balance that a refund after an already completed payout would cause.
    select public.oria_commerce_public_order_create_v2(
        'c21-wallet-smoke',v_type_id,2,'Second client C21','+24106000997',null,
        'Second payeur C21','+24106000998','moov_money',repeat('f',64)
    ) into v_order;
    v_order_id := (v_order->>'id')::uuid;
    select public.oria_commerce_order_validate_payment_v1(
        v_owner,v_event_id,v_order_id,'C21-TEST-REF-SECOND','Second payment test confirmed'
    ) into v_confirmed;
    if v_confirmed->>'payment_status' <> 'paid'
       or jsonb_array_length(v_confirmed->'tickets') <> 2 then
        raise exception 'Second marketplace order was not validated';
    end if;

    select public.oria_commerce_ticketing_payout_request_create_v1(
        v_owner,v_business_id,2000,'airtel_money','+24106000994'
    ) into v_payout;
    v_payout_id := (v_payout->'request'->>'id')::uuid;
    select public.oria_commerce_ticketing_payout_admin_update_v1(
        v_payout_id,'processing',null,'Transfert lancé'
    ) into v_payout;
    select public.oria_commerce_ticketing_payout_admin_update_v1(
        v_payout_id,'completed','PAY-C21-SETTLED-002','Transfert confirmé par le prestataire'
    ) into v_payout;
    if v_payout->>'status' <> 'completed' then
        raise exception 'Completed payout status was not saved';
    end if;

    select public.oria_commerce_ticketing_wallet_get_v1(v_owner,v_business_id) into v_wallet;
    if (v_wallet->>'available_balance')::bigint <> 4500
       or (v_wallet->>'reserved_payout_total')::bigint <> 0 then
        raise exception 'Completed payout must remain debited from the organizer balance';
    end if;

    select public.oria_commerce_ticketing_admin_overview_v1() into v_order;
    if (v_order->>'gross_sales_total')::bigint <> 7000
       or (v_order->>'platform_commission_total')::bigint <> 500
       or (v_order->>'organizer_earnings_total')::bigint <> 6500
       or (v_order->>'completed_payout_total')::bigint <> 2000
       or (v_order->>'failed_payout_total')::bigint <> 1000
       or (v_order->>'refunded_gross_total')::bigint <> 7000
       or (v_order->>'expected_clearing_balance_before_provider_fees')::bigint <> 5000 then
        raise exception 'Platform admin finance overview totals do not match the wallet ledger';
    end if;


    if not exists (
        select 1 from public.oria_commerce_ticketing_allocations a
         where a.order_id<>v_order_id and a.refunded_at is not null
    ) then
        raise exception 'Refund timestamp was not stored on the original sale allocation';
    end if;

    if not exists (
        select 1 from public.oria_commerce_ticketing_ledger_entries e
         where e.entry_key='payout:'||v_payout_id::text||':clearing'
           and e.entry_type='payout_clearing' and e.amount=2000
    ) then
        raise exception 'Completed payout clearing ledger movement was not written';
    end if;

    raise notice 'C21 ticketing wallet smoke tests passed';
end;
$ticketing_wallet_smoke$;

rollback;
