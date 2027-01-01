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
| `explore_question` | The question that Explore the site (see [SITE_EXPLORER.md](SITE_EXPLORER.md)) or an Automation run has for an AI |
| `explore_answer` | Takes Claude's answer to it. The only tool that isn't read only |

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
  with what the person started there. Later tools that run or write need the person's approval each time.
- Claude's app cancels a tool call after about 60 seconds, so `explore_question`
  waits 25 and then says "working". After 10 minutes without a question it says
  "later", so that Claude doesn't go on asking on the user's plan.
- After an update of QA Studio, quit and open Claude's app: it keeps the old server
  running.
- The extension holds only the path of this copy of QA Studio. If the folder
  moves, connect again.

## Generate with Claude instead of an AI key

"Generate with Claude" and "Write test cases with Claude" in Automation do the
same run as the buttons above them. The questions that the run has for an AI go to
Claude's desktop app (`claude_run.py`, over the files of `claude_writer.py`). The
saved AI key isn't used, and the next run with the normal button uses it again.

- The message to send in Claude shows above the Activity log when a question waits
  and nobody reads it. It comes back when a question was read but not answered for
  4 minutes (the plan's limit, a closed chat). The run waits, and goes on from there.
- Questions of the same kind go together, up to 5 in one trip, with the shared
  instructions sent once. A live inspection asks about all its cases before the
  browser opens. Later questions (a close call between elements, a step that isn't
  on the page) come one by one.
- The questions are the ones an AI provider gets: titles, steps, acceptance criteria,
  and names of elements on the page. The test user and password are replaced by
  `{TEST_USER}` and `{TEST_PASSWORD}`, and put back in the answer.
- Explore the site and a run can't use Claude at the same time.
- The stories of a tracker need Connect in Setup, which still asks for an AI key. A
  CSV or Excel file works without any key.
- Healing in the generated project at run time still uses an AI key, if there is one.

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
