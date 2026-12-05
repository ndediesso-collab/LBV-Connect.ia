-- ORIA Activite phases 6 and 7.
-- Additive workflow for Assistant requests plus a real, activity-scoped public catalog.
-- Existing request rows/statuses and ticketing tables remain compatible.

begin;

-- ---------------------------------------------------------------------------
-- Phase 6: request lifecycle independent from the legacy request status column.
-- ---------------------------------------------------------------------------

create table if not exists public.oria_commerce_assistant_request_workflows (
    request_id uuid primary key
        references public.oria_assistant_requests(id) on delete cascade,
    owner_user_id uuid not null references auth.users(id) on delete restrict,
    assistant_id uuid references public.oria_assistants(id) on delete set null,
    business_id uuid references public.oria_commerce_businesses(id) on delete restrict,
    workflow_status text not null default 'new'
        check (workflow_status in (
            'new', 'in_verification', 'information_requested', 'accepted',
            'payment_pending', 'paid', 'rejected', 'expired', 'cancelled'
        )),
    owner_message text,
    rejection_reason text,
    payment_amount numeric(18,0),
    currency text,
    payment_instructions text,
    payment_due_at timestamptz,
    accepted_at timestamptz,
    payment_method text
        check (payment_method is null or payment_method in (
            'airtel_money', 'moov_money', 'cash', 'bank_transfer', 'other'
        )),
    payment_reference text,
    payer_name text,
    payer_phone text,
    payment_submitted_at timestamptz,
    payment_confirmed_at timestamptz,
    payment_confirmed_by_user_id uuid references auth.users(id) on delete restrict,
    rejected_at timestamptz,
    expired_at timestamptz,
    cancelled_at timestamptz,
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now(),
    constraint oria_commerce_assistant_request_workflow_amount_valid
        check (payment_amount is null or payment_amount >= 0),
    constraint oria_commerce_assistant_request_workflow_currency_valid
        check (currency is null or currency ~ '^[A-Z]{3}$'),
    constraint oria_commerce_assistant_request_workflow_message_valid
        check (
            (owner_message is null or char_length(owner_message) <= 2000)
            and (rejection_reason is null or char_length(rejection_reason) <= 1200)
            and (payment_instructions is null or char_length(payment_instructions) <= 3000)
            and (payment_reference is null or char_length(payment_reference) <= 160)
            and (payer_name is null or char_length(payer_name) <= 160)
            and (payer_phone is null or char_length(payer_phone) <= 40)
        ),
    constraint oria_commerce_assistant_request_workflow_paid_consistency
        check (
            (workflow_status <> 'paid')
            or (payment_confirmed_at is not null and payment_confirmed_by_user_id is not null)
        )
);

create index if not exists oria_commerce_assistant_request_workflow_owner_status_idx
    on public.oria_commerce_assistant_request_workflows
       (owner_user_id, workflow_status, updated_at desc);
create index if not exists oria_commerce_assistant_request_workflow_business_status_idx
    on public.oria_commerce_assistant_request_workflows
       (business_id, workflow_status, updated_at desc)
    where business_id is not null;
create index if not exists oria_commerce_assistant_request_workflow_due_idx
    on public.oria_commerce_assistant_request_workflows (payment_due_at)
    where workflow_status in ('accepted', 'payment_pending') and payment_due_at is not null;

create table if not exists public.oria_commerce_assistant_request_events (
    id uuid primary key default gen_random_uuid(),
    request_id uuid not null
        references public.oria_assistant_requests(id) on delete cascade,
    owner_user_id uuid not null references auth.users(id) on delete restrict,
    actor_type text not null check (actor_type in ('owner', 'visitor', 'system')),
    actor_user_id uuid references auth.users(id) on delete restrict,
    event_type text not null check (event_type in (
        'created', 'in_verification', 'information_requested', 'accepted',
        'payment_declared', 'payment_confirmed', 'rejected', 'expired', 'cancelled'
    )),
    previous_status text,
    new_status text not null,
    message text,
    details jsonb not null default '{}'::jsonb
        check (jsonb_typeof(details) = 'object'),
    created_at timestamptz not null default now(),
    constraint oria_commerce_assistant_request_events_message_valid
        check (message is null or char_length(message) <= 2000)
);

