"""Tests owed by P4 for the calendar files and her event's words (chunk 03, lane T2).

Ledger rows paid here: F3 (`calendar_file`: folding, escaping, CRLF, PUBLISH and CANCEL rules, the UID, `parse`
refusals; the confirmation's one file, the moved email's two, the cancelled one), F4 (`event_words` and the `iCalUID`
passed to the eight-argument finish only when present), O3 M8 (every CANCEL file's `ATTENDEE;RSVP=FALSE`) and the
calendar half of O1 A4 (the cancelled file's UID and times are the latest meeting made; the contact correction's
earlier-event file only while the address is unchanged). No database.
"""
import base64
from datetime import datetime, timedelta, timezone
import unittest
from unittest import mock

from appointment_system import calendar_file as cf
from appointment_system import google_delivery, message_pack as mp
from appointment_system.email_events import SENDER_ADDRESS
from appointment_system.provider_meeting import ProviderMeeting, event_words
from . import owed_message_pack as packs
from .owed_facts import EARLIER, EARLIER_END, END, MEET, NUMBER, START, booking, facts, job

UTC = timezone.utc
AT = datetime(2026, 12, 17, 4, 0, tzinfo=UTC)


def event(**changes):
    values = dict(method='PUBLISH', uid=NUMBER + '@practice.example.test', organizer='booking@example.test',
                  organizer_name='Example Practice', starts_at=AT, ends_at=AT + timedelta(minutes=45),
                  stamp=datetime(2026, 12, 10, 0, 0, tzinfo=UTC), summary='First consultation, Asha',
                  description='Booking 4827 1953', alarm='Starts in 30 minutes.', sequence=0,
                  site_host='practice.example.test')
    values.update(changes)
    return cf.CalendarEvent(**values)


def lines(data):
    return [name + ':' + value for name, value in cf.parse(data)]


def files(made):
    return [(a['filename'], a['content_type'], base64.b64decode(a['content_b64'])) for a in made['attachments']]


class Fold(unittest.TestCase):
    def test_75_octets_stay_and_76_fold_with_one_space(self):
        self.assertEqual(cf.fold('A' * 75), b'A' * 75 + b'\r\n')
        folded = cf.fold('A' * 76)
        self.assertEqual(folded, b'A' * 75 + b'\r\n A\r\n')
        long = cf.fold('B' * 200)
        physical = long[:-2].split(b'\r\n')
        self.assertEqual([len(p) for p in physical], [75, 75, 1 + 200 - 75 - 74])  # 75 + 74 + 51 characters
        self.assertTrue(all(p.startswith(b' ') for p in physical[1:]))
        self.assertEqual(b''.join([physical[0]] + [p[1:] for p in physical[1:]]), b'B' * 200)

    def test_never_inside_a_multibyte_character(self):
        text = 'DESCRIPTION:' + 'परामर्श ' * 20
        folded = cf.fold(text)
        physical = folded[:-2].split(b'\r\n')
        self.assertGreater(len(physical), 2)
        for piece in physical:
            self.assertLessEqual(len(piece), 75)
            piece.decode('utf-8')  # every piece is whole characters
        self.assertEqual(b''.join([physical[0]] + [p[1:] for p in physical[1:]]).decode('utf-8'), text)


class Text(unittest.TestCase):
    def test_escaping_and_unescaping(self):
        self.assertEqual(cf.escape_text('a\\b;c,d\ne'), 'a\\\\b\\;c\\,d\\ne')
        self.assertEqual(cf.unescape_text('a\\\\b\\;c\\,d\\ne\\Nf'), 'a\\b;c,d\ne\nf')
        self.assertEqual(cf.unescape_text('end\\'), 'end\\')

    def test_control_characters_empty_and_too_long_text_are_refused(self):
        for value in ('', '   ', 'tab\there', 'bell\x07', 'del\x7f', 'x' * 2001, None, 5):
            with self.assertRaises(cf.CalendarInvalid, msg=repr(value)):
                cf.escape_text(value)
        self.assertEqual(cf.escape_text('x' * 2000), 'x' * 2000)


