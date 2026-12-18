"""Publication cannot turn overload or uncertainty into success (the company sign-in is gone: 2.0, chunk 01)."""
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import AsyncMock, Mock, patch

from appointment_system.configuration import worker_origin
from appointment_system.control_publication import Publisher, PublicationSettings
from appointment_system.errors import Rejected
from appointment_system.service_control import ControlError


class CompanyFailureBoundaries(TestCase):
    def test_invalid_publication_settings_cannot_claim_a_job_or_contact_a_worker(self):
        for publish, read, origin in [(b'P' * 31, b'R' * 32, worker_origin()),
                                      (b'P' * 32, b'P' * 32, worker_origin()),
                                      (b'P' * 32, b'R' * 32, 'https://foreign.example.test')]:
            with self.assertRaises(ControlError):
                PublicationSettings(publish, read, origin)
        database = Mock(spec_set=['claim_publication', 'claim_probe'])
        with self.assertRaises(ControlError):
            Publisher(database, None)()
        self.assertEqual(database.mock_calls, [])

    def test_retry_only_probe_reports_the_saved_host_result_without_republishing(self):
        database = Mock(spec_set=['claim_publication', 'claim_probe', 'record_probe', 'probe_retry'])
        database.claim_publication.return_value = None
        job = {'operation_id': 'synthetic-operation'}
        database.claim_probe.return_value = job
        reader = Mock(spec_set=['attestation'])
        reader.attestation = AsyncMock(return_value={'snapshot': {'synthetic': 'observed-state'}})
        publisher = Publisher(database, PublicationSettings(b'P' * 32, b'R' * 32, worker_origin()))
        with patch('appointment_system.control_publication.ProjectionReader', return_value=reader):
            database.record_probe.return_value = False
            self.assertEqual(publisher(), {'processed': 1, 'retry': True})
            database.probe_retry.assert_called_once_with(job, 'hosted_probe_changed')
            database.record_probe.assert_called_once_with(job, {'synthetic': 'observed-state'})
            database.probe_retry.reset_mock()
            database.record_probe.return_value = True
            self.assertEqual(publisher(), {'processed': 1, 'retry': False})
            database.probe_retry.assert_not_called()
            reader.attestation.side_effect = ControlError('projection_unavailable')
            self.assertEqual(publisher(), {'processed': 1, 'retry': True})
            database.probe_retry.assert_called_once_with(job, 'projection_unavailable')
        self.assertEqual(database.record_probe.call_count, 2)
