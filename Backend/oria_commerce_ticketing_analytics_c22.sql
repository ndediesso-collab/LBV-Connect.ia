-- C22: privacy-minimal marketplace analytics and marketplace-only public discovery.
-- Archive reads preserve pre-marketplace Oria Commerce history without backfilling wallet commission scope.
-- Apply after the standalone ticketing wallet migration C21.

begin;

create table if not exists public.oria_commerce_ticketing_analytics_events (
    id uuid primary key default gen_random_uuid(),
    event_key text not null unique,
    event_id uuid not null,
    business_id uuid not null,
    metric_type text not null check (metric_type in (
        'event_view','checkout_started','payment_confirmed','ticket_checkin'
    )),
    quantity integer not null default 1 check (quantity > 0),
    visitor_hash text,
    order_id uuid references public.oria_commerce_ticket_orders(id) on delete restrict,
    ticket_id uuid references public.oria_commerce_tickets(id) on delete restrict,
    created_at timestamptz not null default now(),
    constraint oria_commerce_ticketing_analytics_event_fk
        foreign key (event_id,business_id)
        references public.oria_commerce_events(id,business_id) on delete restrict,
    constraint oria_commerce_ticketing_analytics_visitor_hash_valid
        check (visitor_hash is null or visitor_hash ~ '^[0-9a-f]{64}$'),
    constraint oria_commerce_ticketing_analytics_order_metric_valid
        check (
            (metric_type in ('checkout_started','payment_confirmed') and order_id is not null)
            or (metric_type not in ('checkout_started','payment_confirmed'))
        ),
    constraint oria_commerce_ticketing_analytics_ticket_metric_valid
        check (
            (metric_type='ticket_checkin' and ticket_id is not null)
            or (metric_type<>'ticket_checkin')
        ),
    constraint oria_commerce_ticketing_analytics_view_visitor_valid
        check (metric_type<>'event_view' or visitor_hash is not null)
);

create index if not exists oria_commerce_ticketing_analytics_event_metric_idx
    on public.oria_commerce_ticketing_analytics_events(event_id,metric_type,created_at desc);
create index if not exists oria_commerce_ticketing_analytics_business_idx
    on public.oria_commerce_ticketing_analytics_events(business_id,event_id);

alter table public.oria_commerce_ticketing_analytics_events enable row level security;
revoke all on table public.oria_commerce_ticketing_analytics_events from public,anon,authenticated,service_role;

-- Public event discovery and detail are scoped to standalone marketplace events.
-- Existing Oria public-event RPCs remain unchanged.
create or replace function public.oria_commerce_ticketing_marketplace_public_event_get_v1(
    p_slug text
) returns jsonb
language plpgsql
security definer
set search_path = pg_catalog, public
as $function$
declare
    v_event jsonb;
    v_event_id uuid;
begin
    if p_slug is null or p_slug !~ '^[a-z0-9]+([a-z0-9-]{1,98}[a-z0-9])?$' then
        raise exception 'Event unavailable' using errcode='P0002';
    end if;

    v_event := public.oria_commerce_event_public_get_v1(p_slug);
    v_event_id := (v_event->>'id')::uuid;

    if v_event_id is null or not exists (
        select 1
          from public.oria_commerce_ticketing_marketplace_events m
         where m.event_id=v_event_id
    ) then
        raise exception 'Event unavailable' using errcode='P0002';
    end if;

    return v_event;
end;
$function$;

create or replace function public.oria_commerce_ticketing_marketplace_public_events_list_v1(
    p_limit integer default 12
) returns jsonb
language plpgsql
security definer
set search_path = pg_catalog, public
as $function$
declare
    v_events jsonb;
    v_limit integer := greatest(1,least(coalesce(p_limit,12),100));
begin
    select coalesce(jsonb_agg(to_jsonb(x) order by x.starts_at),'[]'::jsonb)
      into v_events
      from (
        select
            e.id,e.slug,e.title,e.description,e.venue,e.starts_at,e.ends_at,
            e.timezone,e.currency,e.banner_storage_path
          from public.oria_commerce_events e
          join public.oria_commerce_ticketing_marketplace_events m
            on m.event_id=e.id and m.business_id=e.business_id
         where e.status='published'
           and coalesce(e.ends_at,e.starts_at) >= now()
         order by e.starts_at
         limit v_limit
      ) x;
    return v_events;
