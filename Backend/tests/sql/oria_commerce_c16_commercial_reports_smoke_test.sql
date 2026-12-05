-- C16 contract: global business reports are isolated by activity and private to backend.
begin;

do $c16$
declare
    v_owner constant uuid := 'c1616161-6161-4161-8161-c16161616161';
    v_business_id uuid;
    v_report_id uuid;
begin
    insert into auth.users (id,email,email_confirmed_at,phone,phone_confirmed_at)
    values (v_owner,'c16-owner@example.test',now(),'+24106000161',now())
    on conflict (id) do nothing;

    select (public.oria_commerce_create_business_v1(
        v_owner,'ORIA C16 Bilan','activité reporting',null,'services','GA','XAF','Africa/Libreville'
    )->>'id')::uuid into v_business_id;

    insert into public.oria_commerce_commercial_reports (
        business_id,created_by_user_id,period_start,period_end,
        source_snapshot,analysis_content
    ) values (
        v_business_id,v_owner,date '2026-12-01',date '2026-12-05',
        '{"crm":{"customers":12},"finances":{"by_currency":{"XAF":{"collected_total":"30000"}}}}'::jsonb,
        '{"status":"completed","markdown":"Synthèse agrégée."}'::jsonb
    ) returning id into v_report_id;

    if not exists (
        select 1 from public.oria_commerce_commercial_reports
         where id=v_report_id and business_id=v_business_id
    ) then raise exception 'C16 report must be stored in its activity'; end if;

    begin
        insert into public.oria_commerce_commercial_reports (
            business_id,created_by_user_id,period_start,period_end
        ) values (
            v_business_id,v_owner,date '2026-12-06',date '2026-12-05'
        );
        raise exception 'C16 invalid report period unexpectedly accepted';
    exception when check_violation then null;
    end;
end;
$c16$;

do $acl$
begin
    if has_table_privilege('anon','public.oria_commerce_commercial_reports','SELECT') then
        raise exception 'C16 anon must not read commercial reports';
    end if;
    if has_table_privilege('authenticated','public.oria_commerce_commercial_reports','SELECT') then
        raise exception 'C16 authenticated must not read commercial reports';
    end if;
    if not has_table_privilege('service_role','public.oria_commerce_commercial_reports','SELECT')
       or not has_table_privilege('service_role','public.oria_commerce_commercial_reports','INSERT')
       or not has_table_privilege('service_role','public.oria_commerce_commercial_reports','UPDATE') then
        raise exception 'C16 service_role must persist commercial reports';
    end if;
end;
$acl$;

rollback;
