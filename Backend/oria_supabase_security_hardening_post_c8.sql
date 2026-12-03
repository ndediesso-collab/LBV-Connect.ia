-- ORIA Supabase post-C8 hardening.
-- Tightens trigger-only function ACLs, pins search_path, optimizes direct auth.uid()
-- RLS calls, removes one exact duplicate profile SELECT policy, and indexes the
-- foreign keys added by C6-C8. Does not modify application rows.
begin;

-- Trigger-only SECURITY DEFINER functions are not public RPC endpoints.
do $trigger_function_acl$
declare
    v_signature text;
    v_regprocedure regprocedure;
begin
    foreach v_signature in array array[
        'public.handle_new_user()',
        'public.oria_assistant_commercial_reports_guard_owner_v1()',
        'public.oria_assistant_sales_guard_owner_v1()'
    ]
    loop
        v_regprocedure := to_regprocedure(v_signature);
        if v_regprocedure is not null then
            execute format('ALTER FUNCTION %s SET search_path = pg_catalog, public', v_regprocedure);
            execute format('REVOKE ALL ON FUNCTION %s FROM PUBLIC, anon, authenticated', v_regprocedure);
            execute format('GRANT EXECUTE ON FUNCTION %s TO service_role', v_regprocedure);
        end if;
    end loop;
end;
$trigger_function_acl$;

-- Storage policy helper: authenticated execution is required by the existing
-- oria-course-staging INSERT policy. Keep that permission, but never expose it to anon/PUBLIC.
do $storage_helper_acl$
declare
    v_regprocedure regprocedure := to_regprocedure('public.oria_course_audio_import_upload_allowed(text)');
begin
    if v_regprocedure is not null then
        execute format('ALTER FUNCTION %s SET search_path = pg_catalog, public', v_regprocedure);
        execute format('REVOKE ALL ON FUNCTION %s FROM PUBLIC, anon', v_regprocedure);
        execute format('GRANT EXECUTE ON FUNCTION %s TO authenticated, service_role', v_regprocedure);
    end if;
end;
$storage_helper_acl$;

-- Pin the search path of trigger-only timestamp helpers.
do $timestamp_trigger_functions$
declare
    v_signature text;
    v_regprocedure regprocedure;
begin
    foreach v_signature in array array[
        'public.oria_v7_updated_at()',
        'public.update_updated_at()'
    ]
    loop
        v_regprocedure := to_regprocedure(v_signature);
        if v_regprocedure is not null then
            execute format('ALTER FUNCTION %s SET search_path = pg_catalog, public', v_regprocedure);
            execute format('REVOKE ALL ON FUNCTION %s FROM PUBLIC, anon, authenticated', v_regprocedure);
            execute format('GRANT EXECUTE ON FUNCTION %s TO service_role', v_regprocedure);
        end if;
    end loop;
end;
$timestamp_trigger_functions$;

-- Convert direct auth.uid() calls to init-plan scalar subqueries while leaving
-- predicates that already use (SELECT auth.uid()) unchanged.
do $rls_initplan$
declare
    policy_row record;
    using_expression text;
    check_expression text;
    statement text;
    changed_count integer := 0;
begin
    for policy_row in
        select schemaname, tablename, policyname, qual, with_check
          from pg_catalog.pg_policies
         where schemaname = 'public'
           and (
             (qual is not null
              and qual ~ 'auth\.uid\(\)'
              and qual !~* 'select[[:space:]]+auth\.uid\(\)')
             or
             (with_check is not null
              and with_check ~ 'auth\.uid\(\)'
              and with_check !~* 'select[[:space:]]+auth\.uid\(\)')
           )
    loop
        using_expression := case
            when policy_row.qual is null then null
            else replace(policy_row.qual, 'auth.uid()', '(select auth.uid())')
        end;
        check_expression := case
            when policy_row.with_check is null then null
            else replace(policy_row.with_check, 'auth.uid()', '(select auth.uid())')
        end;

        statement := format('ALTER POLICY %I ON %I.%I',
            policy_row.policyname, policy_row.schemaname, policy_row.tablename);
        if using_expression is not null then
            statement := statement || format(' USING (%s)', using_expression);
        end if;
        if check_expression is not null then
            statement := statement || format(' WITH CHECK (%s)', check_expression);
        end if;
        execute statement;
        changed_count := changed_count + 1;
    end loop;
    raise notice 'Optimized % RLS policies', changed_count;
