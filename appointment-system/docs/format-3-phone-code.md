# The visitor's phone code and the direct route behind it (settings format 3)

Migration 054 (`054_format_3_phone_code.sql`), version 2.0, part P4, built in the first installation's messages session (24 November 2026), with the booking facts of 052 and the code SMS's outbox of 053. Python: `phone_code.py` (the three routes, the code's keys, `open_values`), `turnstile.py` (Cloudflare Turnstile), `models.py` (the request fields), `storage.py` (the store calls), `checkout.py` and `contact_routes.py` (Turnstile at checkout and on the course interest), `contact_correction.py` (the staff correction of a direct booking), `application.py` and `hosting.py` (wiring), `configuration_evidence.py`. Specification (the team's format 3 specification, outside this package): S1, S4, S13, S14, S16, S18 and S20. Upgrade plan (outside this package): §13 E3 and E5. Owner decisions (the first installation's decision log): R17 (the owner's switch "Check the visitor's phone with a code", on by default), D-96 (no UPI ID), D-122. The money session's hand-on that this migration closes: [format-3-payments.md](format-3-payments.md), "The hand-on to the messages session". The code SMS itself, its outbox and its sending: [format-3-messages.md](format-3-messages.md). The booking request: [format-3-booking.md](format-3-booking.md).

