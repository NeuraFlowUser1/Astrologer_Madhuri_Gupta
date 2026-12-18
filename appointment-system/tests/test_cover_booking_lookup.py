"""Chunk 03 lane T4 (plan section 9, whole-file coverage): `booking_lookup.py` (`/api/booking/details`) on its own.

The visitor's lookup by the name and phone saved with a booking, with the store as a strict stand-in: a name with
control characters, or blank once trimmed, a phone that is not a mobile, a selection that is not one canonical id, a
cursor with other characters, and a cursor together with a selection are each refused before the store is asked; the
cursor is opaque ordering only and any changed or foreign one reads as "refresh the list" with nothing of it in the
error; the admission refuses another origin, a missing activation epoch, an unreadable limit answer and a spent
limit; the list passes on at most 20 rows, with a cursor only when the store has a 21st, and refuses any row that
is not a whole summary (a resource summary in full or not at all, a booking number only with its service); the
store's own refusals keep their field; a selection the store does not hold is "not found".
"""
from datetime import datetime, timedelta, timezone
import json
from types import SimpleNamespace
import unittest
from uuid import uuid4

from fastapi import FastAPI, Request
from fastapi.testclient import TestClient

from appointment_system import booking_lookup as lookup
from appointment_system.access import AccessDenied
from appointment_system.connection import StorageUnavailable
from appointment_system.rate_limit import RateLimited

NAME, PHONE, EPOCH = 'Meera Rao', '+919876543210', 7
NOW = datetime(2026, 12, 8, 9, 30, tzinfo=timezone.utc)


def summary(number=0, **changes):
    row = {'request_id': str(uuid4()), 'booking_revision': 1, 'service_name': 'Consultation',
           'starts_at': (NOW + timedelta(days=1, hours=number)).isoformat(),
           'ends_at': (NOW + timedelta(days=1, hours=number, minutes=30)).isoformat(), 'timezone': 'Asia/Kolkata',
           'appointment_state': 'confirmed', 'bucket': 0}
    row.update(changes)
    return row


class Store:
    """`booking_details` answers what the test sets and records each call."""

    def __init__(self, answer=None):
        self.answer, self.calls = answer, []

    def booking_details(self, *arguments):
        self.calls.append(arguments)
        return self.answer


def application(store, epoch=EPOCH):
    app = FastAPI()

    @app.middleware('http')
    async def activation(request: Request, call_next):
        if epoch is not None:
            request.state.booking_activation_epoch = epoch
        return await call_next(request)
    lookup.add_routes(app, store)
    return TestClient(app)


class Requests(unittest.TestCase):
    def post(self, body, store=None):
        store = store or Store({'server_now': NOW.isoformat(), 'as_of': NOW.isoformat(), 'items': []})
        return application(store).post(lookup.PATH, json=body), store

    def test_each_unusable_field_is_refused_before_the_store_is_asked(self):
        bodies = ({'full_name': 'Meera\x07Rao', 'phone': PHONE}, {'full_name': '  \t', 'phone': PHONE},
                  {'full_name': NAME, 'phone': '0000'}, {'full_name': NAME, 'phone': ' '},
                  {'full_name': NAME, 'phone': PHONE, 'request_id': str(uuid4()).upper()},
                  {'full_name': NAME, 'phone': PHONE, 'request_id': '00000000-0000-0000-0000-000000000000'},
                  {'full_name': NAME, 'phone': PHONE, 'request_id': 7},
                  {'full_name': NAME, 'phone': PHONE, 'cursor': 'not a cursor!'},
                  {'full_name': NAME, 'phone': PHONE, 'cursor': 'abc', 'request_id': str(uuid4())},
                  {'full_name': NAME, 'phone': PHONE, 'extra': 1})
        for body in bodies:
            with self.subTest(body=body):
                answer, store = self.post(body)
                self.assertEqual(answer.status_code, 422)
                self.assertEqual(store.calls, [])

    def test_a_name_with_ordinary_white_space_and_the_mobile_reach_the_store(self):
        answer, store = self.post({'full_name': ' Meera\tRao ', 'phone': ' ' + PHONE + ' '})
        self.assertEqual(answer.status_code, 200)
        self.assertEqual(store.calls, [(' Meera\tRao ', PHONE, EPOCH, None, None, None, None, None)])


