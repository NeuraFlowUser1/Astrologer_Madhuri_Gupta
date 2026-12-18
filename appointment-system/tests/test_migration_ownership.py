"""The one-owner check over 065-068 (build map 09 section 11 [CR-S6]; gains contract `docs/format-3-gains.md` sections
12 and 13), read from the migration files, and the `prosrc` check on a database migrated to the last file.

1. No function is created in two of 065-068, except the two hooks 065 creates and 067 re-makes once
   (`settings_catalogue_valid`, `public_catalogue_members`); the three final hooks are 065's alone.
2. Every function a 065-068 file re-makes whose running definition came from 061-064 is listed in gains section 12, in
   a row whose owner names that file.
3. 063's in-place edits of this chunk never touch a function 065-068 re-make: each such function's text in 063 is the
   text 063 had before this chunk (`BEFORE_063`, the sha256 of each statement at the chunk's base), or, for the three
   functions 068 re-makes for the security review from 063's text as lane D left it, that text (`AFTER_063`).
4. With `BOOKING_SQL_TEST_TARGET` (an owned target migrated to the last file): no function body names an object
   061-068 dropped, or calls a schema function that does not exist (`migration_checks.prosrc_findings`).

Extended to chunk 03's files, 069-075 (build map 10 sections 11 and 15 row T1-3, and T2's 075 from editor pass 03 F-2;
plan chunk 03 sections 0 and 12):

5. 001-068 are never edited (RD-34, RD-68): their texts are exactly those chunk 02 left (`SEALED_001_068`, one sha256
   over each file's number and sha256, at abs-2.0 1dbc250).
6. No function is created or re-made in two of 069-075, nor twice in one; each file makes exactly the functions its
   lane owns (`CHUNK_03`, build map 10 section 11 made exact), and 073 creates none.
7. Every function a 069-075 file re-makes from 001-068 is re-made from its running definition: the comments between
   the file's statement before it and its own name the last of 001-068 that made it.

Extended to chunk 04's files, 076-082 (build map 11 sections 0, 8 and 12.3; lane rules rule 2):

8. 001-075 are never edited (RD-34, RD-68): their texts are exactly those chunk 03 left (`SEALED_001_075`, at the chunk's
   start commit 7546858); from session 07, 069 on may change in their top-level comments only (RD-73), so they are
   compared without them.
9. No function is created or re-made in two of 076-082, nor twice in one; each file makes exactly the functions its lane
   owns (`CHUNK_04`, from the lanes' notes and the requests of build map 11 section 13), extended by the main agent as
   each file lands.
10. Every function a 076-082 file re-makes from 001-075 names the last of 001-075 that made it in the comments before it
   (`REMADE_04`: how many each file re-makes).

Extended to the room's session 06 (plan `chunk-06-room-screens.md` section 17, Q3 (d); RD-121), 083:

11. 001-082 are never edited: their texts are exactly those chunk 04 left (`SEALED_001_082`, at abs-2.0 9f8e0983), 069 on
   compared without their top-level comments (RD-73).
12. 083 makes exactly `plug_profile_filled`, re-made once from its running definition (070), which the comments before
   it name.

Extended to session 07's fixes (plan `chunk-07-check-and-seal.md` sections 6.5 and 7; RD-143), 084:

13. 001-083 are never edited: their texts are exactly those session 06 left (`SEALED_001_083`, at abs-2.0 b6d406e8), 069
   on compared without their top-level comments (RD-73).
14. 084 makes exactly `address_origin_valid`, re-made once from its running definition (082), which the comments before
   it name, and drops nothing.
"""
import hashlib
import os
from pathlib import Path
import re
import unittest

from .migration_checks import COMMENT, created, dropped, functions, path, prosrc_findings, strip_comments

