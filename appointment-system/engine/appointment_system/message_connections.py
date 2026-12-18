"""The team's message steps: connect, check and disconnect a channel (plan §4.3).

`connect(channel)` proves the deployed MSG91 value with one harmless authenticated read and records
the channel ready, in the mode this installation accepts (`configure_message_connection`, owner-only,
`053`, which refreshes the read last). `check(channel)` repeats the read: a refused authkey records
the channel disconnected; an outage changes nothing. `disconnect(channel)` records it disconnected.

The steps run over a database-owner connection inside the deployed app with the deployed host values
or, for local work and emergencies, from `python -m tools.messages` (secrets at a hidden prompt).
Answers carry fixed words, the channel, the mode and the sender (the WhatsApp number or the SMS
header, which are not secrets); never the authkey, a report key or a practice recipient.
"""
from .connection import StorageUnavailable
from .msg91 import CHANNELS, Msg91Failure

__all__ = ('MessageConnectionRefused', 'MessageConnections', 'OwnerConnection')


class MessageConnectionRefused(Exception):
    """A team step that changed nothing; `code` is one fixed word, `message` plain words for the team."""
    MESSAGES = {
        'channel_invalid': 'Choose whatsapp or sms.',
        'channel_not_declared': 'The website\'s MSG91 value does not set up this channel. Add it (and redeploy), then try again.',
        'msg91_missing': 'The website has no valid MSG91 value. Add it (and redeploy), then try again.',
        'mode_not_declared': 'This installation has no message mode it accepts yet.',
        'practice_recipients_missing': 'Practice mode needs the practice phone numbers and email addresses first.',
        'credentials_refused': 'MSG91 refused this authkey. Check the key in the MSG91 panel and the website\'s MSG91 value.',
        'provider_unavailable': 'MSG91 could not be reached. Nothing was changed; try again shortly.',
        'mode_changed': 'The message mode changed since this channel was connected. Connect it again.',
        'not_connected': 'This channel is not connected.',
        'connection_refused': 'These connection details were refused.',
        'owner_required': 'This step needs the database owner connection.',
    }

    def __init__(self, code):
        if code not in self.MESSAGES:
            code = 'connection_refused'
        super().__init__(code)
        self.code, self.message = code, self.MESSAGES[code]


class OwnerConnection:
    """The owner-only SQL of these steps over one psycopg connection, each call its own transaction."""
    def __init__(self, connection, *, transaction=None):
        self.connection = connection
        self._transaction = transaction

    def transaction(self):
        if self._transaction is not None:
            return self._transaction()
        return self.connection.transaction()

    def _value(self, statement, parameters):
        import psycopg
        try:
            with self.transaction():
                self.connection.execute("SET LOCAL lock_timeout='2s'; SET LOCAL statement_timeout='10s'")
                if self.connection.execute("SELECT pg_has_role(session_user,'appointment_system_owner','MEMBER')").fetchone() != (True,):
                    raise MessageConnectionRefused('owner_required')
                return self.connection.execute(statement, parameters).fetchone()[0]
        except psycopg.Error as error:
            if error.sqlstate == 'P0422':
                raise MessageConnectionRefused((getattr(error.diag, 'message_primary', None) or '').strip()) from None
            raise StorageUnavailable('Message connection storage is temporarily unavailable.') from None

    def configure(self, channel, state, mode, sender):
        return self._value('SELECT appointment_system.configure_message_connection(%s,%s,%s,%s)',
                           (channel, state, mode, sender))

    def state(self, channel):
        return self._value("SELECT (SELECT to_jsonb(c)-'channel' FROM appointment_system.message_connections c WHERE c.channel=%s)",
                           (channel,))


class MessageConnections:
    """connect, check and disconnect for WhatsApp and SMS.

    `database` offers `configure(channel, state, mode, sender)` and `state(channel)` (an
    `OwnerConnection`, or the real control room's company-area wrapper later). `connector` and `mode`
    are the deployed host's own (`msg91.host_msg91`, `message_mode.message_mode`), so a check proves
    what the website has. The MSG91 read happens before, never inside, a database transaction.
    """
    def __init__(self, database, connector, mode):
        self.database, self.connector, self.mode = database, connector, mode

    @staticmethod
    def _channel(channel):
        if channel not in CHANNELS:
            raise MessageConnectionRefused('channel_invalid')
        return channel

    def _declared(self, channel):
        if self.connector is None:
            raise MessageConnectionRefused('msg91_missing')
        if not self.connector.declares(channel):
            raise MessageConnectionRefused('channel_not_declared')

    def _mode(self):
        refused = self.mode.sendable() if self.mode is not None else 'message_mode_missing'
        if refused == 'practice_recipients_missing':
            raise MessageConnectionRefused('practice_recipients_missing')
        if refused is not None:
            raise MessageConnectionRefused('mode_not_declared')
        return self.mode.accepted

    def _read(self, channel):
        try:
            if self.connector.check(channel) is not True:
                raise MessageConnectionRefused('provider_unavailable')
        except Msg91Failure as failure:
            raise MessageConnectionRefused('credentials_refused' if failure.code == 'message_credentials_rejected'
                                           else 'provider_unavailable') from None

    def _saved(self, channel):
        row = self.database.state(channel)
        return row if isinstance(row, dict) else None

    def _answer(self, code, channel, row):
        return {'code': code, 'channel': channel, 'state': row.get('state') if row else None,
                'mode': row.get('mode') if row else None, 'sender': row.get('sender') if row else None}

    def _record(self, channel, state, mode, sender):
        result = self.database.configure(channel, state, mode, sender)
        if not isinstance(result, dict) or result.get('state', state) != state:
            raise MessageConnectionRefused('connection_refused')
        return {'state': state, 'mode': result.get('mode', mode), 'sender': result.get('sender', sender)}

    def connect(self, channel):
        """Record `channel` ready after one authenticated MSG91 read, in the accepted mode."""
        channel = self._channel(channel)
        self._declared(channel)
        mode = self._mode()
        self._read(channel)
        return self._answer('ready', channel, self._record(channel, 'ready', mode, self.connector.address(channel)))

    def check(self, channel):
        """Repeat the read. A refused key records the channel disconnected; an outage changes nothing."""
        channel = self._channel(channel)
        row = self._saved(channel)
        if row is None or row.get('state') != 'ready':
            raise MessageConnectionRefused('not_connected')
        try:
            self._declared(channel)
            if self._mode() != row.get('mode'):
                raise MessageConnectionRefused('mode_changed')
            self._read(channel)
        except MessageConnectionRefused as refusal:
            if refusal.code in ('credentials_refused', 'msg91_missing', 'channel_not_declared'):
                self._record(channel, 'disconnected', row['mode'], row.get('sender'))
            raise
        return self._answer('passed', channel, row)

    def disconnect(self, channel):
        """Record `channel` disconnected: from then on its messages are recorded as not sent."""
        channel = self._channel(channel)
        row = self._saved(channel)
        if row is None:
            raise MessageConnectionRefused('not_connected')
        return self._answer('disconnected', channel,
                            self._record(channel, 'disconnected', row['mode'], row.get('sender')))

    def state(self, channel):
        channel = self._channel(channel)
        row = self._saved(channel)
        return self._answer('state', channel, row)
