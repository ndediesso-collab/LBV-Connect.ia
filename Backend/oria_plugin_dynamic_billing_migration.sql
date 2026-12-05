-- ORIA PLUGINS — EXTENSION ATOMIQUE DE LA RESERVATION D'UN AGENT
-- A deployer explicitement apres validation. Ce fichier n'a PAS ete applique
-- au projet Supabase de production pendant le chantier.
begin;

create table if not exists public.oria_credit_reservation_extensions (
    extension_id uuid primary key,
    reservation_id uuid not null references public.credit_reservations(id) on delete cascade,
    user_id uuid not null references auth.users(id) on delete cascade,
    additional_amount bigint not null check (additional_amount > 0),
    api_additional_xaf numeric not null default 0 check (api_additional_xaf >= 0),
    budget_mode boolean not null,
    created_at timestamptz not null default now()
);

create index if not exists oria_credit_reservation_extensions_reservation_idx
    on public.oria_credit_reservation_extensions(reservation_id, created_at);

alter table public.oria_credit_reservation_extensions enable row level security;
revoke all on public.oria_credit_reservation_extensions from anon, authenticated;
grant all on public.oria_credit_reservation_extensions to service_role;

create table if not exists public.oria_collab_owner_reservation_extensions (
    extension_id uuid primary key references public.oria_credit_reservation_extensions(extension_id) on delete cascade,
    reservation_id uuid not null references public.credit_reservations(id) on delete cascade,
    owner_user_id uuid not null references auth.users(id) on delete cascade,
    workspace_id uuid not null references public.oria_collab_workspaces(id) on delete cascade,
    additional_credits bigint not null check (additional_credits > 0),
    budget_mode boolean not null,
    final_reply jsonb not null,
    created_at timestamptz not null default now()
);

alter table public.oria_collab_owner_reservation_extensions enable row level security;
revoke all on public.oria_collab_owner_reservation_extensions from anon, authenticated;
grant all on public.oria_collab_owner_reservation_extensions to service_role;

create or replace function public.extend_credit_reservation(
    p_user_id uuid,
    p_reservation_id uuid,
    p_extension_id uuid,
    p_additional_amount bigint
) returns jsonb
language plpgsql
security definer
set search_path to 'pg_catalog', 'public'
as $function$
declare
    w public.credit_wallets%rowtype;
    c public.credit_reservations%rowtype;
    e public.oria_credit_reservation_extensions%rowtype;
begin
    if p_user_id is null or p_reservation_id is null or p_extension_id is null
       or p_additional_amount is null or p_additional_amount <= 0
       or p_additional_amount > 100000000 then
        raise exception 'invalid_reservation_extension';
    end if;

    select * into w from public.credit_wallets
      where user_id = p_user_id for update;
    if not found then raise exception 'wallet_not_found'; end if;

    select * into c from public.credit_reservations
      where id = p_reservation_id for update;
    if not found or c.user_id <> p_user_id then
        raise exception 'reservation_not_found';
    end if;

    select * into e from public.oria_credit_reservation_extensions
      where extension_id = p_extension_id for update;
    if found then
        if e.reservation_id <> p_reservation_id or e.user_id <> p_user_id
           or e.additional_amount <> p_additional_amount
           or e.api_additional_xaf <> 0 or e.budget_mode is distinct from false then
            raise exception 'reservation_extension_id_conflict';
        end if;
        return jsonb_build_object(
            'extension_id', p_extension_id,
            'reserved_amount', c.reserved_amount,
            'status', c.status,
            'wallet', to_jsonb(w)
        );
    end if;

    if c.status <> 'reserved' or c.expires_at <= now() then
        raise exception 'reservation_not_active';
    end if;
    if w.pack_expires_at is not null and w.pack_expires_at <= now()
       and w.pack_id <> 'discovery_pack' then
        raise exception 'inactive_pack';
    end if;
    if w.balance < p_additional_amount then raise exception 'insufficient_credits'; end if;

    update public.credit_wallets
       set balance = balance - p_additional_amount, updated_at = now()
     where user_id = p_user_id returning * into w;

    update public.credit_reservations
       set reserved_amount = reserved_amount + p_additional_amount,
           expires_at = greatest(expires_at, now() + interval '15 minutes')
     where id = p_reservation_id returning * into c;

    insert into public.oria_credit_reservation_extensions(
        extension_id, reservation_id, user_id, additional_amount,
        api_additional_xaf, budget_mode, created_at
    ) values (
        p_extension_id, p_reservation_id, p_user_id, p_additional_amount,
        0, false, now()
    );

    return jsonb_build_object(
        'extension_id', p_extension_id,
        'reserved_amount', c.reserved_amount,
        'status', c.status,
        'wallet', to_jsonb(w)
    );
end;
$function$;

