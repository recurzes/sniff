alter table public.incidents add column alert_claim_until timestamptz;

create function public.list_incidents(requested_status text)
returns jsonb
language sql stable
set search_path = ''
as $$
    select coalesce(
        jsonb_agg(to_jsonb(i) - 'ack_token' - 'alert_claim_until' order by i.opened_at desc, i.id desc),
        '[]'::jsonb
    )
    from public.incidents i
    where requested_status is null or i.status = requested_status;
$$;

create function public.claim_next_alert(
    evaluated_at timestamptz, cooldown_minutes integer, after_id uuid,
    watched_id uuid, transition_at timestamptz
)
returns jsonb
language sql
set search_path = ''
as $$
    with due as (
        select i.id, w.name, w.client, w.muted_until,
            case
                when i.status = 'resolved' then 'resolved'
                when i.last_alert_at is null then 'opened'
                else 'reminder'
            end as kind
        from public.incidents i
        join public.workflows w on w.id = i.workflow_id
        where (after_id is null or i.id > after_id)
          and (watched_id is null or i.workflow_id = watched_id)
          and (w.muted_until is null or w.muted_until <= evaluated_at)
          and (i.alert_claim_until is null or i.alert_claim_until <= clock_timestamp())
          and (
              (i.status = 'resolved' and i.resolved_alert_pending
                  and (transition_at is null or i.resolved_at = transition_at))
              or
              (i.status = 'open' and (
                  (i.last_alert_at is null and (transition_at is null or i.opened_at = transition_at))
                  or
                  (transition_at is null
                      and i.last_alert_at <= evaluated_at - make_interval(mins => cooldown_minutes))
              ))
          )
        order by i.id
        limit 1
        for no key update of i skip locked
    )
    update public.incidents i
    -- A worker that exits mid-delivery leaves a claim that another scan can pick up.
    set alert_claim_until = clock_timestamp() + interval '30 seconds'
    from due
    where i.id = due.id
    returning jsonb_build_object(
        'incident', to_jsonb(i),
        'workflow', jsonb_build_object('name', due.name, 'client', due.client, 'muted_until', due.muted_until),
        'kind', due.kind
    );
$$;

create function public.finish_incident_alert(
    incident_id uuid, claimed_until timestamptz, alert_kind text, delivered boolean
)
returns jsonb
language sql
set search_path = ''
as $$
    update public.incidents
    set alert_claim_until = null,
        last_alert_at = case when delivered then clock_timestamp() else last_alert_at end,
        alert_count = alert_count + case when delivered then 1 else 0 end,
        resolved_alert_pending = resolved_alert_pending and not (delivered and alert_kind = 'resolved')
    where id = incident_id and alert_claim_until = claimed_until
    returning to_jsonb(id);
$$;

revoke execute on function public.list_incidents(text),
    public.claim_next_alert(timestamptz, integer, uuid, uuid, timestamptz),
    public.finish_incident_alert(uuid, timestamptz, text, boolean) from public, anon, authenticated;
grant execute on function public.list_incidents(text),
    public.claim_next_alert(timestamptz, integer, uuid, uuid, timestamptz),
    public.finish_incident_alert(uuid, timestamptz, text, boolean) to service_role;
