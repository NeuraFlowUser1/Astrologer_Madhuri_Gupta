"""Tests owed by P4 J1-J3 (chunk 03, lane T2): her readiness, the promise and checkout around the owner's code switch,
at their running definitions (public_read_provider_ready 065:279, public_read_promise 065:299, entry_reserve_checkout_v3
065:463), on a real database.

J1 a direct astrologer is ready when her Meet can be made: the owner's switch, the SMS connection, the code message and
Turnstile are never inputs, and `public_read_direct_ready` is gone (the source half: 054's body is 050's with only the
direct arm replaced, and 065 kept that payment part byte for byte); J2 a direct promise carries `phone_code` equal to the
switch, online promises are unchanged by it, and a flip moves only the direct promise, the site's `phone_code` and the
read's revision; J3 with the
switch off a direct checkout needs Python's Turnstile verdict (`turnstile_required`, `turnstile_unavailable`) and books with
`phone_code: false`; a flip between read and checkout is
`promise_changed` both ways; an online checkout needs neither. The switch-on refusals and the grant are
`test_sql_owed_phone_code.Grant`. All invented.

Chunk 04: her readiness is 077's (some route offered, RD-88; its source checked against 065's Meet part), and (RD-89,
plan A2) the per-number limit is gone (078), so with the switch off and on alike a third open direct
booking on one number is booked, each with its own check (Turnstile, or a grant used once).
"""
import re
from pathlib import Path

from tools.checks.sql_target import literal
from .sql_public_read import PublicReadFixture
from .sql_settings_v3 import ABSENT
from .test_sql_owed_phone_code import PhoneCodeFixture

MIGRATIONS = Path(__file__).resolve().parents[1] / 'engine' / 'appointment_system' / 'migrations'
OTHER = '+919876543213'


def body(migration, name, after=0):
    """The text between `AS $$`/`AS $function$` and its closing tag of the first definition of `name` at or after line
    `after` of `migration`."""
    path = next(MIGRATIONS.glob(migration + '_*.sql'))
    lines = path.read_text(encoding='utf-8').splitlines(keepends=True)
    text = ''.join(lines[after:])
    start = text.index('FUNCTION appointment_system.' + name + '(')
    tag = re.compile(r'AS (\$[a-z_]*\$)').search(text, start)
    return text[tag.end():text.index(tag.group(1), tag.end())]


def differences(left, right, path=''):
    """Paths at which two JSON values differ."""
    if isinstance(left, dict) and isinstance(right, dict):
        return [found for key in sorted(set(left) | set(right))
                for found in differences(left.get(key, ABSENT), right.get(key, ABSENT), path + '/' + str(key))]
    if isinstance(left, list) and isinstance(right, list) and len(left) == len(right):
        return [found for index, pair in enumerate(zip(left, right)) for found in differences(*pair, path + '/' + str(index))]
    return [] if left == right else [path]


