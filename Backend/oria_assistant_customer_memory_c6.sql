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
    run_id uuid primary key,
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


create or replace function public.oria_commerce_assistant_customer_context_get_v1(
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
    v_conversation public.oria_assistant_conversations%rowtype;
    v_customer public.oria_commerce_customers%rowtype;
    v_memory public.oria_commerce_assistant_customer_memory%rowtype;
    v_recent jsonb;
begin
    select * into v_conversation
      from public.oria_assistant_conversations c
     where c.id = p_conversation_id and c.assistant_id = p_assistant_id
       and c.owner_user_id = p_user_id and c.visitor_token_hash = p_visitor_token_sha256
       and c.commerce_business_id = p_business_id and c.commerce_customer_id is not null;
    if not found then return null; end if;

    select * into v_customer
      from public.oria_commerce_customers c
     where c.id = v_conversation.commerce_customer_id and c.business_id = p_business_id;
    if not found then return null; end if;

    select * into v_memory
      from public.oria_commerce_assistant_customer_memory m
     where m.business_id = p_business_id and m.assistant_id = p_assistant_id
       and m.customer_id = v_customer.id;

    select coalesce(jsonb_agg(
               jsonb_build_object('role', recent.role, 'sender_type', recent.sender_type,
                                  'content', recent.content, 'created_at', recent.created_at)
               order by recent.created_at
           ), '[]'::jsonb)
      into v_recent
      from (
          select m.role, m.sender_type, m.content, m.created_at
            from public.oria_assistant_messages m
            join public.oria_assistant_conversations c on c.id = m.conversation_id
           where c.assistant_id = p_assistant_id
             and c.commerce_business_id = p_business_id
             and c.commerce_customer_id = v_customer.id
             and c.id <> p_conversation_id
             and m.role in ('user', 'assistant')
           order by m.created_at desc
           limit 12
      ) recent;

    return jsonb_build_object(
        'customer_id', v_customer.id,
        'display_name', v_customer.display_name,
        'attributes', coalesce(v_memory.attributes, '{}'::jsonb),
        'memory_summary', v_memory.memory_summary,
        'recent_messages', v_recent
    );
end;
$function$;

create or replace function public.oria_commerce_assistant_owner_inbox_list_v1(
    p_user_id uuid,
    p_assistant_id uuid default null,
    p_limit integer default 30,
    p_offset integer default 0
) returns jsonb
language plpgsql
security definer
set search_path = pg_catalog, public
as $function$
declare
    v_rows jsonb;
begin
    if p_user_id is null or p_limit < 1 or p_limit > 100 or p_offset < 0 then
        raise exception 'Invalid Assistant inbox pagination' using errcode = '22023';
    end if;

    if p_assistant_id is not null and not exists (
        select 1 from public.oria_assistants a
         where a.id = p_assistant_id and a.owner_user_id = p_user_id
    ) then
        raise exception 'Assistant not owned by user' using errcode = '42501';
    end if;

    select coalesce(jsonb_agg(q.payload order by q.created_at desc), '[]'::jsonb)
      into v_rows
      from (
          select c.created_at,
                 jsonb_build_object(
                     'conversation_id', c.id,
                     'assistant_id', c.assistant_id,
                     'assistant_name', a.name,
                     'customer_id', c.commerce_customer_id,
                     'customer_name', coalesce(cu.display_name, 'Visiteur'),
                     'created_at', c.created_at,
                     'human_takeover_active', c.human_takeover_active,
                     'last_message', (
                         select jsonb_build_object(
                             'role', m.role, 'sender_type', m.sender_type,
                             'content', left(m.content, 260), 'created_at', m.created_at
                         )
                           from public.oria_assistant_messages m
                          where m.conversation_id = c.id
                          order by m.created_at desc
                          limit 1
                     )
                 ) as payload
            from public.oria_assistant_conversations c
            join public.oria_assistants a on a.id = c.assistant_id
            left join public.oria_commerce_customers cu
              on cu.id = c.commerce_customer_id and cu.business_id = c.commerce_business_id
           where c.owner_user_id = p_user_id
             and (p_assistant_id is null or c.assistant_id = p_assistant_id)
           order by c.created_at desc
           limit p_limit offset p_offset
      ) q;

    return jsonb_build_object('success', true, 'conversations', v_rows);
end;
$function$;

create or replace function public.oria_commerce_assistant_owner_conversation_get_v1(
    p_user_id uuid,
    p_conversation_id uuid
) returns jsonb
language plpgsql
security definer
set search_path = pg_catalog, public
as $function$
declare
    v_conversation public.oria_assistant_conversations%rowtype;
    v_assistant public.oria_assistants%rowtype;
    v_customer public.oria_commerce_customers%rowtype;
    v_messages jsonb;
begin
    select * into v_conversation
      from public.oria_assistant_conversations c
     where c.id = p_conversation_id and c.owner_user_id = p_user_id;
    if not found then raise exception 'Assistant conversation not found' using errcode = 'P0002'; end if;

    select * into v_assistant
      from public.oria_assistants a
     where a.id = v_conversation.assistant_id and a.owner_user_id = p_user_id;
    if not found then raise exception 'Assistant conversation is not owned by user' using errcode = '42501'; end if;

    if v_conversation.commerce_customer_id is not null then
        select * into v_customer
          from public.oria_commerce_customers cu
         where cu.id = v_conversation.commerce_customer_id
           and cu.business_id = v_conversation.commerce_business_id;
    end if;

    select coalesce(jsonb_agg(
               jsonb_build_object('id', m.id, 'role', m.role, 'sender_type', m.sender_type,
                                  'content', m.content, 'created_at', m.created_at)
               order by m.created_at
           ), '[]'::jsonb)
      into v_messages
      from public.oria_assistant_messages m
     where m.conversation_id = p_conversation_id;

    return jsonb_build_object(
        'success', true,
        'conversation', jsonb_build_object(
            'conversation_id', v_conversation.id,
            'assistant_id', v_assistant.id,
            'assistant_name', v_assistant.name,
            'customer_id', v_conversation.commerce_customer_id,
            'customer_name', coalesce(v_customer.display_name, 'Visiteur'),
            'business_id', v_conversation.commerce_business_id,
            'human_takeover_active', v_conversation.human_takeover_active,
            'created_at', v_conversation.created_at
        ),
        'messages', v_messages
    );
end;
$function$;

create or replace function public.oria_commerce_assistant_owner_message_send_v1(
    p_user_id uuid,
    p_conversation_id uuid,
    p_content text
) returns jsonb
language plpgsql
security definer
set search_path = pg_catalog, public
as $function$
declare
    v_conversation public.oria_assistant_conversations%rowtype;
    v_message public.oria_assistant_messages%rowtype;
begin
    if p_content is null or char_length(btrim(p_content)) < 1 or char_length(p_content) > 6000 then
        raise exception 'Invalid owner message content' using errcode = '22023';
    end if;

    select * into v_conversation
      from public.oria_assistant_conversations c
     where c.id = p_conversation_id and c.owner_user_id = p_user_id
     for update;
    if not found then raise exception 'Assistant conversation not found' using errcode = 'P0002'; end if;

    if not exists (
        select 1 from public.oria_assistants a
         where a.id = v_conversation.assistant_id and a.owner_user_id = p_user_id
           and a.archived_at is null
    ) then
        raise exception 'Assistant conversation is not writable' using errcode = '42501';
    end if;

    update public.oria_assistant_conversations
       set human_takeover_active = true,
           human_takeover_at = now(),
           human_takeover_by_user_id = p_user_id
     where id = p_conversation_id;

    insert into public.oria_assistant_messages
        (conversation_id, owner_user_id, role, sender_type, content)
    values
        (p_conversation_id, p_user_id, 'assistant', 'owner', btrim(p_content))
    returning * into v_message;

    if v_conversation.commerce_customer_id is not null
       and v_conversation.commerce_business_id is not null then
        insert into public.oria_commerce_customer_activities
            (business_id, customer_id, activity_type, channel, direction,
             subject, content, created_by_user_id)
        values
            (v_conversation.commerce_business_id, v_conversation.commerce_customer_id,
             'message', 'web', 'outbound', 'Message du propriétaire',
             left(btrim(p_content), 6000), p_user_id);
        update public.oria_commerce_customers
           set updated_at = now()
         where id = v_conversation.commerce_customer_id
           and business_id = v_conversation.commerce_business_id;
    end if;

    return jsonb_build_object(
        'success', true,
        'message', jsonb_build_object(
            'id', v_message.id, 'role', v_message.role, 'sender_type', v_message.sender_type,
            'content', v_message.content, 'created_at', v_message.created_at
        ),
        'human_takeover_active', true
    );
end;
$function$;

create or replace function public.oria_commerce_assistant_owner_takeover_set_v1(
    p_user_id uuid,
    p_conversation_id uuid,
    p_active boolean
) returns jsonb
language plpgsql
security definer
set search_path = pg_catalog, public
as $function$
declare
    v_conversation public.oria_assistant_conversations%rowtype;
begin
    if p_active is null then
        raise exception 'Missing takeover state' using errcode = '22023';
    end if;

    select * into v_conversation
      from public.oria_assistant_conversations c
     where c.id = p_conversation_id and c.owner_user_id = p_user_id
     for update;
    if not found then raise exception 'Assistant conversation not found' using errcode = 'P0002'; end if;

    if not exists (
        select 1 from public.oria_assistants a
         where a.id = v_conversation.assistant_id and a.owner_user_id = p_user_id
           and a.archived_at is null
    ) then
        raise exception 'Assistant conversation is not writable' using errcode = '42501';
    end if;

    update public.oria_assistant_conversations
       set human_takeover_active = p_active,
           human_takeover_at = case when p_active then now() else null end,
           human_takeover_by_user_id = case when p_active then p_user_id else null end
     where id = p_conversation_id;

    return jsonb_build_object('success', true, 'human_takeover_active', p_active);
end;
$function$;

revoke all on function public.oria_commerce_assistant_customer_context_get_v1(uuid,uuid,uuid,uuid,text)
    from public, anon, authenticated;
revoke all on function public.oria_commerce_assistant_owner_inbox_list_v1(uuid,uuid,integer,integer)
    from public, anon, authenticated;
revoke all on function public.oria_commerce_assistant_owner_conversation_get_v1(uuid,uuid)
    from public, anon, authenticated;
revoke all on function public.oria_commerce_assistant_owner_message_send_v1(uuid,uuid,text)
    from public, anon, authenticated;
revoke all on function public.oria_commerce_assistant_owner_takeover_set_v1(uuid,uuid,boolean)
    from public, anon, authenticated;

grant execute on function public.oria_commerce_assistant_customer_context_get_v1(uuid,uuid,uuid,uuid,text)
    to service_role;
grant execute on function public.oria_commerce_assistant_owner_inbox_list_v1(uuid,uuid,integer,integer)
    to service_role;
grant execute on function public.oria_commerce_assistant_owner_conversation_get_v1(uuid,uuid)
    to service_role;
grant execute on function public.oria_commerce_assistant_owner_message_send_v1(uuid,uuid,text)
    to service_role;
grant execute on function public.oria_commerce_assistant_owner_takeover_set_v1(uuid,uuid,boolean)
    to service_role;


create or replace function public.oria_commerce_assistant_visitor_message_send_v1(
    p_assistant_id uuid,
    p_conversation_id uuid,
    p_visitor_token_sha256 text,
    p_content text
) returns jsonb
language plpgsql
security definer
set search_path = pg_catalog, public
as $function$
declare
    v_conversation public.oria_assistant_conversations%rowtype;
    v_message public.oria_assistant_messages%rowtype;
begin
    if p_content is null or char_length(btrim(p_content)) < 1 or char_length(p_content) > 8000 then
        raise exception 'Invalid visitor message content' using errcode = '22023';
    end if;

    select * into v_conversation
      from public.oria_assistant_conversations c
     where c.id = p_conversation_id and c.assistant_id = p_assistant_id
       and c.visitor_token_hash = p_visitor_token_sha256
     for update;
    if not found then raise exception 'Visitor conversation not found' using errcode = '42501'; end if;
    if v_conversation.human_takeover_active is not true then
        raise exception 'Owner is not handling this conversation' using errcode = '55000';
    end if;

    insert into public.oria_assistant_messages
        (conversation_id, owner_user_id, role, sender_type, content)
    values
        (p_conversation_id, v_conversation.owner_user_id, 'user', 'visitor', btrim(p_content))
    returning * into v_message;

    if v_conversation.commerce_customer_id is not null
       and v_conversation.commerce_business_id is not null then
        insert into public.oria_commerce_customer_activities
            (business_id, customer_id, activity_type, channel, direction,
             subject, content, created_by_user_id)
        values
            (v_conversation.commerce_business_id, v_conversation.commerce_customer_id,
             'message', 'web', 'inbound', 'Message client pendant intervention humaine',
             left(btrim(p_content), 6000), v_conversation.owner_user_id);
    end if;

    return jsonb_build_object(
        'success', true,
        'message', jsonb_build_object(
            'id', v_message.id, 'role', v_message.role, 'sender_type', v_message.sender_type,
            'content', v_message.content, 'created_at', v_message.created_at
        ),
        'human_takeover_active', true,
        'owner_reply_pending', true
    );
end;
$function$;

revoke all on function public.oria_commerce_assistant_visitor_message_send_v1(uuid,uuid,text,text)
    from public, anon, authenticated;
grant execute on function public.oria_commerce_assistant_visitor_message_send_v1(uuid,uuid,text,text)
    to service_role;


create or replace function public.oria_commerce_assistant_request_upsert_v2(
    p_user_id uuid,
    p_assistant_id uuid,
    p_business_id uuid,
    p_request_id uuid
) returns jsonb
language plpgsql
security definer
set search_path = pg_catalog, public
as $function$
declare
    v_assistant public.oria_assistants%rowtype;
    v_business public.oria_commerce_businesses%rowtype;
    v_request public.oria_assistant_requests%rowtype;
    v_conversation public.oria_assistant_conversations%rowtype;
    v_link public.oria_commerce_assistant_request_links%rowtype;
    v_customer public.oria_commerce_customers%rowtype;
    v_customer_id uuid;
    v_result jsonb;
begin
    if p_user_id is null or p_assistant_id is null or p_business_id is null or p_request_id is null then
        raise exception 'Missing assistant Commerce link parameters' using errcode = '22023';
    end if;

    perform pg_advisory_xact_lock(hashtext(p_request_id::text), hashtext('oria-assistant-commerce-request'));

    select * into v_assistant from public.oria_assistants a
     where a.id = p_assistant_id and a.owner_user_id = p_user_id
       and a.commerce_business_id = p_business_id and a.archived_at is null;
    if not found then raise exception 'Assistant Commerce business link mismatch' using errcode = '42501'; end if;

    select * into v_business from public.oria_commerce_businesses b
     where b.id = p_business_id and b.owner_user_id = p_user_id;
    if not found or v_business.archived_at is not null then
        raise exception 'Commerce business unavailable' using errcode = '42501';
    end if;

    select * into v_request from public.oria_assistant_requests r
     where r.id = p_request_id and r.owner_user_id = p_user_id and r.assistant_id = p_assistant_id
     for update;
    if not found then raise exception 'Assistant request not found' using errcode = 'P0002'; end if;

    select * into v_link from public.oria_commerce_assistant_request_links l
     where l.request_id = p_request_id;
    if found then
        if v_link.business_id <> p_business_id or v_link.assistant_id <> p_assistant_id
           or v_link.owner_user_id <> p_user_id then
            raise exception 'Assistant request linked to another business' using errcode = '42501';
        end if;
        select * into v_customer from public.oria_commerce_customers cu
         where cu.id = v_link.customer_id and cu.business_id = p_business_id;
        return jsonb_build_object('linked', true, 'already_linked', true,
                                  'request_id', p_request_id, 'business_id', p_business_id,
                                  'customer', to_jsonb(v_customer));
    end if;

    select * into v_conversation from public.oria_assistant_conversations c
     where c.id = v_request.conversation_id and c.assistant_id = p_assistant_id
       and c.owner_user_id = p_user_id
     for update;
    if not found then raise exception 'Assistant conversation not found' using errcode = 'P0002'; end if;

    v_customer_id := v_conversation.commerce_customer_id;
    if v_customer_id is null or v_conversation.commerce_business_id <> p_business_id then
        -- Legacy conversations without a C6 session profile keep the established C1 behavior.
        select public.oria_commerce_assistant_request_upsert_v1(
            p_user_id, p_assistant_id, p_business_id, p_request_id
        ) into v_result;
        return v_result;
    end if;

    select * into v_customer from public.oria_commerce_customers cu
     where cu.id = v_customer_id and cu.business_id = p_business_id
     for update;
    if not found then raise exception 'Provisional CRM customer not found' using errcode = 'P0002'; end if;

    if v_customer.display_name = 'Visiteur ORIA' then
        update public.oria_commerce_customers
           set display_name = left(btrim(v_request.customer_name), 160),
               updated_at = now()
         where id = v_customer_id and business_id = p_business_id;
    end if;

    insert into public.oria_commerce_assistant_request_links
        (request_id, owner_user_id, assistant_id, conversation_id, business_id, customer_id)
    values
        (p_request_id, p_user_id, p_assistant_id, v_request.conversation_id, p_business_id, v_customer_id)
    returning * into v_link;

    insert into public.oria_commerce_customer_activities
        (business_id, customer_id, activity_type, channel, direction, subject, content, created_by_user_id)
    values
        (p_business_id, v_customer_id, 'request', 'web', 'inbound',
         left(coalesce(v_request.request_type, 'Demande reçue via assistant'), 180),
         left(coalesce(v_request.summary, '') ||
             case when v_request.customer_details is not null and v_request.customer_details <> '{}'::jsonb
                  then E'\n\nInformations complémentaires : ' || left(v_request.customer_details::text, 1800)
                  else '' end, 6000),
         p_user_id);

    update public.oria_commerce_assistant_customer_memory
       set attributes = attributes || jsonb_strip_nulls(jsonb_build_object(
               'customer_name', nullif(btrim(v_request.customer_name), ''),
               'email_candidate', nullif(lower(btrim(coalesce(v_request.customer_email, ''))), ''),
               'phone_candidate', nullif(btrim(v_request.customer_phone), '')
           )),
           last_conversation_id = v_request.conversation_id,
           last_seen_at = now(),
           updated_at = now()
     where business_id = p_business_id and assistant_id = p_assistant_id
       and customer_id = v_customer_id;

    select * into v_customer from public.oria_commerce_customers cu
     where cu.id = v_customer_id and cu.business_id = p_business_id;
    return jsonb_build_object('linked', true, 'already_linked', false,
                              'request_id', p_request_id, 'business_id', p_business_id,
                              'customer', to_jsonb(v_customer));
end;
$function$;

revoke all on function public.oria_commerce_assistant_request_upsert_v2(uuid,uuid,uuid,uuid)
    from public, anon, authenticated;
grant execute on function public.oria_commerce_assistant_request_upsert_v2(uuid,uuid,uuid,uuid)
    to service_role;

alter table public.oria_commerce_assistant_ticket_orders
    add column if not exists assistant_customer_id uuid;

do $ticket_customer_fk$
begin
    if not exists (
        select 1 from pg_catalog.pg_constraint
         where conname = 'oria_commerce_assistant_ticket_orders_customer_fk'
           and conrelid = 'public.oria_commerce_assistant_ticket_orders'::regclass
    ) then
        alter table public.oria_commerce_assistant_ticket_orders
            add constraint oria_commerce_assistant_ticket_orders_customer_fk
            foreign key (assistant_customer_id, business_id)
            references public.oria_commerce_customers(id, business_id) on delete restrict;
    end if;
end;
$ticket_customer_fk$;

create or replace function public.oria_commerce_assistant_ticket_customer_link_v1(
    p_assistant_id uuid,
    p_conversation_id uuid,
    p_visitor_token_sha256 text,
    p_order_id uuid
) returns jsonb
language plpgsql
security definer
set search_path = pg_catalog, public
as $function$
declare
    v_conversation public.oria_assistant_conversations%rowtype;
    v_mapping public.oria_commerce_assistant_ticket_orders%rowtype;
begin
    select * into v_conversation
      from public.oria_assistant_conversations c
     where c.id = p_conversation_id and c.assistant_id = p_assistant_id
       and c.visitor_token_hash = p_visitor_token_sha256
       and c.commerce_customer_id is not null and c.commerce_business_id is not null;
    if not found then return jsonb_build_object('linked', false, 'reason', 'customer_profile_unavailable'); end if;

    select * into v_mapping
      from public.oria_commerce_assistant_ticket_orders m
     where m.assistant_id = p_assistant_id and m.conversation_id = p_conversation_id
       and m.order_id = p_order_id and m.business_id = v_conversation.commerce_business_id
     for update;
    if not found then raise exception 'Assistant ticket order not found' using errcode = 'P0002'; end if;

    if v_mapping.assistant_customer_id is not null
       and v_mapping.assistant_customer_id <> v_conversation.commerce_customer_id then
        raise exception 'Assistant ticket order already linked to another customer' using errcode = '42501';
    end if;

    update public.oria_commerce_assistant_ticket_orders
       set assistant_customer_id = v_conversation.commerce_customer_id
     where order_id = p_order_id;

    return jsonb_build_object('linked', true, 'customer_id', v_conversation.commerce_customer_id,
                              'order_id', p_order_id);
end;
$function$;

revoke all on function public.oria_commerce_assistant_ticket_customer_link_v1(uuid,uuid,text,uuid)
    from public, anon, authenticated;
grant execute on function public.oria_commerce_assistant_ticket_customer_link_v1(uuid,uuid,text,uuid)
    to service_role;

commit;
