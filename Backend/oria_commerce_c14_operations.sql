-- ORIA Activite C14 : operations commerciales, paiements et documents de reglement.
-- Migration additive. A appliquer manuellement apres C1-C13 et phases 6-7.
-- Les operations sont independantes d'ORIA Assistant. Les paiements confirmes
-- seuls alimentent les encaissements et declenchent un recu commercial PDF.

begin;

create table if not exists public.oria_commerce_operations (
    id uuid primary key default gen_random_uuid(),
    business_id uuid not null references public.oria_commerce_businesses(id) on delete restrict,
    customer_id uuid not null,
    reference text not null,
    operation_type text not null check (operation_type in ('sale','rental','service','reservation','ticketing','other')),
    title text not null,
    description text,
    status text not null default 'confirmed'
        check (status in ('draft','confirmed','in_progress','completed','cancelled')),
    source text not null default 'manual' check (source in ('manual','assistant','ticketing')),
    source_reference text,
    currency text not null,
    total_amount bigint not null default 0 check (total_amount >= 0),
    occurred_at timestamptz not null default now(),
    due_at timestamptz,
    completed_at timestamptz,
    cancelled_at timestamptz,
    metadata jsonb not null default '{}'::jsonb check (jsonb_typeof(metadata) = 'object'),
    created_by_user_id uuid not null references auth.users(id) on delete restrict,
    updated_by_user_id uuid not null references auth.users(id) on delete restrict,
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now(),
    constraint oria_commerce_operations_customer_fk
        foreign key (customer_id, business_id)
        references public.oria_commerce_customers(id, business_id) on delete restrict,
    constraint oria_commerce_operations_id_business_unique unique (id, business_id),
    constraint oria_commerce_operations_reference_unique unique (business_id, reference),
    constraint oria_commerce_operations_reference_valid check (reference ~ '^OP-[A-Z0-9-]{6,32}$'),
    constraint oria_commerce_operations_title_valid check (char_length(btrim(title)) between 1 and 180),
    constraint oria_commerce_operations_description_valid check (description is null or char_length(description) <= 5000),
    constraint oria_commerce_operations_currency_valid check (currency ~ '^[A-Z]{3}$'),
    constraint oria_commerce_operations_source_reference_valid check (
        source_reference is null or char_length(btrim(source_reference)) between 1 and 180
    ),
    constraint oria_commerce_operations_dates_valid check (
        (status <> 'completed' or completed_at is not null)
        and (status <> 'cancelled' or cancelled_at is not null)
    )
);

create unique index if not exists oria_commerce_operations_source_uidx
    on public.oria_commerce_operations (business_id, source, source_reference)
    where source_reference is not null;
create index if not exists oria_commerce_operations_business_created_idx
    on public.oria_commerce_operations (business_id, created_at desc);
create index if not exists oria_commerce_operations_business_status_idx
    on public.oria_commerce_operations (business_id, status, occurred_at desc);
create index if not exists oria_commerce_operations_customer_idx
    on public.oria_commerce_operations (business_id, customer_id, occurred_at desc);

create table if not exists public.oria_commerce_operation_items (
    id uuid primary key default gen_random_uuid(),
    business_id uuid not null,
    operation_id uuid not null,
    catalog_item_id uuid,
    item_type text not null check (item_type in ('product','service','rental','ticket','other')),
    item_name text not null,
    description text,
    quantity numeric(12,3) not null check (quantity > 0),
    unit_price bigint not null check (unit_price >= 0),
    line_total bigint not null check (line_total >= 0),
    attributes jsonb not null default '{}'::jsonb check (jsonb_typeof(attributes) = 'object'),
    sort_order integer not null default 0,
    created_at timestamptz not null default now(),
    constraint oria_commerce_operation_items_operation_fk
        foreign key (operation_id, business_id)
        references public.oria_commerce_operations(id, business_id) on delete restrict,
    constraint oria_commerce_operation_items_catalog_fk
        foreign key (catalog_item_id, business_id)
        references public.oria_commerce_catalog_items(id, business_id) on delete restrict,
    constraint oria_commerce_operation_items_name_valid check (char_length(btrim(item_name)) between 1 and 180),
    constraint oria_commerce_operation_items_description_valid check (description is null or char_length(description) <= 2000)
);

create index if not exists oria_commerce_operation_items_operation_idx
    on public.oria_commerce_operation_items (business_id, operation_id, sort_order, created_at);

create table if not exists public.oria_commerce_payments (
    id uuid primary key default gen_random_uuid(),
    business_id uuid not null,
    operation_id uuid not null,
    customer_id uuid not null,
    parent_payment_id uuid,
    direction text not null default 'payment' check (direction in ('payment','refund')),
    amount bigint not null check (amount > 0),
    currency text not null,
    payment_method text not null
        check (payment_method in ('airtel_money','moov_money','cash','bank_transfer','card','cheque','other')),
    status text not null default 'pending'
        check (status in ('pending','submitted','confirmed','rejected','cancelled')),
    payment_reference text,
    note text,
    source text not null default 'manual' check (source in ('manual','assistant','ticketing')),
    source_reference text,
    submitted_at timestamptz,
    confirmed_at timestamptz,
    confirmed_by_user_id uuid references auth.users(id) on delete restrict,
    rejected_at timestamptz,
    rejected_by_user_id uuid references auth.users(id) on delete restrict,
    rejection_reason text,
    created_by_user_id uuid not null references auth.users(id) on delete restrict,
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now(),
    constraint oria_commerce_payments_operation_fk
        foreign key (operation_id, business_id)
        references public.oria_commerce_operations(id, business_id) on delete restrict,
    constraint oria_commerce_payments_customer_fk
        foreign key (customer_id, business_id)
        references public.oria_commerce_customers(id, business_id) on delete restrict,
    constraint oria_commerce_payments_parent_fk
        foreign key (parent_payment_id, business_id)
        references public.oria_commerce_payments(id, business_id) on delete restrict,
    constraint oria_commerce_payments_id_business_unique unique (id, business_id),
    constraint oria_commerce_payments_direction_consistent check (
        (direction = 'payment' and parent_payment_id is null)
        or (direction = 'refund' and parent_payment_id is not null)
    ),
    constraint oria_commerce_payments_currency_valid check (currency ~ '^[A-Z]{3}$'),
    constraint oria_commerce_payments_reference_valid check (
        payment_reference is null or char_length(btrim(payment_reference)) between 1 and 120
    ),
    constraint oria_commerce_payments_note_valid check (note is null or char_length(note) <= 2000),
    constraint oria_commerce_payments_rejection_valid check (
        rejection_reason is null or char_length(rejection_reason) <= 1000
    ),
    constraint oria_commerce_payments_confirmation_consistent check (
        (status = 'confirmed' and confirmed_at is not null and confirmed_by_user_id is not null)
        or (status <> 'confirmed' and confirmed_at is null and confirmed_by_user_id is null)
    ),
    constraint oria_commerce_payments_rejection_consistent check (
        (status = 'rejected' and rejected_at is not null and rejected_by_user_id is not null)
        or (status <> 'rejected' and rejected_at is null and rejected_by_user_id is null)
    )
);

