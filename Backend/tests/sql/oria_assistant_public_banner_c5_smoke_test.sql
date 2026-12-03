-- C5 smoke test: per-assistant public banner storage configuration.
-- Runs on disposable PostgreSQL CI. No production file or row is created.
begin;

do $assistant_public_banner_c5$
declare
    v_public boolean;
    v_size_limit bigint;
    v_mime_types text[];
begin
    if not exists (
        select 1
          from information_schema.columns
         where table_schema = 'public'
           and table_name = 'oria_assistants'
           and column_name = 'banner_storage_path'
    ) then
        raise exception 'ORIA Assistant banner path column is missing';
    end if;

    select public, file_size_limit, allowed_mime_types
      into v_public, v_size_limit, v_mime_types
      from storage.buckets
     where id = 'oria-assistant-public-banners';

    if not found then
        raise exception 'ORIA Assistant public banner bucket is missing';
    end if;
    if v_public is not true then
        raise exception 'ORIA Assistant banner bucket must be publicly readable';
    end if;
    if v_size_limit <> 5242880 then
        raise exception 'ORIA Assistant banner bucket must enforce a 5 MiB file limit';
    end if;
    if not (v_mime_types @> array['image/jpeg', 'image/png', 'image/webp']::text[]) then
        raise exception 'ORIA Assistant banner bucket MIME allowlist is incomplete';
    end if;
end;
$assistant_public_banner_c5$;

rollback;