class Event(unittest.TestCase):
    def test_every_field_is_checked(self):
        naive = datetime(2026, 12, 17, 4, 0)
        for change in ({'method': 'REQUEST'}, {'uid': ''}, {'uid': '-starts-with-dash'}, {'uid': 'a b'},
                       {'organizer': 'no-at-sign'}, {'organizer': 'x' * 250 + '@a.test'}, {'site_host': 'Example.test'},
                       {'site_host': 'localhost'}, {'starts_at': naive}, {'stamp': '2026-12-17'},
                       {'ends_at': AT}, {'sequence': -1}, {'sequence': 1001}, {'sequence': True},
                       {'summary': 'a\x01'}, {'organizer_name': ''}, {'alarm': ''}, {'attendee': 'bad'},
                       {'attendee': 'x' * 250 + '@a.test'}, {'location': '\x02'},
                       {'method': 'CANCEL', 'sequence': 0}):
            with self.assertRaises(cf.CalendarInvalid, msg=str(change)):
                event(**change)

    def test_a_quote_in_the_organizer_name_is_refused_at_render(self):
        with self.assertRaises(cf.CalendarInvalid):
            cf.render(event(organizer_name='Say "hi"'))


class Render(unittest.TestCase):
    def test_a_publish_file(self):
        data = cf.render(event(location='Example clinic, 1 Example Road'))
        self.assertTrue(data.endswith(b'\r\n'))
        self.assertNotIn(b'\n', data.replace(b'\r\n', b''))
        got = lines(data)
        self.assertEqual(got[:6], ['BEGIN:VCALENDAR', 'VERSION:2.0', 'PRODID:-//practice.example.test//Bookings//EN',
                                   'CALSCALE:GREGORIAN', 'METHOD:PUBLISH', 'BEGIN:VEVENT'])
        self.assertIn('UID:' + NUMBER + '@practice.example.test', got)
        self.assertIn('DTSTART:20261217T040000Z', got)
        self.assertIn('DTEND:20261217T044500Z', got)
        self.assertIn('DTSTAMP:20261210T000000Z', got)
        self.assertIn('SEQUENCE:0', got)
        self.assertIn('ORGANIZER;CN="Example Practice":mailto:booking@example.test', got)
        self.assertIn('SUMMARY:First consultation\\, Asha', got)
        self.assertIn('LOCATION:Example clinic\\, 1 Example Road', got)
        self.assertIn('STATUS:CONFIRMED', got)
        self.assertEqual(got[got.index('BEGIN:VALARM'):got.index('END:VALARM') + 1],
                         ['BEGIN:VALARM', 'ACTION:DISPLAY', 'TRIGGER:-PT30M', 'DESCRIPTION:Starts in 30 minutes.', 'END:VALARM'])
        self.assertFalse(any(line.startswith('ATTENDEE') for line in got))
        self.assertEqual(got[-2:], ['END:VEVENT', 'END:VCALENDAR'])

    def test_a_cancel_file_has_a_sequence_its_attendee_and_no_alarm(self):
        got = lines(cf.render(event(method='CANCEL', sequence=1, attendee='visitor@example.test')))
        self.assertIn('METHOD:CANCEL', got)
        self.assertIn('STATUS:CANCELLED', got)
        self.assertIn('SEQUENCE:1', got)
        self.assertIn('ATTENDEE;RSVP=FALSE:mailto:visitor@example.test', got)
        self.assertTrue(any(line.startswith('ORGANIZER;CN=') for line in got))
        self.assertNotIn('BEGIN:VALARM', got)
        self.assertTrue(all(not line.startswith('TRIGGER') for line in got))

    def test_the_file_bound(self):
        with self.assertRaises(cf.CalendarInvalid) as caught:
            cf.render(event(description='é' * 2000, summary='é' * 2000, alarm='é' * 2000, location='é' * 2000))
        self.assertEqual(str(caught.exception), 'calendar_file_too_large')

    def test_the_attachment_shape(self):
        made = cf.attachment('booking-' + NUMBER + '-earlier-time.ics', event(method='CANCEL', sequence=2))
        self.assertEqual(made['content_type'], 'text/calendar; charset=utf-8; method=CANCEL')
        self.assertEqual(base64.b64decode(made['content_b64'], validate=True), cf.render(event(method='CANCEL', sequence=2)))
        self.assertEqual(made['filename'], 'booking-' + NUMBER + '-earlier-time.ics')
        for name in ('booking-1234.ics', 'booking-' + NUMBER + '.txt', '../booking-' + NUMBER + '.ics',
                     'booking-' + NUMBER + '-later.ics', None):
            with self.assertRaises(cf.CalendarInvalid):
                cf.attachment(name, event())

    def test_the_default_uid(self):
        self.assertEqual(cf.default_uid(NUMBER, 'practice.example.test'), NUMBER + '@practice.example.test')
        for number in ('01234567', '1234567', '123456789', 12345678, None):
            with self.assertRaises(cf.CalendarInvalid):
                cf.default_uid(number, 'practice.example.test')


