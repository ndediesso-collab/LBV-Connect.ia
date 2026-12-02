-- ORIA Commerce C3.2 multi-tenant WhatsApp connection smoke test.
begin;

insert into auth.users (id, email) values
    ('10000000-0000-4000-8000-000000000001', 'wa-owner@example.test'),
    ('10000000-0000-4000-8000-000000000002', 'wa-other@example.test')
on conflict (id) do nothing;

insert into public.oria_commerce_businesses
    (id, owner_user_id, name, country_code, currency, timezone)
values
    ('20000000-0000-4000-8000-000000000001',
     '10000000-0000-4000-8000-000000000001', 'WhatsApp Test Business',
     'GA', 'XAF', 'Africa/Libreville');

insert into public.oria_commerce_members (business_id, user_id, role, status)
values (
    '20000000-0000-4000-8000-000000000001',
    '10000000-0000-4000-8000-000000000001',
    'owner', 'active'
);

insert into public.oria_assistants (id, owner_user_id, is_public, archived_at)
values (
    '30000000-0000-4000-8000-000000000001',
    '10000000-0000-4000-8000-000000000001',
    true, null
);

insert into public.oria_commerce_whatsapp_connections (
    owner_user_id, business_id, assistant_id, messaging_account_id,
    phone_number_id, meta_business_id, access_token_encrypted, status
) values (
    '10000000-0000-4000-8000-000000000001',
    '20000000-0000-4000-8000-000000000001',
    '30000000-0000-4000-8000-000000000001',
    '400000000000001', '400000000000002', '400000000000003',
    'ciphertext-not-a-real-token', 'connected'
);

do $test$
begin
    begin
        insert into public.oria_commerce_whatsapp_connections (
            owner_user_id, business_id, assistant_id, messaging_account_id,
            phone_number_id, access_token_encrypted, status
        ) values (
            '10000000-0000-4000-8000-000000000002',
            '20000000-0000-4000-8000-000000000001',
            '30000000-0000-4000-8000-000000000001',
            '400000000000011', '400000000000012',
            'ciphertext-not-a-real-token', 'connected'
        );
        raise exception 'Expected cross-owner WhatsApp connection to be rejected';
    exception when sqlstate '42501' then
        null;
    end;
    if has_table_privilege('anon', 'public.oria_commerce_whatsapp_connections', 'select') then
        raise exception 'anon unexpectedly has access to WhatsApp connection secrets';
    end if;
    if has_table_privilege('authenticated', 'public.oria_commerce_whatsapp_connections', 'select') then
        raise exception 'authenticated unexpectedly has access to WhatsApp connection secrets';
    end if;
end;
$test$;

rollback;
