-- ORIA TICKET / Monerails integration migration C23.

-- Adds an isolated Monerails path while preserving the existing manual and MarzPay RPCs.

alter table public.oria_commerce_ticketing_payout_requests
  add column if not exists payout_recipient_name text;



alter table public.oria_commerce_ticketing_payment_attempts

  drop constraint if exists oria_commerce_ticketing_payment_attempts_provider_check;

alter table public.oria_commerce_ticketing_payment_attempts

  add constraint oria_commerce_ticketing_payment_attempts_provider_check

  check (provider = any (array['marzpay'::text, 'monerails'::text]));



alter table public.oria_commerce_ticketing_payout_requests

  drop constraint if exists oria_commerce_ticketing_payout_provider_valid;

alter table public.oria_commerce_ticketing_payout_requests

  add constraint oria_commerce_ticketing_payout_provider_valid

  check (provider = any (array['manual'::text, 'marzpay'::text, 'monerails'::text]));



CREATE OR REPLACE FUNCTION public.oria_commerce_public_order_create_v3(p_slug text, p_ticket_type_id uuid, p_quantity integer, p_buyer_name text, p_buyer_phone text, p_buyer_email text, p_payer_name text, p_payer_phone text, p_payment_method text, p_access_token_sha256 text, p_checkout_amount bigint, p_checkout_fee_amount bigint)
 RETURNS jsonb
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO 'pg_catalog', 'public'
AS $function$
declare
    v_event public.oria_commerce_events%rowtype;
    v_type public.oria_commerce_ticket_types%rowtype;
    v_order public.oria_commerce_ticket_orders%rowtype;
    v_customer_id uuid;
    v_owner uuid;
    v_total bigint;
    v_reserved bigint;
begin
    select * into v_event
      from public.oria_commerce_events e
     where e.slug=p_slug and e.status='published'
     for update;
    if not found then raise exception 'Event unavailable' using errcode='P0002'; end if;

    if not exists (
        select 1 from public.oria_commerce_ticketing_marketplace_events m
         where m.event_id=v_event.id and m.business_id=v_event.business_id
    ) then
        raise exception 'Event is not enabled for the standalone marketplace' using errcode='42501';
    end if;

    select * into v_type
      from public.oria_commerce_ticket_types t
     where t.id=p_ticket_type_id and t.event_id=v_event.id
       and t.business_id=v_event.business_id and t.is_active=true
     for update;
    if not found then raise exception 'Ticket type unavailable' using errcode='P0002'; end if;

    v_total := v_type.unit_price * coalesce(p_quantity,0);
    if p_quantity is null or p_quantity not between 1 and 8
       or p_buyer_name is null or char_length(btrim(p_buyer_name)) not between 2 and 160
       or p_buyer_phone is null or p_buyer_phone !~ '^\+[1-9][0-9]{7,14}$'
       or p_payer_name is null or char_length(btrim(p_payer_name)) not between 2 and 160
       or p_payer_phone is null or p_payer_phone !~ '^\+241[0-9]{8}$'
       or (p_buyer_email is not null and char_length(p_buyer_email)>320)
       or p_payment_method not in ('airtel_money','moov_money')
       or p_access_token_sha256 is null or p_access_token_sha256 !~ '^[0-9a-f]{64}$'
       or p_checkout_amount is null or p_checkout_fee_amount is null
       or p_checkout_fee_amount < 0 or p_checkout_amount <> v_total + p_checkout_fee_amount then
        raise exception 'Invalid Monerails marketplace order details' using errcode='22023';
    end if;

    if (v_event.sales_open_at is not null and now()<v_event.sales_open_at)
       or (v_event.sales_close_at is not null and now()>v_event.sales_close_at)
       or (v_type.sales_open_at is not null and now()<v_type.sales_open_at)
       or (v_type.sales_close_at is not null and now()>v_type.sales_close_at) then
        raise exception 'Ticket sales are closed' using errcode='55000';
    end if;

    select coalesce(sum(o.quantity),0) into v_reserved
      from public.oria_commerce_ticket_orders o
     where o.ticket_type_id=v_type.id
       and o.payment_status in ('pending_payment','payment_submitted','paid')
       and (o.payment_status='paid' or o.expires_at>now());
    if v_reserved+p_quantity>v_type.quantity_total then
        raise exception 'Not enough tickets available' using errcode='22023';
    end if;

    select b.owner_user_id into v_owner
      from public.oria_commerce_businesses b
     where b.id=v_event.business_id;
    if v_owner is null then raise exception 'Commerce business owner unavailable' using errcode='P0002'; end if;

    v_customer_id := public.oria_commerce_customer_resolve_identity_internal_v1(
        v_event.business_id,null,'web','phone',btrim(p_buyer_phone),btrim(p_buyer_name),v_owner
    );

    insert into public.oria_commerce_ticket_orders (
        business_id,event_id,ticket_type_id,customer_id,reference,
        access_token_sha256,buyer_name,buyer_phone,buyer_email,
        payer_name,payer_phone,quantity,unit_price,total_amount,currency,
        payment_method,payment_status,source,expires_at,
        checkout_amount,checkout_fee_amount
    ) values (
        v_event.business_id,v_event.id,v_type.id,v_customer_id,
        'EVT-'||upper(substr(replace(gen_random_uuid()::text,'-',''),1,10)),
        p_access_token_sha256,btrim(p_buyer_name),btrim(p_buyer_phone),nullif(btrim(p_buyer_email),''),
        btrim(p_payer_name),btrim(p_payer_phone),p_quantity,v_type.unit_price,
        v_total,v_event.currency,p_payment_method,'pending_payment','web',
        now()+interval '30 minutes',p_checkout_amount,p_checkout_fee_amount
    ) returning * into v_order;

    return jsonb_build_object(
        'id',v_order.id,'reference',v_order.reference,
        'buyer_name',v_order.buyer_name,'buyer_phone',v_order.buyer_phone,
        'payer_name',v_order.payer_name,'payer_phone',v_order.payer_phone,
        'quantity',v_order.quantity,'unit_price',v_order.unit_price,
        'total_amount',v_order.total_amount,'checkout_amount',v_order.checkout_amount,
        'checkout_fee_amount',v_order.checkout_fee_amount,
        'currency',v_order.currency,'payment_method',v_order.payment_method,
        'payment_status',v_order.payment_status,'expires_at',v_order.expires_at,
        'event_title',v_event.title,'ticket_type_name',v_type.name
    );
