"""Shaped copies, end to end (plan chunk 02 section 11; build map 09 request C-T1), all invented.

Each shaped copy is made, filled and moved exactly as `test_move_from_1x` does it (the older release's own tools and
functions, then `tools/install/move.py` stopped after every step and resumed): the one-provider Meet shape with six and
with five services (from 1.0.1-rc.5) and the clinic shape (from 1.2.0-rc.4). Then the 2.0 application runs in this
process on the moved database (as `test_plug_end_to_end.Website` builds it: the real plug wiring and company settings
from their hosting values, the company login over psycopg on the target's own socket, the engine's own pretend
Google), with the moved installation and document as they are, and:

- every part A and part B action (`plug_catalogue.CATALOGUE`) for the master, a client owner with a typical key and,
  at the clinic, a staff key for each doctor, through the test-only room signer (`tests/plug_room.py`; RD-48: no
  passkeys exist): an action the key may not reach answers `403 not_allowed`, every other one reaches the engine;
- a booking made through the version 1/2-shaped booking interface (`booking-browser-native-v3.mjs`: the browser's own
  controller over HTTP), then moved and cancelled through the room;
- the one-provider shapes: a Meet made on the legacy `calendar` with no new approval (G7), through the real worker;
- the clinic: an in-person visit copied to the connected doctor's calendar (G1b), through the real worker; a direct
  booking with Cloudflare's token and one without it refused (through the checkout); both routes kept for both doctors on
  the website's one account, and no limit on open direct bookings for one phone (chunk 04 A1-A3: the eleventh is made);
- a contact message received through the website's form and answered from the room (G5);
- the RD-41 names search over every text file the move wrote (the project's files and the operator's), with the
  operator's private names list when `BOOKING_NAMES_FILE` names one (read as `tools/checks/public_names.py` reads it,
  kept outside the package), else the synthetic names the move was given.

Arranged directly (each has its own tests elsewhere): the moved Google grant's sealed copy is replaced by one sealed
with the test cipher (1.x sealed it with the website's own key, which a test does not have); a payment review case
on a moved booking where the shape has none.

Runs only when asked: `BOOKING_MOVE_PROOF_TARGET` names `abs-implementation-pg16` or `-pg18`, with the older releases
beside this one, `BOOKING_AGE_BINARY` and Node. The older release's tool makes and owns the container, which the proof
removes afterwards; never run it while another tool holds a container of that name.
"""
from copy import deepcopy
import hashlib
import hmac
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
from uuid import uuid4

import httpx
from fastapi.testclient import TestClient

from appointment_system import configuration
from appointment_system.configuration import Profile
from appointment_system.plug_catalogue import CATALOGUE, effective
from appointment_system.settings import BusinessSettings, Installation
from tools.checks import sql_target
from tools.checks.sql_target import LABEL, SQLTarget, command, literal
from . import owed_message_pack as packs
from . import plug_room as room
from .test_move_from_1x import AGE, RELEASE, TARGET, Move, socket
from .test_plug_end_to_end import COMPANY, WEB, Person, Session, Website

# A typical client owner's key: sees everything, changes bookings, hours, the booking switch and the contact
# messages, never fees or the website's words.
TYPICAL = ['booking.change', 'bookings.change', 'bookings.see', 'fees.see', 'hours.change', 'hours.see',
           'inquiries.answer', 'inquiries.see', 'payments.see', 'website.see']
STAFF = ['bookings.change', 'bookings.see', 'inquiries.answer', 'inquiries.see']
# The engine's own refusals an action may pass on when the moved data gives it nothing to act on (each is the
# database's judgement of the request, reached through the plug; contract `docs/room-plug.md` section 19).
ENGINE = {
    'payments.done': {'refund_not_verified', 'resource_not_verified', 'item_unavailable'},
    'connections.finish': {'consent_unavailable'},
    'connections.link': {'existing_obligation_required'},
    'site.retry': {'item_unavailable'},
    # The contact message the 1.x seed wrote was never verified (no code was asked for it).
    'inquiries.answered': {'item_unavailable'},
}


class MovedTarget(SQLTarget):
    """The moved database: the older release's own container. Its label key is that release's, so ownership is
    checked by the label's value, the network and the ports, and the socket by the folder's own proof file."""

    def check_owned(self):
        found = command(['inspect', '--format', '{{json .Config.Labels}}|{{.HostConfig.NetworkMode}}|'
                         '{{json .HostConfig.PortBindings}}', self.name])
        labels, network, ports = found.stdout.strip().split('|')
        if found.returncode or LABEL not in json.loads(labels).values() or network != 'none' or ports not in ('null', '{}'):
            raise ValueError('The target is not an owned test container.')

    def native_socket(self):
        path = Path(socket())
        if path.parent != Path('/tmp') or (path / 'proof-target').read_text() != LABEL + '\n' + self.name + '\n':
            raise ValueError('Native proof socket is not owned.')
        return str(path)

    def release(self):
        """Lets go of the proof lock (the next class's older tool takes it)."""
        handle = sql_target._PROOF_LOCKS.pop(self.name, None)
        if handle is not None:
            handle.close()


class Turnstile:
    """Cloudflare's check as a double: one synthetic token passes."""

    def __init__(self):
        self.calls = []

    def verify(self, token, action, idempotency_key=None):
        from appointment_system.turnstile import VERIFIED
        self.calls.append(token)
        return VERIFIED if token == 'synthetic-token' else None


