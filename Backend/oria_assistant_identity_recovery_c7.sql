-- ORIA Assistant C7: secure recovery of a customer profile on a new device.
-- Additive migration. Apply after C6. No email/SMS provider is required by this tranche.
-- Recovery codes are generated on a trusted browser, single-use, short-lived and stored only as hashes.

begin;

alter table public.oria_commerce_assistant_customer_sessions
    add column if not exists identity_recovered_at timestamptz,
    add column if not exists identity_recovery_method text;

do $session_method_check$
begin
    if not exists (
        select 1 from pg_catalog.pg_constraint
         where conname = 'oria_commerce_assistant_customer_sessions_recovery_method_valid'
           and conrelid = 'public.oria_commerce_assistant_customer_sessions'::regclass
    ) then
        alter table public.oria_commerce_assistant_customer_sessions
            add constraint oria_commerce_assistant_customer_sessions_recovery_method_valid
            check (identity_recovery_method is null or identity_recovery_method in ('known_device_code'));
    end if;
end;
$session_method_check$;

create table if not exists public.oria_commerce_assistant_identity_recovery_challenges (
    id uuid primary key default gen_random_uuid(),
    business_id uuid not null references public.oria_commerce_businesses(id) on delete restrict,
    assistant_id uuid not null references public.oria_assistants(id) on delete restrict,
    customer_id uuid not null,
    source_conversation_id uuid not null references public.oria_assistant_conversations(id) on delete restrict,
    source_visitor_token_sha256 text not null check (source_visitor_token_sha256 ~ '^[0-9a-f]{64}$'),
    code_hash text not null check (code_hash ~ '^[0-9a-f]{64}$'),
    expires_at timestamptz not null,
    consumed_at timestamptz,
    attempts integer not null default 0 check (attempts between 0 and 5),
    last_attempt_at timestamptz,
    created_at timestamptz not null default now(),
    constraint oria_commerce_assistant_identity_recovery_customer_fk
        foreign key (customer_id, business_id)
        references public.oria_commerce_customers(id, business_id) on delete restrict,
    constraint oria_commerce_assistant_identity_recovery_source_fk
        foreign key (source_conversation_id)
        references public.oria_assistant_conversations(id) on delete restrict
);

create index if not exists oria_commerce_assistant_identity_recovery_lookup_idx
    on public.oria_commerce_assistant_identity_recovery_challenges (assistant_id, id, expires_at desc)
    where consumed_at is null;

create index if not exists oria_commerce_assistant_identity_recovery_customer_idx
    on public.oria_commerce_assistant_identity_recovery_challenges (business_id, assistant_id, customer_id, created_at desc);

alter table public.oria_commerce_assistant_identity_recovery_challenges enable row level security;
revoke all on table public.oria_commerce_assistant_identity_recovery_challenges from public, anon, authenticated, service_role;

create or replace function public.oria_commerce_assistant_identity_recovery_create_v1(
    p_assistant_id uuid,
    p_conversation_id uuid,
    p_visitor_token_sha256 text,
    p_code_hash text
) returns jsonb
language plpgsql
security definer
set search_path = pg_catalog, public
as $function$
declare
    v_assistant public.oria_assistants%rowtype;
    v_conversation public.oria_assistant_conversations%rowtype;
    v_session public.oria_commerce_assistant_customer_sessions%rowtype;
    v_customer public.oria_commerce_customers%rowtype;
    v_challenge public.oria_commerce_assistant_identity_recovery_challenges%rowtype;
    v_recent_count integer;
