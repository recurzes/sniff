create function public.report_run(report jsonb)
returns jsonb
language plpgsql
set search_path = ''
as $$
declare
    watched_id uuid;
    saved_event public.events;
begin
    insert into public.workflows (platform, external_id, name)
    values (report->>'platform', report->>'workflow_external_id', report->>'workflow_name')
    on conflict (platform, external_id) do nothing
    returning id into watched_id;

    if watched_id is null then
        select id into strict watched_id from public.workflows
        where platform = report->>'platform' and external_id = report->>'workflow_external_id';
    end if;

    insert into public.events (workflow_id, run_id, status, duration_ms, error_message)
    values (watched_id, report->>'run_id', report->>'status', (report->>'duration_ms')::integer,
            left(report->>'error_message', 300))
    on conflict (workflow_id, run_id) do nothing
    returning * into saved_event;

    if saved_event.id is null then
        -- A separate statement sees the committed row if the insert waited on another reporter.
        select * into strict saved_event from public.events
        where workflow_id = watched_id and run_id = report->>'run_id';
    end if;

    return to_jsonb(saved_event);
end;
$$;

create index events_latest_per_workflow on public.events (workflow_id, received_at desc, id desc);

create function public.list_workflow_health()
returns jsonb
language sql stable
set search_path = ''
as $$
    select coalesce(jsonb_agg(to_jsonb(w) || jsonb_build_object(
        'last_event_at', latest.received_at,
        'last_event_status', latest.status,
        'health', case
            when exists (
                select 1 from public.incidents i
                where i.workflow_id = w.id and i.status <> 'resolved'
            ) then 'red'
            when now() > coalesce(latest.received_at, w.created_at)
                + make_interval(mins => w.expected_every_minutes)
                + make_interval(mins => w.grace_minutes) then 'silent'
            else 'green'
        end
    ) order by w.created_at, w.id), '[]'::jsonb)
    from public.workflows w
    left join lateral (
        select e.received_at, e.status from public.events e where e.workflow_id = w.id
        order by e.received_at desc, e.id desc limit 1
    ) latest on true;
$$;

revoke execute on function public.report_run(jsonb), public.list_workflow_health()
    from public, anon, authenticated;
grant execute on function public.report_run(jsonb), public.list_workflow_health() to service_role;
