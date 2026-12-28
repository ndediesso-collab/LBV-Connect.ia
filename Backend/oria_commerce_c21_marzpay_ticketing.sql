-- ORIA Commerce C21: MarzPay collection for public ticket orders.
-- Apply after the existing C3, C11, C14, C15 and C19 migrations.
-- MarzPay secrets are never stored in PostgreSQL.

begin;

-- C11 references payer_name but the original C3 table only had payer_phone.
-- Make the payer identity column explicit and safe on existing deployments.
alter table public.oria_commerce_ticket_orders
    add column if not exists payer_name text;

alter table public.oria_commerce_ticket_orders
    add column if not exists payment_provider text not null default 'manual',
    add column if not exists provider_reference uuid,
    add column if not exists provider_transaction_uuid uuid,
    add column if not exists provider_status text;

do $$
begin
    if not exists (
        select 1 from pg_constraint
         where conname = 'oria_commerce_ticket_orders_payment_provider_valid'
           and conrelid = 'public.oria_commerce_ticket_orders'::regclass
    ) then
        alter table public.oria_commerce_ticket_orders
            add constraint oria_commerce_ticket_orders_payment_provider_valid
            check (payment_provider in ('manual', 'marzpay'));
    end if;
    if not exists (
        select 1 from pg_constraint
         where conname = 'oria_commerce_ticket_orders_provider_status_valid'
           and conrelid = 'public.oria_commerce_ticket_orders'::regclass
    ) then
        alter table public.oria_commerce_ticket_orders
            add constraint oria_commerce_ticket_orders_provider_status_valid
            check (
                provider_status is null or provider_status in (
                    'initiating', 'pending', 'processing', 'completed',
                    'failed', 'cancelled', 'sandbox', 'review_required',
                    'initiation_unknown'
                )
            );
    end if;
end;
$$;

create table if not exists public.oria_commerce_ticket_payment_attempts (
    id uuid primary key default gen_random_uuid(),
    order_id uuid not null references public.oria_commerce_ticket_orders(id) on delete restrict,
    provider text not null default 'marzpay' check (provider = 'marzpay'),
    provider_reference uuid not null unique,
    provider_transaction_uuid uuid unique,
    amount bigint not null check (amount >= 100),
    currency text not null check (currency = 'XAF'),
    country_code text not null default 'GA' check (country_code = 'GA'),
    payer_phone text not null check (payer_phone ~ '^\+241[0-9]{8}$'),
    status text not null default 'initiating'
        check (status in (
            'initiating', 'pending', 'processing', 'completed', 'failed',
            'cancelled', 'sandbox', 'review_required', 'initiation_unknown'
        )),
    provider_network text,
    provider_mode text check (provider_mode is null or provider_mode in ('sandbox', 'live')),
    charge_amount bigint check (charge_amount is null or charge_amount >= 0),
    net_amount bigint check (net_amount is null or net_amount >= 0),
    failure_code text,
    failure_message text,
    initiated_at timestamptz not null default now(),
    completed_at timestamptz,
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now(),
    constraint oria_commerce_ticket_payment_attempts_completed_consistent check (
        (status = 'completed' and completed_at is not null)
        or (status <> 'completed' and completed_at is null)
    )
);

create unique index if not exists oria_commerce_ticket_payment_attempts_active_order_uidx
    on public.oria_commerce_ticket_payment_attempts (order_id)
    where status in ('initiating', 'pending', 'processing', 'initiation_unknown');

create index if not exists oria_commerce_ticket_payment_attempts_order_created_idx
    on public.oria_commerce_ticket_payment_attempts (order_id, created_at desc);

create table if not exists public.oria_commerce_ticket_payment_webhook_events (
    id uuid primary key default gen_random_uuid(),
    provider text not null default 'marzpay' check (provider = 'marzpay'),
    event_key text not null unique,
    event_type text not null,
    provider_reference uuid,
    provider_transaction_uuid uuid,
    transaction_status text,
    payload_sha256 text not null check (payload_sha256 ~ '^[0-9a-f]{64}$'),
    received_at timestamptz not null default now(),
    processed_at timestamptz,
    processing_result text,
    processing_error text,
    constraint oria_commerce_ticket_payment_webhook_events_key_valid
        check (char_length(event_key) between 16 and 200)
);

create index if not exists oria_commerce_ticket_payment_webhook_events_reference_idx
    on public.oria_commerce_ticket_payment_webhook_events (provider_reference, received_at desc);

alter table public.oria_commerce_ticket_payment_attempts enable row level security;
alter table public.oria_commerce_ticket_payment_webhook_events enable row level security;

revoke all on table public.oria_commerce_ticket_payment_attempts from public, anon, authenticated, service_role;
revoke all on table public.oria_commerce_ticket_payment_webhook_events from public, anon, authenticated, service_role;

-- Create or return the unique active attempt for a public reservation.
-- The external reference is generated by the backend before calling MarzPay.
create or replace function public.oria_commerce_ticket_marzpay_attempt_create_v1(
    p_access_token_sha256 text,
    p_provider_reference uuid
) returns jsonb
language plpgsql security definer
set search_path = pg_catalog, public
as $function$
declare
    v_order public.oria_commerce_ticket_orders%rowtype;
    v_event public.oria_commerce_events%rowtype;
    v_attempt public.oria_commerce_ticket_payment_attempts%rowtype;
