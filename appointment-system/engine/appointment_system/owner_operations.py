"""The owner-scope bodies of the company's old routes, as plain functions (the room's plug, contract §15.2).

Each function takes the company database (`service_control.ControlDatabase`), a company session's keyed digest and,
for a write, its CSRF hash (both the lease's, contract §9.1), then the action's own values, and answers what the engine
answered. Nothing here reads a cookie, a header or a request: the plug checks the token, the role, the features and the
freshness before it calls one of these, and the engine checks the session again inside its own transaction. The bodies
are the ones the company routes ran (`company_control.py`, `resource_consent.py`), moved here unchanged except where a
line says so; an engine refusal stays a `ControlError` with its own code and status.
"""
from copy import deepcopy
from typing import Literal
from uuid import UUID

from psycopg.types.json import Jsonb
from pydantic import BaseModel, ConfigDict, Field, StrictBool, model_validator

from . import site_catalogue
from .errors import Rejected
from .request_budget import BudgetExpired
from .service_control import REFUSALS, ControlError

MAX_BIGINT = 9223372036854775807
# A switch change still on its way to the website (`control_control_status`'s progress before `effective`).
PENDING = frozenset(('accepted', 'publishing', 'published'))


class Command(BaseModel):
    """The booking switch (`site.booking`)."""
    model_config = ConfigDict(extra='forbid')
    operation_id: UUID
    generation: UUID
    revision: str = Field(pattern=r'^[1-9][0-9]{0,18}$')
    enabled: StrictBool
    reason: str = Field(min_length=5, max_length=300)


def trimmed_reason(reason):
    """A reason is measured after trimming; empty is no reason, and the database decides if one is needed."""
    reason = reason.strip()
    if reason and not 5 <= len(reason) <= 300:
        raise ValueError('reason')
    return reason


class BusinessChange(BaseModel):
    """`fees.save` and `website.save`'s settings part: the whole format 3 document."""
    model_config = ConfigDict(extra='forbid')
    operation_id: UUID
    revision: str = Field(pattern=r'^[1-9][0-9]{0,18}$')
    settings: dict
    reason: str = ''

    @model_validator(mode='after')
    def trimmed(self):
        # Format 3 asks for a reason only on its big changes; the database decides which (chunk 03: the older
        # formats' rule, a reason for every save, left with them).
        self.reason = trimmed_reason(self.reason)
        return self


class ProfileChange(BaseModel):
    """`hours.save` and `website.save`'s profile part: one provider's hours and contact lines."""
    model_config = ConfigDict(extra='forbid')
    operation_id: UUID
    revision: str = Field(pattern=r'^[1-9][0-9]{0,18}$')
    profile: dict
    reason: str = ''

    @model_validator(mode='after')
    def reason_fits(self):
        self.reason = trimmed_reason(self.reason)
        return self


class SheetReview(BaseModel):
    """A record copy checked again (part B's `site.retry`, `record:` items)."""
    model_config = ConfigDict(extra='forbid')
    operation_id: UUID
    record_id: UUID
    role: Literal['client', 'agency']
    record_kind: Literal['booking', 'enquiry']
    sequence: str = Field(pattern=r'^[1-9][0-9]{0,18}$')
    reason: str = Field(min_length=5, max_length=300)


def parser_refusal(error):
    """Python reads the document first, so the refusals an owner can act on keep their meaning."""
    if error.fields == ('no_provider_shown',):
        return ControlError(*REFUSALS['P0422', 'no provider active and shown'])
    if error.fields == ('direct_note_content',):
        return ControlError('direct_note_refused', 422,
            'A payment note cannot carry an @, a web address or a long number, even with dots or spaces between its digits.')
    if error.fields == ('direct_note',):
        return ControlError('direct_note_invalid', 422,
            'Please write the payment note in each language of the website, 1 to 80 characters, with no space at either end.')
    return ControlError('invalid_company_request', 422)


def provider_label(item, identifier, languages):
    """Her name in the document's first language that her saved names carry; otherwise her id."""
    names = item.get('names')
    if type(names) is dict:
        for language in [*languages, *sorted(names)]:
            name = names.get(language)
            if type(name) is str and name.strip():
                return name
    return identifier


# ---------- the booking switch and the operation records ----------

