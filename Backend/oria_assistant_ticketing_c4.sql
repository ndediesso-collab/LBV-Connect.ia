-- ORIA Assistant -> Commerce C3 ticketing bridge.
-- Apply after ORIA Commerce C3, Assistant public-commerce C1 and public-documents C1.
-- All ticket transactions continue through the existing C3 order/payment/stock RPCs.

begin;

create table if not exists public.oria_commerce_assistant_ticket_orders (
    id uuid primary key default gen_random_uuid(),
    assistant_id uuid not null references public.oria_assistants(id) on delete restrict,
    conversation_id uuid not null references public.oria_assistant_conversations(id) on delete restrict,
    business_id uuid not null,
    event_id uuid not null,
    order_id uuid not null unique references public.oria_commerce_ticket_orders(id) on delete restrict,
    request_id uuid not null,
    visitor_token_sha256 text not null check (visitor_token_sha256 ~ '^[0-9a-f]{64}$'),
    payload_sha256 text not null check (payload_sha256 ~ '^[0-9a-f]{64}$'),
    created_at timestamptz not null default now(),
    constraint oria_commerce_assistant_ticket_orders_event_fk
        foreign key (event_id, business_id)
        references public.oria_commerce_events(id, business_id) on delete restrict,
    constraint oria_commerce_assistant_ticket_orders_request_unique
        unique (assistant_id, conversation_id, request_id)
);

create index if not exists oria_commerce_assistant_ticket_orders_conversation_idx
    on public.oria_commerce_assistant_ticket_orders (assistant_id, conversation_id, created_at desc);

alter table public.oria_commerce_assistant_ticket_orders enable row level security;
revoke all on table public.oria_commerce_assistant_ticket_orders
    from public, anon, authenticated, service_role;

-- The existing private document table also hosts ticket PDFs issued by the C3
-- engine. Generic Assistant-request documents keep their request_id unchanged.
alter table public.oria_commerce_assistant_documents
    alter column request_id drop not null;
alter table public.oria_commerce_assistant_documents
    add column if not exists ticket_order_id uuid
    references public.oria_commerce_ticket_orders(id) on delete restrict;

create unique index if not exists oria_commerce_assistant_documents_ticket_order_unique
    on public.oria_commerce_assistant_documents (ticket_order_id)
    where ticket_order_id is not null and status = 'published';

create or replace function public.oria_commerce_assistant_public_events_v1(p_slug text)
returns jsonb
language plpgsql
security definer
set search_path = pg_catalog, public
as $function$
declare
    v_business_id uuid;
    v_result jsonb;
begin
    select a.commerce_business_id into v_business_id
      from public.oria_assistants a
     where a.slug = p_slug
       and a.is_public = true
       and a.archived_at is null
     limit 1;
    if not found then
        raise exception 'Public assistant not found' using errcode = 'P0002';
    end if;
    if v_business_id is null then
        return '[]'::jsonb;
    end if;

    select coalesce(
        jsonb_agg(public.oria_commerce_event_public_get_v1(e.slug) order by e.starts_at, e.created_at),
        '[]'::jsonb
    ) into v_result
      from public.oria_commerce_events e
     where e.business_id = v_business_id
       and e.status = 'published'
       and (e.ends_at is null or e.ends_at >= now());

    return v_result;
end;
$function$;

create or replace function public.oria_commerce_assistant_ticket_order_create_v1(
    p_slug text,
    p_assistant_id uuid,
    p_conversation_id uuid,
    p_visitor_token_sha256 text,
    p_request_id uuid,
    p_payload_sha256 text,
    p_ticket_type_id uuid,
    p_quantity integer,
    p_buyer_name text,
    p_buyer_phone text,
    p_buyer_email text,
    p_payment_method text,
    p_access_token_sha256 text
) returns jsonb
language plpgsql
security definer
set search_path = pg_catalog, public
as $function$
declare
    v_assistant public.oria_assistants%rowtype;
    v_conversation public.oria_assistant_conversations%rowtype;
    v_event public.oria_commerce_events%rowtype;
    v_event_id uuid;
    v_existing public.oria_commerce_assistant_ticket_orders%rowtype;
    v_order public.oria_commerce_ticket_orders%rowtype;
    v_type public.oria_commerce_ticket_types%rowtype;
    v_created jsonb;
