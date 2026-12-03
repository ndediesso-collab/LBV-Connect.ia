-- ORIA Assistant public PDF delivery C1
-- Apply after oria_assistant_public_commerce_c1.sql and C1-C2 Commerce migrations.
-- Documents are stored in a private Supabase Storage bucket and delivered as
-- authenticated message attachments only after an explicit merchant validation.

begin;

alter table public.oria_commerce_assistant_request_links
    add column if not exists merchant_validated_at timestamptz,
    add column if not exists merchant_validated_by_user_id uuid references auth.users(id) on delete restrict;

alter table public.oria_assistant_messages
    add column if not exists attachments jsonb not null default '[]'::jsonb;

do $block$
begin
    if not exists (
        select 1 from pg_catalog.pg_constraint
         where conname = 'oria_assistant_messages_attachments_array_check'
           and conrelid = 'public.oria_assistant_messages'::regclass
    ) then
        alter table public.oria_assistant_messages
            add constraint oria_assistant_messages_attachments_array_check
            check (jsonb_typeof(attachments) = 'array');
    end if;
end;
$block$;

create table if not exists public.oria_commerce_assistant_documents (
    id uuid primary key,
    business_id uuid not null,
    customer_id uuid not null,
    assistant_id uuid not null references public.oria_assistants(id) on delete restrict,
    conversation_id uuid not null references public.oria_assistant_conversations(id) on delete restrict,
    request_id uuid not null references public.oria_assistant_requests(id) on delete restrict,
    document_type text not null check (document_type in ('ticket', 'receipt', 'other')),
    title text not null,
    file_name text not null,
    content_type text not null default 'application/pdf' check (content_type = 'application/pdf'),
    storage_path text not null unique,
    status text not null default 'published' check (status in ('published', 'revoked')),
    published_by_user_id uuid not null references auth.users(id) on delete restrict,
    published_at timestamptz not null default now(),
    created_at timestamptz not null default now(),
    constraint oria_commerce_assistant_documents_customer_business_fk
        foreign key (customer_id, business_id)
        references public.oria_commerce_customers(id, business_id) on delete restrict,
    constraint oria_commerce_assistant_documents_request_link_fk
        foreign key (request_id)
        references public.oria_commerce_assistant_request_links(request_id) on delete restrict,
    constraint oria_commerce_assistant_documents_title_valid
        check (char_length(btrim(title)) between 1 and 160),
    constraint oria_commerce_assistant_documents_filename_valid
        check (char_length(btrim(file_name)) between 1 and 180),
    constraint oria_commerce_assistant_documents_path_valid
        check (storage_path ~ '^[0-9a-f-]{36}/[0-9a-f-]{36}/[0-9a-f-]{36}[.]pdf$')
);

create index if not exists oria_commerce_assistant_documents_conversation_idx
    on public.oria_commerce_assistant_documents (conversation_id, published_at desc)
    where status = 'published';

create index if not exists oria_commerce_assistant_documents_request_idx
    on public.oria_commerce_assistant_documents (request_id, published_at desc);

alter table public.oria_commerce_assistant_documents enable row level security;
revoke all on table public.oria_commerce_assistant_documents
    from public, anon, authenticated, service_role;

insert into storage.buckets (id, name, public, file_size_limit, allowed_mime_types)
values (
    'oria-commerce-assistant-documents',
    'oria-commerce-assistant-documents',
    false,
    15728640,
    array['application/pdf']::text[]
)
on conflict (id) do update set
    public = false,
    file_size_limit = 15728640,
    allowed_mime_types = array['application/pdf']::text[];

create or replace function public.oria_commerce_assistant_request_validate_v1(
    p_user_id uuid,
    p_business_id uuid,
    p_request_id uuid
) returns jsonb
language plpgsql
security definer
set search_path = pg_catalog, public
as $function$
declare
    v_link public.oria_commerce_assistant_request_links%rowtype;
    v_role text;
    v_request_status text;
begin
    select m.role into v_role
      from public.oria_commerce_members m
     where m.business_id = p_business_id
       and m.user_id = p_user_id
       and m.status = 'active'
     for update;
    if not found or v_role not in ('owner', 'admin', 'operator') then
        raise exception 'Commerce write membership required' using errcode = '42501';
    end if;

    select * into v_link
      from public.oria_commerce_assistant_request_links l
     where l.business_id = p_business_id
       and l.request_id = p_request_id
     for update;
    if not found then raise exception 'Commerce Assistant request not found' using errcode = 'P0002'; end if;

    select r.status into v_request_status
      from public.oria_assistant_requests r
     where r.id = p_request_id
       and r.owner_user_id = v_link.owner_user_id
       and r.assistant_id = v_link.assistant_id;
    if not found then raise exception 'Assistant request not found' using errcode = 'P0002'; end if;
    if v_request_status = 'cancelled' then
        raise exception 'Cancelled request cannot be validated for document delivery' using errcode = '55000';
    end if;

    update public.oria_commerce_assistant_request_links
       set merchant_validated_at = coalesce(merchant_validated_at, now()),
           merchant_validated_by_user_id = coalesce(merchant_validated_by_user_id, p_user_id)
     where request_id = p_request_id
     returning * into v_link;

    return jsonb_build_object(
        'request_id', v_link.request_id,
        'business_id', v_link.business_id,
        'merchant_validated_at', v_link.merchant_validated_at,
        'merchant_validated_by_user_id', v_link.merchant_validated_by_user_id
    );
