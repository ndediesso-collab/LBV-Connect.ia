-- ORIA Commerce / Assistant C9: unified identity, mobile-money payer details,
-- event-to-assistant selection and CRM ticket-history smoke test.
-- Runs only on disposable PostgreSQL in CI. All fixture rows are rolled back.
begin;

do $c9$
declare
    v_owner constant uuid := 'c9c9c9c9-c9c9-49c9-89c9-c9c9c9c9c901';
    v_assistant constant uuid := 'c9c9c9c9-c9c9-49c9-89c9-c9c9c9c9c902';
    v_conversation constant uuid := 'c9c9c9c9-c9c9-49c9-89c9-c9c9c9c9c903';
    v_request constant uuid := 'c9c9c9c9-c9c9-49c9-89c9-c9c9c9c9c904';
    v_token constant text := repeat('c',64);
    v_access_hash constant text := repeat('d',64);
    v_unlinked_access_hash constant text := repeat('e',64);
    v_unlinked_order_id uuid;
    v_unlinked_bridge_denied boolean := false;
    v_payer_name constant text := 'Aline Moussavou';
    v_payer_phone constant text := '+24106000999';
    v_business_id uuid;
    v_event_id uuid;
    v_ticket_type_id uuid;
    v_web_customer uuid;
    v_whatsapp_customer uuid;
    v_visitor_profile jsonb;
    v_identity_result jsonb;
    v_order jsonb;
    v_submitted jsonb;
    v_confirmed jsonb;
    v_manual_order jsonb;
    v_events jsonb;
    v_links jsonb;
    v_order_id uuid;
    v_order_customer_id uuid;
    v_customer_count integer;
