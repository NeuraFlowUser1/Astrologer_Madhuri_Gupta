# Connecting one provider's own Razorpay account (the team's runbook)

**Written 24 November 2026 from Razorpay's pages read 23 November 2026; re-read against Razorpay's then-current pages before use.** Razorpay changes its dashboard and its rules; every Razorpay screen name, menu path and rule below is as its public pages described it on 23 November 2026 (sources at the end). Before each use (the first installation: the practice accounts in its practice-accounts session; the real accounts at opening), open each source page, compare, and correct this runbook first.

For whom: the team member who connects a provider's account, with the provider herself (owner decision D-67: the team connects each account by hand, with this guide). The engine's contract is [format-3-payments.md](format-3-payments.md); this page only says what to do, in order, and what to check at each step. One run of steps 1–5 per provider; steps 6–9 when the situation arises; step 10 when several people of one website are paid into the website's one account instead.

**Rules for every step**

- Her keys and her webhook secret go **only** into her host value on Vercel (step 4). Never into a file, a chat, an email, a screenshot, a ticket, the control room, or this page.
- Practice keys start `rzp_test_…`, real keys `rzp_live_…`. One installation takes only one kind at a time (the mode rule): never put a real key and a practice key side by side.
- Each provider has her **own** Razorpay account, in her own name (D-56), unless the owner puts her on the website's account (step 10). One Razorpay account is never used for two holders (two providers, or a provider and the website): the engine refuses it.
- If any step's check fails, stop there. Nothing the engine does in steps 5–9 harms a booking; it only keeps her closed until the step passes.

## 1. Her own Razorpay account

- She signs up at https://razorpay.com/ with **her own** name, email and mobile number, and completes her own KYC (she is the merchant of record: the money goes to her own bank).
- The business details she gives Razorpay match what the website shows for her (the seller lines on the website).
- **Ask her** whether she uses, or will use, this Razorpay account for any other income. If yes, nothing breaks: the engine sets those other payments' notices aside and erases them at once (contract, "Notices about payments that are not the website's"). Record her answer, so nobody is surprised by them in her dashboard.
- **Recommend a separate Razorpay account for her other income.** Each notice about a payment that is not the website's wakes the website's database twice (when it arrives and when the worker closes it) and costs one Razorpay request; busy other income on the same account could use up a large share of the database's free compute hours. If she keeps one account, measure it in the practice-accounts session (how many such notices a week) and record the number.
- Check: she can sign in to her Razorpay dashboard and sees her account's status.

## 2. The website pages Razorpay checks

- Razorpay asks for the live website's details at activation and checks these pages: About us, Contact us, Pricing details, Terms and conditions, Privacy policy, Cancellation and refunds (a service-delivery page as a safe extra). They must be live on the website before she applies, and must stay live (a failed yearly website check can suspend an account).
- Her activation then waits on Razorpay's review (Razorpay says it verifies website details within about 3 working days). Meanwhile record her account as **waiting**: `waiting(provider, merchant_id)` (step 5's command, or "Under review" in the control room once it is joined). Her page shows her contact lines while she waits.
- Check: her merchant id (`acc_…` in her dashboard; the engine stores it without the `acc_` prefix) is recorded as waiting.

## 3. Her dashboard settings

In **her** Razorpay dashboard, with her:

- **Payment capture stays automatic** (Account & Settings → Payment Capture; only the account owner can change it). The engine counts a payment only once it is captured, for exactly the order's amount.
- **The fee stays with the business**: the "Convenience Fee" model is **off** (Settings → Fee Bearer). Visitors pay exactly the fee the website shows.
- **The webhook** (Account & Settings → Webhooks; Test Mode and Live Mode have separate webhook settings). **Set each mode's webhook in the same sitting as that mode's keys go into her host value (step 4)**, never before: a webhook pointing at the site before the site holds her keys fails every notice, and Razorpay disables it after 24 hours. So the Test Mode webhook is set with her practice keys, and the Live Mode webhook only once her live keys exist (after Razorpay has verified the website). Its settings: the address is the website's `https://<website address>/api/webhooks/razorpay`; the secret is made **for her merchant and for that mode** (a long random value, made fresh; **never reused** for another provider, and **never reused between Test Mode and Live Mode**: the engine takes a notice's mode from the secret that matched, so a shared secret would file practice notices as real ones); the alert email is the address agreed for the installation; the events are exactly the engine's list: `payment.authorized`, `payment.captured`, `payment.failed`, `order.paid`, `refund.created`, `refund.processed`, `refund.failed`, `refund.speed_changed`, `payment.dispute.created`, `payment.dispute.won`, `payment.dispute.lost`, `payment.dispute.closed`, `payment.dispute.under_review`, `payment.dispute.action_required`. Razorpay asks for a code to create or edit a webhook.
- The webhook secret goes into her host value in step 4 (`webhooks`), not anywhere else. It does not change when her keys are regenerated.
- Check: the webhook shows as active in her dashboard with the address and events above.

