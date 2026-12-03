-- C11 PostgreSQL smoke test: payer identity is stored at reservation,
-- then the visitor confirms only that the Mobile Money transfer was made.
begin;

do $c11$
declare
    v_owner constant uuid := 'c11c11c1-c011-4c11-8c11-c11c11c11c01';
    v_token_hash constant text := repeat('a',64);
    v_buyer_phone constant text := '+24106000111';
    v_payer_name constant text := 'Aline Moussavou';
    v_payer_phone constant text := '+24107700111';
    v_business_id uuid;
    v_event_id uuid;
    v_ticket_type_id uuid;
    v_existing_customer_id uuid;
    v_order jsonb;
    v_submitted jsonb;
    v_order_id uuid;
    v_order_customer_id uuid;
begin
    insert into auth.users (id,email,email_confirmed_at,phone,phone_confirmed_at)
    values (v_owner,'c11-owner@example.test',now(),'+24106000101',now());

    select (public.oria_commerce_create_business_v1(
        v_owner,'C11 payer reservation smoke',null,null,'events','GA','XAF','Africa/Libreville'
    )->>'id')::uuid into v_business_id;

    -- A customer already known through WhatsApp must be reused by the new web reservation.
    insert into public.oria_commerce_customers (
        business_id,display_name,source_channel,created_by_user_id
    ) values (
        v_business_id,'Client WhatsApp C11','whatsapp',v_owner
    ) returning id into v_existing_customer_id;

    insert into public.oria_commerce_customer_identities (
        business_id,customer_id,channel,identity_type,value_display,value_normalized,
        is_primary,created_by_user_id
    ) values (
        v_business_id,v_existing_customer_id,'whatsapp','phone',
        v_buyer_phone,v_buyer_phone,true,v_owner
    );

    select (public.oria_commerce_event_create_v1(
        v_owner,v_business_id,'c11-payer-event','C11 Payer Test',
        'Event used to validate payer capture at reservation','Libreville',
        now()+interval '7 days',now()+interval '7 days 3 hours',
        now()-interval '1 day',now()+interval '6 days',
        '+24107700001','+24106000001','Transfert Airtel ou Moov.'
    )->>'id')::uuid into v_event_id;

    select (public.oria_commerce_ticket_type_create_v1(
        v_owner,v_event_id,'Standard','Accès standard',3500,20
    )->>'id')::uuid into v_ticket_type_id;

    perform public.oria_commerce_event_set_status_v1(v_owner,v_event_id,'published');

    v_order:=public.oria_commerce_public_order_create_v2(
        'c11-payer-event',v_ticket_type_id,2,
        'Client WhatsApp C11',v_buyer_phone,null,
        v_payer_name,v_payer_phone,
        'airtel_money',v_token_hash
    );
    v_order_id:=(v_order->>'id')::uuid;

    if v_order->>'payment_status'<>'pending_payment' then
        raise exception 'C11 reservation must remain pending payment';
    end if;
    if v_order->>'payer_name'<>v_payer_name or v_order->>'payer_phone'<>v_payer_phone then
        raise exception 'C11 did not return the payer identity captured at reservation';
    end if;

    select customer_id into v_order_customer_id
      from public.oria_commerce_ticket_orders where id=v_order_id;
    if v_order_customer_id is distinct from v_existing_customer_id then
        raise exception 'C11 reservation did not reuse the existing WhatsApp CRM profile';
    end if;

    if (select count(*) from public.oria_commerce_customer_identities
         where business_id=v_business_id and customer_id=v_existing_customer_id
           and identity_type='phone' and value_normalized=v_buyer_phone)<>2 then
        raise exception 'C11 did not preserve both web and WhatsApp buyer identities';
    end if;

    v_submitted:=public.oria_commerce_public_order_mark_payment_submitted_v3(v_token_hash);
    if v_submitted->>'payment_status'<>'payment_submitted'
       or v_submitted->>'payer_name'<>v_payer_name
       or v_submitted->>'payer_phone'<>v_payer_phone then
        raise exception 'C11 final transfer confirmation did not retain the stored payer identity';
    end if;

    if (select count(*) from public.oria_commerce_customer_activities
         where business_id=v_business_id and customer_id=v_existing_customer_id
           and subject='Coordonnées Mobile Money communiquées'
           and position(v_payer_name in content)>0
           and position(v_payer_phone in content)>0)<>1 then
        raise exception 'C11 CRM timeline does not contain the saved payer identity';
    end if;
end;
$c11$;

rollback;
select 'ORIA Commerce C11 payer reservation smoke test: PASS' as result;
