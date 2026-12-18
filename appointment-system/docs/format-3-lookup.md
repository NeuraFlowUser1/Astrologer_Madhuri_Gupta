# "My booking": the one-time code and the private link (settings format 3)

Chunk 04 B3 (migration 079; `engine/appointment_system/booking_lookup.py`, `booking_link.py`; browser
`browser/booking/format-3-lookup.mjs`). A visitor opens her bookings in one of three ways:

| Way | When | Steps (rule 10.11) |
| --- | --- | --- |
| The private link in a confirmation, move or reminder | always, once the website's pack has `links.myBooking` | 1 tap |
| The one-time code | `lookup: "code"` (and on any website whose page offers it) | number (1 field) → code (1 field) → her bookings: 2 screens, 2 buttons |
| The full name and mobile number | `lookup` absent or `"name_phone"` (today's pages) | 2 fields, 1 button |

## The setting

`lookup` is an optional top-level member of the settings: `"name_phone"` (absent means this) or `"code"`. With `"code"`,
`POST /api/booking/details` answers `409 {"code":"lookup_by_code"}` in both layers (Python `booking_lookup.py`, SQL
`booking_details`, re-made in 079), so nobody who knows a name and a number can list a person's visits. The room changes
it through `website.save` with the feature `website.change`. The public read (and so the booking policy's `read`)
carries it as `site.lookup` while the settings do (077), so a page shows the form the room chose; absent there means the
name-and-phone lookup.

## The one-time code

| Route | Body | Success | Refusals |
| --- | --- | --- | --- |
| `POST /api/booking/lookup/start` | `{"operation_id","phone","language","turnstile_token"}` | `200 {"code":"code_sent","challenge","channel":"sms"\|"email","expires_at","resend_at","sends_left","tries_left"}` | `context_expired` 403, `request_conflict` 409, `invalid_request` 422, `turnstile_required` 409, `turnstile_unavailable` 503, `code_wait` 429, `code_sends_used` 429, `code_limit_reached` 429, `lookup_unavailable` 503 |
| `POST /api/booking/lookup/resend` | `{"operation_id","challenge"}` | as start | as start, and `code_expired` 410, `code_tries_used` 429 |
| `POST /api/booking/lookup/check` | `{"operation_id","challenge","code"}` | `200 {"code":"verified","grant","expires_at"}` | `code_wrong` 422 (`tries_left`), `code_expired` 410, `code_tries_used` 429, `context_expired`, `request_conflict` |
| `POST /api/booking/lookup/list` | `{"grant","request_id"?,"cursor"?}` | as `/api/booking/details`: `kind:"list"` or `kind:"detail"` with `receipt` | `lookup_expired` 410, `invalid_cursor` 422, `booking_not_found` 404 |

- **Admission** (every lookup and link request, `booking_lookup.guard`): the website's own `Origin`, an activation
  epoch, and the per-address limits of the name-and-phone lookup (`consume_booking_lookup_limits`: 10 a minute, 60 a
  quarter of an hour per client address). A refusal answers as the details route: `access_unavailable` 403,
  `please_wait` 429 with `Retry-After`, `temporarily_unavailable` 503.
- **Context:** the existing booking context cookie `__Host-appointment-checkout` (`POST /api/checkout-context`); no new
  cookie. A missing or ended context answers `context_expired`.
- **Rows:** the phone code's own tables (054) with the purpose `booking_lookup` (076): challenges, grants and actions.
  The same keys (`BOOKING_PHONE_CODE_DIGEST_KEYS` for the code's and the grant's keyed digests,
  `BOOKING_MESSAGE_VALUES_KEYS` for the code sealed for sending); the database never sees a code or a grant in clear.
  A lookup and a booking code in one context never end each other (079 keeps the booking code's start, resend and
  check to the purpose `direct_booking`), and checkout takes only `direct_booking` grants.
- **Limits:** the phone code's rules, counted apart from the booking code's (`booking_lookup_refusal`; each action row
  carries its `purpose`): 30 seconds between sends, three sends and five tries per challenge, ten minutes per code; per
  number five lookup codes an hour and ten a day; wrong tries counted per context and number; a daily budget for the
  website of its own, the same number as `messages.code_daily_limit` counted over lookups only. So lookups never use up
  a booking's code (its per-number counts, wrong tries and daily limit count `direct_booking` rows only, 079's
  `phone_code_refusal`), nor the reverse. Turnstile (action `booking_lookup`) at start; a retry of an answered
  operation gets that answer again.
- **Channel**, from configuration alone (`booking_lookup_channel`), before the number is looked at:
  1. `sms` when SMS can send the `lookupCode` message in every language of the settings (`sms_code_ready`, 076: the SMS
     connection ready and the kind's SMS words registered);
  2. else `email` when the mail connection exists and the pack has the kind's email words for the visitor's language:
     the code goes to the address on that number's most recent confirmed booking that has one (`booking_lookup_email`:
     a cancelled one counts, as every cancellation starts from confirmed; never a hold, a lapsed hold or one awaiting
     review, which anyone can leave with any number), through the verification lane and the Resend sender. The
     address is pinned on the challenge at the start and at each resend (`phone_code_challenges.destination_digest`,
     `booking_lookup_pin`: sha-256 of the address without case or surrounding spaces), and the claim
     (`entry_claim_message_job`) sends only while the number's address is still that one;
  3. else `lookup_unavailable` (the page says: "We cannot send a code right now. Use the link in your confirmation, or
     call us."). Nothing is stored.
  Never both. A resend while its channel can no longer send is `lookup_unavailable`.
- **Never telling who has bookings:** the start answer is the same whether or not the number has bookings, and names
  the channel only (no masked address: that alone would say the number has bookings; RD-92). Every start and resend
  counts as a send for the limits either way, so a limit is reached at the same count; every `code_sent` wakes the
  lanes. Every start and resend queues its message, so the request does the same work either way; the claim sends
  nothing for a number with no bookings (no paid SMS for a number with nothing to show) or, by email, with no address
  (`not_sent`, `no_destination`); a check of a challenge whose code was never sent answers `code_wrong` like any wrong
  code.
- **The grant** (`booking_lookup`) is bound to the context and the number, lives 30 minutes (never past its context)
  and is not used up by `list`. What it reaches depends on what was proven: a code by SMS proves the number, so `list`
  answers all the number's bookings; a code by email proves an address, not the number, so `list` answers only the
  bookings that carry both the number and the address pinned on the challenge. Someone who books with another
  person's number (or mistypes his own) and his own address therefore sees only his own bookings, never hers. Upcoming
  first (not cancelled, not ended, not a lapsed hold), earliest first; then the earlier and the cancelled ones, latest
  first; 20 a page with the details route's cursor. With `request_id`: that booking's receipt facts, if the grant
  reaches it.
- **Never in any answer:** the note, the preparation (birth details, the question, the second person), the age, the
  booker's name, the phone, the email. The summaries and the receipt facts are the details route's own (allow-lists).

## The private link

- **Token:** `l1.<key id>.<booking id: 16 bytes, base64url, 22 characters>.<MAC>`, the MAC
  `KeyRing.digest(record='booking-link:'+<booking uuid>, value=<link_epoch as ASCII decimal>, key_id=<key id>)` (64 hex,
  HMAC-SHA-256 bound to the installation, the environment and the purpose `booking-link`). One spelling per booking.
- **Host value:** `BOOKING_BOOKING_LINK_KEYS`, a key ring like the others:
  `{"version": 1, "installation_id": "…", "environment": "production", "purpose": "booking-link", "active": "k1", "keys": {"k1": "<32 random bytes, URL-safe base64>"}}`.
  Rotation: add the new key and make it active, keep the old one while old links should still open (a year, the
  messages' life), then remove it; a removed key ends its links. It shares no key with the booking's own rings
  (receipt, context, risk) or the phone code's (`booking_link.separate`, `keys.independent`): the host loads it only
  beside them (`keys_from_environment`; otherwise the link is off).
- **The page** is the website's own "My booking" page; the pack's `links.myBooking` is
  `{<language>: "https://<site><page path>#k={linkKey}"}` and the messages carry `{link}` (the whole address) or
  `{linkKey}` (the token, for a URL button). `booking_link.message_values(keys, booking, link_epoch, template)` makes
  both. The page reads the token from the fragment once, on opening, with `takeLinkToken()`, which takes the fragment
  off the address bar (`history.replaceState`, no new history entry) so the token stays out of history, bookmarks and
  copied addresses (a fragment never reaches a server or its logs), and posts it: `POST /api/booking/link {"token"}` →
  the details route's `kind:"detail"` answer. The "My booking" page carries no third-party script (analytics, chat,
  advertising), which could read the address before it is cleared.
- **Ends:** a contact correction to a new number or email raises the booking's `link_epoch` (078's
  `entry_studio_support_change`), which ends every earlier link; the booking's erasure (366 days,
  `consultation-record-v1`) ends it. Every bad, foreign (another installation's), rotated-out, raised-epoch, erased or
  unknown token answers the same `404 {"code":"link_unavailable"}`; the MAC is compared in constant time and checked
  before anything the database answered is used (`api_booking_link(p_booking, p_epoch)` answers
  `{"code":"ok","link_epoch","server_now","booking"}` or `{"code":"link_unavailable"}`).
- Nothing secret is stored; the token never appears in a query string or a log.

## Removal

The lookup's challenges, grants, actions and code rows are message traces, removed one UTC day at a time 366 days old
(`message-traces-v1`, [format-3-records.md](format-3-records.md)). The booker's name, the relation and the age are
blanked with the booking 366 days after the consultation (`consultation-record-v1`); `guardian_at` stays as the
agreement's proof.

## Wiring

- `application.py`: `create_application(..., booking_link_keys=None)` calls
  `booking_lookup.add_my_booking_routes(app, store, settings, verified_client_address, phone_code_keys=phone_code_keys,
  link_keys=booking_link_keys, turnstile=turnstile, wake=wake_publisher, message_mode=message_mode)`; the request
  boundary sends these paths `Cache-Control: private, no-store` and `X-Robots-Tag: noindex, nofollow` as it does the
  details route; the message lanes take the same ring (`MessageLanes(…, link_keys=booking_link_keys)`), and so does the
  booking email lane (`recovery_contract.operation`: `run_email_delivery_once(…, link_keys=…)`), so a visitor's
  WhatsApp and email can carry `{link}` ([format-3-messages.md](format-3-messages.md), "Who booked, for whom, and the
  private link").
- `hosting.py`: `booking_link_keys=optional(booking_link.keys_from_environment, environment, settings, phone_code_keys)`,
  passed on; the configuration evidence's `phone_code` object says `link_keys` (whether the ring is set, never a key).
- `turnstile.py`: the action `booking_lookup` (the start's Turnstile check).

## Known limits

- **The answers carry the receipt facts** (security read 04, L4, accepted, RD-141): the link's and the code lookup's
  detail is the details route's receipt, so a forwarded link also hands over the booking's Meet link and, for an online
  booking, the Razorpay payment reference and order id. The full name and the mobile number answer the same receipt
  facts: they are a knowledge match, not proof, which is the owner's expressly chosen rule
  ([booking-details.md](booking-details.md)). Session 07's outside read (M-1) recommends leaving `meet_url`,
  `payment_reference` and `provider_order_id` out of that answer; it would change what a visitor sees, so it is
  left to the owner.
- **The default is the name-and-phone lookup** (`lookup` absent; N1): a new website that wants only the code sets
  `lookup: "code"`.
- `api_booking_link` reads the booking's facts for the web login before Python checks the MAC (N3, accepted in
  session 07): the facts answer only to the web login (the database credential is the gate; the booking id itself is
  not a secret, it travels in every link), Python's constant-time MAC check runs before any fact is used or answered,
  and the MAC key lives only in Python by design. A database-side check would need a record of the links issued (a
  later release's option).