def ring(wake):
    """The worker's ring (sleep mode, plan section 6, RD-43): best effort, so a lost ring never changes an answer; the
    worker's own checks stay the safety net. No timer and no polling: only an action someone takes rings."""
    if wake is None:
        return
    try:
        wake.publish()
    except Exception:
        pass


def nudged_status(read, publisher, wake):
    """`site.state`'s nudge (1.2.0-rc.4's company status route, plan section 6): `read()` answers the booking switch's
    state (a dict carrying `progress`, or anything else when the caller has no such state to read). A switch change
    still on its way to the website is published again (the same fenced job as `site.booking`) and read again, so a
    lost publication cannot leave booking hidden while the room shows the website. Then the worker is rung, also while
    booking is off and the timer rests, unless that republication went unconfirmed: the same worker is then unlikely
    to answer a ring, so the room is not held up. The answer is the read's; neither the ring nor a failed
    republication ever changes it, and a spent request budget during the republication keeps the first read."""
    result = read()
    before = result.get('progress') if isinstance(result, dict) else None
    unconfirmed = False
    if publisher is not None and before in PENDING:
        try:
            outcome = publisher()
            # The publisher reports an unanswered worker as a retry rather than an error.
            unconfirmed = isinstance(outcome, dict) and outcome.get('retry') is True
            result = read()
        except (ControlError, BudgetExpired):
            unconfirmed = True
    if not unconfirmed:
        ring(wake)
    return result


def booking_status_for(company, session):
    """`control_control_status`; the company page's CSRF value is never added (contract §15.2)."""
    return company.status(session)


def booking_state_for(company, session, publisher, wake):
    """The booking switch's state for `site.state` in owner scope: `control_control_status` with the nudge."""
    return nudged_status(lambda: company.status(session), publisher, wake)


def change_booking_for(company, session, csrf, body, publisher, wake):
    """The switch, then the publisher and the worker ring. `body` a `Command`. Every accepted change rings (plan
    section 6, RD-43; 1.2.0-rc.4): OFF starts its drain at once and ON resumes at once. A spent request budget still
    answers as before (the room reads the saved change again), after the ring is tried."""
    if int(body.revision) > MAX_BIGINT or body.operation_id.int == 0 or body.generation.int == 0:
        raise ControlError('invalid_company_request', 422)
    result = company.command(session, csrf, body.operation_id, body.generation, body.revision, body.enabled,
                             body.reason.strip())
    expired = None
    if publisher is not None:
        try:
            publisher()
        except ControlError:
            pass
        except BudgetExpired as error:
            expired = error
        if expired is None:
            try:
                result = company.call('SELECT appointment_system.control_command_result(%s,%s)',
                                      (session, body.operation_id))
            except BudgetExpired as error:
                expired = error
    ring(wake)
    if expired is not None:
        raise expired
    return result


def record_status_for(company, session, roles=('client', 'agency')):
    """The record copies' rows that need a look (`plug_sheet_status`, 063: `company_sheet_status`'s body limited to
    the given record roles, so a client's count and page hold only the client's copy, contract §17)."""
    return company.call('SELECT appointment_system.plug_sheet_status(%s,%s)', (session, list(roles)))


def recheck_record_for(company, session, csrf, body):
    """`body` a `SheetReview`."""
    if body.operation_id.int == 0 or body.record_id.int == 0 or int(body.sequence) >= MAX_BIGINT:
        raise ControlError('invalid_company_request', 422)
    return company.call('SELECT appointment_system.company_sheet_recheck(%s,%s,%s,%s,%s,%s,%s,%s)',
        (session, csrf, body.operation_id, body.role, body.record_kind, body.record_id, int(body.sequence),
         body.reason.strip()))


# ---------- settings and providers ----------

def settings_for(company, session):
    """The whole saved document, for the save's own comparison and merge; never answered to a client role."""
    return company.call('SELECT appointment_system.company_business_settings(%s)', (session,))


def read_settings_for(company, session):
    """`fees.read` and `website.read` (063's `plug_settings`): the whole document for the team's identity, the members
    a client screen draws (`plug_settings_projection`) for the client's identity."""
    return company.call('SELECT appointment_system.plug_settings(%s)', (session,))


