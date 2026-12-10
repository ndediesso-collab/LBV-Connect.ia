-- ORIA CODE PHASE 5.5 — separate Code wallet, billed agent plans and approval state.
-- DEPENDS ON: Oria Code phases 1, 5.1, 5.3 and 5.4.
-- Execute manually in Supabase SQL Editor after reviewing this file.

create table if not exists public.oria_code_wallets (
    user_id uuid primary key references auth.users(id) on delete cascade,
    balance_credits bigint not null default 0 check (balance_credits >= 0),
    reserved_credits bigint not null default 0 check (reserved_credits >= 0),
    total_credited bigint not null default 0 check (total_credited >= 0),
    total_spent bigint not null default 0 check (total_spent >= 0),
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now()
);

create table if not exists public.oria_code_wallet_reservations (
    id uuid primary key,
    user_id uuid not null references auth.users(id) on delete cascade,
    reserved_credits bigint not null check (reserved_credits > 0),
    actual_credits bigint null check (actual_credits is null or actual_credits >= 0),
    api_cost_xaf numeric(18,4) null check (api_cost_xaf is null or api_cost_xaf >= 0),
    status text not null default 'reserved' check (status in ('reserved','settled','released','uncertain')),
    metadata jsonb not null default '{}'::jsonb,
    reconciliation_reason text null,
    created_at timestamptz not null default now(),
    settled_at timestamptz null,
    constraint oria_code_wallet_reservation_user_unique unique (id, user_id)
);

create table if not exists public.oria_code_wallet_ledger (
    id uuid primary key default gen_random_uuid(),
    user_id uuid not null references auth.users(id) on delete cascade,
    entry_type text not null check (entry_type in ('topup','usage','release','adjustment')),
    amount_credits bigint not null check (amount_credits <> 0),
    reference_id text not null,
    api_cost_xaf numeric(18,4) null check (api_cost_xaf is null or api_cost_xaf >= 0),
    metadata jsonb not null default '{}'::jsonb,
    created_at timestamptz not null default now(),
    constraint oria_code_wallet_ledger_reference_unique unique (user_id, entry_type, reference_id)
);

create table if not exists public.oria_code_agent_plans (
    id uuid primary key default gen_random_uuid(),
    user_id uuid not null references auth.users(id) on delete cascade,
    project_id uuid not null,
    request_key text not null check (char_length(request_key) between 8 and 120),
    prompt text not null check (char_length(btrim(prompt)) between 1 and 8000),
    plan jsonb not null,
    plan_sha256 text not null check (plan_sha256 ~ '^[a-f0-9]{64}$'),
    status text not null default 'pending_review' check (status in ('pending_review','dispatched','completed','failed','cancelled','expired')),
    task_id uuid null references public.oria_code_tasks(id) on delete set null,
    device_id uuid null references public.oria_code_runtime_devices(id) on delete set null,
    expires_at timestamptz not null,
    created_at timestamptz not null default now(),
    constraint oria_code_agent_plans_project_owner_fk
        foreign key (project_id, user_id)
        references public.oria_code_projects(id, user_id) on delete cascade,
    constraint oria_code_agent_plans_request_unique unique (user_id, request_key)
);

create index if not exists oria_code_agent_plans_project_created_idx
    on public.oria_code_agent_plans(user_id, project_id, created_at desc);
create index if not exists oria_code_wallet_ledger_owner_created_idx
    on public.oria_code_wallet_ledger(user_id, created_at desc);

alter table public.oria_code_wallets enable row level security;
alter table public.oria_code_wallet_reservations enable row level security;
alter table public.oria_code_wallet_ledger enable row level security;
alter table public.oria_code_agent_plans enable row level security;

revoke all on public.oria_code_wallets, public.oria_code_wallet_reservations,
    public.oria_code_wallet_ledger, public.oria_code_agent_plans from anon, authenticated;
grant select, insert, update, delete on public.oria_code_wallets to service_role;
grant select, insert, update, delete on public.oria_code_wallet_reservations to service_role;
grant select, insert, update, delete on public.oria_code_wallet_ledger to service_role;
grant select, insert, update, delete on public.oria_code_agent_plans to service_role;

