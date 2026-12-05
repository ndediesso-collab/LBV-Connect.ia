-- C14 smoke tests: universal operations, instalments, refunds, receipt creation and tenant isolation.
begin;

insert into auth.users (id,email,email_confirmed_at,phone,phone_confirmed_at)
values
 ('14141414-1414-4141-8141-141414141414','c14-owner@example.test',now(),'+241060000141',now()),
 ('24242424-2424-4242-8242-242424242424','c14-reader@example.test',now(),'+241060000242',now()),
 ('34343434-3434-4343-8343-343434343434','c14-other@example.test',now(),'+241060000343',now())
on conflict (id) do nothing;

insert into public.oria_commerce_businesses (
    id,owner_user_id,name,country_code,currency,timezone
) values
 ('51515151-5151-4151-8151-515151515151','14141414-1414-4141-8141-141414141414','Location C14','GA','XAF','Africa/Libreville'),
 ('61616161-6161-4161-8161-616161616161','34343434-3434-4343-8343-343434343434','Autre activité C14','GA','XAF','Africa/Libreville')
on conflict (id) do nothing;

insert into public.oria_commerce_members (business_id,user_id,role,status)
values
 ('51515151-5151-4151-8151-515151515151','14141414-1414-4141-8141-141414141414','owner','active'),
 ('51515151-5151-4151-8151-515151515151','24242424-2424-4242-8242-242424242424','reader','active'),
 ('61616161-6161-4161-8161-616161616161','34343434-3434-4343-8343-343434343434','owner','active')
on conflict (business_id,user_id) do nothing;

insert into public.oria_commerce_customers (
    id,business_id,display_name,source_channel,created_by_user_id
) values
 ('71717171-7171-4171-8171-717171717171','51515151-5151-4151-8151-515151515151','Jean Mba','manual','14141414-1414-4141-8141-141414141414'),
 ('81818181-8181-4181-8181-818181818181','61616161-6161-4161-8161-616161616161','Client externe','manual','34343434-3434-4343-8343-343434343434')
on conflict (id) do nothing;

do $test$
declare
    v_created jsonb;
    v_replay jsonb;
    v_operation_id uuid;
    v_first_payment jsonb;
    v_second_payment jsonb;
    v_third_payment jsonb;
    v_refund jsonb;
    v_confirm jsonb;
    v_operation jsonb;
    v_paid bigint;
    v_doc_count integer;
