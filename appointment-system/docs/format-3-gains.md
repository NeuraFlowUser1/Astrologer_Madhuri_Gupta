# Format 3 gains — contract

Written 2 December 2026 at step R of chunk 02 ("every kind of business"). Status: **built** (migrations 065–068 and the converter, landed 3 December 2026; "today" below means the engine as it stood before chunk 02, migrated to 064). Reviewed 2 December 2026 (the team's review record, outside this package); its fixes are marked `[CR-…]`. This file is the single source of truth for what the format 3 document, the engine and the public read gain in chunk 02 (G1 to G10), and, in §16, in chunk 04 ("everything every website needs", G11 to G24, migrations 076–082, 15 December 2026). The team's build map (outside this package) says who builds each part, in which file and in which order. The converter's own contract is `settings-conversion.md`.

**Where things are:** the migrations are in `engine/appointment_system/migrations/` of this release folder. "Running definition" means the function's text on a database migrated to the last file before the one that re-makes it, read with `pg_get_functiondef`; the file:line given below is where that text was last written in the files on 2 December 2026, checked against the live catalogue of a target migrated to 064.

## 0. Rules for every gain

1. **Every new member is optional.** Absent means today's behaviour, so a format 3 document stays `"version": 3` and every document saved before chunk 02 stays valid. An answer for a document without the new members is byte-identical to today's (free starts, readiness, checkout, public read).
2. **Both layers.** Every rule below is enforced in Python (`BusinessSettings.parse` and the request models) **and** in SQL (`validate_business_v3` and the functions named), with shared vectors in `tests/fixtures/format-3-gains/` read by both layers' tests.
3. **One owner per re-made function.** Each function below is re-made in exactly one file of 063–068 (§12). Later files reach shared behaviour only through the hooks of §13, whose signatures are frozen here.
4. **From the running definition, with only the named change,** and a comment naming the source.
5. **Refusals keep the engine's existing codes** where one fits (`invalid_request`, `promise_changed`, the settings save's own refusal); new codes are listed with each gain and added to the plug's engine-answer sets by request.
6. **Nothing in this package names a client, the team's company, its domain or the room's address.** Fixtures copy each kind of website's settings shape with neutral invented names.

## 1. The new members at a glance

| Member | Gain | Shape | Who may change it through the plug |
| --- | --- | --- | --- |
| `services[].meetings` | G1 | non-empty ordered list, unique, of `google_meet`, `phone`, `in_person` | master only, with `fees.save` [CR-M3] |
| `services[].location` | G1 | `{name, address, maps_url}`, today's location rules | master only, with `fees.save` [CR-M3] |
| `direct_per_phone` | G3 | removed by 078 (chunk 04 A2, RD-89): 076 refuses it | – |
| `site_catalogue` | G9 | list of switches (§10) | each entry's `on`: `website.save` with `website.change`; entries added, removed, reworded or reordered: master only (§10.4) [CR-M3] |
| `reviews` | G9 | list of reviews (§10) | each review's `shown`: `website.save` with `website.change`; reviews added, removed, reworded or reordered: master only (§10.4) [CR-M3] |
| `languages` (and every words map) may hold `hi-Latn` | G14 (chunk 04) | 1–3 of `en`, `hi`, `hi-Latn` | master only, with `website.save` (as before) |
| `providers[].payment.direct`, `providers[].payment.account` | G11, G13 (chunk 04) | boolean; `"own"` or `"website"` | master only, with `website.save` (as the rest of `payment`) |
| `lookup` | G16 (chunk 04) | `"name_phone"` (absent) or `"code"` | `website.save` with `website.change` |
| `ages` | G17 (chunk 04) | `{"asked": boolean, "adult_from": 12–21}` | `website.save` with `website.change` |
| `messages.grid.booking_reminder`, `messages.reminder_hours_before` | G18 (chunk 04) | a grid row of three channel switches; 2–72 (absent: 24) | master only, with `website.save` |
| a closure's `public` part | G19 (chunk 04) | `{"kind": "away"}` or `{"kind": "closed", "names": {…}}` | `bookings.close_time` with `bookings.change` (client staff: own person, `away` only) |

The plug's member table for every other member of the document is the room map's §9.3 (outside this package); each member belongs to exactly one save action [CR-M3].

The plug's client projection (`plug_settings_projection`, 063; its Python twin in `owner_operations.py`) is a list of allowed members, so G1's and G3's members are neither shown to nor taken from a client role without any change. Only G9 changes the projection and the merge (§10.4).

## 2. G1 — meeting kinds per service

**Values.** `google_meet` (video, needs the provider's calendar), `phone` (the provider calls the visitor's mobile at the booked time), `in_person` (at a location). The website-level `meeting` keeps its three values (`internal`, `google_meet`, `in_person`).

**Rules (settings):**
- `services[].meetings` absent: the service offers the website's `meeting`, exactly as today.
- Present: non-empty, at most 3, unique, each one of the three kinds. `internal` is never a member value.
- A service whose kinds include `in_person` carries `location`, or the website's `location` must exist; otherwise the save is refused (`location` names the missing member). `location` on a service that does not offer `in_person` is refused.
- **The website's `location` [CR-S12]:** today it must be `null` unless the website's `meeting` is `in_person` (`settings.py:206-221`, and its SQL twin). It is now allowed when the website's `meeting` is `in_person` **or** any service's `meetings` includes `in_person`, and still refused otherwise; changed in both layers (`settings.py` `_location`, `validate_business_v3`).
- A document in which any service offers `phone` must list `phone` in `required_contacts` (the provider cannot call without a mobile).
- The message pack must hold the words of every kind any service offers (G1 adds the pack lines; a missing line refuses the pack save and names the line).

**Checkout.** The body gains `meeting` (string):
- the service offers more than one kind and `meeting` is absent → `meeting_required` (422);
- `meeting` is sent for a service offering one kind, or names a kind the service does not offer → `invalid_request` (422);
- the kind is offered but not bookable now (§2, readiness) → `meeting_unavailable` (409);
- the quote was made for another kind → `promise_changed` (409).

**The chosen kind is written into the frozen snapshot's existing `meeting` member** (one value, never the list), and the location used (the service's or the website's) into its existing `location` member when the kind is `in_person`. So every existing reader of `service_snapshot->>'meeting'` (cancel, move, the delivery lanes, receipts, lookup, the calendar file) stays correct unchanged; `phone` behaves as `internal` in every branch that tests `google_meet` or `in_person`, and only its words differ. A move keeps the booking's kind.

