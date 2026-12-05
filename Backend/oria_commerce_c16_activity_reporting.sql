-- ORIA Activite C16: activity-wide commercial reports.
-- Existing Assistant-only reports remain valid; business_id scopes new Activity reports.
begin;

alter table public.oria_assistant_commercial_reports
    add column if not exists business_id uuid
        references public.oria_commerce_businesses(id) on delete restrict;

create index if not exists oria_activity_commercial_reports_owner_business_generated_idx
    on public.oria_assistant_commercial_reports (owner_user_id, business_id, generated_at desc)
    where business_id is not null;

create or replace function public.oria_assistant_commercial_reports_guard_owner_v1()
returns trigger
language plpgsql
security definer
set search_path = pg_catalog, public
as $function$
declare
    assistant_owner uuid;
    assistant_business uuid;
begin
    if new.assistant_id is not null then
        select a.owner_user_id, a.commerce_business_id
          into assistant_owner, assistant_business
          from public.oria_assistants a
         where a.id = new.assistant_id;

        if not found or assistant_owner is distinct from new.owner_user_id then
            raise exception 'ORIA commercial report assistant owner mismatch' using errcode = '42501';
        end if;

        if new.business_id is not null
           and assistant_business is distinct from new.business_id then
            raise exception 'ORIA commercial report assistant activity mismatch' using errcode = '42501';
        end if;
    end if;

    if new.business_id is not null and not exists (
        select 1
          from public.oria_commerce_members m
         where m.business_id = new.business_id
           and m.user_id = new.owner_user_id
           and m.status = 'active'
    ) then
        raise exception 'ORIA commercial report activity membership required' using errcode = '42501';
    end if;

    return new;
end;
$function$;

revoke all on function public.oria_assistant_commercial_reports_guard_owner_v1()
    from public, anon, authenticated;

grant execute on function public.oria_assistant_commercial_reports_guard_owner_v1()
    to service_role;

comment on column public.oria_assistant_commercial_reports.business_id is
    'Optional activity scope for ORIA Activite reports; null is retained for legacy Assistant-only reports.';

commit;
