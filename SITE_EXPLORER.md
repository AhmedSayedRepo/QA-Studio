# Explore the site

Automation > Source > **Explore the site**, under every source (desktop only).
Give it a site and, if it needs one, a test account. It reads the pages, the AI
writes test cases, and you choose which to keep. With a user story or a BRD the
cases check its business rules.

| File | Job |
|---|---|
| `site_explorer.py` | the crawl, the AI question, the checks on its answer, saving |
| `business_rules.py` | reading stories and documents, and finding their rules |
| `site_explorer_ui.py` | the dialog |
| `claude_writer.py` | the AI questions, answered by Claude's desktop app instead |

## What it does on the site

- Signs in with the test account, then only opens links with a plain page load. It never clicks, types or sends a form.
- Stays on the same site. At most 50 pages and 10 minutes, and two pages of a kind (`/p/1`, `/p/2`).
- Skips links that sign out, delete, cancel, approve or download, in the seven UI languages, by their text and address. A site where an innocent-looking link changes data can still be changed, so use a test account.
- When the site asks for a code after the password, it types the one of the authenticator app, from "Authenticator secret" (or `OTP_SECRET` in the project's `.env`). See below.

## The verification code (`sign_in_code.py`)

- One page script finds the code field: one field, one box per digit, or a field beside the password. Explore, inspection, replay and the generated Selenium, Playwright and Cypress projects share it.
- The secret is the text under the QR code (or the whole `otpauth://` link), never the 6 digits. Codes are the usual kind: 6 digits, 30 seconds, SHA-1.
- A refused code is tried once more with the next one, up to 30 seconds later: many sites take each code only once. After two it stops and says so.
- What the page says decides where the code comes from. Sent by email: the test mailbox. Sent by SMS: the fixed code. Nothing said: the authenticator secret, else the mailbox, else the fixed code. When that one isn't filled in, the run stops and says which.
- **Email** (`sign_in_mail.py`): the inbox is read over IMAP with the address and its password (an app password where the service has them), and never changed. Only mail that arrives after the sign-in starts counts, for up to a minute. Other folders, such as spam, aren't read. "Test the mailbox" says at once whether it opens.
- **SMS**: real messages aren't read. The test environment needs a fixed code for the test account.
- The mailbox and the codes are kept with the other saved settings (encrypted). They go to the project's git-ignored `.env` (`CODE_MAIL_USER`, `CODE_MAIL_PASS`, `CODE_MAIL_HOST`, `CODE_SMS`) only with "save to .env". Remote runs from the phone don't have them.
- Not handled: a page that first asks to choose a method, a code page in an iframe, security keys, CAPTCHA, and a test case whose own step says to type the code from an email.
- A test case with its own `{{OTP}}` step types the code itself: the automatic sign-in stays out of it.
- The secret and the mailbox are never sent to the AI.

## Business rules

- **Stories**: the ones picked in the Source step (`app._auto_selected`), from any tracker. Title, description and acceptance criteria are read. Nothing in the tracker changes.
- **Documents**: `.docx`, `.pdf`, `.txt` and `.md`, up to 25 MB. Not read: the old `.doc`, a scanned PDF (it has no text), a file with a password. `pypdf` is installed on the first PDF when it's missing.
- The AI lists the rules that can be checked on the pages and the words to look for. Pages whose links match those words are opened first.
- Each case says which rule it checks (also in the file, column "Business Rule"). The AI is asked for at least one case per rule, and once more about rules it left out or covered only in part. Rules still without a complete case are listed under the cases with the reason: the option for buttons and forms was off, nothing on the pages is about it, its case used something that wasn't seen, its case leaves out a text that the rule quotes, its case never checks that a message is gone although the rule says so, or the AI's own reason.
- A rule counts as covered when its cases speak of every message or text that it quotes. When the rule says in plain English or Arabic that one of them is replaced, hidden or not shown, a case must also check that it is gone. How they check it is for you to judge: each case shows its rule.
- **Exploring again**: rules that the selected file already covers stay covered and aren't asked for again. The AI may also name the case that covers a rule; for a case in the file that is checked, for one in the tracker (only its title is known) it is shown as what the AI says.
- When another file is selected afterwards, a result that isn't saved yet stays, and says which file it was compared with.
- Titles are written in the output language that is picked in Setup at that moment. Steps are always in English.
- At most 60 rules and 120,000 characters. The dialog says when text was cut.
- **Missing steps** aren't handled here: when Generate can't do a step on the live page, `step_review.py` suggests the steps that come first and you choose. What you choose is used for the scripts, never written to the tracker.

## With Claude instead of an AI key

When Settings > Claude says so, the questions go to Claude's desktop app, on the user's Claude plan (see MCP_SERVER.md).
Settings > Connect to Claude is needed once. The dialog gives a message to send there ("Open Claude" fills it in through
`claude://claude.ai/new?q=`); Claude then calls `explore_question` and `explore_answer` (`mcp_server.py`) until it is done.

- The questions, the masking, the checks and the saving are the same code. Claude never gets the test account and can't choose the site.
- About one question per 8 pages, one per 24,000 characters of documents, and up to two more for rules that are left.
- Question and answer pass through two files next to the account's saved settings, in plain text, and are emptied once used. If
  QA Studio is closed in the middle, the last question stays there until the next exploration with Claude.
- MCP sampling would do this without the message, but it is deprecated since 2026-07-28.

## What the AI gets

The text of the stories and documents, without emails, tokens and the test account. Pictures are never sent. Of the site:
page addresses, titles, headings, and the names of links, fields and buttons. Never field values, tables, page text or
screenshots. Emails, long numbers, tokens and the test user's name are masked. A name shown as a heading or a link is sent.

## What is kept of its answer

A case is dropped when it opens a page or uses a control that wasn't seen, or repeats one from the selected file or the
same run or in the picked stories. Two cases with the same steps are kept when they expect something else. Without "Also write cases that press buttons and send forms", a case may only open pages and click links. When an
expected text wasn't seen on the site and isn't quoted in the rule, the case is marked and not ticked.

A step that only looks ("Check that "Saved" is not visible", "Observe the page") doesn't cost the case: what it checks
becomes an expected result. A dropped case names the page, control or step that didn't fit, and the AI is told the same
when it is asked again. "Without signing in" makes a case run signed out.

In the run's reports, cases from a file go by the file's name, or by the name of the BRD they were written from (column
"Rule Source").

## Saving

- **File**: a new CSV in the project folder (Downloads when none is set), selected as the Automation source. When the selected
  file already covers rules of the same document, the new cases are added to it: the others keep their place and id, and a
  case that only half checked its rule is replaced by the complete one.
- **Tracker**: under one story you pick, through `backend_setup.generation_ops`. Titles that are already there are skipped.
