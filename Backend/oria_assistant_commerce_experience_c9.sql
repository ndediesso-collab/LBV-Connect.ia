-- ORIA Commerce C9: unified ticket payments, customer identity resolution,
-- ticket activity history and explicit Assistant/event service linking.
-- Additive migration. Apply after C1-C8. Keeps legacy payment_reference values readable.
begin;

-- ---------------------------------------------------------------------------
-- 1) Visitor channel + payer account-holder details.
-- ---------------------------------------------------------------------------
alter table public.oria_assistant_conversations
    add column if not exists visitor_channel text not null default 'web';

do $visitor_channel_check$
begin
    if not exists (
        select 1 from pg_constraint
         where conname='oria_assistant_conversations_visitor_channel_valid'
           and conrelid='public.oria_assistant_conversations'::regclass
    ) then
        alter table public.oria_assistant_conversations
            add constraint oria_assistant_conversations_visitor_channel_valid
            check (visitor_channel in ('web','whatsapp'));
    end if;
end;
$visitor_channel_check$;

alter table public.oria_commerce_ticket_orders
    add column if not exists payer_name text;

do $payer_name_check$
begin
    if not exists (
        select 1 from pg_constraint
         where conname='oria_commerce_ticket_orders_payer_name_valid'
           and conrelid='public.oria_commerce_ticket_orders'::regclass
    ) then
        alter table public.oria_commerce_ticket_orders
            add constraint oria_commerce_ticket_orders_payer_name_valid
            check (payer_name is null or char_length(btrim(payer_name)) between 1 and 160);
    end if;
end;
$payer_name_check$;

-- The old payment_reference column is intentionally retained for historic orders.
-- New customer checkout flows write payer_name and payer_phone instead.

-- ---------------------------------------------------------------------------
-- 2) Explicit mapping: only the event(s) selected by the owner appear in
--    the public shop of an Assistant. Business membership alone is not enough.
-- ---------------------------------------------------------------------------
create table if not exists public.oria_commerce_assistant_event_links (
    business_id uuid not null,
    event_id uuid not null,
    assistant_id uuid not null references public.oria_assistants(id) on delete cascade,
    created_by_user_id uuid not null references auth.users(id) on delete restrict,
    created_at timestamptz not null default now(),
    constraint oria_commerce_assistant_event_links_pk primary key (assistant_id,event_id),
    constraint oria_commerce_assistant_event_links_event_fk
        foreign key (event_id,business_id)
        references public.oria_commerce_events(id,business_id) on delete cascade
);

create index if not exists oria_commerce_assistant_event_links_event_idx
    on public.oria_commerce_assistant_event_links (business_id,event_id);
alter table public.oria_commerce_assistant_event_links enable row level security;
revoke all on table public.oria_commerce_assistant_event_links
    from public,anon,authenticated,service_role;

create or replace function public.oria_commerce_event_assistant_links_list_v1(
    p_user_id uuid,
    p_event_id uuid
) returns jsonb
language plpgsql security definer set search_path=pg_catalog,public
as $function$
declare
    v_business_id uuid;
    v_result jsonb;
begin
    select e.business_id into v_business_id
      from public.oria_commerce_events e
     where e.id=p_event_id;
    if not found then raise exception 'Commerce event not found' using errcode='P0002'; end if;

    if not exists (
        select 1 from public.oria_commerce_members m
         where m.business_id=v_business_id and m.user_id=p_user_id
           and m.status='active'
    ) then
        raise exception 'Commerce membership required' using errcode='42501';
    end if;

    select coalesce(jsonb_agg(
        jsonb_build_object(
            'id',a.id,
            'name',a.name,
            'slug',a.slug,
            'is_public',a.is_public,
            'linked',exists(
                select 1 from public.oria_commerce_assistant_event_links l
                 where l.assistant_id=a.id and l.event_id=p_event_id
                   and l.business_id=v_business_id
            )
        ) order by a.created_at desc
    ),'[]'::jsonb)
      into v_result
      from public.oria_assistants a
     where a.owner_user_id=(select b.owner_user_id from public.oria_commerce_businesses b where b.id=v_business_id)
       and a.commerce_business_id=v_business_id
       and a.archived_at is null;

    return v_result;
end;
$function$;

create or replace function public.oria_commerce_event_assistant_link_set_v1(
    p_user_id uuid,
    p_event_id uuid,
    p_assistant_id uuid,
    p_enabled boolean
) returns jsonb
language plpgsql security definer set search_path=pg_catalog,public
as $function$
declare
    v_event public.oria_commerce_events%rowtype;
    v_business public.oria_commerce_businesses%rowtype;
    v_assistant public.oria_assistants%rowtype;
    v_role text;
begin
    select * into v_event from public.oria_commerce_events e
     where e.id=p_event_id for update;
    if not found then raise exception 'Commerce event not found' using errcode='P0002'; end if;

    select * into v_business from public.oria_commerce_businesses b
     where b.id=v_event.business_id;
    if not found or v_business.archived_at is not null then
        raise exception 'Commerce business unavailable' using errcode='55000';
    end if;

    select m.role into v_role from public.oria_commerce_members m
     where m.business_id=v_event.business_id and m.user_id=p_user_id and m.status='active'
     for update;
    if not found or v_role not in ('owner','admin','operator') then
        raise exception 'Commerce write membership required' using errcode='42501';
    end if;

    select * into v_assistant from public.oria_assistants a
     where a.id=p_assistant_id
       and a.owner_user_id=v_business.owner_user_id
       and a.commerce_business_id=v_event.business_id
       and a.archived_at is null
       and a.is_public=true
     for update;
    if not found then
        raise exception 'Choisis un assistant public relié à cette même entreprise.' using errcode='22023';
    end if;

    if coalesce(p_enabled,false) then
        insert into public.oria_commerce_assistant_event_links
            (business_id,event_id,assistant_id,created_by_user_id)
        values
            (v_event.business_id,v_event.id,v_assistant.id,p_user_id)
        on conflict (assistant_id,event_id) do nothing;
    else
        delete from public.oria_commerce_assistant_event_links
         where business_id=v_event.business_id and event_id=v_event.id
           and assistant_id=v_assistant.id;
    end if;

    return jsonb_build_object(
        'event_id',v_event.id,
        'assistant_id',v_assistant.id,
        'linked',coalesce(p_enabled,false)
    );
end;
$function$;

revoke all on function public.oria_commerce_event_assistant_links_list_v1(uuid,uuid)
    from public,anon,authenticated;
revoke all on function public.oria_commerce_event_assistant_link_set_v1(uuid,uuid,uuid,boolean)
    from public,anon,authenticated;
grant execute on function public.oria_commerce_event_assistant_links_list_v1(uuid,uuid) to service_role;
grant execute on function public.oria_commerce_event_assistant_link_set_v1(uuid,uuid,uuid,boolean) to service_role;

create or replace function public.oria_commerce_assistant_public_events_v1(p_slug text)
returns jsonb
language plpgsql
security definer
set search_path=pg_catalog,public
as $function$
declare
    v_assistant public.oria_assistants%rowtype;
    v_result jsonb;
begin
    select * into v_assistant
      from public.oria_assistants a
     where a.slug=p_slug and a.is_public=true and a.archived_at is null
     limit 1;
    if not found then raise exception 'Public assistant not found' using errcode='P0002'; end if;
    if v_assistant.commerce_business_id is null then return '[]'::jsonb; end if;

    select coalesce(
        jsonb_agg(public.oria_commerce_event_public_get_v1(e.slug)
                  order by e.starts_at,e.created_at),
        '[]'::jsonb
    ) into v_result
      from public.oria_commerce_assistant_event_links l
      join public.oria_commerce_events e
        on e.id=l.event_id and e.business_id=l.business_id
     where l.assistant_id=v_assistant.id
       and l.business_id=v_assistant.commerce_business_id
       and e.status='published'
       and (e.ends_at is null or e.ends_at>=now());

    return v_result;
