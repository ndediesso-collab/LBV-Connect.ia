-- ORIA Activite C15 : ticketing -> universal operations/payments/receipts,
-- secure manual ticket access and isolated Commerce email delivery.
-- Apply after C1-C14 and phases 6-7. Additive; no existing ticket/order rows are deleted.

begin;

alter table public.oria_commerce_ticket_orders
    add column if not exists commerce_operation_id uuid,
    add column if not exists commerce_payment_id uuid,
    add column if not exists payment_rejected_at timestamptz,
    add column if not exists payment_rejected_by_user_id uuid references auth.users(id) on delete restrict;

do $constraints$
begin
    if not exists (
        select 1 from pg_constraint
         where conname='oria_commerce_ticket_orders_commerce_operation_fk'
           and conrelid='public.oria_commerce_ticket_orders'::regclass
    ) then
        alter table public.oria_commerce_ticket_orders
            add constraint oria_commerce_ticket_orders_commerce_operation_fk
            foreign key (commerce_operation_id,business_id)
            references public.oria_commerce_operations(id,business_id) on delete restrict;
    end if;
    if not exists (
        select 1 from pg_constraint
         where conname='oria_commerce_ticket_orders_commerce_payment_fk'
           and conrelid='public.oria_commerce_ticket_orders'::regclass
    ) then
        alter table public.oria_commerce_ticket_orders
            add constraint oria_commerce_ticket_orders_commerce_payment_fk
            foreign key (commerce_payment_id,business_id)
            references public.oria_commerce_payments(id,business_id) on delete restrict;
    end if;
end;
$constraints$;

create unique index if not exists oria_commerce_ticket_orders_commerce_operation_uidx
    on public.oria_commerce_ticket_orders (commerce_operation_id)
    where commerce_operation_id is not null;
create unique index if not exists oria_commerce_ticket_orders_commerce_payment_uidx
    on public.oria_commerce_ticket_orders (commerce_payment_id)
    where commerce_payment_id is not null;

create table if not exists public.oria_commerce_ticket_email_deliveries (
    id uuid primary key default gen_random_uuid(),
    business_id uuid not null,
    event_id uuid not null,
    order_id uuid not null,
    recipient_email text not null,
    status text not null default 'failed'
        check (status in ('sending','sent','failed')),
    attempt_count integer not null default 0 check (attempt_count between 0 and 1000),
    last_error text,
    sent_at timestamptz,
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now(),
    constraint oria_commerce_ticket_email_delivery_order_fk
        foreign key (event_id,business_id)
        references public.oria_commerce_events(id,business_id) on delete restrict,
    constraint oria_commerce_ticket_email_delivery_ticket_fk
        foreign key (order_id)
        references public.oria_commerce_ticket_orders(id) on delete restrict,
    constraint oria_commerce_ticket_email_delivery_email_valid
        check (recipient_email ~ '^[^[:space:]@]+@[^[:space:]@]+\.[^[:space:]@]+$'),
    constraint oria_commerce_ticket_email_delivery_error_valid
        check (last_error is null or char_length(last_error)<=1000)
);

create unique index if not exists oria_commerce_ticket_email_delivery_order_uidx
    on public.oria_commerce_ticket_email_deliveries (business_id,order_id);
create index if not exists oria_commerce_ticket_email_delivery_retry_idx
    on public.oria_commerce_ticket_email_deliveries (status,updated_at)
    where status in ('failed','sending');

alter table public.oria_commerce_ticket_email_deliveries enable row level security;
revoke all on table public.oria_commerce_ticket_email_deliveries
    from public,anon,authenticated,service_role;

-- Generic receipt email delivery is available to every ORIA Activity workflow.
-- The recipient is resolved from the activity-scoped CRM or explicitly supplied.
create table if not exists public.oria_commerce_document_email_deliveries (
    id uuid primary key default gen_random_uuid(),
    business_id uuid not null,
    document_id uuid not null,
    recipient_email text not null,
    status text not null default 'failed'
        check (status in ('sending','sent','failed')),
    attempt_count integer not null default 0 check (attempt_count between 0 and 1000),
    last_error text,
    sent_at timestamptz,
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now(),
    constraint oria_commerce_document_email_delivery_document_fk
        foreign key (document_id,business_id)
        references public.oria_commerce_documents(id,business_id) on delete restrict,
    constraint oria_commerce_document_email_delivery_email_valid
        check (recipient_email ~ '^[^[:space:]@]+@[^[:space:]@]+\.[^[:space:]@]+$'),
    constraint oria_commerce_document_email_delivery_error_valid
        check (last_error is null or char_length(last_error)<=1000)
);
create unique index if not exists oria_commerce_document_email_delivery_document_uidx
    on public.oria_commerce_document_email_deliveries (business_id,document_id);
create index if not exists oria_commerce_document_email_delivery_retry_idx
    on public.oria_commerce_document_email_deliveries (status,updated_at)
    where status in ('failed','sending');

alter table public.oria_commerce_document_email_deliveries enable row level security;
revoke all on table public.oria_commerce_document_email_deliveries
    from public,anon,authenticated,service_role;