end;
$function$


CREATE OR REPLACE FUNCTION public.oria_commerce_ticketing_monerails_payment_attempt_create_v1(p_order_id uuid, p_provider_reference uuid, p_checkout_amount bigint, p_customer_fee_amount bigint)
 RETURNS jsonb
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO 'pg_catalog', 'public'
AS $function$
declare
    v_order public.oria_commerce_ticket_orders%rowtype;
    v_attempt public.oria_commerce_ticketing_payment_attempts%rowtype;
begin
    select * into v_order from public.oria_commerce_ticket_orders o
     where o.id=p_order_id for update;
    if not found then raise exception 'Ticket order not found' using errcode='P0002'; end if;
    if not exists (
        select 1 from public.oria_commerce_ticketing_marketplace_events m
         where m.event_id=v_order.event_id and m.business_id=v_order.business_id
    ) then
        raise exception 'Order is outside the standalone marketplace' using errcode='42501';
    end if;
    if v_order.payment_status<>'pending_payment'
       or v_order.checkout_amount<>p_checkout_amount
       or v_order.checkout_fee_amount<>p_customer_fee_amount then
        raise exception 'Order is not ready for a Monerails collection' using errcode='55000';
    end if;

    insert into public.oria_commerce_ticketing_payment_attempts (
        order_id,provider,provider_reference,checkout_amount,customer_fee_amount
    ) values (
        p_order_id,'monerails',p_provider_reference,p_checkout_amount,p_customer_fee_amount
    ) returning * into v_attempt;

    return to_jsonb(v_attempt);
end;
$function$


