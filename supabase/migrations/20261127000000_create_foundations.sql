create table public.workflows (
    id uuid primary key default gen_random_uuid(),
    platform text not null check (platform in ('n8n', 'make', 'zapier')),
    external_id text not null,
    name text not null,
    client text,
    expected_every_minutes integer check (expected_every_minutes > 0),
    grace_minutes integer not null default 0 check (grace_minutes >= 0),
    max_duration_seconds integer check (max_duration_seconds > 0),
    severity text not null default 'normal' check (severity in ('low', 'normal', 'critical')),
    muted_until timestamptz,
    created_at timestamptz not null default now(),
    unique (platform, external_id)
);

create table public.events (
    id uuid primary key default gen_random_uuid(),
    workflow_id uuid not null references public.workflows (id),
    run_id text not null,
    status text not null check (status in ('success', 'error')),
    duration_ms integer check (duration_ms >= 0),
    error_message varchar(300),
    received_at timestamptz not null default now(),
    unique (workflow_id, run_id)
);

create table public.incidents (
    id uuid primary key default gen_random_uuid(),
    workflow_id uuid not null references public.workflows (id),
    type text not null check (type in ('failure', 'repeated_failure', 'missed_run', 'slow_run')),
    status text not null default 'open' check (status in ('open', 'acknowledged', 'resolved')),
    opened_at timestamptz not null default now(),
    resolved_at timestamptz,
    last_alert_at timestamptz,
    alert_count integer not null default 0 check (alert_count >= 0),
    details jsonb not null default '{}'::jsonb,
    ack_token text not null default gen_random_uuid()::text
);

create unique index incidents_one_active_per_workflow_type
    on public.incidents (workflow_id, type) where status <> 'resolved';

alter table public.workflows enable row level security;
alter table public.events enable row level security;
alter table public.incidents enable row level security;

revoke all on public.workflows, public.events, public.incidents from public, anon, authenticated;
grant select, insert, update, delete on public.workflows, public.events, public.incidents to service_role;