create unique index if not exists oria_commerce_payments_source_uidx
    on public.oria_commerce_payments (business_id, source, source_reference)
    where source_reference is not null;
create index if not exists oria_commerce_payments_operation_idx
    on public.oria_commerce_payments (business_id, operation_id, created_at desc);
create index if not exists oria_commerce_payments_review_idx
    on public.oria_commerce_payments (business_id, status, created_at desc);
create index if not exists oria_commerce_payments_parent_idx
    on public.oria_commerce_payments (business_id, parent_payment_id)
    where parent_payment_id is not null;

create table if not exists public.oria_commerce_document_counters (
    business_id uuid not null references public.oria_commerce_businesses(id) on delete restrict,
    document_type text not null check (document_type in ('receipt','quote','other')),
    last_value bigint not null default 0 check (last_value >= 0),
    updated_at timestamptz not null default now(),
    primary key (business_id, document_type)
);

create table if not exists public.oria_commerce_documents (
    id uuid primary key default gen_random_uuid(),
    business_id uuid not null,
    operation_id uuid not null,
    payment_id uuid,
    customer_id uuid not null,
    document_type text not null check (document_type in ('receipt','quote','other')),
    document_number text not null,
    title text not null,
    status text not null default 'pending' check (status in ('pending','ready','failed','revoked')),
    currency text not null,
    amount bigint not null check (amount >= 0),
    storage_path text not null unique,
    access_token_sha256 text unique,
    snapshot jsonb not null default '{}'::jsonb check (jsonb_typeof(snapshot) = 'object'),
    created_by_user_id uuid not null references auth.users(id) on delete restrict,
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now(),
    constraint oria_commerce_documents_operation_fk
        foreign key (operation_id, business_id)
        references public.oria_commerce_operations(id, business_id) on delete restrict,
    constraint oria_commerce_documents_payment_fk
        foreign key (payment_id, business_id)
        references public.oria_commerce_payments(id, business_id) on delete restrict,
    constraint oria_commerce_documents_customer_fk
        foreign key (customer_id, business_id)
        references public.oria_commerce_customers(id, business_id) on delete restrict,
    constraint oria_commerce_documents_id_business_unique unique (id, business_id),
    constraint oria_commerce_documents_number_unique unique (business_id, document_number),
    constraint oria_commerce_documents_number_valid check (document_number ~ '^(REC|DEV|DOC)-[0-9]{6}-[0-9]{6}$'),
    constraint oria_commerce_documents_title_valid check (char_length(btrim(title)) between 1 and 180),
    constraint oria_commerce_documents_currency_valid check (currency ~ '^[A-Z]{3}$'),
    constraint oria_commerce_documents_token_valid check (
        access_token_sha256 is null or access_token_sha256 ~ '^[0-9a-f]{64}$'
    ),
    constraint oria_commerce_documents_storage_path_valid check (
        storage_path ~ '^[0-9a-f-]{36}/[0-9a-f-]{36}/[0-9a-f-]{36}[.]pdf$'
    )
);

create unique index if not exists oria_commerce_documents_one_receipt_per_payment_idx
    on public.oria_commerce_documents (payment_id)
    where document_type = 'receipt' and payment_id is not null;
create index if not exists oria_commerce_documents_operation_idx
    on public.oria_commerce_documents (business_id, operation_id, created_at desc);
create index if not exists oria_commerce_documents_customer_idx
    on public.oria_commerce_documents (business_id, customer_id, created_at desc);

alter table public.oria_commerce_operations enable row level security;
alter table public.oria_commerce_operation_items enable row level security;
alter table public.oria_commerce_payments enable row level security;
alter table public.oria_commerce_document_counters enable row level security;
alter table public.oria_commerce_documents enable row level security;

revoke all on table public.oria_commerce_operations from public, anon, authenticated, service_role;
revoke all on table public.oria_commerce_operation_items from public, anon, authenticated, service_role;
revoke all on table public.oria_commerce_payments from public, anon, authenticated, service_role;
revoke all on table public.oria_commerce_document_counters from public, anon, authenticated, service_role;
revoke all on table public.oria_commerce_documents from public, anon, authenticated, service_role;

insert into storage.buckets (id, name, public, file_size_limit, allowed_mime_types)
values ('oria-commerce-documents','oria-commerce-documents',false,15728640,array['application/pdf']::text[])
on conflict (id) do update set
    public = false,
    file_size_limit = 15728640,
    allowed_mime_types = array['application/pdf']::text[];

-- Recalculate a total from immutable line snapshots, never from browser-supplied totals.
create or replace function public.oria_commerce_operation_items_total_sync_v1()
returns trigger language plpgsql security definer set search_path = pg_catalog, public
as $function$
declare
    v_business_id uuid;
    v_operation_id uuid;
begin
    if TG_OP = 'DELETE' then
        v_business_id := old.business_id;
        v_operation_id := old.operation_id;
    else
        v_business_id := new.business_id;
        v_operation_id := new.operation_id;
    end if;
    update public.oria_commerce_operations o
       set total_amount = coalesce((
               select sum(i.line_total)::bigint
                 from public.oria_commerce_operation_items i
                where i.business_id = v_business_id and i.operation_id = v_operation_id
           ), 0),
           updated_at = now()
     where o.id = v_operation_id and o.business_id = v_business_id;
    if TG_OP = 'DELETE' then
        return old;
    end if;
    return new;
end;
$function$;

drop trigger if exists oria_commerce_operation_items_total_sync on public.oria_commerce_operation_items;
create trigger oria_commerce_operation_items_total_sync
after insert or update or delete on public.oria_commerce_operation_items
for each row execute function public.oria_commerce_operation_items_total_sync_v1();