begin
    if p_visitor_token_sha256 is null or p_visitor_token_sha256 !~ '^[0-9a-f]{64}$'
       or p_payload_sha256 is null or p_payload_sha256 !~ '^[0-9a-f]{64}$'
       or p_access_token_sha256 is null or p_access_token_sha256 !~ '^[0-9a-f]{64}$'
       or p_request_id is null then
        raise exception 'Invalid assistant ticketing session' using errcode = '22023';
    end if;

    select * into v_assistant
      from public.oria_assistants a
     where a.id = p_assistant_id
       and a.slug = p_slug
       and a.is_public = true
       and a.archived_at is null
     limit 1;
    if not found or v_assistant.commerce_business_id is null then
        raise exception 'Ticketing is not enabled for this assistant' using errcode = '55000';
    end if;

    select * into v_conversation
      from public.oria_assistant_conversations c
     where c.id = p_conversation_id
       and c.assistant_id = p_assistant_id
       and c.owner_user_id = v_assistant.owner_user_id
       and c.visitor_token_hash = p_visitor_token_sha256
     for update;
    if not found then
        raise exception 'Visitor conversation not found' using errcode = '42501';
    end if;

    -- Serialize retries for the same conversation/request pair.
    perform pg_advisory_xact_lock(hashtext(p_conversation_id::text), hashtext(p_request_id::text));

    select * into v_existing
      from public.oria_commerce_assistant_ticket_orders m
     where m.assistant_id = p_assistant_id
       and m.conversation_id = p_conversation_id
       and m.request_id = p_request_id
     for update;
    if found then
        if v_existing.visitor_token_sha256 <> p_visitor_token_sha256
           or v_existing.payload_sha256 <> p_payload_sha256 then
            raise exception 'Assistant ticket request id was already used' using errcode = '55000';
        end if;
        select * into v_order
          from public.oria_commerce_ticket_orders o
         where o.id = v_existing.order_id;
        select * into v_event from public.oria_commerce_events e where e.id = v_order.event_id;
        select * into v_type from public.oria_commerce_ticket_types t where t.id = v_order.ticket_type_id;
        return jsonb_build_object(
            'order', jsonb_build_object(
                'id', v_order.id,
                'reference', v_order.reference,
                'buyer_name', v_order.buyer_name,
                'buyer_phone', v_order.buyer_phone,
                'quantity', v_order.quantity,
                'unit_price', v_order.unit_price,
                'total_amount', v_order.total_amount,
                'currency', v_order.currency,
                'payment_method', v_order.payment_method,
                'payment_status', v_order.payment_status,
                'payment_reference', v_order.payment_reference,
                'expires_at', v_order.expires_at,
                'event_title', v_event.title,
                'ticket_type_name', v_type.name,
                'airtel_money_number', v_event.airtel_money_number,
                'moov_money_number', v_event.moov_money_number,
                'payment_instructions', v_event.payment_instructions
            ),
            'replayed', true
        );
    end if;

    -- Resolve the selected ticket category inside this assistant's linked business.
    -- Lock the parent event first, matching C3's lock order and avoiding checkout deadlocks.
    select t.event_id into v_event_id
      from public.oria_commerce_ticket_types t
     where t.id = p_ticket_type_id
       and t.business_id = v_assistant.commerce_business_id
       and t.is_active = true;
    if not found then
        raise exception 'Ticket type is not available in this assistant business' using errcode = 'P0002';
    end if;

    select * into v_event
      from public.oria_commerce_events e
     where e.id = v_event_id
       and e.business_id = v_assistant.commerce_business_id
       and e.status = 'published'
     for update;
    if not found then
        raise exception 'No published event is attached to this assistant business' using errcode = 'P0002';
    end if;

    select * into v_type
      from public.oria_commerce_ticket_types t
     where t.id = p_ticket_type_id
       and t.event_id = v_event.id
       and t.business_id = v_event.business_id
       and t.is_active = true
     for update;
    if not found then
        raise exception 'Ticket type is not available' using errcode = 'P0002';
    end if;

    -- This is the existing C3 public checkout: price, stock and reservation are
    -- calculated by the same transaction as purchases made on /e/{slug}.
    v_created := public.oria_commerce_public_order_create_v1(
        v_event.slug,
        p_ticket_type_id,
        p_quantity,
        p_buyer_name,
        p_buyer_phone,
        p_buyer_email,
        p_payment_method,
        p_access_token_sha256
    );

    select * into v_order
      from public.oria_commerce_ticket_orders o
     where o.access_token_sha256 = p_access_token_sha256
       and o.event_id = v_event.id
     for update;
    if not found then
        raise exception 'Created ticket order could not be recovered' using errcode = 'P0002';
    end if;

    update public.oria_commerce_ticket_orders
       set source = 'assistant', updated_at = now()
     where id = v_order.id;

    insert into public.oria_commerce_assistant_ticket_orders (
        assistant_id, conversation_id, business_id, event_id, order_id,
        request_id, visitor_token_sha256, payload_sha256
    ) values (
        p_assistant_id, p_conversation_id, v_event.business_id, v_event.id, v_order.id,
        p_request_id, p_visitor_token_sha256, p_payload_sha256
    );

    return jsonb_build_object('order', v_created, 'replayed', false);