-- Internal reconciler. One ticket order becomes exactly one ORIA Activite
-- operation and, when the order has a non-zero price, one payment ledger entry.
create or replace function public.oria_commerce_ticket_order_commerce_sync_apply_v1(
    p_order_id uuid
) returns jsonb
language plpgsql
security definer
set search_path=pg_catalog,public
as $function$
declare
    v_order public.oria_commerce_ticket_orders%rowtype;
    v_event public.oria_commerce_events%rowtype;
    v_type public.oria_commerce_ticket_types%rowtype;
    v_business public.oria_commerce_businesses%rowtype;
    v_operation public.oria_commerce_operations%rowtype;
    v_payment public.oria_commerce_payments%rowtype;
    v_refund public.oria_commerce_payments%rowtype;
    v_actor uuid;
    v_operation_id uuid;
    v_payment_id uuid;
    v_payment_status text;
    v_operation_title text;
    v_payment_source_ref text;
    v_receipt_token_hash text;
    v_identity_channel text;
    v_buyer_email text;
begin
    select * into v_order from public.oria_commerce_ticket_orders o
     where o.id=p_order_id for update;
    if not found then raise exception 'Ticket order not found' using errcode='P0002'; end if;

    select * into v_business from public.oria_commerce_businesses b
     where b.id=v_order.business_id;
    if not found then raise exception 'Ticket activity not found' using errcode='P0002'; end if;
    select * into v_event from public.oria_commerce_events e
     where e.id=v_order.event_id and e.business_id=v_order.business_id;
    if not found then raise exception 'Ticket event not found' using errcode='P0002'; end if;
    select * into v_type from public.oria_commerce_ticket_types t
     where t.id=v_order.ticket_type_id and t.event_id=v_order.event_id
       and t.business_id=v_order.business_id;
    if not found then raise exception 'Ticket category not found' using errcode='P0002'; end if;
    if v_order.customer_id is null then
        raise exception 'Ticket order must be linked to a CRM customer before commercial synchronization'
            using errcode='23502';
    end if;

    v_actor:=coalesce(v_order.created_by_user_id,v_business.owner_user_id);
    v_identity_channel:=case when v_order.source='manual' then 'manual' else 'web' end;
    v_buyer_email:=lower(btrim(coalesce(v_order.buyer_email,'')));
    if v_buyer_email<>'' and char_length(v_buyer_email)<=320
       and v_buyer_email ~ '^[^[:space:]@]+@[^[:space:]@]+\.[^[:space:]@]+$'
       and not exists (
            select 1 from public.oria_commerce_customer_identities i
             where i.business_id=v_order.business_id and i.channel=v_identity_channel
               and i.identity_type='email' and i.value_normalized=v_buyer_email
       ) then
        insert into public.oria_commerce_customer_identities (
            business_id,customer_id,channel,identity_type,value_display,value_normalized,
            is_primary,created_by_user_id
        ) values (
            v_order.business_id,v_order.customer_id,v_identity_channel,'email',
            btrim(v_order.buyer_email),v_buyer_email,
            not exists (
                select 1 from public.oria_commerce_customer_identities i
                 where i.business_id=v_order.business_id and i.customer_id=v_order.customer_id
                   and i.identity_type='email' and i.is_primary=true
            ),
            v_actor
        )
        on conflict (business_id,channel,identity_type,value_normalized) do nothing;
    end if;
    v_operation_title:=left('Billetterie · '||v_event.title||' · '||v_type.name,180);

    v_operation_id:=v_order.commerce_operation_id;
    if v_operation_id is null then
        select o.id into v_operation_id from public.oria_commerce_operations o
         where o.business_id=v_order.business_id and o.source='ticketing'
           and o.source_reference='ticket_order:'||v_order.id::text;
    end if;
    if v_operation_id is null then
        insert into public.oria_commerce_operations (
            business_id,customer_id,reference,operation_type,title,description,status,
            source,source_reference,currency,total_amount,occurred_at,due_at,
            metadata,created_by_user_id,updated_by_user_id
        ) values (
            v_order.business_id,v_order.customer_id,
            'OP-'||to_char(coalesce(v_order.created_at,now()),'YYMM')||'-'||
                upper(substr(replace(gen_random_uuid()::text,'-',''),1,8)),
            'ticketing',v_operation_title,
            left(coalesce(v_event.venue,'')||case when v_event.starts_at is not null
                then ' · '||to_char(v_event.starts_at,'YYYY-MM-DD HH24:MI TZ') else '' end,5000),
            'confirmed',
            'ticketing','ticket_order:'||v_order.id::text,v_order.currency,0,
            v_order.created_at,v_order.expires_at,
            jsonb_build_object(
                'ticket_order_id',v_order.id,
                'event_id',v_event.id,
                'event_title',v_event.title,
                'ticket_type_id',v_type.id,
                'ticket_type_name',v_type.name,
                'ticket_reference',v_order.reference
            ),
            v_actor,v_actor
        )
        on conflict (business_id,source,source_reference)
            where source_reference is not null
        do nothing
        returning id into v_operation_id;
        if v_operation_id is null then
            select o.id into v_operation_id from public.oria_commerce_operations o
             where o.business_id=v_order.business_id and o.source='ticketing'
               and o.source_reference='ticket_order:'||v_order.id::text;
        end if;
    end if;
    if v_operation_id is null then
        raise exception 'Ticket order operation could not be created' using errcode='23502';
    end if;

    if not exists (
        select 1 from public.oria_commerce_operation_items i
         where i.business_id=v_order.business_id and i.operation_id=v_operation_id
    ) then
        insert into public.oria_commerce_operation_items (
            business_id,operation_id,catalog_item_id,item_type,item_name,description,
            quantity,unit_price,line_total,attributes,sort_order
        ) values (
            v_order.business_id,v_operation_id,null,'ticket',v_type.name,
            'Billets — '||v_event.title,v_order.quantity,v_order.unit_price,
            v_order.total_amount,
            jsonb_build_object(
                'event_id',v_event.id,
                'ticket_order_id',v_order.id,
                'ticket_type_id',v_type.id,
                'ticket_reference',v_order.reference,
                'event_slug',v_event.slug
            ),0
        );
    end if;

    update public.oria_commerce_ticket_orders
       set commerce_operation_id=v_operation_id
     where id=v_order.id and commerce_operation_id is distinct from v_operation_id;

    v_payment_source_ref:='ticket_payment:'||v_order.id::text;
    v_payment_id:=v_order.commerce_payment_id;
    if v_order.total_amount>0 then
        if v_payment_id is null then
            select p.id into v_payment_id from public.oria_commerce_payments p
             where p.business_id=v_order.business_id and p.source='ticketing'
               and p.source_reference=v_payment_source_ref;
        end if;

        if v_payment_id is null then
            v_payment_status:=case v_order.payment_status
                when 'payment_submitted' then 'submitted'
                when 'paid' then 'confirmed'
                when 'refunded' then 'confirmed'
                when 'rejected' then case when v_order.payment_rejected_by_user_id is null then 'cancelled' else 'rejected' end
                when 'cancelled' then 'cancelled'
                when 'expired' then 'cancelled'
                else 'pending'
            end;
            insert into public.oria_commerce_payments (
                business_id,operation_id,customer_id,direction,amount,currency,
                payment_method,status,payment_reference,note,source,source_reference,
                submitted_at,confirmed_at,confirmed_by_user_id,rejected_at,rejected_by_user_id,
                created_by_user_id
            ) values (
                v_order.business_id,v_operation_id,v_order.customer_id,'payment',
                v_order.total_amount,v_order.currency,v_order.payment_method,v_payment_status,
                nullif(btrim(v_order.payment_reference),''),nullif(btrim(v_order.payment_note),''),
                'ticketing',v_payment_source_ref,
                case when v_payment_status='submitted' then coalesce(v_order.payment_submitted_at,now()) else null end,
                case when v_payment_status='confirmed' then coalesce(v_order.paid_at,now()) else null end,
                case when v_payment_status='confirmed' then coalesce(v_order.verified_by_user_id,v_business.owner_user_id) else null end,
                case when v_payment_status='rejected' then coalesce(v_order.payment_rejected_at,now()) else null end,
                case when v_payment_status='rejected' then v_order.payment_rejected_by_user_id else null end,
                v_actor
            )
            on conflict (business_id,source,source_reference)
                where source_reference is not null
            do nothing
            returning id into v_payment_id;
            if v_payment_id is null then
                select p.id into v_payment_id from public.oria_commerce_payments p
                 where p.business_id=v_order.business_id and p.source='ticketing'
                   and p.source_reference=v_payment_source_ref;
            end if;
        end if;

        if v_payment_id is not null then
            select * into v_payment from public.oria_commerce_payments p
             where p.id=v_payment_id and p.business_id=v_order.business_id for update;
            if v_order.payment_status='paid' and v_payment.status<>'confirmed' then
                update public.oria_commerce_payments set
                    status='confirmed',
                    payment_reference=coalesce(nullif(btrim(v_order.payment_reference),''),payment_reference),
                    note=coalesce(nullif(btrim(v_order.payment_note),''),note),
                    confirmed_at=coalesce(v_order.paid_at,now()),
                    confirmed_by_user_id=coalesce(v_order.verified_by_user_id,v_business.owner_user_id),
                    rejected_at=null,rejected_by_user_id=null,updated_at=now()
                 where id=v_payment_id;
            elsif v_order.payment_status='payment_submitted' and v_payment.status in ('pending','rejected','cancelled') then
                update public.oria_commerce_payments set
                    status='submitted',submitted_at=coalesce(v_order.payment_submitted_at,now()),
                    payment_reference=coalesce(nullif(btrim(v_order.payment_reference),''),payment_reference),
                    note=coalesce(nullif(btrim(v_order.payment_note),''),note),
                    rejected_at=null,rejected_by_user_id=null,updated_at=now()
                 where id=v_payment_id;
            elsif v_order.payment_status='pending_payment' and v_payment.status in ('submitted','rejected','cancelled') then
                update public.oria_commerce_payments set
                    status='pending',submitted_at=null,rejected_at=null,rejected_by_user_id=null,updated_at=now()
                 where id=v_payment_id;
            elsif v_order.payment_status='rejected' and v_payment.status not in ('confirmed','rejected') then
                if v_order.payment_rejected_by_user_id is not null then
                    update public.oria_commerce_payments set
                        status='rejected',rejected_at=coalesce(v_order.payment_rejected_at,now()),
                        rejected_by_user_id=v_order.payment_rejected_by_user_id,
                        note=coalesce(nullif(btrim(v_order.payment_note),''),note),updated_at=now()
                     where id=v_payment_id;
                else
                    -- Legacy rejected orders did not retain the rejecting member ID.
                    -- Keep the ledger neutral instead of attributing the rejection to another user.
                    update public.oria_commerce_payments set status='cancelled',updated_at=now()
                     where id=v_payment_id;
                end if;
            elsif v_order.payment_status in ('cancelled','expired') and v_payment.status not in ('confirmed','cancelled','rejected') then
                update public.oria_commerce_payments set status='cancelled',updated_at=now()
                 where id=v_payment_id;
            end if;

            update public.oria_commerce_ticket_orders
               set commerce_payment_id=v_payment_id
             where id=v_order.id and commerce_payment_id is distinct from v_payment_id;

            if v_order.payment_status in ('paid','refunded')
               and coalesce(v_order.verified_by_user_id,v_business.owner_user_id) is not null then
                -- Legacy manual ticket orders may predate buyer access tokens.
                -- Their receipts remain available to the organizer in the activity.
                v_receipt_token_hash:=coalesce(
                    v_order.access_token_sha256,
                    md5(gen_random_uuid()::text)||md5(gen_random_uuid()::text)
                );
                perform public.oria_commerce_payment_confirm_v1(
                    coalesce(v_order.verified_by_user_id,v_business.owner_user_id),
                    v_order.business_id,v_payment_id,
                    v_order.payment_reference,v_order.payment_note,
                    v_receipt_token_hash
                );
            end if;

            if v_order.payment_status='refunded' then
                if v_payment.status<>'confirmed' then
                    raise exception 'Only a confirmed ticket payment can be refunded' using errcode='55000';
                end if;
                select * into v_refund from public.oria_commerce_payments p
                 where p.business_id=v_order.business_id and p.source='ticketing'
                   and p.source_reference='ticket_refund:'||v_order.id::text
                 for update;
                if not found then
                    insert into public.oria_commerce_payments (
                        business_id,operation_id,customer_id,parent_payment_id,direction,amount,currency,
                        payment_method,status,payment_reference,note,source,source_reference,
                        confirmed_at,confirmed_by_user_id,created_by_user_id
                    ) values (
                        v_order.business_id,v_operation_id,v_order.customer_id,v_payment_id,'refund',
                        v_payment.amount,v_payment.currency,v_payment.payment_method,'confirmed',
                        null,nullif(btrim(v_order.payment_note),''),'ticketing',
                        'ticket_refund:'||v_order.id::text,now(),
                        coalesce(v_order.verified_by_user_id,v_business.owner_user_id),
                        coalesce(v_order.verified_by_user_id,v_business.owner_user_id)
                    );
                end if;
                update public.oria_commerce_operations set
                    status='cancelled',cancelled_at=coalesce(cancelled_at,now()),
                    updated_at=now()
                 where id=v_operation_id and business_id=v_order.business_id;
                update public.oria_commerce_tickets set status='refunded'
                 where order_id=v_order.id and status in ('valid','checked_in');
            elsif v_order.payment_status in ('cancelled','expired') then
                update public.oria_commerce_operations set
                    status='cancelled',cancelled_at=coalesce(cancelled_at,now()),
                    updated_at=now()
                 where id=v_operation_id and business_id=v_order.business_id;
            end if;
        end if;
    else
        -- Free tickets are still commercial operations, but do not fabricate a
        -- payment or a monetary receipt for a zero-value order.
        if v_order.payment_status in ('cancelled','expired','refunded') then
            update public.oria_commerce_operations set
                status='cancelled',cancelled_at=coalesce(cancelled_at,now()),updated_at=now()
             where id=v_operation_id and business_id=v_order.business_id;
        end if;
    end if;

    return jsonb_build_object(
        'order_id',v_order.id,
        'operation_id',v_operation_id,
        'payment_id',v_payment_id,
        'payment_status',v_order.payment_status
    );
