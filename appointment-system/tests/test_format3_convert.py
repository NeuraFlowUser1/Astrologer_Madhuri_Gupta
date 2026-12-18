"""The settings conversion as a pure function (contract docs/settings-conversion.md): mapping, report, refusals.

The database half (the operator saves and the equality of free starts) is tests/test_sql_format3_convert.py; the email
words are tests/test_format3_words.py.
"""
import copy
import json
from pathlib import Path
import unittest

from appointment_system import message_pack
from appointment_system.settings import BusinessSettings, Installation, provider_profile
from tools.format3 import convert as cv
from tools.format3.convert import ConversionRefused, convert, report_markdown, stored_installation

FIXTURES = Path(__file__).resolve().parent / 'fixtures' / 'conversion'
NAMES = ('one-provider-meet-six', 'one-provider-meet-five', 'clinic')


def case(name):
    return json.loads((FIXTURES / (name + '.json')).read_text())


def run(fixture, **changes):
    value = dict(fixture, **changes)
    return convert(value['saved'], value['installation'], value['facts'], counts=value['counts'],
                   provider_login=value['provider_login'])


class Conversion(unittest.TestCase):
    def refused(self, fixture, *fragments, **changes):
        with self.assertRaises(ConversionRefused) as caught:
            run(fixture, **changes)
        text = '\n'.join(caught.exception.problems)
        for fragment in fragments:
            self.assertIn(fragment, text)
        return caught.exception.problems

    def test_every_fixture_converts_to_a_valid_format_3_document_profiles_and_pack(self):
        for name in NAMES:
            with self.subTest(name=name):
                fixture = case(name)
                made = run(fixture)
                self.assertEqual(BusinessSettings.parse(made.document, allow_default=True).document, made.document)
                self.assertEqual(made.document['version'], 3)
                self.assertEqual(made.document['languages'], ['en'])
                self.assertEqual(made.document['messages']['channels'], {'whatsapp': False, 'sms': False, 'email': True})
                # Chunk 04 B5 (RD-79): the day-before reminder on by email, WhatsApp and SMS off (RD-81); 24 hours.
                self.assertEqual(made.document['messages']['grid']['booking_reminder'],
                                 {'whatsapp': False, 'sms': False, 'email': True})
                self.assertNotIn('reminder_hours_before', made.document['messages'])
                # Chunk 04 A2 (RD-80, RD-89): no limit on direct bookings per number, so no `direct_per_phone`; B3:
                # `lookup` absent (= by name and phone, the 1.x lookup pages).
                self.assertNotIn('direct_per_phone', made.document)
                self.assertNotIn('lookup', made.document)
                for row in made.profiles.values():
                    self.assertEqual(provider_profile(row), row)
                    self.assertEqual(set(row), {'hours', 'contact_hours', 'contact', 'answering_phone'})
                parsed = message_pack.parse(made.pack)
                self.assertEqual(parsed.languages, ('en',))
                self.assertEqual({k.channels for k in parsed.kinds.values()}, {('email',)})
                self.assertEqual(made.pack['site'], fixture['installation']['origin'])
                self.assertEqual(made.report['report'], 'settings-conversion-report/1')
                self.assertEqual(made.report['document_digest'], cv.digest(made.document))

    def test_version_1_becomes_one_provider_default_paid_online(self):
        fixture = case('one-provider-meet-six')
        made = run(fixture)
        saved = fixture['saved']
        provider, = made.document['providers']
        self.assertEqual((provider['id'], provider['status'], provider['shown'], provider['booking']),
                         ('default', 'active', True, True))
        self.assertEqual(provider['payment']['online'], True)
        self.assertEqual(provider['cancellation'], {'rule': 'talk', 'hours': None})
        self.assertEqual(provider['seller']['legal_name'], {'en': 'Consultant One Services'})
        self.assertNotIn('appointment_changes', made.document)
        self.assertEqual(made.document['horizon_days'], saved['horizon_days'] + 1)
        for name in cv.KEPT:
            self.assertEqual(made.document[name], saved[name], name)
        self.assertEqual((made.document['location'], made.document['display_duration'], made.document['offers']),
                         (None, True, []))
        self.assertEqual(made.document['site'], {'online_payment': True, 'offers': False, 'enquiry': True,
                                                 'booking_for_someone_else': False, 'birth_details': False})
        self.assertFalse(made.document['messages']['team_copy'])
        self.assertEqual([s['id'] for s in made.document['services']], [s['id'] for s in saved['services']])
        for before, after in zip(saved['services'], made.document['services']):
            self.assertEqual((after['provider_id'], after['names'], after['duration_minutes'], after['pricing'],
                              after['enabled']),
                             ('default', {'en': before['name']}, before['duration_minutes'], before['pricing'],
                              before['enabled']))
        self.assertEqual(made.profiles['default']['hours'],
                         [dict(w, start_grace_minutes=0, extra_starts=[]) for w in saved['weekly_windows']])
        self.assertEqual(made.profiles['default']['contact'], fixture['facts']['providers']['default']['contact'])
        self.assertNotIn('resource_calendars', made.installation_changes['committed'])

    def test_a_version_1_site_without_a_contact_form_or_contact_lines(self):
        made = run(case('one-provider-meet-five'))
        self.assertFalse(made.document['site']['enquiry'])
        self.assertEqual(made.document['messages']['grid']['enquiry_new']['email'], False)
        self.assertEqual(made.profiles['default']['contact'], cv.HIDDEN_CONTACT)
        self.assertEqual(made.profiles['default']['answering_phone'], False)

    def test_version_2_becomes_a_provider_per_resource_keeping_both_routes_on_the_website_account(self):
        # Chunk 04 A1 (RD-78, RD-88): both routes kept for every provider (was: the route `facts.payment_route` kept);
        # A3: version 2 pays every doctor into the installation's one account, so they share the website's account.
        fixture = case('clinic')
        made = run(fixture)
        self.assertEqual([p['id'] for p in made.document['providers']], ['doctor-one', 'doctor-two'])
        for provider in made.document['providers']:
            self.assertEqual(provider['payment'], {'online': True, 'direct': True, 'account': 'website',
                                                   'direct_note': {'en': 'Pay at the reception desk.'}})
        self.assertEqual(made.document['site']['online_payment'], True)
        self.assertTrue(made.document['messages']['team_copy'])
        for name in ('location', 'display_duration', 'appointment_changes', 'meeting'):
            self.assertEqual(made.document[name], fixture['saved'][name], name)
        self.assertEqual([s['provider_id'] for s in made.document['services']], ['doctor-one', 'doctor-two', 'doctor-two'])
        window = fixture['saved']['resources'][0]['weekly_windows'][0]
        self.assertEqual(made.profiles['doctor-one']['hours'][0],
                         {'weekday': window['weekday'], 'start': '10:00', 'end': '13:20', 'start_grace_minutes': 30,
                          'extra_starts': ['13:30']})
        fields = {f['path']: f for f in made.report['fields']}
        self.assertEqual([(fields['payment_methods.' + m]['action'], fields['payment_methods.' + m]['to'])
                          for m in ('online', 'at_clinic')], [('kept', 'online'), ('kept', 'direct')])
        self.assertIn('both routes are kept', fields['payment_methods']['reason'])
        for provider in ('doctor-one', 'doctor-two'):
            self.assertEqual(fields['providers.' + provider + '.payment.account']['to'], 'website')
            self.assertIn('as the visitor chooses', fields['providers.' + provider + '.payment']['reason'])

    def test_one_route_keeps_today_s_single_route_payment(self):
        # Chunk 04 A1: a person offering one route keeps today's `payment` exactly (no `direct`), so the read stays
        # byte for byte as before (J3); A3: the website's account only where the online route is shared.
        fixture = case('clinic')
        note = {'en': 'Pay at the reception desk.'}
        made = run(fixture, saved=dict(fixture['saved'], payment_methods=['at_clinic']))
        self.assertEqual([p['payment'] for p in made.document['providers']], [{'online': False, 'direct_note': note}] * 2)
        self.assertEqual(made.document['site']['online_payment'], False)
        self.assertEqual({f['path']: f['action'] for f in made.report['fields']}['payment_methods.at_clinic'], 'kept')
        made = run(fixture, saved=dict(fixture['saved'], payment_methods=['online']))
        self.assertEqual([p['payment'] for p in made.document['providers']],
                         [{'online': True, 'account': 'website', 'direct_note': note}] * 2)
        self.assertTrue(made.document['site']['online_payment'])

    def test_a_single_provider_keeps_the_account_as_her_own(self):
        # Chunk 04 A3: "the website's account only where the version 2 settings already share one account": with one
        # doctor nothing is shared, so she keeps it as her own (`account` absent), with both routes.
        fixture = case('clinic')
        saved = copy.deepcopy(fixture['saved'])
        saved['resources'] = saved['resources'][:1]
        saved['services'] = [s for s in saved['services'] if s['resource_id'] == 'doctor-one']
        facts = copy.deepcopy(fixture['facts'])
        del facts['providers']['doctor-two']
        facts['sources'] = {k: v for k, v in facts['sources'].items() if 'doctor-two' not in k}
        counts = dict(fixture['counts'], upcoming_bookings={})
        made = run(fixture, saved=saved, facts=facts, counts=counts)
        provider, = made.document['providers']
        self.assertEqual(provider['payment'], {'online': True, 'direct': True,
                                               'direct_note': {'en': 'Pay at the reception desk.'}})
        self.assertNotIn('providers.doctor-one.payment.account', {f['path'] for f in made.report['fields']})
        self.assertNotIn('account', run(case('one-provider-meet-six')).document['providers'][0]['payment'])

    def test_a_document_carrying_direct_per_phone_is_refused(self):
        # Chunk 04 A2 (RD-80, RD-89): was "the converter adds direct_per_phone: 10"; the member is gone and format 3
        # refuses any document carrying it, whatever its value.
        made = run(case('clinic'))
        for value in (1, 2, 10):
            with self.assertRaises(ValueError):
                BusinessSettings.parse(dict(made.document, direct_per_phone=value), allow_default=True)

    def test_the_clinic_pack_carries_both_routes_words(self):
        # Chunk 04 A1/B2: the moved clinic's English pack (made through the shared builder) words every visitor and
        # doctor email for both routes; a version 1 website's pack, online only, as before.
        pack = run(case('clinic')).pack
        index = pack['index']
        # B5: the day-before reminder (request F-1) is worded too, on its own grid row, email only.
        self.assertIn({'id': 'reminder', 'to': 'visitor', 'grid': 'booking_reminder', 'states': ['pay'],
                       'channels': ['email']}, pack['kinds'])
        for kind in ('booking', 'moved', 'cancelled', 'reminder'):
            for pay in ('online', 'direct'):
                self.assertIn(kind + '|email|en|' + pay, index)
        for kind in ('bookingTeacher', 'movedTeacher', 'cancelledTeacher'):
            for state in ('email+online', 'online', 'direct', 'direct+email'):
                self.assertIn(kind + '|email|en|' + state, index)
        one = run(case('one-provider-meet-six')).pack['index']
        self.assertIn('booking|email|en|online', one)
        self.assertIn('reminder|email|en|online', one)
        self.assertNotIn('booking|email|en|direct', one)

    def test_the_report_names_the_reminder_the_channels_and_the_lookup(self):
        for name in NAMES:
            with self.subTest(name=name):
                fields = {f['path']: f for f in run(case(name)).report['fields']}
                self.assertEqual((fields['messages.grid.booking_reminder']['action'],
                                  fields['messages.grid.booking_reminder']['to']), ('added', 'email'))
                self.assertIn('WhatsApp and SMS stay off', fields['messages.channels']['reason'])
                self.assertEqual((fields['lookup']['action'], fields['lookup']['to']), ('kept', None))
                self.assertNotIn('direct_per_phone', fields)

    def test_the_installation_changes(self):
        fixture = case('clinic')
        made = run(fixture)
        changes = made.installation_changes
        committed = changes['committed']
        self.assertNotIn('agency_email', committed['owners'])
        self.assertNotIn('schedule_management', committed)
        self.assertEqual(committed['database_targets']['provider'],
                         dict(fixture['installation']['database_targets']['web'], role='abs_provider'))
        self.assertNotIn('/studio', [s['path'] for s in committed['surfaces']])
        for name in ('resource_calendars', 'public_contacts', 'resource_notifications'):
            self.assertEqual(committed[name], fixture['installation'][name])
        self.assertEqual(changes['removed_from_committed'], ['owners.agency_email'])
        self.assertEqual(changes['dropped'], ['schedule_management', 'surfaces:/studio'])
        self.assertEqual(changes['kept'], ['public_contacts', 'resource_calendars', 'resource_notifications'])
        stored = stored_installation(changes, 'support@agency.example.test')
        self.assertEqual(Installation.parse(stored).document, stored)
        self.assertEqual(stored['owners'], fixture['installation']['owners'])
        one = run(case('one-provider-meet-six')).installation_changes
        self.assertEqual(one['committed']['resource_notifications'], {'default': 'owner@meet-six.example.test'})
        self.assertEqual(one['added'], ['database_targets.provider', 'resource_notifications.default'])
        kept = dict(fixture['installation'])
        kept['database_targets'] = dict(kept['database_targets'], provider=dict(kept['database_targets']['web'],
                                                                              role='abs_provider'))
        again = run(fixture, installation=kept).installation_changes
        self.assertNotIn('database_targets.provider', again['added'])
        self.assertEqual(again['committed']['database_targets']['provider']['role'], 'abs_provider')

    def test_the_same_inputs_give_byte_identical_outputs(self):
        for name in NAMES:
            fixture = case(name)
            first, second = run(fixture), run(copy.deepcopy(fixture))
            for part in ('document', 'profiles', 'pack', 'installation_changes', 'report'):
                self.assertEqual(cv.canonical(getattr(first, part)), cv.canonical(getattr(second, part)), (name, part))

    def test_the_report_names_every_member_and_holds_no_personal_data(self):
        for name in NAMES:
            fixture = case(name)
            made = run(fixture)
            paths = {f['path'] for f in made.report['fields']}
            for member in fixture['saved']:
                self.assertTrue(any(p == member or p.startswith(member + '.') or p.startswith(member + '[')
                                    for p in paths), (name, member))
            for member in made.document:
                self.assertTrue(any(p == member or p.startswith(member + '.') for p in paths), (name, member))
            self.assertTrue(all(f['action'] in ('mapped', 'kept', 'added', 'dropped') and f['reason']
                                for f in made.report['fields']))
            text = json.dumps(made.report)
            for secret in ('@', '+91', 'agency.example', fixture['installation']['owners']['agency_email']):
                self.assertNotIn(secret, text, (name, secret))
            self.assertEqual(made.report['counts']['upcoming_bookings'], fixture['counts']['upcoming_bookings'])
            self.assertEqual({w['kind'] for w in made.report['words']}, {'same', 'added', 'changed'})
            markdown = report_markdown(made.report)
            self.assertIn('# Settings conversion report', markdown)
            for heading in ('## Fields', '## The email words (G6)', '## Message kinds', '## Counts'):
                self.assertIn(heading, markdown)
            for row in made.report['fields'] + made.report['words']:
                self.assertIn('| ' + (row['path'] if 'path' in row else row['line']) + ' |', markdown)
            self.assertNotIn('\n\n|', markdown.replace('\n\n| Path', '').replace('\n\n| Line', '')
                             .replace('\n\n| 1.x', '').replace('\n\n| What', ''))