end;
$function$;

-- ---------------------------------------------------------------------------
-- 3) Safe same-business customer merge, anchored on an exact verified identity.
-- ---------------------------------------------------------------------------
create or replace function public.oria_commerce_customer_merge_internal_v1(
    p_business_id uuid,
    p_source_customer_id uuid,
    p_target_customer_id uuid
) returns uuid
language plpgsql security definer set search_path=pg_catalog,public
as $function$
declare
    v_source public.oria_commerce_customers%rowtype;
    v_target public.oria_commerce_customers%rowtype;
begin
    if p_source_customer_id is null then return p_target_customer_id; end if;
    if p_target_customer_id is null then return p_source_customer_id; end if;
    if p_source_customer_id=p_target_customer_id then return p_target_customer_id; end if;

    select * into v_source from public.oria_commerce_customers c
     where c.id=p_source_customer_id and c.business_id=p_business_id for update;
    if not found then raise exception 'Source CRM customer not found' using errcode='P0002'; end if;

    select * into v_target from public.oria_commerce_customers c
     where c.id=p_target_customer_id and c.business_id=p_business_id for update;
    if not found then raise exception 'Target CRM customer not found' using errcode='P0002'; end if;

    -- Remove only duplicate channel identities that would collide on C2's unique key.
    delete from public.oria_commerce_customer_identities src
     using public.oria_commerce_customer_identities dst
     where src.business_id=p_business_id
       and src.customer_id=p_source_customer_id
       and dst.business_id=p_business_id
       and dst.customer_id=p_target_customer_id
       and src.channel=dst.channel
       and src.identity_type=dst.identity_type
       and src.value_normalized=dst.value_normalized;

    -- Keep only one primary identity per customer and identity type.
    -- When merging web and WhatsApp copies of the same phone, the canonical
    -- customer's existing primary phone wins; the incoming channel identity
    -- is retained as a secondary identity.
    update public.oria_commerce_customer_identities src
       set is_primary=false,updated_at=now()
     where src.business_id=p_business_id
       and src.customer_id=p_source_customer_id
       and src.is_primary=true
       and exists (
           select 1 from public.oria_commerce_customer_identities dst
            where dst.business_id=p_business_id
              and dst.customer_id=p_target_customer_id
              and dst.identity_type=src.identity_type
              and dst.is_primary=true
       );

    update public.oria_commerce_customer_identities
       set customer_id=p_target_customer_id,updated_at=now()
     where business_id=p_business_id and customer_id=p_source_customer_id;

    update public.oria_commerce_customer_activities
       set customer_id=p_target_customer_id
     where business_id=p_business_id and customer_id=p_source_customer_id;

    update public.oria_commerce_ticket_orders
       set customer_id=p_target_customer_id
     where business_id=p_business_id and customer_id=p_source_customer_id;

    update public.oria_assistant_conversations
       set commerce_customer_id=p_target_customer_id
     where commerce_business_id=p_business_id and commerce_customer_id=p_source_customer_id;

    update public.oria_commerce_assistant_request_links
       set customer_id=p_target_customer_id
     where business_id=p_business_id and customer_id=p_source_customer_id;

    update public.oria_commerce_assistant_documents
       set customer_id=p_target_customer_id
     where business_id=p_business_id and customer_id=p_source_customer_id;

    -- A conversation may have one session per assistant/token. Avoid a duplicate
    -- primary key if the canonical profile already owns the same session.
    delete from public.oria_commerce_assistant_customer_sessions src
     using public.oria_commerce_assistant_customer_sessions dst
     where src.business_id=p_business_id and src.customer_id=p_source_customer_id
       and dst.business_id=src.business_id and dst.customer_id=p_target_customer_id
       and dst.assistant_id=src.assistant_id
       and dst.visitor_token_sha256=src.visitor_token_sha256;

    update public.oria_commerce_assistant_customer_sessions
       set customer_id=p_target_customer_id
     where business_id=p_business_id and customer_id=p_source_customer_id;

    insert into public.oria_commerce_assistant_customer_memory (
        business_id,assistant_id,customer_id,attributes,memory_summary,last_conversation_id,
        first_seen_at,last_seen_at,created_at,updated_at
    )
    select business_id,assistant_id,p_target_customer_id,attributes,memory_summary,last_conversation_id,
           first_seen_at,last_seen_at,created_at,now()
      from public.oria_commerce_assistant_customer_memory
     where business_id=p_business_id and customer_id=p_source_customer_id
    on conflict (business_id,assistant_id,customer_id)
    do update set
        attributes=public.oria_commerce_assistant_customer_memory.attributes || excluded.attributes,
        memory_summary=coalesce(
            nullif(public.oria_commerce_assistant_customer_memory.memory_summary,''),
            excluded.memory_summary
        ),
        last_conversation_id=coalesce(excluded.last_conversation_id,
            public.oria_commerce_assistant_customer_memory.last_conversation_id),
        first_seen_at=least(public.oria_commerce_assistant_customer_memory.first_seen_at,excluded.first_seen_at),
        last_seen_at=greatest(public.oria_commerce_assistant_customer_memory.last_seen_at,excluded.last_seen_at),
        updated_at=now();

    delete from public.oria_commerce_assistant_customer_memory
     where business_id=p_business_id and customer_id=p_source_customer_id;

    update public.oria_commerce_assistant_customer_turns
       set customer_id=p_target_customer_id
     where business_id=p_business_id and customer_id=p_source_customer_id;

    update public.oria_commerce_assistant_ticket_orders
       set assistant_customer_id=p_target_customer_id
     where business_id=p_business_id and assistant_customer_id=p_source_customer_id;

    update public.oria_commerce_assistant_identity_recovery_challenges
       set customer_id=p_target_customer_id
     where business_id=p_business_id and customer_id=p_source_customer_id;

    update public.oria_commerce_assistant_identity_email_challenges
       set customer_id=p_target_customer_id
     where business_id=p_business_id and customer_id=p_source_customer_id;

    update public.oria_commerce_customers
       set display_name=case
               when display_name in ('','Visiteur ORIA') and v_source.display_name not in ('','Visiteur ORIA')
               then v_source.display_name else display_name end,
           company_name=coalesce(company_name,v_source.company_name),
           notes=case
               when nullif(btrim(coalesce(v_source.notes,'')),'') is null then notes
               when nullif(btrim(coalesce(notes,'')),'') is null then v_source.notes
               when position(v_source.notes in notes)>0 then notes
               else left(notes || E'\n' || v_source.notes,4000) end,
           status=case
               when status='lead' and v_source.status='customer' then 'customer'
               else status end,
           updated_at=now()
     where id=p_target_customer_id and business_id=p_business_id;

    delete from public.oria_commerce_customers
     where id=p_source_customer_id and business_id=p_business_id;

    return p_target_customer_id;
end;
$function$;

create or replace function public.oria_commerce_customer_resolve_identity_internal_v1(
    p_business_id uuid,
    p_current_customer_id uuid,
    p_channel text,
    p_identity_type text,
    p_value text,
    p_display_name text,
    p_created_by_user_id uuid
) returns uuid
language plpgsql security definer set search_path=pg_catalog,public
as $function$
declare
    v_normalized text;
    v_target uuid;
    v_customer_id uuid;
    v_created_by uuid;