create or replace function public.oria_commerce_operation_create_v1(
    p_user_id uuid,
    p_business_id uuid,
    p_customer_id uuid,
    p_operation_type text,
    p_title text,
    p_description text,
    p_currency text,
    p_occurred_at timestamptz,
    p_due_at timestamptz,
    p_status text,
    p_source text,
    p_source_reference text,
    p_metadata jsonb,
    p_items jsonb
) returns jsonb language plpgsql security definer set search_path = pg_catalog, public
as $function$
declare
    v_role text;
    v_business public.oria_commerce_businesses%rowtype;
    v_customer public.oria_commerce_customers%rowtype;
    v_operation public.oria_commerce_operations%rowtype;
    v_existing public.oria_commerce_operations%rowtype;
    v_item jsonb;
    v_item_type text;
    v_item_name text;
    v_catalog_id uuid;
    v_quantity numeric(12,3);
    v_unit_price bigint;
    v_line_total bigint;
    v_sort integer := 0;
    v_currency text;
begin
    select * into v_business from public.oria_commerce_businesses b
     where b.id = p_business_id for update;
    if not found then raise exception 'Commerce activity not found' using errcode = 'P0002'; end if;
    if v_business.archived_at is not null then
        raise exception 'Archived activity is read only' using errcode = '55000';
    end if;
    select m.role into v_role from public.oria_commerce_members m
     where m.business_id = p_business_id and m.user_id = p_user_id and m.status = 'active' for update;
    if not found or v_role not in ('owner','admin','operator') then
        raise exception 'Commerce write membership required' using errcode = '42501';
    end if;
    select * into v_customer from public.oria_commerce_customers c
     where c.id = p_customer_id and c.business_id = p_business_id and c.status <> 'archived' for update;
    if not found then raise exception 'Commerce customer not found' using errcode = 'P0002'; end if;

    v_currency := upper(btrim(coalesce(p_currency, v_business.currency)));
    if v_currency !~ '^[A-Z]{3}$'
       or p_operation_type not in ('sale','rental','service','reservation','ticketing','other')
       or p_status not in ('draft','confirmed','in_progress','completed','cancelled')
       or p_source not in ('manual','assistant','ticketing')
       or p_title is null or char_length(btrim(p_title)) not between 1 and 180
       or (p_description is not null and char_length(p_description) > 5000)
       or (p_source_reference is not null and char_length(btrim(p_source_reference)) not between 1 and 180)
       or p_metadata is not null and jsonb_typeof(p_metadata) <> 'object'
       or p_items is null or jsonb_typeof(p_items) <> 'array'
       or jsonb_array_length(p_items) not between 1 and 50 then
        raise exception 'Invalid operation details' using errcode = '22023';
    end if;

    if p_source_reference is not null then
        select * into v_existing from public.oria_commerce_operations o
         where o.business_id = p_business_id and o.source = p_source
           and o.source_reference = btrim(p_source_reference) for update;
        if found then
            return to_jsonb(v_existing) || jsonb_build_object(
                'items', coalesce((select jsonb_agg(to_jsonb(i) order by i.sort_order) from public.oria_commerce_operation_items i where i.operation_id = v_existing.id), '[]'::jsonb),
                'idempotent_replay', true
            );
        end if;
    end if;

    insert into public.oria_commerce_operations (
        business_id,customer_id,reference,operation_type,title,description,status,
        source,source_reference,currency,total_amount,occurred_at,due_at,
        completed_at,cancelled_at,metadata,created_by_user_id,updated_by_user_id
    ) values (
        p_business_id,p_customer_id,
        'OP-' || to_char(now(),'YYMM') || '-' || upper(substr(replace(gen_random_uuid()::text,'-',''),1,8)),
        p_operation_type,btrim(p_title),nullif(btrim(p_description),''),p_status,
        p_source,nullif(btrim(p_source_reference),''),v_currency,0,
        coalesce(p_occurred_at,now()),p_due_at,
        case when p_status = 'completed' then now() else null end,
        case when p_status = 'cancelled' then now() else null end,
        coalesce(p_metadata,'{}'::jsonb),p_user_id,p_user_id
    ) returning * into v_operation;

    for v_item in select value from jsonb_array_elements(p_items)
    loop
        v_sort := v_sort + 1;
        if jsonb_typeof(v_item) <> 'object' then
            raise exception 'Invalid operation line item' using errcode = '22023';
        end if;
        v_item_type := coalesce(v_item->>'item_type','other');
        v_item_name := btrim(coalesce(v_item->>'name',''));
        v_quantity := coalesce(nullif(v_item->>'quantity','')::numeric,1);
        v_unit_price := coalesce(nullif(v_item->>'unit_price','')::bigint,0);
        v_catalog_id := nullif(v_item->>'catalog_item_id','')::uuid;
        if v_item_type not in ('product','service','rental','ticket','other')
           or char_length(v_item_name) not between 1 and 180
           or v_quantity <= 0 or v_quantity > 1000000
           or v_unit_price < 0
           or (v_item->'attributes' is not null and jsonb_typeof(v_item->'attributes') <> 'object') then
            raise exception 'Invalid operation line item' using errcode = '22023';
        end if;
        if v_catalog_id is not null and not exists (
            select 1 from public.oria_commerce_catalog_items ci
             where ci.id = v_catalog_id and ci.business_id = p_business_id
               and ci.archived_at is null
        ) then
            raise exception 'Catalog item not found in this activity' using errcode = 'P0002';
        end if;
        v_line_total := round(v_quantity * v_unit_price)::bigint;
        insert into public.oria_commerce_operation_items (
            business_id,operation_id,catalog_item_id,item_type,item_name,description,
            quantity,unit_price,line_total,attributes,sort_order
        ) values (
            p_business_id,v_operation.id,v_catalog_id,v_item_type,v_item_name,
            nullif(btrim(v_item->>'description'),''),v_quantity,v_unit_price,v_line_total,
            coalesce(v_item->'attributes','{}'::jsonb),v_sort
        );
    end loop;

    if p_status <> 'draft' and v_customer.status = 'lead' then
        update public.oria_commerce_customers set status = 'customer', updated_at = now()
         where id = v_customer.id and business_id = p_business_id;
    end if;
    insert into public.oria_commerce_customer_activities (
        business_id,customer_id,activity_type,direction,subject,content,occurred_at,created_by_user_id
    ) values (
        p_business_id,p_customer_id,'system','internal',
        'Opération commerciale créée',
        'Référence ' || v_operation.reference || ' — ' || btrim(p_title),
        coalesce(p_occurred_at,now()),p_user_id
    );

    select * into v_operation from public.oria_commerce_operations o
     where o.id = v_operation.id and o.business_id = p_business_id;
    return to_jsonb(v_operation) || jsonb_build_object(
        'items',coalesce((select jsonb_agg(to_jsonb(i) order by i.sort_order) from public.oria_commerce_operation_items i where i.operation_id = v_operation.id),'[]'::jsonb),
        'amount_paid',0,'balance_due',v_operation.total_amount,'payment_status','unpaid'
    );