end;
$function$;

create or replace function public.oria_commerce_assistant_document_publish_v1(
    p_user_id uuid,
    p_business_id uuid,
    p_request_id uuid,
    p_document_id uuid,
    p_document_type text,
    p_title text,
    p_file_name text,
    p_storage_path text
) returns jsonb
language plpgsql
security definer
set search_path = pg_catalog, public
as $function$
declare
    v_link public.oria_commerce_assistant_request_links%rowtype;
    v_document public.oria_commerce_assistant_documents%rowtype;
    v_role text;
    v_message text;
    v_attachment jsonb;
begin
    select m.role into v_role
      from public.oria_commerce_members m
     where m.business_id = p_business_id
       and m.user_id = p_user_id
       and m.status = 'active'
     for update;
    if not found or v_role not in ('owner', 'admin', 'operator') then
        raise exception 'Commerce write membership required' using errcode = '42501';
    end if;
    if p_document_type is null or p_document_type not in ('ticket', 'receipt', 'other')
       or p_title is null or char_length(btrim(p_title)) not between 1 and 160
       or p_file_name is null or char_length(btrim(p_file_name)) not between 1 and 180
       or p_storage_path is null
       or p_storage_path !~ ('^' || p_business_id::text || '/' || p_request_id::text || '/' || p_document_id::text || '[.]pdf$') then
        raise exception 'Invalid assistant PDF metadata' using errcode = '22023';
    end if;

    select * into v_link
      from public.oria_commerce_assistant_request_links l
     where l.business_id = p_business_id
       and l.request_id = p_request_id
     for update;
    if not found then raise exception 'Commerce Assistant request not found' using errcode = 'P0002'; end if;
    if v_link.merchant_validated_at is null then
        raise exception 'Merchant validation is required before document delivery' using errcode = '55000';
    end if;

    insert into public.oria_commerce_assistant_documents (
        id, business_id, customer_id, assistant_id, conversation_id, request_id,
        document_type, title, file_name, storage_path, published_by_user_id
    ) values (
        p_document_id, p_business_id, v_link.customer_id, v_link.assistant_id,
        v_link.conversation_id, p_request_id,
        p_document_type, btrim(p_title), btrim(p_file_name), p_storage_path, p_user_id
    ) returning * into v_document;

    v_attachment := jsonb_build_object(
        'id', v_document.id,
        'document_type', v_document.document_type,
        'title', v_document.title,
        'file_name', v_document.file_name,
        'content_type', v_document.content_type,
        'published_at', v_document.published_at
    );
    v_message := case v_document.document_type
        when 'ticket' then 'Votre ticket est prêt. Le marchand a validé votre demande et vient de publier votre document dans cette boutique. Vous pouvez le consulter ou le télécharger ci-dessous.'
        when 'receipt' then 'Votre reçu est prêt. Le marchand a validé votre demande et vient de publier votre document dans cette boutique. Vous pouvez le consulter ou le télécharger ci-dessous.'
        else 'Votre document est prêt. Le marchand a validé votre demande et vient de le publier dans cette boutique. Vous pouvez le consulter ou le télécharger ci-dessous.'
    end;

    insert into public.oria_assistant_messages (
        conversation_id, owner_user_id, run_id, role, content, attachments
    ) values (
        v_link.conversation_id, v_link.owner_user_id, null, 'assistant',
        v_message, jsonb_build_array(v_attachment)
    );

    return jsonb_build_object(
        'id', v_document.id,
        'request_id', v_document.request_id,
        'business_id', v_document.business_id,
        'document_type', v_document.document_type,
        'title', v_document.title,
        'file_name', v_document.file_name,
        'published_at', v_document.published_at
    );
end;
$function$;

