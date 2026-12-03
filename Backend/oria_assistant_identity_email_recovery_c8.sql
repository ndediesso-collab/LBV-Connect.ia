-- ORIA Assistant C8: verified email recovery and restoration of previous conversations.
-- Apply after C7. This is additive and reuses the existing ORIA Assistant email worker and its Brevo configuration.
-- OTP plaintext is generated and sent in memory only; PostgreSQL stores its HMAC digest.

begin;

alter table public.oria_commerce_assistant_customer_sessions
    drop constraint if exists oria_commerce_assistant_customer_sessions_recovery_method_valid;

alter table public.oria_commerce_assistant_customer_sessions
    add constraint oria_commerce_assistant_customer_sessions_recovery_method_valid
    check (identity_recovery_method is null or identity_recovery_method in ('known_device_code', 'email_otp'));

create table if not exists public.oria_commerce_assistant_identity_email_challenges (
    id uuid primary key default gen_random_uuid(),
    business_id uuid not null references public.oria_commerce_businesses(id) on delete restrict,
    assistant_id uuid not null references public.oria_assistants(id) on delete restrict,
    customer_id uuid not null,
    conversation_id uuid not null references public.oria_assistant_conversations(id) on delete restrict,
    visitor_token_sha256 text not null check (visitor_token_sha256 ~ '^[0-9a-f]{64}$'),
    target_email text not null check (
        char_length(target_email) between 6 and 254
        and target_email = lower(btrim(target_email))
        and target_email ~ '^[^[:space:]@]+@[^[:space:]@]+[.][^[:space:]@]+$'
    ),
    code_hmac_sha256 text not null check (code_hmac_sha256 ~ '^[0-9a-f]{64}$'),
    expires_at timestamptz not null,
    consumed_at timestamptz,
    attempts integer not null default 0 check (attempts between 0 and 5),
    last_attempt_at timestamptz,
    created_at timestamptz not null default now(),
    constraint oria_commerce_assistant_identity_email_challenges_customer_fk
        foreign key (customer_id, business_id)
        references public.oria_commerce_customers(id, business_id) on delete restrict
);

create index if not exists oria_commerce_assistant_identity_email_challenges_customer_idx
    on public.oria_commerce_assistant_identity_email_challenges (business_id, assistant_id, customer_id, created_at desc);

create index if not exists oria_commerce_assistant_identity_email_challenges_target_idx
    on public.oria_commerce_assistant_identity_email_challenges (target_email, created_at desc);

alter table public.oria_commerce_assistant_identity_email_challenges enable row level security;
revoke all on table public.oria_commerce_assistant_identity_email_challenges from public, anon, authenticated, service_role;

create or replace function public.oria_commerce_assistant_identity_email_recovery_prepare_v1(
    p_assistant_id uuid,
    p_conversation_id uuid,
    p_visitor_token_sha256 text,
    p_email text,
    p_code_hmac_sha256 text
) returns jsonb
language plpgsql
security definer
set search_path = pg_catalog, public
as $function$
declare
    v_assistant public.oria_assistants%rowtype;
    v_conversation public.oria_assistant_conversations%rowtype;
    v_session public.oria_commerce_assistant_customer_sessions%rowtype;
    v_customer_id uuid;
    v_match_count integer;
    v_recent_count integer;
    v_daily_count integer;
    v_email text;
    v_challenge public.oria_commerce_assistant_identity_email_challenges%rowtype;
