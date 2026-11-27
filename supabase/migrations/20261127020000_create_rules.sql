alter table public.incidents
    add column severity text not null default 'normal' check (severity in ('low', 'normal', 'critical')),
    add column resolved_alert_pending boolean not null default false;

update public.incidents i
set severity = case i.type
    when 'repeated_failure' then 'critical'
    when 'slow_run' then 'low'
    when 'missed_run' then w.severity
end
from public.workflows w
where i.workflow_id = w.id and i.type in ('repeated_failure', 'slow_run', 'missed_run');

create function public.record_incident_occurrence(
    watched_id uuid, incident_type text, incident_severity text, occurred_at timestamptz,
    initial_count integer, context jsonb
)
returns void
language sql
set search_path = ''
as $$
    insert into public.incidents as existing (workflow_id, type, severity, opened_at, details)
    values (watched_id, incident_type, incident_severity, occurred_at,
            context || jsonb_build_object('occurrence_count', initial_count))
    on conflict (workflow_id, type) where status <> 'resolved' do update
    set details = existing.details || excluded.details || jsonb_build_object(
        'occurrence_count', coalesce((existing.details->>'occurrence_count')::bigint, 1) + 1
    );
$$;

create or replace function public.report_run(report jsonb)
returns jsonb
language plpgsql
set search_path = ''
as $$
declare
    watched public.workflows;
    saved_event public.events;
    duration_limit_ms bigint;
    failure_details jsonb;
begin
    insert into public.workflows (platform, external_id, name)
    values (report->>'platform', report->>'workflow_external_id', report->>'workflow_name')
    on conflict (platform, external_id) do nothing;

    -- Serialize event ordering and incident decisions with reports and scans for this workflow.
    select * into strict watched from public.workflows
    where platform = report->>'platform' and external_id = report->>'workflow_external_id'
    for no key update;

    insert into public.events (workflow_id, run_id, status, duration_ms, error_message, received_at)
    values (watched.id, report->>'run_id', report->>'status', (report->>'duration_ms')::integer,
            left(report->>'error_message', 300), clock_timestamp())
    on conflict (workflow_id, run_id) do nothing
    returning * into saved_event;

    if saved_event.id is null then
        select * into strict saved_event from public.events
        where workflow_id = watched.id and run_id = report->>'run_id';
        return to_jsonb(saved_event);
    end if;

    if saved_event.status = 'error' then
        failure_details := jsonb_build_object('error_message', saved_event.error_message);
        perform public.record_incident_occurrence(
            watched.id, 'failure', 'normal', saved_event.received_at, 1, failure_details
        );

        if 3 = (
            select count(*) from (
                select status from public.events where workflow_id = watched.id
                order by received_at desc, id desc limit 3
            ) recent where recent.status = 'error'
        ) then
            perform public.record_incident_occurrence(
                watched.id, 'repeated_failure', 'critical', saved_event.received_at, 3, failure_details
            );
        end if;
    else
        duration_limit_ms := watched.max_duration_seconds::bigint * 1000;

        update public.incidents
        set status = 'resolved', resolved_at = saved_event.received_at, resolved_alert_pending = true
        where workflow_id = watched.id and status <> 'resolved'
          and (type in ('failure', 'repeated_failure', 'missed_run')
            or (type = 'slow_run' and saved_event.duration_ms <= duration_limit_ms));

        if saved_event.duration_ms > duration_limit_ms then
            perform public.record_incident_occurrence(
                watched.id, 'slow_run', 'low', saved_event.received_at, 1,
                jsonb_build_object('duration_ms', saved_event.duration_ms,
                                   'max_duration_seconds', watched.max_duration_seconds)
            );
        end if;
    end if;

    return to_jsonb(saved_event);
end;
$$;

create function public.evaluate_missed_runs(evaluated_at timestamptz)
returns integer
language plpgsql
set search_path = ''
as $$
declare
    watched public.workflows;
    last_event_at timestamptz;
    opened integer := 0;
begin
    for watched in
        select w.* from public.workflows w
        left join lateral (
            select e.received_at from public.events e where e.workflow_id = w.id
            order by e.received_at desc, e.id desc limit 1
        ) latest on true
        where w.expected_every_minutes is not null
          and evaluated_at > coalesce(latest.received_at, w.created_at)
              + make_interval(mins => w.expected_every_minutes) + make_interval(mins => w.grace_minutes)
          and not exists (
              select 1 from public.incidents i
              where i.workflow_id = w.id and i.type = 'missed_run' and i.status <> 'resolved'
          )
        order by w.id
        for no key update of w
    loop
        -- A report may have committed while the scan waited for the workflow lock.
        select received_at into last_event_at from public.events where workflow_id = watched.id
        order by received_at desc, id desc limit 1;

        if evaluated_at > coalesce(last_event_at, watched.created_at)
                + make_interval(mins => watched.expected_every_minutes)
                + make_interval(mins => watched.grace_minutes) then
            insert into public.incidents (workflow_id, type, severity, opened_at, details)
            values (watched.id, 'missed_run', watched.severity, evaluated_at,
                    jsonb_build_object('occurrence_count', 1, 'last_event_at', last_event_at))
            on conflict (workflow_id, type) where status <> 'resolved' do nothing;
            if found then
                opened := opened + 1;
            end if;
        end if;
    end loop;
    return opened;
end;
$$;

revoke execute on function public.record_incident_occurrence(uuid, text, text, timestamptz, integer, jsonb),
    public.evaluate_missed_runs(timestamptz) from public, anon, authenticated;
grant execute on function public.record_incident_occurrence(uuid, text, text, timestamptz, integer, jsonb),
    public.evaluate_missed_runs(timestamptz) to service_role;
