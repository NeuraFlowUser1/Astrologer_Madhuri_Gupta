"""The staff time context follows the saved time zone (database rules)."""
from .test_sql_staff import StaffFixture,CLIENT,ORIGIN
from .sql_store import IsolatedStore

class StaffTimeSQL(StaffFixture):
    """The time context. Ruling B4-R (068): `studio_resolve_time` is dropped (the room converts times with the time zone
    `site.state` gives), and with it this module's daylight-saving cases (`removed-tests.md`, lane B). Chunk 02's security
    review L2 (068, changed behaviour): `studio_time_context` has no caller either, so no login reaches it; chunk 03's 073
    drops it (lane V)."""

    def test_no_login_reaches_the_time_context(self):
        # Chunk 03 (lane V, plan 8.1, changed behaviour): 073 drops `studio_time_context` (a version 1/2 resource list with
        # no caller), so no login can reach it: it no longer exists.
        self.assertEqual(self.db.scalar("SELECT to_regprocedure('appointment_system.studio_time_context(text,text,text)') IS NULL;"),'t')
        # The company login's own store (`Store.studio_time_context` is gone with it): the call meets no function.
        self.assertFalse(hasattr(IsolatedStore,'studio_time_context'))
        with self.assertRaisesRegex(Exception,'function appointment_system.studio_time_context\\(.*\\) does not exist'):
            self.staff._call('SELECT appointment_system.studio_time_context(%s,%s,%s)',(self.session,CLIENT,ORIGIN))