end;
$function$;

create or replace function public.oria_commerce_ticketing_public_track_view_v1(
    p_slug text, p_visitor_token_sha256 text
) returns jsonb
language plpgsql
security definer
set search_path = pg_catalog, public
as $function$
declare
    v_event public.oria_commerce_events%rowtype;
    v_inserted integer := 0;
    v_day text := to_char(now() at time zone 'UTC','YYYY-MM-DD');
begin
    if p_slug is null or p_slug !~ '^[a-z0-9]+([a-z0-9-]{1,98}[a-z0-9])?$'
       or p_visitor_token_sha256 is null
       or p_visitor_token_sha256 !~ '^[0-9a-f]{64}$' then
        raise exception 'Invalid public view tracking input' using errcode='22023';
    end if;

    select * into v_event
      from public.oria_commerce_events e
     where e.slug=p_slug and e.status='published';
    if not found then
        raise exception 'Published event unavailable' using errcode='P0002';
    end if;

    if not exists (
        select 1 from public.oria_commerce_ticketing_marketplace_events m
         where m.event_id=v_event.id and m.business_id=v_event.business_id
    ) then
        return jsonb_build_object('tracked',false,'reason','not_marketplace');
    end if;

    insert into public.oria_commerce_ticketing_analytics_events(
        event_key,event_id,business_id,metric_type,quantity,visitor_hash
    ) values (
        'view:'||v_event.id::text||':'||v_day||':'||p_visitor_token_sha256,
        v_event.id,v_event.business_id,'event_view',1,p_visitor_token_sha256
    ) on conflict(event_key) do nothing;

    get diagnostics v_inserted = row_count;
    return jsonb_build_object('tracked',v_inserted=1);
end;
$function$;

create or replace function public.oria_commerce_ticketing_analytics_order_insert_trigger_v1()
returns trigger
language plpgsql
security definer
set search_path = pg_catalog, public
as $function$
begin
    if new.source='web' and exists (
        select 1 from public.oria_commerce_ticketing_marketplace_events m
         where m.event_id=new.event_id and m.business_id=new.business_id
    ) then
        insert into public.oria_commerce_ticketing_analytics_events(
            event_key,event_id,business_id,metric_type,quantity,order_id
        ) values (
            'checkout:'||new.id::text,
            new.event_id,new.business_id,'checkout_started',new.quantity,new.id
        ) on conflict(event_key) do nothing;
    end if;
    return new;
end;
$function$;

drop trigger if exists oria_commerce_ticketing_analytics_order_insert_trigger
    on public.oria_commerce_ticket_orders;
create trigger oria_commerce_ticketing_analytics_order_insert_trigger
after insert on public.oria_commerce_ticket_orders
for each row
execute function public.oria_commerce_ticketing_analytics_order_insert_trigger_v1();

create or replace function public.oria_commerce_ticketing_analytics_order_paid_trigger_v1()
returns trigger
language plpgsql
security definer
set search_path = pg_catalog, public
as $function$
begin
    if old.payment_status is distinct from new.payment_status
       and new.payment_status='paid'
       and exists (
           select 1 from public.oria_commerce_ticketing_marketplace_events m
            where m.event_id=new.event_id and m.business_id=new.business_id
       ) then
        insert into public.oria_commerce_ticketing_analytics_events(
            event_key,event_id,business_id,metric_type,quantity,order_id
        ) values (
            'paid:'||new.id::text,
            new.event_id,new.business_id,'payment_confirmed',new.quantity,new.id
        ) on conflict(event_key) do nothing;
    end if;
    return new;
end;
$function$;

drop trigger if exists oria_commerce_ticketing_analytics_order_paid_trigger
    on public.oria_commerce_ticket_orders;
create trigger oria_commerce_ticketing_analytics_order_paid_trigger
after update of payment_status on public.oria_commerce_ticket_orders
for each row
execute function public.oria_commerce_ticketing_analytics_order_paid_trigger_v1();

