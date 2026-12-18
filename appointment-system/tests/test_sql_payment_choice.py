"""Chunk 04, A1 (RD-88; plan `chunk-04-every-websites-needs.md` §4 A1, build map 11 §5.1): the visitor's choice of route
at the format 3 checkout (078 `entry_reserve_checkout_v3`), on a real database, all invented.

The offered routes are the read's (077 `public_read_routes`): online while her switch route is online and the account
that serves her is ready; direct while her `payment.direct` (absent: not online) allows it or online is not offered.
The checkout books the route the request names (`payment`), refuses a route that is not offered (`option_unavailable`),
asks for it when two are offered and none is named (`payment_choice_required`), checks the chosen route's promise
(077 `booking_promise_route`), and guards a direct choice exactly as every direct booking (Turnstile here: the owner's
code switch is off). With one route offered nothing is asked, so a page that never sends `payment` books as before.
"""
from tools.checks.sql_target import literal
from .sql_settings_v3 import ABSENT, BookingV3Fixture

ROUTES = ('SELECT to_jsonb(appointment_system.public_read_routes(p.specification,entry.item)) FROM appointment_system.intake_settings s '
          'JOIN appointment_system.booking_policies p ON p.version=s.policy_version CROSS JOIN LATERAL '
          "jsonb_array_elements(p.specification->'providers') entry(item) WHERE s.singleton AND entry.item->>'id'=")


class ChoiceFixture(BookingV3Fixture):
    """Asha bookable online on her own account (BookingV3Fixture); `both()` lets her visitors also pay at the visit."""

    def both(self, who='asha', **payment):
        for entry in self.document['providers']:
            if entry['id'] == who:
                entry['payment'] = dict(entry['payment'], **({'direct': True} | payment))
        self.use(self.document)

    def routes(self, who='asha'):
        return self.db.value(ROUTES + literal(who) + ';')

    def route_promise(self, route, who='asha', service='asha-first'):
        return self.db.value('SELECT appointment_system.booking_promise_route(' + ','.join(map(literal, (who, service, route))) + ');')

    def route_digest(self, route, who='asha', service='asha-first'):
        return self.db.scalar('SELECT appointment_system.settings_digest(appointment_system.booking_promise_route(' +
                              ','.join(map(literal, (who, service, route))) + '));') or None

    def choose(self, route=ABSENT, *, promised=None, day=2, verdict='verified', **changes):
        """A request naming `route` (ABSENT: none), echoing the promise of `promised` (default: the route's, else the
        default route's); a Turnstile verdict for a direct booking, added after the fingerprint as Python adds it."""
        if 'promise' not in changes:
            changes['promise'] = self.route_digest(promised or (route if route is not ABSENT else self.routes()[0]))
        draft = self.draft(start=self.at('10:00', self.local_day(day)), payment=route, **changes)
        if verdict is not ABSENT:
            draft['payload']['turnstile'] = verdict
        return draft


class OneRoute(ChoiceFixture):
    def test_one_route_needs_no_choice_and_may_be_named(self):
        self.assertEqual(self.routes(), ['online'])
        for day, route in ((2, ABSENT), (3, 'online')):
            with self.subTest(route=route):
                answer = self.reserve(self.choose(route, day=day))
                self.assertEqual(answer['code'], 'reserved', answer)
                row = self.booking(answer['booking_id'])
                self.assertEqual((row['payment_method'], row['state']), ('online', 'held'))
        # The route not offered is refused, nothing booked.
        self.refused_booking(self.choose('direct', promised='online', day=4), 'option_unavailable')

    def test_a_direct_only_provider_books_direct_without_naming_it(self):
        self.document['providers'][0]['payment']['online'] = False
        self.use(self.document)
        self.assertEqual(self.routes(), ['direct'])
        answer = self.reserve(self.choose(), account=False)
        self.assertEqual((answer['code'], self.booking(answer['booking_id'])['payment_method']), ('reserved', 'direct'))
        self.refused_booking(self.choose('online', promised='direct', day=3), 'option_unavailable', account=False)

    def test_a_route_word_outside_the_two_is_an_invalid_request(self):
        for value in ('cash', 'Online', 1, True, ['online'], {'route': 'online'}):
            with self.subTest(value=value):
                self.refused_booking(self.choose(value, promised='online'), 'invalid_request')

    def test_a_null_route_is_no_route(self):
        answer = self.reserve(self.choose(None, promised='online'))
        self.assertEqual(answer['code'], 'reserved', answer)


