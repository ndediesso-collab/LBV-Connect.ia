-- ORIA Assistant C6: customer profile, conversation memory and human inbox foundation.
-- Additive migration. Apply after C1 Assistant/Commerce, C2 CRM, C3 ticketing,
-- C4 public ticketing bridge and C5 public banner migration.
-- This migration does not alter owner-written Assistant instructions or welcome settings.

begin;

alter table public.oria_assistant_conversations
    add column if not exists commerce_business_id uuid,
    add column if not exists commerce_customer_id uuid,
    add column if not exists human_takeover_active boolean not null default false,
    add column if not exists human_takeover_at timestamptz,
    add column if not exists human_takeover_by_user_id uuid references auth.users(id) on delete restrict;

do $conversation_customer_fk$
begin
    if not exists (
        select 1 from pg_catalog.pg_constraint
         where conname = 'oria_assistant_conversations_commerce_business_fk'
           and conrelid = 'public.oria_assistant_conversations'::regclass
    ) then
        alter table public.oria_assistant_conversations
            add constraint oria_assistant_conversations_commerce_business_fk
            foreign key (commerce_business_id)
            references public.oria_commerce_businesses(id) on delete restrict;
    end if;

    if not exists (
        select 1 from pg_catalog.pg_constraint
         where conname = 'oria_assistant_conversations_commerce_customer_fk'
           and conrelid = 'public.oria_assistant_conversations'::regclass
    ) then
        alter table public.oria_assistant_conversations
            add constraint oria_assistant_conversations_commerce_customer_fk
            foreign key (commerce_customer_id, commerce_business_id)
            references public.oria_commerce_customers(id, business_id) on delete restrict;
    end if;
end;
$conversation_customer_fk$;

alter table public.oria_assistant_messages
    add column if not exists sender_type text not null default 'assistant';

update public.oria_assistant_messages
   set sender_type = case when role = 'user' then 'visitor' else 'assistant' end
 where sender_type = 'assistant' and role = 'user';

do $message_sender_type_check$
begin
    if not exists (
        select 1 from pg_catalog.pg_constraint
         where conname = 'oria_assistant_messages_sender_type_valid'
           and conrelid = 'public.oria_assistant_messages'::regclass
    ) then
        alter table public.oria_assistant_messages
            add constraint oria_assistant_messages_sender_type_valid
            check (sender_type in ('visitor', 'assistant', 'owner', 'system'));
    end if;
end;
$message_sender_type_check$;

create table if not exists public.oria_commerce_assistant_customer_sessions (
    business_id uuid not null references public.oria_commerce_businesses(id) on delete restrict,
    assistant_id uuid not null references public.oria_assistants(id) on delete restrict,
    visitor_token_sha256 text not null check (visitor_token_sha256 ~ '^[0-9a-f]{64}$'),
    customer_id uuid not null,
    created_at timestamptz not null default now(),
    last_seen_at timestamptz not null default now(),
    constraint oria_commerce_assistant_customer_sessions_pk
        primary key (business_id, assistant_id, visitor_token_sha256),
    constraint oria_commerce_assistant_customer_sessions_customer_fk
        foreign key (customer_id, business_id)
        references public.oria_commerce_customers(id, business_id) on delete restrict
);

create index if not exists oria_commerce_assistant_customer_sessions_customer_idx
    on public.oria_commerce_assistant_customer_sessions (business_id, customer_id, last_seen_at desc);

create table if not exists public.oria_commerce_assistant_customer_memory (
    business_id uuid not null references public.oria_commerce_businesses(id) on delete restrict,
    assistant_id uuid not null references public.oria_assistants(id) on delete restrict,
    customer_id uuid not null,
    attributes jsonb not null default '{}'::jsonb check (jsonb_typeof(attributes) = 'object'),
    memory_summary text,
    last_conversation_id uuid references public.oria_assistant_conversations(id) on delete set null,
    first_seen_at timestamptz not null default now(),
    last_seen_at timestamptz not null default now(),
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now(),
    constraint oria_commerce_assistant_customer_memory_pk
        primary key (business_id, assistant_id, customer_id),
    constraint oria_commerce_assistant_customer_memory_customer_fk
        foreign key (customer_id, business_id)
        references public.oria_commerce_customers(id, business_id) on delete restrict,
    constraint oria_commerce_assistant_customer_memory_summary_length
        check (memory_summary is null or char_length(memory_summary) <= 4000)
);

