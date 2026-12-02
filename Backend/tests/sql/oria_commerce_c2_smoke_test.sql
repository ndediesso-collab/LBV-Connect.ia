-- Disposable PostgreSQL smoke test for ORIA Commerce C1+C2.
-- Runs only in the CI scratch database and rolls back every inserted row.
begin;

do $commerce_smoke$
declare
    v_owner uuid := '11111111-1111-4111-8111-111111111101';
    v_reader uuid := '11111111-1111-4111-8111-111111111102';
    v_other uuid := '11111111-1111-4111-8111-111111111103';
    v_stranger uuid := '11111111-1111-4111-8111-111111111104';
    v_business jsonb;
    v_business_id uuid;
    v_customer jsonb;
    v_customer_id uuid;
    v_identity jsonb;
    v_activity jsonb;
    v_detail jsonb;
    v_list jsonb;
    v_timeline jsonb;
    v_updated jsonb;
    v_invitation jsonb;
    v_acceptance jsonb;
    v_invitation_digest text := repeat('a', 64);
    v_email_invitation_digest text := repeat('b', 64);
    v_denied boolean := false;
begin
    insert into auth.users (id, email, email_confirmed_at, phone, phone_confirmed_at)
    values
        (v_owner, 'owner-c2-smoke@example.invalid', now(), '+24106000001', now()),
        (v_reader, 'reader-c2-smoke@example.invalid', now(), '+24106000002', now()),
        (v_other, 'other-c2-smoke@example.invalid', now(), '+24106000003', now()),
        (v_stranger, 'stranger-c2-smoke@example.invalid', now(), '+24106000004', now());

    select public.oria_commerce_create_business_v1(
        v_owner, 'ORIA C2 SQL smoke', null, null, 'retail', 'GA', 'XAF', 'Africa/Libreville'
    ) into v_business;
    v_business_id := (v_business ->> 'id')::uuid;

    select public.oria_commerce_customer_create_v1(
        v_owner, v_business_id, 'Client Test', 'Atelier Test', 'Client créé en CI', 'whatsapp'
    ) into v_customer;
    v_customer_id := (v_customer ->> 'id')::uuid;

    select public.oria_commerce_customer_identity_add_v1(
        v_owner, v_business_id, v_customer_id, 'whatsapp', 'phone', '+24106000010', true
    ) into v_identity;
    select public.oria_commerce_customer_identity_add_v1(
        v_owner, v_business_id, v_customer_id, 'instagram', 'phone', '+24106000010', false
    ) into v_identity;
    select public.oria_commerce_customer_identity_add_v1(
        v_owner, v_business_id, v_customer_id, 'web', 'email', 'Contact@Example.com', false
    ) into v_identity;

    select public.oria_commerce_customer_activity_create_v1(
        v_owner, v_business_id, v_customer_id,
        'message', 'whatsapp', 'inbound',
        'Demande de prix', 'Bonjour, quel est le tarif ?', '2026-12-02T09:00:00+01:00'::timestamptz
    ) into v_activity;

    select public.oria_commerce_customer_update_v1(
        v_owner, v_business_id, v_customer_id,
        false, null, false, null, false, null, true, 'customer'
    ) into v_updated;
    if v_updated ->> 'status' <> 'customer' then
        raise exception 'Customer status update did not persist';
    end if;

    select public.oria_commerce_customer_get_v1(v_owner, v_business_id, v_customer_id)
      into v_detail;
    if jsonb_array_length(v_detail -> 'identities') <> 3 then
        raise exception 'Expected three channel-scoped identities for one customer';
    end if;

    select public.oria_commerce_customer_list_v1(
        v_owner, v_business_id, '+24106000010', null, 25, 0
    ) into v_list;
    if jsonb_array_length(v_list) <> 1 then
        raise exception 'Customer list search by identity did not return exactly one record';
    end if;

    select public.oria_commerce_customer_activities_list_v1(
        v_owner, v_business_id, v_customer_id, 25, 0
    ) into v_timeline;
    if jsonb_array_length(v_timeline) <> 3 then
        raise exception 'Expected creation, interaction and status-change timeline events';
    end if;

    -- Exercise C1 phone validation, invitation issuance and one-time acceptance.
    select public.oria_commerce_issue_invitation_v1(
        v_owner, v_business_id, 'phone', '+24106000002', v_invitation_digest, 'reader', 3600
    ) into v_invitation;
    if v_invitation ->> 'status' <> 'pending' then
        raise exception 'C1 phone invitation was not created';
    end if;

    select public.oria_commerce_accept_invitation_v1(
        v_reader, v_invitation_digest
    ) into v_acceptance;
    if v_acceptance ->> 'status' <> 'accepted' then
        raise exception 'C1 phone invitation was not accepted';
    end if;

    -- Also exercise C1's confirmed-email invitation path and email regex.
    select public.oria_commerce_issue_invitation_v1(
        v_owner, v_business_id, 'email', 'other-c2-smoke@example.invalid',
        v_email_invitation_digest, 'reader', 3600
    ) into v_invitation;
    if v_invitation ->> 'status' <> 'pending' then
        raise exception 'C1 email invitation was not created';
    end if;
    select public.oria_commerce_accept_invitation_v1(
        v_other, v_email_invitation_digest
    ) into v_acceptance;
    if v_acceptance ->> 'status' <> 'accepted' then
        raise exception 'C1 email invitation was not accepted';
    end if;

    select public.oria_commerce_customer_list_v1(
        v_reader, v_business_id, null, null, 25, 0
    ) into v_list;
    if jsonb_array_length(v_list) <> 1 then
        raise exception 'Reader role must be able to read CRM customers';
    end if;

    begin
        perform public.oria_commerce_customer_create_v1(
            v_reader, v_business_id, 'Forbidden reader write', null, null, 'manual'
        );
        raise exception using errcode = 'P0001', message = 'Reader unexpectedly created a customer';
    exception when insufficient_privilege then
        null;
    end;

    begin
        perform public.oria_commerce_customer_list_v1(
            v_stranger, v_business_id, null, null, 25, 0
        );
        raise exception using errcode = 'P0001', message = 'Non-member unexpectedly read another business CRM';
    exception when insufficient_privilege then
        v_denied := true;
    end;
    if not v_denied then
        raise exception 'Non-member tenant isolation check failed';
    end if;

    perform public.oria_commerce_archive_business_v1(v_owner, v_business_id);
    begin
        perform public.oria_commerce_customer_activity_create_v1(
            v_owner, v_business_id, v_customer_id,
            'note', null, 'internal', 'Should fail', 'Archived business is read-only', now()
        );
        raise exception using errcode = 'P0001', message = 'Archived business unexpectedly accepted a CRM write';
    exception when sqlstate '55000' then
        null;
    end;