end;
$function$;

create or replace function public.oria_commerce_operation_list_v1(
    p_user_id uuid,p_business_id uuid,p_status text,p_customer_id uuid,p_limit integer,p_offset integer
) returns jsonb language plpgsql security definer set search_path = pg_catalog, public
as $function$
declare v_result jsonb; v_role text;
begin
    select m.role into v_role from public.oria_commerce_members m
     where m.business_id = p_business_id and m.user_id = p_user_id and m.status = 'active';
    if not found then raise exception 'Commerce membership required' using errcode = '42501'; end if;
    if p_limit is null or p_limit not between 1 and 100 or p_offset is null or p_offset < 0 then
        raise exception 'Invalid pagination' using errcode = '22023';
    end if;
    if p_status is not null and p_status not in ('draft','confirmed','in_progress','completed','cancelled') then
        raise exception 'Invalid operation status' using errcode = '22023';
    end if;
    select coalesce(jsonb_agg(to_jsonb(q) order by q.created_at desc),'[]'::jsonb) into v_result
    from (
        select o.*,
            coalesce(pay.amount_paid,0)::bigint as amount_paid,
            greatest(o.total_amount - coalesce(pay.amount_paid,0),0)::bigint as balance_due,
            case
                when o.status = 'cancelled' then 'cancelled'
                when coalesce(pay.amount_refunded,0) > 0 and coalesce(pay.amount_paid,0) = 0 then 'refunded'
                when coalesce(pay.amount_paid,0) = 0 then 'unpaid'
                when coalesce(pay.amount_paid,0) >= o.total_amount then 'paid'
                else 'partially_paid'
            end as payment_status
        from public.oria_commerce_operations o
        left join lateral (
            select
                coalesce(sum(case when p.direction='payment' and p.status='confirmed' then p.amount
                                  when p.direction='refund' and p.status='confirmed' then -p.amount else 0 end),0)::bigint as amount_paid,
                coalesce(sum(case when p.direction='refund' and p.status='confirmed' then p.amount else 0 end),0)::bigint as amount_refunded
            from public.oria_commerce_payments p
            where p.business_id=o.business_id and p.operation_id=o.id
        ) pay on true
        where o.business_id=p_business_id
          and (p_status is null or o.status=p_status)
          and (p_customer_id is null or o.customer_id=p_customer_id)
        order by o.created_at desc
        limit p_limit offset p_offset
    ) q;
    return v_result;
end;
$function$;

create or replace function public.oria_commerce_operation_get_v1(
    p_user_id uuid,p_business_id uuid,p_operation_id uuid
) returns jsonb language plpgsql security definer set search_path = pg_catalog, public
as $function$
declare v_operation public.oria_commerce_operations%rowtype; v_role text;
begin
    select m.role into v_role from public.oria_commerce_members m
     where m.business_id=p_business_id and m.user_id=p_user_id and m.status='active';
    if not found then raise exception 'Commerce membership required' using errcode='42501'; end if;
    select * into v_operation from public.oria_commerce_operations o
     where o.id=p_operation_id and o.business_id=p_business_id;
    if not found then raise exception 'Commerce operation not found' using errcode='P0002'; end if;
    return to_jsonb(v_operation) || jsonb_build_object(
        'customer',(select jsonb_build_object('id',c.id,'display_name',c.display_name,'company_name',c.company_name)
                      from public.oria_commerce_customers c where c.id=v_operation.customer_id and c.business_id=p_business_id),
        'items',coalesce((select jsonb_agg(to_jsonb(i) order by i.sort_order,i.created_at) from public.oria_commerce_operation_items i where i.operation_id=v_operation.id and i.business_id=p_business_id),'[]'::jsonb),
        'payments',coalesce((select jsonb_agg(to_jsonb(p) order by p.created_at desc) from public.oria_commerce_payments p where p.operation_id=v_operation.id and p.business_id=p_business_id),'[]'::jsonb),
        'documents',coalesce((select jsonb_agg(to_jsonb(d)-'access_token_sha256'-'storage_path' order by d.created_at desc) from public.oria_commerce_documents d where d.operation_id=v_operation.id and d.business_id=p_business_id),'[]'::jsonb),
        'amount_paid',coalesce((select sum(case when p.direction='payment' and p.status='confirmed' then p.amount when p.direction='refund' and p.status='confirmed' then -p.amount else 0 end) from public.oria_commerce_payments p where p.operation_id=v_operation.id and p.business_id=p_business_id),0)::bigint,
        'balance_due',greatest(v_operation.total_amount-coalesce((select sum(case when p.direction='payment' and p.status='confirmed' then p.amount when p.direction='refund' and p.status='confirmed' then -p.amount else 0 end) from public.oria_commerce_payments p where p.operation_id=v_operation.id and p.business_id=p_business_id),0),0)::bigint
    );
end;
$function$;

create or replace function public.oria_commerce_operation_status_update_v1(
    p_user_id uuid,p_business_id uuid,p_operation_id uuid,p_status text
) returns jsonb language plpgsql security definer set search_path = pg_catalog, public
as $function$
declare
    v_operation public.oria_commerce_operations%rowtype;
    v_business public.oria_commerce_businesses%rowtype;
    v_role text;