CREATE OR REPLACE FUNCTION public.oria_commerce_ticketing_monerails_collection_complete_v1(p_provider_reference uuid, p_provider_transaction_uuid uuid, p_collected_amount bigint, p_provider_fee_amount bigint, p_provider_net_amount bigint)
 RETURNS jsonb
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO 'pg_catalog', 'public'
AS $function$
declare
    v_attempt public.oria_commerce_ticketing_payment_attempts%rowtype;
    v_order public.oria_commerce_ticket_orders%rowtype;
    v_owner uuid;
    v_validation jsonb;
begin
    select * into v_attempt
      from public.oria_commerce_ticketing_payment_attempts a
     where a.provider_reference=p_provider_reference
     for update;
    if not found then raise exception 'Monerails collection reference not found' using errcode='P0002'; end if;

    if v_attempt.status='completed' then
        return jsonb_build_object('status','completed','duplicate',true,'order_id',v_attempt.order_id);
    end if;
    if v_attempt.status in ('failed','cancelled') then
        raise exception 'Monerails collection already has a terminal failure status' using errcode='55000';
    end if;

    select * into v_order from public.oria_commerce_ticket_orders o
     where o.id=v_attempt.order_id for update;
    if not found then raise exception 'Ticket order not found' using errcode='P0002'; end if;

    if p_collected_amount is null or p_collected_amount<>v_attempt.checkout_amount
       or p_provider_fee_amount is null or p_provider_fee_amount<0
       or p_provider_net_amount is null
       or p_provider_net_amount<>p_collected_amount-p_provider_fee_amount
       or p_provider_net_amount<>v_order.total_amount then
        update public.oria_commerce_ticketing_payment_attempts
           set status='ambiguous',failure_note='Montant encaissé, frais ou montant net différents du devis enregistré.',updated_at=now()
         where id=v_attempt.id;
        return jsonb_build_object('status','ambiguous','reason','amount_mismatch','order_id',v_order.id);
    end if;

    if v_order.payment_status not in ('pending_payment','payment_submitted')
       or (v_order.expires_at is not null and v_order.expires_at<now()) then
        update public.oria_commerce_ticketing_payment_attempts
           set status='ambiguous',failure_note='Paiement confirmé après expiration ou changement d’état de la commande.',updated_at=now()
         where id=v_attempt.id;
        return jsonb_build_object('status','ambiguous','reason','order_not_fulfillable','order_id',v_order.id);
    end if;

    select b.owner_user_id into v_owner
      from public.oria_commerce_businesses b
     where b.id=v_order.business_id;
    if v_owner is null then raise exception 'Organizer owner not found' using errcode='P0002'; end if;

    -- Reuse the same privileged validation path as the manual workflow. Its
    -- status transition fires C21 and issues tickets exactly once.
    select public.oria_commerce_order_validate_payment_v1(
        v_owner,v_order.event_id,v_order.id,p_provider_transaction_uuid::text,
        'Paiement Monerails confirmé par webhook signé'
    ) into v_validation;

    perform public.oria_commerce_ticketing_provider_fee_set_v1(
        v_order.id,p_provider_fee_amount
    );

    update public.oria_commerce_ticketing_payment_attempts
       set provider_transaction_uuid=coalesce(provider_transaction_uuid,p_provider_transaction_uuid),
           provider_fee_amount=p_provider_fee_amount,
           provider_net_amount=p_provider_net_amount,
           status='completed',failure_note=null,updated_at=now()
     where id=v_attempt.id;

    return jsonb_build_object(
        'status','completed','duplicate',false,
        'order_id',v_order.id,'event_id',v_order.event_id,
        'owner_user_id',v_owner,'validation',v_validation
    );
end;
$function$


CREATE OR REPLACE FUNCTION public.oria_commerce_ticketing_monerails_collection_failed_v1(p_provider_reference uuid, p_failed_status text, p_failure_note text)
 RETURNS jsonb
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO 'pg_catalog', 'public'
AS $function$
declare
    v_attempt public.oria_commerce_ticketing_payment_attempts%rowtype;