create index if not exists oria_commerce_assistant_request_events_timeline_idx
    on public.oria_commerce_assistant_request_events (request_id, created_at, id);

create or replace function public.oria_commerce_assistant_request_workflow_init_v1()
returns trigger
language plpgsql
security definer
set search_path = pg_catalog, public
as $function$
declare
    v_business_id uuid;
begin
    select a.commerce_business_id into v_business_id
      from public.oria_assistants a
     where a.id = new.assistant_id
       and a.owner_user_id = new.owner_user_id;

    insert into public.oria_commerce_assistant_request_workflows (
        request_id, owner_user_id, assistant_id, business_id, workflow_status
    ) values (
        new.id, new.owner_user_id, new.assistant_id, v_business_id, 'new'
    )
    on conflict (request_id) do nothing;

    insert into public.oria_commerce_assistant_request_events (
        request_id, owner_user_id, actor_type, event_type, new_status
    ) values (
        new.id, new.owner_user_id, 'system', 'created', 'new'
    )
    on conflict do nothing;

    return new;
end;
$function$;

drop trigger if exists oria_commerce_assistant_request_workflow_init
    on public.oria_assistant_requests;
create trigger oria_commerce_assistant_request_workflow_init
after insert on public.oria_assistant_requests
for each row execute function public.oria_commerce_assistant_request_workflow_init_v1();

-- Backfill requests created before phases 6 and 7 are installed.
insert into public.oria_commerce_assistant_request_workflows (
    request_id, owner_user_id, assistant_id, business_id, workflow_status
)
select r.id, r.owner_user_id, r.assistant_id, a.commerce_business_id,
       case when r.status = 'cancelled' then 'cancelled'
            when r.status = 'in_progress' then 'in_verification'
            else 'new' end
  from public.oria_assistant_requests r
  left join public.oria_assistants a
    on a.id = r.assistant_id and a.owner_user_id = r.owner_user_id
on conflict (request_id) do nothing;

insert into public.oria_commerce_assistant_request_events (
    request_id, owner_user_id, actor_type, event_type, new_status
)
select w.request_id, w.owner_user_id, 'system',
       case when w.workflow_status = 'cancelled' then 'cancelled' else 'created' end,
       w.workflow_status
  from public.oria_commerce_assistant_request_workflows w
 where not exists (
     select 1 from public.oria_commerce_assistant_request_events e
      where e.request_id = w.request_id
        and e.event_type = 'created'
 )
on conflict do nothing;

create or replace function public.oria_commerce_assistant_request_workflow_update_v1(
    p_user_id uuid,
    p_request_id uuid,
    p_action text,
    p_message text default null,
    p_rejection_reason text default null,
    p_payment_amount numeric default null,
    p_currency text default null,
    p_payment_instructions text default null,
    p_payment_due_at timestamptz default null,
    p_confirm_payment boolean default false
) returns jsonb
language plpgsql
security definer
set search_path = pg_catalog, public
as $function$
declare
    v_request public.oria_assistant_requests%rowtype;
    v_workflow public.oria_commerce_assistant_request_workflows%rowtype;
    v_business_currency text;
    v_next_status text;
    v_legacy_status text;
    v_event_type text;
    v_message text;
    v_previous_status text;