begin
    insert into auth.users (id,email,email_confirmed_at,phone,phone_confirmed_at)
    values (v_owner,'c9-owner@example.test',now(),'+24106000901',now());

    select (public.oria_commerce_create_business_v1(
        v_owner,'ORIA C9 Commerce smoke',null,null,'events','GA','XAF','Africa/Libreville'
    )->>'id')::uuid into v_business_id;

    insert into public.oria_assistants (
        id,owner_user_id,name,slug,is_public,commerce_business_id
    ) values (
        v_assistant,v_owner,'Assistant C9','assistant-c9-smoke',true,v_business_id
    );

    insert into public.oria_assistant_conversations (
        id,assistant_id,owner_user_id,visitor_token_hash,visitor_channel
    ) values (
        v_conversation,v_assistant,v_owner,v_token,'whatsapp'
    );

    -- Same customer identity arrives through web and WhatsApp. Resolving either
    -- channel must leave one canonical CRM row with both identities attached.
    insert into public.oria_commerce_customers (
        business_id,display_name,source_channel,created_by_user_id
    ) values (
        v_business_id,'Client C9 Web','web',v_owner
    ) returning id into v_web_customer;

    insert into public.oria_commerce_customer_identities (
        business_id,customer_id,channel,identity_type,value_display,value_normalized,
        is_primary,created_by_user_id
    ) values (
        v_business_id,v_web_customer,'web','phone','+24106000999','+24106000999',true,v_owner
    );

    insert into public.oria_commerce_customers (
        business_id,display_name,source_channel,created_by_user_id
    ) values (
        v_business_id,'Client C9 WhatsApp','whatsapp',v_owner
    ) returning id into v_whatsapp_customer;

    insert into public.oria_commerce_customer_identities (
        business_id,customer_id,channel,identity_type,value_display,value_normalized,
        is_primary,created_by_user_id
    ) values (
        v_business_id,v_whatsapp_customer,'whatsapp','phone','+24106000999','+24106000999',true,v_owner
    );

    v_identity_result:=jsonb_build_object(
        'customer_id',public.oria_commerce_customer_resolve_identity_internal_v1(
            v_business_id,v_whatsapp_customer,'whatsapp','phone',
            '+24106000999','Client C9 WhatsApp',v_owner
        )
    );

    select count(*) into v_customer_count
      from public.oria_commerce_customers
     where business_id=v_business_id
       and id in (v_web_customer,v_whatsapp_customer);
    if v_customer_count<>1 then
        raise exception 'C9 same-phone cross-channel customer merge failed';
    end if;

    if (select count(*) from public.oria_commerce_customer_identities
         where business_id=v_business_id and value_normalized='+24106000999')<>2 then
        raise exception 'C9 did not preserve the web and WhatsApp identity rows';
    end if;

    -- A new WhatsApp conversation is provisioned with the correct channel,
    -- then the trusted number links it to the existing cross-channel customer.
    select public.oria_commerce_assistant_visitor_customer_upsert_v1(
        v_owner,v_assistant,v_business_id,v_conversation,v_token
    ) into v_visitor_profile;

    if not exists (
        select 1 from public.oria_commerce_customers c
         where c.id=(v_visitor_profile->>'customer_id')::uuid
           and c.source_channel='whatsapp'
    ) then
        raise exception 'C9 visitor upsert did not preserve WhatsApp source channel';
    end if;

    select public.oria_commerce_assistant_customer_identity_resolve_v1(
        v_owner,v_assistant,v_business_id,v_conversation,v_token,
        'whatsapp','Client C9 WhatsApp',null,'+24106000999'
    ) into v_identity_result;

    if (v_identity_result->>'customer_id')::uuid <>
       (select commerce_customer_id from public.oria_assistant_conversations where id=v_conversation) then
        raise exception 'C9 visitor identity did not update the conversation customer';
    end if;

    -- Create a published ticket event. It must not appear in the public
    -- Assistant shop until the owner explicitly links it to that Assistant.
    select (public.oria_commerce_event_create_v1(
        v_owner,v_business_id,'c9-assistant-event','After School Party',
        'Billetterie de test C9','Mindoumbé 3, Libreville',
        now()+interval '7 days',now()+interval '7 days 4 hours',
        now()-interval '1 day',now()+interval '6 days',
        '+241077379848','+24106000000','Airtel Money ou Moov Money uniquement.'
    )->>'id')::uuid into v_event_id;

    select (public.oria_commerce_ticket_type_create_v1(
        v_owner,v_event_id,'Entrée standard','Accès général',3500,10
    )->>'id')::uuid into v_ticket_type_id;

    perform public.oria_commerce_event_set_status_v1(v_owner,v_event_id,'published');

    v_events:=public.oria_commerce_assistant_public_events_v1('assistant-c9-smoke');
    if jsonb_array_length(v_events)<>0 then
        raise exception 'C9 unlinked event must not appear in Assistant public shop';
    end if;

    -- Even a direct insert into the Assistant order bridge must fail before
    -- the owner has linked this event to the public Assistant shop.
    select public.oria_commerce_public_order_create_v1(
        'c9-assistant-event',v_ticket_type_id,1,'Client non lié',
        '+24106000888',null,'airtel_money',v_unlinked_access_hash
    ) into v_order;
    v_unlinked_order_id:=(v_order->>'id')::uuid;
    begin
        insert into public.oria_commerce_assistant_ticket_orders (
            assistant_id,conversation_id,business_id,event_id,order_id,
            request_id,visitor_token_sha256,payload_sha256
        ) values (
            v_assistant,v_conversation,v_business_id,v_event_id,v_unlinked_order_id,
            gen_random_uuid(),v_token,repeat('f',64)
        );
    exception when sqlstate '55000' then
        v_unlinked_bridge_denied:=true;
    end;
    if not v_unlinked_bridge_denied then
        raise exception 'C9 must reject an Assistant order bridge for an unlinked event';
    end if;

    select public.oria_commerce_event_assistant_link_set_v1(
        v_owner,v_event_id,v_assistant,true
    ) into v_links;

    v_links:=public.oria_commerce_event_assistant_links_list_v1(v_owner,v_event_id);
    if not exists (
        select 1 from jsonb_array_elements(v_links) x
         where x->>'id'=v_assistant::text and x->>'linked'='true'
    ) then
        raise exception 'C9 event-to-assistant link was not persisted';
    end if;

    v_events:=public.oria_commerce_assistant_public_events_v1('assistant-c9-smoke');
    if jsonb_array_length(v_events)<>1
       or v_events->0->>'slug'<>'c9-assistant-event' then
        raise exception 'C9 linked event is not displayed in its Assistant shop';
    end if;

    perform public.oria_commerce_event_assistant_link_set_v1(
        v_owner,v_event_id,v_assistant,false
    );
    if jsonb_array_length(public.oria_commerce_assistant_public_events_v1('assistant-c9-smoke'))<>0 then
        raise exception 'C9 unlink did not remove the event from the Assistant shop';
    end if;
    perform public.oria_commerce_event_assistant_link_set_v1(
        v_owner,v_event_id,v_assistant,true
    );

    -- A direct Commerce ticket purchase must create a CRM timeline entry even
    -- though no Assistant customer chat was involved.
    select public.oria_commerce_public_order_create_v1(
        'c9-assistant-event',v_ticket_type_id,2,'Client C9 WhatsApp',
        '+24106000999',null,'airtel_money',v_access_hash
    ) into v_order;

    v_order_id:=(v_order->>'id')::uuid;
    select customer_id into v_order_customer_id
      from public.oria_commerce_ticket_orders where id=v_order_id;
    if v_order_customer_id is null then
        raise exception 'C9 ticket order was not linked to a CRM customer';
    end if;
    if v_order->>'payment_status'<>'pending_payment' then
        raise exception 'C9 public ticket checkout did not start pending payment';
    end if;
    if not exists (
        select 1 from public.oria_commerce_customer_activities a
         where a.business_id=v_business_id
           and a.customer_id=v_order_customer_id
           and a.subject='Achat de billets'
           and position(v_order_id::text in a.content)>0
           and position('After School Party' in a.content)>0
    ) then
        raise exception 'C9 ticket purchase was not recorded in CRM history';
    end if;

    select public.oria_commerce_public_order_submit_payment_v2(
        v_access_hash,v_payer_name,v_payer_phone
    ) into v_submitted;
    if v_submitted->>'payment_status'<>'payment_submitted'
       or v_submitted->>'payer_name'<>v_payer_name
       or v_submitted->>'payer_phone'<>v_payer_phone then
        raise exception 'C9 payer name/phone submission failed';
    end if;

    if not exists (
        select 1 from public.oria_commerce_customer_activities a
         where a.business_id=v_business_id
           and a.customer_id=v_order_customer_id
           and a.subject='Coordonnées Mobile Money communiquées'
           and position(v_payer_name in a.content)>0
           and position(v_payer_phone in a.content)>0
    ) then
        raise exception 'C9 payer details were not recorded in customer history';
    end if;

    select public.oria_commerce_order_validate_payment_v1(
        v_owner,v_event_id,v_order_id,null,'Airtel Money vérifié sur le compte marchand.'
    ) into v_confirmed;
    if v_confirmed->>'payment_status'<>'paid'
       or jsonb_array_length(v_confirmed->'tickets')<>2 then
        raise exception 'C9 Mobile Money payment could not be validated without a reference';
    end if;

    if not exists (
        select 1 from public.oria_commerce_customer_activities a
         where a.business_id=v_business_id
           and a.customer_id=v_order_customer_id
           and a.subject='Paiement de billets confirmé'
           and position(v_order_id::text in a.content)>0
    ) then
        raise exception 'C9 payment confirmation was not added to customer history';
    end if;

    -- Manual Commerce sales must merge into the same CRM identity even when
    -- the previous profile originated from web/WhatsApp, and require payer data.
    select public.oria_commerce_order_create_manual_v2(
        v_owner,v_event_id,v_ticket_type_id,1,
        'Client C9 WhatsApp','+24106000999','moov_money',
        'Aline Moussavou','+24106000998',null
    ) into v_manual_order;

    if (v_manual_order->>'customer_id')::uuid<>v_order_customer_id then
        raise exception 'C9 manual sale created a duplicate CRM customer';
    end if;
    if v_manual_order->>'source'<>'manual'
       or v_manual_order->>'payment_status'<>'payment_submitted'
       or v_manual_order->>'payer_name'<>'Aline Moussavou'
       or v_manual_order->>'payer_phone'<>'+24106000998'
       or nullif(v_manual_order->>'payment_reference','') is not null then
        raise exception 'C9 manual Moov sale did not store payer identity without a transaction reference';
    end if;

    if not exists (
        select 1 from public.oria_commerce_customer_activities a
         where a.business_id=v_business_id and a.customer_id=v_order_customer_id
           and a.subject='Achat de billets'
           and position((v_manual_order->>'id') in a.content)>0
    ) then
        raise exception 'C9 manual ticket sale was not recorded in CRM history';
    end if;

    if not exists (
        select 1 from public.oria_commerce_customer_activities a
         where a.business_id=v_business_id and a.customer_id=v_order_customer_id
           and a.subject='Coordonnées Mobile Money communiquées'
           and position('Aline Moussavou' in a.content)>0
           and position('+24106000998' in a.content)>0
           and a.channel='manual'
    ) then
        raise exception 'C9 manual Mobile Money payer details were not recorded with manual channel';
    end if;
end;
$c9$;

rollback;
select 'ORIA Commerce/Assistant C9 smoke test: PASS' as result;