end;
$function$;

create or replace function public.oria_commerce_ticket_order_commerce_sync_trigger_v1()
returns trigger
language plpgsql
security definer
set search_path=pg_catalog,public
as $function$
begin
    perform public.oria_commerce_ticket_order_commerce_sync_apply_v1(new.id);
    return new;
end;
$function$;

drop trigger if exists oria_commerce_ticket_order_commerce_sync
    on public.oria_commerce_ticket_orders;
create trigger oria_commerce_ticket_order_commerce_sync
after insert or update of payment_status on public.oria_commerce_ticket_orders
for each row execute function public.oria_commerce_ticket_order_commerce_sync_trigger_v1();

-- Backfill orders created before C15. CRM C9 runs before the C15 sync trigger,
-- so existing rows already have their canonical customer_id.
do $ticket_order_commerce_backfill$
declare
    item record;
begin
    for item in
        select o.id from public.oria_commerce_ticket_orders o
         where o.commerce_operation_id is null
         order by o.created_at,o.id
    loop
        perform public.oria_commerce_ticket_order_commerce_sync_apply_v1(item.id);
    end loop;
end;
$ticket_order_commerce_backfill$;

-- Manual sales need the same secure access page as public checkouts. A SHA-256
-- digest is stored; the raw customer token is returned exactly once by the API.
create or replace function public.oria_commerce_order_create_manual_v3(
    p_user_id uuid,
    p_event_id uuid,
    p_ticket_type_id uuid,
    p_quantity integer,
    p_buyer_name text,
    p_buyer_phone text,
    p_buyer_email text,
    p_payment_method text,
    p_payer_name text,
    p_payer_phone text,
    p_payment_note text,
    p_access_token_sha256 text
) returns jsonb
language plpgsql
security definer
set search_path=pg_catalog,public
as $function$
declare
    v_event public.oria_commerce_events%rowtype;
    v_type public.oria_commerce_ticket_types%rowtype;
    v_order public.oria_commerce_ticket_orders%rowtype;
    v_role text;
    v_reserved bigint;
    v_customer_id uuid;
    v_is_mobile_money boolean;
