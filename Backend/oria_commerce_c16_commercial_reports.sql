-- ORIA Activite C16 : snapshots et historique du bilan commercial global.
-- Migration additive apres C1-C15 et phases 6-7.
-- Aucun rapport ne contient de dossier client nominatif : seuls les agregats sont stockes.

begin;

create table if not exists public.oria_commerce_commercial_reports (
    id uuid primary key default gen_random_uuid(),
    business_id uuid not null references public.oria_commerce_businesses(id) on delete restrict,
    created_by_user_id uuid not null references auth.users(id) on delete restrict,
    period_start date not null,
    period_end date not null,
    source_snapshot jsonb not null default '{}'::jsonb,
    analysis_content jsonb not null default '{}'::jsonb,
    generated_at timestamptz,
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now(),
    constraint oria_commerce_commercial_reports_period_valid check (period_end >= period_start),
    constraint oria_commerce_commercial_reports_snapshot_object check (jsonb_typeof(source_snapshot) = 'object'),
    constraint oria_commerce_commercial_reports_analysis_object check (jsonb_typeof(analysis_content) = 'object'),
    constraint oria_commerce_commercial_reports_id_business_unique unique (id,business_id)
);

create index if not exists oria_commerce_commercial_reports_business_created_idx
    on public.oria_commerce_commercial_reports (business_id,created_at desc);
create index if not exists oria_commerce_commercial_reports_business_period_idx
    on public.oria_commerce_commercial_reports (business_id,period_start,period_end);

alter table public.oria_commerce_commercial_reports enable row level security;
revoke all on table public.oria_commerce_commercial_reports from public,anon,authenticated,service_role;
grant select,insert,update on table public.oria_commerce_commercial_reports to service_role;

comment on table public.oria_commerce_commercial_reports is
    'Historique des bilans commerciaux globaux par activite. Les snapshots sont agreges et ne contiennent pas de donnees personnelles clients.';

commit;