# What a client role may be shown of a format 3 document (contract §7), by the screen that draws it (room map §9.3:
# `fees.see` for Services and fees, `website.see` for Website); `identity` labels everything and comes with any screen.
# 063's `plug_settings_projection` and `plug_settings_merge` (last made in 067) hold the union of these lists and G9's
# two members (`site_catalogue.client_members`, `merge_client`: the website's switches and reviews, whole, with
# `website.see`); a test proves the two layers equal.
CLIENT_TOP = {'identity': ('version', 'timezone', 'languages', 'provider_word', 'offer_word', 'meeting'),
              # Chunk 04 (081, build map 11 section 7, request G-1): `lookup` and `ages` with the Website screen.
              'website.see': ('slot_step_minutes', 'notice_minutes', 'horizon_days', 'buffer_before_minutes',
                              'buffer_after_minutes', 'location', 'site', 'booking_verification', 'required_contacts',
                              'lookup', 'ages')}
CLIENT_PROVIDER = {'identity': ('id', 'names', 'status'), 'fees.see': ('shown',), 'website.see': ('timing',)}
CLIENT_SERVICE = {'identity': ('id', 'provider_id', 'names'), 'fees.see': ('enabled', 'duration_minutes', 'pricing')}
CHANNELS_SCREEN = 'website.see'
CLIENT_LISTS = (('providers', CLIENT_PROVIDER), ('services', CLIENT_SERVICE))


def _visible(table, screens):
    """The members of one table a key with these screens may see (`screens` None: every client screen)."""
    return {name for screen, names in table.items()
            if screen == 'identity' or screens is None or screen in screens for name in names}


def settings_projection(document, screens=None):
    """The format 3 document as a client key reads it: only the members its screens draw (`screens` the `see`
    features of the screen asked for; None: every client screen, as 063's `plug_settings_projection`). Sellers, payment notes, cancellation
    rules, self-service switches, message language, message wording and limits, offers and the email budget are
    never shown to a client."""
    top = _visible(CLIENT_TOP, screens)
    result = {name: deepcopy(value) for name, value in document.items() if name in top}
    messages = document.get('messages')
    if (screens is None or CHANNELS_SCREEN in screens) and isinstance(messages, dict) and 'channels' in messages:
        result['messages'] = {'channels': deepcopy(messages['channels'])}
    if screens is None or site_catalogue.SCREEN in screens:
        result.update(site_catalogue.client_members(document))
    for name, table in CLIENT_LISTS:
        if isinstance(document.get(name), list):
            keys = _visible(table, screens)
            result[name] = [{key: deepcopy(value) for key, value in item.items() if key in keys}
                            if isinstance(item, dict) else {} for item in document[name]]
    return result


def merge_settings(saved, sent, *, whole):
    """The document a settings save would write (the Python twin of 063's `plug_settings_merge`). The master's
    document (`whole`) is taken as sent. A client role sends what it was shown: each member a client may be shown is
    taken from what it sent, everything else from the saved document; providers and services are matched by `id` in
    the order sent (an unknown id is a new item, an id left out is removed: changes only the master may make). Either
    way the email membership of `required_contacts` follows `booking_verification.email`, as
    `settings.canonical_business_contacts` writes it."""
    if not isinstance(sent, dict):
        return sent
    if whole or not isinstance(saved, dict):
        merged = deepcopy(sent)
    else:
        merged = deepcopy(saved)
        for name in _visible(CLIENT_TOP, None):
            if name in sent:
                merged[name] = deepcopy(sent[name])
        if isinstance(sent.get('messages'), dict) and 'channels' in sent['messages'] and isinstance(merged.get('messages'), dict):
            merged['messages']['channels'] = deepcopy(sent['messages']['channels'])
        merged.update(site_catalogue.merge_client(saved, sent))
        for name, table in CLIENT_LISTS:
            if not isinstance(sent.get(name), list):
                continue
            keys = _visible(table, None)
            known = [item for item in saved.get(name, []) if isinstance(item, dict)] if isinstance(saved.get(name), list) else []
            items = []
            for item in sent[name]:
                if not isinstance(item, dict):
                    items.append(deepcopy(item))
                    continue
                base = next((deepcopy(old) for old in known if 'id' in item and 'id' in old and old['id'] == item['id']), {})
                base.update({key: deepcopy(value) for key, value in item.items() if key in keys})
                items.append(base)
            merged[name] = items
    verification, contacts = merged.get('booking_verification'), merged.get('required_contacts')
    if isinstance(verification, dict) and type(verification.get('email')) is bool and isinstance(contacts, list):
        merged['required_contacts'] = (['email'] if verification['email'] else []) + [item for item in contacts if item != 'email']
    return merged