end;
$function$;

create or replace function public.oria_commerce_assistant_ticket_orders_list_v1(
    p_assistant_id uuid,
    p_conversation_id uuid,
    p_visitor_token_sha256 text
) returns jsonb
language plpgsql
security definer
set search_path = pg_catalog, public
as $function$
declare
    v_result jsonb;
begin
    if p_visitor_token_sha256 is null or p_visitor_token_sha256 !~ '^[0-9a-f]{64}$' then
        raise exception 'Visitor session invalid' using errcode = '42501';
    end if;
    if not exists (
        select 1 from public.oria_assistant_conversations c
         where c.id = p_conversation_id
           and c.assistant_id = p_assistant_id
           and c.visitor_token_hash = p_visitor_token_sha256
    ) then
        raise exception 'Visitor conversation not found' using errcode = '42501';
    end if;

    select coalesce(jsonb_agg(jsonb_build_object(
        'order_id', o.id,
        'event_id', e.id,
        'event_title', e.title,
        'event_slug', e.slug,
        'ticket_type_id', t.id,
        'ticket_type_name', t.name,
        'quantity', o.quantity,
        'unit_price', o.unit_price,
        'total_amount', o.total_amount,
        'currency', o.currency,
        'payment_method', o.payment_method,
        'payment_status', o.payment_status,
        'payment_reference', o.payment_reference,
        'reference', o.reference,
        'expires_at', o.expires_at,
        'created_at', o.created_at,
        'airtel_money_number', e.airtel_money_number,
        'moov_money_number', e.moov_money_number,
        'payment_instructions', e.payment_instructions,
        'document', case when d.id is null then null else jsonb_build_object(
            'id', d.id, 'title', d.title, 'file_name', d.file_name, 'published_at', d.published_at
        ) end
    ) order by o.created_at desc), '[]'::jsonb) into v_result
      from public.oria_commerce_assistant_ticket_orders m
      join public.oria_commerce_ticket_orders o on o.id = m.order_id
      join public.oria_commerce_events e on e.id = o.event_id
      join public.oria_commerce_ticket_types t on t.id = o.ticket_type_id
      left join public.oria_commerce_assistant_documents d
        on d.ticket_order_id = o.id and d.status = 'published'
     where m.assistant_id = p_assistant_id
       and m.conversation_id = p_conversation_id
       and m.visitor_token_sha256 = p_visitor_token_sha256;
    return v_result;
end;
$function$;

create or replace function public.oria_commerce_assistant_ticket_payment_submit_v1(
    p_assistant_id uuid,
    p_conversation_id uuid,
    p_visitor_token_sha256 text,
    p_order_id uuid,
    p_payment_reference text,
    p_payer_phone text
) returns jsonb
language plpgsql
security definer
set search_path = pg_catalog, public
as $function$
declare
    v_order public.oria_commerce_ticket_orders%rowtype;
    v_result jsonb;