create or replace function public.oria_commerce_ticketing_analytics_checkin_trigger_v1()
returns trigger
language plpgsql
security definer
set search_path = pg_catalog, public
as $function$
begin
    if old.status is distinct from new.status
       and new.status='checked_in'
       and exists (
           select 1 from public.oria_commerce_ticketing_marketplace_events m
            where m.event_id=new.event_id and m.business_id=new.business_id
       ) then
        insert into public.oria_commerce_ticketing_analytics_events(
            event_key,event_id,business_id,metric_type,quantity,ticket_id,order_id
        ) values (
            'checkin:'||new.id::text,
            new.event_id,new.business_id,'ticket_checkin',1,new.id,new.order_id
        ) on conflict(event_key) do nothing;
    end if;
    return new;
end;
$function$;

drop trigger if exists oria_commerce_ticketing_analytics_checkin_trigger
    on public.oria_commerce_tickets;
create trigger oria_commerce_ticketing_analytics_checkin_trigger
after update of status on public.oria_commerce_tickets
for each row
execute function public.oria_commerce_ticketing_analytics_checkin_trigger_v1();

create or replace function public.oria_commerce_ticketing_event_analytics_get_v1(
    p_user_id uuid, p_event_id uuid
) returns jsonb
language plpgsql
security definer
set search_path = pg_catalog, public
as $function$
declare
    v_event public.oria_commerce_events%rowtype;
    v_role text;
    v_views bigint;
    v_checkouts bigint;
    v_paid_orders bigint;
    v_paid_tickets bigint;
    v_checkins bigint;
begin
    select * into v_event from public.oria_commerce_events e where e.id=p_event_id;
    if not found then raise exception 'Event not found' using errcode='P0002'; end if;

    select m.role into v_role from public.oria_commerce_members m
     where m.business_id=v_event.business_id and m.user_id=p_user_id
       and m.status='active';
    if not found or v_role not in ('owner','admin','operator') then
        raise exception 'Commerce event analytics permission required' using errcode='42501';
    end if;

    if not exists (
        select 1 from public.oria_commerce_ticketing_marketplace_events m
         where m.event_id=p_event_id and m.business_id=v_event.business_id
    ) then
        raise exception 'Event is not part of the standalone marketplace' using errcode='42501';
    end if;

    select
        count(*) filter(where a.metric_type='event_view'),
        count(*) filter(where a.metric_type='checkout_started'),
        count(*) filter(where a.metric_type='payment_confirmed'),
        coalesce(sum(a.quantity) filter(where a.metric_type='payment_confirmed'),0),
        coalesce(sum(a.quantity) filter(where a.metric_type='ticket_checkin'),0)
      into v_views,v_checkouts,v_paid_orders,v_paid_tickets,v_checkins
      from public.oria_commerce_ticketing_analytics_events a
     where a.event_id=p_event_id;

    return jsonb_build_object(
        'event_id',p_event_id,
        'event_title',v_event.title,
        'views',v_views,
        'checkout_starts',v_checkouts,
        'paid_orders',v_paid_orders,
        'paid_tickets',v_paid_tickets,
        'checked_in_tickets',v_checkins,
        'checkout_conversion_rate',case when v_views=0 then 0 else round(v_checkouts::numeric/v_views*100,2) end,
        'purchase_conversion_rate',case when v_views=0 then 0 else round(v_paid_orders::numeric/v_views*100,2) end,
        'checkin_rate',case when v_paid_tickets=0 then 0 else round(v_checkins::numeric/v_paid_tickets*100,2) end
    );
end;
$function$;

-- Historical public archive reads already-published Oria Commerce event records directly.
-- It does not backfill marketplace wallet markers or retroactively commission prior orders.
create or replace function public.oria_commerce_ticketing_marketplace_past_events_list_v1(
    p_limit integer default 48
) returns jsonb
language plpgsql
security definer
set search_path = pg_catalog, public
as $function$
declare
    v_events jsonb;
    v_limit integer := greatest(1,least(coalesce(p_limit,48),100));