begin
    if p_business_id is null or p_channel not in ('manual','web','whatsapp','instagram','tiktok','phone','email','in_person','other')
       or p_identity_type not in ('email','phone') then
        raise exception 'Invalid CRM identity resolution parameters' using errcode='22023';
    end if;

    v_normalized:=case when p_identity_type='email'
        then lower(btrim(coalesce(p_value,'')))
        else regexp_replace(btrim(coalesce(p_value,'')),'[() .-]','','g')
    end;

    if p_identity_type='email' then
        if char_length(v_normalized) not between 6 and 254
           or v_normalized !~ '^[^[:space:]@]+@[^[:space:]@]+[.][^[:space:]@]+$' then
            raise exception 'Invalid CRM email identity' using errcode='22023';
        end if;
    else
        if v_normalized !~ '^[+][1-9][0-9]{7,14}$' then
            raise exception 'Phone identity must use international format' using errcode='22023';
        end if;
    end if;

    perform pg_advisory_xact_lock(hashtext(p_business_id::text),hashtext(p_identity_type||':'||v_normalized));

    v_target:=null;
    for v_customer_id in
        select distinct i.customer_id
          from public.oria_commerce_customer_identities i
          join public.oria_commerce_customers c
            on c.id=i.customer_id and c.business_id=i.business_id
         where i.business_id=p_business_id
           and i.identity_type=p_identity_type
           and i.value_normalized=v_normalized
           and c.status<>'archived'
         order by i.customer_id
    loop
        if v_target is null then
            v_target:=v_customer_id;
        elsif v_customer_id<>v_target then
            -- A single verified identity already attached to multiple records
            -- is itself a duplicate. Consolidate it deterministically.
            perform public.oria_commerce_customer_merge_internal_v1(
                p_business_id,v_customer_id,v_target
            );
        end if;
    end loop;

    if v_target is null then
        v_target:=p_current_customer_id;
    elsif p_current_customer_id is not null
       and p_current_customer_id<>v_target
       and exists (
           select 1 from public.oria_commerce_customers current_customer
            where current_customer.id=p_current_customer_id
              and current_customer.business_id=p_business_id
              and current_customer.status<>'archived'
       ) then
        -- The loop above may already have merged and deleted the current
        -- provisional customer when it was one of several duplicate matches.
        -- Only merge it again when the source row still exists.
        perform public.oria_commerce_customer_merge_internal_v1(
            p_business_id,p_current_customer_id,v_target
        );
    end if;

    if v_target is null then
        select b.owner_user_id into v_created_by
          from public.oria_commerce_businesses b where b.id=p_business_id;
        v_created_by:=coalesce(p_created_by_user_id,v_created_by);
        if v_created_by is null then raise exception 'Cannot create CRM identity without owner' using errcode='42501'; end if;

        insert into public.oria_commerce_customers
            (business_id,display_name,source_channel,created_by_user_id)
        values
            (p_business_id,coalesce(nullif(btrim(p_display_name),''),'Client'),'web',v_created_by)
        returning id into v_target;
    end if;

    if not exists (
        select 1 from public.oria_commerce_customer_identities i
         where i.business_id=p_business_id and i.customer_id=v_target
           and i.channel=p_channel and i.identity_type=p_identity_type
           and i.value_normalized=v_normalized
    ) then
        insert into public.oria_commerce_customer_identities (
            business_id,customer_id,channel,identity_type,value_display,value_normalized,
            is_primary,created_by_user_id
        )
        values (
            p_business_id,v_target,p_channel,p_identity_type,btrim(p_value),v_normalized,
            not exists (
                select 1 from public.oria_commerce_customer_identities i
                 where i.business_id=p_business_id and i.customer_id=v_target
                   and i.identity_type=p_identity_type and i.is_primary=true
            ),
            coalesce(p_created_by_user_id,
                (select b.owner_user_id from public.oria_commerce_businesses b where b.id=p_business_id))
        )
        on conflict (business_id,channel,identity_type,value_normalized) do nothing;
    end if;

    update public.oria_commerce_customers
       set display_name=case
           when display_name in ('','Visiteur ORIA') and nullif(btrim(coalesce(p_display_name,'')),'') is not null
           then left(btrim(p_display_name),160) else display_name end,
           updated_at=now()
     where id=v_target and business_id=p_business_id;

    return v_target;
end;
$function$;

revoke all on function public.oria_commerce_customer_merge_internal_v1(uuid,uuid,uuid)
    from public,anon,authenticated,service_role;
revoke all on function public.oria_commerce_customer_resolve_identity_internal_v1(uuid,uuid,text,text,text,text,uuid)
    from public,anon,authenticated,service_role;

-- C6 turn recorder's trusted identity resolver. The trusted WhatsApp number
-- comes from Meta's signed webhook; web/email candidates are visitor-supplied.
create or replace function public.oria_commerce_assistant_customer_identity_resolve_v1(
    p_user_id uuid,
    p_assistant_id uuid,
    p_business_id uuid,
    p_conversation_id uuid,
    p_visitor_token_sha256 text,
    p_source_channel text,
    p_customer_name text,
    p_email_candidate text,
    p_phone_candidate text
) returns jsonb
language plpgsql security definer set search_path=pg_catalog,public
as $function$
declare
    v_assistant public.oria_assistants%rowtype;
    v_conversation public.oria_assistant_conversations%rowtype;
    v_customer_id uuid;
    v_actor uuid;
    v_phone text;
    v_email text;
begin
    if p_source_channel not in ('web','whatsapp') then
        raise exception 'Invalid visitor source channel' using errcode='22023';
    end if;
    select * into v_assistant from public.oria_assistants a
     where a.id=p_assistant_id and a.owner_user_id=p_user_id
       and a.commerce_business_id=p_business_id and a.archived_at is null
     for share;
    if not found then raise exception 'Assistant Commerce link unavailable' using errcode='42501'; end if;

    select * into v_conversation from public.oria_assistant_conversations c
     where c.id=p_conversation_id and c.assistant_id=p_assistant_id
       and c.owner_user_id=p_user_id and c.commerce_business_id=p_business_id
       and c.visitor_token_hash=p_visitor_token_sha256
       and c.commerce_customer_id is not null
     for update;
    if not found then raise exception 'Visitor CRM profile unavailable' using errcode='42501'; end if;

    v_customer_id:=v_conversation.commerce_customer_id;
    v_actor:=p_user_id;
    v_phone:=nullif(btrim(coalesce(p_phone_candidate,'')),'');
    v_email:=lower(nullif(btrim(coalesce(p_email_candidate,'')),''));

    if v_phone is not null then
        if v_phone ~ '^[+][1-9][0-9]{7,14}$' then
            v_customer_id:=public.oria_commerce_customer_resolve_identity_internal_v1(
                p_business_id,v_customer_id,p_source_channel,'phone',v_phone,p_customer_name,v_actor
            );
        else
            v_phone:=null;
        end if;
    end if;

    if v_email is not null and char_length(v_email)<=254
       and v_email ~ '^[^[:space:]@]+@[^[:space:]@]+[.][^[:space:]@]+$' then
        v_customer_id:=public.oria_commerce_customer_resolve_identity_internal_v1(
            p_business_id,v_customer_id,p_source_channel,'email',v_email,p_customer_name,v_actor
        );
    end if;

    update public.oria_assistant_conversations
       set commerce_customer_id=v_customer_id,
           visitor_channel=p_source_channel
     where id=p_conversation_id and assistant_id=p_assistant_id;

    update public.oria_commerce_assistant_customer_sessions
       set customer_id=v_customer_id,last_seen_at=now()
     where business_id=p_business_id and assistant_id=p_assistant_id
       and visitor_token_sha256=p_visitor_token_sha256;

    return jsonb_build_object('success',true,'customer_id',v_customer_id);
end;
$function$;

revoke all on function public.oria_commerce_assistant_customer_identity_resolve_v1(uuid,uuid,uuid,uuid,text,text,text,text,text)
    from public,anon,authenticated;
grant execute on function public.oria_commerce_assistant_customer_identity_resolve_v1(uuid,uuid,uuid,uuid,text,text,text,text,text)
    to service_role;

