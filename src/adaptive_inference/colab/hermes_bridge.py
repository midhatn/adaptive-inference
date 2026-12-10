# SPDX-License-Identifier: Apache-2.0
"""Hermes Agent v0.23.6 Linux/Colab bridge, delegation audit, and effect reconciliation.

Independently pins and verifies `NousResearch/hermes-agent >= v0.23.6` on Python
3.13.16 without touching Windows `desktop/hermes/sdk_pins.py` (`14e1e43a`).

Accounts for live Hermes `v0.23.6` packaging & API realities:
- Upstream `v0.23.6` `pyproject.toml` sets `version = "0.0.0"` and requires an
  editable `-e` checkout (unless `HERMES_NIX_BUILD=1`), so
  `verify_hermes_installation` validates real semver `>= 0.23.6` OR `"0.0.0"`
  paired with verified git tag/commit >= `v0.23.6` and `hermes_state` /
  `persistence_assembly` symbols.
- `HermesSessionAdapter.open` supports both `persistence_assembly`
  (`open_persistence_reader` / `open_persistence`) and `hermes_state.SessionDB`
  (`read_only=...`), refusing unverified or non-local/FUSE DBs.
- `audit_advanced_delegation` supports both bundled `delegation.backend: default`
  (`DefaultDelegationProvider`) and `advanced-delegation` (`profile_routes` /
  `model_map`), enforcing sequential execution (`max_concurrent=1`), single
  local `IQ3_S` Strata endpoint, zero remote/model fallback, and explicit
  `ToolRequirements` propagation.
"""
from __future__ import annotations

import base64
from copy import deepcopy
from dataclasses import dataclass
import hashlib
from importlib import metadata
import inspect
import json
import os
from pathlib import Path
import re
import sqlite3
import subprocess
import sys
from typing import Any, Callable, Mapping, Sequence
from urllib.parse import urlsplit
import warnings

from adaptive_inference.colab.boot_state import assert_local_posix_storage
from adaptive_inference.colab.linux_recipes import build_interruption_feedback
from adaptive_inference.handoff import ToolRequirements
from adaptive_inference.task_store import OwnedTask, ReconciliationRequired

HERMES_DIST_NAME = "hermes-agent"
HERMES_MIN_VERSION = "0.23.6"
HERMES_TARGET_VERSION = "0.23.6"
EXPECTED_IQ3S_MODEL = "ISTA-DASLab/Qwen3.8-Flash-Next-GSQ-RCO-GGUF"
REQUIRED_MAX_CONTEXT = 65536
REQUIRED_MAX_TOKENS = 10923
REQUIRED_REASONING_EFFORT = "high"
REQUIRED_REASONING_BUDGET_TOKENS = 8192

_SEMVER_RE = re.compile(r"^v?(\d+)\.(\d+)\.(\d+)(?:[.\-+_a-zA-Z0-9]*)?$")
_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$")
_SQLITE_MAGIC = b"SQLite format 3\x00"


class HermesBridgeError(RuntimeError):
    """Base error for Hermes v0.23.6 installation, SessionDB, or tool bridge checks."""


class HermesVerificationError(HermesBridgeError):
    """Raised when Hermes Agent distribution, RECORD, or module origin fails verification."""


class DelegationAuditError(HermesBridgeError):
    """Raised when delegation config violates sequential single-IQ3_S-endpoint invariants."""

    def __init__(self, message: str, *, violations: Sequence[str]) -> None:
        super().__init__(message)
        self.violations = tuple(violations)


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with Path(path).open("rb") as stream:
        while True:
            chunk = stream.read(64 * 1024)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def _parse_version_tuple(version: str) -> tuple[int, int, int]:
    if not isinstance(version, str):
        raise HermesVerificationError(f"Version must be a string, got {version!r}")
    match = _SEMVER_RE.fullmatch(version.strip())
    if match is None:
        raise HermesVerificationError(f"Unsupported semantic version string: {version!r}")
    return int(match.group(1)), int(match.group(2)), int(match.group(3))


def _default_git_probe(source_root: Path) -> dict[str, Any]:
    """Inspect git HEAD and exact/nearest tag for an editable Hermes checkout."""
    info: dict[str, Any] = {"tag": None, "commit": None}
    if not (source_root / ".git").exists():
        return info
    try:
        head = subprocess.run(
            ["git", "-C", str(source_root), "rev-parse", "HEAD"],
            capture_output=True,
            text=True,
            check=False,
            timeout=5,
        )
        if head.returncode == 0 and head.stdout.strip():
            info["commit"] = head.stdout.strip()
        tags = subprocess.run(
            ["git", "-C", str(source_root), "tag", "--points-at", "HEAD"],
            capture_output=True,
            text=True,
            check=False,
            timeout=5,
        )
        if tags.returncode == 0 and tags.stdout.strip():
            tag_list = [t.strip() for t in tags.stdout.splitlines() if t.strip()]
            # Prefer semver tags like v0.23.6
            semver_tags = []
            for t in tag_list:
                try:
                    semver_tags.append((_parse_version_tuple(t), t))
                except HermesVerificationError:
                    continue
            if semver_tags:
                semver_tags.sort(reverse=True)
                info["tag"] = semver_tags[0][1]
            else:
                info["tag"] = tag_list[0]
    except (OSError, subprocess.SubprocessError):
        pass
    return info


