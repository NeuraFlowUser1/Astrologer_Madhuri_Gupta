"""Part B of the plug's catalogue (`plug_actions_b.py`; contract `docs/room-plug.md` §15.3; room map §9.2 and §9.6) on
a checked context, without a database: the body forms, room map §9.6 rule 4 for `site.retry` (the vectors below are
shared with `test_sql_plug_catalogue_b`, which runs them through `plug_open` with the Python checks bypassed), the
engine call each action makes in each scope (a provider-scope handler never touches the company login), the feature
filters on `site.state`'s answer (contract §17), the worker's ring and the switch's republish (plan §6), and the four
part A actions part B extends. The same calls on a real database are in `test_sql_plug_catalogue_b.py`."""
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch
from uuid import uuid4

from appointment_system import configuration, owner_operations, plug_actions as part_a, plug_actions_b as part_b, \
    plug_actions_staff
from appointment_system.plug_catalogue import CATALOGUE, FEATURELESS, FEATURES, MASTER, effective, scope_for
from appointment_system.plug_routes import PlugContext, PlugWiring, body_facts, handlers_from_lanes, lane_body, \
    supported_actions
from appointment_system.plug_token import PlugRefused
from appointment_system.service_control import ControlError
from .plug_room import MASTER as MASTER_SUB, OWNER, PROVIDER, STAFF
from .test_owner_operations import WEB, Database, v3_profile
from .test_plug_actions import BODIES as PART_A_BODIES, CSRF, SESSION, STUDIO, SUPPORT, Store, pair

OP = str(uuid4())
CLAIM = str(uuid4())
REFERENCE = str(uuid4())
JOB = str(uuid4())
RECORD = 'record:client:booking:' + str(uuid4()) + ':7'
EVERY_FEATURE = sorted(FEATURES)
ROLES = ('master', 'client_owner', 'client_staff')
NEW = ('site.state', 'site.retry', 'bookings.free_times', 'inquiries.list', 'inquiries.answered', 'payments.list')
EXTENDED = ('bookings.find', 'payments.done', 'website.read', 'connections.finish')

# One well-formed body per part B action; the other forms in FORMS.
BODIES = {
    'site.state': {},
    'site.retry': {'operation_id': OP, 'item': 'delivery:' + JOB, 'expected_revision': 0, 'reason': 'Sent again from the room'},
    'bookings.free_times': {'claim_id': CLAIM},
    'bookings.find': {'name': 'Farhan'},
    'inquiries.list': {},
    'inquiries.answered': {'operation_id': OP, 'request_id': REFERENCE, 'expected_revision': 0,
                           'reason': 'Answered from the room'},
    'payments.list': {},
    'payments.done': {'operation_id': OP, 'kind': 'refund_owed', 'reference': REFERENCE, 'outcome': 'refund_made'},
    'website.read': {},
    'connections.finish': {'attempt_id': CLAIM},
}
FORMS = {
    'site.retry': [{'operation_id': OP, 'item': RECORD, 'reason': 'Checked again from the room'}],
    'bookings.find': [{'mobile': '+919800000011'}, {'email': 'visitor@example.test'}, {'number': '12345678'},
                      {'reference': REFERENCE}],
    'inquiries.list': [{'request_id': REFERENCE}, {'request_id': None}],
    'payments.list': [{'before': '2030-01-10T10:00:00.000000Z|paid:' + REFERENCE}],
    'payments.done': [PART_A_BODIES['payments.done']],
}

# Room map §9.6 rule 4, the shared vectors: (item kind, role, granted features, allowed). `bookings` and `inquiries`
# are each change value with its see value; `see` holds only the two see values.
GRANTS = {'bookings': pair('bookings.change'), 'inquiries': pair('inquiries.answer'),
          'both': pair('bookings.change', 'inquiries.answer'), 'see': ['bookings.see', 'inquiries.see']}
RETRY_EXPECTED = {
    'client_owner': {'delivery': {'bookings', 'both'}, 'message': {'bookings', 'both'},
                     'enquiry-delivery': {'inquiries', 'both'}, 'record': set(), 'payment': set()},
    'client_staff': {'delivery': {'bookings', 'both'}, 'message': {'bookings', 'both'}, 'enquiry-delivery': set(),
                     'record': set(), 'payment': set()},
}
RETRY_VECTORS = tuple(
    [(kind, 'master', None, True) for kind in ('delivery', 'message', 'enquiry-delivery', 'record', 'payment')]
    + [(kind, role, grant, grant in allowed) for role, kinds in RETRY_EXPECTED.items() for kind, allowed in kinds.items()
       for grant in GRANTS])