class Cursor(unittest.TestCase):
    def test_a_cursor_made_here_reads_back_as_its_ordering(self):
        row = summary(bucket=1)
        cursor = lookup.encode_cursor(NOW.isoformat(), row)
        self.assertRegex(cursor, r'\A[A-Za-z0-9_-]+\Z')
        as_of, bucket, start, identity = lookup.decode_cursor(cursor)
        self.assertEqual((as_of, bucket, start, str(identity)),
                         (NOW, 1, datetime.fromisoformat(row['starts_at']), row['request_id']))
        self.assertEqual(lookup.decode_cursor(None), (None, None, None, None))

    def test_any_changed_or_foreign_cursor_is_refresh_the_list_with_nothing_of_it_in_the_error(self):
        good = {'v': 1, 'as_of': '2026-12-08T09:30:00.000000+00:00', 'bucket': 0,
                'start': '2026-12-09T09:30:00Z', 'id': str(uuid4())}

        def made(body):
            import base64
            return base64.urlsafe_b64encode(json.dumps(body).encode()).decode().rstrip('=')
        self.assertEqual(lookup.decode_cursor(made(good))[1], 0)
        changed = [good | {'v': 2}, good | {'v': True}, good | {'bucket': 2}, good | {'bucket': '0'},
                   good | {'id': str(uuid4()).upper()}, good | {'id': '00000000-0000-0000-0000-000000000000'},
                   good | {'id': 7}, good | {'start': '2026-12-09T15:00:00+05:30'}, good | {'as_of': 1765186200},
                   good | {'start': '2026-12-09T09:30:00' + '0' * 40 + 'Z'}, good | {'start': '9 December'},
                   good | {'extra': 1}, {k: v for k, v in good.items() if k != 'id'}, [good]]
        cursors = [made(body) for body in changed] + ['%%%', 'e30', made(good) + '!', 'A' * 800]
        for cursor in cursors:
            with self.subTest(cursor=cursor[:40]), self.assertRaises(ValueError) as caught:
                lookup.decode_cursor(cursor)
            self.assertEqual(str(caught.exception), 'Refresh the booking list.')
            self.assertIsNone(caught.exception.__cause__)

    def test_a_changed_cursor_is_answered_422_before_the_store_is_asked(self):
        store = Store()
        answer = application(store).post(lookup.PATH, json={'full_name': NAME, 'phone': PHONE, 'cursor': 'e30'})
        self.assertEqual((answer.status_code, answer.json()),
                         (422, {'code': 'invalid_cursor', 'message': 'Search again to refresh the list.', 'fields': ['cursor']}))
        self.assertEqual(store.calls, [])


