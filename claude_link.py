"""Connect Claude on this PC to QA Studio's server (mcp_server.py).

Builds a small Claude extension (.mcpb). Claude's app opens it, shows what it
can do and asks before installing. It holds no key: only the path of this copy
of QA Studio, so an update of the app updates the server too."""
import json
import os
import sys
import zipfile

import mcp_server

SERVER = os.path.join(mcp_server.HERE, "mcp_server.py")
_LAUNCHER = """import runpy
import sys
SERVER = %s
sys.path.insert(0, %s)
runpy.run_path(SERVER, run_name="__main__")
"""


def available():
    """Needs the Python that runs QA Studio, so not the single-file build or a phone."""
    import platform_caps
    return not platform_caps.is_mobile() and not getattr(sys, "frozen", False) and os.path.isfile(SERVER)


def _python():
    """The console Python next to pythonw.exe: pythonw has no stdin or stdout."""
    folder, name = os.path.split(sys.executable)
    if name.lower() == "pythonw.exe":
        name = "python.exe"
    return os.path.join(folder, name)


def config():
    """The settings other MCP apps ask for."""
    return json.dumps({"mcpServers": {"qa-studio": {"command": _python(), "args": [SERVER]}}}, indent=2, ensure_ascii=False)


def build(folder):
    """Write qa-studio.mcpb into `folder` and return its path."""
    manifest = {
        "manifest_version": "0.3", "name": "qa-studio", "display_name": "QA Studio",
        "version": mcp_server._version(), "author": {"name": "QA Studio"},
        "description": "Read your QA Studio projects, stories and last automated test run, answer its questions when you chose Claude instead of an API key there, and ask it to run tests, write or save test cases and file bugs. QA Studio asks you in its own window before each of these.",
        "server": {"type": "python", "entry_point": "server/main.py",
                   "mcp_config": {"command": _python(), "args": ["${__dirname}/server/main.py"], "env": {}}},
        "tools": [{"name": t["name"], "description": t["description"]} for t in mcp_server.TOOLS],
        "compatibility": {"platforms": ["win32", "darwin", "linux"]},
    }
    icon = os.path.join(mcp_server.HERE, "app.png")
    path = os.path.join(folder, "qa-studio.mcpb")
    os.makedirs(folder, exist_ok=True)
    with zipfile.ZipFile(path + ".tmp", "w", zipfile.ZIP_DEFLATED) as z:
        if os.path.isfile(icon):
            manifest["icon"] = "icon.png"
            z.write(icon, "icon.png")
        z.writestr("manifest.json", json.dumps(manifest, indent=2, ensure_ascii=False))
        z.writestr("server/main.py", _LAUNCHER % (repr(SERVER), repr(mcp_server.HERE)))
    os.replace(path + ".tmp", path)
    return path
