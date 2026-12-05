-- ORIA Activité phases 6 and 7 workflow/catalogue contract.
-- Runs after C1-C13 migrations against isolated PostgreSQL; all fixtures roll back.

create extension if not exists pgcrypto;

begin;

do $phase67$
declare
    v_owner constant uuid := 'a1000000-0000-4000-8000-000000000001';
    v_admin constant uuid := 'a1000000-0000-4000-8000-000000000002';
    v_reader constant uuid := 'a1000000-0000-4000-8000-000000000003';
    v_business uuid;
    v_assistant constant uuid := 'a2000000-0000-4000-8000-000000000001';
    v_conversation constant uuid := 'a3000000-0000-4000-8000-000000000001';
    v_request constant uuid := 'a4000000-0000-4000-8000-000000000001';
    v_rejected_request constant uuid := 'a5000000-0000-4000-8000-000000000001';
    v_reader_request constant uuid := 'a6000000-0000-4000-8000-000000000001';
    v_request_draft constant uuid := 'a7000000-0000-4000-8000-000000000001';
    v_rejected_draft constant uuid := 'a7000000-0000-4000-8000-000000000002';
    v_reader_draft constant uuid := 'a7000000-0000-4000-8000-000000000003';
    v_visitor_token constant text := 'oria-phase67-visitor-token-0123456789';
    v_visitor_hash text;
    v_result jsonb;
    v_customer jsonb;
    v_request_link jsonb;
    v_workflow jsonb;
    v_events integer;
    v_catalog_id uuid := 'a8000000-0000-4000-8000-000000000001';
