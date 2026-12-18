"""Migration 074 (build map 10 section 15 request T1-1, ruling MR-23): the display-publication schedule answers no due
when nothing is pending or published, so the worker's plan carries no phantom due 15 minutes ahead.

Against `entry_control_publication_schedule` (074), its wrapper `control_publication_schedule` (001),
`recovery_due_work`'s control_publication arm (065) and `begin_recovery_run`, through the worker login; the quiet timer's
own `summarise` and `decide` (worker/quiet-timer.mjs) run by Node on the plan this database answers. The publications
are made through the company's own command (`CompanyFixture.change`); the published state and the retry times are then
set on those rows directly (arranging, not the code under test). All invented.
"""
import json
from pathlib import Path
import subprocess
import time
from uuid import uuid4

from tools.checks.sql_target import literal
from .sql_store import IsolatedStore
from .test_sql_company import CompanyFixture

RELEASE = 'b' * 64
LANE = 'control_publication'
PERIOD, CAP_MS = 900000, 899000
TIMER = (Path(__file__).resolve().parents[1] / 'worker' / 'quiet-timer.mjs').as_uri()


class QuietTimerFixture(CompanyFixture):
    def setUp(self):
        super().setUp()
        self.db.scalar("SELECT appointment_system.provision_login('abs_worker','worker');")
        self.worker = IsolatedStore(self.db, 'abs_worker')
        self.db.sql('TRUNCATE appointment_system.worker_runs CASCADE;')
        self.db.scalar('SELECT appointment_system.configure_worker_release(' + literal(RELEASE) + ');')

    def schedule(self):
        return self.db.value('SELECT appointment_system.control_publication_schedule();', role='abs_worker')

    def due_rows(self):
        return self.db.value("SELECT coalesce(jsonb_agg(floor(extract(epoch FROM due)*1000)::bigint),'[]'::jsonb) "
                             "FROM appointment_system.recovery_due_work WHERE lane='control_publication';")

    def plan(self):
        self.db.sql('UPDATE appointment_system.worker_release SET active_run=NULL,active_until=NULL;')
        plan = self.worker.begin_recovery_run(str(uuid4()), RELEASE, int(time.time() * 1000))
        self.assertIn('lanes', plan, plan)
        return plan

    def pending(self, *, after_seconds, lease_seconds=None):
        """One real publication (the company's own off command), its next attempt `after_seconds` from now and,
        optionally, a lease to `lease_seconds` from now. Answers its retry instant in epoch milliseconds."""
        result, _ = self.change(False)
        self.assertEqual(result['progress'], 'accepted', result)
        lease = ('lease_token=NULL,lease_until=NULL' if lease_seconds is None else
                 "lease_token=gen_random_uuid(),lease_until=date_trunc('milliseconds',clock_timestamp())+make_interval(secs=>"
                 + str(lease_seconds) + ')')
        self.db.sql("UPDATE appointment_system.control_publications SET next_attempt_at=date_trunc('milliseconds',clock_timestamp())"
                    '+make_interval(secs=>' + str(after_seconds) + '),' + lease + " WHERE state='pending';")
        return int(self.db.scalar('SELECT floor(extract(epoch FROM greatest(next_attempt_at,coalesce(lease_until,next_attempt_at)))*1000)::bigint '
                                  "FROM appointment_system.control_publications WHERE state='pending';"))

    def published(self, *, command):
        """The pending row published, its next look (the probe) 180 seconds away, its command in state `command`."""
        self.db.sql("UPDATE appointment_system.control_publications SET state='published',published_at=clock_timestamp(),"
                    "next_attempt_at=date_trunc('milliseconds',clock_timestamp())+interval '180 seconds',lease_token=NULL,"
                    "lease_until=NULL WHERE state='pending';"
                    'UPDATE appointment_system.control_command_progress SET state=' + literal(command) + ';')
        return int(self.db.scalar("SELECT floor(extract(epoch FROM next_attempt_at)*1000)::bigint FROM appointment_system.control_publications "
                                  "WHERE state='published';"))

    def assertDueAt(self, expected_ms):
        """The schedule's due, the view's row and the plan's lane all name `expected_ms` (the schedule counts whole
        seconds from the statement's start, rounding up)."""
        due = self.schedule()['due']
        self.assertIsInstance(due, int)
        rows = self.due_rows()
        self.assertEqual(len(rows), 1)
        self.assertTrue(0 <= rows[0] - expected_ms < 1000, (rows, expected_ms))
        lane = self.plan()['lanes'][LANE]
        self.assertTrue(0 <= lane['next_due_at'] - expected_ms < 1000, (lane, expected_ms))
        self.assertEqual(lane['remaining_due'], 0)


