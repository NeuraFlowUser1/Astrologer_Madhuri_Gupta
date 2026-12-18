"""The staff invariant (contract `docs/room-plug.md` §6): a `client_staff` request never opens or uses an owner-scope
(company) session, and never reaches an engine function through one. Proved for every action twice: in SQL with the
Python checks bypassed (`plug_open` called directly), and through the Python route with a database double."""
import os
import unittest
from uuid import uuid4

from appointment_system.plug_catalogue import CATALOGUE, FEATURES
from appointment_system.plug_leases import lease_token, owner_digests, provider_digests
from appointment_system.plug_token import sid_digest

from . import plug_room as room
from .test_plug_routes import (BODIES, COMPANY_RING, PROVIDER_RING, FakeCompany, FakeSettings, FailureLimiter, client,
                               wiring)
from .test_sql_plug_leases import PlugFixture, hexdigest
from . import test_sql_plug_catalogue as catalogue, test_sql_staff_own as own

ALL = sorted(FEATURES)


class ThroughTheRoute(unittest.TestCase):
    def test_every_action_as_client_staff(self):
        company = FakeCompany()
        plug = wiring(company)
        http = client(plug, FailureLimiter())
        company.answers['plug_sign_out'] = {'code': 'signed_out'}
        session = sid_digest(room.SESSION)
        owner_digest = owner_digests(FakeSettings(), lease_token(COMPANY_RING, room.STAFF, session, 'client_staff',
                                                                 'asha'))[0]
        staff_digest = provider_digests(PROVIDER_RING, lease_token(PROVIDER_RING, room.STAFF, session, 'client_staff',
                                                                   'asha'))[0]
        for rule in CATALOGUE.values():
            with self.subTest(action=rule.name):
                company.calls.clear()
                body = BODIES[rule.name]
                if rule.name == 'bookings.find':
                    body = {'number': '12345678'}
                elif rule.name == 'connections.link':
                    # 070 (contract §15.4): her key's link is for her own calendar only (test_plug_routes has the
                    # refusals).
                    body = dict(body, resource='calendar_asha')
                headers, raw = room.request(rule.name, body, role='client_staff', provider='asha', grants=ALL)
                answer = http.post(room.PREFIX + rule.name, content=raw, headers=headers)
                if 'client_staff' not in rule.roles:
                    self.assertEqual((answer.status_code, answer.json(), company.calls), (403, {'code': 'not_allowed'}, []))
                    continue
                self.assertIn(answer.status_code, (200, 202), answer.text)
                for opened in company.arguments('plug_open'):
                    self.assertIn(opened[16], (None, staff_digest))
                    self.assertNotEqual(opened[16], owner_digest)
                handler = plug.handlers.get(rule.name)
                for context in getattr(handler, 'contexts', []):
                    if context.claims.rol == 'client_staff':
                        self.assertIn(context.scope, (None, 'provider'))
                        self.assertNotEqual(context.session, owner_digest)
                        if context.scope == 'provider':
                            self.assertEqual((context.client, context.place, context.session),
                                             ('provider', room.WEBSITE_ORIGIN + '/studio', staff_digest))


class InTheDatabase(PlugFixture):
    forget = catalogue.CatalogueFixture.forget

    """`plug_open` itself, with the Python checks bypassed: every action as client staff with every feature."""

    def test_every_action_as_client_staff(self):
        staff = str(uuid4())
        sessions = 'SELECT count(*) FROM appointment_system.control_company_sessions;'
        before = self.db.scalar(sessions)
        # The limits come before the role check (§9.2's order): lift them for one request per action.
        self.db.sql('UPDATE appointment_system.plug_state SET writes_per_minute=600,reads_per_minute=600;')
        # 070 (contract §15.4): her correction names a booking of hers, and her link her own calendar while it needs
        # approving again (test_sql_staff_own.Opening has the refusals).
        own.Opening.calendar(self, 'calendar_asha', error='google_reconnect_required')
        self.addCleanup(self.db.sql, "DELETE FROM appointment_system.google_resource_connect_links WHERE resource='calendar_asha';"
                                     'UPDATE appointment_system.google_resources SET grant_id=NULL;'
                                     'DELETE FROM appointment_system.google_resource_grants;'
                                     "DELETE FROM appointment_system.google_resources WHERE resource='calendar_asha';")
        booked = catalogue.CatalogueFixture.book(self, 'asha', 3)['booking']
        mine = self.db.scalar('SELECT request_id FROM appointment_system.bookings WHERE id=\'' + booked + "';")
        for rule in CATALOGUE.values():
            if rule.name == 'plug.sign_out':
                continue
            with self.subTest(action=rule.name):
                document, provider = None, None
                if rule.name in ('fees.save', 'website.save'):
                    document = self.document
                elif rule.name == 'hours.save':
                    document, provider = self.saved_profile(), 'asha'
                # A closure names her own provider; site.retry an item of hers (room map section 9.6 rule 4, part B).
                resource = {'bookings.close_time': 'asha', 'site.retry': 'message:' + str(uuid4()),
                            'connections.link': 'calendar_asha'}.get(rule.name)
                reference = mine if rule.name == 'bookings.correct_contact' else None
                answer = self.open(sub=staff, role='client_staff', provider='asha', grants=ALL, action=rule.name,
                                   resource=resource, reference=reference, sid=hexdigest(),
                                   digest=hexdigest(), operation=str(uuid4()), document=document,
                                   profile_provider=provider)
                if 'client_staff' not in rule.roles:
                    self.assertEqual(answer, {'code': 'not_allowed'})
                elif rule.scope == 'none':
                    self.assertEqual((answer['code'], answer['lease_id'], answer['scope']), ('ok', None, None))
                else:
                    self.assertEqual((answer['code'], answer['scope']), ('ok', 'provider'))
                    lease = self.lease_row(answer['lease_id'])
                    self.assertEqual((lease['scope'], lease['identity']), ('provider', None))
                    self.assertIsNone(self.company_session(lease['session_digest']))
        self.assertEqual(self.db.scalar(sessions), before)
        self.assertEqual(self.db.scalar("SELECT count(*) FROM appointment_system.plug_leases WHERE scope='owner';"), '0')
        signed_out = self.db.value('SELECT appointment_system.plug_sign_out(' + ','.join((
            repr(hexdigest()), repr(staff) + '::uuid', "'client_staff'", "'asha'", repr(hexdigest()), 'NULL', 'NULL',
            "'{" + 'k' * 43 + "}'")) + ');', role='abs_company')
        self.assertEqual(signed_out, {'code': 'signed_out'})
        self.assertEqual(self.db.scalar(sessions), before)

    def test_a_staff_session_reaches_nothing_through_the_company_login(self):
        answer = self.open(sub=str(uuid4()), role='client_staff', provider='asha', grants=ALL)
        digest = self.lease_row(answer['lease_id'])['session_digest']
        self.refused("SELECT appointment_system.company_business_settings('" + digest + "');", 'company session rejected')
        self.refused("SELECT appointment_system.control_authorize('" + digest + "','service_controller');",
                     'company session rejected', role='postgres')
        reach = self.db.value("SELECT jsonb_agg(proname ORDER BY proname) FROM pg_proc WHERE pronamespace="
                              "'appointment_system'::regnamespace AND proname IN ('company_business_settings',"
                              "'company_save_settings','control_command','plug_open','save_provider_profile') "
                              "AND has_function_privilege('appointment_system_provider_access',oid,'EXECUTE');")
        self.assertIsNone(reach)


if __name__ == '__main__':
    unittest.main()