class Admission(unittest.TestCase):
    settings = SimpleNamespace(origin='https://practice.example.test', risk_key=b'synthetic.risk-key-' + b'0' * 13)

    def request(self, origins=('https://practice.example.test',), epoch=EPOCH):
        state = SimpleNamespace() if epoch is None else SimpleNamespace(booking_activation_epoch=epoch)
        return SimpleNamespace(headers=SimpleNamespace(getlist=lambda name: list(origins) if name == 'origin' else []),
                               state=state)

    def admit(self, answer, request=None):
        calls = []

        class Limits:
            def consume_booking_lookup_limits(self, digest, epoch):
                calls.append((digest, epoch))
                return answer
        lookup.preparse_admission(Limits(), self.settings, lambda request: '203.0.113.7')(request or self.request())
        return calls

    def test_one_origin_an_epoch_and_a_limit_left_admit(self):
        calls = self.admit({'allowed': True})
        self.assertEqual([epoch for _, epoch in calls], [EPOCH])
        self.assertRegex(calls[0][0], r'\A[0-9a-f]{64}\Z')

    def test_another_origin_or_none_is_refused_before_the_limits(self):
        for origins in ((), ('https://other.example.test',), ('https://practice.example.test',) * 2):
            with self.subTest(origins=origins), self.assertRaises(AccessDenied):
                self.admit({'allowed': True}, self.request(origins))

    def test_no_epoch_or_an_unreadable_limit_answer_is_storage_unavailable(self):
        with self.assertRaises(StorageUnavailable):
            self.admit({'allowed': True}, self.request(epoch=None))
        for answer in (None, [], {'allowed': 'yes'}, {}):
            with self.subTest(answer=answer), self.assertRaises(StorageUnavailable):
                self.admit(answer)

    def test_a_spent_limit_says_when_to_try_again(self):
        with self.assertRaises(RateLimited) as caught:
            self.admit({'allowed': False, 'retry_after': 90})
        self.assertEqual(caught.exception.retry_after, 90)
        with self.assertRaises(RateLimited) as caught:
            self.admit({'allowed': False})
        self.assertEqual(caught.exception.retry_after, 60)


