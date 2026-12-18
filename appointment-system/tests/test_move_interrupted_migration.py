"""An interrupted migration during the move from 1.x (chunk 03 plan section 11), on databases made by the 1.x releases'
own tools.

The move proof's set-up (`tests/test_move_from_1x.py`) makes and fills the 1.x database and the website's project
folder. The move then runs to step 4 (`settings_written`). Step 5 (`migrated`) runs with the owner's connection failing
right after the text of 073 has run, inside `migrate.apply`'s one transaction (every pending file and its bookkeeping
row in one transaction, `engine/appointment_system/migrate.py`), as a statement of 073 failing would; by then 069-072
and 073's own drops have happened inside that transaction. Afterwards:

- the move stops with that error, and its journal holds steps 1 to 4 and no `migrated` step;
- the database is exactly at its 1.x state: its migrations (001-037 for 1.0.1-rc.5, 001-040 for 1.2.0-rc.4) with
  their checksums, its schema (every function with its body and grants, every table, view and sequence with its
  grants, column, constraint and trigger, every role and schema) as before step 5, its 1.x document and its rows;
- the move run again resumes from step 5: it applies every pending file once and runs to its end, and every proof of
  `test_move_from_1x.Move` holds as after a move that was never interrupted.

Runs only when asked, as the move proof does: `BOOKING_MOVE_PROOF_TARGET` names `abs-implementation-pg16` or `-pg18`,
with the older releases beside this one and `BOOKING_AGE_BINARY`. The older release's tool makes and owns the
container, which the proof removes afterwards; never run it while another tool holds a container of that name.
"""
from contextlib import contextmanager
import json
import unittest

from . import test_move_from_1x as harness

FAILURE = 'forced failure after 073'
# The schema as the catalogue holds it: one line per object, with what a migration could change about it.
SCHEMA = r"""
SELECT coalesce(jsonb_agg(x ORDER BY x),'[]') FROM (
 SELECT 'function '||p.oid::regprocedure::text||' '||md5(p.prosrc)||' '||p.prosecdef::text||' '||
        coalesce(array_to_string(p.proconfig,','),'')||' '||coalesce(array_to_string(p.proacl,','),'') x
 FROM pg_proc p WHERE p.pronamespace='appointment_system'::regnamespace
 UNION ALL SELECT 'relation '||c.relname||' '||c.relkind::text||' '||coalesce(array_to_string(c.relacl,','),'')||' '||
        coalesce(md5(pg_get_viewdef(c.oid)),'')
 FROM pg_class c WHERE c.relnamespace='appointment_system'::regnamespace
 UNION ALL SELECT 'column '||c.relname||'.'||a.attname||' '||format_type(a.atttypid,a.atttypmod)||' '||
        a.attnotnull::text||' '||coalesce(pg_get_expr(d.adbin,d.adrelid),'')||' '||coalesce(array_to_string(a.attacl,','),'')
 FROM pg_attribute a JOIN pg_class c ON c.oid=a.attrelid LEFT JOIN pg_attrdef d ON d.adrelid=a.attrelid AND d.adnum=a.attnum
 WHERE c.relnamespace='appointment_system'::regnamespace AND a.attnum>0 AND NOT a.attisdropped
 UNION ALL SELECT 'constraint '||conrelid::regclass::text||' '||conname||' '||pg_get_constraintdef(oid)
 FROM pg_constraint WHERE connamespace='appointment_system'::regnamespace
 UNION ALL SELECT 'trigger '||tgrelid::regclass::text||' '||pg_get_triggerdef(t.oid)
 FROM pg_trigger t JOIN pg_class c ON c.oid=t.tgrelid WHERE c.relnamespace='appointment_system'::regnamespace AND NOT t.tgisinternal
 UNION ALL SELECT 'type '||t.typname FROM pg_type t WHERE t.typnamespace='appointment_system'::regnamespace
 UNION ALL SELECT 'role '||rolname||' '||rolcanlogin::text||' '||rolinherit::text FROM pg_roles WHERE rolname NOT LIKE 'pg\_%'
 UNION ALL SELECT 'member '||r.rolname||' '||m.rolname FROM pg_auth_members a JOIN pg_roles r ON r.oid=a.roleid
 JOIN pg_roles m ON m.oid=a.member
 UNION ALL SELECT 'schema '||nspname||' '||coalesce(array_to_string(nspacl,','),'') FROM pg_namespace
) s;
"""


def state():
    """The database as a 1.x one is: its migrations with their checksums, its schema, its document and its rows."""
    return {'migrations': harness.value('SELECT jsonb_object_agg(version,sha256) FROM appointment_system.schema_migrations;'),
            'schema': harness.value(SCHEMA), 'document': harness.value('SELECT appointment_system.current_business();'),
            'rows': harness.rows()}


