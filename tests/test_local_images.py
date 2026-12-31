"""Exercise the recovery command with a fake sudo. No host daemon is needed."""
import os
from pathlib import Path
import re
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts/restore-local-images.sh"

FAKE_SUDO = """#!/bin/bash
set -eu
echo "$*" >> "$STATE/log"
digest=sha256:$(printf 'a%.0s' {1..64})
case "$*" in
    'docker image inspect '*)
        [[ $* != *nosource:latest ]] || exit 1
        echo "$digest" ;;
    'k3s ctr images ls '*)
        ref=${5#name==}
        case "$ref" in
            */conflict:latest) digest=other ;;
            */missing:latest) [[ -e "$STATE/imported" ]] || exit 0 ;;
        esac
        echo "$ref type $digest" ;;
    'docker save missing:latest') echo archive ;;
    'k3s ctr images import -') read -r data && [[ $data == archive ]] && touch "$STATE/imported" ;;
    'k3s ctr images label '*)
        [[ $6 == io.cri-containerd.pinned=pinned ]] ;;
    'k3s crictl inspecti '*) echo true ;;
    *) exit 2 ;;
esac
"""


class LocalImagesTest(unittest.TestCase):
    def recover(self, *images):
        with tempfile.TemporaryDirectory() as tmp:
            sudo = Path(tmp, "sudo")
            sudo.write_text(FAKE_SUDO)
            sudo.chmod(0o755)
            env = dict(os.environ, PATH=tmp + ":/usr/bin:/bin", STATE=tmp)
            result = subprocess.run([SCRIPT, *images], capture_output=True, text=True, env=env)
            return result, Path(tmp, "log").read_text()

    def test_defaults_match_deployed_manifests(self):
        result, log = self.recover()
        self.assertEqual(result.returncode, 0, result.stderr)
        expected = set()
        for name in ("gcs-fuse-mount", "archive-cronjob", "platform-monitor", "platform-security-scan", "xnat-project-provisioner"):
            source = (ROOT / "manifests" / (name + ".yaml")).read_text()
            image, = re.findall(r"^ +image: (xnat-\S+)", source, re.M)
            expected.add(image)
        self.assertEqual(len(expected), 4)
        self.assertEqual(set(re.findall(r"images label docker.io/library/(\S+)", log)), expected)
        self.assertNotIn("docker save", log)

    def test_failures_do_not_overwrite_or_block_later_recovery(self):
        result, log = self.recover("nosource:latest", "conflict:latest", "missing:latest")
        self.assertEqual(result.returncode, 1)
        self.assertIn("Recovery failed for: nosource:latest conflict:latest", result.stderr)
        self.assertEqual(log.count("docker save"), 1)
        self.assertIn("Verified and pinned missing:latest", result.stdout)
        self.assertNotIn("images label docker.io/library/conflict:", log)