begin
    if p_user_id is null or p_request_id is null then
        raise exception 'Missing request workflow identity' using errcode = '22023';
    end if;

    select * into v_request
      from public.oria_assistant_requests r
     where r.id = p_request_id
     for update;
    if not found then
        raise exception 'Assistant request not found' using errcode = 'P0002';
    end if;

    select * into v_workflow
      from public.oria_commerce_assistant_request_workflows w
     where w.request_id = p_request_id
     for update;
    if not found then
        raise exception 'Assistant request workflow not found' using errcode = 'P0002';
    end if;

    if v_request.owner_user_id <> p_user_id and (
        v_workflow.business_id is null
        or not exists (
            select 1
              from public.oria_commerce_members m
             where m.business_id = v_workflow.business_id
               and m.user_id = p_user_id
               and m.status = 'active'
               and m.role in ('owner', 'admin', 'operator')
        )
    ) then
        raise exception 'Commerce request write access denied' using errcode = '42501';
    end if;

    if v_workflow.business_id is not null then
        select b.currency into v_business_currency
          from public.oria_commerce_businesses b
         where b.id = v_workflow.business_id
           and b.owner_user_id = v_request.owner_user_id;
    end if;

    v_message := nullif(btrim(coalesce(p_message, '')), '');

    v_previous_status := v_workflow.workflow_status;

    if p_action = 'in_verification' then
        if v_workflow.workflow_status not in ('new', 'in_verification', 'information_requested') then
            raise exception 'Request cannot enter verification from its current state' using errcode = '55000';
        end if;
        v_next_status := 'in_verification';
        v_event_type := 'in_verification';

    elsif p_action = 'information_requested' then
        if v_workflow.workflow_status not in ('new', 'in_verification', 'information_requested') then
            raise exception 'Information cannot be requested at this stage' using errcode = '55000';
        end if;
        if v_message is null or char_length(v_message) < 2 or char_length(v_message) > 2000 then
            raise exception 'A short clarification message is required' using errcode = '22023';
        end if;
        v_next_status := 'information_requested';
        v_event_type := 'information_requested';

    elsif p_action = 'accepted' then
        if v_workflow.workflow_status not in ('new', 'in_verification', 'information_requested') then
            raise exception 'Request cannot be accepted from its current state' using errcode = '55000';
        end if;
        if nullif(btrim(coalesce(p_payment_instructions, '')), '') is null
           or char_length(p_payment_instructions) > 3000 then
            raise exception 'Payment instructions are required' using errcode = '22023';
        end if;
        if p_payment_amount is not null and p_payment_amount < 0 then
            raise exception 'Payment amount cannot be negative' using errcode = '22023';
        end if;
        if p_payment_due_at is not null and p_payment_due_at <= now() then
            raise exception 'Payment deadline must be in the future' using errcode = '22023';
        end if;
        v_next_status := 'accepted';
        v_event_type := 'accepted';

    elsif p_action = 'rejected' then
        if v_workflow.workflow_status not in ('new', 'in_verification', 'information_requested', 'accepted') then
            raise exception 'Request cannot be rejected from its current state' using errcode = '55000';
        end if;
        if nullif(btrim(coalesce(p_rejection_reason, '')), '') is null
           or char_length(p_rejection_reason) > 1200 then
            raise exception 'A rejection reason is required' using errcode = '22023';
        end if;
        v_next_status := 'rejected';
        v_event_type := 'rejected';
        v_message := btrim(p_rejection_reason);

    elsif p_action = 'paid' then
        if v_workflow.workflow_status <> 'payment_pending' then
            raise exception 'A declared payment is required before confirmation' using errcode = '55000';
        end if;
        if p_confirm_payment is distinct from true then
            raise exception 'Owner payment confirmation is required' using errcode = '42501';
        end if;
        v_next_status := 'paid';
        v_event_type := 'payment_confirmed';

    else
        raise exception 'Unknown request workflow action' using errcode = '22023';
    end if;

    if p_action = 'accepted' then
        update public.oria_commerce_assistant_request_workflows
           set workflow_status = v_next_status,
               owner_message = v_message,
               rejection_reason = null,
               payment_amount = p_payment_amount,
               currency = upper(coalesce(nullif(btrim(p_currency), ''), v_business_currency)),
               payment_instructions = btrim(p_payment_instructions),
               payment_due_at = p_payment_due_at,
               accepted_at = now(),
               updated_at = now()
         where request_id = p_request_id
         returning * into v_workflow;
    elsif p_action = 'information_requested' then
        update public.oria_commerce_assistant_request_workflows
           set workflow_status = v_next_status,
               owner_message = v_message,
               updated_at = now()
         where request_id = p_request_id
         returning * into v_workflow;
    elsif p_action = 'rejected' then
        update public.oria_commerce_assistant_request_workflows
           set workflow_status = v_next_status,
               rejection_reason = v_message,
               owner_message = null,
               rejected_at = now(),
               updated_at = now()
         where request_id = p_request_id
         returning * into v_workflow;
    elsif p_action = 'paid' then
        update public.oria_commerce_assistant_request_workflows
           set workflow_status = v_next_status,
               payment_confirmed_at = now(),
               payment_confirmed_by_user_id = p_user_id,
               updated_at = now()
         where request_id = p_request_id
         returning * into v_workflow;
    else
        update public.oria_commerce_assistant_request_workflows
           set workflow_status = v_next_status,
               updated_at = now()
         where request_id = p_request_id
         returning * into v_workflow;
    end if;

    v_legacy_status := case
        when v_next_status = 'new' then 'new'
        when v_next_status in ('in_verification', 'information_requested', 'accepted', 'payment_pending') then 'in_progress'
        when v_next_status = 'paid' then 'treated'
        else 'cancelled'
    end;

    update public.oria_assistant_requests
       set status = v_legacy_status,
           updated_at = now()
     where id = p_request_id
       and owner_user_id = v_request.owner_user_id;

    insert into public.oria_commerce_assistant_request_events (
        request_id, owner_user_id, actor_type, actor_user_id, event_type,
        previous_status, new_status, message, details
    ) values (
        p_request_id, v_request.owner_user_id, 'owner', p_user_id, v_event_type,
        v_previous_status, v_next_status, v_message,
        case when p_action = 'accepted' then jsonb_strip_nulls(jsonb_build_object(
            'payment_amount', p_payment_amount,
            'currency', upper(coalesce(nullif(btrim(p_currency), ''), v_business_currency)),
            'payment_due_at', p_payment_due_at
        )) else '{}'::jsonb end
    );

    return jsonb_build_object('success', true, 'workflow', to_jsonb(v_workflow));
