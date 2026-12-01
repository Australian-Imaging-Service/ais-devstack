#!/usr/bin/env python3
"""Add a readiness init container to existing XNAT maintenance CronJobs.

Preserves each live job's scripts, credentials, storage, and retry settings.
Reapply after replacing the CronJob manifests. Requires only Python's stdlib.
"""

import argparse
import copy
import json
from pathlib import Path
import subprocess


JOBS = (
    "bids-app-autoconvert",
    "container-service-project-sync",
    "project-owner-sync",
    "qsmxt-scan-link-sync",
)
CONFIGMAP = "xnat-cronjob-readiness"


def readiness_patch(cronjob):
    spec = cronjob["spec"]["jobTemplate"]["spec"]["template"]["spec"]
    containers = spec["containers"]
    if len(containers) != 1:
        raise ValueError("Expected one automation container; refusing to guess")
    container = containers[0]
    url = next((copy.deepcopy(e) for e in container.get("env", [])
                if e["name"] == "XNAT_URL"), None)
    if url is None:
        raise ValueError("Automation must define XNAT_URL")
    for volume in spec.get("volumes", []):
        if volume["name"] == CONFIGMAP and volume.get("configMap", {}).get("name") != CONFIGMAP:
            raise ValueError("Readiness volume name is already in use")
    for init in spec.get("initContainers", []):
        if init["name"] == "wait-for-xnat" and init.get("image") != container["image"]:
            raise ValueError("An unrelated readiness init container already exists")
    return {"spec": {"jobTemplate": {"spec": {"template": {"spec": {
        "initContainers": [{
            "name": "wait-for-xnat",
            "image": container["image"],
            "imagePullPolicy": container.get("imagePullPolicy", "IfNotPresent"),
            "command": ["python", "-u", "/opt/xnat-readiness/wait-for-xnat.py"],
            "env": [url],
            "resources": {
                "requests": {"cpu": "10m", "memory": "32Mi"},
                "limits": {"cpu": "100m", "memory": "64Mi"},
            },
            "securityContext": {
                "allowPrivilegeEscalation": False,
                "readOnlyRootFilesystem": True,
                "runAsNonRoot": True,
                "runAsUser": 65534,
                "capabilities": {"drop": ["ALL"]},
            },
            "volumeMounts": [{"name": CONFIGMAP,
                              "mountPath": "/opt/xnat-readiness", "readOnly": True}],
        }],
        "volumes": [{"name": CONFIGMAP, "configMap": {"name": CONFIGMAP}}],
    }}}}}}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--namespace", default="ais-xnat")
    parser.add_argument("--kubeconfig")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    kubectl = ["kubectl"]
    if args.kubeconfig:
        kubectl += ["--kubeconfig", args.kubeconfig]
    kubectl += ["--namespace", args.namespace]
    patches = []
    for name in JOBS:
        cronjob = json.loads(subprocess.check_output(
            kubectl + ["get", "cronjob", name, "-o", "json"]))
        patches.append((name, readiness_patch(cronjob)))
    configmap = {
        "apiVersion": "v1", "kind": "ConfigMap",
        "metadata": {"name": CONFIGMAP, "namespace": args.namespace},
        "data": {"wait-for-xnat.py": Path(__file__).with_name("wait-for-xnat.py").read_text()},
    }
    dry_run = ["--dry-run=server"] if args.dry_run else []
    subprocess.run(kubectl + ["apply", "-f", "-"] + dry_run,
                   input=json.dumps(configmap), text=True, check=True)
    for name, patch in patches:
        subprocess.run(kubectl + ["patch", "cronjob", name,
                                  "--type=strategic", "--patch-file=/dev/stdin"] + dry_run,
                       input=json.dumps(patch), text=True, check=True)


if __name__ == "__main__":
    main()
