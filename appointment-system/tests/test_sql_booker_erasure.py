"""Chunk 04 lane K (plan chunk-04 §8 B4, §12 D7; build map 11 §3.2, §8 row 079): the booker's details in the consultation
record's removal, on a real database.

366 days after the consultation (consultation-record-v1, its id and age unchanged) the erasure blanks the booker's name,
the relation and the age with the booking's other personal details, and keeps `guardian_at` as the agreement's proof
(076's `bookings_erased_booker` would refuse an erasure that kept them); a saved payload loses the same members, at the
top and inside `booking`; the private link of an erased booking ends. All invented.
"""
from tools.checks.sql_target import literal
from .owed_privacy import Journal, PrivacyFixture
from .test_sql_booking_lookup import LookupFixture

# The erased state, arranged with the triggers set aside (the guard allows an erase only inside a recorded removal).
ERASED = "full_name='',email=NULL,phone='',preparation='{}'::jsonb,personal_erased_at=clock_timestamp()"


def erased(db, booking):
    db.sql('SET session_replication_role=replica;UPDATE appointment_system.bookings SET ' + ERASED + ',booker_name=NULL,relation=NULL,'
           'age_years=NULL WHERE id=' + literal(booking) + ';SET session_replication_role=origin;')


class BookerErasure(Journal, LookupFixture):
    def guardian(self):
        """A booking a parent made for a child (`booking_for` is fixed once written, so it is made so, as 078's checkout
        writes it); `self.first` then names it."""
        self.first = self.copy(self.first, booking_for='other', booker_name='Ravi Menon', relation='parent', age_years=9,
                               guardian_at='2025-11-01T04:00:00+00:00')

    def row(self):
        return self.db.value('SELECT jsonb_build_object(\'booker_name\',booker_name,\'relation\',relation,\'age_years\',age_years,'
                             "'guardian',guardian_at IS NOT NULL,'erased',personal_erased_at IS NOT NULL,'phone',phone,'email',email,"
                             "'full_name',full_name) FROM appointment_system.bookings WHERE id=" + literal(self.first) + ';')

    def test_the_removal_at_366_days_blanks_the_booker_and_keeps_the_guardian_s_agreement(self):
        self.guardian()
        self.assertEqual(self.row()['booker_name'], 'Ravi Menon')
        PrivacyFixture.age(self, self.first, 400)
        PrivacyFixture.settle(self, self.first)
        self.approve('consultation-record-v1')
        self.assertIn(self.first, self.candidates())
        self.erase(self.first)
        self.assertEqual(self.row(), {'booker_name': None, 'relation': None, 'age_years': None, 'guardian': True, 'erased': True,
                                      'phone': '', 'email': None, 'full_name': ''})
        # Once erased the link answers unavailable, and the record is no candidate again.
        self.assertEqual(self.db.value('SELECT appointment_system.api_booking_link(' + literal(self.first) + '::uuid,' +
                                       literal(self.epoch) + '::uuid);', role='appointment_system_web'), {'code': 'link_unavailable'})
        self.assertNotIn(self.first, self.candidates())

    def test_inside_its_year_a_record_is_kept(self):
        self.guardian()
        PrivacyFixture.age(self, self.first, 300)
        PrivacyFixture.settle(self, self.first)
        self.approve('consultation-record-v1')
        self.assertNotIn(self.first, self.candidates())
        self.assertEqual(self.row()['booker_name'], 'Ravi Menon')

    def test_a_record_cannot_be_erased_with_the_booker_left_in_it(self):
        self.guardian()
        result = self.db.sql('SET session_replication_role=replica;UPDATE appointment_system.bookings SET ' + ERASED + ' WHERE id=' +
                             literal(self.first) + ';', check=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('bookings_erased_booker', result.stderr)
        erased(self.db, self.first)
        self.assertEqual(self.row()['erased'], True)

    def test_a_saved_payload_loses_the_booker_s_members(self):
        payload = {'full_name': 'Meera Rao', 'booker_name': 'Ravi Menon', 'relation': 'parent', 'age_years': 9, 'guardian_at': 'kept',
                   'service': 'First visit', 'booking': {'booker_name': 'Ravi Menon', 'relation': 'parent', 'age_years': 9,
                                                         'phone': '+919876543212', 'starts_at': 'kept'}}
        stripped = self.db.value('SELECT appointment_system.privacy_strip_booking(' + literal(payload) + '::jsonb);')
        self.assertEqual(stripped, {'guardian_at': 'kept', 'service': 'First visit', 'booking': {'starts_at': 'kept'}})
        flat = self.db.value('SELECT appointment_system.privacy_strip_booking(' + literal({'booker_name': 'x', 'age_years': 3, 'kept': 1}) +
                             '::jsonb);')
        self.assertEqual(flat, {'kept': 1})
        self.assertEqual(self.db.value("SELECT appointment_system.privacy_strip_booking('[1]'::jsonb);"), [1])

    def test_the_removal_policies_keep_their_ids_and_ages(self):
        policies = {row['policy_id']: row['minimum_days'] for row in self.db.value('SELECT appointment_system.privacy_policy_state();')}
        self.assertEqual({key: policies[key] for key in ('consultation-record-v1', 'change-record-v1', 'message-traces-v1',
                                                         'course-interest-v1')},
                         {'consultation-record-v1': 366, 'change-record-v1': 366, 'message-traces-v1': 366, 'course-interest-v1': 366})