-- Rewrite the provisional visitor upsert so the CRM source channel is accurate.
create or replace function public.oria_commerce_assistant_visitor_customer_upsert_v1(
    p_user_id uuid,
    p_assistant_id uuid,
    p_business_id uuid,
    p_conversation_id uuid,
    p_visitor_token_sha256 text
) returns jsonb
language plpgsql security definer set search_path=pg_catalog,public
as $function$
declare
    v_assistant public.oria_assistants%rowtype;
    v_business public.oria_commerce_businesses%rowtype;
    v_conversation public.oria_assistant_conversations%rowtype;
    v_session public.oria_commerce_assistant_customer_sessions%rowtype;
    v_customer public.oria_commerce_customers%rowtype;
    v_customer_id uuid;
    v_channel text;
begin
    if p_user_id is null or p_assistant_id is null or p_business_id is null
       or p_conversation_id is null or p_visitor_token_sha256 !~ '^[0-9a-f]{64}$' then
        raise exception 'Invalid ORIA Assistant visitor profile parameters' using errcode='22023';
    end if;

    select * into v_assistant from public.oria_assistants a
     where a.id=p_assistant_id and a.owner_user_id=p_user_id
       and a.commerce_business_id=p_business_id and a.archived_at is null and a.is_public=true
     for share;
    if not found then raise exception 'Assistant Commerce link is unavailable' using errcode='42501'; end if;

    select * into v_business from public.oria_commerce_businesses b
     where b.id=p_business_id and b.owner_user_id=p_user_id for share;
    if not found or v_business.archived_at is not null then
        raise exception 'Commerce business is unavailable' using errcode='42501';
    end if;

    select * into v_conversation from public.oria_assistant_conversations c
     where c.id=p_conversation_id and c.assistant_id=p_assistant_id and c.owner_user_id=p_user_id
       and c.visitor_token_hash=p_visitor_token_sha256
     for update;
    if not found then raise exception 'Visitor session does not own this conversation' using errcode='42501'; end if;

    v_channel:=case when v_conversation.visitor_channel='whatsapp' then 'whatsapp' else 'web' end;

    perform pg_advisory_xact_lock(hashtext(p_business_id::text),hashtext(p_assistant_id::text||p_visitor_token_sha256));

    select * into v_session from public.oria_commerce_assistant_customer_sessions s
     where s.business_id=p_business_id and s.assistant_id=p_assistant_id
       and s.visitor_token_sha256=p_visitor_token_sha256 for update;

    if found then
        v_customer_id:=v_session.customer_id;
        update public.oria_commerce_assistant_customer_sessions
           set last_seen_at=now()
         where business_id=p_business_id and assistant_id=p_assistant_id
           and visitor_token_sha256=p_visitor_token_sha256;
    else
        insert into public.oria_commerce_customers
            (business_id,display_name,source_channel,created_by_user_id)
        values
            (p_business_id,'Visiteur ORIA',v_channel,p_user_id)
        returning id into v_customer_id;

        insert into public.oria_commerce_assistant_customer_sessions
            (business_id,assistant_id,visitor_token_sha256,customer_id)
        values
            (p_business_id,p_assistant_id,p_visitor_token_sha256,v_customer_id);
    end if;

    insert into public.oria_commerce_assistant_customer_memory
        (business_id,assistant_id,customer_id,last_conversation_id,first_seen_at,last_seen_at)
    values
        (p_business_id,p_assistant_id,v_customer_id,p_conversation_id,now(),now())
    on conflict (business_id,assistant_id,customer_id)
    do update set last_conversation_id=excluded.last_conversation_id,
                  last_seen_at=now(),updated_at=now();

    update public.oria_assistant_conversations
       set commerce_business_id=p_business_id,commerce_customer_id=v_customer_id,
           visitor_channel=v_channel
     where id=p_conversation_id and assistant_id=p_assistant_id;

    select * into v_customer from public.oria_commerce_customers c
     where c.id=v_customer_id and c.business_id=p_business_id;

    return jsonb_build_object(
        'success',true,'business_id',p_business_id,'customer_id',v_customer_id,
        'display_name',v_customer.display_name,
        'is_provisional',v_customer.display_name='Visiteur ORIA','last_seen_at',now()
    );
end;
$function$;

-- ---------------------------------------------------------------------------
-- 4) Ticket-order history and identity reconciliation for EVERY Commerce sale.
-- ---------------------------------------------------------------------------
create or replace function public.oria_commerce_ticket_order_crm_sync_trigger_v1()
returns trigger
language plpgsql security definer set search_path=pg_catalog,public
as $function$
declare
    v_owner uuid;
    v_customer_id uuid;
    v_event_title text;
    v_ticket_name text;
    v_channel text;
    v_content text;
begin
    select b.owner_user_id into v_owner
      from public.oria_commerce_businesses b where b.id=new.business_id;
    if v_owner is null then return new; end if;

    v_channel:=case when new.source='manual' then 'manual' else 'web' end;
    v_customer_id:=public.oria_commerce_customer_resolve_identity_internal_v1(
        new.business_id,new.customer_id,v_channel,'phone',new.buyer_phone,new.buyer_name,
        coalesce(new.created_by_user_id,v_owner)
    );

    if new.customer_id is distinct from v_customer_id then
        update public.oria_commerce_ticket_orders set customer_id=v_customer_id where id=new.id;
        new.customer_id:=v_customer_id;
    end if;

    select e.title into v_event_title from public.oria_commerce_events e where e.id=new.event_id;
    select t.name into v_ticket_name from public.oria_commerce_ticket_types t where t.id=new.ticket_type_id;

    v_content:=format(
        'Commande %s · %s · %s × %s · Total %s %s · Statut : %s · Identifiant : %s',
        new.reference,coalesce(v_event_title,'Événement'),new.quantity,
        coalesce(v_ticket_name,'Billet'),new.total_amount,new.currency,
        new.payment_status,new.id
    );

    if not exists (
        select 1 from public.oria_commerce_customer_activities a
         where a.business_id=new.business_id and a.customer_id=v_customer_id
           and a.subject='Achat de billets' and position(new.id::text in coalesce(a.content,''))>0
    ) then
        insert into public.oria_commerce_customer_activities (
            business_id,customer_id,activity_type,channel,direction,
            subject,content,created_by_user_id
        ) values (
            new.business_id,v_customer_id,'other',v_channel,'inbound',
            'Achat de billets',v_content,coalesce(new.created_by_user_id,v_owner)
        );
    end if;

    update public.oria_commerce_customers set updated_at=now()
     where id=v_customer_id and business_id=new.business_id;

    return new;
end;
$function$;

drop trigger if exists oria_commerce_ticket_order_crm_sync on public.oria_commerce_ticket_orders;
create trigger oria_commerce_ticket_order_crm_sync
after insert on public.oria_commerce_ticket_orders
for each row execute function public.oria_commerce_ticket_order_crm_sync_trigger_v1();

create or replace function public.oria_commerce_ticket_payment_activity_trigger_v1()
returns trigger
language plpgsql security definer set search_path=pg_catalog,public
as $function$
declare
    v_owner uuid;
    v_subject text;
    v_content text;