end;
$function$;

create or replace function public.oria_commerce_assistant_request_visitor_payment_v1(
    p_assistant_id uuid,
    p_conversation_id uuid,
    p_visitor_token_sha256 text,
    p_request_id uuid,
    p_payment_method text,
    p_payment_reference text,
    p_payer_name text,
    p_payer_phone text
) returns jsonb
language plpgsql
security definer
set search_path = pg_catalog, public
as $function$
declare
    v_conversation public.oria_assistant_conversations%rowtype;
    v_request public.oria_assistant_requests%rowtype;
    v_workflow public.oria_commerce_assistant_request_workflows%rowtype;
begin
    if p_payment_method not in ('airtel_money', 'moov_money', 'cash', 'bank_transfer', 'other')
       or nullif(btrim(coalesce(p_payment_reference, '')), '') is null
       or char_length(p_payment_reference) > 160
       or nullif(btrim(coalesce(p_payer_name, '')), '') is null
       or char_length(p_payer_name) > 160
       or nullif(btrim(coalesce(p_payer_phone, '')), '') is null
       or char_length(p_payer_phone) > 40 then
        raise exception 'Invalid payment declaration details' using errcode = '22023';
    end if;

    select * into v_conversation
      from public.oria_assistant_conversations c
     where c.id = p_conversation_id
       and c.assistant_id = p_assistant_id
       and c.visitor_token_hash = p_visitor_token_sha256;
    if not found then
        raise exception 'Visitor conversation not found' using errcode = '42501';
    end if;

    select * into v_request
      from public.oria_assistant_requests r
     where r.id = p_request_id
       and r.assistant_id = p_assistant_id
       and r.conversation_id = p_conversation_id
       and r.owner_user_id = v_conversation.owner_user_id
     for update;
    if not found then
        raise exception 'Assistant request not found' using errcode = 'P0002';
    end if;

    select * into v_workflow
      from public.oria_commerce_assistant_request_workflows w
     where w.request_id = p_request_id
     for update;
    if not found then
        raise exception 'Assistant request workflow not found' using errcode = 'P0002';
    end if;

    if v_workflow.workflow_status = 'payment_pending'
       and v_workflow.payment_reference = btrim(p_payment_reference) then
        return jsonb_build_object('success', true, 'already_submitted', true, 'workflow', to_jsonb(v_workflow));
    end if;
    if v_workflow.workflow_status <> 'accepted' then
        raise exception 'Only accepted requests can receive a payment declaration' using errcode = '55000';
    end if;
    if v_workflow.payment_due_at is not null and v_workflow.payment_due_at <= now() then
        update public.oria_commerce_assistant_request_workflows
           set workflow_status = 'expired', expired_at = now(), updated_at = now()
         where request_id = p_request_id
         returning * into v_workflow;
        update public.oria_assistant_requests set status = 'cancelled', updated_at = now()
         where id = p_request_id;
        insert into public.oria_commerce_assistant_request_events (
            request_id, owner_user_id, actor_type, event_type, previous_status, new_status
        ) values (
            p_request_id, v_request.owner_user_id, 'system', 'expired', 'accepted', 'expired'
        );
        raise exception 'Payment deadline has expired' using errcode = '55000';
    end if;

    update public.oria_commerce_assistant_request_workflows
       set workflow_status = 'payment_pending',
           payment_method = p_payment_method,
           payment_reference = btrim(p_payment_reference),
           payer_name = btrim(p_payer_name),
           payer_phone = btrim(p_payer_phone),
           payment_submitted_at = now(),
           updated_at = now()
     where request_id = p_request_id
     returning * into v_workflow;

    update public.oria_assistant_requests
       set status = 'in_progress', updated_at = now()
     where id = p_request_id;

    insert into public.oria_commerce_assistant_request_events (
        request_id, owner_user_id, actor_type, event_type, previous_status,
        new_status, details
    ) values (
        p_request_id, v_request.owner_user_id, 'visitor', 'payment_declared',
        'accepted', 'payment_pending',
        jsonb_build_object('payment_method', p_payment_method, 'payment_reference', btrim(p_payment_reference))
    );

    return jsonb_build_object('success', true, 'already_submitted', false, 'workflow', to_jsonb(v_workflow));