begin
    if p_access_token_sha256 is null or p_access_token_sha256 !~ '^[0-9a-f]{64}$'
       or p_provider_reference is null then
        raise exception 'Invalid public payment credentials' using errcode = '22023';
    end if;

    select * into v_order
      from public.oria_commerce_ticket_orders o
     where o.access_token_sha256 = p_access_token_sha256
     for update;
    if not found then
        raise exception 'Ticket order not found' using errcode = 'P0002';
    end if;

    if v_order.payment_status = 'paid' then
        return jsonb_build_object(
            'status', 'already_paid',
            'order_id', v_order.id,
            'order_reference', v_order.reference,
            'payment_status', v_order.payment_status,
            'provider_transaction_uuid', v_order.provider_transaction_uuid
        );
    end if;

    if v_order.payment_method <> 'airtel_money' then
        raise exception 'MarzPay collection is available for Airtel Money only in Gabon'
            using errcode = '22023';
    end if;

    if v_order.provider_status = 'review_required' then
        raise exception 'Cette commande doit être examinée par le support avant une nouvelle tentative.' using errcode = '55000';
    end if;

    if v_order.payment_status not in ('pending_payment', 'rejected') then
        raise exception 'Order cannot start a MarzPay collection in its current state'
            using errcode = '55000';
    end if;

    if v_order.expires_at is not null and v_order.expires_at < now() then
        update public.oria_commerce_ticket_orders
           set payment_status = 'expired', updated_at = now()
         where id = v_order.id;
        raise exception 'Order reservation expired' using errcode = '55000';
    end if;

    if v_order.currency <> 'XAF' or v_order.total_amount < 100
       or v_order.payer_phone is null or v_order.payer_phone !~ '^\+241[0-9]{8}$' then
        raise exception 'MarzPay Gabon requires XAF, at least 100 XAF, and a +241 payer number'
            using errcode = '22023';
    end if;

    select * into v_event
      from public.oria_commerce_events e
     where e.id = v_order.event_id and e.business_id = v_order.business_id;
    if not found then
        raise exception 'Ticket event not found' using errcode = 'P0002';
    end if;

    select * into v_attempt
      from public.oria_commerce_ticket_payment_attempts a
     where a.order_id = v_order.id
       and a.status in ('initiating', 'pending', 'processing', 'initiation_unknown')
     order by a.created_at desc
     limit 1
     for update;

    if found then
        return jsonb_build_object(
            'status', v_attempt.status,
            'attempt_id', v_attempt.id,
            'order_id', v_order.id,
            'order_reference', v_order.reference,
            'provider_reference', v_attempt.provider_reference,
            'provider_transaction_uuid', v_attempt.provider_transaction_uuid,
            'amount', v_attempt.amount,
            'currency', v_attempt.currency,
            'payer_phone', v_attempt.payer_phone,
            'event_title', v_event.title
        );
    end if;

    insert into public.oria_commerce_ticket_payment_attempts (
        order_id, provider_reference, amount, currency, payer_phone, status
    ) values (
        v_order.id, p_provider_reference, v_order.total_amount, v_order.currency,
        v_order.payer_phone, 'initiating'
    ) returning * into v_attempt;

    update public.oria_commerce_ticket_orders
       set payment_provider = 'marzpay',
           provider_reference = v_attempt.provider_reference,
           provider_transaction_uuid = null,
           provider_status = 'initiating',
           expires_at = now() + interval '24 hours',
           updated_at = now()
     where id = v_order.id;

    return jsonb_build_object(
        'status', v_attempt.status,
        'attempt_id', v_attempt.id,
        'order_id', v_order.id,
        'order_reference', v_order.reference,
        'provider_reference', v_attempt.provider_reference,
        'provider_transaction_uuid', v_attempt.provider_transaction_uuid,
        'amount', v_attempt.amount,
        'currency', v_attempt.currency,
        'payer_phone', v_attempt.payer_phone,
        'event_title', v_event.title
    );
end;
$function$;

create or replace function public.oria_commerce_ticket_marzpay_attempt_update_v1(
    p_provider_reference uuid,
    p_provider_transaction_uuid uuid,
    p_status text,
    p_provider_network text,
    p_provider_mode text,
    p_charge_amount bigint,
    p_net_amount bigint,
    p_failure_code text,
    p_failure_message text
) returns jsonb
language plpgsql security definer
set search_path = pg_catalog, public
as $function$
declare
    v_attempt public.oria_commerce_ticket_payment_attempts%rowtype;
begin
    if p_provider_reference is null
       or p_status not in ('initiating', 'pending', 'processing', 'failed', 'cancelled', 'sandbox', 'initiation_unknown') then
        raise exception 'Invalid MarzPay attempt update' using errcode = '22023';
    end if;

    select * into v_attempt
      from public.oria_commerce_ticket_payment_attempts a
     where a.provider_reference = p_provider_reference
     for update;
    if not found then
        raise exception 'MarzPay attempt not found' using errcode = 'P0002';
    end if;

    if v_attempt.status <> 'completed' then
        update public.oria_commerce_ticket_payment_attempts
           set provider_transaction_uuid = coalesce(p_provider_transaction_uuid, provider_transaction_uuid),
               status = case when status = 'completed' then status else p_status end,
               provider_network = coalesce(nullif(btrim(p_provider_network), ''), provider_network),
               provider_mode = coalesce(nullif(p_provider_mode, ''), provider_mode),
               charge_amount = coalesce(p_charge_amount, charge_amount),
               net_amount = coalesce(p_net_amount, net_amount),
               failure_code = coalesce(nullif(left(btrim(coalesce(p_failure_code, '')), 120), ''), failure_code),
               failure_message = coalesce(nullif(left(btrim(coalesce(p_failure_message, '')), 500), ''), failure_message),
               updated_at = now()
         where id = v_attempt.id
         returning * into v_attempt;

        update public.oria_commerce_ticket_orders
           set provider_transaction_uuid = coalesce(v_attempt.provider_transaction_uuid, provider_transaction_uuid),
               provider_status = v_attempt.status,
               updated_at = now()
         where id = v_attempt.order_id;
    end if;

    return jsonb_build_object(
        'status', v_attempt.status,
        'provider_reference', v_attempt.provider_reference,
        'provider_transaction_uuid', v_attempt.provider_transaction_uuid,
        'provider_mode', v_attempt.provider_mode
    );