begin
    if p_visitor_token_sha256 is null or p_visitor_token_sha256 !~ '^[0-9a-f]{64}$' then
        raise exception 'Visitor session invalid' using errcode = '42501';
    end if;
    if not exists (
        select 1 from public.oria_assistant_conversations c
         where c.id = p_conversation_id
           and c.assistant_id = p_assistant_id
           and c.visitor_token_hash = p_visitor_token_sha256
    ) then
        raise exception 'Visitor conversation not found' using errcode = '42501';
    end if;
    select o.* into v_order
      from public.oria_commerce_assistant_ticket_orders m
      join public.oria_commerce_ticket_orders o on o.id = m.order_id
     where m.assistant_id = p_assistant_id
       and m.conversation_id = p_conversation_id
       and m.visitor_token_sha256 = p_visitor_token_sha256
       and o.id = p_order_id
     for update of o;
    if not found then
        raise exception 'Assistant ticket order not found' using errcode = 'P0002';
    end if;
    v_result := public.oria_commerce_public_order_submit_payment_v1(
        v_order.access_token_sha256,
        p_payment_reference,
        p_payer_phone
    );
    return jsonb_build_object('order_id', v_order.id, 'order', v_result);
end;
$function$;

create or replace function public.oria_commerce_assistant_documents_list_for_visitor_v1(
    p_assistant_id uuid,
    p_conversation_id uuid,
    p_visitor_token_sha256 text
) returns jsonb
language plpgsql
security definer
set search_path = pg_catalog, public
as $function$
declare
    v_result jsonb;
begin
    if p_visitor_token_sha256 is null or p_visitor_token_sha256 !~ '^[0-9a-f]{64}    p_user_id uuid,
    p_event_id uuid,
    p_order_id uuid
) returns jsonb
language plpgsql
security definer
set search_path = pg_catalog, public
as $function$
declare
    v_order public.oria_commerce_ticket_orders%rowtype;
    v_link public.oria_commerce_assistant_ticket_orders%rowtype;
    v_role text;
    v_document public.oria_commerce_assistant_documents%rowtype;
begin
    select * into v_order from public.oria_commerce_ticket_orders o
     where o.id = p_order_id and o.event_id = p_event_id;
    if not found then raise exception 'Ticket order not found' using errcode = 'P0002'; end if;
    select m.role into v_role from public.oria_commerce_members m
     where m.business_id = v_order.business_id and m.user_id = p_user_id and m.status = 'active'
     for update;
    if not found or v_role not in ('owner', 'admin', 'operator') then
        raise exception 'Commerce write membership required' using errcode = '42501';
    end if;
    if v_order.payment_status <> 'paid' or v_order.source <> 'assistant' or v_order.customer_id is null then
        raise exception 'Paid assistant ticket order is required' using errcode = '55000';
    end if;
    select * into v_link from public.oria_commerce_assistant_ticket_orders m
     where m.order_id = p_order_id and m.event_id = p_event_id;
    if not found then raise exception 'Assistant ticket conversation link not found' using errcode = 'P0002'; end if;

    select * into v_document from public.oria_commerce_assistant_documents d
     where d.ticket_order_id = p_order_id and d.status = 'published'
     limit 1;

    return jsonb_build_object(
        'business_id', v_order.business_id,
        'customer_id', v_order.customer_id,
        'assistant_id', v_link.assistant_id,
        'conversation_id', v_link.conversation_id,
        'order_id', v_order.id,
        'event_title', (select e.title from public.oria_commerce_events e where e.id = v_order.event_id),
        'document', case when v_document.id is null then null else jsonb_build_object(
            'id', v_document.id, 'file_name', v_document.file_name,
            'title', v_document.title, 'storage_path', v_document.storage_path
        ) end
    );
end;
$function$;

create or replace function public.oria_commerce_assistant_ticket_document_publish_v1(
    p_user_id uuid,
    p_event_id uuid,
    p_order_id uuid,
    p_document_id uuid,
    p_title text,
    p_file_name text,
    p_storage_path text
) returns jsonb
language plpgsql
security definer
set search_path = pg_catalog, public
as $function$
declare
    v_order public.oria_commerce_ticket_orders%rowtype;
    v_link public.oria_commerce_assistant_ticket_orders%rowtype;
    v_document public.oria_commerce_assistant_documents%rowtype;
    v_role text;
