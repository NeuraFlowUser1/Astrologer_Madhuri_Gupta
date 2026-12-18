# Moving a website from 1.x to booking 2.0 — runbook

Written 3 December 2026 by lane C of chunk 02 (plan section 9). The tool is `tools/install/move.py`; the conversion it runs is [settings-conversion.md](settings-conversion.md). Chunks 10 and 11 follow this runbook for each live 1.x website, on the team's computer. This page says what the tool does, what it needs, how to run and resume it, what each refusal means, where every value that names the team goes (RD-41), and what comes after it.

## What it does, and what it does not

**Does:** checks that booking is off and the worker idle; converts the saved settings (nothing written yet); takes and checks a 1.x backup with the 1.x package's own tools; swaps the package (the 1.x one is kept under `.appointment-rollbacks/`); rewrites `appointment-settings/project.json` and `business-settings.json`; runs 2.0's migrations; saves the conversion in the database and gives every open 1.x booking a booking number; takes and checks a 2.0 backup; writes the report.

**Does not:** switch booking on; restore anything across the line; set any hosting value; create the provider login or its password; deploy the worker or the website; rename the payment key; commit or push. Those are chunk 10's runbook (below, "After the move").

**Accepts only** the sealed 1.x releases it names by content digest: 1.0.1-rc.5, 1.0.2-rc.3 and 1.2.0-rc.4 (published 26 November 2026) and their rollback sources 1.0.1-rc.4, 1.0.2-rc.2 and 1.2.0-rc.3. Any other installed package refuses (`move_release_not_accepted`). The release it installs must be sealed: a development build refuses, as with every installer.

## Before you run it

1. **Booking off**, through the 1.x company page (RD-25's pause; 1.x has no operator switch). Wait until the page says it is off.
2. **The worker idle**: no running timer turn and no claimed work. The tool only reads this (`move_worker_busy` if not).
3. **The operator folder**: a folder on the team's computer **outside the website's repository** (the tool refuses one inside it). It keeps the journal, the conversion, both backups and the report. Put in it:
   - `facts.json`: the conversion facts (`conversion-facts/1`, [settings-conversion.md](settings-conversion.md) §3), each with where it was read;
   - `names.json`: the team's names, a JSON list of patterns (its company names, its own domain, the room's address). This list stays private; it never enters a package or a website.
4. **The process environment** (from the operator store; never typed on a command line, never in a file):

| Value | What it is |
| --- | --- |
| `BOOKING_MIGRATION_DATABASE_URL` | the owner login of the website's database (the project file's `migration` target) |
| `BOOKING_MAINTENANCE_DATABASE_URL` | the maintenance login (the conversion's saves are the maintenance login's only) |
| `BOOKING_BACKUP_DATABASE_URL` | the backup login (both backups' read-only export) |
| `BOOKING_BACKUP_AGE_RECIPIENT`, `BOOKING_BACKUP_AGE_IDENTITY` | the backup keys (the archive is encrypted to the first and checked with the second) |
| `BOOKING_AGE_BINARY` | the pinned `age` program |
| `BOOKING_TEAM_EMAIL` | the team's address; must equal the database's stored copy (`move_team_email_differs` otherwise) |

Docker must run on the computer: both backups' restore checks use a fresh, isolated PostgreSQL container, as the backup automation does.

## Running it

From this release's folder, with `PYTHONPATH=.:engine` and `PYTHONDONTWRITEBYTECODE=1`:

```
python -m tools.install.move <project folder> --expected-root <project folder> --operator-folder <operator folder> \
  --facts <operator folder>/facts.json --names <operator folder>/names.json --provider-login <login name>
```

`<login name>` is the database login the `provider` purpose will use (chunk 10 creates it). It prints one line, `{"move": "done", "steps": [...]}`, or on a refusal `{"status": "failed", "code": "move_…"}` on standard error; a failed backup (steps 2 and 7) adds the package's own fixed code, `{"status": "failed", "code": "move_backup_failed", "detail": "backup_…"}` (2.0.0-rc.2; below, "Refusal codes"). `--stop-after <step>` stops after that step (a rehearsal can look at each step's result).

Each login is judged against the installation `project.json` declares, read at the start (its host, database, login, port, TLS and pooling, as every team tool judges one); the move binds no installation to its process, because the website's business document is still the 1.x one until step 4. (2.0.0-rc.1 judged each login against an installation bound to the process, so every real run refused at step 1 before connecting, `move_failed`; found on the first live move, 18 December 2026.)

### From a fresh clone (chunk 04 D5; RD-86)

