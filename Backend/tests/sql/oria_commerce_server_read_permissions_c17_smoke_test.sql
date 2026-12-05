do $test$
begin
    if not has_table_privilege('service_role', 'public.oria_commerce_customers', 'SELECT') then
        raise exception 'C17 failed: service_role cannot read Commerce customers for aggregated reports';
    end if;
    if not has_table_privilege('service_role', 'public.oria_commerce_operations', 'SELECT') then
        raise exception 'C17 failed: service_role cannot read operations for aggregated reports';
    end if;
    if not has_table_privilege('service_role', 'public.oria_commerce_payments', 'SELECT') then
        raise exception 'C17 failed: service_role cannot read confirmed payments for aggregated reports';
    end if;
    if not has_table_privilege('service_role', 'public.oria_commerce_assistant_event_links', 'SELECT') then
        raise exception 'C17 failed: service_role cannot resolve Assistant-linked ticket events';
    end if;
    if has_table_privilege('authenticated', 'public.oria_commerce_customers', 'SELECT')
       or has_table_privilege('anon', 'public.oria_commerce_customers', 'SELECT') then
        raise exception 'C17 failed: customer reads must remain unavailable to anon/authenticated';
    end if;
    if has_table_privilege('service_role', 'public.oria_commerce_payments', 'INSERT')
       or has_table_privilege('service_role', 'public.oria_commerce_payments', 'UPDATE')
       or has_table_privilege('service_role', 'public.oria_commerce_payments', 'DELETE') then
        raise exception 'C17 failed: payment writes must remain RPC-only';
    end if;
end;
$test$;