begin
    select * into v_order from public.oria_commerce_ticket_orders o
     where o.id = p_order_id and o.event_id = p_event_id;
    if not found then raise exception 'Ticket order not found' using errcode = 'P0002'; end if;
    select m.role into v_role from public.oria_commerce_members m
     where m.business_id = v_order.business_id and m.user_id = p_user_id and m.status = 'active'
     for update;
    if not found or v_role not in ('owner', 'admin', 'operator') then
        raise exception 'Commerce write membership required' using errcode = '42501';
    end if;
    if v_order.payment_status <> 'paid' or v_order.source <> 'assistant' or v_order.customer_id is null then
        raise exception 'Paid assistant ticket order is required' using errcode = '55000';
    end if;
    select * into v_link from public.oria_commerce_assistant_ticket_orders m
     where m.order_id = p_order_id and m.event_id = p_event_id;
    if not found then raise exception 'Assistant ticket conversation link not found' using errcode = 'P0002'; end if;
    if p_title is null or char_length(btrim(p_title)) not between 1 and 160
       or p_file_name is null or char_length(btrim(p_file_name)) not between 1 and 180
       or p_storage_path is null
       or p_storage_path !~ ('^' || v_order.business_id::text || '/' || p_order_id::text || '/' || p_document_id::text || '[.]pdf$') then
        raise exception 'Invalid assistant ticket PDF metadata' using errcode = '22023';
    end if;

    insert into public.oria_commerce_assistant_documents (
        id, business_id, customer_id, assistant_id, conversation_id, request_id, ticket_order_id,
        document_type, title, file_name, storage_path, published_by_user_id
    ) values (
        p_document_id, v_order.business_id, v_order.customer_id, v_link.assistant_id,
        v_link.conversation_id, null, p_order_id, 'ticket',
        btrim(p_title), btrim(p_file_name), p_storage_path, p_user_id
    )
    on conflict (ticket_order_id) where ticket_order_id is not null and status = 'published'
    do nothing
    returning * into v_document;

    if v_document.id is null then
        select * into v_document from public.oria_commerce_assistant_documents d
         where d.ticket_order_id = p_order_id and d.status = 'published'
         limit 1;
    end if;

    return jsonb_build_object(
        'id', v_document.id,
        'ticket_order_id', v_document.ticket_order_id,
        'document_type', v_document.document_type,
        'title', v_document.title,
        'file_name', v_document.file_name,
        'storage_path', v_document.storage_path,
        'published_at', v_document.published_at
    );
end;
$function$;

revoke all on function public.oria_commerce_assistant_public_events_v1(text)
    from public, anon, authenticated;
revoke all on function public.oria_commerce_assistant_ticket_order_create_v1(text,uuid,uuid,text,uuid,text,uuid,integer,text,text,text,text,text)
    from public, anon, authenticated;
revoke all on function public.oria_commerce_assistant_ticket_orders_list_v1(uuid,uuid,text)
    from public, anon, authenticated;
revoke all on function public.oria_commerce_assistant_ticket_payment_submit_v1(uuid,uuid,text,uuid,text,text)
    from public, anon, authenticated;
revoke all on function public.oria_commerce_assistant_documents_list_for_visitor_v1(uuid,uuid,text)
    from public, anon, authenticated;
revoke all on function public.oria_commerce_assistant_ticket_document_context_v1(uuid,uuid,uuid)
    from public, anon, authenticated;
revoke all on function public.oria_commerce_assistant_ticket_document_publish_v1(uuid,uuid,uuid,uuid,text,text,text)
    from public, anon, authenticated;

grant execute on function public.oria_commerce_assistant_public_events_v1(text) to service_role;
grant execute on function public.oria_commerce_assistant_ticket_order_create_v1(text,uuid,uuid,text,uuid,text,uuid,integer,text,text,text,text,text) to service_role;
grant execute on function public.oria_commerce_assistant_ticket_orders_list_v1(uuid,uuid,text) to service_role;
grant execute on function public.oria_commerce_assistant_ticket_payment_submit_v1(uuid,uuid,text,uuid,text,text) to service_role;
grant execute on function public.oria_commerce_assistant_documents_list_for_visitor_v1(uuid,uuid,text) to service_role;
grant execute on function public.oria_commerce_assistant_ticket_document_context_v1(uuid,uuid,uuid) to service_role;
grant execute on function public.oria_commerce_assistant_ticket_document_publish_v1(uuid,uuid,uuid,uuid,text,text,text) to service_role;

comment on table public.oria_commerce_assistant_ticket_orders is
    'Idempotent bridge from one public ORIA Assistant conversation to the shared C3 ticket order engine.';
comment on column public.oria_commerce_ticket_orders.source is
    'Ticket order origin; assistant-originated orders are created by the Assistant bridge but use the same C3 stock, payment and QR flow.';