end;
$function$;

create or replace function public.oria_commerce_assistant_request_visitor_cancel_v1(
    p_assistant_id uuid,
    p_conversation_id uuid,
    p_visitor_token_sha256 text,
    p_request_id uuid
) returns jsonb
language plpgsql
security definer
set search_path = pg_catalog, public
as $function$
declare
    v_conversation public.oria_assistant_conversations%rowtype;
    v_request public.oria_assistant_requests%rowtype;
    v_workflow public.oria_commerce_assistant_request_workflows%rowtype;
    v_previous_status text;
begin
    select * into v_conversation
      from public.oria_assistant_conversations c
     where c.id = p_conversation_id
       and c.assistant_id = p_assistant_id
       and c.visitor_token_hash = p_visitor_token_sha256;
    if not found then
        raise exception 'Visitor conversation not found' using errcode = '42501';
    end if;

    select * into v_request
      from public.oria_assistant_requests r
     where r.id = p_request_id
       and r.assistant_id = p_assistant_id
       and r.conversation_id = p_conversation_id
       and r.owner_user_id = v_conversation.owner_user_id
     for update;
    if not found then
        raise exception 'Assistant request not found' using errcode = 'P0002';
    end if;

    select * into v_workflow
      from public.oria_commerce_assistant_request_workflows w
     where w.request_id = p_request_id
     for update;
    if not found then
        raise exception 'Assistant request workflow not found' using errcode = 'P0002';
    end if;
    v_previous_status := v_workflow.workflow_status;
    if v_workflow.workflow_status not in (
        'new', 'in_verification', 'information_requested', 'accepted', 'payment_pending'
    ) then
        raise exception 'Request cannot be cancelled from its current state' using errcode = '55000';
    end if;

    update public.oria_commerce_assistant_request_workflows
       set workflow_status = 'cancelled', cancelled_at = now(), updated_at = now()
     where request_id = p_request_id
     returning * into v_workflow;

    update public.oria_assistant_requests
       set status = 'cancelled', updated_at = now()
     where id = p_request_id;

    insert into public.oria_commerce_assistant_request_events (
        request_id, owner_user_id, actor_type, event_type, previous_status, new_status
    ) values (
        p_request_id, v_request.owner_user_id, 'visitor', 'cancelled',
        v_previous_status, 'cancelled'
    );

    return jsonb_build_object('success', true, 'workflow', to_jsonb(v_workflow));
end;
$function$;

create or replace function public.oria_commerce_assistant_request_expire_due_v1(
    p_owner_user_id uuid default null,
    p_request_id uuid default null
) returns integer
language plpgsql
security definer
set search_path = pg_catalog, public
as $function$
declare
    v_count integer := 0;
