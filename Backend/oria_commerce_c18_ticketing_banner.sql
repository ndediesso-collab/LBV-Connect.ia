-- ORIA Commerce C18: independent public ticketing banner per event.
alter table public.oria_commerce_events
    add column if not exists banner_storage_path text;

insert into storage.buckets (id, name, public, file_size_limit, allowed_mime_types)
values (
    'oria-commerce-ticket-banners',
    'oria-commerce-ticket-banners',
    true,
    5242880,
    array['image/jpeg', 'image/png', 'image/webp']
)
on conflict (id) do update
set public = excluded.public,
    file_size_limit = excluded.file_size_limit,
    allowed_mime_types = excluded.allowed_mime_types;

create or replace function public.oria_commerce_event_banner_set_v1(
    p_user_id uuid,
    p_event_id uuid,
    p_banner_storage_path text
) returns jsonb
language plpgsql
security definer
set search_path = pg_catalog, public
as $function$
declare
    v_event public.oria_commerce_events%rowtype;
    v_role text;
begin
    select * into v_event
      from public.oria_commerce_events e
     where e.id = p_event_id
     for update;

    if not found then
        raise exception 'Commerce event not found' using errcode = 'P0002';
    end if;

    select m.role into v_role
      from public.oria_commerce_members m
     where m.business_id = v_event.business_id
       and m.user_id = p_user_id
       and m.status = 'active'
     for update;

    if not found or v_role not in ('owner', 'admin', 'operator') then
        raise exception 'Commerce write membership required' using errcode = '42501';
    end if;

    if p_banner_storage_path is not null
       and p_banner_storage_path !~ (
           '^' || p_event_id::text || '/[a-f0-9]{32}\\.(jpg|png|webp)$'
       ) then
        raise exception 'Invalid event banner storage path' using errcode = '22023';
    end if;

    update public.oria_commerce_events
       set banner_storage_path = p_banner_storage_path,
           updated_at = now()
     where id = p_event_id
     returning * into v_event;

    return jsonb_build_object(
        'id', v_event.id,
        'banner_storage_path', v_event.banner_storage_path,
        'updated_at', v_event.updated_at
    );
end;
$function$;

revoke all on function public.oria_commerce_event_banner_set_v1(uuid, uuid, text) from public, anon, authenticated;
grant execute on function public.oria_commerce_event_banner_set_v1(uuid, uuid, text) to service_role;

do $$
begin
    if not exists (
        select 1 from pg_constraint
         where conrelid = 'public.oria_commerce_events'::regclass
           and conname = 'oria_commerce_events_banner_path_valid'
    ) then
        alter table public.oria_commerce_events
            add constraint oria_commerce_events_banner_path_valid
            check (
                banner_storage_path is null
                or banner_storage_path ~ '^[0-9a-f-]{36}/[a-f0-9]{32}\\.(jpg|png|webp)$'
            );
    end if;
end
$$;
