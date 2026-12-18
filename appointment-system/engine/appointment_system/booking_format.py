"""Which bookings are format 3: one rule, so the Meet and the Sheets always agree (chunk 04 B3)."""


def format_3(payload):
    """A booking is format 3 only when its own frozen snapshot says `settings_version` 3: the per-row twin of SQL's
    `service_snapshot->'settings_version'='3'::jsonb` (052, 065). There is no installation arm (RD-69, MR-12): a website
    moved from 1.x keeps treating its pre-move bookings as old, whatever its settings document says now."""
    snapshot = payload.get('service_snapshot') if type(payload) is dict else None
    return type(snapshot) is dict and type(snapshot.get('settings_version')) is int and snapshot['settings_version'] == 3
