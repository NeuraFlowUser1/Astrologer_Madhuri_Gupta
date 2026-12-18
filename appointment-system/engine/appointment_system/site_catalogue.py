"""The website's switches and reviews (G9; contract docs/format-3-gains.md section 10, docs/format-3-site-catalogue.md).

Two optional members of a format 3 document, each absent or a list of one entry or more (leaving a member out is the
one way to say "none"):

- `site_catalogue`: at most 40 switches `{key, group, label, off_text, on}`. `key` is `^[a-z][a-z0-9-]{0,39}$` and
  unique; `group` one of `GROUPS`; `label` the switch's words for the room, `{language: text}` for every document
  language, 1-80 characters; `off_text` what the website shows while the switch is off, the same shape with 1-300
  characters, or null; `on` a boolean.
- `reviews`: at most 60 reviews `{id, name, place, text, stars, shown}`. `id` the settings id pattern, unique;
  `name` 1-80 characters; `place` 1-80 characters or null; `text` `{language: text}` for every document language,
  1-600 characters; `stars` 1-5 or null; `shown` a boolean.

Together, the words people wrote into them (every label, off text, name, place and review text, each language) take
at most `WORDS_BUDGET` bytes as written in the document (UTF-8, with JSON's escapes: `"` and `\\` count two), so the
two members never take more than about 80,000 bytes and the largest document these rules admit stays under the
document's own 131,072 bytes with room for the rest of it (each item's own limit alone would allow about 248,000).

The SQL twin of `validate_members` is 067's `settings_catalogue_valid`; both layers answer the same for every vector
in `tests/fixtures/format-3-gains/catalogue.json`. A client key with `website.see` reads both members whole
(`client_members`), and a client's save takes them as sent (`merge_client`); `plug_features` then allows a
`website.change` key to change only each switch's `on` and each review's `shown` (room map section 9.3).
"""
import json
import re
from collections.abc import Mapping, Sequence
from copy import deepcopy

from .errors import invalid
from .serialization import object_fields, text

MEMBERS = ("site_catalogue", "reviews")
GROUPS = ("booking", "contact", "content", "offers", "other")
KEY = re.compile(r"[a-z][a-z0-9-]{0,39}\Z")
REVIEW_ID = re.compile(r"[a-z0-9][a-z0-9-]{0,79}\Z")
SWITCH_FIELDS = {"key", "group", "label", "off_text", "on"}
REVIEW_FIELDS = {"id", "name", "place", "text", "stars", "shown"}
MOST_SWITCHES, MOST_REVIEWS = 40, 60
LABEL, OFF_TEXT, NAME, PLACE, TEXT = 80, 300, 80, 80, 600
WORDS_BUDGET = 65536
# Each list's entries are matched by this member, and this member is the one a `website.change` key may change.
ENTRIES = {"site_catalogue": ("key", "on"), "reviews": ("id", "shown")}
# The client screen that draws both members (room map section 9.3).
SCREEN = "website.see"


def written(value: str) -> int:
    """A text's bytes as written in the document: its JSON string's UTF-8 bytes without the two quote marks (067's
    `octet_length(value::text)-2` of the jsonb string)."""
    return len(json.dumps(value, ensure_ascii=False).encode("utf-8")) - 2


def _list(value, most, field):
    if type(value) is not list or not 1 <= len(value) <= most:
        raise invalid(field)
    return value


def _words(value, languages, maximum, field):
    """`{language: text}` for exactly the document's languages; answers its texts' bytes as written."""
    object_fields(value, languages, field=field)
    return sum(written(text(value[language], 1, maximum, field=field)) for language in languages)


def _switches(value, languages):
    keys, used = set(), 0
    for switch in _list(value, MOST_SWITCHES, "site_catalogue"):
        object_fields(switch, SWITCH_FIELDS, field="site_catalogue")
        key = switch["key"]
        if type(key) is not str or not KEY.fullmatch(key) or key in keys:
            raise invalid("site_catalogue")
        keys.add(key)
        if type(switch["group"]) is not str or switch["group"] not in GROUPS or type(switch["on"]) is not bool:
            raise invalid("site_catalogue")
        used += _words(switch["label"], languages, LABEL, "site_catalogue")
        if switch["off_text"] is not None:
            used += _words(switch["off_text"], languages, OFF_TEXT, "site_catalogue")
    return used


def _reviews(value, languages):
    ids, used = set(), 0
    for review in _list(value, MOST_REVIEWS, "reviews"):
        object_fields(review, REVIEW_FIELDS, field="reviews")
        identifier = review["id"]
        if type(identifier) is not str or not REVIEW_ID.fullmatch(identifier) or identifier in ids:
            raise invalid("reviews")
        ids.add(identifier)
        stars = review["stars"]
        if (stars is not None and (type(stars) is not int or not 1 <= stars <= 5)) or type(review["shown"]) is not bool:
            raise invalid("reviews")
        used += written(text(review["name"], 1, NAME, field="reviews"))
        if review["place"] is not None:
            used += written(text(review["place"], 1, PLACE, field="reviews"))
        used += _words(review["text"], languages, TEXT, "reviews")
    return used


def validate_members(document: Mapping, languages: Sequence[str]) -> None:
    """Raises the error `settings.py`'s member checks raise when the document's G9 members break the rules: the
    member's own name for its shape, `catalogue_size` when their words together pass `WORDS_BUDGET`."""
    used = 0
    if "site_catalogue" in document:
        used += _switches(document["site_catalogue"], list(languages))
    if "reviews" in document:
        used += _reviews(document["reviews"], list(languages))
    if used > WORDS_BUDGET:
        raise invalid("catalogue_size")


def client_members(document: Mapping) -> dict:
    """The G9 members a client key with `website.see` reads: both whole (the website's own words), when present."""
    return {name: deepcopy(document[name]) for name in MEMBERS if name in document}


def merge_client(saved: Mapping, sent: Mapping) -> dict:
    """The G9 members of the document a client's save would write: each as sent when the client sent it (it was shown
    whole), else as saved. `plug_features` then decides which of the changes the key may make."""
    return {name: deepcopy(sent[name] if name in sent else saved[name]) for name in MEMBERS
            if name in sent or name in saved}
