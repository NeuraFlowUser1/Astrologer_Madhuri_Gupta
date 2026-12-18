"""Chunk 03 lane T4 (plan section 9, whole-file coverage): `contact_records.py`'s owner check, its layout 4 tab and
its row write read back.

With the workbook as a strict stand-in (`Workspace`'s own methods mocked): a workbook whose owner check answers another
file is refused before any read of its tabs or rows; layout 4 prepares its 'Enquiry history' tab through the shared
named-tab preparation; a written row is read back, and a read-back that does not show it is "unresolved" (it may
have been written) and one showing another row is a conflict, never success; a row already there is not written again.
"""
import unittest
from unittest import mock
from uuid import uuid4

from appointment_system import contact_records as records
from appointment_system.google_workspace import WorkspaceFailure

SHEET = 'synthetic_sheet'


def workspace(owner=SHEET, answers=()):
    space = mock.Mock()
    space.validate_workbook.return_value = owner
    space.volume = {'layout_version': 1}
    space.workbook_project.return_value = 'synthetic-project'
    space.request.side_effect = [(200, answer) for answer in answers]
    return space


def assigned(**changes):
    values = ['synthetic-project', str(uuid4()), str(uuid4())] + ['cell'] * 7
    return {'spreadsheet_id': SHEET, 'row': 5, 'values': values, 'intent': str(uuid4())} | changes


class Owner(unittest.TestCase):
    def test_another_owner_is_refused_before_tabs_or_rows_are_read(self):
        space = workspace(owner='another_sheet', answers=[{}])
        with self.assertRaises(WorkspaceFailure) as caught:
            records.prepare_enquiry_tab(space, SHEET, str(uuid4()), 1)
        self.assertEqual(caught.exception.code, 'google_workbook_owner_mismatch')
        self.assertEqual(space.request.call_count, 1, 'only the file itself was read')
        space = workspace(owner='another_sheet', answers=[{}])
        with self.assertRaises(WorkspaceFailure) as caught:
            records.write_enquiry_row(space, assigned())
        self.assertEqual(caught.exception.code, 'google_workbook_owner_mismatch')
        self.assertEqual(space.request.call_count, 1)

    def test_layout_4_prepares_its_history_tab_through_the_named_tab_preparation(self):
        intent = str(uuid4())
        with mock.patch('appointment_system.sheet_layout.prepare_named_tab', return_value='Enquiry history') as named:
            self.assertEqual(records.prepare_enquiry_tab('space', SHEET, intent, 4), 'Enquiry history')
        named.assert_called_once_with('space', SHEET, intent, 'Enquiry history', records.TAB_ID, records.HISTORY_HEADERS)


class RowWrite(unittest.TestCase):
    def test_a_written_row_is_read_back_and_a_row_already_there_is_not_written_again(self):
        row = assigned()
        space = workspace(answers=[{}, {}, {}, {'values': [row['values']]}])
        records.write_enquiry_row(space, row)
        methods = [call.args[0] for call in space.request.call_args_list]
        self.assertEqual(methods, ['GET', 'GET', 'PUT', 'GET'])
        self.assertEqual(space.request.call_args_list[2].kwargs['body'], {'values': [row['values']]})
        self.assertTrue(space.request.call_args_list[2].args[1].endswith("'Enquiries'!A5:J5".replace("'", '%27')
                                                                        .replace('!', '%21').replace(':', '%3A')))
        space = workspace(answers=[{}, {'values': [row['values']]}])
        records.write_enquiry_row(space, row)
        self.assertEqual([call.args[0] for call in space.request.call_args_list], ['GET', 'GET'])

    def test_a_read_back_that_does_not_show_the_row_is_unresolved_never_success(self):
        row = assigned()
        for observed, code, uncertain in (({}, 'google_sheet_readback_unresolved', True),
                                          ({'values': [row['values'][:-1] + ['changed']]}, 'google_row_conflict', False)):
            space = workspace(answers=[{}, {}, {}, observed])
            with self.subTest(observed=observed), self.assertRaises(WorkspaceFailure) as caught:
                records.write_enquiry_row(space, row)
            self.assertEqual((caught.exception.code, caught.exception.uncertain), (code, uncertain))


if __name__ == '__main__':
    unittest.main()
