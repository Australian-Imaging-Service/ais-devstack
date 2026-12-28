#!/bin/bash
# Platform monitor setup
# Creates the SMTP secret, builds/imports the monitor image, and deploys the
# CronJob in manifests/platform-monitor.yaml.
#
# Non-interactive: SMTP_PASSWORD=... ./scripts/install-platform-monitor.sh
# The SMTP password is a Gmail app password; it lives only in the
# platform-monitor-smtp k8s secret, never in this repo.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BASE_DIR="$(dirname "$SCRIPT_DIR")"
KUBECTL="sudo kubectl"

SMTP_USERNAME="${SMTP_USERNAME:-mail.neurodesk@gmail.com}"
ALERT_TO="${ALERT_TO:-$SMTP_USERNAME}"
MONITOR="$BASE_DIR/manifests/platform-monitor.yaml"
SCAN="$BASE_DIR/manifests/platform-security-scan.yaml"
DEFAULT_IMAGE=$(awk '$1 == "image:" {print $2}' "$MONITOR")
IMAGE_NAME="${IMAGE_NAME:-$DEFAULT_IMAGE}"
if [[ ! $DEFAULT_IMAGE =~ ^xnat-platform-monitor:[a-zA-Z0-9_.-]+$ ||
      $DEFAULT_IMAGE != "$(awk '$1 == "image:" {print $2}' "$SCAN")" ||
      ! $IMAGE_NAME =~ ^[a-zA-Z0-9_./:-]+$ ]]; then
    echo "Check the monitor and scanner image references before installing." >&2
    exit 1
fi

if docker info >/dev/null 2>&1; then
    DOCKER=(docker)
else
    DOCKER=(sudo docker)
fi

# ── SMTP secret ─────────────────────────────────────────────────────
if [ -z "${SMTP_PASSWORD:-}" ]; then
    if $KUBECTL -n ais-xnat get secret platform-monitor-smtp &>/dev/null; then
        echo "Keeping existing platform-monitor-smtp secret (set SMTP_PASSWORD to rotate)."
    else
        read -rsp "Gmail app password for ${SMTP_USERNAME}: " SMTP_PASSWORD
        echo ""
    fi
fi

if [ -n "${SMTP_PASSWORD:-}" ]; then
    $KUBECTL -n ais-xnat delete secret platform-monitor-smtp 2>/dev/null || true
    $KUBECTL -n ais-xnat create secret generic platform-monitor-smtp \
        --from-literal=username="$SMTP_USERNAME" \
        --from-literal=password="$SMTP_PASSWORD" \
        --from-literal=to="$ALERT_TO"
    echo "Created platform-monitor-smtp secret."
fi

# ── Image ───────────────────────────────────────────────────────────
"${DOCKER[@]}" build -t "$IMAGE_NAME" "$BASE_DIR/monitoring/"
"${DOCKER[@]}" save "$IMAGE_NAME" | sudo k3s ctr images import -

if [[ $IMAGE_NAME != */* ]]; then
    "$SCRIPT_DIR/restore-local-images.sh" "$IMAGE_NAME"
fi

# Both CronJobs use the same build, including when IMAGE_NAME is overridden.
for manifest in "$MONITOR" "$SCAN"; do
    sed -E "s|^( +image: )xnat-platform-monitor:[^ ]+|\1$IMAGE_NAME|" "$manifest" |
        $KUBECTL apply -f -
done
$KUBECTL -n ais-xnat get cronjob platform-monitor

echo ""
echo "Installed. Manual run:"
echo "  sudo kubectl -n ais-xnat create job --from=cronjob/platform-monitor platform-monitor-manual-\$(date +%s)"
