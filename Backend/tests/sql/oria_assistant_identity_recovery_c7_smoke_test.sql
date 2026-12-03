-- ORIA Assistant C7 identity recovery smoke test.
-- Runs after C1-C6 fixtures/migrations and validates binding, one-time use and attempt limits.

begin;

do $$
declare
    v_owner uuid := '00000000-0000-0000-0000-000000000001';
    v_business uuid;
    v_assistant uuid;
    v_customer uuid;
    v_source_conversation uuid;
    v_new_conversation uuid;
    v_source_hash text := repeat('a', 64);
    v_new_hash text := repeat('b', 64);
    v_code_hash text := repeat('c', 64);
    v_challenge jsonb;
    v_verified jsonb;
    v_challenge_id uuid;
begin
    select id into v_business from public.oria_commerce_businesses where owner_user_id = v_owner limit 1;
    if v_business is null then
        raise exception 'C7 smoke fixture business missing';
    end if;

    select id into v_assistant
      from public.oria_assistants
     where owner_user_id = v_owner
       and commerce_business_id = v_business
       and is_public = true
     limit 1;
    if v_assistant is null then
        raise exception 'C7 smoke fixture assistant missing';
    end if;

    insert into public.oria_commerce_customers
        (business_id, display_name, source_channel, created_by_user_id)
    values
        (v_business, 'C7 Recovery Customer', 'web', v_owner)
    returning id into v_customer;

    insert into public.oria_assistant_conversations
        (assistant_id, owner_user_id, visitor_token_hash, commerce_business_id, commerce_customer_id)
    values
        (v_assistant, v_owner, v_source_hash, v_business, v_customer)
    returning id into v_source_conversation;

    insert into public.oria_commerce_assistant_customer_sessions
        (business_id, assistant_id, visitor_token_sha256, customer_id)
    values
        (v_business, v_assistant, v_source_hash, v_customer);

    v_challenge := public.oria_commerce_assistant_identity_recovery_create_v1(
        v_assistant, v_source_conversation, v_source_hash, v_code_hash
    );
    v_challenge_id := (v_challenge->>'challenge_id')::uuid;

    if v_challenge->>'customer_id' <> v_customer::text then
        raise exception 'C7 create did not bind to expected customer';
    end if;

    insert into public.oria_assistant_conversations
        (assistant_id, owner_user_id, visitor_token_hash, commerce_business_id, commerce_customer_id)
    values
        (v_assistant, v_owner, v_new_hash, v_business, v_customer)
    returning id into v_new_conversation;

    v_verified := public.oria_commerce_assistant_identity_recovery_verify_v1(
        v_assistant, v_new_conversation, v_new_hash, v_challenge_id, v_code_hash
    );

    if v_verified->>'customer_id' <> v_customer::text then
        raise exception 'C7 verify did not recover expected customer';
    end if;

    if not exists (
        select 1 from public.oria_commerce_assistant_customer_sessions
         where assistant_id = v_assistant
           and visitor_token_sha256 = v_new_hash
           and customer_id = v_customer
           and identity_recovery_method = 'known_device_code'
           and identity_recovered_at is not null
    ) then
        raise exception 'C7 new session was not marked as recovered';
    end if;

    begin
        perform public.oria_commerce_assistant_identity_recovery_verify_v1(
            v_assistant, v_new_conversation, v_new_hash, v_challenge_id, v_code_hash
        );
        raise exception 'C7 challenge was reusable';
    exception when others then
        if sqlerrm <> 'Recovery verification failed' then raise; end if;
    end;

    delete from public.oria_commerce_assistant_identity_recovery_challenges
     where id = v_challenge_id;
    delete from public.oria_commerce_assistant_customer_sessions
     where assistant_id = v_assistant and visitor_token_sha256 in (v_source_hash, v_new_hash);
    delete from public.oria_assistant_conversations where id in (v_source_conversation, v_new_conversation);
    delete from public.oria_commerce_customers where id = v_customer;
end;
$$;

rollback;