begin
    if p_failed_status not in ('failed','cancelled') then
        raise exception 'Invalid collection failure status' using errcode='22023';
    end if;
    select * into v_attempt
      from public.oria_commerce_ticketing_payment_attempts a
     where a.provider_reference=p_provider_reference
     for update;
    if not found then raise exception 'Monerails collection reference not found' using errcode='P0002'; end if;
    if v_attempt.status='completed' then
        return jsonb_build_object('status','completed','ignored',true);
    end if;

    update public.oria_commerce_ticketing_payment_attempts
       set status=p_failed_status,
           failure_note=left(coalesce(nullif(btrim(p_failure_note),''),'Monerails collection failed'),1000),
           updated_at=now()
     where id=v_attempt.id;

    update public.oria_commerce_ticket_orders
       set payment_status='rejected',updated_at=now()
     where id=v_attempt.order_id
       and payment_status in ('pending_payment','payment_submitted');

    return jsonb_build_object('status',p_failed_status,'order_id',v_attempt.order_id);
end;
$function$


CREATE OR REPLACE FUNCTION public.oria_commerce_ticketing_monerails_payout_prepare_v1(p_user_id uuid, p_business_id uuid, p_amount bigint, p_provider_fee_amount bigint, p_total_debit_amount bigint, p_payout_operator text, p_payout_phone text, p_payout_recipient_name text, p_provider_reference uuid)
 RETURNS jsonb
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO 'pg_catalog', 'public'
AS $function$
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
       or p_payout_operator not in ('airtel_money','moov_money')
       or p_payout_phone is null or p_payout_phone !~ '^\+241[0-9]{8}$'
       or p_payout_recipient_name is null or char_length(btrim(p_payout_recipient_name)) not between 2 and 80
       or p_provider_reference is null then
        raise exception 'Invalid Monerails payout details' using errcode='22023';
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
        business_id,provider,amount,currency,payout_operator,payout_phone,payout_recipient_name,status,
        requested_by_user_id,provider_reference,provider_fee_amount,total_debit_amount
    ) values (
        p_business_id,'monerails',p_amount,'XAF',p_payout_operator,p_payout_phone,p_payout_recipient_name,'processing',
        p_user_id,p_provider_reference::text,p_provider_fee_amount,p_total_debit_amount
    ) returning * into v_request;

    insert into public.oria_commerce_ticketing_ledger_entries (
        entry_key,account_type,entry_type,business_id,payout_request_id,
        amount,currency,description
    ) values (
        'payout:'||v_request.id::text||':reserved','organizer','payout_reserved',
        p_business_id,v_request.id,-p_total_debit_amount,'XAF',
        'Montant du retrait et frais Monerails réservés'
    );

    return jsonb_build_object(
        'request',to_jsonb(v_request),
        'available_balance',v_available-p_total_debit_amount
    );
end;
$function$


CREATE OR REPLACE FUNCTION public.oria_commerce_ticketing_monerails_payout_started_v1(p_provider_reference uuid, p_provider_transaction_uuid uuid, p_provider_fee_amount bigint)
 RETURNS jsonb
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO 'pg_catalog', 'public'
AS $function$
declare
    v_request public.oria_commerce_ticketing_payout_requests%rowtype;
    v_fee_delta bigint;
begin
    select * into v_request
      from public.oria_commerce_ticketing_payout_requests r
     where r.provider_reference=p_provider_reference::text
     for update;
    if not found then raise exception 'Monerails payout request not found' using errcode='P0002'; end if;
    if v_request.status not in ('processing','ambiguous','completed','failed') then
        raise exception 'Monerails payout request has invalid state' using errcode='55000';
    end if;
    if v_request.status not in ('failed','cancelled') then
        if p_provider_fee_amount is null or p_provider_fee_amount<0 then
            raise exception 'Invalid Monerails payout fee' using errcode='22023';
        end if;
        v_fee_delta := p_provider_fee_amount-v_request.provider_fee_amount;
        update public.oria_commerce_ticketing_payout_requests
           set provider_transaction_uuid=coalesce(provider_transaction_uuid,p_provider_transaction_uuid),
               provider_fee_amount=p_provider_fee_amount,
               total_debit_amount=amount+p_provider_fee_amount,
               updated_at=now()
         where id=v_request.id returning * into v_request;

        if v_fee_delta<>0 then
            insert into public.oria_commerce_ticketing_ledger_entries (
                entry_key,account_type,entry_type,business_id,payout_request_id,
                amount,currency,description
            ) values (
                'payout:'||v_request.id::text||':fee_adjustment','organizer','payout_fee_adjustment',
                v_request.business_id,v_request.id,-v_fee_delta,'XAF',
                'Ajustement des frais réels Monerails après confirmation du payout'
            ) on conflict (entry_key) do update set amount=excluded.amount, description=excluded.description;
            if v_request.status='completed' then
                update public.oria_commerce_ticketing_ledger_entries
                   set amount=v_request.total_debit_amount,
                       description='Reversement Monerails confirmé, montant et frais réels inclus'
                 where entry_key='payout:'||v_request.id::text||':clearing';
            end if;
        end if;
    end if;
    return to_jsonb(v_request);
