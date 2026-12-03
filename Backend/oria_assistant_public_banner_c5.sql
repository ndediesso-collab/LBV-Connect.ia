-- ORIA Assistant public banner C5.
-- One public raster banner per assistant. Uploads and deletes are performed
-- only by the authenticated backend using the Supabase service role.

begin;

alter table public.oria_assistants
    add column if not exists banner_storage_path text;

do $banner_constraint$
begin
    if not exists (
        select 1
          from pg_catalog.pg_constraint
         where conname = 'oria_assistants_banner_storage_path_valid'
           and conrelid = 'public.oria_assistants'::regclass
    ) then
        alter table public.oria_assistants
            add constraint oria_assistants_banner_storage_path_valid
            check (
                banner_storage_path is null
                or banner_storage_path ~ '^[0-9a-fA-F-]{36}/[0-9a-f]{32}\\.(jpg|png|webp)$'
            );
    end if;
end;
$banner_constraint$;

insert into storage.buckets (
    id,
    name,
    public,
    file_size_limit,
    allowed_mime_types
)
values (
    'oria-assistant-public-banners',
    'oria-assistant-public-banners',
    true,
    5242880,
    array['image/jpeg', 'image/png', 'image/webp']::text[]
)
on conflict (id) do update
   set name = excluded.name,
       public = true,
       file_size_limit = excluded.file_size_limit,
       allowed_mime_types = excluded.allowed_mime_types;

comment on column public.oria_assistants.banner_storage_path is
    'Storage object path for the public raster banner. Null means no custom banner.';

commit;
