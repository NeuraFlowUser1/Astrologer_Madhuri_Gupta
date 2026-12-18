"""Builds the shared vectors of G9, the website's switches and reviews (contract docs/format-3-gains.md sections 10 and
15; docs/format-3-site-catalogue.md).

`python -m tests.site_catalogue_cases` (from the release folder, with PYTHONPATH=.:engine) rewrites
`tests/fixtures/format-3-gains/catalogue.json`; `test_site_catalogue` proves the file still matches this builder, and
it and its SQL twin `test_sql_site_catalogue` read the same file:

- `documents`: settings documents with both layers' answer (`valid`) and the field Python names. Each case stores
  only its `members` over a base document (`base`: `hi-en`, `settings_v3_cases.base()`, or `en`, the same website in
  English only); `case_document(case)` rebuilds the whole document for both tests;
- `largest`: the G9 members of the largest document the rules admit (every count, length and the words budget at its
  limit, Hindi and English) over the `hi-en` base, which both layers accept and whose every measure stays under
  131,072 bytes; `largest_words` its words' bytes (the budget exactly). The two documents the budget refuses are built by `over_budget()` (one byte more) and
  `every_limit()` (every item at its own limits, about 248,000 bytes) in both layers' tests, not stored;
- `comparisons`: saved and new documents with the (save action, client feature) pairs both layers' comparison answers
  (room map section 9.3, as `tests/fixtures/plug/sections.json`);
- `merges`: a client's save (saved, sent) and the G9 members of the document both layers' merge would write;
- `public`: documents and the members the public read serves (`public_catalogue_members`).

Invented data only.
"""
import json
from copy import deepcopy
from pathlib import Path

from .settings_v3_cases import base, service

FOLDER = Path(__file__).parent / "fixtures" / "format-3-gains"
FILE = "catalogue.json"
BUDGET = 65536
WEBSITE, MASTER = ["website.save", "website.change"], ["website.save", None]


def switch(key="online-classes", group="booking", on=True, off_text=None, **changes):
    return {"key": key, "group": group, "on": on,
            "label": {"hi": "ऑनलाइन कक्षाएँ", "en": "Online classes"},
            "off_text": off_text, **changes}


PAUSED = {"hi": "इस सप्ताह ऑनलाइन कक्षाएँ बंद हैं।", "en": "Online classes are paused this week."}


def review(identifier="first-visit", shown=True, **changes):
    return {"id": identifier, "name": "Ritu S.", "place": "Example town", "stars": 5, "shown": shown,
            "text": {"hi": "बहुत अच्छी और साफ़ सलाह मिली।", "en": "Clear and kind advice, thank you."}, **changes}


def document(**changes):
    return base() | changes


def english(**changes):
    """A website in English only: every word of its members in English only."""
    words = document(languages=["en"], provider_word={"en": "Advisor"}, offer_word={"en": "Course"})
    for item in words["providers"]:
        item["names"] = {"en": item["names"]["en"]}
        item["payment"]["direct_note"] = {"en": item["payment"]["direct_note"]["en"]}
        item["seller"]["legal_name"] = {"en": item["seller"]["legal_name"]["en"]}
        item["message_language"] = "en"
    for item in words["services"]:
        item["names"] = {"en": item["names"]["en"]}
    for item in words["offers"]:
        item["names"] = {"en": item["names"]["en"]}
    return words | changes


def _doc(name, value, valid, field=None, note=None):
    """A case stored as its members over its base document (see `case_document`)."""
    english_base = value.get("languages") == ["en"]
    plain = english() if english_base else document()
    members = {key: item for key, item in value.items() if key not in plain or plain[key] != item}
    case = {"name": name, "base": "en" if english_base else "hi-en", "members": members, "valid": valid,
            "field": None if valid else field, "note": note}
    if case_document(case) != value:
        raise ValueError("a case must be its base document with members added or replaced: " + name)
    return case


def case_document(case):
    """The whole settings document of a `documents` case."""
    return (english() if case["base"] == "en" else document()) | deepcopy(case["members"])