def item_of(kind):
    return RECORD if kind == 'record' else kind + ':' + JOB


def retry_body(kind):
    if kind == 'record':
        return {'operation_id': OP, 'item': RECORD, 'reason': 'Checked again from the room'}
    return {'operation_id': OP, 'item': item_of(kind), 'expected_revision': 0, 'reason': 'Sent again from the room'}


class Handlers(TestCase):
    def setUp(self):
        bound = patch.object(configuration, '_profile', v3_profile())
        bound.start()
        self.addCleanup(bound.stop)
        self.company, self.store, self.wake, self.publisher = Database(), Store(), Mock(), Mock()
        self.studio = SimpleNamespace(resources=None, google=SimpleNamespace(settings=SimpleNamespace(client_id=WEB)))
        self.wiring = PlugWiring(config=None, company_settings=None, company=self.company, portal_store=self.store,
                                 provider_ring=None, studio=self.studio, publisher=self.publisher, wake=self.wake,
                                 release='2.0.0-rc.1', handlers=handlers_from_lanes())

    def context(self, action, body=None, *, role='master', grants=None, scope='default'):
        rule = CATALOGUE[action]
        grt = None if role == 'master' else tuple(sorted(EVERY_FEATURE if grants is None else grants))
        claims = SimpleNamespace(rol=role, grt=grt, prv=PROVIDER if role == 'client_staff' else None,
                                 sub={'master': MASTER_SUB, 'client_owner': OWNER, 'client_staff': STAFF}[role])
        scope = scope_for(rule, role) if scope == 'default' else scope
        provider = scope == 'provider'
        return PlugContext(claims=claims, rule=rule, body=BODIES[action] if body is None else body,
                           features=effective(grt), scope=scope, lease_id=uuid4(), session=SESSION, csrf=CSRF,
                           client='provider' if provider else WEB, place=STUDIO if provider else SUPPORT,
                           settings_format=3, wiring=self.wiring)

    def run_action(self, action, body=None, **options):
        return part_b.HANDLERS[action](self.context(action, body, **options))

    def refused(self, code, status, action, body=None, **options):
        with self.assertRaises(PlugRefused) as refusal:
            self.run_action(action, body, **options)
        self.assertEqual((refusal.exception.code, refusal.exception.status), (code, status))

    def names(self):
        return [call[0].split('appointment_system.')[1].split('(')[0] for call in self.company.calls]

    def values(self, name):
        return [call[1] for call in self.company.calls if 'appointment_system.' + name + '(' in call[0]][-1]


class Catalogue(TestCase):
    def test_the_six_rows_of_part_b(self):
        rows = {name: (CATALOGUE[name].kind, CATALOGUE[name].scope, set(CATALOGUE[name].roles),
                       set(CATALOGUE[name].features)) for name in NEW}
        every, owners = set(ROLES), {'master', 'client_owner'}
        self.assertEqual(rows, {
            'site.state': ('read', 'any', every, set()),
            'site.retry': ('write', 'any', every, {'bookings.change', 'inquiries.answer'}),
            'bookings.free_times': ('read', 'any', every, {'bookings.change'}),
            'inquiries.list': ('read', 'owner', owners, {'inquiries.see'}),
            'inquiries.answered': ('write', 'owner', owners, {'inquiries.answer'}),
            'payments.list': ('read', 'owner', owners, {'payments.see'})})
        # Chunk 04 (081; plan C3, RD-91) adds the six channel rows (`messages.*`, the master's): 26 before it.
        self.assertEqual(len(CATALOGUE), 32)
        self.assertIn('site.state', FEATURELESS)
        self.assertFalse(any(CATALOGUE[name].old_format for name in NEW))
        self.assertFalse(any(CATALOGUE[name].roles == frozenset(MASTER) for name in NEW))

    def test_the_handlers_laid_over_part_a(self):
        handlers = handlers_from_lanes()
        self.assertEqual(set(handlers), set(CATALOGUE) - {'plug.sign_out'})
        self.assertEqual(set(part_b.HANDLERS), set(NEW) | set(EXTENDED))
        for name in part_b.HANDLERS:
            # 070 (build map 7.4): a team member's handlers lie over part B's for the actions she reaches, each with
            # part B's own handler beneath it (plug_actions_staff.BENEATH) for an owner-scope lease.
            self.assertIs(handlers[name], plug_actions_staff.HANDLERS.get(name, part_b.HANDLERS[name]))
            if name in plug_actions_staff.HANDLERS:
                self.assertIs(plug_actions_staff.BENEATH[name], part_b.HANDLERS[name])
        self.assertEqual(set(part_b.SHAPES), set(part_b.HANDLERS))
        self.assertTrue(set(NEW).isdisjoint(part_a.HANDLERS))
        self.assertEqual(supported_actions(SimpleNamespace(handlers=handlers)), set(CATALOGUE))
        # No records, history or bulk cancel (RD-49, RD-50).
        self.assertFalse({name for name in CATALOGUE if name.startswith('records.')} | {'bookings.cancel_many'}
                         & set(CATALOGUE))


