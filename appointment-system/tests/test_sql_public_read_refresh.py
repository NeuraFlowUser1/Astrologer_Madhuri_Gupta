"""S16: every writer recomputes the read last, in one lock order; S20: a restore recomputes it."""
import hashlib
import time
from uuid import uuid4
from appointment_system.serialization import canonical
from tools.checks.sql_target import literal
from .sql_public_read import MAIL,READER,PublicReadFixture
from .settings_v3_cases import provider,service
from .sql_settings_v3 import full_profile


class RefreshFixture(PublicReadFixture):
    def setUp(self):
        super().setUp()
        # The fixture arranges saved rows directly; start each case from a stored revision that is current.
        self.db.scalar('SELECT appointment_system.refresh_public_read();')
        self.assertEqual(self.stored(),self.fresh())

    def changed_at(self):
        return self.db.scalar('SELECT changed_at FROM appointment_system.public_read_state;')

    def command_statement(self,enabled):
        """The same call CompanyFixture.change makes, returned instead of run."""
        snapshot=self.status()['snapshot'];operation=str(uuid4());reason='Synthetic switch test'
        body={'operation_id':operation,'generation':snapshot['restore_generation'],'revision':snapshot['revision'],'enabled':enabled,'reason':reason}
        return ('SELECT appointment_system.control_command('+','.join((literal(self.token),literal(self.csrf),literal(operation),
                literal(snapshot['restore_generation']),snapshot['revision'],'true' if enabled else 'false',literal(reason),
                literal(hashlib.sha256(canonical(body)).hexdigest())))+');')


class WriterSQL(RefreshFixture):
    def test_an_owner_save_that_changes_the_read_stores_and_signals_its_revision(self):
        before=self.stored()
        self.document['services'][0]['pricing']['amount_paise']=70000
        signal=self.signalled(self.save_statement(self.document))
        self.assertNotEqual(self.stored(),before)
        self.assertEqual((self.stored(),signal),(self.fresh(),self.fresh()))
        self.assertEqual(self.answer()['revision'],self.stored())

    def test_a_save_that_changes_nothing_public_keeps_the_revision_and_signals_nothing(self):
        before,changed=self.stored(),self.changed_at()
        self.document['buffer_after_minutes']=15
        self.assertIsNone(self.signalled(self.save_statement(self.document)))
        self.assertEqual((self.stored(),self.changed_at()),(before,changed))

    def test_a_replayed_save_changes_nothing(self):
        self.document['services'][0]['pricing']['amount_paise']=70000
        operation=str(uuid4());statement=self.save_statement(self.document,operation=operation)
        self.save(self.document,operation=operation,revision=int(self.settings()['revision']))
        self.assertIsNone(self.signalled(statement))

    def test_her_profile_save(self):
        profile=full_profile();profile['contact']['phone']['shown']=True;self.stale()
        signal=self.signalled(self.profile_statement(profile))
        self.assertEqual((signal,self.stored()),(self.fresh(),self.fresh()))
        self.assertEqual(self.provider()['contact']['phone'],'+919876543211')

    def test_the_control_command_closes_booking_in_the_same_transaction(self):
        signal=self.signalled(self.command_statement(False))
        self.assertIs(self.answer()['site']['booking'],False)
        self.assertEqual((signal,self.stored()),(self.fresh(),self.fresh()))

    def test_the_publication_acknowledgement_opens_it(self):
        self.change(False);self.assertTrue(self.acknowledge(self.claim()))
        self.change(True);self.assertIs(self.answer()['site']['booking'],False)
        job=self.claim();self.stale()
        self.assertTrue(self.acknowledge(job))
        self.assertIs(self.answer()['site']['booking'],True)
        self.assertEqual(self.stored(),self.fresh())

    def test_an_acknowledgement_that_is_refused_still_leaves_the_revision_current(self):
        self.change(False);job=self.claim();self.stale()
        self.assertTrue(self.acknowledge(job,ack={'version':1}))
        self.assertEqual(self.stored(),self.fresh())

    def test_installation_set_up(self):
        self.stale()
        self.db.value('SELECT appointment_system.configure_installation('+literal(self.manifest())+'::jsonb,'+literal(self.document)+'::jsonb,true);')
        self.assertEqual(self.stored(),self.fresh())

    def test_private_calendar_set_up(self):
        self.addCleanup(self.db.sql,"UPDATE appointment_system.installation SET specification=specification-'resource_calendars' WHERE singleton;")
        self.db.sql('UPDATE appointment_system.control_product_state SET enabled=false,requested_enabled=false;');self.stale()
        self.db.value("SELECT appointment_system.configure_resource_calendars((SELECT appointment_system.settings_digest(specification) "
                      "FROM appointment_system.installation),'{}'::jsonb);")
        self.assertEqual(self.stored(),self.fresh())

    def test_the_mail_connection_makes_email_a_channel(self):
        before=self.stored()
        signal=self.signalled('SELECT appointment_system.configure_mail_connection('+literal(MAIL)+'::jsonb,20,600);',role='postgres')
        self.assertNotEqual(self.stored(),before)
        self.assertEqual((signal,self.stored()),(self.fresh(),self.fresh()))
        self.assertEqual(self.answer()['site']['channels']['booking_confirmation'],['email'])

    def test_a_document_before_format_3_stores_no_revision(self):
        self.forget_to_version_1()  # chunk 03 (lane VR): a version 1 document, as `forget_format_3` left before
        self.db.scalar('SELECT appointment_system.refresh_public_read();')
        self.assertIsNone(self.stored());self.assertIsNone(self.fresh())
        self.assertEqual(self.signalled('SELECT appointment_system.refresh_public_read();',role='postgres'),None)

    def test_without_its_row_every_writer_is_refused(self):
        self.refused('P0503','public read state missing',
                     'BEGIN;DELETE FROM appointment_system.public_read_state;SELECT appointment_system.refresh_public_read();',role='postgres')
        self.refused('P0503','public read state missing',
                     'BEGIN;DELETE FROM appointment_system.public_read_state;'+self.profile_statement(full_profile()),role='postgres')
        self.assertEqual(self.db.scalar('SELECT count(*) FROM appointment_system.public_read_state;'),'1')

    def test_one_singleton_row_that_only_the_backup_can_read(self):
        self.assertEqual(self.db.scalar('SELECT count(*) FROM appointment_system.public_read_state;'),'1')
        self.refused('23514','new row for relation "public_read_state" violates check constraint "public_read_state_singleton_check"',
                     "INSERT INTO appointment_system.public_read_state(singleton) VALUES(false);",role='postgres')
        self.refused('23514','new row for relation "public_read_state" violates check constraint "public_read_state_revision_check"',
                     "UPDATE appointment_system.public_read_state SET revision='not a hash';",role='postgres')
        self.refused('23505','duplicate key value violates unique constraint "public_read_state_pkey"',
                     "INSERT INTO appointment_system.public_read_state(singleton) VALUES(true);",role='postgres')
        self.db.scalar("SELECT appointment_system.provision_login('appointment_system_web','web');")
        for role in ('appointment_system_web','abs_company',READER):
            self.assertEqual(self.db.scalar("SELECT has_table_privilege("+literal(role)+",'appointment_system.public_read_state','SELECT,INSERT,UPDATE,DELETE');"),'f')
        self.assertEqual(self.db.scalar("SELECT appointment_system.provision_login('abs_backup','backup');"),'t')
        self.assertEqual(self.db.scalar("SELECT has_table_privilege('abs_backup','appointment_system.public_read_state','SELECT');"),'t')
        self.assertEqual(self.db.scalar("SELECT has_table_privilege('abs_backup','appointment_system.public_read_state','UPDATE');"),'f')