begin
    select * into v_business from public.oria_commerce_businesses b
     where b.id=p_business_id for update;
    if not found then raise exception 'Commerce activity not found' using errcode='P0002'; end if;
    if v_business.archived_at is not null then
        raise exception 'Archived activity is read only' using errcode='55000';
    end if;
    select m.role into v_role from public.oria_commerce_members m
     where m.business_id=p_business_id and m.user_id=p_user_id and m.status='active' for update;
    if not found or v_role not in ('owner','admin','operator') then
        raise exception 'Commerce write membership required' using errcode='42501';
    end if;
    if p_status not in ('draft','confirmed','in_progress','completed','cancelled') then
        raise exception 'Invalid operation status' using errcode='22023';
    end if;
    select * into v_operation from public.oria_commerce_operations o
     where o.id=p_operation_id and o.business_id=p_business_id for update;
    if not found then raise exception 'Commerce operation not found' using errcode='P0002'; end if;
    if v_operation.status='cancelled' and p_status<>'cancelled' then
        raise exception 'Cancelled operation cannot be reopened' using errcode='55000';
    end if;
    update public.oria_commerce_operations set status=p_status,
        completed_at=case when p_status='completed' then coalesce(completed_at,now()) else null end,
        cancelled_at=case when p_status='cancelled' then coalesce(cancelled_at,now()) else null end,
        updated_by_user_id=p_user_id,updated_at=now()
     where id=v_operation.id returning * into v_operation;
    return to_jsonb(v_operation);
end;
$function$;

create or replace function public.oria_commerce_payment_create_v1(
    p_user_id uuid,p_business_id uuid,p_operation_id uuid,p_direction text,p_amount bigint,
    p_payment_method text,p_status text,p_payment_reference text,p_note text,
    p_parent_payment_id uuid,p_source text,p_source_reference text
) returns jsonb language plpgsql security definer set search_path = pg_catalog, public
as $function$
declare
    v_role text; v_operation public.oria_commerce_operations%rowtype;
    v_business public.oria_commerce_businesses%rowtype;
    v_parent public.oria_commerce_payments%rowtype;
    v_payment public.oria_commerce_payments%rowtype;
    v_customer_id uuid; v_currency text; v_paid bigint; v_reserved bigint; v_refunded bigint;
begin
    select * into v_business from public.oria_commerce_businesses b
     where b.id=p_business_id for update;
    if not found then raise exception 'Commerce activity not found' using errcode='P0002'; end if;
    if v_business.archived_at is not null then
        raise exception 'Archived activity is read only' using errcode='55000';
    end if;
    select m.role into v_role from public.oria_commerce_members m
     where m.business_id=p_business_id and m.user_id=p_user_id and m.status='active' for update;
    if not found or v_role not in ('owner','admin','operator') then
        raise exception 'Commerce write membership required' using errcode='42501';
    end if;
    select * into v_operation from public.oria_commerce_operations o
     where o.id=p_operation_id and o.business_id=p_business_id for update;
    if not found then raise exception 'Commerce operation not found' using errcode='P0002'; end if;
    if v_operation.status='cancelled' then raise exception 'Cancelled operation cannot receive payments' using errcode='55000'; end if;
    if p_direction not in ('payment','refund') or p_amount is null or p_amount<=0
       or p_payment_method not in ('airtel_money','moov_money','cash','bank_transfer','card','cheque','other')
       or p_status not in ('pending','submitted')
       or p_source not in ('manual','assistant','ticketing')
       or (p_payment_reference is not null and char_length(btrim(p_payment_reference)) not between 1 and 120)
       or (p_note is not null and char_length(p_note)>2000)
       or (p_source_reference is not null and char_length(btrim(p_source_reference)) not between 1 and 180) then
        raise exception 'Invalid payment details' using errcode='22023';
    end if;
    v_customer_id:=v_operation.customer_id;
    v_currency:=v_operation.currency;
    if p_direction='payment' then
        if p_parent_payment_id is not null then raise exception 'Payment cannot have a parent payment' using errcode='22023'; end if;
        select coalesce(sum(case when p.direction='payment' and p.status='confirmed' then p.amount
                                  when p.direction='refund' and p.status='confirmed' then -p.amount else 0 end),0)::bigint
          into v_paid from public.oria_commerce_payments p
         where p.business_id=p_business_id and p.operation_id=p_operation_id;
        select coalesce(sum(p.amount),0)::bigint into v_reserved
          from public.oria_commerce_payments p
         where p.business_id=p_business_id and p.operation_id=p_operation_id
           and p.direction='payment' and p.status in ('pending','submitted');
        if p_amount > greatest(v_operation.total_amount-v_paid-v_reserved,0) then
            raise exception 'Payment exceeds the remaining balance' using errcode='22023';
        end if;
    else
        if v_role not in ('owner','admin') then
            raise exception 'Only an owner or admin can register a refund' using errcode='42501';
        end if;
        select * into v_parent from public.oria_commerce_payments p
         where p.id=p_parent_payment_id and p.business_id=p_business_id
           and p.operation_id=p_operation_id and p.direction='payment' and p.status='confirmed'
         for update;
        if not found then raise exception 'Original confirmed payment not found' using errcode='P0002'; end if;
        select coalesce(sum(p.amount),0)::bigint into v_refunded
          from public.oria_commerce_payments p
         where p.parent_payment_id=v_parent.id and p.business_id=p_business_id
           and p.direction='refund' and p.status in ('confirmed','pending','submitted');
        if p_amount > v_parent.amount-v_refunded then
            raise exception 'Refund exceeds the refundable amount' using errcode='22023';
        end if;
    end if;
    insert into public.oria_commerce_payments (
        business_id,operation_id,customer_id,parent_payment_id,direction,amount,currency,
        payment_method,status,payment_reference,note,source,source_reference,submitted_at,
        created_by_user_id
    ) values (
        p_business_id,p_operation_id,v_customer_id,p_parent_payment_id,p_direction,p_amount,v_currency,
        p_payment_method,p_status,nullif(btrim(p_payment_reference),''),nullif(btrim(p_note),''),
        p_source,nullif(btrim(p_source_reference),''),case when p_status='submitted' then now() else null end,
        p_user_id
    ) returning * into v_payment;
    return to_jsonb(v_payment);
end;
$function$;

create or replace function public.oria_commerce_payment_confirm_v1(
    p_user_id uuid,p_business_id uuid,p_payment_id uuid,p_payment_reference text,
    p_note text,p_access_token_sha256 text
) returns jsonb language plpgsql security definer set search_path = pg_catalog, public
as $function$
declare
    v_role text; v_payment public.oria_commerce_payments%rowtype;
    v_business public.oria_commerce_businesses%rowtype;
    v_operation public.oria_commerce_operations%rowtype; v_original public.oria_commerce_payments%rowtype;
    v_net_paid bigint; v_refunded bigint; v_counter bigint; v_doc public.oria_commerce_documents%rowtype;
    v_snapshot jsonb; v_receipt_number text;
