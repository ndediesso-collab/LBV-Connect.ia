-- ORIA Commerce C3.2: per-business WhatsApp Cloud API connections.
-- Apply after C1, C2, C3 and the ORIA Assistant archive migration.
begin;

create table if not exists public.oria_commerce_whatsapp_connections (
    id uuid primary key default gen_random_uuid(),
    owner_user_id uuid not null references auth.users(id) on delete restrict,
    business_id uuid not null references public.oria_commerce_businesses(id) on delete restrict,
    assistant_id uuid not null references public.oria_assistants(id) on delete restrict,
    messaging_account_id text not null,
    phone_number_id text not null,
    meta_business_id text,
    display_phone_number text,
    verified_name text,
    access_token_encrypted text not null,
    token_expires_at timestamptz,
    is_on_biz_app boolean not null default false,
    status text not null default 'pending_pin'
        check (status in ('pending_pin', 'connected', 'disconnected')),
    connected_at timestamptz,
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now(),
    constraint oria_commerce_whatsapp_business_unique unique (business_id),
    constraint oria_commerce_whatsapp_assistant_unique unique (assistant_id),
    constraint oria_commerce_whatsapp_phone_unique unique (phone_number_id),
    constraint oria_commerce_whatsapp_messaging_account_valid
        check (messaging_account_id ~ '^[0-9]{5,32}$'),
    constraint oria_commerce_whatsapp_phone_id_valid
        check (phone_number_id ~ '^[0-9]{5,32}$'),
    constraint oria_commerce_whatsapp_meta_business_valid
        check (meta_business_id is null or meta_business_id ~ '^[0-9]{5,32}$')
);

create index if not exists oria_commerce_whatsapp_owner_status_idx
    on public.oria_commerce_whatsapp_connections (owner_user_id, status);
create index if not exists oria_commerce_whatsapp_messaging_account_idx
    on public.oria_commerce_whatsapp_connections (messaging_account_id);

create or replace function public.oria_commerce_whatsapp_connection_guard_v1()
returns trigger
language plpgsql
security definer
set search_path = pg_catalog, public
as $function$
declare
    v_business_owner uuid;
    v_assistant_owner uuid;
    v_assistant_public boolean;
    v_assistant_archived_at timestamptz;
begin
    select b.owner_user_id into v_business_owner
      from public.oria_commerce_businesses b
     where b.id = new.business_id and b.archived_at is null;
    if not found or v_business_owner <> new.owner_user_id then
        raise exception 'WhatsApp connection business owner mismatch' using errcode = '42501';
    end if;

    if not exists (
        select 1 from public.oria_commerce_members m
         where m.business_id = new.business_id
           and m.user_id = new.owner_user_id
           and m.role = 'owner'
           and m.status = 'active'
    ) then
        raise exception 'Active Commerce owner membership required' using errcode = '42501';
    end if;

    select a.owner_user_id, a.is_public, a.archived_at
      into v_assistant_owner, v_assistant_public, v_assistant_archived_at
      from public.oria_assistants a
     where a.id = new.assistant_id;
    if not found
       or v_assistant_owner <> new.owner_user_id
       or v_assistant_public is distinct from true
       or v_assistant_archived_at is not null then
        raise exception 'WhatsApp assistant must be active, public and owned by the same user'
            using errcode = '42501';
    end if;

    new.updated_at := now();
    if new.status = 'connected' and new.connected_at is null then
        new.connected_at := now();
    end if;
    return new;
end;
$function$;

drop trigger if exists oria_commerce_whatsapp_connection_guard
    on public.oria_commerce_whatsapp_connections;
create trigger oria_commerce_whatsapp_connection_guard
before insert or update on public.oria_commerce_whatsapp_connections
for each row execute function public.oria_commerce_whatsapp_connection_guard_v1();

alter table public.oria_commerce_whatsapp_connections enable row level security;
revoke all on public.oria_commerce_whatsapp_connections from anon, authenticated;
grant select, insert, update, delete on public.oria_commerce_whatsapp_connections to service_role;
revoke all on function public.oria_commerce_whatsapp_connection_guard_v1() from public, anon, authenticated;
grant execute on function public.oria_commerce_whatsapp_connection_guard_v1() to service_role;

commit;
