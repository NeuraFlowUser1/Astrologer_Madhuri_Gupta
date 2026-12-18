"""A message pack's checks before the database loads it, and its approved template ids (chunk 04, C3).

One code path for the team's terminal (`python -m tools.messages load` / `ids`) and the room's plug
(`messages.pack_load` / `messages.ids`, `plug_actions_messages`): the whole pack is judged in Python
(`message_pack.parse`), the words of every meeting kind the saved document's services list are there
(`message_pack.meeting_words_missing`, chunk 02 G1), and an approved id is recorded only for a body whose words
are the ones approved (C3). The database repeats what it relies on (`configure_message_pack`, 076; its trigger
names the same missing line). Nothing here reads a key or calls a provider.
"""
import copy
import re

from .message_pack import PackInvalid, meeting_words_missing, pack_digest, parse

__all__ = ('RegistrationRefused', 'parsed', 'meeting_words', 'with_ids', 'ID_ROW_MEMBERS')

# A row of the approved-ids sheet (`approved-ids.csv`, or the plug's `rows`): the register's own two columns, then
# a WhatsApp template's approved name and language or an SMS template's flow id.
ID_ROW_MEMBERS = frozenset(('pack_template_key', 'submit_digest', 'name', 'language', 'flow_id'))
NAME = re.compile(r'[a-z0-9_]{1,512}\Z')
LANGUAGE = re.compile(r'[a-z]{2}(?:_[A-Z]{2})?\Z')
FLOW = re.compile(r'[A-Za-z0-9]{1,64}\Z')


class RegistrationRefused(Exception):
    """A pack or a row that is not loaded; `code` one fixed word, `place` where (or None)."""

    def __init__(self, code, place=None):
        super().__init__(code)
        self.code, self.place = code, place


def parsed(pack):
    """The pack judged whole (`message_pack.parse`); refused as `message_pack_invalid` with the place."""
    try:
        return parse(pack)
    except PackInvalid as error:
        raise RegistrationRefused('message_pack_invalid', error.where[:80]) from None


def meeting_words(pack, document):
    """The words of every meeting kind the saved document's services list (chunk 02 G1); refused as
    `message_pack_meeting_words_missing` with the missing line (the database's trigger names the same line)."""
    missing = meeting_words_missing(pack, document if isinstance(document, dict) else {})
    if missing is not None:
        raise RegistrationRefused('message_pack_meeting_words_missing', missing)


def _text(row, name):
    value = row.get(name)
    return value.strip() if isinstance(value, str) else ''


def with_ids(pack, rows):
    """A new pack revision's content: `registered` gains each approved id; the digest is made again.

    A row whose approved digest is not the current wording's is refused (C3): the words changed after
    approval, so that template must be approved again before its id is recorded.
    """
    new = copy.deepcopy(pack)
    templates = new['templates']
    registered = new.setdefault('registered', {})
    for row in rows:
        key, digest = _text(row, 'pack_template_key'), _text(row, 'submit_digest')
        template = templates.get(key)
        if template is None or template['part'] != 'body' or template['channel'] not in ('whatsapp', 'sms'):
            raise RegistrationRefused('messages_ids_template_unknown')
        if digest != template['submit_digest']:
            raise RegistrationRefused('messages_ids_wording_changed')
        if template['channel'] == 'whatsapp':
            name, language = _text(row, 'name'), _text(row, 'language')
            if not NAME.fullmatch(name) or not LANGUAGE.fullmatch(language):
                raise RegistrationRefused('messages_ids_row_invalid')
            registered[key] = {'whatsapp': {'name': name, 'language': language, 'digest': digest}, 'sms': None}
        else:
            flow = _text(row, 'flow_id')
            if not FLOW.fullmatch(flow):
                raise RegistrationRefused('messages_ids_row_invalid')
            registered[key] = {'whatsapp': None, 'sms': {'flow_id': flow, 'digest': digest}}
    new['registered'] = dict(sorted(registered.items()))
    new['digest'] = pack_digest(new)
    return new
