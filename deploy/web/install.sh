#!/usr/bin/env bash
# Sets up the hosted QA Studio on a fresh Ubuntu 24.04 server (made for an Oracle
# Always Free VM.Standard.E2.1.Micro, 1 GB). Run it again to update.
#
#   sudo bash deploy/web/install.sh qa-yourname.duckdns.org
set -euo pipefail

DOMAIN="${1:-}"
if [[ $EUID -ne 0 || ! "$DOMAIN" =~ ^[A-Za-z0-9.-]+\.[A-Za-z]{2,}$ ]]; then
    echo "usage: sudo bash deploy/web/install.sh <domain that points at this server>" >&2
    exit 1
fi
SRC="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
APP=/opt/qastudio/app

echo "== swap (1 GB of memory is not enough on its own)"
if ! swapon --show --noheadings | grep -q .; then
    fallocate -l 2G /swapfile
    chmod 600 /swapfile
    mkswap /swapfile >/dev/null
    swapon /swapfile
    grep -q '^/swapfile ' /etc/fstab || echo '/swapfile none swap sw 0 0' >>/etc/fstab
fi

echo "== packages"
export DEBIAN_FRONTEND=noninteractive
apt-get update -q
apt-get install -y -q python3-venv caddy iptables-persistent

echo "== app"
id qagate >/dev/null 2>&1 || useradd --system --no-create-home --shell /usr/sbin/nologin qagate
mkdir -p "$APP"
if [[ "$SRC" != "$APP" ]]; then
    rm -rf "${APP:?}"/*
    cp -a "$SRC"/. "$APP"/
    rm -rf "$APP/.git"
fi
chown -R root:root /opt/qastudio
chmod -R u=rwX,go=rX /opt/qastudio
[[ -x /opt/qastudio/venv/bin/python ]] || python3 -m venv /opt/qastudio/venv
/opt/qastudio/venv/bin/pip install -q --no-cache-dir -r "$APP/deploy/web/requirements.txt"

echo "== settings"
install -d -m 0750 -o root -g qagate /etc/qastudio
if [[ ! -f /etc/qastudio/secret ]]; then
    (umask 027; head -c 48 /dev/urandom | base64 >/etc/qastudio/secret)
fi
chown root:qagate /etc/qastudio/secret
chmod 640 /etc/qastudio/secret
[[ -f /etc/qastudio/users.json ]] || echo '{"users": {}}' >/etc/qastudio/users.json
chown root:qagate /etc/qastudio/users.json
chmod 640 /etc/qastudio/users.json
printf '#!/bin/sh\nexec /usr/bin/python3 -I %s/deploy/web/users.py "$@"\n' "$APP" >/usr/local/sbin/qastudio-users
chmod 755 /usr/local/sbin/qastudio-users
install -m 644 "$APP/deploy/web/qastudio@.service" "$APP/deploy/web/qastudio-gate.service" /etc/systemd/system/
sed "s/__DOMAIN__/$DOMAIN/" "$APP/deploy/web/Caddyfile" >/etc/caddy/Caddyfile

echo "== firewall (Oracle images only let SSH in)"
for port in 80 443; do
    iptables -C INPUT -p tcp --dport "$port" -j ACCEPT 2>/dev/null ||
        iptables -I INPUT -p tcp --dport "$port" -j ACCEPT
done
# Only the web server may talk to the users' app processes.
RULE=(-o lo -p tcp --dport 8601:8699 -m owner ! --uid-owner caddy -j REJECT)
iptables -C OUTPUT "${RULE[@]}" 2>/dev/null || iptables -A OUTPUT "${RULE[@]}"
netfilter-persistent save >/dev/null

echo "== start"
systemctl daemon-reload
systemctl enable -q qastudio-gate caddy
systemctl restart qastudio-gate caddy
for unit in $(systemctl list-units --plain --no-legend 'qastudio@*' | awk '{print $1}'); do
    systemctl restart "$unit"
done

echo
echo "Done. Add yourself:   sudo qastudio-users add ahmed"
echo "Then open:            https://$DOMAIN"