create or replace function public.oria_code_wallet_reserve(
    p_user_id uuid, p_reservation_id uuid, p_amount bigint, p_metadata jsonb default '{}'::jsonb
) returns jsonb
language plpgsql security definer set search_path = pg_catalog, public as $$
declare v_wallet public.oria_code_wallets%rowtype;
begin
    if p_user_id is null or p_reservation_id is null or p_amount is null or p_amount <= 0 then
        raise exception 'invalid_oria_code_wallet_reservation';
    end if;
    insert into public.oria_code_wallets(user_id) values (p_user_id) on conflict (user_id) do nothing;
    if exists (select 1 from public.oria_code_wallet_reservations where id=p_reservation_id and user_id=p_user_id) then
        select * into v_wallet from public.oria_code_wallets where user_id=p_user_id;
        return jsonb_build_object('wallet',to_jsonb(v_wallet),'duplicate',true);
    end if;
    update public.oria_code_wallets
       set balance_credits=balance_credits-p_amount,
           reserved_credits=reserved_credits+p_amount, updated_at=now()
     where user_id=p_user_id and balance_credits >= p_amount
     returning * into v_wallet;
    if not found then raise exception 'oria_code_insufficient_credits'; end if;
    insert into public.oria_code_wallet_reservations(id,user_id,reserved_credits,metadata)
    values(p_reservation_id,p_user_id,p_amount,coalesce(p_metadata,'{}'::jsonb));
    return jsonb_build_object('wallet',to_jsonb(v_wallet),'duplicate',false);
end; $$;

create or replace function public.oria_code_wallet_settle(
    p_user_id uuid, p_reservation_id uuid, p_actual_credits bigint,
    p_api_cost_xaf numeric, p_metadata jsonb default '{}'::jsonb
) returns jsonb
language plpgsql security definer set search_path = pg_catalog, public as $$
declare v_res public.oria_code_wallet_reservations%rowtype; v_wallet public.oria_code_wallets%rowtype;
begin
    if p_actual_credits is null or p_actual_credits < 0 or p_api_cost_xaf is null or p_api_cost_xaf < 0 then
        raise exception 'invalid_oria_code_wallet_settlement';
    end if;
    select * into v_res from public.oria_code_wallet_reservations
     where id=p_reservation_id and user_id=p_user_id for update;
    if not found then raise exception 'oria_code_wallet_reservation_not_found'; end if;
    if v_res.status='settled' then
        select * into v_wallet from public.oria_code_wallets where user_id=p_user_id;
        return jsonb_build_object('wallet',to_jsonb(v_wallet),'duplicate',true);
    end if;
    if v_res.status <> 'reserved' or p_actual_credits > v_res.reserved_credits then
        raise exception 'oria_code_wallet_reconciliation_required';
    end if;
    update public.oria_code_wallets
       set reserved_credits=reserved_credits-v_res.reserved_credits,
           balance_credits=balance_credits+(v_res.reserved_credits-p_actual_credits),
           total_spent=total_spent+p_actual_credits, updated_at=now()
     where user_id=p_user_id returning * into v_wallet;
    update public.oria_code_wallet_reservations
       set status='settled', actual_credits=p_actual_credits,
           api_cost_xaf=p_api_cost_xaf, metadata=metadata || coalesce(p_metadata,'{}'::jsonb), settled_at=now()
     where id=p_reservation_id and user_id=p_user_id;
    if p_actual_credits > 0 then
        insert into public.oria_code_wallet_ledger(user_id,entry_type,amount_credits,reference_id,api_cost_xaf,metadata)
        values(p_user_id,'usage',-p_actual_credits,p_reservation_id::text,p_api_cost_xaf,coalesce(p_metadata,'{}'::jsonb))
        on conflict (user_id,entry_type,reference_id) do nothing;
    end if;
    return jsonb_build_object('wallet',to_jsonb(v_wallet),'duplicate',false);
end; $$;

