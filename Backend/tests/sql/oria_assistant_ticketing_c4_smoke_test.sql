-- C4 smoke test: Assistant public shop -> shared C3 checkout -> manual payment validation -> private ticket PDF.
-- Runs only in disposable PostgreSQL CI. All rows are rolled back.
begin;

do $assistant_ticketing_c4$
declare
    v_owner uuid := '22222222-2222-4222-8222-222222222411';
    v_assistant uuid := '33333333-3333-4333-8333-333333333411';
    v_conversation uuid := '44444444-4444-4444-8444-444444444411';
    v_request uuid := '66666666-6666-4666-8666-666666666411';
    v_business uuid;
    v_event_id uuid;
    v_ticket_type_id uuid;
    v_order_id uuid;
    v_document_id uuid := '77777777-7777-4777-8777-777777777411';
    v_business_payload jsonb;
    v_event_payload jsonb;
    v_type_payload jsonb;
    v_events jsonb;
    v_created jsonb;
    v_replayed jsonb;
    v_orders jsonb;
    v_documents jsonb;
    v_submitted jsonb;
    v_paid jsonb;
    v_manager_payload jsonb;
    v_context jsonb;
    v_published jsonb;
    v_download jsonb;
    v_token uuid;
    v_denied boolean := false;
    v_token_hash text := repeat('b', 64);
    v_access_hash text := repeat('d', 64);
    v_payload_hash text := repeat('c', 64);