begin
    v_email := lower(btrim(coalesce(p_email, '')));
    if p_assistant_id is null or p_conversation_id is null
       or p_visitor_token_sha256 !~ '^[0-9a-f]{64}$'
       or p_code_hmac_sha256 !~ '^[0-9a-f]{64}$'
       or char_length(v_email) not between 6 and 254
       or v_email !~ '^[^[:space:]@]+@[^[:space:]@]+[.][^[:space:]@]+$' then
        raise exception 'Invalid ORIA Assistant email recovery parameters' using errcode = '22023';
    end if;

    select * into v_assistant
      from public.oria_assistants a
     where a.id = p_assistant_id
       and a.commerce_business_id is not null
       and a.archived_at is null
       and a.is_public = true
     for share;
    if not found then
        return jsonb_build_object('success', true, 'challenge_id', null);
    end if;

    select * into v_conversation
      from public.oria_assistant_conversations c
     where c.id = p_conversation_id
       and c.assistant_id = p_assistant_id
       and c.owner_user_id = v_assistant.owner_user_id
       and c.visitor_token_hash = p_visitor_token_sha256
       and c.commerce_business_id = v_assistant.commerce_business_id
     for update;
    if not found then
        return jsonb_build_object('success', true, 'challenge_id', null);
    end if;

    select * into v_session
      from public.oria_commerce_assistant_customer_sessions s
     where s.business_id = v_assistant.commerce_business_id
       and s.assistant_id = p_assistant_id
       and s.visitor_token_sha256 = p_visitor_token_sha256
     for update;
    if not found then
        return jsonb_build_object('success', true, 'challenge_id', null);
    end if;

    -- A submitted address is eligible only when it was previously captured in
    -- this Assistant's CRM memory, or is already a verified CRM identity.
    -- We require one unambiguous customer and never merge on a candidate alone.
    select count(*)::integer into v_match_count
      from (
          select distinct matched.customer_id
            from (
                select m.customer_id
                  from public.oria_commerce_assistant_customer_memory m
                  join public.oria_commerce_customers c
                    on c.id = m.customer_id and c.business_id = m.business_id
                 where m.business_id = v_assistant.commerce_business_id
                   and m.assistant_id = p_assistant_id
                   and m.customer_id <> v_session.customer_id
                   and c.status <> 'archived'
                   and lower(btrim(coalesce(m.attributes->>'email_candidate', ''))) = v_email
                union
                select i.customer_id
                  from public.oria_commerce_customer_identities i
                  join public.oria_commerce_customers c
                    on c.id = i.customer_id and c.business_id = i.business_id
                 where i.business_id = v_assistant.commerce_business_id
                   and i.identity_type = 'email'
                   and i.verified_at is not null
                   and i.value_normalized = v_email
                   and i.customer_id <> v_session.customer_id
                   and c.status <> 'archived'
            ) matched
           limit 2
      ) candidates;

    if v_match_count <> 1 then
        return jsonb_build_object('success', true, 'challenge_id', null);
    end if;

    -- Serialize OTP issuance across all businesses so the platform-wide
    -- recovery-email reservation cannot be exceeded by concurrent API instances.
    perform pg_catalog.pg_advisory_xact_lock(8032026, 25);

    select candidates.customer_id into v_customer_id
      from (
          select m.customer_id
            from public.oria_commerce_assistant_customer_memory m
            join public.oria_commerce_customers c
              on c.id = m.customer_id and c.business_id = m.business_id
           where m.business_id = v_assistant.commerce_business_id
             and m.assistant_id = p_assistant_id
             and m.customer_id <> v_session.customer_id
             and c.status <> 'archived'
             and lower(btrim(coalesce(m.attributes->>'email_candidate', ''))) = v_email
          union
          select i.customer_id
            from public.oria_commerce_customer_identities i
            join public.oria_commerce_customers c
              on c.id = i.customer_id and c.business_id = i.business_id
           where i.business_id = v_assistant.commerce_business_id
             and i.identity_type = 'email'
             and i.verified_at is not null
             and i.value_normalized = v_email
             and i.customer_id <> v_session.customer_id
             and c.status <> 'archived'
      ) candidates
     limit 1;

    -- Avoid moving an email identity that is already attached to another profile,
    -- even when that other identity is not yet marked verified.
    if exists (
        select 1 from public.oria_commerce_customer_identities i
         where i.business_id = v_assistant.commerce_business_id
           and i.channel = 'email'
           and i.identity_type = 'email'
           and i.value_normalized = v_email
           and i.customer_id <> v_customer_id
    ) then
        return jsonb_build_object('success', true, 'challenge_id', null);
    end if;

    select count(*)::integer into v_recent_count
      from public.oria_commerce_assistant_identity_email_challenges ch
     where ch.business_id = v_assistant.commerce_business_id
       and ch.assistant_id = p_assistant_id
       and ch.customer_id = v_customer_id
       and ch.created_at > now() - interval '15 minutes';
    if v_recent_count >= 3 then
        raise exception 'Too many email recovery requests' using errcode = 'P0001';
    end if;

    select count(*)::integer into v_recent_count
      from public.oria_commerce_assistant_identity_email_challenges ch
     where ch.target_email = v_email
       and ch.created_at > now() - interval '15 minutes';
    if v_recent_count >= 3 then
        raise exception 'Too many email recovery requests' using errcode = 'P0001';
    end if;

    select count(*)::integer into v_daily_count
      from public.oria_commerce_assistant_identity_email_challenges ch
     where ch.created_at >= (
           date_trunc('day', now() at time zone 'Africa/Libreville')
           at time zone 'Africa/Libreville'
       );
    if v_daily_count >= 25 then
        raise exception 'Daily recovery email limit reached' using errcode = 'P0001';
    end if;

    update public.oria_commerce_assistant_identity_email_challenges
       set consumed_at = now()
     where business_id = v_assistant.commerce_business_id
       and assistant_id = p_assistant_id
       and customer_id = v_customer_id
       and visitor_token_sha256 = p_visitor_token_sha256
       and consumed_at is null;

    insert into public.oria_commerce_assistant_identity_email_challenges
        (business_id, assistant_id, customer_id, conversation_id,
         visitor_token_sha256, target_email, code_hmac_sha256, expires_at)
    values
        (v_assistant.commerce_business_id, p_assistant_id, v_customer_id, p_conversation_id,
         p_visitor_token_sha256, v_email, p_code_hmac_sha256, now() + interval '10 minutes')
    returning * into v_challenge;

    return jsonb_build_object(
        'success', true,
        'challenge_id', v_challenge.id,
        'expires_at', v_challenge.expires_at,
        'target_email', v_challenge.target_email
    );