begin
    select * into v_business from public.oria_commerce_businesses b
     where b.id=p_business_id for update;
    if not found then raise exception 'Commerce activity not found' using errcode='P0002'; end if;
    if v_business.archived_at is not null then
        raise exception 'Archived activity is read only' using errcode='55000';
    end if;
    select m.role into v_role from public.oria_commerce_members m
     where m.business_id=p_business_id and m.user_id=p_user_id and m.status='active' for update;
    if not found or v_role not in ('owner','admin','operator') then
        raise exception 'Commerce write membership required' using errcode='42501';
    end if;
    select * into v_payment from public.oria_commerce_payments p
     where p.id=p_payment_id and p.business_id=p_business_id for update;
    if not found then raise exception 'Commerce payment not found' using errcode='P0002'; end if;
    select * into v_operation from public.oria_commerce_operations o
     where o.id=v_payment.operation_id and o.business_id=p_business_id for update;
    if not found then raise exception 'Commerce operation not found' using errcode='P0002'; end if;
    if v_payment.direction='refund' and v_role not in ('owner','admin') then
        raise exception 'Only an owner or admin can confirm a refund' using errcode='42501';
    end if;
    if v_payment.direction='payment' and (p_access_token_sha256 is null or p_access_token_sha256 !~ '^[0-9a-f]{64}$') then
        raise exception 'Receipt access token is invalid' using errcode='22023';
    end if;
    if v_payment.status in ('rejected','cancelled') then
        raise exception 'Payment cannot be confirmed in its current state' using errcode='55000';
    end if;
    if v_payment.status<>'confirmed' then
        if v_payment.direction='payment' then
            select coalesce(sum(case when p.direction='payment' and p.status='confirmed' then p.amount
                                      when p.direction='refund' and p.status='confirmed' then -p.amount else 0 end),0)::bigint
              into v_net_paid from public.oria_commerce_payments p
             where p.business_id=p_business_id and p.operation_id=v_operation.id;
            if v_net_paid+v_payment.amount>v_operation.total_amount then
                raise exception 'Confirmed payments would exceed the operation total' using errcode='22023';
            end if;
        else
            select * into v_original from public.oria_commerce_payments p
             where p.id=v_payment.parent_payment_id and p.business_id=p_business_id
               and p.direction='payment' and p.status='confirmed' for update;
            if not found then raise exception 'Original confirmed payment not found' using errcode='P0002'; end if;
            select coalesce(sum(p.amount),0)::bigint into v_refunded
              from public.oria_commerce_payments p
             where p.parent_payment_id=v_original.id and p.business_id=p_business_id
               and p.direction='refund' and p.status='confirmed';
            if v_refunded+v_payment.amount>v_original.amount then
                raise exception 'Confirmed refunds would exceed the original payment' using errcode='22023';
            end if;
        end if;
        update public.oria_commerce_payments set status='confirmed',
            payment_reference=coalesce(nullif(btrim(p_payment_reference),''),payment_reference),
            note=coalesce(nullif(btrim(p_note),''),note),
            confirmed_at=now(),confirmed_by_user_id=p_user_id,
            updated_at=now()
         where id=v_payment.id returning * into v_payment;
    elsif v_payment.direction='payment' then
        update public.oria_commerce_payments set
            payment_reference=coalesce(nullif(btrim(p_payment_reference),''),payment_reference),
            note=coalesce(nullif(btrim(p_note),''),note),updated_at=now()
         where id=v_payment.id returning * into v_payment;
    end if;

    if v_payment.direction='payment' then
        select * into v_doc from public.oria_commerce_documents d
         where d.payment_id=v_payment.id and d.business_id=p_business_id and d.document_type='receipt'
         for update;
        if found then
            update public.oria_commerce_documents set access_token_sha256=p_access_token_sha256,
                updated_at=now()
             where id=v_doc.id returning * into v_doc;
        else
            insert into public.oria_commerce_document_counters (business_id,document_type,last_value)
            values (p_business_id,'receipt',1)
            on conflict (business_id,document_type)
            do update set last_value=public.oria_commerce_document_counters.last_value+1,updated_at=now()
            returning last_value into v_counter;
            v_receipt_number:='REC-'||to_char(now(),'YYMMDD')||'-'||lpad(v_counter::text,6,'0');
            v_snapshot:=jsonb_build_object(
                'business',jsonb_build_object('id',v_business.id,'name',v_business.name,'legal_name',v_business.legal_name,
                    'country_code',v_business.country_code,'currency',v_business.currency,'timezone',v_business.timezone),
                'customer',jsonb_build_object('id',(select c.id from public.oria_commerce_customers c where c.id=v_payment.customer_id),
                    'display_name',(select c.display_name from public.oria_commerce_customers c where c.id=v_payment.customer_id),
                    'company_name',(select c.company_name from public.oria_commerce_customers c where c.id=v_payment.customer_id)),
                'operation',jsonb_build_object('id',v_operation.id,'reference',v_operation.reference,'title',v_operation.title,
                    'operation_type',v_operation.operation_type,'description',v_operation.description,
                    'total_amount',v_operation.total_amount,'currency',v_operation.currency),
                'payment',jsonb_build_object('id',v_payment.id,'amount',v_payment.amount,'currency',v_payment.currency,
                    'payment_method',v_payment.payment_method,'payment_reference',v_payment.payment_reference,
                    'confirmed_at',v_payment.confirmed_at,'direction',v_payment.direction)
            ) || jsonb_build_object(
                'document_number',v_receipt_number,
                'balance_due',greatest(v_operation.total_amount-(
                    select coalesce(sum(case when p.direction='payment' and p.status='confirmed' then p.amount
                                              when p.direction='refund' and p.status='confirmed' then -p.amount else 0 end),0)::bigint
                      from public.oria_commerce_payments p
                     where p.business_id=p_business_id and p.operation_id=v_operation.id
                ),0)::bigint
            );
            insert into public.oria_commerce_documents (
                business_id,operation_id,payment_id,customer_id,document_type,document_number,title,
                status,currency,amount,storage_path,access_token_sha256,snapshot,created_by_user_id
            ) values (
                p_business_id,v_operation.id,v_payment.id,v_payment.customer_id,'receipt',v_receipt_number,
                'Reçu de paiement '||v_receipt_number,'pending',v_payment.currency,v_payment.amount,
                p_business_id::text||'/'||gen_random_uuid()::text||'/'||gen_random_uuid()::text||'.pdf',
                p_access_token_sha256,v_snapshot,p_user_id
            ) returning * into v_doc;
            -- Replace the random storage path with a deterministic activity/document path.
            update public.oria_commerce_documents set storage_path=p_business_id::text||'/'||v_doc.id::text||'/'||v_doc.id::text||'.pdf'
             where id=v_doc.id returning * into v_doc;
        end if;
    end if;

    return to_jsonb(v_payment) || jsonb_build_object(
        'document',case when v_payment.direction='payment' then to_jsonb(v_doc)-'access_token_sha256'-'storage_path' else null end,
        'amount_paid',(select coalesce(sum(case when p.direction='payment' and p.status='confirmed' then p.amount
                                                  when p.direction='refund' and p.status='confirmed' then -p.amount else 0 end),0)::bigint
                         from public.oria_commerce_payments p where p.operation_id=v_operation.id and p.business_id=p_business_id),
        'balance_due',greatest(v_operation.total_amount-(select coalesce(sum(case when p.direction='payment' and p.status='confirmed' then p.amount
                                                                                   when p.direction='refund' and p.status='confirmed' then -p.amount else 0 end),0)::bigint
                                                            from public.oria_commerce_payments p where p.operation_id=v_operation.id and p.business_id=p_business_id),0)::bigint
    );