`<project folder>` must be its own Git root. Run in a folder that is not (a mirror inside a bigger repository, or a folder with no repository), the tool changes nothing and prints `{"status": "failed", "code": "move_not_git_root", "next": "…"}`: clone the website's own repository into a new folder outside every other repository (`git clone <its address> <new folder>`), run the move there, then commit and push from the clone, or copy the changed files back to the folder you keep. The operator folder stays outside both. The same route serves `package.py` and `host.py` ([contained-setup.md](contained-setup.md), "From a fresh clone").

## The steps

Each step is recorded in `move-intent.json` (the journal) with its evidence; a run that stops for any reason resumes at the first step not recorded. The conversion is made once (step 1) and kept as `conversion.json` beside the journal, so a resume uses the same outputs; a changed `conversion.json` refuses (`move_conversion_changed`).

| # | Step | What happens | Checks |
| --- | --- | --- | --- |
| 1 | `checked` | reads the saved document, the stored installation and the counts (read only); converts; runs the names search over the files it will write and over the 1.x inputs | the package is an accepted 1.x release; booking off and settled; worker idle; the team's address equals the stored copy; the conversion's refusals ([settings-conversion.md](settings-conversion.md)), listed in `move-refusal.json`; the installation's replacement as the database will judge it (`settings_legacy.installation_replacement`, 066's twin); the converted website's public read not certainly over its 120,000-byte limit (`read_budget.py`'s lower bound; the database judges it exactly at step 6); a kept online payment route has the 1.x payment account that step 6 adopts (`move_payment_account_missing`, 2.0.0-rc.2) |
| 2 | `backed_up` | the 1.x package's own export (`backup/database.py` `export_age`) to `backup-1.x.age`, then its own restore check (`validate_archive`) | the saved document is still the one converted (`move_saved_settings_changed`) |
| 3 | `swapped` | the 1.x package → `.appointment-rollbacks/<its digest>-<move id>`; this release in its place (staged, verified, then renamed) | an interruption between the two renames resumes; a taken rollback place refuses |
| 4 | `settings_written` | `appointment-settings/project.json` = the committed installation (no team address, 2.0's members), `business-settings.json` = the converted document (its new bootstrap), and, when the website has them, `backup.json` and `monitor.json` without their owner and repository (RD-41, below), a version 2 file keeping its `production_branch`; then every background workflow the website already has in `.github/workflows/` is rewritten from 2.0's template for that branch (`main` for version 1; chunk 04 D6) | the names search finds nothing in any file written (`move_names_in_written_files`) |
| 5 | `migrated` | 2.0's migrations from 038 (1.0.x) or 041 (1.2.0) to the last, in one transaction; then the five removal policies approved (`tools.privacy.approve_all`, with the standing reference; an approval already saved is kept; chunk 04 D7), so the daily removal after the backup works from the first day | every applied migration's checksum is unchanged (`migrate.apply`); each statement within 30 seconds and each lock within 2 seconds (`migrate.apply`'s own limits). From here until step 6 the saved document is still the 1.x one, which 2.0 no longer serves (072, 073): below, "The 1.x website during the move" |
| 6 | `converted` | owner login: the worker's release bound to this release (`configure_worker_release`); maintenance login, one transaction: the stored installation replaced (`operator_replace_installation`), the settings, each provider's row, the message pack, the 1.x installation's one payment account adopted (066): by the website's own account (`*`) when the converted providers share it (a version 2 website with the online route and more than one doctor, chunk 04 A3), else by each provider paid online, and last a booking number for every open 1.x booking (`operator_number_open_bookings`, 069: held, in payment review or confirmed, and still to start; in start order; the number only, nothing sent, no job queued) | a saved document that is neither the converted one nor the one read at step 1 refuses; the replacement refuses unless the stored copy is still the one read at step 1, booking is closed, the identity (installation id, origin, environment) and `resource_calendars` are unchanged; a repeat answers `replaced: false` and the saves replay their first answers (fixed operation ids per move); the saves refuse a public read over its limit (`move_read_too_large`); the numbering runs only on the converted document and numbers nothing twice, and a resumed move whose step 6 had committed records how many 1.x bookings hold a number |
| 7 | `backed_up_2` | this release's own export and restore check, `backup-2.0.age` | – |
| 8 | `reported` | `conversion-report.json` (with `numbered_bookings`), `conversion-report.md` (with how many open bookings step 6 numbered), `names-search.json` | – |

The tool writes no table itself: the stored installation changes only through `operator_replace_installation` (066, the maintenance login), which runs `configure_installation`'s own checks on the new copy and refreshes the public read.

## Refusal codes

| Code | Meaning, and what to do |
| --- | --- |
| `move_not_git_root` | the project folder is not its own Git root (a mirror inside a bigger repository, or no repository): run the move in a fresh clone of the website's own repository ("From a fresh clone" above) |
| `move_workflows_invalid` | the website's backup and monitor files name different branches, or one of them, or a workflow already in `.github/workflows/`, cannot be read: correct them and run again |
| `move_release_not_accepted` | the installed package is not one of the six named releases (or is already 2.0 without a journal) |
| `move_release_files_differ` | the 1.x package's files differ from its own seal: restore it from its release first |
| `move_package_missing` | no package where one must be, and no rollback copy to finish the swap from |
| `move_rollback_exists`, `move_rollback_unsafe` | the rollback place is taken or is a link |
| `move_booking_not_off` | booking is on or asked to be: switch it off on the 1.x company page |
| `move_worker_busy` | the worker is running a turn or holds claimed work: wait and run again |
| `move_installation_missing` | the database has no installation or no saved document |
| `move_team_email_differs` | `BOOKING_TEAM_EMAIL` is not the address the database stores |
| `move_conversion_refused` | the conversion refused: `move-refusal.json` lists every problem in plain words |
| `move_saved_settings_changed` | the saved document changed since step 1: start a new move (new operator folder) |
| `move_conversion_changed` | `conversion.json` is not the file step 1 wrote |
| `move_installation_changed`, `move_identity_changed`, `move_calendars_changed`, `move_installation_invalid` | the stored installation changed since step 1; the conversion would change its identity (installation id, origin, environment) or its `resource_calendars`; or the new copy fails `configure_installation`'s checks |
| `move_names_in_written_files` | a written file names the team: add the value to the table below and move it out first |
| `move_read_too_large` | the converted website's public read would pass 120,000 bytes (the booking page could not load it): shorten its words (reviews, the switches' words, names) in the 1.x settings or after the move, then start a new move |
| `move_settings_missing`, `move_settings_unsafe`, `move_settings_invalid` | `appointment-settings/` or its `project.json` is missing, a file there is a link, `project.json` is not a valid installation (or names another team address than `BOOKING_TEAM_EMAIL`), or its backup or monitor file is not a JSON object. The tool's start reads only `project.json`'s installation; the 1.x `business-settings.json` is never parsed by 2.0's engine (it is read from the database, through the converter) |
| `move_payment_account_missing` | the converted settings keep the online payment route (a version 1 website always does; a version 2 one when `payment_methods` holds `online`), but the 1.x installation has no payment account for step 6 to adopt (066's adoption would refuse `invalid_account` after step 5's migrations; the clinic's rehearsal B, RD-180). Refused at step 1, read only: nothing is written but `move-refusal.json`, which names who would hold the account. Save the 1.x settings without the online route while booking is off (online payment can be added after the move, with its account), or connect the account on 1.x first; then start a new move (new operator folder) |
| `move_backup_failed` | a backup's export or restore check failed. `detail` names the package's own code (2.0.0-rc.2): for example `backup_snapshot_limit` (the counts did not fit their 30 seconds), `backup_dump_failed` or `backup_dump_image_unavailable` (the export), `backup_restore_failed` or `backup_restore_counts_mismatch` (the restore check); `backup_child_failed` when the package stopped before its own code could say (a missing value, a package that does not load), and `backup_answer_invalid` when its answer was not one JSON line. Nothing else from the error (its text, a value) is printed. The budgets are in [hosting-source.md](hosting-source.md), "Format 3: the daily backup and the daily removals" |
| `move_journal_differs` | the journal belongs to another release or is damaged |
| `move_operator_folder_invalid`, `move_operator_folder_inside_project`, `move_source_inside_project` | the folders are wrong |
| `move_file_invalid` | `facts.json`, `names.json` or another JSON file the move reads is missing, a link, too large or not JSON |
| `move_names_invalid` | `names.json` is not a list of patterns of 1–200 characters each |
| `move_step_unknown` | `--stop-after` names no step of the table above |
| `move_write_unverified` | a file read back differently from what was written (drive errors): run again |
| `move_package_refused` | this release failed its own seal (a development build refuses here) |
| `move_failed` | anything else; nothing after the last recorded step has happened |

## The values that name the team (RD-41)

Nothing the move writes into the website's public repository names the team's company, its domain or the room's address. The names search runs over every file the move writes (it refuses on a hit) and over the 1.x inputs (`names-search.json` lists which 1.x files named the team and on which lines, never the text). Where each 1.x value goes:

| 1.x file and member | Names | In 2.0 |
| --- | --- | --- |
| `project.json` `owners.agency_email` | the team's address | the protected hosting value `BOOKING_TEAM_EMAIL` (and the operator store); the database keeps its stored copy. One loader (`configuration.with_team_email`) supplies it before parsing; the installer, `tools/setup.py`, the hosted entry and every installer use it, and every tool that connects compares the whole document with the stored copy |
| `project.json` `owners.client_email`, `sender`, `label`, `origin` | the website itself | stay: they are the website's own facts |
| `backup.json` `owner_email`, `repository`; `monitor.json` `repository` | the account and the repository | step 4 writes both files without them. The repository's name is the repository variable `BOOKING_REPOSITORY` (the workflows already require it); the backup's owner is the installation's own `owners.client_email` (the old file had to equal it); the backup jobs also get `BOOKING_TEAM_EMAIL`, for the loader, as a repository **secret** (GitHub masks secrets in the run logs, which are public on these repositories; a repository variable would print the address there, security review M2). The variable and the secret are set once, in their final form, in chunk 10 |
| anything else the search finds | – | becomes a hosting value or a value only the database holds; record it here before the move is run again |

## Rollback, before booking is back on

Either the 1.x backup (`backup-1.x.age`) restored with the 1.x package's tools into a fresh database and the 1.x package moved back from `.appointment-rollbacks/`, or the database provider's own restore to a moment before the move (RD-35). The tool never restores across the line. After booking is on, there is no rollback.

A backup made before the move (`backup-1.x.age`, or any older backup of the 1.x website) is restored only with the 1.x release's own tools, from that release's folder: this release has no reader for 1.x backups.

## The moved bookings' numbers

1.x bookings had no booking number. Step 6 gives each open one (held, in payment review or confirmed, still to start) a number of the same form as format 3's (eight digits), once: the room finds it (`bookings.find` by number, the search) and shows it; its frozen terms, its language and its receipt number are not touched (a 1.x booking keeps no language and gets no receipt number), and the visitor's own answers (the lookup, the receipt, the emails) never show it. Past, cancelled and expired bookings keep none. Only the maintenance login's numbering may give a 1.x booking its number, and no number ever changes after it is given (migration 069).

## The 1.x website during the move

The live website keeps its 1.x deployment until 2.0 is deployed over it (below, "After the move", item 4), so for those minutes its pages call a database that is moving. 2.0 serves format 3 only: from step 5 (migration 072) every entry a version 1 or 2 document reached refuses, and migration 073 removes the functions only such a document used. `tests/test_move_window.py` runs the 1.x package's own public routes against the database before the move, between step 5 and step 6, and after the move, with booking off (as the move needs it), just switched off (a page that has not yet seen it) and on, for both 1.x shapes (1.0.1-rc.5's one-provider Meet website and 1.2.0-rc.4's clinic), on PostgreSQL 16 and 18. The answers were the same for both shapes:

| 1.x route | Booking off | Just switched off | Booking on: before / between 5 and 6 / after 6 |
| --- | --- | --- | --- |
| booking policy, free times, checkout | 404, unchanged | 404, unchanged | 200 / refused (503; the free times 422) / 200 |
| an old booking's receipt | 404, unchanged | 200, the same receipt | 200, the same receipt |
| the lookup by name and phone | 404, unchanged | 404, unchanged | 200, the same answer |
| an old booking's receipt copy by email | 404, unchanged | 404, unchanged | 200, the copy accepted as before |
| the contact form's policy | 200, unchanged | 200, unchanged | 200, unchanged |
| the contact form: send a message | 200 / 200 / refused (503) | the same | the same |
| the contact form: check its code | 200 / refused (503, the code kept) / – | the same | the same |

Where a cell gives three answers they are before the move / between step 5 and step 6 / after step 6; "unchanged" means the same answer in all three.

What this means for chunk 10:

1. **Booking stays off from step 1 until 2.0 is deployed.** Between step 5 and step 6 a 1.x page with booking on could not offer times or a checkout; after step 6 it would read format 3's answers through 1.x code. The move refuses to start with booking on (`move_booking_not_off`), and booking comes back on only through the room, after the deploy (item 5).
2. **The existing customers lose nothing.** Every old booking's receipt facts read byte-identical before the move, between step 5 and step 6, and after it, and the receipt, the lookup and the receipt copy answer as before in every state.
3. **The contact form pauses.** From step 5 a sent message's code is refused (its code stays, nothing is lost); from step 6 a new message is refused, because a format 3 website takes messages through 2.0's own form. Deploy 2.0 straight after the move to keep this short.
4. **Times.** Step 5 applies every 2.0 migration in one transaction. Measured by the move proofs with their shaped databases to 074, from 1.0.1-rc.5 (038 to 074, 37 migrations, 1,330 statements) and from 1.2.0-rc.4 (041 to 074, 34 migrations, 1,224 statements): 3.7 seconds in all on PostgreSQL 16 for both, 6.4 and 5.5 seconds on PostgreSQL 18; 069 to 074 took 0.7 to 173 milliseconds each (073 the slowest; 074 under 10 milliseconds); the slowest file is 064 (2.9 to 3.0 seconds on 16, 4.8 to 5.4 on 18), whose slowest statement (2.9 to 5.8 seconds) is far inside the 30-second limit, and no lock waited near its 2 seconds. 075 re-makes two functions and reads or writes no row; it landed after these runs, and its time on these databases was not measured. Chunk 04's 076–082 landed later still: the move proofs pass with them on PostgreSQL 16 and 18 (15 December 2026), and their times on these databases were not recorded. A real website's database holds more rows than these. Each run records its own times (`MOVE_WINDOW_RECORD`).

## After the move (chunk 10's runbook)

1. The plug's hosting values; `BOOKING_TEAM_EMAIL` on the host's production environment and as a repository secret of the website's repository (Settings, Secrets and variables, Actions, the Secrets tab; never the Variables tab), set once in its final form.
2. Create the provider login (`--provider-login`) and run `python appointment-system/tools/setup.py register-logins`.
3. The website's payment key moves to `BOOKING_RAZORPAY_PROVIDER_DEFAULT` (version 1), to `BOOKING_RAZORPAY_WEBSITE` where the doctors share the website's account (version 2 with more than one doctor; chunk 04 A3), or to the one doctor's own value; the account itself was adopted at step 6 (G8).
4. The website's top `vercel.json` gains the two `/admin` lines (`/admin` and `/admin/:path*` to `api/index.py`; chunk 04 D2, [hosting-source.md](hosting-source.md)) and the calendar-approval line (`/company/google-repair` to `api/index.py`; RD-177); `tools/install/host.py` reports `admin_forwarding` and `google_repair_forwarding`, and refuses a rule that sends either anywhere else.
5. The worker's deploy, the website's deploy, then open the website in the room once (its `site.state` read rings the worker).
6. Booking on, through the room (`site.booking`).
7. The daily backup and the daily removal after it start only once the website's Google Drive connection is made ([hosting-source.md](hosting-source.md), "Format 3: the daily backup and the daily removals").

The room actions after a move (every part A and part B action, plan section 11) are proven by lane T on shaped copies.

## The proof

`tests/test_move_from_1x.py`: on PostgreSQL 16 and 18, a database made by 1.0.1-rc.5's own tool (the one-provider Meet shape) and one by 1.2.0-rc.4's (the clinic shape), filled through those engines' own functions (upcoming, cancelled and past bookings, a payment review case, a closure, a contact message, a Google resource with its grant, the payment account), with the website's background workflows in `.github/workflows/` (the clinic's on a publishing branch of its own, version 2 files). The move is stopped after every step and resumed from its journal each time; afterwards the format 3 engine offers exactly the same free starts for 60 days, every booking, claim, payment, contact and Google row is unchanged, both backups were restored and checked, the written files pass the names search, the workflows are this release's for the website's branch, the five removal policies are approved, the 1.x account is the provider's own (one provider) or the website's (the clinic, both routes kept), and the plug answers format 3. `tests/test_move_interrupted_migration.py` fails step 5 inside its one transaction, right after 073's text has run: the move stops with no `migrated` in its journal and the database exactly as before step 5 (every migration's checksum, every function, relation, column, grant and trigger, the 1.x document and the kept rows); run again, it resumes at step 5, applies every pending file once and ends with every proof above holding. `tests/test_move_tool.py` covers the refusals and a swap interrupted between its two renames. `tests/test_move_window.py` runs the 1.x website's routes through the move (above) and checks between step 5 and step 6 what 2.0's own logins meet (the plug still names the old format; a visitor's policy and free times are refused). `tests/test_sql_v12_retired.py` checks every entry point's refusal on a database whose saved document is still version 1 or 2, the first format 3 save as the operator's alone, and that the functions 073 removes are gone and named by no other function.
