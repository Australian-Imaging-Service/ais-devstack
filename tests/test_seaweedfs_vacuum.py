import os
from pathlib import Path
import subprocess
import tempfile
import textwrap
import unittest


class VacuumTest(unittest.TestCase):
    def run_script(self, diagnostic="", summary="Total entries:31 orphan:0 0.00% 0B"):
        manifest = Path(__file__).resolve().parents[1] / "manifests/seaweedfs-vacuum.yaml"
        script = textwrap.dedent(manifest.read_text().split("  vacuum.sh: |\n")[1].split("\n---")[0])
        with tempfile.TemporaryDirectory() as tmp:
            weed = Path(tmp) / "weed"
            weed.write_text("""#!/bin/sh
read first
if [ "$first" = volume.list ]; then
    awk 'BEGIN { for(i=1;i<=1284;i++) print "volume id:" i, (i==9 || i==10 ? "read_only:true" : "") }'
    exit
fi
read cmd
if [ "$cmd" != volume.vacuum.disable ]; then
    read verify
    [ "$verify -reallyDeleteFromVolume" = "$cmd" ] || exit 1
fi
read last
[ "$first" = lock ] && [ "$last" = unlock ] || exit 1
[ "$cmd" != volume.vacuum.disable ] || exit 0
echo "$cmd" >> "$LOG"
echo "> > total 2402 directories, 830 files"
echo "> total 2402 directories, 830 files"
echo "$SUMMARY"
echo "$DIAGNOSTIC"
""")
            weed.chmod(0o700)
            log = Path(tmp) / "commands"
            env = dict(PATH=tmp + ":" + os.environ["PATH"], LOG=str(log),
                       SEAWEEDFS_ORPHAN_PROPAGATION_DELAY_SECONDS="0",
                       SUMMARY=summary, DIAGNOSTIC=diagnostic)
            result = subprocess.run(["sh"], input=script, env=env, capture_output=True, text=True)
            return result, log.read_text().splitlines()

    def test_scope_and_retry(self):
        result, commands = self.run_script("lock: rpc error: code = Unknown desc = already locked by peer")
        self.assertEqual(result.returncode, 0, result.stderr)
        ids = []
        for cmd in commands:
            self.assertLess(len(cmd), 4096)
            self.assertRegex(cmd, r"^volume.fsck -volumeId [0-9,]+ -cutoffTimeAgo 24h -reallyDeleteFromVolume$")
            ids.extend(map(int, cmd.split()[2].split(",")))
        self.assertEqual(ids, [i for i in range(1, 1285) if i not in (9, 10)])

    def test_stop_on_bad_batch(self):
        for kwargs in (dict(diagnostic="> unknown command: 038,1039"),
                       dict(diagnostic="error: purge failed"), dict(summary="Total entries:7 orphan:1 14.29% 42B"), dict(summary="")):
            with self.subTest(**kwargs):
                result, commands = self.run_script(**kwargs)
                self.assertNotEqual(result.returncode, 0)
                self.assertEqual(len(commands), 1)

    def run_compaction(self, size_before, size_after, stale_reads=99, fail_after=99):
        """Volume 1 grows, compacting only after stale_reads readings; volume 2 compacts."""
        manifest = Path(__file__).resolve().parents[1] / "manifests/seaweedfs-vacuum.yaml"
        script = textwrap.dedent(manifest.read_text().split("  vacuum.sh: |\n")[1].split("\n---")[0])
        with tempfile.TemporaryDirectory() as tmp:
            weed = Path(tmp) / "weed"
            weed.write_text("""#!/bin/sh
read first
if [ "$first" = volume.list ]; then
    size1=$SIZE_BEFORE; rev1=4; rev2=4; del2=900
    if [ -f "$DIR/tried1" ]; then
        size1=$SIZE_AFTER
        echo x >> "$DIR/reads"
        [ $(wc -l < "$DIR/reads") -le "$STALE_READS" ] || rev1=5
        [ $(wc -l < "$DIR/reads") -le "$FAIL_AFTER" ] || exit 1
    fi
    [ -f "$DIR/done2" ] && rev2=5 && del2=0
    echo "volume id:1 size:$size1 deleted_byte_count:$DELETED compact_revision:$rev1"
    echo "volume id:2 size:1000 deleted_byte_count:$del2 compact_revision:$rev2"
    exit
fi
read cmd
case "$cmd" in
    *"-volumeId 1") touch "$DIR/tried1"; echo x >> "$DIR/tries" ;;
    *"-volumeId 2") touch "$DIR/done2" ;;
esac
""")
            weed.chmod(0o700)
            env = dict(PATH=tmp + ":" + os.environ["PATH"], DIR=tmp,
                       SIZE_BEFORE=str(size_before), SIZE_AFTER=str(size_after),
                       STALE_READS=str(stale_reads), FAIL_AFTER=str(fail_after), DELETED="70000000",
                       SEAWEEDFS_SKIP_ORPHAN_FSCK="1", VACUUM_VERIFY_DELAY_SECONDS="0",
                       VACUUM_VERIFY_ATTEMPTS="2")
            result = subprocess.run(["sh"], input=script, env=env, capture_output=True, text=True)
            return result, (Path(tmp) / "tries").read_text().count("x"), (Path(tmp) / "done2").exists()

    def test_volume_refilled_by_upload_is_skipped(self):
        result, tries, second_done = self.run_compaction(100000000, 90000000000)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("skipping volume 1: grew from 100000000 to 90000000000 bytes", result.stdout)
        self.assertIn("verified 1 compacted volume(s); skipped 1 refilled", result.stdout)
        self.assertEqual((tries, second_done), (1, True))

    def test_stuck_vacuum_still_fails(self):
        # Unchanged; grown but with real garbage left; negligible garbage without growth.
        for sizes in ((100000000, 100000000), (100000000, 200000000), (90000000000, 90000000000)):
            with self.subTest(sizes=sizes):
                result, tries, second_done = self.run_compaction(*sizes)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("volume 1 was not compacted", result.stderr)
                self.assertEqual((tries, second_done), (3, False))

    def test_late_compaction_is_not_skipped(self):
        result, tries, _ = self.run_compaction(100000000, 90000000000, stale_reads=1)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("verified 2 compacted volume(s); skipped 0 refilled", result.stdout)
        self.assertEqual(tries, 1)

    def test_failed_final_reading_does_not_skip(self):
        result, tries, second_done = self.run_compaction(100000000, 90000000000, fail_after=1)
        self.assertNotEqual(result.returncode, 0)
        self.assertNotIn("skipping volume", result.stdout)
        self.assertEqual((tries, second_done), (3, False))

    def test_seaweedfs_459_pascal_case_and_vol_status_json(self):
        manifest = Path(__file__).resolve().parents[1] / "manifests/seaweedfs-vacuum.yaml"
        script = textwrap.dedent(manifest.read_text().split("  vacuum.sh: |\n")[1].split("\n---")[0])
        with tempfile.TemporaryDirectory() as tmp:
            weed = Path(tmp) / "weed"
            weed.write_text("""#!/bin/sh
read first
if [ "$first" = volume.list ]; then
    echo "volume Id:1, Size:1000, ReplicaPlacement:000, Collection:, Version:3, Ttl:, FileCount:2, DeleteCount:1, DeletedByteCount:900, ReadOnly:false, ModifiedAtSecond:1798548000"
    echo "volume Id:2, Size:1000, ReplicaPlacement:000, Collection:, Version:3, Ttl:, FileCount:1, DeleteCount:0, DeletedByteCount:0, ReadOnly:true, ModifiedAtSecond:1798548000"
    exit 0
fi
read cmd
case "$cmd" in
    *"-volumeId 1") touch "$DIR/compacted1" ;;
esac
""")
            weed.chmod(0o700)
            wget = Path(tmp) / "wget"
            wget.write_text("""#!/bin/sh
if [ -f "$DIR/compacted1" ]; then
    rev1=5; del1=0
else
    rev1=4; del1=900
fi
printf '{"Volumes":{"DataCenters":{"DC":{"R":{"n":[{"Collection":"","ReplicaPlacement":{},"Ttl":{"Count":0,"Unit":0},"Size":1000,"DeletedByteCount":%s,"Id":1,"CompactRevision":%s,"ReadOnly":false,"ReadOnlyCanDelete":false},{"Collection":"","ReplicaPlacement":{},"Ttl":{"Count":0,"Unit":0},"Size":1000,"DeletedByteCount":500,"Id":2,"CompactRevision":4,"ReadOnly":true,"ReadOnlyCanDelete":false}]}}}}}' "$del1" "$rev1"
""")
            wget.chmod(0o700)
            env = dict(PATH=tmp + ":" + os.environ["PATH"], DIR=tmp,
                       SEAWEEDFS_SKIP_ORPHAN_FSCK="1", VACUUM_VERIFY_DELAY_SECONDS="0",
                       VACUUM_VERIFY_ATTEMPTS="2")
            result = subprocess.run(["sh"], input=script, env=env, capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("verified volume 1 compacted: revision 4->5, deleted_bytes 900->0", result.stdout)
            self.assertIn("verified 1 compacted volume(s); skipped 0 refilled", result.stdout)

