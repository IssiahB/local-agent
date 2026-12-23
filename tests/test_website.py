"""docs/website.md is the project page on issiahbanda.com. Keep it parseable and in step with the code."""
import re
from pathlib import Path

DOC = Path(__file__).resolve().parent.parent / "docs" / "website.md"


def front_matter():
    text = DOC.read_text(encoding="utf-8")
    assert text.startswith("---\n"), "website.md must start with its front matter"
    head, _, body = text[4:].partition("\n---\n")
    assert body.strip(), "website.md has no body after its front matter"
    lists, key = {}, None
    for line in head.splitlines():
        if not line.strip() or line.startswith("#"):
            continue
        if m := re.match(r"^(\w+):\s*$", line):
            key = m.group(1)
            lists[key] = []
        else:
            assert key and line.startswith("  - "), f"unexpected front matter line: {line!r}"
            lists[key].append([p.strip() for p in line[4:].split("|")])
    return lists


def test_facts():
    facts = front_matter()["facts"]
    assert 1 <= len(facts) <= 6
    assert all(len(f) == 2 and all(f) for f in facts)


def test_images_exist_and_have_text():
    images = front_matter()["images"]
    assert images
    for path, caption, alt in images:
        assert (DOC.parent / path).is_file(), f"missing image {path}"
        assert caption and alt


def test_feature_count_matches_setup():
    from agent import setup
    optional = [f for f in setup.FEATURES if f.name != "menu"]   # the menu entry isn't a feature people pick
    counts = [int(m.group(1)) for h, _ in front_matter()["facts"] if (m := re.match(r"(\d+) features", h))]
    assert counts == [len(optional)], "update the 'N features' fact in docs/website.md"