begin
    if p_assistant_id is null or p_conversation_id is null
       or p_visitor_token_sha256 !~ '^[0-9a-f]{64}$'
       or p_code_hash !~ '^[0-9a-f]{64}$' then
        raise exception 'Invalid ORIA Assistant recovery parameters' using errcode = '22023';
    end if;

    select * into v_assistant
      from public.oria_assistants a
     where a.id = p_assistant_id
       and a.commerce_business_id is not null
       and a.archived_at is null
       and a.is_public = true
     for share;
    if not found then
        raise exception 'Assistant recovery unavailable' using errcode = '42501';
    end if;

    select * into v_conversation
      from public.oria_assistant_conversations c
     where c.id = p_conversation_id
       and c.assistant_id = p_assistant_id
       and c.visitor_token_hash = p_visitor_token_sha256
       and c.commerce_business_id = v_assistant.commerce_business_id
       and c.commerce_customer_id is not null
     for share;
    if not found then
        raise exception 'Visitor conversation not found' using errcode = '42501';
    end if;

    select * into v_session
      from public.oria_commerce_assistant_customer_sessions s
     where s.business_id = v_assistant.commerce_business_id
       and s.assistant_id = p_assistant_id
       and s.visitor_token_sha256 = p_visitor_token_sha256
     for update;
    if not found or v_session.customer_id <> v_conversation.commerce_customer_id then
        raise exception 'Visitor customer session not found' using errcode = '42501';
    end if;

    select * into v_customer
      from public.oria_commerce_customers c
     where c.id = v_session.customer_id
       and c.business_id = v_assistant.commerce_business_id
     for share;
    if not found then
        raise exception 'Customer not found' using errcode = 'P0002';
    end if;

    select count(*)::integer into v_recent_count
      from public.oria_commerce_assistant_identity_recovery_challenges ch
     where ch.business_id = v_assistant.commerce_business_id
       and ch.assistant_id = p_assistant_id
       and ch.customer_id = v_customer.id
       and ch.created_at > now() - interval '15 minutes';
    if v_recent_count >= 3 then
        raise exception 'Too many recovery requests' using errcode = 'P0001';
    end if;

    update public.oria_commerce_assistant_identity_recovery_challenges
       set consumed_at = now()
     where business_id = v_assistant.commerce_business_id
       and assistant_id = p_assistant_id
       and customer_id = v_customer.id
       and consumed_at is null;

    insert into public.oria_commerce_assistant_identity_recovery_challenges
        (business_id, assistant_id, customer_id, source_conversation_id,
         source_visitor_token_sha256, code_hash, expires_at)
    values
        (v_assistant.commerce_business_id, p_assistant_id, v_customer.id,
         p_conversation_id, p_visitor_token_sha256, p_code_hash, now() + interval '15 minutes')
    returning * into v_challenge;

    return jsonb_build_object(
        'success', true,
        'challenge_id', v_challenge.id,
        'expires_at', v_challenge.expires_at,
        'customer_id', v_customer.id,
        'display_name', v_customer.display_name
    );
end;
$function$;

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
        -- Return normally so the attempt counter is committed. Raising here would
        -- roll back the UPDATE with the surrounding RPC transaction.
        return jsonb_build_object('success', false);
    end if;

    select * into v_customer
      from public.oria_commerce_customers c
     where c.id = v_challenge.customer_id
       and c.business_id = v_assistant.commerce_business_id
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

    if found and v_new_session.customer_id <> v_customer.id then
        v_old_customer_id := v_new_session.customer_id;
    end if;

    if found then
        update public.oria_commerce_assistant_customer_sessions
           set customer_id = v_customer.id,
               last_seen_at = now(),
               identity_recovered_at = now(),
               identity_recovery_method = 'known_device_code'
         where business_id = v_assistant.commerce_business_id
           and assistant_id = p_assistant_id
           and visitor_token_sha256 = p_visitor_token_sha256;
    else
        insert into public.oria_commerce_assistant_customer_sessions
            (business_id, assistant_id, visitor_token_sha256, customer_id,
             identity_recovered_at, identity_recovery_method)
        values
            (v_assistant.commerce_business_id, p_assistant_id, p_visitor_token_sha256,
             v_customer.id, now(), 'known_device_code');
    end if;

    update public.oria_assistant_conversations
       set commerce_business_id = v_assistant.commerce_business_id,
           commerce_customer_id = v_customer.id
     where id = p_conversation_id
       and assistant_id = p_assistant_id
       and visitor_token_hash = p_visitor_token_sha256;

    update public.oria_commerce_assistant_identity_recovery_challenges
       set consumed_at = now(), last_attempt_at = now()
     where id = v_challenge.id;

    insert into public.oria_commerce_customer_activities
        (business_id, customer_id, activity_type, channel, direction,
         subject, content, created_by_user_id)
    values
        (v_assistant.commerce_business_id, v_customer.id, 'system', 'web', 'internal',
         'Identité client récupérée sur un nouvel appareil',
         'Le client a réassocié sa session à une fiche existante via un code de récupération généré depuis un appareil déjà reconnu.',
         v_assistant.owner_user_id);

    return jsonb_build_object(
        'success', true,
        'customer_id', v_customer.id,
        'display_name', v_customer.display_name,
        'identity_recovered_at', now(),
        'recovered_from_customer_id', v_old_customer_id
    );
end;
$function$;

revoke all on function public.oria_commerce_assistant_identity_recovery_create_v1(uuid,uuid,text,text)
    from public, anon, authenticated;
revoke all on function public.oria_commerce_assistant_identity_recovery_verify_v1(uuid,uuid,text,uuid,text)
    from public, anon, authenticated;

grant execute on function public.oria_commerce_assistant_identity_recovery_create_v1(uuid,uuid,text,text)
    to service_role;
grant execute on function public.oria_commerce_assistant_identity_recovery_verify_v1(uuid,uuid,text,uuid,text)
    to service_role;

comment on table public.oria_commerce_assistant_identity_recovery_challenges is
    'Short-lived, single-use recovery challenges for re-associating a public Assistant session with a customer from a previously recognized device. No plaintext recovery code is stored.';
comment on column public.oria_commerce_assistant_customer_sessions.identity_recovered_at is
    'Timestamp of a successful cross-device customer recovery; this is not proof of email or phone ownership.';

commit;