end;
$function$


CREATE OR REPLACE FUNCTION public.oria_commerce_ticketing_monerails_payout_failed_v1(p_provider_reference uuid, p_failure_status text, p_failure_note text)
 RETURNS jsonb
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO 'pg_catalog', 'public'
AS $function$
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
    if not found then raise exception 'Monerails payout request not found' using errcode='P0002'; end if;
    if v_request.status='completed' then
        return jsonb_build_object('status','completed','ignored',true,'payout_request_id',v_request.id);
    end if;
    if v_request.status in ('failed','cancelled') then
        return jsonb_build_object('status',v_request.status,'duplicate',true,'payout_request_id',v_request.id);
    end if;

    update public.oria_commerce_ticketing_payout_requests
       set status=p_failure_status,
           admin_note=left(coalesce(nullif(btrim(p_failure_note),''),'Échec du reversement Monerails'),1000),
           updated_at=now()
     where id=v_request.id returning * into v_request;

    insert into public.oria_commerce_ticketing_ledger_entries (
        entry_key,account_type,entry_type,business_id,payout_request_id,
        amount,currency,description
    ) values (
        'payout:'||v_request.id::text||':released','organizer','payout_released',
        v_request.business_id,v_request.id,v_request.total_debit_amount,'XAF',
        'Réservation libérée après échec définitif du payout Monerails'
    ) on conflict (entry_key) do update set amount=excluded.amount, description=excluded.description;

    return jsonb_build_object(
        'status',p_failure_status,'payout_request_id',v_request.id,
        'released_amount',v_request.total_debit_amount
    );
end;
$function$


CREATE OR REPLACE FUNCTION public.oria_commerce_ticketing_monerails_payout_ambiguous_v1(p_provider_reference uuid, p_admin_note text)
 RETURNS jsonb
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO 'pg_catalog', 'public'
AS $function$
declare
    v_request public.oria_commerce_ticketing_payout_requests%rowtype;
begin
    select * into v_request
      from public.oria_commerce_ticketing_payout_requests r
     where r.provider_reference=p_provider_reference::text
     for update;
    if not found then raise exception 'Monerails payout request not found' using errcode='P0002'; end if;
    if v_request.status not in ('completed','failed','cancelled') then
        update public.oria_commerce_ticketing_payout_requests
           set status='ambiguous',
               admin_note=left(coalesce(nullif(btrim(p_admin_note),''),'Réponse Monerails incertaine ; rapprochement nécessaire.'),1000),
               updated_at=now()
         where id=v_request.id returning * into v_request;
    end if;
    return to_jsonb(v_request);
end;
$function$


CREATE OR REPLACE FUNCTION public.oria_commerce_ticketing_monerails_payout_complete_v1(p_provider_reference uuid, p_provider_transaction_uuid uuid, p_transferred_amount bigint)
 RETURNS jsonb
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO 'pg_catalog', 'public'
AS $function$
declare
    v_request public.oria_commerce_ticketing_payout_requests%rowtype;
begin
    select * into v_request
      from public.oria_commerce_ticketing_payout_requests r
     where r.provider_reference=p_provider_reference::text
     for update;
    if not found then raise exception 'Monerails payout request not found' using errcode='P0002'; end if;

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
        'Reversement Monerails confirmé, frais prestataire inclus'
    ) on conflict (entry_key) do update set amount=excluded.amount, description=excluded.description;

    return jsonb_build_object(
        'status','completed','duplicate',false,'payout_request_id',v_request.id,
        'amount',v_request.amount,'provider_fee_amount',v_request.provider_fee_amount,
        'total_debit_amount',v_request.total_debit_amount
    );