begin
    select * into v_event from public.oria_commerce_events e
     where e.id=p_event_id for update;
    if not found then raise exception 'Commerce event not found' using errcode='P0002'; end if;

    select m.role into v_role from public.oria_commerce_members m
     where m.business_id=v_event.business_id and m.user_id=p_user_id and m.status='active'
     for update;
    if not found or v_role not in ('owner','admin','operator') then
        raise exception 'Commerce write membership required' using errcode='42501';
    end if;
    if v_event.status not in ('draft','published') then
        raise exception 'Event not available for sales' using errcode='55000';
    end if;

    select * into v_type from public.oria_commerce_ticket_types t
     where t.id=p_ticket_type_id and t.event_id=p_event_id
       and t.business_id=v_event.business_id and t.is_active=true
     for update;
    if not found then raise exception 'Ticket type not found' using errcode='P0002'; end if;

    v_is_mobile_money:=p_payment_method in ('airtel_money','moov_money');
    if p_quantity is null or p_quantity not between 1 and 8
       or p_buyer_name is null or char_length(btrim(p_buyer_name)) not between 1 and 160
       or p_buyer_phone is null or p_buyer_phone !~ '^[+][1-9][0-9]{7,14}$'
       or (p_buyer_email is not null and (
            char_length(btrim(p_buyer_email)) not between 5 and 320
            or btrim(p_buyer_email) !~ '^[^[:space:]@]+@[^[:space:]@]+\.[^[:space:]@]+$'
       ))
       or p_payment_method not in ('airtel_money','moov_money','cash','other')
       or (v_is_mobile_money and (
            p_payer_name is null or char_length(btrim(p_payer_name)) not between 2 and 160
            or p_payer_phone is null or p_payer_phone !~ '^[+][1-9][0-9]{7,14}$'
       ))
       or (p_payment_note is not null and char_length(p_payment_note)>1000)
       or p_access_token_sha256 is null or p_access_token_sha256 !~ '^[0-9a-f]{64}$' then
        raise exception 'Invalid manual order details' using errcode='22023';
    end if;

    select coalesce(sum(o.quantity),0) into v_reserved
      from public.oria_commerce_ticket_orders o
     where o.ticket_type_id=v_type.id
       and o.payment_status in ('pending_payment','payment_submitted','paid')
       and (o.payment_status='paid' or o.expires_at>now());
    if v_reserved+p_quantity>v_type.quantity_total then
        raise exception 'Not enough tickets available' using errcode='22023';
    end if;

    v_customer_id:=public.oria_commerce_customer_resolve_identity_internal_v1(
        v_event.business_id,null,'manual','phone',btrim(p_buyer_phone),btrim(p_buyer_name),p_user_id
    );

    insert into public.oria_commerce_ticket_orders (
        business_id,event_id,ticket_type_id,customer_id,reference,access_token_sha256,
        buyer_name,buyer_phone,buyer_email,quantity,unit_price,total_amount,currency,
        payment_method,payment_status,payer_name,payer_phone,payment_reference,payment_note,
        source,created_by_user_id,expires_at
    ) values (
        v_event.business_id,v_event.id,v_type.id,v_customer_id,
        'EVT-'||upper(substr(replace(gen_random_uuid()::text,'-',''),1,10)),
        p_access_token_sha256,
        btrim(p_buyer_name),btrim(p_buyer_phone),nullif(lower(btrim(p_buyer_email)),''),
        p_quantity,v_type.unit_price,v_type.unit_price*p_quantity,v_event.currency,
        p_payment_method,
        case when v_is_mobile_money then 'payment_submitted' else 'pending_payment' end,
        case when v_is_mobile_money then btrim(p_payer_name) else null end,
        case when v_is_mobile_money then btrim(p_payer_phone) else null end,
        null,nullif(btrim(coalesce(p_payment_note,'')),''),
        'manual',p_user_id,now()+interval '24 hours'
    ) returning * into v_order;

    return (to_jsonb(v_order)-ARRAY['access_token_sha256'])
        || jsonb_build_object(
            'ticket_type_name',v_type.name,
            'event_title',v_event.title,
            'event_slug',v_event.slug
        );
