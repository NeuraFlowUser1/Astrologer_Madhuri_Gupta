"""P4 N2's SQL half (chunk 03, lane T2): the website's read and the code's recorded answers never carry a code, a grant,
a sealed message, a template id, a message's words or her seller facts, on a real database. All invented.

Everything secret the database holds after a started code, a verified code, a queued message and a loaded pack is
gathered from the database itself, then searched for in the read (`public_read_document`, and its stored state) and in
every answer the code's three entries gave. Her seller facts (editor pass 03, section 2 item 7) are given distinct
values first, found in the saved settings, and searched for too, with the key `seller` itself. `test_owed_p4b_no_secrets`
is the Python half (logs, answers, `repr`).
"""
import json

from . import owed_message_pack
from . import test_sql_owed_phone_code as phone_code

# Asha's seller facts, distinct from anything else the fixture holds (`seller_valid`: a GSTIN, up to four capitals).
SELLER = {'legal_name': {'en': 'Asha Sharma Advisory Services', 'hi': 'आशा शर्मा सलाह सेवाएँ'},
          'address': {'en': '14 Synthetic Lane, Example Nagar, Pune 411001', 'hi': '14 सिंथेटिक लेन, उदाहरण नगर, पुणे 411001'},
          'phone': '+919800000001', 'email': 'asha@example.test', 'gstin': '27AAPFU0939F1ZV', 'receipt_prefix': 'QZXK'}


class ReadSecrets(phone_code.PhoneCodeFixture):
    def secrets(self):
        values = self.db.value(
            "SELECT jsonb_build_object("
            "'codes',(SELECT coalesce(jsonb_agg(x),'[]') FROM (SELECT code_digest x FROM appointment_system.phone_code_challenges "
            "UNION ALL SELECT grant_digest FROM appointment_system.phone_code_challenges WHERE grant_digest IS NOT NULL "
            "UNION ALL SELECT digest FROM appointment_system.phone_code_grants) s),"
            "'sealed',(SELECT coalesce(jsonb_agg(values_ciphertext),'[]') FROM appointment_system.message_jobs WHERE values_ciphertext IS NOT NULL),"
            "'templates',(SELECT coalesce(jsonb_agg(DISTINCT k),'[]') FROM appointment_system.message_jobs, unnest(template_keys) k));")
        pack = owed_message_pack.build()
        words = {entry['text'] for entry in pack['templates'].values() if isinstance(entry.get('text'), str) and len(entry['text']) >= 20}
        sellers = self.db.value("SELECT coalesce(jsonb_agg(DISTINCT s),'[]') FROM appointment_system.booking_policies p,"
                                "jsonb_path_query(to_jsonb(p),'strict $.**.seller') s")
        self.assertIn(SELLER, sellers)
        found = {'codes': set(values['codes']), 'sealed': set(values['sealed']), 'templates': set(values['templates']) | set(pack['templates']),
                 'words': words,
                 'seller': {'"seller"', SELLER['gstin'], SELLER['receipt_prefix'], *SELLER['legal_name'].values(), *SELLER['address'].values()}}
        for kind in ('codes', 'sealed', 'templates'):
            self.assertTrue(found[kind], kind)
        return found

    def assert_clean(self, answer, secrets, label):
        text = json.dumps(answer, ensure_ascii=False)
        for kind, needles in secrets.items():
            leaked = sorted(needle for needle in needles if needle in text)
            self.assertEqual(leaked, [], label + ': ' + kind)

    def test_neither_the_read_nor_a_code_answer_carries_a_secret(self):
        for provider in self.document['providers']:
            if provider['id'] == 'asha':
                provider['seller'] = SELLER
        self.use(self.document)
        answers = []
        context = self.context()
        started = self.start(context)
        answers.append(started)
        grant = phone_code.hexed('synthetic-grant')
        answers.append(self.check(context, started['challenge'], grant=grant))
        answers.append(self.start(self.context(), phone_code.OTHER))
        self.queue(values='v' * 120)
        secrets = self.secrets()
        self.assertIn(grant, secrets['codes'])
        self.assertIn(phone_code.CODE, secrets['codes'])
        # The control: every seller needle is found in the saved settings, so the same search would find it in the read.
        policies = json.dumps(self.db.value('SELECT jsonb_agg(to_jsonb(p)) FROM appointment_system.booking_policies p;'), ensure_ascii=False)
        self.assertEqual(sorted(needle for needle in secrets['seller'] if needle not in policies), [])
        for number, answer in enumerate(answers):
            self.assert_clean(answer, secrets, 'answer ' + str(number))
        read = self.db.value('SELECT appointment_system.public_read_document();')
        self.assertIn('asha', json.dumps(read))
        self.assert_clean(read, secrets, 'the read')
        self.assert_clean(self.db.value('SELECT to_jsonb(s) FROM appointment_system.public_read_state s;'), secrets, 'the stored read')