end;
$function$;

create or replace function public.oria_commerce_payment_reject_v1(
    p_user_id uuid,p_business_id uuid,p_payment_id uuid,p_reason text
) returns jsonb language plpgsql security definer set search_path = pg_catalog, public
as $function$
declare
    v_role text;
    v_payment public.oria_commerce_payments%rowtype;
    v_business public.oria_commerce_businesses%rowtype;
begin
    select * into v_business from public.oria_commerce_businesses b
     where b.id=p_business_id for update;
    if not found then raise exception 'Commerce activity not found' using errcode='P0002'; end if;
    if v_business.archived_at is not null then
        raise exception 'Archived activity is read only' using errcode='55000';
    end if;
    select m.role into v_role from public.oria_commerce_members m
     where m.business_id=p_business_id and m.user_id=p_user_id and m.status='active' for update;
    if not found or v_role not in ('owner','admin','operator') then
        raise exception 'Commerce write membership required' using errcode='42501';
    end if;
    select * into v_payment from public.oria_commerce_payments p
     where p.id=p_payment_id and p.business_id=p_business_id for update;
    if not found then raise exception 'Commerce payment not found' using errcode='P0002'; end if;
    if v_payment.status='confirmed' then raise exception 'Confirmed payment cannot be rejected' using errcode='55000'; end if;
    if v_payment.status='cancelled' then raise exception 'Cancelled payment cannot be rejected' using errcode='55000'; end if;
    if p_reason is null or char_length(btrim(p_reason)) not between 1 and 1000 then
        raise exception 'A rejection reason is required' using errcode='22023';
    end if;
    update public.oria_commerce_payments set status='rejected',rejection_reason=btrim(p_reason),
        rejected_at=now(),rejected_by_user_id=p_user_id,updated_at=now()
     where id=v_payment.id returning * into v_payment;
    return to_jsonb(v_payment);
end;
$function$;

create or replace function public.oria_commerce_payment_list_v1(
    p_user_id uuid,p_business_id uuid,p_operation_id uuid
) returns jsonb language plpgsql security definer set search_path = pg_catalog, public
as $function$
declare v_result jsonb; v_role text;
begin
    select m.role into v_role from public.oria_commerce_members m
     where m.business_id=p_business_id and m.user_id=p_user_id and m.status='active';
    if not found then raise exception 'Commerce membership required' using errcode='42501'; end if;
    if not exists (select 1 from public.oria_commerce_operations o where o.id=p_operation_id and o.business_id=p_business_id) then
        raise exception 'Commerce operation not found' using errcode='P0002';
    end if;
    select coalesce(jsonb_agg(to_jsonb(p) order by p.created_at desc),'[]'::jsonb) into v_result
      from public.oria_commerce_payments p where p.business_id=p_business_id and p.operation_id=p_operation_id;
    return v_result;
end;
$function$;

create or replace function public.oria_commerce_document_list_v1(
    p_user_id uuid,p_business_id uuid,p_operation_id uuid
) returns jsonb language plpgsql security definer set search_path = pg_catalog, public
as $function$
declare v_result jsonb; v_role text;
begin
    select m.role into v_role from public.oria_commerce_members m
     where m.business_id=p_business_id and m.user_id=p_user_id and m.status='active';
    if not found then raise exception 'Commerce membership required' using errcode='42501'; end if;
    if not exists (select 1 from public.oria_commerce_operations o where o.id=p_operation_id and o.business_id=p_business_id) then
        raise exception 'Commerce operation not found' using errcode='P0002';
    end if;
    select coalesce(jsonb_agg(to_jsonb(d)-'access_token_sha256'-'storage_path' order by d.created_at desc),'[]'::jsonb) into v_result
      from public.oria_commerce_documents d where d.business_id=p_business_id and d.operation_id=p_operation_id;
    return v_result;
end;
$function$;

create or replace function public.oria_commerce_document_get_v1(
    p_user_id uuid,p_business_id uuid,p_document_id uuid
) returns jsonb language plpgsql security definer set search_path = pg_catalog, public
as $function$
declare v_document public.oria_commerce_documents%rowtype; v_role text;
begin
    select m.role into v_role from public.oria_commerce_members m
     where m.business_id=p_business_id and m.user_id=p_user_id and m.status='active';
    if not found then raise exception 'Commerce membership required' using errcode='42501'; end if;
    select * into v_document from public.oria_commerce_documents d
     where d.id=p_document_id and d.business_id=p_business_id and d.status<>'revoked';
    if not found then raise exception 'Commerce document not found' using errcode='P0002'; end if;
    return to_jsonb(v_document)-'access_token_sha256';
end;
$function$;

