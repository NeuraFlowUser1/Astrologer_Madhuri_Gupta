# Google Meet on her own calendar under settings format 3

Migration 046 (version 2.0, part P2, chunk 04 part A) with the Python adapters `provider_calendar.py` and `provider_meeting.py`; her readiness and the Sheets rule in migration 047 and an edit of 042 (chunk 04 part B, built in the first installation's session 3.1). Specification (the team's format 3 specification, outside this package): S5, S12, S13 and S16; owner decision D-69 (her Meet, on her calendar, with her as host). The visitor's booking contract is in [format-3-booking.md](format-3-booking.md) and the staff side (move, cancel) in [format-3-staff-and-interests.md](format-3-staff-and-interests.md); neither is repeated here. The clinic doctors' in-person copies, which share the map and the consent routes, are in [private-resource-calendars.md](private-resource-calendars.md).

Under a saved format 3 document with `meeting: google_meet`, every confirmed booking's Google Meet is made on **her** declared Google Calendar, with her account as organizer and host. Moves, cancellations and the owner's contact corrections remove her old event and, except for a cancellation, make a new one. **The owner's calendar is never used for a format 3 booking**, not even as a fallback (factory rule 8.1): a missing calendar ends in attention, never on another calendar. v1 and v2 requests and answers are unchanged.

## What is declared where

| What | Where | Rule |
| --- | --- | --- |
| Her calendar address | the installation's private calendar map `resource_calendars`: `{"<provider id>": "<her email>"}` | Checked by `resource_calendar_map_valid` (046:18-38): each key is a provider id of the format 3 document being judged, in **any** status (draft, active or archived; providers are never removed, S5, so a saved map stays valid after every later save); each value is a lowercase address equal to `resource_notifications.<id>`; all values unique; at most 100; an empty map is valid. The meeting kind is not checked. Version 2 keeps exactly its rule (in person, ids from `resources`); version 1 never has a map. |
| Who may be mapped | the database only (D17) | Every caller judges against the document it is given or the saved one (`current_business()`): `configure_installation`, `configure_resource_calendars` and both owner saves. Python checks only the map's form and the address rule (`settings.py:393-401`) and **no** membership on version 3 (`configuration.py:32-39`), so an astrologer added by a save after installation never stops the process from starting. |
| Her Google OAuth client and declared owner | host secret `BOOKING_GOOGLE_RESOURCES` (`google_resources.py:40-72`) | Its `resources` entry `calendar_<id>` names `owner_email` (must equal the map), `active_client` and `retained_clients`. The database row in `google_resources` is written from the same metadata by the owner-only `configure_google_resources` (040:138-167), which refuses an owner other than the map's. |
| The key that seals her grant | host secret `BOOKING_GOOGLE_RESOURCE_KEYS` (`google_resources.py:69-72`) | The grant is encrypted at rest (`ResourceCipher`); no token is ever in a file or a log. |
| Adding her to the map | the owner set-up step `tools.setup.configure_resource_calendars(connection, installation, expected_profile=…, expected_worker=…, new_worker=…)` (`tools/setup.py:62-102`) → SQL `configure_resource_calendars` (042:387-420) | Booking closed (`enabled` and `requested_enabled` both off), the expected installation and worker digests, nothing outside the map changed, no live lease. Entries are append-only: an existing owner can be neither removed nor changed, so old events keep their owner for clean-up. The full closed procedure is "Supported closed cutover" in [private-resource-calendars.md](private-resource-calendars.md). |

Internal names (never shown): her Google resource is `calendar_<id>` and her grant role `doctor-<id>` (`google_oauth.py:47-55`; SQL `google_resource_owner` and `google_resource_role`, 040:24-38). A doctor grant never becomes a staff or company sign-in and never reaches Drive.

**Known limit (open).** Her address must already be in the installation's `resource_notifications` before she can be mapped, and nothing writes that entry after installation today (`configure_resource_calendars` appends only `resource_calendars`; the set-up step refuses a manifest changed outside the map). P4 (chunks 10 and 12) or chunk 23's plan must own that step; the map itself is ready for it.

The set-up step seeds jobs only for **in-person** bookings. A Meet job queued before her map entry existed has already gone to attention (`google_calendar_binding_invalid`, below); after mapping and connecting her, retry it from the staff inbox (`entry_studio_inbox_retry`, 001:4323ff).

## How she connects

