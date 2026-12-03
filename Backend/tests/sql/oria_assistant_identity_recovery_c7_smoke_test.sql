-- ORIA Assistant C7 identity recovery smoke test.
-- Runs after C1-C6 fixtures/migrations in disposable CI PostgreSQL only.

begin;

do $c7$
declare
    v_owner constant uuid := 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaa c7'::uuid;
    v_assistant constant uuid := 'cccccccc-cccc-4ccc-8ccc-ccccccccccc7';
    v_source_conversation constant uuid := 'dddddddd-dddd-4ddd-8ddd-dddddddd c701'::uuid;
    v_new_conversation constant uuid := 'dddddddd-dddd-4ddd-8ddd-dddddddd c702'::uuid;
    v_source_hash constant text := repeat('a', 64);
    v_new_hash constant text := repeat('b', 64);
    v_correct_hash constant text := repeat('c', 64);
    v_wrong_hash constant text := repeat('d', 64);
    v_locked_hash constant text := repeat('e', 64);
    v_business_id uuid;
    v_customer_id uuid;
    v_new_customer_id uuid;
    v_profile jsonb;
    v_new_profile jsonb;
    v_challenge jsonb;
    v_verified jsonb;
    v_locked_challenge jsonb;
    v_challenge_id uuid;
    v_locked_challenge_id uuid;
    v_attempt integer;
begin
    insert into auth.users (id, email, email_confirmed_at)
    values (v_owner, 'c7-owner@example.test', now());

    select (public.oria_commerce_create_business_v1(
        v_owner, 'ORIA C7 SQL smoke', null, null, 'retail', 'GA', 'XAF', 'Africa/Libreville'
    )->>'id')::uuid into v_business_id;

    insert into public.oria_assistants (
        id, owner_user_id, name, slug, is_public, commerce_business_id
    ) values (
        v_assistant, v_owner, 'Assistant C7', 'assistant-c7', true, v_business_id
    );

    insert into public.oria_assistant_conversations (
        id, assistant_id, owner_user_id, visitor_token_hash
    ) values (
        v_source_conversation, v_assistant, v_owner, v_source_hash
    );

    select public.oria_commerce_assistant_visitor_customer_upsert_v1(
        v_owner, v_assistant, v_business_id, v_source_conversation, v_source_hash
    ) into v_profile;
    v_customer_id := (v_profile->>'customer_id')::uuid;
    update public.oria_commerce_customers
       set display_name = 'C7 Recovery Customer'
     where id = v_customer_id and business_id = v_business_id;

    select public.oria_commerce_assistant_identity_recovery_create_v1(
        v_assistant, v_source_conversation, v_source_hash, v_correct_hash
    ) into v_challenge;
    v_challenge_id := (v_challenge->>'challenge_id')::uuid;

    if v_challenge->>'customer_id' <> v_customer_id::text then
        raise exception 'C7 create did not bind to expected customer';
    end if;

    -- A new device begins with its own provisional profile, not the old customer's ID.
    insert into public.oria_assistant_conversations (
        id, assistant_id, owner_user_id, visitor_token_hash
    ) values (
        v_new_conversation, v_assistant, v_owner, v_new_hash
    );

    select public.oria_commerce_assistant_visitor_customer_upsert_v1(
        v_owner, v_assistant, v_business_id, v_new_conversation, v_new_hash
    ) into v_new_profile;
    v_new_customer_id := (v_new_profile->>'customer_id')::uuid;

    if v_new_customer_id = v_customer_id then
        raise exception 'C7 new device unexpectedly started with the existing customer identity';
    end if;

    -- A failed attempt must commit. An exception here would roll the counter update back.
    select public.oria_commerce_assistant_identity_recovery_verify_v1(
        v_assistant, v_new_conversation, v_new_hash, v_challenge_id, v_wrong_hash
    ) into v_verified;
    if v_verified->>'success' <> 'false' then
        raise exception 'C7 wrong code was not rejected';
    end if;

    select attempts into v_attempt
      from public.oria_commerce_assistant_identity_recovery_challenges
     where id = v_challenge_id;
    if v_attempt <> 1 then
        raise exception 'C7 failed attempt counter did not persist: %', v_attempt;
    end if;

    select public.oria_commerce_assistant_identity_recovery_verify_v1(
        v_assistant, v_new_conversation, v_new_hash, v_challenge_id, v_correct_hash
    ) into v_verified;

    if v_verified->>'success' <> 'true'
       or v_verified->>'customer_id' <> v_customer_id::text then
        raise exception 'C7 verify did not recover expected customer: %', v_verified;
    end if;

    if not exists (
        select 1 from public.oria_commerce_assistant_customer_sessions
         where assistant_id = v_assistant
           and visitor_token_sha256 = v_new_hash
           and customer_id = v_customer_id
           and identity_recovery_method = 'known_device_code'
           and identity_recovered_at is not null
    ) then
        raise exception 'C7 new session was not marked as recovered';
    end if;

    if not exists (
        select 1 from public.oria_assistant_conversations
         where id = v_new_conversation
           and commerce_customer_id = v_customer_id
           and commerce_business_id = v_business_id
    ) then
        raise exception 'C7 new conversation was not attached to the recovered profile';
    end if;

    -- A consumed challenge cannot be replayed.
    begin
        perform public.oria_commerce_assistant_identity_recovery_verify_v1(
            v_assistant, v_new_conversation, v_new_hash, v_challenge_id, v_correct_hash
        );
        raise exception 'C7 challenge was reusable';
    exception when others then
        if sqlerrm <> 'Recovery verification failed' then raise; end if;
    end;

    -- A separate challenge reaches five committed failures and is then consumed.
    select public.oria_commerce_assistant_identity_recovery_create_v1(
        v_assistant, v_source_conversation, v_source_hash, v_locked_hash
    ) into v_locked_challenge;
    v_locked_challenge_id := (v_locked_challenge->>'challenge_id')::uuid;

    for i in 1..5 loop
        select public.oria_commerce_assistant_identity_recovery_verify_v1(
            v_assistant, v_new_conversation, v_new_hash, v_locked_challenge_id, v_wrong_hash
        ) into v_verified;
        if v_verified->>'success' <> 'false' then
            raise exception 'C7 invalid code attempt % was unexpectedly accepted', i;
        end if;
    end loop;

    if not exists (
        select 1 from public.oria_commerce_assistant_identity_recovery_challenges
         where id = v_locked_challenge_id
           and attempts = 5
           and consumed_at is not null
    ) then
        raise exception 'C7 challenge was not consumed after five failed attempts';
    end if;

    begin
        perform public.oria_commerce_assistant_identity_recovery_verify_v1(
            v_assistant, v_new_conversation, v_new_hash, v_locked_challenge_id, v_locked_hash
        );
        raise exception 'C7 exhausted challenge was reusable';
    exception when others then
        if sqlerrm <> 'Recovery verification failed' then raise; end if;
    end;
end;
$c7$;

rollback;
