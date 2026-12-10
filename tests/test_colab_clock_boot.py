# SPDX-License-Identifier: Apache-2.0
"""Portable unit tests for adaptive_inference.colab.boot_state (zero skips)."""
from __future__ import annotations

from contextlib import closing
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest import mock

from adaptive_inference.colab.boot_state import (
    LINUX_BOOT_SOURCE,
    POSIX_CLOCK_ID,
    SNAPSHOT_MANIFEST_NAME,
    BoottimeClock,
    ClockRegressionError,
    NonLocalStorageError,
    SnapshotError,
    assert_local_posix_storage,
    boot_digest,
    classify_persist_dir,
    create_linux_budget,
    detect_mount_for_path,
    monotonic_boottime_s,
    observe_linux_boot,
    open_local_task_store,
    posix_execution_observation,
    reopen_linux_budget,
    restore_state_snapshot,
    sync_state_snapshot,
    tighten_linux_budget,
    verify_posix_clock,
)
from adaptive_inference.desktop.execution_budget import BudgetError
from adaptive_inference.task_store import TaskStore

NS = 1_000_000_000
UTC0 = 1_793_568_000 * NS

_SAMPLE_MOUNTS = """\
overlay / overlay rw,relatime,lowerdir=/a,upperdir=/b,workdir=/c 0 0
tmpfs /tmp tmpfs rw,nosuid,nodev,relatime 0 0
overlay /content overlay rw,relatime 0 0
drivefs /content/drive fuse.drivefs rw,nosuid,nodev,relatime,user_id=0,group_id=0 0 0
gcsfuse /mnt/gcs fuse.gcsfuse rw,relatime 0 0
10.0.0.5:/export /mnt/nfs nfs4 rw,relatime 0 0
"""


class BoottimeClockTests(unittest.TestCase):
    def test_boottime_clock_id_and_monotonicity_refusal(self):
        vals = iter([100.0, 100.5, 101.0, 101.25])
        self.assertEqual(verify_posix_clock(clock_gettime=lambda _cid: next(vals)), POSIX_CLOCK_ID)
        self.assertEqual(POSIX_CLOCK_ID, "linux-boottime-seconds-v1")

        clock = BoottimeClock(
            clock_gettime=lambda _cid: next(vals),
            utc_now_ns=lambda: UTC0 + 10 * NS,
        )
        self.assertEqual(clock.now(), 101.0)
        self.assertEqual(clock.now(), 101.25)

        for bad in (-0.1, float("nan"), float("inf"), True, "10.0"):
            with self.subTest(bad=bad), self.assertRaises(ClockRegressionError):
                monotonic_boottime_s(clock_gettime=lambda _cid, v=bad: v)

        with self.assertRaises(ClockRegressionError):
            monotonic_boottime_s(previous=50.0, clock_gettime=lambda _cid: 49.999)

        regressing = BoottimeClock(clock_gettime=lambda _cid: 99.0)
        self.assertEqual(regressing.now(), 99.0)
        regressing._clock_gettime = lambda _cid: 98.5
        with self.assertRaises(ClockRegressionError):
            regressing.now()

        # Regression inside bracket (after < before) must also be refused.
        seq = iter([200.0, 199.5])
        with self.assertRaises(ClockRegressionError):
            posix_execution_observation(utc_now_ns=lambda: UTC0, clock_gettime=lambda _cid: next(seq))