class RestoreSQL(RefreshFixture):
    """The restore barrier closes booking, and on a restored copy it recomputes the stored revision (S20)."""

    def setUp(self):
        self.db.sql('TRUNCATE appointment_system.control_restore_operations CASCADE;')
        super().setUp()
        self.db.scalar("SELECT appointment_system.provision_login('abs_maintenance','maintenance');")

    def tearDown(self):
        self.db.sql('TRUNCATE appointment_system.control_restore_operations CASCADE;')

    def test_the_barrier_and_its_publication_each_recompute(self):
        self.stale()
        external=self.db.value('SELECT appointment_system.control_snapshot();')
        signal=self.signalled('SELECT appointment_system.control_restore_barrier('+literal(str(uuid4()))+','+literal(external)+'::jsonb);',role='abs_maintenance')
        self.assertIs(self.answer()['site']['booking'],False)
        self.assertEqual((signal,self.stored()),(self.fresh(),self.fresh()))
        job=self.db.value('SELECT appointment_system.restore_claim_publication();',role='abs_maintenance');self.stale()
        self.assertEqual(self.db.scalar('SELECT appointment_system.restore_finish_publication('+literal(job['operation_id'])+','+
                                        literal(job['lease_token'])+','+literal(job['snapshot'])+'::jsonb);',role='abs_maintenance'),'t')
        self.assertEqual(self.stored(),self.fresh())