The owner starts it; she approves at Google with exactly her declared account, **in the same browser** (D14). Her own portal path comes with P5 (chunk 17).

1. **Start.** On the owner's page (`/company/booking-control`) the owner presses "Connect the calendar of `<id>`": `POST /api/company/resources/start` (`resource_consent.py:164-177`). It needs the owner's company session with a **fresh password** (`resource_parent(…, true)`, 001:5561-5580) and at most 5 attempts an hour per session (001:6008-6009). It sets the short-lived correlation cookie `__Host-appointment-resource-consent` (10 minutes, `resource_consent.py:18,176`) and answers Google's address. **Booking does not need to be off**: `start_resource_consent` (001:5995-6016) has no such check, so a reconnection happens with booking on.
2. **Google.** She signs in with her declared account and taps "Allow". The three scopes are exactly `openid`, `https://www.googleapis.com/auth/userinfo.email` and `https://www.googleapis.com/auth/calendar.events.owned` (`google_oauth.py:37,41`; one calendar resource only, `google_oauth.py:88-89`).
3. **Callback.** `GET /api/company/resources/callback` (`resource_consent.py:179-208`) consumes the attempt only together with the same browser's cookie (`:187-188`), exchanges the code and **stages** the grant. Staging refuses any other Google account (001:5890) and any other set of scopes (`resource_scopes_valid`, 040:48-69). Nothing is installed and no session is issued; the browser returns to `/company/booking-control#google-consent=<id>.<pending|failed>`.
4. **Finish.** The same company session sends `POST /api/company/resources/finish` (`resource_consent.py:210-216`) → `finish_resource_consent` (001:4730-4749) → `install_resource_grant` (040:169-196), which checks the account again (040:184). The answer is `saved`, `consent_changed` or `consent_unavailable`.

Staff sessions cannot start, finish or refresh her connection: `resource_parent` admits staff only for `calendar` and `client_sheet` (001:5574), and a staff login can refresh only those two (`claim_google_resource_refresh`, 040:204-205).

## The event

`ProviderMeeting.body` (`provider_meeting.py:153-171`):

| Field | Value |
| --- | --- |
| `id` | the deterministic event id per booking **revision**, `ab` + sha256 (`google_workspace.py:82`) |
| `summary` | the website's label + " · " + the service's name in the document's first language (the snapshot's `name`, 043's `booking_terms_v3`) |
| `description` | "Booking reference: `<request id>`" and "The booking details stay in the website's booking system." |
| `start`, `end` | the booking's times in the booking's time zone |
| `visibility`, `reminders` | `private`; `{useDefault: true}` (her own reminders, D7) |
| `attendees` | `[{email: <visitor's email>}]` when an email was given and it is not her own address (compared without letter case); otherwise `[]`. A malformed email → `google_customer_invalid`. |
| `guestsCanInviteOthers`, `guestsCanModify`, `guestsCanSeeOtherGuests` | all `false` |
| `extendedProperties.private` | installation, project, booking, revision, resource |
| `conferenceData.createRequest` | `{requestId: <event id>, conferenceSolutionKey: {type: hangoutsMeet}}` |

Google never receives the visitor's name, phone, notes or birth details. Google sends no invitation: POST carries exactly `conferenceDataVersion=1` and `sendUpdates=none`, DELETE exactly `sendUpdates=none`, GET nothing (`provider_meeting.py:120-121`); the website's own messages carry the link.

**The confined client** (`provider_calendar.py:21-76`, D9), shared with the in-person copy (`in_person_calendar.py:29`, its requests byte-identical): only her declared events URL (POST) or one `…/events/ab<64 hex>` below it (GET, DELETE); GET, POST and DELETE only; `If-Match` only on DELETE; no query or fragment in the URL; exactly the adapter's parameters, anything else `google_endpoint_invalid`; an 8-second provider timeout; a 256 KB response limit. The grant must have role `doctor-<id>`, her declared email, exactly this one resource and an unexpired access token (`:23-32`).

**Two levels of checking (D18).** She is the host and may edit her event (add a co-host or a guest, change its visibility); Google may return a guest's email in another letter case.

