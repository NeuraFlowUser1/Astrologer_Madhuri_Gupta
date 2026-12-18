"""The operator tools' connection as the migration login (chunk 03, MR-13).

Moved unchanged from the retired hand-over tools (`tools/conversion/handover.py`, with `ConversionError` from
`tools/conversion/source.py`), so every kept tool (`tools/setup.py`, `tools/plug.py`, `tools/messages.py`,
`tools/payments.py`, `tools/privacy.py`, `tools/initialize_profiles.py`) keeps its two refusal codes:
`conversion_target_identity_mismatch` (the process's installation is not the one named) and
`conversion_connection_unavailable`. Never imported by anything that serves requests.
"""
from contextlib import contextmanager
import certifi,psycopg
from appointment_system.connection import checked_config,StorageUnavailable
from appointment_system.configuration import installation as configured_installation


class ConversionError(ValueError):
    """Stable non-private error code; SQL/provider values never become messages."""


@contextmanager
def migration_connection(dsn,installation):
 try:
  if configured_installation()!=installation.document:raise ConversionError('conversion_target_identity_mismatch')
  target=installation.document['database_targets']['migration']
  config=checked_config(dsn,target['host'],purpose='migration')
  config.update(sslmode='verify-full',sslrootcert=certifi.where(),channel_binding='require',
   connect_timeout=3,prepare_threshold=None,autocommit=True)
  with psycopg.connect(**config) as connection:yield connection
 except ConversionError:raise
 except (StorageUnavailable,psycopg.Error,KeyError):raise ConversionError('conversion_connection_unavailable') from None