create index if not exists oria_commerce_assistant_customer_memory_recent_idx
    on public.oria_commerce_assistant_customer_memory (business_id, customer_id, last_seen_at desc);

create table if not exists public.oria_commerce_assistant_customer_turns (
    run_id uuid primary key references public.oria_assistant_runs(id) on delete cascade,
    business_id uuid not null,
    assistant_id uuid not null references public.oria_assistants(id) on delete restrict,
    conversation_id uuid not null references public.oria_assistant_conversations(id) on delete restrict,
    customer_id uuid not null,
    created_at timestamptz not null default now(),
    constraint oria_commerce_assistant_customer_turns_customer_fk
        foreign key (customer_id, business_id)
        references public.oria_commerce_customers(id, business_id) on delete restrict
);

create index if not exists oria_assistant_conversations_customer_recent_idx
    on public.oria_assistant_conversations (commerce_business_id, commerce_customer_id, created_at desc)
    where commerce_customer_id is not null;

create index if not exists oria_assistant_conversations_human_inbox_idx
    on public.oria_assistant_conversations (owner_user_id, human_takeover_active, created_at desc);

create index if not exists oria_assistant_messages_sender_timeline_idx
    on public.oria_assistant_messages (conversation_id, created_at desc, sender_type);

alter table public.oria_commerce_assistant_customer_sessions enable row level security;
alter table public.oria_commerce_assistant_customer_memory enable row level security;
alter table public.oria_commerce_assistant_customer_turns enable row level security;

revoke all on table public.oria_commerce_assistant_customer_sessions from public, anon, authenticated, service_role;
revoke all on table public.oria_commerce_assistant_customer_memory from public, anon, authenticated, service_role;
revoke all on table public.oria_commerce_assistant_customer_turns from public, anon, authenticated, service_role;

create or replace function public.oria_commerce_assistant_visitor_customer_upsert_v1(
    p_user_id uuid,
    p_assistant_id uuid,
    p_business_id uuid,
    p_conversation_id uuid,
    p_visitor_token_sha256 text
) returns jsonb
language plpgsql
security definer
set search_path = pg_catalog, public
as $function$
declare
    v_assistant public.oria_assistants%rowtype;
    v_business public.oria_commerce_businesses%rowtype;
    v_conversation public.oria_assistant_conversations%rowtype;
    v_session public.oria_commerce_assistant_customer_sessions%rowtype;
    v_customer public.oria_commerce_customers%rowtype;
    v_customer_id uuid;
begin
    if p_user_id is null or p_assistant_id is null or p_business_id is null
       or p_conversation_id is null or p_visitor_token_sha256 !~ '^[0-9a-f]{64}$' then
        raise exception 'Invalid ORIA Assistant visitor profile parameters' using errcode = '22023';
    end if;

    select * into v_assistant
      from public.oria_assistants a
     where a.id = p_assistant_id and a.owner_user_id = p_user_id
       and a.commerce_business_id = p_business_id and a.archived_at is null
       and a.is_public = true
     for share;
    if not found then
        raise exception 'Assistant Commerce link is unavailable' using errcode = '42501';
    end if;

    select * into v_business
      from public.oria_commerce_businesses b
     where b.id = p_business_id and b.owner_user_id = p_user_id
     for share;
    if not found or v_business.archived_at is not null then
        raise exception 'Commerce business is unavailable' using errcode = '42501';
    end if;

    select * into v_conversation
      from public.oria_assistant_conversations c
     where c.id = p_conversation_id and c.assistant_id = p_assistant_id
       and c.owner_user_id = p_user_id
       and c.visitor_token_hash = p_visitor_token_sha256
     for update;
    if not found then
        raise exception 'Visitor session does not own this conversation' using errcode = '42501';
    end if;

    perform pg_advisory_xact_lock(hashtext(p_business_id::text), hashtext(p_assistant_id::text || p_visitor_token_sha256));

    select * into v_session
      from public.oria_commerce_assistant_customer_sessions s
     where s.business_id = p_business_id and s.assistant_id = p_assistant_id
       and s.visitor_token_sha256 = p_visitor_token_sha256
     for update;

    if found then
        v_customer_id := v_session.customer_id;
        update public.oria_commerce_assistant_customer_sessions
           set last_seen_at = now()
         where business_id = p_business_id and assistant_id = p_assistant_id
           and visitor_token_sha256 = p_visitor_token_sha256;
    else
        insert into public.oria_commerce_customers
            (business_id, display_name, source_channel, created_by_user_id)
        values
            (p_business_id, 'Visiteur ORIA', 'web', p_user_id)
        returning id into v_customer_id;

        insert into public.oria_commerce_assistant_customer_sessions
            (business_id, assistant_id, visitor_token_sha256, customer_id)
        values
            (p_business_id, p_assistant_id, p_visitor_token_sha256, v_customer_id);
    end if;

    insert into public.oria_commerce_assistant_customer_memory
        (business_id, assistant_id, customer_id, last_conversation_id, first_seen_at, last_seen_at)
    values
        (p_business_id, p_assistant_id, v_customer_id, p_conversation_id, now(), now())
    on conflict (business_id, assistant_id, customer_id)
    do update set last_conversation_id = excluded.last_conversation_id,
                  last_seen_at = now(), updated_at = now();

    update public.oria_assistant_conversations
       set commerce_business_id = p_business_id,
           commerce_customer_id = v_customer_id
     where id = p_conversation_id and assistant_id = p_assistant_id;

    select * into v_customer
      from public.oria_commerce_customers c
     where c.id = v_customer_id and c.business_id = p_business_id;

    return jsonb_build_object(
        'success', true,
        'business_id', p_business_id,
        'customer_id', v_customer_id,
        'display_name', v_customer.display_name,
        'is_provisional', v_customer.display_name = 'Visiteur ORIA',
        'last_seen_at', now()
    );