begin
    if new.payment_status='payment_submitted'
       and (tg_op='INSERT'
            or old.payment_status is distinct from new.payment_status
            or old.payer_name is distinct from new.payer_name
            or old.payer_phone is distinct from new.payer_phone) then
        select b.owner_user_id into v_owner
          from public.oria_commerce_businesses b where b.id=new.business_id;
        v_subject:='Coordonnées Mobile Money communiquées';
        v_content:=format(
            'Commande %s · Payeur : %s · Compte Mobile Money : %s · Réseau : %s · Total : %s %s · À vérifier dans le compte marchand. Identifiant : %s',
            new.reference,coalesce(new.payer_name,'Non renseigné'),
            coalesce(new.payer_phone,'Non renseigné'),
            case new.payment_method when 'airtel_money' then 'Airtel Money' when 'moov_money' then 'Moov Money' else new.payment_method end,
            new.total_amount,new.currency,new.id
        );
        if not exists (
            select 1 from public.oria_commerce_customer_activities a
             where a.business_id=new.business_id and a.customer_id=new.customer_id
               and a.subject=v_subject and position(new.id::text in coalesce(a.content,''))>0
        ) and new.customer_id is not null then
            insert into public.oria_commerce_customer_activities (
                business_id,customer_id,activity_type,channel,direction,
                subject,content,created_by_user_id
            ) values (
                new.business_id,new.customer_id,'other',
                case when new.source='manual' then 'manual' else 'web' end,'inbound',
                v_subject,v_content,coalesce(new.verified_by_user_id,v_owner)
            );
        end if;
    end if;

    if new.payment_status='paid'
       and (tg_op='INSERT' or old.payment_status is distinct from new.payment_status)
       and new.customer_id is not null then
        v_subject:='Paiement de billets confirmé';
        v_content:=format(
            'Commande %s · %s · %s billet(s) · Montant encaissé : %s %s · Identifiant : %s',
            new.reference,coalesce((select e.title from public.oria_commerce_events e where e.id=new.event_id),'Événement'),
            new.quantity,new.total_amount,new.currency,new.id
        );
        if not exists (
            select 1 from public.oria_commerce_customer_activities a
             where a.business_id=new.business_id and a.customer_id=new.customer_id
               and a.subject=v_subject and position(new.id::text in coalesce(a.content,''))>0
        ) then
            insert into public.oria_commerce_customer_activities (
                business_id,customer_id,activity_type,channel,direction,
                subject,content,created_by_user_id
            ) values (
                new.business_id,new.customer_id,'other','web','internal',
                v_subject,v_content,coalesce(new.verified_by_user_id,
                    (select b.owner_user_id from public.oria_commerce_businesses b where b.id=new.business_id))
            );
        end if;
    end if;

    return new;
end;
$function$;

drop trigger if exists oria_commerce_ticket_payment_activity on public.oria_commerce_ticket_orders;
create trigger oria_commerce_ticket_payment_activity
after insert or update on public.oria_commerce_ticket_orders
for each row execute function public.oria_commerce_ticket_payment_activity_trigger_v1();

revoke all on function public.oria_commerce_ticket_order_crm_sync_trigger_v1()
    from public,anon,authenticated;
revoke all on function public.oria_commerce_ticket_payment_activity_trigger_v1()
    from public,anon,authenticated;

-- ---------------------------------------------------------------------------
-- 5) Modern Mobile Money proof: mandatory payer account name + payer phone.
-- ---------------------------------------------------------------------------
create or replace function public.oria_commerce_public_order_submit_payment_v2(
    p_access_token_sha256 text,
    p_payer_name text,
    p_payer_phone text
) returns jsonb
language plpgsql security definer set search_path=pg_catalog,public
as $function$
declare
    v_order public.oria_commerce_ticket_orders%rowtype;
begin
    if p_payer_name is null or char_length(btrim(p_payer_name)) not between 2 and 160
       or p_payer_phone is null or p_payer_phone !~ '^[+][1-9][0-9]{7,14}$' then
        raise exception 'Le nom du titulaire et le numéro du compte Mobile Money sont obligatoires.' using errcode='22023';
    end if;

    select * into v_order from public.oria_commerce_ticket_orders o
     where o.access_token_sha256=p_access_token_sha256 for update;
    if not found then raise exception 'Order not found' using errcode='P0002'; end if;
    if v_order.payment_method not in ('airtel_money','moov_money') then
        raise exception 'Public checkout accepts Airtel Money or Moov Money only' using errcode='22023';
    end if;
    if v_order.payment_status not in ('pending_payment','rejected') then
        raise exception 'Payment details already submitted or order closed' using errcode='55000';
    end if;
    if v_order.expires_at is not null and v_order.expires_at<now() then
        update public.oria_commerce_ticket_orders set payment_status='expired',updated_at=now()
         where id=v_order.id;
        raise exception 'Order payment window expired' using errcode='55000';
    end if;

    update public.oria_commerce_ticket_orders set
        payment_status='payment_submitted',
        payer_name=btrim(p_payer_name),
        payer_phone=btrim(p_payer_phone),
        payment_submitted_at=now(),
        expires_at=now()+interval '24 hours',
        updated_at=now()
     where id=v_order.id returning * into v_order;

    return jsonb_build_object(
        'id',v_order.id,'reference',v_order.reference,
        'payment_status',v_order.payment_status,
        'payer_name',v_order.payer_name,'payer_phone',v_order.payer_phone,
        'payment_submitted_at',v_order.payment_submitted_at,
        'expires_at',v_order.expires_at
    );
end;
$function$;

create or replace function public.oria_commerce_assistant_ticket_payment_submit_v2(
    p_assistant_id uuid,
    p_conversation_id uuid,
    p_visitor_token_sha256 text,
    p_order_id uuid,
    p_payer_name text,
    p_payer_phone text
) returns jsonb
language plpgsql security definer set search_path=pg_catalog,public
as $function$
declare
    v_order public.oria_commerce_ticket_orders%rowtype;
    v_result jsonb;
begin
    if p_visitor_token_sha256 is null or p_visitor_token_sha256 !~ '^[0-9a-f]{64}$' then
        raise exception 'Visitor session invalid' using errcode='42501';
    end if;
    if not exists (
        select 1 from public.oria_assistant_conversations c
         where c.id=p_conversation_id and c.assistant_id=p_assistant_id
           and c.visitor_token_hash=p_visitor_token_sha256
    ) then
        raise exception 'Visitor conversation not found' using errcode='42501';
    end if;

    select o.* into v_order
      from public.oria_commerce_assistant_ticket_orders m
      join public.oria_commerce_ticket_orders o on o.id=m.order_id
     where m.assistant_id=p_assistant_id
       and m.conversation_id=p_conversation_id
       and m.visitor_token_sha256=p_visitor_token_sha256
       and o.id=p_order_id
     for update of o;
    if not found then raise exception 'Assistant ticket order not found' using errcode='P0002'; end if;

    v_result:=public.oria_commerce_public_order_submit_payment_v2(
        v_order.access_token_sha256,p_payer_name,p_payer_phone
    );
    return jsonb_build_object('order_id',v_order.id,'order',v_result);
end;
$function$;

revoke all on function public.oria_commerce_public_order_submit_payment_v2(text,text,text)
    from public,anon,authenticated;
revoke all on function public.oria_commerce_assistant_ticket_payment_submit_v2(uuid,uuid,text,uuid,text,text)
    from public,anon,authenticated;
grant execute on function public.oria_commerce_public_order_submit_payment_v2(text,text,text) to service_role;
grant execute on function public.oria_commerce_assistant_ticket_payment_submit_v2(uuid,uuid,text,uuid,text,text) to service_role;

-- Manager confirmation no longer asks for a transaction reference. New orders
-- are validated against the payee name/number supplied by the payer. Legacy
-- orders with a historic reference remain confirmable.
create or replace function public.oria_commerce_order_validate_payment_v1(
    p_user_id uuid,p_event_id uuid,p_order_id uuid,
    p_payment_reference text,p_payment_note text
) returns jsonb
language plpgsql security definer set search_path=pg_catalog,public
as $function$
declare
    v_order public.oria_commerce_ticket_orders%rowtype;
    v_role text;
    v_tickets jsonb;
    v_index integer;
    v_reference text;
    v_ticket public.oria_commerce_tickets%rowtype;