end;
$function$;

-- Preserve the organizer identity of a rejected payment so the universal
-- payment ledger can mark it as rejected without inventing an approver.
create or replace function public.oria_commerce_order_reject_payment_v1(
    p_user_id uuid,p_event_id uuid,p_order_id uuid,p_note text
) returns jsonb
language plpgsql security definer set search_path=pg_catalog,public
as $function$
declare
    v_event public.oria_commerce_events%rowtype;
    v_order public.oria_commerce_ticket_orders%rowtype;
    v_role text;
begin
    select * into v_event from public.oria_commerce_events e where e.id=p_event_id;
    if not found then raise exception 'Event not found' using errcode='P0002'; end if;
    select * into v_order from public.oria_commerce_ticket_orders o
     where o.id=p_order_id and o.event_id=p_event_id and o.business_id=v_event.business_id
     for update;
    if not found then raise exception 'Ticket order not found' using errcode='P0002'; end if;
    select m.role into v_role from public.oria_commerce_members m
     where m.business_id=v_order.business_id and m.user_id=p_user_id and m.status='active' for update;
    if not found or v_role not in ('owner','admin','operator') then
        raise exception 'Commerce write membership required' using errcode='42501';
    end if;
    if v_order.payment_status not in ('pending_payment','payment_submitted','rejected') then
        raise exception 'Order cannot be rejected in its current state' using errcode='55000';
    end if;
    if p_note is not null and char_length(p_note)>1000 then
        raise exception 'Invalid rejection note' using errcode='22023';
    end if;
    update public.oria_commerce_ticket_orders set
        payment_status='rejected',
        payment_note=coalesce(nullif(btrim(p_note),''),payment_note),
        payment_rejected_at=now(),
        payment_rejected_by_user_id=p_user_id,
        expires_at=now()+interval '24 hours',
        updated_at=now()
     where id=v_order.id returning * into v_order;
    return to_jsonb(v_order)-ARRAY['access_token_sha256'];