end;
$function$;

-- Persist and process a signed collection callback (or an authenticated status poll).
-- The Python layer verifies the HMAC before this function is called.
create or replace function public.oria_commerce_ticket_marzpay_process_event_v1(
    p_event_key text,
    p_event_type text,
    p_provider_reference uuid,
    p_provider_transaction_uuid uuid,
    p_transaction_status text,
    p_amount bigint,
    p_currency text,
    p_phone_number text,
    p_payload_sha256 text
) returns jsonb
language plpgsql security definer
set search_path = pg_catalog, public
as $function$
declare
    v_event_id uuid;
    v_attempt public.oria_commerce_ticket_payment_attempts%rowtype;
    v_order public.oria_commerce_ticket_orders%rowtype;
    v_ticket public.oria_commerce_tickets%rowtype;
    v_index integer;
    v_owner uuid;
    v_event_title text;
begin
    if p_event_key is null or char_length(p_event_key) not between 16 and 200
       or p_event_type is null or char_length(p_event_type) > 100
       or p_payload_sha256 is null or p_payload_sha256 !~ '^[0-9a-f]{64}$' then
        raise exception 'Invalid MarzPay event envelope' using errcode = '22023';
    end if;

    insert into public.oria_commerce_ticket_payment_webhook_events (
        event_key, event_type, provider_reference, provider_transaction_uuid,
        transaction_status, payload_sha256
    ) values (
        p_event_key, p_event_type, p_provider_reference, p_provider_transaction_uuid,
        p_transaction_status, p_payload_sha256
    )
    on conflict (event_key) do nothing
    returning id into v_event_id;

    if v_event_id is null then
        return jsonb_build_object('status', 'duplicate');
    end if;

    if p_event_type not in ('collection.completed', 'collection.failed', 'collection.cancelled')
       or p_transaction_status not in ('completed', 'failed', 'cancelled', 'sandbox')
       or (p_event_type = 'collection.completed' and p_transaction_status <> 'completed')
       or (p_event_type = 'collection.failed' and p_transaction_status <> 'failed')
       or (p_event_type = 'collection.cancelled' and p_transaction_status <> 'cancelled') then
        update public.oria_commerce_ticket_payment_webhook_events
           set processed_at = now(), processing_result = 'ignored'
         where id = v_event_id;
        return jsonb_build_object('status', 'ignored');
    end if;

    select * into v_attempt
      from public.oria_commerce_ticket_payment_attempts a
     where a.provider_reference = p_provider_reference
     for update;

    if not found then
        update public.oria_commerce_ticket_payment_webhook_events
           set processed_at = now(), processing_result = 'unknown_reference',
               processing_error = 'No local attempt matches the MarzPay reference.'
         where id = v_event_id;
        return jsonb_build_object('status', 'unknown_reference');
    end if;

    select * into v_order
      from public.oria_commerce_ticket_orders o
     where o.id = v_attempt.order_id
     for update;

    if p_provider_transaction_uuid is null
       or (
            p_transaction_status = 'completed'
            and (
                p_amount is null or p_amount <> v_attempt.amount
                or p_currency is distinct from v_attempt.currency
                or (p_phone_number is not null and p_phone_number <> v_attempt.payer_phone)
            )
       ) then
        update public.oria_commerce_ticket_payment_attempts
           set status = 'review_required',
               provider_transaction_uuid = coalesce(p_provider_transaction_uuid, provider_transaction_uuid),
               failure_code = 'PAYLOAD_MISMATCH',
               failure_message = 'Le montant, la devise, le numéro ou l’identifiant de transaction ne correspond pas à la commande.',
               updated_at = now()
         where id = v_attempt.id;
        update public.oria_commerce_ticket_orders
           set provider_status = 'review_required', updated_at = now()
         where id = v_order.id;
        update public.oria_commerce_ticket_payment_webhook_events
           set processed_at = now(), processing_result = 'review_required'
         where id = v_event_id;
        return jsonb_build_object('status', 'review_required', 'order_id', v_order.id);
    end if;

    if p_transaction_status = 'sandbox' then
        update public.oria_commerce_ticket_payment_attempts
           set status = 'sandbox', provider_transaction_uuid = p_provider_transaction_uuid,
               updated_at = now()
         where id = v_attempt.id;
        update public.oria_commerce_ticket_orders
           set provider_status = 'sandbox', provider_transaction_uuid = p_provider_transaction_uuid,
               updated_at = now()
         where id = v_order.id;
        update public.oria_commerce_ticket_payment_webhook_events
           set processed_at = now(), processing_result = 'sandbox'
         where id = v_event_id;
        return jsonb_build_object('status', 'sandbox', 'order_id', v_order.id);
    end if;

    if p_transaction_status in ('failed', 'cancelled') then
        update public.oria_commerce_ticket_payment_attempts
           set status = p_transaction_status,
               provider_transaction_uuid = p_provider_transaction_uuid,
               updated_at = now()
         where id = v_attempt.id and status <> 'completed';
        update public.oria_commerce_ticket_orders
           set provider_status = p_transaction_status,
               provider_transaction_uuid = p_provider_transaction_uuid,
               updated_at = now()
         where id = v_order.id and payment_status <> 'paid';
        update public.oria_commerce_ticket_payment_webhook_events
           set processed_at = now(), processing_result = p_transaction_status
         where id = v_event_id;
        return jsonb_build_object('status', p_transaction_status, 'order_id', v_order.id);
    end if;

    if p_event_type <> 'collection.completed' or p_transaction_status <> 'completed' then
        update public.oria_commerce_ticket_payment_webhook_events
           set processed_at = now(), processing_result = 'ignored'
         where id = v_event_id;
        return jsonb_build_object('status', 'ignored');
    end if;

    if v_order.payment_status = 'paid' then
        update public.oria_commerce_ticket_payment_webhook_events
           set processed_at = now(), processing_result = 'already_paid'
         where id = v_event_id;
        return jsonb_build_object('status', 'already_paid', 'order_id', v_order.id);
    end if;

    if v_order.payment_status in ('cancelled', 'refunded', 'expired')
       or (v_order.expires_at is not null and v_order.expires_at < now()) then
        update public.oria_commerce_ticket_payment_attempts
           set status = 'review_required',
               provider_transaction_uuid = p_provider_transaction_uuid,
               failure_code = 'ORDER_NOT_PAYABLE',
               failure_message = 'Paiement reçu après expiration ou fermeture de la commande.',
               updated_at = now()
         where id = v_attempt.id;
        update public.oria_commerce_ticket_orders
           set provider_status = 'review_required',
               payment_status = case when payment_status in ('cancelled','refunded','expired') then payment_status else 'expired' end,
               updated_at = now()
         where id = v_order.id;
        update public.oria_commerce_ticket_payment_webhook_events
           set processed_at = now(), processing_result = 'review_required'
         where id = v_event_id;
        return jsonb_build_object('status', 'review_required', 'order_id', v_order.id);
    end if;

    update public.oria_commerce_ticket_payment_attempts
       set status = 'completed',
           provider_transaction_uuid = p_provider_transaction_uuid,
           completed_at = now(), updated_at = now(),
           failure_code = null, failure_message = null
     where id = v_attempt.id;

    update public.oria_commerce_ticket_orders
       set payment_status = 'paid',
           payment_provider = 'marzpay',
           provider_reference = p_provider_reference,
           provider_transaction_uuid = p_provider_transaction_uuid,
           provider_status = 'completed',
           payment_reference = p_provider_reference::text,
           payment_note = 'Paiement confirmé automatiquement par MarzPay.',
           paid_at = now(),
           updated_at = now()
     where id = v_order.id
     returning * into v_order;

    -- Same one-ticket-per-quantity rule as the existing C20 manual confirmation.
    if not exists (
        select 1 from public.oria_commerce_tickets t where t.order_id = v_order.id
    ) then
        for v_index in 1..v_order.quantity loop
            insert into public.oria_commerce_tickets (
                business_id, event_id, order_id, ticket_type_id,
                ticket_code, holder_name, holder_phone
            ) values (
                v_order.business_id, v_order.event_id, v_order.id, v_order.ticket_type_id,
                'TKT-' || upper(substr(replace(gen_random_uuid()::text, '-', ''), 1, 10)),
                v_order.buyer_name, v_order.buyer_phone
            ) returning * into v_ticket;
        end loop;
    end if;

    select b.owner_user_id into v_owner
      from public.oria_commerce_businesses b
     where b.id = v_order.business_id;
    select e.title into v_event_title
      from public.oria_commerce_events e
     where e.id = v_order.event_id;

    update public.oria_commerce_ticket_payment_webhook_events
       set processed_at = now(), processing_result = 'paid'
     where id = v_event_id;

    return jsonb_build_object(
        'status', 'paid',
        'order_id', v_order.id,
        'event_id', v_order.event_id,
        'business_id', v_order.business_id,
        'owner_user_id', v_owner,
        'buyer_email', v_order.buyer_email,
        'event_title', v_event_title,
        'order_reference', v_order.reference
    );