end;
$function$;

create or replace function public.oria_commerce_assistant_identity_email_recovery_cancel_v1(
    p_assistant_id uuid,
    p_conversation_id uuid,
    p_visitor_token_sha256 text,
    p_challenge_id uuid
) returns jsonb
language plpgsql
security definer
set search_path = pg_catalog, public
as $function$
begin
    update public.oria_commerce_assistant_identity_email_challenges ch
       set consumed_at = now()
     where ch.id = p_challenge_id
       and ch.assistant_id = p_assistant_id
       and ch.conversation_id = p_conversation_id
       and ch.visitor_token_sha256 = p_visitor_token_sha256
       and ch.consumed_at is null;
    return jsonb_build_object('success', true);
end;
$function$;

create or replace function public.oria_commerce_assistant_identity_email_recovery_verify_v1(
    p_assistant_id uuid,
    p_conversation_id uuid,
    p_visitor_token_sha256 text,
    p_challenge_id uuid,
    p_code_hmac_sha256 text
) returns jsonb
language plpgsql
security definer
set search_path = pg_catalog, public
as $function$
declare
    v_assistant public.oria_assistants%rowtype;
    v_conversation public.oria_assistant_conversations%rowtype;
    v_session public.oria_commerce_assistant_customer_sessions%rowtype;
    v_challenge public.oria_commerce_assistant_identity_email_challenges%rowtype;
    v_customer public.oria_commerce_customers%rowtype;
    v_affected integer;
    v_conversation_count integer;