end;
$function$;

-- Full ticket-order refunds are represented by one confirmed refund movement in
-- the C14 payment ledger. Only the activity owner/admin can perform this action.
create or replace function public.oria_commerce_order_refund_v1(
    p_user_id uuid,p_event_id uuid,p_order_id uuid,p_reason text
) returns jsonb
language plpgsql security definer set search_path=pg_catalog,public
as $function$
declare
    v_event public.oria_commerce_events%rowtype;
    v_order public.oria_commerce_ticket_orders%rowtype;
    v_role text;
begin
    select * into v_event from public.oria_commerce_events e where e.id=p_event_id;
    if not found then raise exception 'Event not found' using errcode='P0002'; end if;
    select * into v_order from public.oria_commerce_ticket_orders o
     where o.id=p_order_id and o.event_id=p_event_id and o.business_id=v_event.business_id
     for update;
    if not found then raise exception 'Ticket order not found' using errcode='P0002'; end if;
    select m.role into v_role from public.oria_commerce_members m
     where m.business_id=v_order.business_id and m.user_id=p_user_id and m.status='active' for update;
    if not found or v_role not in ('owner','admin') then
        raise exception 'Commerce owner or admin required for ticket refund' using errcode='42501';
    end if;
    if v_order.payment_status<>'paid' then
        raise exception 'Only a paid ticket order can be refunded' using errcode='55000';
    end if;
    if exists (
        select 1 from public.oria_commerce_tickets t
         where t.order_id=v_order.id and t.status='checked_in'
    ) then
        raise exception 'Tickets already checked in cannot be refunded' using errcode='55000';
    end if;
    if p_reason is null or char_length(btrim(p_reason)) not between 1 and 1000 then
        raise exception 'A refund reason is required' using errcode='22023';
    end if;
    update public.oria_commerce_ticket_orders set
        payment_status='refunded',
        payment_note=btrim(p_reason),
        verified_by_user_id=p_user_id,
        updated_at=now()
     where id=v_order.id returning * into v_order;
    return to_jsonb(v_order)-ARRAY['access_token_sha256'];
end;
$function$;

-- Explicit email delivery claim prevents duplicate messages on repeated payment
-- validations. Failed sends can be retried; already-sent orders are idempotent.
create or replace function public.oria_commerce_ticket_email_delivery_claim_v1(
    p_user_id uuid,p_event_id uuid,p_order_id uuid
) returns jsonb
language plpgsql security definer set search_path=pg_catalog,public
as $function$
declare
    v_order public.oria_commerce_ticket_orders%rowtype;
    v_event public.oria_commerce_events%rowtype;
    v_role text;
    v_delivery public.oria_commerce_ticket_email_deliveries%rowtype;
begin
    select * into v_order from public.oria_commerce_ticket_orders o
     where o.id=p_order_id and o.event_id=p_event_id for update;
    if not found then raise exception 'Ticket order not found' using errcode='P0002'; end if;
    select m.role into v_role from public.oria_commerce_members m
     where m.business_id=v_order.business_id and m.user_id=p_user_id and m.status='active';
    if not found or v_role not in ('owner','admin','operator') then
        raise exception 'Commerce write membership required' using errcode='42501';
    end if;
    if v_order.payment_status<>'paid' then
        raise exception 'Ticket email can only be sent after payment confirmation' using errcode='55000';
    end if;
    if v_order.buyer_email is null or btrim(v_order.buyer_email)='' then
        return jsonb_build_object('status','no_recipient');
    end if;
    select * into v_event from public.oria_commerce_events e
     where e.id=v_order.event_id and e.business_id=v_order.business_id;
    if not found then raise exception 'Event not found' using errcode='P0002'; end if;

    insert into public.oria_commerce_ticket_email_deliveries (
        business_id,event_id,order_id,recipient_email,status,attempt_count
    ) values (
        v_order.business_id,v_order.event_id,v_order.id,lower(btrim(v_order.buyer_email)),'failed',0
    )
    on conflict (business_id,order_id) do nothing;

    select * into v_delivery from public.oria_commerce_ticket_email_deliveries d
     where d.business_id=v_order.business_id and d.order_id=v_order.id for update;
    if v_delivery.status='sent' then
        return jsonb_build_object('status','already_sent');
    end if;
    if v_delivery.status='sending' and v_delivery.updated_at>now()-interval '15 minutes' then
        return jsonb_build_object('status','already_sending');
    end if;

    update public.oria_commerce_ticket_email_deliveries set
        status='sending',attempt_count=least(attempt_count+1,1000),
        last_error=null,updated_at=now()
     where id=v_delivery.id returning * into v_delivery;

    return jsonb_build_object(
        'status','claimed',
        'recipient_email',v_delivery.recipient_email,
        'buyer_name',v_order.buyer_name,
        'order_reference',v_order.reference,
        'event_title',v_event.title,
        'event_venue',v_event.venue,
        'event_starts_at',v_event.starts_at,
        'currency',v_order.currency,
        'total_amount',v_order.total_amount,
        'operation_id',v_order.commerce_operation_id,
        'payment_id',v_order.commerce_payment_id,
        'business_id',v_order.business_id
    );
