-- ORIA Commerce C10: attach an eligible public Assistant to its owner's
-- Commerce business at the moment the owner links an event to the Assistant.
-- This lets owners connect previously standalone Assistants without changing
-- existing event, ticket or CRM data.
begin;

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
      from public.oria_commerce_events e where e.id=p_event_id;
    if not found then
        raise exception 'Commerce event not found' using errcode='P0002';
    end if;

    if not exists (
        select 1 from public.oria_commerce_members m
         where m.business_id=v_business_id and m.user_id=p_user_id and m.status='active'
    ) then
        raise exception 'Commerce membership required' using errcode='42501';
    end if;

    select coalesce(jsonb_agg(
        jsonb_build_object(
            'id',a.id,
            'name',a.name,
            'slug',a.slug,
            'is_public',a.is_public,
            'business_linked',coalesce(a.commerce_business_id=v_business_id,false),
            'linked',exists(
                select 1 from public.oria_commerce_assistant_event_links l
                 where l.assistant_id=a.id and l.event_id=p_event_id
                   and l.business_id=v_business_id
            )
        ) order by a.created_at desc
    ),'[]'::jsonb)
      into v_result
      from public.oria_assistants a
     where a.owner_user_id=(
         select b.owner_user_id from public.oria_commerce_businesses b where b.id=v_business_id
     )
       and (a.commerce_business_id is null or a.commerce_business_id=v_business_id)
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
    if not found then
        raise exception 'Commerce event not found' using errcode='P0002';
    end if;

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
       and (a.commerce_business_id is null or a.commerce_business_id=v_event.business_id)
       and a.archived_at is null
       and a.is_public=true
     for update;
    if not found then
        raise exception 'Choisis un assistant public appartenant au propriétaire de cette entreprise.'
            using errcode='22023';
    end if;

    if coalesce(p_enabled,false) then
        -- The owner's explicit event link also attaches this Assistant to the
        -- same Commerce business. An Assistant already linked elsewhere is
        -- excluded above and cannot be silently moved.
        update public.oria_assistants
           set commerce_business_id=v_event.business_id,updated_at=now()
         where id=v_assistant.id and commerce_business_id is null;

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
        'business_id',v_event.business_id,
        'business_linked',coalesce(p_enabled,false) or v_assistant.commerce_business_id=v_event.business_id,
        'linked',coalesce(p_enabled,false)
    );
end;
$function$;

revoke all on function public.oria_commerce_event_assistant_links_list_v1(uuid,uuid)
    from public,anon,authenticated;
revoke all on function public.oria_commerce_event_assistant_link_set_v1(uuid,uuid,uuid,boolean)
    from public,anon,authenticated;
grant execute on function public.oria_commerce_event_assistant_links_list_v1(uuid,uuid)
    to service_role;
grant execute on function public.oria_commerce_event_assistant_link_set_v1(uuid,uuid,uuid,boolean)
    to service_role;

commit;
