-- C1-C3 ticketing smoke test: public checkout, manual validation and single-use QR check-in.
-- Runs only in disposable PostgreSQL CI; all data is rolled back.
begin;

do $ticketing_smoke$
declare
    v_owner uuid := '22222222-2222-4222-8222-222222222201';
    v_reader uuid := '22222222-2222-4222-8222-222222222202';
    v_business jsonb;
    v_business_id uuid;
    v_event jsonb;
    v_event_id uuid;
    v_type jsonb;
    v_type_id uuid;
    v_manual_type_id uuid;
    v_manual_order_id uuid;
    v_payment_denied boolean := false;
    v_public_event jsonb;
    v_order jsonb;
    v_order_id uuid;
    v_submitted jsonb;
    v_confirmed jsonb;
    v_tickets jsonb;
    v_token uuid;
    v_checkin jsonb;
    v_again jsonb;
    v_public_order jsonb;
    v_manager_order jsonb;
    v_rejected jsonb;
    v_denied boolean := false;
    v_token_hash text := repeat('c',64);
begin
    insert into auth.users (id, email, email_confirmed_at, phone, phone_confirmed_at)
    values
        (v_owner, 'owner-c3-smoke@example.invalid', now(), '+24106000101', now()),
        (v_reader, 'reader-c3-smoke@example.invalid', now(), '+24106000102', now());

    select public.oria_commerce_create_business_v1(
        v_owner, 'ORIA C3 ticketing smoke', null, null, 'events', 'GA', 'XAF', 'Africa/Libreville'
    ) into v_business;
    v_business_id := (v_business ->> 'id')::uuid;

    select public.oria_commerce_event_create_v1(
        v_owner, v_business_id, 'c3-ticketing-smoke', 'ORIA C3 Test Event',
        'Événement de test SQL', 'Libreville',
        now() + interval '7 days', now() + interval '7 days 4 hours',
        now() - interval '1 day', now() + interval '6 days',
        '+24107000101', '+24106000101', 'Payez sur le numéro indiqué puis soumettez la référence.'
    ) into v_event;
    v_event_id := (v_event ->> 'id')::uuid;

    select public.oria_commerce_ticket_type_create_v1(
        v_owner, v_event_id, 'Entrée standard', null, 3500, 3
    ) into v_type;
    v_type_id := (v_type ->> 'id')::uuid;

    select public.oria_commerce_ticket_type_create_v1(
        v_owner, v_event_id, 'Vente équipe', null, 3500, 2
    ) into v_type;
    v_manual_type_id := (v_type ->> 'id')::uuid;

    select public.oria_commerce_event_set_status_v1(v_owner, v_event_id, 'published')
      into v_event;
    if v_event ->> 'status' <> 'published' then
        raise exception 'Event did not publish';
    end if;

    -- A manual mobile-money sale stores the supplied transaction reference.
    select public.oria_commerce_order_create_manual_v1(
        v_owner, v_event_id, v_manual_type_id, 1, 'Vente équipe Airtel',
        '+24106000501', 'airtel_money', 'AIR-MANUAL-REF-01'
    ) into v_order;
    v_manual_order_id := (v_order ->> 'id')::uuid;
    if v_order ->> 'customer_id' is null then
        raise exception 'Manual event sale must be linked to a CRM customer';
    end if;
    if not exists (
        select 1 from public.oria_commerce_customer_identities i
         where i.business_id = v_business_id
           and i.customer_id = (v_order ->> 'customer_id')::uuid
           and i.channel = 'manual' and i.identity_type = 'phone'
           and i.value_normalized = '+24106000501'
    ) then
        raise exception 'Manual event sale must create or link its manual-channel phone identity';
    end if;
    if v_order ->> 'payment_status' <> 'payment_submitted'
       or v_order ->> 'payment_reference' <> 'AIR-MANUAL-REF-01' then
        raise exception 'Manual Airtel sale must persist its transaction reference';
    end if;
    select public.oria_commerce_order_validate_payment_v1(
        v_owner, v_event_id, v_manual_order_id, null, 'Encaissement Airtel vérifié'
    ) into v_confirmed;
    if v_confirmed ->> 'payment_status' <> 'paid' then
        raise exception 'Manual Airtel sale must validate using its stored reference';
    end if;

    -- A mobile-money payment without a reference must not be confirmed.
    select public.oria_commerce_order_create_manual_v1(
        v_owner, v_event_id, v_manual_type_id, 1, 'Vente équipe Moov',
        '+24106000502', 'moov_money', null
    ) into v_order;
    v_manual_order_id := (v_order ->> 'id')::uuid;
    begin
        perform public.oria_commerce_order_validate_payment_v1(
            v_owner, v_event_id, v_manual_order_id, null, 'Tentative sans référence'
        );
        raise exception using errcode = 'P0001', message = 'Mobile money payment validated without a transaction reference';
    exception when sqlstate '22023' then
        v_payment_denied := true;
    end;
    if not v_payment_denied then
        raise exception 'Airtel/Moov reference requirement check failed';
    end if;
    select public.oria_commerce_order_validate_payment_v1(
        v_owner, v_event_id, v_manual_order_id, 'MOOV-MANUAL-REF-02', 'Encaissement Moov vérifié'
    ) into v_confirmed;
    if v_confirmed ->> 'payment_status' <> 'paid'
       or v_confirmed ->> 'payment_reference' <> 'MOOV-MANUAL-REF-02' then
        raise exception 'Moov sale must validate only after reference is recorded';
    end if;

    select public.oria_commerce_event_public_get_v1('c3-ticketing-smoke')
      into v_public_event;
    if jsonb_array_length(v_public_event -> 'ticket_types') <> 2 then
        raise exception 'Public event must expose all active ticket types';
    end if;
    if v_public_event ? 'created_by_user_id' or v_public_event ? 'business_id' then
        raise exception 'Public event response must not expose internal user/business IDs';
    end if;
    if (v_public_event -> 'ticket_types' -> 0) ? 'business_id'
       or (v_public_event -> 'ticket_types' -> 0) ? 'event_id' then
        raise exception 'Public ticket types must not expose internal tenant/event IDs';
    end if;

    select public.oria_commerce_public_order_create_v1(
        'c3-ticketing-smoke', v_type_id, 2, 'Jean-Marc Moussavou',
        '+24106000999', null, 'airtel_money', v_token_hash
    ) into v_order;
    v_order_id := (v_order ->> 'id')::uuid;
    if v_order ->> 'payment_status' <> 'pending_payment' then
        raise exception 'Public checkout must start pending payment';
    end if;
    if v_order ? 'access_token_sha256' then
        raise exception 'Public checkout response must not expose access-token hash';
    end if;
    if v_order ? 'business_id' or v_order ? 'event_id' or v_order ? 'customer_id' then
        raise exception 'Public checkout response must not expose internal record relationships';
    end if;
    if (v_order ->> 'total_amount')::bigint <> 7000 then
        raise exception 'Ticket total must be unit price times quantity';
    end if;

    select public.oria_commerce_public_order_submit_payment_v1(
        v_token_hash, 'AIR-REF-123456', '+24106000999'
    ) into v_submitted;
    if v_submitted ->> 'payment_status' <> 'payment_submitted' then
        raise exception 'Payment reference was not submitted';
    end if;
    if v_submitted ->> 'payment_reference' <> 'AIR-REF-123456' then
        raise exception 'Submitted Airtel reference was not persisted';
    end if;
    if v_submitted ? 'access_token_sha256' then
        raise exception 'Payment submission response must not expose access-token hash';
    end if;
    if v_submitted ? 'business_id' or v_submitted ? 'event_id' or v_submitted ? 'customer_id' then
        raise exception 'Payment submission response must not expose internal record relationships';
    end if;

    select public.oria_commerce_order_validate_payment_v1(
        v_owner, v_event_id, v_order_id, null,
        'Airtel Money vérifié dans le compte marchand'
    ) into v_confirmed;
    if v_confirmed ->> 'payment_status' <> 'paid' then
        raise exception 'Manual payment validation did not mark the order paid';
    end if;
    v_tickets := v_confirmed -> 'tickets';
    if jsonb_array_length(v_tickets) <> 2 then
        raise exception 'Expected one unique ticket per purchased quantity';
    end if;
    v_token := ((v_tickets -> 0) ->> 'qr_token')::uuid;

    select public.oria_commerce_order_get_v1(v_owner, v_event_id, v_order_id)
      into v_manager_order;
    if jsonb_array_length(v_manager_order -> 'tickets') <> 2 then
        raise exception 'Organizer order detail must return issued QR tickets';
    end if;

    select public.oria_commerce_public_order_get_v1(v_token_hash)
      into v_public_order;
    if jsonb_array_length(v_public_order -> 'tickets') <> 2 then
        raise exception 'Buyer access token must expose issued tickets only after payment';
    end if;
    if (v_public_order -> 'order' ->> 'buyer_phone') <> '+24106000999' then
        raise exception 'Public ticket order must return the buyer contact needed for delivery';
    end if;

    select public.oria_commerce_ticket_checkin_v1(v_owner, v_event_id, v_token)
      into v_checkin;
    if v_checkin ->> 'result' <> 'accepted' then
        raise exception 'First QR scan must be accepted';
    end if;
    select public.oria_commerce_ticket_checkin_v1(v_owner, v_event_id, v_token)
      into v_again;
    if v_again ->> 'result' <> 'already_used' then
        raise exception 'Second QR scan must be rejected as already used';
    end if;

    -- A rejected payment frees the reserved capacity so the remaining ticket can be purchased again.
    select public.oria_commerce_public_order_create_v1(
        'c3-ticketing-smoke', v_type_id, 1, 'Second Buyer',
        '+24106000888', null, 'moov_money', repeat('d',64)
    ) into v_order;
    select public.oria_commerce_public_order_submit_payment_v1(
        repeat('d',64), 'MOOV-REF-INVALID', '+24106000888'
    ) into v_submitted;
    select public.oria_commerce_order_reject_payment_v1(
        v_owner, v_event_id, (v_order ->> 'id')::uuid, 'Référence non retrouvée'
    ) into v_rejected;
    if v_rejected ->> 'payment_status' <> 'rejected' then
        raise exception 'Organizer rejection did not update payment status';
    end if;

    select public.oria_commerce_public_order_create_v1(
        'c3-ticketing-smoke', v_type_id, 1, 'Third Buyer',
        '+24106000777', null, 'airtel_money', repeat('f',64)
    ) into v_order;
    if v_order ->> 'payment_status' <> 'pending_payment' then
        raise exception 'Rejected payment must release inventory for the next buyer';
    end if;

    -- The remaining inventory is now held by Third Buyer and cannot be oversold.
    begin
        perform public.oria_commerce_public_order_create_v1(
            'c3-ticketing-smoke', v_type_id, 1, 'Fourth Buyer',
            '+24106000666', null, 'moov_money', repeat('a',64)
        );
        raise exception using errcode = 'P0001', message = 'Ticket inventory unexpectedly oversold';
    exception when sqlstate '22023' then
        null;
    end;

    -- A read-only member can read the event but cannot check in tickets.
    select public.oria_commerce_issue_invitation_v1(
        v_owner, v_business_id, 'phone', '+24106000102', repeat('e',64), 'reader', 3600
    ) into v_order;
    perform public.oria_commerce_accept_invitation_v1(v_reader, repeat('e',64));

    begin
        perform public.oria_commerce_ticket_checkin_v1(v_reader, v_event_id, v_token);
        raise exception using errcode = 'P0001', message = 'Reader unexpectedly checked in a ticket';
    exception when insufficient_privilege then
        v_denied := true;
    end;
    if not v_denied then
        raise exception 'Reader check-in permission check failed';
    end if;