class Parse(unittest.TestCase):
    def test_parse_refuses_what_render_never_writes(self):
        good = cf.render(event())
        for bad in (good[:-2], good.replace(b'\r\n', b'\n'), b' BEGIN:VCALENDAR\r\n', b'NOCOLON\r\n',
                    b'X:' + b'a' * 80 + b'\r\n', good + b'stray\nline\r\n'):
            with self.assertRaises(cf.CalendarInvalid, msg=bad[:40]):
                cf.parse(bad)

    def test_parse_unfolds_and_reads_the_quoted_organizer(self):
        pairs = cf.parse(cf.render(event(organizer_name='Example: Practice', description='x' * 150)))
        names = dict(pairs)
        self.assertEqual(names['ORGANIZER;CN="Example: Practice"'], 'mailto:booking@example.test')
        descriptions = [value for name, value in pairs if name == 'DESCRIPTION']
        self.assertEqual(descriptions, ['x' * 150, 'Starts in 30 minutes.'])  # the event's, then the alarm's


class VisitorFiles(unittest.TestCase):
    """The visitor's emails carry their calendar files (053, plan §4.9; review (a) A4, M6, M8)."""

    def setUp(self):
        self.pack = mp.parse(packs.build())

    def made(self, kind, snapshot, language='en'):
        return mp.render(self.pack, job(kind, 'email', language, 'online', snapshot=snapshot))

    def test_the_confirmation_s_one_file_uses_her_meet_s_uid(self):
        made = self.made('booking', facts(ical_uid='synthetic-uid-01@google.com', booking=booking(meet_url=MEET)))
        (name, kind, data), = files(made)
        self.assertEqual((name, kind), ('booking-' + NUMBER + '.ics', 'text/calendar; charset=utf-8; method=PUBLISH'))
        got = lines(data)
        self.assertIn('UID:synthetic-uid-01@google.com', got)
        self.assertIn('ORGANIZER;CN="Example Practice":mailto:' + SENDER_ADDRESS, got)
        self.assertIn('DTSTART:20261217T040000Z', got)
        self.assertIn('SUMMARY:First consultation\\, Asha', got)
        self.assertIn('DESCRIPTION:Booking 4827 1953. WhatsApp +91 98765 43210\\, call +91 98765 43211 '
                      'or email asha@example.test', got)
        self.assertIn('BEGIN:VALARM', got)
        self.assertFalse(any(line.startswith('ATTENDEE') for line in got))

    def test_without_a_meet_uid_the_number_and_the_site_s_host(self):
        (name, _kind, data), = files(self.made('booking', facts(ical_uid='has space')))
        self.assertIn('UID:' + NUMBER + '@practice.example.test', lines(data))

    def test_the_moved_email_s_two_files(self):
        moved = facts(change_kind='rescheduled', ical_uid='new-uid@google.com',
                      previous={'starts_at': EARLIER, 'ends_at': EARLIER_END, 'revision': 1, 'ical_uid': 'old-uid@google.com'})
        made = self.made('moved', moved, 'hi')
        (new_name, new_kind, new), (old_name, old_kind, old) = files(made)
        self.assertEqual((new_name, old_name), ('booking-' + NUMBER + '.ics', 'booking-' + NUMBER + '-earlier-time.ics'))
        self.assertEqual((new_kind[-7:], old_kind[-6:]), ('PUBLISH', 'CANCEL'))
        self.assertIn('UID:new-uid@google.com', lines(new))
        self.assertIn('DTSTART:20261217T040000Z', lines(new))
        cancel = lines(old)
        self.assertIn('UID:old-uid@google.com', cancel)
        self.assertIn('DTSTART:20261216T083000Z', cancel)
        self.assertIn('DTEND:20261216T091500Z', cancel)
        self.assertIn('SEQUENCE:1', cancel)
        self.assertIn('STATUS:CANCELLED', cancel)
        self.assertIn('ATTENDEE;RSVP=FALSE:mailto:visitor@example.test', cancel)
        self.assertNotIn('BEGIN:VALARM', cancel)
        self.assertFalse(any(line.startswith('LOCATION') for line in cancel))

    def test_a_move_without_its_earlier_time_carries_one_file(self):
        made = self.made('moved', facts(change_kind='rescheduled', previous={'starts_at': EARLIER}))
        self.assertEqual([f[0] for f in files(made)], ['booking-' + NUMBER + '.ics'])

    def test_the_cancelled_file_is_the_latest_meeting_made(self):
        latest = facts(ical_uid='latest@google.com',
                       previous={'starts_at': EARLIER, 'ends_at': EARLIER_END, 'revision': 2, 'ical_uid': 'latest@google.com'})
        (name, kind, data), = files(self.made('cancelled', latest))
        got = lines(data)
        self.assertEqual(kind, 'text/calendar; charset=utf-8; method=CANCEL')
        self.assertIn('UID:latest@google.com', got)
        self.assertIn('DTSTART:20261216T083000Z', got)
        self.assertIn('ATTENDEE;RSVP=FALSE:mailto:visitor@example.test', got)
        self.assertNotIn('BEGIN:VALARM', got)
        # No Meet ever made: the booking's own times and the `<number>@<host>` UID.
        (_, _, fallback), = files(self.made('cancelled', facts()))
        got = lines(fallback)
        self.assertIn('UID:' + NUMBER + '@practice.example.test', got)
        self.assertIn('DTSTART:20261217T040000Z', got)

    def test_a_cancel_file_without_a_visitor_email_has_no_attendee(self):
        (_, _, data), = files(self.made('cancelled', facts(booking=booking(email=None))))
        self.assertFalse(any(line.startswith('ATTENDEE') for line in lines(data)))

    def test_the_contact_correction_s_earlier_event_only_while_the_address_is_unchanged(self):
        previous = {'starts_at': START, 'ends_at': END, 'revision': 1, 'ical_uid': 'earlier@google.com',
                    'email': 'visitor@example.test'}
        corrected = facts(change_kind='contact_corrected', ical_uid='again@google.com', previous=previous)
        names = [f[0] for f in files(self.made('booking', corrected))]
        self.assertEqual(names, ['booking-' + NUMBER + '.ics', 'booking-' + NUMBER + '-earlier-event.ics'])
        self.assertIn('UID:earlier@google.com', lines(files(self.made('booking', corrected))[1][2]))
        changed = facts(change_kind='contact_corrected', previous=dict(previous, email='old@example.test'))
        self.assertEqual([f[0] for f in files(self.made('booking', changed))], ['booking-' + NUMBER + '.ics'])

    def test_her_messages_and_the_other_channels_carry_no_file(self):
        self.assertEqual(mp.render(self.pack, job('bookingTeacher', 'email', 'en', 'nobirth+online'))['attachments'], [])

    def test_a_visit_names_its_place_in_the_publish_file_only(self):
        place = {'name': 'Example clinic', 'address': '1 Example Road', 'maps_url': 'https://maps.example.test/x'}
        snapshot = dict(booking()['service_snapshot'], meeting='in_person', location=place)
        (_, _, data), = files(self.made('booking', facts(booking=booking(service_snapshot=snapshot))))
        self.assertIn('LOCATION:Example clinic\\, 1 Example Road', lines(data))