end;
$function$;

-- The public order refresh now exposes only the latest payment attempt's
-- non-secret state. It never exposes API credentials or webhook secrets.
create or replace function public.oria_commerce_public_order_get_v1(p_access_token_sha256 text)
returns jsonb
language plpgsql security definer
set search_path = pg_catalog, public
as $function$
declare
    v_order public.oria_commerce_ticket_orders%rowtype;
    v_event public.oria_commerce_events%rowtype;
    v_ticket_type public.oria_commerce_ticket_types%rowtype;
    v_attempt public.oria_commerce_ticket_payment_attempts%rowtype;
    v_tickets jsonb;
begin
    if p_access_token_sha256 is null or p_access_token_sha256 !~ '^[0-9a-f]{64}$' then
        raise exception 'Order access token invalid' using errcode = '22023';
    end if;

    select * into v_order from public.oria_commerce_ticket_orders o
     where o.access_token_sha256 = p_access_token_sha256;
    if not found then raise exception 'Order not found' using errcode = 'P0002'; end if;

    select * into v_event from public.oria_commerce_events e where e.id = v_order.event_id;
    select * into v_ticket_type from public.oria_commerce_ticket_types t where t.id = v_order.ticket_type_id;

    select * into v_attempt
      from public.oria_commerce_ticket_payment_attempts a
     where a.order_id = v_order.id
     order by a.created_at desc
     limit 1;

    select coalesce(jsonb_agg(jsonb_build_object(
        'id',t.id,'ticket_code',t.ticket_code,'qr_token',t.qr_token,'holder_name',t.holder_name,
        'status',t.status,'checked_in_at',t.checked_in_at
    ) order by t.ticket_code),'[]'::jsonb) into v_tickets
      from public.oria_commerce_tickets t where t.order_id = v_order.id;

    return jsonb_build_object(
        'order', jsonb_build_object(
            'reference',v_order.reference,'buyer_name',v_order.buyer_name,'buyer_phone',v_order.buyer_phone,
            'payer_name',v_order.payer_name,'payer_phone',v_order.payer_phone,
            'quantity',v_order.quantity,'total_amount',v_order.total_amount,
            'currency',v_order.currency,'payment_method',v_order.payment_method,
            'payment_status',v_order.payment_status,'payment_reference',v_order.payment_reference,
            'payment_provider',v_order.payment_provider,'provider_status',v_order.provider_status,
            'provider_reference',v_order.provider_reference,
            'provider_transaction_uuid',v_order.provider_transaction_uuid,
            'created_at',v_order.created_at
        ),
        'payment_attempt', case when v_attempt.id is null then null else jsonb_build_object(
            'status',v_attempt.status,'provider_reference',v_attempt.provider_reference,
            'provider_transaction_uuid',v_attempt.provider_transaction_uuid,
            'provider_mode',v_attempt.provider_mode,'provider_network',v_attempt.provider_network
        ) end,
        'event', jsonb_build_object(
            'title',v_event.title,'slug',v_event.slug,'venue',v_event.venue,
            'starts_at',v_event.starts_at,'timezone',v_event.timezone
        ),
        'ticket_type',jsonb_build_object('name',v_ticket_type.name),
        'tickets',case when v_order.payment_status = 'paid' then v_tickets else '[]'::jsonb end
    );
