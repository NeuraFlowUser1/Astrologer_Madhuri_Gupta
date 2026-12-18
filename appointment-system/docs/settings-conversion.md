# Settings conversion (versions 1 and 2 → format 3) — contract

Written 2 December 2026 at step R of chunk 02; reviewed the same day (the contracts review, outside this package; its fixes are marked `[CR-…]`); **built by lane C on 3 December 2026**, and corrected where the build's proofs showed the step R text could not keep 1.x's behaviour (each correction says why). The move tool that runs the conversion on a real installation, and its runbook, are `tools/install/move.py` and [move-from-1x.md](move-from-1x.md); this file covers only the conversion itself and the facts it needs. **Chunk 04 (15 December 2026):** a version 2 website offering both routes keeps both for every provider, and with more than one provider they share the website's one payment account; no `direct_per_phone`; the day-before reminder's email cell on; `lookup` absent (§4.2, §4.1, §6).

## 1. What it is

`tools/format3/convert.py` (with `tools/format3/words.py`, the message pack): a **pure function**, never imported by anything that serves requests.

```python
def convert(saved: Mapping, installation: Mapping, facts: Mapping, *, counts: Mapping, provider_login: str) -> Conversion
```

- `saved`: the saved version 1 or 2 document, **read from the database at the move** (`intake_settings` → `booking_policies.specification`), never from `appointment-settings/business-settings.json` (the file can be older than what the company page saved).
- `installation`: the installation document as the database holds it.
- `facts`: the conversion facts (§3), never invented for a real website.
- `counts`: what the move read from the database for the report (upcoming bookings per provider, open payment review cases, Google resources and their states, the payment account's state); the function reads nothing itself.
- `provider_login`: the database login the `provider` purpose will use (§5; created by chunk 10's runbook). Added at the build: the `provider` target needs a login name, and it is not a business fact.

`Conversion` (frozen dataclass): `document` (the format 3 document), `profiles` (provider id → the body `operator_save_profile` takes: hours with grace minutes and extra starts, contact hours, contact lines, `answering_phone`), `pack` (the message pack, §6), `installation_changes` (§5), `report` (§7). Also exported: `stored_installation(changes, team_email)` (the installation as the database stores it after the move), `report_markdown(report)` and `ConversionRefused` (its `problems` are the plain list of what is missing or wrong; no value is shown).

The function is deterministic: the same inputs give byte-identical outputs (sorted keys, no clock, no randomness). Every output is checked before it is answered: the document by `BusinessSettings.parse(document, allow_default=settings_legacy.default_allowed(saved, document))` (gains §4, CR-M9), each profile by `settings.provider_profile`, the pack by `message_pack.parse`.

## 2. How the move uses it

The move tool calls `convert` once, at its first step, and keeps the result beside its journal, so every later step and every resume uses the same outputs. Then, after the package swap and 2.0's migrations, it saves the result in **one transaction on the maintenance login**: `operator_replace_installation(<the stored copy read at step 1>, stored_installation(…))` (§5), `operator_save_settings`, `operator_save_profile` for each provider, `operator_save_pack` and `operator_adopt_site_account` (066; `format-3-gains.md` §9): once for the website's own account (`*`) when the converted providers share it (`payment.account: "website"`, §4.2), else for each provider paid online. The replacement comes first, while the saved document is still the 1.x one its checks read; a repeat answers `replaced: false`. Any refusal below stops the move before anything is written, with a plain list (`move-refusal.json` beside the journal).

## 3. The conversion facts

A JSON file `conversion-facts/1`, kept **outside the website's public repository** (the operator store on the team's computer, or the team's private notes). It holds only business facts the website already publishes; it never holds a customer's details.

```json
{"facts": "conversion-facts/1",
 "provider_word": {"en": "…"},
 "offer_word": {"en": "…"},
 "providers": {
   "<provider id>": {
     "names": {"en": "…"},
     "seller": {"legal_name": "…", "phone": "+91…", "email": "…", "address": "…" | null,
                "gstin": "…" | null, "receipt_prefix": "…"},
     "direct_note": {"en": "…"},
     "contact": {"whatsapp": {…}, "phone": {…}, "email": {…}, "map": {…}}
   }},
 "sources": {"<fact path>": "where it was read: the page, the file, or the document member"}}
```

**The list of facts** (each required unless marked; each fact present needs its source in `sources`, keyed by its path: `provider_word.en`, `offer_word.en`, `providers.<id>.names.en`, `providers.<id>.seller.<member>` for each of the six members, `providers.<id>.direct_note.en`, `providers.<id>.contact`):

| Fact | Needed for | Source on a live website |
| --- | --- | --- |
| each provider's display name (`names.en`, 1–80 characters) | `providers[].names`, the pack's `people` | the website's own pages; version 2: the resource's `name` |
| the provider word (1–40) | `provider_word` | the website's wording ("doctor", "astrologer", …) |
| the `offer_word` (1–40) | format 3 requires it even with no offers | the website's wording; a neutral word when it has no offers |
| seller legal name, phone (`+<country><number>`), email (lower case) | numbered receipts (`seller`) | the contact and policy pages; the 1.x `sender` |
| seller address | receipts | the contact page, or `null` |
| GSTIN | receipts | the policy pages, or `null` |
| receipt prefix (1–4 capital letters, format 3's rule) | receipt numbers | chosen once per provider; never reused across providers |
| `direct_note` (1–80, no phone, email or link) | **every provider** (corrected at the build: format 3's document requires it of every provider, `settings.py` `_provider_payment`); shown only while she is paid directly | where to pay, as the website says it, or would say it |
| `contact` (optional) [CR-M10] | the provider's profile `contact` lines, exactly the profile's four lines in its own shape (041 `provider_profile_valid`) | the lines the website shows for that person today (version 2: its `public_contacts` that belong to that person); absent: every line hidden, and her notices use her seller email |

The provider's `message_language` is not a fact: a converted website has `languages: ["en"]`, so it is `en`. The provider id is not a fact: version 1 gives `default`, version 2 gives each resource's own id.

**Missing or extra facts** refuse the conversion with the list: a required fact absent; a provider in the facts that the document does not have; a document provider missing from the facts; the former `payment_route` (chunk 04: both routes are kept, so it is no longer asked; it refuses with its own sentence); a fact without its source, or a source naming no fact; any member not listed above; a fact that breaks format 3's rule for it (each with its own sentence).

## 4. Mapping

### 4.1 Version 1 (one provider, paid online)

| Version 1 | Format 3 | Report |
| --- | --- | --- |
| (none) | one provider `default` (`format-3-gains.md` §4), `status: "active"`, `shown: true`, `booking: true`, `names` and `seller` from the facts, `message_language: "en"`, `payment` with `online: true` and the `direct_note` fact, `self_service` all off | added |
| `services[]` | each keeps its `id`, state, length, price and preparation, gains `provider_id: "default"` and `names: {"en": <name>}` (a name longer than format 3's 80 characters refuses) | mapped |
| `weekly_windows` | the provider's `hours` (profile row), each window with `start_grace_minutes: 0` and `extra_starts: []`. Version 1's windows already mean "works from start, stops at end", as format 3's hours do (043 `provider_windows`). **Refused:** a window ending at 24:00 (format 3 has no form for it) and two windows that touch on one day (format 3 refuses touching windows, and joining them would offer starts version 1 does not) | mapped |
| `horizon_days` | **`horizon_days + 1`** (corrected at the build): format 3 counts today as the first day (043 passes `horizon_days − 1` to the window search), version 1 counts the days after today. A version 1 value of 365 refuses (format 3's highest is 365) | mapped |
| `meeting`, `slot_step_minutes`, `notice_minutes`, buffers, `booking_verification`, `required_contacts`, `timezone`, **`email_budget`** [CR-M10] | the same members | kept |
| the change and cancellation rule the 1.x engine applies (`change_policy_mode` `legacy_notice`) | the provider's `cancellation` is `{"rule": "talk", "hours": null}`: visitors change or cancel by contacting the website, as on 1.x; `appointment_changes` stays absent, so the staff side keeps `legacy_notice` (its after-start cancel is lane D's change; its late-move limits stay) [CR-M7] | mapped |
| (none) | `site`: `online_payment: true`; `enquiry` on when the installation declares a surface of class `enquiry` (the 1.x contact form); every other switch off | added |
| `messages` and the 1.x email words | `messages.channels` email only (WhatsApp and SMS off until the owner switches one on, RD-81); the grid's email cells on for `booking_confirmation`, `booking_changed` and `booking_new` (1.x sends the owner a copy of every confirmation, change and payment review: under format 3 these are her notices), `enquiry_new` and `enquiry_received` while the contact form is on, and `booking_reminder` (the day-before reminder, chunk 04 B5: email on, WhatsApp and SMS off; `reminder_hours_before` absent, 24 hours); `team_copy: false` (1.x sends the team no copy); `daily_limit: 200`, `code_daily_limit: 50` (WhatsApp and SMS stay off, so they have no effect); the pack of §6 | mapped |
| (none) [CR-M10] | the members format 3 requires that version 1 lacks: `languages: ["en"]` (§6); `provider_word` and `offer_word` (facts); `location: null` (the meeting is not `in_person`); `display_duration: true` (the 1.x booking page shows every length: `browser/booking/experience-contract.mjs` `showDuration` answers true for version 1); `offers: []` | added |
| (none) | `lookup` absent: visitors find a booking by their name and phone, as on 1.x's own lookup pages (chunk 04 B3) | kept |
| (none) | no `resource_calendars` entry (`default` keeps the website's `calendar` resource, gains §8) | – |

### 4.2 Version 2 (several providers, in person)

| Version 2 | Format 3 | Report |
| --- | --- | --- |
| `resources[]` | one provider each, same `id`, `names` from the facts, active and shown (a version 2 resource has no state) | mapped |
| each resource's `weekly_windows` | her `hours`, grace minutes and extra starts kept, **each window's end moved later by her service length** (corrected at the build): version 2's end is the last start (038's window search offers starts up to end + grace), format 3's end is when she stops (a start is offered only while start + length ≤ end + grace). With one length per provider the same starts are offered. **Refused:** a provider whose services have different lengths, a provider with no service, a window that would end after midnight, and two windows closer than her length | mapped |
| `services[]` | keep their ids, gain `provider_id` (their resource) and `names` | mapped |
| `at_clinic` route alone | the provider's direct route (`payment.online: false`); `direct_note` from the facts; `site.online_payment: false` | kept |
| `online` route alone | `payment.online: true`; `site.online_payment: true` | kept |
| `online` and `at_clinic` | **both kept for every provider** (chunk 04 A1, RD-78): `payment.online: true` and `payment.direct: true`, the visitor chooses; `site.online_payment: true` (the online route is offered only while the account is ready, 077) | kept, both |
| one payment account (1.x keeps one per installation) | with the online route and more than one resource, every provider gets `payment.account: "website"`: the website's one account pays them all, as on 1.x (chunk 04 A3); one resource keeps it as her own (`account` absent). The move adopts it once, as the website's (§2) | added |
| (none) | no `direct_per_phone`: format 3 has no limit on direct bookings per number (chunk 04 A2, RD-80) | – |
| `horizon_days` | `horizon_days + 1`, as §4.1 | mapped |
| `meeting`, `location`, `display_duration`, `appointment_changes`, `slot_step_minutes`, `notice_minutes`, buffers, `booking_verification`, `required_contacts`, `timezone`, `email_budget` [CR-M10] | the same members | kept |
| `payment_methods` | the routes above (`at_clinic` → direct, `online` → online) | mapped |
| (none) [CR-M10] | `site`: `online_payment` while the online route is kept, `enquiry` as §4.1, every other switch off; `messages` as §4.1 but `team_copy: true` (1.x copies every doctor's notice to the team, 038 `copy_management_notification`); `languages: ["en"]`; `provider_word`, `offer_word` (facts); `offers: []` | added |

`resource_notifications`, `resource_calendars`, `public_contacts` and `schedule_management` are **members of the installation document** (`settings.py`), not of the business document, and format 3's document does not allow them; §5 says what happens to them [CR-M10]. Each person's contact lines in format 3 come from the `contact` fact (§3), never invented.

### 4.3 Anything else

A member of the saved document that neither table names (at the top level, in a service, in a resource or in a window) refuses the conversion with its path. Nothing is dropped silently. A saved document that is not a valid version 1 or 2 document refuses.

## 5. The installation document

`installation_changes` holds `committed` (the project file as the move writes it into `appointment-settings/project.json`) and the lists `removed_from_committed`, `added`, `dropped`, `kept`:
- **removed from the committed file:** `owners.agency_email` (RD-41): the loader `configuration.with_team_email` supplies it from the protected hosting value `BOOKING_TEAM_EMAIL` before parsing ([move-from-1x.md](move-from-1x.md)); the database keeps its stored copy (`stored_installation(changes, team_email)`, written through `operator_replace_installation`, 066: maintenance login only, refused unless the stored copy is exactly the one read, booking is closed, the installation id, origin and environment are unchanged and `resource_calendars` is unchanged), which every connecting tool compares with the loaded document;
- **added:** a `provider` database target (the web target's host, database, port and pooling, with `provider_login`); for version 1, **`resource_notifications.default`** = the installation's `sender.reply_to` (added at the build: 1.x sends the owner's copies there, and format 3 sends her notices, the payment review included, to her notification address);
- **dropped:** `schedule_management` (the room's keys replace it); every declared surface under an address 2.0 retires (`contracts/surfaces.json` `retired_prefixes`, except `retired_kept`), which answers as one the website never had;
- **kept:** `resource_calendars` as it is (it never gains `default`); `resource_notifications` and `public_contacts` as they are [CR-M10]. `resource_notifications` is a format 3 installation member and is kept for good: every format 3 email to a person goes to her entry (`email_messages.py:60, 111`), the teacher's notice of a course interest too (`contact_messages.py:43`), and each private calendar must equal its entry (`resource_calendar_map_valid`, 065). `public_contacts` is read only by the 1.x renderer, for the clinic's customers' emails about bookings made before the move (`email_messages.py:184-187`); it is kept with the other permanent readers of rows frozen under versions 1 and 2 (RD-69), for as long as such rows exist; every other member.

## 6. Messages (G6)

Built by `tools/format3/words.py`, for one website: its name, time zone, meeting kind, place and public phone lines are written into the words, as 1.x writes them into every email (a later change of any of these needs a new pack).

- `messages.channels`: email only. `languages: ["en"]`.
- The email grid: the cells 1.x sends today switched on (§4), and the day-before reminder's email cell (chunk 04 B5); every other cell off.
- **The pack** (format 1, `message_pack.parse` accepts it; email only): the kinds `booking`, `moved`, `cancelled` and `reminder` (to the visitor, state `pay`; `reminder` on the grid row `booking_reminder`, chunk 04 B5), `bookingTeacher`, `movedTeacher`, `cancelledTeacher` (to her and the team's copy, states `pay` and `email`), `paymentReview` (to her), `teamNotice` (to the team, state `form`), and the calendar words. Version 1 packs carry the online route only (a direct booking's email would refuse, never use wrong words); version 2 packs carry both routes, as 1.2.0-rc.4 words them.
- **On every line the pack controls, the English words equal the words 1.x renders today for the same message** (`email_messages.render_message` of 1.0.1-rc.5 and 1.2.0-rc.4): each email's plain text (`plain` part) is 1.x's text, line for line; the format 3 frame shows the same lines (the heading, the facts table, the button, one paragraph, the footer). The value forms are format 3's: the amount (`INR 2,100`, no paise when whole; 1.x `INR 2,100.00`), the time (`7 December 2026 at 9:30 AM (India time)`; 1.x zero-pads the day and the hour), and the booking number (`4827 1953`) where 1.x showed the booking's id.
- **Lines changed** (the report's words table, kind `changed`): the move's first line and subject (RD-49: "Your appointment is now on Thu 17 Dec, 9:30 AM.", "This appointment is now on …", "Appointment on … — <name>", the words lane G1 gives 2.0's version 1/2 renderer, except "AM"/"PM" in capitals because format 3 has one time form); "No further payment is needed." for 1.x's "This change does not request another payment."; the lines that sent the owner or doctor to the private studio, which 2.0 no longer has (RD-48): "Arrange this meeting directly with the customer.", "Join the online appointment: <link>", "Check this payment in the Razorpay account."; a moved Meet email carries its link (format 3 sends one email once the Meet is ready, C7) where 1.x said "Your meeting details will follow in a separate email.".
- **Lines added** (shortest wording that states the fact): in her notices the visitor's name, mobile (when the document asks for one) and email (when given), and in her cancellation the service and time (format 3 gives her every visitor detail); every team notice; the day-before reminder, which 1.x never sent (subject "Reminder: appointment on {newShort}", the heading "A reminder of your appointment on {newShort}." over the confirmation's lines, every line `added`); the calendar words (`gTitle` and `gDesc` keep 1.x's Google event words, "<name> consultation · <service>", with the booking number).
- **Not changed:** the format 3 structure (blocks, every visitor detail in the provider's email, calendar files, the seller footer). One renderer serves every format 3 booking.
- **No wording says who changed a booking** (RD-49). A contact correction sends the confirmation's words again with its calendar files (format 3 has no kind of its own for it); 1.x's line naming who updated the details is gone.
- **The report's table of differences:** each pack line with the 1.x words and the format 3 words side by side, marked `same`, `added` or `changed`, the three value forms, and every 1.x message kind with the format 3 kind it becomes (`booking_details` and `booking_receipt` become the one confirmation, C8).
- The pack's `facts.officer` (the complaints officer line) is used by no converted word; it holds the first provider's seller name and email. `people` holds each provider's display name.

## 7. The report

Two files with the same content, written by the move tool next to its intent journal (outside the public repository): `conversion-report.json` (`settings-conversion-report/1`) and `conversion-report.md`.

```json
{"report": "settings-conversion-report/1", "source_version": 1, "document_digest": "…",
 "fields": [{"path": "…", "action": "mapped|kept|added|dropped", "from": "…", "to": "…", "reason": "…"}],
 "words": [{"line": "…", "before": "…", "after": "…", "kind": "same|added|changed"}],
 "kinds": [{"before": "…", "after": "…"}],
 "counts": {"upcoming_bookings": {"<provider>": 0}, "open_reviews": 0, "google_resources": {"<resource>": "<state>"}, "payment_account": "<state>"}}
```

The report holds **no personal data**: no customer names, phones, emails or booking references; no key, token or address. `fields` names member paths and reasons, never values; the words table shows the website's own name, place, address, map link and public phone lines as `{brand}`, `{place}`, `{address}`, `{directions}`, `{publicPhone}` and `{publicLabel}`.

## 8. Proofs (built 3 December 2026)

- **Free starts** (`tests/test_sql_format3_convert.py`, on the 2.0 engine; `tests/test_move_from_1x.py`, on databases made by 1.0.1-rc.5's and 1.2.0-rc.4's own tools): for every fixture, the format 3 engine offers exactly the same free starts per service and day as the version 1 or 2 engine on the same calendar, over 60 days, with bookings and a closure in place. Breaking the horizon or the end shift makes them fail.
- **Email words** (`tests/test_format3_words.py`): 1.x's emails rendered by the 1.x releases' own code, in their own folders, equal the pack's `before` words line for line; the format 3 email made from the pack says exactly the pack's lines; the value forms differ only as §6 says.
- **Upcoming bookings** keep their claims, providers, prices and payment states (both proof modules compare the rows before and after); the report's counts are read from the database.
- **Determinism and refusals** (`tests/test_format3_convert.py`): the same inputs give byte-identical outputs; each refusal of §3, §4 and §4.3 has a test.

## 9. Fixtures

`tests/fixtures/conversion/` (lane C), each holding the saved document, the installation, the facts, the counts and the provider login: `one-provider-meet-six.json` (version 1, Google Meet, six services, a per-question service, a disabled one, a contact form), `one-provider-meet-five.json` (version 1, five services, Saturday's short window, no contact form, no contact lines), `clinic.json` (version 2: two providers, grace 30 and extra starts, in person, `online` and `at_clinic` (both kept, on the website's one account), staff discretion, `public_contacts`, `resource_notifications`, `resource_calendars`, `schedule_management`). Each copies a live kind of website's **shape** (keys, counts, windows, grace minutes, extra starts, prices, id patterns) with neutral invented names and invented facts. No fixture names a client.