## 4. Her keys, into her host value

Razorpay shows an account's API keys only to its **Owner** (her) or to an **Admin** she adds, and generating or regenerating keys sends a one-time code to her registered mobile. Agree one of two ways with her:

- **(a) On a call (about 15 minutes; recommended).** She shares her screen, opens Account & Settings → API Keys, generates the keys (practice keys: in Test Mode, no website needed; real keys: only after Razorpay has verified the website) and reads them straight into the form where the team member types them into her host value. She keeps full control of her account.
- **(b) She adds a named team member as an Admin** (Account & Settings → Manage Team). That person generates the keys. Quicker, but an Admin has wide access to her account: agree it with her in writing, and remove the Admin afterwards if she prefers.

Then put them into **her** protected host value on Vercel (the project's Settings → Environment Variables; production; marked sensitive):

- Name: `BOOKING_RAZORPAY_PROVIDER_<KEY>`, where `<KEY>` is her provider id upper-cased with `-` as `_` (for `asha-verma`: `BOOKING_RAZORPAY_PROVIDER_ASHA_VERMA`).
- Body (one line of JSON; exact keys; contract "Her host value"):

  ```json
  {"version": 2, "installation_id": "<the installation's id>", "environment": "production", "provider": "razorpay",
   "provider_id": "asha-verma",
   "accounts": [{"account_version": "v1", "merchant_id": "<her merchant id, no acc_>", "mode": "test",
                 "key_id": "rzp_test_…", "key_secret": "…", "state": "active"}],
   "webhooks": [{"merchant_id": "<her merchant id>", "mode": "test", "secrets": ["<her webhook secret>"]}]}
  ```

- `account_version` is a new label each time keys change (`v1`, `v2`, …); a label once used is never used again for her.
- `BOOKING_PAYMENT_MODE` must already be the installation's mode (`test` with practice keys, `live` with real keys; step 9).
- **Redeploy** (new keys reach the website only with a redeploy).
- Check: the configuration evidence lists her provider id among the values that parsed (it never shows a key).

## 5. Connect her account

- Run `connect(provider, account_version)`: from the control room's "Connect her account" once the real control room session has joined it; until then, locally, `python -m tools.payments` (below).
- It checks, inside the deployed website: her record is there, active and of the installation's mode; her merchant's webhook secret is there; one authenticated read with her key succeeds. Then it records her account as connected.
- **Match the last four characters.** Its answer shows the last four characters of her key id; she reads the last four characters of the key id in her own dashboard (Account & Settings → API Keys). They must be the same. If not, the keys were filed under the wrong provider: run `retire(provider)`, fix her host value, redeploy, connect again.
- Check: within about a minute her page shows booking instead of her contact lines (when her Google calendar is connected too). In the practice-accounts session, a **practice payment** end to end proves it (test card or `success@razorpay`), including that the notice's `account_id` equals her recorded merchant.

**The local command** (local work and emergencies only; it refuses a development build, so it is for a sealed copy): in a terminal, inside the release folder, run

```
python -m tools.payments connect  --provider <her id> --version <account_version>
python -m tools.payments waiting  --provider <her id> --merchant acc_…
python -m tools.payments check    --provider <her id>
python -m tools.payments retire   --provider <her id>
python -m tools.payments state    --provider <her id>
python -m tools.payments ready-for-live
```

- It reads the host values (`BOOKING_RAZORPAY_PROVIDER_*`, `BOOKING_PAYMENT_MODE` and the installation's own values) from that terminal's environment and builds exactly what the deployed website builds. Add `--hidden-value` to type her host value at a hidden prompt instead of keeping it in the environment.
- The database owner's address comes from `BOOKING_MIGRATION_DATABASE_URL`, or, when that is not set, from a hidden prompt. Never type an address or a secret on the command line (it would stay in the shell's history).
- It prints only ids, the last four characters of a key id and outcomes.
- Afterwards clear `BOOKING_MIGRATION_DATABASE_URL`, every `BOOKING_RAZORPAY_PROVIDER_*` and `BOOKING_PAYMENT_MODE` from that terminal (`unset …`), then close it; never save its environment to a file.

## 6. Replacing her keys

- In her dashboard she regenerates the keys (a code goes to her phone) and chooses to switch the old key off **"within 24 hours"**, not immediately.
- Put the new key into her host value as a **new** record with a new `account_version`, `state: "active"`, and **remove** the old record of the same merchant (one account per merchant; the webhook entry stays as it is). Redeploy. `connect` the new version (step 5, with the last-four match) **straight after the redeploy**: between the two her connected version is no longer on the host, so she reads closed from her first checkout or the payment lane's next turn (her account is marked `host_keys_missing`) until `connect` runs, which clears it.
- Earlier bookings are read with her new key from then on, so a visitor who paid with the old key still gets her booking and later refunds are still recorded.
- Check: `check(provider)` passes; her page still shows booking.

## 7. If she moves to a new Razorpay account

- Connect the new account by steps 1–5 (its own merchant id, its own webhook and secret).
- Keep the old account's record in her host value as `state: "retired"` (a different merchant), with its webhook entry, **only while its keys still work**: its later refunds and disputes are read with them. Remove it once nothing of it can come back.

## 8. If her online payment is switched off ("pay her at the consultation")

- Nothing changes in her Razorpay account or her host value. Her bookings paid at the consultation never touch Razorpay.
- Keep her record connected while earlier online bookings can still bring refunds or disputes (they are read through her current key); retire it (`retire(provider)`) only after that.
- A problem on her old account wakes nothing and closes nothing while she is paid at the consultation.
- **Both routes** (chunk 04): with `payment.direct: true` beside `payment.online: true` in the saved settings, the visitor chooses at the pay step. While her account (or the website's, step 10) is waiting, not connected or marked, she stays bookable with "pay at the consultation" only, and the online choice comes back by itself once the account is ready again; nothing is needed on Razorpay's side for the visit route.

## 9. At opening: from practice money to real money

In this order, all **before** the website is opened to the public, so no visitor ever meets a payment that cannot start:

0. **No practice payment work is left.** Her practice and real keys belong to the same Razorpay account (one merchant id), and her host value can hold only one record per merchant, so once her real record replaces her practice one nothing can read a practice payment any more; any practice work still open would be retried for ever and wake the database daily. Run `python -m tools.payments ready-for-live` (the local command below; it names no provider). It answers `ready` only when the installation's database has no unresolved test-mode `payment_orders`, `payment_cases` or `provider_inbox` rows; otherwise **it refuses**, naming the open practice work in one sentence (for example "Practice payment work is still open (1 unfinished practice payment, 1 unread practice notice from Razorpay): …"), and `connect` of a real record in step 2 refuses the same way, so no real account can be connected over open practice work. Let the payment lane finish the work and run it again; if any remains, **reset the installation's database** before opening (allowed while the project stage is "development and testing"; never once real people use it). Then, in each provider's dashboard, **switch off her Test Mode webhook to the site**.
1. Put each ready provider's **real** record into her host value (replacing her practice record) and set `BOOKING_PAYMENT_MODE=live`, all in **one** redeploy. Each provider's Live Mode webhook is set in the same sitting (step 3), with a **fresh** secret made for Live Mode (never her practice secret) in her value's `webhooks` entry for `live`.
2. Straight after it: `connect` each real record (this retires her practice row); `retire` the practice row of anyone whose real keys are not ready yet.
3. Run `check(provider)` for **every** provider: for anyone whose connected record is not usable on the host any more (for example a practice record after `live` is declared), `check` marks her account, so she reads closed.
4. Only then open the website (search listing on).

A provider still waiting for Razorpay is connected later, by steps 4–5, when her real keys exist; until then her page shows her contact lines.

## 10. The website's one account (several people paid into it)

Since chunk 04 (migration 078) the owner may put people on the website's account: in the saved settings, each of them has `payment.account` set to `"website"`. Their online payments then go into that one Razorpay account; everyone else keeps her own.

- Steps 1–4 are the same for the website's account, done by whoever owns it (the website's owner, not each person). Its host value is named `BOOKING_RAZORPAY_WEBSITE`, and its body is hers **without** `provider_id`:

  ```json
  {"version": 2, "installation_id": "<the installation's id>", "environment": "production", "provider": "razorpay",
   "accounts": [{"account_version": "v1", "merchant_id": "<its merchant id, no acc_>", "mode": "test",
                 "key_id": "rzp_test_A1", "key_secret": "…", "state": "active"}],
   "webhooks": [{"merchant_id": "<its merchant id>", "mode": "test", "secrets": ["<its webhook secret>"]}]}
  ```

- Its merchant, key and webhook secret must not appear in any person's value: the engine refuses both values.
- Connect it as in step 5 with `--website` in place of `--provider <her id>` (for example `python -m tools.payments connect --website --version v1`); the last-four match is with the website owner's dashboard. Steps 6–9 work the same way with `--website`.
- Check: the configuration evidence lists `*` among the values that parsed; within about a minute every person on it shows booking (when her Google calendar is connected).
- A problem on it closes **everyone** on it at once; the team's email then names no person. A person's own account, kept beside it, wakes nothing while she is on the website's.
- Moving a person between her own account and the website's is a settings change by the owner; connect the account she moves to first, so she is never closed.

## If something goes wrong

| What you see | What it means | What to do |
| --- | --- | --- |
| Her page shows contact lines instead of booking | her account is not ready: waiting, not connected, keys refused, keys missing on the host, or the mix-up alarm (or her Google calendar is not connected) | read her account's state (`provider_payment_account_state`, or the control room once joined); follow the row below |
| Keys refused (`credentials_refused`) | Razorpay refused her key (switched off or regenerated) | the engine re-checks by itself (after 15 minutes, 1 hour, 6 hours, then daily); if her key was regenerated, do step 6; then `check(provider)` |
| Keys missing (`host_keys_missing`) | her host value is missing, failed to parse, or its record does not match her connected version | fix her host value, redeploy, `check(provider)` |
| Mix-up alarm (`account_mismatch`) on two providers | a notice from one provider's account named an order of the other's: keys were filed under the wrong provider | both stay closed; the engine never clears this by itself. Put each provider's keys in her own value, each as a **new** `account_version` (a label once used is never used again), redeploy, `connect` each (with the last-four match). Payments made while the keys were mixed up sit in the **other** provider's Razorpay account: the two providers settle them by hand (she refunds or passes them on), and the team checks each such booking with them |
| Razorpay emails the alert address that the webhook was disabled | the website did not answer Razorpay's notices for 24 hours | fix the cause, re-enable the webhook in her dashboard; the engine settles each booking by reading Razorpay anyway, so no payment is lost |

## Sources (read 23 November 2026)

API keys https://razorpay.com/docs/payments/dashboard/account-settings/api-keys/ (only the Owner or Admin sees keys; the old key off "immediately or within 24 hours"; a one-time code to regenerate; test keys without a website; live keys after website verification); team roles https://razorpay.com/docs/payments/dashboard/account-settings/manage-team/; capture settings https://razorpay.com/docs/payments/payments/capture-settings/; convenience fee https://razorpay.com/docs/payments/dashboard/account-settings/configuration/convenience-fees/; webhooks https://razorpay.com/docs/webhooks/ (separate Live and Test settings), validation https://razorpay.com/docs/webhooks/validate-test/, best practices https://razorpay.com/docs/webhooks/best-practices/ (5-second timeout, 24-hour retries, then disabled, an email to the alert address), payment payloads https://razorpay.com/docs/webhooks/payloads/payments/ (`account_id`); website details https://razorpay.com/docs/payments/dashboard/account-settings/business-website-details/; payments FAQ https://razorpay.com/docs/payments/faqs/; test cards https://razorpay.com/docs/payments/payments/test-card-details/ and test UPI https://razorpay.com/docs/payments/payments/test-upi-details/. Most of these were read through page summaries: re-read the lines this runbook relies on before use.