class BootObservationAndBudgetTests(unittest.TestCase):
    def _write_proc(self, proc_root: Path, *, boot_id: str, btime: int, cgroup: str) -> None:
        (proc_root / "sys" / "kernel" / "random").mkdir(parents=True, exist_ok=True)
        (proc_root / "self").mkdir(parents=True, exist_ok=True)
        (proc_root / "sys" / "kernel" / "random" / "boot_id").write_text(boot_id + "\n", encoding="utf-8")
        (proc_root / "stat").write_text(
            "cpu  100 0 50 1000 0 0 0 0 0 0\n"
            f"btime {btime}\n"
            "processes 42\n",
            encoding="utf-8",
        )
        (proc_root / "self" / "cgroup").write_text(f"0::{cgroup}\n", encoding="utf-8")

    def test_observe_linux_boot_and_budget_tightening_across_boot_change(self):
        with tempfile.TemporaryDirectory() as tmp:
            proc_a = Path(tmp) / "proc_a"
            proc_b = Path(tmp) / "proc_b"
            self._write_proc(
                proc_a,
                boot_id="11111111-2222-4333-8444-555555555555",
                btime=1793560000,
                cgroup="/../../jupyter-children",
            )
            self._write_proc(
                proc_b,
                boot_id="aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee",
                btime=1793568300,
                cgroup="/../../jupyter-children",
            )

            boot_a = observe_linux_boot(
                proc_root=proc_a,
                environ={"COLAB_RELEASE_TAG": "release-colab-20261201"},
                hostname_fn=lambda: "colab-l4-vm",
            )
            boot_b = observe_linux_boot(
                proc_root=proc_b,
                environ={"COLAB_RELEASE_TAG": "release-colab-20261201"},
                hostname_fn=lambda: "colab-l4-vm",
            )
            self.assertEqual(boot_a["source"], LINUX_BOOT_SOURCE)
            self.assertEqual(boot_a["btime"], 1793560000)
            self.assertEqual(boot_a["colab_release_tag"], "release-colab-20261201")
            self.assertNotEqual(boot_digest(boot_a), boot_digest(boot_b))

            obs0 = {"utc_ns": UTC0, "qpc_before": 100.0, "qpc_after": 102.0}
            budget = create_linux_budget(boot_info=boot_a, deadline=1000.0, observation=obs0)
            self.assertEqual(budget["remaining_cap_ns"], 898 * NS)

            # Unclean restart across changed boot_id is refused.
            obs_reopen = {"utc_ns": UTC0 + 300 * NS, "qpc_before": 10.0, "qpc_after": 12.0}
            with self.assertRaisesRegex(BudgetError, "clean Stop"):
                reopen_linux_budget(budget, boot_info=boot_b, observation=obs_reopen)

            # Clean stop on boot_a, then reopen after boot_id changed to boot_b tightens budget.
            obs_stop = {"utc_ns": UTC0 + 200 * NS, "qpc_before": 300.0, "qpc_after": 302.0}
            stopped = tighten_linux_budget(budget, boot_info=boot_a, observation=obs_stop)
            self.assertTrue(stopped["clean_stop"])
            self.assertEqual(stopped["remaining_cap_ns"], 698 * NS)

            reopened = reopen_linux_budget(stopped, boot_info=boot_b, observation=obs_reopen)
            self.assertEqual(reopened["episode"]["index"], 1)
            self.assertEqual(reopened["episode"]["boot_id"], boot_digest(boot_b))
            self.assertEqual(reopened["episode"]["deadline"], 608.0)
            self.assertEqual(reopened["remaining_cap_ns"], 596 * NS)
            self.assertFalse(reopened["clean_stop"])