def documents():
    """Gains sections 10.1 and 10.2, the rules of both layers (`field`: the one Python names)."""
    c, r = "site_catalogue", "reviews"
    every_group = [switch(key="g-" + group, group=group, on=group != "other", off_text=deepcopy(PAUSED))
                   for group in ("booking", "contact", "content", "offers", "other")]
    cases = [
        _doc("without-members", document(), True, note="today's document, unchanged"),
        _doc("one-switch", document(site_catalogue=[switch()]), True),
        _doc("switch-off-with-words", document(site_catalogue=[switch(on=False, off_text=deepcopy(PAUSED))]), True),
        _doc("every-group", document(site_catalogue=every_group), True),
        _doc("one-review-plain", document(reviews=[review(place=None, stars=None)]), True),
        _doc("reviews-hidden-and-shown", document(reviews=[review(), review("second", shown=False, stars=3)]), True),
        _doc("both-members", document(site_catalogue=[switch()], reviews=[review()]), True),
        _doc("english-website", english(site_catalogue=[switch(label={"en": "Online classes"},
                                                                off_text={"en": "Paused"}, on=False)],
                                        reviews=[review(text={"en": "Clear advice."})]), True),
        _doc("key-single-letter", document(site_catalogue=[switch(key="a")]), True),
        _doc("key-forty-characters", document(site_catalogue=[switch(key="k" + "-0" * 19 + "z")]), True),
        _doc("words-at-their-limits", document(site_catalogue=[switch(label={"hi": "ल" * 80, "en": "l" * 80},
                                                                      off_text={"hi": "ब" * 300, "en": "b" * 300})],
                                               reviews=[review(name="न" * 80, place="प" * 80,
                                                               text={"hi": "क" * 600, "en": "a" * 600})]), True),
        _doc("forty-switches", document(site_catalogue=[switch(key="s-" + str(n)) for n in range(40)]), True),
        _doc("sixty-reviews", document(reviews=[review("r-" + str(n)) for n in range(60)]), True),
        _doc("stars-one", document(reviews=[review(stars=1)]), True),
        # site_catalogue
        _doc("catalogue-empty", document(site_catalogue=[]), False, c, "leave the member out for none"),
        _doc("catalogue-not-a-list", document(site_catalogue={"online-classes": True}), False, c),
        _doc("catalogue-null", document(site_catalogue=None), False, c),
        _doc("catalogue-forty-one", document(site_catalogue=[switch(key="s-" + str(n)) for n in range(41)]), False, c),
        _doc("switch-not-an-object", document(site_catalogue=["online-classes"]), False, c),
        _doc("switch-extra-member", document(site_catalogue=[switch(order=1)]), False, c),
        _doc("switch-without-off-text", document(site_catalogue=[{k: v for k, v in switch().items() if k != "off_text"}]),
             False, c),
        _doc("key-upper-case", document(site_catalogue=[switch(key="Online")]), False, c),
        _doc("key-digit-first", document(site_catalogue=[switch(key="1-class")]), False, c),
        _doc("key-underscore", document(site_catalogue=[switch(key="online_classes")]), False, c),
        _doc("key-forty-one", document(site_catalogue=[switch(key="k" * 41)]), False, c),
        _doc("key-empty", document(site_catalogue=[switch(key="")]), False, c),
        _doc("key-number", document(site_catalogue=[switch(key=1)]), False, c),
        _doc("key-repeated", document(site_catalogue=[switch(), switch(group="other")]), False, c),
        _doc("group-unknown", document(site_catalogue=[switch(group="shop")]), False, c),
        _doc("group-number", document(site_catalogue=[switch(group=1)]), False, c),
        _doc("on-text", document(site_catalogue=[switch(on="true")]), False, c),
        _doc("on-null", document(site_catalogue=[switch(on=None)]), False, c),
        _doc("label-one-language", document(site_catalogue=[switch(label={"en": "Online classes"})]), False, c),
        _doc("label-other-language", document(site_catalogue=[switch(label={"hi": "क", "en": "a", "fr": "a"})]), False, c),
        _doc("label-empty", document(site_catalogue=[switch(label={"hi": "क", "en": ""})]), False, c),
        _doc("label-eighty-one", document(site_catalogue=[switch(label={"hi": "क", "en": "a" * 81})]), False, c),
        _doc("label-leading-space", document(site_catalogue=[switch(label={"hi": "क", "en": " Online"})]), False, c),
        _doc("label-text", document(site_catalogue=[switch(label="Online classes")]), False, c),
        _doc("off-text-three-hundred-one", document(site_catalogue=[switch(off_text={"hi": "क", "en": "a" * 301})]),
             False, c),
        _doc("off-text-empty-object", document(site_catalogue=[switch(off_text={})]), False, c),
        _doc("off-text-text", document(site_catalogue=[switch(off_text="Paused")]), False, c),
        # reviews
        _doc("reviews-empty", document(reviews=[]), False, r, "leave the member out for none"),
        _doc("reviews-not-a-list", document(reviews={"first-visit": review()}), False, r),
        _doc("reviews-sixty-one", document(reviews=[review("r-" + str(n)) for n in range(61)]), False, r),
        _doc("review-not-an-object", document(reviews=["Clear advice"]), False, r),
        _doc("review-without-stars", document(reviews=[{k: v for k, v in review().items() if k != "stars"}]), False, r),
        _doc("review-extra-member", document(reviews=[review(date="2026-12-01")]), False, r),
        _doc("review-id-upper-case", document(reviews=[review("First")]), False, r),
        _doc("review-id-eighty-one", document(reviews=[review("r" * 81)]), False, r),
        _doc("review-id-repeated", document(reviews=[review(), review(stars=4)]), False, r),
        _doc("review-id-number", document(reviews=[review(7)]), False, r),
        _doc("name-empty", document(reviews=[review(name="")]), False, r),
        _doc("name-eighty-one", document(reviews=[review(name="n" * 81)]), False, r),
        _doc("name-null", document(reviews=[review(name=None)]), False, r),
        _doc("name-words", document(reviews=[review(name={"en": "Ritu"})]), False, r),
        _doc("place-empty", document(reviews=[review(place="")]), False, r),
        _doc("place-eighty-one", document(reviews=[review(place="p" * 81)]), False, r),
        _doc("text-one-language", document(reviews=[review(text={"hi": "अच्छी सलाह"})]), False, r),
        _doc("text-six-hundred-one", document(reviews=[review(text={"hi": "क", "en": "a" * 601})]), False, r),
        _doc("text-trailing-space", document(reviews=[review(text={"hi": "क", "en": "Good "})]), False, r),
        _doc("stars-zero", document(reviews=[review(stars=0)]), False, r),
        _doc("stars-six", document(reviews=[review(stars=6)]), False, r),
        _doc("stars-text", document(reviews=[review(stars="5")]), False, r),
        _doc("stars-boolean", document(reviews=[review(stars=True)]), False, r),
        _doc("shown-null", document(reviews=[review(shown=None)]), False, r),
        _doc("shown-number", document(reviews=[review(shown=1)]), False, r),
        # every string of the document, these members included
        _doc("label-control-character", document(site_catalogue=[switch(label={"hi": "क", "en": "On\u0007line"})]),
             False, "control_characters", "the document-wide rule runs first"),
        _doc("review-control-character", document(reviews=[review(name="Ri\u0085tu")]), False, "control_characters"),
    ]
    return cases


