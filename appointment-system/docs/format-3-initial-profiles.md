# Each provider's own row at first installation (settings format 3)

Migration 057 (`057_format_3_initial_profiles.sql`) and the set-up step `tools/initialize_profiles.py`, version 2.0, built in the first installation's booking panel session (25 November 2026, lane E4). Specification (the team's format 3 specification, outside this package): S10 (her own rows) and S16 (the read refreshed last). The rows themselves, the company area's save and the read: [contained-setup.md](contained-setup.md) (the set-up order), migration 041 (`provider_profiles`, `provider_profile_actions`, `provider_profile_valid`, `save_provider_profile`) and 042 (`public_read_provider`).

## Why

`tools/setup.py initialize` writes the installation and its first business settings (`configure_installation`, latest copy 041). For a format 3 document it also makes one row per provider in `provider_profiles`, but **empty**: no hours, every contact line hidden, `answering_phone` false, `revision` 1, `updated_by` `'installation'`. Until now only the company area's profile save (`save_provider_profile`, which needs a company session and its CSRF) could fill them. So a fresh installation listed every provider with no contact line and no hours: while her booking is closed the website has nothing to show instead of the booking steps (her phone, WhatsApp, email and address), and her usual hours cannot be drawn.

`initialize_profiles.py` is set-up's own next step: it fills each row **once**, at first installation, from the installation's settings folder, exactly as the first business settings come from `business-settings.json`. After that the rows belong to the company area.

## The file

`appointment-settings/provider-profiles.json`, beside `project.json` and `business-settings.json`: one JSON object whose keys are **exactly** the provider ids of the saved settings document, each value her row in the very shape the company area's profile save takes (`provider_profile_valid`, 041):

```json
{"<provider id>": {"hours": [{"weekday": 0, "start": "10:00", "end": "12:00", "start_grace_minutes": 0, "extra_starts": []}],
                   "contact_hours": [],
                   "contact": {"whatsapp": {"shown": true, "value": "+91…"}, "phone": {"shown": true, "value": "+91…"},
                               "email": {"shown": true, "value": "…"}, "map": {"shown": true, "kind": "pin", "label": "…", "url": "https://…"}},
                   "answering_phone": true}}
```

The file holds only facts the website shows anyway (shown contact lines, hours); it is not secret. It is read only by this step; the hosted application never reads it. For the first installation it is the website's `example-provider-profiles.json`, copied byte for byte by the operator scripts' `files` step.

## The command

From the project folder, with exactly the set-up tool's environment (`BOOKING_MIGRATION_DATABASE_URL`), right after `initialize`:

```
python appointment-system/tools/initialize_profiles.py
```

(or `python -m tools.initialize_profiles` from `appointment-system/`). It takes no argument and prints one line, for example `{"action": "initialize-profiles", "project": "<project id>", "providers": 5, "status": "initialized"}`. A refusal prints `{"status": "failed", "code": "…"}` on standard error and exits 1. No value of the file or of the connection is ever printed.

What it checks, in order:

1. The release, exactly as `tools/setup.py`: strict (`runtime.operator_release`, which is `runtime.contained_release()` after refusing `BOOKING_DEVELOPMENT_HOSTING` wherever it is present; D-116's relaxation was removed in 2.0.0-rc.2). A development build is refused.
2. The file: a regular file (no link), at most 128 KiB, unique keys, no decimals, an object of 1–50 entries, each key a provider id (`[a-z0-9][a-z0-9-]{0,79}`, never `default`), each value an object passed through `settings.provider_profile` (canonical form, no control character), as the company area checks a body before the database judges it.
3. The connection, exactly as set-up's: `migration_connection` (`verify-full`, channel binding, the declared host, database and login), then set-up's own owner transaction (`tools/setup.py owner()`: the 2-second lock and 10-second statement limits, the maintenance barrier 83124/5 then 83124/4, the migration login must be a member of `appointment_system_owner`), and `installed()` (the saved installation must be this manifest's).
4. Then one call: `appointment_system.initialize_provider_profiles(<the file>)`.

## `initialize_provider_profiles(p_profiles jsonb) RETURNS jsonb` (057)

- **Who may call it.** `SECURITY DEFINER`, owner `appointment_system_owner`, `search_path` fixed (`pg_catalog, appointment_system, pg_temp`), EXECUTE revoked from PUBLIC and granted to nobody: only the owner role holds it, which the set-up login has through its membership (001). The web, staff, worker, company, journal, public read, maintenance and backup logins get `42501`. The function also refuses (`42501 owner setup required`) any session that is not a member of the owner role, or that is a registered application login (`caller_logins`) even if a membership were added by mistake, as `require_registered_caller` treats such a login.
- **Format 3 only.** No installation, or a saved document that is not format 3: `P0422 settings version not supported here`; nothing is written. Versions 1 and 2 are not touched in any other way: no earlier function is re-made.
- **Locks (S16).** Set-up's maintenance order, as `initialize` takes it: `pg_advisory_xact_lock(83124,5)` then `(83124,4)` (exclusive), `intake_settings` FOR UPDATE (no settings save and no profile save can run between the check and the write), her rows FOR UPDATE in provider-id order, `public_read_state` last.
- **The file's shape.** Not an object, keys not exactly the saved document's provider ids (one missing or one unknown), or any row failing `provider_profile_valid`: `P0422 invalid provider profile`; nothing is written.
- **Never saved, filled; saved, never overwritten.** A row is *never saved* while it is as `configure_installation` left it: `revision` 1, `updated_by` `'installation'`, no change record. Every row is judged first: if **any** row that is not never-saved differs from the file, the whole call refuses `P0409 provider profile changed` and nothing is written (the company's decisions stand). Then each never-saved row whose content differs from the file is filled:
  - the four columns the company save writes (`hours`, `contact_hours`, `contact`, `answering_phone`), `revision` 1 → 2, `updated_at`, and `updated_by` = the actor below;
  - one change record in `provider_profile_actions`, the same kind of entry a company save makes: a new `operation_id`, `actor` = `'setup:'` + the SHA-256 (hex) of the set-up login's name (the shape `role:hash` of the company area's actors; the login's name itself is not stored), `expected_revision` 1, `revision` 2, `before` = the empty row, `after` = the file's row, `reason` `'initial set-up'`. It is kept and removed on time like every other change record ([format-3-records.md](format-3-records.md)).
  A never-saved row already equal to the file, and a saved row equal to the file, are left as they are.
- **The read.** When at least one row was filled, `refresh_public_read()` once, last; the set-up transaction's page-clearing call then follows its commit (`tools/setup.py owner()`, `site_purge`; off unless both clearing values are set).
- **Answer.** `{"status": "initialized", "providers": n}` when a row was filled, `{"status": "existing", "providers": n}` when none needed it (a repeat is harmless); `n` is the number of providers of the saved document, every one of whose rows now holds the file's row.

A later company save simply continues: the company area reads her row at revision 2 (`company_provider_profile`) and saves with expected revision 2 → 3.

## Refusal codes of the command

| Code | Meaning |
| --- | --- |
| `profiles_file_missing` | `appointment-settings/provider-profiles.json` is missing or is a link |
| `profiles_invalid` | the file is not valid (step 2), or the database refused its shape (`P0422 invalid provider profile`) |
| `profiles_already_saved` | a row was already saved with other content (`P0409 provider profile changed`); nothing was written |
| `settings_version_not_supported` | the saved settings are not format 3 (`P0422 settings version not supported here`) |
| `setup_owner_required` | the connection's login is not the declared migration login, or not a member of the owner role |
| `setup_installation_mismatch` | no installation yet (run `initialize` first), or another installation |
| `setup_development_hosting_refused` | `BOOKING_DEVELOPMENT_HOSTING` is present (any value; since 2.0.0-rc.2 nothing accepts it): remove it from the environment |
| `setup_failed` | anything else, including a development build and an unreachable database |

## The starting message settings beside it (chunk 04 B5, RD-79, RD-81)

Every new installation's first business settings (`appointment-settings/business-settings.json`, written by
`initialize`) carry the day-before reminder: `messages.grid.booking_reminder` = `{"whatsapp": false, "sms": false,
"email": true}` and `messages.reminder_hours_before` = 24 (2–72). Email is on from the start (it costs nothing);
WhatsApp and SMS stay off, as the channel switches `messages.channels.whatsapp` and `.sms` do, until the master switches
a channel on, after which its reminder cell can follow. A document without the `booking_reminder` row sends no reminder
at all (the row is optional, so every document saved before chunk 04 stays valid); moved websites get the same row from
the converter ([settings-conversion.md](settings-conversion.md)). The reminder itself: [format-3-messages.md](format-3-messages.md),
"The day-before reminder".

## Order in the set-up

`install-schema` (001–057) → `initialize` → **`initialize_profiles.py`** → `register-logins` (the step needs no registered login; any order after `initialize` works). The first installation's operator scripts run it as the step `initialize-profiles` of `install-package.sh`. For an installation without the file, nothing changes: the step is simply not run, and the rows wait for the company area as before.