end;
$rls_initplan$;

-- These two profiles SELECT policies have identical role, command, and predicate.
-- Keep "Users can view their own profile" and remove only the redundant duplicate.
do $duplicate_profile_policy$
begin
    if to_regclass('public.profiles') is not null
       and exists (
           select 1 from pg_catalog.pg_policies
            where schemaname='public'
              and tablename='profiles'
              and policyname='Enable users to view their own data only'
              and cmd='SELECT'
              and roles='{authenticated}'
              and qual='(auth.uid() = id)'
       ) then
        drop policy "Enable users to view their own data only" on public.profiles;
    end if;
end;
$duplicate_profile_policy$;

-- Cover the C6-C8 foreign keys that had no matching leading index.
create index if not exists oria_assistant_conv_customer_business_fk_idx
    on public.oria_assistant_conversations (commerce_customer_id, commerce_business_id);
create index if not exists oria_assistant_conv_takeover_user_fk_idx
    on public.oria_assistant_conversations (human_takeover_by_user_id);

create index if not exists oria_assistant_outbox_conversation_fk_idx
    on public.oria_assistant_customer_notification_outbox (conversation_id);
create index if not exists oria_assistant_outbox_assistant_fk_idx
    on public.oria_assistant_customer_notification_outbox (assistant_id);
create index if not exists oria_assistant_outbox_owner_fk_idx
    on public.oria_assistant_customer_notification_outbox (owner_user_id);

create index if not exists oria_assistant_vispush_conversation_fk_idx
    on public.oria_assistant_visitor_push_subscriptions (conversation_id);
create index if not exists oria_assistant_vispush_owner_fk_idx
    on public.oria_assistant_visitor_push_subscriptions (owner_user_id);

create index if not exists oria_assistant_memory_last_conversation_fk_idx
    on public.oria_commerce_assistant_customer_memory (last_conversation_id);
create index if not exists oria_assistant_memory_assistant_fk_idx
    on public.oria_commerce_assistant_customer_memory (assistant_id);
create index if not exists oria_assistant_memory_customer_business_fk_idx
    on public.oria_commerce_assistant_customer_memory (customer_id, business_id);

create index if not exists oria_assistant_session_assistant_fk_idx
    on public.oria_commerce_assistant_customer_sessions (assistant_id);
create index if not exists oria_assistant_session_customer_business_fk_idx
    on public.oria_commerce_assistant_customer_sessions (customer_id, business_id);

create index if not exists oria_assistant_turn_assistant_fk_idx
    on public.oria_commerce_assistant_customer_turns (assistant_id);
create index if not exists oria_assistant_turn_conversation_fk_idx
    on public.oria_commerce_assistant_customer_turns (conversation_id);
create index if not exists oria_assistant_turn_customer_business_fk_idx
    on public.oria_commerce_assistant_customer_turns (customer_id, business_id);

create index if not exists oria_assistant_email_challenge_conversation_fk_idx
    on public.oria_commerce_assistant_identity_email_challenges (conversation_id);
create index if not exists oria_assistant_email_challenge_assistant_fk_idx
    on public.oria_commerce_assistant_identity_email_challenges (assistant_id);
create index if not exists oria_assistant_email_challenge_customer_business_fk_idx
    on public.oria_commerce_assistant_identity_email_challenges (customer_id, business_id);

create index if not exists oria_assistant_recovery_source_conversation_fk_idx
    on public.oria_commerce_assistant_identity_recovery_challenges (source_conversation_id);
create index if not exists oria_assistant_recovery_customer_business_fk_idx
    on public.oria_commerce_assistant_identity_recovery_challenges (customer_id, business_id);

commit;
