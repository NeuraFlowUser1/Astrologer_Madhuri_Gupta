# Booking a time under settings format 3

Migrations 043 (version 2.0, part P2, chunk 02), 048 (P2's end: the day answer and the next openings), 050 (part P3: checkout on her own account, and the booking paid at the consultation), 052 (part P4: the booking number, the language, her seller details, the second person) 054 (part P4: the visitor's phone code at a direct checkout; latest copy of `entry_reserve_checkout_v3`) 056 (the first installation's booking panel: her whole window in one free-times answer, the launch's `mode`, the read's `site.message_channels`; the receipt's new facts are in [format-3-records.md](format-3-records.md)), and chunk 04's 076 (the format: both routes, the website's account, `ages`, Hinglish), 077 (the read's routes, leave and closed days, the effective phone code, the lookup and age switches) and 078 (the visitor's route, the booker, the age and the guardian; no per-number limit), with the effective-times helpers of 041 and 043. Specification (the team's format 3 specification, outside this package): S1, S5, S6, S10, S12, S13a, S16 and S18. The public read itself stays defined in 042 (spec S13–S17; her readiness in 050). Her account, her readiness, the marks and the direct route are in [format-3-payments.md](format-3-payments.md); the phone code and Turnstile in [format-3-phone-code.md](format-3-phone-code.md); the booking's own facts in [format-3-records.md](format-3-records.md).

Under a saved format 3 document a visitor's booking works end to end: free times come from her own row (`provider_profiles.hours`) and her own booking times, checkout carries the **promise hash** of the service instead of v1/v2's whole-document `quote_version`, and every booking switch is refused by the database itself when it is off. v1 and v2 answers, requests and request fingerprints are unchanged.

## Her times and her hours

- **Her own notice, window and gap** (spec S5, the first installation's decisions D-100 and D-103). A provider may carry `timing: {"notice_minutes", "horizon_days", "buffer_after_minutes"}`, each `null` ("same as the website") or her own whole number; absent means all three are the website's. Her effective values come from `provider_timing(spec, provider)` (041), and every format 3 path uses them: free times, the day answer and the openings (below), checkout and its notice re-check, and the staff move. The gap **before** a booking stays one value for the whole website (`buffer_before_minutes`).
- **The window of N days is today and the next N − 1 days** (call C11), in the document's time zone: with 21 days, a booking can be made today and on the next 20 days, and day 21 has no times. The read publishes N.
- **Her hours mean "from start until she stops"** (call C1, spec S10). A window `10:00–12:00` offers a 30-minute consultation at 10:00, 10:30, 11:00 and 11:30 (with 30-minute steps), never at 12:00; a 45-minute one at 10:00, 10:30 and 11:00. Her grace minutes (none in the first installation) let the last consultation run over by that much; an extra start is kept only when it ends by the stop plus grace. Built by `provider_windows(hours, length)` (043) in front of the shared window algorithm.
- **A changed gap applies to bookings made afterwards.** A booking's claim stores the occupied range with the gap in force when it was made, so a booking already made keeps its gap; a staff move re-places the booking with her gap at the time of the move.

## Free times: `GET /api/availability?service_id=…&day=YYYY-MM-DD&questions=1`

Answered with `Cache-Control: no-store`. On a format 3 document the answer is:

```json
{"settings_version": 3,
 "service": {"id": "asha-first", "provider_id": "asha", "duration_minutes": 45, "questions": 1,
             "amount_paise": 60000, "timezone": "Asia/Kolkata"},
 "promise": "<64 hex>", "date": "2026-12-01", "server_now": "<timestamp>",
 "slots": [{"starts_at": "<timestamp>", "ends_at": "<timestamp>"}]}
```

- `promise` is `settings_digest(booking_promise(provider, service))`, the same hash the public read carries for this service (since 077 the default route's; for a person offering both routes the other route's digest is in the read's `promises`). The page echoes the chosen route's at checkout.
- `amount_paise` is the fee for this number of questions (× questions for `per_question` pricing).
- The slots are the starts of her weekly hours that fit before she stops (grace and extra starts included, above), within her notice and her window, in the document's timezone, minus every start whose occupied range (the consultation plus the website's gap before and her gap after) meets a live claim on **her** time (another astrologer's claim never blocks her). A held booking whose hold has run out no longer counts.
- **Refusals:** the service is unknown, not hers or switched off, her booking is off, she is hidden, archived or a draft, she has no hours, her Meet cannot be made (her Google calendar is not connected or must be reconnected: [format-3-meet.md](format-3-meet.md), "Her booking follows her Google connection"), no payment route is offered (online needs the account that serves her ready, her own or since chunk 04 the website's; [format-3-payments.md](format-3-payments.md), "Her readiness"; since 054 a direct route is ready whenever her Meet can be made), or `questions` does not fit the service: `422 invalid_request` (the database answers `service_unavailable`). The big switch off: `404 booking_disabled`. A database failure: `503 temporarily_unavailable`.

### The day's state: `taken` and `day` (048)

The format 3 answer also carries two fields, so a booking panel can say "Taken", "Off", "Full" and "Passed" truthfully:

```json
{"…": "every key above", "taken": ["<timestamp>", "…"], "day": "open"}
```

- `taken` lists her starts that day, for this service's length, whose consultation would overlap a **booked** consultation's own time (`bookings.starts_at`–`ends_at` of a live claim; gaps are not counted; a held booking whose hold has run out does not count) and that are still ahead of her notice, in ascending order and as the same JSON value as `slots[].starts_at` (a timestamp with its offset). A start closed only by a gap, or by her own leave or close time, is not listed. It never says who booked or what (spec S14).
- `day` is one of:
  - `off` — no start that day for her (her day off, a day before today, a day past her window), or every start meets her own close time (leave);
  - `open` — at least one free start;
  - `passed` — no free start, and every start she did not close has passed or is inside her notice;
  - `full` — no free start, and at least one start ahead of her notice is closed by a booking or by the gap beside one.
  A day closed only by days off, leave or time is **never** `full` (the fairness rule of the first installation's control room).
- `slots`, `taken` and `day` come from **one** query over one listing of the day, so the three always agree. The listing is `provider_day_starts(spec, provider, length, day, now)` (048, STABLE): the unchanged window algorithm on her effective times and `provider_windows`, with the day's own local midnight as "now", a zero notice and the day's local end as the deadline, so every start of the day is listed once; a day before today or past her window (C11) lists nothing. Each start is then classed against the real time, her notice and her live claims, in this order: **booked** (as `taken` above), **closed** (its occupied time, with the gaps, meets a claim with a close reason: her leave or close time), **passed** (passed, or inside her notice), **gap** (only a gap beside a booking closes it), **free** (exactly the starts in `slots`).
- 048 holds the latest copy of `entry_available_times_v3` (re-made there with every check of 043's copy unchanged); it runs under `available_times`' existing locks.
- The two code answers (`service_unavailable`, `booking_disabled`) are unchanged and carry neither field. Python passes the answer through untouched (`availability.py`, `application.py`).

### Her whole window in one answer: `GET /api/availability?service_id=…&from=YYYY-MM-DD&days=N&questions=1` (056)

A booking panel that draws three weeks would otherwise ask 21 times per service, against the 60-a-minute limit, and wake the database 21 times. The range form answers every day of a range at once:

```json
{"settings_version": 3,
 "service": {"id": "asha-first", "provider_id": "asha", "duration_minutes": 45, "questions": 1,
             "amount_paise": 60000, "timezone": "Asia/Kolkata"},
 "promise": "<64 hex>", "server_now": "<timestamp>", "from": "2026-12-01",
 "days": [{"date": "2026-12-01", "day": "open", "slots": [{"starts_at": "<timestamp>", "ends_at": "<timestamp>"}], "taken": ["<timestamp>"]}]}
```

- **One form per request:** `day` alone (the day answer above, unchanged byte for byte) or `from` with `days`. Both, neither, or `from` or `days` alone: `422 invalid_request`, checked before the rate limit (as the required `day` was before), so a malformed request costs no allowance.
- **`days`** is a whole number from 1 to **her** window (`provider_timing`'s `horizon_days`, 21 for the first installation); anything else is `422 invalid_request` (the database answers `service_unavailable`; Python refuses outside 1–366 before asking it). `from` may be any date: a date before her today or past her window comes back `off` with empty lists, exactly as the day answer says of it (C11).
- `service` is exactly the day answer's object and `promise` its hash; `days` has exactly N objects, one per consecutive date ascending from `from`, each with exactly `date`, `day`, `slots` and `taken`, and each equal to what the day answer says of that date at the same moment (`day`, `slots` and `taken` as in "The day's state" above). There is no top-level `date` (that is the day form's).
- **The same locks, admission and refusals as the day answer:** the same rate scope (one range request is one request of the 60 a minute per visitor address, counted together with day requests), the same refusals and codes (`422 invalid_request` for an unknown, switched-off or not-ready service or a number of questions that does not fit; `404 booking_disabled` with the big switch off; `503 temporarily_unavailable` on a database failure). `Cache-Control: no-store`.
- **SQL:** `available_times_range(p_service, p_from, p_days, p_questions)` (056; web only), as `available_times`: the shared maintenance barrier, the caller check, `locked_settings_version()`; format 3 → `entry_available_times_range_v3`, any other document → `service_unavailable` after the same control admission (versions 1/2 never send the range form, and `available_times` with its v1/v2 path is not re-made). The entry runs every check of the day entry (048) in its order, then **one** query: for each date of the range, the day entry's own aggregate over `provider_day_starts` at one instant, so the whole range reads one snapshot. `jit` is off for it, as for the openings.
- Python: `availability.available_range` (the same checks and pass-through as `available_times`), `Store.available_range`, the `/api/availability` handler in `application.py`. The panel uses the day form to refresh one day before "Continue".

## The next openings: `GET /api/openings` (048)

```
GET /api/openings   (GET or HEAD only; a query string is ignored)
200 {"contract": 1, "revision": "<the read's revision>",
     "providers": {"<id>": [{"date": "YYYY-MM-DD", "time": "HH:MM"}, … at most 3, earliest first]}}
```

- Every answer has `Cache-Control: no-store` (and `Referrer-Policy: no-referrer`, `X-Content-Type-Options: nosniff`). In this order: a `Host` that is not exactly the installation origin's host answers **421** `{"code": "website_address_required"}`; a path other than `/api/public-read` or `/api/openings` answers **404** `{"code": "not_found"}`; a method other than GET or HEAD answers **405** with `Allow: GET, HEAD`; any failure (the database, a saved document that is not format 3, an answer of the wrong shape) answers **503** `temporarily_unavailable`.
- `providers` has a key for exactly each astrologer the public read lists as bookable (readiness included), with an empty list when nothing is free in her window. No ids are taken: the page keeps the ones it shows.
- A start counts when her **shortest enabled service** is free at it by exactly the free-times rule above (her hours, notice, window and gap, every live claim including her leave), in the document's time zone (the date and time are local). It looks no further than her own window and stops at three. The clock is the server's.
- `revision` is the public read's stored revision at that moment (`public_read_state.revision`, which every writer keeps equal to a freshly built read, spec S16), read in the same query; a page that holds a read of another revision should not use the answer.
- The light entry checks the answer's shape before sending it (exact keys, `contract` 1, a 64-hex revision, provider ids, at most three `{date, time}` per astrologer in ascending order); anything else is a 503.
- **Where it is served:** the light read entry (`engine/appointment_system/public_read.py`, generated as `api/public-read.py`) answers it by path, with the read's own login and limits (one connection, READ COMMITTED and READ ONLY, `statement_timeout` 3 s, `lock_timeout` 2 s); the database call is `public_openings()` (048; spec S19), which runs the read's caller check first and then builds the whole answer in one query (with `jit` off, so a call costs milliseconds, not the ~400 ms of compilation the walk's planner estimate would trigger). Cost: one day listing per astrologer per day walked, stopping at three free starts or her window's end; for five astrologers and 21 days, a few milliseconds when times are free and about 0.1 s when every window is closed. The address `/api/openings` reaches that function through its own generated entry file `api/openings.py`, byte-identical to `api/public-read.py` (the light entry dispatches by path), with no rewrite (the first installation's booking panel session, call C4; [hosting-source.md](hosting-source.md)).

## The booking policy carries the read: `GET /api/booking-policy` (065, ruling W-R1; 069, ruling T-R)

The format 3 policy answer (`entry_public_policy_v3`, re-made in 065 from 044) keeps its narrowed keys
(`settings_version`, `server_now`, `schedule_browsing_open`, `booking_verification_policy_hash`, `required_contacts`,
`booking_verification`; Python adds `receipt_access`) and adds `read`: the body `/api/public-read` serves **without the website's switches and reviews** (`site_catalogue`, `reviews`; since 069, ruling T-R), with the **whole read's** `revision`, from the same functions, so there is one source and a server-drawn page holding the whole read can tell it is the same version. A booking page drawn by the browser (003's and 004's, through lane W's interface, and
`format-3.mjs`, which now requires it) takes its providers, services and each service's meeting kinds from `read`
and never calls `/api/public-read` itself (spec S18: the read's site key stays the website server's). Proved by
`test_sql_format_3_gains` (`MeetingKindsSQL.test_the_booking_policy_carries_the_read_from_one_source`) and `test_sql_read_limit` (`Policy`).

**The read's size limit (069).** The whole read is kept under 120,000 bytes as `/api/public-read` serves it (compact JSON, its `revision` included), counted for the largest read the saved settings and each person's profile can give, whatever the booking switch, the email connection and each person's readiness are. Every save of the settings (`company_save_settings`, `operator_save_settings`, the installation's first document) or of a person's profile (the owner's, the operator's, the staff save and the set-up's first profiles) calls `public_read_size_guard()` inside its own transaction and is refused with `P0422 read too large` (the plug's `422 read_too_large`) above it; nothing is saved. Python refuses a settings save earlier only when the document alone certainly makes the read too large (`read_budget.py`); the exact rule is the database's alone.

## The checkout context: `POST /api/checkout-context`

For every settings version it asks `booking_browsing_open()`: `true` only when booking is admitted, a saved policy exists and `intake_settings.schedule_browsing_open` is on. It hands no document to the route. Closed: `503 booking_unavailable`, with no cookie. `/api/booking-policy` answers format 3 only in its narrowed form since 044 (no document; see [format-3-staff-and-interests.md](format-3-staff-and-interests.md)), and since 065 with the public read beside it ("The booking policy carries the read", above).

## Checkout: `POST /api/checkout`

The format 3 request, from the free-times answer:

```json
{"request_id": "<new uuid>", "full_name": "…", "phone": "+91…", "email": null,
 "service_id": "asha-first", "starts_at": "<a slot's starts_at>", "questions": 1,
 "birth_date": "1990-04-12", "birth_time": "06:30", "birth_place": "…", "notes": "",
 "normalization_version": 3, "promise": "<64 hex>", "booking_for": "self", "language": "hi"}
```

A service that offers more than one meeting kind (its `meetings`, chunk 02 G1, below) also sends `"meeting": "google_meet" | "phone" | "in_person"`, the visitor's choice. A provider offering both payment routes (chunk 04 A1, below) also sends `"payment": "online" | "direct"`; someone booking for another person may send `"booker_name"` and `"relation"`, and a website that asks the patient's age sends `"age_years"` and, for a child, `"guardian": true` (chunk 04 B4, below). A direct booking also sends `"phone_grant": "<64 hex>"` (from `POST /api/phone-code/check`) while the direct promise's `phone_code` is `true` (the effective phone code, 077), or `"turnstile_token": "<Cloudflare's token>"` while it is `false`; a service that asks for a second person (`second_person` in its preparation) also sends `"person2": {"name": "…", "birth_date": "…", "birth_time": "…", "birth_place": "…"}` (the birth fields only while birth details are on).

- `promise` replaces `quote_version`; exactly one of the two is sent. With `promise`: `normalization_version` is 3, there is no `payment_method`, `booking_for` is `self` or `other`, and `declaration: true` (the permission tick, exactly the JSON value `true`) is sent exactly when `booking_for` is `other`. Anything else is refused `422 invalid_request` before the database is asked.
- `email` may be left out (normalization version 3) while email verification is off.
- `language` (`en`, `hi` or, since chunk 04, `hi-Latn`, the page's language) is required with a `promise` and must be one of the document's languages (`invalid_details` otherwise); it is kept on the booking and its messages use it. `phone_grant`, `turnstile_token`, `language` and `person2` are refused without a `promise` (422), and `turnstile` itself is never accepted from a request (422): Python adds its own verdict after checking `turnstile_token` ([format-3-phone-code.md](format-3-phone-code.md), "Cloudflare Turnstile").
- `meeting` (065) is refused without a `promise` and outside the three kinds (422 `invalid_request`, Python's request model); which kinds a service offers is the database's to judge (below).
- `payment`, `booker_name`, `relation`, `age_years` and `guardian` (chunk 04) are refused without a `promise` (422); their values and pairings are Python's request model's (below), the rest the database's. The database counts any of them only when it holds a value (a JSON `null` is no member).
- Fields not used (`quote_version`, `payment_method`, `promise`, `booking_for`, `declaration`, `phone_grant`, `language`, `person2`, `meeting`, and since chunk 04 `payment`, `booker_name`, `relation`, `age_years`, `guardian`) never enter the stored payload or its fingerprint, so v1 and v2 requests keep their exact fingerprints. `turnstile_token` never does; `phone_grant` is forwarded only as its keyed digest; Python's Turnstile verdict is added after the fingerprint is made, and SQL compares the request without it, so a retried booking answers `existing` whatever Cloudflare answers later ([format-3-phone-code.md](format-3-phone-code.md)). The panel sends `turnstile_token` at checkout only when `promise.phone_code` is `false`.
- The route is the one the visitor chose among those offered, or the one offered (online or direct, [format-3-payments.md](format-3-payments.md), "Her route"; chunk 04 A1, below); `payment_method` is never accepted. **Online:** Python sends the host's ready accounts (`ready_accounts`: every provider's active record that fits the mode rule, has its merchant's webhook secret and the provider journal), and the database reserves only when the account that serves her (her own, or since chunk 04 the website's, named `*` in the list) is ready and is one of them ("Checkout on her account" there). **Direct:** no account and no Razorpay value are needed, but the visitor's phone must be proved (below).

Every answer has `Cache-Control: no-store`. Every refusal marks the request's admission `rejected` and books nothing; a committed request replays as the same booking.

| Code | HTTP | When |
| --- | --- | --- |
| `reserved` (receipt and payment launch) | 200 | online: a held booking, its claim and a payment order on her own account; the launch carries her `key_id` and (056) the order's `mode` (below) |
| `reserved` (receipt, `checkout: null`) | 200 | direct: a confirmed booking and its claim, no payment order (below) |
| `phone_code_required` | 409 | direct, the effective phone code on (the promise's `phone_code`, 077): no `phone_grant`, or one that is not an unconsumed, unrevoked, unexpired grant of this context for exactly the booking's phone; message "Please confirm your mobile number with the code we send you." |
| `turnstile_required` | 409 | direct, the effective phone code off: no passing Turnstile check; message "Please complete the check on this page and try again." |
| `turnstile_unavailable` | 503 | direct, the effective phone code off: Cloudflare or the secret is unavailable; message "We could not complete the check just now. Please try again shortly." |
| `existing` (same answer) | 200 | the same request again after it committed |
| `promise_changed` | 409 | the service's promise is no longer the one the page showed (below) |
| `option_unavailable` | 409 | `booking_for: other` while `site.booking_for_someone_else` is off; any birth field (the second person's too) while `site.birth_details` is off; (chunk 04) a `payment` route she does not offer now; `age_years` or `guardian` while the website does not ask the age |
| `payment_choice_required` | 422 | (chunk 04, A1) she offers both routes and the body names none; message "Choose how you want to pay." |
| `guardian_required` | 422 | (chunk 04, B4) the age given is under the website's `ages.adult_from` and the booking is for oneself, or names no booker, or carries no `guardian: true`; message "A parent or guardian must book for a child and agree." |
| `upgrade_required` | 409 | a v1/v2-shaped request (`quote_version` or `payment_method` present) on format 3; any request on a version 1 or 2 document (since 072, plan J11: only a 1.x database between the move's steps 5 and 6 holds one, with booking off, so booking's own `booking disabled` answers first); the admission ends rejected |
| `service_unavailable` | 409 | unknown service, or her booking closed for any reason (promise `null`) |
| `invalid_time` | 409 | a `starts_at` that is not a time with an offset |
| `time_unavailable` | 409 | not one of her free starts now (by her own times and hours, above), her notice passed while waiting, or the time was just taken |
| `checkout_in_progress` | 409 | this context already holds an unresolved booking |
| `context_expired` | 409 | the context has expired |
| `request_conflict` | 409 | the request id was used with other details |
| `request_rejected` | 409 | the request was already refused |
| `verification_required` | 409 | email verification is on and there is no valid grant |
| `invalid_details` | 422 | name, phone, email, birth or notes fields fail their rules; questions do not fit the service; `other` without the tick or the tick with `self`; a direct booking without a phone; `language` missing or not one of the document's; (chunk 04) `booker_name` (2-100 characters after trimming, no control character) or `relation` (one of the seven codes) with `booking_for: self` or out of their rules, `guardian` other than `true`, `guardian` with `self` for an adult, and, while the website asks the age, `age_years` missing or not a whole number 0-120 (this answer then also carries `"fields": ["age_years"]`); `person2` for a service that does not ask for it, or not of its shape; her saved entry has no `seller` or `message_language` (a document saved before 052) |
| `preparation_required` | 422 | a field the service requires is empty (the second person, or their name or a required birth field, included) |
| `meeting_required` | 422 | (065) the service offers more than one meeting kind and the body names none; message "Please choose how you would like to meet." |
| `invalid_request` | 422 | (065) the body names a kind for a service offering one kind (its own one, or the website's), or a kind the service does not offer; (chunk 04) a `payment` other than `online` or `direct` |
| `meeting_unavailable` | 409 | (065) the chosen kind is offered but cannot be booked now (a Google Meet while her calendar needs reconnecting); message "This way of meeting is not available just now. Please choose another." |
| `payment_not_configured` | 503 | online: the account that serves her is not ready, or the host's ready list does not carry it (her account is then marked `host_keys_missing` when the host has no usable record for it) |
| `rate_limited` | 429 | the context's seventh admission within an hour |
| `booking_disabled` | 404 | the big switch is off |

Every answer other than `promise_changed` carries only `code` and `message` (and an asked age left out also `"fields": ["age_years"]`, chunk 04). Since chunk 04 there is no per-number limit on bookings paid at the visit (RD-89): `direct_limit_reached` is gone.

**The payment launch** of a format 3 online booking (`checkout.py` `resume_checkout`, for `POST /api/checkout` and `POST /api/checkout/resume`) is `{"key_id", "order_id", "amount_paise", "currency", "mode"[, "email_optional"]}`: since 056 `mode` is the payment order's own mode, `"test"` (a practice order, an `rzp_test_` key) or `"live"`, so the panel's browser module accepts a practice key only for a practice order and a live key only for a live one, never deciding from the page. Versions 1 and 2 launches carry no `mode` and are unchanged (the key is added only when the receipt carries a format 3 booking number); a saved order whose mode is neither value makes the launch refuse (`503`).

### `promise_changed` and the resubmission rule

```json
{"code": "promise_changed", "message": "…",
 "promise": {"provider_id": "asha", "service_id": "asha-first", "payment": "online", "amount_paise": 70000,
             "maximum_questions": 1, "pricing_kind": "fixed", "duration_minutes": 45,
             "cancellation": {"rule": "talk", "hours": null}},
 "promise_digest": "<64 hex>"}
```

- `promise` is the current promise object and `promise_digest` its hash, both from the database; nothing else from the database passes through. An answer whose promise is not an object or whose digest is not 64 lowercase hex is treated as an unknown outcome (`503`).
- The panel redraws the summary (fee, route, rule, length) from `promise`, and once the visitor confirms again it resubmits with `promise: <promise_digest>` and a **new** `request_id` (the old one is now `rejected`), with **no** extra read.
- Each context admits only **six requests per hour**, so the page must never loop on a stale hash.
- Only a change to what this service promises refuses a checkout: the owner changing another astrologer's fee, a message switch or her own contact lines never does.

### The booking paid at the consultation (a `direct` promise; 050, 054)

While her route is direct (online payment off for her or for the whole site, or, since chunk 04, the route the visitor chose among two), her promise carries `payment: "direct"` and **`phone_code`** (the effective phone code since 077: the owner's switch "Check the visitor's phone with a code", `booking_verification.sms`, while SMS can send the code: the SMS connection `ready` and the code template registered in every language of the website; 054, 077), and checkout takes the direct branch. Since 054 the direct route is ready whenever her Meet can be made; until 054 it read closed ([format-3-payments.md](format-3-payments.md), "The hand-on to the messages session").

- **The visitor's phone is proved first** ([format-3-phone-code.md](format-3-phone-code.md)): while `phone_code` is `true` the request carries `phone_grant`, a grant from `POST /api/phone-code/check` bound to this context and exactly the booking's phone, consumed in the booking's own transaction (`phone_code_required` otherwise); while it is `false`, a `turnstile_token` that Python verifies (`turnstile_required`, `turnstile_unavailable`). A flip of the switch, the SMS connection or the code template between the read and checkout answers `promise_changed` with the new promise, so the panel shows or drops the code step before booking.

- No Razorpay account and no Razorpay value on the host are needed; `p_expected` is ignored; no Razorpay request is made at any point.
- The phone is required (`invalid_details` without one). There is no limit on a number's open direct bookings (chunk 04, RD-89; the owner's words: "it should be limitless"): 078 removed the count, its lock on the number and `direct_limit_reached`; the phone code or the "are you a person" check still guards every one.
- The booking is inserted `confirmed`, `payment_method 'direct'`, with no hold (`hold_expires_at` null), `receipt_expires_at` = its end + 24 hours, its claim, and **no payment order**; the context's `active_checkout_id` stays null, so the visitor can book again from the same page.
- The jobs a paid booking gets when its payment is accepted are queued at once: `booking_ack` to the visitor (only with an email), to her and to the agency, `booking_calendar` for her Meet (only while `meeting` is `google_meet`), and both Google Sheets rows.
- Python answers 200 with the receipt and `checkout: null` (as version 2's clinic booking), then wakes the worker.

**The receipt of a direct booking** (`booking_receipt_facts`, 051): `payment_method "direct"`, `order_state "not_required"`, `payment_state "due_to_provider"`, `amount_due_paise` the fee while confirmed (0 once cancelled), and `direct_note` (the frozen note; present only for direct bookings). It never carries a UPI ID or any other payment detail. Every receipt answer (checkout's, the receipt page's, the lookup's detail) carries `direct_note` for a direct booking only; a direct booking without a valid frozen note makes its receipt refuse (fail closed). The engine's English email says to pay her at the consultation, in the way the visitor agrees with her, that no online payment has been taken, shows her English note, and ends with "For a new time, or about your fee, please contact <her name>." (D-129); the words in both languages come with the messages session.

## Paying: one route, or the visitor's choice (chunk 04, A1; migration 078)

A person may offer both routes (`payment.direct: true` beside `payment.online: true`, RD-88). The routes offered are the
read's (077 `public_read_routes`): **online** while the website and she pay online (`site.online_payment` and
`payment.online`) and the account that serves her is ready; **direct** while her `payment.direct` (absent: not
`payment.online`, today's meaning) allows it, or whenever online is not offered. With **one** route the read is
exactly as before and the request names none (it may name it). With **both**, her read entry carries `payments`
(`["online","direct"]`, her default first) and each promised service `promises` (route → digest) beside `promise` (the
default route's); the page shows the choice inside its pay step (no step is added) and sends `payment` with that
route's promise.

- The database checks the route against the offered routes (078 `entry_reserve_checkout_v3`): a route not offered now is
  `option_unavailable` (409); none named while two are offered is `payment_choice_required` (422); a word other than
  the two is `invalid_request` (422). The promise checked is the chosen route's (077 `booking_promise_route`), so a
  promise of the other route is `promise_changed` carrying the chosen route's promise.
- A direct choice is guarded exactly as every direct booking: the chosen route's promise says whether the code or
  Turnstile proves the phone. The frozen terms and `payment_method` record the chosen route.
- Online not ready while direct is allowed: she stays bookable with direct only; never "temporarily unavailable".

## Booking for someone else: the booker, the relation, a child's age (chunk 04, B4; migration 078)

- With `booking_for: "other"` the request may carry `booker_name` (2-100 characters, the person booking) and
  `relation` (`parent`, `child`, `spouse`, `sibling`, `other_family`, `friend` or `ward`); with `self` neither
  (`invalid_details`; Python's model: `invalid_request`).
- A website asking the patient's age (`ages: {"asked": true, "adult_from": 12-21}`, settings, 076; the read's
  `site.ages`, 077, so the page shows the age fields) requires
  `age_years` (a whole number 0-120; missing: `invalid_details` with `"fields": ["age_years"]`); a website not asking
  it refuses `age_years` and `guardian` (`option_unavailable`).
- Under `adult_from` the booking is for someone else (`booking_for: "other"` with the permission tick), names its
  booker and carries `guardian: true` (the booker states they are the parent or guardian and agree); otherwise
  `guardian_required` (422). The booking keeps `guardian_at`, the checkout's instant, as the agreement's proof;
  an adult's `guardian: true` with `other` is accepted and keeps no time.
- The doctor's messages carry them (`Booked by`, `Relation`, `Age`, `Guardian agreed`; [format-3-messages.md](format-3-messages.md)),
  and so does the room's booking detail ([room-plug.md](room-plug.md)); their removal at erasure is in
  [format-3-records.md](format-3-records.md).

## The read's message channels: `site.message_channels` (056)

Beside `site.channels` (what will really be sent: the switch, the grid cell, the channel connected and every template registered, and email's allowance; [format-3-messages.md](format-3-messages.md)), the read carries, for the same three visitor-facing kinds `booking_confirmation`, `booking_changed`, `enquiry_received`, **the channels the owner's switches and grid turn on, whether or not they are connected**: `message_channels[k]` lists, in the order `whatsapp`, `sms`, `email`, each channel whose `messages.channels.<channel>` and `messages.grid.<k>.<channel>` are both `true` (`public_read_message_channels(spec, kind)`, 056, IMMUTABLE). It never reads a connection, the pack, a registration or the mail allowance, so `channels[k] ⊆ message_channels[k]` always. The website's finished sentences about channels ("Your confirmation has been sent … by WhatsApp and SMS") follow `message_channels`, so they change with the owner's switches and never with what happens to be connected (the first installation's D-122, call C5); the website does not read `channels`. `public_read_body` (re-made in 056 from 053's copy) adds only this key; 056 refreshes the read last (S16). The website's strict read check lists the key.

## The read's routes, leave and closed days (077)

Migration 077 adds to the public read (and so to the booking policy's `read`):

- **Routes.** A person offers `online` while the site's and her online switches are on and the account holding her payments (hers, or the website's for `payment.account: "website"`) is ready, then `direct` while her `payment.direct` (absent: not `payment.online`) allows it or online is not her switch route (`public_read_routes`). One route offered: her object is exactly as before 077. Both: `payment` is the default (`online`), `payments` is `["online","direct"]`, her `direct_note` is shown, `cancellation` is the online route's rule, and every promised service carries `promises` (`{"online": <digest>, "direct": <digest>}`) beside `promise` (the default route's). Neither: `booking: false`, `payment: null`. While her account is not ready the online route is simply not offered. `booking_promise(provider, service)` is the default route's promise; `booking_promise_route(provider, service, route)` is one route's, or null while that route is not offered.
- **Leave and closed days.** A closure saved with a public part shows as the person's `away: [{"starts_at", "ends_at"}]` (dates only) or the site's `closed: [{"starts_at", "ends_at", "names"}]`. A closed day that some covered person has reopened shows as `away` for each covered person who has not. Each list appears only when not empty, holds at most 100 entries, earliest first, and only entries that end after the read's last refresh; instants are UTC text (`YYYY-MM-DDTHH:MM:SSZ`). The reason never reaches the read; the page hides entries already past.
- **One revision everywhere.** `refresh_public_read` fixes its instant before it builds the read and stores it as `public_read_state.changed_at`; every later read lists the closures as at that instant, so the stored revision, `/api/public-read`, the booking policy and `/api/openings` always name the same revision.
- **Phone code.** `site.phone_code` and a direct promise's `phone_code` are the effective phone code ([format-3-phone-code.md](format-3-phone-code.md)).
- **The lookup and the age fields.** `site.lookup` (`"name_phone"` or `"code"`) and `site.ages` (`{"asked", "adult_from"}`) are the settings' own values, present only when the settings carry them (absent: the name-and-phone lookup, and no age asked). A page draws "My booking" and the age fields from them, so it follows the room's switches; a website whose settings carry neither reads exactly as before.
- **Size.** The size guard (069) also counts what a second route (`payments` 31 bytes, each promised service's `promises` 165 bytes, her note and rule), the phone code turning off and the closures can still add (a closed day one person later reopens shows as leave for each of the others). Measured on PostgreSQL 16: ten people with both routes, thirty services and the switches and reviews at their full words budget: 110,901 bytes (kept); ten people with both routes, ten leave days each and twelve named closed days: 63,387 (kept); all of these together: 128,314 (refused, `read_too_large`).

## Meeting kinds per service (chunk 02, G1 and G3; migration 065)

Contract: `docs/format-3-gains.md` sections 2, 5 and 15. Every rule below is judged by Python (`settings.py`, the request
model) and by SQL (`validate_business_v3`, `settings_service_valid`, the checkout), with the shared vectors of
`tests/fixtures/format-3-gains/` (`meetings.json`, `direct-per-phone.json`). A document without the new members answers
exactly as before: the same read, the same promise, the same checkout.

**The settings.** A service may carry `meetings`, an ordered list of one to three different kinds of `google_meet`
(video on her Google calendar), `phone` (she calls the visitor's mobile at the booked time) and `in_person` (at a place);
`internal` stays the website's own value only. Without `meetings` a service offers the website's `meeting`. A service
offering `in_person` may carry its own `location` (`{name, address, maps_url}`, the website's place rules); without one
the website's `location` must exist, and a place on a service that does not offer `in_person` is refused. The website's
`location` is now allowed while its own `meeting` is `in_person` (still required then) **or** any service's `meetings`
lists `in_person`. A document in which any service offers `phone` must list `phone` in `required_contacts`. G3's
top-level `direct_per_phone` and its hook `direct_open_limit` are gone since chunk 04 (RD-89: a document carrying the
member is refused, 076; 078 dropped the hook). The plug saves `meetings` and `location` with `fees.save`, master only
(room map section 9.3).

**Readiness per kind** (`meeting_ready(provider, kind)`): `google_meet` needs her calendar grant current, on her
calendar `provider_calendar_resource(her id)` (`calendar` for a converted website's `default`, G7,
[format-3-meet.md](format-3-meet.md)); `phone` and `in_person` need nothing beyond what she needs today. A service is
bookable while one of its kinds is; she is bookable while one of her enabled services has a bookable kind
(`public_read_provider_ready`, `public_read_promise`).

**The public read.** A service entry carrying `meetings` gains `meetings: [{"kind": "google_meet", "bookable": true},
...]` in the document's order (`bookable`: the service is promised and that kind is ready now), and a service carrying
its own `location` serves it as `location` beside its kinds. A service with neither has exactly today's keys.

**The promise** of a service carrying `meetings` gains `meetings` (its kinds, in order), so a page that read other kinds
answers `promise_changed` with the new promise and redraws its choice.

**Checkout.** After the promise matches, the kinds are the service's `meetings` or the website's `meeting`. Several: the
body must name one of them (`meeting_required`, `invalid_request`); one: the body names none (`invalid_request`). The
chosen kind must be bookable now (`meeting_unavailable`). It is frozen as the snapshot's one `meeting` value, with
`meeting_platform` ("Google Meet", the place's name, "Phone call" or "Arrange directly") and `location` (the service's
place, else the website's, for `in_person`; `null` for every other kind), so every reader of
`service_snapshot->>'meeting'` (the Meet lane, cancel, move, receipts, the lookup, the calendar files) stays correct
unchanged: `phone` takes every branch `internal` takes. A move keeps the booking's kind.

**Receipts and the lookup** carry the kind as `meeting_mode` (now also `phone`), with `meeting_state` `not_created` for a
phone booking as for `internal` and `in_person` (`booking_receipt_facts`, 065). Python's `receipt_view.py` and the
lookup's PDF rule (`booking_lookup.py`) accept `phone`.

### The browser module's chosen kind (`browser/booking/format-3.mjs`)

What a booking page (and lane W's version 1/2-shaped interface over format 3) reads from this module:

| Export | Shape |
| --- | --- |
| `MEETING_KINDS` | `['google_meet', 'phone', 'in_person']` (frozen) |
| `serviceMeetings(service)` | a read's service entry → its `meetings` checked and copied (`[{kind, bookable}]`, frozen), or `null` when the service carries none; a malformed list throws `Format3Error('invalid_response')` |
| `meetingChoice(service)` | `{required, kinds}`: `required` while the service offers more than one kind; `kinds` the ones bookable now |
| `checkedPromise(value)` | also accepts a promise carrying `meetings` (1-3 different kinds) |
| `createFormat3Booking(...).checkout(form, proof)` | `form.meeting` (optional): one of `MEETING_KINDS`, else `invalid_request` with the field `meeting`; `meeting_required` and `meeting_unavailable` are definite refusals (nothing booked, the credential cleared) |
| `checkedReceipt3(data, ...)` | `meeting_mode` may be `phone` (`location` is `null` unless `in_person`) |

The page asks the visitor to choose only when `meetingChoice(service).required`; it sends no `meeting` otherwise.

## Locks and dispatch

- `available_times` and `reserve_configured_checkout` keep their signatures and grants (web only); `available_times_range` (056) takes the same locks in the same order. Each takes the shared maintenance barrier (83124/5; redundant with the caller check's own shared 83124/5, kept explicit as in other entries), the caller check, then `locked_settings_version()`: shared 83124/5, shared 83124/4, `intake_settings FOR SHARE`, and the saved version read in a **separate** statement. So a save in flight is waited for and its document is then seen.
- Version 3 → the v3 entries; anything else → the v1/v2 entries of 038, unchanged. During a v2 → v3 save the call waits, then answers in the v3 shape, so a v2-shaped request gets `upgrade_required`. v3 never goes back (S12).
- Checkout's order (S16): the advisory pair → `intake_settings FOR SHARE` → the context `FOR UPDATE` → her `provider_profiles` row `FOR SHARE` (as her profile save) → the current row of the account that serves her `FOR SHARE` (every route; her own, or the website's, by `holder`) → the capacity window (since 078 no lock on the visitor's number) → (054) the code grant row `FOR UPDATE` → the booking number's advisory lock (`booking-number:` + the drawn number, 052), drawn right before the insert. An owner save, a mark on her account and a checkout wait for each other; none deadlocks.
- `booking_browsing_open()` reads `intake_settings` `FOR SHARE` alone and the policy in a separate statement, so a save in flight never reads as "closed".

## What a format 3 booking freezes

`bookings.service_snapshot` holds exactly: `id`, `provider_id`, `names`, `enabled`, `duration_minutes`, `pricing`, `required_preparation`, `name` and `resource_name` (in the document's first language), `provider_names`, `resource_id` (= the provider), `facts_version` 2, `settings_version` 3, `meeting`, `meeting_platform`, `location`, `display_duration`, `amount_paise`, `questions`, `currency` `INR`, `promise` and `promise_digest`, and since 052 her `seller` and `message_language` (`booking_terms_v3`; [format-3-records.md](format-3-records.md)). A direct promise carries `phone_code` (054), the record of how the visitor's phone was checked.

- **The booking's own columns** (052): `booking_number` (8 digits, unique, drawn at checkout), `language` (the request's), and `receipt_number` (set later, when an online payment is accepted); all three fixed for ever. `preparation` gains `person2` for a pair service.

- `facts_version` stays 2, so receipts, the name-and-phone lookup, emails and Google jobs read it as they read v2.
- `bookings.resource_id` is the provider; `payment_method` is `online` or `direct`, the chosen route (its promise's); `booking_for` is `self` or `other`, required on format 3 and never changed afterwards (with `resource_id` and `payment_method`).
- **A direct booking also freezes `direct_note`**: her provider object's `payment.direct_note`, copied unchanged (an object keyed by language code), so the confirmation shows the note she had when the visitor booked. An online booking's snapshot has no such key and is byte-identical with 043's.
- **The change rule stays the booking's own** (071; P6, decision J4): how late a booking can be moved or cancelled, and the guidance the team sees, come from `appointment_change_mode` of the saved document the booking was made under (`bookings.policy_version`, the `booking_policies` row it names; a 1.x document of version 1 always gives `legacy_notice`, of version 2 its own `appointment_changes`), never from the website's current one. A later change of `appointment_changes` applies to bookings made after it. Her hours, the astrologers (an archived one cannot be moved to) and the time zone of a move still come from the website's current document. A booking whose saved document is missing fails closed (`appointment_unavailable`), with no fallback ([format-3-staff-and-interests.md](format-3-staff-and-interests.md), "Change mode").
- (chunk 04, B4) `booker_name`, `relation`, `age_years` and `guardian_at` (the checkout's instant, only for a child whose guardian agreed): kept with the booking, blanked with its other personal details at erasure except `guardian_at` (the agreement's proof, [format-3-records.md](format-3-records.md)); never in a Google Sheets row (`approve_sheet_projection` refuses a row naming the booker in any cell but the patient's own name, the D-104 guard extended) and never in a lookup answer.
- An online booking's payment order is on the account that serves her: her own, or (chunk 04) the website's: its merchant, mode and credential version (050). The installation's one account is not used under format 3 (decision D2, "replaced in place").

## Known limits

### D10: the promise leaves out the website's meeting and location

The promise covers the fee, the payment route, the cancellation rule and the length, and (065) a service's own `meetings`, but **not** the website's `meeting` or a place. These rarely change; a change to them between the page and checkout does not refuse the checkout, and the booking freezes the values current at checkout. P6 (chunk 18) decides whether the promise should include them.

### Messages

Since 053 every format 3 booking's messages (WhatsApp and SMS through MSG91, and the emails) are made from the message pack, in the visitor's language and in hers, with her notification address as her email destination and the confirmation waiting for the Meet link; nothing says "Doctor" or "clinic" ([format-3-messages.md](format-3-messages.md)). The earlier limits of this section (acknowledgements failing without her notification address, the clinic wording) are closed: her notification address must be in the installation manifest before she can be mapped (P2's known limit, [format-3-meet.md](format-3-meet.md)).
