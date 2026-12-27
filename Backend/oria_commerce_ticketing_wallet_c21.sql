-- C21: ticketing marketplace wallet, immutable ledger and organizer payout requests.
-- Runs on the existing ORIA Commerce Supabase project after C1-C20.
-- A sale is posted by a database trigger when an order becomes paid, so manual
-- validation and future eBilling callbacks share the same atomic, idempotent path.

begin;

create table if not exists public.oria_commerce_ticketing_wallet_guards (
    business_id uuid primary key references public.oria_commerce_businesses(id) on delete restrict,
    created_at timestamptz not null default now()
);

-- Explicit scope marker: only events created by the standalone marketplace
-- participate in the 250 XAF commission and organizer wallet. Oria's existing
-- ticketing flow keeps its current commercial terms.
create table if not exists public.oria_commerce_ticketing_marketplace_events (
    event_id uuid primary key references public.oria_commerce_events(id) on delete restrict,
    business_id uuid not null references public.oria_commerce_businesses(id) on delete restrict,
    created_by_user_id uuid not null references auth.users(id) on delete restrict,
    created_at timestamptz not null default now(),
    constraint oria_commerce_ticketing_marketplace_events_pair_unique unique (event_id,business_id)
);

create table if not exists public.oria_commerce_ticketing_allocations (
    id uuid primary key default gen_random_uuid(),
    order_id uuid not null unique references public.oria_commerce_ticket_orders(id) on delete restrict,
    business_id uuid not null references public.oria_commerce_businesses(id) on delete restrict,
    event_id uuid not null references public.oria_commerce_events(id) on delete restrict,
    currency text not null check (currency = 'XAF'),
    quantity integer not null check (quantity > 0),
    gross_amount bigint not null check (gross_amount >= 0),
    platform_commission_amount bigint not null check (platform_commission_amount >= 0),
    organizer_net_amount bigint not null check (organizer_net_amount >= 0),
    -- eBilling fees are tracked independently and are not included in the
    -- 250 XAF platform commission or organizer net until a signed fee schedule exists.
    provider_fee_amount bigint not null default 0 check (provider_fee_amount >= 0),
    created_at timestamptz not null default now(),
    refunded_at timestamptz,
    constraint oria_commerce_ticketing_allocations_balanced
        check (gross_amount = platform_commission_amount + organizer_net_amount)
);

create table if not exists public.oria_commerce_ticketing_payout_requests (
    id uuid primary key default gen_random_uuid(),
    business_id uuid not null references public.oria_commerce_businesses(id) on delete restrict,
    amount bigint not null check (amount > 0),
    currency text not null check (currency = 'XAF'),
    payout_operator text not null check (payout_operator in ('airtel_money','moov_money')),
    payout_phone text not null check (payout_phone ~ '^[+][1-9][0-9]{7,14}$'),
    status text not null default 'pending_review'
        check (status in ('pending_review','processing','ambiguous','completed','failed','cancelled')),
    requested_by_user_id uuid not null references auth.users(id) on delete restrict,
    cancelled_by_user_id uuid references auth.users(id) on delete restrict,
    provider_reference text,
    admin_note text,
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now(),
    constraint oria_commerce_ticketing_payout_reference_valid
        check (provider_reference is null or char_length(btrim(provider_reference)) between 3 and 160),
    constraint oria_commerce_ticketing_payout_note_valid
        check (admin_note is null or char_length(admin_note) <= 1000)
);

create table if not exists public.oria_commerce_ticketing_ledger_entries (
    id uuid primary key default gen_random_uuid(),
    entry_key text not null unique,
    account_type text not null check (account_type in ('organizer','platform','clearing')),
    entry_type text not null check (entry_type in (
        'sale_organizer_credit','sale_platform_commission','sale_clearing',
        'refund_organizer_debit','refund_platform_commission','refund_clearing',
        'payout_reserved','payout_released','payout_clearing'
    )),
    business_id uuid references public.oria_commerce_businesses(id) on delete restrict,
    event_id uuid references public.oria_commerce_events(id) on delete restrict,
    order_id uuid references public.oria_commerce_ticket_orders(id) on delete restrict,
    payout_request_id uuid references public.oria_commerce_ticketing_payout_requests(id) on delete restrict,
    amount bigint not null check (amount <> 0),
    currency text not null check (currency = 'XAF'),
    description text not null,
    created_at timestamptz not null default now(),
    constraint oria_commerce_ticketing_ledger_account_scope check (
        (account_type = 'organizer' and business_id is not null)
        or (account_type in ('platform','clearing') and business_id is null)
    )
);

