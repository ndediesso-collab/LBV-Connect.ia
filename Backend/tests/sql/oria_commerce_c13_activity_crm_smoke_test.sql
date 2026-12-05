-- Disposable PostgreSQL smoke test for ORIA Activity profile and editable CRM rows.
-- Runs after C1-C13 in isolated CI and rolls back all fixture data.
begin;

do $activity_crm_smoke$
declare
    v_owner uuid := '13131313-1313-4313-8313-131313131301';
    v_reader uuid := '13131313-1313-4313-8313-131313131302';
    v_business jsonb;
    v_business_id uuid;
    v_customer jsonb;
    v_customer_id uuid;
    v_identity jsonb;
    v_identity_id uuid;
    v_list jsonb;
    v_deleted jsonb;
    v_denied boolean := false;
begin
    insert into auth.users (id, email, email_confirmed_at, phone, phone_confirmed_at)
    values
        (v_owner, 'owner-c13@example.invalid', now(), '+24106000131', now()),
        (v_reader, 'reader-c13@example.invalid', now(), '+24106000132', now());

    select public.oria_commerce_create_business_v1(
        v_owner, 'Location Auto Libreville', null, 'Location de véhicules',
        'services', 'GA', 'XAF', 'Africa/Libreville'
    ) into v_business;
    v_business_id := (v_business ->> 'id')::uuid;

    select public.oria_commerce_activity_update_v1(
        v_owner, v_business_id, 'Location Auto Libreville',
        'Location de véhicules avec réservation après vérification.',
        'car_rental', 'GA', 'XAF', 'Africa/Libreville'
    ) into v_business;
    if v_business ->> 'business_type' <> 'car_rental'
       or v_business ->> 'description' not like 'Location de véhicules%' then
        raise exception 'Activity profile update did not persist';
    end if;

    select public.oria_commerce_customer_create_v1(
        v_owner, v_business_id, 'Jean Mba', null, 'Client régulier', 'manual'
    ) into v_customer;
    v_customer_id := (v_customer ->> 'id')::uuid;

    select public.oria_commerce_customer_identity_add_v1(
        v_owner, v_business_id, v_customer_id, 'phone', 'phone', '+24106000133', true
    ) into v_identity;
    v_identity_id := (v_identity ->> 'id')::uuid;

    select public.oria_commerce_customer_identity_update_v1(
        v_owner, v_business_id, v_customer_id, v_identity_id,
        'whatsapp', 'phone', '+24106000134', true
    ) into v_identity;
    if v_identity ->> 'value_display' <> '+24106000134'
       or v_identity ->> 'channel' <> 'whatsapp'
       or (v_identity ->> 'is_primary')::boolean is not true then
        raise exception 'Customer identity update did not persist';
    end if;

    select public.oria_commerce_customer_list_v1(
        v_owner, v_business_id, '+24106000134', null, 25, 0
    ) into v_list;
    if jsonb_array_length(v_list) <> 1
       or v_list -> 0 ->> 'notes' <> 'Client régulier'
       or v_list -> 0 ->> 'primary_phone' <> '+24106000134' then
        raise exception 'Editable CRM grid fields were not returned';
    end if;

    insert into public.oria_commerce_members (business_id, user_id, role, status)
    values (v_business_id, v_reader, 'reader', 'active');

    begin
        perform public.oria_commerce_activity_update_v1(
            v_reader, v_business_id, 'Should be denied', null, 'other', 'GA', 'XAF', 'Africa/Libreville'
        );
        raise exception using errcode = 'P0001', message = 'Reader unexpectedly edited activity profile';
    exception when insufficient_privilege then
        null;
    end;

    begin
        perform public.oria_commerce_customer_identity_update_v1(
            v_reader, v_business_id, v_customer_id, v_identity_id,
            'phone', 'phone', '+24106000135', true
        );
        raise exception using errcode = 'P0001', message = 'Reader unexpectedly edited customer identity';
    exception when insufficient_privilege then
        v_denied := true;
    end;
    if not v_denied then
        raise exception 'Reader identity-write isolation check failed';
    end if;

    select public.oria_commerce_customer_identity_delete_v1(
        v_owner, v_business_id, v_customer_id, v_identity_id
    ) into v_deleted;
    if (v_deleted ->> 'deleted')::boolean is not true then
        raise exception 'Customer identity deletion did not persist';
    end if;

    select public.oria_commerce_customer_list_v1(
        v_owner, v_business_id, null, null, 25, 0
    ) into v_list;
    if v_list -> 0 ->> 'primary_phone' is not null then
        raise exception 'Deleted primary phone still appears in CRM grid';
    end if;
end;
$activity_crm_smoke$;

do $activity_crm_acl$
begin
    if not has_function_privilege(
        'service_role',
        'public.oria_commerce_activity_update_v1(uuid,uuid,text,text,text,text,text,text)',
        'EXECUTE'
    ) or has_function_privilege(
        'anon',
        'public.oria_commerce_activity_update_v1(uuid,uuid,text,text,text,text,text,text)',
        'EXECUTE'
    ) or has_function_privilege(
        'authenticated',
        'public.oria_commerce_activity_update_v1(uuid,uuid,text,text,text,text,text,text)',
        'EXECUTE'
    ) then
        raise exception 'Activity update RPC ACL is not restricted to service_role';
    end if;
    if not has_function_privilege(
        'service_role',
        'public.oria_commerce_customer_identity_update_v1(uuid,uuid,uuid,uuid,text,text,text,boolean)',
        'EXECUTE'
    ) or not has_function_privilege(
        'service_role',
        'public.oria_commerce_customer_identity_delete_v1(uuid,uuid,uuid,uuid)',
        'EXECUTE'
    ) then
        raise exception 'CRM identity maintenance RPCs must be executable by service_role';
    end if;
end;
$activity_crm_acl$;

rollback;