begin
    if p_assistant_id is null or p_conversation_id is null or p_challenge_id is null
       or p_visitor_token_sha256 !~ '^[0-9a-f]{64}$'
       or p_code_hmac_sha256 !~ '^[0-9a-f]{64}$' then
        raise exception 'Invalid ORIA Assistant email recovery verification parameters' using errcode = '22023';
    end if;

    select * into v_assistant
      from public.oria_assistants a
     where a.id = p_assistant_id
       and a.commerce_business_id is not null
       and a.archived_at is null
       and a.is_public = true
     for share;
    if not found then
        raise exception 'Email recovery verification failed' using errcode = '42501';
    end if;

    select * into v_conversation
      from public.oria_assistant_conversations c
     where c.id = p_conversation_id
       and c.assistant_id = p_assistant_id
       and c.owner_user_id = v_assistant.owner_user_id
       and c.visitor_token_hash = p_visitor_token_sha256
       and c.commerce_business_id = v_assistant.commerce_business_id
     for update;
    if not found then
        raise exception 'Email recovery verification failed' using errcode = '42501';
    end if;

    select * into v_session
      from public.oria_commerce_assistant_customer_sessions s
     where s.business_id = v_assistant.commerce_business_id
       and s.assistant_id = p_assistant_id
       and s.visitor_token_sha256 = p_visitor_token_sha256
     for update;
    if not found then
        raise exception 'Email recovery verification failed' using errcode = 'P0002';
    end if;

    select * into v_challenge
      from public.oria_commerce_assistant_identity_email_challenges ch
     where ch.id = p_challenge_id
       and ch.assistant_id = p_assistant_id
       and ch.conversation_id = p_conversation_id
       and ch.visitor_token_sha256 = p_visitor_token_sha256
     for update;
    if not found or v_challenge.consumed_at is not null
       or v_challenge.expires_at <= now() or v_challenge.attempts >= 5 then
        raise exception 'Email recovery verification failed' using errcode = 'P0002';
    end if;

    if v_challenge.code_hmac_sha256 <> p_code_hmac_sha256 then
        update public.oria_commerce_assistant_identity_email_challenges
           set attempts = least(attempts + 1, 5),
               last_attempt_at = now(),
               consumed_at = case when attempts + 1 >= 5 then now() else consumed_at end
         where id = v_challenge.id;
        return jsonb_build_object('success', false);
    end if;

    select * into v_customer
      from public.oria_commerce_customers c
     where c.id = v_challenge.customer_id
       and c.business_id = v_assistant.commerce_business_id
       and c.status <> 'archived'
     for update;
    if not found then
        raise exception 'Email recovery verification failed' using errcode = 'P0002';
    end if;

    -- Promote the exact email that received the OTP to a verified CRM identity.
    insert into public.oria_commerce_customer_identities
        (business_id, customer_id, channel, identity_type, value_display,
         value_normalized, is_primary, verified_at, created_by_user_id)
    values
        (v_assistant.commerce_business_id, v_customer.id, 'email', 'email',
         v_challenge.target_email, v_challenge.target_email, false, now(), v_assistant.owner_user_id)
    on conflict (business_id, channel, identity_type, value_normalized)
    do update set verified_at = now(), updated_at = now()
      where public.oria_commerce_customer_identities.customer_id = v_customer.id;
    get diagnostics v_affected = row_count;
    if v_affected = 0 then
        raise exception 'Email identity is already assigned to another customer' using errcode = '23505';
    end if;

    update public.oria_commerce_assistant_customer_sessions
       set customer_id = v_customer.id,
           last_seen_at = now(),
           identity_recovered_at = now(),
           identity_recovery_method = 'email_otp'
     where business_id = v_assistant.commerce_business_id
       and assistant_id = p_assistant_id
       and visitor_token_sha256 = p_visitor_token_sha256;

    -- Transfer every historical conversation of this Assistant/customer to the
    -- newly recovered browser token. Existing messages, tickets and private PDFs
    -- then remain readable using the same visitor authorization check.
    update public.oria_assistant_conversations
       set visitor_token_hash = p_visitor_token_sha256
     where assistant_id = p_assistant_id
       and commerce_business_id = v_assistant.commerce_business_id
       and commerce_customer_id = v_customer.id;

    update public.oria_assistant_conversations
       set commerce_business_id = v_assistant.commerce_business_id,
           commerce_customer_id = v_customer.id,
           visitor_token_hash = p_visitor_token_sha256
     where id = p_conversation_id
       and assistant_id = p_assistant_id
       and owner_user_id = v_assistant.owner_user_id;

    -- Move all visitor-scoped capabilities that are attached to the same
    -- historical conversations. Without these updates, old tickets and
    -- pending visitor push notifications would still be bound to the revoked
    -- browser token even though the conversations themselves were restored.
    update public.oria_commerce_assistant_ticket_orders t
       set visitor_token_sha256 = p_visitor_token_sha256
     where t.assistant_id = p_assistant_id
       and exists (
           select 1
             from public.oria_assistant_conversations c
            where c.id = t.conversation_id
              and c.assistant_id = p_assistant_id
              and c.commerce_business_id = v_assistant.commerce_business_id
              and c.commerce_customer_id = v_customer.id
              and c.visitor_token_hash = p_visitor_token_sha256
       );

    update public.oria_assistant_visitor_push_subscriptions s
       set visitor_token_sha256 = p_visitor_token_sha256,
           updated_at = now()
     where s.assistant_id = p_assistant_id
       and exists (
           select 1
             from public.oria_assistant_conversations c
            where c.id = s.conversation_id
              and c.assistant_id = p_assistant_id
              and c.commerce_business_id = v_assistant.commerce_business_id
              and c.commerce_customer_id = v_customer.id
              and c.visitor_token_hash = p_visitor_token_sha256
       );

    update public.oria_assistant_customer_notification_outbox n
       set visitor_token_sha256 = p_visitor_token_sha256
     where n.recipient_type = 'visitor'
       and n.assistant_id = p_assistant_id
       and n.status in ('pending', 'retry', 'sending')
       and exists (
           select 1
             from public.oria_assistant_conversations c
            where c.id = n.conversation_id
              and c.assistant_id = p_assistant_id
              and c.commerce_business_id = v_assistant.commerce_business_id
              and c.commerce_customer_id = v_customer.id
              and c.visitor_token_hash = p_visitor_token_sha256
       );

    -- Revoke old browser bearer sessions for this customer after the transfer.
    delete from public.oria_commerce_assistant_customer_sessions
     where business_id = v_assistant.commerce_business_id
       and assistant_id = p_assistant_id
       and customer_id = v_customer.id
       and visitor_token_sha256 <> p_visitor_token_sha256;

    update public.oria_commerce_assistant_customer_memory
       set last_conversation_id = p_conversation_id,
           last_seen_at = now(),
           updated_at = now()
     where business_id = v_assistant.commerce_business_id
       and assistant_id = p_assistant_id
       and customer_id = v_customer.id;

    update public.oria_commerce_assistant_identity_email_challenges
       set consumed_at = now(), last_attempt_at = now()
     where id = v_challenge.id;

    insert into public.oria_commerce_customer_activities
        (business_id, customer_id, activity_type, channel, direction,
         subject, content, created_by_user_id)
    values
        (v_assistant.commerce_business_id, v_customer.id, 'system', 'email', 'internal',
         'Identité client vérifiée par e-mail',
         'Le client a validé un code envoyé à son adresse e-mail et a récupéré sa fiche depuis un nouvel appareil. Les conversations précédentes de cet assistant ont été réassociées à cette session.',
         v_assistant.owner_user_id);

    select count(*)::integer into v_conversation_count
      from public.oria_assistant_conversations c
     where c.assistant_id = p_assistant_id
       and c.commerce_business_id = v_assistant.commerce_business_id
       and c.commerce_customer_id = v_customer.id
       and c.visitor_token_hash = p_visitor_token_sha256;

    return jsonb_build_object(
        'success', true,
        'customer_id', v_customer.id,
        'display_name', v_customer.display_name,
        'identity_recovered_at', now(),
        'conversation_count', v_conversation_count
    );