class Shapes(TestCase):
    def test_every_form_fits_once(self):
        for action, body in BODIES.items():
            for form in [body] + FORMS.get(action, []):
                with self.subTest(action=action, form=sorted(form)):
                    part_b.check_request(action, SimpleNamespace(rol='master', grt=None), form)

    def test_bodies_the_room_never_sends(self):
        master = SimpleNamespace(rol='master', grt=None)
        cases = [
            ('site.state', {'x': 1}), ('site.retry', {'operation_id': OP, 'item': 'delivery:' + JOB, 'reason': 'Again'}),
            ('site.retry', retry_body('record') | {'expected_revision': 0}),
            ('site.retry', retry_body('delivery') | {'item': 'delivery:not-a-uuid'}),
            ('site.retry', retry_body('delivery') | {'item': 'enquiry:' + JOB}),
            ('site.retry', retry_body('record') | {'item': 'record:team:booking:' + JOB + ':1'}),
            ('site.retry', retry_body('record') | {'item': 'record:client:booking:' + JOB + ':0'}),
            ('site.retry', retry_body('delivery') | {'expected_revision': '0'}),
            ('bookings.free_times', {'claim_id': 'x'}), ('bookings.find', {'name': 'Asha', 'mobile': '+919800000011'}),
            ('bookings.find', {'name': 3}), ('inquiries.list', {'request_id': 'x'}),
            ('inquiries.answered', BODIES['inquiries.answered'] | {'expected_revision': None}),
            ('payments.list', {'before': 7}),
            ('payments.done', BODIES['payments.done'] | {'kind': 'refund'}),
            ('payments.done', PART_A_BODIES['payments.done'] | {'kind': 'refund_owed'}),
            ('payments.done', BODIES['payments.done'] | {'case_id': CLAIM}), ('website.read', {'a': 1}),
            ('connections.finish', {}), ('plug.hello', {}), ('site.retry', [])]
        for action, body in cases:
            with self.subTest(action=action, body=body), self.assertRaises(PlugRefused) as refusal:
                part_b.check_request(action, master, body)
            self.assertEqual((refusal.exception.code, refusal.exception.status), ('plug_refused', 401))

    def test_rule_four_in_python(self):
        for kind, role, grant, allowed in RETRY_VECTORS:
            with self.subTest(kind=kind, role=role, grant=grant):
                features = None if grant is None else effective(GRANTS[grant])
                self.assertIs(part_b.retry_allowed(item_of(kind), role, features), allowed)
                claims = SimpleNamespace(rol=role, grt=None if grant is None else GRANTS[grant])
                if allowed:
                    part_b.check_request('site.retry', claims, retry_body(kind))
                else:
                    with self.assertRaises(PlugRefused) as refusal:
                        part_b.check_request('site.retry', claims, retry_body(kind))
                    self.assertEqual((refusal.exception.code, refusal.exception.status), ('not_allowed', 403))
        self.assertFalse(part_b.retry_allowed('enquiry:' + JOB, 'master', None))

    def test_step_six_uses_part_b_and_passes_the_item_to_plug_open(self):
        owner = SimpleNamespace(rol='client_owner', grt=tuple(GRANTS['inquiries']), prv=None)
        with self.assertRaises(PlugRefused) as refusal:
            lane_body(CATALOGUE['site.retry'], owner, retry_body('delivery'))
        self.assertEqual(refusal.exception.code, 'not_allowed')
        lane_body(CATALOGUE['bookings.find'], owner, {'name': 'Farhan'})
        lane_body(CATALOGUE['bookings.range'], owner, {'month': '2030-01-01'})
        facts = body_facts(CATALOGUE['site.retry'], owner, retry_body('enquiry-delivery'))
        self.assertEqual(facts.resource, 'enquiry-delivery:' + JOB)
        facts = body_facts(CATALOGUE['payments.done'], SimpleNamespace(rol='master', grt=None, prv=None),
                           BODIES['payments.done'])
        self.assertEqual((facts.reference, facts.operation_id), (REFERENCE, OP))


