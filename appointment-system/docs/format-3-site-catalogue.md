# Format 3: the website's switches and reviews (G9)

Written 3 December 2026 with migration `067_format_3_site_catalogue.sql` (chunk 02, gain G9). The contract that names this gain is `format-3-gains.md` section 10; this file is its detail. Paths are inside this release folder.

## 1. What they are

Two optional members of a format 3 settings document:

- **`site_catalogue`**: the website's own switches, for the parts of a website the booking engine does not know about (a gift-card page, home visits, a newsletter box). The website's code reads each switch's `on` from the public read and shows or hides that part; while it is off, it can show the switch's words for "off".
- **`reviews`**: the reviews the website shows, each shown or hidden.

A document without them is exactly today's document: every save, check, read and answer is byte-identical. Leaving a member out is the one way to say "none" (an empty list is refused).

## 2. The rules (both layers)

`site_catalogue`: a list of **1 to 40** switches, each with exactly these members:

| Member | Rule |
| --- | --- |
| `key` | `^[a-z][a-z0-9-]{0,39}$`, unique in the list |
| `group` | one of `booking`, `contact`, `content`, `offers`, `other` (the room groups the switches by it) |
| `label` | `{language: text}` for exactly the document's languages; each text 1–80 characters, no space at either end |
| `off_text` | the same shape with 1–300 characters, or `null` |
| `on` | `true` or `false` |

`reviews`: a list of **1 to 60** reviews, each with exactly these members:

| Member | Rule |
| --- | --- |
| `id` | the settings id pattern `^[a-z0-9][a-z0-9-]{0,79}$`, unique in the list |
| `name` | text, 1–80 characters |
| `place` | text, 1–80 characters, or `null` |
| `text` | `{language: text}` for exactly the document's languages; each text 1–600 characters |
| `stars` | an integer 1–5, or `null` |
| `shown` | `true` or `false` |

Every string also follows the document-wide rule against control characters.

**The words budget.** Together, the words people wrote into both members (every `label`, `off_text`, `name`, `place` and review `text`, in every language) take at most **65,536 bytes as written in the document**: each text counts the UTF-8 bytes of its JSON string without the quote marks (a Hindi letter three, `"` and `\` two each). The limits of each item alone would allow about 248,000 bytes (60 reviews of 600 Hindi and 600 English characters are already 182,000), far past the document's own limit of 131,072 bytes. With the budget the two members take at most about 80,500 bytes, so about 50,500 bytes stay for the rest of the document, and the largest document these rules admit (`tests/fixtures/format-3-gains/catalogue.json`, `largest`) is 82,745 bytes in Python's measure and 84,489 in the database's (which writes a space after each `:` and `,`).

Where each layer enforces it:

| | Python | SQL |
| --- | --- | --- |
| The rules | `site_catalogue.validate_members` (called by `settings.BusinessSettings.parse` for every format 3 document) | `settings_catalogue_valid` (the hook, called by `validate_business_v3`) |
| A refusal | `invalid_input` naming `site_catalogue` or `reviews` (the shape), `catalogue_size` (the budget), `control_characters` | the settings save's own `invalid business settings` |

## 3. The public read

The public read carries, through the hook `public_catalogue_members`, only the members the document has. The booking policy's `read` (ruling W-R1) leaves both out since migration 069 (ruling T-R): it is the read without `site_catalogue` and `reviews`, with the whole read's `revision`, so only server-drawn pages, which hold the whole read, show the switches and the reviews; the browser refuses a policy answer that carries either (`invalid_response`).

```json
{
  "site_catalogue": {"gift-cards": {"on": false, "off_text": {"hi": "...", "en": "Gift cards are paused this week."}},
                     "online-classes": {"on": true, "off_text": null}},
  "reviews": [{"id": "first-visit", "name": "Ritu S.", "place": "Example town", "stars": 5,
               "text": {"hi": "...", "en": "Clear and kind advice, thank you."}}]
}
```

- `site_catalogue` is keyed by `key`; `off_text` is served only while the switch is off (`null` while it is on). Labels and groups are the room's words and are not served.
- `reviews` lists the shown reviews in their saved order, without `shown`; an empty list when every review is hidden.
- The read's revision follows every change, so a switch turned off reaches the website's pages like any other change (today's cache, `refresh_public_read`).
- The whole read is kept under **120,000 bytes** as served (compact JSON, its `revision` included) for the largest read the saved document and the people's rows allow under any readiness: every save of the document or of a person's row is refused above it (`read_too_large`, 422; 069's `public_read_size_guard`; [format-3-booking.md](format-3-booking.md)). Python refuses earlier only a document whose read is certainly too large (`read_budget.py`); the exact rule is the database's alone.

## 4. Who may change what (room map section 9.3, RD-57)

Both members are saved with `website.save`.

| Change | Who |
| --- | --- |
| a switch's `on`, a review's `shown` | a client key with `website.change`, or the master |
| entries added, removed or reordered; a key or id renamed; a switch's `label`, `off_text` or `group`; a review's `name`, `place`, `text` or `stars`; anything else in them | the master only |

A key with `website.see` reads both members whole (they are the website's own words). Each save changes only its own members, so a `fees.save` that also changes a switch is refused (`not_allowed`), even for the master.

How the plug decides it, in both layers:

| Step | Python | SQL (`plug_open`) |
| --- | --- | --- |
| What a client reads | `owner_operations.settings_projection` through `site_catalogue.client_members` (the `website.see` screen) | `plug_settings_projection` |
| The document a client's save would write: both members taken as sent when sent, else kept as saved | `owner_operations.merge_settings` through `site_catalogue.merge_client` | `plug_settings_merge` |
| The comparison: entries matched by `key` (switches) or `id` (reviews) | `plug_features.settings_changes` (`_entries`) | `plug_settings_sections` (with `plug_entry_keys`) |

## 5. Tests and vectors

- `tests/site_catalogue_cases.py` builds `tests/fixtures/format-3-gains/catalogue.json`: `documents` (68 settings documents, stored as their members over a base document), `largest` (the largest document's two members), `comparisons`, `merges` and `public`. The two documents the budget refuses (one byte over; every item at its own limits) are built by the same module in both tests.
- `tests/test_site_catalogue.py` (Python) and `tests/test_sql_site_catalogue.py` (the database: the vectors, the real settings save and public read with its revision, `plug_open` with the Python checks bypassed, and the client identity's read) answer every vector the same.

## 6. What 067 changes

| Function | Change | Source |
| --- | --- | --- |
| `settings_catalogue_valid(jsonb)` | final form of the hook (section 2) | 065 (the hook) |
| `public_catalogue_members(jsonb)` | final form of the hook (section 3) | 065 (the hook) |
| `plug_settings_sections(jsonb,jsonb)` | compares the two members entry by entry (section 4) | 062 |
| `plug_settings_projection(jsonb)`, `plug_settings_merge(jsonb,jsonb,boolean)` | carry the two members | 063 |
| `plug_entry_keys(jsonb,text)` | new: a list's entry keys in order, or null | – |

No table changes. A document without the two members answers as before everywhere, so 067 changes no saved document and no public read.