end;
$function$;

-- Replace the C7 trusted-device verifier with the history transfer variant.
create or replace function public.oria_commerce_assistant_identity_recovery_verify_v1(
    p_assistant_id uuid,
    p_conversation_id uuid,
    p_visitor_token_sha256 text,
    p_challenge_id uuid,
    p_code_hash text
) returns jsonb
language plpgsql
security definer
set search_path = pg_catalog, public
as $function$
declare
    v_assistant public.oria_assistants%rowtype;
    v_conversation public.oria_assistant_conversations%rowtype;
    v_new_session public.oria_commerce_assistant_customer_sessions%rowtype;
    v_challenge public.oria_commerce_assistant_identity_recovery_challenges%rowtype;
    v_customer public.oria_commerce_customers%rowtype;
    v_old_customer_id uuid;
    v_conversation_count integer;
begin
    if p_assistant_id is null or p_conversation_id is null or p_challenge_id is null
       or p_visitor_token_sha256 !~ '^[0-9a-f]{64}$'
       or p_code_hash !~ '^[0-9a-f]{64}$' then
        raise exception 'Invalid ORIA Assistant recovery verification parameters' using errcode = '22023';
    end if;

    select * into v_assistant
      from public.oria_assistants a
     where a.id = p_assistant_id
       and a.commerce_business_id is not null
       and a.archived_at is null
       and a.is_public = true
     for share;
    if not found then
        raise exception 'Recovery verification failed' using errcode = '42501';
    end if;

    select * into v_conversation
      from public.oria_assistant_conversations c
     where c.id = p_conversation_id
       and c.assistant_id = p_assistant_id
       and c.visitor_token_hash = p_visitor_token_sha256
       and c.commerce_business_id = v_assistant.commerce_business_id
     for update;
    if not found then
        raise exception 'Recovery verification failed' using errcode = '42501';
    end if;

    select * into v_challenge
      from public.oria_commerce_assistant_identity_recovery_challenges ch
     where ch.id = p_challenge_id
       and ch.assistant_id = p_assistant_id
     for update;
    if not found or v_challenge.consumed_at is not null or v_challenge.expires_at <= now()
       or v_challenge.attempts >= 5 then
        raise exception 'Recovery verification failed' using errcode = 'P0002';
    end if;

    if v_challenge.code_hash <> p_code_hash then
        update public.oria_commerce_assistant_identity_recovery_challenges
           set attempts = least(attempts + 1, 5),
               last_attempt_at = now(),
               consumed_at = case when attempts + 1 >= 5 then now() else consumed_at end
         where id = v_challenge.id;
        return jsonb_build_object('success', false);
    end if;

    select * into v_customer
      from public.oria_commerce_customers c
     where c.id = v_challenge.customer_id
       and c.business_id = v_assistant.commerce_business_id
       and c.status <> 'archived'
     for update;
    if not found then
        raise exception 'Recovery verification failed' using errcode = 'P0002';
    end if;

    select * into v_new_session
      from public.oria_commerce_assistant_customer_sessions s
     where s.business_id = v_assistant.commerce_business_id
       and s.assistant_id = p_assistant_id
       and s.visitor_token_sha256 = p_visitor_token_sha256
     for update;

    if found then
        if v_new_session.customer_id <> v_customer.id then
            v_old_customer_id := v_new_session.customer_id;
        end if;

        update public.oria_commerce_assistant_customer_sessions
           set customer_id = v_customer.id,
               last_seen_at = now(),
               identity_recovered_at = now(),
               identity_recovery_method = 'known_device_code'
         where business_id = v_assistant.commerce_business_id
           and assistant_id = p_assistant_id
           and visitor_token_sha256 = p_visitor_token_sha256;
    else
        -- The first visit on a new browser may not have created a CRM session yet.
        insert into public.oria_commerce_assistant_customer_sessions
            (business_id, assistant_id, visitor_token_sha256, customer_id,
             identity_recovered_at, identity_recovery_method)
        values
            (v_assistant.commerce_business_id, p_assistant_id, p_visitor_token_sha256,
             v_customer.id, now(), 'known_device_code');
    end if;

    update public.oria_assistant_conversations
       set visitor_token_hash = p_visitor_token_sha256
     where assistant_id = p_assistant_id
       and commerce_business_id = v_assistant.commerce_business_id
       and commerce_customer_id = v_customer.id;

    update public.oria_assistant_conversations
       set commerce_business_id = v_assistant.commerce_business_id,
           commerce_customer_id = v_customer.id,
           visitor_token_hash = p_visitor_token_sha256
     where id = p_conversation_id
       and assistant_id = p_assistant_id
       and visitor_token_hash = p_visitor_token_sha256;

    update public.oria_commerce_assistant_ticket_orders t
       set visitor_token_sha256 = p_visitor_token_sha256
     where t.assistant_id = p_assistant_id
       and exists (
           select 1
             from public.oria_assistant_conversations c
            where c.id = t.conversation_id
              and c.assistant_id = p_assistant_id
              and c.commerce_business_id = v_assistant.commerce_business_id
              and c.commerce_customer_id = v_customer.id
              and c.visitor_token_hash = p_visitor_token_sha256
       );

    update public.oria_assistant_visitor_push_subscriptions s
       set visitor_token_sha256 = p_visitor_token_sha256,
           updated_at = now()
     where s.assistant_id = p_assistant_id
       and exists (
           select 1
             from public.oria_assistant_conversations c
            where c.id = s.conversation_id
              and c.assistant_id = p_assistant_id
              and c.commerce_business_id = v_assistant.commerce_business_id
              and c.commerce_customer_id = v_customer.id
              and c.visitor_token_hash = p_visitor_token_sha256
       );

    update public.oria_assistant_customer_notification_outbox n
       set visitor_token_sha256 = p_visitor_token_sha256
     where n.recipient_type = 'visitor'
       and n.assistant_id = p_assistant_id
       and n.status in ('pending', 'retry', 'sending')
       and exists (
           select 1
             from public.oria_assistant_conversations c
            where c.id = n.conversation_id
              and c.assistant_id = p_assistant_id
              and c.commerce_business_id = v_assistant.commerce_business_id
              and c.commerce_customer_id = v_customer.id
              and c.visitor_token_hash = p_visitor_token_sha256
       );

    delete from public.oria_commerce_assistant_customer_sessions
     where business_id = v_assistant.commerce_business_id
       and assistant_id = p_assistant_id
       and customer_id = v_customer.id
       and visitor_token_sha256 <> p_visitor_token_sha256;

    update public.oria_commerce_assistant_customer_memory
       set last_conversation_id = p_conversation_id,
           last_seen_at = now(),
           updated_at = now()
     where business_id = v_assistant.commerce_business_id
       and assistant_id = p_assistant_id
       and customer_id = v_customer.id;

    update public.oria_commerce_assistant_identity_recovery_challenges
       set consumed_at = now(), last_attempt_at = now()
     where id = v_challenge.id;

    insert into public.oria_commerce_customer_activities
        (business_id, customer_id, activity_type, channel, direction,
         subject, content, created_by_user_id)
    values
        (v_assistant.commerce_business_id, v_customer.id, 'system', 'web', 'internal',
         'Identité client récupérée sur un nouvel appareil',
         'Le client a réassocié sa session à une fiche existante via un code de récupération généré depuis un appareil déjà reconnu. Les conversations précédentes de cet assistant ont été réassociées à cette session.',
         v_assistant.owner_user_id);

    select count(*)::integer into v_conversation_count
      from public.oria_assistant_conversations c
     where c.assistant_id = p_assistant_id
       and c.commerce_business_id = v_assistant.commerce_business_id
       and c.commerce_customer_id = v_customer.id
       and c.visitor_token_hash = p_visitor_token_sha256;

    return jsonb_build_object(
        'success', true,
        'customer_id', v_customer.id,
        'display_name', v_customer.display_name,
        'identity_recovered_at', now(),
        'conversation_count', v_conversation_count,
        'recovered_from_customer_id', v_old_customer_id
    );