def _fill(lengths, total):
    """Splits `total` written bytes over texts with the given most bytes each, in order, at least one byte each."""
    left, result = total - len(lengths), []
    for most in lengths:
        extra = min(left, most - 1)
        result.append(1 + extra)
        left -= extra
    if left:
        raise ValueError("the texts cannot hold the total")
    return result


def _words(size, *, hindi):
    """A text of exactly `size` written bytes and at most as many characters as its slot allows: Hindi letters (three
    bytes each) ending in a quotation mark (written as two bytes) or a letter to make up the size; an English text
    with a quotation mark when it fits, so the escapes are counted as both layers count them."""
    if not hindi:
        return ("Q\"" + "e" * (size - 3)) if size >= 4 else "e" * size
    letters, rest = divmod(size, 3)
    return "क" * letters + {0: "", 1: "e", 2: "\""}[rest]


def largest(words=BUDGET):
    """The largest document G9's rules admit: 40 switches and 60 reviews, every key and id at its longest, every
    optional part present, and their words `words` bytes as written, Hindi and English within each text's own limit
    (in characters)."""
    switches = [{"key": "s" + str(n).zfill(2) + "-" + "a" * 36, "group": "content", "on": False,
                 "label": None, "off_text": None} for n in range(40)]
    reviews = [{"id": "r" + str(n).zfill(2) + "-" + "a" * 76, "name": None, "place": None, "stars": 5, "shown": True,
                "text": None} for n in range(60)]
    # The texts in order, with the most written bytes each may take: a Hindi text up to its limit in letters (three
    # bytes each), an English one up to its limit.
    slots = []
    for item in switches:
        slots += [(item, "label", "hi", 80), (item, "label", "en", 80), (item, "off_text", "hi", 300),
                  (item, "off_text", "en", 300)]
    for item in reviews:
        slots += [(item, "name", None, 80), (item, "place", None, 80), (item, "text", "hi", 600), (item, "text", "en", 600)]
    sizes = _fill([3 * most if language == "hi" else most for _, _, language, most in slots], words)
    for (item, member, language, _), size in zip(slots, sizes):
        value = _words(size, hindi=language == "hi")
        if language is None:
            item[member] = value
        else:
            item[member] = (item[member] or {}) | {language: value}
    return document(site_catalogue=switches, reviews=reviews)


