-- C10 isolated PostgreSQL smoke test: a public Assistant belonging to the
-- Commerce owner can be attached by explicitly linking an event.
begin;

do $c10$
declare
    v_owner constant uuid := 'c10c10c1-c010-4c10-8c10-c10c10c10c01';
    v_assistant constant uuid := 'c10c10c1-c010-4c10-8c10-c10c10c10c02';
    v_business_id uuid;
    v_event_id uuid;
    v_ticket_type_id uuid;
    v_links jsonb;
    v_public_events jsonb;
    v_result jsonb;
begin
    insert into auth.users (id,email,email_confirmed_at,phone,phone_confirmed_at)
    values (v_owner,'c10-owner@example.test',now(),'+24106000101',now());

    select (public.oria_commerce_create_business_v1(
        v_owner,'C10 linking smoke',null,null,'events','GA','XAF','Africa/Libreville'
    )->>'id')::uuid into v_business_id;

    -- The Assistant is public, belongs to the same owner, but is not yet
    -- attached to any Commerce business.
    insert into public.oria_assistants (
        id,owner_user_id,name,slug,is_public,commerce_business_id
    ) values (
        v_assistant,v_owner,'C10 Service','c10-service-smoke',true,null
    );

    select (public.oria_commerce_event_create_v1(
        v_owner,v_business_id,'c10-linked-event','C10 Service',
        'Event for the C10 linking test','Libreville',
        now()+interval '7 days',now()+interval '7 days 3 hours',
        now()-interval '1 day',now()+interval '6 days',
        '+24107700001','+24106000001','Airtel Money ou Moov Money.'
    )->>'id')::uuid into v_event_id;

    select (public.oria_commerce_ticket_type_create_v1(
        v_owner,v_event_id,'Standard','Accès standard',3000,20
    )->>'id')::uuid into v_ticket_type_id;
    perform public.oria_commerce_event_set_status_v1(v_owner,v_event_id,'published');

    v_links:=public.oria_commerce_event_assistant_links_list_v1(v_owner,v_event_id);
    if not exists (
        select 1 from jsonb_array_elements(v_links) item
         where item->>'id'=v_assistant::text
           and item->>'business_linked'='false'
           and item->>'linked'='false'
    ) then
        raise exception 'C10 unlinked public Assistant was not offered to its Commerce owner';
    end if;

    v_result:=public.oria_commerce_event_assistant_link_set_v1(
        v_owner,v_event_id,v_assistant,true
    );
    if v_result->>'linked'<>'true' or v_result->>'business_linked'<>'true' then
        raise exception 'C10 linking the event did not attach the Assistant to Commerce';
    end if;

    if (select commerce_business_id from public.oria_assistants where id=v_assistant)<>v_business_id then
        raise exception 'C10 did not persist the Assistant Commerce business link';
    end if;

    v_public_events:=public.oria_commerce_assistant_public_events_v1('c10-service-smoke');
    if jsonb_array_length(v_public_events)<>1 or v_public_events->0->>'slug'<>'c10-linked-event' then
        raise exception 'C10 linked event was not exposed by the public Assistant shop';
    end if;

    perform public.oria_commerce_event_assistant_link_set_v1(
        v_owner,v_event_id,v_assistant,false
    );
    if jsonb_array_length(public.oria_commerce_assistant_public_events_v1('c10-service-smoke'))<>0 then
        raise exception 'C10 unlink did not remove the event from the public Assistant shop';
    end if;

    v_links:=public.oria_commerce_event_assistant_links_list_v1(v_owner,v_event_id);
    if not exists (
        select 1 from jsonb_array_elements(v_links) item
         where item->>'id'=v_assistant::text
           and item->>'business_linked'='true'
           and item->>'linked'='false'
    ) then
        raise exception 'C10 unlink must preserve the Assistant business link';
    end if;
end;
$c10$;

rollback;
select 'ORIA Commerce/Assistant C10 smoke test: PASS' as result;