class NothingDueSQL(QuietTimerFixture):
    def test_with_no_publication_there_is_no_due(self):
        self.assertEqual(self.db.scalar('SELECT count(*) FROM appointment_system.control_publications;'), '0')
        self.assertEqual(self.schedule(), {'due': None, 'attention': False})
        self.assertEqual(self.due_rows(), [])
        self.assertEqual(self.plan()['lanes'][LANE], {'remaining_due': 0, 'next_due_at': None})

    def test_rows_that_are_done_carry_no_due(self):
        """A publication whose command is effective, a superseded one and one needing attention are not due work."""
        self.pending(after_seconds=0)
        self.published(command='effective')
        self.assertEqual(self.schedule(), {'due': None, 'attention': False})
        self.db.sql("UPDATE appointment_system.control_publications SET state='superseded',published_at=NULL;")
        self.assertEqual(self.schedule(), {'due': None, 'attention': False})
        self.db.sql("UPDATE appointment_system.control_publications SET state='attention';")
        # Attention is still reported, as before 074; it is not a due time.
        self.assertEqual(self.schedule(), {'due': None, 'attention': True})
        self.assertEqual(self.due_rows(), [])
        self.assertEqual(self.plan()['lanes'][LANE]['next_due_at'], None)

    def test_the_grants_are_unchanged(self):
        """Only the worker login reaches the schedule, through its wrapper (064 took the company's grant away); the re-made
        function has no grant."""
        rows = self.db.value("SELECT jsonb_object_agg(r||' '||f,has_function_privilege(r,'appointment_system.'||f||'()','EXECUTE')) FROM "
                             "unnest(ARRAY['appointment_system_worker_access','appointment_system_company_access','appointment_system_web',"
                             "'appointment_system_public_read_access']) r CROSS JOIN unnest(ARRAY['control_publication_schedule',"
                             "'entry_control_publication_schedule']) f WHERE to_regrole(r) IS NOT NULL;")
        self.assertEqual({key: value for key, value in rows.items() if value},
                         {'appointment_system_worker_access control_publication_schedule': True})
        self.assertEqual(self.db.scalar("SELECT proacl::text FROM pg_proc WHERE oid='appointment_system.entry_control_publication_schedule()'::regprocedure;"),
                         '{appointment_system_owner=X/appointment_system_owner}')


class SomethingDueSQL(QuietTimerFixture):
    def test_a_pending_row_is_due_at_its_own_retry(self):
        self.assertDueAt(self.pending(after_seconds=300))

    def test_a_held_lease_moves_it_to_the_lease_s_end(self):
        self.assertDueAt(self.pending(after_seconds=60, lease_seconds=240))

    def test_a_published_row_whose_command_is_published_is_due_at_its_probe(self):
        self.pending(after_seconds=0)
        self.assertDueAt(self.published(command='published'))

    def test_a_retry_already_due_is_due_now_and_a_far_one_keeps_the_cap(self):
        self.pending(after_seconds=-30)
        self.assertEqual(self.schedule()['due'], 0)
        self.db.sql("UPDATE appointment_system.control_publications SET next_attempt_at=clock_timestamp()+interval '2 hours';")
        self.assertEqual(self.schedule()['due'], 900)


class QuietTimerSleepsSQL(QuietTimerFixture):
    """The worker's own timer on the real plan: with nothing due anywhere it stays idle through the next tick; one
    pending publication five minutes away is a hint, then a run."""

    def decide(self, plan, moments):
        script = ("import {summarise,decide} from " + json.dumps(TIMER) + ";"
                  "const input=JSON.parse(process.argv[1]),plan=input.plan,digest=plan.release_digest;"
                  "const result={plan,acknowledgements:{},attempted:[],final:null,complete:true,healthy:!plan.attention};"
                  "const view=summarise(null,result,{startedAt:plan.evaluated_at,now:plan.evaluated_at,planAt:plan.evaluated_at,digest});"
                  "const marks={wake_pending_at:null,last_tick_at:null,hint_at:null};"
                  "process.stdout.write(JSON.stringify({lane:view.lanes[" + json.dumps(LANE) + "],decided:Object.fromEntries("
                  "Object.entries(input.moments).map(([k,now])=>[k,decide(view,marks,null,now,digest)]))}));")
        ran = subprocess.run(['node', '--input-type=module', '-e', script, json.dumps({'plan': plan, 'moments': moments})],
                             capture_output=True, text=True, timeout=60)
        self.assertEqual(ran.returncode, 0, ran.stderr[-800:])
        return json.loads(ran.stdout)

    def quiet(self):
        """The premise: nothing else of this plan is due before the next tick ends."""
        self.db.sql('TRUNCATE appointment_system.enquiries CASCADE;TRUNCATE appointment_system.google_attempts CASCADE;'
                    'TRUNCATE appointment_system.studio_sessions CASCADE;TRUNCATE appointment_system.request_limits;')
        plan = self.plan()
        busy = {lane: item for lane, item in plan['lanes'].items() if lane != LANE and (item['remaining_due'] or
                item['next_due_at'] is not None and item['next_due_at'] < plan['evaluated_at'] + 2 * PERIOD)}
        self.assertEqual(busy, {})
        return plan

    def test_nothing_due_is_idle_now_and_at_the_next_tick(self):
        plan = self.quiet()
        start = plan['evaluated_at']
        seen = self.decide(plan, {'now': start, 'next tick': start + PERIOD, 'the tick after': start + 2 * PERIOD})
        # No reading at the cap: the lane holds no due and is not counted as clamped.
        self.assertEqual(seen['lane'], {'remaining_due': 0, 'next_due_at': None, 'stall': 0, 'clamp': 0})
        self.assertEqual(seen['decided'], {name: {'run': False, 'reason': 'idle'} for name in ('now', 'next tick', 'the tick after')})

    def test_one_publication_five_minutes_away_hints_then_runs(self):
        self.quiet()
        retry = self.pending(after_seconds=300)
        plan = self.plan()
        seen = self.decide(plan, {'now': plan['evaluated_at'], 'within the grace': retry - 30000})
        self.assertEqual(seen['lane']['clamp'], 0)
        self.assertLess(seen['lane']['next_due_at'], plan['evaluated_at'] + CAP_MS)
        self.assertEqual(seen['decided']['now'], {'run': False, 'reason': 'hint', 'hint_at': seen['lane']['next_due_at']})
        self.assertEqual(seen['decided']['within the grace'], {'run': True, 'reason': 'due'})
