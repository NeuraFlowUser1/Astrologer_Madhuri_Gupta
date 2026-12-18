# WhatsApp, SMS, the phone code and the removals: the team's runbook

**Written 24 November 2026 from MSG91's, Meta's and Cloudflare's pages as the first installation's messages plan read them that day; re-read against their then-current pages before use.** These companies change their panels and rules; every screen name and rule below is as their public pages described it on 24 November 2026 (sources at the end). Before each use (the first installation: the practice messages in its practice-accounts session, order 9; the template submissions in its tenth session; the real messages at opening, order 12), open each source page, compare, and correct this runbook first.

For whom: the team member who sets up an installation's messages. The engine's contracts are [format-3-messages.md](format-3-messages.md) (the pack, the outbox, MSG91, reports, the message mode), [format-3-phone-code.md](format-3-phone-code.md) (the visitor's code and Turnstile) and [format-3-records.md](format-3-records.md) (the removal after a year); this page only says what to do, in order, and what to check at each step. Steps 1–6 once per installation; steps 7–10 when the situation arises.

**Rules for every step**

- Every key, authkey and secret goes **only** into the installation's protected host values on Vercel (the project's Settings → Environment Variables; production; marked sensitive). Never into a file, a chat, an email, a screenshot, a ticket, the control room, or this page.
- Nothing reaches a real visitor before step 10: until then the installation's message mode is `practice`, and every message goes to the practice recipients (step 5).
- Never type a database address or a secret on a command line (it would stay in the shell's history): the local commands ask at a hidden prompt.
- If any step's check fails, stop there. A message that cannot be sent is recorded as not sent and never sent later by itself; a booking is never harmed by a message step.

## 1. The host values

Put these into the installation's host values, then **redeploy** (host values reach the website only with a redeploy):

| Name | Body | Why |
| --- | --- | --- |
| `BOOKING_MSG91` | one line of JSON, exact keys: `{"version": 1, "installation_id": "<the installation's id>", "environment": "production", "authkey": "<MSG91's authkey>", "whatsapp": {"integrated_number": "<the WhatsApp number MSG91 shows, digits>"}, "sms": {"sender": "BKGSMS"}, "webhook_keys": ["<a long random value>"]}` (`whatsapp` or `sms` may be `null` while that channel is not set up; one or two `webhook_keys`) | the connector (step 2) and the report key (step 3) |
| `BOOKING_MESSAGE_MODE` | `practice` | until opening (step 10) |
| `BOOKING_MESSAGE_PRACTICE_TO` | `{"phones": ["+91…"], "emails": ["…"]}` (1–10 each; the **first** phone and the **first** email are the owner's) | step 5 |
| `BOOKING_PHONE_CODE_DIGEST_KEYS` | a key ring: `{"version": 1, "installation_id": "…", "environment": "production", "purpose": "phone-code-digest", "active": "k1", "keys": {"k1": "<32 random bytes, URL-safe base64>"}}` | the phone code's digest |
| `BOOKING_MESSAGE_VALUES_KEYS` | the same shape with `"purpose": "message-values-encryption"` and a **different** key | the code sealed until its SMS is sent |
| `BOOKING_TURNSTILE_SECRET` | Cloudflare's secret key for the website's widget (step 6) | the "are you a person" check |
| `BOOKING_BOOKING_LINK_KEYS` | the same key-ring shape with `"purpose": "booking-link"` and its own key | the visitor's private link ("My booking") in her confirmation, move and reminder; **required whenever the pack has `links.myBooking`**: without it every message whose words carry the link is recorded as not sent (`message_pack_missing`) |

- Make each random value fresh, on the team member's own computer, for example in Ubuntu: `python3 -c "import base64,secrets;print(base64.urlsafe_b64encode(secrets.token_bytes(32)).decode())"` (a key) or `python3 -c "import secrets;print(secrets.token_urlsafe(32))"` (a report key). Paste it straight into the host value; never save it anywhere else. The key rings must not share a key (the engine refuses it).
- Check: the configuration evidence's `messages` section shows `msg91.parsed: true` with the channels you declared, the message mode `practice` accepted, and `phone_code: {keys: true, message_values: true, link_keys: true, turnstile: {configured: true, usable: true}}`. It never shows a key.

## 2. Connect each channel

- WhatsApp: in MSG91's panel the website's WhatsApp number is connected and verified (MSG91 → WhatsApp; the number in `whatsapp.integrated_number`). SMS: the website's sender header (six letters) and its DLT registration are in place: under the registration that sends for the website (the team's own, with the client's signed sender-authorisation letter, or the client's), with MSG91 added as its telemarketer (step 4).
- Run `connect` for each channel from the room with the master's key (the plug's `messages.connect`, chunk 04), or locally (below) for local work and emergencies. The room's `messages.state` shows each channel's connection, the pack, today's count against the daily limit and whether the phone code acts. It checks, inside the deployed website, that `BOOKING_MSG91` declares the channel and the message mode is accepted, makes one harmless authenticated MSG91 read (WhatsApp: the activation read; SMS: the flow list), then records the channel **ready** with its mode and sender.
- Check: the answer reads `{"code": "ready", "channel": "sms", "state": "ready", "mode": "practice", "sender": "BKGSMS"}` (WhatsApp: the integrated number). `check` afterwards answers `"code": "passed"`. A `check` after the deployed mode changed refuses (`mode_changed`) and changes nothing: run `connect` again first (step 10).

