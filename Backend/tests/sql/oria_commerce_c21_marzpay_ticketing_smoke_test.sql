-- C21 MarzPay ticketing migration smoke tests.
begin;

do $$
declare
    v_attempts regclass;
    v_events regclass;
    v_rls boolean;
    v_has_payer_name boolean;
    v_has_payment_provider boolean;
    v_function_count integer;
begin
    v_attempts := to_regclass('public.oria_commerce_ticket_payment_attempts');
    v_events := to_regclass('public.oria_commerce_ticket_payment_webhook_events');

    if v_attempts is null or v_events is null then
        raise exception 'C21 MarzPay payment tables are missing';
    end if;

    select c.relrowsecurity into v_rls
      from pg_class c where c.oid = v_attempts;
    if v_rls is distinct from true then
        raise exception 'RLS must be enabled on MarzPay payment attempts';
    end if;

    select c.relrowsecurity into v_rls
      from pg_class c where c.oid = v_events;
    if v_rls is distinct from true then
        raise exception 'RLS must be enabled on MarzPay webhook events';
    end if;

    select exists (
        select 1 from information_schema.columns
         where table_schema = 'public'
           and table_name = 'oria_commerce_ticket_orders'
           and column_name = 'payer_name'
    ) into v_has_payer_name;
    if not v_has_payer_name then
        raise exception 'Ticket order payer_name column is missing';
    end if;

    select exists (
        select 1 from information_schema.columns
         where table_schema = 'public'
           and table_name = 'oria_commerce_ticket_orders'
           and column_name = 'payment_provider'
    ) into v_has_payment_provider;
    if not v_has_payment_provider then
        raise exception 'Ticket order payment_provider column is missing';
    end if;

    if has_function_privilege(
        'anon',
        'public.oria_commerce_ticket_marzpay_attempt_create_v1(text,uuid)',
        'EXECUTE'
    ) then
        raise exception 'Anonymous users must not execute the MarzPay attempt RPC directly';
    end if;

    if not has_function_privilege(
        'service_role',
        'public.oria_commerce_ticket_marzpay_attempt_create_v1(text,uuid)',
        'EXECUTE'
    ) then
        raise exception 'Backend service_role must execute the MarzPay attempt RPC';
    end if;

    if has_function_privilege(
        'authenticated',
        'public.oria_commerce_ticket_marzpay_process_event_v1(text,text,uuid,uuid,text,bigint,text,text,text)',
        'EXECUTE'
    ) then
        raise exception 'Authenticated users must not execute the MarzPay callback RPC';
    end if;

    select count(*) into v_function_count
      from pg_proc p
      join pg_namespace n on n.oid = p.pronamespace
     where n.nspname = 'public'
       and p.proname in (
           'oria_commerce_ticket_marzpay_attempt_create_v1',
           'oria_commerce_ticket_marzpay_attempt_update_v1',
           'oria_commerce_ticket_marzpay_process_event_v1'
       )
       and p.prosecdef = true
       and coalesce(array_to_string(p.proconfig, ','), '') like '%search_path=pg_catalog, public%';

    if v_function_count <> 3 then
        raise exception 'All C21 MarzPay RPCs must be SECURITY DEFINER with pinned search_path';
    end if;
end;
$$;

rollback;