begin
    select coalesce(jsonb_agg(to_jsonb(x) order by x.starts_at desc),'[]'::jsonb)
      into v_events
      from (
        select
            e.id,e.slug,e.title,e.description,e.venue,e.starts_at,e.ends_at,
            e.timezone,e.currency,e.banner_storage_path
          from public.oria_commerce_events e
         where e.status in ('published','completed')
           and e.archived_at is null
           and (
             e.status='completed'
             or coalesce(e.ends_at,e.starts_at) < now()
           )
         order by e.starts_at desc
         limit v_limit
      ) x;
    return v_events;
end;
$function$;

-- Marketplace-only commercial summary. Classic ORIA Commerce sales are excluded.
create or replace function public.oria_commerce_ticketing_marketplace_business_summary_v1(
    p_user_id uuid, p_business_id uuid, p_start_date date, p_end_date date
) returns jsonb
language plpgsql
security definer
set search_path = pg_catalog, public
as $function$
declare
    v_business public.oria_commerce_businesses%rowtype;
    v_role text;
    v_timezone text;
    v_start timestamptz;
    v_end timestamptz;
    v_gross bigint;
    v_commission bigint;
    v_organizer_net bigint;
    v_provider_fees bigint;
    v_paid_orders bigint;
    v_tickets_sold bigint;
    v_refunds bigint;
    v_refunded_commission bigint;
    v_refunded_organizer_net bigint;
    v_refunded_orders bigint;
    v_refunded_tickets bigint;
    v_available_balance bigint;
    v_active_events bigint;
    v_daily jsonb;
    v_by_event jsonb;