create or replace function public.oria_commerce_assistant_document_public_get_v1(
    p_assistant_id uuid,
    p_conversation_id uuid,
    p_document_id uuid,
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

    select jsonb_build_object(
        'id', d.id,
        'title', d.title,
        'file_name', d.file_name,
        'content_type', d.content_type,
        'storage_path', d.storage_path
    ) into v_result
      from public.oria_commerce_assistant_documents d
      join public.oria_assistant_conversations c
        on c.id = d.conversation_id
       and c.assistant_id = d.assistant_id
     where d.id = p_document_id
       and d.assistant_id = p_assistant_id
       and d.conversation_id = p_conversation_id
       and d.status = 'published'
       and c.visitor_token_hash = p_visitor_token_sha256;
    if not found then
        raise exception 'Published document not found for this visitor session' using errcode = 'P0002';
    end if;
    return v_result;
end;
$function$;

create or replace function public.oria_commerce_assistant_requests_list_v1(
    p_user_id uuid,
    p_business_id uuid,
    p_status text default null,
    p_limit integer default 25,
    p_offset integer default 0,
    p_search text default null,
    p_assistant_id uuid default null
) returns jsonb
language plpgsql
security definer
set search_path = pg_catalog, public
as $function$
declare
    v_role text;
    v_result jsonb;
begin
    select m.role into v_role
      from public.oria_commerce_members m
     where m.business_id = p_business_id
       and m.user_id = p_user_id
       and m.status = 'active';
    if not found or v_role not in ('owner', 'admin', 'operator', 'reader') then
        raise exception 'Commerce membership required' using errcode = '42501';
    end if;
    if p_limit is null or p_limit not between 1 and 100
       or p_offset is null or p_offset not between 0 and 100000 then
        raise exception 'Invalid assistant request pagination' using errcode = '22023';
    end if;
    if p_status is not null and p_status not in ('pending', 'new', 'in_progress', 'treated', 'cancelled') then
        raise exception 'Invalid assistant request status' using errcode = '22023';
    end if;
    if p_search is not null and char_length(btrim(p_search)) > 120 then
        raise exception 'Assistant request search is too long' using errcode = '22023';
    end if;

    select coalesce(jsonb_agg(to_jsonb(q) order by q.created_at desc, q.id desc), '[]'::jsonb)
      into v_result
      from (
        select r.*,
               a.name as assistant_name,
               c.id as commerce_customer_id,
               c.display_name as commerce_customer_name,
               l.merchant_validated_at,
               l.merchant_validated_by_user_id
          from public.oria_assistant_requests r
          join public.oria_commerce_assistant_request_links l on l.request_id = r.id
          join public.oria_assistants a on a.id = l.assistant_id
          join public.oria_commerce_customers c
            on c.id = l.customer_id and c.business_id = l.business_id
         where l.business_id = p_business_id
           and (p_assistant_id is null or l.assistant_id = p_assistant_id)
           and (
               nullif(btrim(p_search), '') is null
               or position(lower(btrim(p_search)) in lower(coalesce(r.customer_name, ''))) > 0
               or position(lower(btrim(p_search)) in lower(coalesce(r.customer_phone, ''))) > 0
               or position(lower(btrim(p_search)) in lower(coalesce(r.customer_email, ''))) > 0
               or position(lower(btrim(p_search)) in lower(coalesce(r.request_type, ''))) > 0
               or position(lower(btrim(p_search)) in lower(coalesce(r.summary, ''))) > 0
               or position(lower(btrim(p_search)) in lower(coalesce(r.access_code, ''))) > 0
           )
           and (
               p_status is null
               or (p_status = 'pending' and r.status in ('new', 'in_progress'))
               or (p_status <> 'pending' and r.status = p_status)
           )
         order by r.created_at desc, r.id desc
         limit p_limit offset p_offset
      ) q;
    return v_result;
end;
$function$;

revoke all on function public.oria_commerce_assistant_request_validate_v1(uuid,uuid,uuid)
    from public, anon, authenticated;
revoke all on function public.oria_commerce_assistant_document_publish_v1(uuid,uuid,uuid,uuid,text,text,text,text)
    from public, anon, authenticated;
revoke all on function public.oria_commerce_assistant_document_public_get_v1(uuid,uuid,uuid,text)
    from public, anon, authenticated;
revoke all on function public.oria_commerce_assistant_requests_list_v1(uuid,uuid,text,integer,integer,text,uuid)
    from public, anon, authenticated;

grant execute on function public.oria_commerce_assistant_request_validate_v1(uuid,uuid,uuid)
    to service_role;
grant execute on function public.oria_commerce_assistant_document_publish_v1(uuid,uuid,uuid,uuid,text,text,text,text)
    to service_role;
grant execute on function public.oria_commerce_assistant_document_public_get_v1(uuid,uuid,uuid,text)
    to service_role;
grant execute on function public.oria_commerce_assistant_requests_list_v1(uuid,uuid,text,integer,integer,text,uuid)
    to service_role;

comment on table public.oria_commerce_assistant_documents is
    'Private PDF files published into a visitor conversation after manual Commerce validation.';
comment on column public.oria_assistant_messages.attachments is
    'Published document references rendered as attachment cards in the public Assistant transcript.';

commit;