end;
$function$


revoke all on function public.oria_commerce_ticketing_monerails_payment_attempt_create_v1(uuid, uuid, bigint, bigint) from public, anon, authenticated;
grant execute on function public.oria_commerce_ticketing_monerails_payment_attempt_create_v1(uuid, uuid, bigint, bigint) to service_role;
revoke all on function public.oria_commerce_ticketing_monerails_collection_complete_v1(uuid, uuid, bigint, bigint, bigint) from public, anon, authenticated;
grant execute on function public.oria_commerce_ticketing_monerails_collection_complete_v1(uuid, uuid, bigint, bigint, bigint) to service_role;
revoke all on function public.oria_commerce_ticketing_monerails_collection_failed_v1(uuid, text, text) from public, anon, authenticated;
grant execute on function public.oria_commerce_ticketing_monerails_collection_failed_v1(uuid, text, text) to service_role;
revoke all on function public.oria_commerce_ticketing_monerails_payout_prepare_v1(uuid, uuid, bigint, bigint, bigint, text, text, text, uuid) from public, anon, authenticated;
grant execute on function public.oria_commerce_ticketing_monerails_payout_prepare_v1(uuid, uuid, bigint, bigint, bigint, text, text, text, uuid) to service_role;
revoke all on function public.oria_commerce_ticketing_monerails_payout_started_v1(uuid, uuid, bigint) from public, anon, authenticated;
grant execute on function public.oria_commerce_ticketing_monerails_payout_started_v1(uuid, uuid, bigint) to service_role;
revoke all on function public.oria_commerce_ticketing_monerails_payout_failed_v1(uuid, text, text) from public, anon, authenticated;
grant execute on function public.oria_commerce_ticketing_monerails_payout_failed_v1(uuid, text, text) to service_role;
revoke all on function public.oria_commerce_ticketing_monerails_payout_ambiguous_v1(uuid, text) from public, anon, authenticated;
grant execute on function public.oria_commerce_ticketing_monerails_payout_ambiguous_v1(uuid, text) to service_role;
revoke all on function public.oria_commerce_ticketing_monerails_payout_complete_v1(uuid, uuid, bigint) from public, anon, authenticated;
grant execute on function public.oria_commerce_ticketing_monerails_payout_complete_v1(uuid, uuid, bigint) to service_role;


CREATE OR REPLACE FUNCTION public.oria_commerce_ticketing_monerails_collection_get_for_token_v1(p_access_token_sha256 text)
RETURNS jsonb
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path TO 'pg_catalog', 'public'
AS $function$
declare
    v_order_id uuid;
    v_transaction_id uuid;
    v_attempt_status text;
begin
    if p_access_token_sha256 is null or p_access_token_sha256 !~ '^[0-9a-f]{64}$' then
        raise exception 'Invalid order access token' using errcode='22023';
    end if;
    select o.id, a.provider_transaction_uuid, a.status
      into v_order_id, v_transaction_id, v_attempt_status
      from public.oria_commerce_ticket_orders o
      join public.oria_commerce_ticketing_payment_attempts a on a.order_id=o.id
     where o.access_token_sha256=p_access_token_sha256
       and a.provider='monerails'
     order by a.created_at desc
     limit 1;
    if not found or v_transaction_id is null then
        raise exception 'Monerails collection not available for this order' using errcode='P0002';
    end if;
    if v_attempt_status in ('completed','failed','cancelled') then
        raise exception 'Monerails collection is already in a terminal state' using errcode='55000';
    end if;
    return jsonb_build_object(
        'order_id',v_order_id,
        'provider_transaction_uuid',v_transaction_id,
        'status',v_attempt_status
    );
end;
$function$;

revoke all on function public.oria_commerce_ticketing_monerails_collection_get_for_token_v1(text) from public, anon, authenticated;
grant execute on function public.oria_commerce_ticketing_monerails_collection_get_for_token_v1(text) to service_role;
