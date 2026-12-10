# SPDX-License-Identifier: Apache-2.0
"""Linux CLOCK_BOOTTIME, boot/container identity, budget bridge, and FUSE-safe snapshots.

Linux & SQLite API references (no external code copied):
- clock_gettime(2) CLOCK_BOOTTIME:
  https://man7.org/linux/man-pages/man2/clock_gettime.2.html
- proc(5) (/proc/sys/kernel/random/boot_id, /proc/stat btime, /proc/mounts, /proc/self/cgroup):
  https://man7.org/linux/man-pages/man5/proc.5.html
- SQLite Online Backup API (sqlite3.Connection.backup):
  https://www.sqlite.org/backup.html
  https://docs.python.org/3/library/sqlite3.html#sqlite3.Connection.backup

`src/adaptive_inference/execution_clock.py` remains completely untouched for
Windows QPC lineage compatibility. Linux execution uses `POSIX_CLOCK_ID` here
while reusing the pure Fraction arithmetic in `desktop/execution_budget.py`.
"""
from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass
import hashlib
import json
import math
import os
from pathlib import Path
import posixpath
import re
import shutil
import socket
import sqlite3
import sys
import time
from typing import Any, Callable
import uuid

from adaptive_inference.desktop.execution_budget import (
    MAX_SECONDS,
    create_budget,
    reopen_budget,
    tighten_budget,
)
from adaptive_inference.task_store import TaskStore

POSIX_CLOCK_ID = "linux-boottime-seconds-v1"
LINUX_BOOT_SOURCE = "linux-proc-boot_id-btime.v1"
SNAPSHOT_SCHEMA = "adaptive_inference.colab_state_snapshot.v1"
SNAPSHOT_MANIFEST_NAME = "snapshot-manifest.json"
_SQLITE_MAGIC = b"SQLite format 3\x00"
_SQLITE_SUFFIXES = (".sqlite", ".sqlite3", ".db")
_TRANSIENT_SUFFIXES = ("-journal", "-wal", "-shm", ".lock", ".tmp")
_FUSE_PREFIXES = ("fuse.", "fuseblk")
_NON_LOCAL_FSTYPES = {
    "fuse",
    "fuseblk",
    "9p",
    "nfs",
    "nfs4",
    "cifs",
    "smb3",
    "sshfs",
    "gcsfuse",
    "drivefs",
    "ceph",
    "glusterfs",
    "afs",
}
_LOCAL_POSIX_FSTYPES = {
    "ext2",
    "ext3",
    "ext4",
    "ext2/ext3",
    "xfs",
    "btrfs",
    "tmpfs",
    "ramfs",
    "overlay",
    "overlayfs",
    "zfs",
    "f2fs",
    "jfs",
    "reiserfs",
    "ntfs-local",
    "darwin-local",
}
_DEFAULT_PROC_MOUNTS = Path("/proc/mounts")
_EPHEMERAL_FSTYPES = {"tmpfs", "ramfs"}


class ClockRegressionError(RuntimeError):
    """Raised when CLOCK_BOOTTIME fails validation or moves backwards."""


class NonLocalStorageError(RuntimeError):
    """Raised when live SQLite DELETE-journal storage targets FUSE or non-local FS."""


class SnapshotError(RuntimeError):
    """Raised when state snapshot backup or restore integrity checks fail."""


def _validate_boottime_value(value: Any, *, previous: float | None = None) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ClockRegressionError(f"CLOCK_BOOTTIME reading must be finite numeric, got {value!r}")
    numeric = float(value)
    if numeric < 0.0:
        raise ClockRegressionError(f"CLOCK_BOOTTIME reading must be non-negative, got {numeric!r}")
    if previous is not None and numeric < previous:
        raise ClockRegressionError(
            f"CLOCK_BOOTTIME regressed ({previous!r} -> {numeric!r})"
        )
    return numeric


def monotonic_boottime_s(
    *,
    previous: float | None = None,
    clock_gettime: Callable[[int], float] | None = None,
) -> float:
    """Read Linux CLOCK_BOOTTIME seconds with finite & monotonicity validation."""
    if clock_gettime is None:
        clock_id = getattr(time, "CLOCK_BOOTTIME", None)
        getter = getattr(time, "clock_gettime", None)
        if clock_id is None or getter is None:
            raise RuntimeError("Linux time.CLOCK_BOOTTIME is required")
        raw = getter(clock_id)
    else:
        clock_id = getattr(time, "CLOCK_BOOTTIME", 7)
        raw = clock_gettime(clock_id)
    return _validate_boottime_value(raw, previous=previous)