class FuseGuardAndSnapshotTests(unittest.TestCase):
    def test_fuse_mount_detection_and_refusal_for_live_task_store(self):
        with tempfile.TemporaryDirectory() as tmp:
            mounts = Path(tmp) / "mounts"
            mounts.write_text(_SAMPLE_MOUNTS, encoding="utf-8")

            local_info = detect_mount_for_path("/content/adaptive_state", proc_mounts_path=mounts)
            self.assertFalse(local_info.is_fuse)
            self.assertTrue(local_info.is_local_posix)
            self.assertEqual(local_info.fstype, "overlay")

            assert_local_posix_storage("/content/adaptive_state/task.sqlite3", proc_mounts_path=mounts)
            assert_local_posix_storage("/tmp/adaptive_state/task.sqlite3", proc_mounts_path=mounts)

            tmp_class = classify_persist_dir("/tmp/adaptive_persist", proc_mounts_path=mounts)
            self.assertEqual(tmp_class["persistence"], "ephemeral")
            drive_class = classify_persist_dir("/content/drive/MyDrive/adaptive", proc_mounts_path=mounts)
            self.assertTrue(drive_class["is_fuse"])
            self.assertEqual(drive_class["persistence"], "persistent")

            for remote_path in (
                "/content/drive/MyDrive/adaptive/task.sqlite3",
                "/content/local/../drive/MyDrive/adaptive/task.sqlite3",
                "//content/local/../drive/MyDrive/adaptive/task.sqlite3",
                Path("/content/local/../drive/MyDrive/adaptive/task.sqlite3"),
                "/mnt/gcs/bucket/task.sqlite3",
                "/mnt/nfs/shared/task.sqlite3",
            ):
                with self.subTest(remote_path=remote_path), self.assertRaises(NonLocalStorageError):
                    open_local_task_store(remote_path, proc_mounts_path=mounts)

            # Even if /proc/mounts claims overlay, statfs returning fuseblk must still refuse.
            with self.assertRaises(NonLocalStorageError):
                assert_local_posix_storage(
                    "/content/state",
                    proc_mounts_path=mounts,
                    statfs_fn=lambda _p: "fuseblk",
                )

    def test_atomic_sqlite_backup_snapshot_sync_and_restore_survives_reset(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            local_dir = root / "local_state"
            persist_dir = root / "persist_drive"
            local_dir.mkdir()

            store = open_local_task_store(local_dir / "task.sqlite3")
            created = store.create("task-1", "Compile C++ module and verify stdout", max_attempts=4, metadata={"env": "t4"})
            with store.claim("task-1", expected_revision=created.revision, owner_id="colab-host") as owned:
                next_state = dict(owned.checkpoint.state)
                next_state["output"] = "partial-output"
                owned.save_checkpoint(next_state, expected_revision=owned.checkpoint.revision)

            (local_dir / "plan.json").write_text('{"task_id":"task-1"}\n', encoding="utf-8")
            # Transient lock/tmp files must never be copied into snapshot.
            (local_dir / "stale.tmp").write_text("ignore", encoding="utf-8")

            snap_meta = sync_state_snapshot(local_dir, persist_dir, utc_now_ns=lambda: 123456789)
            gen_dir = Path(snap_meta["snapshot_dir"])
            self.assertTrue((gen_dir / SNAPSHOT_MANIFEST_NAME).is_file())
            self.assertIn("task.sqlite3", snap_meta["files"])
            self.assertEqual(snap_meta["files"]["task.sqlite3"]["kind"], "sqlite")
            self.assertIn("plan.json", snap_meta["files"])
            self.assertNotIn("stale.tmp", snap_meta["files"])
            self.assertNotIn("task.sqlite3.init.lock", snap_meta["files"])

            # Simulate fresh runtime local disk restore.
            restored_dir = root / "fresh_local_state"
            restored_meta = restore_state_snapshot(persist_dir, restored_dir)
            self.assertEqual(sorted(restored_meta["restored_files"]), ["plan.json", "task.sqlite3"])
            self.assertEqual((restored_dir / "plan.json").read_text(encoding="utf-8"), '{"task_id":"task-1"}\n')

            restored_store = open_local_task_store(restored_dir / "task.sqlite3")
            loaded = restored_store.load("task-1")
            self.assertEqual(loaded.prompt, "Compile C++ module and verify stdout")
            self.assertEqual(loaded.state["output"], "partial-output")
            self.assertEqual(len(restored_store.history("task-1")), 3)

    def test_corrupt_or_truncated_snapshot_is_refused_without_clobbering_local_dir(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            local_dir = root / "local_state"
            persist_dir = root / "persist_drive"
            local_dir.mkdir()

            store = open_local_task_store(local_dir / "task.sqlite3")
            store.create("task-1", "Keep safe")
            (local_dir / "plan.json").write_text('{"v":1}\n', encoding="utf-8")
            snap_meta = sync_state_snapshot(local_dir, persist_dir, utc_now_ns=lambda: 200)
            gen_dir = Path(snap_meta["snapshot_dir"])

            # Prepare an existing good file in target local_dir to verify no clobber on refusal.
            target_dir = root / "existing_local"
            target_dir.mkdir()
            (target_dir / "plan.json").write_text('{"v":"intact"}\n', encoding="utf-8")

            # Case 1: Truncated SQLite file in snapshot -> SHA/size mismatch refusal.
            snap_db = gen_dir / "task.sqlite3"
            original_db_bytes = snap_db.read_bytes()
            snap_db.write_bytes(original_db_bytes[:128])
            with self.assertRaises(SnapshotError):
                restore_state_snapshot(persist_dir, target_dir)
            self.assertEqual((target_dir / "plan.json").read_text(encoding="utf-8"), '{"v":"intact"}\n')

            # Case 2: Even if manifest SHA/size were rewritten to match corrupt SQLite bytes,
            # PRAGMA quick_check must refuse it.
            import hashlib
            manifest_path = gen_dir / SNAPSHOT_MANIFEST_NAME
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            corrupt_bytes = b"not-a-valid-sqlite-database" * 10
            snap_db.write_bytes(corrupt_bytes)
            manifest["files"]["task.sqlite3"]["size"] = len(corrupt_bytes)
            manifest["files"]["task.sqlite3"]["sha256"] = hashlib.sha256(corrupt_bytes).hexdigest()
            manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
            with self.assertRaises(SnapshotError):
                restore_state_snapshot(persist_dir, target_dir)
            self.assertEqual((target_dir / "plan.json").read_text(encoding="utf-8"), '{"v":"intact"}\n')

            # Case 3: Corrupt LATEST pointer.
            (persist_dir / "LATEST").write_text("../escape\n", encoding="utf-8")
            with self.assertRaises(SnapshotError):
                restore_state_snapshot(persist_dir, target_dir)

            # Verify valid sqlite3 connection check works after good restore too.
            sync_state_snapshot(local_dir, persist_dir, utc_now_ns=lambda: 300)
            restore_state_snapshot(persist_dir, target_dir)
            with closing(sqlite3.connect(target_dir / "task.sqlite3")) as conn:
                self.assertEqual(conn.execute("PRAGMA quick_check").fetchone()[0], "ok")

    def test_mount_detection_portable_darwin_fallback_and_strict_fail_closed(self):
        with tempfile.TemporaryDirectory() as tmp:
            missing = Path(tmp) / "missing-proc-mounts"
            mounts = Path(tmp) / "mounts"
            mounts.write_text(_SAMPLE_MOUNTS, encoding="utf-8")

            # Explicit nonexistent custom proc_mounts_path must fail closed on every OS.
            tmp_path = Path(tmp)
            for fake_platform in ("linux", "darwin", "win32"):
                with (
                    self.subTest(custom_missing=fake_platform),
                    mock.patch("adaptive_inference.colab.boot_state.sys.platform", fake_platform),
                    self.assertRaises(NonLocalStorageError),
                ):
                    detect_mount_for_path(tmp_path, proc_mounts_path=missing)

            # Linux with missing default /proc/mounts must strictly fail closed.
            with (
                mock.patch("adaptive_inference.colab.boot_state.sys.platform", "linux"),
                mock.patch.object(Path, "is_file", return_value=False),
                self.assertRaises(NonLocalStorageError),
            ):
                detect_mount_for_path("/content/adaptive_state")

            # macOS (darwin) with missing default /proc/mounts falls back cleanly.
            fake_ephemeral = Path("/private/var/folders/q2/abc/T/persist_dir")
            with (
                mock.patch("adaptive_inference.colab.boot_state.sys.platform", "darwin"),
                mock.patch.object(Path, "is_file", return_value=False),
                mock.patch.object(Path, "resolve", return_value=fake_ephemeral),
            ):
                info = detect_mount_for_path(fake_ephemeral)
                self.assertEqual(info.fstype, "darwin-local")
                self.assertFalse(info.is_fuse)
                self.assertTrue(info.is_local_posix)
                self.assertEqual(info.persistence, "ephemeral")

            # macOS persistent path (outside /tmp and /var/folders) classifies as persistent.
            fake_persist = Path("/Users/runner/adaptive_persist")
            with (
                mock.patch("adaptive_inference.colab.boot_state.sys.platform", "darwin"),
                mock.patch.object(Path, "is_file", return_value=False),
                mock.patch.object(Path, "resolve", return_value=fake_persist),
            ):
                pinfo = detect_mount_for_path(fake_persist)
                self.assertEqual(pinfo.fstype, "darwin-local")
                self.assertEqual(pinfo.persistence, "persistent")

            # macOS synthetic Linux /proc/mounts matches /tmp without host symlink rewrite.
            with mock.patch("adaptive_inference.colab.boot_state.sys.platform", "darwin"):
                tmp_info = classify_persist_dir("/tmp/adaptive_persist", proc_mounts_path=mounts)
                self.assertEqual(tmp_info["fstype"], "tmpfs")
                self.assertEqual(tmp_info["persistence"], "ephemeral")
                with self.assertRaises(NonLocalStorageError):
                    assert_local_posix_storage("/content/local/../drive/MyDrive/db", proc_mounts_path=mounts)

    def test_sync_state_snapshot_excludes_transient_control_secrets(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            local_dir = root / "local"
            persist_dir = root / "persist"
            local_dir.mkdir()
            (local_dir / "control.token").write_text("ephemeral-secret-token\n", encoding="utf-8")
            (local_dir / "control-state.json").write_text('{"host_pid": 999}\n', encoding="utf-8")
            (local_dir / "host.lock").write_text("", encoding="utf-8")
            (local_dir / "runtime-owner.json").write_text('{"owner_id": "stale"}\n', encoding="utf-8")
            (local_dir / "colab-profile.json").write_text('{"tier": "t4"}\n', encoding="utf-8")
            store = TaskStore(local_dir / "tasks.sqlite3")
            store.create("t-snap", "Keep durable state only", max_attempts=2)

            meta = sync_state_snapshot(
                local_dir,
                persist_dir,
                statfs_fn=lambda _p: "overlay",
                utc_now_ns=lambda: 987654321,
            )
            self.assertIn("tasks.sqlite3", meta["files"])
            self.assertIn("colab-profile.json", meta["files"])
            self.assertNotIn("control.token", meta["files"])
            self.assertNotIn("control-state.json", meta["files"])
            self.assertNotIn("host.lock", meta["files"])
            self.assertNotIn("runtime-owner.json", meta["files"])
            snap_dir = Path(meta["snapshot_dir"])
            self.assertFalse((snap_dir / "control.token").exists())
            self.assertFalse((snap_dir / "control-state.json").exists())
            self.assertFalse((snap_dir / "host.lock").exists())
            self.assertFalse((snap_dir / "runtime-owner.json").exists())


if __name__ == "__main__":
    unittest.main()
