# Changing a website's address after installation

For whom: the team member who moves an installed website to a new address, for example from its first hosting
address `https://example-practice.hosting.example` to its own domain `https://www.example-practice.test`. The website
keeps its installation (the same installation id, environment, database, bookings, settings and messages); only its
address changes. Booking does not have to be switched off first.

The examples on this page are invented. The project folder is the website's own folder, the one holding
`appointment-system/` and `appointment-settings/`.

## What the command changes, and what it leaves to you

`python appointment-system/tools/setup.py change-address --origin <new address> [--alias <address>]...`

1. **Checks first, on this computer.** The new address must be what the installer accepts for a first installation:
   `https://` and a lower-case host name with nothing after it (no path, no `/` at the end, no query); a port only
   outside production; `http://` only for `localhost` or `127.0.0.1` outside production. At most 20 aliases, each a
   different address of the same kind, none the new address itself. `--alias` gives each one (repeat it); without it
   the website keeps no alias. The old address is **not** an alias: it forwards instead (step 4).
2. **The database, in one transaction, as the maintenance login** (migration 082, `operator_change_address`):
   - the stored installation is replaced by the same one with only `origin` and `aliases` changed, and only while the
     stored copy is exactly the one this project file describes (a stale copy is refused);
   - the address the switch signs into its published state follows, and the switch's current request (on or off) is
     published again, so the worker can sign the state with the new address. While booking is on, the visitor's booking
     pauses by itself until the worker has published that state (normally within a quarter of an hour once step 3's
     worker item is done) and then carries on; nothing is switched by hand;
   - the public read is refreshed, and the website is asked to clear its pages (when `BOOKING_SITE_PURGE_URL` and
     `BOOKING_SITE_PURGE_KEY` are in the terminal's environment).
3. **The project file.** `appointment-settings/project.json` gets the same two members; everything else in it stays
   as it is (it still names no team address).
4. **The answer** is one line of JSON: `status` (`address_changed`, or `address_unchanged` when the database already
   had this address), the new `origin` and `aliases`, `project_file_written`, and `follow`: everything outside the
   database that names the address, each with its new value, in the order of the table below.

Nothing here calls a provider, a hosting service or the room. Every item of `follow` is a step for you.

## 1. Before

- The new address reaches the website's hosting project (the domain added there and its DNS records in place), and the
  website still answers at the old address.
- A terminal in the project folder, with Python and the package's dependencies, as for the other `setup.py` steps
  ([contained-setup.md](contained-setup.md)).
- In that terminal's environment, never typed on the command line (for example `read -rs NAME` then `export NAME`):
  `BOOKING_MAINTENANCE_DATABASE_URL` (the maintenance login's address on the declared host; the same value the
  backup workflow's removal step uses); and `BOOKING_TEAM_EMAIL` when the project file names no team address (it never
  does since RD-41). Never `BOOKING_DEVELOPMENT_HOSTING`: since 2.0.0-rc.2 the command refuses it wherever it is present.
  Optional: `BOOKING_SITE_PURGE_URL` and `BOOKING_SITE_PURGE_KEY` (the page clearing).

## 2. Run it

```
python appointment-system/tools/setup.py change-address --origin https://www.example-practice.test --alias https://example-practice.test
```

| Answer | Meaning | What to do |
| --- | --- | --- |
| `address_changed` | the database and the project file now have the new address | step 3 |
| `address_unchanged` | the database already had it (a run whose answer was lost, or the same run again); the project file was brought in line | step 3 |
| `setup_address_invalid` | the address or an alias is not one the installer accepts (above) | correct it and run again |
| `setup_installation_changed` | the stored installation differs from this project file (another change happened first) | use the project file the website runs on now |
| `setup_installation_mismatch` | the project file belongs to another installation or environment, or the process was bound to another one | use this website's own project folder |
| `setup_installation_missing` | the database has no installation | the website was never set up: [contained-setup.md](contained-setup.md) |
| `setup_target_invalid`, `setup_connection_unavailable` | the project file declares no maintenance login, or its address was not accepted (host, database, login, TLS) | correct `BOOKING_MAINTENANCE_DATABASE_URL` |
| `setup_project_file_unverified` | the database changed, but the rewritten project file did not read back | run the same command again: it answers `address_unchanged` and writes the file |
| `setup_development_hosting_refused` | `BOOKING_DEVELOPMENT_HOSTING` is in the environment (since 2.0.0-rc.2 nothing accepts it) | remove it from the environment and run again |
| `setup_failed` | anything else; nothing private is printed | run again; if it repeats, look at the database's own log |

Going back is the same command with the old address.

## 3. Everything that follows the address

Each row is one entry of `follow`, with the value the command printed. `<new>` stands for the new address, `<host>` for
its host name (the aliases' hosts beside it where the row says so).

| # | Where | What changes | Notes |
| --- | --- | --- | --- |
| 1 | the website's repository | commit `appointment-settings/project.json` and publish the website again | the booking application, the light read entry and the page-clearing call read the address only from this file, once per process |
| 2 | the website's hosting values | `PUBLIC_READ_ORIGIN` = `<new>` | must equal the installation's address exactly, or the light read entry answers 421 |
| 3 | the website's hosting values | `SITE_URL` = `<new>` | the website's own links and its page guard's one address |
| 4 | the host's protected values | `BOOKING_SITE_PURGE_URL` = `<new>/site/clear-pages` (its own path kept when it had another) | must be on the installation's address, or the page clearing turns off |
| 5 | the worker | `BOOKING_PUBLIC_ORIGIN` = `<new>`: prepare the worker's configuration again (`tools/install/worker.py`, it reads the project file) and publish the worker | until then the worker cannot sign the state with the new address, so booking stays paused (step 2 above) |
| 6 | Cloudflare Turnstile | the website's widget lists `<host>` and the aliases' hosts | one widget per website |
| 7 | Razorpay | each payment account's webhook address: `<new>/api/webhooks/razorpay` | the same secret |
| 8 | Resend | the email events' webhook address: `<new>/api/webhooks/resend` | the same signing secret |
| 9 | Google Cloud, the website's OAuth client | authorised redirect address `<new>/api/company/resources/callback`, authorised JavaScript origin `<new>` | an approval started before the change is started again |
| 10 | MSG91 | the report webhook address, one for WhatsApp and SMS: `<new>/api/webhooks/msg91` | the same `X-Booking-Webhook-Key` header |
| 11 | the message pack | make the pack again with `site` = `<new>` (`python -m tools.messages build <words.json> --site <new>`, which also moves the private link `links.myBooking` to `<new>`) and load it (`tools/messages.py load`) | the database accepts a pack only when its `site` is the installation's address; until then messages carry the old address, which forwards |
| 12 | WhatsApp templates with a link button | the button's link on `<new>`, submitted for approval again (through MSG91) | templates without a link are unchanged |
| 13 | the SMS registry (DLT) | the URL whitelist lists `<host>` and the aliases' hosts | for templates that carry the address |
| 14 | the website's hosting | keep the old host on the project: the website's own page guard answers **308** to the same path on `<new>` | the package's own answers (`/api/…`) answer 421 on the old host |
| 15 | the room | this website's address in the room's list of websites = `<new>` (`room.ops website address <slug> <new>`, with the website's slug in the room) | the room's tokens name the website's address (`htu`); until it changes, every plug call is refused |

## 4. Check

- `https://<old host>/api/public-read` answers 421 `website_address_required`; `https://<host>/api/public-read` answers
  as before (with the site key).
- A page on the old host answers 308 to the same page on the new one.
- `https://<host>/api/service-state` answers the signed state with `enabled` as it was before the change (after the
  worker's publication).
- The room opens the website (a plug call answers).
- A practice message or email shows the new address.