comment on column public.oria_commerce_assistant_documents.ticket_order_id is
    'Optional C3 ticket order whose paid ticket PDF is published privately in this Assistant conversation.';

commit;
 then
        raise exception 'Visitor session invalid' using errcode = '42501';
    end if;
    if not exists (
        select 1 from public.oria_assistant_conversations c
         where c.id = p_conversation_id
           and c.assistant_id = p_assistant_id
           and c.visitor_token_hash = p_visitor_token_sha256
    ) then
        raise exception 'Visitor conversation not found' using errcode = '42501';
    end if;

    select coalesce(jsonb_agg(jsonb_build_object(
        'id', d.id,
        'document_type', d.document_type,
        'title', d.title,
        'file_name', d.file_name,
        'content_type', d.content_type,
        'published_at', d.published_at,
        'ticket_order_id', d.ticket_order_id
    ) order by d.published_at), '[]'::jsonb)
      into v_result
      from public.oria_commerce_assistant_documents d
     where d.assistant_id = p_assistant_id
       and d.conversation_id = p_conversation_id
       and d.status = 'published';
    return v_result;
end;
$function$;

create or replace function public.oria_commerce_assistant_ticket_document_context_v1(
    p_user_id uuid,
    p_event_id uuid,
    p_order_id uuid
) returns jsonb
language plpgsql
security definer
set search_path = pg_catalog, public
as $function$
declare
    v_order public.oria_commerce_ticket_orders%rowtype;
    v_link public.oria_commerce_assistant_ticket_orders%rowtype;
    v_role text;
    v_document public.oria_commerce_assistant_documents%rowtype;
begin
    select * into v_order from public.oria_commerce_ticket_orders o
     where o.id = p_order_id and o.event_id = p_event_id;
    if not found then raise exception 'Ticket order not found' using errcode = 'P0002'; end if;
    select m.role into v_role from public.oria_commerce_members m
     where m.business_id = v_order.business_id and m.user_id = p_user_id and m.status = 'active'
     for update;
    if not found or v_role not in ('owner', 'admin', 'operator') then
        raise exception 'Commerce write membership required' using errcode = '42501';
    end if;
    if v_order.payment_status <> 'paid' or v_order.source <> 'assistant' or v_order.customer_id is null then
        raise exception 'Paid assistant ticket order is required' using errcode = '55000';
    end if;
    select * into v_link from public.oria_commerce_assistant_ticket_orders m
     where m.order_id = p_order_id and m.event_id = p_event_id;
    if not found then raise exception 'Assistant ticket conversation link not found' using errcode = 'P0002'; end if;

    select * into v_document from public.oria_commerce_assistant_documents d
     where d.ticket_order_id = p_order_id and d.status = 'published'
     limit 1;

    return jsonb_build_object(
        'business_id', v_order.business_id,
        'customer_id', v_order.customer_id,
        'assistant_id', v_link.assistant_id,
        'conversation_id', v_link.conversation_id,
        'order_id', v_order.id,
        'event_title', (select e.title from public.oria_commerce_events e where e.id = v_order.event_id),
        'document', case when v_document.id is null then null else jsonb_build_object(
            'id', v_document.id, 'file_name', v_document.file_name,
            'title', v_document.title, 'storage_path', v_document.storage_path
        ) end
    );
end;
$function$;

create or replace function public.oria_commerce_assistant_ticket_document_publish_v1(
    p_user_id uuid,
    p_event_id uuid,
    p_order_id uuid,
    p_document_id uuid,
    p_title text,
    p_file_name text,
    p_storage_path text
) returns jsonb
language plpgsql
security definer
set search_path = pg_catalog, public
as $function$
declare
    v_order public.oria_commerce_ticket_orders%rowtype;
    v_link public.oria_commerce_assistant_ticket_orders%rowtype;
    v_document public.oria_commerce_assistant_documents%rowtype;
    v_role text;