begin
    insert into auth.users (id, email, email_confirmed_at, phone, phone_confirmed_at)
    values (v_owner, 'assistant-ticketing-c4@example.invalid', now(), '+24106000411', now());

    select public.oria_commerce_create_business_v1(
        v_owner, 'ORIA C4 assistant ticketing smoke', null, null, 'events', 'GA', 'XAF', 'Africa/Libreville'
    ) into v_business_payload;
    v_business := (v_business_payload ->> 'id')::uuid;

    insert into public.oria_assistants (
        id, owner_user_id, name, slug, is_public, commerce_business_id
    ) values (
        v_assistant, v_owner, 'Assistant C4 Test', 'assistant-ticketing-c4-smoke', true, v_business
    );

    insert into public.oria_assistant_conversations (
        id, assistant_id, owner_user_id, visitor_token_hash
    ) values (
        v_conversation, v_assistant, v_owner, v_token_hash
    );

    select public.oria_commerce_event_create_v1(
        v_owner, v_business, 'assistant-ticketing-c4-smoke-event', 'ORIA Assistant C4 Test Event',
        'Événement de test du checkout depuis la boutique Assistant', 'Libreville',
        now() + interval '7 days', now() + interval '7 days 4 hours',
        now() - interval '1 day', now() + interval '6 days',
        '+24107000411', '+24106000411', 'Payez sur le numéro choisi puis soumettez votre référence.'
    ) into v_event_payload;
    v_event_id := (v_event_payload ->> 'id')::uuid;

    select public.oria_commerce_ticket_type_create_v1(
        v_owner, v_event_id, 'Entrée standard', 'Accès général', 4000, 5
    ) into v_type_payload;
    v_ticket_type_id := (v_type_payload ->> 'id')::uuid;

    select public.oria_commerce_event_set_status_v1(v_owner, v_event_id, 'published')
      into v_event_payload;

    v_events := public.oria_commerce_assistant_public_events_v1('assistant-ticketing-c4-smoke');
    if jsonb_array_length(v_events) <> 1
       or v_events -> 0 ->> 'slug' <> 'assistant-ticketing-c4-smoke-event' then
        raise exception 'Assistant public shop did not discover its linked business event: %', v_events;
    end if;

    v_created := public.oria_commerce_assistant_ticket_order_create_v1(
        'assistant-ticketing-c4-smoke',
        v_assistant,
        v_conversation,
        v_token_hash,
        v_request,
        v_payload_hash,
        v_ticket_type_id,
        2,
        'Client Assistant Test',
        '+24106000499',
        null,
        'airtel_money',
        v_access_hash
    );
    v_order_id := (v_created -> 'order' ->> 'id')::uuid;
    if v_created -> 'order' ->> 'payment_status' <> 'pending_payment'
       or coalesce((v_created ->> 'replayed')::boolean, true) then
        raise exception 'Assistant ticket checkout did not create a pending C3 order: %', v_created;
    end if;
    if not exists (
        select 1 from public.oria_commerce_ticket_orders o
         where o.id = v_order_id
           and o.source = 'assistant'
           and o.quantity = 2
           and o.total_amount = 8000
    ) then
        raise exception 'Assistant checkout did not use the C3 order engine, amount and source';
    end if;

    v_replayed := public.oria_commerce_assistant_ticket_order_create_v1(
        'assistant-ticketing-c4-smoke',
        v_assistant,
        v_conversation,
        v_token_hash,
        v_request,
        v_payload_hash,
        v_ticket_type_id,
        2,
        'Client Assistant Test',
        '+24106000499',
        null,
        'airtel_money',
        repeat('e', 64)
    );
    if coalesce((v_replayed ->> 'replayed')::boolean, false) is not true
       or (v_replayed -> 'order' ->> 'id')::uuid <> v_order_id then
        raise exception 'Assistant ticket checkout retry created a duplicate order: %', v_replayed;
    end if;

    begin
        perform public.oria_commerce_assistant_ticket_order_create_v1(
            'assistant-ticketing-c4-smoke',
            v_assistant,
            v_conversation,
            v_token_hash,
            v_request,
            repeat('f', 64),
            v_ticket_type_id,
            2,
            'Client Assistant Test',
            '+24106000499',
            null,
            'airtel_money',
            repeat('a', 64)
        );
        raise exception using errcode = 'P0001', message = 'Changed checkout payload was accepted with the same idempotency key';
    exception when sqlstate '55000' then
        null;
    end;

    v_orders := public.oria_commerce_assistant_ticket_orders_list_v1(
        v_assistant, v_conversation, v_token_hash
    );
    if jsonb_array_length(v_orders) <> 1
       or v_orders -> 0 ->> 'order_id' <> v_order_id::text
       or v_orders -> 0 ->> 'payment_status' <> 'pending_payment' then
        raise exception 'Assistant visitor order list did not return the visitor own pending order: %', v_orders;
    end if;

    begin
        perform public.oria_commerce_assistant_ticket_orders_list_v1(
            v_assistant, v_conversation, repeat('a', 64)
        );
        raise exception using errcode = 'P0001', message = 'Different visitor token read another visitor order';
    exception when insufficient_privilege then
        v_denied := true;
    end;
    if not v_denied then
        raise exception 'Assistant ticket order list must be isolated by visitor token';
    end if;

    v_submitted := public.oria_commerce_assistant_ticket_payment_submit_v1(
        v_assistant, v_conversation, v_token_hash,
        v_order_id, 'AIR-C4-REF-123456', '+24106000499'
    );
    if v_submitted -> 'order' ->> 'payment_status' <> 'payment_submitted'
       or v_submitted -> 'order' ->> 'payment_reference' <> 'AIR-C4-REF-123456' then
        raise exception 'Assistant payment reference was not routed to the C3 payment submission RPC: %', v_submitted;
    end if;

    -- A buyer-supplied reference is not proof of payment. The existing C3 merchant RPC
    -- remains the only operation that changes payment_status to paid and emits QR tickets.
    select public.oria_commerce_order_validate_payment_v1(
        v_owner, v_event_id, v_order_id, null, 'Paiement Airtel vérifié par le marchand'
    ) into v_paid;
    if v_paid ->> 'payment_status' <> 'paid'
       or jsonb_array_length(v_paid -> 'tickets') <> 2 then
        raise exception 'C3 merchant validation did not issue one QR ticket per paid quantity: %', v_paid;
    end if;

    v_manager_payload := public.oria_commerce_order_get_v1(v_owner, v_event_id, v_order_id);
    if jsonb_array_length(v_manager_payload -> 'tickets') <> 2 then
        raise exception 'Manager order detail is missing the generated C3 QR tickets';
    end if;

    v_context := public.oria_commerce_assistant_ticket_document_context_v1(
        v_owner, v_event_id, v_order_id
    );
    if v_context ->> 'assistant_id' <> v_assistant::text
       or v_context ->> 'conversation_id' <> v_conversation::text
       or v_context ->> 'business_id' <> v_business::text
       or v_context -> 'document' <> 'null'::jsonb then
        raise exception 'C4 paid-ticket document context is not linked to the original Assistant chat: %', v_context;
    end if;

    v_published := public.oria_commerce_assistant_ticket_document_publish_v1(
        v_owner, v_event_id, v_order_id, v_document_id,
        'Billets — ORIA Assistant C4 Test Event', '06000000_CLI.pdf',
        v_business::text || '/' || v_order_id::text || '/' || v_document_id::text || '.pdf'
    );
    if v_published ->> 'id' <> v_document_id::text
       or v_published ->> 'ticket_order_id' <> v_order_id::text then
        raise exception 'C3 ticket PDF metadata was not published into the Assistant chat: %', v_published;
    end if;

    v_documents := public.oria_commerce_assistant_documents_list_for_visitor_v1(
        v_assistant, v_conversation, v_token_hash
    );
    if jsonb_array_length(v_documents) <> 1
       or v_documents -> 0 ->> 'id' <> v_document_id::text
       or v_documents -> 0 ->> 'ticket_order_id' <> v_order_id::text then
        raise exception 'Visitor-scoped document projection did not return the published ticket: %', v_documents;
    end if;

    v_download := public.oria_commerce_assistant_document_public_get_v1(
        v_assistant, v_conversation, v_document_id, v_token_hash
    );
    if v_download ->> 'id' <> v_document_id::text
       or v_download ->> 'storage_path' is null then
        raise exception 'Visitor could not retrieve their own ticket PDF metadata: %', v_download;
    end if;

    v_orders := public.oria_commerce_assistant_ticket_orders_list_v1(
        v_assistant, v_conversation, v_token_hash
    );
    if jsonb_array_length(v_orders) <> 1
       or v_orders -> 0 -> 'document' ->> 'id' <> v_document_id::text then
        raise exception 'Assistant ticket history did not expose the published PDF attachment: %', v_orders;
    end if;
