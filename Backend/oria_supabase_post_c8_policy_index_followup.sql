-- ORIA post-C8 follow-up: remove an exact duplicate profile SELECT policy
-- and cover two remaining C6/C7 foreign keys. No application rows are changed.
begin;

drop policy if exists "Enable users to view their own data only" on public.profiles;

create index if not exists oria_assistant_conversations_commerce_business_fk_idx
    on public.oria_assistant_conversations (commerce_business_id);

create index if not exists oria_assistant_identity_recovery_assistant_fk_idx
    on public.oria_commerce_assistant_identity_recovery_challenges (assistant_id);

commit;
