"""The restore helper's own connection: idle, committed per call, and only for the maintenance login.

A connection already inside a transaction is refused; the helper switches it to autocommit so each protected
operation commits before any outside step; every call (the first check included) first asks the database whether this
is the maintenance login of this installation and refuses when it is not; a call with no row returns None.
"""
import unittest
from contextlib import contextmanager
from psycopg.pq import TransactionStatus
from appointment_system.configuration import installation
from appointment_system.control_recovery import RecoveryDatabase
from appointment_system.service_control import ControlError
from .test_projection import state


class Result:
    def __init__(self,row):self.row=row
    def fetchone(self):return self.row


class Connection:
    """A scripted connection: `answers` maps a statement's start to the row it returns."""
    def __init__(self,*,busy=False,maintenance=True,current=None):
        self.info=type('Info',(),{'transaction_status':TransactionStatus.INTRANS if busy else TransactionStatus.IDLE})()
        self.autocommit=False;self.maintenance=maintenance;self.statements=[];self.transactions=0
        self.answers={'SELECT appointment_system.restore_current()':(current or state(False),),
                      'SELECT appointment_system.restore_claim_probe()':None}
    @contextmanager
    def transaction(self):
        self.transactions+=1;yield
    def execute(self,sql,args=()):
        self.statements.append((sql,args))
        if sql.startswith('SELECT appointment_system.validate_caller'):return Result((self.maintenance,))
        return Result(self.answers.get(sql,('answer',)))


class RestoreDatabase(unittest.TestCase):
    def test_a_busy_connection_is_refused_before_anything_is_sent(self):
        connection=Connection(busy=True)
        with self.assertRaisesRegex(ControlError,'restore_connection_busy'):RecoveryDatabase(connection)
        self.assertEqual((connection.statements,connection.autocommit),([],False))

    def test_only_the_maintenance_login_of_this_installation_is_accepted_at_the_start(self):
        connection=Connection(maintenance=False)
        with self.assertRaisesRegex(ControlError,'restore_maintenance_required'):RecoveryDatabase(connection)
        facts=installation()
        self.assertEqual(connection.statements[-1][1],(facts['installation_id'],facts['environment'],'maintenance'))
        self.assertNotIn('SELECT appointment_system.restore_current()',[sql for sql,_ in connection.statements])

    def test_every_call_checks_the_login_again_and_commits_on_its_own(self):
        connection=Connection();database=RecoveryDatabase(connection)
        self.assertTrue(connection.autocommit)
        self.assertIsNone(database.claim_probe())
        self.assertEqual(database.saved('operation-1'),'answer')
        self.assertEqual([sql for sql,_ in connection.statements[-4:]],["SET LOCAL statement_timeout='3s'","SET LOCAL lock_timeout='2s'",
            'SELECT appointment_system.validate_caller(%s,%s,%s,1)','SELECT appointment_system.restore_saved(%s)'])
        self.assertEqual(connection.transactions,3)
        connection.maintenance=False
        with self.assertRaisesRegex(ControlError,'restore_maintenance_required'):database.current()
        self.assertNotEqual(connection.statements[-1][0],'SELECT appointment_system.restore_current()')


if __name__=='__main__':
    unittest.main()
