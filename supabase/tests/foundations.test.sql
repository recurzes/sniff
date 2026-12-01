begin;
create extension if not exists pgtap with schema extensions;
set local search_path = public, extensions;
select plan(16);

insert into workflows (id, platform, external_id, name)
values ('00000000-0000-4000-8000-000000000001', 'n8n', 'demo-flow', 'Demo lead sync');

select throws_ok(
    $$insert into workflows (platform, external_id, name) values ('n8n', 'demo-flow', 'Duplicate')$$,
    '23505', null, 'A platform cannot register the same workflow twice'
);
select lives_ok(
    $$insert into workflows (id, platform, external_id, name)
      values ('00000000-0000-4000-8000-000000000002', 'make', 'demo-flow', 'Demo Make scenario')$$,
    'Platforms can reuse external IDs'
);

select lives_ok(
    $$insert into events (workflow_id, run_id, status, error_message)
      values ('00000000-0000-4000-8000-000000000001', 'demo-run', 'error', repeat('x', 300))$$,
    'A 300-character error fits'
);
select throws_ok(
    $$insert into events (workflow_id, run_id, status)
      values ('00000000-0000-4000-8000-000000000001', 'demo-run', 'success')$$,
    '23505', null, 'A workflow cannot report the same run twice'
);
select lives_ok(
    $$insert into events (workflow_id, run_id, status)
      values ('00000000-0000-4000-8000-000000000002', 'demo-run', 'success')$$,
    'Workflows can reuse run IDs'
);
select throws_ok(
    $$insert into events (workflow_id, run_id, status, error_message)
      values ('00000000-0000-4000-8000-000000000001', 'demo-run-2', 'error', repeat('x', 301))$$,
    '22001', null, 'A 301-character error is rejected'
);

insert into incidents (workflow_id, type)
values ('00000000-0000-4000-8000-000000000001', 'failure');

select throws_ok(
    $$insert into incidents (workflow_id, type)
      values ('00000000-0000-4000-8000-000000000001', 'failure')$$,
    '23505', null, 'A workflow cannot open a second incident of the same type'
);

update incidents set status = 'acknowledged' where workflow_id = '00000000-0000-4000-8000-000000000001';

select throws_ok(
    $$insert into incidents (workflow_id, type)
      values ('00000000-0000-4000-8000-000000000001', 'failure')$$,
    '23505', null, 'An acknowledged incident still occupies the active slot'
);
select lives_ok(
    $$insert into incidents (workflow_id, type)
      values ('00000000-0000-4000-8000-000000000001', 'slow_run')$$,
    'A workflow can have active incidents of different types'
);

update incidents set status = 'resolved', resolved_at = now()
where workflow_id = '00000000-0000-4000-8000-000000000001' and type = 'failure';

select lives_ok(
    $$insert into incidents (workflow_id, type)
      values ('00000000-0000-4000-8000-000000000001', 'failure')$$,
    'A resolved incident frees its active slot'
);
select is(
    (select count(distinct ack_token) from incidents where workflow_id = '00000000-0000-4000-8000-000000000001'),
    3::bigint, 'Each incident gets a distinct acknowledgement token'
);
select col_type_is('workflows', 'created_at', 'timestamp with time zone', 'Workflows record a creation instant');
select col_type_is('events', 'received_at', 'timestamp with time zone', 'Events record a receipt instant');
select ok(not has_table_privilege('anon', 'public.workflows', 'select'), 'Anon cannot read workflows');
select ok(not has_table_privilege('authenticated', 'public.incidents', 'select'), 'Authenticated users cannot read tokens');
select ok(has_table_privilege('service_role', 'public.events', 'insert'), 'The Supabase service role can write events');

select * from finish();
rollback;