class EventWords(unittest.TestCase):
    """F4: her event's title and description from the pack, in her message language; else the engine's words."""

    def setUp(self):
        self.pack = mp.parse(packs.build())

    def test_her_language_and_the_number(self):
        self.assertEqual(event_words(booking(), self.pack), ('परामर्श · पहली सलाह', 'बुकिंग 4827 1953'))
        english = booking(service_snapshot=dict(booking()['service_snapshot'], message_language='en'))
        self.assertEqual(event_words(english, self.pack), ('Consultation · First consultation', 'Booking 4827 1953'))

    def test_no_pack_another_language_or_a_missing_value_gives_none(self):
        self.assertIsNone(event_words(booking(), None))
        english_only = mp.parse(packs.build(languages=('en',)))
        self.assertIsNone(event_words(booking(), english_only))
        self.assertIsNone(event_words(booking(booking_number=None), self.pack))
        self.assertIsNone(event_words({'service_snapshot': None}, self.pack))

    def test_the_event_body_falls_back_to_the_engine_s_words(self):
        meeting = ProviderMeeting.__new__(ProviderMeeting)
        meeting.pack, meeting.mode, meeting.owner = None, None, 'asha@example.test'
        identity = {'id': 'e' * 32, 'reference': '6f1c2b9e-4a7d-4e3b-9c21-8d5f0a7b3e64',
                    'start': AT, 'end': AT + timedelta(minutes=45), 'private': {}}
        with mock.patch.object(ProviderMeeting, 'identity', return_value=identity):
            data = booking(service_snapshot=dict(booking()['service_snapshot'], name='First consultation'))
            body = meeting.body(data)
            self.assertTrue(body['summary'].endswith(' · First consultation'))
            self.assertTrue(body['description'].startswith('Booking reference: 6f1c2b9e-'))
            meeting.pack = self.pack
            body = meeting.body(data)
            self.assertEqual((body['summary'], body['description']), ('परामर्श · पहली सलाह', 'बुकिंग 4827 1953'))