begin
    v_created := public.oria_commerce_operation_create_v1(
        '14141414-1414-4141-8141-141414141414',
        '51515151-5151-4151-8151-515151515151',
        '71717171-7171-4171-8171-717171717171',
        'rental','Location Toyota Corolla','Location de trois jours','XAF',
        now(),now()+interval '3 days','confirmed','manual','c14-smoke-operation-001',
        '{"vehicle":"Toyota Corolla","days":3}'::jsonb,
        '[{"item_type":"rental","name":"Toyota Corolla — 3 jours","quantity":3,"unit_price":40000,"attributes":{"days":3}}]'::jsonb
    );
    v_operation_id := (v_created->>'id')::uuid;
    if (v_created->>'total_amount')::bigint <> 120000 then
        raise exception 'C14 operation total must be derived from line items';
    end if;
    if jsonb_array_length(v_created->'items') <> 1 then
        raise exception 'C14 operation line item was not saved';
    end if;

    v_replay := public.oria_commerce_operation_create_v1(
        '14141414-1414-4141-8141-141414141414',
        '51515151-5151-4151-8151-515151515151',
        '71717171-7171-4171-8171-717171717171',
        'rental','Location Toyota Corolla','Duplicate request','XAF',
        now(),null,'confirmed','manual','c14-smoke-operation-001',
        '{}'::jsonb,
        '[{"item_type":"rental","name":"Toyota Corolla","quantity":3,"unit_price":40000}]'::jsonb
    );
    if (v_replay->>'id')::uuid <> v_operation_id or coalesce((v_replay->>'idempotent_replay')::boolean,false) is not true then
        raise exception 'C14 operation source replay must be idempotent';
    end if;

    v_first_payment := public.oria_commerce_payment_create_v1(
        '14141414-1414-4141-8141-141414141414',
        '51515151-5151-4151-8151-515151515151',v_operation_id,
        'payment',30000,'airtel_money','submitted','AM-ADV-001','Acompte déclaré',null,'manual',null
    );
    v_confirm := public.oria_commerce_payment_confirm_v1(
        '14141414-1414-4141-8141-141414141414',
        '51515151-5151-4151-8151-515151515151',
        (v_first_payment->>'id')::uuid,'AM-ADV-001','Acompte vérifié',
        repeat('a',64)
    );
    if v_confirm->>'status' <> 'confirmed' or v_confirm->'document'->>'document_type' <> 'receipt' then
        raise exception 'C14 confirmed payment must issue a receipt';
    end if;
    if v_confirm->'document'->>'document_number' !~ '^REC-[0-9]{6}-[0-9]{6}$' then
        raise exception 'C14 receipt number format is invalid';
    end if;
    if v_confirm->'document' ? 'access_token_sha256' then
        raise exception 'C14 receipt response must never expose the access token hash';
    end if;

    v_second_payment := public.oria_commerce_payment_create_v1(
        '14141414-1414-4141-8141-141414141414',
        '51515151-5151-4151-8151-515151515151',v_operation_id,
        'payment',40000,'cash','pending',null,'Deuxième versement',null,'manual',null
    );
    perform public.oria_commerce_payment_confirm_v1(
        '14141414-1414-4141-8141-141414141414',
        '51515151-5151-4151-8151-515151515151',
        (v_second_payment->>'id')::uuid,null,'Deuxième versement reçu',
        repeat('b',64)
    );

    v_third_payment := public.oria_commerce_payment_create_v1(
        '14141414-1414-4141-8141-141414141414',
        '51515151-5151-4151-8151-515151515151',v_operation_id,
        'payment',50000,'moov_money','submitted','MM-SOLDE-003','Solde final',null,'manual',null
    );
    perform public.oria_commerce_payment_confirm_v1(
        '14141414-1414-4141-8141-141414141414',
        '51515151-5151-4151-8151-515151515151',
        (v_third_payment->>'id')::uuid,'MM-SOLDE-003','Solde vérifié',
        repeat('c',64)
    );

    v_operation := public.oria_commerce_operation_get_v1(
        '14141414-1414-4141-8141-141414141414',
        '51515151-5151-4151-8151-515151515151',v_operation_id
    );
    v_paid := (v_operation->>'amount_paid')::bigint;
    if v_paid <> 120000 or (v_operation->>'balance_due')::bigint <> 0 then
        raise exception 'C14 multi-payment settlement should produce 120000 XAF paid and zero balance';
    end if;

    select count(*) into v_doc_count
      from public.oria_commerce_documents d
     where d.business_id='51515151-5151-4151-8151-515151515151'
       and d.operation_id=v_operation_id and d.document_type='receipt';
    if v_doc_count <> 3 then
        raise exception 'C14 each confirmed instalment must produce its own receipt';
    end if;

    begin
        perform public.oria_commerce_payment_create_v1(
            '14141414-1414-4141-8141-141414141414',
            '51515151-5151-4151-8151-515151515151',v_operation_id,
            'payment',1,'cash','pending',null,null,null,'manual',null
        );
        raise exception 'C14 overpayment unexpectedly succeeded';
    exception when sqlstate '22023' then
        null;
    end;

    v_refund := public.oria_commerce_payment_create_v1(
        '14141414-1414-4141-8141-141414141414',
        '51515151-5151-4151-8151-515151515151',v_operation_id,
        'refund',10000,'cash','pending',null,'Remboursement partiel',
        (v_second_payment->>'id')::uuid,'manual',null
    );
    perform public.oria_commerce_payment_confirm_v1(
        '14141414-1414-4141-8141-141414141414',
        '51515151-5151-4151-8151-515151515151',
        (v_refund->>'id')::uuid,null,'Remboursement effectué',null
    );

    v_operation := public.oria_commerce_operation_get_v1(
        '14141414-1414-4141-8141-141414141414',
        '51515151-5151-4151-8151-515151515151',v_operation_id
    );
    if (v_operation->>'amount_paid')::bigint <> 110000
       or (v_operation->>'balance_due')::bigint <> 10000 then
        raise exception 'C14 refund must reduce net paid amount and reopen the balance';
    end if;

    begin
        perform public.oria_commerce_operation_status_update_v1(
            '24242424-2424-4242-8242-242424242424',
            '51515151-5151-4151-8151-515151515151',v_operation_id,'completed'
        );
        raise exception 'C14 reader unexpectedly updated an operation';
    exception when sqlstate '42501' then
        null;
    end;

    begin
        perform public.oria_commerce_operation_get_v1(
            '14141414-1414-4141-8141-141414141414',
            '61616161-6161-4161-8161-616161616161',v_operation_id
        );
        raise exception 'C14 cross-activity operation access unexpectedly succeeded';
    exception when sqlstate '42501' then
        null;
    end;

    if not exists (
        select 1 from public.oria_commerce_customer_activities ca
         where ca.business_id='51515151-5151-4151-8151-515151515151'
           and ca.customer_id='71717171-7171-4171-8171-717171717171'
           and ca.subject='Opération commerciale créée'
    ) then
        raise exception 'C14 operation should enrich the CRM timeline';
    end if;
end;
$test$;

do $acl$
begin
    if has_function_privilege('anon',
        'public.oria_commerce_operation_create_v1(uuid,uuid,uuid,text,text,text,text,timestamptz,timestamptz,text,text,text,jsonb,jsonb)',
        'EXECUTE') then
        raise exception 'C14 anon must not execute private operation RPC';
    end if;
    if not has_function_privilege('service_role',
        'public.oria_commerce_operation_create_v1(uuid,uuid,uuid,text,text,text,text,timestamptz,timestamptz,text,text,text,jsonb,jsonb)',
        'EXECUTE') then
        raise exception 'C14 service_role must execute operation RPC';
    end if;
end;
$acl$;

rollback;