class Interrupted(harness.Move):
    """The move proof's set-up and proofs (`test_move_from_1x.Move`), its move run as described above."""

    @classmethod
    def run_move(cls):
        from appointment_system.migrate import migration_sources
        from tools.install.move import Wiring, move
        sources = migration_sources()
        last = [text for name, text, _ in sources if name.startswith('073_')]
        if len(last) != 1:
            raise AssertionError('One migration numbered 073 was expected.')
        made = cls.wiring()
        cls.inside = {}

        class FailingAfter073:
            """The owner's connection: 073's text runs, then the transaction fails as a failing statement of 073 would."""

            def __init__(self, connection):
                self.connection = connection

            def __getattr__(self, name):
                return getattr(self.connection, name)

            def execute(self, statement, *arguments, **options):
                answer = self.connection.execute(statement, *arguments, **options)
                if statement == last[0]:
                    # What the failed transaction had done by then: every file to 072 recorded, 073's drops made.
                    cls.inside = {
                        'recorded': self.connection.execute(
                            'SELECT count(*) FROM appointment_system.schema_migrations').fetchone()[0],
                        'dropped': self.connection.execute(
                            "SELECT to_regproc('appointment_system.configure_payment_account') IS NULL").fetchone()[0]}
                    self.connection.execute("DO $$BEGIN RAISE EXCEPTION '" + FAILURE + "'; END$$")
                return answer

        @contextmanager
        def failing_owner():
            with made.owner() as connection:
                yield FailingAfter073(connection)

        def run(wiring, stop_after):
            return move(cls.project, expected_root=cls.project, source=cls.source, operator=cls.operator,
                        facts=cls.operator / 'facts.json', names=['synthetic-team-name'], provider_login='abs_provider',
                        wiring=wiring, environment={'BOOKING_TEAM_EMAIL': harness.TEAM}, stop_after=stop_after)

        journals = [sorted(run(made, 'settings_written')['steps'])]
        cls.before_step_5 = state()
        cls.pending = len(sources) - len(cls.before_step_5['migrations'])
        try:
            run(Wiring(failing_owner, made.maintenance, made.backup), None)
        except Exception as error:  # psycopg's RaiseException, as any failing statement of a migration raises
            cls.failure = error
        else:
            raise AssertionError('Step 5 did not fail.')
        cls.journal_after_failure = sorted(json.loads((cls.operator / 'move-intent.json').read_text())['steps'])
        cls.after_failure = state()
        journal = run(cls.wiring(), None)
        journals.append(sorted(journal['steps']))
        cls.migrated = journal['steps']['migrated']
        return journals

    def test_every_step_stopped_and_resumed(self):
        """Steps 1 to 4, then the failed step 5, then the run that resumed from step 5 to the end."""
        from tools.install.move import STEPS
        self.assertEqual(self.journals, [sorted(STEPS[:4]), sorted(STEPS)])

    def test_073_failed_after_069_to_072_and_its_own_drops_had_run(self):
        self.assertIn(FAILURE, str(self.failure))
        from appointment_system.migrate import migration_sources
        before_073 = [name for name, _, _ in migration_sources() if name < '073']
        self.assertEqual(self.inside, {'recorded': len(before_073), 'dropped': True})

    def test_the_failed_step_left_no_migrated_step_in_the_journal(self):
        from tools.install.move import STEPS
        self.assertEqual(self.journal_after_failure, sorted(STEPS[:4]))

    def test_the_database_was_left_exactly_at_its_1x_state(self):
        self.assertEqual(sorted(self.before_step_5['migrations']), sorted(self.migrations_before))
        self.assertEqual(max(self.before_step_5['migrations']).split('_')[0], self.last_1x)
        self.assertIn(self.before_step_5['document']['version'], (1, 2))
        self.assertEqual(self.before_step_5['rows'], self.rows_before)
        for part in ('migrations', 'document', 'rows'):
            self.assertEqual(self.after_failure[part], self.before_step_5[part], part)
        before, after = set(self.before_step_5['schema']), set(self.after_failure['schema'])
        self.assertTrue(any(item.startswith('function appointment_system.configure_payment_account(') for item in before))
        self.assertEqual((sorted(after - before), sorted(before - after)), ([], []))

    def test_the_resumed_move_applied_every_pending_file_once(self):
        self.assertEqual(self.migrated, {'applied': self.pending,
                                         'migrations': len(self.before_step_5['migrations']) + self.pending})


@unittest.skipUnless(harness.TARGET in ('abs-implementation-pg16', 'abs-implementation-pg18') and harness.AGE
                     and (harness.RELEASE.parent / '1.0.1-rc.5').is_dir(), 'A named older-release proof target, the '
                     'older release beside this one and BOOKING_AGE_BINARY are required.')
class InterruptedFrom101rc5(Interrupted, unittest.TestCase):
    release, name, last_1x = '1.0.1-rc.5', 'one-provider-meet-six', '037'


@unittest.skipUnless(harness.TARGET in ('abs-implementation-pg16', 'abs-implementation-pg18') and harness.AGE
                     and (harness.RELEASE.parent / '1.2.0-rc.4').is_dir(), 'A named older-release proof target, the '
                     'older release beside this one and BOOKING_AGE_BINARY are required.')
class InterruptedFrom120rc4(Interrupted, unittest.TestCase):
    release, name, last_1x = '1.2.0-rc.4', 'clinic', '040'


if __name__ == '__main__':
    unittest.main()
