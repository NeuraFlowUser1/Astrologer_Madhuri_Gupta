"""Chunk 04 B6 in the public read (migration 077; build map 11 section 4.4; plan section 10): a person's `away` days and
the site's `closed` days from the closures saved with a public part, and the read's refresh instant (request R-1,
approved by the main agent). The closures are stored directly, as the close (lane G's, 081) stores them. All invented."""
import json
import time

from tools.checks.sql_target import literal

from .settings_v3_cases import provider, service
from .sql_public_read import READER, SOON, PublicReadFixture
from .sql_settings_v3 import full_profile, WEB

NAMES = {'hi': 'क्रिसमस', 'en': 'Christmas'}
PRIVATE = 'Synthetic private reason'


class Closures(PublicReadFixture):
    def setUp(self):
        super().setUp()
        self.document['providers'] += [provider('bina', names={'hi': 'बीना जी', 'en': 'Bina ji'}),
                                       provider('devi', shown=False, names={'hi': 'देवी जी', 'en': 'Devi ji'})]
        self.document['services'] += [service('bina-first', 'bina'), service('devi-first', 'devi')]
        self.use(self.document)
        self.fill('bina', full_profile());self.fill('devi', full_profile())
        self.everyone = ['asha', 'bina', 'devi']

    def people(self):
        return {item['id']: item for item in self.answer()['providers']}

    def closed(self, starts, ends, **changes):
        return self.close_public('closed', starts, ends, selector='*', providers=self.everyone, names=NAMES, **changes)


class Shown(Closures):
    def test_a_closure_without_a_public_part_stays_private(self):
        self.close_public(None, SOON + "'2 days'", SOON + "'3 days'")
        answer = self.answer()
        self.assertNotIn('closed', answer['site'])
        self.assertTrue(all('away' not in item for item in answer['providers']))
        self.assertNotIn(PRIVATE, json.dumps(answer, ensure_ascii=False))

    def test_her_leave_shows_as_her_away_dates_only(self):
        operation = self.close_public('away', SOON + "'2 days'", SOON + "'3 days'")
        people, text = self.people(), self.text()
        self.assertEqual(people['asha']['away'], [self.entry(operation)])
        self.assertNotIn('away', people['bina'])
        self.assertNotIn('closed', self.answer()['site'])
        for hidden in (PRIVATE, 'reason', 'company.owner', operation):
            self.assertNotIn(hidden, text)

    def test_a_closed_day_for_everyone_shows_as_the_site_s_with_its_names(self):
        operation = self.closed(SOON + "'5 days'", SOON + "'6 days'")
        answer = self.answer()
        self.assertEqual(answer['site']['closed'], [self.entry(operation, names=True)])
        self.assertTrue(all('away' not in item for item in answer['providers']))
        self.assertNotIn(PRIVATE, json.dumps(answer, ensure_ascii=False))

    def test_a_closed_day_some_covered_person_reopened_shows_as_away_for_the_others(self):
        operation = self.closed(SOON + "'5 days'", SOON + "'6 days'")
        self.reopen_for(operation, 'bina')
        people = self.people()
        self.assertNotIn('closed', self.answer()['site'])
        self.assertEqual(people['asha']['away'], [self.entry(operation)])
        self.assertNotIn('away', people['bina'])
        # A hidden person's reopen counts too; she is never listed.
        other = self.closed(SOON + "'8 days'", SOON + "'9 days'")
        self.reopen_for(other, 'devi')
        people = self.people()
        self.assertEqual(people['asha']['away'], [self.entry(operation), self.entry(other)])
        self.assertEqual(people['bina']['away'], [self.entry(other)])
        self.assertNotIn('devi', people)
        # Everyone reopened: nothing left anywhere.
        self.reopen_for(other, 'asha', 'bina');self.reopen_for(operation, 'asha', 'devi')
        answer = self.answer()
        self.assertNotIn('closed', answer['site'])
        self.assertTrue(all('away' not in item for item in answer['providers']))

    def test_her_own_reopen_of_her_leave_removes_it(self):
        operation = self.close_public('away', SOON + "'2 days'", SOON + "'3 days'")
        self.reopen_for(operation, 'asha')
        self.assertNotIn('away', self.provider())

    def test_only_closures_that_end_after_the_refresh_instant_are_listed(self):
        ended = self.close_public('away', SOON + "'-3 days'", SOON + "'-2 days'")
        running = self.close_public('away', SOON + "'-1 day'", SOON + "'1 day'")
        self.db.sql('SELECT appointment_system.refresh_public_read();')
        self.assertEqual(self.provider()['away'], [self.entry(running)])
        self.assertNotIn(ended, self.text())

    def test_at_most_100_earliest_first_and_one_entry_per_start_and_end(self):
        made = [self.close_public('away', SOON + "'" + str(2 + n) + " days'", SOON + "'" + str(2 + n) + " days 2 hours'")
                for n in range(104, -1, -1)]
        # The same dates from a closed day that someone else reopened: one entry, not two.
        twin = self.closed(SOON + "'2 days'", SOON + "'2 days 2 hours'")
        self.reopen_for(twin, 'bina')
        away = self.provider()['away']
        self.assertEqual(len(away), 100)
        self.assertEqual(away, [self.entry(operation) for operation in reversed(made)][:100])
        for n in range(105):
            self.closed(SOON + "'" + str(40 + n) + " days'", SOON + "'" + str(40 + n) + " days 1 hour'")
        closed = self.answer()['site']['closed']
        self.assertEqual(len(closed), 100)
        self.assertEqual(closed, sorted(closed, key=lambda item: item['starts_at']))

    def test_the_instants_are_utc_text_whatever_the_session_s_zone(self):
        operation = self.close_public('away', SOON + "'2 days'", SOON + "'3 days'")
        revisions = set()
        for zone in ('UTC', 'Asia/Kolkata', 'America/New_York'):
            value = self.db.value("SET TimeZone=" + literal(zone) + ";SELECT appointment_system.public_read();", role=READER)
            revisions.add(value['revision'])
            self.assertEqual([item for item in value['body']['providers'] if item['id'] == 'asha'][0]['away'], [self.entry(operation)])
        self.assertEqual(len(revisions), 1)
        self.assertTrue(self.entry(operation)['starts_at'].endswith('Z'))

    def test_the_names_are_read_as_saved(self):
        names = {'en': 'Founders day', 'hi': 'स्थापना दिवस', 'hi-Latn': 'Sthapna diwas'}
        operation = self.close_public('closed', SOON + "'4 days'", SOON + "'5 days'", selector='*', providers=self.everyone, names=names)
        self.assertEqual(self.answer()['site']['closed'][0]['names'], names)
        self.assertEqual(self.answer()['site']['closed'], [self.entry(operation, names=True)])

    def test_the_booking_policy_carries_them_too(self):
        self.close_public('away', SOON + "'2 days'", SOON + "'3 days'");self.closed(SOON + "'5 days'", SOON + "'6 days'")
        read = self.answer()
        self.db.scalar("SELECT appointment_system.provision_login('appointment_system_web','web');")
        policy = self.db.value('SELECT appointment_system.public_policy();', role=WEB)['read']
        self.assertEqual((policy['site']['closed'], policy['providers'], policy['revision']),
                         (read['site']['closed'], read['providers'], read['revision']))