end;
$function$;

-- C11 reservation RPC amended: MarzPay collects directly from the buyer's
-- Airtel wallet, so an event-specific recipient Airtel number is no longer required.
create or replace function public.oria_commerce_public_order_create_v2(
    p_slug text,
    p_ticket_type_id uuid,
    p_quantity integer,
    p_buyer_name text,
    p_buyer_phone text,
    p_buyer_email text,
    p_payer_name text,
    p_payer_phone text,
    p_payment_method text,
    p_access_token_sha256 text
) returns jsonb
language plpgsql
security definer
set search_path = pg_catalog, public
as $function$
declare
    v_event public.oria_commerce_events%rowtype;
    v_type public.oria_commerce_ticket_types%rowtype;
    v_order public.oria_commerce_ticket_orders%rowtype;
    v_customer_id uuid;
    v_owner uuid;
    v_reference text;
    v_reserved bigint;
begin
    select * into v_event
      from public.oria_commerce_events e
     where e.slug = p_slug and e.status = 'published'
     for update;
    if not found then raise exception 'Event unavailable' using errcode = 'P0002'; end if;

    if (v_event.sales_open_at is not null and now() < v_event.sales_open_at)
       or (v_event.sales_close_at is not null and now() > v_event.sales_close_at) then
        raise exception 'Ticket sales are closed' using errcode = '55000';
    end if;

    select * into v_type
      from public.oria_commerce_ticket_types t
     where t.id = p_ticket_type_id and t.event_id = v_event.id
       and t.business_id = v_event.business_id and t.is_active = true
     for update;
    if not found then raise exception 'Ticket type unavailable' using errcode = 'P0002'; end if;

    if p_quantity is null or p_quantity not between 1 and 8
       or p_buyer_name is null or char_length(btrim(p_buyer_name)) not between 2 and 160
       or p_buyer_phone is null or p_buyer_phone !~ '^[+][1-9][0-9]{7,14}$'
       or p_payer_name is null or char_length(btrim(p_payer_name)) not between 2 and 160
       or p_payer_phone is null or p_payer_phone !~ '^[+][1-9][0-9]{7,14}$'
       or (p_buyer_email is not null and char_length(p_buyer_email) > 320)
       or p_payment_method not in ('airtel_money', 'moov_money')
       or (p_payment_method = 'airtel_money' and v_event.currency <> 'XAF' and v_event.airtel_money_number is null)
       or (p_payment_method = 'moov_money' and v_event.moov_money_number is null)
       or p_access_token_sha256 is null
       or char_length(p_access_token_sha256) <> 64
       or translate(p_access_token_sha256, '0123456789abcdef', '') <> '' then
        raise exception 'Invalid ticket reservation or Mobile Money payer details' using errcode = '22023';
    end if;

    if (v_type.sales_open_at is not null and now() < v_type.sales_open_at)
       or (v_type.sales_close_at is not null and now() > v_type.sales_close_at) then
        raise exception 'Ticket type sales are closed' using errcode = '55000';
    end if;

    select coalesce(sum(o.quantity), 0) into v_reserved
      from public.oria_commerce_ticket_orders o
     where o.ticket_type_id = v_type.id
       and o.payment_status in ('pending_payment', 'payment_submitted', 'paid')
       and (o.payment_status = 'paid' or o.expires_at > now());
    if v_reserved + p_quantity > v_type.quantity_total then
        raise exception 'Not enough tickets available' using errcode = '22023';
    end if;

    select b.owner_user_id into v_owner
      from public.oria_commerce_businesses b
     where b.id = v_event.business_id;
    if v_owner is null then
        raise exception 'Commerce business owner unavailable' using errcode = 'P0002';
    end if;

    v_customer_id := public.oria_commerce_customer_resolve_identity_internal_v1(
        v_event.business_id, null, 'web', 'phone',
        btrim(p_buyer_phone), btrim(p_buyer_name), v_owner
    );

    v_reference := 'EVT-' || upper(substr(replace(gen_random_uuid()::text, '-', ''), 1, 10));
    insert into public.oria_commerce_ticket_orders (
        business_id, event_id, ticket_type_id, customer_id, reference,
        access_token_sha256, buyer_name, buyer_phone, buyer_email,
        payer_name, payer_phone, quantity, unit_price, total_amount, currency,
        payment_method, payment_status, payment_provider, source, expires_at
    ) values (
        v_event.business_id, v_event.id, v_type.id, v_customer_id, v_reference,
        p_access_token_sha256, btrim(p_buyer_name), btrim(p_buyer_phone),
        nullif(lower(btrim(p_buyer_email)), ''),
        btrim(p_payer_name), btrim(p_payer_phone), p_quantity, v_type.unit_price,
        v_type.unit_price * p_quantity, v_event.currency, p_payment_method,
        'pending_payment', 'manual', 'web', now() + interval '30 minutes'
    ) returning * into v_order;

    return jsonb_build_object(
        'id',v_order.id,'reference',v_order.reference,
        'buyer_name',v_order.buyer_name,'buyer_phone',v_order.buyer_phone,
        'payer_name',v_order.payer_name,'payer_phone',v_order.payer_phone,
        'quantity',v_order.quantity,'unit_price',v_order.unit_price,
        'total_amount',v_order.total_amount,'currency',v_order.currency,
        'payment_method',v_order.payment_method,'payment_status',v_order.payment_status,
        'payment_provider',v_order.payment_provider,'expires_at',v_order.expires_at,
        'event_title',v_event.title,'ticket_type_name',v_type.name,
        'airtel_money_number',v_event.airtel_money_number,
        'moov_money_number',v_event.moov_money_number,
        'payment_instructions',v_event.payment_instructions
    );
