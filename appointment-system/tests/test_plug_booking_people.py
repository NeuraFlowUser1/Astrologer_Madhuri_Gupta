"""Chunk 04's booking members in the room (migration 081; build map 11 section 7; plan sections 4 A1, 8 B4, 9 B5 and 10
B6): `bookings.detail` gains the booker's name, the relation, the age, whether a guardian agreed, the chosen way of paying
and the day-before reminder's state; `bookings.range` (the range and the day's list) gains the booker's name, the age and
the way of paying for a booking, and a closure's public part. `bookings.see` reads them, a team member's key included (her
own bookings); the receipt's payment facts stay out of her answer (070, RD-70) while the way of paying stays. Nothing says
who changed anything (RD-49). On a real database, and the plug's handler without one; all invented."""
from datetime import datetime, timedelta
from uuid import uuid4

from appointment_system import plug_actions as part_a
from tools.checks.sql_target import literal
from .test_plug_catalogue_b import Handlers
from .test_sql_plug_catalogue import CatalogueFixture, later

CLAIM = str(uuid4())
PEOPLE = {'booker_name': 'Synthetic Parent', 'relation': 'parent', 'age_years': 9, 'guardian_agreed': True,
          'payment_method': 'direct'}


class Handler(Handlers):
    def test_the_detail_passes_the_people_and_the_way_of_paying_to_every_key(self):
        detail = {'code': 'ok', 'claim_id': CLAIM, **PEOPLE,
                  'reminder': {'due_at': '2030-01-09T04:30:00+00:00', 'channels': {'email': 'sent'}},
                  'receipt': {'payment_method': 'direct', 'amount_due_paise': 60000, 'payment_state': 'paid'}}
        self.company.answers = {'studio_appointment_detail': detail}
        self.store.answers = {'studio_appointment_detail': detail}
        context = lambda role: self.context('bookings.detail', {'claim_id': CLAIM}, role=role)
        self.assertEqual(part_a.HANDLERS['bookings.detail'](context('master')), (200, detail))
        status, staff = part_a.HANDLERS['bookings.detail'](context('client_staff'))
        self.assertEqual(status, 200)
        self.assertEqual({name: staff[name] for name in PEOPLE}, PEOPLE)
        self.assertEqual(staff['reminder'], detail['reminder'])
        self.assertEqual(staff['receipt'], {'payment_method': 'direct', 'amount_due_paise': 60000})


