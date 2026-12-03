-- ORIA Assistant C8 email OTP recovery and conversation-history smoke test.
-- Runs after the C1-C7 fixtures and migrations in isolated CI PostgreSQL.

begin;

do $c8$
declare
    v_owner constant uuid := 'a8a8a8a8-a8a8-48a8-88a8-a8a8a8a8a8a8';
    v_assistant constant uuid := 'c8c8c8c8-c8c8-48c8-88c8-c8c8c8c8c8c8';
    v_email_old_conversation constant uuid := 'd8d8d8d8-d8d8-48d8-88d8-d8d8d8d8d801';
    v_email_new_conversation constant uuid := 'd8d8d8d8-d8d8-48d8-88d8-d8d8d8d8d802';
    v_code_old_conversation constant uuid := 'd8d8d8d8-d8d8-48d8-88d8-d8d8d8d8d803';
    v_code_new_conversation constant uuid := 'd8d8d8d8-d8d8-48d8-88d8-d8d8d8d8d804';
    v_email_old_hash constant text := repeat('a', 64);
    v_email_new_hash constant text := repeat('b', 64);
    v_code_old_hash constant text := repeat('c', 64);
    v_code_new_hash constant text := repeat('d', 64);
    v_email_hash constant text := repeat('e', 64);
    v_bad_email_hash constant text := repeat('f', 64);
    v_known_code_hash constant text := repeat('1', 64);
    v_business_id uuid;
    v_ticket_event_id uuid := 'e8e8e8e8-e8e8-48e8-88e8-e8e8e8e8e801';
    v_ticket_type_id uuid := 'e8e8e8e8-e8e8-48e8-88e8-e8e8e8e8e802';
    v_ticket_order_id uuid := 'e8e8e8e8-e8e8-48e8-88e8-e8e8e8e8e803';
    v_email_customer_id uuid;
    v_email_new_customer_id uuid;
    v_code_customer_id uuid;
    v_code_new_customer_id uuid;
    v_profile jsonb;
    v_prepare jsonb;
    v_verify jsonb;
    v_known_challenge jsonb;
    v_email_challenge_id uuid;
    v_known_challenge_id uuid;
    v_attempt integer;
