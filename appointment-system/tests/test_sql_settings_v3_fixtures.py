"""S9: the Python parser and the database agree on one shared list of documents."""
import json
import os
import unittest
from copy import deepcopy
from pathlib import Path
from appointment_system.errors import Rejected
from appointment_system.serialization import decode
from appointment_system.settings import BusinessSettings,CONTROL_CHARACTER,DIRECT_NOTE_RULE,FORBIDDEN_IN_DIRECT_NOTE,MAP_ADDRESS
from tools.checks.sql_target import SQLTarget,literal
from .fixtures import business
from .settings_v3_cases import IN_PERSON,base,every_new_member

FOLDER=Path(__file__).parent/'fixtures'/'settings-v3'
MANIFEST=json.loads((FOLDER/'manifest.json').read_text())
ONE_SIDE={'invalid-s1-duplicate-key.json','invalid-s1-exponent-number.json','valid-s9-size-between-the-two-measures.json'}
ODD_VALUES=(None,True,False,0,1,-1,3,12,1.5,'','x',' x','x ','default',[],['x'],{},{'x':1})


def paths(value,trail=()):
    """Every place in a document, leaves and branches both."""
    yield trail
    if type(value) is dict:
        for name,item in value.items():yield from paths(item,(*trail,name))
    elif type(value) is list:
        for index,item in enumerate(value):yield from paths(item,(*trail,index))


def changed(document,trail,value=...):
    result=deepcopy(document)
    target=result
    for step in trail[:-1]:target=target[step]
    if value is ...:del target[trail[-1]]
    else:target[trail[-1]]=value
    return result


def python_accepts(document):
    try:BusinessSettings.parse(document)
    except Rejected:return False
    return True


@unittest.skipUnless(os.environ.get('BOOKING_SQL_TEST_TARGET'),'Owned isolated SQL target required.')
class SharedFixturesSQL(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.db=SQLTarget(os.environ['BOOKING_SQL_TEST_TARGET']);cls.db.check_owned()

    def validate(self,texts):
        """validate_business for many jsonb texts, a batch at a time."""
        answers=[]
        for start in range(0,len(texts),60):
            script=''.join('SELECT appointment_system.validate_business('+literal(text)+'::jsonb);\n' for text in texts[start:start+60])
            answers+=self.db.sql(script).stdout.split()
        self.assertEqual(len(answers),len(texts))
        return [answer=='t' for answer in answers]

    def test_every_file_gets_the_answer_the_manifest_declares_from_the_validator(self):
        cases=[case for case in MANIFEST['cases'] if case['sql_stage']=='validator']
        answers=self.validate([(FOLDER/case['file']).read_text() for case in cases])
        for case,answer in zip(cases,answers):
            with self.subTest(case['file']):self.assertEqual(answer,case['sql']=='accept')

    def test_text_that_cannot_become_jsonb_is_refused_at_the_cast_and_counts_as_a_refusal(self):
        cases=[case for case in MANIFEST['cases'] if case['sql_stage']=='cast']
        self.assertEqual(len(cases),2)
        for case in cases:
            with self.subTest(case['file']):
                result=self.db.sql('SELECT appointment_system.validate_business('+literal((FOLDER/case['file']).read_text())+'::jsonb);',check=False)
                self.assertNotEqual(result.returncode,0)
                self.assertEqual(case['sql'],'refuse')

    def test_the_two_sides_differ_only_on_the_cases_the_manifest_declares(self):
        different=set()
        for case in MANIFEST['cases']:
            try:BusinessSettings.parse(decode((FOLDER/case['file']).read_bytes()));python='accept'
            except Rejected:python='refuse'
            self.assertEqual(python,case['python'],case['file'])
            if python!=case['sql']:different.add(case['file'])
        self.assertEqual(different,ONE_SIDE)

    def test_the_realistic_largest_document_fits_as_the_database_measures_it(self):
        for name,under in (('valid-s9-largest-realistic.json',True),('valid-s9-size-between-the-two-measures.json',False),
                           ('invalid-s9-over-the-ceiling.json',False)):
            text=(FOLDER/name).read_text()
            case=next(case for case in MANIFEST['cases'] if case['file']==name)
            measured=int(self.db.scalar('SELECT octet_length(('+literal(text)+'::jsonb)::text);'))
            self.assertEqual(measured,case['jsonb_text_bytes'],name)
            self.assertEqual(measured<=MANIFEST['ceiling_bytes'],under,name)

    def test_any_one_change_to_a_valid_document_gets_the_same_answer_from_both_sides(self):
        # Chunk 04 (build map 11 section 3.1): also the document carrying every member 076 adds (three languages, both
        # payment routes, the website's account, one prefix for two people, the lookup rule, ages, the reminder).
        for document in (base(),base()|{'meeting':'in_person','location':IN_PERSON},every_new_member()):
            changes=[changed(document,trail) for trail in paths(document) if trail]
            changes+=[changed(document,trail,value) for trail in paths(document) if trail for value in ODD_VALUES]
            sql=self.validate([json.dumps(item,ensure_ascii=False) for item in changes])
            mismatches=[json.dumps(item,ensure_ascii=False)[:300] for item,answer in zip(changes,sql) if python_accepts(item)!=answer]
            self.assertEqual(mismatches,[])

    def test_both_sides_hold_one_direct_note_rule(self):
        self.assertEqual(self.db.scalar('SELECT appointment_system.direct_note_pattern();'),DIRECT_NOTE_RULE)

    def where(self,condition):
        """Code points to U+1FFFF, where a digit, letter or space could be, that meet a condition on `c`."""
        return self.db.value("SELECT coalesce(jsonb_agg(n ORDER BY n),'[]'::jsonb) FROM (SELECT generate_series(1,55295) n UNION ALL "
                             "SELECT generate_series(57344,131071)) points CROSS JOIN LATERAL (SELECT chr(n) c) one WHERE "+condition+";")

    def test_every_code_point_gets_one_answer_from_both_sides(self):
        points=[n for n in range(1,131072) if not 55296<=n<=57343]
        for name,sql,python in (
            ('edge space',"appointment_system.stripped_text('x'||c)<>'x'||c",lambda c:('x'+c).strip()!='x'+c),
            ('a digit',"'123456'||c ~ (SELECT appointment_system.direct_note_pattern())",lambda c:bool(FORBIDDEN_IN_DIRECT_NOTE.search('123456'+c))),
            ('between digits',"'123'||c||'4567' ~ (SELECT appointment_system.direct_note_pattern())",lambda c:bool(FORBIDDEN_IN_DIRECT_NOTE.search('123'+c+'4567'))),
            ('map character',"appointment_system.map_address_valid(to_jsonb('https://maps.example.test/a'||c||'b'))",
             lambda c:MAP_ADDRESS.fullmatch('https://maps.example.test/a'+c+'b') is not None and ('https://maps.example.test/a'+c+'b').strip()=='https://maps.example.test/a'+c+'b'),
            ('control character',"NOT appointment_system.no_control_characters(to_jsonb(c))",lambda c:CONTROL_CHARACTER.search(c) is not None)):
            with self.subTest(name):
                self.assertEqual(self.where(sql),[n for n in points if python(chr(n))])

    def test_anything_that_is_not_a_format_3_object_keeps_its_older_answer(self):
        self.assertEqual(self.validate(['[]','5','null','"3"','{}','{"version":3}','{"version":3.0}']),[False]*7)
        self.assertEqual(self.validate([json.dumps(business())]),[True])