**The local command** (local work and emergencies only; it refuses a development build, so it is for a sealed copy): in Ubuntu, inside the release folder, run

```
python -m tools.messages connect    --channel sms
python -m tools.messages connect    --channel whatsapp
python -m tools.messages check      --channel sms
python -m tools.messages disconnect --channel whatsapp
```

- It reads the host values from that terminal's environment exactly as the deployed website does; add `--hidden-value` to type `BOOKING_MSG91` at a hidden prompt instead. The database owner's address comes from `BOOKING_MIGRATION_DATABASE_URL`, or a hidden prompt.
- A local `check` without `BOOKING_MSG91` refuses (`msg91_missing`) and changes nothing, rather than disconnecting the deployed channel from a terminal that simply lacks the value.
- Afterwards clear `BOOKING_MIGRATION_DATABASE_URL`, `BOOKING_MSG91`, `BOOKING_MESSAGE_MODE` and `BOOKING_MESSAGE_PRACTICE_TO` from that terminal (`unset …`), then close it; never save its environment to a file.

## 3. The delivery-report webhook

- In MSG91's panel, for WhatsApp and for SMS, add the "Webhook (New)" with the address `https://<website address>/api/webhooks/msg91`, JSON, and **one custom header**: name `X-Booking-Webhook-Key`, value = one of `webhook_keys` from step 1.
- MSG91 signs nothing, so this header is the only proof a report is MSG91's. A wrong or missing header answers 401, and MSG91 then pauses the webhook; a right one answers 200, even for a report the website does not know.
- **Changing the key without a gap:** add the new key as the second entry of `webhook_keys`, redeploy, change the header in MSG91's panel, then remove the old key and redeploy.
- Check: send one practice message (step 5) and see its row's delivery become `delivered` (the control room once joined; reports change nothing else).

## 4. The message pack, and the template ids

- **Make the pack** with `python -m tools.messages build <words.json> --site <the installation's origin>` from a copy of `tools/format3/default-words.json` changed for the website ([format-3-messages.md](format-3-messages.md), "Making a pack"), or with the website's own export tool.
- **Load the pack** (`message-pack.json`) from the room with the master's key (the plug's `messages.pack_load`, up to 1 MiB) or locally: `python -m tools.messages load <path to message-pack.json> --reason "<why: first pack, wording change, …>"`. It refuses a pack whose digest, shape, website address or languages do not fit; the same pack again answers its revision again.
- Without a pack **no** WhatsApp, SMS or format 3 email is made (each is recorded as not sent, `message_pack_missing`), and every code request answers that the code cannot be sent.
- **Submit the templates** (the files `python -m tools.messages build` wrote, `whatsapp-templates.json` and `sms-templates.csv`, or the website's own export): each WhatsApp template through MSG91 to Meta (utility category; the body never starts or ends with a variable; samples for every variable), each SMS template to the DLT registry (service-implicit, the website's header, `{#var#}`, at most two variables). Ask MSG91 first three questions: whether the client's signed sender-authorisation letter proves the link between the website's name and the registration that sends for it; whether the code SMS's last line `@<address> #<code>` is accepted; the WhatsApp URL button's key.
- Hinglish templates (`hi-Latn`): Meta has no Hinglish language code, so they are submitted as Hindi (`hi`, Meta's
  supported-languages page); `whatsapp-templates.json` already says so. If Meta's review refuses one as a language
  mismatch, submit it again as English, India (`en_IN`) and record that code in `approved-ids.csv`. Confirm with MSG91
  at switch-on which code its panel uses for these.