end;
$function$;

revoke all on function public.oria_commerce_ticket_marzpay_attempt_create_v1(text,uuid)
    from public, anon, authenticated;
revoke all on function public.oria_commerce_ticket_marzpay_attempt_update_v1(uuid,uuid,text,text,text,bigint,bigint,text,text)
    from public, anon, authenticated;
revoke all on function public.oria_commerce_ticket_marzpay_process_event_v1(text,text,uuid,uuid,text,bigint,text,text,text)
    from public, anon, authenticated;
revoke all on function public.oria_commerce_public_order_get_v1(text)
    from public, anon, authenticated;
revoke all on function public.oria_commerce_public_order_create_v2(text,uuid,integer,text,text,text,text,text,text,text)
    from public, anon, authenticated;

grant execute on function public.oria_commerce_ticket_marzpay_attempt_create_v1(text,uuid)
    to service_role;
grant execute on function public.oria_commerce_ticket_marzpay_attempt_update_v1(uuid,uuid,text,text,text,bigint,bigint,text,text)
    to service_role;
grant execute on function public.oria_commerce_ticket_marzpay_process_event_v1(text,text,uuid,uuid,text,bigint,text,text,text)
    to service_role;
grant execute on function public.oria_commerce_public_order_get_v1(text)
    to service_role;
grant execute on function public.oria_commerce_public_order_create_v2(text,uuid,integer,text,text,text,text,text,text,text)
    to service_role;

commit;
 then
        raise exception 'Invalid ticket reservation or Mobile Money payer details' using errcode = '22023';
    end if;

    if (v_type.sales_open_at is not null and now() < v_type.sales_open_at)
       or (v_type.sales_close_at is not null and now() > v_type.sales_close_at) then
        raise exception 'Ticket type sales are closed' using errcode = '55000';
    end if;

    select coalesce(sum(o.quantity), 0) into v_reserved
      from public.oria_commerce_ticket_orders o
     where o.ticket_type_id = v_type.id
       and o.payment_status in ('pending_payment', 'payment_submitted', 'paid')
       and (o.payment_status = 'paid' or o.expires_at > now());
    if v_reserved + p_quantity > v_type.quantity_total then
        raise exception 'Not enough tickets available' using errcode = '22023';
    end if;

    select b.owner_user_id into v_owner
      from public.oria_commerce_businesses b
     where b.id = v_event.business_id;
    if v_owner is null then
        raise exception 'Commerce business owner unavailable' using errcode = 'P0002';
    end if;

    v_customer_id := public.oria_commerce_customer_resolve_identity_internal_v1(
        v_event.business_id, null, 'web', 'phone',
        btrim(p_buyer_phone), btrim(p_buyer_name), v_owner
    );

    v_reference := 'EVT-' || upper(substr(replace(gen_random_uuid()::text, '-', ''), 1, 10));
    insert into public.oria_commerce_ticket_orders (
        business_id, event_id, ticket_type_id, customer_id, reference,
        access_token_sha256, buyer_name, buyer_phone, buyer_email,
        payer_name, payer_phone, quantity, unit_price, total_amount, currency,
        payment_method, payment_status, payment_provider, source, expires_at
    ) values (
        v_event.business_id, v_event.id, v_type.id, v_customer_id, v_reference,
        p_access_token_sha256, btrim(p_buyer_name), btrim(p_buyer_phone),
        nullif(lower(btrim(p_buyer_email)), ''),
        btrim(p_payer_name), btrim(p_payer_phone), p_quantity, v_type.unit_price,
        v_type.unit_price * p_quantity, v_event.currency, p_payment_method,
        'pending_payment', 'manual', 'web', now() + interval '30 minutes'
    ) returning * into v_order;

    return jsonb_build_object(
        'id',v_order.id,'reference',v_order.reference,
        'buyer_name',v_order.buyer_name,'buyer_phone',v_order.buyer_phone,
        'payer_name',v_order.payer_name,'payer_phone',v_order.payer_phone,
        'quantity',v_order.quantity,'unit_price',v_order.unit_price,
        'total_amount',v_order.total_amount,'currency',v_order.currency,
        'payment_method',v_order.payment_method,'payment_status',v_order.payment_status,
        'payment_provider',v_order.payment_provider,'expires_at',v_order.expires_at,
        'event_title',v_event.title,'ticket_type_name',v_type.name,
        'airtel_money_number',v_event.airtel_money_number,
        'moov_money_number',v_event.moov_money_number,
        'payment_instructions',v_event.payment_instructions
    );