class LockOrderSQL(RefreshFixture):
    """S16: intake_settings, then her row, then public_read_state; the last writer sees every change."""

    def test_an_owner_save_waits_for_her_profile_save_and_stores_both_changes(self):
        profile=full_profile();profile['contact']['phone']['shown']=True
        self.held(self.profile_statement(profile))
        self.document['services'][0]['pricing']['amount_paise']=70000
        self.save(self.document)
        her=self.provider()
        self.assertEqual((her['contact']['phone'],her['services'][0]['pricing']['amount_paise']),('+919876543211',70000))
        self.assertEqual(self.stored(),self.fresh())

    def test_a_profile_save_queued_behind_the_mail_set_up_reads_it_after_the_lock(self):
        # The mail set-up holds public_read_state and no intake lock: the profile save gets its own locks,
        # then waits for the read's row and must recompute with the mail connection it could not see before.
        self.held('SELECT appointment_system.configure_mail_connection('+literal(MAIL)+'::jsonb,20,600);',role='postgres')
        profile=full_profile();profile['answering_phone']=False
        self.save_profile(profile)
        answer=self.answer()
        self.assertEqual((answer['site']['channels']['booking_confirmation'],answer['providers'][0]['answering_phone']),(['email'],False))
        self.assertEqual(self.stored(),self.fresh())

    def test_a_control_command_waits_for_an_owner_save_and_stores_both_changes(self):
        self.document['services'][0]['pricing']['amount_paise']=70000
        self.held(self.save_statement(self.document))
        self.change(False)
        answer=self.answer()
        self.assertEqual((answer['site']['booking'],answer['providers'][0]['services'][0]['pricing']['amount_paise']),(False,70000))
        self.assertEqual(self.stored(),self.fresh())

    def test_two_profile_saves_meet_at_the_read_s_row_and_the_second_sees_the_first(self):
        # Different providers share no row and both hold intake_settings FOR SHARE: only
        # public_read_state orders them, so the second must recompute after the first commits.
        self.document['providers'].append(provider('bina'));self.document['services'].append(service('bina-first','bina'))
        self.use(self.document);self.fill('bina',full_profile());self.db.scalar('SELECT appointment_system.refresh_public_read();')
        first=full_profile();first['contact']['phone']['shown']=True
        self.held(self.profile_statement(first))
        second=full_profile();second['answering_phone']=False
        self.save_profile(second,provider='bina')
        answer=self.answer()
        self.assertEqual([(item['id'],item['contact']['phone'],item['answering_phone']) for item in answer['providers']],
                         [('asha','+919876543211',True),('bina',None,False)])
        self.assertEqual(self.stored(),self.fresh())


class WaitSQL(RefreshFixture):
    """The read takes only the shared maintenance barrier (83124/5, inside require_registered_caller).

    Business writers, the control command included (it holds 83124/4 exclusively), never make it
    wait: it answers from committed facts. Only maintenance holding 83124/5 exclusively (migration,
    set-up tool, restore barrier, recovery steps) makes it wait; the light entry gives up after its
    2-second lock timeout and answers 503 (tests/test_public_read_entry.py).
    """

    def timed_phone(self):
        started=time.monotonic();phone=self.provider()['contact']['phone']
        return phone,time.monotonic()-started

    def test_a_held_profile_save_does_not_make_it_wait(self):
        profile=full_profile();profile['contact']['phone']['shown']=True
        thread=self.held(self.profile_statement(profile),seconds=4)
        phone,waited=self.timed_phone()
        self.assertIsNone(phone);self.assertLess(waited,3)
        thread.join()
        self.assertEqual(self.provider()['contact']['phone'],'+919876543211')

    def test_a_held_control_command_does_not_make_it_wait(self):
        thread=self.held(self.command_statement(False),seconds=4)
        started=time.monotonic();booking=self.answer()['site']['booking']
        self.assertIs(booking,True);self.assertLess(time.monotonic()-started,3)
        thread.join()
        self.assertIs(self.answer()['site']['booking'],False)

    def test_the_maintenance_barrier_makes_it_wait_until_released(self):
        thread=self.held('SELECT pg_advisory_xact_lock(83124,5);',role='postgres',seconds=3)
        phone,waited=self.timed_phone()
        self.assertGreater(waited,1.5)
        thread.join()

    def test_a_read_that_waited_answers_from_what_the_maintenance_left(self):
        # P1-R1: the read is VOLATILE, so it builds its answer after the wait, never from the snapshot its
        # own query took before it (a restore barrier closes booking in the transaction that holds 83124/5).
        self.assertIs(self.answer()['site']['booking'],True)
        thread=self.held('SELECT pg_advisory_xact_lock(83124,5);'
                         'UPDATE appointment_system.control_product_state SET enabled=false,requested_enabled=false;',role='postgres',seconds=3)
        started=time.monotonic();booking=self.answer()['site']['booking']
        self.assertGreater(time.monotonic()-started,1.5)
        self.assertIs(booking,False)
        thread.join()
