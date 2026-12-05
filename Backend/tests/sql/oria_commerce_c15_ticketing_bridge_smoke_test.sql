-- C15 smoke: ticket orders become universal operations and payments,
-- confirmed orders create one C14 receipt, manual orders have secure access,
-- Commerce email claims are idempotent/retryable, refunds reach the C14 ledger.
begin;

do $c15$
declare
    v_owner constant uuid := 'c1515151-5151-4151-8151-c15151515151';
    v_business_id uuid;
    v_event_id uuid;
    v_type_id uuid;
    v_order jsonb;
    v_order_id uuid;
    v_operation_id uuid;
    v_payment_id uuid;
    v_document_id uuid;
    v_document_email_claim jsonb;
    v_document_email_again jsonb;
    v_document_email_finish jsonb;
    v_validated jsonb;
    v_operation jsonb;
    v_public_order jsonb;
    v_public_document jsonb;
    v_claim jsonb;
    v_again jsonb;
    v_retry jsonb;
    v_finish jsonb;
    v_refund jsonb;
    v_receipt_count integer;
    v_payment_count integer;
    v_ticket_count integer;
    v_hash text := repeat('a',64);
begin
    insert into auth.users (id,email,email_confirmed_at,phone,phone_confirmed_at)
    values (v_owner,'c15-owner@example.test',now(),'+24106000151',now())
    on conflict (id) do nothing;

    select (public.oria_commerce_create_business_v1(
        v_owner,'ORIA C15 Billetterie','activité ticketing',null,'events','GA','XAF','Africa/Libreville'
    )->>'id')::uuid into v_business_id;

    select public.oria_commerce_event_create_v1(
        v_owner,v_business_id,'c15-ticketing-smoke','ORIA C15 Test Event',
        'Événement de test C15','Libreville',
        now()+interval '7 days',now()+interval '7 days 4 hours',
        now()-interval '1 day',now()+interval '6 days',
        '+24107000151','+24106000151','Transfère puis indique les informations de ton paiement.'
    ) into v_order;

    v_event_id := (v_order->>'id')::uuid;
    select (public.oria_commerce_ticket_type_create_v1(
        v_owner,v_event_id,'Entrée C15',null,12000,20
    )->>'id')::uuid into v_type_id;

    -- Manual ticket sale has an e-mail and a digest-only access key.
    select public.oria_commerce_order_create_manual_v3(
        v_owner,v_event_id,v_type_id,2,'Jean Mba','+24106000199',
        'jean.mba@example.test','cash',null,null,'Vente au guichet',v_hash
    ) into v_order;
    v_order_id := (v_order->>'id')::uuid;
    if v_order ? 'access_token_sha256' then
        raise exception 'C15 manual create response must not expose token hash';
    end if;
    if v_order->>'buyer_email' <> 'jean.mba@example.test' then
        raise exception 'C15 manual buyer e-mail must be normalized and stored';
    end if;
    if v_order->>'payment_status' <> 'pending_payment' then
        raise exception 'C15 manual cash order starts awaiting explicit cashier confirmation';
    end if;

    select o.id,p.id into v_operation_id,v_payment_id
      from public.oria_commerce_ticket_orders t
      join public.oria_commerce_operations o on o.id=t.commerce_operation_id and o.business_id=t.business_id
      join public.oria_commerce_payments p on p.id=t.commerce_payment_id and p.business_id=t.business_id
     where t.id=v_order_id;
    if v_operation_id is null or v_payment_id is null then
        raise exception 'C15 ticket order must be linked to universal operation and payment';
    end if;
    select * into v_operation from public.oria_commerce_operation_get_v1(
        v_owner,v_business_id,v_operation_id
    );
    if (v_operation->>'total_amount')::bigint <> 24000
       or (v_operation->>'amount_paid')::bigint <> 0
       or (v_operation->>'balance_due')::bigint <> 24000 then
        raise exception 'C15 pending ticket order should create 24000 XAF operation with unpaid balance';
    end if;
    if (select p.status from public.oria_commerce_payments p where p.id=v_payment_id) <> 'pending' then
        raise exception 'C15 pending cash order must create pending payment ledger row';
    end if;

    -- The token already allows secure order lookup before payment, but tickets stay hidden.
    select public.oria_commerce_public_order_get_v1(v_hash) into v_public_order;
    if v_public_order->'order'->>'payment_status' <> 'pending_payment'
       or jsonb_array_length(v_public_order->'tickets') <> 0 then
        raise exception 'C15 manual order access must show state but withhold unpaid QR tickets';
    end if;
    if v_public_order ? 'business_id' or v_public_order ? 'customer_id' then
        raise exception 'C15 public order response must not expose tenant/customer internals';
    end if;

    -- Cash collection is counted only after the organizer explicitly confirms it.
    select public.oria_commerce_order_validate_payment_v1(
        v_owner,v_event_id,v_order_id,null,'Espèces reçues au guichet.'
    ) into v_validated;
    if v_validated->>'payment_status' <> 'paid' then
        raise exception 'C15 manual cash validation should issue tickets';
    end if;
    if jsonb_array_length(v_validated->'tickets') <> 2 then
        raise exception 'C15 expected two QR tickets from quantity two';
    end if;

    select * into v_operation from public.oria_commerce_operation_get_v1(
        v_owner,v_business_id,v_operation_id
    );
    if (v_operation->>'amount_paid')::bigint <> 24000
       or (v_operation->>'balance_due')::bigint <> 0 then
        raise exception 'C15 confirmed ticket payment must update universal paid/balance figures';
    end if;
    select count(*) into v_receipt_count
      from public.oria_commerce_documents d
     where d.business_id=v_business_id and d.operation_id=v_operation_id
       and d.payment_id=v_payment_id and d.document_type='receipt';
    if v_receipt_count <> 1 then
        raise exception 'C15 confirmed ticket payment must create exactly one universal receipt';
    end if;
    select d.id into v_document_id
      from public.oria_commerce_documents d
     where d.business_id=v_business_id and d.payment_id=v_payment_id and d.document_type='receipt';
    select public.oria_commerce_document_email_delivery_claim_v1(
        v_owner,v_business_id,v_document_id,null
    ) into v_document_email_claim;
    if v_document_email_claim->>'status' <> 'claimed'
       or v_document_email_claim->>'recipient_email' <> 'jean.mba@example.test' then
        raise exception 'C15 generic receipt delivery should resolve the CRM email identity';
    end if;
    select public.oria_commerce_document_email_delivery_claim_v1(
        v_owner,v_business_id,v_document_id,null
    ) into v_document_email_again;
    if v_document_email_again->>'status' <> 'already_sending' then
        raise exception 'C15 generic receipt email claim must prevent duplicates';
    end if;
    select public.oria_commerce_document_email_delivery_finish_v1(
        v_owner,v_business_id,v_document_id,true,null
    ) into v_document_email_finish;
    if v_document_email_finish->>'status' <> 'sent' then
        raise exception 'C15 generic receipt email delivery should be persisted';
    end if;
    select public.oria_commerce_document_public_get_v1(v_hash) into v_public_document;
    if v_public_document->>'document_type' <> 'receipt' then
        raise exception 'C15 buyer token must also unlock the associated receipt PDF';
    end if;

    select public.oria_commerce_public_order_get_v1(v_hash) into v_public_order;
    if v_public_order->'order'->>'payment_status' <> 'paid'
       or jsonb_array_length(v_public_order->'tickets') <> 2 then
        raise exception 'C15 secure public order should expose tickets only once paid';
    end if;

    -- First e-mail claim is exclusive, a second concurrent/replayed claim is denied.
    select public.oria_commerce_ticket_email_delivery_claim_v1(
        v_owner,v_event_id,v_order_id
    ) into v_claim;
    if v_claim->>'status' <> 'claimed'
       or v_claim->>'recipient_email' <> 'jean.mba@example.test' then
        raise exception 'C15 e-mail outbox must claim the buyer address after payment';
    end if;
    select public.oria_commerce_ticket_email_delivery_claim_v1(
        v_owner,v_event_id,v_order_id
    ) into v_again;
    if v_again->>'status' <> 'already_sending' then
        raise exception 'C15 duplicate e-mail claim must not send twice';
    end if;

    select public.oria_commerce_ticket_email_delivery_finish_v1(
        v_owner,v_event_id,v_order_id,false,'Simulated Brevo outage'
    ) into v_finish;
    if v_finish->>'status' <> 'failed' then
        raise exception 'C15 failed Brevo attempt must be persisted for retry';
    end if;

    select public.oria_commerce_ticket_email_delivery_claim_v1(
        v_owner,v_event_id,v_order_id
    ) into v_retry;
    if v_retry->>'status' <> 'claimed' then
        raise exception 'C15 failed e-mail delivery must be retryable';
    end if;
    select public.oria_commerce_ticket_email_delivery_finish_v1(
        v_owner,v_event_id,v_order_id,true,null
    ) into v_finish;
    if v_finish->>'status' <> 'sent' then
        raise exception 'C15 successful e-mail attempt must be recorded';
    end if;
    select public.oria_commerce_ticket_email_delivery_claim_v1(
        v_owner,v_event_id,v_order_id
    ) into v_again;
    if v_again->>'status' <> 'already_sent' then
        raise exception 'C15 sent delivery must remain idempotent';
    end if;

    -- Full ticket refund becomes a confirmed refund movement in the C14 ledger.
    select public.oria_commerce_order_refund_v1(
        v_owner,v_event_id,v_order_id,'Annulation et remboursement intégral.'
    ) into v_refund;
    if v_refund->>'payment_status' <> 'refunded' then
        raise exception 'C15 refund must update ticket order state';
    end if;
    select * into v_operation from public.oria_commerce_operation_get_v1(
        v_owner,v_business_id,v_operation_id
    );
    if (v_operation->>'amount_paid')::bigint <> 0
       or (v_operation->>'balance_due')::bigint <> 24000
       or v_operation->>'status' <> 'cancelled' then
        raise exception 'C15 ticket refund must reduce net paid and cancel operation';
    end if;
    select count(*) into v_payment_count
      from public.oria_commerce_payments p
     where p.business_id=v_business_id and p.operation_id=v_operation_id
       and p.direction='refund' and p.status='confirmed';
    if v_payment_count <> 1 then
        raise exception 'C15 a full refund must create one confirmed refund ledger row';
    end if;
    select count(*) into v_ticket_count from public.oria_commerce_tickets t
     where t.order_id=v_order_id and t.status='refunded';
    if v_ticket_count <> 2 then
        raise exception 'C15 refund should invalidate all unscanned tickets';
    end if;