-- Keep the migration rerunnable after a preview installation that may
-- already have the original entry-type CHECK constraint.
alter table public.oria_commerce_ticketing_ledger_entries
    drop constraint if exists oria_commerce_ticketing_ledger_entries_entry_type_check;
alter table public.oria_commerce_ticketing_ledger_entries
    add constraint oria_commerce_ticketing_ledger_entries_entry_type_check
    check (entry_type in (
        'sale_organizer_credit','sale_platform_commission','sale_clearing',
        'refund_organizer_debit','refund_platform_commission','refund_clearing',
        'payout_reserved','payout_released','payout_clearing'
    ));

create index if not exists oria_commerce_ticketing_ledger_wallet_idx
    on public.oria_commerce_ticketing_ledger_entries (business_id, currency, created_at desc)
    where account_type = 'organizer';
create index if not exists oria_commerce_ticketing_allocations_business_idx
    on public.oria_commerce_ticketing_allocations (business_id, created_at desc);
create index if not exists oria_commerce_ticketing_payouts_business_idx
    on public.oria_commerce_ticketing_payout_requests (business_id, created_at desc);
create unique index if not exists oria_commerce_ticketing_payout_provider_reference_uidx
    on public.oria_commerce_ticketing_payout_requests (provider_reference)
    where provider_reference is not null;

alter table public.oria_commerce_ticketing_wallet_guards enable row level security;
alter table public.oria_commerce_ticketing_marketplace_events enable row level security;
alter table public.oria_commerce_ticketing_allocations enable row level security;
alter table public.oria_commerce_ticketing_payout_requests enable row level security;
alter table public.oria_commerce_ticketing_ledger_entries enable row level security;

revoke all on table public.oria_commerce_ticketing_wallet_guards from public, anon, authenticated, service_role;
revoke all on table public.oria_commerce_ticketing_marketplace_events from public, anon, authenticated, service_role;
revoke all on table public.oria_commerce_ticketing_allocations from public, anon, authenticated, service_role;
revoke all on table public.oria_commerce_ticketing_payout_requests from public, anon, authenticated, service_role;
revoke all on table public.oria_commerce_ticketing_ledger_entries from public, anon, authenticated, service_role;