begin
    select * into v_order from public.oria_commerce_ticket_orders o
     where o.id=p_order_id for update;
    if not found or v_order.event_id<>p_event_id then
        raise exception 'Ticket order not found' using errcode='P0002';
    end if;

    select m.role into v_role from public.oria_commerce_members m
     where m.business_id=v_order.business_id and m.user_id=p_user_id and m.status='active'
     for update;
    if not found or v_role not in ('owner','admin','operator') then
        raise exception 'Commerce write membership required' using errcode='42501';
    end if;
    if v_order.payment_status in ('cancelled','refunded','expired','rejected') then
        raise exception 'Order cannot be confirmed in its current state' using errcode='55000';
    end if;

    v_reference:=nullif(btrim(coalesce(p_payment_reference,v_order.payment_reference)),'');
    if v_order.payment_method in ('airtel_money','moov_money')
       and v_reference is null
       and (nullif(btrim(coalesce(v_order.payer_name,'')),'') is null
            or nullif(btrim(coalesce(v_order.payer_phone,'')),'') is null) then
        raise exception 'Le nom et le numéro du compte payeur sont requis avant confirmation.' using errcode='22023';
    end if;
    if v_reference is not null and char_length(v_reference) not between 3 and 120 then
        raise exception 'Invalid legacy payment reference' using errcode='22023';
    end if;

    if v_order.payment_status<>'paid' then
        if v_order.expires_at is not null and v_order.expires_at<now() then
            update public.oria_commerce_ticket_orders set payment_status='expired',updated_at=now()
             where id=v_order.id;
            raise exception 'Order reservation expired' using errcode='55000';
        end if;
        update public.oria_commerce_ticket_orders set
            payment_status='paid',paid_at=now(),verified_by_user_id=p_user_id,
            payment_reference=case when v_reference is not null then v_reference else payment_reference end,
            payment_note=coalesce(nullif(btrim(p_payment_note),''),payment_note),
            updated_at=now()
         where id=v_order.id returning * into v_order;
    end if;

    if not exists(select 1 from public.oria_commerce_tickets t where t.order_id=v_order.id) then
        for v_index in 1..v_order.quantity loop
            insert into public.oria_commerce_tickets (
                business_id,event_id,order_id,ticket_type_id,ticket_code,holder_name,holder_phone
            ) values (
                v_order.business_id,v_order.event_id,v_order.id,v_order.ticket_type_id,
                'TKT-'||upper(substr(replace(gen_random_uuid()::text,'-',''),1,10)),
                v_order.buyer_name,v_order.buyer_phone
            ) returning * into v_ticket;
        end loop;
    end if;

    select coalesce(jsonb_agg(to_jsonb(t) order by t.issued_at,t.ticket_code),'[]'::jsonb)
      into v_tickets from public.oria_commerce_tickets t where t.order_id=v_order.id;
    return (to_jsonb(v_order)-ARRAY['access_token_sha256'])||jsonb_build_object(
        'tickets',v_tickets,
        'event_title',(select e.title from public.oria_commerce_events e where e.id=v_order.event_id),
        'ticket_type_name',(select t.name from public.oria_commerce_ticket_types t where t.id=v_order.ticket_type_id)
    );
end;
$function$;

-- ---------------------------------------------------------------------------
-- 6) C6 customer memory now uses the confirmed channel identity and the
--    ticket order's actual CRM customer. No double activity is written here:
--    the C3 order trigger owns ticket purchase history for all checkout paths.
-- ---------------------------------------------------------------------------
create or replace function public.oria_commerce_assistant_ticket_customer_link_v1(
    p_assistant_id uuid,p_conversation_id uuid,p_visitor_token_sha256 text,p_order_id uuid
) returns jsonb
language plpgsql security definer set search_path=pg_catalog,public
as $function$
declare
    v_conversation public.oria_assistant_conversations%rowtype;
    v_mapping public.oria_commerce_assistant_ticket_orders%rowtype;
    v_order public.oria_commerce_ticket_orders%rowtype;
    v_customer_id uuid;
begin
    select * into v_conversation from public.oria_assistant_conversations c
     where c.id=p_conversation_id and c.assistant_id=p_assistant_id
       and c.visitor_token_hash=p_visitor_token_sha256
       and c.commerce_business_id is not null;
    if not found then
        return jsonb_build_object('linked',false,'reason','customer_profile_unavailable');
    end if;

    select * into v_mapping from public.oria_commerce_assistant_ticket_orders m
     where m.assistant_id=p_assistant_id and m.conversation_id=p_conversation_id
       and m.order_id=p_order_id and m.business_id=v_conversation.commerce_business_id
     for update;
    if not found then raise exception 'Assistant ticket order not found' using errcode='P0002'; end if;

    select * into v_order from public.oria_commerce_ticket_orders o where o.id=p_order_id;
    v_customer_id:=coalesce(v_order.customer_id,v_conversation.commerce_customer_id);
    if v_customer_id is null then
        return jsonb_build_object('linked',false,'reason','order_customer_unavailable');
    end if;

    update public.oria_commerce_assistant_ticket_orders
       set assistant_customer_id=v_customer_id
     where order_id=p_order_id;

    return jsonb_build_object('linked',true,'customer_id',v_customer_id,'order_id',p_order_id);
end;
$function$;

-- ---------------------------------------------------------------------------
-- 7) Payment-detail notification now follows payer name + phone, not references.
-- ---------------------------------------------------------------------------
create or replace function public.oria_assistant_ticket_payment_notification_trigger_v1()
returns trigger
language plpgsql security definer set search_path=pg_catalog,public
as $function$
declare
    v_mapping public.oria_commerce_assistant_ticket_orders%rowtype;
    v_assistant public.oria_assistants%rowtype;
begin
    if new.payment_status<>'payment_submitted'
       or (old.payment_status is not distinct from new.payment_status
           and old.payer_name is not distinct from new.payer_name
           and old.payer_phone is not distinct from new.payer_phone) then
        return new;
    end if;

    select * into v_mapping from public.oria_commerce_assistant_ticket_orders m
     where m.order_id=new.id;
    if not found then return new; end if;
    select * into v_assistant from public.oria_assistants a where a.id=v_mapping.assistant_id;
    if not found then return new; end if;

    perform public.oria_assistant_customer_notification_enqueue_internal_v1(
        'owner',v_assistant.owner_user_id,v_assistant.id,v_mapping.conversation_id,null,
        'payment_details_submitted','Coordonnées Mobile Money reçues',
        'Un client a communiqué le nom du titulaire et le numéro du compte Mobile Money. Vérifie le transfert avant de valider les billets.',
        '/assistant/inbox','oria-payer-details-'||new.id::text,
        'assistant-payer-details:'||new.id::text
    );
    return new;
end;
$function$;

drop trigger if exists oria_assistant_ticket_payment_notification on public.oria_commerce_ticket_orders;
create trigger oria_assistant_ticket_payment_notification
after update of payer_name,payer_phone,payment_status on public.oria_commerce_ticket_orders
for each row execute function public.oria_assistant_ticket_payment_notification_trigger_v1();

-- ---------------------------------------------------------------------------
-- 8) Legacy duplicate cleanup: merge the unique exact-name pair where one
--    WhatsApp record has no identities and one same-name record has verified
--    identities. Other same-name customers are deliberately left untouched.
-- ---------------------------------------------------------------------------
do $legacy_duplicate_cleanup$
declare
    item record;
