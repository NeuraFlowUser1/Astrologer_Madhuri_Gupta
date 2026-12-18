"""One confined Google Calendar client for a provider's own declared calendar.

Shared by the in-person private copy and the format-3 Meet adapter. A request may
reach only the declared owner's events URL or one deterministic event below it,
with GET, POST or DELETE, an `If-Match` header only on DELETE, and exactly the
query parameters its adapter declares for that method. Nothing here retries.
"""
from datetime import datetime, timezone
import re
from urllib.parse import quote, urlsplit

import httpx

from .google_oauth import Access, resource_roles, resource_owners

# G7 [CR-S13]: the 1.x grant of the website's own `calendar`, as 1.x stored it: alone or combined with the sheet.
LEGACY_CALENDAR_GRANTS = (('calendar',), ('calendar', 'client_sheet'))
from .google_workspace import WorkspaceFailure, response_document
from .request_budget import BudgetExpired, chunks, observe_provider, provider_timeout

MAX_RESPONSE = 262144


class ProviderCalendar:
    def __init__(self, access, resource, *, post_params, delete_params, transport=None, legacy_default=False):
        """`legacy_default` (G7, gains section 8): only a Meet for the legacy provider `default` of a converted
        one-provider website may use the website's own `calendar`, with its `client` role and the 1.x grant as it was
        stored; every other resource keeps the exact one-resource rule."""
        if type(resource) is not str:
            raise WorkspaceFailure('google_calendar_binding_invalid')
        role = resource_roles().get(resource)
        owner = resource_owners().get(role)
        if resource == 'calendar':
            bound = (legacy_default is True and role == 'client' and owner is not None and isinstance(access, Access)
                     and access.grant.role == role and access.grant.email == owner
                     and access.grant.resources in LEGACY_CALENDAR_GRANTS)
        else:
            bound = (resource.startswith('calendar_') and role is not None and owner is not None
                     and role == 'doctor-' + resource[len('calendar_'):]
                     and isinstance(access, Access) and access.grant.role == role
                     and access.grant.email == owner and access.grant.resources == (resource,))
        if not bound or access.expires_at <= datetime.now(timezone.utc):
            raise WorkspaceFailure('google_calendar_binding_invalid')
        self.access, self.resource, self.owner, self.transport = access, resource, owner, transport
        # Each adapter declares its exact query parameters per writing method; GET sends none.
        self.parameters = {'GET': None, 'POST': dict(post_params), 'DELETE': dict(delete_params)}
        self.events = 'https://www.googleapis.com/calendar/v3/calendars/' + quote(owner, safe='') + '/events'

    @observe_provider('google')
    def request(self, method, url, *, body=None, headers=None, statuses=(200,), params=None):
        parsed = urlsplit(url)
        event_url = re.fullmatch(re.escape(self.events) + r'/ab[a-f0-9]{64}', url)
        if (parsed.scheme != 'https' or parsed.netloc != 'www.googleapis.com' or parsed.query or parsed.fragment
                or method == 'POST' and (url != self.events or body is None or headers is not None)
                or method in ('GET', 'DELETE') and (event_url is None or body is not None)
                or method not in ('GET', 'POST', 'DELETE')
                or method != 'DELETE' and headers is not None
                or headers is not None and (set(headers) != {'If-Match'} or not isinstance(headers['If-Match'], str)
                    or not 1 <= len(headers['If-Match']) <= 1024 or any(ord(c) < 32 for c in headers['If-Match']))
                or params is not None and params != self.parameters[method]):
            raise WorkspaceFailure('google_endpoint_invalid')
        if self.access.expires_at <= datetime.now(timezone.utc):
            raise WorkspaceFailure('google_access_unavailable')
        fixed = self.parameters[method]
        request_headers = dict(headers or {}, Authorization='Bearer ' + self.access.token, Accept='application/json')
        try:
            with httpx.Client(transport=self.transport, timeout=provider_timeout(8), trust_env=False,
                              follow_redirects=False) as client:
                with client.stream(method, url, params=None if fixed is None else dict(fixed),
                                   json=body, headers=request_headers) as response:
                    if response.status_code not in statuses:
                        raise WorkspaceFailure('google_service_unavailable', uncertain=method != 'GET')
                    if response.status_code in (204, 404, 409, 410, 412):
                        return response.status_code, None
                    if response.headers.get('content-type', '').split(';')[0].strip() != 'application/json':
                        raise WorkspaceFailure('google_response_invalid', uncertain=method != 'GET')
                    data = bytearray()
                    for chunk in chunks(response):
                        data.extend(chunk)
                        if len(data) > MAX_RESPONSE:
                            raise WorkspaceFailure('google_response_invalid', uncertain=method != 'GET')
                    document = response_document(data)
                    if not isinstance(document, dict):
                        raise WorkspaceFailure('google_response_invalid', uncertain=method != 'GET')
                    return response.status_code, document
        except (BudgetExpired, httpx.HTTPError, ValueError, UnicodeError, RecursionError):
            raise WorkspaceFailure('google_service_unavailable', uncertain=method != 'GET') from None