begin
    if p_start_date is null or p_end_date is null
       or p_end_date < p_start_date
       or p_end_date - p_start_date > 365 then
        raise exception 'Invalid ORIA TICKET reporting period' using errcode='22023';
    end if;

    select * into v_business
      from public.oria_commerce_businesses b
     where b.id=p_business_id and b.archived_at is null;
    if not found then
        raise exception 'Commerce business unavailable' using errcode='P0002';
    end if;

    select m.role into v_role
      from public.oria_commerce_members m
     where m.business_id=p_business_id and m.user_id=p_user_id and m.status='active';
    if not found or v_role not in ('owner','admin','operator') then
        raise exception 'Ticketing commercial summary permission required' using errcode='42501';
    end if;

    v_timezone := coalesce(nullif(btrim(v_business.timezone),''),'Africa/Libreville');
    if not exists (select 1 from pg_catalog.pg_timezone_names z where z.name=v_timezone) then
        v_timezone := 'Africa/Libreville';
    end if;
    v_start := p_start_date::timestamp at time zone v_timezone;
    v_end := (p_end_date + 1)::timestamp at time zone v_timezone;

    select
        coalesce(sum(a.gross_amount),0)::bigint,
        coalesce(sum(a.platform_commission_amount),0)::bigint,
        coalesce(sum(a.organizer_net_amount),0)::bigint,
        coalesce(sum(a.provider_fee_amount),0)::bigint,
        count(*)::bigint,
        coalesce(sum(a.quantity),0)::bigint
      into v_gross,v_commission,v_organizer_net,v_provider_fees,v_paid_orders,v_tickets_sold
      from public.oria_commerce_ticketing_allocations a
      join public.oria_commerce_ticketing_marketplace_events m
        on m.event_id=a.event_id and m.business_id=a.business_id
     where a.business_id=p_business_id and a.created_at>=v_start and a.created_at<v_end;

    select
        coalesce(sum(a.gross_amount),0)::bigint,
        coalesce(sum(a.platform_commission_amount),0)::bigint,
        coalesce(sum(a.organizer_net_amount),0)::bigint,
        count(*)::bigint,
        coalesce(sum(a.quantity),0)::bigint
      into v_refunds,v_refunded_commission,v_refunded_organizer_net,v_refunded_orders,v_refunded_tickets
      from public.oria_commerce_ticketing_allocations a
      join public.oria_commerce_ticketing_marketplace_events m
        on m.event_id=a.event_id and m.business_id=a.business_id
     where a.business_id=p_business_id
       and a.refunded_at is not null and a.refunded_at>=v_start and a.refunded_at<v_end;

    select coalesce(sum(l.amount),0)::bigint
      into v_available_balance
      from public.oria_commerce_ticketing_ledger_entries l
     where l.account_type='organizer' and l.business_id=p_business_id and l.currency='XAF';

    select count(*)::bigint into v_active_events
      from public.oria_commerce_ticketing_marketplace_events m
      join public.oria_commerce_events e on e.id=m.event_id and e.business_id=m.business_id
     where m.business_id=p_business_id and e.status='published'
       and coalesce(e.ends_at,e.starts_at)>=now();

    select coalesce(jsonb_agg(
        jsonb_build_object(
            'date',to_char(d.day,'YYYY-MM-DD'),
            'gross_sales_total',coalesce(s.gross_sales,0),
            'refunds_total',coalesce(r.gross_refunds,0),
            'net_sales_total',coalesce(s.gross_sales,0)-coalesce(r.gross_refunds,0),
            'platform_commission_total',coalesce(s.commission,0)-coalesce(r.commission,0),
            'organizer_net_total',coalesce(s.organizer_net,0)-coalesce(r.organizer_net,0),
            'tickets_sold',coalesce(s.tickets,0),
            'refunded_tickets',coalesce(r.tickets,0)
        ) order by d.day
    ),'[]'::jsonb)
      into v_daily
      from (
        select gs::date as day
          from generate_series(p_start_date::timestamp,p_end_date::timestamp,interval '1 day') gs
      ) d
      left join lateral (
        select
            coalesce(sum(a.gross_amount),0)::bigint as gross_sales,
            coalesce(sum(a.platform_commission_amount),0)::bigint as commission,
            coalesce(sum(a.organizer_net_amount),0)::bigint as organizer_net,
            coalesce(sum(a.quantity),0)::bigint as tickets
          from public.oria_commerce_ticketing_allocations a
          join public.oria_commerce_ticketing_marketplace_events m
            on m.event_id=a.event_id and m.business_id=a.business_id
         where a.business_id=p_business_id
           and a.created_at >= (d.day::timestamp at time zone v_timezone)
           and a.created_at < ((d.day+1)::timestamp at time zone v_timezone)
      ) s on true
      left join lateral (
        select
            coalesce(sum(a.gross_amount),0)::bigint as gross_refunds,
            coalesce(sum(a.platform_commission_amount),0)::bigint as commission,
            coalesce(sum(a.organizer_net_amount),0)::bigint as organizer_net,
            coalesce(sum(a.quantity),0)::bigint as tickets
          from public.oria_commerce_ticketing_allocations a
          join public.oria_commerce_ticketing_marketplace_events m
            on m.event_id=a.event_id and m.business_id=a.business_id
         where a.business_id=p_business_id
           and a.refunded_at >= (d.day::timestamp at time zone v_timezone)
           and a.refunded_at < ((d.day+1)::timestamp at time zone v_timezone)
      ) r on true;

    select coalesce(jsonb_agg(to_jsonb(x) order by x.gross_sales_total desc,x.event_title),'[]'::jsonb)
      into v_by_event
      from (
        select
            e.id as event_id,e.title as event_title,e.starts_at,
            coalesce(sum(a.gross_amount) filter(where a.created_at>=v_start and a.created_at<v_end),0)::bigint as gross_sales_total,
            coalesce(sum(a.gross_amount) filter(where a.refunded_at>=v_start and a.refunded_at<v_end),0)::bigint as refunds_total,
            (
                coalesce(sum(a.gross_amount) filter(where a.created_at>=v_start and a.created_at<v_end),0)
                - coalesce(sum(a.gross_amount) filter(where a.refunded_at>=v_start and a.refunded_at<v_end),0)
            )::bigint as net_sales_total,
            (
                coalesce(sum(a.platform_commission_amount) filter(where a.created_at>=v_start and a.created_at<v_end),0)
                - coalesce(sum(a.platform_commission_amount) filter(where a.refunded_at>=v_start and a.refunded_at<v_end),0)
            )::bigint as platform_commission_total,
            (
                coalesce(sum(a.organizer_net_amount) filter(where a.created_at>=v_start and a.created_at<v_end),0)
                - coalesce(sum(a.organizer_net_amount) filter(where a.refunded_at>=v_start and a.refunded_at<v_end),0)
            )::bigint as organizer_net_total,
            coalesce(sum(a.quantity) filter(where a.created_at>=v_start and a.created_at<v_end),0)::bigint as tickets_sold,
            coalesce(sum(a.quantity) filter(where a.refunded_at>=v_start and a.refunded_at<v_end),0)::bigint as refunded_tickets,
            count(a.id) filter (where a.created_at>=v_start and a.created_at<v_end) as paid_orders,
            count(a.id) filter (where a.refunded_at>=v_start and a.refunded_at<v_end) as refunded_orders
          from public.oria_commerce_ticketing_marketplace_events m
          join public.oria_commerce_events e on e.id=m.event_id and e.business_id=m.business_id
          left join public.oria_commerce_ticketing_allocations a
            on a.event_id=e.id and a.business_id=e.business_id
           and (
                (a.created_at>=v_start and a.created_at<v_end)
                or (a.refunded_at>=v_start and a.refunded_at<v_end)
           )
         where m.business_id=p_business_id
         group by e.id,e.title,e.starts_at
        having count(a.id)>0
      ) x;

    return jsonb_build_object(
        'business_id',p_business_id,'business_name',v_business.name,'currency','XAF',
        'period',jsonb_build_object('start',p_start_date,'end',p_end_date,'timezone',v_timezone),
        'sales',jsonb_build_object(
            'gross_sales_total',v_gross,'platform_commission_total',v_commission,
            'organizer_net_total',v_organizer_net,'provider_fee_total',v_provider_fees,
            'paid_orders',v_paid_orders,'tickets_sold',v_tickets_sold
        ),
        'refunds',jsonb_build_object(
            'gross_refunded_total',v_refunds,'platform_commission_reversed_total',v_refunded_commission,
            'organizer_amount_reversed_total',v_refunded_organizer_net,
            'refunded_orders',v_refunded_orders,'refunded_tickets',v_refunded_tickets
        ),
        'net',jsonb_build_object(
            'gross_collected_total',v_gross-v_refunds,
            'platform_commission_total',v_commission-v_refunded_commission,
            'organizer_earnings_total',v_organizer_net-v_refunded_organizer_net
        ),
        'active_events',v_active_events,'available_balance',v_available_balance,
        'daily',v_daily,'by_event',v_by_event
    );