def verify_posix_clock(*, clock_gettime: Callable[[int], float] | None = None) -> str:
    """Verify CLOCK_BOOTTIME availability, finiteness, and non-regression."""
    first = monotonic_boottime_s(clock_gettime=clock_gettime)
    monotonic_boottime_s(previous=first, clock_gettime=clock_gettime)
    return POSIX_CLOCK_ID


def posix_execution_observation(
    *,
    utc_now_ns: Callable[[], int] | None = None,
    clock_gettime: Callable[[int], float] | None = None,
    previous: float | None = None,
) -> dict[str, Any]:
    """Bracket adjustable UTC with CLOCK_BOOTTIME in execution_budget format."""
    before = monotonic_boottime_s(previous=previous, clock_gettime=clock_gettime)
    utc_ns = time.time_ns() if utc_now_ns is None else utc_now_ns()
    if isinstance(utc_ns, bool) or not isinstance(utc_ns, int) or utc_ns <= 0:
        raise ValueError(f"UTC observation must be a positive integer nanosecond timestamp, got {utc_ns!r}")
    after = monotonic_boottime_s(previous=before, clock_gettime=clock_gettime)
    return {"utc_ns": utc_ns, "qpc_before": before, "qpc_after": after}


class BoottimeClock:
    """Stateful monotonic CLOCK_BOOTTIME tracker that refuses any regression."""

    def __init__(
        self,
        *,
        clock_gettime: Callable[[int], float] | None = None,
        utc_now_ns: Callable[[], int] | None = None,
    ) -> None:
        self._clock_gettime = clock_gettime
        self._utc_now_ns = utc_now_ns
        self._last_s: float | None = None

    @property
    def last_s(self) -> float | None:
        return self._last_s

    def now(self) -> float:
        value = monotonic_boottime_s(previous=self._last_s, clock_gettime=self._clock_gettime)
        self._last_s = value
        return value

    def observation(self) -> dict[str, Any]:
        obs = posix_execution_observation(
            utc_now_ns=self._utc_now_ns,
            clock_gettime=self._clock_gettime,
            previous=self._last_s,
        )
        self._last_s = obs["qpc_after"]
        return obs


def _parse_proc_stat_btime(raw: str) -> int:
    for line in raw.splitlines():
        if line.startswith("btime "):
            parts = line.split()
            if len(parts) == 2 and parts[1].isdigit():
                btime = int(parts[1])
                if btime > 0:
                    return btime
    raise ValueError("Valid positive btime entry not found in /proc/stat")


def _read_self_cgroup(proc_root: Path) -> str | None:
    cgroup_file = proc_root / "self" / "cgroup"
    if not cgroup_file.is_file():
        return None
    raw = cgroup_file.read_text(encoding="utf-8", errors="replace")
    fallback: str | None = None
    for line in raw.splitlines():
        line = line.strip()
        if not line:
            continue
        parts = line.split(":", 2)
        if len(parts) != 3:
            continue
        if parts[0] == "0" and parts[1] == "":
            return parts[2]
        if fallback is None:
            fallback = parts[2]
    return fallback


def observe_linux_boot(
    *,
    proc_root: Path | str = Path("/proc"),
    environ: dict[str, str] | None = None,
    hostname_fn: Callable[[], str] | None = None,
) -> dict[str, Any]:
    """Observe Linux boot_id, /proc/stat btime, hostname, and Colab/cgroup markers."""
    root = Path(proc_root)
    raw_boot_id = (root / "sys" / "kernel" / "random" / "boot_id").read_text(encoding="utf-8").strip()
    parsed_uuid = str(uuid.UUID(raw_boot_id))
    btime = _parse_proc_stat_btime((root / "stat").read_text(encoding="utf-8", errors="replace"))
    hostname = (hostname_fn or socket.gethostname)().strip()
    env = os.environ if environ is None else environ
    colab_tag = env.get("COLAB_RELEASE_TAG")
    if isinstance(colab_tag, str):
        colab_tag = colab_tag.strip() or None
    else:
        colab_tag = None
    cgroup = _read_self_cgroup(root)
    return validate_linux_boot(
        {
            "source": LINUX_BOOT_SOURCE,
            "boot_id": parsed_uuid,
            "btime": btime,
            "hostname": hostname,
            "colab_release_tag": colab_tag,
            "cgroup": cgroup,
        }
    )


