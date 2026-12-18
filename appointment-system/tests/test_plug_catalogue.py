"""The catalogue lane P builds and the twelve features (contract `docs/room-plug.md` §7, §8, §15.2; room map §9.1,
§9.2 and §9.6 rule 1), in both layers."""
import os
import re
import unittest
from dataclasses import replace
from pathlib import Path

from appointment_system.plug_catalogue import (CATALOGUE, CLIENT_ROLES, FEATURELESS, FEATURES, PAIRS, ActionRule,
                                               check_allowed, effective, scope_for)
from appointment_system.plug_token import PlugRefused

MIGRATION = Path(__file__).parents[1] / 'engine/appointment_system/migrations/062_plug_leases.sql'
STAFF_OWN_MIGRATION = MIGRATION.with_name('070_staff_own.sql')
CHANNELS_MIGRATION = MIGRATION.with_name('081_plug_catalogue_c.sql')
ROW = re.compile(r"\('([a-z_.]+)','(read|write)','(none|owner|any)','\{([a-z_,]*)\}','\{([a-z_.,]*)\}',(true|false)\)")
ALL = frozenset({'master', 'client_owner', 'client_staff'})
OWNERS = frozenset({'master', 'client_owner'})
MASTER = frozenset({'master'})
# Room map §9.2, the rows lane P builds: (kind, scope, roles, features). Part B's six rows (068) are in EXPECTED_B.
EXPECTED = {
    'plug.hello': ('read', 'none', ALL, set()),
    'plug.sign_out': ('write', 'none', ALL, set()),
    'site.booking': ('write', 'owner', OWNERS, {'booking.change'}),
    'bookings.range': ('read', 'any', ALL, {'bookings.see'}),
    'bookings.find': ('read', 'any', ALL, {'bookings.see'}),
    'bookings.detail': ('read', 'any', ALL, {'bookings.see'}),
    'bookings.move': ('write', 'any', ALL, {'bookings.change'}),
    'bookings.cancel': ('write', 'any', ALL, {'bookings.change'}),
    'bookings.correct_contact': ('write', 'owner', OWNERS, {'bookings.change'}),
    'bookings.close_time': ('write', 'any', ALL, {'bookings.change'}),
    'bookings.open_time': ('write', 'any', ALL, {'bookings.change'}),
    'hours.read': ('read', 'owner', OWNERS, {'hours.see'}),
    'hours.save': ('write', 'owner', OWNERS, {'hours.change'}),
    'fees.read': ('read', 'owner', OWNERS, {'fees.see'}),
    'fees.save': ('write', 'owner', OWNERS, {'fees.change'}),
    'payments.done': ('write', 'owner', MASTER, set()),
    'website.read': ('read', 'owner', OWNERS, {'website.see'}),
    'website.save': ('write', 'owner', OWNERS, {'website.change'}),
    'connections.link': ('write', 'owner', OWNERS, {'bookings.change'}),
    'connections.finish': ('write', 'owner', MASTER, set()),
}
EXPECTED_B = {
    'site.state': ('read', 'any', ALL, set()),
    'site.retry': ('write', 'any', ALL, {'bookings.change', 'inquiries.answer'}),
    'bookings.free_times': ('read', 'any', ALL, {'bookings.change'}),
    'inquiries.list': ('read', 'owner', OWNERS, {'inquiries.see'}),
    'inquiries.answered': ('write', 'owner', OWNERS, {'inquiries.answer'}),
    'payments.list': ('read', 'owner', OWNERS, {'payments.see'}),
}
# Chunk 04 (081; plan C3, RD-91; contract §15.7): the channels the room runs, the master's only, no feature.
EXPECTED_C = {
    'messages.state': ('read', 'owner', MASTER, set()),
    'messages.connect': ('write', 'owner', MASTER, set()),
    'messages.check': ('write', 'owner', MASTER, set()),
    'messages.disconnect': ('write', 'owner', MASTER, set()),
    'messages.pack_load': ('write', 'owner', MASTER, set()),
    'messages.ids': ('write', 'owner', MASTER, set()),
}
# 070 (contract §15.4, the owner's decision of 8 December 2026): a team member's key reaches its own hours, finds and
# corrects its own bookings and asks a link for its own stopped calendar. The rows as 062 wrote them stay in EXPECTED.
STAFF_OWN = {
    'bookings.correct_contact': ('write', 'any', ALL, {'bookings.change'}),
    'hours.read': ('read', 'any', ALL, {'hours.see'}),
    'hours.save': ('write', 'any', ALL, {'hours.change'}),
    'connections.link': ('write', 'any', ALL, {'bookings.change'}),
}
# Every action name the plug ever took before the regrouping, none of which is a row any more (room map §9.2).
OLD_NAMES = ('plug.shut', 'plug.keys.list', 'plug.keys.add', 'plug.keys.remove', 'plug.people.add',
             'plug.people.remove', 'site.booking.status', 'site.booking.change', 'site.incidents', 'settings.read',
             'settings.save', 'providers.list', 'providers.profile.read', 'providers.profile.save',
             'availability.close', 'availability.reopen', 'bookings.time_context', 'bookings.resolve_time',
             'bookings.list', 'bookings.month', 'bookings.by_number', 'bookings.action_result', 'bookings.lookup',
             'bookings.support_status', 'bookings.refund_verified', 'bookings.dispute_reviewed', 'google.status',
             'google.pending', 'google.repair_link', 'google.connect_link', 'google.finish', 'google.workbook',
             'records.status', 'records.recheck')


