-- ORIA Assistant C6 CRM, conversation memory and human takeover contract.
-- Runs only in isolated CI after C1-C5 migrations.

begin;

do $c6$
declare
    v_owner constant uuid := 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa';
    v_business constant uuid := 'bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb';
    v_assistant constant uuid := 'cccccccc-cccc-4ccc-8ccc-cccccccccccc';
    v_conversation constant uuid := 'dddddddd-dddd-4ddd-8ddd-dddddddddddd';
    v_run constant uuid := 'eeeeeeee-eeee-4eee-8eee-eeeeeeeeeeee';
    v_request constant uuid := 'ffffffff-ffff-4fff-8fff-ffffffffffff';
    v_token constant text := repeat('a', 64);
    v_customer jsonb;
    v_turn jsonb;
    v_context jsonb;
    v_inbox jsonb;
    v_detail jsonb;
    v_owner_message jsonb;
    v_visitor_message jsonb;
    v_request_link jsonb;
    v_subscription jsonb;
    v_notifications jsonb;
    v_finish jsonb;
    v_event_id uuid;
    v_lease_token uuid;
    v_customer_id uuid;
begin
    insert into auth.users (id, email, email_confirmed_at)
    values (v_owner, 'c6-owner@example.test', now());

    insert into public.oria_commerce_businesses (
        id, owner_user_id, name, country_code, currency
    ) values (
        v_business, v_owner, 'Entreprise C6', 'GA', 'XAF'
    );

    insert into public.oria_assistants (
        id, owner_user_id, name, slug, is_public, commerce_business_id
    ) values (
        v_assistant, v_owner, 'Assistant C6', 'assistant-c6', true, v_business
    );

    insert into public.oria_assistant_conversations (
        id, assistant_id, owner_user_id, visitor_token_hash
    ) values (
        v_conversation, v_assistant, v_owner, v_token
    );

    select public.oria_commerce_assistant_visitor_customer_upsert_v1(
        v_owner, v_assistant, v_business, v_conversation, v_token
    ) into v_customer;

    if v_customer->>'success' <> 'true' or v_customer->>'is_provisional' <> 'true' then
        raise exception 'C6 provisional visitor profile creation failed: %', v_customer;
    end if;
    v_customer_id := (v_customer->>'customer_id')::uuid;

    if not exists (
        select 1 from public.oria_assistant_conversations c
         where c.id = v_conversation
           and c.commerce_customer_id = v_customer_id
           and c.commerce_business_id = v_business
    ) then
        raise exception 'C6 conversation was not attached to provisional CRM profile';
    end if;

    insert into public.oria_assistant_runs (
        id, request_id, owner_user_id, assistant_id, conversation_id, status
    ) values (
        v_run, gen_random_uuid(), v_owner, v_assistant, v_conversation, 'completed'
    );

    insert into public.oria_assistant_messages (
        conversation_id, owner_user_id, run_id, role, sender_type, content
    ) values
        (v_conversation, v_owner, v_run, 'user', 'visitor', 'Bonjour, je m''appelle Awa.'),
        (v_conversation, v_owner, v_run, 'assistant', 'assistant', 'Bonjour Awa, comment puis-je vous aider ?');

    select public.oria_commerce_assistant_customer_turn_record_v1(
        v_owner, v_assistant, v_business, v_conversation, v_run, v_token,
        'Awa', 'awa@example.test', '+24101123456',
        'Bonjour, je m''appelle Awa.', 'Bonjour Awa, comment puis-je vous aider ?'
    ) into v_turn;

    if v_turn->>'success' <> 'true' or v_turn->>'display_name' <> 'Awa' then
        raise exception 'C6 customer turn capture failed: %', v_turn;
    end if;

    select public.oria_commerce_assistant_customer_context_get_v1(
        v_owner, v_assistant, v_business, v_conversation, v_token
    ) into v_context;

    if v_context->>'customer_id' <> v_customer_id::text
       or v_context#>>'{attributes,email_candidate}' <> 'awa@example.test'
       or v_context#>>'{attributes,phone_candidate}' <> '+24101123456' then
        raise exception 'C6 customer memory context was not persisted: %', v_context;
    end if;

    select public.oria_commerce_assistant_owner_inbox_list_v1(
        v_owner, v_assistant, 30, 0
    ) into v_inbox;
    if jsonb_array_length(v_inbox->'conversations') <> 1 then
        raise exception 'C6 owner inbox did not list the conversation: %', v_inbox;
    end if;

    select public.oria_commerce_assistant_owner_conversation_get_v1(
        v_owner, v_conversation
    ) into v_detail;
    if jsonb_array_length(v_detail->'messages') <> 2 then
        raise exception 'C6 owner conversation detail did not return the transcript';
    end if;

    if v_detail#>>'{customer_profile,customer,display_name}' <> 'Awa'
       or v_detail#>>'{customer_profile,memory,attributes,email_candidate}' <> 'awa@example.test'
       or jsonb_array_length(v_detail#>'{customer_profile,activities}') < 2 then
        raise exception 'C6 owner conversation detail did not expose the CRM customer profile: %', v_detail;
    end if;

    select public.oria_assistant_visitor_push_subscribe_v1(
        v_assistant, v_conversation, v_token,
        'https://push.example.test/subscription/c6',
        repeat('p', 48), repeat('a', 16)
    ) into v_subscription;
    if v_subscription->>'subscribed' <> 'true' then
        raise exception 'C6 visitor push subscription was not saved';
    end if;

    select public.oria_commerce_assistant_owner_message_send_v1(
        v_owner, v_conversation, 'Votre message est bien reçu, Awa.'
    ) into v_owner_message;
    if v_owner_message->>'human_takeover_active' <> 'true' then
        raise exception 'C6 owner message did not activate human takeover';
    end if;

    select public.oria_commerce_assistant_visitor_message_send_v1(
        v_assistant, v_conversation, v_token, 'Merci, je reste disponible.'
    ) into v_visitor_message;
    if v_visitor_message->>'owner_reply_pending' <> 'true' then
        raise exception 'C6 visitor message during takeover was not retained';
    end if;

    select public.oria_commerce_assistant_owner_takeover_set_v1(
        v_owner, v_conversation, false
    ) into v_turn;
    if v_turn->>'human_takeover_active' <> 'false' then
        raise exception 'C6 owner could not return control to Assistant';
    end if;

    insert into public.oria_assistant_requests (
        id, owner_user_id, assistant_id, conversation_id, request_type,
        summary, customer_name, customer_phone, customer_email, customer_details
    ) values (
        v_request, v_owner, v_assistant, v_conversation, 'Demande commerciale',
        'Demande test liée au profil existant', 'Awa', '+24101123456',
        'awa@example.test', '{}'::jsonb
    );

    select public.oria_commerce_assistant_request_upsert_v2(
        v_owner, v_assistant, v_business, v_request
    ) into v_request_link;

    if v_request_link->>'linked' <> 'true'
       or (v_request_link#>>'{customer,id}')::uuid <> v_customer_id then
        raise exception 'C6 confirmed request did not reuse the provisional CRM customer: %', v_request_link;
    end if;

    if exists (
        select 1 from public.oria_commerce_customer_identities i
         where i.business_id = v_business and i.customer_id = v_customer_id
           and i.identity_type in ('email', 'phone')
    ) then
        raise exception 'C6 stored an unverified contact candidate as an identity';
    end if;

    select public.oria_assistant_customer_notifications_claim_v1(20) into v_notifications;
    if jsonb_array_length(v_notifications->'events') < 3 then
        raise exception 'C6 did not enqueue customer identification and conversation notifications: %', v_notifications;
    end if;

    v_event_id := (v_notifications->'events'->0->>'id')::uuid;
    v_lease_token := (v_notifications->'events'->0->>'lease_token')::uuid;
    select public.oria_assistant_customer_notifications_finish_v1(
        v_event_id, v_lease_token, 'sent', null, null
    ) into v_finish;
    if v_finish->>'success' <> 'true' then
        raise exception 'C6 customer notification lease could not be finalized';
    end if;
end;
$c6$;

rollback;