def over_budget():
    return largest(BUDGET + 1)


def every_limit():
    """Every item at its own limits (40 switches, 60 reviews, every text at its longest in Hindi and English)."""
    return document(site_catalogue=[switch(key="s" + str(n).zfill(2) + "-" + "a" * 36, label={"hi": "ल" * 80, "en": "l" * 80},
                                           off_text={"hi": "ब" * 300, "en": "b" * 300}, on=False) for n in range(40)],
                    reviews=[review("r" + str(n).zfill(2) + "-" + "a" * 76, name="न" * 80, place="प" * 80,
                                    text={"hi": "क" * 600, "en": "a" * 600}) for n in range(60)])


def _vector(name, old, new, expect):
    return {"name": name, "kind": "settings", "old": old, "new": new, "expect": {"members": expect}}


def comparisons():
    """Room map section 9.3's G9 rows: the (save action, client feature) pairs a change answers in both layers."""
    saved = {"version": 3, "services": [service()],
             "site_catalogue": [switch(), switch("gift-cards", "offers", off_text=deepcopy(PAUSED))],
             "reviews": [review(), review("second", shown=False, stars=4)]}

    def changed(edit):
        new = deepcopy(saved)
        edit(new)
        return _vector(edit.__doc__, saved, new, edit.expect)

    def case(doc, expect):
        def wrap(edit):
            edit.__doc__, edit.expect = doc, expect
            return changed(edit)
        return wrap

    vectors = [
        _vector("nothing changes", saved, deepcopy(saved), []),
        case("a switch turned off", [WEBSITE])(lambda d: d["site_catalogue"][0].update(on=False)),
        case("a review hidden", [WEBSITE])(lambda d: d["reviews"][0].update(shown=False)),
        case("a review shown and a switch turned off", [WEBSITE])(
            lambda d: (d["reviews"][1].update(shown=True), d["site_catalogue"][1].update(on=False))),
        case("a switch's label", [MASTER])(lambda d: d["site_catalogue"][0]["label"].update(en="Classes online")),
        case("a switch's words for off", [MASTER])(lambda d: d["site_catalogue"][1].update(off_text=None)),
        case("a switch's group", [MASTER])(lambda d: d["site_catalogue"][0].update(group="other")),
        case("a switch turned off and its label", [MASTER, WEBSITE])(
            lambda d: d["site_catalogue"][0].update(on=False, label={"hi": "कक्षाएँ", "en": "Classes"})),
        case("a switch added", [MASTER])(lambda d: d["site_catalogue"].append(switch("home-visits"))),
        case("a switch removed", [MASTER])(lambda d: d["site_catalogue"].pop()),
        case("switches reordered", [MASTER])(lambda d: d["site_catalogue"].reverse()),
        case("a switch's key renamed", [MASTER])(lambda d: d["site_catalogue"][0].update(key="classes-online")),
        case("a switch added while another is turned off", [MASTER, WEBSITE])(
            lambda d: (d["site_catalogue"][0].update(on=False), d["site_catalogue"].append(switch("home-visits")))),
        case("a review's text", [MASTER])(lambda d: d["reviews"][0]["text"].update(en="Good advice.")),
        case("a review's name", [MASTER])(lambda d: d["reviews"][0].update(name="R. S.")),
        case("a review's place", [MASTER])(lambda d: d["reviews"][0].update(place=None)),
        case("a review's stars", [MASTER])(lambda d: d["reviews"][0].update(stars=4)),
        case("a review added", [MASTER])(lambda d: d["reviews"].append(review("third"))),
        case("a review removed", [MASTER])(lambda d: d["reviews"].pop(0)),
        case("reviews reordered", [MASTER])(lambda d: d["reviews"].reverse()),
        case("the switches removed", [MASTER])(lambda d: d.pop("site_catalogue")),
        case("the reviews removed", [MASTER])(lambda d: d.pop("reviews")),
        case("a switch's on as a number", [WEBSITE])(lambda d: d["site_catalogue"][0].update(on=1)),
        case("a switch member added", [MASTER])(lambda d: d["site_catalogue"][0].update(order=1)),
        case("switches not a list", [MASTER])(lambda d: d.update(site_catalogue={"online-classes": True})),
        case("switches with a repeated key", [MASTER])(lambda d: d["site_catalogue"].append(switch())),
        case("a switch without a text key", [MASTER])(lambda d: d["site_catalogue"][0].update(key=1)),
        case("reviews with an entry not an object", [MASTER])(lambda d: d["reviews"].append("Good")),
        case("a review turned on and a fee changed", [["fees.save", "fees.change"], WEBSITE])(
            lambda d: (d["reviews"][1].update(shown=True), d["services"][0].update(duration_minutes=60))),
        case("a review's id keeps its place", [MASTER])(lambda d: d["reviews"][0].update(id="first")),
        _vector("the switches added", {"version": 3}, {"version": 3, "site_catalogue": [switch()]}, [MASTER]),
        _vector("the reviews added", {"version": 3}, {"version": 3, "reviews": [review()]}, [MASTER]),
    ]
    return vectors


