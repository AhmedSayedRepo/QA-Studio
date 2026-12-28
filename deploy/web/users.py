#!/usr/bin/env python3
"""Add, remove and list the people who may open the hosted QA Studio.

    sudo qastudio-users add <name>      asks for a password, starts their app
    sudo qastudio-users passwd <name>   new password, signs their browsers out
    sudo qastudio-users remove <name> [--purge]
    sudo qastudio-users list

Each user gets their own process, port and private data folder.
"""
import getpass
import json
import os
import re
import shutil
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import gate   # noqa: E402

CONF = os.environ.get("QA_CONF_DIR", "/etc/qastudio")
DATA = "/var/lib/private/qastudio-web"
FIRST_PORT, LAST_PORT = 8601, 8699
MIN_PASSWORD = 12
NAME_RE = re.compile(r"^[a-z][a-z0-9-]{1,23}$")


def _users_path():
    return os.path.join(CONF, "users.json")


def load():
    try:
        with open(_users_path(), encoding="utf-8") as f:
            return json.load(f).get("users", {})
    except FileNotFoundError:
        return {}


def save(users):
    tmp = _users_path() + ".new"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o640)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump({"users": users}, f, indent=1)
    os.chmod(tmp, 0o640)
    try:
        shutil.chown(tmp, "root", "qagate")   # the gate reads it
    except (LookupError, PermissionError):
        pass
    os.replace(tmp, _users_path())


def free_port(users):
    taken = {u["port"] for u in users.values()}
    for port in range(FIRST_PORT, LAST_PORT + 1):
        if port not in taken:
            return port
    raise SystemExit("no free port left")


def ask_password(ask=getpass.getpass):
    first = ask("Password: ")
    if len(first) < MIN_PASSWORD:
        raise SystemExit("use at least %d characters" % MIN_PASSWORD)
    if ask("Again: ") != first:
        raise SystemExit("the two passwords differ")
    return first


def systemctl(*args):
    subprocess.run(["systemctl", *args], check=True)


def add(name, password, run=systemctl):
    if not NAME_RE.match(name):
        raise SystemExit("name: 2-24 characters, lowercase letters, digits, '-', starting with a letter")
    users = load()
    if name in users:
        raise SystemExit("%s already exists (use: passwd)" % name)
    port = free_port(users)
    salt, digest = gate.hash_password(password)
    with open(os.path.join(CONF, name + ".env"), "w", encoding="utf-8") as f:
        f.write("FLET_SERVER_PORT=%d\n" % port)
    users[name] = {"salt": salt, "hash": digest, "port": port}
    save(users)
    run("enable", "--now", "qastudio@%s" % name)
    return port


def passwd(name, password):
    users = load()
    if name not in users:
        raise SystemExit("no such user")
    users[name]["salt"], users[name]["hash"] = gate.hash_password(password)
    save(users)


def remove(name, purge=False, run=systemctl):
    users = load()
    if name not in users:
        raise SystemExit("no such user")
    del users[name]
    save(users)                                   # lock them out first
    run("disable", "--now", "qastudio@%s" % name)
    try:
        os.remove(os.path.join(CONF, name + ".env"))
    except FileNotFoundError:
        pass
    if purge:
        shutil.rmtree(os.path.join(DATA, name), ignore_errors=True)


def main(argv):
    command, rest = (argv[0] if argv else ""), argv[1:]
    if command == "list" and not rest:
        for name, user in sorted(load().items()):
            print("%-24s port %d" % (name, user["port"]))
    elif command in ("add", "passwd") and len(rest) == 1:
        if command == "add":
            add(rest[0], ask_password())
        else:
            passwd(rest[0], ask_password())
    elif command == "remove" and rest and rest[1:] in ([], ["--purge"]):
        remove(rest[0], purge="--purge" in rest)
    else:
        raise SystemExit(__doc__)


if __name__ == "__main__":
    main(sys.argv[1:])