create or replace function public.oria_code_wallet_release(
    p_user_id uuid, p_reservation_id uuid, p_reason text default 'released'
) returns jsonb
language plpgsql security definer set search_path = pg_catalog, public as $$
declare v_res public.oria_code_wallet_reservations%rowtype; v_wallet public.oria_code_wallets%rowtype;
begin
    select * into v_res from public.oria_code_wallet_reservations
     where id=p_reservation_id and user_id=p_user_id for update;
    if not found then raise exception 'oria_code_wallet_reservation_not_found'; end if;
    if v_res.status='released' then
        select * into v_wallet from public.oria_code_wallets where user_id=p_user_id;
        return jsonb_build_object('wallet',to_jsonb(v_wallet),'duplicate',true);
    end if;
    if v_res.status <> 'reserved' then raise exception 'oria_code_wallet_reconciliation_required'; end if;
    update public.oria_code_wallets
       set reserved_credits=reserved_credits-v_res.reserved_credits,
           balance_credits=balance_credits+v_res.reserved_credits, updated_at=now()
     where user_id=p_user_id returning * into v_wallet;
    update public.oria_code_wallet_reservations
       set status='released', reconciliation_reason=left(coalesce(p_reason,'released'),200), settled_at=now()
     where id=p_reservation_id and user_id=p_user_id;
    insert into public.oria_code_wallet_ledger(user_id,entry_type,amount_credits,reference_id,metadata)
    values(p_user_id,'release',v_res.reserved_credits,p_reservation_id::text,jsonb_build_object('reason',left(coalesce(p_reason,'released'),200)))
    on conflict (user_id,entry_type,reference_id) do nothing;
    return jsonb_build_object('wallet',to_jsonb(v_wallet),'duplicate',false);
end; $$;

create or replace function public.oria_code_wallet_mark_uncertain(
    p_user_id uuid, p_reservation_id uuid, p_reason text
) returns boolean
language plpgsql security definer set search_path = pg_catalog, public as $$
begin
    update public.oria_code_wallet_reservations
       set status='uncertain', reconciliation_reason=left(coalesce(p_reason,'uncertain'),200)
     where id=p_reservation_id and user_id=p_user_id and status='reserved';
    return found;
end; $$;

-- Trusted service-role only. Used by the future Chariow Code-wallet webhook;
-- not exposed as a client-facing credit endpoint in this phase.
create or replace function public.oria_code_wallet_admin_credit(
    p_user_id uuid, p_amount bigint, p_reference_id text, p_metadata jsonb default '{}'::jsonb
) returns jsonb
language plpgsql security definer set search_path = pg_catalog, public as $$
declare v_wallet public.oria_code_wallets%rowtype;
begin
    if p_user_id is null or p_amount is null or p_amount <= 0 or p_amount > 10000000
       or p_reference_id is null or char_length(p_reference_id) not between 8 and 160 then
        raise exception 'invalid_oria_code_wallet_credit';
    end if;
    insert into public.oria_code_wallets(user_id) values (p_user_id) on conflict (user_id) do nothing;
    if exists (select 1 from public.oria_code_wallet_ledger where user_id=p_user_id and entry_type='topup' and reference_id=p_reference_id) then
        select * into v_wallet from public.oria_code_wallets where user_id=p_user_id;
        return jsonb_build_object('wallet',to_jsonb(v_wallet),'duplicate',true);
    end if;
    update public.oria_code_wallets set balance_credits=balance_credits+p_amount,
        total_credited=total_credited+p_amount, updated_at=now()
      where user_id=p_user_id returning * into v_wallet;
    insert into public.oria_code_wallet_ledger(user_id,entry_type,amount_credits,reference_id,metadata)
    values(p_user_id,'topup',p_amount,p_reference_id,coalesce(p_metadata,'{}'::jsonb));
    return jsonb_build_object('wallet',to_jsonb(v_wallet),'duplicate',false);
end; $$;

revoke all on function public.oria_code_wallet_reserve(uuid,uuid,bigint,jsonb) from public, anon, authenticated;
revoke all on function public.oria_code_wallet_settle(uuid,uuid,bigint,numeric,jsonb) from public, anon, authenticated;
revoke all on function public.oria_code_wallet_release(uuid,uuid,text) from public, anon, authenticated;
revoke all on function public.oria_code_wallet_mark_uncertain(uuid,uuid,text) from public, anon, authenticated;
revoke all on function public.oria_code_wallet_admin_credit(uuid,bigint,text,jsonb) from public, anon, authenticated;
grant execute on function public.oria_code_wallet_reserve(uuid,uuid,bigint,jsonb) to service_role;
grant execute on function public.oria_code_wallet_settle(uuid,uuid,bigint,numeric,jsonb) to service_role;
grant execute on function public.oria_code_wallet_release(uuid,uuid,text) to service_role;
grant execute on function public.oria_code_wallet_mark_uncertain(uuid,uuid,text) to service_role;
grant execute on function public.oria_code_wallet_admin_credit(uuid,bigint,text,jsonb) to service_role;

comment on table public.oria_code_wallets is 'Separate Oria Code AI-credit wallet; it never debits the Chat wallet.';
comment on table public.oria_code_agent_plans is 'Oria-generated structured code plans awaiting explicit owner approval before local Runtime execution.';
