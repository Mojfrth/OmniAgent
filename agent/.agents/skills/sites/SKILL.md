---
name: sites
description: Create, update, list and share private web pages (HTML sites) for the person. Use when they ask for a page, report, dashboard, chart, comparison or anything easier to look at than read in chat, or ask what pages already exist.
---

# Private sites

You can create web pages for the person in the agent workspace. Every folder in `sites/` is intended to be served at a private URL that only their devices can open. Use this for tables, charts, comparisons, reports, and small interactive tools.

## See what already exists

Run this from the agent workspace:

```sh
python3 .agents/skills/sites/list_sites.py
```

Check for an existing fitting site first and update it rather than creating a duplicate.

## Create or update a site

1. Pick a short folder name: lowercase words joined by hyphens, like `laptop-comparison`.
2. Write `sites/<name>/index.html`. Additional CSS, JavaScript, images, and data can go beside it.
3. Include `<title>`, `<meta name="description" content="one line about the page">`, and `<meta name="viewport" content="width=device-width, initial-scale=1">`.
4. Make the page readable on a phone.
5. Keep it self-contained when practical; inline CSS and JavaScript are preferred, though CDN libraries are acceptable.
6. Updating a site keeps its folder and URL stable.

## Share it

Run `python3 .agents/skills/sites/list_sites.py` to get the site's URL. Include that URL in the final response and briefly describe the page.

## Rules

- Never put passwords, API keys, or tokens in a page.
- Do not delete a site unless the person asks.
- Site folders are private instance data and are excluded from Git.