def parsed_settings(document, saved=None):
    """The format reader the company route ran before saving; its refusals keep their meaning. `saved`: the saved
    document, which decides whether `document` may list the legacy provider `default` (G2, gains section 4)."""
    from .settings import BusinessSettings, canonical_business_contacts
    from .settings_legacy import default_allowed
    try:
        return BusinessSettings.parse(canonical_business_contacts(document), allow_default=default_allowed(saved, document))
    except Rejected as error:
        raise parser_refusal(error) from None


def save_settings_for(company, session, csrf, body, parsed=None):
    """`body` a `BusinessChange`; `parsed` the document `parsed_settings` already read (read again otherwise)."""
    if body.operation_id.int == 0 or int(body.revision) >= MAX_BIGINT:
        raise ControlError('invalid_company_request', 422)
    # Every save is format 3: the reader refuses a version 1 or 2 document (chunk 03, plan section 8.1).
    parsed = parsed if parsed is not None else parsed_settings(body.settings)
    return company.call('SELECT appointment_system.company_save_settings(%s,%s,%s,%s,%s,%s)',
                        (session, csrf, body.operation_id, int(body.revision), Jsonb(parsed.document), body.reason))


def profile_for(company, session, provider):
    return company.call('SELECT appointment_system.company_provider_profile(%s,%s)', (session, provider))


def parsed_profile(document):
    from .settings import provider_profile
    try:
        return provider_profile(document)
    except Rejected:
        raise ControlError(*REFUSALS['P0422', 'invalid provider profile']) from None


def save_profile_for(company, session, csrf, provider, body, profile=None):
    """`body` a `ProfileChange`; `profile` the profile `parsed_profile` already read (read again otherwise)."""
    if body.operation_id.int == 0 or int(body.revision) >= MAX_BIGINT:
        raise ControlError('invalid_company_request', 422)
    profile = profile if profile is not None else parsed_profile(body.profile)
    return company.call('SELECT appointment_system.save_provider_profile(%s,%s,%s,%s,%s,%s,%s)',
        (session, csrf, body.operation_id, provider, int(body.revision), Jsonb(profile), body.reason))


def providers_for(company, session):
    """The saved document's providers with each one's profile and calendar state (`plug_providers`, 063)."""
    return company.call('SELECT appointment_system.plug_providers(%s)', (session,))


# ---------- Google ----------

def _resources(studio):
    resources = getattr(studio, 'resources', None)
    if resources is None:
        raise ControlError('google_resource_setup_required', 503)
    return resources


def google_status_for(company, session, studio):
    """The resources' connection state and the attempts answered but not installed, named as the company page showed
    them (format 3 names her from the saved document; a pending attempt borrows the status item of its calendar)."""
    from .configuration import business
    resources = _resources(studio)
    client_id = studio.google.settings.client_id
    result = company.call('SELECT appointment_system.resource_connection_status(%s,%s,%s)', ('company', session, client_id))
    pending = company.call('SELECT appointment_system.pending_resource_consents(%s)', (session,))
    document = business()
    saved = {item['resource']: item for item in result if 'provider_id' in item}

    def describe(item):
        resource = item['resource']
        declared = resources.resources.get(resource)
        if resource.startswith('calendar_') and declared is not None:
            known = item if 'provider_id' in item else saved.get(resource)
            title = provider_label(known or {}, resource[9:], document.get('languages', []))
            return item | {'label': title + ' Calendar', 'owner_email': declared.owner_email}
        return item
    return {'resources': [describe(item) for item in result], 'pending': [describe(item) for item in pending]}


def pending_for(company, session):
    return company.call('SELECT appointment_system.pending_resource_consents(%s)', (session,))