- `validate_created` (`provider_meeting.py:186-203`), while making the meeting: the same id, organizer = her declared email, the same private properties, not cancelled, no `attendeesOmitted`, the same start and end, and the same set of guest emails (compared without letter case, skipping Google's own entry marked `organizer: true` or `self: true`).
- `validate_identity` (`:178-184`), before a delete: id, organizer and private properties only. The real danger there is deleting someone else's event.

**Making it** (`ensure_meeting`, `:205-229`): after the booking's end → `google_appointment_ended`. Otherwise GET by id; on 404 POST; on a 409 GET again; then `validate_created`. Google's conference `pending` → `waiting` (checked again in 15 seconds); `success` with exactly one `https://meet.google.com/xxx-xxxx-xxx` video link → `ready`; anything else → `google_meeting_unavailable` or `google_meeting_invalid`.

**Removing it** (`cancel_meeting`, `:231-246`): 404, 410 or an already cancelled event with the same id → done. Otherwise `validate_identity`, then DELETE with its ETag and `sendUpdates=none`; 412 → `google_event_mismatch`. A cancel never depends on the visitor's email.

## Which calendar the worker uses

The worker lane `booking_records`, resource `calendar`, is unchanged; only the Python dispatch chooses (`google_delivery.py:18-70`):

- `meeting: in_person` → her private copy (`InPersonCalendar`), as on version 2 (`:31-41`). On format 3 the 040 triggers queue it once the map names her (D15).
- Any other calendar job of a format 3 booking → **her calendar only** (`:43-49`). "Format 3" is a snapshot that carries any `settings_version` key, or an installation whose install-time document is version 3 (`format_3`, `booking_format.py`, the one rule the Google Sheets copies use too). `meeting_resource` (`provider_meeting.py:103-115`) then demands: `settings_version` exactly the integer 3, `meeting` `google_meet`, the booking's `resource_id` in the map and equal to the snapshot's, and `calendar_protocol` `v1`; otherwise `google_calendar_binding_invalid`. Her grant is refreshed with `refresh_resource_connection` (`google_access.py:26-51`).
- The owner's adapter refuses any snapshot that carries `settings_version` (`Workspace._owner_booking`, `google_workspace.py:139-143`), both when building a body (`:147`) and at the start of `cancel_meeting` (`:211`), before any request, so not even a read reaches the owner's calendar.
- The database refuses a format 3 Meet outcome without her calendar (046:70-75, A1b): for a calendar job of a booking that is format 3 by its snapshot (`settings_version` 3) **or** by its saved policy (`booking_policies.specification->'version'` 3), and not in person, the states `done`, `waiting` and `obsolete` need the job's `resource_id` to equal the snapshot's and the booking row's, and `calendar_<id>` declared in the map; otherwise the finish answers `false` and writes nothing. `attention` and `failed` stay open. The event id is the same on any calendar, so the database proves the map entry; the dispatch tests prove which calendar Python used.

## Job flow

No new job kind and no change to the functions that queue them. Each new revision gets a new event and **a new link** (one event per booking version: the owner's decision D-101, 16 November 2026; plan D5).

| Event | Jobs (role `calendar`) | Queued by |
| --- | --- | --- |
| Payment confirmed | `booking_calendar` for the revision | 036:490-496 (only when the snapshot's `meeting` is `google_meet`) |
| Staff move | `booking_cancelled` for the old revision with the old snapshot, then `booking_calendar` for the new one | 044:121-126 |
| Staff cancel | unsent jobs of the revision suppressed; `booking_cancelled` with the old snapshot | 039:205-210, reached through 044 |
| The owner's contact correction (`studio_support_change`, action `contact_correction`) | the revision rises; `booking_cancelled` for the old revision, `booking_calendar` for the new one with the corrected email and phone | 038:1279-1288 |

So correcting only a visitor's phone number replaces her Meet and its link, and a corrected email changes the guest.

**The finish** (`entry_finish_google_delivery`, 046:49-111; apart from the guard, the body of 040:363-419):

- `done` on a create → `meeting_events` row `ready` with the link; two `meeting-ready` Sheet jobs; the visitor's `booking_details` email (with the link) when the visitor gave an email.
- `waiting` → row `waiting`, the job checked again in 15 seconds.
- A create finished after the booking moved or was cancelled → the job is suppressed and her clean-up is queued again (046:88-92); a stale create claimed later is marked `obsolete` (the claim's `obsolete` flag, 001:646) and its event removed.
- `done` on a cancel → the row becomes `cancelled` and its link is cleared.

**What the visitor sees.** The receipt and "My booking" read `booking_receipt_facts` (038:585-630): `preparing`, then `ready` with the current link, `needs_attention`, or `cancelled`. A visitor with an email gets the new link in a separate `booking_details` message after the "rescheduled" or "contact details updated" one; those two carry no link. WhatsApp and SMS come with P4.

## What each failure looks like

`attention` = the job goes straight to `needs_review` (`google_delivery.ATTENTION`, `google_delivery.py:12-15`); `retry` = `retry_wait` with back-off from 15 seconds doubling to one hour (`recovery.py:56-57`), and after 20 attempts (about 13 hours) `needs_review` with `job_attempt_limit` (001:639-641). Any `needs_review` job can be retried from the staff inbox (`entry_studio_inbox_retry`, 001:4323ff).

| Cause | Code | Result |
| --- | --- | --- |
| No map entry for her, a snapshot that does not match the booking, another calendar protocol, or a grant that does not fit her calendar | `google_calendar_binding_invalid` | attention; no provider call, never the owner's calendar |
| No grant, an expired grant, or the host's Google resources not configured | `google_connection_unavailable` | retry; healed by connecting her |
| Her grant was refused at Google (revoked, password changed) | `google_reconnect_required` (recorded on the grant, answered at every later claim, 040:212, 040:234-238) | retry; healed only by a new consent |
| Another account, wrong permissions or a broken saved grant at refresh | `google_account_mismatch`, `google_permissions_mismatch`, `google_token_invalid`, `google_saved_grant_invalid` | retry |
| Google unreachable, slow, or an unreadable answer | `google_service_unavailable`, `google_response_invalid`, `google_access_unavailable` | retry (a lost write reply is reconciled by the deterministic id) |
| The visitor's stored email is malformed | `google_customer_invalid` | retry |
| The event at her id is not this booking's, or its ETag changed before a delete | `google_event_mismatch` | attention; nothing is overwritten or deleted |
| Google made no Meet, or not exactly one valid Meet link | `google_meeting_unavailable`, `google_meeting_invalid` | attention |
| The booking's end has passed before the meeting was made | `google_appointment_ended` | attention |
| The database refuses the outcome (046's guard, a lost lease, a changed claim) | — | the worker answers `retry`; the lease expires and the job is claimed again |

An event she edited (a co-host, a guest, its visibility) still cancels, because deletes check identity only.

**A cancellation or move for an astrologer whose calendar was never declared** (review R-6, 16 November 2026): its `booking_cancelled` job fails with `google_calendar_binding_invalid` and stays in attention, because there is no event of hers to remove and the owner's calendar is never used. Staff close it by hand in the staff inbox. A new booking can no longer be made while her calendar is not connected (below), so this concerns only a booking confirmed before her calendar was declared.

An expired grant gives nothing at a claim (`grant_expires_at <= now`, 040:211), so such jobs retry; the maintenance lane then marks the grant `google_reconnect_required` and her online booking closes (below).

## The owner's Google page on format 3

**Buttons** (`calendar_connection_buttons`, `company_control.py:112-127`), drawn before sign-in without a database read, from the install-time document:

- one button "Connect the calendar of `<id>`" (`data-google-resource="calendar_<id>"`) for each mapped id;
- with no map, the text "No astrologer calendar is declared yet.";
- **never** "Connect the client's Calendar" (`data-google-resource="calendar"`), because format 3 never uses the owner's calendar for a Meet (D16), except for a converted one-provider website's provider `default` (G7, chunk 02, below), whose calendar is that same `calendar` resource kept from 1.x. The two records buttons (`company_assets/control.html:34`) are unchanged.

**Status** (`GET /api/company/resources/status`, `resource_consent.py:85-111`), after sign-in:

- The database's `resource_connection_status` (046:118-133) answers `resource`, `connected`, `reconnect_required` and `spreadsheet_id` for each resource, as before. When the **saved** document is version 3, each `calendar_<id>` item also carries `provider_id` and `names` (her names from the saved document, or `null` if she is not in it). Every other item is unchanged; staff still see only `calendar` and `client_sheet` with the four keys.
- Python adds `label` = "`<her name>` Calendar" and `owner_email` (from the host secret) to each `calendar_<id>` item declared there. Her name is taken from `names` in the install-time document's languages in order, then any other language in sorted order, then her id (`provider_label`, `resource_consent.py:39-46`). A pending consent borrows the label of the status item for the same calendar, or her id. v1/v2 labels are unchanged.

## Her booking follows her Google connection (readiness)

Under `meeting: google_meet`, her **online booking is open only while her Meet can be made**. The rule is one function, `public_read_provider_ready(spec, provider)` (042, STABLE; spec S13), inside the read's effective booking (`public_read_bookable`):

- `true` when the document's `meeting` is not `google_meet` (in person or arranged directly needs no connection);
- otherwise `true` only when her resource `calendar_<id>` exists with a grant that is not revoked and whose `last_error_code` is empty or `google_request_failed` (a passing network failure);
- it reads no clock (an expired grant counts until the maintenance lane marks it, below).

**When it closes:** no resource row (never set up), a row with no grant (set up, never connected), a revoked grant, or a grant marked `google_reconnect_required`, `google_account_mismatch`, `google_permissions_mismatch`, `google_token_invalid` or `google_saved_grant_invalid`. **What changes then:** only her own `booking` in the read becomes `false`, and with it `payment` null and her rule "talk" (her page shows her phone, WhatsApp and email); free times and checkout answer `service_unavailable` through `booking_promise`, with no other change to 043; every other astrologer stays as she was. Nothing about calendars, owners, grants or readiness enters the read (S14). **When it opens again:** by itself, once her connection works again: at the next successful consent (the owner's "Connect the calendar of `<id>`", above; from the first installation's session 3.7 she can reconnect from her own area too), or at a successful token refresh that clears an earlier error. A grant marked `google_reconnect_required` is never refreshed again (`claim_google_resource_refresh`, 040:212), so only a new consent mends it.

**Who refreshes the read** (spec S16; 047). Each writer recomputes the public read as its **last** step, after its grant row(s), so `public_read_state` is always taken last:

| Writer | When it recomputes |
| --- | --- |
| `finish_resource_consent` | the grant it installed is for a `calendar_*` resource; with booking on or off |
| `finish_google_resource_refresh` | a `calendar_*` resource that was ready became not ready (only `last_error_code` can move it), or a successful refresh made a not-ready one ready again; a `google_request_failed` outcome never refreshes, and on a grant already marked not ready it keeps the stronger code, so a retry that meets only a network failure never reopens her booking; every Sheet resource never refreshes |
| `mark_expired_calendar_connections()` | it marked at least one grant (below) |

`configure_google_resources` creates resource rows without grants, so it cannot change readiness and does not recompute.

**An expired grant becomes a recorded fact.** `mark_expired_calendar_connections()` (owner function, no grant to any login) marks every current, unrevoked grant of a `calendar_*` resource whose `grant_expires_at` has passed, that is not yet marked `google_reconnect_required` and has no token-refresh lease still running, with `last_error_code = 'google_reconnect_required'`. It takes the grants `FOR UPDATE SKIP LOCKED` in id order (a grant another transaction holds, or one with a refresh in flight, is caught on a later turn) and returns how many it marked. The maintenance lane runs it inside `cleanup_temporary_records()`: the caller check, then the wrapper's own entry (the old clean-up, first), then the marking (last), then the entry's answer. **The quiet timer wakes for it:** `recovery_due_work` has one more row, lane `maintenance`, resource `temporary`, due at the earliest of `greatest(grant_expires_at, refresh_lease_until)` among exactly the grants the marking takes (current, unrevoked, unmarked grants of `calendar_*` resources; a running lease delays the due time to its end, so the due row and the marking always agree), so the worker's plan lists the maintenance lane as due at her grant's expiry even when nothing else is due; once marked, the grant is no longer due.

**What the owner sees:** her calendar's status on the owner's Google page (`reconnect_required`, above) and her contact lines instead of booking on her page, until a new consent.

## A converted one-provider website: provider `default` meets on the website's own calendar (G7, chunk 02; migration 065)

Contract: `docs/format-3-gains.md` section 8. **This overturns D16 for one case only:** on a format 3 website whose saved
document lists the legacy provider `default` (a one-provider 1.x website converted by the move tool, lane G2's 066), that
provider's calendar **is the website's existing `calendar` resource with its `client` role**. The stored grant, its
ciphertext, its owner and its resource list are never changed, so the next booking after the move gets its Meet on
the same calendar with no new approval; `resource_calendars` never lists `default` (065 refuses it in both layers).

- **One name, both layers** (gains section 13): `provider_calendar_resource(provider)` answers `calendar` for `default`,
  `calendar_<id>` otherwise; `calendar_provider(resource)` answers `default` for `calendar` only while the saved format
  3 document lists `default`, the id of `calendar_<id>`, nothing otherwise. SQL hooks of 065; Python twins in
  `google_oauth.py`; vectors `tests/fixtures/format-3-gains/calendar-resource.json`.
- **Where format 3 now uses them** (065, each re-made from its running definition with only that change): readiness
  (`meeting_ready`, through `public_read_provider_ready` and `public_read_promise`), the Meet finish
  (`entry_finish_google_delivery`'s Meet branch; the in-person branch keeps `calendar_<id>`), `plug_providers`,
  `resource_connection_status` (`provider_id: "default"` and its names), `mark_expired_calendar_connections`,
  `finish_resource_consent`, `finish_google_resource_refresh`, the gathered due work's grant-expiry row, and
  `plug_open`'s client-owner approval link (build map request P9; `plug_actions._own_stopped_calendar` uses the
  Python twin).
- **Python:** `meeting_resource` (`provider_meeting.py`) returns `calendar` for a `default` booking, which needs no map
  entry (and a map entry for `default` is refused). `ProviderCalendar` accepts `calendar` **only** for the Meet adapter
  (`legacy_default`), only with the `client` role and the client owner's address, and only with the grant 1.x stored:
  `("calendar",)` or the combined `("calendar", "client_sheet")`; every other resource keeps the exact one-resource
  rule, the private copy never uses `calendar`, and the request guard (the declared owner's events URL only) is
  unchanged, so the wider combined token reaches nothing more. A booking can name `default` only while the saved
  document listed it, and providers are never removed, so the booking's own frozen provider id stands for "the saved
  document lists `default`" in the worker.
- **A lapsed combined grant** re-approved through `connections.link` for `calendar` gives a grant for `calendar` alone;
  Meets work again, and the spreadsheet's own lapse shows on its own row until it is re-approved.
- **Proof:** `tests/test_sql_format_3_gains.py` (`ConvertedCalendarSQL`, `ConvertedLinkSQL`, `ConvertedMeetSQL`: the
  real worker makes the Meet on the website's calendar with the stored grant, single and combined, no new approval) and
  `tests/test_format_3_gains.py` (`ConvertedCalendar`).

## Birth details stay out of the Google Sheets (Q23, D-104)

The Google Sheets copies of a format 3 booking (the client's and the team's) keep every column, layout and header, but the three cells `Birth date`, `Birth time` and `Birth place` are empty; birth details stay only in the booking system (and the visitor's notes stay in the Sheets as before):

- **Python:** `google_records.sheet_values` (layouts 3 and 4; layout 4's payload hash is taken over the blanked row) and `sheet_projection.values_for` blank them for a booking that is format 3 by the same rule as the Meet dispatch (`booking_format.format_3`). Layouts 1 and 2 have no birth cells; version 1 and 2 rows are byte-identical.
- **The database checks it too** (047): `entry_assign_sheet_row` refuses (NULL) a layout 3 or 4 row of a format 3 booking whose birth cells are not empty, and `approve_sheet_projection` answers `invalid` for such a booking row. Format 3 is recognised from the snapshot or the booking's saved policy, as 046 does. Everything else in both bodies is unchanged.

## Tests

`tests/test_sql_meet_v3.py` (the map, the job sources, the finish guard per state and job kind, the status, in-person copies, grants, and a byte-for-byte check of every copied body), `tests/test_provider_meeting.py`, `tests/test_meet_owner_page.py`, `tests/test_google_job_boundaries.py` (`FormatThreeMeetDispatch`), `tests/test_in_person_calendar.py` (its 20 earlier tests unchanged), `tests/test_settings_v3.py`, `tests/test_sql_settings_v3_save.py` and `tests/test_snapshot_readers_v3.py`. Build notes and runs: the team's evidence records (outside this package). **Part B's tests are owed** (the first installation's decision D-110: no tests are written or run until its Stage 5): the readiness read, the writers' refresh, the expiry through the worker's plan, the races, the Sheets rule in SQL and Python and the grants are listed in the team's tests-owed register (outside this package); Part B was checked by one recorded walk-through and a fresh-eyes review, recorded there. Everything runs against test doubles: no Google Cloud project, account or real call is used before chunk 22.