class BothRoutes(ChoiceFixture):
    def setUp(self):
        super().setUp()
        self.both()

    def test_both_are_offered_online_first(self):
        self.assertEqual(self.routes(), ['online', 'direct'])
        online, direct = self.route_promise('online'), self.route_promise('direct')
        self.assertEqual((online['payment'], direct['payment']), ('online', 'direct'))
        self.assertNotEqual(self.route_digest('online'), self.route_digest('direct'))
        # booking_promise is the default route's (077).
        self.assertEqual(self.promised(), online)

    def test_none_named_asks_for_the_choice(self):
        for promised in ('online', 'direct'):
            with self.subTest(promised=promised):
                self.refused_booking(self.choose(promised=promised), 'payment_choice_required')

    def test_the_chosen_route_is_booked_on_its_own_promise(self):
        online = self.reserve(self.choose('online'))
        self.assertEqual(online['code'], 'reserved', online)
        row = self.booking(online['booking_id'])
        self.assertEqual((row['payment_method'], row['state'], row['service_snapshot']['promise']),
                         ('online', 'held', self.route_promise('online')))
        self.assertEqual(self.db.scalar('SELECT count(*) FROM appointment_system.payment_orders WHERE booking_id=' +
                                        literal(online['booking_id']) + ';'), '1')
        direct = self.reserve(self.choose('direct', day=3), account=False)
        self.assertEqual(direct['code'], 'reserved', direct)
        row = self.booking(direct['booking_id'])
        self.assertEqual((row['payment_method'], row['state'], row['hold_expires_at']), ('direct', 'confirmed', None))
        self.assertEqual(row['service_snapshot']['promise'], self.route_promise('direct'))
        self.assertEqual(row['service_snapshot']['promise_digest'], self.route_digest('direct'))
        self.assertEqual(row['service_snapshot']['direct_note'], self.document['providers'][0]['payment']['direct_note'])
        self.assertEqual(self.db.scalar('SELECT count(*) FROM appointment_system.payment_orders WHERE booking_id=' +
                                        literal(direct['booking_id']) + ';'), '0')

    def test_the_other_route_s_promise_is_promise_changed_with_the_chosen_one(self):
        for route, other in (('direct', 'online'), ('online', 'direct')):
            with self.subTest(route=route):
                draft = self.choose(route, promised=other)
                answer = self.reserve(draft)
                self.assertEqual(answer, {'code': 'promise_changed', 'promise': self.route_promise(route),
                                          'promise_digest': self.route_digest(route)})
                self.assertEqual(self.outcome(draft), 'rejected')

    def test_a_direct_choice_is_guarded_as_every_direct_booking(self):
        self.assertFalse(self.route_promise('direct')['phone_code'])
        for verdict, code in ((ABSENT, 'turnstile_required'), ('refused', 'turnstile_required'), ('unavailable', 'turnstile_unavailable')):
            with self.subTest(verdict=verdict):
                self.refused_booking(self.choose('direct', verdict=verdict), code, account=False)
        # And it needs the visitor's phone (as every direct booking).
        self.refused_booking(self.choose('direct', phone=ABSENT), 'invalid_details', account=False)

    def test_online_not_ready_leaves_direct_alone(self):
        self.db.value("SELECT appointment_system.retire_provider_payment_account('asha');")
        self.assertEqual(self.routes(), ['direct'])
        answer = self.reserve(self.choose(), account=False)
        self.assertEqual((answer['code'], self.booking(answer['booking_id'])['payment_method']), ('reserved', 'direct'))
        self.refused_booking(self.choose('online', promised='direct', day=3), 'option_unavailable', account=False)

    def test_neither_route_is_not_bookable(self):
        self.both(direct=False)
        self.db.value("SELECT appointment_system.retire_provider_payment_account('asha');")
        self.assertEqual(self.routes(), [])
        promise = self.promise()
        for route in (ABSENT, 'online', 'direct'):
            with self.subTest(route=route):
                self.refused_booking(self.choose(route, promise=promise or 'a' * 64), 'service_unavailable', account=False)
