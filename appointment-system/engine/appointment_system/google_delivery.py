"""One durable Google delivery per invocation; scheduling is a separate concern."""

from .google_access import refresh_connection, refresh_resource_connection
from .google_oauth import GoogleFailure
from .google_records import copy_booking_record
from .google_workspace import Workspace, WorkspaceFailure
from .booking_format import format_3
from .in_person_calendar import InPersonCalendar, calendar_resource
from .provider_meeting import ProviderMeeting, meeting_resource
from .recovery import delay_for

ATTENTION = frozenset({'google_appointment_ended','google_event_mismatch','google_meeting_invalid','google_meeting_unavailable',
    'google_workbook_owner_mismatch','google_workbook_sharing_mismatch','google_workbook_identity_invalid',
    'google_workbook_ambiguous','google_workbook_layout_changed',
    'google_row_conflict','google_row_invalid','google_record_assignment_unavailable','google_calendar_binding_invalid'})


def meeting_pack(store):
    """The current message pack for her event's words, or None: no pack, or none readable, never stops the meeting (C22)."""
    from .message_pack import from_store, PackInvalid
    reader = getattr(store, 'message_pack_current', None)
    if reader is None:
        return None
    try:
        return from_store(reader())
    except PackInvalid:
        return None


def run_google_delivery_once(store, services, *, transport=None,resource=None,message_mode=None):
    job = store.claim_google_delivery(resource) if resource is not None else store.claim_google_delivery()
    if job is None:
        return {'processed':0}
    state, provider, meet, error = 'done', None, None, None
    ical_uid = None
    delay = delay_for(job['attempts'])
    try:
        if job['kind']=='sheet_booking':
            provider = copy_booking_record(store, services, job, transport=transport)
        elif job['kind']=='booking_calendar' or job['kind']=='booking_cancelled' and job['recipient_role']=='calendar':
            payload=job['payload']
            if type(payload) is not dict or type(payload.get('service_snapshot',{})) is not dict:
                raise WorkspaceFailure('google_record_job_invalid')
            if payload.get('service_snapshot',{}).get('meeting')=='in_person':
                resource_name=calendar_resource(payload)
                resources=getattr(services,'resources',None)
                if resources is None:raise GoogleFailure('google_connection_unavailable')
                access=refresh_resource_connection(store,resources,resource_name)
                calendar=InPersonCalendar(access,resource_name,transport=transport)
                if job['kind']=='booking_cancelled' or job.get('obsolete') is True:
                    calendar.cancel_visit(payload)
                    if job['kind']=='booking_calendar':state='obsolete'
                else:
                    provider=calendar.ensure_visit(payload)['event_id']
            else:
                if format_3(payload):
                    # Her own declared calendar only; a format-3 Meet reaches the owner's calendar only for the
                    # legacy provider `default` of a converted one-provider website (G7: provider_calendar_resource).
                    resource_name=meeting_resource(payload)
                    resources=getattr(services,'resources',None)
                    if resources is None:raise GoogleFailure('google_connection_unavailable')
                    access=refresh_resource_connection(store,resources,resource_name)
                    workspace=ProviderMeeting(access,resource_name,transport=transport,pack=meeting_pack(store),
                                              mode=message_mode if message_mode is not None else getattr(services,'message_mode',None))
                else:
                    access = refresh_connection(store, services, 'client',resource='calendar')
                    workspace = Workspace(access, transport=transport)
                if job['kind']=='booking_cancelled' or job.get('obsolete') is True:
                    workspace.cancel_meeting(payload)
                    if job['kind']=='booking_calendar':state='obsolete'
                else:
                    result = workspace.ensure_meeting(payload)
                    provider, meet = result['event_id'], result['meet_url']
                    ical_uid = result.get('ical_uid')
                    if result['state']=='waiting':
                        state, delay = 'waiting', 15
        else:
            raise WorkspaceFailure('google_record_job_invalid')
    except (GoogleFailure, WorkspaceFailure) as failure:
        error = str(failure)
        state = 'attention' if error in ATTENTION else 'failed'
    # Storage errors, including unknown commits, propagate: the saved lease
    # expires and a later worker reconciles the deterministic remote identity.
    # Format 3 records the event's iCalUID (053, plan §4.9); every other path is unchanged.
    finished = (store.finish_google_delivery(job,state,provider,meet,error,delay,ical_uid=ical_uid) if ical_uid is not None
                else store.finish_google_delivery(job,state,provider,meet,error,delay))
    if finished is not True:
        return {'processed':0,'retry':True}
    return {'processed':1,'state':state}
