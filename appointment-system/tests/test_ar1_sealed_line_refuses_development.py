"""AR-1 (session 07 attack, plan chunk 07 §6.8): once this line is sealed, D-116's value must be refused everywhere.

AR-1 found that D-116's relaxation (`appointment_system/development_hosting.py`) decided "sealed or not" only from the
release name of the copy it was asked about, so a sealed toolset still accepted `BOOKING_DEVELOPMENT_HOSTING` for any
development build it was pointed at: the installer's rule 2 and the hosted entries' rule 1. 2.0.0-rc.1 refused the value
on its sealed line; 2.0.0-rc.2 removed the relaxation altogether (RD-72), so the value is refused wherever it is present.
The attack is replayed here as §6.8 describes it (the line patched to sealed, a development build, the value naming
that build's own installation), against the release's real installer and real entries. No network, no database; all
invented.
"""
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from appointment_system import runtime
from tools.install import package

RELEASE = Path(__file__).resolve().parents[1]
FACTS = {'installation_id': '5d1f0c2a-7b3e-4c4d-9e8f-0a1b2c3d4e5f', 'origin': 'https://www.example.com',
         'environment': 'production', 'database_targets': {'web': {'host': 'db.example.com'}}}
VALUE = json.dumps({'installation_id': FACTS['installation_id'], 'origin': FACTS['origin'],
                    'database_host': 'db.example.com', 'until': 'sealed-release'})
HOSTED = {package.DEVELOPMENT_HOSTING: VALUE, 'VERCEL': '1', 'VERCEL_ENV': 'production'}


class SealedLine(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        # A development build, and a website (its own Git root) whose project file names the value's installation.
        self.source = self.root / 'release'
        (self.source / 'engine/appointment_system').mkdir(parents=True)
        (self.source / 'engine/appointment_system/application.py').write_text('"""Synthetic."""\n')
        package.build(self.source, release='2.0.0-dev.2')
        self.project = self.root / 'website'
        (self.project / 'appointment-settings').mkdir(parents=True)
        (self.project / 'appointment-settings/project.json').write_text(json.dumps(FACTS))
        subprocess.run(['git', 'init', '-q', str(self.project)], check=True, timeout=30)

    def test_the_sealed_installer_refuses_the_value_for_a_development_build(self):
        with patch.object(package, 'LINE', 'sealed'):
            with self.assertRaisesRegex(package.DevelopmentHostingRefused, 'sealed release'):
                package.install(self.source, self.project, expected_root=self.project,
                                installation_id=FACTS['installation_id'], project_id='example-site',
                                environment={package.DEVELOPMENT_HOSTING: VALUE})
        self.assertFalse((self.project / 'appointment-system').exists())
        self.assertFalse((self.project / package.INTENT).exists())

    def test_a_sealed_line_s_hosted_entries_refuse_the_value(self):
        runtime._hosted.cache_clear()
        self.addCleanup(runtime._hosted.cache_clear)
        with patch.object(package, 'LINE', 'sealed'), \
                patch.object(package, 'verify', side_effect=AssertionError('verified')):
            with self.assertRaisesRegex(package.DevelopmentHostingRefused, 'sealed release'):
                runtime.hosted_release(RELEASE.parent / 'appointment-settings/project.json', HOSTED)
            with self.assertRaisesRegex(package.DevelopmentHostingRefused, 'sealed release'):
                runtime.operator_release({package.DEVELOPMENT_HOSTING: VALUE})


if __name__ == '__main__':
    unittest.main()