class Refresh(Closures):
    """The refresh instant (R-1): the stored revision and every read built from the stored state always agree."""

    def revisions(self):
        """The stored revision, the light read's, the booking policy's and the openings' (all from the stored state)."""
        self.db.scalar("SELECT appointment_system.provision_login('appointment_system_web','web');")
        read = self.db.value('SELECT appointment_system.public_read();', role=READER)['revision']
        policy = self.db.value('SELECT appointment_system.public_policy();', role=WEB)['read']['revision']
        openings = self.db.value('SELECT appointment_system.public_openings();', role=READER)['revision']
        return {'stored': self.stored(), 'read': read, 'policy': policy, 'openings': openings}

    def agree(self):
        found = self.revisions()
        self.assertEqual(len(set(found.values())), 1, found)
        return found['stored']

    def test_a_closure_ending_between_two_refreshes_gives_one_revision_everywhere(self):
        ending = self.close_public('away', SOON + "'-1 day'", 'clock_timestamp()+interval \'3 seconds\'')
        self.db.sql('SELECT appointment_system.refresh_public_read();')
        first = self.agree()
        self.assertEqual(self.provider()['away'], [self.entry(ending)])
        time.sleep(4)
        # Ended now, but nothing refreshed the read since: every answer still reads it as at the last refresh.
        self.assertEqual(self.agree(), first)
        self.assertEqual(self.provider()['away'], [self.entry(ending)])
        # The next writer changes something else and refreshes: the ended closure leaves with it, everywhere at once.
        self.document['services'][0]['pricing']['amount_paise'] = 65000
        self.use(self.document)
        self.db.sql('SELECT appointment_system.refresh_public_read();')
        second = self.agree()
        self.assertNotEqual(second, first)
        self.assertNotIn('away', self.provider())

    def test_the_stored_instant_is_the_refresh_s_own_and_moves_only_with_a_change(self):
        self.db.sql('SELECT appointment_system.refresh_public_read();')
        before = self.db.scalar('SELECT changed_at FROM appointment_system.public_read_state;')
        self.assertEqual(self.db.scalar('SELECT appointment_system.refresh_public_read();'), 'f')
        self.assertEqual(self.db.scalar('SELECT changed_at FROM appointment_system.public_read_state;'), before)
        # Inside the refreshing transaction the closures are read at its instant, which is the one stored.
        output = self.db.sql("BEGIN;UPDATE appointment_system.public_read_state SET revision=repeat('0',64);"
                             "SELECT 'refreshed:'||appointment_system.refresh_public_read()::text;"
                             "SELECT 'same:'||(appointment_system.public_read_instant()=changed_at)::text||':'||"
                             "(current_setting('appointment_system.public_read_instant')::timestamptz=changed_at)::text "
                             "FROM appointment_system.public_read_state;COMMIT;").stdout
        self.assertIn('refreshed:true', output);self.assertIn('same:true:true', output)
        self.assertEqual(self.stored(), self.fresh())

    def test_a_closure_saved_or_reopened_and_refreshed_moves_the_revision(self):
        self.db.sql('SELECT appointment_system.refresh_public_read();')
        first = self.agree()
        operation = self.closed(SOON + "'5 days'", SOON + "'6 days'")
        self.db.sql('SELECT appointment_system.refresh_public_read();')
        second = self.agree()
        self.reopen_for(operation, 'asha')
        self.db.sql('SELECT appointment_system.refresh_public_read();')
        third = self.agree()
        self.assertEqual(len({first, second, third}), 3)
        self.assertEqual(self.provider('bina')['away'], [self.entry(operation)])