**The rule (E3, permanent):** a booking paid at the consultation (a `direct` promise) is made only when the visitor has proved the phone it is booked with, by a 6-digit code sent to that phone, or, while the code does not act (the owner switched it off, or since chunk 04 SMS cannot send it: "The effective phone code", below), by Cloudflare's "are you a person" check. There is no limit on a number's open direct bookings (078, chunk 04 A2, RD-89; the money session's limit of two is gone). An online booking needs neither: its payment is the proof.

## In one migration (the hand-on's points 1–7)

`054` does everything below in one file, never one part without the other:

1. the code lane: three tables and four web functions (below);
2. `public_read_provider_ready` re-made **without the direct-route arm** (latest copy, moved from `050:45`), and `public_read_direct_ready` **dropped** (and left out of the file's own revoke list): a direct astrologer is ready when her Meet can be made, nothing more. The owner's switch, the SMS connection, the code message's approval and the Turnstile keys are **never inputs** to readiness (call C11; since chunk 04 they decide only which check the direct route asks for, "The effective phone code", below). STABLE, owner and grants kept;
3. `public_read_promise` re-made (latest copy, moved from `042:78`): a direct promise gains `phone_code` = the owner's switch (`booking_verification.sms`), so a switch flipped between the read and checkout answers `promise_changed` (S18). Online promises are unchanged, byte for byte, and so are their hashes;
4. `entry_reserve_checkout_v3` re-made (latest copy, moved from `050:73`): the code grant or Turnstile for a direct booking, and the booking facts of `052` for every format 3 booking (the booking number, the page's language, the second person; seller and message language frozen by `052`'s `booking_terms_v3`);
5. `validate_business_v3` re-made once (latest copy, moved from `041:220`): `booking_verification.sms` is the owner's switch, and `messages` gains `team_copy`, `daily_limit` and `code_daily_limit`;
6. `entry_studio_support_change` re-made (latest copy, moved from `051:194`): the per-number re-check of a staff contact correction (C31, below; removed by 078);
7. the read refreshed last (`refresh_public_read()`, S16).

No earlier migration is edited (an edit changes a saved checksum): the pointers that the comments of 041, 042 and 050 would need are in `054`'s header instead. Every re-made body is copied from its latest copy with only the named changes, keeping its signature, owner, grants and attributes; versions 1 and 2 answer exactly as before.

## The owner's switch (R17; call C12)

`booking_verification.sms` under format 3 is the owner's switch "Check the visitor's phone with a code", `true` (the default; the first installation's example settings) or `false`. Both validators accept either (Python `settings._verification`, SQL `validate_business_v3`); versions 1 and 2 still refuse `sms: true`. The email rule (`booking_verification.email`) is unchanged and nothing couples the switch to `required_contacts`. The read carries the effective value as `site.phone_code` (S13; [format-3-messages.md](format-3-messages.md), "In the read"), so the booking panel knows whether to show the code step.

- **On:** a direct checkout needs a consumed code grant bound to this context and exactly the booking's phone.
- **Off:** a direct checkout needs Python's passing Turnstile check instead (`turnstile: "verified"` in the forwarded input). There is no per-number limit either way (078).
- **The switch is part of the direct promise** (`promise.phone_code`): a flip between the read and checkout answers `promise_changed` with the new promise, so the visitor sees the code step appear or go before anything is booked. The frozen terms keep `promise.phone_code`, the record of how the phone was checked (`true`: a code; `false`: Turnstile). Checkout treats anything but `phone_code: false` as "a code is needed" (fail closed).

## The effective phone code (chunk 04 C1; 076, 077, RD-91)

The code step acts only when **the owner's switch is on, SMS is connected (its connection row `ready`, recorded by
`connect`) and the code template is registered in every language of the website** (`phone_code_effective(spec)`,
076, with `sms_code_ready`); otherwise the direct route asks for Cloudflare's check instead, exactly as with the switch
off. The read's `site.phone_code` and a direct promise's `phone_code` carry the effective value (077), and
`configure_message_connection` and a pack load recompute the read, so a `connect`, a `disconnect` or a pack load moves
the promise (a flip mid-booking answers `promise_changed`).

- **Configuration only** (the team's rule 8.1): only those three stored facts decide it, and they change only through
  the master's switch, `connect`/`disconnect` (the team's or the room's) and a pack load. A failed send, an MSG91
  outage, a delivery report or a refused request **never** turns the code off: a code SMS that fails stays a failed
  row, the visitor asks for the code again, and the step keeps asking for the code.
- The room's `messages.state` shows the switch and the effective value; its "Needs a look" (`site.state`, lane G)
  names the case where the switch is on but the configuration does not let the code act.
- The evidence (`configuration_evidence.py`) shows only whether the code's keys, the values key, the private link's
  ring (`link_keys`, chunk 04 K-4) and the Turnstile secret are set; whether the code acts is the database's.

## The tables (054; modelled on the email code, `001:6414-6500`)

| Table | Holds | Rules |
| --- | --- | --- |
| `phone_code_challenges` | `id` (= the start request's `operation_id`), `context_id`, `phone` (normalised E.164), `phone_digest` (sha256 of the number), `purpose` `direct_booking`, `language` (`en`/`hi`), `generation` 1–3 (sends), `attempts` 0–5 (wrong tries, never reset by a resend), `code_digest` (Python's keyed digest of the **latest** code only), `digest_key_id`, `expires_at` (10 minutes after each send), `last_code_at`, `verified_at`, `grant_digest`, `turnstile_at`, `created_at` | `verified_at` is set exactly when `grant_digest` is (`phone_code_challenges_verified`) |
| `phone_code_grants` | `digest` (primary key: the grant's keyed digest, made by Python), `context_id`, `challenge_id`, `phone`, `purpose`, `expires_at` (30 minutes, never beyond its context), `consumed_request` (unique), `consumed_at`, `revoked_at`, `created_at` | `consumed_request` and `consumed_at` set together (`phone_code_grants_consumed`); the grant itself is never stored in clear |
| `phone_code_actions` | `operation_id` (primary key), `context_id`, `challenge_id`, `action` (`start`/`resend`/`check`), `input_digest`, `phone_digest`, `sent`, `wrong`, `result`, `created_at` | one row per request that did something (an SMS queued, a wrong try, a check's outcome); `result` is what a retry of the same `operation_id` gets and never holds a code or a grant in clear (a verified check keeps the grant **sealed**, so its replay returns the same grant). A request refused before anything happened stores nothing |

No foreign keys and no triggers on the three tables (the retention policy deletes actions and grants itself, [format-3-records.md](format-3-records.md)). PUBLIC is revoked; the backup login reads all three (`database/relations.json`); no other login reads them.

## The three routes (Python `phone_code.py`; SQL web functions)

All three are bound to the booking context cookie exactly as the email code is (`booking_verification.py`): the browser checks, the `checkout` rate-limit scope (shared with the email code and checkout), the context cookie, then the database. `/api/phone-code` is a booking surface (`contracts/surfaces.json` `booking_api_prefixes`), so it closes with booking like the email code (`visibility.py`; the Vercel router, `hosting/surface-policy.mjs`).

| Route | Body | SQL (web purpose, behind `require_registered_caller`) | Success |
| --- | --- | --- | --- |
| `POST /api/phone-code/start` | `{operation_id, phone, language: "en"\|"hi", turnstile_token}` (extra keys 422) | `api_phone_code_start(p_operation, p_context, p_phone, p_language, p_turnstile, p_code_digest, p_digest_key_id, p_values_ciphertext)` | 200 `{code: "code_sent", challenge, expires_at, resend_at, sends_left, tries_left}` |
| `POST /api/phone-code/resend` | `{operation_id, challenge}` | `api_phone_code_resend(p_operation, p_context, p_challenge, p_code_digest, p_digest_key_id, p_values_ciphertext)` | the same answer |
| `POST /api/phone-code/check` | `{operation_id, challenge, code: "<6 digits>"}` | `api_phone_code_key(p_context, p_challenge)` (the digest key the latest code was made with; null for another context), then `api_phone_code_check(p_operation, p_context, p_challenge, p_code_digest, p_grant_digest, p_grant_sealed)` | 200 `{code: "verified", grant: "<64 hex>", expires_at}` |

- **The visitor's own `operation_id`** (a UUID the page makes, review (b) I1, as the email code's): it is the SQL operation id, the start's challenge id, and on start Cloudflare's idempotency key. A retry of the same `operation_id` gets its stored answer, even with a stale or missing Turnstile token (SQL looks the operation up before the Turnstile mark); a start whose `operation_id` names another challenge → `request_conflict`.
- **Python makes the code** (`secrets.randbelow`, six digits), its keyed digest (key purpose `phone-code-digest`, host value `BOOKING_PHONE_CODE_DIGEST_KEYS`; an HMAC over the challenge id and the code, never over the generation) and the code sealed for the SMS (key purpose `message-values-encryption`, host value `BOOKING_MESSAGE_VALUES_KEYS`; record `phone-code:<challenge>`). **The database never sees the code in clear**, and no answer carries the code or the number. The resend and check functions take the cookie's context as their second argument, so the database itself binds a challenge, and so its grant, to the visitor's context.
- **Before any database call** (for a new operation) the start and resend routes answer `code_unavailable` (503) when the code keys are missing or the message mode cannot send (`message_mode.sendable()` is not None: no mode, or practice with no practice recipients; [format-3-messages.md](format-3-messages.md), "The message mode"). Start then needs Turnstile: no secret on the host → `turnstile_unavailable` (503); no token → `turnstile_required` (409); the token is verified with action `phone_code` and the request's own id as Cloudflare's idempotency key; a refusal → `turnstile_required`. Only then is SQL called, with `p_turnstile = 'verified'` (SQL refuses anything else with `turnstile_required`).
- **The code SMS** is queued inside the same transaction, right after the challenge row is written or updated, through `053`'s `queue_phone_code_sms(p_challenge, p_values_ciphertext)`: one `message_jobs` row, subject `code`, lane `verification_sms`, kind `code`, event key `challenge:<id>:<n>` (n = 1, 2, 3 per send). It needs MSG91's SMS connection recorded ready, a pack loaded, the code template registered for that language, and the mode (it ignores the message switches, the grid and the daily message limit, E5). When it answers null the whole step rolls back (a sub-block, SQLSTATE `PPC01`) and the answer is `code_unavailable`: **nothing is stored and no booking can be made** ("SMS not connected: the send fails, no booking is made"). A successful start or resend wakes the worker, so the `verification_sms` lane sends the code at once ([format-3-messages.md](format-3-messages.md), "The lanes").
- **A start for the same context and number while its challenge is live** answers that challenge again, with no new SMS. A start while the owner's switch is off answers `code_unavailable`.

### The limits (E5; each a finished answer)

| Limit | Answer | HTTP |
| --- | --- | --- |
| resend sooner than 30 seconds after the last send | `code_wait`, with `retry_after` (seconds, 1–30) and `Retry-After` | 429 |
| a fourth send of one challenge | `code_sends_used` (`Retry-After: 600`) | 429 |
| a sixth try of one challenge (5 wrong tries; a resend does not reset them), or 5 wrong tries **in the same context for that number** in 10 minutes (review (b) M2: a stranger guessing in a context of their own never locks the number's owner out; the start is refused in that context while its window is full) | `code_tries_used` (`Retry-After: 600`) | 429 |
| a number's sixth code in an hour or eleventh in a day | `code_limit_reached` (`Retry-After: 3600`) | 429 |
| the website's `messages.code_daily_limit` codes in the last 24 hours (rolling; the example settings 300) | `code_limit_reached` | 429 |
| a wrong code | `code_wrong`, with `tries_left` | 422 |
| an expired, replaced, verified, consumed or other context's challenge | `code_expired` | 410 |
| the context expired | `context_expired` | 403 |
| the same operation with other details | `request_conflict` | 409 |
| a malformed number or language | `invalid_request` | 422 |

The counters read `phone_code_actions` of the last 10 minutes (wrong tries: per context and number, index `phone_code_actions_wrong(context_id, phone_digest, created_at)`), hour and 24 hours, under the number's own lock (`phone-code:` + number) and, for the website's count, the lock `phone-code-site`. The code SMS's own sending never counts against `messages.daily_limit`.

Since 079 (chunk 04; security read 04, M1) every action row carries its `purpose`, and these counters (the per-number hour and day, the wrong tries and the website's daily count, `phone_code_refusal` re-made in 079) count the booking code's own rows (`direct_booking`) only; "My booking"'s one-time code counts apart, with the same numbers, its own budget and its own lock `booking-lookup-site` ([format-3-lookup.md](format-3-lookup.md)), so looking up bookings never uses up a booking's code, nor the reverse.

### The grant

- **Python makes the grant** (64 hex, `PhoneCodeSecrets.new_grant`) and sends SQL only its **keyed digest** (the `phone-code-digest` key, bound to the context: `grant_digest`; review (b) M3) and the grant sealed under `message-values-encryption` (record `phone-grant:<operation>`). SQL keeps the digest on the grant row and the seal in the check's action. The right code answers the grant, bound to the context, the exact normalised number and the purpose `direct_booking`, valid 30 minutes (never beyond the context).
- **A replayed check (the answer was lost, or a double click) returns the same grant**, opened from its seal; nothing is revoked. A grant digest already used → `request_conflict`; a consumed or ended challenge → `code_expired`.
- **At checkout** the request's `phone_grant` is turned into the same keyed digest by Python (`storage.reserve(…, phone_code_keys=)`; no keys → 503) before SQL sees it, so a grant never reaches the database, its logs or a fingerprint in clear. A rotation of the digest key ends live grants (30 minutes at most).
- A code request in a context whose checkout is running waits on the context row that checkout holds, then revokes that context's unused grant.

## Cloudflare Turnstile (Python `turnstile.py`; calls C13, C20)

- One call to `https://challenges.cloudflare.com/turnstile/v0/siteverify` with the secret, the visitor's `turnstile_token` (the request field, a string of at most 2,048 characters) and the request's own id as `idempotency_key`; a bounded timeout. No `remoteip` is sent (less data shared). It passes only when `success` is true, `hostname` is the installation's host, `action` is the one expected (`phone_code`, `interest` or `direct_booking`) and `challenge_ts` is within 300 seconds.
- **Host value** `BOOKING_TURNSTILE_SECRET` (protected). Missing or malformed: `Turnstile.from_environment` gives None and every check answers `turnstile_unavailable` (503); Cloudflare's errors `missing-input-secret`, `invalid-input-secret`, `bad-request`, `internal-error`, a non-200 answer or no answer at all → `turnstile_unavailable`; anything else that is not a pass → `turnstile_required`. Cloudflare's published test secrets (always pass, always fail, already spent) are accepted only in `test` and `development` installations (Cloudflare answers them with host `example.com` and no action); in a `production` installation they answer `turnstile_unavailable` without a call (C20).
- **Where it is asked:** the code start (where an SMS would be sent); the course interest (`POST /api/interest/start`, action `interest`; [format-3-messages.md](format-3-messages.md), "Course interests"); and a direct checkout **only while the owner's switch is off** (action `direct_booking`). Online checkout needs none.
- **Outside the fingerprint** (review (b) M1): Python adds `turnstile` after the request's fingerprint is made, and SQL compares `settings_digest(p_input - 'turnstile')`, so a booked request retried later without a verdict (or with `unavailable`) answers `existing`, never `request_conflict`. The booking panel sends `turnstile_token` at checkout only when `promise.phone_code` is `false`.
- **Checked once (C13):** with the switch on, Turnstile is checked at the code start, not again at checkout. A token is single-use and valid 300 seconds; no grant exists without the SMS, and no code SMS without a passing check, so the grant carries the check.
- **`turnstile` is never a model field.** The visitor sends `turnstile_token`; Python verifies it and only then adds `turnstile: "verified"` (or `"unavailable"` when Cloudflare could not answer) to the input it forwards to the database. A request that carries `turnstile` itself is refused 422 (`extra='forbid'`). The token never enters the stored payload or its fingerprint.
- Evidence (`configuration_evidence.py`): `messages.phone_code = {keys, message_values, link_keys, turnstile: {configured, test_secret, usable}}`, booleans only, never a secret (`link_keys`: the private link's ring, chunk 04 K-4).

## Checkout (054's `entry_reserve_checkout_v3`)

The steps that change, in `050`'s order (the rest is `050`'s body; [format-3-booking.md](format-3-booking.md) has the request and every answer):

- **Step 3:** `booking_language(spec, p_input)` (052): the request's `language` must be one of the document's languages, else `invalid_details`.
- **Step 6:** the route from the recomputed promise; for `direct`, whether the switch asks for a code (`promise.phone_code`).
- **Step 10:** `checkout_details_reason` (re-made in `052`, the second person) and `checkout_preparation` (052).
- **Step 11b (direct only):** switch on → an unconsumed, unrevoked, unexpired grant whose digest equals the keyed digest Python sent for `phone_grant`, this context, purpose `direct_booking` and **exactly the booking's normalised phone**, else `phone_code_required` (409). Switch off → `turnstile` must be `"verified"`; `"unavailable"` answers `turnstile_unavailable` (503), anything else `turnstile_required` (409).
- **Step 12:** after the capacity window (078 removed the per-number lock `direct-phone:` a direct booking took just before it), the grant row is taken `FOR UPDATE` and checked again.
- **Step 13:** `new_booking_number()` (052) drawn right before the `INSERT INTO bookings`, after every other lock; `booking_number` and `language` inserted; the grant consumed (`consumed_request`, `consumed_at`) in the booking's own transaction. A retry of the same request answers `existing`.

So: no grant, a grant for another number, another context's grant, an expired, revoked or consumed one, or a malformed `phone_grant` → `phone_code_required`, the admission rejected, nothing booked. Two checkouts racing on one grant: the first books, the second waits on the grant row and is refused. The direct booking itself is the money session's (confirmed at once, no order, no hold, her note frozen; [format-3-payments.md](format-3-payments.md)); its messages are queued in the `direct` state (her note, no receipt number, neutral lines). **Online checkout is unchanged:** no code and no Turnstile are asked.

### The request fields (`models.py`)

`BookingRequest` (`extra='forbid'`) gains `phone_grant` (64 lower-case hex, optional; forwarded only as its keyed digest), `turnstile_token` (≤ 2,048 characters, optional), `language` (`en|hi`; required with a `promise`) and `person2` (S1's `Person2` model). None of the four is allowed without a `promise` (versions 1/2 requests keep their exact shape). `storage.reserve` drops `phone_grant`, `language` and `person2` when they are None and always drops `turnstile_token`, replaces `phone_grant` by its keyed digest, and adds Python's `turnstile` verdict (only when a token was sent) after the fingerprint is made, so version 1 and 2 fingerprints are byte-identical and a later verdict never changes a request's fingerprint.

## The staff contact correction (C31; 054's `entry_studio_support_change`)

The money session left one choice to this migration (hand-on point 7): **decided yes.** A staff correction that changes a direct booking's phone takes the same `direct-phone:` advisory lock on the **new** number and is refused with `direct_limit_reached` when that number already has two confirmed, not yet ended direct bookings; nothing is written then. Staff can still cancel and book again. The body differs from `051`'s by that one check. The lock is taken after the context and the booking (checkout takes it before the capacity window); neither path takes the other's locks in the opposite order. Since 078 (chunk 04 A2, RD-89) the check and its lock are gone: a correction to any number goes through, and it raises the booking's `link_epoch` (lane K's private link).

Python (`contact_correction.py`): a format 3 **direct** booking's correction needs no `verified_payment_id` (the staff lookup must show `payment_method='direct'`, else the same 422 as before); online bookings keep today's rule exactly. The correction's new Meet and its re-sent messages follow the contact-correction event ([format-3-messages.md](format-3-messages.md), "When messages are queued").

## A restore never revives codes or grants

`055`'s restore barrier (latest copy, moved from `042:317`) revokes every `phone_code_grants` row, ends every challenge (`expires_at = least(expires_at, now)`), and marks code SMS rows (`verification_sms`; pending, held or processing) `suppressed` with their sealed code dropped ([format-3-records.md](format-3-records.md), "Backup").

## Locks (S16, S18)

- **A code request:** the advisory 83124/4 shared → `intake_settings FOR SHARE` → the context `FOR UPDATE` (as the email code and checkout) → `control_admission` → the number's lock `phone-code:` + number (taken by code requests only) → the website's code counter lock `phone-code-site` (last).
- **Checkout:** `050`'s order unchanged; the code grant row `FOR UPDATE` after the capacity window.
- **The support change:** the context and the booking; no lock on the new number since 078.
- Six racing starts for one number send exactly five codes; no deadlock was found on any path (the builder's probes on PostgreSQL 16 and 18; the recorded walk-through is in the team's evidence records, outside this package).

## Known limits

- **The per-number send limits** (5 codes an hour, 10 a day; E5) can still be used up by someone sending codes to another person's number, each send needing a fresh Turnstile pass; that number's owner then waits up to a day.
- `/api/phone-code` requests are labelled `verification` in the request budget's incident log (`request_budget.py`).

- **A resend before the first SMS left** leaves both rows due unless the message lane suppresses a row whose `<n>` is below the challenge's current generation; only the latest code verifies either way (the old one answers `code_wrong`).
- **The code shares the `checkout` rate-limit scope** with the email code and checkout: a full visit (start, a resend, a few checks, checkout) must fit inside it.
- **Template, sender and DLT registration** are outside the engine: until the code SMS's template id is recorded in every language (`tools.messages ids`, [format-3-messages-runbook.md](format-3-messages-runbook.md)) and SMS is connected, the code does not act (since chunk 04, the effective phone code above), so the direct route asks for Cloudflare's check instead and stays bookable; before chunk 04 every start answered `code_unavailable` in that state.
