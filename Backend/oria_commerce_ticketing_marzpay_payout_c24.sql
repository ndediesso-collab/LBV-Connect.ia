-- C24: MarzPay PAYOUT requests with organizer-paid fees and automatic webhook settlement.
-- The requested amount is what the organizer receives; the wallet reserves amount + fee.

begin;

alter table public.oria_commerce_ticketing_payout_requests
    add column if not exists provider text not null default 'manual',
    add column if not exists provider_fee_amount bigint not null default 0,
    add column if not exists total_debit_amount bigint not null default 0,
    add column if not exists provider_transaction_uuid uuid;

alter table public.oria_commerce_ticketing_payout_requests
    drop constraint if exists oria_commerce_ticketing_payout_provider_valid;
alter table public.oria_commerce_ticketing_payout_requests
    add constraint oria_commerce_ticketing_payout_provider_valid
    check (provider in ('manual','marzpay'));

update public.oria_commerce_ticketing_payout_requests
   set total_debit_amount=amount
 where total_debit_amount=0;

alter table public.oria_commerce_ticketing_payout_requests
    drop constraint if exists oria_commerce_ticketing_payout_total_valid;
alter table public.oria_commerce_ticketing_payout_requests
    add constraint oria_commerce_ticketing_payout_total_valid
    check (amount>0 and provider_fee_amount>=0 and total_debit_amount=amount+provider_fee_amount);

create unique index if not exists oria_commerce_ticketing_payout_transaction_uuid_uidx
    on public.oria_commerce_ticketing_payout_requests(provider_transaction_uuid)
    where provider_transaction_uuid is not null;