class SiteState(Handlers):
    ANSWER = {'code': 'ok', 'booking': {'enabled': True}, 'timezone': 'Asia/Kolkata', 'today': '2030-01-10',
              'providers': [{'id': 'asha'}], 'counts': [{'day': '2030-01-10', 'bookings': 2}],
              'items': [{'kind': kind} for kind in part_b.ITEM_FEATURES] + [{'kind': 'new_kind'},
                        {'kind': 'google', 'resource': 'agency_sheet'}],
              'figures': {'bookings_today': 2}}

    def test_owner_scope_reads_the_state_the_switch_and_rings(self):
        self.company.answers = {'studio_site_state': self.ANSWER,
                                'control_control_status': {'progress': 'effective', 'operation_id': None}}
        status, answer = self.run_action('site.state')
        self.assertEqual(status, 200)
        self.assertEqual(answer['booking'], {'enabled': True, 'switch': {'progress': 'effective', 'operation_id': None}})
        self.assertEqual(answer['items'], self.ANSWER['items'])
        self.assertEqual(answer['figures'], {'bookings_today': 2})
        self.assertEqual(self.names(), ['studio_site_state', 'control_control_status'])
        self.assertEqual(self.values('studio_site_state'), (SESSION, WEB, SUPPORT))
        self.wake.publish.assert_called_once_with()
        self.publisher.assert_not_called()

    def test_a_switch_change_on_its_way_is_republished_once(self):
        """Lane W's nudge (build map §15 W-B): republished, read again and rung; an unconfirmed republication keeps
        the first read and does not ring."""
        progress = iter(['accepted', 'effective'])
        self.company.answers = {'studio_site_state': self.ANSWER,
                                'control_control_status': lambda values: {'progress': next(progress)}}
        status, answer = self.run_action('site.state', role='client_owner')
        self.assertEqual((status, answer['booking']['switch']), (200, {'progress': 'effective'}))
        self.publisher.assert_called_once_with()
        self.wake.publish.assert_called_once_with()
        self.assertEqual(self.names(), ['studio_site_state', 'control_control_status', 'control_control_status'])
        self.company.calls.clear()
        self.publisher.reset_mock(), self.wake.reset_mock()
        self.company.answers['control_control_status'] = {'progress': 'accepted'}
        self.publisher.side_effect = ControlError('publication_unavailable', 503)
        status, answer = self.run_action('site.state')
        self.assertEqual((status, answer['booking']['switch']), (200, {'progress': 'accepted'}))
        self.wake.publish.assert_not_called()
        self.assertEqual(self.names(), ['studio_site_state', 'control_control_status'])

    def test_no_publisher_or_wake_wired(self):
        self.wiring = PlugWiring(config=None, company_settings=None, company=self.company, portal_store=self.store,
                                 provider_ring=None, studio=self.studio, publisher=None, wake=None,
                                 release='2.0.0-rc.1', handlers={})
        self.company.answers = {'studio_site_state': self.ANSWER, 'control_control_status': {'progress': 'pending'}}
        self.assertEqual(self.run_action('site.state')[0], 200)

    def test_provider_scope_never_touches_the_company_login(self):
        self.store.answers = {'studio_site_state': self.ANSWER}
        status, answer = self.run_action('site.state', role='client_staff', grants=pair('bookings.change'))
        self.assertEqual(status, 200)
        self.assertEqual(self.company.calls, [])
        self.assertEqual(self.store.calls, [('studio_site_state', (SESSION, 'provider', STUDIO))])
        self.assertEqual(answer['booking'], {'enabled': True})
        self.wake.publish.assert_called_once_with()
        self.publisher.assert_not_called()
        self.store.answers = {'studio_site_state': {'code': 'access_unavailable'}}
        self.refused('lease_ended', 409, 'site.state', role='client_staff')

    def test_each_item_only_with_its_feature(self):
        for grants in ([], ['bookings.see'], pair('bookings.change'), ['inquiries.see'], EVERY_FEATURE):
            with self.subTest(grants=grants):
                shown = part_b.state_for(self.ANSWER, effective(grants))
                kinds = [item['kind'] for item in shown['items']]
                expected = [kind for kind, feature in part_b.ITEM_FEATURES.items()
                            if feature is not None and feature in grants]
                self.assertEqual(kinds, expected)
                self.assertNotIn('figures', shown)
                self.assertEqual('counts' in shown, 'bookings.see' in grants)
                self.assertEqual({name: shown[name] for name in ('booking', 'timezone', 'today', 'providers')},
                                 {name: self.ANSWER[name] for name in ('booking', 'timezone', 'today', 'providers')})
        self.assertIs(part_b.state_for(self.ANSWER, None), self.ANSWER)

    def test_the_team_s_copy_never_reaches_a_client_key(self):
        """Chunk 02's security review M1 (RD-42): a booking email that did not reach the team's copy (`recipient`
        `agency`, 053's copy of every notice to her) or the agency copy is left out for each client role, whatever its
        features, in Python too (the engine leaves it out first, `test_sql_plug_catalogue_b`); the master sees it."""
        team = {'kind': 'booking_message', 'key': 'delivery:' + JOB, 'channel': 'email', 'recipient': 'agency'}
        sheet = dict(team, recipient='agency_sheet')
        visitor = dict(team, key='message:' + JOB, channel='whatsapp', recipient='visitor')
        answer = self.ANSWER | {'items': [team, sheet, visitor]}
        self.assertEqual(part_b.state_for(answer, None)['items'], [team, sheet, visitor])
        for grants in (EVERY_FEATURE, ['bookings.see']):
            with self.subTest(grants=grants):
                self.assertEqual(part_b.state_for(answer, effective(grants))['items'], [visitor])
        for role in ('master', 'client_owner', 'client_staff'):
            with self.subTest(role=role):
                self.company.answers = {'studio_site_state': answer, 'control_control_status': {'progress': 'effective'}}
                self.store.answers = {'studio_site_state': answer}
                status, shown = self.run_action('site.state', role=role)
                self.assertEqual(status, 200)
                self.assertEqual(shown['items'], [team, sheet, visitor] if role == 'master' else [visitor])

    def test_engine_refusals_pass_through(self):
        self.company.answers = {'studio_site_state': {'code': 'access_unavailable'}}
        self.refused('lease_ended', 409, 'site.state')
        self.company.answers = {'studio_site_state': {'code': 'request_conflict'}}
        self.store.answers = {'studio_site_state': {'code': 'invalid_request'}}
        self.assertEqual(self.run_action('site.state'), (409, {'code': 'request_conflict'}))
        self.assertEqual(self.run_action('site.state', role='client_staff'), (422, {'code': 'invalid_request'}))
        self.wake.publish.assert_called_once_with()  # the provider scope's read still rings; the owner's refusal did not