def validate_linux_boot(value: Any) -> dict[str, Any]:
    """Validate an observed Linux boot record."""
    expected_keys = {"source", "boot_id", "btime", "hostname", "colab_release_tag", "cgroup"}
    if type(value) is not dict or set(value) != expected_keys:
        raise ValueError("A recognized Linux boot observation is required")
    if value["source"] != LINUX_BOOT_SOURCE:
        raise ValueError("Unsupported Linux boot observation source")
    if type(value["boot_id"]) is not str:
        raise ValueError("Linux boot_id must be a UUID string")
    parsed_uuid = str(uuid.UUID(value["boot_id"]))
    if parsed_uuid != value["boot_id"].lower():
        raise ValueError("Linux boot_id must be canonical lowercase UUID")
    if type(value["btime"]) is not int or value["btime"] <= 0:
        raise ValueError("Linux btime must be a positive integer")
    if type(value["hostname"]) is not str or not value["hostname"].strip() or len(value["hostname"]) > 255:
        raise ValueError("Linux hostname must be a non-empty string <= 255 chars")
    if value["colab_release_tag"] is not None and (
        type(value["colab_release_tag"]) is not str or not value["colab_release_tag"]
    ):
        raise ValueError("colab_release_tag must be None or a non-empty string")
    if value["cgroup"] is not None and type(value["cgroup"]) is not str:
        raise ValueError("cgroup must be None or a string")
    return deepcopy(value)