begin
    with due as materialized (
        select w.request_id, w.owner_user_id, w.workflow_status as previous_status
          from public.oria_commerce_assistant_request_workflows w
         where w.workflow_status in ('accepted', 'payment_pending')
           and w.payment_due_at is not null
           and w.payment_due_at <= now()
           and (p_owner_user_id is null or w.owner_user_id = p_owner_user_id)
           and (p_request_id is null or w.request_id = p_request_id)
         for update
    ), expired as (
        update public.oria_commerce_assistant_request_workflows w
           set workflow_status = 'expired',
               expired_at = now(),
               updated_at = now()
          from due d
         where w.request_id = d.request_id
        returning w.request_id, w.owner_user_id, d.previous_status
    ), legacy as (
        update public.oria_assistant_requests r
           set status = 'cancelled', updated_at = now()
          from expired e
         where r.id = e.request_id
        returning r.id
    )
    insert into public.oria_commerce_assistant_request_events (
        request_id, owner_user_id, actor_type, event_type, previous_status, new_status
    )
    select e.request_id, e.owner_user_id, 'system', 'expired',
           e.previous_status, 'expired'
      from expired e;

    get diagnostics v_count = row_count;
    return v_count;
end;
$function$;


-- Extend the existing Commerce inbox without changing its security boundary.
-- Members can still see only requests linked to their selected activity.
create or replace function public.oria_commerce_assistant_requests_list_v1(
    p_user_id uuid,
    p_business_id uuid,
    p_status text default null,
    p_limit integer default 25,
    p_offset integer default 0,
    p_search text default null,
    p_assistant_id uuid default null
) returns jsonb
language plpgsql
security definer
set search_path = pg_catalog, public
as $function$
declare
    v_role text;
    v_result jsonb;
begin
    select m.role into v_role
      from public.oria_commerce_members m
     where m.business_id = p_business_id
       and m.user_id = p_user_id
       and m.status = 'active';
    if not found or v_role not in ('owner', 'admin', 'operator', 'reader') then
        raise exception 'Commerce membership required' using errcode = '42501';
    end if;

    perform public.oria_commerce_assistant_request_expire_due_v1(null, null);

    if p_limit is null or p_limit not between 1 and 100
       or p_offset is null or p_offset not between 0 and 100000 then
        raise exception 'Invalid assistant request pagination' using errcode = '22023';
    end if;
    if p_status is not null and p_status not in (
        'pending', 'new', 'in_verification', 'information_requested',
        'accepted', 'payment_pending', 'paid', 'rejected', 'expired', 'cancelled',
        'in_progress', 'treated'
    ) then
        raise exception 'Invalid assistant request status' using errcode = '22023';
    end if;
    if p_search is not null and char_length(btrim(p_search)) > 120 then
        raise exception 'Assistant request search is too long' using errcode = '22023';
    end if;

    select coalesce(jsonb_agg(to_jsonb(q) order by q.created_at desc, q.id desc), '[]'::jsonb)
      into v_result
      from (
        select r.*,
               a.name as assistant_name,
               c.id as commerce_customer_id,
               c.display_name as commerce_customer_name,
               l.merchant_validated_at,
               l.merchant_validated_by_user_id,
               w.workflow_status,
               w.owner_message,
               w.rejection_reason,
               w.payment_amount,
               w.currency,
               w.payment_instructions,
               w.payment_due_at,
               w.accepted_at,
               w.payment_method,
               w.payment_reference,
               w.payer_name,
               w.payer_phone,
               w.payment_submitted_at,
               w.payment_confirmed_at,
               w.payment_confirmed_by_user_id
          from public.oria_assistant_requests r
          join public.oria_commerce_assistant_request_links l on l.request_id = r.id
          join public.oria_assistants a on a.id = l.assistant_id
          join public.oria_commerce_customers c
            on c.id = l.customer_id and c.business_id = l.business_id
          left join public.oria_commerce_assistant_request_workflows w on w.request_id = r.id
         where l.business_id = p_business_id
           and (p_assistant_id is null or l.assistant_id = p_assistant_id)
           and (
               nullif(btrim(p_search), '') is null
               or strpos(lower(coalesce(r.customer_name, '')), lower(btrim(p_search))) > 0
               or strpos(lower(coalesce(r.customer_phone, '')), lower(btrim(p_search))) > 0
               or strpos(lower(coalesce(r.customer_email, '')), lower(btrim(p_search))) > 0
               or strpos(lower(coalesce(r.request_type, '')), lower(btrim(p_search))) > 0
               or strpos(lower(coalesce(r.summary, '')), lower(btrim(p_search))) > 0
               or strpos(lower(coalesce(r.access_code, '')), lower(btrim(p_search))) > 0
           )
           and (
               p_status is null
               or (p_status = 'pending' and r.status in ('new', 'in_progress'))
               or (p_status in ('new', 'in_verification', 'information_requested', 'accepted',
                                'payment_pending', 'paid', 'rejected', 'expired', 'cancelled')
                   and w.workflow_status = p_status)
               or (p_status in ('in_progress', 'treated') and r.status = p_status)
           )
         order by r.created_at desc, r.id desc
         limit p_limit offset p_offset
      ) q;
    return v_result;
