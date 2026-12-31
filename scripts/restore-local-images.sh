#!/usr/bin/env bash
# Run on xnat-host. Restore only missing tags. Rebuilding is an installer action.
set -euo pipefail
if (( $# == 0 )); then
    set -- xnat-gcsfuse:latest xnat-gcs-archiver:latest xnat-platform-monitor:ingest-conflicts-20261229 xnat-project-provisioner:20261231
fi

target_digest() {
    sudo k3s ctr images ls "name==$1" | awk -v ref="$1" '$1 == ref {print $3}'
}

# Called in an if condition, so explicitly propagate errors even with set -e.
restore_image() {
    local image=$1 ref="docker.io/library/$1" expected actual pinned attempt
    [[ $image =~ ^[a-z0-9][a-z0-9._-]*:[a-zA-Z0-9_.-]+$ ]] || {
        echo "Expected local name:tag, got $image" >&2
        return 1
    }
    expected=$(sudo docker image inspect --format '{{.Descriptor.digest}}' "$image") || return 1
    [[ $expected =~ ^sha256:[a-f0-9]{64}$ ]] || {
        echo "No Docker descriptor digest for $image" >&2
        return 1
    }
    actual=$(target_digest "$ref") || return 1
    if [[ -z $actual ]]; then
        echo "Restoring $image from Docker"
        sudo docker save "$image" | sudo k3s ctr images import - || return 1
        actual=$(target_digest "$ref") || return 1
    fi
    if [[ $actual != "$expected" ]]; then
        echo "$image differs between k3s ($actual) and Docker ($expected). Check the build before replacing it." >&2
        return 1
    fi

    sudo k3s ctr images label "$ref" io.cri-containerd.pinned=pinned >/dev/null || return 1
    # CRI observes containerd metadata updates asynchronously.
    for attempt in {1..10}; do
        if pinned=$(sudo k3s crictl inspecti -o go-template --template '{{.status.pinned}}' "$ref") &&
            [[ $pinned == true ]]; then
            echo "Verified and pinned $image $actual"
            return 0
        fi
        sleep 0.5
    done
    echo "CRI did not confirm pinning $image" >&2
    return 1
}

failed=()
for image in "$@"; do
    if ! restore_image "$image"; then
        failed+=("$image")
    fi
done
if (( ${#failed[@]} )); then
    echo "Recovery failed for: ${failed[*]}" >&2
    exit 1
fi