create or replace function public.oria_commerce_document_public_get_v1(p_access_token_sha256 text)
returns jsonb language plpgsql security definer set search_path = pg_catalog, public
as $function$
declare v_document public.oria_commerce_documents%rowtype;
begin
    if p_access_token_sha256 is null or p_access_token_sha256 !~ '^[0-9a-f]{64}$' then
        raise exception 'Invalid document access token' using errcode='22023';
    end if;
    select * into v_document from public.oria_commerce_documents d
     where d.access_token_sha256=p_access_token_sha256 and d.document_type='receipt' and d.status<>'revoked';
    if not found then raise exception 'Document not found' using errcode='P0002'; end if;
    return to_jsonb(v_document)-'access_token_sha256';
end;
$function$;

create or replace function public.oria_commerce_document_mark_ready_v1(
    p_user_id uuid,p_business_id uuid,p_document_id uuid
) returns jsonb language plpgsql security definer set search_path = pg_catalog, public
as $function$
declare v_role text; v_document public.oria_commerce_documents%rowtype;
begin
    select m.role into v_role from public.oria_commerce_members m
     where m.business_id=p_business_id and m.user_id=p_user_id and m.status='active' for update;
    if not found or v_role not in ('owner','admin','operator') then
        raise exception 'Commerce write membership required' using errcode='42501';
    end if;
    update public.oria_commerce_documents set status='ready',updated_at=now()
     where id=p_document_id and business_id=p_business_id and status<>'revoked'
     returning * into v_document;
    if not found then raise exception 'Commerce document not found' using errcode='P0002'; end if;
    return to_jsonb(v_document)-'access_token_sha256'-'storage_path';
end;
$function$;

create or replace function public.oria_commerce_document_public_mark_ready_v1(
    p_access_token_sha256 text
) returns jsonb language plpgsql security definer set search_path = pg_catalog, public
as $function$
declare v_document public.oria_commerce_documents%rowtype;
begin
    update public.oria_commerce_documents set status='ready',updated_at=now()
     where access_token_sha256=p_access_token_sha256 and document_type='receipt' and status<>'revoked'
     returning * into v_document;
    if not found then raise exception 'Document not found' using errcode='P0002'; end if;
    return to_jsonb(v_document)-'access_token_sha256'-'storage_path';
end;
$function$;

create or replace function public.oria_commerce_document_revoke_v1(
    p_user_id uuid,p_business_id uuid,p_document_id uuid
) returns jsonb language plpgsql security definer set search_path = pg_catalog, public
as $function$
declare v_role text; v_document public.oria_commerce_documents%rowtype;
begin
    select m.role into v_role from public.oria_commerce_members m
     where m.business_id=p_business_id and m.user_id=p_user_id and m.status='active' for update;
    if not found or v_role not in ('owner','admin') then
        raise exception 'Commerce owner or admin required' using errcode='42501';
    end if;
    update public.oria_commerce_documents set status='revoked',access_token_sha256=null,updated_at=now()
     where id=p_document_id and business_id=p_business_id
     returning * into v_document;
    if not found then raise exception 'Commerce document not found' using errcode='P0002'; end if;
    return to_jsonb(v_document)-'access_token_sha256'-'storage_path';
end;
$function$;

revoke all on function public.oria_commerce_operation_items_total_sync_v1() from public, anon, authenticated, service_role;
revoke all on function public.oria_commerce_operation_create_v1(uuid,uuid,uuid,text,text,text,text,timestamptz,timestamptz,text,text,text,jsonb,jsonb) from public, anon, authenticated;
revoke all on function public.oria_commerce_operation_list_v1(uuid,uuid,text,uuid,integer,integer) from public, anon, authenticated;
revoke all on function public.oria_commerce_operation_get_v1(uuid,uuid,uuid) from public, anon, authenticated;
revoke all on function public.oria_commerce_operation_status_update_v1(uuid,uuid,uuid,text) from public, anon, authenticated;
revoke all on function public.oria_commerce_payment_create_v1(uuid,uuid,uuid,text,bigint,text,text,text,text,uuid,text,text) from public, anon, authenticated;
revoke all on function public.oria_commerce_payment_confirm_v1(uuid,uuid,uuid,text,text,text) from public, anon, authenticated;
revoke all on function public.oria_commerce_payment_reject_v1(uuid,uuid,uuid,text) from public, anon, authenticated;
revoke all on function public.oria_commerce_payment_list_v1(uuid,uuid,uuid) from public, anon, authenticated;
revoke all on function public.oria_commerce_document_list_v1(uuid,uuid,uuid) from public, anon, authenticated;
revoke all on function public.oria_commerce_document_get_v1(uuid,uuid,uuid) from public, anon, authenticated;
revoke all on function public.oria_commerce_document_public_get_v1(text) from public, anon, authenticated;
revoke all on function public.oria_commerce_document_mark_ready_v1(uuid,uuid,uuid) from public, anon, authenticated;
revoke all on function public.oria_commerce_document_public_mark_ready_v1(text) from public, anon, authenticated;
revoke all on function public.oria_commerce_document_revoke_v1(uuid,uuid,uuid) from public, anon, authenticated;

grant execute on function public.oria_commerce_operation_create_v1(uuid,uuid,uuid,text,text,text,text,timestamptz,timestamptz,text,text,text,jsonb,jsonb) to service_role;
grant execute on function public.oria_commerce_operation_list_v1(uuid,uuid,text,uuid,integer,integer) to service_role;
grant execute on function public.oria_commerce_operation_get_v1(uuid,uuid,uuid) to service_role;
grant execute on function public.oria_commerce_operation_status_update_v1(uuid,uuid,uuid,text) to service_role;
grant execute on function public.oria_commerce_payment_create_v1(uuid,uuid,uuid,text,bigint,text,text,text,text,uuid,text,text) to service_role;
grant execute on function public.oria_commerce_payment_confirm_v1(uuid,uuid,uuid,text,text,text) to service_role;
grant execute on function public.oria_commerce_payment_reject_v1(uuid,uuid,uuid,text) to service_role;
grant execute on function public.oria_commerce_payment_list_v1(uuid,uuid,uuid) to service_role;
grant execute on function public.oria_commerce_document_list_v1(uuid,uuid,uuid) to service_role;
grant execute on function public.oria_commerce_document_get_v1(uuid,uuid,uuid) to service_role;
grant execute on function public.oria_commerce_document_public_get_v1(text) to service_role;
grant execute on function public.oria_commerce_document_mark_ready_v1(uuid,uuid,uuid) to service_role;
grant execute on function public.oria_commerce_document_public_mark_ready_v1(text) to service_role;
grant execute on function public.oria_commerce_document_revoke_v1(uuid,uuid,uuid) to service_role;

commit;
