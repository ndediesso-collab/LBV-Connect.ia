-- ORIA Activite C16: tenant isolation for activity-wide commercial reports.
\set ON_ERROR_STOP on
begin;

do $$
declare
    v_owner uuid := gen_random_uuid();
    v_foreign uuid := gen_random_uuid();
    v_business uuid := gen_random_uuid();
begin
    insert into auth.users (id, email) values
        (v_owner, 'oria-c16-owner-' || replace(v_owner::text, '-', '') || '@example.test'),
        (v_foreign, 'oria-c16-foreign-' || replace(v_foreign::text, '-', '') || '@example.test');

    insert into public.oria_commerce_businesses (
        id, owner_user_id, name, country_code, currency, timezone
    ) values (
        v_business, v_owner, 'ORIA C16 Activity Fixture', 'GA', 'XAF', 'Africa/Libreville'
    );

    insert into public.oria_commerce_members (business_id, user_id, role, status)
    values (v_business, v_owner, 'owner', 'active');

    insert into public.oria_assistant_commercial_reports (
        owner_user_id, business_id, assistant_id, period_start, period_end,
        source_snapshot, analysis_content
    ) values (
        v_owner, v_business, null, date '2026-11-01', date '2026-11-30',
        '{"scope":"activity"}'::jsonb, '{"status":"completed"}'::jsonb
    );

    begin
        insert into public.oria_assistant_commercial_reports (
            owner_user_id, business_id, assistant_id, period_start, period_end,
            source_snapshot, analysis_content
        ) values (
            v_foreign, v_business, null, date '2026-11-01', date '2026-11-30',
            '{"scope":"activity"}'::jsonb, '{"status":"completed"}'::jsonb
        );
        raise exception 'Expected cross-tenant report insert to fail';
    exception
        when insufficient_privilege then
            null;
    end;
end;
$$;

rollback;