end;
$function$;

create or replace function public.oria_commerce_ticket_email_delivery_finish_v1(
    p_user_id uuid,p_event_id uuid,p_order_id uuid,p_success boolean,p_error text
) returns jsonb
language plpgsql security definer set search_path=pg_catalog,public
as $function$
declare
    v_order public.oria_commerce_ticket_orders%rowtype;
    v_role text;
    v_delivery public.oria_commerce_ticket_email_deliveries%rowtype;
begin
    select * into v_order from public.oria_commerce_ticket_orders o
     where o.id=p_order_id and o.event_id=p_event_id;
    if not found then raise exception 'Ticket order not found' using errcode='P0002'; end if;
    select m.role into v_role from public.oria_commerce_members m
     where m.business_id=v_order.business_id and m.user_id=p_user_id and m.status='active';
    if not found or v_role not in ('owner','admin','operator') then
        raise exception 'Commerce write membership required' using errcode='42501';
    end if;
    if p_error is not null and char_length(p_error)>1000 then
        raise exception 'Email delivery error detail too long' using errcode='22023';
    end if;
    update public.oria_commerce_ticket_email_deliveries set
        status=case when p_success then 'sent' else 'failed' end,
        sent_at=case when p_success then now() else null end,
        last_error=case when p_success then null else nullif(btrim(coalesce(p_error,'')),'') end,
        updated_at=now()
     where business_id=v_order.business_id and order_id=v_order.id
     returning * into v_delivery;
    if not found then raise exception 'Ticket email delivery claim not found' using errcode='P0002'; end if;
    return jsonb_build_object('status',v_delivery.status,'attempt_count',v_delivery.attempt_count);
end;
$function$;

create or replace function public.oria_commerce_document_email_delivery_claim_v1(
    p_user_id uuid,p_business_id uuid,p_document_id uuid,p_recipient_email text
) returns jsonb
language plpgsql security definer set search_path=pg_catalog,public
as $function$
declare
    v_role text;
    v_document public.oria_commerce_documents%rowtype;
    v_customer_email text;
    v_recipient text;
    v_delivery public.oria_commerce_document_email_deliveries%rowtype;
    v_payment public.oria_commerce_payments%rowtype;