def repair_link_for(company, session, csrf, studio, body):
    """A one-time owner link for a booking that has a Google repair to make. `body` an `OwnerLink`-shaped object
    (`operation_id`, `resource`, `reference`, `reason`)."""
    from .configuration import origin
    from .serialization import fingerprint
    resources = _resources(studio)
    if body.operation_id.int == 0 or body.reference.int == 0:
        raise ControlError('google_consent_unavailable', 422)
    secret = resources.cipher.ring.digest('google-consent:owner-link', str(body.operation_id).encode())
    access = resources.cipher.ring.digest('google-consent:owner-access', secret.encode())
    data = {'operation_id': str(body.operation_id), 'resource': body.resource, 'reference': str(body.reference),
            'reason': body.reason.strip()}
    result = company.call('SELECT appointment_system.issue_resource_owner_link(%s,%s,%s,%s,%s,%s,%s,%s)',
        (session, csrf, body.operation_id, body.resource, body.reference, data['reason'], access, fingerprint(data)))
    if result is None:
        raise ControlError('existing_obligation_required', 409)
    return result | {'owner_link': origin() + '/company/google-repair#link=' + str(body.operation_id) + '.' + secret}


def connect_link_for(company, session, csrf, studio, body):
    """New (063): a one-time link with no booking reference, for any resource the engine declares, opened on the
    approval page, which starts Google's consent through `connect-start`. `body` has `operation_id`, `resource`,
    `reason`. The link lives ten minutes and dies with the lease that issued it (contract §15.2)."""
    from .configuration import origin
    from .serialization import fingerprint
    resources = _resources(studio)
    if body.operation_id.int == 0:
        raise ControlError('google_consent_unavailable', 422)
    secret = resources.cipher.ring.digest('google-consent:connect-link', str(body.operation_id).encode())
    access = resources.cipher.ring.digest('google-consent:connect-access', secret.encode())
    data = {'operation_id': str(body.operation_id), 'resource': body.resource, 'reason': body.reason.strip()}
    result = company.call('SELECT appointment_system.issue_resource_connect_link(%s,%s,%s,%s,%s,%s,%s)',
        (session, csrf, body.operation_id, body.resource, data['reason'], access, fingerprint(data)))
    if result is None:
        raise ControlError('google_consent_unavailable', 409)
    return result | {'connect_link': origin() + '/company/google-repair#connect=' + str(body.operation_id) + '.' + secret}


def finish_for(company, session, csrf, attempt_id, wake):
    """Installs an attempt Google answered (`finish_resource_consent`), then rings the worker as the company route
    did (also when the engine answers that nothing changed)."""
    if attempt_id.int == 0:
        raise ControlError('google_consent_unavailable', 422)
    result = company.call('SELECT appointment_system.finish_resource_consent(%s,%s,%s,%s)',
                          ('company', session, csrf, attempt_id))
    ring(wake)
    return result


def workbook_for(company, session, csrf, studio, resource):
    """Prepares a record spreadsheet as the company route did and answers its address. A Google failure becomes the
    engine-style refusal of its own code (503 when the outcome is unknown, otherwise 409)."""
    from .google_oauth import GoogleFailure, resource_roles
    from .google_records import prepare_owner_workbook
    from .google_workspace import WorkspaceFailure, resource_id
    from .storage import Store
    _resources(studio)
    if resource not in ('client_sheet', 'agency_sheet'):
        raise ControlError('google_consent_unavailable', 422)
    role = resource_roles()[resource]
    authority = (session, csrf, studio.google.settings.client_id, resource)

    class CompanyStore:
        """The company database adapter exposes the same fixed Store operations."""
        def _call(self, statement, parameters=(), **kwargs):
            return company.call(statement, parameters, resource_authority=authority)
        claim_google_resource_refresh = Store.claim_google_resource_refresh
        finish_google_resource_refresh = Store.finish_google_resource_refresh
        claim_google_workbook = Store.claim_google_workbook
        begin_google_workbook_create = Store.begin_google_workbook_create
        finish_google_workbook = Store.finish_google_workbook

    try:
        _, saved = prepare_owner_workbook(CompanyStore(), studio, role)
        return {'workbook_url': 'https://docs.google.com/spreadsheets/d/' + resource_id(saved['spreadsheet_id'])}
    except WorkspaceFailure as error:
        raise ControlError(error.code, 503 if error.uncertain else 409) from None
    except GoogleFailure as error:
        code = error.args[0] if error.args and type(error.args[0]) is str else 'google_connection_unavailable'
        raise ControlError(code, 409) from None
