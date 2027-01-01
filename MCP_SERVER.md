# QA Studio in Claude (MCP)

Settings > Connect to Claude builds `qa-studio.mcpb` and opens it. Claude's
desktop app shows what it can do and asks before installing. "Copy settings"
gives the `mcpServers` entry for other MCP apps.

On some PCs Windows has no app for `.mcpb`. Then the file isn't opened, and the
dialog (`claude_link_ui.py`) gives the steps by hand: Settings > Desktop app >
Extensions > Manage > Advanced settings > Install Extension…

| Tool | Gives |
| --- | --- |
| `list_projects` | The tracker's projects and the one used last |
| `list_stories` | The stories of the running sprint, or of a named one |
| `get_run` | Totals and failed tests of the last run in the open project folder |
| `explain_failure` | Steps, error, page outline, likely cause and next step of one failure |
| `explore_question` | The question that QA Studio has for an AI, with its pictures |
| `explore_answer` | Takes Claude's answer to it |
| `run_tests` | Runs the open project's tests with hidden browsers, after the user allows it |
| `generate_cases` | Has test cases written for up to 5 stories, after the user allows it. A draft: nothing is saved |
| `save_cases` | Saves chosen or changed cases in the tracker, after the user checks them. Asked every time |
| `create_bug` | Opens the filled-in bug draft of one failed test. Only the button there files it |
| `check_work` | How the last four go, and their result |
| `stop_work` | Stops the run or the writing, or takes back a question not answered yet |

- `mcp_server.py` speaks MCP over stdin/stdout without an SDK: versions
  2024-11-05, 2025-06-18 and 2025-11-25 (handshake) and 2026-07-28 (without).
- It works as the account signed in to QA Studio, with its permissions
  (`nav.run`, `nav.automation`). Signed out means no answers. It only reads the
  saved session: refreshing the token there would sign the open app out. It does
  not ask for Windows Hello.
- Every answer is checked for the saved keys and passwords. Failures pass through
  the same filter as the AI step (`ai_triage.clean`): no typed values, no quoted
  page text, no screenshots, no folder names.
- No tool takes a file path or a site address. `explore_answer` starts
  nothing: the answer goes to the open QA Studio window, which checks it and goes on
  with what the person started there.
- Claude's app cancels a tool call after about 60 seconds, so `explore_question`
  waits 25 and then says "working". After 10 minutes without a question it says
  "later", so that Claude doesn't go on asking on the user's plan.
- Claude's app keeps the server running while QA Studio is updated. The server sees at
  the next message that its files changed and loads them again. Only for new tools, or
  after an update from a version before this one, quit and open Claude's app.
- The extension holds only the path of this copy of QA Studio. If the folder
  moves, connect again.

## Work started from a chat

`run_tests`, `generate_cases`, `save_cases` and `create_bug` do nothing themselves. The server leaves
the request in a file next to the saved settings (`claude_chat.py`), and the open QA Studio window
(`claude_chat_ui.py`) asks the user. Claude's own permission can be set to "always", so it doesn't count.

- QA Studio must be open and signed in. A request that isn't taken within 8 seconds is withdrawn.
- One piece of work at a time, and none while the user runs something in the app.
- Runs and writing show on the Automation screen, with its Stop button. `check_work` waits up to 25
  seconds for each answer and after 10 minutes tells Claude to stop asking.
- With "AI questions: Claude" the questions for `generate_cases` come to the same chat.
- The draft stays in the window's memory until another one or until QA Studio closes.
- `save_cases` uses the test plan picked in the question, and skips titles the story already has.
- The phone link has none of these.

## Claude instead of an API key

Settings > Claude > AI questions: "API key" or "Claude" (`creds["ai_source"]`, per account; the key
stays the default). With Claude, every question that QA Studio has for an AI goes to Claude's desktop
app, on the user's plan: Run, Automation, Explore the site, Sprint plan, Performance (explaining the result), translations.
No key is needed, also not for Connect in Setup. All of them go through `engine.ai_complete`, which
asks `claude_run.Route`; the files between the two apps are `claude_writer.py`.

- The message to send in Claude shows over the open screen when a question waits and nobody reads it
  (Explore shows it in its own dialog). It comes back when a question was read but not answered for
  4 minutes (the plan's limit, a closed chat). The work waits, and goes on from there.
- A run is one talk, from its start to its end. A question outside a run opens a talk that ends
  30 seconds after the last one. There "Go on without an answer" does what a failed AI call does, for
  example the Sprint plan's own estimate. A run has its Stop button.
- Questions of the same kind go together, up to 5 in one trip, with the shared instructions sent
  once. A live inspection asks about all its cases before the browser opens.
- The questions are the ones an AI provider gets: titles, steps, acceptance criteria, screenshots of a
  story, names of elements. The test user and password are replaced by `{TEST_USER}` and
  `{TEST_PASSWORD}`, and put back in the answer.
- The server takes JSON objects only. A list or plain text comes as `{"list": [...]}` or `{"text": "..."}`.
- A new kind of question needs a usage tag, and its answer's key in `claude_writer.NEEDS`. Without
  them the answer is taken as plain text, which works too but isn't checked at Claude's end.
- Only the desktop app run from Python can do this. The phone, the single-file build and remote runs
  use the key. Healing in the generated project at run time also uses an API key, if there is one.

## On the phone, with the PC off

Settings > Claude on your phone (`claude_phone.py`) is off until the user turns
it on. Then the summary of each run started from QA Studio goes to the
`claude-phone` Edge Function and replaces the one before. Claude reads it through
a custom connector: that function's address plus `/mcp`, with the API key sent as
`Authorization: Bearer`. Connectors are added on claude.ai or in the desktop app,
and then work in the phone app too.

- Tools: `get_run` and `explain_failure` only. Projects and stories need the
  tracker's key, which stays on the PC.
- What leaves is what the two tools answer on the PC, after the same filters.
- One row per user in `public.claude_phone`; clients have no access to the table.
  The key is stored as a SHA-256 hash. Turning it off deletes the row.
- A suspended or expired account, or one without `nav.automation`, gets no answer.
- Runs started from an IDE are sent with "Send the last run".
- `supabase functions deploy claude-phone --no-verify-jwt`