class Answers(unittest.TestCase):
    def post(self, answer, epoch=EPOCH, **body):
        store = Store(answer)
        client = application(store, epoch)
        return client.post(lookup.PATH, json={'full_name': NAME, 'phone': PHONE} | body), store

    def listing(self, rows):
        return {'server_now': NOW.isoformat(), 'as_of': NOW.isoformat(), 'items': rows}

    def test_at_most_20_rows_and_a_cursor_only_when_there_is_a_21st(self):
        rows = [summary(n) for n in range(21)]
        answer, store = self.post(self.listing(rows))
        body = answer.json()
        self.assertEqual((body['version'], body['kind'], body['server_now']), (1, 'list', NOW.isoformat()))
        self.assertEqual([item['request_id'] for item in body['items']], [row['request_id'] for row in rows[:20]])
        self.assertEqual(set(body['items'][0]), set(lookup.SUMMARY_FIELDS))
        self.assertEqual(str(lookup.decode_cursor(body['next_cursor'])[3]), rows[19]['request_id'])
        answer, _ = self.post(self.listing(rows[:20]))
        self.assertIsNone(answer.json()['next_cursor'])
        cursor = body['next_cursor']
        _, store = self.post(self.listing([]), cursor=cursor)
        self.assertEqual(store.calls[0][3:], (None,) + lookup.decode_cursor(cursor))

    def test_whole_resource_summaries_and_booking_numbers_with_their_service_pass(self):
        resource = {'facts_version': 2, 'resource_id': 'room-2', 'resource_name': 'Room 2', 'display_duration': True}
        numbered = {'booking_number': '12345678', 'service_id': 'consultation'}
        answer, _ = self.post(self.listing([summary(**resource), summary(1, **numbered)]))
        first, second = answer.json()['items']
        self.assertEqual({k: first[k] for k in resource}, resource)
        self.assertEqual({k: second[k] for k in numbered}, numbered)
        self.assertNotIn('booking_number', first)
        self.assertNotIn('resource_id', second)

    def test_any_row_that_is_not_a_whole_summary_is_storage_unavailable(self):
        resource = {'facts_version': 2, 'resource_id': 'room-2', 'resource_name': 'Room 2', 'display_duration': True}
        broken = [None, 'row', {k: v for k, v in summary().items() if k != 'timezone'}, summary(bucket=2),
                  summary(bucket=True), summary(facts_version=2), summary(**resource | {'facts_version': 1}),
                  summary(**resource | {'facts_version': True}), summary(**resource | {'resource_id': 'Room 2'}),
                  summary(**resource | {'resource_id': 7}), summary(**resource | {'resource_name': ''}),
                  summary(**resource | {'resource_name': 'x' * 151}), summary(**resource | {'resource_name': 'Room\x00'}),
                  summary(**resource | {'resource_name': 2}), summary(**resource | {'display_duration': 1}),
                  summary(booking_number='12345678'), summary(service_id='consultation'),
                  summary(booking_number='01234567', service_id='consultation'),
                  summary(booking_number=12345678, service_id='consultation'),
                  summary(booking_number='12345678', service_id='Consultation')]
        for row in broken:
            with self.subTest(row=row), self.assertRaises(StorageUnavailable):
                self.post(self.listing([row]))
        for value in (None, [], {'items': None, 'server_now': NOW.isoformat()},
                      self.listing([summary(n) for n in range(22)])):
            with self.subTest(value=type(value)), self.assertRaises(StorageUnavailable):
                self.post(value)

    def test_no_activation_epoch_is_storage_unavailable_before_the_store(self):
        with self.assertRaises(StorageUnavailable):
            _, store = self.post(self.listing([]), epoch=None)

    def test_the_store_s_own_refusals_keep_their_field(self):
        for code, field, words in (('invalid_cursor', 'cursor', 'Search again to refresh the list.'),
                                   ('invalid_name', 'full_name', 'Please enter the full name saved when booking.')):
            with self.subTest(code=code):
                answer, _ = self.post({'code': code})
                self.assertEqual((answer.status_code, answer.json()),
                                 (422, {'code': code, 'message': words, 'fields': [field]}))

    def test_a_selection_the_store_does_not_hold_is_not_found(self):
        selected = str(uuid4())
        answer, store = self.post({'server_now': NOW.isoformat(), 'booking': None}, request_id=selected)
        self.assertEqual((answer.status_code, answer.json()),
                         (404, {'code': 'booking_not_found', 'message': 'We could not find a booking with these details.'}))
        self.assertEqual(str(store.calls[0][3]), selected)

    def test_a_selection_is_its_receipt_facts_and_only_a_confirmed_revision_with_a_meeting_offers_the_pdf(self):
        selected = uuid4()
        booking = dict(request_id=str(selected), state='confirmed', hold_expires_at=(NOW + timedelta(minutes=10)).isoformat(),
                       order_state='ready', payment_state='captured', attempted_at=(NOW - timedelta(seconds=5)).isoformat(),
                       provider_order_id='order_synthetic', resolution=None, resolved_at=None, service_name='Consultation',
                       amount_paise=210000, currency='INR', captured_paise=210000, refunded_paise=0,
                       starts_at=(NOW + timedelta(days=1)).isoformat(), ends_at=(NOW + timedelta(days=1, minutes=30)).isoformat(),
                       practice_timezone='Asia/Kolkata', booking_revision=1, meeting_mode='google_meet', meeting_state='ready',
                       meet_url='https://meet.google.com/abc-defg-hij', acknowledgement_state='pending',
                       meeting_email_state='pending')
        answer, _ = self.post({'server_now': NOW.isoformat(), 'booking': booking}, request_id=str(selected))
        body = answer.json()
        self.assertEqual((answer.status_code, body['version'], body['kind']), (200, 1, 'detail'))
        self.assertEqual(body['receipt']['request_id'], str(selected))
        self.assertEqual(body['capabilities'], {'refresh': True, 'download_pdf': True})
        without = lambda key: {k: v for k, v in booking.items() if k != key}
        for changed in (without('booking_revision'), without('meeting_mode'), booking | {'state': 'cancelled'}):
            with self.subTest(changed=sorted(set(booking) ^ set(changed)) or changed['state']):
                answer, _ = self.post({'server_now': NOW.isoformat(), 'booking': changed}, request_id=str(selected))
                self.assertEqual(answer.status_code, 200, answer.text)
                self.assertIs(answer.json()['capabilities']['download_pdf'], False)


if __name__ == '__main__':
    unittest.main()