end;
$function$;

create or replace function public.oria_commerce_assistant_customer_turn_record_v1(
    p_user_id uuid,
    p_assistant_id uuid,
    p_business_id uuid,
    p_conversation_id uuid,
    p_run_id uuid,
    p_visitor_token_sha256 text,
    p_customer_name text,
    p_email_candidate text,
    p_phone_candidate text,
    p_visitor_message text,
    p_assistant_message text
) returns jsonb
language plpgsql
security definer
set search_path = pg_catalog, public
as $function$
declare
    v_assistant public.oria_assistants%rowtype;
    v_conversation public.oria_assistant_conversations%rowtype;
    v_customer public.oria_commerce_customers%rowtype;
    v_inserted_run uuid;
    v_attributes jsonb;
    v_email text;
    v_phone text;
    v_name text;
begin
    if p_user_id is null or p_assistant_id is null or p_business_id is null
       or p_conversation_id is null or p_run_id is null
       or p_visitor_token_sha256 !~ '^[0-9a-f]{64}$' then
        raise exception 'Invalid ORIA Assistant customer turn parameters' using errcode = '22023';
    end if;

    select * into v_assistant
      from public.oria_assistants a
     where a.id = p_assistant_id and a.owner_user_id = p_user_id
       and a.commerce_business_id = p_business_id and a.archived_at is null
     for share;
    if not found then raise exception 'Assistant Commerce business mismatch' using errcode = '42501'; end if;

    select * into v_conversation
      from public.oria_assistant_conversations c
     where c.id = p_conversation_id and c.assistant_id = p_assistant_id
       and c.owner_user_id = p_user_id and c.visitor_token_hash = p_visitor_token_sha256
       and c.commerce_business_id = p_business_id and c.commerce_customer_id is not null
     for update;
    if not found then raise exception 'Assistant visitor customer link not found' using errcode = '42501'; end if;

    if not exists (
        select 1 from public.oria_assistant_runs r
         where r.id = p_run_id and r.assistant_id = p_assistant_id
           and r.conversation_id = p_conversation_id and r.owner_user_id = p_user_id
    ) then
        raise exception 'Assistant run not found for customer turn' using errcode = '42501';
    end if;

    select * into v_customer
      from public.oria_commerce_customers c
     where c.id = v_conversation.commerce_customer_id
       and c.business_id = p_business_id
     for update;
    if not found then raise exception 'Assistant CRM customer not found' using errcode = 'P0002'; end if;

    insert into public.oria_commerce_assistant_customer_turns
        (run_id, business_id, assistant_id, conversation_id, customer_id)
    values
        (p_run_id, p_business_id, p_assistant_id, p_conversation_id, v_customer.id)
    on conflict (run_id) do nothing
    returning run_id into v_inserted_run;

    if v_inserted_run is null then
        return jsonb_build_object('success', true, 'already_recorded', true, 'customer_id', v_customer.id);
    end if;

    v_name := nullif(btrim(coalesce(p_customer_name, '')), '');
    if v_name is not null and char_length(v_name) <= 160 then
        update public.oria_commerce_customers
           set display_name = v_name, updated_at = now()
         where id = v_customer.id and business_id = p_business_id
           and display_name = 'Visiteur ORIA';
    end if;

    v_email := lower(nullif(btrim(coalesce(p_email_candidate, '')), ''));
    if v_email is not null and (
        char_length(v_email) > 254
        or v_email !~ '^[^[:space:]@]+@[^[:space:]@]+[.][^[:space:]@]+$'
    ) then
        v_email := null;
    end if;

    v_phone := nullif(btrim(coalesce(p_phone_candidate, '')), '');
    if v_phone is not null and (
        char_length(v_phone) > 40
        or v_phone !~ '^[+0-9() .-]{7,40}$'
    ) then
        v_phone := null;
    end if;

    v_attributes := jsonb_strip_nulls(jsonb_build_object(
        'email_candidate', v_email,
        'phone_candidate', v_phone,
        'last_customer_message', left(coalesce(p_visitor_message, ''), 1200),
        'last_assistant_response', left(coalesce(p_assistant_message, ''), 1200)
    ));

    update public.oria_commerce_assistant_customer_memory
       set attributes = attributes || v_attributes,
           last_conversation_id = p_conversation_id,
           last_seen_at = now(),
           updated_at = now()
     where business_id = p_business_id and assistant_id = p_assistant_id
       and customer_id = v_customer.id;

    if nullif(btrim(coalesce(p_visitor_message, '')), '') is not null then
        insert into public.oria_commerce_customer_activities
            (business_id, customer_id, activity_type, channel, direction,
             subject, content, created_by_user_id)
        values
            (p_business_id, v_customer.id, 'message', 'web', 'inbound',
             'Message reçu via ORIA Assistant', left(p_visitor_message, 6000), p_user_id);
    end if;

    if nullif(btrim(coalesce(p_assistant_message, '')), '') is not null then
        insert into public.oria_commerce_customer_activities
            (business_id, customer_id, activity_type, channel, direction,
             subject, content, created_by_user_id)
        values
            (p_business_id, v_customer.id, 'message', 'web', 'outbound',
             'Réponse ORIA Assistant', left(p_assistant_message, 6000), p_user_id);
    end if;

    update public.oria_commerce_customers
       set updated_at = now()
     where id = v_customer.id and business_id = p_business_id;

    return jsonb_build_object(
        'success', true, 'already_recorded', false,
        'customer_id', v_customer.id,
        'display_name', case when v_name is not null and v_customer.display_name = 'Visiteur ORIA'
                             then v_name else v_customer.display_name end
    );