begin
    select m.role into v_role from public.oria_commerce_members m
     where m.business_id=p_business_id and m.user_id=p_user_id and m.status='active'
     for update;
    if not found or v_role not in ('owner','admin','operator') then
        raise exception 'Commerce write membership required' using errcode='42501';
    end if;

    select * into v_document from public.oria_commerce_documents d
     where d.id=p_document_id and d.business_id=p_business_id
       and d.document_type='receipt' and d.status<>'revoked'
     for update;
    if not found then raise exception 'Commercial receipt not found' using errcode='P0002'; end if;

    if v_document.payment_id is null then
        raise exception 'A receipt must belong to a payment before email delivery' using errcode='55000';
    end if;
    select * into v_payment from public.oria_commerce_payments p
     where p.id=v_document.payment_id and p.business_id=p_business_id
       and p.direction='payment' and p.status='confirmed';
    if not found then
        raise exception 'Only confirmed payment receipts can be delivered' using errcode='55000';
    end if;

    select lower(btrim(i.value_normalized)) into v_customer_email
      from public.oria_commerce_customer_identities i
     where i.business_id=p_business_id and i.customer_id=v_document.customer_id
       and i.identity_type='email'
     order by i.is_primary desc,i.verified_at desc nulls last,i.updated_at desc
     limit 1;

    v_recipient:=lower(btrim(coalesce(nullif(btrim(p_recipient_email),''),v_customer_email,'')));
    if v_recipient='' then
        return jsonb_build_object('status','no_recipient');
    end if;
    if char_length(v_recipient)>320 or v_recipient !~ '^[^[:space:]@]+@[^[:space:]@]+\.[^[:space:]@]+$' then
        raise exception 'Invalid receipt recipient email' using errcode='22023';
    end if;

    insert into public.oria_commerce_document_email_deliveries (
        business_id,document_id,recipient_email,status,attempt_count
    ) values (
        p_business_id,p_document_id,v_recipient,'failed',0
    )
    on conflict (business_id,document_id) do nothing;

    select * into v_delivery from public.oria_commerce_document_email_deliveries d
     where d.business_id=p_business_id and d.document_id=p_document_id
     for update;
    if v_delivery.status='sent' then
        return jsonb_build_object('status','already_sent','recipient_email',v_delivery.recipient_email);
    end if;
    if v_delivery.status='sending' and v_delivery.updated_at>now()-interval '15 minutes' then
        return jsonb_build_object('status','already_sending');
    end if;

    update public.oria_commerce_document_email_deliveries set
        recipient_email=v_recipient,
        status='sending',
        attempt_count=least(attempt_count+1,1000),
        last_error=null,
        updated_at=now()
     where id=v_delivery.id returning * into v_delivery;

    return jsonb_build_object(
        'status','claimed',
        'recipient_email',v_recipient,
        'business_name',coalesce(v_document.snapshot#>>'{business,name}','ORIA Activité'),
        'customer_name',coalesce(v_document.snapshot#>>'{customer,display_name}','client'),
        'document_number',v_document.document_number,
        'document_title',v_document.title,
        'document_amount',v_document.amount,
        'currency',v_document.currency,
        'operation_reference',v_document.snapshot#>>'{operation,reference}',
        'operation_title',v_document.snapshot#>>'{operation,title}',
        'payment_method',v_document.snapshot#>>'{payment,payment_method}',
        'payment_reference',v_document.snapshot#>>'{payment,payment_reference}',
        'confirmed_at',v_document.snapshot#>>'{payment,confirmed_at}',
        'business_id',v_document.business_id,
        'document_id',v_document.id
    );
end;
$function$;

create or replace function public.oria_commerce_document_email_delivery_finish_v1(
    p_user_id uuid,p_business_id uuid,p_document_id uuid,p_success boolean,p_error text
) returns jsonb
language plpgsql security definer set search_path=pg_catalog,public
as $function$
declare
    v_role text;
    v_delivery public.oria_commerce_document_email_deliveries%rowtype;
begin
    select m.role into v_role from public.oria_commerce_members m
     where m.business_id=p_business_id and m.user_id=p_user_id and m.status='active';
    if not found or v_role not in ('owner','admin','operator') then
        raise exception 'Commerce write membership required' using errcode='42501';
    end if;
    if p_error is not null and char_length(p_error)>1000 then
        raise exception 'Email delivery error detail too long' using errcode='22023';
    end if;
    update public.oria_commerce_document_email_deliveries set
        status=case when p_success then 'sent' else 'failed' end,
        sent_at=case when p_success then now() else null end,
        last_error=case when p_success then null else nullif(btrim(coalesce(p_error,'')),'') end,
        updated_at=now()
     where business_id=p_business_id and document_id=p_document_id
     returning * into v_delivery;
    if not found then raise exception 'Receipt email delivery claim not found' using errcode='P0002'; end if;
    return jsonb_build_object('status',v_delivery.status,'attempt_count',v_delivery.attempt_count);
end;
$function$;

revoke all on function public.oria_commerce_document_email_delivery_claim_v1(uuid,uuid,uuid,text)
    from public,anon,authenticated;
revoke all on function public.oria_commerce_document_email_delivery_finish_v1(uuid,uuid,uuid,boolean,text)
    from public,anon,authenticated;
grant execute on function public.oria_commerce_document_email_delivery_claim_v1(uuid,uuid,uuid,text)
    to service_role;
grant execute on function public.oria_commerce_document_email_delivery_finish_v1(uuid,uuid,uuid,boolean,text)
    to service_role;

revoke all on function public.oria_commerce_ticket_order_commerce_sync_apply_v1(uuid)
    from public,anon,authenticated;
revoke all on function public.oria_commerce_ticket_order_commerce_sync_trigger_v1()
    from public,anon,authenticated,service_role;
revoke all on function public.oria_commerce_order_create_manual_v3(uuid,uuid,uuid,integer,text,text,text,text,text,text,text,text)
    from public,anon,authenticated;
revoke all on function public.oria_commerce_order_reject_payment_v1(uuid,uuid,uuid,text)
    from public,anon,authenticated;
revoke all on function public.oria_commerce_order_refund_v1(uuid,uuid,uuid,text)
    from public,anon,authenticated;
revoke all on function public.oria_commerce_ticket_email_delivery_claim_v1(uuid,uuid,uuid)
    from public,anon,authenticated;
revoke all on function public.oria_commerce_ticket_email_delivery_finish_v1(uuid,uuid,uuid,boolean,text)
    from public,anon,authenticated;

grant execute on function public.oria_commerce_order_create_manual_v3(uuid,uuid,uuid,integer,text,text,text,text,text,text,text,text)
    to service_role;
grant execute on function public.oria_commerce_order_reject_payment_v1(uuid,uuid,uuid,text)
    to service_role;
grant execute on function public.oria_commerce_order_refund_v1(uuid,uuid,uuid,text)
    to service_role;
grant execute on function public.oria_commerce_ticket_email_delivery_claim_v1(uuid,uuid,uuid)
    to service_role;
grant execute on function public.oria_commerce_ticket_email_delivery_finish_v1(uuid,uuid,uuid,boolean,text)
    to service_role;

commit;