**Readiness per kind.** `google_meet` is ready when the provider's calendar grant is current (through `provider_calendar_resource`, §8); `phone` and `in_person` need nothing beyond what a provider needs today (her payment route). A service is bookable while at least one of its kinds is.

**Public read.** For a service carrying `meetings`, the service entry gains `meetings: [{"kind": …, "bookable": true|false}]` in the document's order; a service without `meetings` gets no new member (byte-identical answers). Per-service `location` is served where today's website `location` is served.

**Messages.** Messages, calendar files and both languages' pack words follow the chosen kind. The Meet lane (`booking_calendar` with a Meet) runs only for `google_meet`.

## 3. G1b — in-person visits copied to the provider's own calendar

Under format 3, when `resource_calendars` maps a provider id, an `in_person` booking with that provider queues 040's private copy (booking reference and times only; no visitor details, no Meet, no attendee) and completes it through the same private-copy branch. Without a map nothing is queued and booking is unaffected.
- `resource_calendar_map_valid` (046:18, re-made in 065) admits format 3 provider ids (active or draft providers of the saved document), **never `default`**. Before chunk 02 it refused a private calendar map on format 3 ("until P2"), and the settings save calls it (`company_save_settings`, 064:355-357, and its re-make in 066), so 065's re-make lifts the refusal for format 3 only.
- A map entry never changes a `google_meet` booking: the Meet lane keeps using `provider_calendar_resource`.

## 4. G2 — the legacy provider id `default`

**Rule.** A document may list a provider `default` only when (a) the save is the one-way version 1 → 3 save from a saved **version 1** document, or (b) the saved format 3 document already lists `default`. A new website can never choose it. A `default` profile row (`provider_profiles`) may exist only while the saved document lists `default`.

**Python.** `settings.py` keeps refusing `default` in `_provider` unless parsing is told otherwise: `BusinessSettings.parse(value, *, allow_default=False)`. The loader of the saved document passes `True` (the database already accepted it); a save passes `settings_legacy.default_allowed(saved, new)` (§13). The version 2 check at `settings.py:628` is not changed.

**Every call site, named [CR-M9]** (a converted one-provider website lists `default`, and its bootstrap `business-settings.json` is the converted document, so a missed call site stops it from starting or saving):