end;
$function$;

revoke all on function public.oria_commerce_ticketing_marketplace_business_summary_v1(uuid,uuid,date,date) from public,anon,authenticated;
grant execute on function public.oria_commerce_ticketing_marketplace_business_summary_v1(uuid,uuid,date,date) to service_role;

revoke all on function public.oria_commerce_ticketing_marketplace_public_event_get_v1(text) from public,anon,authenticated;
revoke all on function public.oria_commerce_ticketing_marketplace_public_events_list_v1(integer) from public,anon,authenticated;
revoke all on function public.oria_commerce_ticketing_marketplace_past_events_list_v1(integer) from public,anon,authenticated;
revoke all on function public.oria_commerce_ticketing_public_track_view_v1(text,text) from public,anon,authenticated;
revoke all on function public.oria_commerce_ticketing_analytics_order_insert_trigger_v1() from public,anon,authenticated;
revoke all on function public.oria_commerce_ticketing_analytics_order_paid_trigger_v1() from public,anon,authenticated;
revoke all on function public.oria_commerce_ticketing_analytics_checkin_trigger_v1() from public,anon,authenticated;
revoke all on function public.oria_commerce_ticketing_event_analytics_get_v1(uuid,uuid) from public,anon,authenticated;

grant execute on function public.oria_commerce_ticketing_marketplace_public_event_get_v1(text) to service_role;
grant execute on function public.oria_commerce_ticketing_marketplace_public_events_list_v1(integer) to service_role;
grant execute on function public.oria_commerce_ticketing_marketplace_past_events_list_v1(integer) to service_role;
grant execute on function public.oria_commerce_ticketing_public_track_view_v1(text,text) to service_role;
grant execute on function public.oria_commerce_ticketing_event_analytics_get_v1(uuid,uuid) to service_role;

commit;