end;
$function$;

revoke all on function public.oria_commerce_assistant_requests_list_v1(uuid, uuid, text, integer, integer, text, uuid)
    from public, anon, authenticated;
grant execute on function public.oria_commerce_assistant_requests_list_v1(uuid, uuid, text, integer, integer, text, uuid)
    to service_role;

-- ---------------------------------------------------------------------------
-- Phase 7: activity-scoped products and services, with public image metadata.
-- Ticketed events stay in the existing C3 ticketing tables.
-- ---------------------------------------------------------------------------

create table if not exists public.oria_commerce_catalog_items (
    id uuid primary key default gen_random_uuid(),
    business_id uuid not null references public.oria_commerce_businesses(id) on delete restrict,
    item_type text not null check (item_type in ('product', 'service')),
    name text not null,
    description text,
    category text,
    price_mode text not null default 'fixed'
        check (price_mode in ('fixed', 'from', 'on_request')),
    price_amount numeric(18,0),
    currency text not null,
    price_unit text not null default 'unit',
    availability_status text not null default 'on_request'
        check (availability_status in ('available', 'limited', 'sold_out', 'unavailable', 'on_request')),
    quantity_available integer,
    availability_note text,
    availability_from timestamptz,
    availability_until timestamptz,
    conditions text,
    attributes jsonb not null default '{}'::jsonb
        check (jsonb_typeof(attributes) = 'object'),
    is_published boolean not null default false,
    last_verified_at timestamptz,
    created_by_user_id uuid not null references auth.users(id) on delete restrict,
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now(),
    archived_at timestamptz,
    constraint oria_commerce_catalog_items_name_valid
        check (char_length(btrim(name)) between 1 and 160),
    constraint oria_commerce_catalog_items_description_valid
        check (description is null or char_length(description) <= 5000),
    constraint oria_commerce_catalog_items_category_valid
        check (category is null or char_length(category) <= 100),
    constraint oria_commerce_catalog_items_price_valid
        check (
            (price_amount is null or price_amount >= 0)
            and (price_mode = 'on_request' or price_amount is not null)
        ),
    constraint oria_commerce_catalog_items_currency_valid
        check (currency ~ '^[A-Z]{3}$'),
    constraint oria_commerce_catalog_items_price_unit_valid
        check (char_length(btrim(price_unit)) between 1 and 40),
    constraint oria_commerce_catalog_items_quantity_valid
        check (quantity_available is null or quantity_available >= 0),
    constraint oria_commerce_catalog_items_dates_valid
        check (availability_until is null or availability_from is null or availability_until > availability_from),
    constraint oria_commerce_catalog_items_text_valid
        check (
            (availability_note is null or char_length(availability_note) <= 1000)
            and (conditions is null or char_length(conditions) <= 3000)
        ),
    constraint oria_commerce_catalog_items_id_business_unique unique (id, business_id)
);

create index if not exists oria_commerce_catalog_items_business_idx
    on public.oria_commerce_catalog_items (business_id, archived_at, updated_at desc);
create index if not exists oria_commerce_catalog_items_public_idx
    on public.oria_commerce_catalog_items (business_id, is_published, availability_status, updated_at desc)
    where archived_at is null;
create index if not exists oria_commerce_catalog_items_search_idx
    on public.oria_commerce_catalog_items (business_id, lower(name));