end;
$function$;

revoke all on function public.oria_commerce_assistant_identity_email_recovery_prepare_v1(uuid,uuid,text,text,text)
    from public, anon, authenticated;
revoke all on function public.oria_commerce_assistant_identity_email_recovery_cancel_v1(uuid,uuid,text,uuid)
    from public, anon, authenticated;
revoke all on function public.oria_commerce_assistant_identity_email_recovery_verify_v1(uuid,uuid,text,uuid,text)
    from public, anon, authenticated;
revoke all on function public.oria_commerce_assistant_identity_recovery_verify_v1(uuid,uuid,text,uuid,text)
    from public, anon, authenticated;

grant execute on function public.oria_commerce_assistant_identity_email_recovery_prepare_v1(uuid,uuid,text,text,text)
    to service_role;
grant execute on function public.oria_commerce_assistant_identity_email_recovery_cancel_v1(uuid,uuid,text,uuid)
    to service_role;
grant execute on function public.oria_commerce_assistant_identity_email_recovery_verify_v1(uuid,uuid,text,uuid,text)
    to service_role;
grant execute on function public.oria_commerce_assistant_identity_recovery_verify_v1(uuid,uuid,text,uuid,text)
    to service_role;

comment on table public.oria_commerce_assistant_identity_email_challenges is
    'Short-lived email OTP challenges. The OTP is never persisted; only an application-peppered HMAC is stored.';
comment on column public.oria_commerce_assistant_customer_sessions.identity_recovery_method is
    'Method used to associate this browser session with an existing CRM customer: known_device_code or email_otp.';

commit;
