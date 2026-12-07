-- C19 smoke test: event edits and category price/capacity changes remain available after publication.
begin;

do $c19$
declare
    v_owner uuid := '29292929-2929-4929-8929-292929292901';
    v_business jsonb;
    v_business_id uuid;
    v_event jsonb;
    v_event_id uuid;
    v_type jsonb;
    v_type_id uuid;
    v_updated jsonb;
    v_archived jsonb;
    v_public_hidden boolean := false;
begin
    insert into auth.users (id, email, email_confirmed_at, phone, phone_confirmed_at)
    values (v_owner, 'owner-c19-smoke@example.invalid', now(), '+24107000991', now());

    select public.oria_commerce_create_business_v1(
        v_owner, 'ORIA C19 ticketing edit smoke', null, null, 'events', 'GA', 'XAF', 'Africa/Libreville'
    ) into v_business;
    v_business_id := (v_business ->> 'id')::uuid;

    select public.oria_commerce_event_create_v1(
        v_owner, v_business_id, 'c19-ticketing-edit-smoke', 'Event initial',
        'Description initiale', 'Libreville',
        now() + interval '10 days', now() + interval '10 days 4 hours',
        now(), now() + interval '9 days',
        '+24107000991', '+24106000991', 'Consignes initiales'
    ) into v_event;
    v_event_id := (v_event ->> 'id')::uuid;

    select public.oria_commerce_ticket_type_create_v1(
        v_owner, v_event_id, 'Standard', 'Entrée standard', 4000, 100
    ) into v_type;
    v_type_id := (v_type ->> 'id')::uuid;

    select public.oria_commerce_event_set_status_v1(v_owner, v_event_id, 'published') into v_event;

    -- Event metadata can be changed after publication.
    select public.oria_commerce_event_update_v1(
        v_owner, v_event_id, 'Event mis à jour', 'Nouvelle description', 'Nouvelle salle',
        now() + interval '12 days', now() + interval '12 days 3 hours',
        now(), now() + interval '11 days',
        '+24107000888', '+24106000888', 'Nouvelles consignes'
    ) into v_updated;
    if v_updated ->> 'title' <> 'Event mis à jour'
       or v_updated ->> 'venue' <> 'Nouvelle salle'
       or (v_updated ->> 'starts_at')::timestamptz < now() + interval '11 days' then
        raise exception 'Published event metadata was not updated';
    end if;

    -- Price, quantity and description can be changed after publication.
    select public.oria_commerce_ticket_type_update_v1(
        v_owner, v_event_id, v_type_id, 'Standard', 'Tarif actualisé', 5500, 120, true
    ) into v_updated;
    if (v_updated ->> 'unit_price')::bigint <> 5500
       or (v_updated ->> 'quantity_total')::integer <> 120 then
        raise exception 'Published ticket type was not updated';
    end if;

    -- New categories can also be added after publication.
    select public.oria_commerce_ticket_type_create_v1(
        v_owner, v_event_id, 'VIP', 'Accès VIP', 12000, 25
    ) into v_type;
    if v_type ->> 'name' <> 'VIP' then
        raise exception 'Published event did not accept a new ticket category';
    end if;

    -- Archiving closes the public event but preserves its event and sales rows.
    select public.oria_commerce_event_archive_v1(v_owner, v_event_id) into v_archived;
    if v_archived ->> 'archived_at' is null then
        raise exception 'Event was not archived';
    end if;
    if not exists (
        select 1 from public.oria_commerce_events e
         where e.id = v_event_id and e.archived_at is not null and e.status = 'cancelled'
    ) then
        raise exception 'Archived event status was not persisted';
    end if;
    if exists (
        select 1 from public.oria_commerce_ticket_types t
         where t.event_id = v_event_id
    ) is false then
        raise exception 'Archiving deleted the ticket history';
    end if;

    begin
        perform public.oria_commerce_event_public_get_v1('c19-ticketing-edit-smoke');
    exception when others then
        v_public_hidden := true;
    end;
    if not v_public_hidden then
        raise exception 'Archived event remains publicly visible';
    end if;
end
$c19$;

rollback;