class EndToEnd(Move):
    """After the move: the application on the moved database, and the room's and visitors' journeys."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.arrive()

    @classmethod
    def arrive(cls):
        cls.db = MovedTarget(TARGET)
        cls.addClassCleanup(cls.db.release)
        cls.declared = cls.db.value('SELECT specification FROM appointment_system.installation WHERE singleton;')
        cls.document = cls.db.value('SELECT appointment_system.current_business();')
        profile = patch.object(configuration, '_profile', Profile(Installation.parse(cls.declared),
                                                                 BusinessSettings.parse(cls.document, allow_default=True)))
        profile.start()
        cls.addClassCleanup(profile.stop)
        for login, purpose in ((WEB, 'web'), (COMPANY, 'company'), ('abs_maintenance', 'maintenance'),
                               ('abs_worker', 'worker'), ('abs_provider', 'provider')):
            cls.db.scalar('SELECT appointment_system.provision_login(' + literal(login) + ',' + literal(purpose) + ');')
        cls.db.scalar('SELECT appointment_system.plug_provision_identities();')
        Website.__dict__['application'].__func__(cls)
        cls.addClassCleanup(cls.browser.close)
        cls.addClassCleanup(cls.http.close)
        cls.providers = [p['id'] for p in cls.document['providers']]

    def setUp(self):
        self.room_key, self.http, self.app = room.KEY, type(self).http, type(self).app
        # A journey sends more writes in a minute than a person would (contract section 5).
        self.db.value('SELECT appointment_system.plug_operator_limits(6000,600,100000);', role='abs_maintenance')
        # The booking switch's change from the room is accepted (202) and becomes effective only when published; no
        # publisher runs in this process, so each test starts with booking on (as `test_plug_end_to_end` does).
        self.db.sql('UPDATE appointment_system.control_product_state SET winning_operation=NULL,enabled=true,'
                    'requested_enabled=true;DELETE FROM appointment_system.control_command_progress;'
                    'DELETE FROM appointment_system.control_publications;DELETE FROM appointment_system.control_operations;')
        self.addCleanup(self.db.sql, 'UPDATE appointment_system.control_product_state SET winning_operation=NULL,'
                        'enabled=true,requested_enabled=true;')

    def book(self, provider, days, *, phone=None, turnstile=True):
        """A visitor's direct booking of `provider`'s first service through the public checkout (Cloudflare's token
        passed, as the web layer marks it before the call), at the first free start `days` from today. Chunk 04 A1: the
        visitor chooses the direct route (`payment`, required while both are offered) with that route's promise."""
        from appointment_system.serialization import fingerprint
        service = [s['id'] for s in self.document['services'] if s['provider_id'] == provider][0]
        for day in range(days, days + 8):
            starts = self.db.value("SELECT jsonb_agg(x->>'starts_at' ORDER BY x->>'starts_at') FROM jsonb_array_elements("
                                   'appointment_system.available_times(' + literal(service) + ',' + literal(str(self.day(day))) +
                                   "::date,1)->'slots') x;", role=WEB)
            if starts:
                break
        self.assertTrue(starts, (provider, days))
        promise = self.db.scalar('SELECT appointment_system.settings_digest(appointment_system.booking_promise_route('
                                 + literal(provider) + ',' + literal(service) + ",'direct'));")
        context, request, receipt = str(uuid4()), str(uuid4()), uuid4().hex * 2
        self.db.sql('SELECT appointment_system.api_create_context(' + literal(context) + ',' + literal(uuid4().hex * 2) +
                    ');', role=WEB)
        payload = {'request_id': request, 'full_name': 'Synthetic Visitor', 'phone': phone or '+9198' + str(
            uuid4().int % 10 ** 8).zfill(8), 'service_id': service, 'starts_at': starts[0], 'questions': 1, 'notes': '',
                   'normalization_version': 3, 'promise': promise, 'booking_for': 'self', 'language': 'en',
                   'payment': 'direct'}
        values = ','.join(literal(value) for value in (context, request, receipt, fingerprint(payload)))
        self.assertEqual(self.db.scalar('SELECT appointment_system.admit_checkout(' + values + ');', role=WEB), 'pending')
        return self.db.value('SELECT appointment_system.reserve_configured_checkout(' + values + ',' +
                             literal(payload | ({'turnstile': 'verified'} if turnstile else {})) + '::jsonb,NULL);',
                             role=WEB)

    send, ok, refused, record, count = Website.send, Website.ok, Website.refused, Website.record, Website.count
    day, at = Website.day, Website.at

    # ---- the moved data ----
    def bookings(self, where="b.state='confirmed' AND b.starts_at>clock_timestamp()"):
        return self.db.value(
            "SELECT coalesce(jsonb_agg(jsonb_build_object('booking',b.id,'claim',c.id,'number',b.booking_number,"
            "'reference',b.request_id,'provider',b.resource_id,'revision',b.revision,'phone',b.phone,'email',b.email,"
            "'day',((b.starts_at AT TIME ZONE b.practice_timezone)::date)::text,'starts_at',b.starts_at) ORDER BY b.starts_at),'[]') "
            'FROM appointment_system.bookings b JOIN appointment_system.slot_claims c ON c.booking_id=b.id AND c.released_at IS NULL '
            'WHERE ' + where + ';')

    def open_day(self, first=2):
        """The first day from `first` days on with a free start for the website's first service (the interface's own
        default choice)."""
        service = [s['id'] for s in self.document['services'] if s.get('enabled', True)][0]
        for days in range(first, first + 14):
            if self.db.value("SELECT appointment_system.available_times(" + literal(service) + ',' +
                             literal(str(self.day(days))) + "::date,1)->'slots';", role=WEB):
                return self.day(days)
        self.fail('no free day for ' + service)

    def switch(self):
        return self.db.value("SELECT jsonb_build_object('generation',restore_generation,'revision',revision::text) "
                             'FROM appointment_system.control_product_state WHERE singleton;')

    def enquiry(self):
        return self.db.scalar('SELECT request_id::text FROM appointment_system.enquiries ORDER BY created_at DESC LIMIT 1;')

    def case(self, booking):
        """An open payment review case: the one the move kept, else one written on this booking (arranged directly)."""
        found = self.db.scalar('SELECT id::text FROM appointment_system.payment_cases WHERE resolved_at IS NULL ORDER BY id LIMIT 1;')
        if found:
            return found
        identifier = str(uuid4())
        self.db.sql('INSERT INTO appointment_system.payment_cases(id,booking_id,event_key,reason) VALUES(' + literal(identifier) +
                    ',' + literal(booking['booking']) + ',' + literal('synthetic:' + identifier) + ",'payment_mismatch');")
        return identifier

    # ---- every action of the catalogue for one key ----
    def reachable(self, person, action):
        rule = CATALOGUE[action]
        if person.role not in rule.roles:
            return False
        return person.role == 'master' or not rule.features or bool(effective(person.grants) & rule.features)

    def attempt(self, session, action, body, outcomes, *, allowed=None, refusal=None):
        """Sends one action; answers (status, code). Unreachable for the key: `403 not_allowed`. Reachable: one of
        `outcomes`, `(2xx, None)` or an engine refusal the moved data explains (`ENGINE`)."""
        person = session.person
        answer = self.send(session, action, body)
        status = answer.status_code
        code = answer.json().get('code') if 'json' in answer.headers.get('content-type', '') else None
        reach = self.reachable(person, action) if allowed is None else allowed
        if not reach:
            self.assertEqual((status, code), refusal or (403, 'not_allowed'), (person.role, action, answer.text))
        elif (status, code) not in outcomes:
            self.assertTrue(status in (200, 202) or (status == 409 and code in ENGINE.get(action, ())),
                            (person.role, action, body, status, answer.text[:400]))
        outcomes.setdefault((status, code), True)
        self.results.setdefault(action, set()).add((person.role, status, code))
        return status, answer.json()

    def every_action(self, person, provider=None):
        """Every catalogue action for one key, with bodies built from the moved data; answers what each answered."""
        self.results = {}
        session = Session(person)
        where = "b.state='confirmed' AND b.starts_at>clock_timestamp()" + (
            '' if provider is None else ' AND b.resource_id=' + literal(provider))
        if provider is not None and len(self.bookings(where)) < 2:
            # The 1.x seed booked the first doctor only: each other doctor gets two visitors' bookings now.
            for days in (4, 6):
                self.assertEqual(self.book(provider, days)['code'], 'reserved')
        mine = self.bookings(where)
        self.assertTrue(mine, 'the move kept upcoming bookings')
        first, last = mine[0], mine[-1]
        place = provider or first['provider']
        out = {}
        status, hello = self.attempt(session, 'plug.hello', {}, {})
        self.assertEqual(hello['settings_format'], 3)
        if person.role == 'master':
            self.assertEqual(hello['actions'], sorted(CATALOGUE))
        out['site.state'] = self.attempt(session, 'site.state', {}, {})
        switch = self.switch()
        for enabled in (False, True):
            self.attempt(session, 'site.booking', {'operation_id': room.operation(), 'generation': switch['generation'],
                                                   'revision': self.switch()['revision'], 'enabled': enabled,
                                                   'reason': 'Booking switched from the room'}, {(202, None): 1})
        for body in ({'day': first['day']}, {'from': first['day'], 'to': last['day']}, {'month': first['day']}):
            status, answer = self.attempt(session, 'bookings.range', body, {})
            if status == 200 and 'month' not in body:
                self.assertIn(first['claim'], json.dumps(answer))
        # A booking made by 1.x had no booking number: the move numbered every open one (069, build map 7.2), so it is
        # found by its new number as by its old reference.
        self.assertRegex(first['number'] or '', '^[1-9][0-9]{7}$')
        forms = [{'reference': first['reference']}, {'mobile': first['phone']}, {'number': first['number']}]
        for body in forms:
            # Since 070 a staff key finds her own bookings by every form (contract section 15.4).
            status, found = self.attempt(session, 'bookings.find', body, {}, refusal=(403, 'not_allowed'))
            if status == 200 and 'mobile' not in body:
                self.assertIn(first['claim'], json.dumps(found), body)
        status, detail = self.attempt(session, 'bookings.detail', {'claim_id': first['claim']}, {})
        if status == 200:
            # A version 1 booking's facts name no provider (its snapshot's facts version 1); later ones do.
            self.assertEqual(detail.get('resource_id', first['provider']), first['provider'])
            self.assertNotIn('history', detail)
        status, free = self.attempt(session, 'bookings.free_times', {'claim_id': first['claim']}, {})
        times = [item for item in re.findall(r'"(\d{4}-\d\d-\d\dT[^"]+)"', json.dumps(free)) if item != first['starts_at']]
        if status == 200 and times:
            moved = self.attempt(session, 'bookings.move', {
                'operation_id': room.operation(), 'claim_id': first['claim'], 'expected_revision': first['revision'],
                'starts_at': times[-1], 'reason': 'Moved from the room'}, {})
            if moved[0] == 200:
                self.assertEqual(moved[1]['code'], 'rescheduled', moved)
        else:
            self.attempt(session, 'bookings.move', {
                'operation_id': room.operation(), 'claim_id': first['claim'], 'expected_revision': first['revision'],
                'starts_at': first['starts_at'], 'reason': 'Moved from the room'}, {(409, 'revision_changed'): 1,
                                                                                    (409, 'time_already_reserved'): 1})
        # The master cancels any time; a client key only once the appointment has started (RD-50).
        target = last if person.role == 'master' else (self.bookings(
            "b.state='confirmed' AND b.starts_at<=clock_timestamp()" + ('' if provider is None else
                                                                         ' AND b.resource_id=' + literal(provider))) or [last])[0]
        target = self.bookings('b.id=' + literal(target['booking']))[0]
        status, cancelled = self.attempt(session, 'bookings.cancel', {
            'operation_id': room.operation(), 'claim_id': target['claim'], 'expected_revision': target['revision'],
            'reason': 'Cancelled from the room'}, {(409, 'cancel_not_started'): 1})
        if status == 200:
            self.assertEqual(cancelled['code'], 'cancelled', cancelled)
        if self.reachable(person, 'bookings.correct_contact'):
            again = self.bookings("b.id=" + literal(mine[1]['booking'] if len(mine) > 2 else first['booking']))[0]
            # A booking paid online needs its verified payment's id (contract section 15.2).
            paid = self.db.scalar("SELECT payment_id FROM appointment_system.payment_observations WHERE status='captured' "
                                  'AND booking_id=' + literal(again['booking']) + ' LIMIT 1;')
            self.attempt(session, 'bookings.correct_contact', {
                'operation_id': room.operation(), 'reference': again['reference'], 'expected_revision': again['revision'],
                'reason': 'Corrected from the room', 'verification_confirmed': True,
                'phone': '+9198765' + str(uuid4().int % 10 ** 5).zfill(5)} | ({'verified_payment_id': paid} if paid else {})
                # A booking whose frozen rules required an email keeps one (the engine's `invalid_change` otherwise); the
                # 1.x fixtures' addresses are reserved `.test` names the email check refuses, so a deliverable one is given.
                | ({'email': 'visitor@example.com'} if again['email'] else {}),
                {(200, None): 1})
        else:
            self.attempt(session, 'bookings.correct_contact', {
                'operation_id': room.operation(), 'reference': first['reference'], 'expected_revision': 1,
                'reason': 'Corrected from the room', 'verification_confirmed': True, 'phone': '+919876543299'}, {})
        closed_day = self.at('10:00', 40)
        status, closed = self.attempt(session, 'bookings.close_time', {
            'operation_id': room.operation(), 'resource_id': place, 'starts_at': closed_day,
            'ends_at': self.at('11:00', 40), 'reason': 'Closed from the room'}, {})
        claim = closed['claim_ids'][0] if status == 200 else str(uuid4())
        status, reopened = self.attempt(session, 'bookings.open_time', {'operation_id': room.operation(), 'claim_id': claim,
                                                                        'reason': 'Reopened from the room'}, {})
        if status == 200:
            self.assertEqual(reopened['code'], 'reopened')
        # Hours, fees, website: each read, then each save of its own members.
        status, hours = self.attempt(session, 'hours.read', {}, {})
        status_w, website = self.attempt(session, 'website.read', {}, {})
        if status == 200 and status_w == 200:
            entry = [item for item in hours['providers'] if item['id'] == place][0]
            contact = [item for item in website['contacts'] if item['provider'] == place][0]
            profile = {'hours': entry['hours'], 'contact_hours': entry['contact_hours'], 'contact': contact['contact'],
                       'answering_phone': contact['answering_phone']}
            self.attempt(session, 'hours.save', {'operation_id': room.operation(), 'provider': place,
                                                 'revision': entry['revision'], 'profile': profile,
                                                 'reason': 'Hours saved from the room'}, {})
        else:
            self.attempt(session, 'hours.save', {'operation_id': room.operation(), 'provider': place, 'revision': '1',
                                                 'profile': {}, 'reason': 'Hours saved from the room'}, {})
        status, fees = self.attempt(session, 'fees.read', {}, {})
        if status == 200:
            self.assertNotIn('agency_email', json.dumps(fees))
            dearer = deepcopy(fees['settings'])
            dearer['services'][0]['pricing']['amount_paise'] += 10000
            self.attempt(session, 'fees.save', {'operation_id': room.operation(), 'revision': fees['revision'],
                                                'settings': dearer, 'reason': 'Fee changed from the room'}, {})
        else:
            self.attempt(session, 'fees.save', {'operation_id': room.operation(), 'revision': '1', 'settings': {},
                                                'reason': 'Fee changed from the room'}, {})
        status, website = self.attempt(session, 'website.read', {}, {})
        if status == 200:
            if person.role != 'master':
                self.assertNotIn('connections', website)
            notice = deepcopy(website['settings']) | {'notice_minutes': website['settings']['notice_minutes'] + 30}
            self.attempt(session, 'website.save', {'operation_id': room.operation(), 'revision': website['revision'],
                                                   'settings': notice, 'reason': 'Notice changed from the room'}, {})
        else:
            self.attempt(session, 'website.save', {'operation_id': room.operation(), 'revision': '1', 'settings': {},
                                                   'reason': 'Notice changed from the room'}, {})
        # Payments, contact messages, the worker's items.
        status, payments = self.attempt(session, 'payments.list', {}, {})
        self.attempt(session, 'payments.done', {'operation_id': room.operation(), 'kind': 'refund',
                                                'case_id': self.case(first), 'expected_revision': 0,
                                                'reason': 'Reviewed from the room'}, {})
        status, inquiries = self.attempt(session, 'inquiries.list', {}, {})
        request = self.enquiry()
        if request:
            self.attempt(session, 'inquiries.answered', {'operation_id': room.operation(), 'request_id': request,
                                                         'expected_revision': 0, 'reason': 'Answered from the room'},
                         {(409, 'revision_changed'): 1})
        job = self.db.scalar("SELECT id::text FROM appointment_system.delivery_jobs WHERE booking_id=" +
                             literal(first['booking']) + ' ORDER BY id LIMIT 1;') or str(uuid4())
        self.attempt(session, 'site.retry', {'operation_id': room.operation(), 'item': 'delivery:' + job,
                                             'expected_revision': 0, 'reason': 'Sent again from the room'},
                     {(409, 'revision_changed'): 1, (409, 'request_conflict'): 1})
        # Her own calendar where the installation declares one, else the website's own calendar.
        # (A converted one-provider website's `default` meets on the website's own `calendar`, G7.)
        resource = ('calendar_' + place if place != 'default' and place in (self.declared.get('resource_calendars') or {})
                    else 'calendar')
        # A client owner's link: only on a one-person website and only while her calendar needs reconnecting (room map
        # section 9.6 rule 3; that case is `test_sql_format_3_gains.ConvertedLinkSQL`'s). The moved calendar is healthy.
        self.attempt(session, 'connections.link', {'operation_id': room.operation(), 'resource': resource,
                                                   'reason': 'Connect from the room'}, {},
                     allowed=person.role == 'master')
        self.attempt(session, 'connections.finish', {'attempt_id': str(uuid4())}, {})
        # Chunk 04 (081, contract section 15.7; plan C3, RD-91): the six master-only `messages.*` rows joined the
        # catalogue after this proof was written; each is sent once on the moved data.
        reason = 'Messages from the room'
        self.attempt(session, 'messages.state', {}, {})
        # The moved website declares no MSG91 (SMS and WhatsApp are off until switched on, RD-81): nothing connects,
        # and nothing was ever connected to check or disconnect.
        for action, refused in (('messages.connect', (422, 'msg91_missing')), ('messages.check', (409, 'not_connected')),
                                ('messages.disconnect', (409, 'not_connected'))):
            self.attempt(session, action, {'operation_id': room.operation(), 'channel': 'sms', 'reason': reason},
                         {refused: 1})
        self.attempt(session, 'messages.pack_load', {'operation_id': room.operation(), 'pack': packs.build(),
                                                     'reason': reason}, {})
        # A key the loaded pack does not hold is named as such (the registration itself is `test_sql_plug_messages`').
        self.attempt(session, 'messages.ids', {'operation_id': room.operation(),
                                               'rows': [{'pack_template_key': 'k', 'submit_digest': 'd'}],
                                               'reason': reason}, {(422, 'messages_ids_template_unknown'): 1})
        self.assertEqual(self.ok(session, 'plug.sign_out'), {'code': 'signed_out'})
        self.refused(session, 'bookings.detail', {'claim_id': first['claim']},
                     code='sign_in_required', status=403)
        self.assertEqual(sorted(self.results), sorted(CATALOGUE.keys() - {'plug.sign_out'}))
        return self.results

    def test_every_action_for_the_master(self):
        results = self.every_action(Person('master'))
        reached = {action for action, rows in results.items() if any(s not in (401, 403) for _, s, _ in rows)}
        self.assertEqual(reached, set(CATALOGUE) - {'plug.sign_out'})

    def test_every_action_for_a_client_owner_with_a_typical_key(self):
        results = self.every_action(Person('client_owner', grants=TYPICAL))
        self.assertIn(('client_owner', 403, 'not_allowed'), results['fees.save'])
        self.assertIn(('client_owner', 403, 'not_allowed'), results['payments.done'])
        self.assertIn(('client_owner', 403, 'not_allowed'), results['connections.finish'])

    # ---- chunk 03 on the moved data (plan section 11: F's change rule and `asked_by`, M's read limit) ----
    def old_upcoming(self):
        """The moved 1.x bookings still to come, confirmed (their snapshots name no format 3 document)."""
        return self.bookings("b.state='confirmed' AND b.starts_at>clock_timestamp() AND "
                             "b.service_snapshot->'settings_version' IS DISTINCT FROM '3'::jsonb")

    def last_action(self, booking):
        return self.db.value('SELECT to_jsonb(a) FROM appointment_system.staff_appointment_actions a WHERE booking_id=' +
                             literal(booking) + ' ORDER BY a.revision DESC LIMIT 1;')

    def test_a_moved_booking_keeps_its_own_change_rule_when_the_website_changes_its_own(self):
        """071 (plan section 7.1, decision J4): a moved 1.x booking follows the change rule of its own 1.x document
        (`bookings.policy_version`): `legacy_notice` for a version 1 website, the clinic's own `appointment_changes`
        for a version 2 one. After the master turns the website to the other rule, the old booking's detail still
        answers its own, a booking made since answers the website's new one, and the master's move of the old booking
        records the old booking's own rule and its own document's version."""
        master = Session(Person('master'))
        saved = self.fixture['saved']
        own = 'staff_discretion' if saved['version'] == 2 and saved.get('appointment_changes') == 'staff_discretion' \
            else 'legacy_notice'
        other = 'legacy_notice' if own == 'staff_discretion' else 'staff_discretion'
        old = self.old_upcoming()
        self.assertTrue(old, 'the move kept upcoming 1.x bookings')
        booking = old[-1]

        def rule(claim):
            return self.ok(master, 'bookings.detail', {'claim_id': claim})['appointment_changes']

        def website_rule(value):
            website = self.ok(master, 'website.read')
            self.ok(master, 'website.save', {'operation_id': room.operation(), 'revision': website['revision'],
                                             'settings': deepcopy(website['settings']) | {'appointment_changes': value},
                                             'reason': 'Change rule set from the room'})
        self.assertEqual(rule(booking['claim']), own)
        website_rule(other)
        self.addCleanup(website_rule, own)
        self.assertEqual(self.db.value('SELECT appointment_system.current_business();')['appointment_changes'], other)
        # The booking made since goes through the website's own interface, as a visitor's would (online or direct).
        receipt, _, _ = self.interface('online' if self.document['providers'][0]['payment']['online'] else 'direct')
        new = self.bookings('b.booking_number=' + literal(receipt['booking_number']))[0]
        self.assertEqual((rule(booking['claim']), rule(new['claim'])), (own, other))
        free = self.ok(master, 'bookings.free_times', {'claim_id': booking['claim']})
        times = [item for item in re.findall(r'"(\d{4}-\d\d-\d\dT[^"]+)"', json.dumps(free)) if item != booking['starts_at']]
        self.assertTrue(times, free)
        moved = self.ok(master, 'bookings.move', {'operation_id': room.operation(), 'claim_id': booking['claim'],
                                                 'expected_revision': booking['revision'], 'starts_at': times[-1],
                                                 'reason': 'Moved from the room'})
        self.assertEqual(moved['code'], 'rescheduled', moved)
        action = self.last_action(booking['booking'])
        version = self.db.scalar('SELECT policy_version FROM appointment_system.bookings WHERE id=' +
                                 literal(booking['booking']) + ';')
        self.assertEqual((action['action'], action['change_policy_mode'], action['change_policy_version']),
                         ('reschedule', own, version))
        self.assertNotEqual(version, self.db.scalar('SELECT policy_version FROM appointment_system.intake_settings;'))

    def test_the_master_s_cancel_of_a_moved_booking_stores_who_asked_and_never_answers_it(self):
        """071 (plan section 7.2, decision J3, RD-49): on a moved 1.x booking a client owner's cancel naming who asked is
        refused (403 `not_allowed`) with nothing written; the master's is cancelled, the word is stored on the cancel's
        own record and is in no answer, the cancel's nor the booking's detail."""
        master, owner = Session(Person('master')), Session(Person('client_owner', grants=TYPICAL))
        booking = self.old_upcoming()[0]
        body = {'claim_id': booking['claim'], 'expected_revision': booking['revision'], 'reason': 'Cancelled from the room',
                'asked_by': 'client'}
        actions = self.count('staff_appointment_actions')
        self.refused(owner, 'bookings.cancel', body | {'operation_id': room.operation()}, code='not_allowed', status=403)
        self.assertEqual((self.count('staff_appointment_actions'), self.bookings('b.id=' + literal(booking['booking']))),
                         (actions, [booking]))
        answer = self.send(master, 'bookings.cancel', body | {'operation_id': room.operation()})
        self.assertEqual((answer.status_code, answer.json()['code']), (200, 'cancelled'), answer.text)
        self.assertNotIn('asked_by', answer.text)
        action = self.last_action(booking['booking'])
        self.assertEqual((action['action'], action['asked_by']), ('cancel', 'client'))
        self.assertNotIn('asked_by', self.send(master, 'bookings.detail', {'claim_id': booking['claim']}).text)

    def test_a_save_past_the_read_limit_is_refused_on_the_moved_website_and_changes_nothing(self):
        """069 (plan section 5; build map 10 section 7.1): the moved website grown past the read's limit (arranged
        directly, as `test_sql_staff_own.ReadLimit` arranges it: the website's switches and reviews at their largest and
        thirty more people (`PEOPLE`), three services each, with the longest week, so the largest read passes 120,000 bytes);
        then the master's website save, the master's and a client owner's hours saves are refused with 422
        `read_too_large` by the database (Python's pre-check lets them through), and nothing is written. Runs last in
        its class (`load_tests`): it leaves the website past its limit."""
        from appointment_system.read_budget import LIMIT, lower_bound
        catalogue = json.loads((Path(__file__).parent / 'fixtures' / 'format-3-gains' / 'catalogue.json').read_text(
            encoding='utf-8'))
        document = deepcopy(self.db.value('SELECT appointment_system.current_business();'))

        def languages(value):
            """The catalogue's words in the moved website's own languages only (it is written in two)."""
            if isinstance(value, dict) and value and set(value) <= {'en', 'hi'}:
                return {name: words for name, words in value.items() if name in document['languages']}
            if isinstance(value, dict):
                return {name: languages(item) for name, item in value.items()}
            return [languages(item) for item in value] if isinstance(value, list) else value
        document |= languages(deepcopy(catalogue['largest']))
        first = document['providers'][0]
        service = [item for item in document['services'] if item['provider_id'] == first['id']][0]
        week = [{'weekday': day, 'start': '%02d:00' % (6 + 3 * n), 'end': '%02d:00' % (8 + 3 * n),
                 'start_grace_minutes': 10, 'extra_starts': []} for day in range(7) for n in range(4)]
        contact = [{'weekday': day, 'start': '%02d:00' % (7 + 3 * n), 'end': '%02d:00' % (9 + 3 * n)}
                   for day in range(7) for n in range(4)]
        for n in range(PEOPLE):
            person = deepcopy(first) | {'id': 'person-%d' % n, 'names': {'en': 'Person %d ji' % n},
                                        'status': 'active', 'shown': True}
            person['seller'] = dict(person['seller'], receipt_prefix='P' + chr(65 + n % 26) + chr(65 + n // 26))
            document['providers'].append(person)
            for s in range(3):
                document['services'].append(deepcopy(service) | {'id': 'person-%d-s%d' % (n, s), 'provider_id': person['id'],
                                                                 'names': {'en': 'Consultation %d-%d' % (n, s)}})
        document = BusinessSettings.parse(document, allow_default=True).document
        self.assertLessEqual(lower_bound(document), LIMIT)
        spec = literal(document) + '::jsonb'
        self.db.sql('INSERT INTO appointment_system.booking_policies(version,specification) VALUES(appointment_system.'
                    'settings_digest(' + spec + '),' + spec + ') ON CONFLICT DO NOTHING;UPDATE appointment_system.'
                    'intake_settings SET policy_version=appointment_system.settings_digest(' + spec + ') WHERE singleton;'
                    "INSERT INTO appointment_system.provider_profiles(provider_id,updated_by,hours,contact_hours) SELECT "
                    "'person-'||n,'test'," + literal(week) + '::jsonb,' + literal(contact) + '::jsonb FROM generate_series(0,' + str(PEOPLE - 1) + ') n '
                    'ON CONFLICT(provider_id) DO UPDATE SET hours=excluded.hours,contact_hours=excluded.contact_hours;')
        self.assertGreater(int(self.db.scalar('SELECT appointment_system.public_read_size();')), LIMIT)
        state = ("SELECT jsonb_build_object('policy',(SELECT policy_version FROM appointment_system.intake_settings),"
                 "'profiles',(SELECT jsonb_agg(to_jsonb(r) ORDER BY provider_id) FROM appointment_system.provider_profiles r),"
                 "'read',(SELECT revision::text FROM appointment_system.public_read_state),"
                 "'actions',(SELECT count(*) FROM appointment_system.provider_profile_actions)+"
                 "(SELECT count(*) FROM appointment_system.company_configuration_actions));")
        before = self.db.value(state)
        master, owner = Session(Person('master')), Session(Person('client_owner', grants=TYPICAL))
        website = self.ok(master, 'website.read')
        notice = deepcopy(website['settings']) | {'notice_minutes': website['settings']['notice_minutes'] + 30}
        self.refused(master, 'website.save', {'operation_id': room.operation(), 'revision': website['revision'],
                                              'settings': notice, 'reason': 'Notice changed from the room'},
                     code='read_too_large', status=422)
        contact = [item for item in website['contacts'] if item['provider'] == first['id']][0]
        week = [{'weekday': day, 'start': '10:00', 'end': '13:00', 'start_grace_minutes': 10, 'extra_starts': []}
                for day in range(7)]
        for session in (master, owner):
            hours = [item for item in self.ok(session, 'hours.read')['providers'] if item['id'] == first['id']][0]
            profile = {'hours': week, 'contact_hours': hours['contact_hours'], 'contact': contact['contact'],
                       'answering_phone': contact['answering_phone']}
            self.refused(session, 'hours.save', {'operation_id': room.operation(), 'provider': first['id'],
                                                 'revision': hours['revision'], 'profile': profile,
                                                 'reason': 'Hours changed from the room'},
                         code='read_too_large', status=422)
        self.assertEqual(self.db.value(state), before)

    # ---- the booking interface (plan section 7) ----
    def interface(self, shape, *, phone='9876543210', expect_receipt=True):
        """One visitor's journey through the browser's own controller over HTTP (the version 1/2-shaped interface);
        answers the receipt and the paths it asked."""
        from appointment_system.application import create_application
        from appointment_system.payment_configuration import ModeRule
        from appointment_system.razorpay import Credentials, order_receipt
        from appointment_system.recovery import Accounts
        from appointment_system.secret_configuration import booking_settings
        from appointment_system.webhook import WebhookAccount, WebhookRegistry
        from .child_stream import ChildLines
        from .sql_store import IsolatedStore
        from .test_application import Reader, environment
        from appointment_system.booking_verification import VerificationSecrets
        from appointment_system.email_configuration import connection
        from appointment_system.resend_email import ResendSender
        from appointment_system.serialization import canonical
        from .test_application import protection
        from .test_mail_contracts import document as mail_document
        hosting = environment() | {
            'BOOKING_VERIFICATION_DIGEST_KEYS': canonical(protection('booking-verification-digest', 11)),
            'BOOKING_VERIFICATION_ENCRYPTION_KEYS': canonical(protection('booking-verification-encryption', 12))}
        settings, codes = booking_settings(hosting), VerificationSecrets.from_environment(hosting)
        # The website's mail connection (the engine's pretend Resend: every email is kept here, none leaves).
        declared, sent = connection(json.dumps(mail_document())), []
        self.db.scalar('SELECT appointment_system.configure_mail_connection(' + literal({
            'account_id': declared.account_id, 'active_key_id': declared.active_key_id,
            'retained_keys': list(declared.keys), 'legacy_identities': mail_document()['legacy_identities']}) +
            '::jsonb,20,600);')
        sender = ResendSender(declared.pinned('k2'), httpx.MockTransport(
            lambda request: sent.append(request) or httpx.Response(200, json={'id': str(uuid4())})), declared)
        adapter = Mock()
        adapter.credentials = Credentials('SyntheticMerchant', 'test', 'fixture', 'rzp_test_demo', 'synthetic-secret')
        adapter.creation_allowed = True
        captured, order, paid = False, {}, 'pay_' + uuid4().hex[:14]

        def create(identifier, amount, **kwargs):
            order.clear()
            order.update({'id': 'order_' + identifier[:8], 'entity': 'order', 'amount': amount, 'currency': 'INR',
                          'receipt': order_receipt(identifier, 'test'), 'partial_payment': False, 'status': 'created',
                          'amount_paid': 0, 'amount_due': amount})
            return dict(order)

        def payments(_):
            items = [{'id': paid, 'entity': 'payment', 'order_id': order['id'], 'amount': order['amount'], 'currency': 'INR',
                      'status': 'captured', 'captured': True, 'amount_refunded': 0}] if captured else []
            return {'entity': 'collection', 'count': len(items), 'items': items}
        adapter.create_order.side_effect = create
        adapter.order.side_effect = lambda _: dict(order)
        adapter.order_payments.side_effect = payments
        adapter.payment.side_effect = lambda _: payments(None)['items'][0]
        # Chunk 04 A3: the moved clinic's doctors share the website's account (`BOOKING_RAZORPAY_WEBSITE`, holder `*`).
        shared = self.document['providers'][0]['payment'].get('account') == 'website'
        accounts = Accounts([adapter], current_versions={('SyntheticMerchant', 'test'): 'fixture'},
                            providers={'SyntheticMerchant': '*' if shared else self.providers[0]})
        turnstile = Turnstile()
        app = create_application(IsolatedStore(self.db, WEB), settings, payment_accounts=accounts,
                                 webhook_account=WebhookRegistry((WebhookAccount('SyntheticMerchant', 'test',
                                                                                 ('synthetic-webhook-secret',)),)),
                                 payment_mode_rule=ModeRule('test', False, 'test'), projection_reader=Reader(True),
                                 turnstile=turnstile, verified_client_address=lambda request: '127.0.0.1',
                                 worker_store=IsolatedStore(self.db, 'abs_worker'), email_sender=sender,
                                 booking_verification_keys=codes)
        client = TestClient(app, base_url=settings.origin)
        self.addCleanup(client.close)
        node = os.environ.get('BOOKING_NODE_EXECUTABLE') or shutil.which('node')
        self.assertIsNotNone(node, 'Node is required for the booking interface')
        process = subprocess.Popen([node, str(Path(__file__).with_name('booking-browser-native-v3.mjs'))],
                                   stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, bufsize=1)
        lines, finished, answers = ChildLines(process.stdout), None, []
        prefix = self.document['providers'][0]['seller']['receipt_prefix']
        try:
            deadline = time.monotonic() + 120
            while time.monotonic() < deadline and finished is None:
                line = lines.readline(timeout=1)
                if line is None:
                    if process.poll() is not None:
                        break
                    continue
                if not line:
                    break
                row = json.loads(line)
                path, body, status = row['path'], {}, 200
                if path == 'test:settings':
                    body = {key: self.declared[key] for key in ('installation_id', 'environment')} | {
                        'shape': shape, 'receipt_prefix': prefix, 'phone': phone,
                        'details': self.document['site']['birth_details'],
                        'email': 'visitor@example.com' if 'email' in self.document['required_contacts'] else None}
                elif path == 'test:verification-code':
                    body = {'value': re.search(r'code is: ([0-9]{6})', json.loads(sent[-1].content)['text'])[1]}
                elif path == 'test:date':
                    body = {'value': str(self.open_day())}
                elif path == 'test:payment-capture':
                    captured = True
                    body = {'razorpay_order_id': order['id'], 'razorpay_payment_id': paid, 'razorpay_signature': hmac.new(
                        b'synthetic-secret', (order['id'] + '|' + paid).encode(), hashlib.sha256).hexdigest()}
                elif path == 'test:finished':
                    finished = row['receipt']
                else:
                    headers = {'Origin': settings.origin}
                    if row.get('receipt'):
                        headers['X-Booking-Receipt'] = row['receipt']
                    response = client.post(path, headers=headers, json=row['body']) if 'body' in row else client.get(
                        path, headers=headers)
                    status, body = response.status_code, response.json()
                    if path == '/api/booking-policy' and status == 200:
                        self.assertIn('read', body)
                answers.append((path, status, body.get('code') if status >= 400 else None))
                process.stdin.write(json.dumps({'id': row['id'], 'status': status, 'body': body}) + '\n')
                process.stdin.flush()
            if finished is None and process.poll() is None:
                process.kill()
            _, error = process.communicate(timeout=10)
            self.assertEqual(process.returncode, 0, error[-3000:] + '\n' + json.dumps(answers))
        finally:
            lines.close()
            if process.poll() is None:
                process.kill()
                process.wait()
            for stream in (process.stdin, process.stdout, process.stderr):
                stream.close()
        self.assertNotIn('/api/public-read', [path for path, _, _ in answers])
        return finished, answers, turnstile

    def test_a_booking_made_through_the_interface_then_moved_and_cancelled_from_the_room(self):
        direct = not self.document['providers'][0]['payment']['online']
        receipt, answers, turnstile = self.interface('direct' if direct else 'online')
        if direct:
            # The interface asks for Cloudflare's token before it sends anything (the driver's first try); the one
            # checkout sent carries it and Cloudflare's check passed it.
            self.assertEqual(turnstile.calls, ['synthetic-token'])
            self.assertEqual([path for path, _, _ in answers].count('/api/checkout'), 1)
        made = self.bookings('b.booking_number=' + literal(receipt['booking_number']))
        self.assertEqual(len(made), 1)
        booking, master = made[0], Session(Person('master'))
        free = self.ok(master, 'bookings.free_times', {'claim_id': booking['claim']})
        times = [item for item in re.findall(r'"(\d{4}-\d\d-\d\dT[^"]+)"', json.dumps(free)) if item != booking['starts_at']]
        self.assertTrue(times, free)
        moved = self.ok(master, 'bookings.move', {'operation_id': room.operation(), 'claim_id': booking['claim'],
                                                  'expected_revision': booking['revision'], 'starts_at': times[-1],
                                                  'reason': 'Moved from the room'})
        self.assertEqual(moved['code'], 'rescheduled', moved)
        again = self.bookings('b.id=' + literal(booking['booking']))[0]
        cancelled = self.ok(master, 'bookings.cancel', {'operation_id': room.operation(), 'claim_id': again['claim'],
                                                        'expected_revision': again['revision'],
                                                        'reason': 'Cancelled from the room'})
        self.assertEqual(cancelled['code'], 'cancelled', cancelled)
        self.assertEqual(self.db.scalar('SELECT state FROM appointment_system.bookings WHERE id=' +
                                        literal(booking['booking']) + ';'), 'cancelled')

    # ---- the worker's calendar lane on the moved grant (G7, G1b) ----
    def calendar_delivery(self, booking, resource='calendar'):
        """Runs the real worker's calendar lane once for this booking's job, on the moved website's own `calendar` grant
        (re-sealed with the test cipher, as 1.x sealed it with the website's key); answers the result, the job, the
        calendar requests made, and the grant's row before and after."""
        from appointment_system.google_delivery import run_google_delivery_once
        from appointment_system.google_oauth import Grant, TOKEN, USERINFO, resource_roles
        from appointment_system.google_resources import Resources
        from .sql_store import IsolatedStore
        from .test_google_resources import cipher, spec
        from .test_sql_meet_v3_dispatch import conference
        row = self.db.value("SELECT to_jsonb(g) FROM appointment_system.google_resource_grants g JOIN "
                            "appointment_system.google_resources r ON r.grant_id=g.id WHERE r.resource=" + literal(resource) + ';')
        self.assertIsNotNone(row, 'the move kept the website\'s calendar grant')
        grant = Grant(resource_roles()[resource], row['subject'], row['owner_email'], 'synthetic-owner-refresh',
                      frozenset(row['scopes']),
                      None, tuple(row['resources']))
        self.db.sql('UPDATE appointment_system.google_resource_grants SET encrypted_grant=' +
                    literal(cipher().seal(row['id'], row['client_id'], grant)) + ",grant_format='v1' WHERE id=" +
                    literal(row['id']) + ';')
        job = self.db.scalar("SELECT id::text FROM appointment_system.delivery_jobs WHERE recipient_role='calendar' AND "
                             "kind='booking_calendar' AND booking_id=" + literal(booking) + ';')
        self.assertIsNotNone(job, 'the booking queued its calendar job')
        self.db.sql("UPDATE appointment_system.delivery_jobs SET next_attempt_at=clock_timestamp()+interval '1 day' WHERE "
                    "recipient_role='calendar' AND id<>" + literal(job) + " AND state IN ('pending','retry_wait');")
        requests, created = [], {}

        def google(request):
            requests.append(request)
            url = str(request.url).split('?')[0]
            if url == TOKEN:
                return httpx.Response(200, json={'access_token': 'synthetic-owner', 'expires_in': 3600,
                                                 'token_type': 'Bearer', 'scope': ' '.join(row['scopes'])})
            if url == USERINFO:
                return httpx.Response(200, json={'sub': row['subject'], 'email': row['owner_email'], 'email_verified': True})
            self.assertTrue(request.url.path.startswith('/calendar/v3/calendars/'), request.url.path)
            if request.method == 'POST':
                created['event'] = json.loads(request.content) | {'organizer': {'email': row['owner_email']},
                                                                  'etag': '"synthetic-etag"', 'status': 'confirmed'}
            if 'event' not in created:
                return httpx.Response(404)
            # A Meet's event comes back with its conference; a private copy asks for none.
            meet = {'conferenceData': conference('success')} if 'conferenceData' in created['event'] else {}
            return httpx.Response(200, json=created['event'] | meet)
        registry = spec()
        registry['resources'].setdefault(resource, dict(owner_email=row['owner_email'], active_client=row['client_id'],
                                                        retained_clients=[row['client_id']]))
        services = SimpleNamespace(resources=Resources(registry, cipher(), transport=httpx.MockTransport(google)))
        # The hosted website's resource registry, as its deploy configures it (the rows keep their grants).
        self.assertEqual(self.db.scalar('SELECT appointment_system.configure_google_resources(' +
                                        literal(services.resources.metadata()) + '::jsonb);'), 't')
        self.assertEqual(self.db.scalar('SELECT grant_id::text FROM appointment_system.google_resources WHERE resource=' +
                                        literal(resource) + ';'), row['id'])
        result = run_google_delivery_once(IsolatedStore(self.db, 'abs_worker'), services,
                                          transport=httpx.MockTransport(google), resource='calendar')
        after = self.db.value('SELECT to_jsonb(g) FROM appointment_system.google_resource_grants g WHERE id=' +
                              literal(row['id']) + ';')
        return result, self.db.value('SELECT to_jsonb(d) FROM appointment_system.delivery_jobs d WHERE id=' + literal(job) +
                                     ';'), [r for r in requests if 'calendar/v3' in r.url.path], row, after

    # ---- a contact message (G5) ----
    def test_a_contact_message_received_and_answered(self):
        """The website's contact form (`/api/contact/start`, then the emailed code at `/api/contact/verify`), then the
        room lists it and marks it answered."""
        from appointment_system.application import create_application
        from appointment_system.receipt_view import timestamp
        from appointment_system.secret_configuration import booking_settings
        from .sql_store import IsolatedStore
        from .test_application import Reader, environment
        from .test_contact_protection import keys
        self.db.sql('UPDATE appointment_system.contact_intake SET public_open=true;')
        secrets, reference = keys(), str(uuid4())
        worker = IsolatedStore(self.db, 'abs_worker')
        app = create_application(IsolatedStore(self.db, WEB), booking_settings(environment()),
                                 verified_client_address=lambda request: '127.0.0.1', worker_store=worker,
                                 contact_secrets=secrets, contact_delivery_ready=True, projection_reader=Reader(False))
        client = TestClient(app, base_url=self.declared['origin'])
        self.addCleanup(client.close)
        headers = {'Origin': self.declared['origin'], 'x-enquiry-receipt': secrets.receipt_keys.issue()}
        body = {'request_id': reference, 'name': 'Synthetic Visitor', 'email': 'visitor@example.test', 'phone': '',
                'subject': 'A question', 'message': 'A synthetic question for the moved website.'}
        started = client.post('/api/contact/start', json=body, headers=headers)
        if not self.document['site']['enquiry']:
            # The converted website declared no contact form (its installation has no `enquiry` surface): the form's
            # entry refuses and nothing is written (G5, the switch off).
            self.assertNotEqual(started.status_code, 200, started.text)
            self.assertEqual(self.db.scalar('SELECT count(*) FROM appointment_system.enquiries WHERE request_id=' +
                                            literal(reference) + ';'), '0')
            return
        self.assertEqual((started.status_code, started.json().get('code')), (200, 'ok'), started.text)
        self.db.sql("UPDATE appointment_system.enquiry_delivery_jobs SET next_attempt_at=clock_timestamp()+interval '1 day' "
                    "WHERE request_id<>" + literal(reference) + " AND state IN ('pending','retry_wait');")
        job = worker.claim_enquiry_delivery('email')
        self.assertEqual((job['kind'], job['request_id']), ('verification', reference))
        code = secrets.open_code(job['code_ciphertext'], reference, body['email'], job['generation'],
                                 timestamp(job['code_expires_at']), format=job['code_format'])
        verified = client.post('/api/contact/verify', headers=headers,
                               json={'request_id': reference, 'generation': 1, 'code': code})
        self.assertEqual((verified.status_code, verified.json().get('state')), (200, 'received'), verified.text)
        for person in (Person('master'), Person('client_owner', grants=TYPICAL)):
            session = Session(person)
            listed = self.ok(session, 'inquiries.list', {'request_id': reference})
            self.assertIn(reference, json.dumps(listed))
        answered = self.ok(session, 'inquiries.answered', {'operation_id': room.operation(), 'request_id': reference,
                                                           'expected_revision': 0, 'reason': 'Answered from the room'})
        self.assertEqual(self.record('inquiries.answered')['action'], 'inquiries.answered')
        self.assertNotEqual(json.dumps(self.ok(session, 'inquiries.list', {'request_id': reference})), json.dumps(listed),
                            answered)

    # ---- RD-41 over the move's own files ----
    def test_the_names_search_over_every_file_the_move_wrote(self):
        from tools.checks.public_names import load_names
        from tools.install.move import names_search, written_files
        patterns = [re.compile(re.escape('synthetic-team-name')), re.compile(re.escape('agency@example.test'))]
        private = os.environ.get('BOOKING_NAMES_FILE')
        if private:
            patterns += load_names(private)
        conversion = json.loads((self.operator / 'conversion.json').read_text())
        files = {name: (self.project / name).read_bytes() for name in written_files(conversion)}
        self.assertTrue(files)
        self.assertEqual(names_search(files, patterns), {})


def available(release):
    return (TARGET in ('abs-implementation-pg16', 'abs-implementation-pg18') and bool(AGE)
            and (RELEASE.parent / release).is_dir() and bool(os.environ.get('BOOKING_NODE_EXECUTABLE') or shutil.which('node')))


REASON = 'A named older-release proof target, the older release beside this one, BOOKING_AGE_BINARY and Node are required.'


class OneProvider(EndToEnd):
    def test_a_meet_on_the_legacy_calendar_with_no_new_approval(self):
        """G7: the converted website's provider `default` meets on the website's own `calendar`, with the grant 1.x
        stored, through the real worker; no approval is asked."""
        from .test_sql_meet_v3 import MEET
        self.assertEqual(self.providers, ['default'])
        attempts = self.count('google_resource_attempts')
        receipt, _, _ = self.interface('online')
        booking = self.bookings('b.booking_number=' + literal(receipt['booking_number']))[0]['booking']
        result, job, events, before, after = self.calendar_delivery(booking)
        self.assertEqual(result, {'processed': 1, 'state': 'done'})
        self.assertEqual(job['state'], 'completed')
        self.assertEqual(self.db.value("SELECT jsonb_agg(jsonb_build_array(booking_revision,state,meet_url)) FROM "
                                       'appointment_system.meeting_events WHERE booking_id=' + literal(booking) + ';'),
                         [[1, 'ready', MEET]])
        owner = '/calendar/v3/calendars/' + before['owner_email'] + '/events'
        self.assertTrue(events)
        self.assertTrue(all(request.url.path.startswith(owner) for request in events))
        made = json.loads([request for request in events if request.method == 'POST'][0].content)
        self.assertEqual(made['extendedProperties']['private']['resource'], 'default')
        for member in ('id', 'resources', 'scopes', 'owner_email', 'subject', 'client_id'):
            self.assertEqual(after[member], before[member], member)
        self.assertEqual(self.count('google_resource_attempts'), attempts, 'no new approval was asked')


@unittest.skipUnless(available('1.0.1-rc.5'), REASON)
class OneProviderMeetSix(OneProvider, unittest.TestCase):
    release, name = '1.0.1-rc.5', 'one-provider-meet-six'


@unittest.skipUnless(available('1.0.1-rc.5'), REASON)
class OneProviderMeetFive(OneProvider, unittest.TestCase):
    release, name = '1.0.1-rc.5', 'one-provider-meet-five'


@unittest.skipUnless(available('1.2.0-rc.4'), REASON)
class Clinic(EndToEnd, unittest.TestCase):
    release, name = '1.2.0-rc.4', 'clinic'

    def test_a_direct_booking_without_cloudflare_s_token_is_refused_and_with_it_made(self):
        before = self.count('bookings')
        self.assertEqual(self.book('doctor-two', 8, turnstile=False)['code'], 'turnstile_required')
        self.assertEqual(self.count('bookings'), before)
        self.assertEqual(self.book('doctor-two', 8)['code'], 'reserved')

    def test_open_direct_bookings_for_one_phone_have_no_limit(self):
        """Chunk 04 A2 (RD-80, RD-89; was G3's "the eleventh open direct booking for one phone is refused"): the
        converted document carries no `direct_per_phone`, and the third, tenth and eleventh open direct bookings for one
        phone are made, with either doctor."""
        self.assertNotIn('direct_per_phone', self.document)
        phone = '+919811' + str(uuid4().int % 10 ** 6).zfill(6)
        answers = [self.book(self.providers[n % 2], 1 + n, phone=phone)['code'] for n in range(11)]
        self.assertEqual(answers, ['reserved'] * 11)
        self.assertEqual(self.count('bookings', 'phone=' + literal(phone) + " AND state='confirmed' AND "
                                    "payment_method='direct' AND starts_at>clock_timestamp()"), 11)

    def test_both_routes_are_offered_for_each_doctor_on_the_website_s_account(self):
        """Chunk 04 A1/A3 (RD-78, RD-88): each moved doctor offers both routes (online first, the default), the online
        one because the website's adopted account is ready, and each route has its own promise."""
        for provider in self.providers:
            with self.subTest(provider=provider):
                self.assertEqual(self.db.value('SELECT to_jsonb(appointment_system.public_read_routes('
                                               'appointment_system.current_business(),p)) FROM jsonb_array_elements('
                                               "appointment_system.current_business()->'providers') p WHERE p->>'id'=" +
                                               literal(provider) + ';'), ['online', 'direct'])
                service = [s['id'] for s in self.document['services'] if s['provider_id'] == provider][0]
                promises = {route: self.db.value('SELECT appointment_system.booking_promise_route(' + literal(provider) +
                                                 ',' + literal(service) + ',' + literal(route) + ');')
                            for route in ('online', 'direct')}
                self.assertEqual({route: item['payment'] for route, item in promises.items()},
                                 {'online': 'online', 'direct': 'direct'})

    def test_an_in_person_visit_is_copied_to_the_connected_doctor_s_calendar(self):
        """G1b: the clinic's first doctor has her own calendar (the installation's private map, as the clinic declares
        it; arranged directly on the moved copy, whose 1.2.0-rc.4 test installation declared none): a visit booked
        through the website queues its private copy, which the real worker writes to her calendar."""
        fixture = self.fixture['installation']
        maps = {key: fixture[key] for key in ('resource_calendars', 'resource_notifications')}
        mine = fixture['resource_calendars']['doctor-one']
        self.db.sql('UPDATE appointment_system.installation SET specification=specification||' + literal(maps) +
                    '::jsonb WHERE singleton;')
        self.addCleanup(self.db.sql, "UPDATE appointment_system.installation SET specification=specification-"
                        "'resource_calendars'-'resource_notifications' WHERE singleton;")
        declared = Installation.parse(self.declared | maps)
        bound = patch.object(configuration, '_profile', Profile(declared, BusinessSettings.parse(self.document,
                                                                                                allow_default=True)))
        bound.start()
        self.addCleanup(bound.stop)
        # She connected her own calendar (its grant and resource row, as an approval leaves them).
        from appointment_system.google_oauth import RESOURCE_SCOPES
        grant = str(uuid4())
        client = self.db.scalar("SELECT active_client FROM appointment_system.google_resources WHERE resource='calendar';")
        self.db.sql('INSERT INTO appointment_system.google_resource_grants(id,owner_role,owner_email,subject,client_id,'
                    'resources,scopes,encrypted_grant,grant_format) VALUES(' + literal(grant) + ",'doctor-doctor-one'," + literal(mine) +
                    ",'synthetic-doctor'," + literal(client) + ",ARRAY['calendar_doctor-one']," +
                    literal(sorted(RESOURCE_SCOPES['calendar'])) + "::jsonb," + literal('synthetic-encrypted' * 20) + ",'v1');"
                    'INSERT INTO appointment_system.google_resources(resource,owner_email,active_client,retained_clients,'
                    "grant_id) VALUES('calendar_doctor-one'," + literal(mine) + ',' + literal(client) + ',ARRAY[]::text[],' +
                    literal(grant) + ');')
        made = self.book('doctor-one', 3)
        self.assertEqual(made['code'], 'reserved', made)
        result, job, events, before, after = self.calendar_delivery(made['booking_id'], 'calendar_doctor-one')
        self.assertEqual(result, {'processed': 1, 'state': 'done'}, job)
        self.assertEqual(job['payload']['service_snapshot']['meeting'], 'in_person')
        self.assertEqual(job['state'], 'completed')
        self.assertTrue(events)
        self.assertTrue(all(request.url.path.startswith('/calendar/v3/calendars/' + mine + '/events') for request in events), [r.url.path for r in events])
        self.assertEqual((after['resources'], after['scopes']), (before['resources'], before['scopes']))

    def test_every_action_for_a_staff_key_of_each_doctor(self):
        for provider in self.providers:
            with self.subTest(provider=provider):
                results = self.every_action(Person('client_staff', provider, grants=STAFF), provider)
                for action in ('site.booking', 'hours.read', 'fees.read', 'website.read', 'payments.list',
                               'inquiries.list', 'payments.done', 'connections.finish'):
                    self.assertEqual(results[action], {('client_staff', 403, 'not_allowed')}, action)

    def test_her_own_four_for_a_staff_key_of_each_doctor(self):
        """070 (contract sections 8 and 15.4; the owner's decision of 8 December 2026): on the moved clinic each doctor's
        own key (with the hours features) reads and saves her own hours, finds her own bookings by reference, number and
        mobile, and is refused a correction or a find of the other doctor's booking exactly as of a missing one, which
        changes nothing. Her correction of her own booking is `every_action`'s (`bookings.change` reaches it since 070);
        her link while her calendar needs approving again needs a calendar the moved clinic does not declare, and is
        proven in `test_plug_end_to_end` and `test_sql_staff_own.LinkOwn`."""
        grants = STAFF + ['hours.change', 'hours.see']

        def upcoming(who):
            return self.bookings("b.state='confirmed' AND b.starts_at>clock_timestamp() AND b.resource_id=" + literal(who))
        for who in self.providers:
            if not upcoming(who):
                self.assertEqual(self.book(who, 4)['code'], 'reserved')
        for provider in self.providers:
            with self.subTest(provider=provider):
                mine = upcoming(provider)[0]
                theirs = [item for who in self.providers if who != provider for item in upcoming(who)][0]
                session = Session(Person('client_staff', provider, grants=grants))

                def answer(action, body):
                    reply = self.send(session, action, body)
                    return reply.status_code, reply.json()
                # Her own hours: her person only, and only her hours and contact hours.
                hours = self.ok(session, 'hours.read')
                self.assertEqual([item['id'] for item in hours['providers']], [provider])
                own = hours['providers'][0]
                self.assertEqual(set(own), {'id', 'names', 'status', 'revision', 'hours', 'contact_hours'})
                save = {'operation_id': room.operation(), 'provider': provider, 'revision': own['revision'],
                        'profile': {'hours': own['hours'], 'contact_hours': own['contact_hours']},
                        'reason': 'Hours saved from the room'}
                saved = self.ok(session, 'hours.save', save)
                self.assertEqual((saved['saved'], saved['provider_id']), (True, provider), saved)
                self.refused(session, 'hours.save', save | {'operation_id': room.operation(),
                                                            'provider': theirs['provider']},
                             code='not_allowed', status=403)
                # Her own bookings by reference, number and mobile; the other doctor's as a missing one.
                for body in ({'reference': mine['reference']}, {'number': mine['number']}):
                    self.assertIn(mine['claim'], json.dumps(self.ok(session, 'bookings.find', body)), body)
                found = self.ok(session, 'bookings.find', {'mobile': mine['phone']})
                self.assertEqual({item['provider_id'] for item in found['items']}, {provider})
                self.assertEqual(answer('bookings.find', {'reference': theirs['reference']}),
                                 answer('bookings.find', {'reference': str(uuid4())}))
                self.assertEqual(answer('bookings.find', {'number': theirs['number']}),
                                 answer('bookings.find', {'number': '99999999'}))
                self.assertNotIn(theirs['reference'],
                                 json.dumps(self.ok(session, 'bookings.find', {'mobile': theirs['phone']})))
                # A correction of the other doctor's booking answers as one of a missing booking and changes nothing.
                fix = {'reason': 'Corrected from the room', 'verification_confirmed': True,
                       'phone': '+9198765' + str(uuid4().int % 10 ** 5).zfill(5),
                       'expected_revision': theirs['revision']}
                self.assertEqual(answer('bookings.correct_contact', fix | {'operation_id': room.operation(),
                                                                           'reference': theirs['reference']}),
                                 answer('bookings.correct_contact', fix | {'operation_id': room.operation(),
                                                                           'reference': str(uuid4())}))
                self.assertEqual(self.bookings('b.id=' + literal(theirs['booking']))[0]['revision'], theirs['revision'])
                self.assertEqual(self.ok(session, 'plug.sign_out'), {'code': 'signed_out'})


# Chunk 03's proofs on the moved data, run right after the move proofs, before the journeys change the moved bookings;
# the read limit's runs last, since it leaves the website past its limit.
CHUNK_03 = ('test_a_moved_booking_keeps_its_own_change_rule_when_the_website_changes_its_own',
            'test_the_master_s_cancel_of_a_moved_booking_stores_who_asked_and_never_answers_it')
LAST = ('test_a_save_past_the_read_limit_is_refused_on_the_moved_website_and_changes_nothing',)
# Thirty more people take every moved shape's largest read (in its one language) past 120,000 bytes, about 133,000
# (twenty-six stop just short of it), while Python's lower bound stays near 32,000.
PEOPLE = 30


def load_tests(loader, tests, pattern):
    """Each class's move proofs (`test_move_from_1x.Move`'s, which read the moved database as the move left it) run
    first, then chunk 03's on the moved bookings, then the journeys, which change it, and the read limit last."""
    suite = unittest.TestSuite()
    first = sorted(name for name in vars(Move) if name.startswith('test_')) + list(CHUNK_03)
    for case in (OneProviderMeetSix, OneProviderMeetFive, Clinic):
        names = loader.getTestCaseNames(case)
        order = [n for n in first if n in names] + [n for n in names if n not in first and n not in LAST] + list(LAST)
        suite.addTests(case(name) for name in order)
    return suite


if __name__ == '__main__':
    unittest.main()
