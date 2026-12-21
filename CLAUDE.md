# Notes for Claude

## The website page must stay in step with the code

`docs/website.md` is the Local Agent page on issiahbanda.com (issiahbanda.com/projects/local-agent). The site
pulls it from `main` about every 10 minutes, so whatever is merged is live.

Whenever a change adds, removes, or changes a user-facing feature (a plugin, a setup feature, a permission rule,
a platform, a requirement, the install steps), update in the same PR:

1. `README.md`, the full documentation.
2. `docs/website.md`, the shorter public page: its `facts:` strip, the feature list, safety rules, and install.
3. The screenshots, if the UI changed or the feature deserves one: add or edit a scene in
   `docs/website/screenshots.py`, run it, and list the image under `images:` in `docs/website.md`
   (`file | caption | alt text`).

`tests/test_website.py` checks that the page parses, that every image exists, and that the "N features" fact
matches `agent/setup.py`.

Style for the page: plain, friendly sentences for people who aren't developers; no claims the code doesn't back.