class Refusals(unittest.TestCase):
    refused = Conversion.refused

    def test_a_saved_document_that_is_not_version_1_or_2(self):
        fixture = case('one-provider-meet-five')
        self.refused(fixture, 'not a version 1 or version 2 document', saved=dict(fixture['saved'], version=3))
        self.refused(fixture, 'not a version 1 or version 2 document', saved=[])
        self.refused(fixture, 'not a valid version 1 document', saved=dict(fixture['saved'], slot_step_minutes=7))

    def test_a_member_no_table_names_refuses_with_its_path(self):
        fixture = case('one-provider-meet-five')
        saved = copy.deepcopy(fixture['saved'])
        saved['colour'] = 'blue'
        saved['services'][1]['badge'] = 'new'
        saved['weekly_windows'][0]['room'] = 'A'
        problems = self.refused(fixture, saved=saved)
        self.assertEqual(problems, ('saved.colour is a member the conversion does not know.',
                                    'saved.services[1].badge is a member the conversion does not know.',
                                    'saved.weekly_windows[0].room is a member the conversion does not know.'))
        clinic = case('clinic')
        saved = copy.deepcopy(clinic['saved'])
        saved['resources'][1]['floor'] = 2
        saved['resources'][0]['weekly_windows'][0]['note'] = 'x'
        self.refused(clinic, 'saved.resources[1].floor', 'saved.resources[0].weekly_windows[0].note', saved=saved)

    def test_an_invalid_installation(self):
        fixture = case('one-provider-meet-five')
        self.refused(fixture, 'installation document is not valid', installation=dict(fixture['installation'], version=2))

    def test_missing_and_extra_facts(self):
        fixture = case('clinic')
        facts = copy.deepcopy(fixture['facts'])
        del facts['offer_word'], facts['providers']['doctor-two']
        facts['colour'] = 'blue'
        facts['providers']['doctor-three'] = facts['providers']['doctor-one']
        del facts['providers']['doctor-one']['direct_note']
        facts['providers']['doctor-one']['badge'] = True
        self.refused(fixture, 'facts.offer_word is missing.', 'facts.colour is not a conversion fact.',
                     'facts.providers.doctor-two is missing', 'facts.providers.doctor-three is not a provider',
                     'facts.providers.doctor-one.direct_note is missing.',
                     'facts.providers.doctor-one.badge is not a conversion fact.', facts=facts)
        self.refused(fixture, 'The conversion facts are not a JSON object.', facts=[])
        self.refused(fixture, 'facts.facts must be', facts=dict(fixture['facts'], facts='conversion-facts/2'))
        self.refused(fixture, 'facts.providers must be an object', facts=dict(fixture['facts'], providers=[]))
        self.refused(fixture, 'facts.providers.doctor-one must be an object',
                     facts=dict(fixture['facts'], providers=dict(fixture['facts']['providers'], **{'doctor-one': 'x'})))

    def test_the_words_and_the_names_must_be_words(self):
        fixture = case('one-provider-meet-five')
        self.refused(fixture, 'facts.provider_word must be', facts=dict(fixture['facts'], provider_word={'en': ''}))
        self.refused(fixture, 'facts.offer_word must be', facts=dict(fixture['facts'], offer_word={'hi': 'x'}))
        facts = copy.deepcopy(fixture['facts'])
        facts['providers']['default']['names'] = {'en': 'x' * 81}
        facts['providers']['default']['direct_note'] = {'en': 'Call +91 98000 00001'}
        self.refused(fixture, '.names must be', 'may not hold a phone number', facts=facts)
        facts['providers']['default']['direct_note'] = {'en': ''}
        self.refused(fixture, '.direct_note must be', facts=facts)

    def test_the_seller_facts(self):
        fixture = case('clinic')
        facts = copy.deepcopy(fixture['facts'])
        facts['providers']['doctor-one']['seller'].update(legal_name='', phone='98000', email='Not@Lower.test',
                                                          address='', gstin='NOTAGSTIN', receipt_prefix='do')
        facts['providers']['doctor-two']['seller']['receipt_prefix'] = 'DO'
        self.refused(fixture, 'legal_name must be', 'phone must be', 'email must be', 'address must be',
                     'gstin must be', 'receipt_prefix must be 1 to 4 capital letters', facts=facts)
        facts = copy.deepcopy(fixture['facts'])
        facts['providers']['doctor-two']['seller']['receipt_prefix'] = 'DO'
        self.refused(fixture, 'receipt_prefix is already used by provider doctor-one', facts=facts)
        facts['providers']['doctor-two']['seller'] = {'legal_name': 'x'}
        self.refused(fixture, 'must hold exactly legal_name', facts=facts)
        facts = copy.deepcopy(fixture['facts'])
        facts['providers']['doctor-one']['contact'] = {'phone': {'shown': True, 'value': '+919800000021'}}
        self.refused(fixture, 'must hold exactly the profile\'s four lines', facts=facts)

    def test_the_payment_route_fact_is_no_longer_asked(self):
        # Chunk 04 A1 (RD-78, RD-88): was "two routes need facts.payment_route"; both routes are kept, so the fact is
        # gone, and a facts file still carrying it refuses with its own sentence (and its source names no fact).
        for name in ('clinic', 'one-provider-meet-five'):
            fixture = case(name)
            facts = dict(fixture['facts'], payment_route='direct',
                         sources=dict(fixture['facts']['sources'], payment_route='notes'))
            problems = self.refused(fixture, facts=facts)
            self.assertEqual(problems, ('facts.payment_route is no longer a conversion fact: both payment routes are '
                                        'kept.', 'facts.sources.payment_route names no fact.'))

    def test_every_fact_names_its_source(self):
        fixture = case('clinic')
        sources = dict(fixture['facts']['sources'])
        del sources['providers.doctor-one.seller.gstin']
        sources['providers.doctor-one.seller.colour'] = 'the page'
        self.refused(fixture, 'facts.sources.providers.doctor-one.seller.gstin is missing',
                     'facts.sources.providers.doctor-one.seller.colour names no fact',
                     facts=dict(fixture['facts'], sources=sources))
        self.refused(fixture, 'facts.sources must be an object', facts=dict(fixture['facts'], sources=[]))

    def test_the_counts(self):
        fixture = case('clinic')
        self.refused(fixture, 'The counts must hold exactly', counts={})
        counts = dict(fixture['counts'], upcoming_bookings={'doctor-nine': 1}, open_reviews=-1,
                      google_resources={'calendar': 'Bad State'}, payment_account=3)
        self.refused(fixture, 'upcoming bookings for doctor-nine', 'open_reviews must be', 'google_resources must map',
                     'payment_account must be', counts=counts)
        self.refused(fixture, 'upcoming_bookings must map', counts=dict(fixture['counts'], upcoming_bookings={'x': 'y'}))
        self.assertTrue(run(fixture, counts=dict(fixture['counts'], payment_account=None)))

    def test_shapes_format_3_cannot_keep(self):
        fixture = case('one-provider-meet-six')
        saved = copy.deepcopy(fixture['saved'])
        saved['horizon_days'] = 365
        saved['weekly_windows'] = [{'weekday': 0, 'start': '09:00', 'end': '12:00'},
                                   {'weekday': 0, 'start': '12:00', 'end': '15:00'},
                                   {'weekday': 1, 'start': '20:00', 'end': '24:00'}]
        self.refused(fixture, 'horizon_days is 365', 'two windows touch on weekday 0 (12:00)',
                     'a window ending at 24:00 (weekday 1)', saved=saved)

    def test_clinic_shapes_format_3_cannot_keep(self):
        fixture = case('clinic')
        saved = copy.deepcopy(fixture['saved'])
        saved['services'].append(dict(saved['services'][0], id='visit-long', duration_minutes=40))
        saved['resources'].append({'id': 'doctor-three', 'name': 'Doctor Three',
                                   'weekly_windows': [{'weekday': 0, 'start': '10:00', 'end': '11:00',
                                                       'start_grace_minutes': 0, 'extra_starts': []}]})
        facts = copy.deepcopy(fixture['facts'])
        facts['providers']['doctor-three'] = dict(copy.deepcopy(facts['providers']['doctor-two']))
        facts['providers']['doctor-three']['seller']['receipt_prefix'] = 'DH'
        facts['sources'].update({k.replace('doctor-two', 'doctor-three'): v for k, v in facts['sources'].items()
                                 if 'doctor-two' in k})
        self.refused(fixture, 'resources.doctor-one has services of different lengths (20, 40 minutes)',
                     'resources.doctor-three has no service', saved=saved, facts=facts)
        saved = copy.deepcopy(fixture['saved'])
        saved['resources'][1]['weekly_windows'] = [
            {'weekday': 0, 'start': '10:00', 'end': '11:00', 'start_grace_minutes': 0, 'extra_starts': []},
            {'weekday': 0, 'start': '11:10', 'end': '12:00', 'start_grace_minutes': 0, 'extra_starts': []},
            {'weekday': 1, 'start': '22:00', 'end': '23:50', 'start_grace_minutes': 0, 'extra_starts': []}]
        self.refused(fixture, 'two windows on weekday 0 come closer than the 20-minute service',
                     'would end after midnight in format 3', saved=saved)

    def test_a_document_format_3_refuses_after_mapping(self):
        fixture = case('one-provider-meet-five')
        saved = copy.deepcopy(fixture['saved'])
        saved['services'][0]['name'] = 'x' * 81
        self.refused(fixture, 'breaks format 3\'s rule for names', saved=saved)

    def test_the_provider_login(self):
        fixture = case('one-provider-meet-five')
        self.refused(fixture, 'must be a database login name', provider_login='Bad-Login')
        self.refused(fixture, 'already another purpose\'s login', provider_login='abs_web')

    def test_a_name_too_long_for_the_pack(self):
        fixture = case('one-provider-meet-five')
        self.refused(fixture, 'longer than the 60 characters',
                     installation=dict(fixture['installation'], label='A' * 61,
                                       sender=dict(fixture['installation']['sender'], name='A' * 61)))

    def test_a_pack_that_breaks_its_format(self):
        fixture = case('clinic')
        saved = copy.deepcopy(fixture['saved'])
        saved['location']['address'] = 'x' * 450
        self.refused(fixture, 'The message pack breaks its format at templates.', saved=saved)


if __name__ == '__main__':
    unittest.main()