GAINS = Path(__file__).resolve().parents[1] / 'docs' / 'format-3-gains.md'
NEW = ('065', '066', '067', '068')
EARLIER = ('061', '062', '063', '064')
HOOKS = {'settings_catalogue_valid': ('065', '067'), 'public_catalogue_members': ('065', '067')}
# Chunk 04 (078, RD-89; request P-4): `direct_open_limit` left the final hooks: 078 drops it (DROPPED_04 below).
FINAL_HOOKS = ('provider_calendar_resource', 'calendar_provider')
# The text 063 had at the chunk's base (abs-2.0 925fe33) of each 063 function 065-068 re-make, as sha256 of the whole
# statement: D's in-place edits must leave these unchanged.
BEFORE_063 = {
    'plug_providers': 'd9af8654b794c7c8a39e3ec8f70462f49d80b7729630d40538f608a44d7ec538',
    'resource_connection_status': '58b725955d0bbcc8c8876b0a4b412072578ce1c7cd5ae3b615a391014f0bb47b',
    'plug_settings_projection': '21f8224e5c4a0fd489bdef9cb7764f97406d5ede8d47016bc82c7ae4e51eef78',
    'plug_settings_merge': 'c28b655e1c6968555b90274ef9a18550fc806e1bcf13168dd20b7515300f3ed4',
}
# Chunk 02's security review L1 and L4 and its re-check's N2 (the main agent's rulings, 3 December 2026): 068 re-makes
# these from 063's text as lane D left it (abs-2.0 d579986), so that text is pinned instead: a later edit of 063 cannot
# slip under 068.
AFTER_063 = {
    'staff_appointment_answer': 'a8d4bb2a24f3921dbdd04bec1eec95972ae3ae83938a5e7d3e7817c745e90e24',
    'entry_studio_appointment_cancel': 'e9a65aab35c9fb8a7f75a01c86181a8292d63d026320766f7293a7d764dd5b9c',
    'studio_calendar_close_resource': '7d796866f5d514e5c629f5a341cae1d80859b4f10dda93e4022432aa015bc286',
}