begin
    insert into auth.users (id, email, email_confirmed_at)
    values (v_owner, 'c8-owner@example.test', now());

    select (public.oria_commerce_create_business_v1(
        v_owner, 'ORIA C8 SQL smoke', null, null, 'retail', 'GA', 'XAF', 'Africa/Libreville'
    )->>'id')::uuid into v_business_id;

    insert into public.oria_assistants (
        id, owner_user_id, name, slug, is_public, commerce_business_id
    ) values (
        v_assistant, v_owner, 'Assistant C8', 'assistant-c8', true, v_business_id
    );

    -- Historical email-backed visitor and its CRM email candidate.
    insert into public.oria_assistant_conversations (
        id, assistant_id, owner_user_id, visitor_token_hash
    ) values (
        v_email_old_conversation, v_assistant, v_owner, v_email_old_hash
    );
    select public.oria_commerce_assistant_visitor_customer_upsert_v1(
        v_owner, v_assistant, v_business_id, v_email_old_conversation, v_email_old_hash
    ) into v_profile;
    v_email_customer_id := (v_profile->>'customer_id')::uuid;

    update public.oria_commerce_customers
       set display_name = 'C8 Email Customer'
     where id = v_email_customer_id and business_id = v_business_id;
    update public.oria_commerce_assistant_customer_memory
       set attributes = coalesce(attributes, '{}'::jsonb)
                        || jsonb_build_object('email_candidate', 'client-c8@example.test')
     where business_id = v_business_id
       and assistant_id = v_assistant
       and customer_id = v_email_customer_id;

    -- Seed a published ticket order owned by the old conversation token. It
    -- must remain readable from the recovered browser after the handover.
    insert into public.oria_commerce_events (
        id, business_id, slug, title, venue, starts_at, timezone, currency,
        status, published_at, created_by_user_id
    ) values (
        v_ticket_event_id, v_business_id, 'c8-recovery-smoke-event',
        'C8 Recovery Event', 'Libreville', '2030-01-01T18:00:00Z',
        'Africa/Libreville', 'XAF', 'published', now(), v_owner
    );

    insert into public.oria_commerce_ticket_types (
        id, event_id, business_id, name, unit_price, quantity_total
    ) values (
        v_ticket_type_id, v_ticket_event_id, v_business_id,
        'Entrée C8', 1000, 20
    );

    insert into public.oria_commerce_ticket_orders (
        id, business_id, event_id, ticket_type_id, customer_id, reference,
        buyer_name, buyer_phone, quantity, unit_price, total_amount, currency,
        payment_method, payment_status, source, created_by_user_id
    ) values (
        v_ticket_order_id, v_business_id, v_ticket_event_id, v_ticket_type_id,
        v_email_customer_id, 'C8-RECOVERY-01', 'C8 Email Customer', '+24106000001',
        1, 1000, 1000, 'XAF', 'airtel_money', 'paid', 'assistant', v_owner
    );

    insert into public.oria_commerce_assistant_ticket_orders (
        assistant_id, conversation_id, business_id, event_id, order_id,
        request_id, visitor_token_sha256, payload_sha256
    ) values (
        v_assistant, v_email_old_conversation, v_business_id, v_ticket_event_id,
        v_ticket_order_id, 'c8c8c8c8-c8c8-48c8-88c8-c8c8c8c8c8c1',
        v_email_old_hash, repeat('9', 64)
    );

    perform public.oria_assistant_visitor_push_subscribe_v1(
        v_assistant, v_email_old_conversation, v_email_old_hash,
        'https://push.example.test/c8-email-recovery',
        repeat('p', 48), repeat('a', 16)
    );

    insert into public.oria_assistant_customer_notification_outbox (
        recipient_type, owner_user_id, assistant_id, conversation_id,
        visitor_token_sha256, event_type, title, body, url, tag, dedupe_key
    ) values (
        'visitor', null, v_assistant, v_email_old_conversation, v_email_old_hash,
        'document_ready', 'Document prêt', 'Votre document est prêt',
        '/assistant/conversation', 'c8-document-ready', 'c8-email-recovery-document-ready'
    );

    -- New browser has a different provisional customer until OTP recovery succeeds.
    insert into public.oria_assistant_conversations (
        id, assistant_id, owner_user_id, visitor_token_hash
    ) values (
        v_email_new_conversation, v_assistant, v_owner, v_email_new_hash
    );
    select public.oria_commerce_assistant_visitor_customer_upsert_v1(
        v_owner, v_assistant, v_business_id, v_email_new_conversation, v_email_new_hash
    ) into v_profile;
    v_email_new_customer_id := (v_profile->>'customer_id')::uuid;
    if v_email_new_customer_id = v_email_customer_id then
        raise exception 'C8 new email-recovery session unexpectedly started as the historical customer';
    end if;

    -- A non-matching address must not reveal whether a profile exists.
    select public.oria_commerce_assistant_identity_email_recovery_prepare_v1(
        v_assistant, v_email_new_conversation, v_email_new_hash,
        'not-known@example.test', v_bad_email_hash
    ) into v_prepare;
    if v_prepare->>'success' <> 'true' or v_prepare->>'challenge_id' is not null then
        raise exception 'C8 non-matching address did not produce the generic no-challenge response';
    end if;

    select public.oria_commerce_assistant_identity_email_recovery_prepare_v1(
        v_assistant, v_email_new_conversation, v_email_new_hash,
        'CLIENT-C8@example.test', v_email_hash
    ) into v_prepare;
    v_email_challenge_id := (v_prepare->>'challenge_id')::uuid;
    if v_prepare->>'target_email' <> 'client-c8@example.test'
       or v_prepare->>'success' <> 'true' then
        raise exception 'C8 candidate email did not create a challenge';
    end if;

    -- Failed OTPs are committed and counted without raising/rolling back.
    select public.oria_commerce_assistant_identity_email_recovery_verify_v1(
        v_assistant, v_email_new_conversation, v_email_new_hash,
        v_email_challenge_id, v_bad_email_hash
    ) into v_verify;
    if v_verify->>'success' <> 'false' then
        raise exception 'C8 wrong email OTP was unexpectedly accepted';
    end if;
    select attempts into v_attempt
      from public.oria_commerce_assistant_identity_email_challenges
     where id = v_email_challenge_id;
    if v_attempt <> 1 then
        raise exception 'C8 failed email OTP counter did not persist: %', v_attempt;
    end if;

    select public.oria_commerce_assistant_identity_email_recovery_verify_v1(
        v_assistant, v_email_new_conversation, v_email_new_hash,
        v_email_challenge_id, v_email_hash
    ) into v_verify;
    if v_verify->>'success' <> 'true'
       or v_verify->>'customer_id' <> v_email_customer_id::text
       or (v_verify->>'conversation_count')::integer <> 2 then
        raise exception 'C8 email OTP did not recover customer and both conversations: %', v_verify;
    end if;

    if not exists (
        select 1 from public.oria_commerce_customer_identities i
         where i.business_id = v_business_id
           and i.customer_id = v_email_customer_id
           and i.identity_type = 'email'
           and i.value_normalized = 'client-c8@example.test'
           and i.verified_at is not null
    ) then
        raise exception 'C8 email OTP did not promote the email identity to verified';
    end if;

    if not exists (
        select 1 from public.oria_assistant_conversations c
         where c.id = v_email_old_conversation
           and c.visitor_token_hash = v_email_new_hash
           and c.commerce_customer_id = v_email_customer_id
    ) or not exists (
        select 1 from public.oria_assistant_conversations c
         where c.id = v_email_new_conversation
           and c.visitor_token_hash = v_email_new_hash
           and c.commerce_customer_id = v_email_customer_id
    ) then
        raise exception 'C8 did not transfer all historical conversations to the recovered visitor token';
    end if;

    if exists (
        select 1 from public.oria_commerce_assistant_customer_sessions s
         where s.business_id = v_business_id
           and s.assistant_id = v_assistant
           and s.customer_id = v_email_customer_id
           and s.visitor_token_sha256 <> v_email_new_hash
    ) then
        raise exception 'C8 did not revoke the old browser session after email recovery';
    end if;

    if not exists (
        select 1 from public.oria_commerce_assistant_customer_sessions s
         where s.business_id = v_business_id
           and s.assistant_id = v_assistant
           and s.customer_id = v_email_customer_id
           and s.visitor_token_sha256 = v_email_new_hash
           and s.identity_recovery_method = 'email_otp'
           and s.identity_recovered_at is not null
    ) then
        raise exception 'C8 recovered session metadata was not persisted';
    end if;

    if not exists (
        select 1 from public.oria_commerce_assistant_ticket_orders t
         where t.order_id = v_ticket_order_id
           and t.conversation_id = v_email_old_conversation
           and t.visitor_token_sha256 = v_email_new_hash
    ) then
        raise exception 'C8 historical ticket order was not transferred to the recovered visitor token';
    end if;

    if not exists (
        select 1 from public.oria_assistant_visitor_push_subscriptions s
         where s.assistant_id = v_assistant
           and s.conversation_id = v_email_old_conversation
           and s.visitor_token_sha256 = v_email_new_hash
    ) then
        raise exception 'C8 visitor push subscription was not transferred to the recovered visitor token';
    end if;

    if not exists (
        select 1 from public.oria_assistant_customer_notification_outbox n
         where n.dedupe_key = 'c8-email-recovery-document-ready'
           and n.status = 'pending'
           and n.visitor_token_sha256 = v_email_new_hash
    ) then
        raise exception 'C8 pending visitor notification was not transferred to the recovered visitor token';
    end if;

    -- The C7 known-device flow now performs the same history transfer.
    insert into public.oria_assistant_conversations (
        id, assistant_id, owner_user_id, visitor_token_hash
    ) values (
        v_code_old_conversation, v_assistant, v_owner, v_code_old_hash
    );
    select public.oria_commerce_assistant_visitor_customer_upsert_v1(
        v_owner, v_assistant, v_business_id, v_code_old_conversation, v_code_old_hash
    ) into v_profile;
    v_code_customer_id := (v_profile->>'customer_id')::uuid;
    update public.oria_commerce_customers
       set display_name = 'C8 Known Device Customer'
     where id = v_code_customer_id and business_id = v_business_id;

    insert into public.oria_assistant_conversations (
        id, assistant_id, owner_user_id, visitor_token_hash
    ) values (
        v_code_new_conversation, v_assistant, v_owner, v_code_new_hash
    );
    select public.oria_commerce_assistant_visitor_customer_upsert_v1(
        v_owner, v_assistant, v_business_id, v_code_new_conversation, v_code_new_hash
    ) into v_profile;
    v_code_new_customer_id := (v_profile->>'customer_id')::uuid;

    select public.oria_commerce_assistant_identity_recovery_create_v1(
        v_assistant, v_code_old_conversation, v_code_old_hash, v_known_code_hash
    ) into v_known_challenge;
    v_known_challenge_id := (v_known_challenge->>'challenge_id')::uuid;

    select public.oria_commerce_assistant_identity_recovery_verify_v1(
        v_assistant, v_code_new_conversation, v_code_new_hash,
        v_known_challenge_id, v_known_code_hash
    ) into v_verify;
    if v_verify->>'success' <> 'true'
       or v_verify->>'customer_id' <> v_code_customer_id::text then
        raise exception 'C8 known-device recovery failed to restore conversation history: %', v_verify;
    end if;

    if not exists (
        select 1 from public.oria_assistant_conversations c
         where c.id = v_code_old_conversation
           and c.visitor_token_hash = v_code_new_hash
           and c.commerce_customer_id = v_code_customer_id
    ) then
        raise exception 'C8 known-device recovery did not transfer the previous conversation';
    end if;

    if exists (
        select 1 from public.oria_commerce_assistant_identity_email_challenges ch
         where ch.id = v_email_challenge_id
           and char_length(ch.code_hmac_sha256) <> 64
    ) then
        raise exception 'C8 challenge does not store a fixed-length HMAC digest';
    end if;
end;
$c8$;

rollback;
