"""Chunk 03 lane T4 (plan section 9, whole-file coverage): `sheet_projection.py`'s refusals.

What the row and projection tests leave: a record kind that is neither a booking nor an enquiry has no tab and no
row; a cell that is not text, or is longer than Google's 4000-character limit the sheet keeps to, refuses the row;
an enquiry missing a required part refuses it; a job whose row number is outside 2..8999 never reaches Google.
"""
from types import SimpleNamespace
import unittest
from unittest import mock
from uuid import uuid4

from appointment_system import sheet_projection as projection
from appointment_system.google_workspace import WorkspaceFailure
from .test_owed_p2_sheets import fixed


def enquiry(**payload):
    base = {'name': 'Asha Verma', 'email': 'asha.verma@example.in', 'phone': '+919876543210', 'subject': 'Timings',
            'message': 'Is Saturday open?'}
    return {'record_kind': 'enquiry', 'sequence': 1, 'snapshot': {'request_id': str(uuid4()),
            'verified_at': '2026-12-08T09:30:00Z', 'payload': base | payload}}


class Refusals(unittest.TestCase):
    def refused(self, code, call):
        with self.assertRaises(WorkspaceFailure) as caught:
            call()
        self.assertEqual(caught.exception.code, code)

    def test_an_unknown_record_kind_has_no_tab_and_no_row(self):
        self.refused('google_record_job_invalid', lambda: projection.definition('payment', 4))
        self.refused('google_row_invalid', lambda: projection.values_for({'record_kind': 'payment', 'snapshot': {}}))

    def test_a_cell_that_is_not_text_or_is_too_long_refuses_the_row(self):
        self.assertEqual(len(projection.values_for(enquiry(message='x' * 4000))), len(projection.ENQUIRY_HEADERS))
        for job in (enquiry(message='x' * 4001), enquiry(name=7), enquiry(phone=None),
                    {'record_kind': 'booking', 'snapshot': fixed(full_name=['Meera'])}):
            with self.subTest(job=str(job)[:80]):
                self.refused('google_row_invalid', lambda: projection.values_for(job))

    def test_an_enquiry_missing_a_required_part_refuses_the_row(self):
        for missing in ('name', 'email', 'phone', 'subject', 'message'):
            job = enquiry()
            del job['snapshot']['payload'][missing]
            with self.subTest(missing=missing):
                self.refused('google_row_invalid', lambda: projection.values_for(job))

    def test_a_row_number_outside_the_sheet_never_reaches_google(self):
        grant = SimpleNamespace(subject='synthetic-subject')
        access = SimpleNamespace(grant=grant, client_id='synthetic-client')
        services = SimpleNamespace(google=SimpleNamespace(settings=SimpleNamespace(client_id='synthetic-client')))
        for row in (1, 9000, '2', None, True):
            job = {'role': 'client', 'grant_id': str(uuid4()), 'subject': 'synthetic-subject', 'client_id': 'synthetic-client',
                   'row_number': row}
            with self.subTest(row=row), mock.patch.object(projection, 'refresh_connection', return_value=access), \
                    mock.patch.object(projection, 'Workspace') as workspace:
                self.refused('google_row_invalid', lambda: projection.synchronize(object(), services, job))
                workspace.return_value.bind_volume.assert_called_once_with(job)
                workspace.return_value.request.assert_not_called()


if __name__ == '__main__':
    unittest.main()
