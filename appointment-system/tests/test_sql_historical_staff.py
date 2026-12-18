"""Import actual translated old support records and exercise current SQL/HTTP."""
from dataclasses import replace
from datetime import datetime,timedelta,timezone
from uuid import UUID,uuid4
import psycopg
from fastapi.testclient import TestClient
from appointment_system.application import create_application
from appointment_system.configuration import installation
from psycopg.types.json import Jsonb
from . import test_sql_receipt_recovery as receipt_tests
from .test_sql_staff import CLIENT,ORIGIN


class HistoricalStaffSQL(receipt_tests.ReceiptRecoveryFixture):
 def imported(self,*,attempts=0,expired=False):
  # Chunk 03 (MR-13): the hand-over tools left 2.0. The rows they imported from a pre-1.0 support history are written
  # as they wrote them (`tools/conversion/support.py`, `recovery.py` and `handover.py` `insert` at 1dbc250): the
  # operation and its history unchanged, the recovery code reduced to its retained facts (no code digest, no
  # redemption, no contacts), each row through `jsonb_populate_record` as the database owner.
  booking=self.confirmed();now=datetime.now(timezone.utc);operation=str(uuid4())
  created=(now-timedelta(minutes=2)).isoformat()
  expires=(now+timedelta(minutes=-1 if expired else 10)).isoformat()
  row={'operation_id':operation,'booking_id':booking['booking'],'action':'contact_correction','actor':'client:123456789',
   'body_hash':'a'*64,'previous_revision':1,'revision':2,'created_at':created,
   'result':{'code':'support_saved','operation_id':operation,'revision':2,'booking_id':booking['booking'],
             'reference':booking['request']}}
  history={'operation_id':operation,'previous_start':'2031-04-04T10:30:00Z','current_start':'2031-04-04T10:30:00Z',
   'notice_seconds':86400,'late_exception':False,'reason':'Synthetic verified support'}
  recovery={'operation_id':operation,'expires_at':expires,'attempts':attempts,'superseded_at':None,'redeemed_at':None,
   'request_id':booking['request'],'action':'contact_correction','actor':'client:123456789',
   'reason':'Synthetic verified support','verified_payment_id':None,'verification_method':'retained_staff_operation',
   'historical_operation_id':operation,'previous_revision':1,'revision':2,'created_at':created,
   'previous_email':None,'previous_phone':None,'new_email':None,'new_phone':None}
  with psycopg.connect(host=self.db.native_socket(),dbname='postgres',user='postgres',autocommit=True) as connection:
   with connection.transaction():
    for table,value in (('historical_staff_operations',row),('historical_staff_appointment_history',history),
                        ('receipt_recoveries',recovery)):
     fields=','.join(sorted(value))
     connection.execute('INSERT INTO appointment_system.'+table+' ('+fields+') SELECT '+fields+
      ' FROM jsonb_populate_record(NULL::appointment_system.'+table+',%s)',(Jsonb(value),))
  return booking,row,None

 def test_imported_history_has_no_customer_code_authority(self):
  booking,row,_=self.imported()
  result=self.staff.studio_support_change(self.session,CLIENT,ORIGIN,UUID(row['operation_id']),UUID(booking['request']),1,
   'contact_correction','Synthetic verified support','pay_synthetic','replacement@example.test','+919999999999')
  self.assertEqual(result['code'],'request_conflict')
  saved=self.db.value("SELECT jsonb_build_object('method',verification_method,'payment',verified_payment_id,'email',previous_email,'phone',new_phone) FROM appointment_system.receipt_recoveries;")
  self.assertEqual(saved,{'method':'retained_staff_operation','payment':None,'email':None,'phone':None})
  for table in ('historical_staff_operations','historical_staff_appointment_history'):
   self.assertEqual(self.db.scalar("SELECT has_table_privilege('appointment_system_web','appointment_system."+table+"','SELECT');"),'f')
   self.assertEqual(self.db.scalar("SELECT has_table_privilege('appointment_system_backup_access','appointment_system."+table+"','SELECT');"),'t')


 def test_transfer_does_not_restore_exhausted_or_expired_codes(self):
  for attempts,expired in ((5,False),(0,True)):
   with self.subTest(attempts=attempts,expired=expired):
    self.db.sql('TRUNCATE appointment_system.checkout_contexts CASCADE;')
    booking,row,code=self.imported(attempts=attempts,expired=expired)
    self.assertEqual(self.db.scalar("SELECT to_regprocedure('appointment_system.redeem_receipt_recovery(uuid,text,text,text)') IS NULL;"),'t')
    self.assertEqual(self.db.scalar('SELECT attempts FROM appointment_system.receipt_recoveries;'),str(attempts))
    self.assertEqual(self.db.scalar('SELECT count(*) FROM appointment_system.receipt_recoveries WHERE redeemed_at IS NOT NULL;'),'0')

 def test_incomplete_history_cannot_be_relabelled_as_a_current_verified_action(self):
  self.imported()
  with psycopg.connect(host=self.db.native_socket(),dbname='postgres',user='postgres',autocommit=True) as connection:
   for statement in ("UPDATE appointment_system.receipt_recoveries SET verification_method='existing_phone_callback'",
    "UPDATE appointment_system.receipt_recoveries SET historical_operation_id=NULL"):
    with self.subTest(statement=statement),self.assertRaises(psycopg.errors.CheckViolation):connection.execute(statement)
