-- ORIA production baseline: verify the already-installed Commerce / Assistant C1-C5 schema.
-- This is an assertion-only migration. It does not create, alter, update, or delete application data.
-- Apply once on the existing LBV-Connect.ia database before tracking C6-C8.
-- Never use this baseline on a fresh project or to replace the original C1-C5 migrations.

do $baseline$
declare
    required_tables text[] := array[
        'oria_commerce_businesses',
        'oria_commerce_members',
        'oria_commerce_invitations',
        'oria_commerce_customers',
        'oria_commerce_customer_identities',
        'oria_commerce_customer_activities',
        'oria_commerce_events',
        'oria_commerce_ticket_types',
        'oria_commerce_ticket_orders',
        'oria_commerce_tickets',
        'oria_commerce_assistant_request_links',
        'oria_commerce_assistant_documents',
        'oria_commerce_assistant_ticket_orders'
    ];
    required_functions text[] := array[
        'oria_commerce_create_business_v1',
        'oria_commerce_list_businesses_v1',
        'oria_commerce_get_context_v1',
        'oria_commerce_list_members_v1',
        'oria_commerce_issue_invitation_v1',
        'oria_commerce_accept_invitation_v1',
        'oria_commerce_revoke_invitation_v1',
        'oria_commerce_update_member_v1',
        'oria_commerce_archive_business_v1',
        'oria_commerce_customer_create_v1',
        'oria_commerce_customer_list_v1',
        'oria_commerce_customer_get_v1',
        'oria_commerce_customer_update_v1',
        'oria_commerce_customer_identity_add_v1',
        'oria_commerce_customer_activities_list_v1',
        'oria_commerce_customer_activity_create_v1',
        'oria_commerce_event_create_v1',
        'oria_commerce_event_list_v1',
        'oria_commerce_event_get_v1',
        'oria_commerce_event_update_v1',
        'oria_commerce_event_set_status_v1',
        'oria_commerce_ticket_type_create_v1',
        'oria_commerce_ticket_types_list_v1',
        'oria_commerce_event_public_get_v1',
        'oria_commerce_public_order_create_v1',
        'oria_commerce_public_order_submit_payment_v1',
        'oria_commerce_order_list_v1',
        'oria_commerce_order_create_manual_v1',
        'oria_commerce_order_validate_payment_v1',
        'oria_commerce_public_order_get_v1',
        'oria_commerce_order_get_v1',
        'oria_commerce_order_reject_payment_v1',
        'oria_commerce_ticket_checkin_v1',
        'oria_commerce_assistant_request_upsert_v1',
        'oria_commerce_assistant_requests_list_v1',
        'oria_commerce_assistant_request_validate_v1',
        'oria_commerce_assistant_document_publish_v1',
        'oria_commerce_assistant_document_public_get_v1',
        'oria_commerce_assistant_public_events_v1',
        'oria_commerce_assistant_ticket_order_create_v1',
        'oria_commerce_assistant_ticket_orders_list_v1',
        'oria_commerce_assistant_ticket_payment_submit_v1',
        'oria_commerce_assistant_documents_list_for_visitor_v1',
        'oria_commerce_assistant_ticket_document_context_v1',
        'oria_commerce_assistant_ticket_document_publish_v1'
    ];
    missing_tables text[];
    missing_functions text[];
    missing_columns text[];
begin
    select array_agg(required_name order by required_name)
      into missing_tables
      from unnest(required_tables) as required(required_name)
     where to_regclass(format('public.%I', required_name)) is null;

    if missing_tables is not null then
        raise exception 'ORIA C1-C5 baseline refused: missing tables: %', array_to_string(missing_tables, ', ');
    end if;

    select array_agg(required_name order by required_name)
      into missing_functions
      from unnest(required_functions) as required(required_name)
     where not exists (
        select 1
          from pg_catalog.pg_proc p
          join pg_catalog.pg_namespace n on n.oid = p.pronamespace
         where n.nspname = 'public'
           and p.proname = required_name
     );

    if missing_functions is not null then
        raise exception 'ORIA C1-C5 baseline refused: missing functions: %', array_to_string(missing_functions, ', ');
    end if;

    select array_agg(required_column order by required_column)
      into missing_columns
      from (values
        ('oria_assistants', 'archived_at'),
        ('oria_assistants', 'commerce_business_id'),
        ('oria_assistants', 'banner_storage_path')
      ) as required(table_name, required_column)
     where not exists (
        select 1
          from information_schema.columns c
         where c.table_schema = 'public'
           and c.table_name = required.table_name
           and c.column_name = required.required_column
     );

    if missing_columns is not null then
        raise exception 'ORIA C1-C5 baseline refused: missing Assistant columns: %', array_to_string(missing_columns, ', ');
    end if;

    if to_regclass('public.oria_commerce_assistant_customer_sessions') is not null
       or to_regclass('public.oria_commerce_assistant_identity_recovery_challenges') is not null
       or to_regclass('public.oria_commerce_assistant_identity_email_challenges') is not null then
        raise exception 'ORIA C1-C5 baseline refused: one or more C6-C8 objects already exist; reconcile manually before tracking migrations';
    end if;
end;
$baseline$;