- **At SMS switch-on, with MSG91** (chunk 04 C1): the DLT chain from the principal entity (the sender's registration)
  to MSG91 as its telemarketer is in place for the website's header (TRAI's PE–TM binding; without it every SMS is
  refused by the operators), and every web address an SMS template carries is on the registration's URL list. The
  private link is never in an SMS (a DLT variable holds at most 30 characters); WhatsApp carries it in its "My booking"
  URL button, whose fixed part (`https://<website>/my-booking#k=`) goes into Meta's template as the button's URL.
- **The day-before reminder** (chunk 04 B5): its WhatsApp and SMS templates are submitted with the others (kind
  `reminder`); the owner switches it on per channel with the settings' `booking_reminder` row and sets
  `reminder_hours_before` (default 24). Its email needs no approval.
- **Record the approved ids** in a new pack revision: a CSV with one row per approved body — `pack_template_key` and `submit_digest` (copied from the register's lists), then `name` and `language` for WhatsApp (as approved) or `flow_id` for SMS (MSG91's flow) — and run `python -m tools.messages ids <approved.csv> --reason "<which approvals>"` (or send the same rows from the room with the master's key: the plug's `messages.ids`). A row whose wording changed after approval refuses the whole file (`messages_ids_wording_changed`): that template must be approved again first.
- A WhatsApp or SMS message is sent only while its recorded approval matches its current wording; until then its rows are recorded as not sent (`template_unregistered`). Emails need no approval.
- **Changing words later:** edit the website's content, export, load, re-submit the changed templates, then `ids` for them. Messages already queued keep the words they were queued with.
- Check: the read's `site.channels` lists `whatsapp` and `sms` for a kind once both channels are connected and every one of that kind's templates is registered in every language.

## 5. The practice recipients, and who goes on them when

- `BOOKING_MESSAGE_PRACTICE_TO` lists the only real numbers and addresses that receive their own messages while the mode is `practice`. **Every other** WhatsApp message, SMS and email — the visitor's, an unlisted astrologer's, the codes, the course interests', the team's — goes to the list's first phone or first email instead, with the same words (the row records that it was redirected).
- **The first installation:** the owner alone at orders 9 and 10; in the astrologers' session (order 11) add each astrologer's number and address, so their invitations and sign-in codes reach them while visitors' messages are still redirected to the owner. Anyone shown the site before opening books only with made-up details.
- With the mode `practice` and no practice recipients, nothing is sent at all (`practice_recipients_missing`) and every code request answers that the code cannot be sent.
- Check: a practice booking's messages arrive at the owner's phone and email, and her own messages arrive at hers once she is listed.

## 6. Cloudflare Turnstile

- In Cloudflare's dashboard (Turnstile → Add widget) make one widget for the website's own host name, appearance **interaction-only** (shown only when Cloudflare asks). Its site key goes to the website (the booking panel session); its **secret key** into `BOOKING_TURNSTILE_SECRET` (step 1). Redeploy.
- **One widget per website** (chunk 04 D4): never share a widget, or its secret, between two websites. Each installation checks that Cloudflare's answer names its own host and its own action, so a shared widget gives nothing and lets one website's secret judge another's tokens. Cloudflare's free plan allows up to 20 widgets with 10 host names each (developers.cloudflare.com/turnstile/plans/, read 15 December 2026): one widget holds the website's own address and, after a change of address, its new one. Past 20 websites, the next widgets need another Cloudflare account or a paid plan: ask the owner before that point.
- Cloudflare's published test secrets always pass, always fail or are already spent: they work only in `test` and `development` installations, and a `production` installation answers that the check is unavailable without calling Cloudflare.
- Without the secret, every code request, course interest and switch-off direct checkout answers that the check could not be completed; online bookings are not affected.
- Check: the evidence shows `turnstile: {configured: true, test_secret: false, usable: true}` on the production installation.

## 7. The removal policies