class InTheDatabase(CatalogueFixture):
    def setUp(self):
        # A public closure moves the read; the fixture removes closures directly, so the read is made again after it.
        self.addCleanup(self.db.sql, 'SELECT appointment_system.refresh_public_read();')
        super().setUp()

    def people(self, booking, **values):
        """The booker's members, as 078's checkout stores them (written directly, the triggers left out)."""
        values = {'booking_for': 'other', 'booker_name': PEOPLE['booker_name'], 'relation': 'parent', 'age_years': 9,
                  'payment_method': 'direct'} | values
        sets = ','.join(name + '=' + literal(value) for name, value in values.items())
        guardian = ",guardian_at=clock_timestamp()" if values.get('relation') is not None else ''
        # A booking paid at the visit holds nothing (`bookings_payment_hold`).
        guardian += ',hold_expires_at=NULL' if values['payment_method'] == 'direct' else ''
        self.db.sql('SET session_replication_role=replica;UPDATE appointment_system.bookings SET ' + sets + guardian +
                    ' WHERE id=' + literal(booking) + ';')

    def detail(self, holder, claim):
        return self.call(holder, 'studio_appointment_detail', claim)

    def revised(self, booking):
        """The booking at its second revision (a move or a correction since it was made), written directly."""
        self.db.sql('SET session_replication_role=replica;UPDATE appointment_system.bookings SET revision=2 WHERE id=' +
                    literal(booking) + ';')
        return booking

    def message(self, booking, channel, state, *, revision=2, reason=None, delivery=None):
        due = "clock_timestamp()+interval '2 days'" if state in ('pending', 'held') else 'NULL'
        # A row that was queued names its words (`message_jobs_words`); the pack itself is not needed here.
        words = ("'{reminder}'", '1') if state != 'not_sent' else ('NULL', 'NULL')
        self.db.sql('SET session_replication_role=replica;INSERT INTO appointment_system.message_jobs(subject,booking_id,'
                    'revision,kind,recipient,channel,lane,language,message_state,state,not_sent_reason,delivery,'
                    'next_attempt_at,template_keys,pack_revision,sent_at,provider_request_id) VALUES(' + ','.join((
                        "'booking'", literal(booking), str(revision), "'reminder'", "'visitor'", literal(channel), "'messages'",
                        "'hi'", "'-'", literal(state), literal(reason), literal(delivery), due, *words,
                        'clock_timestamp()' if state == 'sent' else 'NULL',
                        "'synthetic-request-1'" if delivery else 'NULL')) + ');')

    def email(self, booking, state, *, revision=2):
        self.db.sql('SET session_replication_role=replica;INSERT INTO appointment_system.delivery_jobs(id,booking_id,kind,'
                    'recipient_role,booking_revision,state) VALUES(gen_random_uuid(),' + literal(booking) +
                    ",'booking_reminder','customer'," + str(revision) + ',' + literal(state) + ');')

    def tearDown(self):
        self.db.sql("DELETE FROM appointment_system.message_jobs WHERE kind='reminder';"
                    "DELETE FROM appointment_system.delivery_jobs WHERE kind='booking_reminder';")

    def test_the_detail_carries_the_booker_the_age_the_guardian_and_the_way_of_paying(self):
        booked = self.book('asha', 6)
        self.people(booked['booking'])
        for holder in (self.master, self.owner, self.asha):
            with self.subTest(staff=holder is self.asha):
                answer = self.detail(holder, booked['claim'])
                self.assertEqual(answer['code'], 'ok')
                self.assertEqual({name: answer[name] for name in PEOPLE}, PEOPLE)
                self.assertIsNone(answer['reminder'])
                for hidden in ('company.owner', 'actor', 'history', 'changed_by'):
                    self.assertNotIn(hidden, str(answer))
        # A booking for herself: no booker, no guardian; the age only when asked.
        own = self.book('asha', 7)
        self.people(own['booking'], booking_for='self', booker_name=None, relation=None, age_years=None,
                    payment_method='online')
        answer = self.detail(self.master, own['claim'])
        self.assertEqual({name: answer[name] for name in PEOPLE},
                         {'booker_name': None, 'relation': None, 'age_years': None, 'guardian_agreed': False,
                          'payment_method': 'online'})
        # Another person's booking answers as a missing one for a team member's key.
        meera = self.book('meera', 6)
        self.assertEqual(self.detail(self.asha, meera['claim']), {'code': 'appointment_unavailable'})

    def test_the_reminder_s_state_per_channel_for_the_booking_s_revision(self):
        booked = self.book('asha', 6)
        self.revised(booked['booking'])
        starts = self.db.value('SELECT to_jsonb(starts_at) FROM appointment_system.bookings WHERE id=' +
                               literal(booked['booking']) + ';')
        self.message(booked['booking'], 'whatsapp', 'pending')
        self.message(booked['booking'], 'sms', 'not_sent', reason='channel_off')
        self.email(booked['booking'], 'completed')
        # An earlier revision's reminder is never this booking's.
        self.message(booked['booking'], 'sms', 'sent', revision=1)
        reminder = self.detail(self.master, booked['claim'])['reminder']
        self.assertEqual(reminder['channels'], {'whatsapp': 'waiting', 'email': 'sent'})
        due = datetime.fromisoformat(reminder['due_at'])
        self.assertEqual(datetime.fromisoformat(starts) - due, timedelta(hours=24))
        # Sent, refused by the provider afterwards, not sent for a reason the owner did not choose, or failed.
        self.db.sql("DELETE FROM appointment_system.message_jobs WHERE kind='reminder';"
                    "DELETE FROM appointment_system.delivery_jobs WHERE kind='booking_reminder';")
        self.message(booked['booking'], 'whatsapp', 'sent', delivery='failed')
        self.message(booked['booking'], 'sms', 'not_sent', reason='not_connected')
        self.email(booked['booking'], 'needs_review')
        self.assertEqual(self.detail(self.asha, booked['claim'])['reminder']['channels'],
                         {'whatsapp': 'failed', 'sms': 'not_sent', 'email': 'failed'})
        self.db.sql("SET session_replication_role=replica;UPDATE appointment_system.message_jobs SET state='delivery_unknown',delivery=NULL,sent_at=NULL WHERE kind='reminder' "
                    "AND channel='whatsapp';UPDATE appointment_system.message_jobs SET state='failed',not_sent_reason=NULL,template_keys='{reminder}',pack_revision=1 "
                    "WHERE kind='reminder' AND channel='sms';UPDATE appointment_system.delivery_jobs SET state='retry_wait' "
                    "WHERE kind='booking_reminder';")
        self.assertEqual(self.detail(self.master, booked['claim'])['reminder']['channels'],
                         {'whatsapp': 'waiting', 'sms': 'failed', 'email': 'waiting'})
        # Only the channels the owner switched off, or suppressed rows: no reminder.
        self.db.sql("DELETE FROM appointment_system.message_jobs WHERE kind='reminder';"
                    "DELETE FROM appointment_system.delivery_jobs WHERE kind='booking_reminder';")
        self.message(booked['booking'], 'whatsapp', 'not_sent', reason='cell_off')
        self.message(booked['booking'], 'sms', 'suppressed')
        self.email(booked['booking'], 'suppressed')
        self.assertIsNone(self.detail(self.master, booked['claim'])['reminder'])

    def test_the_reminder_is_due_by_the_website_s_reminder_hours(self):
        document = self.db.value('SELECT appointment_system.current_business();')
        document['messages']['reminder_hours_before'] = 48
        from .plug_fixtures import install
        from .test_sql_plug_catalogue import two_providers
        install(self.db, self.declared, document)
        self.addCleanup(install, self.db, self.declared, two_providers())
        booked = self.book('asha', 6)
        self.revised(booked['booking'])
        self.email(booked['booking'], 'pending')
        reminder = self.detail(self.master, booked['claim'])['reminder']
        starts = self.db.value('SELECT to_jsonb(starts_at) FROM appointment_system.bookings WHERE id=' +
                               literal(booked['booking']) + ';')
        self.assertEqual(datetime.fromisoformat(starts) - datetime.fromisoformat(reminder['due_at']), timedelta(hours=48))
        self.assertEqual(reminder['channels'], {'email': 'waiting'})

    def test_the_calendar_items_carry_the_booker_the_age_the_way_of_paying_and_a_closure_s_public_part(self):
        booked = self.book('asha', 6)
        self.people(booked['booking'], relation='child', age_years=34)
        self.assertEqual(self.call(self.master, 'studio_calendar_close_resource', str(uuid4()), 'Synthetic private reason',
                                   later(6, 3), later(6, 5), 'asha', {'kind': 'away'})['code'], 'closed')
        self.assertEqual(self.close(self.master, 'meera', starts=later(6, 3), ends=later(6, 5))['code'], 'closed')
        day = booked['day']
        # The closures may fall on the next local day: the range covers both, the day's list is read for each.
        after = (datetime.fromisoformat(day) + timedelta(days=1)).date().isoformat()
        listed = lambda holder: {'items': self.call(holder, 'studio_calendar_list', day, None)['items']
                                 + self.call(holder, 'studio_calendar_list', after, None)['items']}
        for answer in (self.call(self.master, 'studio_calendar_range', day, after),
                       self.call(self.asha, 'studio_calendar_range', day, after), listed(self.master)):
            items = {item['kind'] + ':' + item['resource_id']: item for item in answer['items']}
            booking = items['appointment:asha']
            self.assertEqual({name: booking[name] for name in ('booker_name', 'age_years', 'payment_method')},
                             {'booker_name': 'Synthetic Parent', 'age_years': 34, 'payment_method': 'direct'})
            self.assertIsNone(booking['closure_public'])
            self.assertNotIn('relation', booking)
            self.assertEqual(items['closure:asha']['closure_public'], {'kind': 'away'})
            self.assertIsNone(items['closure:asha']['booker_name'])
            if 'closure:meera' in items:
                self.assertIsNone(items['closure:meera']['closure_public'])
            self.assertNotIn('Synthetic private reason', str(answer))
        # A team member's key sees her own items only.
        mine = self.call(self.asha, 'studio_calendar_range', day, after)['items']
        self.assertEqual({item['resource_id'] for item in mine}, {'asha'})
