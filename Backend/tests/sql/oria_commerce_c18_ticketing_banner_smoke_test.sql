do $$
begin
    if not exists (
        select 1
          from information_schema.columns
         where table_schema = 'public'
           and table_name = 'oria_commerce_events'
           and column_name = 'banner_storage_path'
    ) then
        raise exception 'C18 event banner metadata column is missing';
    end if;

    if not exists (
        select 1 from storage.buckets
         where id = 'oria-commerce-ticket-banners' and public = true
    ) then
        raise exception 'C18 public ticket banner bucket is missing';
    end if;

    if not has_function_privilege(
        'service_role',
        'public.oria_commerce_event_banner_set_v1(uuid,uuid,text)',
        'EXECUTE'
    ) then
        raise exception 'C18 backend service role cannot update event banners';
    end if;

    if has_function_privilege(
        'anon',
        'public.oria_commerce_event_banner_set_v1(uuid,uuid,text)',
        'EXECUTE'
    ) or has_function_privilege(
        'authenticated',
        'public.oria_commerce_event_banner_set_v1(uuid,uuid,text)',
        'EXECUTE'
    ) then
        raise exception 'C18 event banner update RPC is exposed to browser roles';
    end if;
end
$$;