class Retry(Handlers):
    def test_a_job_or_message_through_the_key_s_own_login(self):
        self.company.answers = {'studio_site_retry': {'code': 'retry_queued', 'revision': 1}}
        self.store.answers = {'studio_site_retry': {'code': 'retry_queued', 'revision': 1}}
        for role, kind in (('master', 'payment'), ('client_owner', 'message'), ('client_owner', 'enquiry-delivery'),
                           ('client_staff', 'delivery')):
            with self.subTest(role=role, kind=kind):
                self.wake.reset_mock()
                status, answer = self.run_action('site.retry', retry_body(kind), role=role)
                self.assertEqual((status, answer), (200, {'code': 'retry_queued', 'revision': 1}))
                self.wake.publish.assert_called_once_with()
        self.assertEqual(self.values('studio_site_retry'), (SESSION, WEB, SUPPORT, owner_operations.UUID(OP),
                                                            'enquiry-delivery:' + JOB, 0,
                                                            'Sent again from the room'))
        self.assertEqual(self.store.calls, [('studio_site_retry', (SESSION, 'provider', STUDIO, owner_operations.UUID(OP),
                                                                   'delivery:' + JOB, 0,
                                                                   'Sent again from the room'))])

    def test_a_record_copy_is_checked_again_by_the_master(self):
        self.company.answers = {'company_sheet_recheck': {'code': 'check_queued'}}
        status, answer = self.run_action('site.retry', retry_body('record'))
        self.assertEqual((status, answer), (200, {'code': 'check_queued'}))
        _, role, kind, record_id, sequence = RECORD.split(':')
        self.assertEqual(self.values('company_sheet_recheck'), (SESSION, CSRF, owner_operations.UUID(OP), role, kind,
                                                                owner_operations.UUID(record_id), int(sequence),
                                                                'Checked again from the room'))

    def test_rule_four_in_the_handler(self):
        for kind, role, grant, allowed in RETRY_VECTORS:
            if allowed:
                continue
            with self.subTest(kind=kind, role=role, grant=grant):
                self.refused('not_allowed', 403, 'site.retry', retry_body(kind), role=role, grants=GRANTS[grant])
        self.assertEqual((self.company.calls, self.store.calls), ([], []))

    def test_engine_refusals_and_values(self):
        for code, status in (('retry_unavailable', 409), ('retry_wait', 409), ('item_unavailable', 409),
                             ('revision_changed', 409), ('invalid_request', 422)):
            with self.subTest(code=code):
                self.company.answers = {'studio_site_retry': {'code': code}}
                self.assertEqual(self.run_action('site.retry', retry_body('message')), (status, {'code': code}))
        self.refused('invalid_request', 422, 'site.retry', retry_body('message') | {'reason': 'x'})
        self.refused('invalid_request', 422, 'site.retry', retry_body('record') | {'reason': 'x'})
        self.refused('invalid_request', 422, 'site.retry', retry_body('message') | {'reason': 'Two\nlines'})


