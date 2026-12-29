#!/usr/bin/env bash
# Build the local DICOM-to-BIDS converter image used by
# container-service/commands/dcm2bids-session.json.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
CONTEXT="$(cd "${SCRIPT_DIR}/.." && pwd)/container-service/images/dcm2bids"
DOCKER_CMD="${DOCKER_CMD:-sudo docker}"
DCM2BIDS_IMAGE="${DCM2BIDS_IMAGE:-xnat/dcm2bids-session:1.5.1-ais.3}"

# DOCKER_CMD intentionally supports the repo convention of "sudo docker".
# shellcheck disable=SC2086
DOCKER_BUILDKIT=1 ${DOCKER_CMD} build --tag "${DCM2BIDS_IMAGE}" "${CONTEXT}"
echo "Built ${DCM2BIDS_IMAGE}"
