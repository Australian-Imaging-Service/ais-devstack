"""Exercise configure-xnat-docker-socket.sh with a fake sudo and verify kustomization alignment."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts/configure-xnat-docker-socket.sh"
KUSTOMIZATION = ROOT / "manifests/kustomization.yaml"

FAKE_SUDO = """#!/bin/bash
set -eu
echo "$*" >> "$STATE/log"
case "$1" in
    install|test|cmp)
        exec "$@"
        ;;
    systemd-tmpfiles)
        mkdir -p "$ROOT_PREFIX/run/docker-xnat"
        ;;
    systemctl)
        case "$2" in
            daemon-reload) ;;
            stop) ;;
            restart)
                if [[ ${3:-} == docker.socket ]]; then
                    touch "$STATE/socket_ready"
                fi
                ;;
            start) ;;
            *) exit 2 ;;
        esac
        ;;
    docker)
        shift
        case "$*" in
            "-H unix://"*version)
                [[ -e "$STATE/socket_ready" ]] || exit 1
                echo "29.10.2"
                ;;
            "version")
                echo "29.10.2"
                ;;
            "ps -q")
                if [[ -n ${FAKE_RUNNING:-} ]]; then
                    echo "$FAKE_RUNNING"
                fi
                ;;
            "ps --format"*)
                echo "  ${FAKE_RUNNING:-abc123} xnat/dcm2bids (Up 5m)"
                ;;
            *) exit 2 ;;
        esac
        ;;
    *)
        exit 2
        ;;
esac
"""


class DockerXnatSocketTest(unittest.TestCase):
    def run_script(self, *args, already_ready=False, running="", preset_files=False):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            root = tmp_path / "root"
            root.mkdir()
            sudo = tmp_path / "sudo"
            sudo.write_text(FAKE_SUDO)
            sudo.chmod(0o755)
            # Fake install without root chown/chgrp inside unprivileged tests.
            install_wrapper = tmp_path / "install"
            install_wrapper.write_text(
                "#!/bin/bash\n"
                "args=()\n"
                "while (( $# > 0 )); do\n"
                "  case \"$1\" in\n"
                "    -o|-g) shift 2 ;;\n"
                "    *) args+=(\"$1\"); shift ;;\n"
                "  esac\n"
                "done\n"
                "exec /usr/bin/install \"${args[@]}\"\n"
            )
            install_wrapper.chmod(0o755)
            if already_ready:
                (tmp_path / "socket_ready").touch()
            env = dict(
                os.environ,
                PATH=f"{tmp}:/usr/bin:/bin",
                STATE=tmp,
                ROOT_PREFIX=str(root),
                FAKE_RUNNING=running,
            )
            if preset_files:
                first = subprocess.run([SCRIPT], capture_output=True, text=True, env=env)
                self.assertEqual(first.returncode, 0, first.stderr)
                (tmp_path / "log").write_text("")
            result = subprocess.run([SCRIPT, *args], capture_output=True, text=True, env=env)
            log = (tmp_path / "log").read_text() if (tmp_path / "log").exists() else ""
            tmpfiles = root / "etc/tmpfiles.d/docker-xnat.conf"
            dropin = root / "etc/systemd/system/docker.socket.d/10-xnat-socket.conf"
            return (
                result,
                log,
                tmpfiles.read_text() if tmpfiles.exists() else "",
                dropin.read_text() if dropin.exists() else "",
            )

    def test_installs_configs_and_restarts_socket_cleanly(self):
        result, log, tmpfiles, dropin = self.run_script()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("d /run/docker-xnat 0750 root docker -", tmpfiles)
        self.assertIn("ListenStream=/run/docker-xnat/docker.sock", dropin)
        self.assertIn("systemctl stop docker.service", log)
        self.assertIn("systemctl restart docker.socket", log)
        self.assertIn("systemctl start docker.service", log)

    def test_refuses_restart_when_containers_running_without_force(self):
        result, log, _, _ = self.run_script(running="9ac1216c86d2")
        self.assertEqual(result.returncode, 1)
        self.assertIn("Refusing to restart Docker", result.stderr)
        self.assertNotIn("systemctl stop docker.service", log)

    def test_force_restarts_even_when_containers_running(self):
        result, log, _, _ = self.run_script("--force", running="9ac1216c86d2")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("systemctl restart docker.socket", log)

    def test_idempotent_rerun_skips_restart_when_unchanged_and_ready(self):
        result, log, _, _ = self.run_script(already_ready=True, preset_files=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn("systemctl stop docker.service", log)
        self.assertNotIn("systemctl restart docker.socket", log)

    def test_kustomization_mounts_dedicated_socket_directory(self):
        text = KUSTOMIZATION.read_text()
        self.assertIn("mountPath: /run/docker-xnat", text)
        self.assertIn("path: /run/docker-xnat", text)
        self.assertIn("type: Directory", text)
        self.assertNotIn("/var/run/docker.sock", text)


if __name__ == "__main__":
    unittest.main()