create or replace function public.oria_commerce_ticketing_marzpay_payout_prepare_v1(
    p_user_id uuid,
    p_business_id uuid,
    p_amount bigint,
    p_provider_fee_amount bigint,
    p_total_debit_amount bigint,
    p_payout_operator text,
    p_payout_phone text,
    p_provider_reference uuid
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

    if v_business.currency<>'XAF'
       or p_amount is null or p_amount<=0
       or p_provider_fee_amount is null or p_provider_fee_amount<0
       or p_total_debit_amount is distinct from p_amount+p_provider_fee_amount
       or p_payout_operator<>'airtel_money'
       or p_payout_phone is null or p_payout_phone !~ '^\+241[0-9]{8}$'
       or p_provider_reference is null then
        raise exception 'Invalid MarzPay payout details' using errcode='22023';
    end if;

    insert into public.oria_commerce_ticketing_wallet_guards (business_id)
    values (p_business_id) on conflict (business_id) do nothing;
    perform 1 from public.oria_commerce_ticketing_wallet_guards g
     where g.business_id=p_business_id for update;

    select coalesce(sum(e.amount),0)::bigint into v_available
      from public.oria_commerce_ticketing_ledger_entries e
     where e.account_type='organizer' and e.business_id=p_business_id and e.currency='XAF';
    if p_total_debit_amount>v_available then
        raise exception 'Payout amount plus provider fee exceeds available wallet balance' using errcode='22023';
    end if;

    insert into public.oria_commerce_ticketing_payout_requests (
        business_id,provider,amount,currency,payout_operator,payout_phone,status,
        requested_by_user_id,provider_reference,provider_fee_amount,total_debit_amount
    ) values (
        p_business_id,'marzpay',p_amount,'XAF','airtel_money',p_payout_phone,'processing',
        p_user_id,p_provider_reference::text,p_provider_fee_amount,p_total_debit_amount
    ) returning * into v_request;

    insert into public.oria_commerce_ticketing_ledger_entries (
        entry_key,account_type,entry_type,business_id,payout_request_id,
        amount,currency,description
    ) values (
        'payout:'||v_request.id::text||':reserved','organizer','payout_reserved',
        p_business_id,v_request.id,-p_total_debit_amount,'XAF',
        'Montant du retrait et frais MarzPay réservés'
    );

    return jsonb_build_object(
        'request',to_jsonb(v_request),
        'available_balance',v_available-p_total_debit_amount
    );
end;
$function$;

create or replace function public.oria_commerce_ticketing_marzpay_payout_started_v1(
    p_provider_reference uuid,
    p_provider_transaction_uuid uuid
) returns jsonb
language plpgsql
security definer
set search_path = pg_catalog, public
as $function$
declare
    v_request public.oria_commerce_ticketing_payout_requests%rowtype;
begin
    select * into v_request
      from public.oria_commerce_ticketing_payout_requests r
     where r.provider_reference=p_provider_reference::text
     for update;
    if not found then raise exception 'MarzPay payout request not found' using errcode='P0002'; end if;
    if v_request.status not in ('processing','ambiguous','completed','failed') then
        raise exception 'MarzPay payout request has invalid state' using errcode='55000';
    end if;
    if v_request.status not in ('completed','failed') then
        update public.oria_commerce_ticketing_payout_requests
           set provider_transaction_uuid=coalesce(provider_transaction_uuid,p_provider_transaction_uuid),
               updated_at=now()
         where id=v_request.id returning * into v_request;
    end if;
    return to_jsonb(v_request);
end;
$function$;

create or replace function public.oria_commerce_ticketing_marzpay_payout_ambiguous_v1(
    p_provider_reference uuid,
    p_admin_note text
) returns jsonb
language plpgsql
security definer
set search_path = pg_catalog, public
as $function$
declare
    v_request public.oria_commerce_ticketing_payout_requests%rowtype;
begin
    select * into v_request
      from public.oria_commerce_ticketing_payout_requests r
     where r.provider_reference=p_provider_reference::text
     for update;
    if not found then raise exception 'MarzPay payout request not found' using errcode='P0002'; end if;
    if v_request.status not in ('completed','failed','cancelled') then
        update public.oria_commerce_ticketing_payout_requests
           set status='ambiguous',
               admin_note=left(coalesce(nullif(btrim(p_admin_note),''),'Réponse MarzPay incertaine ; rapprochement nécessaire.'),1000),
               updated_at=now()
         where id=v_request.id returning * into v_request;
    end if;
    return to_jsonb(v_request);
end;
$function$;

create or replace function public.oria_commerce_ticketing_marzpay_payout_complete_v1(
    p_provider_reference uuid,
    p_provider_transaction_uuid uuid,
    p_transferred_amount bigint
) returns jsonb
language plpgsql
security definer
set search_path = pg_catalog, public
as $function$
declare
    v_request public.oria_commerce_ticketing_payout_requests%rowtype;
begin
    select * into v_request
      from public.oria_commerce_ticketing_payout_requests r
     where r.provider_reference=p_provider_reference::text
     for update;
    if not found then raise exception 'MarzPay payout request not found' using errcode='P0002'; end if;

    if v_request.status='completed' then
        return jsonb_build_object('status','completed','duplicate',true,'payout_request_id',v_request.id);
    end if;
    if v_request.status in ('failed','cancelled') then
        return jsonb_build_object('status',v_request.status,'ignored',true,'payout_request_id',v_request.id);
    end if;
    if p_transferred_amount is distinct from v_request.amount then
        update public.oria_commerce_ticketing_payout_requests
           set status='ambiguous',
               admin_note='Le montant du webhook ne correspond pas au montant demandé.',
               updated_at=now()
         where id=v_request.id;
        return jsonb_build_object('status','ambiguous','reason','amount_mismatch','payout_request_id',v_request.id);
    end if;

    update public.oria_commerce_ticketing_payout_requests
       set status='completed',
           provider_transaction_uuid=coalesce(provider_transaction_uuid,p_provider_transaction_uuid),
           provider_reference=p_provider_reference::text,
           admin_note=null,
           updated_at=now()
     where id=v_request.id returning * into v_request;

    insert into public.oria_commerce_ticketing_ledger_entries (
        entry_key,account_type,entry_type,payout_request_id,
        amount,currency,description
    ) values (
        'payout:'||v_request.id::text||':clearing','clearing','payout_clearing',
        v_request.id,v_request.total_debit_amount,'XAF',
        'Reversement MarzPay confirmé, frais prestataire inclus'
    ) on conflict (entry_key) do nothing;

    return jsonb_build_object(
        'status','completed','duplicate',false,'payout_request_id',v_request.id,
        'amount',v_request.amount,'provider_fee_amount',v_request.provider_fee_amount,
        'total_debit_amount',v_request.total_debit_amount
    );
end;
$function$;

create or replace function public.oria_commerce_ticketing_marzpay_payout_failed_v1(
    p_provider_reference uuid,
    p_failure_status text,
    p_failure_note text
) returns jsonb
language plpgsql
security definer
set search_path = pg_catalog, public
as $function$
declare
    v_request public.oria_commerce_ticketing_payout_requests%rowtype;
begin
    if p_failure_status not in ('failed','cancelled') then
        raise exception 'Invalid payout failure status' using errcode='22023';
    end if;
    select * into v_request
      from public.oria_commerce_ticketing_payout_requests r
     where r.provider_reference=p_provider_reference::text
     for update;
    if not found then raise exception 'MarzPay payout request not found' using errcode='P0002'; end if;
    if v_request.status='completed' then
        return jsonb_build_object('status','completed','ignored',true,'payout_request_id',v_request.id);
    end if;
    if v_request.status in ('failed','cancelled') then
        return jsonb_build_object('status',v_request.status,'duplicate',true,'payout_request_id',v_request.id);
    end if;

    update public.oria_commerce_ticketing_payout_requests
       set status=p_failure_status,
           admin_note=left(coalesce(nullif(btrim(p_failure_note),''),'Échec du reversement MarzPay'),1000),
           updated_at=now()
     where id=v_request.id returning * into v_request;

    insert into public.oria_commerce_ticketing_ledger_entries (
        entry_key,account_type,entry_type,business_id,payout_request_id,
        amount,currency,description
    ) values (
        'payout:'||v_request.id::text||':released','organizer','payout_released',
        v_request.business_id,v_request.id,v_request.total_debit_amount,'XAF',
        'Réservation libérée après échec définitif du payout MarzPay'
    ) on conflict (entry_key) do nothing;

    return jsonb_build_object(
        'status',p_failure_status,'payout_request_id',v_request.id,
        'released_amount',v_request.total_debit_amount
    );
end;
$function$;

-- Replace wallet read so reserved totals include payout fees and recent history
-- shows the exact amount that will leave the organizer's balance.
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
    select * into v_business from public.oria_commerce_businesses b
     where b.id=p_business_id and b.archived_at is null;
    if not found then raise exception 'Commerce business unavailable' using errcode='P0002'; end if;
    select m.role into v_role from public.oria_commerce_members m
     where m.business_id=p_business_id and m.user_id=p_user_id and m.status='active';
    if not found or v_role not in ('owner','admin') then
        raise exception 'Only business owners and admins can view ticketing wallet' using errcode='42501';
    end if;
    if v_business.currency<>'XAF' then
        raise exception 'Ticketing marketplace wallet currently supports XAF only' using errcode='22023';
    end if;

    select coalesce(sum(e.amount),0)::bigint into v_available
      from public.oria_commerce_ticketing_ledger_entries e
     where e.account_type='organizer' and e.business_id=p_business_id and e.currency='XAF';
    select
        coalesce(sum(a.gross_amount) filter(where a.refunded_at is null),0)::bigint,
        coalesce(sum(a.platform_commission_amount) filter(where a.refunded_at is null),0)::bigint,
        coalesce(sum(a.organizer_net_amount) filter(where a.refunded_at is null),0)::bigint,
        coalesce(sum(a.provider_fee_amount),0)::bigint
      into v_gross,v_commission,v_organizer_earnings,v_provider_fees
      from public.oria_commerce_ticketing_allocations a where a.business_id=p_business_id;
    select coalesce(sum(r.total_debit_amount),0)::bigint into v_reserved
      from public.oria_commerce_ticketing_payout_requests r
     where r.business_id=p_business_id and r.status in ('pending_review','processing','ambiguous');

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
        select r.id,r.provider,r.amount,r.provider_fee_amount,r.total_debit_amount,r.currency,
               r.payout_operator,r.payout_phone,r.status,r.provider_reference,
               r.provider_transaction_uuid,r.admin_note,r.created_at,r.updated_at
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

-- Automatic MarzPay payouts must be settled only by signed provider callbacks.
-- Keep the legacy admin state machine exclusively for manual requests.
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
    select * into v_request
      from public.oria_commerce_ticketing_payout_requests r
     where r.id=p_payout_request_id for update;
    if not found then raise exception 'Payout request not found' using errcode='P0002'; end if;
    if v_request.provider='marzpay' then
        raise exception 'MarzPay payouts are finalized only by signed provider callbacks' using errcode='55000';
    end if;
    if p_status is null or p_status not in ('processing','ambiguous','completed','failed') then
        raise exception 'Unsupported payout status transition' using errcode='22023';
    end if;
    if v_reference is not null and char_length(v_reference) not between 3 and 160 then
        raise exception 'Invalid payout provider reference' using errcode='22023';
    end if;
    if v_note is not null and char_length(v_note)>1000 then
        raise exception 'Payout admin note is too long' using errcode='22023';
    end if;
    if v_request.status=p_status then return to_jsonb(v_request); end if;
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
     where id=v_request.id returning * into v_request;

    if p_status='failed' then
        insert into public.oria_commerce_ticketing_ledger_entries (
            entry_key,account_type,entry_type,business_id,payout_request_id,
            amount,currency,description
        ) values (
            'payout:'||v_request.id::text||':released','organizer','payout_released',
            v_request.business_id,v_request.id,v_request.total_debit_amount,'XAF',
            'Libération après échec définitif du reversement manuel'
        ) on conflict (entry_key) do nothing;
    elsif p_status='completed' then
        insert into public.oria_commerce_ticketing_ledger_entries (
            entry_key,account_type,entry_type,payout_request_id,
            amount,currency,description
        ) values (
            'payout:'||v_request.id::text||':clearing','clearing','payout_clearing',
            v_request.id,v_request.total_debit_amount,'XAF',
            'Reversement manuel confirmé'
        ) on conflict (entry_key) do nothing;
    end if;
    return to_jsonb(v_request);
end;
$function$;

-- Platform overview is updated to include the full amount reserved by payouts.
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
        'gross_sales_total',coalesce(sum(a.gross_amount) filter(where a.refunded_at is null),0)::bigint,
        'platform_commission_total',coalesce(sum(a.platform_commission_amount) filter(where a.refunded_at is null),0)::bigint,
        'organizer_earnings_total',coalesce(sum(a.organizer_net_amount) filter(where a.refunded_at is null),0)::bigint,
        'provider_fee_total',coalesce(sum(a.provider_fee_amount),0)::bigint,
        'refunded_gross_total',coalesce(sum(a.gross_amount) filter(where a.refunded_at is not null),0)::bigint,
        'expected_clearing_balance_before_provider_fees',
            -coalesce((select sum(e.amount) from public.oria_commerce_ticketing_ledger_entries e
                       where e.account_type='clearing' and e.currency='XAF'),0)::bigint,
        'available_organizer_balance',
            coalesce((select sum(e.amount) from public.oria_commerce_ticketing_ledger_entries e
                      where e.account_type='organizer' and e.currency='XAF'),0)::bigint,
        'reserved_payout_total',
            coalesce((select sum(r.total_debit_amount) from public.oria_commerce_ticketing_payout_requests r
                      where r.status in ('pending_review','processing','ambiguous')),0)::bigint,
        'completed_payout_total',
            coalesce((select sum(r.amount) from public.oria_commerce_ticketing_payout_requests r
                      where r.status='completed'),0)::bigint,
        'completed_payout_fees_total',
            coalesce((select sum(r.provider_fee_amount) from public.oria_commerce_ticketing_payout_requests r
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
        select b.id as business_id,b.name as business_name,
            coalesce((select sum(a.gross_amount) from public.oria_commerce_ticketing_allocations a
                      where a.business_id=b.id and a.refunded_at is null),0)::bigint as gross_sales_total,
            coalesce((select sum(a.platform_commission_amount) from public.oria_commerce_ticketing_allocations a
                      where a.business_id=b.id and a.refunded_at is null),0)::bigint as platform_commission_total,
            coalesce((select sum(a.organizer_net_amount) from public.oria_commerce_ticketing_allocations a
                      where a.business_id=b.id and a.refunded_at is null),0)::bigint as organizer_earnings_total,
            coalesce((select sum(e.amount) from public.oria_commerce_ticketing_ledger_entries e
                      where e.account_type='organizer' and e.business_id=b.id),0)::bigint as available_balance,
            coalesce((select sum(r.total_debit_amount) from public.oria_commerce_ticketing_payout_requests r
                      where r.business_id=b.id and r.status in ('pending_review','processing','ambiguous')),0)::bigint as reserved_payout_total
          from public.oria_commerce_businesses b
         where exists (
             select 1 from public.oria_commerce_ticketing_marketplace_events m
              where m.business_id=b.id
         )
         order by b.name limit 100
      ) x;

    select coalesce(jsonb_agg(to_jsonb(x) order by x.created_at desc),'[]'::jsonb)
      into v_payouts
      from (
        select r.id,r.business_id,b.name as business_name,r.provider,r.amount,r.provider_fee_amount,
               r.total_debit_amount,r.currency,r.payout_operator,r.payout_phone,r.status,
               r.provider_reference,r.provider_transaction_uuid,r.admin_note,r.created_at,r.updated_at
          from public.oria_commerce_ticketing_payout_requests r
          join public.oria_commerce_businesses b on b.id=r.business_id
         order by r.created_at desc limit 100
      ) x;

    return v_totals || jsonb_build_object('organizers',v_organizers,'payout_requests',v_payouts);
end;
$function$;

revoke all on function public.oria_commerce_ticketing_marzpay_payout_prepare_v1(uuid,uuid,bigint,bigint,bigint,text,text,uuid)
    from public,anon,authenticated;
revoke all on function public.oria_commerce_ticketing_marzpay_payout_started_v1(uuid,uuid)
    from public,anon,authenticated;
revoke all on function public.oria_commerce_ticketing_marzpay_payout_ambiguous_v1(uuid,text)
    from public,anon,authenticated;
revoke all on function public.oria_commerce_ticketing_marzpay_payout_complete_v1(uuid,uuid,bigint)
    from public,anon,authenticated;
revoke all on function public.oria_commerce_ticketing_marzpay_payout_failed_v1(uuid,text,text)
    from public,anon,authenticated;

grant execute on function public.oria_commerce_ticketing_marzpay_payout_prepare_v1(uuid,uuid,bigint,bigint,bigint,text,text,uuid)
    to service_role;
grant execute on function public.oria_commerce_ticketing_marzpay_payout_started_v1(uuid,uuid)
    to service_role;
grant execute on function public.oria_commerce_ticketing_marzpay_payout_ambiguous_v1(uuid,text)
    to service_role;
grant execute on function public.oria_commerce_ticketing_marzpay_payout_complete_v1(uuid,uuid,bigint)
    to service_role;
grant execute on function public.oria_commerce_ticketing_marzpay_payout_failed_v1(uuid,text,text)
    to service_role;

commit;