def merges():
    """A client's `website.save`: what it sends and the G9 members of the document both layers' merge would write
    (taken as sent when sent, else as saved)."""
    saved = {"version": 3, "notice_minutes": 120, "site_catalogue": [switch()], "reviews": [review()]}
    turned = [switch(on=False)]
    return [
        {"name": "shown whole, unchanged", "saved": saved, "sent": deepcopy(saved),
         "members": {"site_catalogue": saved["site_catalogue"], "reviews": saved["reviews"]}},
        {"name": "a switch turned off", "saved": saved, "sent": {"version": 3, "site_catalogue": turned},
         "members": {"site_catalogue": turned, "reviews": saved["reviews"]}},
        {"name": "neither sent", "saved": saved, "sent": {"version": 3, "notice_minutes": 60},
         "members": {"site_catalogue": saved["site_catalogue"], "reviews": saved["reviews"]}},
        {"name": "sent where none is saved", "saved": {"version": 3}, "sent": {"reviews": [review(shown=False)]},
         "members": {"reviews": [review(shown=False)]}},
        {"name": "none saved, none sent", "saved": {"version": 3}, "sent": {"version": 3}, "members": {}},
        {"name": "an odd shape is taken as sent", "saved": saved, "sent": {"reviews": "odd"},
         "members": {"site_catalogue": saved["site_catalogue"], "reviews": "odd"}},
    ]


def public():
    """What the public read serves of G9 (gains section 10.3)."""
    both = dict(site_catalogue=[switch(), switch("gift-cards", "offers", on=False, off_text=deepcopy(PAUSED)),
                                    switch("home-visits", "booking", on=False)],
                    reviews=[review(), review("second", shown=False), review("third", place=None, stars=None)])
    served_reviews = [{k: v for k, v in item.items() if k != "shown"} for item in both["reviews"] if item["shown"]]
    return [
        {"name": "without members", "document": {"version": 3}, "served": {}},
        {"name": "switches and reviews", "document": both,
         "served": {"site_catalogue": {"online-classes": {"on": True, "off_text": None},
                                       "gift-cards": {"on": False, "off_text": PAUSED},
                                       "home-visits": {"on": False, "off_text": None}},
                    "reviews": served_reviews}},
        {"name": "every review hidden", "document": {"reviews": [review(shown=False)]}, "served": {"reviews": []}},
        {"name": "a switch on keeps its words for off to itself",
         "document": {"site_catalogue": [switch(off_text=deepcopy(PAUSED))]},
         "served": {"site_catalogue": {"online-classes": {"on": True, "off_text": None}}}},
    ]


def catalogue():
    return {"contract": "docs/format-3-gains.md section 10 (G9), section 15; docs/format-3-site-catalogue.md",
            "budget": BUDGET, "documents": documents(),
            "largest": {name: item for name, item in largest().items() if name in ("site_catalogue", "reviews")},
            "largest_words": BUDGET,
            "comparisons": comparisons(), "merges": merges(), "public": public()}


def rendered():
    return json.dumps(catalogue(), ensure_ascii=False, indent=1, sort_keys=True) + "\n"


def main():
    FOLDER.mkdir(parents=True, exist_ok=True)
    (FOLDER / FILE).write_text(rendered(), encoding="utf-8")


if __name__ == "__main__":
    main()