# Chunk 03 (build map 10 section 11, with T1's 074 from row T1-3 and T2's 075 from editor pass 03 F-2): the functions
# each file creates, new or re-made.
CHUNK_03 = {
    '069': {'booking_facts_guard', 'entry_public_policy_v3', 'initialize_provider_profiles', 'json_compact_bytes',
            'operator_number_open_bookings', 'public_read_largest_bytes', 'public_read_size', 'public_read_size_guard'},
    # S-7 (security review 03): 070 re-makes staff_booking_facts from 063; F-1 (editor pass 03): studio_site_state from 068.
    '070': {'entry_studio_booking_lookup', 'entry_studio_support_change', 'plug_attempt_lease', 'plug_booking_search',
            'plug_open', 'plug_profile_filled', 'resource_parent', 'save_provider_profile_body', 'staff_booking_facts',
            'staff_own_profile', 'staff_own_profile_save', 'staff_resource_connect_link', 'studio_booking_lookup',
            'studio_site_state', 'studio_support_change'},
    '071': {'entry_studio_appointment_cancel', 'entry_studio_appointment_reschedule', 'staff_appointment_answer',
            'studio_appointment_cancel', 'studio_move_times'},
    '072': {'available_times', 'company_save_settings_body', 'configure_installation', 'configure_resource_calendars',
            'entry_studio_calendar_list', 'entry_verify_enquiry', 'public_policy', 'reserve_configured_checkout',
            'resource_schedule_starts', 'staff_actor', 'studio_calendar_close_resource'},
    '073': set(),
    '074': {'entry_control_publication_schedule'},
    '075': {'entry_begin_contact_send', 'entry_claim_enquiry_delivery'},
}
# sha256 over the lines '<number> <sha256 of the file>' of 001-068, as chunk 02 sealed them (abs-2.0 1dbc250).
SEALED_001_068 = 'e92fb87f9d087091f315be443a830d237e0e43fe44a35b37fbf4750ca71ca7c5'
# Chunk 04 (build map 11 section 12.3): the functions each file creates, new or re-made, as each file lands in `R/`.
CHUNK_04 = {
    # Lane S (notes-s.md "Functions"): four new helpers, nine re-made (S-1 booking_facts_guard 069, S-2
    # control_restore_barrier 064).
    '076': {'booking_facts_guard', 'configure_message_pack', 'control_restore_barrier', 'interest_payload_valid',
            'is_email_job', 'payment_holder', 'phone_code_effective', 'settings_catalogue_valid', 'settings_languages_valid',
            'settings_provider_valid', 'settings_providers_valid', 'sms_code_ready', 'validate_business_v3'},
    # Lane R (request R-4): ten new, six re-made (042, 065 x4, 069; refresh_public_read by R-1); drops
    # public_read_cancellation(jsonb,jsonb).
    '077': {'booking_promise_route', 'public_read_away', 'public_read_body', 'public_read_closed', 'public_read_closure_entries',
            'public_read_closure_entry', 'public_read_instant', 'public_read_largest_bytes', 'public_read_promise',
            'public_read_promise_route', 'public_read_provider', 'public_read_provider_ready', 'public_read_route_cancellation',
            'public_read_route_choices', 'public_read_routes', 'refresh_public_read'},
    # Lane P (request P-4): twelve re-made (049 x8, 052, 065, 066, 070); drops direct_open_limit(jsonb) (065).
    '078': {'api_active_provider_payment_accounts', 'api_claim_provider_payment_check', 'approve_sheet_projection',
            'configure_provider_payment_account_body', 'entry_finish_provider_payment_check', 'entry_note_provider_payment_problem',
            'entry_reserve_checkout_v3', 'entry_studio_support_change', 'expire_provider_unattempted_holds',
            'provider_payment_account_state', 'provider_payment_route_online', 'retire_provider_payment_account'},
    # Lane K (requests K-7, K-8): nine re-made (053, 054 x4, 055 x2, 056, 064 by K-1; phone_code_refusal by K-8), six new
    # routes and four owner-only helpers (booking_lookup_pin and booking_lookup_refusal: security review 04 H1, M1).
    '079': {'api_booking_link', 'api_booking_lookup_check', 'api_booking_lookup_key', 'api_booking_lookup_list',
            'api_booking_lookup_resend', 'api_booking_lookup_start', 'api_phone_code_check', 'api_phone_code_resend',
            'api_phone_code_start', 'booking_details', 'booking_lookup_channel', 'booking_lookup_email', 'booking_lookup_pin',
            'booking_lookup_refusal', 'entry_claim_message_job', 'phone_code_refusal', 'privacy_erase_consultation',
            'privacy_strip_booking', 'queue_phone_code_sms'},
    # Lane M (request M-6): ten re-made (053 x7, 063, 065 x2; hold_format3_confirmation by M-2), five new
    # (refuse_pack_link_outside_fragment: the trigger message_packs_private_link, security review L2).
    '080': {'entry_claim_email_delivery', 'format3_messages_booking', 'hold_format3_confirmation', 'message_booking_facts',
            'message_booking_snapshot', 'message_email_payload', 'message_state', 'plug_messages_pack', 'plug_messages_record',
            'plug_messages_state', 'queue_format3_booking', 'queue_message_row', 'queue_message_row_at',
            'refuse_pack_link_outside_fragment', 'release_format3_messages'},
    # Lane G (request G-3): eight re-made (063 x2, 067 x3, 070 x2, 072); studio_calendar_close_resource dropped in its
    # eight-argument form and made again with a ninth `p_public jsonb DEFAULT NULL`.
    '081': {'entry_studio_calendar_reopen', 'plug_calendar_item', 'plug_settings_merge', 'plug_settings_projection',
            'plug_settings_sections', 'staff_booking_facts', 'studio_calendar_close_resource', 'studio_site_state'},
    # Lane H, D3 (request D3-2): both new, nothing re-made; address_origin_valid is an owner-only helper (no grant).
    '082': {'operator_change_address', 'address_origin_valid'},
}
REMADE_04 = {'076': 9, '077': 6, '078': 12, '079': 9, '080': 10, '081': 8, '082': 0}
# The columns a chunk 04 file adds, where the map names them exactly (079: request K-8, security review 04 H1/M1).
COLUMNS_04 = {'079': {('phone_code_challenges', 'destination_digest'), ('phone_code_actions', 'purpose')}}
ALTER = re.compile(r'ALTER\s+TABLE\s+appointment_system\.(\w+)([^;]*);', re.IGNORECASE)
ADD_COLUMN = re.compile(r'ADD\s+COLUMN\s+(?:IF\s+NOT\s+EXISTS\s+)?(\w+)', re.IGNORECASE)
# What each chunk 04 file drops (the lanes' notes): nothing else.
DROPPED_04 = {'076': set(), '077': {'public_read_cancellation'}, '078': {'direct_open_limit'}, '079': set(), '080': set(), '081': {'studio_calendar_close_resource'}, '082': set()}
# sha256 over the lines `sealed_line` gives for 001-075, as chunk 03 left them (chunk 04's start commit 7546858; the
# digest of the whole files was 2ac264d7…; RD-73, session 07: 069 on are compared without their top-level comments).
SEALED_001_075 = '97d80191d923afe4654b237461e641a2f678b3aa585fe9b101626d5429c8c957'
SOURCE = re.compile(r'\b(0\d\d)\b')
# Chunk 04's files may name a source by its number or by its file name (078: "(049_format_3_provider_payments.sql)").
SOURCE_04 = re.compile(r'(?<![0-9A-Za-z_])(0\d\d)(?![0-9A-Za-z])')


