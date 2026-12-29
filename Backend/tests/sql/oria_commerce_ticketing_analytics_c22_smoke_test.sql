-- C22 analytics smoke test: privacy-minimal views, checkout, paid tickets and QR check-in.
-- Runs only in disposable PostgreSQL CI and rolls back all data.
begin;

do $ticketing_analytics_smoke$
declare
    v_owner uuid := '28282828-2828-4282-8282-282828282801';
    v_business jsonb;
    v_business_id uuid;
    v_event jsonb;
    v_event_id uuid;
    v_type jsonb;
    v_type_id uuid;
    v_order jsonb;
    v_order_id uuid;
    v_legacy_event jsonb;
    v_legacy_type jsonb;
    v_past_event jsonb;
    v_past_type jsonb;
    v_past_events jsonb;
    v_report jsonb;
    v_report_day jsonb;
    v_report_date date;
    v_token uuid;
    v_view_1 jsonb;
    v_view_2 jsonb;
    v_checkin jsonb;
    v_already_used jsonb;
    v_stats jsonb;
    v_marketplace_analytics_count bigint;
    v_public_events jsonb;
    v_legacy_analytics_count bigint;
begin
    insert into auth.users (id,email,email_confirmed_at,phone,phone_confirmed_at)
    values (v_owner,'ticketing-analytics-c22@example.invalid',now(),'+24106000881',now());

    select public.oria_commerce_create_business_v1(
        v_owner,'Ticketing C22 analytics smoke',null,null,'event_management','GA','XAF','Africa/Libreville'
    ) into v_business;
    v_business_id := (v_business->>'id')::uuid;

    select public.oria_commerce_ticketing_marketplace_event_create_v1(
        v_owner,v_business_id,'c22-analytics-smoke','C22 Analytics Test Event',
        'Test analytics billetterie','Libreville',
        now()+interval '7 days',now()+interval '8 days',
        now()-interval '1 day',now()+interval '6 days',
        '+24107000881','+24106000881','Test uniquement'
    ) into v_event;
    v_event_id := (v_event->>'id')::uuid;

    select public.oria_commerce_ticket_type_create_v1(
        v_owner,v_event_id,'Standard C22',null,3500,10
    ) into v_type;
    v_type_id := (v_type->>'id')::uuid;

    select public.oria_commerce_event_set_status_v1(v_owner,v_event_id,'published')
      into v_event;

    select public.oria_commerce_ticketing_marketplace_public_event_get_v1(
        'c22-analytics-smoke'
    ) into v_view_1;
    if v_view_1->>'id' <> v_event_id::text then
        raise exception 'Marketplace public event detail RPC returned the wrong event';
    end if;
    select public.oria_commerce_ticketing_marketplace_public_events_list_v1(12)
      into v_public_events;
    if jsonb_array_length(v_public_events) <> 1
       or v_public_events->0->>'id' <> v_event_id::text then
        raise exception 'Marketplace public catalogue must only return registered marketplace events';
    end if;

    select public.oria_commerce_ticketing_public_track_view_v1(
        'c22-analytics-smoke',repeat('a',64)
    ) into v_view_1;
    select public.oria_commerce_ticketing_public_track_view_v1(
        'c22-analytics-smoke',repeat('a',64)
    ) into v_view_2;
    if v_view_1->>'tracked' <> 'true' or v_view_2->>'tracked' <> 'false' then
        raise exception 'View tracking must deduplicate the same visitor in the same UTC day';
    end if;

    select public.oria_commerce_public_order_create_v2(
        'c22-analytics-smoke',v_type_id,2,'Client C22','+24106000882',null,
        'Payeur C22','+24106000883','airtel_money',repeat('b',64)
    ) into v_order;
    v_order_id := (v_order->>'id')::uuid;

    select public.oria_commerce_order_validate_payment_v1(
        v_owner,v_event_id,v_order_id,'C22-TEST-REF','Paiement test confirmé'
    ) into v_order;
    if v_order->>'payment_status' <> 'paid'
       or jsonb_array_length(v_order->'tickets') <> 2 then
        raise exception 'C22 test order was not paid and ticketed';
    end if;

    select t.qr_token into v_token
      from public.oria_commerce_tickets t
     where t.order_id=v_order_id
     order by t.issued_at
     limit 1;
    select public.oria_commerce_ticket_checkin_v1(v_owner,v_event_id,v_token) into v_checkin;
    if v_checkin->>'result' <> 'accepted' then
        raise exception 'First ticket QR check-in should be accepted';
    end if;
    select public.oria_commerce_ticket_checkin_v1(v_owner,v_event_id,v_token) into v_already_used;
    if v_already_used->>'result' <> 'already_used' then
        raise exception 'Duplicate ticket QR check-in must be refused';
    end if;

    select public.oria_commerce_ticketing_event_analytics_get_v1(v_owner,v_event_id) into v_stats;
    if (v_stats->>'views')::bigint <> 1
       or (v_stats->>'checkout_starts')::bigint <> 1
       or (v_stats->>'paid_orders')::bigint <> 1
       or (v_stats->>'paid_tickets')::bigint <> 2
       or (v_stats->>'checked_in_tickets')::bigint <> 1
       or (v_stats->>'checkout_conversion_rate')::numeric <> 100
       or (v_stats->>'purchase_conversion_rate')::numeric <> 100
       or (v_stats->>'checkin_rate')::numeric <> 50 then
        raise exception 'C22 event analytics counters or conversion rates are incorrect: %',v_stats;
    end if;

    -- Marketplace-only commercial summary must reconcile gross, commission and net.
    v_report_date := (now() at time zone 'Africa/Libreville')::date;
    select public.oria_commerce_ticketing_marketplace_business_summary_v1(
        v_owner,v_business_id,v_report_date,v_report_date
    ) into v_report;
    if (v_report->'sales'->>'gross_sales_total')::bigint <> 7000
       or (v_report->'sales'->>'platform_commission_total')::bigint <> 500
       or (v_report->'sales'->>'organizer_net_total')::bigint <> 6500
       or (v_report->'sales'->>'paid_orders')::bigint <> 1
       or (v_report->'sales'->>'tickets_sold')::bigint <> 2
       or (v_report->>'available_balance')::bigint <> 6500
       or jsonb_array_length(v_report->'by_event') <> 1
       or jsonb_array_length(v_report->'daily') <> 1 then
        raise exception 'ORIA TICKET commercial report totals are incorrect: %',v_report;
    end if;
    v_report_day := v_report->'daily'->0;
    if v_report_day->>'date' <> v_report_date::text
       or (v_report_day->>'gross_sales_total')::bigint <> 7000
       or (v_report_day->>'platform_commission_total')::bigint <> 500
       or (v_report_day->>'tickets_sold')::bigint <> 2 then
        raise exception 'ORIA TICKET daily commercial report is incorrect: %',v_report_day;
    end if;

    -- Classic Oria events stay outside marketplace analytics.
    select public.oria_commerce_event_create_v1(
        v_owner,v_business_id,'c22-legacy-smoke','C22 Legacy Oria Event',
        'Événement classique Oria','Libreville',
        now()+interval '9 days',now()+interval '9 days 4 hours',
        now()-interval '1 day',now()+interval '8 days',
        '+24107000881','+24106000881','Test Oria'
    ) into v_legacy_event;
    select public.oria_commerce_ticket_type_create_v1(
        v_owner,(v_legacy_event->>'id')::uuid,'Legacy C22',null,100,10
    ) into v_legacy_type;
    select public.oria_commerce_event_set_status_v1(
        v_owner,(v_legacy_event->>'id')::uuid,'published'
    ) into v_legacy_event;
    select public.oria_commerce_ticketing_public_track_view_v1(
        'c22-legacy-smoke',repeat('c',64)
    ) into v_view_1;
    begin
        perform public.oria_commerce_ticketing_marketplace_public_event_get_v1('c22-legacy-smoke');
        raise exception using errcode='P0001', message='Classic Oria event was incorrectly public in marketplace';
    exception when sqlstate 'P0002' then
        null;
    end;
    select public.oria_commerce_ticketing_marketplace_public_events_list_v1(12)
      into v_public_events;
    if jsonb_array_length(v_public_events) <> 1 then
        raise exception 'Classic Oria event appeared in the standalone marketplace catalogue';
    end if;
    if v_view_1->>'tracked' <> 'false' then
        raise exception 'Classic Oria event must not be counted in marketplace analytics';
    end if;

    -- Previously published Oria Commerce ticketing events move to the public archive
    -- once their end time has passed, even when they were not created as marketplace events.
    select public.oria_commerce_event_create_v1(
        v_owner,v_business_id,'c22-past-legacy-smoke','C22 Past Legacy Event',
        'Ancien événement affiché dans les archives','Libreville',
        now()-interval '8 days',now()-interval '7 days 20 hours',
        now()-interval '9 days',now()-interval '8 days',
        '+24107000881','+24106000881','Historique'
    ) into v_past_event;
    select public.oria_commerce_ticket_type_create_v1(
        v_owner,(v_past_event->>'id')::uuid,'Past Legacy C22',null,1000,10
    ) into v_past_type;
    select public.oria_commerce_event_set_status_v1(
        v_owner,(v_past_event->>'id')::uuid,'published'
    ) into v_past_event;
    select public.oria_commerce_ticketing_marketplace_past_events_list_v1(12)
      into v_past_events;
    if jsonb_array_length(v_past_events) <> 1
       or v_past_events->0->>'id' <> v_past_event->>'id' then
        raise exception 'Previously published Oria event must appear in the public archive after its end time';
    end if;

    select count(*) into v_marketplace_analytics_count
      from public.oria_commerce_ticketing_analytics_events a
     where a.event_id=v_event_id;
    select count(*) into v_legacy_analytics_count
      from public.oria_commerce_ticketing_analytics_events a
     where a.event_id=(v_legacy_event->>'id')::uuid;
    if v_marketplace_analytics_count <> 4 or v_legacy_analytics_count <> 0 then
        raise exception 'Marketplace analytics scope or idempotency is incorrect';
    end if;

    raise notice 'C22 ticketing analytics smoke tests passed';
end;
$ticketing_analytics_smoke$;

rollback;