class Bookings(Handlers):
    def test_free_times_in_each_scope(self):
        answer = {'code': 'ok', 'times': []}
        self.company.answers = {'studio_move_times': answer}
        self.store.answers = {'studio_move_times': answer}
        for role in ROLES:
            with self.subTest(role=role):
                self.assertEqual(self.run_action('bookings.free_times', role=role), (200, answer))
        self.assertEqual(self.values('studio_move_times'), (SESSION, WEB, SUPPORT, owner_operations.UUID(CLAIM)))
        self.assertEqual(self.store.calls, [('studio_move_times', (SESSION, 'provider', STUDIO, owner_operations.UUID(CLAIM)))])
        self.company.answers = {'studio_move_times': {'code': 'late_reschedule_used'}}
        self.assertEqual(self.run_action('bookings.free_times'), (409, {'code': 'late_reschedule_used'}))

    def test_search_by_mobile_email_or_name_in_owner_scope(self):
        answer = {'code': 'ok', 'items': [{'name': 'Farhan Siddiqui'}]}
        self.company.answers = {'plug_booking_search': answer}
        for body, values in (({'mobile': '+919800000011'}, ('+919800000011', None, None)),
                             ({'email': 'visitor@example.test'}, (None, 'visitor@example.test', None)),
                             ({'name': '  Farhan  '}, (None, None, 'Farhan'))):
            for role in ('master', 'client_owner'):
                with self.subTest(body=body, role=role):
                    self.assertEqual(self.run_action('bookings.find', body, role=role), (200, answer))
                    self.assertEqual(self.values('plug_booking_search'), (SESSION, WEB, SUPPORT) + values)
        self.refused('not_allowed', 403, 'bookings.find', {'name': 'Farhan'}, role='client_staff')
        for body in ({'name': 'Al'}, {'mobile': '98000'}, {'email': 'nobody'}, {'name': 'Asha\tjan'}):
            with self.subTest(body=body):
                self.refused('invalid_request', 422, 'bookings.find', body)

    def test_the_number_and_reference_forms_stay_part_a_s(self):
        self.store.answers = {'studio_booking_by_number': {'code': 'ok', 'history': [1], 'name': 'A'}}
        status, answer = self.run_action('bookings.find', {'number': '12345678'}, role='client_staff')
        self.assertEqual((status, answer), (200, {'code': 'ok', 'name': 'A'}))
        self.refused('not_allowed', 403, 'bookings.find', {'reference': REFERENCE}, role='client_staff')


