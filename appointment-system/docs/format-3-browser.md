# The format 3 browser module (for a website that draws its own booking panel)

Version 2.0, built in the first installation's session 32 (25 November 2026). Four ES modules beside the version 1/2-shaped interface, for a website whose own pages draw the booking panel, the phone code step, "View my booking" and the course interest form, and that only needs the calls, the checks and the stored references:

| File | What it does |
| --- | --- |
| `browser/booking/format-3.mjs` | free times (whole window and one day), the checkout context, checkout, the receipt status, the in-flight credential; the shared error and checks |
| `browser/booking/format-3-phone-code.mjs` | the visitor's 6-digit code before a booking paid at the consultation |
| `browser/booking/format-3-lookup.mjs` | "View my booking" by the name and mobile number |
| `browser/enquiry/interest.mjs` | the course interest (`POST /api/interest/start`) |

The engine contracts they call: [format-3-booking.md](format-3-booking.md) (free times, checkout, `promise_changed`, the direct route), [format-3-phone-code.md](format-3-phone-code.md), [format-3-staff-and-interests.md](format-3-staff-and-interests.md) (the narrowed `/api/booking-policy`, course interests), [format-3-records.md](format-3-records.md) (the receipt facts), [booking-details.md](booking-details.md) (the lookup).

**Unchanged:** `browser/transport.mjs`, `browser/booking/credentials.mjs` and `browser/enquiry/credentials.mjs` are byte-identical. The new modules reuse the transport (bounded fetch, error codes, `Retry-After`) and both credential stores as they are. The version 1/2-shaped booking interface (`index.mjs`, `controller.mjs`, `protocol.mjs` and the field helpers), kept for websites whose pages were drawn for versions 1 and 2, speaks format 3 since chunk 02 (plan section 7) and **only** format 3 since chunk 03 (migration 073): see [the version 1/2-shaped interface](#the-version-12-shaped-interface-over-format-3) at the end.

**Rules every module keeps:** no `window`, no build step, no dependency outside the package; no storage except the object the caller passes (`getItem`/`setItem`/`removeItem`); nothing the visitor typed is stored (only request ids and receipt secrets, through the credential stores); every failure is a `Format3Error`; every answer is checked strictly and a wrong one is `invalid_response`; every resolved value is frozen and holds only the keys this page names.

## The error

```js
import {Format3Error} from '…/browser/booking/format-3.mjs'; // also re-exported by the other three modules
```

`Format3Error extends RequestError` (`name` `'Format3Error'`): `code` (the engine's code, or one of the module's own below), `status` (HTTP status; `0` = no answer), `retryAfter` (seconds from `Retry-After`, at most 3600; `0` = none), `fields` (field names, as the transport filters them), and its own `triesLeft` (only `code_wrong`), `promise` and `promiseDigest` (only `promise_changed`, and only when the engine's answer carried a valid promise object and a 64-hex digest).

The module's own codes: `invalid_request` (the call's arguments were refused before anything was sent; `fields` names them), `invalid_response` (an answer failed its check), `invalid_configuration` (construction), `temporarily_unavailable` (no answer in time, a network failure, a non-JSON answer), `request_cancelled` (the caller's `AbortSignal`), and from the credential stores `receipt_unavailable`, `receipt_conflict`, `storage_unavailable`, `checkout_in_progress`.

**How the error keeps facts the transport drops.** The transport keeps only `code` and `fields` of a refusal. Each call wraps the caller's `fetch`: for a `409` or `422` answer of type `application/json` it reads the body once (bounded by the call's answer limit), keeps `promise`/`promise_digest` of a `promise_changed` and `tries_left` of a `code_wrong` (only from a body of at most 8 KB), and hands the transport an equivalent answer built from the same bytes, status and headers, so the transport judges exactly what it judged before.

## Booking: `createFormat3Booking`

```js
const booking = createFormat3Booking({installation_id, environment, storage, fetcher = fetch, cryptoSource = crypto});
```

`installation_id` and `environment` exactly as `credentials.mjs` checks them (a non-zero UUID; `production`, `development` or `test`); `storage` the website's choice (it passes `localStorage`); a bad argument throws `Format3Error('invalid_configuration')` at once. One instance per page.

### Free times

| Call | Request | Resolves |
| --- | --- | --- |
| `times({service_id, from, days, questions = 1}, signal?)` | `GET /api/availability?service_id=&from=&days=&questions=` (056's range form) | `{settings_version: 3, service, promise, server_now, from, days: [{date, day, slots, taken}]}` |
| `day({service_id, day, questions = 1}, signal?)` | `GET /api/availability?service_id=&day=&questions=` (048's day form) | `{settings_version: 3, service, promise, date, server_now, slots, taken, day}` |

Checked strictly (the exact keys at every level): `settings_version` 3; `service` exactly `{id, provider_id, duration_minutes, questions, amount_paise, timezone}` with the asked id and questions; `promise` 64 lowercase hex; `server_now` a time with its offset; the range has exactly `days` entries on consecutive dates from `from`; each day: `day` one of `open|off|passed|full`; `slots` `{starts_at, ends_at}` ascending, each of the service's length, on that date in the service's time zone, not before `server_now`; `taken` ascending times on that date, not before `server_now`, never one of the free starts; `open` exactly when there are free slots; `off` and `passed` have no slots and nothing taken; `full` has no slots and may have nothing taken (a day closed only by the gap beside a booking, session 3.1 C11); a date before her today (by `server_now` in her time zone) is `off`. Her window's far end is not checked here (the module is not told her window; the engine answers days past it as `off`). Inputs are checked first (`service_id` by the settings rule, a real date, `days` 1–365, `questions` 1–10): `invalid_request` with no request.

Refusals pass through as the engine answers them: `422 invalid_request` (the service is unknown or closed, her booking is off, `days` beyond her window), `404 booking_disabled` / `page_unavailable` / `booking_unavailable` (booking switched off), `503 booking_unavailable`, `429 please_wait` with `Retry-After` (60 a minute per visitor address), `503 temporarily_unavailable`.

### The checkout context

`context(signal?)`: `POST /api/checkout-context` with `{}`; resolves `undefined` once the answer is `{ready: true[, renewed]}` (the cookie it sets is the point; the phone code needs it too). Closed: `503 booking_unavailable`.

### Checkout

`checkout(form, proof = {}, signal?)` → `POST /api/checkout` with the receipt header `X-Booking-Receipt`.

- `form` = `{full_name, phone, email, service_id, starts_at, questions, birth_date?, birth_time?, birth_place?, notes?, promise, booking_for, declaration?, language, person2?}`: `phone` an international number (`+91` and 10 digits on an Indian site); `email` a string or `null` (`''` is sent as `null`); `starts_at` a slot's exact `starts_at`; `promise` the 64-hex hash shown with the time (after a `promise_changed`, its `promiseDigest`); `booking_for` `self` or `other`, and `declaration: true` exactly when `other` (a `false` with `self` is dropped); `language` `en`, `hi` or `hi-Latn` (Hinglish, chunk 04); `person2` `{name, birth_date?, birth_time?, birth_place?}` for a pair service. The module adds `normalization_version: 3` and the request id. Types and shapes are checked before anything is sent (`invalid_request` with the field names; `second_person` for `person2`); the business rules stay the engine's.
- **Chunk 04's members** (migration 078; the contract is [format-3-booking.md](format-3-booking.md), "Paying: one route, or the visitor's choice" and "Booking for someone else"), each sent only when given: `payment` (`online` or `direct`), the route the visitor chose, only when her provider offers both; `booker_name` (2–100 characters after trimming, no control character), `relation` (one of `RELATIONS`) and `guardian` (exactly `true`), only with `booking_for: 'other'`; `age_years` (a whole number 0–120), only when the website asks ages. The module checks their shape (`invalid_request` with `fields`); the engine decides whether each is offered (`option_unavailable`, `payment_choice_required`, `guardian_required`).
- **The routes, for the page** (pure functions of the read, exported from `format-3.mjs`): `paymentChoice(provider)` → `{required, routes}`: a provider whose read carries `payments` (both routes, the default first) needs the visitor's choice (`required: true`, and the checkout must name `payment`); one route → `required: false` and nothing to ask; `payment: null` → no route. `routePromise(service, route)` → the promise to echo for that route: `service.promises[route]` when both are offered, else `service.promise`. Also exported: `ROUTES` (`online`, `direct`), `RELATIONS` (the seven relation codes) and `LANGUAGES` (`en`, `hi`, `hi-Latn`).
- `proof` = `{phone_grant}` (from the phone code, while `promise.phone_code` is true), `{turnstile_token}` (a direct booking while it is false) or `{}` (online). The module sends exactly what it is given; the panel decides from the promise.
- The receipt key id is read once per page from `GET /api/booking-policy`, whose format 3 answer has exactly eight keys (`settings_version` 3, `server_now`, `schedule_browsing_open`, `booking_verification_policy_hash`, `required_contacts`, `booking_verification {email, sms}`, `receipt_access {version: 1, key_id}`, and since 065 `read`, the public read's booking part with `contract` 1 and the whole read's 64-hex `revision`, never the website's switches or reviews (069, ruling T-R; an answer carrying `site_catalogue` or `reviews` is `invalid_response`): [format-3-booking.md](format-3-booking.md), "The booking policy carries the read"); a failed read is tried again at the next checkout.
- **Resolves** `{kind, credential: {request_id, secret}, receipt, launch, retry_after}` for a new booking and for a replay of one already made (the 200 answer has no code that tells them apart):
  - `kind: 'direct'`: `checkout: null`; the receipt's `payment_method` `direct`, `order_state` `not_required`, `payment_state` `due_to_provider`, `direct_note` present, `appointment_state` `confirmed` (or `cancelled` on a late replay); `launch: null`.
  - `kind: 'online'`: `launch` = `{key_id, order_id, amount_paise, currency, mode, email_optional?}`, accepted only when `mode` is `test` with a `rzp_test_` key, or `live` with a `rzp_live_` key **and** the installation environment is `production` (never decided from the page; the browser cannot tell a development build from a sealed release, since the website's block always says `production`, so "a live key only from a sealed release" rests on the engine itself, `payment_configuration.py`, and on D-137: no published website build sends a checkout for an online booking before order 9); the amount equals the receipt's; the receipt `held`, its order `ready`, nothing captured, `resume_payment` among its actions, its hold not yet over. Or `launch: null` with `retry_after` (seconds) while the order is not launchable yet.
- **The receipt facts** (checkout, `status()`, the lookup's detail): copied key by key — `request_id, appointment_state, order_state, payment_state, service_name, amount_paise, currency, starts_at, ends_at, timezone, server_now, hold_expires_at, captured_paise, refunded_paise, payment_checked_at, payment_evidence_source, meeting_state, meet_url, acknowledgement_state, meeting_email_state, booking_revision, meeting_mode, facts_version, resource_id, resource_name, payment_method, amount_due_paise, location, display_duration, booking_number, receipt_number, seller`, 056's `service_id, paid_at, payment_reference, cancelled_at`, `direct_note` (direct only), and `customer_message_code, next_actions` (checkout and status only). Checked: the booking number 8 digits; the receipt number `null` or her prefix, `/`, the financial year, `/` and 4 to 6 digits (`/0042` padded to 4, `/10000` past 9999; a leading zero only in the 4-digit form), only for an online booking; her seller details exactly `{legal_name, address, phone, email, gstin, receipt_prefix}`; `paid_at` null exactly when `payment_reference` is; a direct booking has neither, no hold, nothing captured and is due in full while confirmed; `cancelled_at` only on a cancelled booking; the Meet link only `https://meet.google.com/xxx-xxxx-xxx`. `email_copy` and any key the contract does not name are dropped. The booking's state is **`appointment_state`**.

**The in-flight credential and retries.** A new attempt makes a receipt credential with `credentials.mjs` (`prepareReceipt`; one per installation in the storage), whose request id is the checkout's.

- **A definite refusal** clears it, so the next attempt gets a new request id. Two kinds:
  - given only **after** the engine's repeat check (`admit_checkout` found no admission under this request id, or the reservation refused it), so they always prove nothing is booked under it: `intake_closed`, `service_unavailable`, `promise_changed`, `time_unavailable`, `invalid_time`, `invalid_details`, `preparation_required`, `option_unavailable`, `payment_choice_required`, `guardian_required`, `phone_code_required`, `turnstile_required`, `turnstile_unavailable`, `rate_limited`, `checkout_in_progress`, `request_rejected`, `payment_not_configured`, `payment_method_unavailable`, `upgrade_required`, `quote_changed`, `verification_required`;
  - given **before** it (the visitor-address limit `please_wait` of `checkout.py:159`, shared with the phone code; the booking switch and its guard `booking_disabled`, `booking_unavailable`, `booking_activation_changed`; `context_expired`; `request_conflict`, which also answers a request id met under another context; `invalid_request`, the engine's model, which refuses a malformed phone this way, `422`, with no field names; `json_required`, `request_too_large`, `website_address_required`): definite **only while this request id has never had an unknown outcome**. After one (a lost answer, then such a refusal on the resend or on a later same-form retry), the credential is **kept**, like any unknown outcome below, because the lost request may have booked.
- **Any other outcome may hide a booking that was made** and keeps the credential (and marks the request id as having had an unknown outcome): no answer, `temporarily_unavailable`, `request_pending`, `access_unavailable` (403), `page_unavailable` (404: the guard can replace an answer after a commit), `invalid_response` (a 200 answer that failed its check: the booking exists), `request_cancelled`, or a code this page does not know. The module resends **once, at once, byte for byte** (same request id, same receipt secret, same body including the proof it was first given) after `temporarily_unavailable`, `request_pending` or no answer; never more. A later `checkout()` with the **same form** resends the same request again (a committed one answers as the same booking).
- **A different form while an outcome is unknown**, or any form on a page that did not make the stored credential (a reload, another tab), rejects `checkout_in_progress` **without a request**. The way out: `status(inFlight())` — a receipt means it was booked (a `confirmed` one: keep it in the caller's record and show it, then `settle`; `held` or `payment_review`: keep the credential and book nothing else meanwhile; `expired` or `cancelled`: nothing stands under it, `settle` and try again); `access_unavailable` means nothing is booked under that id (or its receipt has ended) → `settle(inFlight())` and try again; any other failure keeps it. The website asks this before a new phone code too, since a new code revokes the grant the kept request carries. A stored credential that cannot be read is removed (it can never be replayed).
- **`promise_changed`** is never resent by the module: it clears the credential and rejects with `promise` (the current promise object: `provider_id, service_id, payment, amount_paise, maximum_questions, pricing_kind, duration_minutes, cancellation {rule, hours}` and, for a direct one, `phone_code`) and `promiseDigest`. The panel redraws, the visitor confirms again, and the next `checkout()` carries `promise: promiseDigest` with a new request id. With six admissions an hour per context this can never loop unattended.
- **After success** the caller copies `credential` into its own record and calls `settle(credential)`: at once for a direct booking, and for an online booking once `status()` shows it confirmed or ended.

| Call | Does |
| --- | --- |
| `status(credential, signal?)` | `POST /api/checkout/status` with `{request_id}` and `X-Booking-Receipt: <secret>`; resolves the checked receipt facts. `403 access_unavailable` once the receipt has ended (a direct booking's 24 hours after its end) or for a credential the engine does not know |
| `inFlight()` | the stored `{version, request_id, secret}` or `null` |
| `settle(credential)` | clears the stored credential when it is this one (quietly when none is stored); another one stored → `receipt_conflict` |

There is **no "email me the details" call**: the engine refuses it for format 3 bookings (`053:1905`, `copy_unavailable`), and `/api/checkout/email-details` is on no allowed list.

## The phone code: `createPhoneCode`

```js
const code = createPhoneCode({fetcher = fetch, cryptoSource = crypto});
// start({phone, language, turnstile_token}, signal?) · resend(signal?) · check(code, signal?) · reset()
```

One instance per code step, on the same page as the checkout context (the cookie binds the code to it).

- `start` → `POST /api/phone-code/start {operation_id, phone, language, turnstile_token}` (the key is left out when the token is `null`; the engine then answers `turnstile_required`, or `turnstile_unavailable` with no Turnstile secret); `language` `en`, `hi` or `hi-Latn`. Resolves exactly `{code: 'code_sent', challenge, expires_at, resend_at, sends_left, tries_left}`; the module keeps `challenge`.
- `resend` → `POST /api/phone-code/resend {operation_id, challenge}`; the same answer.
- `check(code)` → `POST /api/phone-code/check {operation_id, challenge, code}` (six digits); resolves exactly `{code: 'verified', grant, expires_at}`. The grant (64 hex) is handed to the caller only; the module never keeps it. A replayed check answers the same grant.
- **The visitor's `operation_id`** (a UUID from `cryptoSource.randomUUID()`) is kept across the retries of one step after an outcome that may hide work (no answer, `temporarily_unavailable`, `request_pending`, `page_unavailable`, `invalid_response`, `request_cancelled`): a lost start retried with the same number and language, a lost resend of the same challenge, a lost check of the same six digits reuse it, so the engine answers what it already did (`phone_code.py`, review (b) I1). Every definite answer ends it: the next press is a new operation (a changed number, or other digits, always are).
- Every refusal is a `Format3Error` with its status and wait: `code_wait` (429, `retryAfter` 1–30), `code_sends_used` (429, 600), `code_tries_used` (429, 600), `code_limit_reached` (429, 3600), `code_wrong` (422, `triesLeft`), `code_expired` (410), `context_expired` (403), `request_conflict` (409), `invalid_request` (422), `code_unavailable` (503: the SMS cannot be sent, nothing is stored), `turnstile_required` (409), `turnstile_unavailable` (503), `please_wait` (429), `access_unavailable` (403), and the booking-off answers.
- After `code_expired`, call `start` again (a new challenge). `resend` and `check` before any `start`, or after `reset()`, reject `code_expired` without a request. `reset()` forgets the challenge and every kept operation (a changed number, "Change").

## "View my booking": `createLookup`

```js
const lookup = createLookup({fetcher = fetch});
// list({full_name, phone}, cursor = null, signal?) · detail({full_name, phone}, request_id, signal?)
```

`POST /api/booking/details` with exactly `{full_name, phone}` and either `cursor` or `request_id`, never both.

- `list` resolves `{server_now, items, cursor}`: `cursor` the engine's opaque `next_cursor` (a string, passed back as given) or `null`; each item exactly `{request_id, booking_revision, service_name, starts_at, ends_at, timezone, appointment_state, facts_version, resource_id, resource_name, display_duration, booking_number, service_id}` (at most 20). A row with neither `booking_number` nor `service_id` (a booking made before the website moved to format 3) is left out: a format 3 panel cannot draw it.
- `detail` resolves `{server_now, booking}` with the receipt facts above (no `next_actions`); the engine's `404 booking_not_found` resolves `{server_now: null, booking: null}`.
- Refusals: `invalid_name` (422, `fields: ['full_name']`), `invalid_cursor` (422), `invalid_request` (422 with the refused field names), `please_wait` (429 with `Retry-After`; 10 a minute per visitor address), `access_unavailable` (403), the booking-off answers (`/api/booking` closes with booking), `temporarily_unavailable` (503). Answers up to 131,072 bytes.

## The course interest: `createInterestSender`

```js
const sender = createInterestSender({installation_id, environment, storage, fetcher = fetch, cryptoSource = crypto});
// send(values, signal?) · saved() · forget()
```

- `values` = exactly `{teacher_id, offer_id, name, phone, email, topics, note, consent, language, turnstile_token}` (`offer_id` `null` for "not decided yet", then no topics; `email` a string or `null`; `consent` the value `true`; `language` the page's; `turnstile_token` a string or `null`). Types, lengths and control characters are checked first (`invalid_request` with the field names, nothing sent).
- The reference is `credentials.mjs`' `createEnquiryStore({installation_id, environment, channel: 'interest'})` over `storage`, with the receipt key id from `GET /api/contact/policy` (`{version: 1, receipt_key_id}`, read once per page); the header `X-Enquiry-Receipt`; `POST /api/interest/start` with the request id and the ten values.
- **Resolves `{state: 'received'}` only** on exactly `{code: 'ok', request_id: <this request>, state: 'received'}`, and then drops the reference. Everything else rejects `Format3Error`: definite (`enquiry_closed`, `offer_unavailable`, `request_conflict`, `interest_limit_reached`, `invalid_request`, `contact_unavailable`, `access_unavailable`, and the transport's 413/415/421 codes) drops the reference; `please_wait`, `turnstile_required` and `turnstile_unavailable` (which can come before the engine looks the request id up: the address limit, Cloudflare's verdict on this send's token) drop it only while the reference has never had an unknown outcome, and keep it after one; anything else (no answer, `temporarily_unavailable` — also every send while the installation cannot deliver yet —, `request_pending`, a malformed 200) keeps it.
- **The request id**: kept across sends of the same values (the Turnstile token is not part of "the same": a retry carries its new token, and the engine replays the same request); different values, or a reference left by an earlier page, start a new request id after the old reference is dropped (connections.md §1.8 rule (a)). `saved()` says whether a reference is kept; `forget()` drops it (on load, when the values it was made for are gone).

## Allowed paths and limits

Each module passes its own exact predicate to `createTransport` (exported as `allowedPath` for audits); the transport refuses anything else with `invalid_request` before any request.

| Module | Paths | Time limit | Answer limit |
| --- | --- | --- | --- |
| `format-3.mjs` | `/api/booking-policy`, `/api/availability?…`, `/api/checkout-context`, `/api/checkout`, `/api/checkout/status` | 15 s (30 s for `/api/checkout`) | 65,536 bytes (131,072 for `/api/booking-policy`) |
| `format-3-phone-code.mjs` | `/api/phone-code/start`, `/resend`, `/check` | 30 s | 65,536 bytes |
| `format-3-lookup.mjs` | `/api/booking/details` | 15 s | 131,072 bytes |
| `interest.mjs` | `/api/contact/policy`, `/api/interest/start` | 15 s / 30 s | 65,536 bytes |

## How a website takes them

As source modules bundled into the website's own scripts, never published under `/assets/appointment-system/` and never copied into a public folder. The first installation imports `@booking-package/browser/booking/format-3.mjs` (and the other three) through one esbuild alias to the package's root (`alias: {'@booking-package': <package root>}`), bundled `format: 'iife'`, `target: 'es2019'`, minified. Measured: the four together about 34 KB minified; the booking and phone code modules together about 26 KB (8.5 KB compressed); the interest sender about 12 KB (4.7 KB compressed). The modules use no `Object.hasOwn`; the credential stores they reuse need `crypto.randomUUID` (Safari 15.4 and later).

## Known limits

- One in-flight booking credential per installation in one browser storage (`credentials.mjs`): a second tab that starts a checkout while the first one's outcome is unknown meets `checkout_in_progress`.
- The free-times check cannot see the far end of her window (the module is not told it); the engine answers those days `off`.
- The range answer must fit the 65,536-byte answer limit: 21 days of the first installation's hours for a 30-minute service measured about 16 KB, so one call serves a window of about two months; a longer window is asked in parts (for example 31 days at a time, each `from` the day after the last). Each call is one request against the 60-a-minute `availability` limit, shared with the day form.
- The phone code's operation id survives only in memory: a reload during a lost start makes a new operation (the engine answers a live challenge for the same context and number again, with no new SMS).

## The version 1/2-shaped interface over format 3

Built in chunk 02 (2 December 2026, plan section 7), for websites whose booking pages were drawn for versions 1 and 2 (one provider paid online; a clinic's doctors) and that move to format 3 without new pages. `createBookingBrowser` and `createUseBooking` (`index.mjs`), with `controller.mjs` and `protocol.mjs`, read `GET /api/booking-policy` as before, speak format 3 and keep the state the pages read. **Format 3 only since chunk 03** (8 December 2026, plan section 8.1, lane VB): the engine serves no version 1 or 2 policy after migration 073, so the interface's version 1/2 policy, times and checkout branches were removed (rule 8.5); what a page sends and keeps under format 3 did not change.

- **During a website's move** (between the move's steps 5 and 6, migrated but not yet converted, booking off; [move-from-1x.md](move-from-1x.md)): a version 1 or 2 policy answer is refused as booking off, `booking_unavailable`, both where it arrives (`createBookingAPI`) and where the controller checks it (`checkedPolicy`). The page then shows "Online booking is unavailable. Please contact the practice." with nothing to choose and nothing sent or stored; a page already open keeps its typed details and cannot book until a format 3 policy is read again. Any other answer that is not format 3 stays `invalid_response`. A checkout the engine refuses `409 upgrade_required` (the website's settings are not yet format 3) shows the same booking-off words. A day answer without `settings_version: 3` is never offered as times.
- **Bookings made before the move** keep being read (RD-69): `checkedReceipt`, `checkedReceiptFacts` and `checkedCheckout` keep their version 1/2 arms, so a visitor's saved booking, its status, its resumed payment (checked by its own rules) and its lookup still work on the moved website; one paid at the clinic is never offered a payment.

```js
const browser = createBookingBrowser(profile, {product, storage, fetcher, read, language}); // read and language optional
```

- **The services come with the policy answer:** the format 3 `/api/booking-policy` answer carries `read`, the body `/api/public-read` serves without the website's switches and reviews (`site_catalogue`, `reviews`), with the whole read's `revision` (migration 065, ruling W-R1 of chunk 02's build map; narrowed by 069, ruling T-R of chunk 03's). The browser never calls the read (spec S18 holds) and the read's site key stays as it is. `read` (optional): an async function answering that same body, called with `{signal}` only when an answer carries none (a page that already holds it); with neither, the policy read fails as `invalid_response`, never with a guess. The policy answer is taken up to 131,072 bytes (the transport's limit; 069 keeps the whole read under 120,000); every other answer keeps 65,536.
- **Cost (the free-plan rule; chunk 02's security review, L7):** under W-R1 `GET /api/booking-policy` serves the public read's booking part (under 120,000 bytes, 069) without the read's site key, so `BOOKING_PUBLIC_READ_KEY` no longer limits who can fetch the read. The content is public (no sellers, payment notes, team copy, limits or keys), so this is a cost only, accepted by the ruling: each call passes the database-backed rate limiter, which wakes the website's database. Caching the policy answer by the read's revision would avoid that; it is not built. The room's `site.state` wakes the database only when someone opens that website in the room (RD-32; `docs/room-plug.md` section 15.3).
- `language`: the page's language (`en`, `hi`, ...): service and provider names are taken in it (else the document's first language, else any), and a booking is sent with it when it is `en` or `hi` (else the document's first of those, else `en`).

**The policy the state keeps** (`state.policy`): the format 3 policy answer's seven keys and the read it carries folded into the version 1/2 shape, with `policy.version` 3 (the `read` itself is not kept beside it):

| Member | From |
| --- | --- |
| `settings_version` 3, `server_now`, `schedule_browsing_open`, `booking_verification_policy_hash`, `receipt_access` | the policy answer |
| `quote_version` | the read's `revision` |
| `policy.timezone`, `horizon_days`, `meeting`, `location`, `display_duration`, `phone_code`, `languages` | the read's `site` |
| `policy.language` | the chosen language |
| `policy.booking_verification`, `required_contacts` | the policy answer |
| `policy.resources[]` | one per listed provider: `{id, name, weekly_windows: []}` |
| `policy.services[]` | one per listed service: `{id, name, enabled, duration_minutes, pricing {kind, amount_paise, maximum_questions}, required_preparation, resource_id, payment, location, promise[, meetings]}` |
| `policy.payment_methods`, `payment_availability` | the routes the listed services use (`online`, `direct`), each `{available, reason}` |

A service is `enabled` only while the website takes bookings, its provider is bookable (`booking`), one of its kinds is bookable now, and this interface can book it: **not** one paid at the consultation while the website asks the visitor's phone code (`site.phone_code`; this interface has no code step, so such a website switches the code off and takes Cloudflare's check instead), **not** a pair service (`second_person`; no second person's fields), **not** a provider without a route. Such services stay listed with `enabled: false`. The read is checked only where it is consumed (new members pass untouched); a wrong value is `invalid_response`.

**Times.** `GET /api/availability?service_id=&day=&questions=` as before; the format 3 day answer is checked by `format-3.mjs` (`checkedDayAnswer`) and kept in the version 1/2 shape: `slots`, `date`, `server_now`, `day`, `taken`, and `quote` = the chosen service with the answer's `amount_paise`, `timezone`, `currency: 'INR'`, `resource_name` and `quote_version` = **the day answer's promise**. The provider, length and zone must be the service's.

**The route and the meeting kind.**
- `state.payment_method` is the chosen service's own route (`online` or `direct`), set with the service; the visitor does not choose it (`edit('payment_method', …)` takes only that route). An offered (`enabled`) service always has a route (`checkedPolicy` refuses one without).
- **A provider offering both routes** (chunk 04, A1): the folded service keeps her default route as `payment`, its `promise` is that route's, and it gains `payments` (both routes, the default first); `createBookingAPI` then adds `payment` (the default) to the checkout body, so such a provider is booked on her default route without a new step on these pages. A read whose `payments` or `promises` do not agree (not two different routes, the default not first, a promise for another route than the default) is `invalid_response`. A website that wants the visitor to choose uses the format 3 module (`paymentChoice`, `routePromise`).
- `state.meeting` (new, `''` by default): for a service whose `meetings` lists more than one kind, the visitor's choice among the bookable ones (`edit('meeting', kind)`, or `dispatch({type: 'edit', name: 'meeting', value})`); one bookable kind is chosen for the visitor; a service with one kind has no choice. Checkout without a needed choice is refused `meeting_required` before anything is sent.
- `state.details.turnstile_token` (new, `''`): Cloudflare's token for a booking paid at the consultation while the code switch is off (`details('turnstile_token', token)`; at most 2,048 characters; it changes nothing else and is not something the visitor typed). Checkout without it is refused `turnstile_required` before anything is sent; a definite refusal clears it, so the page shows the widget again. The website shows Cloudflare's widget and allows `challenges.cloudflare.com` in its own hosting.

**Checkout.** The same `POST /api/checkout` with the receipt header and the controller's own credential store; the body is format 3's: `request_id`, `normalization_version` 3, `full_name`, `email` (or `null`), `phone` (international), `service_id`, `starts_at`, `questions`, `notes`, `birth_date`, `birth_time`, `birth_place`, `promise` (the quote's), `booking_for: 'self'`, `language`, and `meeting` / `turnstile_token` / `verification_grant` / `payment` (above) when they apply. No `quote_version` and no `payment_method`.

- The answer is checked by format 3's rules: the receipt by `format-3.mjs` (`checkedReceipt3`); a direct booking has no launch and no wait; an online launch carries its `mode`, a `rzp_test_` key only in `test` mode and a `rzp_live_` key only in `live` mode **on a production installation** (the profile's `environment`); the amount, the held state, the ready order and `resume_payment` as before.
- **Refusals.** Those given after the engine's repeat check clear the saved booking (nothing is booked under its request id): the list of "The in-flight credential and retries" above, with `meeting_required` and `meeting_unavailable`. Those given before it clear it only while the request id never had an unknown outcome; after a lost answer they keep it, so the explicit retry resends the same request byte for byte. `promise_changed`, `meeting_unavailable` and the payment refusals read the policy, the read and the times again; the next checkout echoes the new promise under a new request id.
- `resume` never applies to a booking paid at the consultation; the automatic checks stop for a confirmed booking with nothing to wait for (`internal`, `in_person`, `phone`, or a ready Meet).

**Receipts and lookup.** `checkedReceipt`, `checkedReceiptFacts` and `checkedCheckout` (`protocol.mjs`, also used by the payment recovery and the receipt actions) hand a format 3 receipt (one carrying `booking_number`) to `format-3.mjs`; the receipts of bookings made under versions 1 and 2 before the move keep their checks (RD-69). `receipt-fields.mjs` draws a format 3 booking with its booking number, her receipt number once paid online, the provider ("With"), the route ("Pay at the consultation", the amount to pay and her payment note, or the payment and refund recorded) and the kind (a call to the visitor's mobile, the place, or the Meet link), without the email-copy and PDF actions (the engine refuses a format 3 email copy, `copy_unavailable`; this module's PDF does not draw her seller details). `booking-details-fields.mjs` shows no PDF button for a format 3 booking. "View my booking" through `booking-details.mjs` reads format 3 rows (with `booking_number` and `service_id`) and hands a format 3 detail to `format-3.mjs` through `protocol.checkedReceiptFacts` (`tests/booking-details-format-3.test.mjs`).

**Proof.** `tests/booking-browser-format-3.test.mjs` replays the version 1/2-shaped controller's journeys against a scripted format 3 engine (one provider paid online; the clinic's two doctors paid at the consultation with Cloudflare's token; the chosen kind; the numbered receipt; refusals, lost answers, a changed promise, booking OFF, the policy fold's checks). `tests/booking-browser.test.mjs` (the one-provider journeys) and `tests/booking-clinic-browser.test.mjs` (the clinic's) run on format 3 since chunk 03, with the refusal during a move and the old bookings' receipts. `tests/test_browser_journey_v3.py` with `tests/booking-browser-native-v3.mjs` runs the interface over the real application and database, its policy answer carrying the read (065): a one-provider booking paid online that ends with her receipt number, and a booking paid at the consultation with Cloudflare's token.

**Known limits.** No phone code step and no second person (such services are not offered); one provider's own window is not used (the website's `horizon_days` is kept); format 3 receipts have no PDF here.