end;
$commerce_smoke$;

do $commerce_acl$
begin
    if has_table_privilege('anon', 'public.oria_commerce_customers', 'select')
       or has_table_privilege('authenticated', 'public.oria_commerce_customers', 'select')
       or has_table_privilege('service_role', 'public.oria_commerce_customers', 'select') then
        raise exception 'Direct table SELECT privilege unexpectedly granted';
    end if;
    if not has_function_privilege(
        'service_role',
        'public.oria_commerce_customer_create_v1(uuid,uuid,text,text,text,text)',
        'EXECUTE'
    ) then
        raise exception 'service_role must be able to execute CRM RPCs';
    end if;
    if has_function_privilege(
        'anon',
        'public.oria_commerce_customer_create_v1(uuid,uuid,text,text,text,text)',
        'EXECUTE'
    ) or has_function_privilege(
        'authenticated',
        'public.oria_commerce_customer_create_v1(uuid,uuid,text,text,text,text)',
        'EXECUTE'
    ) then
        raise exception 'Public API roles must not execute private CRM RPCs';
    end if;
    if exists (
        select 1 from pg_class c
        join pg_namespace n on n.oid = c.relnamespace
        where n.nspname = 'public'
          and c.relname in (
              'oria_commerce_customers',
              'oria_commerce_customer_identities',
              'oria_commerce_customer_activities'
          )
          and not c.relrowsecurity
    ) then
        raise exception 'RLS must be enabled on every CRM table';
    end if;
end;
$commerce_acl$;

rollback;