class Inquiries(Handlers):
    def test_list_and_answered(self):
        self.company.answers = {'plug_inquiries': {'code': 'ok', 'items': [], 'open': None},
                                'studio_inbox_review': {'code': 'review_saved', 'revision': 1}}
        for role in ('master', 'client_owner'):
            with self.subTest(role=role):
                self.assertEqual(self.run_action('inquiries.list', role=role)[0], 200)
                self.assertEqual(self.values('plug_inquiries'), (SESSION, WEB, SUPPORT, None))
                self.assertEqual(self.run_action('inquiries.list', {'request_id': REFERENCE}, role=role)[0], 200)
                self.assertEqual(self.values('plug_inquiries')[3], owner_operations.UUID(REFERENCE))
                self.assertEqual(self.run_action('inquiries.answered', role=role),
                                 (200, {'code': 'review_saved', 'revision': 1}))
                self.assertEqual(self.values('studio_inbox_review'), (SESSION, WEB, SUPPORT, owner_operations.UUID(OP),
                                                                      'enquiry:' + REFERENCE, 0, 'Answered from the room'))
        self.company.answers = {'studio_inbox_review': {'code': 'revision_changed'}}
        self.assertEqual(self.run_action('inquiries.answered'), (409, {'code': 'revision_changed'}))

    def test_never_in_provider_scope(self):
        for action in ('inquiries.list', 'inquiries.answered', 'payments.list'):
            with self.subTest(action=action):
                self.refused('not_allowed', 403, action, scope='provider')
        self.assertEqual(self.company.calls, [])


class Payments(Handlers):
    LIST = {'code': 'ok', 'to_do': {'refunds': [], 'cases': []}, 'figures': [], 'items': [], 'next_cursor': None}

    def test_the_to_do_only_for_the_master(self):
        self.company.answers = {'plug_payments': self.LIST}
        self.assertEqual(self.run_action('payments.list'), (200, self.LIST))
        status, answer = self.run_action('payments.list', {'before': FORMS['payments.list'][0]['before']},
                                         role='client_owner', grants=['payments.see'])
        self.assertEqual((status, answer), (200, {name: value for name, value in self.LIST.items() if name != 'to_do'}))
        self.assertEqual(self.values('plug_payments')[3], FORMS['payments.list'][0]['before'])
        self.company.answers = {'plug_payments': {'code': 'invalid_cursor'}}
        self.assertEqual(self.run_action('payments.list', {'before': 'x'}), (422, {'code': 'invalid_cursor'}))

    def test_refund_owed_and_part_a_s_kinds(self):
        self.company.answers = {'plug_refund_close': {'code': 'refund_closed', 'outcome': 'no_refund'},
                                'studio_inbox_refund_verified': {'code': 'refund_verified'}}
        body = BODIES['payments.done'] | {'outcome': 'no_refund'}
        self.assertEqual(self.run_action('payments.done', body), (200, {'code': 'refund_closed', 'outcome': 'no_refund'}))
        self.assertEqual(self.values('plug_refund_close'), (SESSION, WEB, SUPPORT, owner_operations.UUID(OP),
                                                            owner_operations.UUID(REFERENCE), 'no_refund'))
        self.assertEqual(self.run_action('payments.done', PART_A_BODIES['payments.done']), (200, {'code': 'refund_verified'}))
        self.refused('invalid_request', 422, 'payments.done', body | {'outcome': 'refund_later'})
        self.company.answers = {'plug_refund_close': {'code': 'request_conflict'}}
        self.assertEqual(self.run_action('payments.done', body), (409, {'code': 'request_conflict'}))


class Website(Handlers):
    def setUp(self):
        super().setUp()
        self.company.answers = {
            'plug_settings': {'revision': '4', 'settings': {'version': 3}}, 'plug_providers': {'providers': []},
            'plug_sheet_status': {'records': [], 'total': 0, 'limited': False},
            'plug_payment_accounts': {'code': 'ok', 'accounts': [{'provider_id': 'asha', 'state': 'active',
                                                                   'mode': 'live', 'problem': None,
                                                                   'next_check_at': None}]}}

    def test_the_master_reads_each_person_s_payment_account(self):
        status, answer = self.run_action('website.read')
        self.assertEqual(status, 200)
        self.assertEqual(answer['connections']['payments'], self.company.answers['plug_payment_accounts']['accounts'])
        self.assertIsNone(answer['connections']['google'])
        self.assertEqual(self.values('plug_payment_accounts'), (SESSION, WEB, SUPPORT))

    def test_a_client_reads_no_connections(self):
        status, answer = self.run_action('website.read', role='client_owner')
        self.assertEqual(status, 200)
        self.assertNotIn('connections', answer)
        self.assertNotIn('plug_payment_accounts', self.names())

    def test_an_accounts_refusal_is_answered(self):
        self.company.answers['plug_payment_accounts'] = {'code': 'access_unavailable'}
        self.refused('lease_ended', 409, 'website.read')
        self.company.answers['plug_payment_accounts'] = {'code': 'request_conflict'}
        self.assertEqual(self.run_action('website.read'), (409, {'code': 'request_conflict'}))
        self.company.answers['plug_settings'] = {'code': 'x'}
        with patch.object(part_a, 'website_read', return_value=(409, {'code': 'company_state_changed'})):
            self.assertEqual(self.run_action('website.read'), (409, {'code': 'company_state_changed'}))


