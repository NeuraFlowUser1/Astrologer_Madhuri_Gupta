# The plug's operator tool

`tools/plug.py` looks after one website's plug from the team's own computer: it shuts and reopens the plug, shows its state, switches booking off or on in an emergency, and sets the plug's limits. People, their keys and their passwords live only in the room, so the tool adds and removes nobody. The contract it follows is `docs/room-plug.md` (§5, §22, §23 and §24). The release folder is the folder that holds this `docs` folder.

## Before you start

- Open a terminal in the website's release folder.
- The tool uses the website's database owner login. Put its address in `BOOKING_MIGRATION_DATABASE_URL`, or leave that empty and type the address at the hidden prompt. The address is never an argument and is never printed.
- For `booking-off` and `booking-on`, also set `BOOKING_WAKE_KEY` (the website's worker key) so the public pages change within about a minute. Without it the change still happens; the worker's next tick publishes it.

Every step prints one line of JSON: the website's project id, the step, a `code` and counts or public key thumbprints. A failed step prints `{"status":"failed","code":…}` and exits with 1. Nothing printed names a person or an address.

## The steps

| Step | Command | What it does |
| --- | --- | --- |
| Shut | `python -m tools.plug shut [--reason "…"]` (1–500 characters; a standard reason when left out) | Shuts the plug: every lease ends, every request is refused, and every room session begun before now is refused for good (everyone signs in again after `reopen`). It also makes a change of the room's signing keys due: `reopen` waits for it. Use it if the room may be broken into. |
| Shut every website | `<operator store> \| python -m tools.plug shut --all [--reason "…"]` | The same for every website whose database address arrives on the pipe, one per line (never typed). Each website gets its own line; one that fails does not stop the others. |
| Reopen | `python -m tools.plug reopen [--reason "…"]` (1–500 characters; a standard reason when left out) | Reopens a shut plug. After a shut it is refused (`plug_rotation_required`) until the website has reported room keys sharing none with the ones it held at the shut (see "The room may be broken into"). After a restore, check the room and `status` first. |
| State | `python -m tools.plug status` | Shut or open, by whom and when; the restore time and the session cutoff (`sessions_after`); the limits; leases alive; the last 20 requests' actions and outcomes. `identities` says whether the website's two plug identities exist and are on. `rotation` is `not_needed`, `required` or `recorded`; `room_keys_at_shut` and `room_keys_seen` are the room-key thumbprints the website held at the shut and reports now (they are public). |
| Booking off | `python -m tools.plug booking-off --reason "…"` (5–300 characters) | The emergency switch: turns booking off through the engine's own switch, recorded as the operator's, then rings the worker. Repeat a lost attempt with `--operation <the id it printed>`. |
| Booking on | `python -m tools.plug booking-on [--reason "…"]` | Turns booking back on the same way. |
| Limits | `python -m tools.plug limits --reads <n> --writes <n> --hourly <n>` | Requests a minute and an hour: reads 1–6,000 (default 120), writes 1–600 (default 12), all requests an hour 1–100,000 (default 600). Each limit holds for the website; client people together use at most three quarters of it, one client person at most half. |

## When things go wrong

- **The room may be broken into:**
  1. `shut --all` at once. Every room session begun before this moment is refused from now on.
  2. Make a new room signing key. On every website, replace `BOOKING_PLUG_KEYS` with the new key only (remove the old one now, not a day later) and redeploy.
  3. Have the repaired room send one request to each website (it is refused while the plug is shut, but the website notes its new keys).
  4. On each website, `status` must show `rotation: recorded` and `room_keys_seen` must be only the new key.
  5. Check the room's keys and their passwords, then `reopen` each website. Everyone signs in again.
- **After a restore:** the plug is shut by the restore, and every room session begun before it is refused. Check `status` (the limits the backup brought back), then `reopen`. No key rotation is needed after a restore alone.
- **Codes:** `plug_request_invalid` (a value the website refused), `plug_state_changed` (the switch changed since; run the step again), `plug_login_refused` (not the owner login), `plug_not_installed` (this website has no plug yet), `plug_connection_unavailable`, `plug_rotation_required` (replace the room's keys first), `plug_reason_invalid`, `plug_reason_required`, `plug_operation_invalid`, `plug_limits_invalid`, `plug_addresses_from_pipe_required`, `plug_addresses_invalid`, `plug_all_only_for_shut`.

## Reading the records

Some facts are kept for the team and never shown in the room or sent to anyone (RD-49). When the owner asks, read them with the website's database owner login (the address as in "Before you start", typed at `psql`'s hidden prompt or taken from `BOOKING_MIGRATION_DATABASE_URL`, never put on the command line). Read only; never change these rows.

- **Who asked for a cancellation** (071, decision J3). The master's cancel may record it; nothing else does:

  ```sql
  SELECT a.created_at, a.action, a.asked_by, a.change_policy_mode
  FROM appointment_system.staff_appointment_actions a
  JOIN appointment_system.bookings b ON b.id = a.booking_id
  WHERE b.booking_number = '12345678'
  ORDER BY a.revision;
  ```

  `asked_by` is `visitor`, `client`, `provider` or `support`, or empty when the master left it out (always empty for a cancel made by a client key, and for every other action).
- **Which change rule a booking follows** (071, decision J4). Its own: the rule of the saved document it was booked under, never the website's current one:

  ```sql
  SELECT b.policy_version, appointment_system.appointment_change_mode(p.specification) AS change_rule
  FROM appointment_system.bookings b
  JOIN appointment_system.booking_policies p ON p.version = b.policy_version
  WHERE b.booking_number = '12345678';
  ```

  `legacy_notice` keeps a client's late-change limits (one move inside the last 12 hours, the original-time review, the 14-day deadline); `staff_discretion` has none. The master's moves are free of them either way (RD-60). A booking moved from 1.x follows its 1.x document (version 1: always `legacy_notice`). No row means the booking's saved document is missing: every staff action on it answers `appointment_unavailable`.