end;
$function$;

revoke all on function public.oria_commerce_assistant_visitor_customer_upsert_v1(uuid,uuid,uuid,uuid,text)
    from public, anon, authenticated;
revoke all on function public.oria_commerce_assistant_customer_turn_record_v1(uuid,uuid,uuid,uuid,uuid,text,text,text,text,text,text)
    from public, anon, authenticated;

grant execute on function public.oria_commerce_assistant_visitor_customer_upsert_v1(uuid,uuid,uuid,uuid,text)
    to service_role;
grant execute on function public.oria_commerce_assistant_customer_turn_record_v1(uuid,uuid,uuid,uuid,uuid,text,text,text,text,text,text)
    to service_role;

comment on table public.oria_commerce_assistant_customer_sessions is
    'Private mapping from one public Assistant browser secret to its provisional Commerce customer. No cross-device identity is inferred.';
comment on table public.oria_commerce_assistant_customer_memory is
    'Assistant-scoped CRM context gathered during normal conversations; contact candidates stay unverified until a verification flow exists.';
comment on column public.oria_assistant_conversations.human_takeover_active is
    'When true, the owner is handling the conversation and public visitor messages must not trigger an AI response.';
comment on column public.oria_assistant_messages.sender_type is
    'Distinguishes visitor, AI, owner and system messages while preserving the existing user/assistant role contract.';

commit;