create or replace function public.oria_extend_credit_reservation_with_api_budget(
    p_user_id uuid,
    p_reservation_id uuid,
    p_extension_id uuid,
    p_additional_amount integer,
    p_api_additional_xaf numeric
) returns jsonb
language plpgsql
security definer
set search_path to 'pg_catalog'
as $function$
declare
    w public.credit_wallets%rowtype;
    c public.credit_reservations%rowtype;
    a public.oria_api_budget_reservations%rowtype;
    b public.oria_pack_api_budgets%rowtype;
    e public.oria_credit_reservation_extensions%rowtype;
    cap numeric;
begin
    if p_user_id is null or p_reservation_id is null or p_extension_id is null
       or p_additional_amount is null or p_additional_amount <= 0
       or p_api_additional_xaf is null or p_api_additional_xaf <= 0 then
        raise exception 'invalid_reservation_extension';
    end if;

    select * into w from public.credit_wallets
      where user_id = p_user_id for update;
    if not found then raise exception 'wallet_not_found'; end if;

    select * into c from public.credit_reservations
      where id = p_reservation_id for update;
    if not found or c.user_id <> p_user_id then
        raise exception 'reservation_not_found';
    end if;

    select * into a from public.oria_api_budget_reservations
      where reservation_id = p_reservation_id for update;
    if not found or a.user_id <> p_user_id or a.action <> c.action then
        raise exception 'api_reservation_not_found';
    end if;

    select * into e from public.oria_credit_reservation_extensions
      where extension_id = p_extension_id for update;
    if found then
        if e.reservation_id <> p_reservation_id or e.user_id <> p_user_id
           or e.additional_amount <> p_additional_amount
           or e.api_additional_xaf <> p_api_additional_xaf
           or e.budget_mode is distinct from true then
            raise exception 'reservation_extension_id_conflict';
        end if;
        return public.oria_get_api_budget_snapshot(p_user_id);
    end if;

    if c.status <> 'reserved' or a.status <> 'reserved'
       or c.expires_at <= now() or a.expires_at <= now() then
        raise exception 'reservation_not_active';
    end if;
    if w.pack_activated_at is distinct from a.pack_activated_at then
        raise exception 'reservation_pack_epoch_mismatch';
    end if;
    if w.pack_id is null or w.pack_activated_at is null
       or (w.pack_id = 'discovery_pack' and
           (w.pack_expires_at is not null or w.pack_activated_at > now()))
       or (w.pack_id <> 'discovery_pack' and
           (w.pack_expires_at is null or w.pack_expires_at <= now())) then
        raise exception 'inactive_pack';
    end if;

    cap := public.oria_api_limit_for_pack(w.pack_id);
    if cap is null then raise exception 'pack_budget_configuration_mismatch'; end if;

    select * into b from public.oria_pack_api_budgets
      where user_id = p_user_id and pack_id = w.pack_id
        and pack_activated_at = w.pack_activated_at for update;
    if not found or b.limit_xaf is distinct from cap then
        raise exception 'api_budget_not_initialized';
    end if;

    if w.balance < p_additional_amount then raise exception 'insufficient_credits'; end if;
    if b.limit_xaf - b.spent_xaf - b.reserved_xaf < p_api_additional_xaf then
        raise exception 'insufficient_api_budget';
    end if;

    update public.credit_wallets
       set balance = balance - p_additional_amount, updated_at = now()
     where user_id = p_user_id;

    update public.credit_reservations
       set reserved_amount = reserved_amount + p_additional_amount,
           expires_at = greatest(expires_at, now() + interval '15 minutes')
     where id = p_reservation_id;

    update public.oria_pack_api_budgets
       set reserved_xaf = reserved_xaf + p_api_additional_xaf, updated_at = now()
     where user_id = p_user_id and pack_activated_at = a.pack_activated_at;

    update public.oria_api_budget_reservations
       set reserved_xaf = reserved_xaf + p_api_additional_xaf,
           expires_at = greatest(expires_at, now() + interval '15 minutes')
     where reservation_id = p_reservation_id;

    insert into public.oria_credit_reservation_extensions(
        extension_id, reservation_id, user_id, additional_amount,
        api_additional_xaf, budget_mode, created_at
    ) values (
        p_extension_id, p_reservation_id, p_user_id, p_additional_amount,
        p_api_additional_xaf, true, now()
    );

    return public.oria_get_api_budget_snapshot(p_user_id);
end;
$function$;

create or replace function public.oria_collab_owner_guard_extend_v1(
    p_user_id uuid,
    p_reservation_id uuid,
    p_extension_id uuid,
    p_additional_amount bigint,
    p_api_additional_xaf numeric,
    p_budget_enabled boolean
) returns jsonb
language plpgsql
security definer
set search_path to 'pg_catalog', 'public'
as $function$
declare
    v_space uuid;
    v_job public.oria_collab_owner_classic_reservations%rowtype;
    v_existing public.oria_collab_owner_reservation_extensions%rowtype;
    v_reply jsonb;
    v_current_epoch timestamptz;
