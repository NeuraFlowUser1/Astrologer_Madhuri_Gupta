"""`register-logins`: only provider-made logins, never one registered for something else, and only what the database accepts.

Inside the owner transaction (the owner login of the declared migration target, else `setup_owner_required`) every
declared login is checked before any is registered: a login that cannot sign in is `setup_database_login_missing`; a
login already registered for another purpose, installation or environment, or switched off, needs the team's review
(`setup_database_login_requires_review`) and nothing is registered; a login the database refuses to register is
`setup_database_login_rejected`. A repeat over logins registered as declared registers them again unchanged and
changes no password.
"""
from contextlib import nullcontext
import unittest
from types import SimpleNamespace
from unittest.mock import Mock
from tools import setup
from appointment_system.settings import Installation
from .fixtures import installation

PURPOSES=['web','staff','worker','company','backup','maintenance','journal']


class Logins:
    def __init__(self,profile,*,owner=True,can_login=True,previous=None,accepted=True):
        self.profile,self.owner,self.can_login,self.previous,self.accepted=profile,owner,can_login,previous or {},accepted
        self.connection=Mock(autocommit=True);self.connection.transaction.return_value=nullcontext()
        self.connection.execute.side_effect=self.execute;self.provisioned=[]

    def execute(self,query,values=None):
        target=self.profile.document['database_targets']['migration']
        if 'current_database()' in query:
            return SimpleNamespace(fetchone=lambda:(target['database'],target['role'] if self.owner else 'someone_else',True))
        if 'SELECT specification' in query:return SimpleNamespace(fetchone=lambda:(self.profile.document,))
        if 'rolcanlogin' in query:return SimpleNamespace(fetchone=lambda:(self.can_login,))
        if 'caller_logins' in query:
            role=values[0];purpose=next(name for name in PURPOSES if self.profile.document['database_targets'][name]['role']==role)
            return SimpleNamespace(fetchone=lambda:self.previous.get(purpose))
        if 'provision_login' in query:
            self.provisioned.append(values);return SimpleNamespace(fetchone=lambda:(self.accepted,))
        return SimpleNamespace(fetchone=lambda:(None,))


class RegisterLogins(unittest.TestCase):
    def setUp(self):
        facts=installation();facts['database_targets']['migration']=dict(facts['database_targets']['web'],role='synthetic_owner',pooling=False)
        self.profile=Installation.parse(facts)
        self.expected={purpose:(purpose,self.profile.installation_id,facts['environment'],1,True) for purpose in PURPOSES}

    def refused(self,code,logins):
        with self.assertRaises(setup.SetupError) as caught:setup.register(logins.connection,self.profile)
        self.assertEqual(str(caught.exception),code)

    def test_a_repeat_registers_the_declared_logins_unchanged(self):
        logins=Logins(self.profile,previous={'web':self.expected['web'],'worker':self.expected['worker']})
        self.assertEqual(setup.register(logins.connection,self.profile),
                         {'status':'registered','purposes':PURPOSES,'passwords_changed':False})
        roles={purpose:self.profile.document['database_targets'][purpose]['role'] for purpose in PURPOSES}
        self.assertEqual(logins.provisioned,[(roles[purpose],purpose) for purpose in PURPOSES])

    def test_only_the_owner_of_the_declared_target_may_register(self):
        logins=Logins(self.profile,owner=False);self.refused('setup_owner_required',logins);self.assertEqual(logins.provisioned,[])

    def test_a_login_that_cannot_sign_in_is_missing(self):
        logins=Logins(self.profile,can_login=False);self.refused('setup_database_login_missing',logins);self.assertEqual(logins.provisioned,[])

    def test_a_login_registered_otherwise_needs_review_and_nothing_is_registered(self):
        for position,change in ((0,'company'),(1,'00000000-0000-4000-8000-000000000001'),(2,'production'),(3,2),(4,False)):
            with self.subTest(change=change):
                saved=list(self.expected['journal']);saved[position]=change
                logins=Logins(self.profile,previous={'web':self.expected['web'],'journal':tuple(saved)})
                self.refused('setup_database_login_requires_review',logins);self.assertEqual(logins.provisioned,[])

    def test_a_login_the_database_refuses_to_register_stops_the_step(self):
        for answer in (False,None):
            with self.subTest(answer=answer):
                logins=Logins(self.profile,accepted=answer);self.refused('setup_database_login_rejected',logins)
                self.assertEqual(len(logins.provisioned),1)


if __name__=='__main__':
    unittest.main()