end;
$function$;

revoke all on function public.oria_commerce_ticket_marzpay_attempt_create_v1(text,uuid)
    from public, anon, authenticated;
revoke all on function public.oria_commerce_ticket_marzpay_attempt_update_v1(uuid,uuid,text,text,text,bigint,bigint,text,text)
    from public, anon, authenticated;
revoke all on function public.oria_commerce_ticket_marzpay_process_event_v1(text,text,uuid,uuid,text,bigint,text,text,text)
    from public, anon, authenticated;
revoke all on function public.oria_commerce_public_order_get_v1(text)
    from public, anon, authenticated;
revoke all on function public.oria_commerce_public_order_create_v2(text,uuid,integer,text,text,text,text,text,text,text)
    from public, anon, authenticated;

grant execute on function public.oria_commerce_ticket_marzpay_attempt_create_v1(text,uuid)
    to service_role;
grant execute on function public.oria_commerce_ticket_marzpay_attempt_update_v1(uuid,uuid,text,text,text,bigint,bigint,text,text)
    to service_role;
grant execute on function public.oria_commerce_ticket_marzpay_process_event_v1(text,text,uuid,uuid,text,bigint,text,text,text)
    to service_role;
grant execute on function public.oria_commerce_public_order_get_v1(text)
    to service_role;
grant execute on function public.oria_commerce_public_order_create_v2(text,uuid,integer,text,text,text,text,text,text,text)
    to service_role;

commit;
 then
        raise exception 'Invalid ticket reservation or Mobile Money payer details' using errcode = '22023';
    end if;

    if (v_type.sales_open_at is not null and now() < v_type.sales_open_at)
       or (v_type.sales_close_at is not null and now() > v_type.sales_close_at) then
        raise exception 'Ticket type sales are closed' using errcode = '55000';
    end if;

    select coalesce(sum(o.quantity), 0) into v_reserved
      from public.oria_commerce_ticket_orders o
     where o.ticket_type_id = v_type.id
       and o.payment_status in ('pending_payment', 'payment_submitted', 'paid')
       and (o.payment_status = 'paid' or o.expires_at > now());
    if v_reserved + p_quantity > v_type.quantity_total then
        raise exception 'Not enough tickets available' using errcode = '22023';
    end if;

    select b.owner_user_id into v_owner
      from public.oria_commerce_businesses b
     where b.id = v_event.business_id;
    if v_owner is null then
        raise exception 'Commerce business owner unavailable' using errcode = 'P0002';
    end if;

    v_customer_id := public.oria_commerce_customer_resolve_identity_internal_v1(
        v_event.business_id, null, 'web', 'phone',
        btrim(p_buyer_phone), btrim(p_buyer_name), v_owner
    );

    v_reference := 'EVT-' || upper(substr(replace(gen_random_uuid()::text, '-', ''), 1, 10));
    insert into public.oria_commerce_ticket_orders (
        business_id, event_id, ticket_type_id, customer_id, reference,
        access_token_sha256, buyer_name, buyer_phone, buyer_email,
        payer_name, payer_phone, quantity, unit_price, total_amount, currency,
        payment_method, payment_status, payment_provider, source, expires_at
    ) values (
        v_event.business_id, v_event.id, v_type.id, v_customer_id, v_reference,
        p_access_token_sha256, btrim(p_buyer_name), btrim(p_buyer_phone),
        nullif(lower(btrim(p_buyer_email)), ''),
        btrim(p_payer_name), btrim(p_payer_phone), p_quantity, v_type.unit_price,
        v_type.unit_price * p_quantity, v_event.currency, p_payment_method,
        'pending_payment', 'manual', 'web', now() + interval '30 minutes'
    ) returning * into v_order;

    return jsonb_build_object(
        'id',v_order.id,'reference',v_order.reference,
        'buyer_name',v_order.buyer_name,'buyer_phone',v_order.buyer_phone,
        'payer_name',v_order.payer_name,'payer_phone',v_order.payer_phone,
        'quantity',v_order.quantity,'unit_price',v_order.unit_price,
        'total_amount',v_order.total_amount,'currency',v_order.currency,
        'payment_method',v_order.payment_method,'payment_status',v_order.payment_status,
        'payment_provider',v_order.payment_provider,'expires_at',v_order.expires_at,
        'event_title',v_event.title,'ticket_type_name',v_type.name,
        'airtel_money_number',v_event.airtel_money_number,
        'moov_money_number',v_event.moov_money_number,
        'payment_instructions',v_event.payment_instructions
    );
end;
$function$;

revoke all on function public.oria_commerce_ticket_marzpay_attempt_create_v1(text,uuid)
    from public, anon, authenticated;
revoke all on function public.oria_commerce_ticket_marzpay_attempt_update_v1(uuid,uuid,text,text,text,bigint,bigint,text,text)
    from public, anon, authenticated;
