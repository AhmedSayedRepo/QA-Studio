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
| `explore_question` | The question that Explore the site has for an AI (see [SITE_EXPLORER.md](SITE_EXPLORER.md)) |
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
- No tool takes a file path or a site address. `explore_answer` saves nothing: the
  answer goes to the open QA Studio window, is checked there, and the person picks
  and saves. Later tools that run or write need the person's approval each time.
- Claude's app cancels a tool call after about 60 seconds, so `explore_question`
  waits 25 and then says "working".
- After an update of QA Studio, quit and open Claude's app: it keeps the old server
  running.
- The extension holds only the path of this copy of QA Studio. If the folder
  moves, connect again.