begin
    for item in
        with identity_counts as (
            select c.id,c.business_id,c.display_name,c.source_channel,c.created_at,
                   count(i.id) as identity_count
              from public.oria_commerce_customers c
              left join public.oria_commerce_customer_identities i
                on i.business_id=c.business_id and i.customer_id=c.id
             where c.status<>'archived'
             group by c.id
        ),
        grouped as (
            select business_id,
                   lower(regexp_replace(btrim(display_name),'[[:space:]]+',' ','g')) as normalized_name,
                   count(*) as row_count,
                   count(*) filter(where identity_count>0) as identified_count,
                   count(*) filter(where identity_count=0 and source_channel='whatsapp') as unlinked_whatsapp_count,
                   (array_agg(id order by case when identity_count>0 then 0 else 1 end,created_at,id)
                      filter(where identity_count>0))[1] as canonical_id,
                   (array_agg(id order by created_at,id)
                      filter(where identity_count=0 and source_channel='whatsapp'))[1] as duplicate_id,
                   max(created_at)-min(created_at) as age_gap
              from identity_counts
             group by business_id,lower(regexp_replace(btrim(display_name),'[[:space:]]+',' ','g'))
        )
        select * from grouped
         where row_count=2 and identified_count=1 and unlinked_whatsapp_count=1
           and age_gap<=interval '7 days'
    loop
        perform public.oria_commerce_customer_merge_internal_v1(
            item.business_id,item.duplicate_id,item.canonical_id
        );
    end loop;
end;
$legacy_duplicate_cleanup$;

-- Reconcile existing ticket orders with identity matches and backfill their CRM
-- timeline. This preserves order rows and payment state; only customer_id may change.
do $ticket_history_backfill$
declare
    item record;
    v_customer_id uuid;
    v_owner uuid;
    v_event_title text;
    v_ticket_name text;
    v_content text;
begin
    for item in
        select o.id,o.business_id,o.customer_id,o.buyer_name,o.buyer_phone,o.source,
               o.reference,o.quantity,o.total_amount,o.currency,o.payment_status,
               o.event_id,o.ticket_type_id,o.created_by_user_id,
               e.title as event_title,t.name as ticket_type_name,b.owner_user_id
          from public.oria_commerce_ticket_orders o
          join public.oria_commerce_events e on e.id=o.event_id
          join public.oria_commerce_ticket_types t on t.id=o.ticket_type_id
          join public.oria_commerce_businesses b on b.id=o.business_id
    loop
        v_customer_id:=public.oria_commerce_customer_resolve_identity_internal_v1(
            item.business_id,item.customer_id,
            case when item.source='manual' then 'manual' else 'web' end,
            'phone',item.buyer_phone,item.buyer_name,
            coalesce(item.created_by_user_id,item.owner_user_id)
        );
        update public.oria_commerce_ticket_orders set customer_id=v_customer_id
         where id=item.id and customer_id is distinct from v_customer_id;

        v_content:=format(
            'Commande %s · %s · %s × %s · Total %s %s · Statut : %s · Identifiant : %s',
            item.reference,item.event_title,item.quantity,item.ticket_type_name,
            item.total_amount,item.currency,item.payment_status,item.id
        );
        if not exists (
            select 1 from public.oria_commerce_customer_activities a
             where a.business_id=item.business_id and a.customer_id=v_customer_id
               and a.subject='Achat de billets'
               and position(item.id::text in coalesce(a.content,''))>0
        ) then
            insert into public.oria_commerce_customer_activities (
                business_id,customer_id,activity_type,channel,direction,
                subject,content,created_by_user_id
            ) values (
                item.business_id,v_customer_id,'other',
                case when item.source='manual' then 'manual' else 'web' end,'inbound',
                'Achat de billets',v_content,coalesce(item.created_by_user_id,item.owner_user_id)
            );
        end if;
    end loop;
end;
$ticket_history_backfill$;

-- Enforce the same-service selection even if a caller bypasses the UI and
-- attempts to write the Assistant ticket-order bridge directly.
create or replace function public.oria_commerce_assistant_ticket_event_link_guard_v1()
returns trigger
language plpgsql
security definer
set search_path=pg_catalog,public
as $function$
begin
    if not exists (
        select 1
          from public.oria_commerce_assistant_event_links l
          join public.oria_assistants a
            on a.id=l.assistant_id
           and a.commerce_business_id=l.business_id
           and a.is_public=true
           and a.archived_at is null
         where l.assistant_id=new.assistant_id
           and l.event_id=new.event_id
           and l.business_id=new.business_id
    ) then
        raise exception 'Cet événement doit être explicitement associé à la boutique de cet assistant.'
            using errcode='55000';
    end if;
    return new;
end;
$function$;

drop trigger if exists oria_commerce_assistant_ticket_event_link_guard
    on public.oria_commerce_assistant_ticket_orders;
create trigger oria_commerce_assistant_ticket_event_link_guard
before insert or update of assistant_id,event_id,business_id
on public.oria_commerce_assistant_ticket_orders
for each row execute function public.oria_commerce_assistant_ticket_event_link_guard_v1();

revoke all on function public.oria_commerce_assistant_ticket_event_link_guard_v1()
    from public,anon,authenticated;

-- Extend the private visitor order response with both buyer identity and
-- payer identity. The payer can be different from the ticket holder.
create or replace function public.oria_commerce_assistant_ticket_orders_list_v1(
    p_assistant_id uuid,
    p_conversation_id uuid,
    p_visitor_token_sha256 text
) returns jsonb
language plpgsql
security definer
set search_path=pg_catalog,public
as $function$
declare
    v_result jsonb;
begin
    if p_visitor_token_sha256 is null or p_visitor_token_sha256 !~ '^[0-9a-f]{64}$' then
        raise exception 'Visitor session invalid' using errcode='42501';
    end if;
    if not exists (
        select 1 from public.oria_assistant_conversations c
         where c.id=p_conversation_id and c.assistant_id=p_assistant_id
           and c.visitor_token_hash=p_visitor_token_sha256
    ) then
        raise exception 'Visitor conversation not found' using errcode='42501';
    end if;

    select coalesce(jsonb_agg(jsonb_build_object(
        'order_id',o.id,
        'event_id',e.id,
        'event_title',e.title,
        'event_slug',e.slug,
        'ticket_type_id',t.id,
        'ticket_type_name',t.name,
        'buyer_name',o.buyer_name,
        'buyer_phone',o.buyer_phone,
        'payer_name',o.payer_name,
        'payer_phone',o.payer_phone,
        'quantity',o.quantity,
        'unit_price',o.unit_price,
        'total_amount',o.total_amount,
        'currency',o.currency,
        'payment_method',o.payment_method,
        'payment_status',o.payment_status,
        'payment_reference',o.payment_reference,
        'reference',o.reference,
        'expires_at',o.expires_at,
        'created_at',o.created_at,
        'airtel_money_number',e.airtel_money_number,
        'moov_money_number',e.moov_money_number,
        'payment_instructions',e.payment_instructions,
        'document',case when d.id is null then null else jsonb_build_object(
            'id',d.id,'title',d.title,'file_name',d.file_name,'published_at',d.published_at
        ) end
    ) order by o.created_at desc),'[]'::jsonb)
      into v_result
      from public.oria_commerce_assistant_ticket_orders m
      join public.oria_commerce_ticket_orders o on o.id=m.order_id
      join public.oria_commerce_events e on e.id=o.event_id
      join public.oria_commerce_ticket_types t on t.id=o.ticket_type_id
      left join public.oria_commerce_assistant_documents d
        on d.ticket_order_id=o.id and d.status='published'
     where m.assistant_id=p_assistant_id
       and m.conversation_id=p_conversation_id
       and m.visitor_token_sha256=p_visitor_token_sha256;
    return v_result;
end;
$function$;

revoke all on function public.oria_commerce_assistant_ticket_orders_list_v1(uuid,uuid,text)
    from public,anon,authenticated;
grant execute on function public.oria_commerce_assistant_ticket_orders_list_v1(uuid,uuid,text)
    to service_role;