end;
$assistant_ticketing_c4$;

do $assistant_ticketing_c4_acl$
begin
    if has_table_privilege('anon', 'public.oria_commerce_assistant_ticket_orders', 'select')
       or has_table_privilege('authenticated', 'public.oria_commerce_assistant_ticket_orders', 'select')
       or has_table_privilege('service_role', 'public.oria_commerce_assistant_ticket_orders', 'select') then
        raise exception 'Assistant ticket bridge mapping table must not grant direct SELECT';
    end if;
    if has_function_privilege(
        'anon',
        'public.oria_commerce_assistant_ticket_orders_list_v1(uuid,uuid,text)',
        'EXECUTE'
    ) or has_function_privilege(
        'authenticated',
        'public.oria_commerce_assistant_ticket_orders_list_v1(uuid,uuid,text)',
        'EXECUTE'
    ) then
        raise exception 'Assistant ticket RPCs must remain private to the backend';
    end if;
    if has_function_privilege(
        'anon',
        'public.oria_commerce_assistant_documents_list_for_visitor_v1(uuid,uuid,text)',
        'EXECUTE'
    ) or has_function_privilege(
        'authenticated',
        'public.oria_commerce_assistant_documents_list_for_visitor_v1(uuid,uuid,text)',
        'EXECUTE'
    ) then
        raise exception 'Visitor document listing must remain private to the backend';
    end if;
    if not has_function_privilege(
        'service_role',
        'public.oria_commerce_assistant_ticket_orders_list_v1(uuid,uuid,text)',
        'EXECUTE'
    ) then
        raise exception 'Backend service_role must execute Assistant ticket RPCs';
    end if;
    if not exists (
        select 1 from pg_class c
        join pg_namespace n on n.oid = c.relnamespace
        where n.nspname = 'public'
          and c.relname = 'oria_commerce_assistant_ticket_orders'
          and c.relrowsecurity
    ) then
        raise exception 'RLS must be enabled on the Assistant ticket bridge mapping table';
    end if;
end;
$assistant_ticketing_c4_acl$;

rollback;

select 'ORIA Assistant public ticketing C4 smoke test: PASS' as result;