-- The ledger is append-only for application roles. Only security-definer RPCs
-- may write it; each entry has a stable idempotency key.
create or replace function public.oria_commerce_ticketing_marketplace_event_mark_v1(
    p_user_id uuid, p_event_id uuid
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
     where e.id=p_event_id
     for update;
    if not found then raise exception 'Ticket event not found' using errcode='P0002'; end if;

    select m.role into v_role
      from public.oria_commerce_members m
     where m.business_id=v_event.business_id
       and m.user_id=p_user_id
       and m.status='active'
     for update;
    if not found or v_role not in ('owner','admin') then
        raise exception 'Only a business owner or admin can enable marketplace sales' using errcode='42501';
    end if;

    if v_event.status <> 'draft' then
        raise exception 'Only a new draft event can be registered in the standalone marketplace' using errcode='55000';
    end if;

    insert into public.oria_commerce_ticketing_marketplace_events (
        event_id,business_id,created_by_user_id
    ) values (
        v_event.id,v_event.business_id,p_user_id
    )
    on conflict (event_id) do nothing;

    return jsonb_build_object(
        'event_id',v_event.id,
        'business_id',v_event.business_id,
        'marketplace_enabled',true
    );
end;
$function$;

create or replace function public.oria_commerce_ticketing_marketplace_event_create_v1(
    p_user_id uuid, p_business_id uuid, p_slug text, p_title text, p_description text,
    p_venue text, p_starts_at timestamptz, p_ends_at timestamptz,
    p_sales_open_at timestamptz, p_sales_close_at timestamptz,
    p_airtel_money_number text, p_moov_money_number text, p_payment_instructions text
) returns jsonb
language plpgsql
security definer
set search_path = pg_catalog, public
as $function$
declare
    v_event jsonb;
begin
    -- Calling both C3 event creation and marketplace registration in the same
    -- transaction prevents an orphan draft if the marketplace mark fails.
    v_event := public.oria_commerce_event_create_v1(
        p_user_id,p_business_id,p_slug,p_title,p_description,p_venue,
        p_starts_at,p_ends_at,p_sales_open_at,p_sales_close_at,
        p_airtel_money_number,p_moov_money_number,p_payment_instructions
    );
    perform public.oria_commerce_ticketing_marketplace_event_mark_v1(
        p_user_id,(v_event->>'id')::uuid
    );
    return v_event || jsonb_build_object('marketplace_enabled',true);
end;
$function$;

create or replace function public.oria_commerce_ticketing_post_order_v1(p_order_id uuid)
returns void
language plpgsql
security definer
set search_path = pg_catalog, public
as $function$
declare
    v_order public.oria_commerce_ticket_orders%rowtype;
    v_allocation public.oria_commerce_ticketing_allocations%rowtype;
    v_commission bigint;
    v_net bigint;
begin
    select * into v_order
      from public.oria_commerce_ticket_orders o
     where o.id = p_order_id
     for update;
    if not found or v_order.payment_status not in ('paid','refunded') then
        return;
    end if;

    -- Never charge Oria's legacy ticketing events: C21 applies only to events
    -- explicitly registered by the standalone ticketing website.
    if not exists (
        select 1 from public.oria_commerce_ticketing_marketplace_events m
         where m.event_id=v_order.event_id and m.business_id=v_order.business_id
    ) then
        return;
    end if;

    if v_order.currency <> 'XAF' then
        raise exception 'Ticketing marketplace ledger currently supports XAF only' using errcode = '22023';
    end if;
    if v_order.unit_price > 0 and v_order.unit_price < 250 then
        raise exception 'A paid ticket must cost at least 250 XAF (or be free)' using errcode = '22023';
    end if;
    if v_order.total_amount <> v_order.unit_price * v_order.quantity then
        raise exception 'Ticket order total does not match its unit price and quantity' using errcode = '23514';
    end if;

    insert into public.oria_commerce_ticketing_wallet_guards (business_id)
    values (v_order.business_id)
    on conflict (business_id) do nothing;
    perform 1 from public.oria_commerce_ticketing_wallet_guards g
     where g.business_id = v_order.business_id
     for update;

    select * into v_allocation
      from public.oria_commerce_ticketing_allocations a
     where a.order_id = v_order.id
     for update;

    if not found then
        v_commission := case when v_order.total_amount = 0 then 0 else 250 * v_order.quantity end;
        v_net := v_order.total_amount - v_commission;
        if v_net < 0 then
            raise exception 'Platform commission exceeds ticket sale proceeds' using errcode = '22023';
        end if;

        insert into public.oria_commerce_ticketing_allocations (
            order_id,business_id,event_id,currency,quantity,gross_amount,
            platform_commission_amount,organizer_net_amount
        ) values (
            v_order.id,v_order.business_id,v_order.event_id,v_order.currency,v_order.quantity,
            v_order.total_amount,v_commission,v_net
        ) returning * into v_allocation;

        if v_order.total_amount > 0 then
            insert into public.oria_commerce_ticketing_ledger_entries (
                entry_key,account_type,entry_type,event_id,order_id,amount,currency,description
            ) values (
                'order:'||v_order.id::text||':sale:clearing','clearing','sale_clearing',
                v_order.event_id,v_order.id,-v_order.total_amount,'XAF','Affectation du paiement brut'
            );
            insert into public.oria_commerce_ticketing_ledger_entries (
                entry_key,account_type,entry_type,event_id,order_id,amount,currency,description
            ) values (
                'order:'||v_order.id::text||':sale:platform','platform','sale_platform_commission',
                v_order.event_id,v_order.id,v_commission,'XAF','Commission plateforme : 250 XAF par billet payé'
            );
            if v_net > 0 then
                insert into public.oria_commerce_ticketing_ledger_entries (
                    entry_key,account_type,entry_type,business_id,event_id,order_id,amount,currency,description
                ) values (
                    'order:'||v_order.id::text||':sale:organizer','organizer','sale_organizer_credit',
                    v_order.business_id,v_order.event_id,v_order.id,v_net,'XAF','Solde net de vente crédité à l’organisateur'
                );
            end if;
        end if;
    end if;

    if v_order.payment_status = 'refunded' and v_allocation.refunded_at is null then
        update public.oria_commerce_ticketing_allocations
           set refunded_at = now()
         where id = v_allocation.id;

        if v_allocation.gross_amount > 0 then
            insert into public.oria_commerce_ticketing_ledger_entries (
                entry_key,account_type,entry_type,event_id,order_id,amount,currency,description
            ) values (
                'order:'||v_order.id::text||':refund:clearing','clearing','refund_clearing',
                v_order.event_id,v_order.id,v_allocation.gross_amount,'XAF','Annulation de l’affectation du paiement remboursé'
            );
            if v_allocation.platform_commission_amount > 0 then
                insert into public.oria_commerce_ticketing_ledger_entries (
                    entry_key,account_type,entry_type,event_id,order_id,amount,currency,description
                ) values (
                    'order:'||v_order.id::text||':refund:platform','platform','refund_platform_commission',
                    v_order.event_id,v_order.id,-v_allocation.platform_commission_amount,'XAF','Annulation de la commission sur remboursement'
                );
            end if;
            if v_allocation.organizer_net_amount > 0 then
                insert into public.oria_commerce_ticketing_ledger_entries (
                    entry_key,account_type,entry_type,business_id,event_id,order_id,amount,currency,description
                ) values (
                    'order:'||v_order.id::text||':refund:organizer','organizer','refund_organizer_debit',
                    v_order.business_id,v_order.event_id,v_order.id,-v_allocation.organizer_net_amount,'XAF','Déduction du solde organisateur après remboursement'
                );
            end if;
        end if;
    end if;
end;
$function$;

create or replace function public.oria_commerce_ticketing_order_ledger_trigger_v1()
returns trigger
language plpgsql
security definer
set search_path = pg_catalog, public
as $function$
begin
    if old.payment_status is distinct from new.payment_status
       and new.payment_status in ('paid','refunded') then
        perform public.oria_commerce_ticketing_post_order_v1(new.id);
    end if;
    return new;
end;
$function$;

drop trigger if exists oria_commerce_ticketing_order_ledger_trigger
    on public.oria_commerce_ticket_orders;
create trigger oria_commerce_ticketing_order_ledger_trigger
after update of payment_status on public.oria_commerce_ticket_orders
for each row
execute function public.oria_commerce_ticketing_order_ledger_trigger_v1();

-- Historical paid orders are imported once using the same idempotent posting
-- routine. Historical refunded orders are posted and reversed in one migration.
do $backfill$
declare
    v_order record;
begin
    for v_order in
        select o.id
          from public.oria_commerce_ticket_orders o
          join public.oria_commerce_ticketing_marketplace_events m
            on m.event_id=o.event_id and m.business_id=o.business_id
         where o.payment_status in ('paid','refunded')
         order by o.created_at
    loop
        perform public.oria_commerce_ticketing_post_order_v1(v_order.id);
    end loop;
end;
$backfill$;

-- Prevent creating or editing a paid marketplace ticket below the 250 XAF
-- per-ticket commission. Free tickets (0 XAF) remain allowed. Classic Oria
-- ticket categories are intentionally outside this constraint.
create or replace function public.oria_commerce_ticketing_marketplace_ticket_price_guard_v1()
returns trigger
language plpgsql
security definer
set search_path = pg_catalog, public
as $function$
begin
    if new.unit_price > 0 and new.unit_price < 250
       and exists (
           select 1 from public.oria_commerce_ticketing_marketplace_events m
            where m.event_id=new.event_id and m.business_id=new.business_id
       ) then
        raise exception 'A paid marketplace ticket must cost at least 250 XAF' using errcode='22023';
    end if;
    return new;
end;
$function$;

drop trigger if exists oria_commerce_ticketing_marketplace_ticket_price_guard
    on public.oria_commerce_ticket_types;
create trigger oria_commerce_ticketing_marketplace_ticket_price_guard
before insert or update of unit_price on public.oria_commerce_ticket_types
for each row
execute function public.oria_commerce_ticketing_marketplace_ticket_price_guard_v1();

revoke all on function public.oria_commerce_ticketing_marketplace_ticket_price_guard_v1() from public,anon,authenticated;


create or replace function public.oria_commerce_ticketing_wallet_get_v1(
    p_user_id uuid, p_business_id uuid
) returns jsonb
language plpgsql
security definer
set search_path = pg_catalog, public
as $function$
declare
    v_business public.oria_commerce_businesses%rowtype;
    v_role text;
    v_available bigint;
    v_gross bigint;
    v_commission bigint;
    v_organizer_earnings bigint;
    v_provider_fees bigint;
    v_reserved bigint;
    v_entries jsonb;
    v_requests jsonb;
begin
    select * into v_business
      from public.oria_commerce_businesses b
     where b.id = p_business_id and b.archived_at is null;
    if not found then raise exception 'Commerce business unavailable' using errcode = 'P0002'; end if;

    select m.role into v_role
      from public.oria_commerce_members m
     where m.business_id = p_business_id and m.user_id = p_user_id and m.status = 'active';
    if not found or v_role not in ('owner','admin') then
        raise exception 'Only business owners and admins can view ticketing wallet' using errcode = '42501';
    end if;
    if v_business.currency <> 'XAF' then
        raise exception 'Ticketing marketplace wallet currently supports XAF only' using errcode = '22023';
    end if;

    select coalesce(sum(e.amount),0)::bigint into v_available
      from public.oria_commerce_ticketing_ledger_entries e
     where e.account_type = 'organizer'
       and e.business_id = p_business_id and e.currency = 'XAF';

    select
        coalesce(sum(a.gross_amount) filter (where a.refunded_at is null),0)::bigint,
        coalesce(sum(a.platform_commission_amount) filter (where a.refunded_at is null),0)::bigint,
        coalesce(sum(a.organizer_net_amount) filter (where a.refunded_at is null),0)::bigint,
        coalesce(sum(a.provider_fee_amount),0)::bigint
      into v_gross,v_commission,v_organizer_earnings,v_provider_fees
      from public.oria_commerce_ticketing_allocations a
     where a.business_id = p_business_id;

    select coalesce(sum(r.amount),0)::bigint into v_reserved
      from public.oria_commerce_ticketing_payout_requests r
     where r.business_id = p_business_id
       and r.status in ('pending_review','processing','ambiguous');

    select coalesce(jsonb_agg(to_jsonb(x) order by x.created_at desc),'[]'::jsonb)
      into v_entries
      from (
        select e.entry_type,e.amount,e.currency,e.description,e.created_at,e.order_id,e.payout_request_id
          from public.oria_commerce_ticketing_ledger_entries e
         where e.account_type='organizer' and e.business_id=p_business_id
         order by e.created_at desc limit 20
      ) x;

    select coalesce(jsonb_agg(to_jsonb(x) order by x.created_at desc),'[]'::jsonb)
      into v_requests
      from (
        select r.id,r.amount,r.currency,r.payout_operator,r.payout_phone,r.status,
               r.provider_reference,r.admin_note,r.created_at,r.updated_at
          from public.oria_commerce_ticketing_payout_requests r
         where r.business_id=p_business_id
         order by r.created_at desc limit 20
      ) x;

    return jsonb_build_object(
        'business_id',p_business_id,'business_name',v_business.name,'currency','XAF',
        'available_balance',v_available,'gross_sales_total',v_gross,
        'platform_commission_total',v_commission,'organizer_earnings_total',v_organizer_earnings,
        'provider_fee_total',v_provider_fees,'reserved_payout_total',v_reserved,
        'recent_entries',v_entries,'payout_requests',v_requests
    );
end;
$function$;

create or replace function public.oria_commerce_ticketing_payout_request_create_v1(
    p_user_id uuid, p_business_id uuid, p_amount bigint,
    p_payout_operator text, p_payout_phone text
) returns jsonb
language plpgsql
security definer
set search_path = pg_catalog, public
as $function$
declare
    v_business public.oria_commerce_businesses%rowtype;
    v_role text;
    v_available bigint;
    v_request public.oria_commerce_ticketing_payout_requests%rowtype;
begin
    select * into v_business from public.oria_commerce_businesses b
     where b.id=p_business_id and b.archived_at is null for update;
    if not found then raise exception 'Commerce business unavailable' using errcode='P0002'; end if;

    select m.role into v_role from public.oria_commerce_members m
     where m.business_id=p_business_id and m.user_id=p_user_id and m.status='active' for update;
    if not found or v_role not in ('owner','admin') then
        raise exception 'Only business owners and admins can request a payout' using errcode='42501';
    end if;

    if v_business.currency<>'XAF' or p_amount is null or p_amount<=0
       or p_payout_operator not in ('airtel_money','moov_money')
       or p_payout_phone is null or p_payout_phone !~ '^[+][1-9][0-9]{7,14}$' then
        raise exception 'Invalid ticketing payout details' using errcode='22023';
    end if;

    insert into public.oria_commerce_ticketing_wallet_guards (business_id)
    values (p_business_id) on conflict (business_id) do nothing;
    perform 1 from public.oria_commerce_ticketing_wallet_guards g
     where g.business_id=p_business_id for update;

    select coalesce(sum(e.amount),0)::bigint into v_available
      from public.oria_commerce_ticketing_ledger_entries e
     where e.account_type='organizer' and e.business_id=p_business_id and e.currency='XAF';
    if p_amount>v_available then
        raise exception 'Payout amount exceeds available wallet balance' using errcode='22023';
    end if;

    insert into public.oria_commerce_ticketing_payout_requests (
        business_id,amount,currency,payout_operator,payout_phone,requested_by_user_id
    ) values (
        p_business_id,p_amount,'XAF',p_payout_operator,p_payout_phone,p_user_id
    ) returning * into v_request;

    insert into public.oria_commerce_ticketing_ledger_entries (
        entry_key,account_type,entry_type,business_id,payout_request_id,
        amount,currency,description
    ) values (
        'payout:'||v_request.id::text||':reserved','organizer','payout_reserved',
        p_business_id,v_request.id,-p_amount,'XAF','Montant réservé pour une demande de reversement'
    );

    return jsonb_build_object('request',to_jsonb(v_request),'available_balance',v_available-p_amount);
end;
$function$;

create or replace function public.oria_commerce_ticketing_payout_cancel_v1(
    p_user_id uuid, p_payout_request_id uuid
) returns jsonb
language plpgsql
security definer
set search_path = pg_catalog, public
as $function$
declare
    v_request public.oria_commerce_ticketing_payout_requests%rowtype;
    v_role text;
begin
    select * into v_request
      from public.oria_commerce_ticketing_payout_requests r
     where r.id=p_payout_request_id
     for update;
    if not found then raise exception 'Payout request not found' using errcode='P0002'; end if;

    select m.role into v_role from public.oria_commerce_members m
     where m.business_id=v_request.business_id and m.user_id=p_user_id and m.status='active' for update;
    if not found or v_role not in ('owner','admin') then
        raise exception 'Only business owners and admins can cancel a payout request' using errcode='42501';
    end if;
    if v_request.status<>'pending_review' then
        raise exception 'Only payout requests awaiting review can be cancelled' using errcode='55000';
    end if;

    insert into public.oria_commerce_ticketing_wallet_guards (business_id)
    values (v_request.business_id) on conflict (business_id) do nothing;
    perform 1 from public.oria_commerce_ticketing_wallet_guards g
     where g.business_id=v_request.business_id for update;

    update public.oria_commerce_ticketing_payout_requests
       set status='cancelled',cancelled_by_user_id=p_user_id,updated_at=now()
     where id=v_request.id returning * into v_request;

    insert into public.oria_commerce_ticketing_ledger_entries (
        entry_key,account_type,entry_type,business_id,payout_request_id,
        amount,currency,description
    ) values (
        'payout:'||v_request.id::text||':released','organizer','payout_released',
        v_request.business_id,v_request.id,v_request.amount,'XAF','Libération de la somme réservée (demande annulée)'
    );

    return to_jsonb(v_request);
end;
$function$;

-- Platform-admin overview. Access is gated by a backend-only user allowlist.
create or replace function public.oria_commerce_ticketing_admin_overview_v1()
returns jsonb
language plpgsql
security definer
set search_path = pg_catalog, public
as $function$
declare
    v_totals jsonb;
    v_organizers jsonb;
    v_payouts jsonb;
begin
    select jsonb_build_object(
        'currency','XAF',
        'gross_sales_total',coalesce(sum(a.gross_amount) filter (where a.refunded_at is null),0)::bigint,
        'platform_commission_total',coalesce(sum(a.platform_commission_amount) filter (where a.refunded_at is null),0)::bigint,
        'organizer_earnings_total',coalesce(sum(a.organizer_net_amount) filter (where a.refunded_at is null),0)::bigint,
        'provider_fee_total',coalesce(sum(a.provider_fee_amount),0)::bigint,
        'refunded_gross_total',coalesce(sum(a.gross_amount) filter (where a.refunded_at is not null),0)::bigint,
        'expected_clearing_balance_before_provider_fees',
            -coalesce((select sum(e.amount) from public.oria_commerce_ticketing_ledger_entries e
                       where e.account_type='clearing' and e.currency='XAF'),0)::bigint,
        'available_organizer_balance',
            coalesce((select sum(e.amount) from public.oria_commerce_ticketing_ledger_entries e
                      where e.account_type='organizer' and e.currency='XAF'),0)::bigint,
        'reserved_payout_total',
            coalesce((select sum(r.amount) from public.oria_commerce_ticketing_payout_requests r
                      where r.status in ('pending_review','processing','ambiguous')),0)::bigint,
        'completed_payout_total',
            coalesce((select sum(r.amount) from public.oria_commerce_ticketing_payout_requests r
                      where r.status='completed'),0)::bigint,
        'failed_payout_total',
            coalesce((select sum(r.amount) from public.oria_commerce_ticketing_payout_requests r
                      where r.status='failed'),0)::bigint,
        'marketplace_event_count',
            (select count(*) from public.oria_commerce_ticketing_marketplace_events)
    ) into v_totals
    from public.oria_commerce_ticketing_allocations a;

    select coalesce(jsonb_agg(to_jsonb(x) order by x.business_name),'[]'::jsonb)
      into v_organizers
      from (
        select
            b.id as business_id,
            b.name as business_name,
            coalesce((select sum(a.gross_amount) from public.oria_commerce_ticketing_allocations a
                      where a.business_id=b.id and a.refunded_at is null),0)::bigint as gross_sales_total,
            coalesce((select sum(a.platform_commission_amount) from public.oria_commerce_ticketing_allocations a
                      where a.business_id=b.id and a.refunded_at is null),0)::bigint as platform_commission_total,
            coalesce((select sum(a.organizer_net_amount) from public.oria_commerce_ticketing_allocations a
                      where a.business_id=b.id and a.refunded_at is null),0)::bigint as organizer_earnings_total,
            coalesce((select sum(e.amount) from public.oria_commerce_ticketing_ledger_entries e
                      where e.account_type='organizer' and e.business_id=b.id),0)::bigint as available_balance,
            coalesce((select sum(r.amount) from public.oria_commerce_ticketing_payout_requests r
                      where r.business_id=b.id and r.status in ('pending_review','processing','ambiguous')),0)::bigint as reserved_payout_total
          from public.oria_commerce_businesses b
         where exists (
             select 1 from public.oria_commerce_ticketing_marketplace_events m
              where m.business_id=b.id
         )
         order by b.name
         limit 100
      ) x;

    select coalesce(jsonb_agg(to_jsonb(x) order by x.created_at desc),'[]'::jsonb)
      into v_payouts
      from (
        select r.id,r.business_id,b.name as business_name,r.amount,r.currency,
               r.payout_operator,r.payout_phone,r.status,r.provider_reference,
               r.admin_note,r.created_at,r.updated_at
          from public.oria_commerce_ticketing_payout_requests r
          join public.oria_commerce_businesses b on b.id=r.business_id
         order by r.created_at desc
         limit 100
      ) x;

    return v_totals || jsonb_build_object(
        'organizers',v_organizers,
        'payout_requests',v_payouts
    );
end;
$function$;

-- Final administrative state transition for a payout. Reserved balances are
-- released only after a definitive failure; a confirmed payout reduces clearing.
create or replace function public.oria_commerce_ticketing_payout_admin_update_v1(
    p_payout_request_id uuid,
    p_status text,
    p_provider_reference text,
    p_admin_note text
) returns jsonb
language plpgsql
security definer
set search_path = pg_catalog, public
as $function$
declare
    v_request public.oria_commerce_ticketing_payout_requests%rowtype;
    v_reference text := nullif(btrim(coalesce(p_provider_reference,'')),'');
    v_note text := nullif(btrim(coalesce(p_admin_note,'')),'');
begin
    if p_status is null or p_status not in ('processing','ambiguous','completed','failed') then
        raise exception 'Unsupported payout status transition' using errcode='22023';
    end if;
    if v_reference is not null and char_length(v_reference) not between 3 and 160 then
        raise exception 'Invalid payout provider reference' using errcode='22023';
    end if;
    if v_note is not null and char_length(v_note)>1000 then
        raise exception 'Payout admin note is too long' using errcode='22023';
    end if;

    select * into v_request
      from public.oria_commerce_ticketing_payout_requests r
     where r.id=p_payout_request_id
     for update;
    if not found then raise exception 'Payout request not found' using errcode='P0002'; end if;

    if v_request.status=p_status then
        return to_jsonb(v_request);
    end if;

    if (v_request.status='pending_review' and p_status not in ('processing','failed'))
       or (v_request.status='processing' and p_status not in ('ambiguous','completed','failed'))
       or (v_request.status='ambiguous' and p_status not in ('processing','completed','failed'))
       or v_request.status in ('completed','failed','cancelled') then
        raise exception 'Invalid payout request state transition' using errcode='55000';
    end if;

    if p_status='completed' and v_reference is null then
        raise exception 'A provider reference is required to complete a payout' using errcode='22023';
    end if;
    if p_status in ('ambiguous','failed') and v_note is null then
        raise exception 'A note is required for ambiguous or failed payouts' using errcode='22023';
    end if;

    insert into public.oria_commerce_ticketing_wallet_guards (business_id)
    values (v_request.business_id) on conflict (business_id) do nothing;
    perform 1 from public.oria_commerce_ticketing_wallet_guards g
     where g.business_id=v_request.business_id for update;

    update public.oria_commerce_ticketing_payout_requests
       set status=p_status,
           provider_reference=coalesce(v_reference,provider_reference),
           admin_note=coalesce(v_note,admin_note),
           updated_at=now()
     where id=v_request.id
     returning * into v_request;

    if p_status='failed' then
        insert into public.oria_commerce_ticketing_ledger_entries (
            entry_key,account_type,entry_type,business_id,payout_request_id,
            amount,currency,description
        ) values (
            'payout:'||v_request.id::text||':released','organizer','payout_released',
            v_request.business_id,v_request.id,v_request.amount,'XAF',
            'Libération après échec définitif du reversement'
        );
    elsif p_status='completed' then
        insert into public.oria_commerce_ticketing_ledger_entries (
            entry_key,account_type,entry_type,payout_request_id,
            amount,currency,description
        ) values (
            'payout:'||v_request.id::text||':clearing','clearing','payout_clearing',
            v_request.id,v_request.amount,'XAF',
            'Reversement organisateur confirmé par le prestataire'
        );
    end if;

    return to_jsonb(v_request);
end;
$function$;

-- Service-role-only RPC used when the payment provider reports its actual fee.
create or replace function public.oria_commerce_ticketing_provider_fee_set_v1(
    p_order_id uuid, p_provider_fee_amount bigint
) returns jsonb
language plpgsql
security definer
set search_path = pg_catalog, public
as $function$
declare
    v_allocation public.oria_commerce_ticketing_allocations%rowtype;
begin
    if p_provider_fee_amount is null or p_provider_fee_amount<0 then
        raise exception 'Invalid provider fee amount' using errcode='22023';
    end if;
    update public.oria_commerce_ticketing_allocations
       set provider_fee_amount=p_provider_fee_amount
     where order_id=p_order_id
     returning * into v_allocation;
    if not found then raise exception 'Ticketing allocation not found' using errcode='P0002'; end if;
    return to_jsonb(v_allocation);
end;
$function$;

revoke all on function public.oria_commerce_ticketing_marketplace_event_mark_v1(uuid,uuid) from public,anon,authenticated;
revoke all on function public.oria_commerce_ticketing_marketplace_event_create_v1(uuid,uuid,text,text,text,text,timestamptz,timestamptz,timestamptz,timestamptz,text,text,text) from public,anon,authenticated;
revoke all on function public.oria_commerce_ticketing_post_order_v1(uuid) from public,anon,authenticated;
revoke all on function public.oria_commerce_ticketing_order_ledger_trigger_v1() from public,anon,authenticated;
revoke all on function public.oria_commerce_ticketing_wallet_get_v1(uuid,uuid) from public,anon,authenticated;
revoke all on function public.oria_commerce_ticketing_payout_request_create_v1(uuid,uuid,bigint,text,text) from public,anon,authenticated;
revoke all on function public.oria_commerce_ticketing_payout_cancel_v1(uuid,uuid) from public,anon,authenticated;
revoke all on function public.oria_commerce_ticketing_admin_overview_v1() from public,anon,authenticated;
revoke all on function public.oria_commerce_ticketing_payout_admin_update_v1(uuid,text,text,text) from public,anon,authenticated;
revoke all on function public.oria_commerce_ticketing_provider_fee_set_v1(uuid,bigint) from public,anon,authenticated;

grant execute on function public.oria_commerce_ticketing_marketplace_event_mark_v1(uuid,uuid) to service_role;
grant execute on function public.oria_commerce_ticketing_marketplace_event_create_v1(uuid,uuid,text,text,text,text,timestamptz,timestamptz,timestamptz,timestamptz,text,text,text) to service_role;
grant execute on function public.oria_commerce_ticketing_wallet_get_v1(uuid,uuid) to service_role;
grant execute on function public.oria_commerce_ticketing_payout_request_create_v1(uuid,uuid,bigint,text,text) to service_role;
grant execute on function public.oria_commerce_ticketing_payout_cancel_v1(uuid,uuid) to service_role;
grant execute on function public.oria_commerce_ticketing_admin_overview_v1() to service_role;
grant execute on function public.oria_commerce_ticketing_payout_admin_update_v1(uuid,text,text,text) to service_role;
grant execute on function public.oria_commerce_ticketing_provider_fee_set_v1(uuid,bigint) to service_role;

commit;