def as_rows(rules):
    return {rule.name: (rule.kind, rule.scope, rule.roles, rule.features, rule.old_format) for rule in rules.values()}


def migration_rows(migration=MIGRATION):
    text = migration.read_text(encoding='utf-8')
    section = text[text.index('INSERT INTO appointment_system.plug_actions'):]
    section = section[:section.index(';')]
    rows = {}
    for match in ROW.finditer(section):
        name, kind, scope, roles, features, old = match.groups()
        rows[name] = (kind, scope, frozenset(filter(None, roles.split(','))),
                      frozenset(filter(None, features.split(','))), old == 'true')
    return rows


def rule_one(rows):
    """Room map §9.6 rule 1 over (name -> roles, features): the rows breaking it."""
    return sorted(name for name, (roles, features) in rows.items()
                  if (roles & CLIENT_ROLES and not features and name not in FEATURELESS)
                  or (not roles & CLIENT_ROLES and features) or (not roles & CLIENT_ROLES and roles != MASTER))


class Claims:
    def __init__(self, rol, grt=None):
        self.rol, self.grt = rol, grt


class Features(unittest.TestCase):
    def test_twelve_values_and_their_pairs(self):
        self.assertEqual(FEATURES, {'bookings.see', 'bookings.change', 'hours.see', 'hours.change', 'fees.see',
                                    'fees.change', 'inquiries.see', 'inquiries.answer', 'payments.see',
                                    'booking.change', 'website.see', 'website.change'})
        self.assertEqual(dict(PAIRS), {'bookings.change': 'bookings.see', 'hours.change': 'hours.see',
                                       'fees.change': 'fees.see', 'inquiries.answer': 'inquiries.see',
                                       'website.change': 'website.see'})
        # `booking.change` stands alone, and `payments.see` has no change value.
        self.assertEqual(FEATURES - set(PAIRS) - set(PAIRS.values()), {'booking.change', 'payments.see'})

    def test_effective_features(self):
        self.assertIsNone(effective(None))
        self.assertEqual(effective([]), frozenset())
        self.assertEqual(effective(('bookings.see', 'bookings.change')), frozenset({'bookings.see', 'bookings.change'}))
        self.assertEqual(effective(['booking.change']), frozenset({'booking.change'}))
        self.assertEqual(effective(['payments.see']), frozenset({'payments.see'}))
        self.assertEqual(effective(sorted(FEATURES)), FEATURES)
        for change, see in PAIRS.items():
            with self.subTest(change=change), self.assertRaises(PlugRefused):
                effective([change])
        for grants in (['bookings.change', 'hours.see'], ['unknown'], ['bookings.see', 'bookings.see'], 'see',
                       [None], {'bookings.see': 1}, ['see_bookings'], ['do_move'], ['see_history']):
            with self.subTest(grants=grants), self.assertRaises(PlugRefused) as raised:
                effective(grants)
            self.assertEqual((raised.exception.code, raised.exception.status), ('plug_refused', 401))


