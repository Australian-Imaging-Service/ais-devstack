#!/usr/bin/env bash
# Run on xnat-host. Docker is the source of truth for missing local tags.
set -euo pipefail
if (( $# == 0 )); then
    set -- xnat-gcsfuse:latest xnat-gcs-archiver:latest xnat-platform-monitor:security-digest-20261113
fi

target_digest() {
    sudo k3s ctr images ls "name==$1" | awk -v ref="$1" '$1 == ref {print $3}'
}

for image in "$@"; do
    [[ $image =~ ^[a-z0-9][a-z0-9._-]*:[a-zA-Z0-9_.-]+$ ]] || {
        echo "Expected local name:tag, got $image" >&2
        exit 2
    }
    ref=docker.io/library/$image
    expected=$(sudo docker image inspect --format '{{.Descriptor.digest}}' "$image")
    actual=$(target_digest "$ref")
    if [[ -z $actual ]]; then
        echo "Restoring $image from Docker"
        sudo docker save "$image" | sudo k3s ctr images import -
        actual=$(target_digest "$ref")
    fi
    if [[ $actual != "$expected" ]]; then
        echo "$image differs between k3s ($actual) and Docker ($expected). Check the build before replacing it." >&2
        exit 1
    fi
    sudo k3s crictl inspecti "$ref" >/dev/null
    echo "Verified $image $actual"
done