end;
$ticketing_smoke$;

do $ticketing_acl$
begin
    if has_table_privilege('anon', 'public.oria_commerce_events', 'select')
       or has_table_privilege('authenticated', 'public.oria_commerce_events', 'select')
       or has_table_privilege('service_role', 'public.oria_commerce_events', 'select')
       or has_table_privilege('anon', 'public.oria_commerce_tickets', 'select')
       or has_table_privilege('authenticated', 'public.oria_commerce_tickets', 'select')
       or has_table_privilege('service_role', 'public.oria_commerce_tickets', 'select') then
        raise exception 'Ticketing tables must not grant direct SELECT';
    end if;
    if not has_function_privilege(
        'service_role',
        'public.oria_commerce_ticket_checkin_v1(uuid,uuid,uuid)',
        'EXECUTE'
    ) then
        raise exception 'service_role must execute ticketing RPCs';
    end if;
    if has_function_privilege(
        'anon',
        'public.oria_commerce_ticket_checkin_v1(uuid,uuid,uuid)',
        'EXECUTE'
    ) or has_function_privilege(
        'authenticated',
        'public.oria_commerce_ticket_checkin_v1(uuid,uuid,uuid)',
        'EXECUTE'
    ) then
        raise exception 'Ticketing RPCs must remain private to the backend';
    end if;
    if exists (
        select 1 from pg_class c
        join pg_namespace n on n.oid = c.relnamespace
        where n.nspname = 'public'
          and c.relname in (
              'oria_commerce_events',
              'oria_commerce_ticket_types',
              'oria_commerce_ticket_orders',
              'oria_commerce_tickets'
          )
          and not c.relrowsecurity
    ) then
        raise exception 'RLS must be enabled on all ticketing tables';
    end if;
end;
$ticketing_acl$;

rollback;
