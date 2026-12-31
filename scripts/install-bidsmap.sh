#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"

XNAT_NAMESPACE="${XNAT_NAMESPACE:-ais-xnat}"
XNAT_SERVICE="${XNAT_SERVICE:-xnat-web}"
XNAT_ADMIN_SECRET="${XNAT_ADMIN_SECRET:-xnat-archiver-creds}"
XNAT_ADMIN_USER="${XNAT_ADMIN_USER:-admin}"
KUBECTL_CMD="${KUBECTL_CMD:-sudo kubectl}"
BIDSMAP_FILE="${BIDSMAP_FILE:-${REPO_ROOT}/container-service/bidsmap/site-bidsmap.json}"
# One <XNAT project ID>.json per project; entries add to / override the site map.
PROJECT_BIDSMAP_DIR="${PROJECT_BIDSMAP_DIR:-${REPO_ROOT}/container-service/bidsmap/projects}"

require_bin() {
  local bin="$1"
  if ! command -v "${bin}" >/dev/null 2>&1; then
    echo "Missing required command: ${bin}" >&2
    exit 1
  fi
}

kubectl_cmd() {
  # KUBECTL_CMD intentionally supports the repo convention of "sudo kubectl".
  # shellcheck disable=SC2086
  ${KUBECTL_CMD} "$@"
}

api_url() {
  if [[ -n "${XNAT_API_URL:-}" ]]; then
    printf '%s\n' "${XNAT_API_URL%/}"
    return
  fi

  local cluster_ip
  cluster_ip="$(kubectl_cmd -n "${XNAT_NAMESPACE}" get svc "${XNAT_SERVICE}" -o jsonpath='{.spec.clusterIP}')"
  if [[ -z "${cluster_ip}" || "${cluster_ip}" == "None" ]]; then
    echo "Could not determine cluster IP for service ${XNAT_NAMESPACE}/${XNAT_SERVICE}" >&2
    exit 1
  fi
  printf 'http://%s\n' "${cluster_ip}"
}

if [[ ! -f "${BIDSMAP_FILE}" ]]; then
  echo "Missing BIDS map file: ${BIDSMAP_FILE}" >&2
  exit 1
fi

require_bin curl
require_bin jq
require_bin base64

validate_map() {
  jq -e '
    type == "array"
    and all(.[] | select(has("reface_structural")); keys == ["reface_structural"] and (.reface_structural | type == "boolean"))
    and (map(select(has("reface_structural") | not)) |
        all(.[]; has("series_description") and has("bidsname"))
    and all(.[]; (.series_description | type == "string") and (.bidsname | type == "string"))
    and all(.[]; (.match // "exact") | IN("exact", "regex"))
    and all(.[]; (.image_type // "") | type == "string")
    and all(.[]; (.replaces // false) | type == "boolean")
    and all(.[] | select(has("session") or has("scan")); (.session | type == "string") and (.scan | type == "string")))
  ' "$1" >/dev/null || { echo "Invalid BIDS map: $1" >&2; exit 1; }
}

shopt -s nullglob
project_maps=("${PROJECT_BIDSMAP_DIR}"/*.json)
for map_file in "${BIDSMAP_FILE}" "${project_maps[@]}"; do
  validate_map "${map_file}"
done

XNAT_ADMIN_PASSWORD="$(kubectl_cmd -n "${XNAT_NAMESPACE}" get secret "${XNAT_ADMIN_SECRET}" -o jsonpath='{.data.password}' | base64 -d)"
if [[ -z "${XNAT_ADMIN_PASSWORD}" ]]; then
  echo "Admin password secret ${XNAT_NAMESPACE}/${XNAT_ADMIN_SECRET} is empty or missing key password" >&2
  exit 1
fi

XNAT_BASE_URL="$(api_url)"

payload_file="$(mktemp)"
cookie_jar="$(mktemp)"
cleanup() {
  curl -sS -o /dev/null -b "${cookie_jar}" -X DELETE "${XNAT_BASE_URL}/data/JSESSION" || true
  rm -f "${payload_file}" "${cookie_jar}"
}
trap cleanup EXIT

# One XNAT session per run: every HTTP-Basic request would mint another.
curl -fsS -o /dev/null -c "${cookie_jar}" \
  -u "${XNAT_ADMIN_USER}:${XNAT_ADMIN_PASSWORD}" \
  -X POST "${XNAT_BASE_URL}/data/JSESSION"

# install_map <map file> <config API path> <description>
install_map() {
  local map_file="$1" path="$2" what="$3" installed_count expected_count
  echo "Installing ${what} BIDS map from ${map_file}"
  jq -c . "${map_file}" | jq -R '{contents: .}' > "${payload_file}"

  curl -fsS -b "${cookie_jar}" \
    -X PUT \
    -H "Content-Type: application/json" \
    --data-binary @"${payload_file}" \
    "${XNAT_BASE_URL}${path}" >/dev/null

  installed_count="$(curl -fsS -b "${cookie_jar}" \
    "${XNAT_BASE_URL}${path}?contents=True" | jq 'length')"
  expected_count="$(jq 'length' "${map_file}")"
  if [[ "${installed_count}" != "${expected_count}" ]]; then
    echo "Installed ${what} BIDS map entry count ${installed_count} did not match expected ${expected_count}" >&2
    exit 1
  fi
  echo "Installed ${what} BIDS map with ${installed_count} entries"
}

install_map "${BIDSMAP_FILE}" "/data/config/bids/bidsmap" "site-wide"
for map_file in "${project_maps[@]}"; do
  project="$(basename "${map_file}" .json)"
  install_map "${map_file}" "/data/projects/${project}/config/bids/bidsmap" "project ${project}"
done
