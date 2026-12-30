# Explore the site

Automation > Source > Test-case file > **Explore the site** (desktop only).
Give it a site and, if it needs one, a test account. It reads the pages, the AI
writes test cases, and you choose which to keep.

| File | Job |
|---|---|
| `site_explorer.py` | the crawl, the AI question, the checks on its answer, saving |
| `site_explorer_ui.py` | the dialog |

## What it does on the site

- Signs in with the test account, then only opens links with a plain page load. It never clicks, types or sends a form.
- Stays on the same site. At most 50 pages and 10 minutes, and two pages of a kind (`/p/1`, `/p/2`).
- Skips links that sign out, delete, cancel, approve or download, in the seven UI languages, by their text and address. A site where an innocent-looking link changes data can still be changed, so use a test account.
- Sign-in with a two-factor code isn't supported yet.

## What the AI gets

Page addresses, titles, headings, and the names of links, fields and buttons. Never field values, tables, page text or
screenshots. Emails, long numbers, tokens and the test user's name are masked. A name shown as a heading or a link is sent.

## What is kept of its answer

A case is dropped when it opens a page or uses a control that wasn't seen, or repeats one from the selected file or the
same run. Without "Also write cases that fill in and send forms", a case may only open pages and click links. When an
expected text wasn't seen on the site, the case is marked and not ticked.

## Saving

- **File**: a new CSV in the project folder (Downloads when none is set), selected as the Automation source.
- **Tracker**: under one story you pick, through `backend_setup.generation_ops`. Titles that are already there are skipped.
