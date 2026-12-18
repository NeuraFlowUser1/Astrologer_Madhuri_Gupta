"""The public read on a real database: a saved format 3 document and its own login, all invented."""
import json
from datetime import datetime,timezone
from uuid import uuid4
from appointment_system.serialization import fingerprint
from tools.checks.sql_target import literal
from .sql_settings_v3 import SettingsV3Fixture

READER='appointment_system_public_read'
TARGET={'host':'localhost','database':'postgres','role':READER,'port':5432,'pooling':False}
MAIL={'account_id':'synthetic-team','active_key_id':'k2','retained_keys':['k2'],'legacy_identities':[]}
SIGNAL="SELECT 'signal:'||coalesce(current_setting('appointment_system.public_read_revision',true),'');"
# Whole minutes from now, as SQL (chunk 04 B6: the closures' instants are read to the second, in UTC).
SOON="date_trunc('minute',clock_timestamp())+interval "


def texts(values):
    """A SQL text[] literal."""
    return 'ARRAY['+','.join(literal(value) for value in values)+']::text[]'


class PublicReadFixture(SettingsV3Fixture):
    """Declares and registers the read's login for each test, then removes it again.

    The shared test installation is fixed for every module, so the target is added to the saved
    copy here instead of to tests.fixtures, and taken out before the next test configures it.
    """

    def setUp(self):
        super().setUp()
        self.addCleanup(self.forget_reader)
        self.db.sql("UPDATE appointment_system.installation SET specification=jsonb_set(specification,'{database_targets,public_read}',"+
                    literal(TARGET)+"::jsonb) WHERE singleton;")
        self.db.scalar("SELECT appointment_system.provision_login("+literal(READER)+",'public_read');")
        # Bookable as the read expects her: her own account and her calendar (her readiness, 047/050/054).
        self.bookable('asha')

    def forget_reader(self):
        self.db.sql("DELETE FROM appointment_system.mail_connection;"
                    "UPDATE appointment_system.installation SET specification=specification#-'{database_targets,public_read}' WHERE singleton;"
                    "DELETE FROM appointment_system.caller_logins WHERE login_role="+literal(READER)+";")

    def manifest(self):
        return self.declared|{'database_targets':self.declared['database_targets']|{'public_read':TARGET}}

    def answer(self):
        """What the light entry sends: the body and the revision of that very body."""
        value=self.db.value('SELECT appointment_system.public_read();',role=READER)
        self.assertEqual(set(value),{'body','revision'})
        self.assertEqual(value['revision'],fingerprint(value['body']))
        return value['body']|{'revision':value['revision']}

    def text(self):
        return json.dumps(self.answer(),ensure_ascii=False)

    def provider(self,identifier='asha'):
        found=[item for item in self.answer()['providers'] if item['id']==identifier]
        self.assertEqual(len(found),1)
        return found[0]

    def mail(self,daily=20,rolling=600):
        self.db.scalar('SELECT appointment_system.configure_mail_connection('+literal(MAIL)+'::jsonb,'+str(daily)+','+str(rolling)+');')

    def stored(self):
        return self.db.scalar('SELECT revision FROM appointment_system.public_read_state;') or None

    def fresh(self):
        return self.db.scalar('SELECT appointment_system.settings_digest(appointment_system.public_read_document());') or None

    def stale(self):
        self.db.sql("UPDATE appointment_system.public_read_state SET revision=repeat('0',64),changed_at='2000-01-01';")

    def signalled(self,statement,*,role='abs_company'):
        """Runs a writer and reads, in its own transaction, the revision it left for the clear call."""
        output=self.db.sql('BEGIN;'+statement+SIGNAL+'COMMIT;',role=role).stdout.splitlines()
        signal=[line for line in output if line.startswith('signal:')]
        self.assertEqual(len(signal),1)
        return signal[0][len('signal:'):] or None

    def close_public(self,kind,starts,ends,*,selector='asha',providers=None,names=None,reopened=(),reason='Synthetic private reason'):
        """A closure with a public part (chunk 04 B6; 076's columns), stored as the close (lane G's, 081) stores one: written
        directly here, because the close itself is not this lane's. `starts` and `ends` are SQL instants."""
        operation=str(uuid4())
        covered=providers if providers is not None else [selector]
        self.db.sql('INSERT INTO appointment_system.resource_closure_actions(operation_id,actor,resource_selector,reason,starts_at,ends_at,'
                    'claim_ids,providers,reopened_providers,public_kind,public_names) VALUES('+literal(operation)+",'company.owner',"+
                    literal(selector)+','+literal(reason)+','+starts+','+ends+",'{}'::uuid[],"+texts(covered)+','+texts(reopened)+','+
                    literal(kind)+','+(literal(names)+'::jsonb' if names is not None else 'NULL')+');')
        return operation

    def reopen_for(self,operation,*providers):
        """Her reopen of a closure, as 063's reopen records it (the providers who reopened it)."""
        self.db.sql('UPDATE appointment_system.resource_closure_actions SET reopened_providers=reopened_providers||'+texts(providers)+
                    ' WHERE operation_id='+literal(operation)+';')

    def entry(self,operation,*,names=False):
        """What the read shows for a stored closure, worked out here from its stored instants (UTC, to the second)."""
        row=self.db.value("SELECT jsonb_build_object('starts',extract(epoch FROM starts_at),'ends',extract(epoch FROM ends_at),"
                          "'names',public_names) FROM appointment_system.resource_closure_actions WHERE operation_id="+literal(operation)+';')
        shown=lambda seconds:datetime.fromtimestamp(float(seconds),timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')
        value={'starts_at':shown(row['starts']),'ends_at':shown(row['ends'])}
        return value|{'names':row['names']} if names else value