create table if not exists public.oria_commerce_catalog_media (
    id uuid primary key default gen_random_uuid(),
    business_id uuid not null,
    catalog_item_id uuid not null,
    storage_path text not null unique,
    content_type text not null check (content_type in ('image/jpeg', 'image/png', 'image/webp')),
    file_size_bytes integer not null check (file_size_bytes between 1 and 5242880),
    alt_text text,
    sort_order integer not null default 0,
    is_cover boolean not null default false,
    created_by_user_id uuid not null references auth.users(id) on delete restrict,
    created_at timestamptz not null default now(),
    constraint oria_commerce_catalog_media_item_fk
        foreign key (catalog_item_id, business_id)
        references public.oria_commerce_catalog_items(id, business_id) on delete restrict,
    constraint oria_commerce_catalog_media_path_valid
        check (storage_path ~ '^[0-9a-fA-F-]{36}/[0-9a-fA-F-]{36}/[0-9a-f]{32}[.](jpg|png|webp)$'),
    constraint oria_commerce_catalog_media_alt_valid
        check (alt_text is null or char_length(alt_text) <= 240)
);

create index if not exists oria_commerce_catalog_media_item_idx
    on public.oria_commerce_catalog_media (business_id, catalog_item_id, sort_order, created_at);
create unique index if not exists oria_commerce_catalog_media_cover_idx
    on public.oria_commerce_catalog_media (catalog_item_id)
    where is_cover = true;

insert into storage.buckets (id, name, public, file_size_limit, allowed_mime_types)
values (
    'oria-commerce-catalog-media',
    'oria-commerce-catalog-media',
    true,
    5242880,
    array['image/jpeg', 'image/png', 'image/webp']::text[]
)
on conflict (id) do update
   set name = excluded.name,
       public = true,
       file_size_limit = excluded.file_size_limit,
       allowed_mime_types = excluded.allowed_mime_types;

alter table public.oria_commerce_assistant_request_workflows enable row level security;
alter table public.oria_commerce_assistant_request_events enable row level security;
alter table public.oria_commerce_catalog_items enable row level security;
alter table public.oria_commerce_catalog_media enable row level security;

revoke all on table public.oria_commerce_assistant_request_workflows from public, anon, authenticated;
revoke all on table public.oria_commerce_assistant_request_events from public, anon, authenticated;
revoke all on table public.oria_commerce_catalog_items from public, anon, authenticated;
revoke all on table public.oria_commerce_catalog_media from public, anon, authenticated;

grant all on table public.oria_commerce_assistant_request_workflows to service_role;
grant all on table public.oria_commerce_assistant_request_events to service_role;
grant all on table public.oria_commerce_catalog_items to service_role;
grant all on table public.oria_commerce_catalog_media to service_role;

revoke all on function public.oria_commerce_assistant_request_workflow_update_v1(uuid, uuid, text, text, text, numeric, text, text, timestamptz, boolean) from public, anon, authenticated;
revoke all on function public.oria_commerce_assistant_request_visitor_payment_v1(uuid, uuid, text, uuid, text, text, text, text) from public, anon, authenticated;
revoke all on function public.oria_commerce_assistant_request_visitor_cancel_v1(uuid, uuid, text, uuid) from public, anon, authenticated;
revoke all on function public.oria_commerce_assistant_request_expire_due_v1(uuid, uuid) from public, anon, authenticated;

grant execute on function public.oria_commerce_assistant_request_workflow_update_v1(uuid, uuid, text, text, text, numeric, text, text, timestamptz, boolean) to service_role;
grant execute on function public.oria_commerce_assistant_request_visitor_payment_v1(uuid, uuid, text, uuid, text, text, text, text) to service_role;
grant execute on function public.oria_commerce_assistant_request_visitor_cancel_v1(uuid, uuid, text, uuid) to service_role;
grant execute on function public.oria_commerce_assistant_request_expire_due_v1(uuid, uuid) to service_role;

comment on table public.oria_commerce_assistant_request_workflows is
    'Phase 6 workflow for Assistant requests. Kept separate from the legacy status column for compatibility.';
comment on table public.oria_commerce_catalog_items is
    'Phase 7 activity-scoped product and service catalog. Only published, non-archived rows are shown publicly.';
comment on table public.oria_commerce_catalog_media is
    'Public image metadata for catalog items; upload/delete operations are server-mediated.';

commit;