begin
    v_visitor_hash := encode(digest(v_visitor_token, 'sha256'), 'hex');

    insert into auth.users (id, email, email_confirmed_at)
    values
        (v_owner, 'phase67-owner@example.test', now()),
        (v_admin, 'phase67-admin@example.test', now()),
        (v_reader, 'phase67-reader@example.test', now());

    select public.oria_commerce_create_business_v1(
        v_owner, 'Activité phases 6 et 7', null, 'Activité de test',
        'services', 'GA', 'XAF', 'Africa/Libreville'
    ) into v_result;
    v_business := (v_result ->> 'id')::uuid;

    insert into public.oria_commerce_members (business_id, user_id, role, status)
    values
        (v_business, v_admin, 'admin', 'active'),
        (v_business, v_reader, 'reader', 'active');

    insert into public.oria_assistants (
        id, owner_user_id, name, slug, is_public, commerce_business_id
    ) values (
        v_assistant, v_owner, 'Assistant phases 6 et 7', 'assistant-phase67-smoke-20261205', true, v_business
    );

    insert into public.oria_assistant_conversations (
        id, assistant_id, owner_user_id, visitor_token_hash
    ) values (
        v_conversation, v_assistant, v_owner, v_visitor_hash
    );

    select public.oria_commerce_assistant_visitor_customer_upsert_v1(
        v_owner, v_assistant, v_business, v_conversation, v_visitor_hash
    ) into v_customer;
    if v_customer->>'success' <> 'true' then
        raise exception 'Phase 6 CRM visitor profile could not be created: %', v_customer;
    end if;

    insert into public.oria_assistant_requests (
        id, draft_id, owner_user_id, assistant_id, assistant_name, conversation_id,
        request_type, summary, customer_name, customer_phone, customer_email,
        customer_details, customer_consent_at
    ) values (
        v_request, v_request_draft, v_owner, v_assistant, 'Assistant phases 6 et 7',
        v_conversation, 'Location automobile',
        'Demande de location Toyota Corolla pour trois jours',
        'Awa', '+24106000000', 'awa@example.test',
        '{"vehicle":"Toyota Corolla","days":3}'::jsonb, now()
    );

    if not exists (
        select 1 from public.oria_commerce_assistant_request_workflows w
         where w.request_id = v_request and w.workflow_status = 'new'
    ) then
        raise exception 'Phase 6 request insert did not initialize a new workflow';
    end if;

    select public.oria_commerce_assistant_request_upsert_v2(
        v_owner, v_assistant, v_business, v_request
    ) into v_request_link;
    if v_request_link->>'linked' <> 'true' then
        raise exception 'Phase 6 confirmed request did not link to the existing CRM profile: %', v_request_link;
    end if;

    select public.oria_commerce_assistant_request_workflow_update_v1(
        v_admin, v_request, 'in_verification', null, null, null, null, null, null, false
    ) into v_result;
    if v_result#>>'{workflow,workflow_status}' <> 'in_verification' then
        raise exception 'Phase 6 request did not enter verification: %', v_result;
    end if;

    select public.oria_commerce_assistant_request_workflow_update_v1(
        v_admin, v_request, 'accepted', null, null, 120000, 'XAF',
        'Airtel Money : +24106000000. Référence à transmettre après le transfert.',
        now() + interval '1 day', false
    ) into v_result;
    if v_result#>>'{workflow,workflow_status}' <> 'accepted'
       or v_result#>>'{workflow,payment_amount}' <> '120000' then
        raise exception 'Phase 6 owner acceptance or payment instructions failed: %', v_result;
    end if;

    select public.oria_commerce_assistant_request_visitor_payment_v1(
        v_assistant, v_conversation, v_visitor_hash, v_request,
        'airtel_money', 'TX-PHASE67-001', 'Awa Mba', '+24106000000'
    ) into v_result;
    if v_result#>>'{workflow,workflow_status}' <> 'payment_pending' then
        raise exception 'Phase 6 payment declaration was not retained as pending: %', v_result;
    end if;

    if exists (
        select 1 from public.oria_commerce_assistant_request_workflows w
         where w.request_id = v_request and w.workflow_status = 'paid'
    ) then
        raise exception 'Phase 6 visitor payment declaration was incorrectly marked paid';
    end if;

    select public.oria_commerce_assistant_request_workflow_update_v1(
        v_admin, v_request, 'paid', null, null, null, null, null, null, true
    ) into v_result;
    if v_result#>>'{workflow,workflow_status}' <> 'paid'
       or (v_result#>>'{workflow,payment_confirmed_by_user_id}')::uuid <> v_admin then
        raise exception 'Phase 6 owner could not confirm a verified payment: %', v_result;
    end if;

    select count(*) into v_events
      from public.oria_commerce_assistant_request_events e
     where e.request_id = v_request;
    if v_events <> 5 then
        raise exception 'Phase 6 expected five immutable workflow events, found %', v_events;
    end if;

    if exists (
        select 1 from public.oria_commerce_assistant_request_events e
         where e.request_id = v_request
           and e.event_type = 'accepted'
           and e.previous_status <> 'in_verification'
    ) then
        raise exception 'Phase 6 request audit did not preserve the previous workflow status';
    end if;

    insert into public.oria_assistant_requests (
        id, draft_id, owner_user_id, assistant_id, assistant_name, conversation_id,
        request_type, summary, customer_name, customer_phone, customer_details, customer_consent_at
    ) values (
        v_rejected_request, v_rejected_draft, v_owner, v_assistant, 'Assistant phases 6 et 7',
        v_conversation, 'Prestation',
        'Demande de prestation à refuser', 'Awa', '+24106000000', '{}'::jsonb, now()
    );

    select public.oria_commerce_assistant_request_workflow_update_v1(
        v_owner, v_rejected_request, 'rejected', null, 'Aucun créneau disponible pour cette date.',
        null, null, null, null, false
    ) into v_result;
    if v_result#>>'{workflow,workflow_status}' <> 'rejected'
       or v_result#>>'{workflow,rejection_reason}' not like 'Aucun créneau%' then
        raise exception 'Phase 6 owner rejection path failed: %', v_result;
    end if;

    insert into public.oria_assistant_requests (
        id, draft_id, owner_user_id, assistant_id, assistant_name, conversation_id,
        request_type, summary, customer_name, customer_phone, customer_details, customer_consent_at
    ) values (
        v_reader_request, v_reader_draft, v_owner, v_assistant, 'Assistant phases 6 et 7',
        v_conversation, 'Prestation',
        'Demande à protéger contre le rôle reader', 'Awa', '+24106000000', '{}'::jsonb, now()
    );

    begin
        perform public.oria_commerce_assistant_request_workflow_update_v1(
            v_reader, v_reader_request, 'in_verification', null, null, null, null, null, null, false
        );
        raise exception using errcode = 'P0001', message = 'Reader unexpectedly edited an Assistant request';
    exception when insufficient_privilege then
        null;
    end;

    insert into public.oria_commerce_catalog_items (
        id, business_id, item_type, name, description, category,
        price_mode, price_amount, currency, price_unit,
        availability_status, quantity_available, conditions,
        attributes, is_published, created_by_user_id
    ) values (
        v_catalog_id, v_business, 'product', 'Toyota Corolla',
        'Berline climatisée, boîte automatique.', 'Location automobile',
        'fixed', 40000, 'XAF', 'jour',
        'available', 2, 'Caution et permis requis.',
        '{"transmission":"automatique","air_conditioning":true}'::jsonb,
        true, v_owner
    );

    if not exists (
        select 1 from public.oria_commerce_catalog_items i
         where i.id = v_catalog_id
           and i.business_id = v_business
           and i.is_published
           and i.archived_at is null
           and i.price_amount = 40000
           and i.currency = 'XAF'
    ) then
        raise exception 'Phase 7 published activity catalog item was not stored';
    end if;

    if not exists (
        select 1 from storage.buckets b
         where b.id = 'oria-commerce-catalog-media'
           and b.public is true
           and b.file_size_limit = 5242880
    ) then
        raise exception 'Phase 7 public catalog image bucket is missing or misconfigured';
    end if;

    if not (
        select c.relrowsecurity
          from pg_class c
         where c.oid = 'public.oria_commerce_catalog_items'::regclass
    ) then
        raise exception 'Phase 7 catalog table must enforce row-level security';
    end if;

    if has_table_privilege('anon', 'public.oria_commerce_catalog_items', 'SELECT')
       or has_table_privilege('authenticated', 'public.oria_commerce_catalog_items', 'SELECT')
       or not has_table_privilege('service_role', 'public.oria_commerce_catalog_items', 'SELECT') then
        raise exception 'Phase 7 catalog table grants are not restricted to the server role';
    end if;

    if jsonb_array_length(public.oria_commerce_assistant_requests_list_v1(
        v_admin, v_business, 'paid', 25, 0, null, v_assistant
    )) <> 1 then
        raise exception 'Phase 6 activity request inbox cannot filter confirmed payments';
    end if;
end;
$phase67$;

rollback;
