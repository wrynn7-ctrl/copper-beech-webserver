#!/usr/bin/env bash
# Installs or updates the photo booth on an Ubuntu Server VM.
#
#   sudo bash linux/install.sh
#
# The first run asks a few questions and sets everything up. Later runs only update the
# program and restart it: settings, passwords, submissions and pictures are left alone.
# To go through the first-time questions again:  sudo bash linux/install.sh --setup
set -euo pipefail

if [ "$(id -u)" -ne 0 ]; then
    echo "Run this with sudo:  sudo bash linux/install.sh" >&2
    exit 1
fi

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
APP_DIR=/opt/photobooth
DATA_DIR=/var/lib/photobooth
PHOTO_DIR=/srv/photobooth
ENV_FILE=/etc/photobooth.env
CADDYFILE=/etc/caddy/Caddyfile
OWNER="${SUDO_USER:-root}"

echo "== Installing packages =="
export DEBIAN_FRONTEND=noninteractive
apt-get update -q
apt-get install -y -q python3 caddy ufw openssh-server

echo "== Installing the program =="
if ! id photobooth >/dev/null 2>&1; then
    useradd --system --home-dir "$DATA_DIR" --shell /usr/sbin/nologin photobooth
fi
install -d -m 755 "$APP_DIR"
install -m 644 "$REPO/server.py" "$APP_DIR/server.py"
install -d -m 700 -o photobooth -g photobooth "$DATA_DIR"
# Pictures: you copy them in as your own user; the server only reads them.
install -d -m 755 -o "$OWNER" "$PHOTO_DIR" "$PHOTO_DIR/small" "$PHOTO_DIR/full"
install -m 755 "$REPO/linux/photobooth" /usr/local/bin/photobooth
install -m 644 "$REPO/linux/photobooth.service" /etc/systemd/system/photobooth.service
systemctl daemon-reload

if [ -f "$ENV_FILE" ] && [ "${1:-}" != "--setup" ]; then
    echo "== Updating (existing settings kept) =="
    systemctl enable photobooth >/dev/null 2>&1 || true
    systemctl restart photobooth
    echo
    echo "Updated and restarted. Check it with:  sudo photobooth status"
    exit 0
fi

echo "== First-time setup =="
VM_IP="$(ip -4 route get 1.1.1.1 2>/dev/null | sed -n 's/.* src \([0-9.]*\).*/\1/p' || true)"
GATEWAY="$(ip -4 route show default 2>/dev/null | sed -n 's/.* via \([0-9.]*\).*/\1/p' | head -n 1 || true)"
GUESS_HOST=""
if [ -n "$VM_IP" ]; then
    GUESS_HOST="${VM_IP%.*}.1"
fi
echo "This VM's address is: ${VM_IP:-unknown}"
read -r -p "Address of the host PC on the VMware network${GUESS_HOST:+ [$GUESS_HOST]}: " HOST_IP
HOST_IP="${HOST_IP:-$GUESS_HOST}"
read -r -p "Web address of the photo booth [santa.copperbeechcounseling.org]: " SITE
SITE="${SITE:-santa.copperbeechcounseling.org}"
if ! [[ "$HOST_IP" =~ ^[0-9]+\.[0-9]+\.[0-9]+\.[0-9]+$ && "$SITE" =~ ^[A-Za-z0-9.-]+$ ]]; then
    echo "That address or name does not look right. Nothing was configured; run the script again." >&2
    exit 1
fi

cat > "$ENV_FILE" <<SETTINGS
# Settings for the photo booth server. After changing them: sudo photobooth restart
BEHIND_PROXY=1
PORT=8000
CSV_PATH=$DATA_DIR/submissions.csv
PASSWORD_FILE=$DATA_DIR/admin_password.hash
GUEST_PASSWORD_FILE=$DATA_DIR/guest_password.hash
PHOTOS_DIR=$PHOTO_DIR/small
FULL_PHOTOS_DIR=$PHOTO_DIR/full
SETTINGS
chmod 644 "$ENV_FILE"

# Caddy in this VM speaks plain HTTP to the host PC only; the host's Caddy provides HTTPS.
if [ -f "$CADDYFILE" ] && [ ! -f "$CADDYFILE.before-photobooth" ]; then
    cp "$CADDYFILE" "$CADDYFILE.before-photobooth"
fi
cat > "$CADDYFILE" <<CADDY
{
	servers {
		# Believe the host PC about who the real visitor is.
		trusted_proxies static $HOST_IP
	}
}

http://$SITE {
	reverse_proxy 127.0.0.1:8000 {
		# Pass on the real visitor's address (as worked out with trusted_proxies above).
		header_up X-Forwarded-For {client_ip}
	}
}

# The main website can be added here later, for example:
# http://www.copperbeechcounseling.org {
# 	root * /srv/www/copperbeech
# 	file_server
# }
CADDY
systemctl enable caddy >/dev/null 2>&1 || true
systemctl restart caddy

echo "== Firewall =="
# In: only the host PC, and only for the website (80) and remote login/file copying (22).
ufw default deny incoming
ufw default allow outgoing
ufw allow from "$HOST_IP" to any port 80 proto tcp
ufw allow from "$HOST_IP" to any port 22 proto tcp
# Out: the internet (for updates) through the VMware gateway, but not the host PC or the
# rest of the office network. A break-in here then cannot reach the telehealth server.
if [ -n "$GATEWAY" ]; then
    ufw allow out to "$GATEWAY"
fi
ufw deny out to 10.0.0.0/8
ufw deny out to 172.16.0.0/12
ufw deny out to 192.168.0.0/16
ufw --force enable

echo
echo "== Passwords =="
photobooth set-password \
    || echo "No photographer's password was set. The server will not start until you run: sudo photobooth set-password"
echo
photobooth set-guest-password \
    || echo "No guests' password was set. /merrychristmas stays closed until you run: sudo photobooth set-guest-password"

systemctl enable photobooth >/dev/null 2>&1 || true
systemctl restart photobooth

cat <<DONE

Setup is finished. The server starts by itself whenever the VM starts.

Still to do on the host PC:

1. Copy the pictures into the VM (from PowerShell on the host):
     scp "F:\\path\\to\\small pictures\\*" $OWNER@${VM_IP:-VM-ADDRESS}:$PHOTO_DIR/small/
     scp "F:\\path\\to\\full-size pictures\\*" $OWNER@${VM_IP:-VM-ADDRESS}:$PHOTO_DIR/full/

2. Add this to the host's Caddyfile, then restart Caddy on the host:
     $SITE {
     	reverse_proxy ${VM_IP:-VM-ADDRESS}:80
     }

Everyday commands:  sudo photobooth
DONE
