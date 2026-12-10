-- ORIA CODE PHASE 5.2 — signed Runtime execution event journal
-- Additive migration; requires Phase 1 projects/tasks and Phase 5.1 Runtime devices.

create table if not exists public.oria_code_runtime_events (
    event_id uuid not null,
    device_id uuid not null,
    user_id uuid not null references auth.users(id) on delete cascade,
    project_id uuid null,
    task_id uuid null references public.oria_code_tasks(id) on delete set null,
    event_type text not null check (event_type in ('started','progress','completed','failed','heartbeat','action_required')),
    payload jsonb not null default '{}'::jsonb,
    signature text not null check (char_length(signature) between 40 and 128),
    created_at timestamptz not null default now(),
    constraint oria_code_runtime_events_pk primary key (device_id, event_id),
    constraint oria_code_runtime_events_device_owner_fk
        foreign key (device_id, user_id)
        references public.oria_code_runtime_devices(id, user_id) on delete cascade,
    constraint oria_code_runtime_events_project_owner_fk
        foreign key (project_id, user_id)
        references public.oria_code_projects(id, user_id) on delete cascade,
    constraint oria_code_runtime_events_payload_size
        check (octet_length(payload::text) <= 65536)
);

create index if not exists oria_code_runtime_events_project_created_idx
    on public.oria_code_runtime_events(user_id, project_id, created_at desc);
create index if not exists oria_code_runtime_events_task_created_idx
    on public.oria_code_runtime_events(task_id, created_at desc)
    where task_id is not null;

alter table public.oria_code_runtime_events enable row level security;
revoke all on public.oria_code_runtime_events from anon, authenticated;
grant select, insert, update, delete on public.oria_code_runtime_events to service_role;

comment on table public.oria_code_runtime_events is
    'Signed, idempotent event journal emitted by an authenticated Oria Runtime device.';