revoke all on function public.oria_commerce_ticket_marzpay_process_event_v1(text,text,uuid,uuid,text,bigint,text,text,text)
    from public, anon, authenticated;
revoke all on function public.oria_commerce_public_order_get_v1(text)
    from public, anon, authenticated;
revoke all on function public.oria_commerce_public_order_create_v2(text,uuid,integer,text,text,text,text,text,text,text)
    from public, anon, authenticated;

grant execute on function public.oria_commerce_ticket_marzpay_attempt_create_v1(text,uuid)
    to service_role;
grant execute on function public.oria_commerce_ticket_marzpay_attempt_update_v1(uuid,uuid,text,text,text,bigint,bigint,text,text)
    to service_role;
grant execute on function public.oria_commerce_ticket_marzpay_process_event_v1(text,text,uuid,uuid,text,bigint,text,text,text)
    to service_role;
grant execute on function public.oria_commerce_public_order_get_v1(text)
    to service_role;
grant execute on function public.oria_commerce_public_order_create_v2(text,uuid,integer,text,text,text,text,text,text,text)
    to service_role;

commit;
 then
        raise exception 'Invalid ticket reservation or Mobile Money payer details' using errcode = '22023';
    end if;

    if (v_type.sales_open_at is not null and now() < v_type.sales_open_at)
       or (v_type.sales_close_at is not null and now() > v_type.sales_close_at) then
        raise exception 'Ticket type sales are closed' using errcode = '55000';
    end if;

    select coalesce(sum(o.quantity), 0) into v_reserved
      from public.oria_commerce_ticket_orders o
     where o.ticket_type_id = v_type.id
       and o.payment_status in ('pending_payment', 'payment_submitted', 'paid')
       and (o.payment_status = 'paid' or o.expires_at > now());
    if v_reserved + p_quantity > v_type.quantity_total then
        raise exception 'Not enough tickets available' using errcode = '22023';
    end if;

    select b.owner_user_id into v_owner
      from public.oria_commerce_businesses b
     where b.id = v_event.business_id;
    if v_owner is null then
        raise exception 'Commerce business owner unavailable' using errcode = 'P0002';
    end if;

    v_customer_id := public.oria_commerce_customer_resolve_identity_internal_v1(
        v_event.business_id, null, 'web', 'phone',
        btrim(p_buyer_phone), btrim(p_buyer_name), v_owner
    );

    v_reference := 'EVT-' || upper(substr(replace(gen_random_uuid()::text, '-', ''), 1, 10));
    insert into public.oria_commerce_ticket_orders (
        business_id, event_id, ticket_type_id, customer_id, reference,
        access_token_sha256, buyer_name, buyer_phone, buyer_email,
        payer_name, payer_phone, quantity, unit_price, total_amount, currency,
        payment_method, payment_status, payment_provider, source, expires_at
    ) values (
        v_event.business_id, v_event.id, v_type.id, v_customer_id, v_reference,
        p_access_token_sha256, btrim(p_buyer_name), btrim(p_buyer_phone),
        nullif(lower(btrim(p_buyer_email)), ''),
        btrim(p_payer_name), btrim(p_payer_phone), p_quantity, v_type.unit_price,
        v_type.unit_price * p_quantity, v_event.currency, p_payment_method,
        'pending_payment', 'manual', 'web', now() + interval '30 minutes'
    ) returning * into v_order;

    return jsonb_build_object(
        'id',v_order.id,'reference',v_order.reference,
        'buyer_name',v_order.buyer_name,'buyer_phone',v_order.buyer_phone,
        'payer_name',v_order.payer_name,'payer_phone',v_order.payer_phone,
        'quantity',v_order.quantity,'unit_price',v_order.unit_price,
        'total_amount',v_order.total_amount,'currency',v_order.currency,
        'payment_method',v_order.payment_method,'payment_status',v_order.payment_status,
        'payment_provider',v_order.payment_provider,'expires_at',v_order.expires_at,
        'event_title',v_event.title,'ticket_type_name',v_type.name,
        'airtel_money_number',v_event.airtel_money_number,
        'moov_money_number',v_event.moov_money_number,
        'payment_instructions',v_event.payment_instructions
    );
end;
$function$;

revoke all on function public.oria_commerce_ticket_marzpay_attempt_create_v1(text,uuid)
    from public, anon, authenticated;
revoke all on function public.oria_commerce_ticket_marzpay_attempt_update_v1(uuid,uuid,text,text,text,bigint,bigint,text,text)
    from public, anon, authenticated;
revoke all on function public.oria_commerce_ticket_marzpay_process_event_v1(text,text,uuid,uuid,text,bigint,text,text,text)
    from public, anon, authenticated;
revoke all on function public.oria_commerce_public_order_get_v1(text)
    from public, anon, authenticated;
revoke all on function public.oria_commerce_public_order_create_v2(text,uuid,integer,text,text,text,text,text,text,text)
    from public, anon, authenticated;

grant execute on function public.oria_commerce_ticket_marzpay_attempt_create_v1(text,uuid)
    to service_role;
grant execute on function public.oria_commerce_ticket_marzpay_attempt_update_v1(uuid,uuid,text,text,text,bigint,bigint,text,text)
    to service_role;
grant execute on function public.oria_commerce_ticket_marzpay_process_event_v1(text,text,uuid,uuid,text,bigint,text,text,text)
    to service_role;
grant execute on function public.oria_commerce_public_order_get_v1(text)
    to service_role;
grant execute on function public.oria_commerce_public_order_create_v2(text,uuid,integer,text,text,text,text,text,text,text)
    to service_role;

commit;
