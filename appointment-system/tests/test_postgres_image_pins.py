"""Chunk 04 E1: one pin list for both users of the PostgreSQL images (the test targets and the backup restore check).

No container is started; the file and both readers are checked.
"""
from pathlib import Path
import json
import tempfile
import unittest
from appointment_system.backup import database
from appointment_system.backup.protocol import BackupError
from tools.checks import sql_target

PINS = Path(__file__).resolve().parents[1] / 'contracts/postgres-images.json'


class OnePinList(unittest.TestCase):
    def test_both_users_read_the_same_two_digest_pinned_debian_images(self):
        document = json.loads(PINS.read_text())
        self.assertEqual(database.PINS.resolve(), PINS.resolve())
        self.assertEqual(sql_target.PINS.resolve(), PINS.resolve())
        expected = {int(major): image for major, image in document['images'].items()}
        self.assertEqual(database.IMAGES, expected)
        self.assertEqual(sql_target.pinned_images(), expected)
        self.assertEqual((sql_target.PG16, sql_target.PG18), (expected[16], expected[18]))
        self.assertEqual(set(sql_target.IMAGES.values()), set(expected.values()))
        for name, image in sql_target.IMAGES.items():
            self.assertEqual(image, expected[int(name[-2:])], name)
        # PostgreSQL 18 is Debian (trixie) now, like 16 (bookworm); the Alpine image is gone.
        self.assertTrue(document['tags']['18'].startswith('18.') and document['tags']['18'].endswith('-trixie'))
        self.assertTrue(document['tags']['16'].startswith('16.') and document['tags']['16'].endswith('-bookworm'))

    def test_a_file_that_is_not_exactly_two_digest_pins_is_refused_by_both_readers(self):
        good = json.loads(PINS.read_text())['images']
        cases = [
            {'images': {'16': good['16']}},
            {'images': dict(good, **{'17': good['16']})},
            {'images': dict(good, **{'18': 'postgres:18-trixie'})},
            {'images': dict(good, **{'18': 'postgres@sha256:' + 'A' * 64})},
            {'images': dict(good, **{'16': 16})},
        ]
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'pins.json'
            for case in cases:
                path.write_text(json.dumps(case))
                with self.subTest(case=case):
                    with self.assertRaisesRegex(ValueError, 'exactly 16 and 18'):
                        sql_target.pinned_images(path)
                    with self.assertRaisesRegex(BackupError, '^backup_dump_tool_invalid$'):
                        database.pinned_images(path)
            for broken in ('[]', '{"images": []}', '{"images": {}, "images": {}}', 'not json'):
                path.write_text(broken)
                with self.subTest(broken=broken), self.assertRaisesRegex(BackupError, '^backup_dump_tool_invalid$'):
                    database.pinned_images(path)
            with self.assertRaisesRegex(BackupError, '^backup_dump_tool_invalid$'):
                database.pinned_images(Path(folder) / 'missing.json')


if __name__ == '__main__':
    unittest.main()
