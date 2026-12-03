-- Minimal Assistant schema fixture for isolated C1/C2/C3 PostgreSQL contract testing.
-- This is test-only infrastructure; production Assistant migrations remain managed separately.

create schema if not exists storage;

create table if not exists storage.buckets (
    id text primary key,
    name text not null,
    public boolean not null default false,
    file_size_limit bigint,
    allowed_mime_types text[]
);

create table public.oria_assistants (
    id uuid primary key,
    owner_user_id uuid not null references auth.users(id) on delete restrict,
    name text not null,
    slug text unique,
    is_public boolean not null default false,
    created_at timestamptz not null default now(),
    archived_at timestamptz,
    commerce_business_id uuid
);

create table public.oria_assistant_conversations (
    id uuid primary key,
    assistant_id uuid not null references public.oria_assistants(id) on delete restrict,
    owner_user_id uuid not null references auth.users(id) on delete restrict,
    visitor_token_hash text not null,
    pending_request_draft jsonb,
    created_at timestamptz not null default now()
);

create table public.oria_assistant_requests (
    id uuid primary key,
    owner_user_id uuid not null references auth.users(id) on delete restrict,
    assistant_id uuid not null references public.oria_assistants(id) on delete restrict,
    conversation_id uuid not null references public.oria_assistant_conversations(id) on delete restrict,
    request_type text not null,
    summary text not null,
    customer_name text not null,
    customer_phone text not null,
    customer_email text,
    customer_details jsonb not null default '{}'::jsonb,
    status text not null default 'new',
    access_code text,
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now()
);

create table public.oria_assistant_messages (
    id uuid primary key default gen_random_uuid(),
    conversation_id uuid not null references public.oria_assistant_conversations(id) on delete restrict,
    owner_user_id uuid not null references auth.users(id) on delete restrict,
    run_id uuid,
    role text not null,
    content text not null,
    created_at timestamptz not null default now()
);

-- Minimal run ledger fixture required by the C6 CRM turn idempotency contract.
create table public.oria_assistant_runs (
    id uuid primary key,
    request_id uuid not null unique,
    owner_user_id uuid not null references auth.users(id) on delete restrict,
    assistant_id uuid not null references public.oria_assistants(id) on delete restrict,
    conversation_id uuid not null references public.oria_assistant_conversations(id) on delete restrict,
    status text not null,
    created_at timestamptz not null default now()
);
