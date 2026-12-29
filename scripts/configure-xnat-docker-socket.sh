#!/usr/bin/env bash
# Configure a second Docker API socket in a dedicated host directory
# (/run/docker-xnat) so xnat-web can bind-mount the directory instead of
# /var/run/docker.sock directly. When docker-ce upgrades restart docker.socket
# and replace socket inodes, directory mounts resolve the new socket
# automatically without restarting XNAT.
#
# Usage (on xnat-host):
#   ./scripts/configure-xnat-docker-socket.sh [--force]
set -euo pipefail

FORCE=0
while (( $# > 0 )); do
    case "$1" in
        --force) FORCE=1 ;;
        -h|--help)
            echo "Usage: $0 [--force]"
            exit 0
            ;;
        *)
            echo "Unknown argument: $1" >&2
            exit 2
            ;;
    esac
    shift
done

ROOT="${ROOT_PREFIX:-}"
TMPFILES_CONF="${ROOT}/etc/tmpfiles.d/docker-xnat.conf"
DROPIN_DIR="${ROOT}/etc/systemd/system/docker.socket.d"
DROPIN_CONF="${DROPIN_DIR}/10-xnat-socket.conf"
SOCKET_DIR="${ROOT}/run/docker-xnat"
SOCKET_PATH="${SOCKET_DIR}/docker.sock"

TMPFILES_CONTENT='# Dedicated directory for XNAT Container Service Docker socket so xnat-web
# can bind-mount the directory rather than /var/run/docker.sock directly.
d /run/docker-xnat 0750 root docker -
'

DROPIN_CONTENT='# Expose a second Docker API socket inside /run/docker-xnat so xnat-web can
# bind-mount the directory instead of /var/run/docker.sock. When docker-ce
# upgrades restart docker.socket and recreate socket inodes, directory mounts
# resolve the new socket automatically without restarting XNAT.
[Socket]
ListenStream=/run/docker-xnat/docker.sock
DirectoryMode=0750
'

write_if_changed() {
    local dest=$1 mode=$2 content=$3 tmp
    tmp=$(mktemp)
    printf '%s' "$content" > "$tmp"
    if sudo test -f "$dest" && sudo cmp -s "$tmp" "$dest"; then
        rm -f "$tmp"
        return 1
    fi
    sudo install -m "$mode" -o root -g root "$tmp" "$dest"
    rm -f "$tmp"
    return 0
}

sudo install -d -m 0755 -o root -g root "$(dirname "$TMPFILES_CONF")" "$DROPIN_DIR"

changed=0
if write_if_changed "$TMPFILES_CONF" 0644 "$TMPFILES_CONTENT"; then
    echo "Updated $TMPFILES_CONF"
    changed=1
fi
sudo systemd-tmpfiles --create "$TMPFILES_CONF"

if write_if_changed "$DROPIN_CONF" 0644 "$DROPIN_CONTENT"; then
    echo "Updated $DROPIN_CONF"
    changed=1
fi
sudo systemctl daemon-reload

socket_ready=0
if sudo docker -H "unix://${SOCKET_PATH}" version >/dev/null 2>&1; then
    socket_ready=1
fi

if (( changed || ! socket_ready )); then
    running=$(sudo docker ps -q)
    if [[ -n $running ]] && (( ! FORCE )); then
        echo "Refusing to restart Docker while containers are running:" >&2
        sudo docker ps --format '  {{.ID}} {{.Image}} ({{.Status}})' >&2
        echo "Wait for them to finish or re-run with --force." >&2
        exit 1
    fi
    echo "Restarting docker.socket and docker.service to activate ${SOCKET_PATH}..."
    sudo systemctl stop docker.service
    sudo systemctl restart docker.socket
    sudo systemctl start docker.service
fi

sudo docker version >/dev/null
sudo docker -H "unix://${SOCKET_PATH}" version >/dev/null
echo "Verified Docker API on /run/docker.sock and ${SOCKET_PATH}"
