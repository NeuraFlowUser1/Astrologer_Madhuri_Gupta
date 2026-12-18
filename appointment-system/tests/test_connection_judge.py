"""2.0.0-rc.2 (the first live move, 18 Dec 2026): one login judged against one declared target (`judged_config`), so a
team tool that reads its installation from the project file without binding it (the move, whose business document is
still the 1.x one) connects by the same rules; `checked_config` judges against the installation bound to the process
exactly as before. No database, no network."""
import unittest
from unittest.mock import patch

from appointment_system import connection
from appointment_system.connection import StorageUnavailable, checked_config, judged_config

TARGET = {'host': 'ep-synthetic.example.test', 'database': 'neondb', 'role': 'migration_login', 'port': 5432,
          'pooling': False}
ADDRESS = ('host=ep-synthetic.example.test port=5432 dbname=neondb user=migration_login password=synthetic '
           'sslmode=verify-full channel_binding=require')
PG_VALUES = ('PGOPTIONS', 'PGSERVICE', 'PGSERVICEFILE', 'PGHOST', 'PGHOSTADDR')


class Judged(unittest.TestCase):
    def setUp(self):
        cleared = patch.dict('os.environ', {name: '' for name in PG_VALUES})
        cleared.start()
        self.addCleanup(cleared.stop)

    def test_the_declared_login_is_accepted_with_no_installation_bound(self):
        with patch.object(connection, 'installation', side_effect=AssertionError('the bound installation was read')):
            config = judged_config(ADDRESS, TARGET, purpose='migration')
        self.assertEqual({key: config[key] for key in ('host', 'port', 'dbname', 'user', 'sslmode', 'channel_binding')},
                         {'host': TARGET['host'], 'port': '5432', 'dbname': 'neondb', 'user': 'migration_login',
                          'sslmode': 'verify-full', 'channel_binding': 'require'})
        self.assertEqual(judged_config(ADDRESS.replace('sslmode=verify-full', 'sslmode=require')
                                       .replace(' channel_binding=require', ''), TARGET, purpose='migration')['user'],
                         'migration_login')

    def test_every_rule_still_refuses(self):
        pooled = dict(TARGET, host='ep-synthetic-pooler.example.test')
        cases = [(ADDRESS, dict(TARGET, host='other.example.test'), 'migration'),
                 (ADDRESS, dict(TARGET, database='other'), 'migration'),
                 (ADDRESS, dict(TARGET, role='other'), 'migration'),
                 (ADDRESS, dict(TARGET, port=6543), 'migration'),
                 (ADDRESS, dict(TARGET, pooling=True), 'migration'),
                 (ADDRESS, dict(TARGET, pooling=None), 'backup'),
                 (ADDRESS.replace('ep-synthetic', 'ep-synthetic-pooler'), dict(pooled, pooling=False), 'web'),
                 (ADDRESS.replace(' password=synthetic', ''), TARGET, 'migration'),
                 (ADDRESS.replace('verify-full', 'prefer'), TARGET, 'migration'),
                 (ADDRESS.replace('channel_binding=require', 'channel_binding=disable'), TARGET, 'migration'),
                 (ADDRESS + ' options=-csearch_path=x', TARGET, 'migration'),
                 (ADDRESS + ' application_name=x', TARGET, 'migration'),
                 ('', TARGET, 'migration'), (None, TARGET, 'migration'), ('not an address ===', TARGET, 'migration'),
                 (ADDRESS, {k: v for k, v in TARGET.items() if k != 'port'}, 'migration'),
                 (ADDRESS, None, 'migration'), (ADDRESS, 'ep-synthetic.example.test', 'migration')]
        for address, target, purpose in cases:
            with self.subTest(address=address, target=target, purpose=purpose), self.assertRaises(StorageUnavailable):
                judged_config(address, target, purpose=purpose)
        for name in PG_VALUES:
            with self.subTest(environment=name), patch.dict('os.environ', {name: 'x'}), self.assertRaises(StorageUnavailable):
                judged_config(ADDRESS, TARGET, purpose='migration')
        # A pooled address is the website's own choice where it is declared pooled.
        self.assertEqual(judged_config(ADDRESS.replace('ep-synthetic', 'ep-synthetic-pooler'), dict(pooled, pooling=True),
                                       purpose='web')['host'], pooled['host'])


class Checked(unittest.TestCase):
    """`checked_config` is the bound installation's judge: the expected host first, then the same rules."""

    def setUp(self):
        cleared = patch.dict('os.environ', {name: '' for name in PG_VALUES})
        cleared.start()
        self.addCleanup(cleared.stop)

    def test_it_judges_against_the_bound_installation_by_the_same_rules(self):
        facts = {'database_targets': {'migration': TARGET}}
        with patch.object(connection, 'installation', return_value=facts):
            self.assertEqual(checked_config(ADDRESS, TARGET['host'], purpose='migration'),
                             judged_config(ADDRESS, TARGET, purpose='migration'))
            for host in ('other.example.test', None):
                with self.subTest(expected_host=host), self.assertRaises(StorageUnavailable):
                    checked_config(ADDRESS, host, purpose='migration')
            with self.assertRaises(StorageUnavailable):
                checked_config(ADDRESS, TARGET['host'], purpose='backup')
            with self.assertRaises(StorageUnavailable):
                checked_config(ADDRESS.replace('migration_login', 'other'), TARGET['host'], purpose='migration')
        with patch.object(connection, 'installation', side_effect=connection.Rejected('unavailable', 'unbound')), \
                self.assertRaises(StorageUnavailable):
            checked_config(ADDRESS, TARGET['host'], purpose='migration')
        with patch.object(connection, 'installation', return_value={'database_targets': None}), \
                self.assertRaises(StorageUnavailable):
            checked_config(ADDRESS, TARGET['host'], purpose='migration')


if __name__ == '__main__':
    unittest.main()