class FinishWithUid(unittest.TestCase):
    """F4: the iCalUID reaches the eight-argument finish only when Google gave one."""

    def run_once(self, result):
        store = mock.Mock()
        store.claim_google_delivery.return_value = {'id': 'job', 'kind': 'booking_calendar', 'recipient_role': 'calendar',
                                                    'attempts': 0, 'payload': {'format': 3, 'service_snapshot': {}}}
        store.finish_google_delivery.return_value = True
        workspace = mock.Mock()
        workspace.ensure_meeting.return_value = result
        with mock.patch.object(google_delivery, 'format_3', return_value=True), \
                mock.patch.object(google_delivery, 'meeting_resource', return_value='calendar_asha'), \
                mock.patch.object(google_delivery, 'refresh_resource_connection', return_value='access'), \
                mock.patch.object(google_delivery, 'ProviderMeeting', return_value=workspace), \
                mock.patch.object(google_delivery, 'meeting_pack', return_value=None):
            outcome = google_delivery.run_google_delivery_once(store, mock.Mock(resources=object()))
        return outcome, store.finish_google_delivery.call_args

    def test_a_ready_meeting_with_its_uid(self):
        outcome, call = self.run_once({'state': 'ready', 'event_id': 'evt', 'meet_url': MEET, 'ical_uid': 'uid@google.com'})
        self.assertEqual(outcome, {'processed': 1, 'state': 'done'})
        self.assertEqual(call.kwargs, {'ical_uid': 'uid@google.com'})
        self.assertEqual(call.args[1:], ('done', 'evt', MEET, None, google_delivery.delay_for(0)))

    def test_without_a_uid_the_seven_argument_finish(self):
        outcome, call = self.run_once({'state': 'ready', 'event_id': 'evt', 'meet_url': MEET, 'ical_uid': None})
        self.assertEqual(call.kwargs, {})
        waiting, call = self.run_once({'state': 'waiting', 'event_id': 'evt', 'meet_url': None})
        self.assertEqual(waiting, {'processed': 1, 'state': 'waiting'})
        self.assertEqual(call.kwargs, {})
        self.assertEqual(call.args[-1], 15)

    def test_the_store_s_two_statements(self):
        from appointment_system.storage import Store
        store = Store.__new__(Store)
        calls = []
        store._call = lambda sql, params, **kw: calls.append((sql, params)) or True
        job_row = {'id': 'j', 'lease_token': 'l', 'booking_id': 'b'}
        with mock.patch('appointment_system.storage._job', return_value=None):
            store.finish_google_delivery(job_row, 'done', 'evt', MEET, None, 15, ical_uid='uid@google.com')
            store.finish_google_delivery(job_row, 'done', 'evt', MEET, None, 15)
        self.assertEqual(calls[0][0].count('%s'), 8)
        self.assertEqual(calls[0][1][-1], 'uid@google.com')
        self.assertEqual(calls[1][0].count('%s'), 7)


if __name__ == '__main__':
    unittest.main()