begin
    select * into v_order from public.oria_commerce_ticket_orders o
     where o.id = p_order_id and o.event_id = p_event_id;
    if not found then raise exception 'Ticket order not found' using errcode = 'P0002'; end if;
    select m.role into v_role from public.oria_commerce_members m
     where m.business_id = v_order.business_id and m.user_id = p_user_id and m.status = 'active'
     for update;
    if not found or v_role not in ('owner', 'admin', 'operator') then
        raise exception 'Commerce write membership required' using errcode = '42501';
    end if;
    if v_order.payment_status <> 'paid' or v_order.source <> 'assistant' or v_order.customer_id is null then
        raise exception 'Paid assistant ticket order is required' using errcode = '55000';
    end if;
    select * into v_link from public.oria_commerce_assistant_ticket_orders m
     where m.order_id = p_order_id and m.event_id = p_event_id;
    if not found then raise exception 'Assistant ticket conversation link not found' using errcode = 'P0002'; end if;
    if p_title is null or char_length(btrim(p_title)) not between 1 and 160
       or p_file_name is null or char_length(btrim(p_file_name)) not between 1 and 180
       or p_storage_path is null
       or p_storage_path !~ ('^' || v_order.business_id::text || '/' || p_order_id::text || '/' || p_document_id::text || '[.]pdf$') then
        raise exception 'Invalid assistant ticket PDF metadata' using errcode = '22023';
    end if;

    insert into public.oria_commerce_assistant_documents (
        id, business_id, customer_id, assistant_id, conversation_id, request_id, ticket_order_id,
        document_type, title, file_name, storage_path, published_by_user_id
    ) values (
        p_document_id, v_order.business_id, v_order.customer_id, v_link.assistant_id,
        v_link.conversation_id, null, p_order_id, 'ticket',
        btrim(p_title), btrim(p_file_name), p_storage_path, p_user_id
    )
    on conflict (ticket_order_id) where ticket_order_id is not null and status = 'published'
    do nothing
    returning * into v_document;

    if v_document.id is null then
        select * into v_document from public.oria_commerce_assistant_documents d
         where d.ticket_order_id = p_order_id and d.status = 'published'
         limit 1;
    end if;

    return jsonb_build_object(
        'id', v_document.id,
        'ticket_order_id', v_document.ticket_order_id,
        'document_type', v_document.document_type,
        'title', v_document.title,
        'file_name', v_document.file_name,
        'storage_path', v_document.storage_path,
        'published_at', v_document.published_at
    );
end;
$function$;

revoke all on function public.oria_commerce_assistant_public_events_v1(text)
    from public, anon, authenticated;
revoke all on function public.oria_commerce_assistant_ticket_order_create_v1(text,uuid,uuid,text,uuid,text,uuid,integer,text,text,text,text,text)
    from public, anon, authenticated;
revoke all on function public.oria_commerce_assistant_ticket_orders_list_v1(uuid,uuid,text)
    from public, anon, authenticated;
revoke all on function public.oria_commerce_assistant_ticket_payment_submit_v1(uuid,uuid,text,uuid,text,text)
    from public, anon, authenticated;
revoke all on function public.oria_commerce_assistant_ticket_document_context_v1(uuid,uuid,uuid)
    from public, anon, authenticated;
revoke all on function public.oria_commerce_assistant_ticket_document_publish_v1(uuid,uuid,uuid,uuid,text,text,text)
    from public, anon, authenticated;

grant execute on function public.oria_commerce_assistant_public_events_v1(text) to service_role;
grant execute on function public.oria_commerce_assistant_ticket_order_create_v1(text,uuid,uuid,text,uuid,text,uuid,integer,text,text,text,text,text) to service_role;
grant execute on function public.oria_commerce_assistant_ticket_orders_list_v1(uuid,uuid,text) to service_role;
grant execute on function public.oria_commerce_assistant_ticket_payment_submit_v1(uuid,uuid,text,uuid,text,text) to service_role;
grant execute on function public.oria_commerce_assistant_ticket_document_context_v1(uuid,uuid,uuid) to service_role;
grant execute on function public.oria_commerce_assistant_ticket_document_publish_v1(uuid,uuid,uuid,uuid,text,text,text) to service_role;

comment on table public.oria_commerce_assistant_ticket_orders is
    'Idempotent bridge from one public ORIA Assistant conversation to the shared C3 ticket order engine.';
comment on column public.oria_commerce_ticket_orders.source is
    'Ticket order origin; assistant-originated orders are created by the Assistant bridge but use the same C3 stock, payment and QR flow.';
comment on column public.oria_commerce_assistant_documents.ticket_order_id is
    'Optional C3 ticket order whose paid ticket PDF is published privately in this Assistant conversation.';

commit;
