-- ORIA Activity C17: read-only service access for server-side consolidated reporting.
-- The backend uses the service-role key only on the server and validates business membership
-- before issuing these tenant-filtered reads. Writes remain behind SECURITY DEFINER RPCs.
begin;

grant select on table
    public.oria_commerce_customers,
    public.oria_commerce_customer_activities,
    public.oria_commerce_operations,
    public.oria_commerce_operation_items,
    public.oria_commerce_payments,
    public.oria_commerce_catalog_items,
    public.oria_commerce_events,
    public.oria_commerce_ticket_orders,
    public.oria_commerce_tickets,
    public.oria_commerce_assistant_event_links,
    public.oria_assistants,
    public.oria_commerce_assistant_request_workflows,
    public.oria_assistant_conversations
to service_role;

commit;