def _resolve_hermes_source_root(dist: Any, direct_info: dict[str, Any] | None) -> Path | None:
    if isinstance(direct_info, dict) and isinstance(direct_info.get("url"), str):
        url = direct_info["url"]
        if url.startswith("file://"):
            parsed = urlsplit(url)
            raw_path = parsed.path
            # Windows file:///C:/... handling
            if os.name == "nt" and len(raw_path) >= 3 and raw_path[0] == "/" and raw_path[2] == ":":
                raw_path = raw_path[1:]
            p = Path(raw_path)
            if p.exists():
                return p.resolve()
    if hasattr(dist, "locate_file"):
        for candidate in ("hermes_state.py", "persistence_assembly.py", "hermes_cli/__init__.py"):
            try:
                loc = Path(dist.locate_file(candidate))
                if loc.exists():
                    return loc.resolve().parent if candidate.endswith(".py") and "/" not in candidate else loc.resolve().parent.parent
            except Exception:
                continue
    return None


def verify_hermes_installation(
    *,
    distribution_name: str = HERMES_DIST_NAME,
    min_version: str = HERMES_MIN_VERSION,
    exact_version: str | None = None,
    expected_revision: str | None = None,
    expected_pins: Mapping[str, str] | None = None,
    require_regular_wheel: bool = False,
    verify_record_hashes: bool = True,
    dist_finder: Callable[[str], Any] | None = None,
    site_packages_paths: Sequence[Path | str] | None = None,
    modules_map: Mapping[str, Any] | None = None,
    module_prefixes: tuple[str, ...] = ("hermes_cli", "hermes_state", "persistence_assembly", "agent"),
    git_probe_fn: Callable[[Path], dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Verify Hermes Agent >= v0.23.6 metadata, source/tag revision, RECORD, and origins.

    Note: Upstream `NousResearch/hermes-agent v0.23.6` sets `version = "0.0.0"` in
    `pyproject.toml` and requires editable `-e` installs unless `HERMES_NIX_BUILD=1`.
    When `metadata.version == "0.0.0"`, this verifier checks the checkout's git tag /
    revision (>= `min_version`) and core `hermes_state` / `persistence_assembly` files.
    """
    if dist_finder is not None:
        try:
            dist = dist_finder(distribution_name)
        except metadata.PackageNotFoundError as exc:
            raise HermesVerificationError(
                f"Distribution {distribution_name!r} is not installed"
            ) from exc
    elif site_packages_paths is not None:
        matches = list(
            metadata.distributions(
                name=distribution_name,
                path=[str(p) for p in site_packages_paths],
            )
        )
        if not matches:
            raise HermesVerificationError(
                f"Distribution {distribution_name!r} is not installed"
            )
        dist = matches[0]
    else:
        try:
            dist = metadata.distribution(distribution_name)
        except metadata.PackageNotFoundError as exc:
            raise HermesVerificationError(
                f"Distribution {distribution_name!r} is not installed"
            ) from exc

    raw_version = str(getattr(dist, "version", "") or "").strip()
    parsed_ver = _parse_version_tuple(raw_version)
    min_ver_tuple = _parse_version_tuple(min_version)

    direct_raw = dist.read_text("direct_url.json") if hasattr(dist, "read_text") else None
    direct_info: dict[str, Any] | None = None
    if direct_raw:
        try:
            direct_info = json.loads(direct_raw)
        except ValueError as exc:
            raise HermesVerificationError(f"Malformed direct_url.json for {distribution_name}") from exc
        if require_regular_wheel and (direct_info.get("dir_info") or {}).get("editable") is True:
            raise HermesVerificationError(
                f"{distribution_name} is an editable checkout; a regular wheel is required"
            )

    source_root = _resolve_hermes_source_root(dist, direct_info)
    probe_fn = git_probe_fn or _default_git_probe
    git_info = probe_fn(source_root) if source_root is not None else {"tag": None, "commit": None}
    effective_commit = (
        git_info.get("commit")
        or ((direct_info or {}).get("vcs_info") or {}).get("commit_id")
    )
    if expected_revision is not None and effective_commit != expected_revision:
        raise HermesVerificationError(
            f"Hermes revision {effective_commit!r} differs from expected {expected_revision!r}"
        )

    effective_version = raw_version
    if parsed_ver == (0, 0, 0):
        # Upstream v0.23.6 pyproject.toml uses version = "0.0.0" in editable checkouts.
        tag = git_info.get("tag")
        if not tag:
            raise HermesVerificationError(
                f"{distribution_name} reports placeholder version '0.0.0' without a verifiable git tag/revision"
            )
        tag_ver = _parse_version_tuple(tag)
        if tag_ver < min_ver_tuple:
            raise HermesVerificationError(
                f"Hermes git tag {tag!r} is older than required minimum {min_version!r}"
            )
        if exact_version is not None and tag_ver != _parse_version_tuple(exact_version):
            raise HermesVerificationError(
                f"Hermes git tag {tag!r} does not match exact version {exact_version!r}"
            )
        effective_version = tag.lstrip("v")
    else:
        if parsed_ver < min_ver_tuple:
            raise HermesVerificationError(
                f"Hermes version {raw_version!r} is older than required minimum {min_version!r}"
            )
        if exact_version is not None and parsed_ver != _parse_version_tuple(exact_version):
            raise HermesVerificationError(
                f"Hermes version {raw_version!r} does not match exact version {exact_version!r}"
            )

    files = list(getattr(dist, "files", None) or ())
    verified_files: dict[str, str] = {}
    root_paths: set[Path] = set()
    is_editable = bool((direct_info or {}).get("dir_info", {}).get("editable"))

    if files:
        for item in files:
            rel = item.as_posix() if hasattr(item, "as_posix") else str(item)
            if not rel.endswith(".py"):
                continue
            try:
                located = Path(dist.locate_file(item)).resolve(strict=True)
                digest = _sha256_file(located)
            except (FileNotFoundError, OSError) as exc:
                raise HermesVerificationError(
                    f"Hermes RECORD file {rel!r} is missing or unreadable: {exc}"
                ) from exc
            root_paths.add(located)
            if verify_record_hashes:
                h_obj = getattr(item, "hash", None)
                if h_obj is not None:
                    expected_b64 = base64.urlsafe_b64encode(bytes.fromhex(digest)).rstrip(b"=").decode("ascii")
                    if getattr(h_obj, "mode", None) != "sha256" or getattr(h_obj, "value", None) != expected_b64:
                        raise HermesVerificationError(f"Hermes RECORD hash mismatch for {rel}")
            verified_files[rel] = digest
    if (
        not verified_files
        or (
            is_editable
            and not any(
                k.endswith("hermes_state.py") or k.endswith("persistence_assembly.py")
                for k in verified_files
            )
        )
    ) and source_root is not None:
        # Editable source checkout (e.g. uv sync with .pth/_finder.py only) may lack package .py entries in RECORD;
        # verify core Hermes v0.23.6 files directly under source_root.
        for candidate in ("hermes_state.py", "persistence_assembly.py", "hermes_cli/plugins.py"):
            p = source_root / candidate
            if p.is_file():
                resolved = p.resolve(strict=True)
                root_paths.add(resolved)
                verified_files[candidate] = _sha256_file(resolved)
    elif not files and source_root is None:
        raise HermesVerificationError(f"{distribution_name} distribution lacks RECORD and source root")

    if not any(k.endswith("hermes_state.py") or k.endswith("persistence_assembly.py") for k in verified_files):
        raise HermesVerificationError(
            f"{distribution_name} installation missing hermes_state.py / persistence_assembly.py"
        )

    if expected_pins is not None:
        for rel, exp_sha in expected_pins.items():
            if verified_files.get(rel) != exp_sha:
                raise HermesVerificationError(
                    f"Hermes pinned file {rel!r} missing or SHA-256 mismatch"
                )

    loaded_modules = sys.modules if modules_map is None else modules_map
    for mod_name, mod_obj in tuple(loaded_modules.items()):
        if any(mod_name == p or mod_name.startswith(p + ".") for p in module_prefixes):
            mod_file = getattr(mod_obj, "__file__", None)
            if mod_file is None:
                raise HermesVerificationError(f"Loaded Hermes module {mod_name!r} has no __file__")
            try:
                resolved_mod = Path(mod_file).resolve(strict=True)
            except (FileNotFoundError, OSError) as exc:
                raise HermesVerificationError(
                    f"Loaded Hermes module {mod_name!r} path {mod_file!r} is missing or unreadable: {exc}"
                ) from exc
            if root_paths and resolved_mod not in root_paths:
                if source_root is None or not resolved_mod.is_relative_to(source_root):
                    raise HermesVerificationError(
                        f"Loaded Hermes module {mod_name!r} ({resolved_mod}) shadows installed Hermes source"
                    )

    return {
        "distribution": distribution_name,
        "metadata_version": raw_version,
        "version": effective_version,
        "git_tag": git_info.get("tag"),
        "commit": effective_commit,
        "editable": bool((direct_info or {}).get("dir_info", {}).get("editable")),
        "verified_python_files": len(verified_files),
        "pins": verified_files,
        "direct_url": direct_info,
    }


def _verify_sqlite_file(db_path: Path) -> None:
    if not db_path.is_file():
        raise ReconciliationRequired(f"SessionDB file does not exist: {db_path}")
    with db_path.open("rb") as stream:
        header = stream.read(len(_SQLITE_MAGIC))
    if header != _SQLITE_MAGIC:
        raise ReconciliationRequired(f"SessionDB file is not a valid SQLite database: {db_path}")
    conn: sqlite3.Connection | None = None
    try:
        conn = sqlite3.connect(db_path.resolve().as_uri() + "?mode=ro", uri=True, timeout=5)
        row = conn.execute("PRAGMA quick_check").fetchone()
        if row is None or row[0] != "ok":
            raise ReconciliationRequired(f"SessionDB quick_check failed for {db_path}")
    except sqlite3.Error as exc:
        raise ReconciliationRequired(f"SessionDB verification error for {db_path}: {exc}") from exc
    finally:
        if conn is not None:
            conn.close()


class HermesSessionAdapter:
    """Signature-safe adapter for Hermes v0.23.6 `persistence_assembly` & `SessionDB`.

    Supports:
    - Real Hermes v0.23.6 `persistence_assembly` (`profile_scope(home=...)` +
      `open_persistence(scope)` / `@contextmanager open_persistence_reader(target)`)
      exposing repository protocols (`lineage`, `messages`, `coordination`).
    - Flat `SessionDB`-shaped handles that implement exact lineage resolution,
      conversation reads, and turn-lease fencing (`REQUIRED_READ_METHODS` +
      `REQUIRED_LEASE_METHODS`).

    Refuses unverified handles lacking turn-lease fencing and non-local/FUSE SQLite files.
    """

    REQUIRED_READ_METHODS = ("resolve_resume_session_id", "get_messages_as_conversation")
    REQUIRED_LEASE_METHODS = ("acquire_session_turn_lease", "release_session_turn_lease")

    def __init__(
        self,
        db: Any,
        *,
        read_only: bool = True,
        close_callback: Callable[[], Any] | None = None,
    ) -> None:
        self._mode = self._validate_db_interface(db, read_only=read_only)
        self.db = db
        self.read_only = bool(read_only)
        self._close_callback = close_callback

    @staticmethod
    def _is_persistence_store(db: Any) -> bool:
        lineage = getattr(db, "lineage", None)
        messages = getattr(db, "messages", None)
        coordination = getattr(db, "coordination", None)
        return (
            lineage is not None
            and messages is not None
            and coordination is not None
            and callable(getattr(lineage, "resolve_resume_target", None))
            and callable(getattr(messages, "read_conversation", None))
            and callable(getattr(coordination, "try_acquire_turn_lease", None))
            and callable(getattr(coordination, "release_turn_lease", None))
        )

    @classmethod
    def _validate_db_interface(cls, db: Any, *, read_only: bool) -> str:
        if db is None:
            raise ReconciliationRequired("SessionDB instance cannot be None")
        if cls._is_persistence_store(db):
            if not read_only and not callable(getattr(db.messages, "append", None)):
                raise ReconciliationRequired("Writable PersistenceStore missing messages.append")
            return "persistence_store"
        for method in cls.REQUIRED_READ_METHODS + cls.REQUIRED_LEASE_METHODS:
            if not callable(getattr(db, method, None)):
                raise ReconciliationRequired(
                    f"Unverified SessionDB missing required method {method!r}"
                )
        if not read_only and not callable(getattr(db, "append_message", None)):
            raise ReconciliationRequired("Writable SessionDB missing append_message")
        return "session_db"

    def close(self) -> None:
        cb, self._close_callback = self._close_callback, None
        if cb is not None:
            cb()

    def __enter__(self) -> HermesSessionAdapter:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    @classmethod
    def open(
        cls,
        db_path: Path | str,
        *,
        session_db_cls: Any = None,
        persistence_assembly: Any = None,
        read_only: bool = True,
        verify_local_posix: bool = True,
        proc_mounts_path: Path | str = Path("/proc/mounts"),
        statfs_fn: Callable[[Path], str] | None = None,
    ) -> HermesSessionAdapter:
        """Open and verify a Hermes v0.23.6 persistence handle cleanly on local POSIX disk."""
        if verify_local_posix:
            assert_local_posix_storage(
                db_path, proc_mounts_path=proc_mounts_path, statfs_fn=statfs_fn
            )
        target = Path(db_path).expanduser().resolve()
        _verify_sqlite_file(target)

        db: Any = None
        close_cb: Callable[[], Any] | None = None
        if persistence_assembly is not None:
            reader_fn = getattr(persistence_assembly, "open_persistence_reader", None)
            writer_fn = getattr(persistence_assembly, "open_persistence", None)
            if read_only and callable(reader_fn):
                opened = reader_fn(target)
                if (
                    callable(getattr(opened, "__enter__", None))
                    and callable(getattr(opened, "__exit__", None))
                    and not callable(getattr(opened, "close", None))
                ):
                    db = opened.__enter__()
                    close_cb = lambda _cm=opened: _cm.__exit__(None, None, None)
                else:
                    db = opened
                    if callable(getattr(db, "close", None)):
                        close_cb = db.close
            elif not read_only and callable(writer_fn):
                try:
                    writer_params = inspect.signature(writer_fn).parameters
                except (TypeError, ValueError):
                    writer_params = {}
                scope_fn = getattr(persistence_assembly, "profile_scope", None)
                first_param = next(iter(writer_params), None)
                if first_param == "scope" and callable(scope_fn):
                    home_dir = (
                        target.parent
                        if target.is_file() or target.suffix in {".db", ".sqlite", ".sqlite3"}
                        else target
                    )
                    scope = scope_fn(home=home_dir)
                    if "eager" in writer_params:
                        db = writer_fn(scope, eager=True)
                    else:
                        db = writer_fn(scope)
                else:
                    db = writer_fn(target)
                if callable(getattr(db, "close", None)):
                    close_cb = db.close
            elif callable(getattr(persistence_assembly, "SessionDB", None)):
                session_db_cls = persistence_assembly.SessionDB

        if db is None:
            if session_db_cls is None or not callable(session_db_cls):
                raise TypeError("session_db_cls or persistence_assembly provider is required")
            try:
                sig = inspect.signature(session_db_cls)
                params = sig.parameters
            except (TypeError, ValueError):
                params = {}

            with warnings.catch_warnings():
                warnings.simplefilter("ignore", DeprecationWarning)
                if "db_path" in params and "read_only" in params:
                    db = session_db_cls(db_path=target, read_only=read_only)
                elif "read_only" in params:
                    db = session_db_cls(target, read_only=read_only)
                elif "readonly" in params:
                    db = session_db_cls(target, readonly=read_only)
                else:
                    db = session_db_cls(target)
            if callable(getattr(db, "close", None)):
                close_cb = db.close

        try:
            return cls(db, read_only=read_only, close_callback=close_cb)
        except BaseException:
            if close_cb is not None:
                try:
                    close_cb()
                except Exception:
                    pass
            raise

    @staticmethod
    def _coerce_conversation_row(row: Any) -> dict[str, Any]:
        if isinstance(row, dict):
            return dict(row)
        as_openai = getattr(row, "as_openai_message", None)
        if callable(as_openai):
            converted = as_openai()
            if isinstance(converted, Mapping):
                return dict(converted)
        if isinstance(row, Mapping):
            return dict(row)
        role = getattr(row, "role", None)
        if isinstance(role, str) and hasattr(row, "content"):
            out: dict[str, Any] = {"role": role, "content": getattr(row, "content")}
            row_id = getattr(row, "row_id", None)
            if row_id is not None:
                out["_row_id"] = row_id
            return out
        raise ReconciliationRequired(
            f"Unsupported Hermes conversation message entry type: {type(row).__name__}"
        )

    def native_history(self, session_id: str) -> list[dict[str, Any]]:
        if self._mode == "persistence_store":
            resolved = self.db.lineage.resolve_resume_target(session_id)
            if str(resolved) != session_id:
                raise ReconciliationRequired(
                    f"Session lineage changed ({session_id!r} -> {resolved!r}); refusing guess"
                )
            fn = self.db.messages.read_conversation
            try:
                params = inspect.signature(fn).parameters
            except (TypeError, ValueError):
                params = {}
            rows: Any = None
            if "request" in params:
                try:
                    from persistence.conversation.messages import ConversationRequest  # type: ignore[import-not-found]
                except ImportError:
                    ConversationRequest = None
                if ConversationRequest is not None:
                    rows = fn(session_id, ConversationRequest(include_row_ids=True))
            if rows is None:
                rows = fn(session_id)
            if not isinstance(rows, (list, tuple)):
                raise ReconciliationRequired("PersistenceStore conversation history must be a sequence")
            return [self._coerce_conversation_row(item) for item in rows]

        resolved = self.db.resolve_resume_session_id(session_id)
        if resolved != session_id:
            raise ReconciliationRequired(
                f"Session lineage changed ({session_id!r} -> {resolved!r}); refusing guess"
            )
        fn = self.db.get_messages_as_conversation
        try:
            sig = inspect.signature(fn)
            params = sig.parameters
        except (TypeError, ValueError):
            params = {}
        if "include_row_ids" in params:
            rows = fn(session_id, include_row_ids=True)
        else:
            rows = fn(session_id)
        if not isinstance(rows, list):
            raise ReconciliationRequired("SessionDB conversation history must be a list")
        return rows

    def acquire_turn_lease(
        self,
        session_id: str,
        holder: str,
        *,
        wait_seconds: float = 0.0,
    ) -> bool:
        if self._mode == "persistence_store":
            fn = self.db.coordination.try_acquire_turn_lease
            try:
                params = inspect.signature(fn).parameters
            except (TypeError, ValueError):
                params = {}
            kwargs: dict[str, Any] = {"session_id": session_id, "holder": holder}
            if "patience_s" in params and wait_seconds > 0:
                kwargs["patience_s"] = float(wait_seconds)
            return bool(fn(**kwargs))

        fn = self.db.acquire_session_turn_lease
        try:
            sig = inspect.signature(fn)
            params = sig.parameters
        except (TypeError, ValueError):
            params = {}
        if "wait_seconds" in params:
            acquired = fn(session_id, holder, wait_seconds=wait_seconds)
        elif "timeout" in params:
            acquired = fn(session_id, holder, timeout=wait_seconds)
        else:
            acquired = fn(session_id, holder)
        return bool(acquired)

    def release_turn_lease(self, session_id: str, holder: str) -> Any:
        if self._mode == "persistence_store":
            return self.db.coordination.release_turn_lease(session_id=session_id, holder=holder)
        return self.db.release_session_turn_lease(session_id, holder)

    def append_tool_message(
        self,
        session_id: str,
        *,
        content: str,
        tool_name: str,
        tool_call_id: str,
        turn_lease_holder: str,
    ) -> Any:
        if self.read_only:
            raise ReconciliationRequired("Cannot append message through read-only SessionDB handle")
        if self._mode == "persistence_store":
            try:
                from persistence.conversation.messages import NewMessage  # type: ignore[import-not-found]
            except ImportError:
                NewMessage = None
            if NewMessage is not None:
                msg: Any = NewMessage(
                    role="tool",
                    content=content,
                    tool_name=tool_name,
                    tool_call_id=tool_call_id,
                )
            else:
                msg = {
                    "role": "tool",
                    "content": content,
                    "tool_name": tool_name,
                    "tool_call_id": tool_call_id,
                }
            return self.db.messages.append(
                session_id,
                msg,
                turn_lease_holder=turn_lease_holder,
            )

        fn = self.db.append_message
        try:
            sig = inspect.signature(fn)
            params = sig.parameters
        except (TypeError, ValueError):
            params = {}
        kwargs: dict[str, Any] = {
            "content": content,
            "tool_name": tool_name,
            "tool_call_id": tool_call_id,
        }
        if "turn_lease_holder" in params:
            kwargs["turn_lease_holder"] = turn_lease_holder
        elif "lease_holder" in params:
            kwargs["lease_holder"] = turn_lease_holder
        return fn(session_id, "tool", **kwargs)


DEFAULT_FILE_TOOL_SCHEMAS: dict[str, dict[str, Any]] = {
    "read_file": {
        "name": "read_file",
        "description": "Read a declared input or output file inside the bounded task workspace.",
        "parameters": {
            "type": "object",
            "properties": {"path": {"type": "string", "minLength": 1}},
            "required": ["path"],
            "additionalProperties": False,
        },
    },
    "write_file": {
        "name": "write_file",
        "description": "Write a declared output file inside the bounded task workspace.",
        "parameters": {
            "type": "object",
            "properties": {
                "path": {"type": "string", "minLength": 1},
                "content": {"type": "string"},
            },
            "required": ["path", "content"],
            "additionalProperties": False,
        },
    },
}


@dataclass(frozen=True)
class RegisteredToolSpec:
    """Declarative custom tool registration entry for Hermes `ctx.register_tool`."""

    name: str
    toolset: str
    schema: dict[str, Any]
    handler: Callable[..., Any]
    is_async: bool = False
    override: bool = False


def register_colab_tools(
    ctx: Any,
    *,
    tools: Sequence[RegisteredToolSpec] = (),
    include_default_file_handlers: Mapping[str, Callable[..., Any]] | None = None,
    recipe_tool: RegisteredToolSpec | None = None,
    hooks: Mapping[str, Callable[..., Any]] | None = None,
    middleware: Mapping[str, Callable[..., Any]] | None = None,
) -> dict[str, Any]:
    """Register custom read/write and recipe tools on Hermes `PluginContext`."""
    reg_tool = getattr(ctx, "register_tool", None)
    if not callable(reg_tool):
        raise HermesBridgeError("Hermes PluginContext must expose callable register_tool")

    to_register: list[RegisteredToolSpec] = list(tools)
    if include_default_file_handlers is not None:
        for fname in ("read_file", "write_file"):
            handler = include_default_file_handlers.get(fname)
            if handler is not None:
                if not callable(handler):
                    raise TypeError(f"Handler for {fname!r} must be callable")
                to_register.append(
                    RegisteredToolSpec(
                        name=fname,
                        toolset="adaptive_colab_files",
                        schema=deepcopy(DEFAULT_FILE_TOOL_SCHEMAS[fname]),
                        handler=handler,
                        is_async=False,
                        override=False,
                    )
                )
    if recipe_tool is not None:
        to_register.append(recipe_tool)

    if not to_register:
        raise ValueError("At least one tool must be provided for registration")

    seen_names: set[str] = set()
    registered: list[dict[str, Any]] = []
    for item in to_register:
        if not isinstance(item, RegisteredToolSpec) or not item.name or not item.toolset:
            raise ValueError("Valid RegisteredToolSpec required")
        if item.name in seen_names:
            raise ValueError(f"Duplicate tool registration name: {item.name!r}")
        if not callable(item.handler):
            raise TypeError(f"Tool handler for {item.name!r} must be callable")
        if not isinstance(item.schema, dict) or item.schema.get("name") != item.name:
            raise ValueError(f"Tool schema for {item.name!r} must match its declared name")
        seen_names.add(item.name)

        reg_tool(
            name=item.name,
            toolset=item.toolset,
            schema=deepcopy(item.schema),
            handler=item.handler,
            is_async=item.is_async,
            override=item.override,
        )
        registered.append(
            {
                "name": item.name,
                "toolset": item.toolset,
                "is_async": item.is_async,
                "override": item.override,
            }
        )

    registered_hooks: list[str] = []
    if hooks:
        reg_hook = getattr(ctx, "register_hook", None)
        if not callable(reg_hook):
            raise HermesBridgeError("PluginContext missing register_hook")
        for hook_name, fn in hooks.items():
            if not callable(fn):
                raise TypeError(f"Hook {hook_name!r} must be callable")
            reg_hook(hook_name, fn)
            registered_hooks.append(hook_name)

    registered_mw: list[str] = []
    if middleware:
        reg_mw = getattr(ctx, "register_middleware", None)
        if not callable(reg_mw):
            raise HermesBridgeError("PluginContext missing register_middleware")
        for mw_name, fn in middleware.items():
            if not callable(fn):
                raise TypeError(f"Middleware {mw_name!r} must be callable")
            reg_mw(mw_name, fn)
            registered_mw.append(mw_name)

    return {
        "registered_tools": registered,
        "registered_hooks": registered_hooks,
        "registered_middleware": registered_mw,
    }


def _normalize_loopback_endpoint(url: str) -> tuple[str, str, int, str]:
    parsed = urlsplit(url)
    host = (parsed.hostname or "").lower()
    if parsed.scheme != "http" or host not in ("127.0.0.1", "localhost", "::1"):
        raise ValueError(f"Endpoint must be local loopback HTTP, got {url!r}")
    if parsed.username or parsed.password or parsed.query or parsed.fragment:
        raise ValueError(f"Endpoint must not include credentials, query, or fragment: {url!r}")
    norm_host = "127.0.0.1" if host == "localhost" else host
    path = parsed.path.rstrip("/")
    if path not in ("/v1", "/background/v1"):
        raise ValueError(f"Endpoint path must end with /v1 or /background/v1: {url!r}")
    port = parsed.port or 80
    return parsed.scheme, norm_host, port, path


def _validate_tool_requirements_dict(raw: Any, *, route_name: str, violations: list[str]) -> ToolRequirements | None:
    if isinstance(raw, ToolRequirements):
        return raw
    if not isinstance(raw, Mapping):
        violations.append(f"route {route_name!r}: missing explicit tool_requirements mapping")
        return None
    try:
        req = ToolRequirements(
            ram_gib=float(raw["ram_gib"]),
            commit_gib=float(raw["commit_gib"]),
            vram_mib=float(raw["vram_mib"]),
        )
    except (KeyError, TypeError, ValueError) as exc:
        violations.append(f"route {route_name!r}: invalid tool_requirements ({exc})")
        return None
    return req


def audit_advanced_delegation(
    config: Mapping[str, Any],
    *,
    expected_gateway_url: str = "http://127.0.0.1:18100/v1",
    expected_model: str = EXPECTED_IQ3S_MODEL,
    require_tool_requirements: bool = True,
) -> dict[str, Any]:
    """Audit Hermes `v0.23.6` `default` or `advanced-delegation` configuration.

    Supports both bundled `delegation.backend: default` (`DefaultDelegationProvider`)
    and `advanced-delegation` (`profile_routes` / `model_map`), enforcing:
    1. Sequential execution (`max_concurrent == 1`, no background parallel GPU workers).
    2. Identical local `IQ3_S` Strata gateway endpoint across supervisor and every
       worker route (same host & port as `expected_gateway_url`, allowing `/v1` or
       `/background/v1` on that exact loopback gateway).
    3. Zero remote or alternative-model fallbacks.
    4. Explicit `ToolRequirements` propagation on worker/tool routes.
    """
    if not isinstance(config, Mapping):
        raise DelegationAuditError("Delegation config must be a mapping", violations=["invalid_config_type"])

    violations: list[str] = []
    try:
        exp_scheme, exp_host, exp_port, _ = _normalize_loopback_endpoint(expected_gateway_url)
    except ValueError as exc:
        raise DelegationAuditError(f"Invalid expected_gateway_url: {exc}", violations=[str(exc)]) from exc

    delegation = config.get("delegation", config)
    if not isinstance(delegation, Mapping):
        raise DelegationAuditError("Missing delegation mapping", violations=["missing_delegation_section"])

    backend = delegation.get("backend")
    if backend not in ("profile_routes", "advanced-delegation", "default", "core"):
        violations.append(
            f"unsupported delegation.backend={backend!r}; expected 'profile_routes', 'advanced-delegation', 'default', or 'core'"
        )

    max_concurrent = delegation.get("max_concurrent")
    if type(max_concurrent) is not int or max_concurrent != 1:
        violations.append(f"delegation.max_concurrent must be explicitly 1 (sequential), got {max_concurrent!r}")

    if delegation.get("parallel_workers") is True or delegation.get("allow_parallel_gpu") is True:
        violations.append("parallel GPU workers are forbidden; sequential single-GPU ownership required")

    if delegation.get("remote_fallback") is True or delegation.get("allow_remote_fallback") is True:
        violations.append("remote fallback must be disabled")
    if delegation.get("fallback_models") or delegation.get("fallback_routes") or delegation.get("fallback"):
        violations.append("alternative model or route fallback must be empty/disabled")

    routes = (
        delegation.get("routes")
        or delegation.get("profile_routes")
        or delegation.get("model_map")
        or {}
    )
    if not routes and backend in ("default", "core") and (
        "base_url" in delegation or "endpoint" in delegation or "model" in delegation
    ):
        routes = {"default": delegation}

    if not isinstance(routes, Mapping) or not routes:
        violations.append("delegation routes/profile_routes/model_map must be a non-empty mapping")
        routes = {}

    audited_routes: dict[str, Any] = {}
    for route_name, route_cfg in routes.items():
        if not isinstance(route_cfg, Mapping):
            violations.append(f"route {route_name!r}: route entry must be a mapping")
            continue

        if route_cfg.get("background") is True or route_cfg.get("async_spawn") is True:
            violations.append(f"route {route_name!r}: background/async parallel worker execution forbidden")

        route_conc = route_cfg.get("max_concurrent", 1)
        if type(route_conc) is not int or route_conc != 1:
            violations.append(f"route {route_name!r}: route max_concurrent must be 1, got {route_conc!r}")

        endpoint = route_cfg.get("base_url") or route_cfg.get("endpoint") or route_cfg.get("gateway_url")
        if not isinstance(endpoint, str):
            violations.append(f"route {route_name!r}: missing local endpoint URL")
        else:
            try:
                sch, hst, prt, _path = _normalize_loopback_endpoint(endpoint)
                if (sch, hst, prt) != (exp_scheme, exp_host, exp_port):
                    violations.append(
                        f"route {route_name!r}: endpoint {endpoint!r} differs from single local gateway "
                        f"{exp_scheme}://{exp_host}:{exp_port}"
                    )
            except ValueError as exc:
                violations.append(f"route {route_name!r}: {exc}")

        model = route_cfg.get("model")
        if model != expected_model:
            violations.append(
                f"route {route_name!r}: model {model!r} differs from required IQ3_S baseline {expected_model!r}"
            )

        if route_cfg.get("fallback") or route_cfg.get("fallback_models") or route_cfg.get("remote_fallback"):
            violations.append(f"route {route_name!r}: fallback models/endpoints forbidden")

        if "max_context" in route_cfg and route_cfg["max_context"] != REQUIRED_MAX_CONTEXT:
            violations.append(f"route {route_name!r}: max_context must stay {REQUIRED_MAX_CONTEXT}")
        if "max_tokens" in route_cfg and route_cfg["max_tokens"] != REQUIRED_MAX_TOKENS:
            violations.append(f"route {route_name!r}: max_tokens must stay {REQUIRED_MAX_TOKENS}")
        if "reasoning_effort" in route_cfg and route_cfg["reasoning_effort"] != REQUIRED_REASONING_EFFORT:
            violations.append(f"route {route_name!r}: reasoning_effort must stay {REQUIRED_REASONING_EFFORT!r}")
        if (
            "reasoning_budget_tokens" in route_cfg
            and route_cfg["reasoning_budget_tokens"] != REQUIRED_REASONING_BUDGET_TOKENS
        ):
            violations.append(
                f"route {route_name!r}: reasoning_budget_tokens must stay {REQUIRED_REASONING_BUDGET_TOKENS}"
            )
        if (
            "experimental_speed_projection" in route_cfg
            and route_cfg["experimental_speed_projection"] is not False
        ):
            violations.append(f"route {route_name!r}: experimental_speed_projection must stay False")

        req_obj: ToolRequirements | None = None
        if require_tool_requirements or "tool_requirements" in route_cfg:
            req_obj = _validate_tool_requirements_dict(
                route_cfg.get("tool_requirements"), route_name=route_name, violations=violations
            )

        audited_routes[str(route_name)] = {
            "endpoint": endpoint,
            "model": model,
            "max_concurrent": route_conc,
            "tool_requirements": (
                {"ram_gib": req_obj.ram_gib, "commit_gib": req_obj.commit_gib, "vram_mib": req_obj.vram_mib}
                if req_obj is not None
                else None
            ),
        }

    if violations:
        raise DelegationAuditError(
            "delegation audit failed: " + "; ".join(violations),
            violations=violations,
        )

    return {
        "passed": True,
        "hermes_min_version": HERMES_MIN_VERSION,
        "backend": backend,
        "sequential_verified": True,
        "max_concurrent": 1,
        "single_local_endpoint": f"{exp_scheme}://{exp_host}:{exp_port}",
        "expected_model": expected_model,
        "remote_fallback": False,
        "routes_audited": audited_routes,
    }


def _assert_history_prefix(old: Sequence[dict[str, Any]], new: Sequence[dict[str, Any]]) -> None:
    if len(new) < len(old) or list(new[: len(old)]) != list(old):
        raise ReconciliationRequired("Native SessionDB history diverged from durable TaskStore prefix")


def reconcile_colab_operation(
    owned: OwnedTask,
    session_adapter: HermesSessionAdapter,
    *,
    expected_operation_id: str,
    receipt: Mapping[str, Any] | None = None,
    receipt_path: Path | str | None = None,
) -> dict[str, Any]:
    """Reconcile an interrupted or post-crash TaskStore operation with receipt.json & SessionDB."""
    cp = owned.checkpoint
    op = cp.operation
    if (
        not cp.requires_reconciliation
        or op is None
        or op.get("id") != expected_operation_id
        or not _ID_RE.fullmatch(expected_operation_id)
    ):
        raise ReconciliationRequired("Task checkpoint does not have matching pending reconciliation")

    loaded_receipt: dict[str, Any]
    if receipt_path is not None:
        rpath = Path(receipt_path)
        if not rpath.is_file():
            raise ReconciliationRequired(f"Missing terminal receipt.json at {rpath}")
        try:
            loaded_receipt = json.loads(rpath.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise ReconciliationRequired(f"Corrupt receipt.json at {rpath}: {exc}") from exc
        if receipt is not None:
            expected_sha = receipt.get("receipt_sha256")
            if expected_sha is not None and _sha256_file(rpath) != expected_sha:
                raise ReconciliationRequired("receipt.json SHA-256 differs from caller receipt")
    elif receipt is not None:
        loaded_receipt = deepcopy(dict(receipt))
    else:
        raise ReconciliationRequired("Cannot reconcile unknown operation without durable receipt")

    status = loaded_receipt.get("status")
    if status not in ("passed", "interrupted", "failed", "timed_out"):
        raise ReconciliationRequired(f"Unsupported or unknown receipt status for reconciliation: {status!r}")
    if loaded_receipt.get("owned_processes_exited") is not True:
        raise ReconciliationRequired(
            "Owned tool processes have not confirmed exit; refusing reconciliation"
        )
    if loaded_receipt.get("operation_id") not in (None, expected_operation_id):
        raise ReconciliationRequired("Receipt operation_id differs from pending TaskStore operation")

    details = op.get("details") or {}
    if loaded_receipt.get("recipe_id") and details.get("recipe_id"):
        if loaded_receipt["recipe_id"] != details["recipe_id"]:
            raise ReconciliationRequired("Receipt recipe_id differs from pending operation intent")

    state = deepcopy(cp.state)
    session_id = state.get("session_id")
    if not isinstance(session_id, str) or not session_id:
        raise ReconciliationRequired("TaskStore state missing session_id")

    holder = f"pid={os.getpid()}:colab-reconcile={expected_operation_id}"
    if not session_adapter.acquire_turn_lease(session_id, holder, wait_seconds=0.0):
        raise ReconciliationRequired("SessionDB turn lease is still held by another worker")

    try:
        prior_native = state.get("native_history", [])
        history = session_adapter.native_history(session_id)
        _assert_history_prefix(prior_native, history)

        tool_call_id = details.get("tool_call_id")
        tool_name = details.get("name", "colab_recipe")
        encoded_result = json.dumps(loaded_receipt, sort_keys=True, ensure_ascii=False)

        if tool_call_id:
            existing_rows = [
                row
                for row in history
                if row.get("role") == "tool" and row.get("tool_call_id") == tool_call_id
            ]
            if len(existing_rows) > 1:
                raise ReconciliationRequired("Duplicate native tool rows found for tool_call_id")
            if existing_rows:
                if existing_rows[0].get("content") != encoded_result:
                    try:
                        parsed_existing = json.loads(existing_rows[0].get("content") or "{}")
                    except ValueError:
                        parsed_existing = None
                    if parsed_existing != loaded_receipt:
                        raise ReconciliationRequired(
                            "Conflicting native SessionDB tool result already recorded"
                        )
            elif not session_adapter.read_only:
                session_adapter.append_tool_message(
                    session_id,
                    content=encoded_result,
                    tool_name=str(tool_name),
                    tool_call_id=str(tool_call_id),
                    turn_lease_holder=holder,
                )
                history = session_adapter.native_history(session_id)
                _assert_history_prefix(prior_native, history)

        state["native_history"] = history
        state["phase"] = "ready"

        if status == "passed":
            resolution = "completed"
            tool_record = {
                "operation_id": expected_operation_id,
                "tool_call_id": tool_call_id,
                "name": tool_name,
                "recipe_id": loaded_receipt.get("recipe_id"),
                "status": "passed",
                "result": encoded_result,
                "reused": False,
            }
            if "artifact_sha256" in loaded_receipt:
                tool_record["artifact_sha256"] = loaded_receipt["artifact_sha256"]
            tools_list = list(state.get("tools", []))
            if not any(t.get("operation_id") == expected_operation_id for t in tools_list):
                tools_list.append(tool_record)
            state["tools"] = tools_list
        else:
            resolution = "not_performed"
            feedback_entry = json.dumps(
                build_interruption_feedback(loaded_receipt),
                sort_keys=True,
                ensure_ascii=False,
            )
            fb_list = list(state.get("feedback", []))
            if feedback_entry not in fb_list and len(fb_list) < 20:
                fb_list.append(feedback_entry)
            state["feedback"] = fb_list

        updated_cp = owned.reconcile_operation(
            expected_operation_id,
            resolution=resolution,
            result=loaded_receipt,
            state=state,
            expected_revision=cp.revision,
        )
        return {
            "reconciled": True,
            "task_id": updated_cp.task_id,
            "revision": updated_cp.revision,
            "operation_id": expected_operation_id,
            "resolution": resolution,
            "status": status,
            "retry_permitted": resolution == "not_performed",
            "requires_reconciliation": updated_cp.requires_reconciliation,
        }
    finally:
        session_adapter.release_turn_lease(session_id, holder)


__all__ = [
    "DEFAULT_FILE_TOOL_SCHEMAS",
    "DelegationAuditError",
    "EXPECTED_IQ3S_MODEL",
    "HERMES_DIST_NAME",
    "HERMES_MIN_VERSION",
    "HERMES_TARGET_VERSION",
    "HermesBridgeError",
    "HermesSessionAdapter",
    "HermesVerificationError",
    "RegisteredToolSpec",
    "audit_advanced_delegation",
    "reconcile_colab_operation",
    "register_colab_tools",
    "verify_hermes_installation",
]
