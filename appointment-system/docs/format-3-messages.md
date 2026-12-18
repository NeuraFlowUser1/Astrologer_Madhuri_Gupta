# Messages under settings format 3: WhatsApp and SMS through MSG91, every message from the message pack

Migration 053 (`053_format_3_messages.sql`), version 2.0, part P4 and the messages half of P7, built in the first installation's messages session (24 November 2026), with the booking facts of 052, the code lane of 054 and the gathered due work of 055. Python: `message_pack.py` (the pack's parser and the renderer), `message_layout.py` (the email's HTML frame), `calendar_file.py` (the `.ics` files), `email_messages.py`, `email_delivery.py`, `contact_messages.py`, `contact_delivery.py`, `resend_email.py` (format 3 emails, reply-to and attachments), `provider_meeting.py`, `google_delivery.py` (her Google event's words and the event's `iCalUID`); `msg91.py` (the connector and the report key), `message_delivery.py` (the two lanes and the reports), `message_connections.py` (the team's steps), `message_mode.py` (the message mode); `application.py`, `hosting.py`, `configuration_evidence.py`, `recovery_contract.py`, `worker/recovery.mjs` (wiring and the worker contract); `tools/messages.py` (the team's local command). Specification (the team's format 3 specification, outside this package): S4, S13, S14, S16 and S20. Upgrade plan (outside this package): §13 E5, E9 and E14. Owner decisions (the first installation's decision log): D-81 (visitors never see the company behind the website), D-91 (sent under the team's own MSG91 and DLT registration, under the website's name), D-101 (every move, cancellation and contact correction makes a new Meet), D-118 (the quiet timer), D-122, D-128 to D-131 (what the messages say and do not say; one confirmation; no copy to the team), D-140 (not a penny on the booking system). The team's runbook is [format-3-messages-runbook.md](format-3-messages-runbook.md); the visitor's phone code is [format-3-phone-code.md](format-3-phone-code.md); the booking's own facts (number, languages, seller, receipt number, second person) and their removal after a year are [format-3-records.md](format-3-records.md).

**In short:** every word a format 3 installation sends lives in **one message pack** made from the website's own message content and kept in the database as settings; the engine only picks the right template for a message's state, fills its gaps from facts frozen at queue time, and sends it. WhatsApp and SMS go through MSG91 from a new outbox (`message_jobs`), on two new worker lanes; booking and course-interest emails stay in their existing email outboxes and are rendered from the same pack. Nothing is sent with words Meta or the SMS registry did not approve, nothing goes to a real person before the installation is declared `live`, and versions 1 and 2 send exactly what they sent before.

## The message pack (call C1)

### Made on the website side, from the one source

The website repository's tool `tools/messages/export-pack.mjs` loads its message content (`haveli-lang.js`, `message-content.en.js`, `message-content.js`) in the same closed `node:vm` box as the hosted build's register stop, runs `HV_MSG.register()` and stops on any problem, then writes **one strict JSON file**, `message-pack.json` (the first installation: about 0.77 MB, 634 templates, 1,386 index entries), with the register files for Meta and the SMS registry beside it. Run again, it writes byte-identical files when nothing changed. Every distinct template is resolved by the JavaScript register; the engine never re-implements the content's conditions (C2). A website without such a tool of its own makes its pack with the package's builder (since chunk 04: "Making a pack", below).

### What a pack holds (format 1; the exact schema is the website lane's `w.md` §1)

Exactly 20 top-level keys, all required: `format` (1), `digest`, `site` (the website's address), `brand` (per language), `languages`, `kinds`, `templates`, `index`, `vars`, `formats`, `facts` (the complaints officer of the email footer), `courses` (each offer's name and short name), `people` (each provider's name and short form), `links`, `smsLinks`, `limits`, `cal`, `foot`, `mailFoot`, `registered`.

- `digest`: sha256 of the canonical JSON of the pack without `digest` (keys sorted at every level, no spaces, non-ASCII as itself; every number an integer) — `settings_digest` in SQL, `message_pack.pack_digest` in Python.
- `kinds[]`: `{id, to: visitor|her|team, channels, grid, states}`. The kinds queued now: `booking`, `bookingTeacher`, `moved`, `movedTeacher`, `cancelled`, `cancelledTeacher`, `paymentReview`, `enqTeacher`, `enqAck`, `code`, `teamNotice`, and since 058 her account's `invite`, `signinCode` and `resetCode` ("Her account's messages", below); carried but not queued yet: `googleLink`. Chunk 04 adds the visitor's day-before `reminder` (grid row `booking_reminder`, 080; "The day-before reminder", below) and the lookup code `lookupCode` (079, [format-3-lookup.md](format-3-lookup.md)). `grid` maps each kind to the document's grid row (`booking → booking_confirmation`; her four booking kinds → `booking_new`, C9; `moved`, `cancelled → booking_changed`; `enqTeacher → enquiry_new`; `enqAck → enquiry_received`; codes → `security`; `teamNotice → team`).
- `templates`: `<kind>.<channel>.<language>.<12 hex>` → `{kind, channel, part, language, text, gaps, items, submit, submit_digest, reply}`. Parts: WhatsApp `header, body, footer, buttons`; SMS `body`; email `subject, preview, heading, lead, facts, button, after, links, attach, sections, foot` (the plain-text part is built from these by the engine exactly as `HV_MSG.pick(kind, 'mail')` builds it); calendar `gTitle, gDesc, iTitle, iDesc, iAlarm`. `submit` is the submission form (`{{n}}` for Meta, `{#var#}` for the registry); `submit_digest` is the digest an approval is recorded against (an SMS body: its submit form; a WhatsApp body: the whole message as Meta sees it, header, body, footer and buttons). `reply` is `her` for a visitor's email, `none` for hers and the team's.
- `index`: `"<kind>|<channel>|<language>|<state>"` → the template keys of that message in part order. `<state>` is the condition names (`HV_MSG.CONDS`) whose state key is in the kind's `states` and that hold, sorted and joined with `+`, or `-` (for example `booking|whatsapp|hi|birth+online+self+wa`, `enqAck|sms|hi|nocourse+topics`, `teamNotice|email|en|account+refused`).
- `vars[]` (every gap's `len`, WhatsApp cut and per-state length), `formats.<language>` (day and month names, the time words and their bounds 12/16/20, and the value forms: dates, times, birth lines, every fee form online and direct, ₹ and the SMS's plain `Rs`, the booking number `4827 1953`, the mobile `+91 98765 43211`, her seller line and the contact-line phrases), `links`, `smsLinks`, `limits` (WhatsApp ≤ 700 characters to a visitor, 1,024 to her; SMS parts), `cal`, `foot`, `mailFoot`.
- Languages are `en`, `hi` and `hi-Latn` (Hinglish: Hindi in Latin letters); `limits` holds `smsPartsEn`, `smsPartsHi` and `smsPartsHiLatn`, and an SMS's parts are counted by its encoding (GSM-7: 160 in one part, else 153 a part; otherwise 70, else 67), so a Hinglish SMS counts as Latin text. A Hinglish SMS value cut short ends in `...`, never `…`, which would make the whole SMS UCS-2.
- `registered`: body template key → `{whatsapp: {name, language, digest} | null, sms: {flow_id, digest} | null}`; empty `{}` until the template ids are recorded.

### Kept in the database (053)

| Object | What |
| --- | --- |
| `message_packs(revision, digest, pack, loaded_at, reason)` | the newest row is the **current pack**; earlier rows are change record (removed a year after they were replaced, `change-record-v1`) |
| `configure_message_pack(p_pack jsonb, p_reason text) → {revision, digest}` | owner only, no grant. Checks what the database relies on: the exact top-level keys, format 1, the digest, the size (≤ 1 MiB canonical), `site` equal to the installation's origin, every language of the saved format 3 document present, the kinds, every index entry naming templates the pack holds, `registered` keyed by template keys. The same digest as the current pack answers that revision again (idempotent). Lock order: the pack's own lock, `intake_settings FOR SHARE`, `public_read_state` last (the read's channels follow the pack, S16) |
| `message_pack_current() → {revision, digest, pack} \| null` | owner and worker |
| `message_pack_at(p_revision integer) → {revision, digest, pack} \| null` | owner and worker, read-only: **a queued message is rendered with the pack revision it recorded** (the main agent's decision on plan §4.1, "a pack loaded later never changes a message already queued") |

Python judges the whole pack before the team's step loads it (`message_pack.parse`: the exact key sets, the digest recomputed, every template key and gap recomputed, every WhatsApp body's `submit_digest` recomputed from its index entry's header, body, footer and buttons (review (a) M2), every index part order, every registration's shape; a refusal is `PackInvalid(where)` and never shows a value), and caches the checked packs per process by revision and digest (`message_pack.from_store`, a few revisions). The team loads it with `python -m tools.messages load <pack.json> --reason "…"` ([format-3-messages-runbook.md](format-3-messages-runbook.md)).

**No pack loaded → no format 3 message can be made**: every message row is written `not_sent: message_pack_missing` (never due work), booking emails fail closed (`message_pack_missing`, attention), and there is never a fallback to other words (the team's rules 8.1 and 8.5). Her Google event is still made, with today's words (C22).

### Template ids, and the registration rule (C3)

Meta approves each WhatsApp template and the SMS registry each SMS template; MSG91 gives each its name or flow id. `python -m tools.messages ids <approved.csv> --reason "…"` writes them into a **new** pack revision: one row per approved body with `pack_template_key` and `submit_digest` (as the register's lists wrote them) and, for WhatsApp, `name` and `language`, for SMS, `flow_id`; a row whose digest is not the current wording's refuses the whole file (`messages_ids_wording_changed`). **A WhatsApp or SMS message is sent only while `registered[<its body key>].<channel>.digest` equals that body's current `submit_digest`**: a word changed after approval leaves that template unregistered (its rows `not_sent: template_unregistered`) until it is approved again, so a wording Meta or the registry never saw is never sent. Emails are never registered.

### The seal

The pack's format, its parser and the renderer are sealed code; the words, the template ids, the name and the address are not. A wording change is: edit the content, export, re-register the changed templates, `load`, `ids`. A change of the email's HTML frame (not its words) is code (`message_layout.py`, C6).

### Making a pack (chunk 04, B2)

A website without its own export tool makes its pack from one plain words file:

    python -m tools.messages build <words.json> --site <the installation's origin> [--out <folder>]

It writes `message-pack.json` (canonical JSON, at most 1 MiB), `whatsapp-templates.json` (each WhatsApp body with its
header, footer and buttons in Meta's `{{n}}` form, an example for every number, category UTILITY, the Meta language),
`sms-templates.csv` (each SMS body in the registry's `{#var#}` form with sample values) and `approved-ids.csv` (the sheet
`python -m tools.messages ids` reads: fill in each approved WhatsApp name and language and each SMS flow id, and remove
the rows not approved yet). The same words and origin give byte-identical files. Then: submit, `load`, `ids`.

Start from `tools/format3/default-words.json`: the finished words of every kind (`booking`, `moved`, `reminder`,
`cancelled`, her `bookingTeacher`, `movedTeacher`, `cancelledTeacher`, `paymentReview`, the course interest's
`enqTeacher` and `enqAck`, the codes `code` and `lookupCode`, the team's `teamNotice`), on WhatsApp, SMS and email, in
English, Hindi and Hinglish, laid out in blocks (an opening line, a blank line, one fact per line, a blank line between
kinds of facts, the close). Copy it for the website and change its own facts (`brand`, `officer`, `links`, `samples`)
and any words. Remove the languages, states and kinds the website never uses: every state of a kind is a message to
register. A line starting with conditions (`?booker|`, `?!meet,!phone,!visit|`) is kept only where they all hold; a
fact, button or link may carry the same in `if`; `[brand]` is the website's name. Without `links.myBooking` no line,
fact or button uses the private link. The builder refuses words that break a limit (WhatsApp 700 characters to a
visitor, 1,024 to her; header, footer, buttons; SMS parts by encoding; the email preview), a WhatsApp or SMS body that
starts or ends with a value, and two values side by side, naming the message and the limit.

Values the default words use beyond the booking's own: `herPhone` (her one number), `nameAge`, `bookedBy`,
`visitorContact` and `births` (one line for what is known, from `forms.nameAge`, `forms.bookedBy`,
`forms.contactBoth`, `forms.birthsPair`), `link` (`links.myBooking` with the token `linkKey`), and the lines
`forms.meetingInternal` (a booking the website arranges itself) and `forms.siteAccount` (the team's notice for the
website's own payment account). The relation words are `formats.<language>.relations`.

## The outbox for WhatsApp, SMS and the team's emails (`message_jobs`, 053; call C5)

One row per subject × revision × event × kind × recipient × channel (a unique key; the same row is never written twice). Booking and course-interest **emails stay in their existing outboxes** (`delivery_jobs`, `enquiry_delivery_jobs`), bound to Resend's accounts, idempotency keys and allowances; `message_jobs` carries WhatsApp and SMS, the team's emails and the visitor's code SMS.

| Column | Meaning |
| --- | --- |
| `subject` | `booking` (`booking_id`), `interest` (`request_id` = the interest's request id), `team` (`provider_id` or null), `code` (no booking or request; the visitor's phone code or her code's challenge in `event_key`; her code rows carry her `provider_id`, the visitor's none), `account` (058: her invitation; `provider_id` required, no booking or request) |
| `revision`, `event_key` | the booking's revision; the event's own key (a payment review's job, `challenge:<id>:<n>` for the visitor's code, `provider-challenge:<id>:<n>` for hers, `invitation:<id>` for her invitation, `meet_waiting:<booking>:<revision>` for the team's notice …) |
| `kind`, `recipient`, `channel`, `lane` | a pack kind; `visitor`, `her` or `team`; `whatsapp`, `sms` or `email` (email for `team`, and for her invitation, 058); `verification_sms` (codes: the visitor's `code`, her `signinCode` and `resetCode`) or `messages` (everything else) |
| `language` | the visitor's booking or interest language; her `message_language`; `en` for the team (C30) |
| `message_state`, `template_keys`, `pack_revision` | the index state, derived **once, in SQL, at queue time** (`message_state`), and the template keys and pack revision it chose: the words the row will use |
| `snapshot` | the facts the message is written from, frozen at queue time (below) |
| `values_ciphertext` | a code SMS's sealed code, or her invitation's sealed values on WhatsApp and email (058: the link's secret, her username and sign-in number; key purpose `message-values-encryption`); erased on every outcome but `retry` |
| `destination_digest` | sha256 of the real destination; the destination itself is resolved at claim time |
| `state` | `pending` (due at `next_attempt_at`), `held` (waiting for the Meet; never due), `processing` (leased), `sent`, `delivery_unknown`, `failed`, `not_sent` (never due), `suppressed` |
| `not_sent_reason` | `channel_off`, `cell_off`, `not_connected`, `message_pack_missing`, `template_unregistered`, `no_destination`, `daily_limit` (queue time); `message_mode_missing`, `practice_recipients_missing` (the worker's mode rule) |
| `delivery`, `redirected` | the furthest delivery report (`delivered`, `read`, `failed`); whether practice mode sent it to a practice recipient instead |
| `attempts`, `next_attempt_at`, `lease_token`, `lease_expires_at`, `provider_request_id`, `last_error_code`, `created_at`, `sent_at` | as `delivery_jobs` |

- **The guard** `protect_message_job`: a row's identity and its frozen words never change; only the states a sender can take are allowed; a finished row never comes back; the release of a held row may add the ready Meet to its snapshot. Any row may have `snapshot`, `values_ciphertext` and `destination_digest` set null (the removal after a year, 055) and rows may be deleted (retention); nothing else.
- No foreign keys (bookings are never removed, interests are erased in place, and the backup restores tables in any order). No grants to the web, staff or read logins; `SELECT` to the backup login.
- **The frozen facts** (`snapshot`, and the format 3 email claims' `payload`):
  - booking: `{format: 3, booking: booking_snapshot(id)` (052's keys: `booking_number`, `language`, `receipt_number`, `person2`, `service_snapshot` with `seller` and `message_language`; `meet_url` once her Meet is ready), `contact` (her contact lines at queue time), `paid_at`, `previous: {starts_at, ends_at, revision, ical_uid} | null` (a move: the revision before), `ical_uid`, `change_kind: rescheduled | contact_corrected | null`, `reply_to` (her published email for a visitor's message, else null)`}`;
  - interest: `{format: 3, interest: <the 15-key payload>, request_id, received_at, teacher: {id, names, contact, seller}, course: {id, names} | null, message_language, reply_to}`;
  - team: `{format: 3, notice: account | meet_waiting | daily_limit, provider: {id, names} | null, problem, at, booking_number, starts_at, service_names, limit}` (`service_names` for the "Meet waiting" form, review (a) A1) — never a key, a merchant secret or a visitor's detail;
  - a payment to review (`paymentReview` rows and the `payment_review` email payload) also carry `review: {payment_id, reason}` — the payment under review, from the review's own event key (`<pay_…>:<reason>`), never an accepted payment; the message's `{ref}` is filled from it;
  - code: `{format: 3, challenge_id, language}` (the code itself only in `values_ciphertext`).

## When messages are queued (one rule, called by triggers; call C4)

`queue_format3_messages(p_subject text, p_id uuid, p_event text) → integer` (owner only, no grant; the rows written) is the one queueing rule. Checkout, payment acceptance, the staff move, the staff cancel and the contact correction are **not** re-made for messages: the booking's own row is the event, whatever path caused it.

| Trigger (053) | Event | What is queued |
| --- | --- | --- |
| `zz_format3_messages_booking`, AFTER INSERT OR UPDATE OF `state`, `revision`, `starts_at`, `ends_at`, `email`, `phone` on `bookings` (format 3 only): inserted already `confirmed` (a direct booking), or `held`/`payment_review`/`expired` → `confirmed` (an online payment accepted) | `confirmed` | `booking` to the visitor, `bookingTeacher` to her |
| the same trigger: still `confirmed`, a higher revision and another time (a staff move) | `moved` | `moved` to the visitor (with the earlier time), `movedTeacher` to her |
| the same trigger: `confirmed` → `cancelled` | `cancelled` | `cancelled` to the visitor, `cancelledTeacher` to her; nothing when the cancellation is at or after the appointment's start ("Didn't take place", 063 section 5: no `cancelled` or `cancelledTeacher` row on any channel, no calendar update to the visitor; the record copies still follow) |
| the same trigger: still `confirmed`, a higher revision, the same time, another phone or email (the owner's contact correction) | `contact_corrected` | `booking` again to the visitor's corrected destinations, `bookingTeacher` again to her, with the new Meet (C31: the approved words, no new registration) |
| the same trigger (080): every new confirmed revision (a confirmation, a move, a contact correction, any other new revision) | `reminder` | the visitor's day-before `reminder`, per channel, due `reminder_hours_before` hours before the start ("The day-before reminder", below); a rising revision or leaving `confirmed` suppresses the earlier one |
| `zz_format3_messages_payment_review`, AFTER INSERT on `delivery_jobs` of kind `payment_review` to her (format 3) | `payment_review` | `paymentReview` to her, once per review |
| `zz_format3_messages_meeting`, AFTER INSERT OR UPDATE OF `state` on `meeting_events` (her Meet made ready, 046's finish) | `meeting_ready` | the held rows of that revision released |
| the course-interest admission (re-made, below) | `interest` | `enqTeacher` to the teacher, `enqAck` to the visitor |
| `zz_format3_messages_payment_account`, AFTER UPDATE OF `problem` on `provider_payment_accounts` (a `problem` set from none, or replaced by the mix-up alarm) | `team_account` | one `teamNotice` email (`refused`, `nokeys` or `mismatch`), once per mark |
| the `messages` lane's claim, 30 minutes after a Meet booking's confirmation with no Meet yet | `team_meet_waiting` | one `teamNotice` email (`meetwait`) |
| the queueing rule itself, when the day's limit is reached | `team_daily_limit` | one `teamNotice` email (`daylimit`), once that day |

A hold that becomes `expired` never sends anything. Any other update of a booking (a receipt revoked, personal details erased by the removal after a year) queues nothing. When a booking's revision rises or it leaves `confirmed`, its held WhatsApp rows and held confirmation emails of earlier revisions are suppressed (their Meet will never come). Versions 1 and 2 never reach the rule.

### The day-before reminder (chunk 04 B5; 080)

- **Asked for by the document:** `messages.grid.booking_reminder` (the same channel switches `{whatsapp, sms, email}` as
  the other rows; without the row no reminder is queued at all) and `messages.reminder_hours_before` (2–72; 24 when
  absent). The converter turns the email cell on for moved websites; a new website's profile sets it ([format-3-initial-profiles.md](format-3-initial-profiles.md)).
- **When:** at every new confirmed revision (inside `queue_format3_booking`, after the event's own rows, in the
  booking's own transaction; a revision rise with no other event calls it with the event `reminder`): due = the start − the hours, **only when that is at least one hour away**;
  otherwise none (a booking made the evening before for the next morning gets its confirmation, not a reminder).
- **WhatsApp and SMS** go into `message_jobs` (kind `reminder`, recipient `visitor`, event key empty, the revision's own
  row): `pending` with `next_attempt_at` = the due time (through `queue_message_row_at`, the queueing writer with a due
  time; `queue_message_row` is that writer with none). Every per-channel rule above applies at queue time, so a switch
  or cell off, a channel not connected, no pack, an unregistered template or no mobile is recorded `not_sent` with its
  reason, never due. A Google Meet booking's WhatsApp reminder is `held` with its due time kept until her Meet is ready
  (its button opens the Meet), then released to `max(now, due)`; the SMS is never held.
- **Email** goes into `delivery_jobs` (kind `booking_reminder`, recipient `customer`, the revision), `next_attempt_at` =
  the due time and `send_deadline_at` = the start, only while the email switch and the row's email cell are on, the
  booking has an email and the current pack words the `reminder` kind for email; a Meet booking's email waits at
  `infinity` with `{reminder_due_at}` in its payload and is released with the held WhatsApp rows (`release_format3_messages`)
  to `max(now, due)`. The claim renders it as the pack's `reminder` (`email_messages.FORMAT_3_KINDS`;
  `message_email_payload` and `entry_claim_email_delivery`, 080) and `hold_format3_confirmation` (080) no longer
  suppresses it as an unknown kind. An email claimed after the start is never sent (`email_deadline_passed`).
- **A move** suppresses the earlier revision's pending reminder rows (`message_obsolete_revision`, `email_obsolete_revision`)
  and queues the new time's; **a contact correction** queues it again with the new link (the raised `link_epoch`) and the
  corrected destination; **a cancellation** suppresses it and queues none; **"Didn't take place"** (a cancellation at
  or after the start) sends nothing.
- **The quiet timer** (D-118, 074): a reminder row is due work only from its due time (`recovery_due_work`: a pending row's
  `next_attempt_at`, an email job's `next_attempt_at`, never `infinity`), so nothing wakes the database before then;
  `begin_recovery_run` reports it as the next due time.
- **The daily message limit** counts a reminder on the day it is queued (as every row), so the day's limit is never
  spent twice on one booking.
- Her own reminder is not part of chunk 04: she has her calendar's alarm (C21).

### Who booked, for whom, and the private link (chunk 04 B4, B3; 080)

- **The facts** (`message_booking_facts`, 080) gain `booker` (a booker's name was given), `minor` (a guardian agreed:
  `guardian_at` set) and `link_epoch`; `message_state` gains the state keys `booker` and `minor` (Python's `CONDS` and
  `STATE_KEYS`, the same names), so her kinds pick the lines that carry the booker, the relation, the age and the
  guardian's agreement (D-130: her messages carry every detail the visitor gave).
- **The frozen booking** (`message_booking_snapshot`, 080) carries `booker_name`, `relation`, `age_years` and
  `guardian_at` under those names when given (`message_pack.people_values` makes `bookerName`, `relationWord`,
  `ageYears`, `guardianAgreed`, `bookedBy` and `nameAge` from them) and always `link_epoch`.
- **The private link** (K's `booking_link.py`, ring `BOOKING_BOOKING_LINK_KEYS`): the message lane makes `linkKey` for a
  visitor's booking message from the booking id and the frozen `link_epoch` (`message_delivery._link`, through
  `MessageLanes.link_keys`), and the email lane for a visitor's email (`email_messages.link_values`, through
  `run_email_delivery_once(…, link_keys)`); `message_pack.link_values` then makes `{link}` from `links.myBooking`. Her
  messages, the team's and every SMS carry no private link (a DLT variable holds at most 30 characters). **A pack with
  `links.myBooking` needs the ring on the host:** without it, or for a row frozen without an epoch, a message whose words
  use the link is recorded `not_sent: message_pack_missing` (an email: `message_pack_missing`, attention), never sent
  with a bare `{link}`. A contact correction raises `link_epoch` (078), so the re-sent confirmation and reminder carry a
  new link and the old one stops working.
- **The link's form** (security review 04, L2): `links.myBooking` must be, in every language, the website's own address
  (the pack's `site`) with a path and the token only as the fragment, `<site>/<path>#k={linkKey}`: never a query string
  (`?k=`), never another host, no other fragment or gap, so no server, log, `Referer` header or analytics tool ever
  receives the token. `message_pack.parse` refuses anything else (`links.myBooking`), and so does the database whoever
  loads the pack (080's trigger `message_packs_private_link`, `invalid message pack`).

### WhatsApp's new kinds on MSG91's path (chunk 04 C2)

No new connector, route, host value or webhook: the new kinds ride `msg91.send_whatsapp`, the report webhook and
`message_delivery.py` as built. The day-before `reminder`, the private link in a URL button (the button's URL ends in
`#k={{1}}`, its value the `linkKey` token, sent as that button's `button_<n>` component), her lines with the booker, the
relation, the age and the guardian, and Hinglish templates, which Meta has no code for and which are therefore
registered and sent as Hindi (`hi`, `pack_builder.META_LANGUAGE`; recorded per template in `registered`, so a template
approved as `en_IN` instead sends with that code). Practice mode redirects them like every message. A report names only
MSG91's request id, so each new kind's report is recorded as every other kind's. **Replies:** the website receives only
MSG91's delivery reports (`delivered`, `read`, `failed`; nothing else is read or stored), so a visitor's answer to a
WhatsApp message stays in MSG91's panel for that number, never in the website or the room; how the doctor or
astrologer reads and answers it (MSG91's panel or the number's own app) is settled at switch-on with MSG91, with the
per-message price (Meta's utility charge plus MSG91's).

### The room runs the channels (chunk 04 C3; 080)

Six plug actions, the master's only (no client key, no feature; catalogue rows 081, contract [room-plug.md](room-plug.md)):
`messages.state`, `messages.connect`, `messages.check`, `messages.disconnect`, `messages.pack_load` (a pack of up to
1 MiB, the body limit raised for this row only) and `messages.ids` (handlers `plug_actions_messages.py`). They run the
team's own code paths with the deployed host values (`plug_routes.host_messages`): `message_connections.MessageConnections`
(the MSG91 read before any database call) and `message_registration` (`parsed`, `meeting_words`, `with_ids`, shared
with `python -m tools.messages`). The database side is three functions, reached only by the company login in the
master's owner scope (`staff_scope` and `plug_master_scope`; a client key's lease answers `not_allowed`, any other
session `access_unavailable`; granted to `appointment_system_company_access` only):

| Function (080) | Does |
| --- | --- |
| `plug_messages_state(session, client, origin)` | each channel's recorded connection, mode, sender and time; the current pack's revision, digest, load time, languages, body templates and registered ones per channel; today's WhatsApp and SMS count (`message_day_count`) and the daily limit; the phone code's switch and its effective state (`phone_code_effective`). Never a key |
| `plug_messages_record(session, client, origin, channel, state, mode, sender)` | the team's writer `configure_message_connection` (053); a value it refuses answers `connection_refused`, nothing changed |
| `plug_messages_pack(session, client, origin, pack, reason)` | S's `configure_message_pack` (076); no pack and no reason answers the current pack (what `ids` adds to). Refusals: `message_pack_meeting_words_missing` with the missing line as `place`, `invalid_request` (the reason), `message_pack_invalid` |

Answers: `connected` (channel, mode, sender), `checked` (channel, state, mode), `disconnected`, `loaded` (revision,
digest; `recorded` for `ids`). Refusals with their status: `channel_not_declared`, `msg91_missing`, `mode_not_declared`,
`practice_recipients_missing`, `credentials_refused`, `connection_refused`, `message_pack_invalid` (with the place),
`message_pack_meeting_words_missing` (with the line), `invalid_request` and the `messages_ids_*` codes 422;
`not_connected`, `mode_changed` and `message_pack_missing` 409; `provider_unavailable` 503. **Replays:** the connection
steps set a state (a repeat answers the same), and a pack whose digest is the current pack's answers its revision again,
so a repeated `pack_load` or `ids` adds no revision. A pack loaded through the plug is the pack `python -m tools.messages
load` saves (same revision, digest, content and reason).

### Per channel, at queue time

In this order a row is written `not_sent` with its reason, never due (the quiet timer is never woken for it, D-118):

1. the document's channel switch (`channel_off`) and grid cell (`cell_off`) — not for codes and the team's notices (E5, C30);
2. the channel's connection recorded ready (`not_connected`; the team's email needs the mail connection);
3. a pack loaded (`message_pack_missing`);
4. the kind on that channel, the template for this state and, for WhatsApp and SMS, its registration (`template_unregistered`; C3);
5. the destination (`no_destination`: the visitor gave no mobile, she has no number);
6. for WhatsApp and SMS of the `messages` lane, the day's limit (`daily_limit`).

Otherwise the row is `pending` (due now) or `held` (below). Her change notices and "payment to review" follow her `booking_new` grid row (C9); the team's notices follow no switch.

### The state of a message (C2)

`message_state` reads the frozen facts once, at queue time, with the content's condition names: `pay` from the stored method (`online`/`direct`); `other` = `booking_for` is `other`; `ask` = a per-question service; `birth` = the frozen preparation asks for birth details and the service is not a question service; `pair` = a second person is kept; `wa` = her WhatsApp line is shown now; `email` = an email was given; `q` = the question or notes text was given; for interests `email`, `topics`, `note`, `course` (a course was chosen) and `wa`; for the team its form. With no pack loaded the state is `-` and the row `not_sent: message_pack_missing`.

**The booking's meeting kind (chunk 02, G1; 065).** A booking's facts also carry its kind (the frozen snapshot's
`meeting`), read by the state key `meeting` with three names: `meet` (`google_meet`), `phone` and `visit`
(`in_person`); an `internal` booking holds none. A pack kind that lists `meeting` in its `states` picks its templates by
the kind (index states such as `meet+online`, `online+phone`); a pack whose kinds do not list it is unchanged, and so
is every message it makes. `message_booking_facts` and `message_state` are re-made in 065; Python's `CONDS`,
`STATE_KEYS`, `holds` and `state_from_key` follow (`message_pack.py`).

**The words of each kind (the pack lines).** Per language, the pack's `formats.<language>.forms` carries the words of a
kind: `meetingMeet`, `meetingPhone`, `meetingVisit`. The renderer fills `{meeting}` from the booking's kind's line
(gaps from the booking's values, for example `{astroShort}`, `{mobile}`, `{meetCode}`; for a visit `{venue}`,
`{address}`, `{mapUrl}` from the frozen place, which are also values of their own); a line whose gap has no fact gives
no `{meeting}`, so a template naming it is not made rather than sent with a bare gap. **A pack missing the line of a
kind any service lists in its `meetings`** (every service, enabled or not; every pack language) **is refused at the
save**, and the refusal names the line: `message pack missing formats.hi.forms.meetingPhone` (the trigger
`message_packs_meeting_words` before the row is written, 065; Python twin `message_pack.meeting_words_missing`, shared
vectors `tests/fixtures/format-3-gains/meetings.json`, `pack_words`); the team's `python -m tools.messages load` (and
`ids`) names it first, before the database is asked (`messages_pack_meeting_words_missing:<line>`). The first line missing is named: kinds in the
order google_meet, phone, in_person, languages in the pack's order. A document whose services carry no `meetings` needs
no new line, so every pack loaded before chunk 02 stays valid. (A pack restored from a backup is loaded before its
triggers exist.)

### Who receives it, in which language

- **The visitor:** the booking's (or interest's) mobile for WhatsApp and SMS; her email for the email outbox. Her messages use the booking's frozen `language` (052; the page's language at booking).
- **Her:** her mobile for WhatsApp and SMS = her own WhatsApp line's number, else her phone line's, shown or not (`provider_profiles`; her own lines, used for her own notices); her emails go to her **notification address** (`installation().resource_notifications[<her id>]`). Her messages use her saved `message_language` at queue time (else the frozen one, else the document's first language).
- **The team:** the installation's `owners.agency_email`, email only, in English (C30; written in both languages in the content, the register's rule). The notices name no company and no file path (they are drawn in the client's control room, D-81) and name the next step by its plain heading in the team's runbooks.
- **Her messages carry everything** (D-130): names (and both people for Kundli Matching), mobile, email if given, each person's birth details while the switch is on, the question, the fee and how it is paid, the booking number, the Meet link, her bookings' link; her SMS the essentials and the link. The calendar entry never carries a name, phone, birth details or question.

### The confirmation waits for the Meet link (C7)

- A Google Meet booking's visitor and astrologer **WhatsApp** rows of `confirmed`, `moved` and `contact_corrected` are queued `held` until that revision's meeting is ready (their button opens the Meet); their **SMS** rows go at once (no link). A booking whose meeting kind is not Google Meet sends at once.
- The format 3 Google Meet `booking_ack` **emails** (the visitor's, hers and an agency copy; any revision) are held the same way: the BEFORE INSERT trigger `resource_notification_zz_hold_for_meet` on `delivery_jobs` (function `hold_format3_confirmation`), named to sort after `resource_notification_before` (038) so the role is already set, writes them `pending` with `next_attempt_at = 'infinity'` and no send deadline unless that revision's meeting is already ready. The email claim never reaches such a row, and the gathered due work leaves it out (055).
- **Her Meet made:** `entry_finish_google_delivery` (re-made in 053, latest copy moved from `046:49`) releases the held emails of that revision (`next_attempt_at = now()`, then a wake), queues no `booking_details` email for format 3 (C8: the confirmation carries the link), and records Google's `iCalUID` (below); the trigger on the meeting record releases the held WhatsApp rows, adding the ready Meet and its calendar UID to their frozen facts. Held rows of a revision that is no longer the booking's, or of a booking no longer confirmed, are suppressed.
- **Still no Meet 30 minutes after the confirmation:** the team's notice "a confirmation is waiting for its Meet" is sent once (`message_meet_waiting`, a view: a confirmed format 3 Google Meet booking whose current revision's first `booking`/`moved` row is 30 minutes old with no ready meeting and no notice yet). It is a due row of the gathered `recovery_due_work` (lane `messages`), so the quiet timer wakes for it; the `messages` lane's claim queues the due notices first. The held rows go when the meeting is made (her readiness has already closed new bookings, P2).

### The daily message limit (C17)

`messages.daily_limit` (1–5,000; the first installation's example settings 300) counts the `messages` lane's WhatsApp and SMS rows made since midnight, India time, that will be or were sent (every state but `not_sent` and `suppressed`; held rows count, they go when the Meet exists). Reaching it writes the rest of the day's rows `not_sent: daily_limit` — **they are not sent later** — and queues the team's notice once that day. New messages go out again after midnight, India time. Codes count against their own limits ([format-3-phone-code.md](format-3-phone-code.md)) and are never stopped by it; booking and interest emails keep the email allowance (`email_budget`). The count is read without a lock (a cost guard: two transactions at the very limit may each pass one more, never a wait or a deadlock). MSG91 charges per message, so a misuse (SMS pumping) must never run up a bill (D-140). The runbook's section "The daily message limit" says what the team does.

## Rendering (Python `message_pack.py`; call C2)

- `render(pack, job)` takes the claimed row (its `template_keys`, `state`, `language`, frozen `snapshot` and, for the code, `values`) and answers, for WhatsApp `{template_name, language, header, body, buttons, text}` (`buttons`: one value per URL button, in order, or None for a fixed URL), for SMS `{flow_id, values, text}` (one value per `{#var#}`), for email `{subject, text, html, reply_to, attachments}`. It renders from the recorded `template_keys` and `state` and never derives another state. It raises `NotSendable(reason)` with a `not_sent_reason`: `template_unregistered` (the body is not registered for its current wording), `message_pack_missing` (no index entry, recorded keys that differ from the pack's, a gap without a value — a missing fact is never sent as `{gap}` —, or a pack revision that no longer holds every recorded key).
- **Values** are built only from the frozen facts with the pack's `formats` (`booking_values`, `interest_values`, `team_values`): day, time and `when` in India time, the fee line and her fee line by route (online and direct), the total, the booking number, her contact line written as the website's `reach()` writes it (no-break spaces in numbers; "WhatsApp or call" when the WhatsApp is the phone; her seller phone and email when every line is off), the birth lines (with "time not known"; a missing place drops ", {place}"), her seller line, the Meet code, the links. `prep` and `fill` are ports of `HV_MSG.prep` and `HV_MSG.fill` (lengths in UTF-16 units, as JavaScript counts them; WhatsApp free text cut at `waCut`; SMS plain spaces and at most `limits.smsValue` letters; a cut never splits a surrogate pair).
- **Parity with the control room's screen** (the session's strongest check): for every register row, every state it covers, at its shown and its longest values, Python's text equals `HV_MSG.text()`'s character for character — 5,564 of 5,564 texts, 932 of 932 email HTML bodies, 62 of 62 date and time words, 120 of 120 values, 918 limit checks with none over, on the pack of 634 templates (the builder's run; the runner is kept in the evidence folder).

## Format 3 emails from the pack (C6)

- **One renderer for format 3** (`email_messages.render_format3_message`, `contact_messages.render_format3_contact`): plain text from the parts and HTML in the fixed frame of `message_layout.py` (a port of the website's `message-email.js`: the frame, the facts table, the button, the sections, the seller line, the footer). The money session's English baseline for direct bookings and the "Doctor"/"clinic" words are no longer reached by format 3 and are removed from that path; versions 1 and 2 keep their words exactly (648 of 648 version 1/2 email jobs byte-identical in the builder's check).
- **Which pack kind an email is** (`pack_kind`, frozen into the format 3 claim's payload with its `state`, `language` and `pack_revision`, built once at the job's first claim and kept for every retry): `booking_ack` → `booking` / `bookingTeacher` (`moved` / `movedTeacher` after a move; `booking` again after a contact correction); `booking_cancelled` → `cancelled` / `cancelledTeacher`; `payment_review` → `paymentReview`; the agency copy is her kind; course interests' `acknowledgement` → `enqAck`, `teacher_notice` → `enqTeacher`. The email claims (`entry_claim_email_delivery`, latest copy moved from `051:135`; `entry_claim_enquiry_delivery`, from `001:2434`) are re-made in 053 for this; every version 1/2 job builds exactly today's payload. A format 3 email without its `state` is refused (`email_message_invalid`), never guessed. The email lanes render with the payload's own `pack_revision` (`message_pack_at`), as the message lanes do (review (a) M1). The email's reply-to is checked against the job's frozen `reply_to` when the send begins (`entry_begin_email_send`, re-made in 053 from `001:2270`: present and equal for a visitor's email, absent for hers and the agency copy; versions 1/2 keep the installation's one address).
- **No old-style email for a format 3 booking** (review (a) A2): "email me the details" (`POST /api/checkout/email-details`, `entry_request_receipt_copy`, re-made in 053 from `036:821`) answers `copy_unavailable` for a format 3 booking before any job, and the BEFORE INSERT guard (`hold_format3_confirmation`) writes any format 3 email job of another kind than `booking_ack`, `booking_cancelled`, `payment_review` and (since 080) `booking_reminder` as `suppressed` (`email_kind_unavailable`), so the version 2 words ("Doctor", "contact the clinic") can never reach a format 3 visitor.
- **Which emails a format 3 booking sends** (D-130's one confirmation): the visitor's `booking_ack` carries the confirmation with the Meet button, the receipt section (online) and the calendar file; her `booking_ack` is held the same way; moved, cancelled and contact-corrected in the pack's words. No `booking_details` email (C8).
- **The agency copy** (`copy_management_notification`, re-made in 053, latest copy moved from `038:843`) skips format 3 bookings unless the saved document's `messages.team_copy` is true (the first installation: false, D-131); when true, the copy carries no birth details.
- **Reply-to per message** (closes chunk 03 review R-8): a visitor's email replies to her published email (her email line while shown, else her seller email, which is always shown), frozen at queue time; hers and the team's carry none. `resend_email.ResendSender.send(…, per_message=True, expected_reply_to=…)` sends `reply_to` only when the message declares one and it equals the frozen one, allows 1–2 `.ics` attachments (base64, ≤ 16 KiB each, the METHOD matching the content type) and bounds the whole request at 256 KiB; versions 1 and 2 keep the one `REPLY_TO` and refuse attachments, exactly as before. The sending address must be a real mailbox that reaches the website's email (the runbook).
- **The message mode** (below) is checked once before every Resend send, in `ResendSender.send`, for all three callers (booking emails, interest emails, email codes). `hosting.py` **always** gives the sender the mode (review (a) A5), with `every_email` true when the installation's bootstrap is format 3: a format 3 (`per_message=True`) send always follows the mode and refuses with no mode (`message_mode_missing`, fail closed), even on an installation whose bootstrap file is still version 2; other sends follow it only while `every_email`, so versions 1/2 stay byte-identical.

## The calendar files and her Google event (C21, C22)

- **`calendar_file.py`**: an RFC 5545 file (CRLF; lines folded at 75 octets, never inside a UTF-8 sequence; text escaped), `METHOD:PUBLISH` or `CANCEL`, one `VEVENT` with `UID` = the Google event's `iCalUID` (recorded in the new column `meeting_events.ical_uid`, 053; `<booking number>@<site host>` when there is none), `ORGANIZER;CN="<brand>":mailto:<the sending mailbox>` (iTIP, RFC 5546, needs it in both methods), `DTSTAMP`, `DTSTART`/`DTEND` in UTC, `SUMMARY` = `cal.iTitle`, `DESCRIPTION` = `cal.iDesc`, `SEQUENCE`, `STATUS`, and a `VALARM` 30 minutes before with `cal.iAlarm` (not on a CANCEL), in the visitor's language. Attachment type `text/calendar; charset=utf-8; method=…`.
- **Which email carries which file:** the confirmation `booking-<number>.ics` (`SEQUENCE:0`); the moved email **two files**: the new time (the new Google event's `iCalUID`, because every move makes a new event, D-101) and `booking-<number>-earlier-time.ics`, the old time with `METHOD:CANCEL`, `STATUS:CANCELLED`, the old `UID` and `SEQUENCE:1`; the cancelled email the cancelled file, whose `UID` and times are those of **the latest meeting made** for the booking (the event the visitor's calendar holds, `message_meeting_made`; `<number>@<host>` only when no Meet was ever made); a contact correction's email, while the visitor's address is unchanged, carries beside the new event's file `booking-<number>-earlier-event.ics` cancelling the earlier event (its `UID`, `SEQUENCE:1`; a changed address gets one file, nothing is written to the old address). Every CANCEL file names the visitor as `ATTENDEE;RSVP=FALSE` (RFC 5546; review (a) M8). The words stay "for the calendars that accept it": what each calendar does with a cancellation is checked in Apple Calendar, Outlook and Gmail in the first installation's practice-accounts session (order 9) before any real send. No email carries an "Add to Google Calendar" link.
- **Google's `iCalUID`:** the worker's new 8-argument `finish_google_delivery(p_job, p_lease, p_state, p_provider, p_meet, p_error, p_delay, p_ical_uid)` records it (null or 3–255 printable characters); the 7-argument form stays and records none. `provider_meeting.ensure_meeting` returns it and `google_delivery.py` passes it when present.
- **Her Google event's guest follows the message mode** (review (a) A6): in practice mode the visitor's email is added as the event's guest only when it is on the practice list, else the list's first email; with no usable mode, no guest (`provider_meeting.py`; `google_delivery.run_google_delivery_once(…, message_mode=)`, passed by the `booking_records` lane). In live mode, the visitor as today.
- **Her Google event's words** (`provider_meeting.event_words`): title `cal.gTitle` and description `cal.gDesc` in her message language, with the booking number and the lookup link, from the current pack; with no pack loaded the event is still made with today's words (C22).
- **By kind (chunk 02, G1; 065).** A pack may carry calendar words for one kind (index `cal|calendar|<language>|meet`, `|phone` or `|visit`, beside the required `|-`); a file or her Google event uses its kind's entry when the pack has it, else `-` (`message_pack.calendar_key`). A visit's file also carries `LOCATION` = the frozen place's name and address (the business's own place, never a visitor's detail; not on a CANCEL).

## Course interests (the re-made admission, 053; call C19)

- `api_start_interest` gains an **8-argument** form `(p_id, p_receipt, p_fingerprint, p_payload, p_phone_key, p_email_key, p_receipt_key, p_turnstile)` (web; 045's 7-argument forms keep their grants but answer `turnstile_required` under format 3, fail closed). `p_turnstile` must be `'verified'`, which Python sets only after a passing Turnstile check of the request's `turnstile_token` (action `interest`); the request model refuses a `turnstile` key. The payload gains `language` (15 keys, `interest_payload_valid` re-made; one of the document's languages).
- **Limits** (after 045's quotas, under one interest lock): at most **3 interests per mobile number in 24 hours** and **60 an hour for the whole website** → `interest_limit_reached` (429).
- **Jobs:** the two Sheets rows as today; the teacher's notice `enqTeacher` by WhatsApp and SMS (`message_jobs`) and by email (the new `enquiry_delivery_jobs` kind `teacher_notice`, inserted with her notification address as its destination, while the email switch and her `enquiry_new` email cell are on and email is ready; it joins every list of enquiry email kinds in SQL and Python); the visitor's thank-you `enqAck` by WhatsApp and SMS and by email (`acknowledgement`, only with an email and while the read lists email for `enquiry_received`). **No `practice_notice` under format 3** (D-131). Reply-to: the thank-you → the teacher's published email; the teacher's notice → none (the visitor's email is in its body).
- **No course chosen** (`offer_id` null): the state key `course` is false (`nocourse`), and the content's own words ("Not decided yet") are used; `{course}` is never needed.
- The interest's frozen facts are built at its first claim (above). Python: `contact_routes.py` (Turnstile before admission; `turnstile_required` 409, `turnstile_unavailable` 503, `interest_limit_reached` 429), `storage.start_interest(…, turnstile=)`.

## Her change notices, "payment to review", and the team's notices

- **`movedTeacher`, `cancelledTeacher`** (to her: the booking number, the consultation, the old and new time or the cancellation, who it is for, the visitor's mobile and email, her bookings' link; neutral words, D-129 (5)) and **`paymentReview`** (to her: which booking, that its payment needs a look in her Razorpay screen, her bookings' link; never an amount promise or a refund time, D-128). All three follow her `booking_new` grid row (C9).
- **`teamNotice`** (email to the team): `account` — an astrologer's Razorpay account marked `credentials_refused` (form `refused`), `host_keys_missing` (`nokeys`) or `account_mismatch` (`mismatch`), with her name, the problem in plain words, the time and the next step; `meet_waiting` (`meetwait`); `daily_limit` (`daylimit`). The next steps named: "Replacing her keys", "Her keys, into her host value" and "If something goes wrong" ([format-3-payments-runbook.md](format-3-payments-runbook.md)), "What each failure looks like" ([format-3-meet.md](format-3-meet.md)), "The daily message limit" ([format-3-messages-runbook.md](format-3-messages-runbook.md)). This closes the money session's hand-on "an email to the team when an account is marked".

## In the read (S13, S14; call C25)

- **`site.channels`** (`public_read_channels`, re-made in 053, latest copy moved from `042:91`; STABLE now) lists, for each visitor-facing kind, `whatsapp` and `sms` too — in the order whatsapp, sms, email — while the channel's switch and grid cell are on, its connection is recorded ready, a pack is loaded and **every message of every pack kind on that grid row and channel, in every language of the document, is registered**. Email as before (the mail allowance). The new writers (`configure_message_pack`, `configure_message_connection`) refresh the read last (S16).
- **`site.phone_code`** (new key, `public_read_body` re-made, latest copy moved from `042:176`): the effective `booking_verification.sms`, so the booking panel knows whether to show the code step.
- Nothing else of the messages enters the read: no code, grant, template id, message, connection or seller key (S14).
- The website keeps its finished words ("Confirmation sent … by WhatsApp and SMS") whatever `channels` says (D-122): it builds every sentence about channels from `site.message_channels` (056; the owner's switches and grid, whether or not connected; [format-3-booking.md](format-3-booking.md), "The read's message channels") and never reads `channels` (the first installation's booking panel session, call C5).

## The MSG91 connector (Python `msg91.py`)

- **Host value** `BOOKING_MSG91` (protected): `{"version": 1, "installation_id": "…", "environment": "…", "authkey": "…", "whatsapp": {"integrated_number": "…"} | null, "sms": {"sender": "BKGSMS"} | null, "webhook_keys": ["…"]}` (one or two report keys). Parsed on its own (`msg91_value`, `host_msg91` → connector, report check, evidence; never raises); never in a `repr`, a log or the evidence, which says only whether it parsed and which channels it declares.
- `send_whatsapp(template_name, language, to, header, body, buttons)` through MSG91's bulk template endpoint (one recipient; `header_1`, `body_n`, `button_1`), `send_sms(flow_id, to, values)` through the Flow endpoint (`/api/v5/flow`, `template_id`, `short_url: "0"`, `recipients: [{mobiles, VAR1 …}]`), `check(channel)` (one harmless authenticated read: WhatsApp's activation read, SMS's flow list); `authkey` header, bounded timeouts, an injectable `httpx` transport, a 64 KiB answer cap.
- **Answers:** 401/403 → `message_credentials_rejected`; 400/404/405/409/413/415/422, or 200 with an error flag → `message_rejected` (never retried); 429/503 and connection errors (the request never left) → `message_provider_unavailable` (retried with backoff); 500/502/504, lost or garbled answers and read timeouts → **`delivery_unknown`, never sent again by itself** (MSG91 has no idempotency key).
- **Two names not in MSG91's published files** (the URL button's component key and the SMS flow's variable names) live in one place, `URL_BUTTON` and `SMS_VARIABLE`; they are confirmed on MSG91 before any real send (the first installation's practice-accounts session; the runbook).

## The lanes (worker contract; E14)

- **Two new lanes**, last in `worker/recovery.mjs`'s frozen list and in `recovery_contract.py`: `verification_sms` (resource `code`: the visitor's code SMS; a code request wakes the worker at once) and `messages` (resource `message`: every other `message_jobs` row — WhatsApp and SMS through MSG91, the team's emails through the existing Resend sender). SQL: their `worker_lane_turns` rows, `claim_recovery_turn` (latest copy moved from `001:732`) choosing `code` and `message`, `begin_recovery_run` (from `001:380`) turning the run cursor over **11 lanes** (`worker_release_next_cursor_check` 0–10). One unit of work per turn, as every lane.
- **The claim** `api_claim_message_job(p_lane) → jsonb | null` (worker): one due row of that lane (`pending` with `next_attempt_at` reached), leased for 90 seconds, with its real destination resolved now and returned in clear only to the worker login (`{id, lease_token, subject, booking_id, request_id, provider_id, revision, event_key, kind, recipient, channel, lane, language, state, template_keys, pack_revision, values_ciphertext, redirected_hint, attempts, created_at, snapshot, destination}`). On the way it closes rows that can no longer be sent: a booking's message of another revision or state, a confirmation or change after the consultation began, a code whose challenge is expired, verified or replaced by a later send (all `suppressed`; only the latest code goes); a row whose destination is gone (`not_sent: no_destination`). **A row whose lease ran out while `processing` becomes `delivery_unknown`** (`message_lease_lost`) and is never sent again by itself — one rule for every channel, because the send may already have reached MSG91.
- **The finish** `api_finish_message_job(p_id, p_lease, p_outcome, p_provider_request_id, p_error, p_redirected) → boolean` (worker): `sent` (with MSG91's or Resend's request id), `delivery_unknown`, `failed`, `not_sent` (`p_error` one of the nine reasons), `retry` (an outage: again after 30 s, 2 min, 10 min, 30 min, 2 h; the code lane after 15 s, 30 s, 60 s, 120 s, 240 s; `failed: message_attempt_limit` at the sixth attempt). `p_error` `^[a-z0-9_]{1,80}$`; false when the lease is not current.
- **One turn** (`message_delivery.run_message_job_once`): claim → the row's shape → the mode's route → the row's own pack revision (`message_pack_at`; a storage fault → `retry`, nothing sent) → the code's values (`phone_code.open_values`, code lane only) → `message_pack.render` (`NotSendable` → `not_sent`) → send → finish, with `redirected`. The team's email goes through `ResendSender.send(…, per_message=True)`; its `created_at` is the first attempt for Resend's 23-hour idempotency window, which the backoff stays inside.

## MSG91's delivery reports (hints only; E9, C18)

- One address, `POST /api/webhooks/msg91`, for WhatsApp and SMS reports (MSG91's "Webhook (New)", JSON). MSG91 signs nothing, so the team sets a custom header **`X-Booking-Webhook-Key`** in MSG91's panel whose value is one of `webhook_keys` (compared in constant time against both keys; two keys allow a change without a gap). No value on the host → 503; a missing, duplicated or wrong header → 401 (MSG91 then pauses that webhook, which is right for a wrong key). The route skips the content-type and strict-JSON checks and has its own size bound (128 KiB → 413).
- An authenticated body answers **200** `{code: "received"}` even when it names nothing we know (MSG91 pauses a webhook that answers 4xx); **a storage outage answers 503** so MSG91 retries (MSG91 pauses a webhook only on 4xx, as read). This is a stated deviation from the plan's "200 always" (§4.4), accepted by review (a) M7; the first installation's practice-accounts session (order 9) confirms on MSG91 that repeated 5xx never pause the webhook, and if they can, the route answers 200 instead. Only the request id, the status (`delivered`, `read`, `failed`), the time and a short failure code are read (at most 20 reports per body); the body is never stored.
- `api_note_message_delivery(p_provider_request_id, p_status, p_failure, p_reported_at) → boolean` (web and worker: the webhook runs in the web app) records each report once per `(request id, status)` in `message_delivery_events`, only for a request id of ours, and sets `message_jobs.delivery` to the furthest news (read, then delivered, then failed). **It never changes a booking, never re-sends and never creates due work.** A `failed` report on a visitor's confirmation is for the real control room's "Needs a look".

## The message mode (Python `message_mode.py`; call C16)

- Protected host values `BOOKING_MESSAGE_MODE` (`practice` | `live`) and `BOOKING_MESSAGE_PRACTICE_TO` (`{"phones": [1–10 E.164], "emails": [1–10]}`, strict JSON, distinct entries; the **first** phone and the **first** email are the owner's).
- **The rule (as the payment mode):** a development build, or a `test` or `development` installation, sends in `practice` only (missing or `practice` → practice; `live` → nothing); a sealed release in a `production` installation sends only the mode it declares (missing → nothing); anything but exactly `practice` or `live` → nothing. "Nothing" means every row `not_sent: message_mode_missing`; practice with no practice recipients → every row `not_sent: practice_recipients_missing`, and the code start answers `code_unavailable`.
- **In practice mode** a message whose destination is on the list goes to it; every other WhatsApp message, SMS and email — the visitor's, hers while she is not listed, the codes, the course interests', the team's — goes to the list's first phone or first email instead, with the same words; the row records `redirected: true` and keeps the real destination's digest only. `live` is declared only at opening, in the runbook's order.
- `configure_message_connection` also refuses `live` outside a production installation (fail closed). The evidence (`configuration_evidence.py`, `messages`) shows counts and booleans only.

## The team's steps

- **`message_connections.py`**, run inside the deployed app with the deployed values (as the money session's `provider_payments.py`, over an owner connection with `SET LOCAL` limits of 2 s for locks and 10 s per statement): `connect(channel)` (the channel declared in `BOOKING_MSG91`, the accepted mode, one authenticated read, then `configure_message_connection(channel, 'ready', mode, sender)`), `check(channel)` (a refused key or a missing value records `disconnected`; an outage changes nothing; a changed mode is refused), `disconnect(channel)`, `state(channel)`.
- **`message_connections(channel, state, mode, sender, checked_at)`** (053): `ready` or `disconnected`, the mode the deployed values declared, the sender (the SMS header, or the WhatsApp integrated number); never a secret. `configure_message_connection(p_channel, p_state, p_mode, p_sender) → {channel, state, mode, sender, checked_at}` is owner only and refreshes the read last.
- **The local command** `python -m tools.messages connect|check|disconnect --channel whatsapp|sms [--hidden-value]`, `load <pack.json> --reason "…"`, `ids <approved.csv> --reason "…"` — for local work and emergencies only; it refuses a development build (`runtime.contained_release()`), like `tools.payments`; the owner's address from `BOOKING_MIGRATION_DATABASE_URL` or a hidden prompt; output one JSON line of fixed words, the channel, its state, mode and sender. A local `check` with no MSG91 value refuses (`msg91_missing`) instead of disconnecting the deployed channel. The steps in order: [format-3-messages-runbook.md](format-3-messages-runbook.md).

## Her account's messages (058; none since 064)

Three kinds of the pack were queued by 058's sign-in for her account. Since 064 the website has no sign-in of its own ([room-plug.md](room-plug.md) §22), so none of them is queued any more, and a claimed row of these kinds left from before is closed, never sent. What they were:

| Kind | To | Channels | Grid | Lane | Values | Queued by |
| --- | --- | --- | --- | --- | --- | --- |
| `invite` | `her` | WhatsApp, SMS, email | `security` (no switch or cell) | `messages` (its daily limit applies to WhatsApp and SMS) | `astroShort` (from her names in the pack's `people`), and sealed `inviteId`, `user`, `herMobile` on WhatsApp and email (the button `…/studio#invite-{inviteId}`); the SMS has no variable (the fixed address) | the owner's `company_invite_provider` → `queue_provider_invitation` (subject `account`, event `invitation:<id>`, her `message_language`, else the document's first language) |
| `signinCode` | `her` | SMS | `security` | `verification_sms` (no switch, grid or daily message limit; her own site limit of 60 a day) | the sealed `code` | her sign-in, invitation and number-change challenges (`queue_provider_code_sms`, event `provider-challenge:<id>:<n>`) |
| `resetCode` | `her` | SMS | `security` | `verification_sms` | the sealed `code` | her forgotten-password challenges |

- **The table's checks only widen** (058): `message_jobs_subject_check` gains `account`; `message_jobs_subject_ids` allows `account` with her `provider_id` and no booking or request; `message_jobs_code_lane` allows `signinCode` and `resetCode` to `her` with a `provider-challenge:` key beside the visitor's `code`; `message_jobs_team_by_email` allows an email to her only for `account` / `invite`. Every existing row still passes.
- **Sendable or not:** her code is queued only while SMS is connected and the current pack holds a registered `signinCode` / `resetCode` SMS template (`provider_code_sendable`); otherwise nothing is written and her start answers `code_unavailable`. The invitation's rows follow the one queueing rule (`queue_message_row`, unchanged), so a channel that cannot send is recorded `not_sent: <reason>` and the owner's answer says so per channel.
- **The claim** (`entry_claim_message_job`, re-made once in 058 from 053's text, additions only): her code row is closed `message_code_expired` (challenge expired or used) or `message_code_replaced` (an older generation) at claim, and goes to the challenge's own number; an invitation row is suppressed `message_invitation_ended` when the invitation was used, revoked or expired, or her sign-in is disabled or she is archived, and goes to her sign-in number (WhatsApp, SMS) or her email (her email line, else her seller email). Everything else is byte-identical.
- **The worker** opens her sealed values through `provider_auth.open_values` (`message_delivery._values`), the visitor's through `phone_code.open_values` as before; `message_pack._values_for` builds `account` values with `account_values`. Practice mode redirects all three like every message. The number-change code goes in English (the owner reads it to her on the phone).
- **A restore** suppresses every queued `account` message with its values dropped; her code rows are on `verification_sms`, whose rows 055's barrier already suppresses.

## Grants and locks (S16)

- **Grants:** worker — `api_claim_message_job`, `api_finish_message_job`, `message_pack_current`, `message_pack_at`, the 8-argument `finish_google_delivery`; web and worker — `api_note_message_delivery`; web — the 8-argument `api_start_interest`; company — `plug_messages_state`, `plug_messages_record`, `plug_messages_pack` (080, the master's scope checked inside); owner only — `configure_message_pack`, `configure_message_connection`, `queue_format3_messages`, `queue_phone_code_sms`, `queue_provider_code_sms`, `queue_provider_invitation` (058), `queue_message_row_at` (080) and every helper. The read login gains nothing; no table is granted beyond the backup login's `SELECT`.
- **Locks:** the pack's load: its own lock, `intake_settings FOR SHARE`, `public_read_state` last; the connection's record: `public_read_state` last; the queueing rule runs inside the transaction of the change that caused it (the booking row is already locked) and takes no other row lock; the claim takes the booking row `FOR SHARE SKIP LOCKED`, then the message row `FOR UPDATE SKIP LOCKED`; the interest admission takes 045's order, then the interest lock after `intake_settings`.

## Due work (the quiet timer, D-118)

The gathered `recovery_due_work` (re-made last in 055) carries `('verification_sms', 'code')` and `('messages', 'message')` for `pending` rows whose `next_attempt_at` has come and expired leases, and the 30-minute "Meet waiting" check. A day-before reminder (080) is a pending row (or an email job) whose `next_attempt_at` is its due time, so it is due work only from then. `held` and `not_sent` rows, delivery reports and the held emails (`next_attempt_at = 'infinity'`, left out explicitly) are never due ([format-3-records.md](format-3-records.md), "The gathered due work").

## Backup (S20)

`message_packs`, `message_connections`, `message_jobs` and `message_delivery_events` are granted `SELECT` to the backup login and listed in `database/relations.json`. A restore marks every `processing` message `delivery_unknown` and suppresses code SMS rows with their sealed code dropped (055's barrier). A row's personal facts are erased a year after its consultation or interest; `not_sent` rows and reports are deleted after a year ([format-3-records.md](format-3-records.md)).

## Known limits

- **MSG91's two unpublished names** (`URL_BUTTON`, `SMS_VARIABLE`), whether a WhatsApp send's request id equals the report's `requestId`, the activation read's answer shape and whether an authentication failure can come as 200 are confirmed on MSG91 before any real send (the runbook).
- **A contact correction's second calendar file** (the earlier event cancelled) has no attach line of its own in the content yet (the line speaks of one file); a words change in the content adds it.
- **A correction re-sends by every channel** (C31), also when only the email changed: it makes a new Meet, so the WhatsApp confirmation and the email must both carry the new link.
- **After `disconnect`**, WhatsApp and SMS rows already queued are not closed at claim (the worker cannot read `message_connections`); they are sent while the host value still declares the channel, else recorded `not_connected`. Closing them at claim (review (a) M4) is open for the main agent.
- **Her WhatsApp and SMS go to her own WhatsApp line's number, else her phone line's, shown or not** (review (a) M5): an owner-set private notification number, like her notification address for email, is an open question for the real control room session.
- **A redirected email** leaves no mark in the email outboxes (only `message_jobs.redirected` records one); evidence of practice sends needs Resend's log.
- **A pack revision loaded after a message was queued** renders that message only while it still holds every recorded template key (keys are made from the words); when the words changed, the row is `not_sent: message_pack_missing` (the queued words are gone).
- **The day-before reminder** (chunk 04 B5) replaces C29's "no reminders". A WhatsApp or SMS reminder claimed at or after the start (the worker down for hours) is closed `message_deadline_passed`, never sent (`entry_claim_message_job`, 079); its email is closed by its send deadline. A contact correction less than an hour before the reminder's due time queues none (the one-hour rule).
- **`googleLink`** (the owner's calendar link to her) is in the pack but not queued yet; her account's other three messages are queued since 058 ("Her account's messages", above). The notices of sign-in changes (to the owner and to her) are P5's second half (the first installation's order 5), with their own kinds and wordings.
- **A failed delivery report** changes nothing by itself; showing it for a look is the real control room's.