| Call site | Owner | Passes |
| --- | --- | --- |
| `configuration.py:57` (the bootstrap document at start-up) | C (done) | `allow_default=True` (a loader; the database's `settings_provider_valid` still guards every save) |
| `tools/install/package.py:177` (the package's own check of its settings files) | C (done) | `allow_default=True` |
| `owner_operations.parsed_settings(document, saved=None)` (every plug settings save: `fees.save`, `website.save`; `plug_actions._document_save` passes the saved document) | G2 (done, G2-2, G2-3) | `allow_default=settings_legacy.default_allowed(saved, document)` |
| the converter (`tools/format3/convert.py`) | C (done) | `allow_default=settings_legacy.default_allowed(saved, document)` |

A test per call site: a converted one-provider document starts, packages and saves through the plug; a new document listing `default` is refused at the save.

**SQL (066).** `provider_profiles_provider_id_check` (041:15) is replaced by the id pattern alone, and the rule moves into `settings_provider_valid` (running definition 052:178) and the profile save. The rule itself is `settings_default_allowed(p_saved jsonb) RETURNS boolean` (IMMUTABLE, owner-only; Python's twin `settings_legacy.default_allowed`): a saved version 1 document, or a saved format 3 document whose `providers` list holds an object with `id` `default`; the version must be a JSON number written `1` or `3` (1.0, "1" or true is none, as Python's `type(v) is int`). `settings_provider_valid` refuses `default` unless `settings_default_allowed(current_business())`; it reads the saved document, so it is STABLE, and `settings_providers_valid` (041:202) is altered STABLE (text unchanged). Every save and `configure_installation` judge through it, so a converted website's bootstrap passes and a new website's is refused. The profile save's body refuses `default` while the saved document does not list it (`unknown provider`). `resource_schedule_starts`' `default` branch (043:93) is for version 1 only and judges a format 3 `default` correctly (format 3 goes through `provider_timing` and `provider_profiles`): **not changed**. 044:174 is a comment, not code: **not changed**.

**Test:** the converter's operator saves write the `default` profile row and its hours; a new document listing `default` is refused in both layers; a version 2 saved document converted with a `default` provider is refused.

## 5. G3 — open direct bookings per phone

`direct_per_phone`: removed by chunk 04 (RD-89): 076 refuses a document carrying it, and 078 drops `direct_open_limit` and the count and lock of the direct checkout and the contact correction; `direct_limit_reached` is no longer an answer. Before: integer 1–10, absent meaning 2 (rule E3).

## 6. G5 — the general contact message under format 3

The email-code enquiry (`/api/contact/start`, `/status`, `/resend`, `/verify`) is admitted on format 3 as a message **to the website** (no provider), while `site.enquiry` is on; with it off, the four routes answer as they do today for a website without the contact form. Course interests stay the protocol for a named teacher.
- **SQL:** `refuse_format_3_enquiry` (041) is re-made to refuse format 3 only when `site.enquiry` is off. Its five callers (`start_enquiry`, `api_start_enquiry`, `resend_enquiry`, `api_resend_enquiry`, `verify_enquiry`) are **not** re-made.
- **Python:** the search for `refuse_format_3_enquiry` and `settings_format_old` under `engine/` finds no route refusal of its own (`settings_format_old` is the plug's code only); the database's `P0422`, answered `503` by the routes, is the one answer.
- **Notices** go by email where they go today, in version 1's words (`contact_messages.render_contact_message`). Under format 3 the two emails follow the document's lines, exactly as a course interest's do: `entry_verify_enquiry` (001:4492) is re-made in 066 so the visitor's thank-you (`acknowledgement`) is queued only while the read lists email for `enquiry_received`, and the website's notice (`practice_notice`) only while `messages.channels.email` and the `enquiry_new` email cell are on and email is ready. The Sheets copies as before; versions 1 and 2 queue all four, as before (ruling G2-R).
- **Inbox:** the message shows in owner-scope inbox lists only (it belongs to no provider); a provider session never sees it.

## 7. G6 — email-only messages in today's words

Built by the converter (`settings-conversion.md` §6). The engine adds nothing for it: format 3 keeps one renderer, the pack controls the words, and the structure (blocks, every visitor detail in the provider's email, calendar files, the seller footer) is unchanged.

## 8. G7 — Google continuity for a converted one-provider website

On a format 3 website whose saved document lists provider `default`, that provider's calendar **is the website's existing `calendar` resource, with its `client` role**. The stored grant, its ciphertext, its owner and its resource list are never changed; `resource_calendars` never lists `default`.

**Hooks (§13):** `provider_calendar_resource(provider)` answers `calendar` for `default`, `calendar_<id>` otherwise; `calendar_provider(resource)` answers `default` for `calendar` **only while the saved format 3 document lists `default`**, the id for `calendar_<id>`, NULL otherwise. Python twins in `google_oauth.py`.

**Every place format 3 builds or tests a provider calendar name** (catalogue search, §14), and what changes:

| Place | Running definition | Today | Change |
| --- | --- | --- | --- |
| `public_read_provider_ready(jsonb,text)` | 054:344 | `'calendar_'\|\|p_provider` | use `provider_calendar_resource` |
| `entry_finish_google_delivery(uuid,uuid,text,text,text,text,integer,text)`, Meet branch | 053:852 (line 880) | `google_resource_owner('calendar_'\|\|resource_id)` | use `provider_calendar_resource` |
| same function, in-person private-copy branch | 053:852 (line 874) | `'calendar_'\|\|resource_id` | none (guarded by `resource_calendars`, which never lists `default`) |
| `capture_in_person_calendar_revision()`, `enqueue_in_person_calendar_revision()` | 040:327, 040:345 | `'calendar_'\|\|resource_id` | none for G7 (same guard); G1b may re-make them |
| `plug_providers(text)` | 063:354 (line 371) | `'calendar_'\|\|id` | use `provider_calendar_resource` |
| `resource_connection_status(text,text,text)` | 063:513 (line 527) | `~ '^calendar_'`, `substr(resource,10)` | use `calendar_provider` |
| `mark_expired_calendar_connections()` | 047:88 | `~ '^calendar_'` | use `calendar_provider(...) IS NOT NULL` |
| `finish_resource_consent(text,text,text,uuid)` | 047:20 | `~ '^calendar_'` (refresh the public read) | same |
| `finish_google_resource_refresh(…)` | 047:49 | `~ '^calendar_'` (three tests) | same |
| view `recovery_due_work` | 055:1097 (line 1203) | `~ '^calendar_'` (grant refresh due) | same |
| `google_resource_owner(text)`, `resource_scopes_valid(text[],jsonb)`, constraint `google_resources_resource_check` | 040 | the `calendar_<id>` pattern | none (`calendar` already maps to the client owner and scopes) |

**Python places** (search of `engine/`, `tools/`, `worker/`, `browser/`):

| Place | Change |
| --- | --- |
| `provider_meeting.py:60-73` `meeting_resource` | resolve through the Python twin; `default` needs no `resource_calendars` entry |
| `provider_calendar.py:20-32` `ProviderCalendar.__init__` | accept `calendar` with role `client` for provider `default`, and the 1.x grant's own resource list: it may be `("calendar",)` **or `("calendar", "client_sheet")`** (a combined 1.x grant, `google_oauth.py:90`); today it requires exactly `(resource,)`. **Narrowly [CR-S13]:** only for resource `calendar`, role `client`, the grant's resources exactly one of those two lists, and only while the saved document lists `default` (`calendar_provider`); every other resource keeps today's exact `(resource,)` rule. The request guard (only the declared owner's events URL) is unchanged, so the wider token reaches nothing more |
| `owner_operations.py:305-318` (`describe`) | label `calendar` as provider `default`'s calendar when `calendar_provider` says so |
| `google_oauth.py:47-50` `resource_roles`, `:88`; `google_resources.py:137`; `in_person_calendar.py:24` | none (`calendar` → `client` exists; the `calendar_` refusal for older grant formats does not touch `calendar`; the private copy never sees `default`) |

**Proof:** with the engine's pretend Google, on a website moved from a 1.x database holding a `calendar` grant in its 1.x format (single and combined), a new booking gets its Meet on that calendar with no new approval; readiness, `plug_providers`, the connection status and the expiry marking name provider `default`. Also [CR-S13]: a lapsed combined grant re-approved through `connections.link` for `calendar` gives a grant for `calendar` alone, Meets work again, and the spreadsheet's own lapse shows on its own row until it is re-approved.

**What G7 overturns [CR-S13]:** `format-3-meet.md` (line 123, decision D16) says format 3 never uses the owner's calendar for a Meet. For a converted one-provider website (provider `default`) it now does, and only there; G1 records this in that document.

## 9. G8 and G10 — the conversion's operator saves and the payment account

**G10.** Maintenance login only; actor `operator`; each runs the body its company function runs, split as 061 split `control_command` (`control_command_body`):

| New function | Body it calls | Company function (keeps its signature and answers) |
| --- | --- | --- |
| `operator_save_settings(p_operation uuid, p_document jsonb, p_reason text) → jsonb` | `company_save_settings_body(principal, …)` | `company_save_settings` (running definition **064:346**) |
| `operator_save_profile(p_operation uuid, p_provider text, p_profile jsonb, p_reason text) → jsonb` | `save_provider_profile_body(principal, …)` | `save_provider_profile` (041) |
| `operator_save_pack(p_pack jsonb, p_reason text) → jsonb` | `configure_message_pack(jsonb,text)` (053:217) itself: it checks no caller of its own (owner-only by grant), so it is not split | `configure_message_pack` (unchanged) |
| `operator_replace_installation(p_old jsonb, p_new jsonb) → jsonb` (build map 09 row C-R; the move tool's step 6) | `configure_installation_checks(p_new, current_business(), true)`, split from `configure_installation` (running definition **041:747**) | `configure_installation` (keeps its signature, checks and answers) |

Every other login is refused (`require_registered_caller`); a test proves it for each login. A replay of the same operation (actor `operator`, same document or profile, same reason) answers its first result; otherwise the current revision is the expected one.

`operator_replace_installation` answers `{installation_id, replaced: true}`, or `replaced: false` when the stored copy is already `p_new`. In order it refuses: `p_new` failing configure_installation's checks (their own refusals); `P0409 installation is missing`; `P0409 booking must be closed` (`enabled` or `requested_enabled`); `P0409 installation changed` (the stored copy is not exactly `p_old`); `23514 installation identity cannot be replaced` (installation id, origin or environment differ); `P0422 calendar mappings must match existing resources and preserve saved owners` (`resource_calendars` differs: `configure_resource_calendars` stays its one writer). It updates `specification` and `project_id`, then refreshes the read. Python's twin is `settings_legacy.installation_replacement` (§13).

**G8.** `operator_adopt_site_account(p_provider text) → jsonb` (maintenance only) records the website's 1.x account (merchant, mode and version from `intake_settings`) as that provider's active account, through `configure_provider_payment_account_body(principal, …)` split from `configure_provider_payment_account` (049). It never reads or writes a key; the key values move to `BOOKING_RAZORPAY_PROVIDER_<ID>` at the move (outside this package's code). Bookings made before the move keep their own receipts; later ones get numbered receipts.

## 10. G9 — the website's switches and reviews (shape)

Built in 067 (lane G3); the detail is `format-3-site-catalogue.md`. Each member is absent or a list of **at least one** entry: leaving it out is the one way to say "none" (an empty list is refused).

### 10.1 `site_catalogue`
At most 40 entries `{key, group, label, off_text, on}`:
- `key`: `^[a-z][a-z0-9-]{0,39}$`, unique;
- `group`: one of `booking`, `contact`, `content`, `offers`, `other` (`site_catalogue.GROUPS` and its SQL twin);
- `label`: `{lang: text}` for every document language, 1–80 characters;
- `off_text`: `{lang: text}` (1–300 characters) or `null`;
- `on`: boolean.

### 10.2 `reviews`
At most 60 entries `{id, name, place, text, stars, shown}`: `id` the settings id pattern, unique; `name` 1–80 characters; `place` 1–80 characters or `null`; `text` `{lang: text}` for every document language, 1–600 characters each; `stars` 1–5 or `null`; `shown` boolean.

### 10.3 Size, public read
**The words budget (G3's finding, 3 December 2026):** each item's own limits alone allow about 248,000 bytes (60 reviews of 600 Hindi and 600 English characters are 182,000), past the document's 131,072. So together the two members' words (every `label`, `off_text`, `name`, `place` and review `text`, every language) take at most **65,536 bytes as written in the document** (UTF-8 with JSON's escapes; SQL: `octet_length(value::text)-2` of each jsonb string). The two members then take at most about 80,500 bytes, about 50,500 stay for the rest, and the largest document the rules admit (every count, length and the budget at its limit, Hindi and English; `catalogue.json`'s `largest`) is accepted by both layers under 131,072 bytes in both measures. Refusal field: `catalogue_size`.

**The public read** serves, through the hook `public_catalogue_members` (§13), only the members the document has: `site_catalogue` as `{key: {on, off_text}}` (the words for "off" only while the switch is off) and `reviews` as the shown reviews in order, without `shown` (`format-3-site-catalogue.md` section 3). The read's revision follows every change (today's cache).

### 10.4 Permissions (settled by the audit, RD-57; room map §9.3) [CR-M3]
Both members are saved with `website.save`. A client key with `website.change` may change each `site_catalogue` entry's `on` and each review's `shown`, and nothing else in them; adding, removing, rewording or reordering entries is the master's only. A key with `website.see` reads both members whole (the website's own words). These three functions and their Python twins change together in 067: `plug_settings_sections` (062, as lane P leaves it after the regrouping), `plug_settings_projection` and `plug_settings_merge` (063); Python: `plug_features.py` and the client lists and merge in `owner_operations.py` (through `site_catalogue.py`, §13), with shared vectors.

## 11. RD-48, RD-49, RD-50 in this contract

- **RD-48** changes nothing here (the plug's sign-in is lane P's, `room-plug.md`).
- **RD-49:** no gain adds wording that says who changed something. The cancellation note is dropped (RD-50; the plan's §28.3), so no gain carries it [CR-S7].
- **RD-50:** closures and cancelling are changed in 063 (build map 09, lane D), not here. G1 does not re-make the cancel or move functions (the chosen kind lives in the snapshot's `meeting`, §2).

## 12. Every re-made SQL function and its one owner

063 is edited in place (RD-48 opened 061–064, applied on no database, for in-place edits); 065–068 are new files. "Hook" = created here, re-made once by the file named.

| Function / object | Running definition | Owner file (lane) |
| --- | --- | --- |
| `validate_business_v3(jsonb)` | 054:670 | 065 (G1) |
| `settings_service_valid(…)` | 052:205 | 065 (G1) |
| `entry_reserve_checkout_v3(uuid,uuid,text,text,jsonb,jsonb)` | 054:393 | 065 (G1) |
| `entry_studio_support_change(text,text,text,uuid,uuid,integer,text,text,text,text,text)` | 054:746 | 065 (G1) |
| `public_read_provider_ready(jsonb,text)` | 054:344 | 065 (G1) |
| `public_read_body(jsonb,boolean,jsonb,boolean)` | 056:241 | 065 (G1) |
| `booking_terms_v3(jsonb,jsonb,integer,jsonb)` | 052:234 | 065 (G1) |
| `booking_snapshot(uuid)` | 052:330 | 065 (G1) |
| `booking_receipt_facts(bookings,timestamptz)` | 056:96 | 065 (G1) |
| `service_quote(jsonb,text,integer)` | 038:231 | 065 (G1), only if it misjudges a kind list |
| `queue_format3_booking(uuid,text,jsonb,text)`, `hold_format3_confirmation()` | 053 | 065 (G1) |
| `entry_claim_email_delivery()` | 053 | 065 (G1) |
| `entry_finish_google_delivery(…,text)` (8 arguments) | 053:852 | 065 (G1) |
| `capture_in_person_calendar_revision()`, `enqueue_in_person_calendar_revision()`, `resource_calendar_map_valid(jsonb,jsonb)`, `configure_resource_calendars(text,jsonb)` | 040:327, 040:345, 046:18, 042:414 | 065 (G1), as G1b needs |
| `mark_expired_calendar_connections()` | 047:88 | 065 (G1) |
| `finish_resource_consent(text,text,text,uuid)`, `finish_google_resource_refresh(…)`, `resource_connection_status(text,text,text)` | 047:20, 047:49, 063:513 | 065 (G1) |
| view `recovery_due_work` | 055:1097 | 065 (G1) |
| `plug_providers(text)` | 063:354 | 065 (G1) |
| `entry_observe_payment(…)`, `staff_items(text)` | 036:409, 001:5787 | 065 (G1), only if they misjudge a chosen kind (checked, recorded either way) |
| `public_read_promise(jsonb,boolean,jsonb,jsonb,jsonb)`, `public_read_provider(jsonb,boolean,jsonb,jsonb,jsonb)` | 054, 056 | 065 (G1): a service is promised while one of its kinds is ready and promises its `meetings`; its read entry lists its kinds and its own place |
| `message_booking_facts(bookings,jsonb)`, `message_state(jsonb,jsonb)` | 053 | 065 (G1): the state key `meeting` (`meet`, `phone`, `visit`) |
| `plug_open(…)` (22 arguments) | 062 (as lane P left it) | 065 (G1): build map requests P9 (`provider_calendar_resource`) and B1 (`site.retry`'s item check); the security review's L3 (the lease keeps the key's effective features) |
| column `plug_leases.features` (the effective features `plug_open` last judged for the lease; none for the master) | new | 065 (security review L3) |
| `entry_public_policy_v3()` | 044:384 | 065 (G1): ruling W-R1, the policy's `read` is the public read's own body with its revision |
| `service_meetings(jsonb,jsonb)`, `meeting_ready(text,text)`, `meeting_location_valid(jsonb)`, `service_meeting_terms(jsonb,jsonb,text)`, `meeting_words_line(text)`, `message_pack_meeting_words(jsonb,jsonb)`, `refuse_pack_without_meeting_words()` (trigger `message_packs_meeting_words` on `message_packs`) | new | 065 (G1) |
| checked, **not** re-made (each reads the snapshot's one `meeting` value, which holds the chosen kind): `booking_snapshot`, `service_quote`, `queue_format3_booking`, `hold_format3_confirmation`, `entry_claim_email_delivery`, `capture_in_person_calendar_revision`, `enqueue_in_person_calendar_revision`, `entry_observe_payment`, `staff_items` | – | 065 (G1), recorded |
| constraint `provider_profiles_provider_id_check` | 041:15 | 066 (G2) |
| `settings_provider_valid(jsonb,text[])` | 052:178 | 066 (G2) |
| `refuse_format_3_enquiry(…)` | 041:313 | 066 (G2) |
| `company_save_settings(…)` → `_body` + wrapper | **064:346** (re-made there, not 041) | 066 (G2) |
| `save_provider_profile(…)` → `_body` + wrapper | 041:607 | 066 (G2) |
| `configure_message_pack(jsonb,text)` | 053:217 | not re-made (§9: `operator_save_pack` calls it as it is) |
| `configure_provider_payment_account(…)` → `_body` + wrapper | 049:135 | 066 (G2) |
| `operator_save_settings`, `operator_save_profile`, `operator_save_pack`, `operator_adopt_site_account`, `operator_replace_installation` | new | 066 (G2) |
| `settings_default_allowed(jsonb)` | new | 066 (G2) |
| `settings_providers_valid(jsonb)` (`ALTER … STABLE` only, text unchanged) | 041:202 | 066 (G2) |
| `entry_verify_enquiry(uuid,text,integer,text)` | 001:4492 | 066 (G2) |
| `configure_installation(jsonb,jsonb,boolean)` → `configure_installation_checks` + the rest | 041:747 | 066 (G2) |
| `settings_catalogue_valid(jsonb)`, `public_catalogue_members(jsonb)` | 065 (hooks) | 067 (G3) |
| `plug_settings_sections(jsonb,jsonb)` | 062 (after lane P's in-place edit) | 067 (G3) |
| `plug_settings_projection(jsonb)`, `plug_settings_merge(jsonb,jsonb,boolean)` | 063 | 067 (G3) |
| `plug_entry_keys(jsonb,text)` (a list's entry keys in order, or null: 062's `plug_section_ids` with the member named) | new | 067 (G3) |
| part B's helpers (room map §9.2), all new in 068: `studio_site_state` (both scopes), `studio_site_retry` (the `message_jobs` retry and provider-scope delivery retries [CR-S8]), `studio_move_times` [CR-M4], `plug_payments`, `plug_money_to_do`, `plug_payment_lines`, `plug_payment_figures` (the refund to-do read over 063's `booking_refund_items` [CR-M5]), `plug_refund_close` (ruling P-R2), `plug_inquiries`, `plug_booking_search`, `plug_search_text`, `plug_payment_accounts`, `plug_message_failed` | new | 068 (B) |
| constraint `staff_access_events_what_check` (`searched`, and any value part B's reads need: `inquiry_opened`, security review L4), constraint `staff_access_events_shape` and column `staff_access_events.request_id` (the inquiry an `inquiry_opened` record names) | 060:53, 060:60 | 068 (B) only [CR-S14] |
| constraint `staff_reviews_item_key_check` (`message:` items, a retried message's operation) | 001 | 068 (B) |
| `privacy_trace_rows`, `privacy_remove_day` (only to add the closed refund items, 063's `booking_refund_items`; 068 adds no table, D6) | 064 (after lane P's in-place edit) | 068 (B) [CR-S16] |
| `studio_resolve_time`, `studio_action_result`, `entry_studio_action_result` (no action and no function body calls them; rulings P-R1, B-R 2, B4-R) | 064, 064, 063 | dropped by 068 (B) |
| `entry_studio_appointment_cancel(text,text,text,uuid,uuid,integer,text)` (a client's "Didn't take place" at most 30 days after the start, `cancel_too_late`; security review L1), `studio_calendar_close_resource(…)` (a format 3 replay that lists anyone writes `ranged`; L4), `staff_appointment_answer(jsonb,uuid)` (a client's `can_cancel` only up to 30 days after the start; the re-check's N2) | 063 (as lane D left it; its text is pinned in `tests/test_migration_ownership.py`) | 068 (security fixes) |
| grants of `studio_time_context`, `control_obligation_summary`, `company_save_business_settings` (no caller; security review L2) | 064 | revoked by 068 (security fixes) |
| `studio_calendar_close_resource`, `studio_calendar_reopen`, `entry_studio_calendar_reopen`, `entry_studio_calendar_list`, `studio_calendar_range` [CR-S5], `entry_studio_appointment_cancel`, `staff_booking_facts` (and `entry_studio_appointment_reschedule` if needed); `plug_team_closure` dropped | 063, 063, 063, 063:547, 063:584, 060:688, 060:451 (060:576) | 063 in place (D) |
| `format3_messages_booking()` (the trigger function of `zz_format3_messages_booking`) [CR-M6] | 053:727 | 063 in place (D) |
| the closure-gap trigger function on `slot_claims` [CR-M8] | new | 063 in place (D) |
| `staff_appointment_answer(jsonb,uuid)` | 060:481 | 063 in place (D) |
| `plug_calendar_item(uuid)`, `plug_calendar_listed(timestamptz,uuid,text)`, `plug_master_scope(jsonb)`, `closure_booked(jsonb,text[],timestamptz,timestamptz)`, `close_vacated_time(text,tstzmultirange)`, `close_vacated_booking_time()` (trigger `zz_close_vacated_booking_time`) | new | 063 in place (D) |
| table `booking_refund_items`; columns `resource_closure_actions.providers`, `resource_closure_actions.reopened_providers` | new | 063 in place (D) |

(The `cancellation_note` hook is gone with the note [CR-S7].)

**After chunk 02.** This table is chunk 02's record of 065–068 and is closed. Chunk 03 re-made several of these functions again in its own migrations 069–075, each once and from its running definition, with its one owner in chunk 03's build map (§11) and the same one-owner check (`tests/test_migration_ownership.py`): `entry_public_policy_v3` in 069 (the policy's booking part, ruling T-R); `save_provider_profile_body`, `entry_studio_support_change`, `plug_open`, `plug_booking_search`, `staff_booking_facts` (the receipt without its payment facts in provider scope, security review S-7) and `studio_site_state` (the failed-message list filtered to what the team member sees before its limit of 200, editor pass F-1) in 070 (a team member's own actions); `entry_studio_appointment_cancel`, `entry_studio_appointment_reschedule`, `studio_move_times` and `staff_appointment_answer` in 071 (`asked_by`, each booking's own change rule); `company_save_settings_body`, `configure_installation`, `entry_studio_calendar_list` and `studio_calendar_close_resource` in 072 (format 3 only, and the read's size limit). Migration 073 dropped eleven functions that served only settings versions 1 and 2, among them three rows above: `service_quote` (checked here, not re-made), `company_save_business_settings` and `studio_time_context` (their grants revoked by 068). 074 and 075 re-make no function of this table.

**The one-owner check in lane T [CR-S6]:** no function is created in two of 065–068, except the hooks of §13 (created by 065, re-made once by their named file); every function a 065–068 file re-makes from 061–064 is listed above with its source (`plug_providers`, `resource_connection_status` from 063; `company_save_settings` from 064; `plug_settings_sections` from 062; `plug_settings_projection`, `plug_settings_merge` from 063; `privacy_trace_rows`, `privacy_remove_day` from 064); lane D's in-place edits of 063 never touch a function 065–068 re-make.

## 13. Hooks (frozen signatures)

Every SQL hook is `SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp`, owner `appointment_system_owner`, closed to `PUBLIC` and granted to no login.

| Hook | Created by | Final form |
| --- | --- | --- |
| `direct_open_limit(p_spec jsonb) RETURNS integer` IMMUTABLE | 065 | removed by 078 (chunk 04 A2, RD-89; was 065: `direct_per_phone`, else 2) |
| `provider_calendar_resource(p_provider text) RETURNS text` IMMUTABLE | 065 | 065: `calendar` for `default`, else `calendar_`‖id |
| `calendar_provider(p_resource text) RETURNS text` STABLE | 065 | 065 (§8) |
| `settings_catalogue_valid(p_spec jsonb) RETURNS boolean` IMMUTABLE | 065 (true only when both `site_catalogue` and `reviews` are absent) | 067: §10's rules and the words budget |
| `public_catalogue_members(p_spec jsonb) RETURNS jsonb` IMMUTABLE | 065 (answers `{}`; `public_read_body` merges it) | 067: the served members of §10.3 |

**Python** (G1 adds the call lines at its first merge; the owners write the bodies):

| Function | Module (owner) | Called by |
| --- | --- | --- |
| `default_allowed(saved: Mapping \| None, new: Mapping) -> bool` | `settings_legacy.py` (G2) | the settings save path and the converter, to set `allow_default` |
| `installation_replacement(stored: Mapping \| None, old: Mapping, new: Mapping) -> str` | `settings_legacy.py` (G2) | the move tool (C) before step 6, and the tests: `replace`, `unchanged` or `operator_replace_installation`'s refusal message |
| `validate_members(document: Mapping, languages: Sequence[str]) -> None` (raises the same error `settings.py`'s member checks raise) | `site_catalogue.py` (G3) | `settings.py` `BusinessSettings.parse` |
| `client_members(document: Mapping) -> dict`, `merge_client(saved: Mapping, sent: Mapping) -> dict` | `site_catalogue.py` (G3) | `owner_operations.py` (the client projection and merge) |
| `provider_calendar_resource(provider: str) -> str`, `calendar_provider(resource: str, document: Mapping) -> str \| None` | `google_oauth.py` (G1) | the Meet path, `ProviderCalendar`, `owner_operations.describe` |

## 14. Catalogue searches (2 December 2026)

**Files** (`grep` over `engine/appointment_system/migrations/*.sql`; each hit mapped to its function and that function's last definition):
- `'calendar_'||`: **11 hits in 5 functions**, all 5 live; 5 of the hits sit in older texts since replaced (040:383, 042:60, 046:69, 046:75, 050:49).
- `~ '^calendar_'` and the `calendar_<id>` pattern: **13 hits** in 6 functions, 1 table constraint and the view `recovery_due_work`; 3 of the hits sit in older texts since replaced (046:127, 047:228, 049:630).
- `'default'`: **28 hits** in 13 objects; in live definitions: `provider_profiles_provider_id_check`, `settings_provider_valid`, `company_save_business_settings` (version 1/2 saves), `resource_schedule_starts` (version 1 only), `protect_booking_resource`, `entry_available_times`, `entry_reserve_configured_checkout`, `validate_business_v2`, and the column defaults `bookings.resource_id` and `slot_claims.resource_id`.
- Python (`engine/`, `tools/`, `worker/`, `browser/`): `calendar_`: **8 places in 6 files** (§8); `"default"` as a provider id: **2** (`settings.py:332`, `:628`).

**Live catalogue** (read-only queries on a target migrated to 064): `prosrc ~ 'calendar_'||`: **5 functions**; `prosrc ~ '^calendar_'`: **6 functions** (`resource_scopes_valid`, `finish_resource_consent`, `google_resource_owner`, `mark_expired_calendar_connections`, `finish_google_resource_refresh`, `resource_connection_status`); views: **1** (`recovery_due_work`); constraints: `google_resources_resource_check` (and `bookings_calendar_protocol_check`, a name match only); `prosrc ~ '''default'''`: **7 functions**; constraint: **1**; column defaults: **2**.

**What the live catalogue adds to the file search:** it shows only live definitions (the file search also finds texts later replaced: 040:383, 042:60, 046:69/75/127, 050:49); it finds the view and the column defaults; it shows that 044:174 is a comment outside any function body. Reading the files by `CREATE` lines (not `GRANT`/`REVOKE` lines) also shows that `company_save_settings` was last re-made in **064:346**, so G2 splits that text, not 041's. Each lane re-runs these queries on its own target at its start and after its merge:

```sql
SELECT p.oid::regprocedure FROM pg_proc p WHERE p.pronamespace='appointment_system'::regnamespace
 AND p.prosrc ~ $q$'calendar_'\s*\|\||\^calendar_|'default'$q$ ORDER BY 1::text;
SELECT c.relname FROM pg_class c WHERE c.relnamespace='appointment_system'::regnamespace AND c.relkind IN ('v','m')
 AND pg_get_viewdef(c.oid) ~ $q$calendar_|'default'$q$;
SELECT conrelid::regclass, conname FROM pg_constraint WHERE connamespace='appointment_system'::regnamespace
 AND pg_get_constraintdef(oid) ~ $q$calendar_|'default'$q$;
SELECT table_name, column_name FROM information_schema.columns WHERE table_schema='appointment_system'
 AND column_default ~ $q$'default'$q$;
```

## 15. Shared vectors

`tests/fixtures/format-3-gains/` (owned by G1; others add their own files there): `meetings.json` (documents and checkout bodies with the answer each layer gives), `default.json` and `installation.json` (G2), `direct-per-phone.json` (G3), `catalogue.json` (G9, built by `tests/site_catalogue_cases.py`: documents, the largest document, comparisons, merges, the public read), `calendar-resource.json` (G7: provider → resource → provider, with and without `default` saved). Each Python test and its SQL twin read the same file.

## 16. Chunk 04 — everything every website needs (G11 to G24)

Built 15 December 2026 in migrations 076–082 and their Python, browser and tool files (from the room programme's
chunk 04 plan, outside this package; its build map, also
outside, §3–§8 holds the exact shapes and the one owner of every re-made function). The rules of §0 hold, with three changes: a new member is optional **where absent keeps today's
meaning** (a website that uses none of them reads and books exactly as before; the one-route read is byte-identical,
test `test_sql_read_routes`), never where safety needs it; a function is re-made in exactly one of 076–082
(`tests/test_migration_ownership.py`, `CHUNK_04`); and nothing is kept for 2.0's own earlier shapes (RD-75, rule 1.6):
`direct_per_phone` is refused, not ignored. The decision rows are RD-88 to RD-95 of the room's decision log (outside
this package). The numbering continues after chunk 02's G10.

| Gain | Plan item | What it adds | Where (migration; code) | Contract |
| --- | --- | --- | --- | --- |
| G11 | A1 (RD-88) | **Both payment routes and the visitor's choice.** `payment.direct` (absent: `not payment.online`); the read's `payments` and each service's `promises` while two routes are offered; the checkout member `payment`; `payment_choice_required` (422); the online route offered only while its account is ready, never "temporarily unavailable" | 076 (validators), 077 (`public_read_routes`, `booking_promise_route`, the read), 078 (`entry_reserve_checkout_v3`); `models.py`, `checkout.py`, `browser/booking/format-3.mjs`, `protocol.mjs`; the converter keeps both routes | [format-3-booking.md](format-3-booking.md) "Paying: one route, or the visitor's choice"; [format-3-payments.md](format-3-payments.md) "Her route" |
| G12 | A2 (RD-80, RD-89) | **No per-number limit** on bookings paid at the visit: G3's member, its hook, the count, the lock and `direct_limit_reached` are gone (§5, §13) | 076 (refused), 078 (dropped); `checkout.py`, `messages.mjs` | [format-3-booking.md](format-3-booking.md), [format-3-phone-code.md](format-3-phone-code.md) |
| G13 | A3 (RD-90) | **The website's payment account** for several people (`payment.account: "website"`, the account row with `provider_id` null and `holder` `*`, `BOOKING_RAZORPAY_WEBSITE`, `tools.payments --website`), and **receipt numbers per receipt prefix** (two people share a prefix only with the same `seller`) | 076 (columns, `payment_holder`, counters by prefix, `booking_facts_guard`, `control_restore_barrier`), 078 (every account function takes `*`); `payment_configuration.py`, `provider_payments.py`; the move adopts the website's account | [format-3-payments.md](format-3-payments.md) "The website's account"; [format-3-records.md](format-3-records.md) "The receipt number" |
| G14 | B1 (RD-95) | **Hinglish** (`hi-Latn`, Hindi in Latin letters) everywhere a language is checked: settings, bookings, phone codes, message rows, interests, the pack (`limits.smsPartsHiLatn`; SMS parts counted by encoding) | 076; `settings.py`, `models.py`, `message_pack.py`, `message_layout.py`, `phone_code.py`, `message_delivery.py`, the browser modules | [format-3-messages.md](format-3-messages.md) |
| G15 | B2 (RD-95) | **The pack builder**: `python -m tools.messages build <words.json> --site <origin>` writes the pack and its registration files, byte-identical on re-run, from `tools/format3/default-words.json` (every kind, channel and state in English, Hindi and Hinglish) | no migration; `tools/format3/pack_builder.py`, `tools/format3/words.py`, `tools/messages.py` | [format-3-messages.md](format-3-messages.md) "Making a pack" |
| G16 | B3 (RD-79, RD-92) | **"My booking" by one-time code and by private link**: `lookup` (`code` refuses the name-and-phone lookup, `lookup_by_code`); `POST /api/booking/lookup/start|resend|check|list` (code by SMS when it can send, else by email); `POST /api/booking/link` with the token `l1.<key id>.<booking id>.<MAC>` after `#k=` (ring `BOOKING_BOOKING_LINK_KEYS`); `bookings.link_epoch` (raised by a contact correction); an email code reaches only the bookings carrying the pinned address, and the lookup's limits count apart from the booking code's (security read 04, H1, M1) | 076 (purposes, channel, `link_epoch`), 078 (the epoch), 079 (the lookup and link functions, and the columns `phone_code_challenges.destination_digest` and `phone_code_actions.purpose`); `booking_link.py`, `booking_lookup.py`, `application.py`, `browser/booking/format-3-lookup.mjs` | [format-3-lookup.md](format-3-lookup.md) |
| G17 | B4 (RD-79) | **The booker, the patient's age and the guardian**: `ages`; the checkout members `booker_name`, `relation`, `age_years`, `guardian`; `guardian_required` (422); the columns `booker_name`, `relation`, `age_years`, `guardian_at`; never in a Sheets row or a lookup answer; blanked at erasure except `guardian_at` | 076, 078, 079 (removal), 080 (message facts and states `booker`, `minor`); `models.py`, `checkout.py`, `format-3.mjs` | [format-3-booking.md](format-3-booking.md) "Booking for someone else"; [format-3-records.md](format-3-records.md) |
| G18 | B5 (RD-79) | **The day-before reminder** as its own kind: the grid row `booking_reminder`, `messages.reminder_hours_before`; one reminder per channel queued at each confirmed revision when at least an hour away, the email as `delivery_jobs` kind `booking_reminder`; moves and cancellations suppress it; the email cell on for new and moved websites | 076 (grid), 080 (queueing and suppression); `email_messages.py`, `email_delivery.py` | [format-3-messages.md](format-3-messages.md) |
| G19 | B6 (RD-79) | **Leave and closed days in the public read**: a closure's public part (`public_kind`, `public_names`); the read's per-person `away` and `site.closed` (only when not empty, at most 100, never the reason) | 076 (columns), 077 (read), 081 (the close function's `public`) | [format-3-booking.md](format-3-booking.md) "The read's routes, leave and closed days"; [room-plug.md](room-plug.md) |
| G20 | C1 (RD-81, RD-91) | **The effective phone code**: the owner's switch **and** the SMS connection `ready` **and** the code template registered in every language (`phone_code_effective`), from configuration only, never a send result; `site.phone_code` and a direct promise's `phone_code` follow it; otherwise Turnstile guards the direct route | 076 (`sms_code_ready`, `phone_code_effective`), 077 (read and promise) | [format-3-phone-code.md](format-3-phone-code.md) |
| G21 | C2, C3 (RD-81) | **WhatsApp and SMS as switches on MSG91**, off by default, with this chunk's kinds registered on that path; **the room runs the channels**: `messages.state`, `.connect`, `.check`, `.disconnect`, `.pack_load`, `.ids` (master only); "Needs a look" items `channel_not_connected`, `phone_code_not_ready`, `direct_unguarded` | 080 (`plug_messages_*`), 081 (catalogue rows, `studio_site_state`); `plug_actions_messages.py`, `message_registration.py` | [format-3-messages.md](format-3-messages.md), [format-3-messages-runbook.md](format-3-messages-runbook.md), [room-plug.md](room-plug.md) |
| G22 | D1, D2 (RD-74, RD-93) | **Page addresses and `/admin`**: `contracts/surfaces.json` version 2 splits `booking_api_prefixes` from `page_prefixes` (a website drawing its own pages owns `/book`, `/my-booking`); `/admin` answers one `302` to `<BOOKING_PLUG_ISSUER>/open/<installation id>` | no migration; `surfaces.py`, `hosting/surface-policy.mjs`, `hosting/routing.mjs`, `application.py`, `tools/install/host.py` | [hosting-source.md](hosting-source.md); [room-plug.md](room-plug.md) §22 |
| G23 | D3 (RD-94) | **A website's address changed after installation**: `operator_change_address` (maintenance only) and `tools/setup.py change-address` with its list of everything that follows the address | 082; `address_change.py`, `tools/setup.py` | [change-of-address.md](change-of-address.md) |
| G24 | D4–D7, E1, E2 (RD-86) | **Hosting and automation for every website**: one Turnstile widget per website (`staff_code` removed); installing from a fresh clone (`move_not_git_root`, the clone route); the three background workflows on each website's publishing branch (`backup.json`/`monitor.json` version 2, `tools/automation/production.py`); the daily removal as a second backup job in its own environment, the five policies approved at installation and at a move; one Debian pin list for PostgreSQL 16 and 18 (`contracts/postgres-images.json`); `argon2-cffi` in the checks lock | no migration; `turnstile.py`, `tools/install/package.py`, `move.py`, `tools/automation/*`, `deploy/workflows/appointment-database-backup.yml`, `tools/privacy.py`, `tools/checks/sql_target.py`, `backup/database.py` | [hosting-source.md](hosting-source.md), [contained-setup.md](contained-setup.md), [move-from-1x.md](move-from-1x.md) |

**The re-made functions** (each once, from its running definition, with a comment naming its source; build map 11
§8 and `CHUNK_04`): 076 creates 4 and re-makes 9 (among them `booking_facts_guard`, 069, and `control_restore_barrier`,
064); 077 creates 10, re-makes 6 (`refresh_public_read`, 042; four of 065; `public_read_largest_bytes`, 069) and drops
`public_read_cancellation`; 078 re-makes 12 and drops `direct_open_limit`; 079 creates 10 (six granted to the web login
only, four owner-only helpers) and re-makes 9 (among them `entry_claim_message_job`, 064, and `phone_code_refusal`,
054, so the lookup's code counts apart from the booking code's); 080 creates 5 (among them the trigger function that keeps the private link in the fragment, security read L2) and re-makes 10; 081 re-makes 8 (the close function with a ninth argument `p_public`, its eight-argument form dropped) and adds the six `messages.*` catalogue rows; 082 creates 2
(`operator_change_address`, to the maintenance login only, and the owner-only `address_origin_valid`). No function is
created in two of these files.

**Shared vectors** added: `tests/fixtures/settings-v3/valid-c4-*` and `invalid-c4-*` (both validators),
`tests/fixtures/format-3-gains/direct-per-phone.json` (now every value refused), `tests/fixtures/surfaces/vectors.json`
(both classifiers), `tests/fixtures/change-of-address/cases.json` (both address rules), and the plug's
`tests/fixtures/plug/sections.json` (both layers).