class Catalogue(unittest.TestCase):
    def test_the_rows_of_room_map_9_2(self):
        self.assertEqual({name: (rule.kind, rule.scope, rule.roles, rule.features) for name, rule in CATALOGUE.items()},
                         EXPECTED | EXPECTED_B | STAFF_OWN | EXPECTED_C)
        self.assertEqual({name for name, rule in CATALOGUE.items() if rule.old_format}, {'plug.hello', 'plug.sign_out'})

    def test_no_old_name_is_a_row(self):
        self.assertFalse(set(OLD_NAMES) & set(CATALOGUE))

    def test_rule_one_holds_in_python(self):
        """A row a client role reaches names a feature (but `plug.hello`, `plug.sign_out`, `site.state`); a row only
        the master reaches has the roles `master` alone and no feature (CR-M1)."""
        self.assertEqual(rule_one({name: (rule.roles, rule.features) for name, rule in CATALOGUE.items()}), [])
        # Chunk 04 (081; plan C3): the six channel rows are the master's too.
        self.assertEqual({name for name, rule in CATALOGUE.items() if rule.roles == MASTER},
                         {'payments.done', 'connections.finish'} | set(EXPECTED_C))

    def test_staff_reach(self):
        staff = {name for name, rule in CATALOGUE.items() if 'client_staff' in rule.roles}
        self.assertEqual(staff, {'plug.hello', 'plug.sign_out', 'bookings.range', 'bookings.find', 'bookings.detail',
                                 'bookings.move', 'bookings.cancel', 'bookings.close_time', 'bookings.open_time',
                                 'site.state', 'site.retry', 'bookings.free_times',
                                 # 070 (contract §15.4): her own hours, corrections and calendar link.
                                 'hours.read', 'hours.save', 'bookings.correct_contact', 'connections.link'})

    def test_the_migration_holds_the_same_rows(self):
        # 062 holds part A's rows as they were; 070 widens four of them (below); 068's are proven in
        # test_sql_plug_catalogue_b.
        written = {name: (kind, scope, frozenset(roles), frozenset(features), name == 'plug.hello' or name == 'plug.sign_out')
                   for name, (kind, scope, roles, features) in EXPECTED.items()}
        self.assertEqual(migration_rows(), written)
        self.assertEqual({name: row for name, row in written.items() if name not in STAFF_OWN},
                         {name: row for name, row in as_rows(CATALOGUE).items() if name in EXPECTED and name not in STAFF_OWN})
        # 070's one change of the data: exactly these four rows, to the scope `any` and every role.
        text = STAFF_OWN_MIGRATION.read_text(encoding='utf-8')
        update = re.search(r"UPDATE appointment_system\.plug_actions SET scope='any',roles=ARRAY\[([a-z_',]+)\]\s*"
                           r"WHERE name IN \(([a-z_.',]+)\);", text)
        self.assertEqual(text.count('UPDATE appointment_system.plug_actions'), 1)
        self.assertEqual(frozenset(update.group(1).replace("'", '').split(',')), ALL)
        self.assertEqual(set(update.group(2).replace("'", '').split(',')), set(STAFF_OWN))
        for name, (kind, scope, roles, features) in STAFF_OWN.items():
            self.assertEqual(as_rows(CATALOGUE)[name], (kind, scope, frozenset(roles), frozenset(features), False))

    def test_chunk_04_s_rows_are_in_081(self):
        # No feature name and no key-editor row is added (RD-56, RD-57): every new row is the master's alone.
        written = {name: (kind, scope, frozenset(roles), frozenset(features), False)
                   for name, (kind, scope, roles, features) in EXPECTED_C.items()}
        self.assertEqual(migration_rows(CHANNELS_MIGRATION), written)
        self.assertEqual({name: row for name, row in as_rows(CATALOGUE).items() if name in EXPECTED_C}, written)
        self.assertEqual(len(FEATURES), 12)

    def test_body_limits(self):
        # Chunk 04 (plan C3): the approved-ids rows (135,168) and the pack (1,114,112, that row only).
        self.assertEqual({name: rule.body_limit for name, rule in CATALOGUE.items() if rule.body_limit != 16384},
                         {'fees.save': 135168, 'website.save': 135168, 'messages.ids': 135168,
                          'messages.pack_load': 1114112})

    def test_a_row_is_checked_when_made(self):
        rule = CATALOGUE['bookings.range']
        for change in ({'kind': 'other'}, {'scope': 'x'}, {'roles': frozenset()}, {'roles': frozenset({'x'})},
                       {'features': frozenset({'x'})}, {'features': frozenset({'see_bookings'})}, {'old_format': 1},
                       {'body_limit': 1}, {'features': frozenset()}, {'roles': MASTER}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                replace(rule, **change)
        # The three rows a client may reach without a feature.
        for name in FEATURELESS:
            ActionRule(name, 'read', 'any', ALL, frozenset(), False, 16384)
        self.assertEqual(FEATURELESS, {'plug.hello', 'plug.sign_out', 'site.state'})
        with self.assertRaises(ValueError):
            ActionRule('site.retry', 'write', 'any', ALL, frozenset(), False, 16384)


class Allowed(unittest.TestCase):
    def refused(self, rule, claims):
        with self.assertRaises(PlugRefused) as raised:
            check_allowed(rule, claims)
        return raised.exception.code, raised.exception.status

    def test_every_action_every_role_with_and_without_its_features(self):
        for rule in CATALOGUE.values():
            for role in ('master', 'client_owner', 'client_staff'):
                with self.subTest(rule=rule.name, role=role):
                    if role not in rule.roles:
                        grants = None if role == 'master' else sorted(FEATURES)
                        self.assertEqual(self.refused(rule, Claims(role, grants)), ('not_allowed', 403))
                        continue
                    if role == 'master':
                        check_allowed(rule, Claims(role))
                        continue
                    for feature in rule.features:
                        grants = {feature, PAIRS.get(feature, feature)}
                        check_allowed(rule, Claims(role, sorted(grants)))
                    if rule.features:
                        others = {name for name in FEATURES if name not in rule.features}
                        others = sorted(name for name in others if PAIRS.get(name, name) in others)
                        self.assertEqual(self.refused(rule, Claims(role, others)), ('not_allowed', 403))
                    else:
                        check_allowed(rule, Claims(role, []))

    def test_a_client_role_never_reaches_a_master_only_action(self):
        for name in ('payments.done', 'connections.finish'):
            for role in sorted(CLIENT_ROLES):
                with self.subTest(name=name, role=role):
                    self.assertEqual(self.refused(CATALOGUE[name], Claims(role, sorted(FEATURES))), ('not_allowed', 403))

    def test_a_lone_change_value_is_refused_as_a_token_failure(self):
        self.assertEqual(self.refused(CATALOGUE['bookings.move'], Claims('client_owner', ['bookings.change'])),
                         ('plug_refused', 401))

    def test_scope(self):
        self.assertIsNone(scope_for(CATALOGUE['plug.hello'], 'master'))
        self.assertEqual(scope_for(CATALOGUE['bookings.range'], 'client_staff'), 'provider')
        self.assertEqual(scope_for(CATALOGUE['bookings.range'], 'client_owner'), 'owner')
        self.assertEqual(scope_for(CATALOGUE['fees.read'], 'master'), 'owner')
        self.assertEqual(CLIENT_ROLES, {'client_owner', 'client_staff'})


@unittest.skipUnless(os.environ.get('BOOKING_SQL_TEST_TARGET'), 'Owned isolated SQL target required.')
class InTheDatabase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from tools.checks.sql_target import SQLTarget
        cls.db = SQLTarget(os.environ['BOOKING_SQL_TEST_TARGET'])
        cls.db.check_owned()

    def test_plug_actions_equals_the_catalogue(self):
        rows = self.db.value("SELECT jsonb_object_agg(name,jsonb_build_array(kind,scope,roles,features,old_format)) "
                             "FROM appointment_system.plug_actions;")
        found = {name: (kind, scope, frozenset(roles), frozenset(features), old)
                 for name, (kind, scope, roles, features, old) in rows.items()}
        self.assertEqual(found, as_rows(CATALOGUE))
        self.assertEqual(rule_one({name: (roles, features) for name, (_, _, roles, features, _) in found.items()}), [])

    def test_the_table_refuses_a_row_breaking_rule_one(self):
        for values in ("('site.extra','read','owner','{master,client_owner}','{}',false)",
                       "('site.extra','read','owner','{master}','{website.see}',false)",
                       "('site.extra','read','owner','{master}','{see_settings}',false)"):
            with self.subTest(values=values):
                result = self.db.sql('INSERT INTO appointment_system.plug_actions(name,kind,scope,roles,features,'
                                     'old_format) VALUES ' + values + ';', check=False)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn('violates check constraint', result.stderr)
        self.assertEqual(self.db.scalar("SELECT count(*) FROM appointment_system.plug_actions WHERE name='site.extra';"),
                         '0')
        # site.state is reached by every key without a feature (part B's row, 068).
        self.db.sql("BEGIN; UPDATE appointment_system.plug_actions SET features='{}' WHERE name='site.state'; ROLLBACK;")
        self.assertEqual(self.db.scalar("SELECT features FROM appointment_system.plug_actions WHERE name='site.state';"), '{}')

    def test_plug_effective_answers_as_python(self):
        from tools.checks.sql_target import literal
        cases = [[], ['bookings.see', 'bookings.change'], ['bookings.change'], ['unknown'], ['bookings.see', 'bookings.see'],
                 sorted(FEATURES), ['booking.change'], ['payments.see'], ['see_bookings', 'do_move']]
        cases += [[change] for change in PAIRS] + [[change, see] for change, see in PAIRS.items()]
        for grants in cases:
            with self.subTest(grants=grants):
                value = self.db.value('SELECT to_jsonb(appointment_system.plug_effective(' +
                                      literal('{' + ','.join('"' + name + '"' for name in grants) + '}') + '::text[]));')
                try:
                    expected = sorted(effective(grants))
                except PlugRefused:
                    expected = None
                self.assertEqual(value, expected)
        self.assertIsNone(self.db.value('SELECT to_jsonb(appointment_system.plug_effective(NULL));'))
        self.assertIsNone(self.db.value("SELECT to_jsonb(appointment_system.plug_effective(ARRAY[NULL]::text[]));"))


if __name__ == '__main__':
    unittest.main()