The five removal policies (four on time, and removal on request) are approved **together**. Since chunk 04 (D7) a new installation's `tools/setup.py initialize` and the move tool's step 5 approve all five with the standing reference "Daily removal after the backup; every record kept at least 366 days", and `python -m tools.privacy approve-all [--reference "…"]` does the same at any time (an approval already saved is kept). One policy alone, as the database owner (each records the decision it carries out):

```
python -m tools.privacy approve --policy consultation-record-v1 --reference "<the decision>"
python -m tools.privacy approve --policy course-interest-v1     --reference "<the decision>"
python -m tools.privacy approve --policy change-record-v1       --reference "<the decision>"
python -m tools.privacy approve --policy message-traces-v1      --reference "<the decision>"
python -m tools.privacy approve --policy erasure-request-v1     --reference "<the decision>"
python -m tools.privacy state
```

- It refuses a development build; the owner's address comes from `BOOKING_MIGRATION_DATABASE_URL` or a hidden prompt; approving again changes nothing. Clear the variable afterwards.
- The removals themselves run **once a day as the backup workflow's second job, `privacy`, only after a successful export** (chunk 04 D7: `deploy/workflows/appointment-database-backup.yml`, `tools/automation/backup.py privacy`), with the maintenance login (`BOOKING_MAINTENANCE_DATABASE_URL`) and the privacy ledger's Drive ids and keys (`BOOKING_PRIVACY_LEDGER`, `BOOKING_PRIVACY_LEDGER_KEYS`, `BOOKING_PRIVACY_DRIVE_WRITER`) in their own protected environment `appointment-privacy-maintenance`, never beside the export job's keys ([hosting-source.md](hosting-source.md)); the log prints only the counts. Both the backup and the removal need the website's Google Drive connection: until it is made, nothing is backed up and nothing is removed.
- **A visitor asks to have her details removed** (the grievance officer's ready reply 3c): record it with `python -m tools.privacy request --booking <8-digit booking number> --reference CASE-YYYY-NNNN` (or `--interest <interest id>`); the reference is the team's case number, never the visitor's words. A booking still to come, held or in payment review answers `booking_still_open`: cancel it first, then record the request. The next daily removal pass erases the details, and a restore repeats it. The control room's button for this comes with the real control room session (order 6).
- Check: `state` lists all five approved.

## 8. The daily message limit

The team's email "the daily message limit was reached" means: the website has made `messages.daily_limit` WhatsApp and SMS messages today (since midnight, India time). From then until midnight, every further WhatsApp and SMS message is recorded as not sent (`daily_limit`) and **is not sent later**; emails and the visitor's phone codes are not affected (codes have their own limits). The bookings themselves are all made and stand.

1. **Find out why.** Compare today's bookings and course interests with a normal day (the control room once joined; until then MSG91's panel shows today's sends). Many course interests or code requests from unfamiliar numbers in a short time look like misuse (someone using the forms to make the website send SMS): the per-number and per-hour limits and Turnstile hold most of it; tell the owner the same day.
2. **If it is real growth**, the owner raises `messages.daily_limit` (1–5,000) in the settings; each WhatsApp and SMS message costs money on MSG91, so say plainly what the new limit could cost a month before it is raised (D-140).
3. **The messages not sent today stay not sent.** For a booking whose confirmation was held back, the visitor still has the booking page and the confirmation email (when an email was given), and her own notice email still reached the astrologer; if a visitor gave no email, the astrologer contacts them herself. Nothing needs to be re-sent by hand.
4. New messages go out again by themselves after midnight, India time.

## 9. If something goes wrong

| What you see | What it means | What to do |
| --- | --- | --- |
| Messages recorded as not sent, `not_connected` | the channel is not recorded ready | step 2, `connect` |
| … `template_unregistered` | that message's wording has no recorded approval, or its words changed after approval | step 4: submit and record the ids again |
| … `message_pack_missing` | no pack loaded, a queued message's pack revision is gone, or the pack carries the private link and `BOOKING_BOOKING_LINK_KEYS` is missing | step 4, `load`; or step 1, the link ring, then redeploy |
| … `message_mode_missing` | `BOOKING_MESSAGE_MODE` missing or not exactly `practice` or `live` on the deployed website | fix it, redeploy |
| … `practice_recipients_missing` | the mode is `practice` and `BOOKING_MESSAGE_PRACTICE_TO` is missing or malformed | fix it, redeploy |
| … `channel_off` / `cell_off` | the owner switched that channel or that message off | nothing (the owner's choice) |
| … `daily_limit` | the day's limit was reached | step 8 |
| A message `failed`, `message_credentials_rejected` | MSG91 refused the authkey | put the right authkey into `BOOKING_MSG91`, redeploy, `check` each channel |
| A message `failed`, `message_rejected` | MSG91 refused that request (a template, a number, a variable) | look at MSG91's panel for that request; it is never retried by itself |
| A message `delivery_unknown` | the answer from MSG91 was lost, or the worker stopped mid-send | it is never sent again by itself (it may have arrived); check MSG91's panel for that request |
| `check` recorded a channel `disconnected` | MSG91 refused the key, or the deployed host lacks the value or the channel | fix the host value, redeploy, `connect` |
| The room's "Needs a look" says the phone code is switched on but cannot act | SMS is not connected, or the code template is not registered in every language: the booking page asks for Cloudflare's check instead (only these settings decide it, never a failed send) | steps 2 and 4 |
| Code requests answer that the code cannot be sent | SMS not connected, the code template not registered, no pack, no message mode or no practice recipients, or the code keys missing | steps 1–5; until fixed no booking paid at the consultation can be made |
| Course interests or code requests answer that the check could not be completed | `BOOKING_TURNSTILE_SECRET` missing, a test secret in production, or Cloudflare unreachable | step 6 |
| MSG91 paused the webhook | the header was missing or wrong | step 3, then re-enable it in MSG91's panel |
| Reports answered 503 | the database was unavailable; the website asks MSG91 to retry instead of losing the report | nothing; in the practice-accounts session confirm on MSG91 that repeated 503s never pause the webhook (if they can, the route must answer 200 instead) |

## 10. At opening: from practice messages to real ones

In this order, all **before** the website is opened to the public:

1. Every channel is connected (step 2), the pack is loaded with every template id recorded (step 4), Turnstile is set (step 6), and the five removal policies are approved (step 7).
2. **In one redeploy:** set `BOOKING_MESSAGE_MODE=live` and **remove** `BOOKING_MESSAGE_PRACTICE_TO`.
3. Straight after it: run `connect` for **every** channel again (it records the channel with the mode `live`; a `check` alone would refuse with `mode_changed`, because the recorded mode is still `practice`), then `check` for every channel (`python -m tools.messages check --channel whatsapp`, then `--channel sms`, or the control room's "Check again"), which must answer `passed`. A channel whose value is not usable any more is recorded disconnected: fix it before opening.
4. Only then open the website (search listing on).

From step 2 on, every message goes to its real person. Never declare `live` on a development build or a test installation: the engine sends nothing then.

## Sources (read 24 November 2026)

MSG91 (first-party OpenAPI files; index https://docs.msg91.com/llms.txt): WhatsApp template send https://docs.msg91.com/whatsapp/template-bulk.openapi.yml; SMS Flow https://docs.msg91.com/sms/send-sms.openapi.yml and https://docs.msg91.com/sms/add-flow.openapi.yml; WhatsApp reports https://msg91.com/help/webhook-new/how-to-receive-whatsapp-delivery-reports-via-webhook-new (custom headers; a 4xx answer pauses the webhook; duplicates); SMS reports https://msg91.com/help/webhook-new/how-to-receive-sms-delivery-reports-via-webhook-new; overview https://msg91.com/help/webhook-new; pricing https://msg91.com/in/pricing and https://msg91.com/in/pricing/whatsapp; DLT templates https://msg91.com/help/dlt-content-template-faqs. Meta (developers.facebook.com/documentation/business-messaging/whatsapp/): template categorisation, components, review, supported languages, opt-in. Cloudflare Turnstile: https://developers.cloudflare.com/turnstile/get-started/server-side-validation/, https://developers.cloudflare.com/turnstile/troubleshooting/testing/, https://developers.cloudflare.com/turnstile/concepts/widget/. TRAI's Third (18 September 2026) and Fourth (4 November 2026) Amendments are to be read before any submission (scanned files, unread on 24 November 2026). Most of these were read through their published files and summaries: re-read the lines this runbook relies on before use.