-- Assistant customer order listing also includes ticket buyer identity and the
-- actual Mobile Money payer identity. This lets the visitor correct payer info
-- without confusing it with the name printed on the ticket.
create or replace function public.oria_commerce_assistant_ticket_orders_list_v1(
    p_assistant_id uuid,
    p_conversation_id uuid,
    p_visitor_token_sha256 text
) returns jsonb
language plpgsql
security definer
set search_path=pg_catalog,public
as $function$
declare
    v_result jsonb;
begin
    if p_visitor_token_sha256 is null or p_visitor_token_sha256 !~ '^[0-9a-f]{64}$' then
        raise exception 'Visitor session invalid' using errcode='42501';
    end if;
    if not exists (
        select 1 from public.oria_assistant_conversations c
         where c.id=p_conversation_id and c.assistant_id=p_assistant_id
           and c.visitor_token_hash=p_visitor_token_sha256
    ) then
        raise exception 'Visitor conversation not found' using errcode='42501';
    end if;

    select coalesce(jsonb_agg(jsonb_build_object(
        'order_id',o.id,
        'event_id',e.id,
        'event_title',e.title,
        'event_slug',e.slug,
        'ticket_type_id',t.id,
        'ticket_type_name',t.name,
        'buyer_name',o.buyer_name,
        'buyer_phone',o.buyer_phone,
        'payer_name',o.payer_name,
        'payer_phone',o.payer_phone,
        'quantity',o.quantity,
        'unit_price',o.unit_price,
        'total_amount',o.total_amount,
        'currency',o.currency,
        'payment_method',o.payment_method,
        'payment_status',o.payment_status,
        'payment_reference',o.payment_reference,
        'reference',o.reference,
        'expires_at',o.expires_at,
        'created_at',o.created_at,
        'airtel_money_number',e.airtel_money_number,
        'moov_money_number',e.moov_money_number,
        'payment_instructions',e.payment_instructions,
        'document',case when d.id is null then null else jsonb_build_object(
            'id',d.id,'title',d.title,'file_name',d.file_name,'published_at',d.published_at
        ) end
    ) order by o.created_at desc),'[]'::jsonb)
      into v_result
      from public.oria_commerce_assistant_ticket_orders m
      join public.oria_commerce_ticket_orders o on o.id=m.order_id
      join public.oria_commerce_events e on e.id=o.event_id
      join public.oria_commerce_ticket_types t on t.id=o.ticket_type_id
      left join public.oria_commerce_assistant_documents d
        on d.ticket_order_id=o.id and d.status='published'
     where m.assistant_id=p_assistant_id
       and m.conversation_id=p_conversation_id
       and m.visitor_token_sha256=p_visitor_token_sha256;
    return v_result;
end;
$function$;

revoke all on function public.oria_commerce_assistant_ticket_orders_list_v1(uuid,uuid,text)
    from public,anon,authenticated;
grant execute on function public.oria_commerce_assistant_ticket_orders_list_v1(uuid,uuid,text)
    to service_role;

-- Manual / event-team sales use the same CRM identity resolver and the same
-- payer-name/phone requirement as public checkout. New Mobile Money orders no
-- longer store free-form transaction references.
create or replace function public.oria_commerce_order_create_manual_v2(
    p_user_id uuid,
    p_event_id uuid,
    p_ticket_type_id uuid,
    p_quantity integer,
    p_buyer_name text,
    p_buyer_phone text,
    p_payment_method text,
    p_payer_name text,
    p_payer_phone text,
    p_payment_note text
) returns jsonb
language plpgsql
security definer
set search_path=pg_catalog,public
as $function$
declare
    v_event public.oria_commerce_events%rowtype;
    v_type public.oria_commerce_ticket_types%rowtype;
    v_order public.oria_commerce_ticket_orders%rowtype;
    v_role text;
    v_reserved bigint;
    v_customer_id uuid;
    v_is_mobile_money boolean;
begin
    select * into v_event from public.oria_commerce_events e where e.id=p_event_id for update;
    if not found then raise exception 'Commerce event not found' using errcode='P0002'; end if;

    select m.role into v_role from public.oria_commerce_members m
     where m.business_id=v_event.business_id and m.user_id=p_user_id and m.status='active'
     for update;
    if not found or v_role not in ('owner','admin','operator') then
        raise exception 'Commerce write membership required' using errcode='42501';
    end if;
    if v_event.status not in ('draft','published') then
        raise exception 'Event not available for sales' using errcode='55000';
    end if;

    select * into v_type from public.oria_commerce_ticket_types t
     where t.id=p_ticket_type_id and t.event_id=p_event_id
       and t.business_id=v_event.business_id and t.is_active=true
     for update;
    if not found then raise exception 'Ticket type not found' using errcode='P0002'; end if;

    v_is_mobile_money:=p_payment_method in ('airtel_money','moov_money');
    if p_quantity is null or p_quantity not between 1 and 8
       or p_buyer_name is null or char_length(btrim(p_buyer_name)) not between 1 and 160
       or p_buyer_phone is null or p_buyer_phone !~ '^[+][1-9][0-9]{7,14}$'
       or p_payment_method not in ('airtel_money','moov_money','cash','other')
       or (v_is_mobile_money and (
            p_payer_name is null or char_length(btrim(p_payer_name)) not between 2 and 160
            or p_payer_phone is null or p_payer_phone !~ '^[+][1-9][0-9]{7,14}$'
       ))
       or (p_payment_note is not null and char_length(p_payment_note)>1000) then
        raise exception 'Invalid manual order details; Mobile Money payer name and phone are required'
            using errcode='22023';
    end if;

    select coalesce(sum(o.quantity),0) into v_reserved
      from public.oria_commerce_ticket_orders o
     where o.ticket_type_id=v_type.id
       and o.payment_status in ('pending_payment','payment_submitted','paid')
       and (o.payment_status='paid' or o.expires_at>now());
    if v_reserved+p_quantity>v_type.quantity_total then
        raise exception 'Not enough tickets available' using errcode='22023';
    end if;

    v_customer_id:=public.oria_commerce_customer_resolve_identity_internal_v1(
        v_event.business_id,null,'manual','phone',btrim(p_buyer_phone),btrim(p_buyer_name),p_user_id
    );

    insert into public.oria_commerce_ticket_orders (
        business_id,event_id,ticket_type_id,customer_id,reference,buyer_name,buyer_phone,
        quantity,unit_price,total_amount,currency,payment_method,payment_status,
        payer_name,payer_phone,payment_reference,payment_note,source,created_by_user_id,expires_at
    ) values (
        v_event.business_id,v_event.id,v_type.id,v_customer_id,
        'EVT-'||upper(substr(replace(gen_random_uuid()::text,'-',''),1,10)),
        btrim(p_buyer_name),btrim(p_buyer_phone),
        p_quantity,v_type.unit_price,v_type.unit_price*p_quantity,v_event.currency,
        p_payment_method,
        case when v_is_mobile_money then 'payment_submitted' else 'pending_payment' end,
        case when v_is_mobile_money then btrim(p_payer_name) else null end,
        case when v_is_mobile_money then btrim(p_payer_phone) else null end,
        null,nullif(btrim(coalesce(p_payment_note,'')),''),
        'manual',p_user_id,now()+interval '24 hours'
    ) returning * into v_order;

    return (to_jsonb(v_order)-ARRAY['access_token_sha256'])
        || jsonb_build_object('ticket_type_name',v_type.name,'event_title',v_event.title);
end;
$function$;

revoke all on function public.oria_commerce_order_create_manual_v2(uuid,uuid,uuid,integer,text,text,text,text,text,text)
    from public,anon,authenticated;
grant execute on function public.oria_commerce_order_create_manual_v2(uuid,uuid,uuid,integer,text,text,text,text,text,text)
    to service_role;


commit;