def section_12():
    """Gains section 12's table rows: (the row's first two cells, its owner cell)."""
    text = GAINS.read_text()
    start = text.index('## 12.')
    rows = []
    for line in text[start:text.index('## 13.', start)].splitlines():
        cells = [cell.strip() for cell in line.strip().strip('|').split('|')]
        if line.startswith('|') and len(cells) >= 3 and not set(cells[0]) <= set('- '):
            rows.append((' '.join(cells[:-1]), cells[-1]))
    return rows


def digest(statement):
    return hashlib.sha256(statement.encode('utf-8')).hexdigest()


def sealed_line(number):
    """'<number> <sha256>\\n': 001-068 by their bytes (never edited, RD-34, RD-68); 069 on by their text without its
    top-level comments, the only part of them session 07's scrub may change (RD-73; `strip_comments`)."""
    body = path('%03d' % number).read_bytes()
    if number > 68:
        body = strip_comments(body.decode('utf-8')).encode('utf-8')
    return '%03d %s\n' % (number, hashlib.sha256(body).hexdigest())


class OneOwner(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.new = {number: created(number) for number in NEW}
        cls.earlier = {number: created(number) for number in EARLIER}
        older = {}
        for number in ['%03d' % n for n in range(1, 61)]:
            for name in functions(path(number).read_text()):
                older[name] = number
        for number in EARLIER:
            for name in cls.earlier[number]:
                older[name] = number
        cls.source = older

    def test_no_function_is_created_in_two_of_065_to_068_but_the_hooks(self):
        files = {}
        for number, made in self.new.items():
            for name in made:
                files.setdefault(name, []).append(number)
        twice = {name: tuple(numbers) for name, numbers in files.items() if len(numbers) > 1}
        self.assertEqual(twice, HOOKS)
        for name in FINAL_HOOKS:
            self.assertEqual(files.get(name), ['065'], name)
        for name in HOOKS:
            self.assertNotIn(name, self.source, name + ' is a hook 065 creates')

    def test_each_file_makes_a_function_once(self):
        for number, made in list(self.new.items()) + list(self.earlier.items()):
            for name, statements in made.items():
                with self.subTest(file=number, function=name):
                    # Two statements of one name in one file are two signatures (an overload), never a re-make.
                    signatures = [re.search(r'\(([^)]*)\)', s).group(1) for s in statements]
                    self.assertEqual(len(signatures), len(set(signatures)))

    def test_every_re_made_061_to_064_function_is_listed_with_its_owner(self):
        rows = section_12()
        for number, made in self.new.items():
            for name in made:
                if self.source.get(name) not in EARLIER:
                    continue
                with self.subTest(file=number, function=name, source=self.source[name]):
                    owners = [owner for listed, owner in rows if re.search(r'`' + name + r'[`(]', listed)]
                    self.assertTrue(owners, name + ' (from ' + self.source[name] + ') is not in gains section 12')
                    self.assertTrue(any(number in owner for owner in owners), (name, owners))

    def test_063_s_edits_never_touch_a_function_065_to_068_re_make(self):
        remade = {name for made in self.new.values() for name in made}
        in_063 = self.earlier['063']
        self.assertEqual(sorted(remade & set(in_063)), sorted(BEFORE_063 | AFTER_063))
        for name, before in (BEFORE_063 | AFTER_063).items():
            self.assertEqual([digest(s) for s in in_063[name]], [before], name)
        for name in AFTER_063:
            self.assertEqual(sorted(number for number, made in self.new.items() if name in made), ['068'], name)


class OneOwnerChunk03(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.made = {number: created(number) for number in CHUNK_03}
        cls.last = {}
        for number in ['%03d' % n for n in range(1, 69)]:
            for name in functions(path(number).read_text()):
                cls.last[name] = number

    def test_001_to_068_are_as_chunk_02_sealed_them(self):
        lines = ''.join('%03d %s\n' % (n, hashlib.sha256(path('%03d' % n).read_bytes()).hexdigest()) for n in range(1, 69))
        self.assertEqual(digest(lines), SEALED_001_068)

    def test_the_files_069_to_075_are_chunk_03_s(self):
        # Chunk 04 (build map 11 section 12.3): files after 075 are chunk 04's, checked by OneOwnerChunk04.
        later = sorted(p.name[:3] for p in path('068').parent.glob('[0-9][0-9][0-9]_*.sql') if '068' < p.name[:3] < '076')
        self.assertEqual(later, sorted(CHUNK_03))

    def test_each_file_makes_exactly_its_lane_s_functions_each_once_and_no_two_make_one(self):
        files = {}
        for number, made in self.made.items():
            self.assertEqual(set(made), CHUNK_03[number], number)
            for name, statements in made.items():
                self.assertEqual(len(statements), 1, (number, name))
                files.setdefault(name, []).append(number)
        self.assertEqual({name: numbers for name, numbers in files.items() if len(numbers) > 1}, {})

    def test_every_re_make_names_the_definition_it_was_made_from(self):
        remade = 0
        for number, made in self.made.items():
            text = path(number).read_text()
            spans = sorted((text.index(statements[0]), name, len(statements[0])) for name, statements in made.items())
            before = 0
            for start, name, length in spans:
                comments = ' '.join(COMMENT.findall(text[before:start]))
                before = start + length
                if name not in self.last:
                    continue
                remade += 1
                with self.subTest(file=number, function=name, source=self.last[name]):
                    self.assertIn(self.last[name], set(SOURCE.findall(comments)))
        # S-7 (security review 03): 070 re-makes staff_booking_facts from 063; F-1 (editor pass 03): studio_site_state
        # from 068.
        self.assertEqual(remade, 33)


class OneOwnerChunk04(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.made = {number: created(number) for number in CHUNK_04}
        cls.last = {}
        for number in ['%03d' % n for n in range(1, 76)]:
            for name in functions(path(number).read_text()):
                cls.last[name] = number

    def test_001_to_075_are_as_chunk_03_left_them(self):
        self.assertEqual(digest(''.join(sealed_line(n) for n in range(1, 76))), SEALED_001_075)

    def test_the_files_after_075_are_chunk_04_s(self):
        # Session 06 (RD-121): files after 082 are checked by OneOwnerSession06.
        later = sorted(p.name[:3] for p in path('075').parent.glob('[0-9][0-9][0-9]_*.sql') if '075' < p.name[:3] < '083')
        self.assertEqual(later, sorted(CHUNK_04))

    def test_each_file_makes_exactly_its_lane_s_functions_each_once_and_no_two_make_one(self):
        files = {}
        for number, made in self.made.items():
            self.assertEqual(set(made), CHUNK_04[number], number)
            for name, statements in made.items():
                self.assertEqual(len(statements), 1, (number, name))
                files.setdefault(name, []).append(number)
        self.assertEqual({name: numbers for name, numbers in files.items() if len(numbers) > 1}, {})

    def test_every_re_make_names_the_definition_it_was_made_from(self):
        remade = {}
        for number, made in self.made.items():
            text = path(number).read_text()
            spans = sorted((text.index(statements[0]), name, len(statements[0])) for name, statements in made.items())
            before = 0
            remade[number] = 0
            for start, name, length in spans:
                comments = ' '.join(COMMENT.findall(text[before:start]))
                before = start + length
                if name not in self.last:
                    continue
                remade[number] += 1
                with self.subTest(file=number, function=name, source=self.last[name]):
                    self.assertIn(self.last[name], set(SOURCE_04.findall(comments)))
        self.assertEqual(remade, REMADE_04)

    def test_the_named_files_add_exactly_their_columns(self):
        for number, expected in COLUMNS_04.items():
            text = COMMENT.sub('', path(number).read_text())
            added = {(table, column) for table, body in ALTER.findall(text) for column in ADD_COLUMN.findall(body)}
            self.assertEqual(added, expected, number)

    def test_each_file_drops_only_what_its_lane_names(self):
        self.assertEqual({number: dropped([number]) for number in CHUNK_04}, DROPPED_04)
        # A dropped hook is never made again by a later file.
        for number, names in DROPPED_04.items():
            for later in (n for n in CHUNK_04 if n > number):
                self.assertFalse(names & set(self.made[later]), (number, later))


# The room's session 06 (RD-121): the functions each file creates, new or re-made, and how many it re-makes.
SESSION_06 = {'083': {'plug_profile_filled'}}
REMADE_06 = {'083': 1}
# sha256 over the lines `sealed_line` gives for 001-082, as chunk 04 left them (abs-2.0 9f8e0983; the digest of the
# whole files was 3ea63bf9…; RD-73, session 07: 069 on are compared without their top-level comments).
SEALED_001_082 = 'eb6a47292d3b5c5358fcf51ad66b046c9a4f90eef9e07548e20d6faededd5f69'


class OneOwnerSession06(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.made = {number: created(number) for number in SESSION_06}
        cls.last = {}
        for number in ['%03d' % n for n in range(1, 83)]:
            for name in functions(path(number).read_text()):
                cls.last[name] = number

    def test_001_to_082_are_as_chunk_04_left_them(self):
        self.assertEqual(digest(''.join(sealed_line(n) for n in range(1, 83))), SEALED_001_082)

    def test_the_files_after_082_are_session_06_s(self):
        # Session 07: files after 083 are checked by OneOwnerSession07.
        later = sorted(p.name[:3] for p in path('082').parent.glob('[0-9][0-9][0-9]_*.sql') if '082' < p.name[:3] < '084')
        self.assertEqual(later, sorted(SESSION_06))

    def test_each_file_makes_exactly_its_functions_once_each_re_made_from_its_running_definition(self):
        remade = {}
        for number, made in self.made.items():
            self.assertEqual(set(made), SESSION_06[number], number)
            text = path(number).read_text()
            remade[number] = 0
            before = 0
            for start, name, length in sorted((text.index(s[0]), name, len(s[0])) for name, s in made.items()):
                self.assertEqual(len(made[name]), 1, (number, name))
                comments = ' '.join(COMMENT.findall(text[before:start]))
                before = start + length
                if name in self.last:
                    remade[number] += 1
                    self.assertIn(self.last[name], set(SOURCE_04.findall(comments)), (number, name))
        self.assertEqual(remade, REMADE_06)
        self.assertEqual(self.last['plug_profile_filled'], '070')
        self.assertEqual(dropped(list(SESSION_06)), set())


# Session 07's fixes (RD-143): the functions each file re-makes, and how many.
SESSION_07 = {'084': {'address_origin_valid'}}
REMADE_07 = {'084': 1}
# sha256 over the lines `sealed_line` gives for 001-083, as session 06 left them (abs-2.0 b6d406e8; 069 on without their
# top-level comments, RD-73).
SEALED_001_083 = 'd7b0ed37c3e311afd93681ba55a193d53fd3363e43b041f9ac710f18f80bb842'


class OneOwnerSession07(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.made = {number: created(number) for number in SESSION_07}
        cls.last = {}
        for number in ['%03d' % n for n in range(1, 84)]:
            for name in functions(path(number).read_text()):
                cls.last[name] = number

    def test_001_to_083_are_as_session_06_left_them(self):
        self.assertEqual(digest(''.join(sealed_line(n) for n in range(1, 84))), SEALED_001_083)

    def test_the_files_after_083_are_session_07_s(self):
        later = sorted(p.name[:3] for p in path('083').parent.glob('[0-9][0-9][0-9]_*.sql') if p.name[:3] > '083')
        self.assertEqual(later, sorted(SESSION_07))

    def test_each_file_re_makes_exactly_its_functions_once_from_their_running_definitions(self):
        remade = {}
        for number, made in self.made.items():
            self.assertEqual(set(made), SESSION_07[number], number)
            text = path(number).read_text()
            remade[number] = 0
            before = 0
            for start, name, length in sorted((text.index(s[0]), name, len(s[0])) for name, s in made.items()):
                self.assertEqual(len(made[name]), 1, (number, name))
                comments = ' '.join(COMMENT.findall(text[before:start]))
                before = start + length
                if name in self.last:
                    remade[number] += 1
                    self.assertIn(self.last[name], set(SOURCE_04.findall(comments)), (number, name))
        self.assertEqual(remade, REMADE_07)
        self.assertEqual(self.last['address_origin_valid'], '082')
        self.assertEqual(dropped(list(SESSION_07)), set())


@unittest.skipUnless(os.environ.get('BOOKING_SQL_TEST_TARGET'), 'Owned isolated SQL target required.')
class Prosrc(unittest.TestCase):
    def test_no_body_names_a_dropped_object_or_a_missing_function(self):
        from tools.checks.sql_target import SQLTarget
        target = SQLTarget(os.environ['BOOKING_SQL_TEST_TARGET'])
        target.check_owned()
        target.migrate()
        self.assertEqual(prosrc_findings(target.value), [])


if __name__ == '__main__':
    unittest.main()