class Readiness(PhoneCodeFixture):
    """J1."""

    def ready(self, who='asha'):
        return self.db.scalar('SELECT appointment_system.public_read_provider_ready(appointment_system.current_business(),' +
                              literal(who) + ');')

    def test_the_source_of_the_direct_arm(self):
        before, after, latest = (body('050', 'public_read_provider_ready'), body('054', 'public_read_provider_ready'),
                                 body('065', 'public_read_provider_ready', 270))
        self.assertEqual(after, before.replace('appointment_system.public_read_direct_ready(p_spec)', 'true'))
        self.assertNotEqual(after, before)
        payment = lambda text: text[text.index('AND coalesce((SELECT CASE'):]
        self.assertEqual(payment(latest).strip(), payment(after).strip())
        # Chunk 04 (RD-88, build map 11 §4.1): 077 re-made it from 065's body: the Meet part unchanged, the payment arm
        # now "some route is offered" (`public_read_routes`, where direct needs no account), so the code switch is still no
        # input; the running body is 077's.
        routes = body('077', 'public_read_provider_ready')
        meet = lambda text: text[:text.index('AND coalesce((SELECT')]
        self.assertEqual(meet(routes).strip(), meet(latest).strip())
        self.assertIn('cardinality(appointment_system.public_read_routes(p_spec,entry.item))>0', routes)
        running = self.db.scalar("SELECT prosrc FROM pg_proc WHERE proname='public_read_provider_ready' AND "
                                 "pronamespace='appointment_system'::regnamespace;")
        self.assertEqual(running.strip(), routes.strip())
        self.assertEqual(self.db.scalar("SELECT count(*) FROM pg_proc WHERE proname='public_read_direct_ready';"), '0')

    def test_her_meet_decides_and_nothing_about_codes_does(self):
        self.assertEqual(self.ready(), 't')
        for name, change in (('switch off', lambda: self.change('booking_verification', 'sms', value=False)),
                             ('no SMS connection', lambda: self.db.sql('DELETE FROM appointment_system.message_connections;')),
                             ('no pack', lambda: self.db.sql('DELETE FROM appointment_system.message_packs;')),
                             ('no Turnstile keys', lambda: self.db.sql(
                                 "UPDATE appointment_system.installation SET specification=specification-'turnstile' WHERE singleton;"))):
            with self.subTest(case=name):
                change()
                self.assertEqual(self.ready(), 't')
        # Her calendar gone: not ready, whatever the rest.
        self.db.sql('TRUNCATE appointment_system.google_resources CASCADE;')
        self.assertEqual(self.ready(), 'f')


class Promise(PhoneCodeFixture, PublicReadFixture):
    """J2."""

    def setUp(self):
        super().setUp()
        self.add_provider('bina')
        self.connect_account('bina')

    def test_the_direct_promise_carries_the_switch_and_nothing_else_moves(self):
        self.assertEqual((self.promised('asha', 'asha-first')['payment'], self.promised('bina', 'bina-first')['payment']),
                         ('direct', 'online'))
        on = (self.promised('asha', 'asha-first'), self.promised('bina', 'bina-first'), self.answer())
        self.change('booking_verification', 'sms', value=False)
        off = (self.promised('asha', 'asha-first'), self.promised('bina', 'bina-first'), self.answer())
        self.assertEqual((on[0]['phone_code'], off[0]['phone_code']), (True, False))
        self.assertEqual(differences(on[0], off[0]), ['/phone_code'])
        self.assertEqual(on[1], off[1])
        self.assertNotIn('phone_code', on[1])
        # The read: its revision, the site's own `phone_code` (the page asks for a code) and asha's direct promise only.
        moved = differences(on[2], off[2])
        self.assertEqual((on[2]['site']['phone_code'], off[2]['site']['phone_code']), (True, False))
        self.assertIn('/revision', moved)
        self.assertIn('/site/phone_code', moved)
        for path in moved:
            with self.subTest(path=path):
                self.assertTrue(path in ('/revision', '/site/phone_code') or 'asha' in self.located(on[2], path), path)

    def located(self, read, path):
        """The provider or service id under which a path of the read lies."""
        node, owner = read, ''
        for step in path.strip('/').split('/'):
            node = node[int(step)] if isinstance(node, list) else node[step]
            if isinstance(node, dict) and isinstance(node.get('id'), str):
                owner = node['id']
        return owner