end;
$c15$;

do $acl$
begin
    if has_function_privilege('anon',
        'public.oria_commerce_order_create_manual_v3(uuid,uuid,uuid,integer,text,text,text,text,text,text,text,text)',
        'EXECUTE') then
        raise exception 'C15 anon must not execute private manual ticket v3 RPC';
    end if;
    if not has_function_privilege('service_role',
        'public.oria_commerce_order_create_manual_v3(uuid,uuid,uuid,integer,text,text,text,text,text,text,text,text)',
        'EXECUTE') then
        raise exception 'C15 service_role must execute private manual ticket v3 RPC';
    end if;
    if has_table_privilege('authenticated','public.oria_commerce_ticket_email_deliveries','SELECT') then
        raise exception 'C15 authenticated must not read ticket e-mail delivery state';
    end if;
    if has_function_privilege('anon',
        'public.oria_commerce_document_email_delivery_claim_v1(uuid,uuid,uuid,text)',
        'EXECUTE') then
        raise exception 'C15 anon must not execute generic receipt email claim RPC';
    end if;
    if has_table_privilege('authenticated','public.oria_commerce_document_email_deliveries','SELECT') then
        raise exception 'C15 authenticated must not read generic receipt delivery state';
    end if;
end;
$acl$;

rollback;