class Finish(Handlers):
    def test_a_spreadsheet_is_prepared_after_its_approval(self):
        for resource in ('client_sheet', 'agency_sheet'):
            with self.subTest(resource=resource):
                self.company.answers = {'finish_resource_consent': {'code': 'saved', 'resource': resource}}
                with patch.object(owner_operations, 'workbook_for', return_value={'workbook_url': 'https://w'}) as made:
                    self.assertEqual(self.run_action('connections.finish'),
                                     (200, {'code': 'saved', 'resource': resource, 'workbook_url': 'https://w'}))
                made.assert_called_once_with(self.company, SESSION, CSRF, self.studio, resource)
                self.wake.publish.assert_called()

    def test_a_calendar_has_no_workbook_step_and_refusals_pass(self):
        self.company.answers = {'finish_resource_consent': {'code': 'saved', 'resource': 'calendar_asha'}}
        with patch.object(owner_operations, 'workbook_for') as made:
            self.assertEqual(self.run_action('connections.finish'), (200, {'code': 'saved', 'resource': 'calendar_asha'}))
            made.assert_not_called()
        self.company.answers = {'finish_resource_consent': {'code': 'consent_changed'}}
        self.assertEqual(self.run_action('connections.finish'), (409, {'code': 'consent_changed'}))

    def test_a_failed_preparation_keeps_the_approval_and_answers_its_refusal(self):
        self.company.answers = {'finish_resource_consent': {'code': 'saved', 'resource': 'client_sheet'}}
        for error, answer in ((ControlError('google_connection_unavailable', 409),
                               (409, {'code': 'google_connection_unavailable'})),):
            with patch.object(owner_operations, 'workbook_for', side_effect=error):
                self.assertEqual(self.run_action('connections.finish'), answer)
        with patch.object(owner_operations, 'workbook_for', side_effect=ControlError('workbook_unknown', 503)):
            with self.assertRaises(ControlError):
                self.run_action('connections.finish')


class Scope(Handlers):
    def test_owner_only_actions_refuse_a_lease_without_owner_scope(self):
        for action in ('payments.list', 'payments.done', 'website.read', 'connections.finish', 'inquiries.list'):
            with self.subTest(action=action):
                self.refused('not_allowed', 403, action, scope='provider')
        self.refused('not_allowed', 403, 'site.retry', retry_body('record'), scope='provider')
        self.assertEqual(self.company.calls, [])


class ProviderLogin(TestCase):
    def test_the_provider_store_s_part_b_calls(self):
        from appointment_system.storage import Store
        store = Store.__new__(Store)
        store._call = Mock(return_value={'code': 'ok'})
        self.assertEqual(store.studio_site_state(SESSION, 'provider', STUDIO), {'code': 'ok'})
        store.studio_site_retry(SESSION, 'provider', STUDIO, OP, 'delivery:' + JOB, 0, 'Sent again from the room')
        store.studio_move_times(SESSION, 'provider', STUDIO, CLAIM)
        self.assertEqual([call.args for call in store._call.call_args_list], [
            ('SELECT appointment_system.studio_site_state(%s,%s,%s)', (SESSION, 'provider', STUDIO)),
            ('SELECT appointment_system.studio_site_retry(%s,%s,%s,%s,%s,%s,%s)',
             (SESSION, 'provider', STUDIO, OP, 'delivery:' + JOB, 0, 'Sent again from the room')),
            ('SELECT appointment_system.studio_move_times(%s,%s,%s,%s)', (SESSION, 'provider', STUDIO, CLAIM))])