class Checkout(PhoneCodeFixture):
    """J3: the switch off, no per-number limit either way (RD-89), a flip between read and checkout, and online checkout."""

    def turnstile_draft(self, days=2, verdict='verified', **changes):
        draft = self.direct_draft(days, **changes)
        if verdict is ABSENT:
            draft['payload'].pop('turnstile')
        else:
            draft['payload']['turnstile'] = verdict
        return draft

    def test_with_the_switch_off_turnstile_decides(self):
        self.change('booking_verification', 'sms', value=False)
        for verdict, code in ((ABSENT, 'turnstile_required'), ('refused', 'turnstile_required'), ('unavailable', 'turnstile_unavailable')):
            with self.subTest(verdict=verdict):
                before = self.bookings()
                self.assertEqual(self.reserve(self.turnstile_draft(verdict=verdict), account=False), {'code': code})
                self.assertEqual(self.bookings(), before)
        # A grant is not needed and not used.
        context = self.context()
        answer = self.reserve(self.turnstile_draft(context=context, language='en'), account=False)
        self.assertEqual(answer['code'], 'reserved', answer)
        booking = self.booking(answer['booking_id'])
        self.assertFalse(booking['service_snapshot']['promise']['phone_code'])
        self.assertEqual((booking['language'], booking['state'], booking['payment_method']), ('en', 'confirmed', 'direct'))
        self.assertRegex(booking['booking_number'], r'^[0-9]+$')
        self.assertEqual(self.db.scalar('SELECT count(*) FROM appointment_system.phone_code_grants;'), '0')
        # Chunk 04 (RD-89): no per-number limit with the switch off: a second and a third open direct booking are booked,
        # each still needing its own Turnstile verdict.
        self.assertEqual(self.reserve(self.turnstile_draft(3), account=False)['code'], 'reserved')
        self.assertEqual(self.reserve(self.turnstile_draft(4), account=False)['code'], 'reserved')
        self.assertEqual(self.reserve(self.turnstile_draft(5, verdict=ABSENT), account=False), {'code': 'turnstile_required'})

    def test_with_the_switch_on_no_limit_holds_and_each_grant_is_used_once(self):
        # Chunk 04 (RD-89): with the switch on too, a third open direct booking on one number is booked; each uses its grant.
        for day in (2, 3, 4):
            context = self.context()
            grant = self.verified(context)
            draft = self.direct_draft(day, context=context, phone_grant=grant)
            answer = self.reserve(draft, account=False)
            self.assertEqual(answer['code'], 'reserved', answer)
            self.assertEqual(self.grant(grant)['consumed_request'], draft['request'])
        # A booking without a grant is still refused.
        self.assertEqual(self.reserve(self.direct_draft(5), account=False)['code'], 'phone_code_required')
        # A refused checkout leaves its grant unused (before 078 shown with the limit's refusal; now with a taken time).
        context = self.context()
        grant = self.verified(context)
        draft = self.direct_draft(2, context=context, phone_grant=grant)
        self.assertEqual(self.reserve(draft, account=False)['code'], 'time_unavailable')
        self.assertIsNone(self.grant(grant)['consumed_request'])

    def test_a_flip_between_read_and_checkout_is_promise_changed_both_ways(self):
        context = self.context()
        grant = self.verified(context)
        draft = self.direct_draft(2, context=context, phone_grant=grant)
        self.change('booking_verification', 'sms', value=False)
        answer = self.reserve(draft, account=False)
        self.assertEqual((answer['code'], answer['promise']['phone_code']), ('promise_changed', False))
        self.assertIsNone(self.grant(grant)['consumed_request'])
        draft = self.turnstile_draft(3)
        self.change('booking_verification', 'sms', value=True)
        answer = self.reserve(draft, account=False)
        self.assertEqual((answer['code'], answer['promise']['phone_code']), ('promise_changed', True))
        self.assertEqual(self.bookings(), 0)

    def test_an_online_checkout_needs_no_code_and_no_turnstile(self):
        self.go_direct('nobody')
        self.connect_account('asha')
        for entry in self.document['providers']:
            if entry['id'] == 'asha':
                entry['payment'] = dict(entry['payment'], online=True)
        self.use(self.document)
        self.assertEqual(self.promised()['payment'], 'online')
        self.assertNotIn('phone_code', self.promised())
        draft = self.draft(start=self.at('10:00', self.local_day(2)))
        self.assertNotIn('turnstile', draft['payload'])
        answer = self.reserve(draft)
        self.assertEqual(answer['code'], 'reserved', answer)
        self.assertEqual(self.booking(answer['booking_id'])['state'], 'held')
