-- Isolated SQL smoke test for Assistant -> Commerce customer, manual validation and PDF publication.

do $test$
declare
    v_user uuid := '12121212-1212-4212-8212-121212121212';
    v_business uuid := '11111111-1111-4111-8111-111111111111';
    v_assistant uuid := '33333333-3333-4333-8333-333333333333';
    v_conversation uuid := '44444444-4444-4444-8444-444444444444';
    v_request uuid := '22222222-2222-4222-8222-222222222222';
    v_document uuid := '55555555-5555-4555-8555-555555555555';
    v_first jsonb;
    v_retry jsonb;
    v_list jsonb;
    v_validation jsonb;
    v_published jsonb;
    v_download jsonb;
    v_customer uuid;
begin
    insert into auth.users (id, email)
    values (v_user, 'assistant-commerce-smoke@example.test');

    insert into public.oria_commerce_businesses (
        id, owner_user_id, name, country_code, currency, timezone
    ) values (
        v_business, v_user, 'Entreprise smoke test', 'GA', 'XAF', 'Africa/Libreville'
    );

    insert into public.oria_commerce_members (business_id, user_id, role, status)
    values (v_business, v_user, 'owner', 'active');

    insert into public.oria_assistants (id, owner_user_id, name)
    values (v_assistant, v_user, 'Assistant Smoke Test');

    update public.oria_assistants
       set commerce_business_id = v_business
     where id = v_assistant;

    insert into public.oria_assistant_conversations (
        id, assistant_id, owner_user_id, visitor_token_hash
    ) values (
        v_conversation, v_assistant, v_user, repeat('a', 64)
    );

    insert into public.oria_assistant_requests (
        id, owner_user_id, assistant_id, conversation_id,
        request_type, summary, customer_name, customer_phone,
        customer_email, customer_details, status
    ) values (
        v_request, v_user, v_assistant, v_conversation,
        'Réservation', 'Une réservation de test', 'Client Test', '077123456',
        'client-test@example.test', '{"places":2}'::jsonb, 'new'
    );

    v_first := public.oria_commerce_assistant_request_upsert_v1(
        v_user, v_assistant, v_business, v_request
    );
    if coalesce((v_first->>'linked')::boolean, false) is not true
       or coalesce((v_first->>'already_linked')::boolean, true) is not false then
        raise exception 'Initial Assistant request-to-Commerce link failed: %', v_first;
    end if;

    v_customer := (v_first->'customer'->>'id')::uuid;

    v_retry := public.oria_commerce_assistant_request_upsert_v1(
        v_user, v_assistant, v_business, v_request
    );
    if coalesce((v_retry->>'already_linked')::boolean, false) is not true then
        raise exception 'Assistant request retry created a duplicate CRM customer: %', v_retry;
    end if;

    if (select count(*) from public.oria_commerce_customers where business_id = v_business) <> 1 then
        raise exception 'CRM customer was duplicated on retry';
    end if;
    if (select count(*) from public.oria_commerce_assistant_request_links where request_id = v_request) <> 1 then
        raise exception 'Assistant request link is not unique';
    end if;
    if not exists (
        select 1 from public.oria_commerce_customer_identities
         where business_id = v_business and customer_id = v_customer
           and identity_type = 'phone' and value_normalized = '+24177123456'
    ) then
        raise exception 'Gabon local mobile phone was not normalized to E.164';
    end if;

    v_list := public.oria_commerce_assistant_requests_list_v1(
        v_user, v_business, 'pending', 25, 0, 'Client Test', v_assistant
    );
    if jsonb_array_length(v_list) <> 1
       or v_list->0->>'id' <> v_request::text
       or v_list->0->>'commerce_customer_id' <> v_customer::text then
        raise exception 'Commerce inbox did not project the existing request: %', v_list;
    end if;

    v_validation := public.oria_commerce_assistant_request_validate_v1(
        v_user, v_business, v_request
    );
    if v_validation->>'request_id' <> v_request::text
       or v_validation->>'merchant_validated_at' is null then
        raise exception 'Manual merchant validation failed: %', v_validation;
    end if;

    v_published := public.oria_commerce_assistant_document_publish_v1(
        v_user, v_business, v_request, v_document,
        'ticket', 'Ticket de réservation', 'ticket-reservation.pdf',
        v_business::text || '/' || v_request::text || '/' || v_document::text || '.pdf'
    );
    if v_published->>'id' <> v_document::text
       or v_published->>'request_id' <> v_request::text then
        raise exception 'PDF metadata was not published: %', v_published;
    end if;

    v_download := public.oria_commerce_assistant_document_public_get_v1(
        v_assistant, v_conversation, v_document, repeat('a', 64)
    );
    if v_download->>'id' <> v_document::text
       or v_download->>'storage_path' is null then
        raise exception 'Visitor could not retrieve their own published PDF metadata: %', v_download;
    end if;

    if (select count(*) from public.oria_commerce_assistant_documents
         where id = v_document and status = 'published') <> 1 then
        raise exception 'Published PDF record missing';
    end if;
end;
$test$;

select 'ORIA Assistant public Commerce C1 smoke test: PASS' as result;