begin
    if p_user_id is null or p_reservation_id is null or p_extension_id is null
       or p_additional_amount is null or p_additional_amount not between 1 and 100000000
       or p_budget_enabled is null then
        raise exception 'collab015_extend_invalid';
    end if;
    if p_budget_enabled and (p_api_additional_xaf is null or p_api_additional_xaf <= 0) then
        raise exception 'collab015_extend_budget_parameters_invalid';
    end if;
    if not p_budget_enabled and coalesce(p_api_additional_xaf, 0) <> 0 then
        raise exception 'collab015_extend_budget_mode_mismatch';
    end if;

    select workspace_id into v_space
      from public.oria_collab_owner_classic_reservations
     where reservation_id = p_reservation_id;
    if v_space is not null then
        perform 1 from public.oria_collab_workspaces
         where id = v_space for update;
        select * into v_job from public.oria_collab_owner_classic_reservations
         where reservation_id = p_reservation_id for update;
        if v_job.owner_user_id <> p_user_id or v_job.budget_mode <> p_budget_enabled then
            raise exception 'collab015_extend_forbidden';
        end if;

        select * into v_existing from public.oria_collab_owner_reservation_extensions
         where extension_id = p_extension_id for update;
        if found then
            if v_existing.reservation_id <> p_reservation_id
               or v_existing.owner_user_id <> p_user_id
               or v_existing.additional_credits <> p_additional_amount
               or v_existing.budget_mode <> p_budget_enabled then
                raise exception 'collab015_extend_replay_conflict';
            end if;
            return v_existing.final_reply;
        end if;

        if v_job.state <> 'reserved' then
            raise exception 'collab015_extend_reservation_inactive';
        end if;
        select pack_activated_at into v_current_epoch
          from public.credit_wallets where user_id = p_user_id for share;
        if v_current_epoch is distinct from v_job.pack_activated_at then
            raise exception 'collab015_pack_period_changed_manual_review';
        end if;

        update public.oria_collab_pack_quotas
           set available = available - p_additional_amount,
               reserved = reserved + p_additional_amount,
               updated_at = now()
         where workspace_id = v_space and member_user_id = p_user_id
           and available >= p_additional_amount;
        if not found then raise exception 'collab015_owner_quota_insufficient'; end if;
    end if;

    if v_space is null and exists (
        select 1 from public.oria_collab_workspaces where owner_user_id = p_user_id
    ) then
        raise exception 'collab015_untracked_owner_reservation_manual_review';
    end if;

    if p_budget_enabled then
        execute 'select public.oria_extend_credit_reservation_with_api_budget(' ||
            'p_user_id=>$1,p_reservation_id=>$2,p_extension_id=>$3,' ||
            'p_additional_amount=>$4,p_api_additional_xaf=>$5)'
          into v_reply using p_user_id, p_reservation_id, p_extension_id,
            p_additional_amount::integer, p_api_additional_xaf;
    else
        execute 'select public.extend_credit_reservation(' ||
            'p_user_id=>$1,p_reservation_id=>$2,p_extension_id=>$3,p_additional_amount=>$4)'
          into v_reply using p_user_id, p_reservation_id, p_extension_id, p_additional_amount;
    end if;

    if v_reply is null or jsonb_typeof(v_reply->'wallet') is distinct from 'object'
       or v_reply #>> '{wallet,user_id}' is distinct from p_user_id::text
       or (p_budget_enabled and jsonb_typeof(v_reply->'api_budget') is distinct from 'object') then
        raise exception 'collab015_extend_result_invalid';
    end if;

    if v_space is not null then
        update public.oria_collab_owner_classic_reservations
           set reserved_credits = reserved_credits + p_additional_amount,
               reserve_reply = v_reply,
               updated_at = now()
         where reservation_id = p_reservation_id;

        insert into public.oria_collab_owner_reservation_extensions(
            extension_id, reservation_id, owner_user_id, workspace_id,
            additional_credits, budget_mode, final_reply, created_at
        ) values (
            p_extension_id, p_reservation_id, p_user_id, v_space,
            p_additional_amount, p_budget_enabled, v_reply, now()
        );
    end if;

    return v_reply;
end;
$function$;

revoke all on function public.extend_credit_reservation(uuid, uuid, uuid, bigint) from public, anon, authenticated;
revoke all on function public.oria_extend_credit_reservation_with_api_budget(uuid, uuid, uuid, integer, numeric) from public, anon, authenticated;
revoke all on function public.oria_collab_owner_guard_extend_v1(uuid, uuid, uuid, bigint, numeric, boolean) from public, anon, authenticated;
grant execute on function public.extend_credit_reservation(uuid, uuid, uuid, bigint) to service_role;
grant execute on function public.oria_extend_credit_reservation_with_api_budget(uuid, uuid, uuid, integer, numeric) to service_role;
grant execute on function public.oria_collab_owner_guard_extend_v1(uuid, uuid, uuid, bigint, numeric, boolean) to service_role;

commit;