def boot_digest(boot_info: dict[str, Any]) -> str:
    """Deterministic SHA-256 hex digest of a validated Linux boot observation."""
    validated = validate_linux_boot(boot_info)
    raw = json.dumps(validated, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def create_linux_budget(
    *,
    boot_info: dict[str, Any],
    deadline: float,
    observation: dict[str, Any] | None = None,
    max_seconds: int = MAX_SECONDS,
    clock_gettime: Callable[[int], float] | None = None,
) -> dict[str, Any]:
    """Wrap execution_budget.create_budget using validated Linux boot_id and CLOCK_BOOTTIME."""
    obs = (
        posix_execution_observation(clock_gettime=clock_gettime)
        if observation is None
        else deepcopy(observation)
    )
    return create_budget(
        boot_id=boot_digest(boot_info),
        deadline=deadline,
        observation=obs,
        max_seconds=max_seconds,
    )


def tighten_linux_budget(
    budget: dict[str, Any],
    *,
    boot_info: dict[str, Any],
    observation: dict[str, Any] | None = None,
    clock_gettime: Callable[[int], float] | None = None,
) -> dict[str, Any]:
    """Wrap execution_budget.tighten_budget on clean Stop."""
    obs = (
        posix_execution_observation(clock_gettime=clock_gettime)
        if observation is None
        else deepcopy(observation)
    )
    return tighten_budget(budget, boot_id=boot_digest(boot_info), observation=obs)


def reopen_linux_budget(
    budget: dict[str, Any],
    *,
    boot_info: dict[str, Any],
    observation: dict[str, Any] | None = None,
    clock_gettime: Callable[[int], float] | None = None,
) -> dict[str, Any]:
    """Wrap execution_budget.reopen_budget across same-boot or changed-boot restarts."""
    obs = (
        posix_execution_observation(clock_gettime=clock_gettime)
        if observation is None
        else deepcopy(observation)
    )
    return reopen_budget(budget, boot_id=boot_digest(boot_info), observation=obs)


@dataclass(frozen=True, slots=True)
class MountInfo:
    """Classified filesystem mount entry for a target path."""

    mount_point: str
    fstype: str
    source: str
    options: tuple[str, ...]
    is_fuse: bool
    is_local_posix: bool
    persistence: str


def _unescape_proc_mount_field(value: str) -> str:
    return re.sub(r"\\([0-7]{3})", lambda m: chr(int(m.group(1), 8)), value)


def parse_proc_mounts(raw: str) -> list[dict[str, Any]]:
    """Parse /proc/mounts into [{source, mount_point, fstype, options}, ...]."""
    entries: list[dict[str, Any]] = []
    for line in raw.splitlines():
        line = line.strip()
        if not line:
            continue
        parts = line.split()
        if len(parts) < 4:
            continue
        entries.append(
            {
                "source": _unescape_proc_mount_field(parts[0]),
                "mount_point": _unescape_proc_mount_field(parts[1]),
                "fstype": parts[2].lower(),
                "options": tuple(parts[3].split(",")),
            }
        )
    return entries


def _classify_fstype(fstype: str, source: str = "", mount_point: str = "") -> tuple[bool, bool, str]:
    ft = (fstype or "").strip().lower()
    src = (source or "").strip().lower()
    mp = (mount_point or "").strip()

    is_fuse = (
        ft == "fuse"
        or ft.startswith(_FUSE_PREFIXES)
        or "drivefs" in ft
        or "drivefs" in src
        or "gcsfuse" in ft
        or "gcsfuse" in src
    )
    if is_fuse or ft in _NON_LOCAL_FSTYPES:
        return True if is_fuse else False, False, "persistent" if ("drivefs" in ft or "drivefs" in src or "gcsfuse" in ft) else "network-or-fuse"

    is_local = ft in _LOCAL_POSIX_FSTYPES
    if ft in _EPHEMERAL_FSTYPES or mp == "/tmp" or mp.startswith("/tmp/") or mp.startswith("/dev/shm"):
        persistence = "ephemeral"
    elif is_local:
        persistence = "persistent"
    else:
        persistence = "unknown"
    return False, is_local, persistence


def _match_mount_entry(target_posix: str, entries: list[dict[str, Any]]) -> dict[str, Any] | None:
    best: dict[str, Any] | None = None
    best_len = -1
    norm_target = target_posix.rstrip("/") or "/"
    for entry in entries:
        mp = entry["mount_point"].rstrip("/") or "/"
        if mp == "/" or norm_target == mp or norm_target.startswith(mp + "/"):
            if len(mp) > best_len:
                best = entry
                best_len = len(mp)
    return best


def _normalize_mount_candidate(path: Path | str) -> tuple[Path, str]:
    raw_input = str(path)
    target = Path(path).expanduser()
    is_posix_rooted = raw_input.startswith("/") or (
        os.name == "nt" and target.drive == "" and raw_input.startswith("\\")
    )
    if is_posix_rooted:
        posix_raw = raw_input.replace("\\", "/") if os.name == "nt" else raw_input
        if sys.platform.startswith("linux"):
            try:
                normed = Path(posix_raw).resolve().as_posix()
            except (OSError, RuntimeError) as exc:
                raise NonLocalStorageError(
                    f"Unable to resolve POSIX path {raw_input!r} for mount verification: {exc}"
                ) from exc
        else:
            normed = posixpath.normpath(posix_raw)
        if normed.startswith("//"):
            normed = "/" + normed.lstrip("/")
        return target, normed
    try:
        resolved = target.resolve()
    except (OSError, RuntimeError) as exc:
        raise NonLocalStorageError(
            f"Unable to resolve path {raw_input!r} for mount verification: {exc}"
        ) from exc
    return target, resolved.as_posix()


def detect_mount_for_path(
    path: Path | str,
    *,
    proc_mounts_path: Path | str = Path("/proc/mounts"),
    statfs_fn: Callable[[Path], str] | None = None,
) -> MountInfo:
    """Detect whether `path` sits on a local POSIX filesystem or FUSE/non-local mount."""
    target, posix_candidate = _normalize_mount_candidate(path)

    mounts_file = Path(proc_mounts_path)
    if mounts_file.is_file():
        entries = parse_proc_mounts(mounts_file.read_text(encoding="utf-8", errors="replace"))
        matched = _match_mount_entry(posix_candidate, entries)
        if matched is not None:
            is_fuse, is_local, persistence = _classify_fstype(
                matched["fstype"], matched["source"], matched["mount_point"]
            )
            # Optional cross-check via stat -f -c %T if provided
            if statfs_fn is not None:
                statfs_type = statfs_fn(target).strip().lower()
                sf_fuse, sf_local, _ = _classify_fstype(statfs_type, matched["source"], matched["mount_point"])
                if sf_fuse or not sf_local:
                    is_fuse = is_fuse or sf_fuse
                    is_local = False
            return MountInfo(
                mount_point=matched["mount_point"],
                fstype=matched["fstype"],
                source=matched["source"],
                options=matched["options"],
                is_fuse=is_fuse,
                is_local_posix=is_local,
                persistence=persistence,
            )

    if statfs_fn is not None:
        statfs_type = statfs_fn(target).strip().lower()
        is_fuse, is_local, persistence = _classify_fstype(statfs_type, "", posix_candidate)
        return MountInfo(
            mount_point=posix_candidate,
            fstype=statfs_type,
            source="statfs",
            options=(),
            is_fuse=is_fuse,
            is_local_posix=is_local,
            persistence=persistence,
        )

    default_mounts = mounts_file == _DEFAULT_PROC_MOUNTS
    if default_mounts and sys.platform == "win32":
        resolved = target.resolve()
        return MountInfo(
            mount_point=resolved.anchor or str(resolved),
            fstype="ntfs-local",
            source="local",
            options=(),
            is_fuse=False,
            is_local_posix=True,
            persistence="ephemeral" if "temp" in str(resolved).lower() else "persistent",
        )

    if default_mounts and sys.platform == "darwin":
        resolved = target.resolve()
        resolved_str = resolved.as_posix()
        is_ephemeral = resolved_str in ("/tmp", "/private/tmp") or resolved_str.startswith(
            ("/tmp/", "/private/tmp/", "/var/folders/", "/private/var/folders/")
        )
        return MountInfo(
            mount_point="/",
            fstype="darwin-local",
            source="local",
            options=(),
            is_fuse=False,
            is_local_posix=True,
            persistence="ephemeral" if is_ephemeral else "persistent",
        )

    raise NonLocalStorageError(f"Unable to verify mount type for {path!s}: {mounts_file} unavailable")


def assert_local_posix_storage(
    path: Path | str,
    *,
    proc_mounts_path: Path | str = Path("/proc/mounts"),
    statfs_fn: Callable[[Path], str] | None = None,
) -> MountInfo:
    """Refuse FUSE or non-local mounts for live TaskStore/SessionDB SQLite files."""
    info = detect_mount_for_path(path, proc_mounts_path=proc_mounts_path, statfs_fn=statfs_fn)
    if info.is_fuse or not info.is_local_posix:
        raise NonLocalStorageError(
            f"Live SQLite DELETE-journal store cannot run on FUSE/non-local mount "
            f"{info.mount_point!r} (fstype={info.fstype!r}, source={info.source!r}); "
            f"keep live DB on local POSIX storage and sync via --persist-dir"
        )
    return info


def classify_persist_dir(
    path: Path | str,
    *,
    proc_mounts_path: Path | str = Path("/proc/mounts"),
    statfs_fn: Callable[[Path], str] | None = None,
) -> dict[str, Any]:
    """Classify --persist-dir as persistent vs ephemeral and flag FUSE backing."""
    info = detect_mount_for_path(path, proc_mounts_path=proc_mounts_path, statfs_fn=statfs_fn)
    return {
        "path": str(Path(path).expanduser()),
        "mount_point": info.mount_point,
        "fstype": info.fstype,
        "source": info.source,
        "is_fuse": info.is_fuse,
        "is_local_posix": info.is_local_posix,
        "persistence": info.persistence,
    }


def open_local_task_store(
    path: Path | str,
    *,
    proc_mounts_path: Path | str = Path("/proc/mounts"),
    statfs_fn: Callable[[Path], str] | None = None,
) -> TaskStore:
    """Guard against FUSE/non-local mounts before opening TaskStore."""
    assert_local_posix_storage(path, proc_mounts_path=proc_mounts_path, statfs_fn=statfs_fn)
    target = Path(path).expanduser().resolve()
    return TaskStore(target)


def _sha256_file(path: Path) -> tuple[str, int]:
    h = hashlib.sha256()
    size = 0
    with path.open("rb") as stream:
        while True:
            chunk = stream.read(64 * 1024)
            if not chunk:
                break
            h.update(chunk)
            size += len(chunk)
    return h.hexdigest(), size


def _is_sqlite_file(path: Path) -> bool:
    if path.suffix.lower() in _SQLITE_SUFFIXES:
        return True
    try:
        with path.open("rb") as stream:
            return stream.read(len(_SQLITE_MAGIC)) == _SQLITE_MAGIC
    except OSError:
        return False


_TRANSIENT_SNAPSHOT_FILENAMES: frozenset[str] = frozenset(
    {
        "control.token",
        "control-state.json",
        "host.lock",
        "runtime-owner.json",
    }
)


def _is_skipped_snapshot_entry(rel_posix: str, name: str) -> bool:
    if name.startswith(".staging-") or name.startswith(".restore-staging-") or name.startswith(".adaptive-"):
        return True
    if any(name.endswith(suffix) for suffix in _TRANSIENT_SUFFIXES):
        return True
    if name == SNAPSHOT_MANIFEST_NAME or name in _TRANSIENT_SNAPSHOT_FILENAMES:
        return True
    return False


def _sqlite_backup_and_check(src: Path, dst: Path) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    src_conn: sqlite3.Connection | None = None
    dst_conn: sqlite3.Connection | None = None
    try:
        src_conn = sqlite3.connect(src.resolve().as_uri() + "?mode=ro", uri=True, timeout=5)
        dst_conn = sqlite3.connect(dst, timeout=5)
        src_conn.backup(dst_conn)
        dst_conn.commit()
        check = dst_conn.execute("PRAGMA quick_check").fetchone()
        if check is None or check[0] != "ok":
            raise SnapshotError(f"SQLite backup failed PRAGMA quick_check for {src.name}")
    except sqlite3.Error as exc:
        raise SnapshotError(f"SQLite online backup failed for {src.name}: {exc}") from exc
    finally:
        if dst_conn is not None:
            dst_conn.close()
        if src_conn is not None:
            src_conn.close()
    _fsync_file(dst)


def _fsync_file(path: Path) -> None:
    with path.open("r+b") as stream:
        stream.flush()
        os.fsync(stream.fileno())


def _copy_and_fsync(src: Path, dst: Path) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    with src.open("rb") as incoming, dst.open("wb") as outgoing:
        shutil.copyfileobj(incoming, outgoing, length=64 * 1024)
        outgoing.flush()
        os.fsync(outgoing.fileno())


def _write_atomic_bytes(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.tmp.{uuid.uuid4().hex}")
    try:
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        try:
            with os.fdopen(fd, "wb") as stream:
                stream.write(data)
                stream.flush()
                os.fsync(stream.fileno())
        except BaseException:
            raise
        os.replace(tmp, path)
    except BaseException:
        try:
            tmp.unlink()
        except OSError:
            pass
        raise


def sync_state_snapshot(
    local_dir: Path | str,
    persist_dir: Path | str,
    *,
    proc_mounts_path: Path | str = Path("/proc/mounts"),
    statfs_fn: Callable[[Path], str] | None = None,
    verify_local_posix: bool = True,
    utc_now_ns: Callable[[], int] | None = None,
    keep_generations: int = 2,
) -> dict[str, Any]:
    """Back up local POSIX state (via sqlite3.backup) atomically to persist_dir."""
    local_root = Path(local_dir).expanduser().resolve()
    if not local_root.is_dir():
        raise SnapshotError(f"Local state directory does not exist: {local_root}")
    if verify_local_posix:
        assert_local_posix_storage(local_root, proc_mounts_path=proc_mounts_path, statfs_fn=statfs_fn)

    persist_root = Path(persist_dir).expanduser().resolve()
    snapshots_root = persist_root / "snapshots"
    snapshots_root.mkdir(parents=True, exist_ok=True)
    persistence_info = classify_persist_dir(
        persist_root, proc_mounts_path=proc_mounts_path, statfs_fn=statfs_fn
    )

    now_ns = time.time_ns() if utc_now_ns is None else int(utc_now_ns())
    gen_id = f"snap-{now_ns:020d}-{uuid.uuid4().hex[:12]}"
    staging_dir = snapshots_root / f".staging-{gen_id}"
    gen_dir = snapshots_root / gen_id
    staging_dir.mkdir(parents=True, exist_ok=False)

    manifest_files: dict[str, dict[str, Any]] = {}
    try:
        for walk_root, dirnames, filenames in os.walk(local_root, followlinks=False):
            dirnames[:] = sorted(
                d for d in dirnames if not d.startswith((".staging-", ".restore-staging-", ".adaptive-"))
            )
            rel_dir = Path(walk_root).relative_to(local_root)
            for fname in sorted(filenames):
                rel_path = (rel_dir / fname) if str(rel_dir) != "." else Path(fname)
                rel_posix = rel_path.as_posix()
                if _is_skipped_snapshot_entry(rel_posix, fname):
                    continue
                src_file = Path(walk_root) / fname
                dst_file = staging_dir / rel_path
                dst_file.parent.mkdir(parents=True, exist_ok=True)
                if _is_sqlite_file(src_file):
                    _sqlite_backup_and_check(src_file, dst_file)
                    kind = "sqlite"
                else:
                    _copy_and_fsync(src_file, dst_file)
                    kind = "file"
                digest, size = _sha256_file(dst_file)
                manifest_files[rel_posix] = {"sha256": digest, "size": size, "kind": kind}

        manifest = {
            "schema": SNAPSHOT_SCHEMA,
            "generation": gen_id,
            "created_utc_ns": now_ns,
            "files": manifest_files,
        }
        manifest_bytes = (
            json.dumps(manifest, sort_keys=True, ensure_ascii=False, indent=2) + "\n"
        ).encode("utf-8")
        _write_atomic_bytes(staging_dir / SNAPSHOT_MANIFEST_NAME, manifest_bytes)
        os.replace(staging_dir, gen_dir)
        _write_atomic_bytes(persist_root / "LATEST", (gen_id + "\n").encode("utf-8"))
    except BaseException:
        shutil.rmtree(staging_dir, ignore_errors=True)
        raise

    if keep_generations >= 1:
        committed = sorted(
            p.name
            for p in snapshots_root.iterdir()
            if p.is_dir() and p.name.startswith("snap-") and p.name != gen_id
        )
        excess = len(committed) - max(0, keep_generations - 1)
        for stale_name in committed[: max(0, excess)]:
            shutil.rmtree(snapshots_root / stale_name, ignore_errors=True)

    return {
        "schema": SNAPSHOT_SCHEMA,
        "generation": gen_id,
        "snapshot_dir": str(gen_dir),
        "manifest_path": str(gen_dir / SNAPSHOT_MANIFEST_NAME),
        "files": manifest_files,
        "persistence": persistence_info,
    }


def _safe_rel_path(rel_posix: str) -> Path:
    if not isinstance(rel_posix, str) or not rel_posix or rel_posix.startswith("/") or "\\" in rel_posix:
        raise SnapshotError(f"Invalid snapshot relative path: {rel_posix!r}")
    parts = rel_posix.split("/")
    if any(part in ("", ".", "..") for part in parts):
        raise SnapshotError(f"Unsafe snapshot relative path: {rel_posix!r}")
    return Path(*parts)


def restore_state_snapshot(
    persist_dir: Path | str,
    local_dir: Path | str,
    *,
    proc_mounts_path: Path | str = Path("/proc/mounts"),
    statfs_fn: Callable[[Path], str] | None = None,
    verify_local_posix: bool = True,
) -> dict[str, Any]:
    """Verify manifest + SHA-256 + SQLite quick_check, then restore atomically into local_dir."""
    persist_root = Path(persist_dir).expanduser().resolve()
    latest_file = persist_root / "LATEST"
    if not latest_file.is_file():
        raise SnapshotError(f"Snapshot pointer missing: {latest_file}")
    gen_id = latest_file.read_text(encoding="utf-8", errors="replace").strip()
    if not re.fullmatch(r"[A-Za-z0-9._-]{1,128}", gen_id):
        raise SnapshotError(f"Invalid LATEST snapshot generation id: {gen_id!r}")

    gen_dir = (persist_root / "snapshots" / gen_id).resolve()
    snapshots_root = (persist_root / "snapshots").resolve()
    if not gen_dir.is_dir() or not gen_dir.is_relative_to(snapshots_root):
        raise SnapshotError(f"Snapshot generation directory missing: {gen_dir}")

    manifest_path = gen_dir / SNAPSHOT_MANIFEST_NAME
    if not manifest_path.is_file():
        raise SnapshotError(f"Snapshot manifest missing: {manifest_path}")
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise SnapshotError(f"Snapshot manifest unreadable or corrupt: {exc}") from exc

    if (
        type(manifest) is not dict
        or manifest.get("schema") != SNAPSHOT_SCHEMA
        or manifest.get("generation") != gen_id
        or type(manifest.get("files")) is not dict
    ):
        raise SnapshotError("Snapshot manifest schema or generation mismatch")

    local_root = Path(local_dir).expanduser().resolve()
    local_root.mkdir(parents=True, exist_ok=True)
    if verify_local_posix:
        assert_local_posix_storage(local_root, proc_mounts_path=proc_mounts_path, statfs_fn=statfs_fn)

    # Phase 1: Full verification inside persist_dir before touching local_dir.
    verified_entries: list[tuple[Path, Path, str]] = []
    for rel_posix, meta in manifest["files"].items():
        rel_path = _safe_rel_path(rel_posix)
        if (
            type(meta) is not dict
            or type(meta.get("sha256")) is not str
            or not re.fullmatch(r"[0-9a-f]{64}", meta["sha256"])
            or type(meta.get("size")) is not int
            or meta["size"] < 0
            or meta.get("kind") not in ("sqlite", "file")
        ):
            raise SnapshotError(f"Malformed manifest entry for {rel_posix!r}")
        src_file = (gen_dir / rel_path).resolve()
        if not src_file.is_file() or not src_file.is_relative_to(gen_dir):
            raise SnapshotError(f"Snapshot file missing: {rel_posix}")
        actual_sha, actual_size = _sha256_file(src_file)
        if actual_size != meta["size"] or actual_sha != meta["sha256"]:
            raise SnapshotError(
                f"Snapshot corruption detected for {rel_posix}: "
                f"expected size={meta['size']} sha256={meta['sha256']}, "
                f"got size={actual_size} sha256={actual_sha}"
            )
        if meta["kind"] == "sqlite":
            conn: sqlite3.Connection | None = None
            try:
                conn = sqlite3.connect(src_file.as_uri() + "?mode=ro", uri=True, timeout=5)
                row = conn.execute("PRAGMA quick_check").fetchone()
                if row is None or row[0] != "ok":
                    raise SnapshotError(f"Snapshot SQLite quick_check failed for {rel_posix}")
            except sqlite3.Error as exc:
                raise SnapshotError(f"Snapshot SQLite file corrupt ({rel_posix}): {exc}") from exc
            finally:
                if conn is not None:
                    conn.close()
        verified_entries.append((rel_path, src_file, meta["kind"]))

    # Phase 2: Stage all files into local_dir/.restore-staging-... then atomically replace.
    staging_dir = local_root / f".restore-staging-{uuid.uuid4().hex}"
    staging_dir.mkdir(parents=True, exist_ok=False)
    try:
        staged_pairs: list[tuple[Path, Path, str]] = []
        for rel_path, src_file, kind in verified_entries:
            staged_file = staging_dir / rel_path
            staged_file.parent.mkdir(parents=True, exist_ok=True)
            if kind == "sqlite":
                _sqlite_backup_and_check(src_file, staged_file)
            else:
                _copy_and_fsync(src_file, staged_file)
            staged_pairs.append((staged_file, local_root / rel_path, kind))

        for staged_file, dst_file, kind in staged_pairs:
            dst_file.parent.mkdir(parents=True, exist_ok=True)
            if kind == "sqlite":
                for suffix in ("-journal", "-wal", "-shm"):
                    sidecar = Path(str(dst_file) + suffix)
                    if sidecar.exists():
                        sidecar.unlink()
            os.replace(staged_file, dst_file)
    finally:
        shutil.rmtree(staging_dir, ignore_errors=True)

    return {
        "schema": SNAPSHOT_SCHEMA,
        "generation": gen_id,
        "local_dir": str(local_root),
        "restored_files": sorted(manifest["files"].keys()),
    }
