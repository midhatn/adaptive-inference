# SPDX-License-Identifier: Apache-2.0
"""Portable unit tests for adaptive_inference.colab.hermes_bridge (zero skips)."""
from __future__ import annotations

import base64
import hashlib
from importlib import metadata
import json
from pathlib import Path
import sqlite3
import tempfile
import types
import unittest

from adaptive_inference.colab.boot_state import NonLocalStorageError
from adaptive_inference.colab.hermes_bridge import (
    EXPECTED_IQ3S_MODEL,
    HERMES_MIN_VERSION,
    DelegationAuditError,
    HermesSessionAdapter,
    HermesVerificationError,
    RegisteredToolSpec,
    audit_advanced_delegation,
    reconcile_colab_operation,
    register_colab_tools,
    verify_hermes_installation,
)
from adaptive_inference.task_store import ReconciliationRequired, TaskStore


def _b64_sha256(data: bytes) -> str:
    return base64.urlsafe_b64encode(hashlib.sha256(data).digest()).rstrip(b"=").decode("ascii")


class _FakeRecordItem:
    def __init__(self, rel_posix: str, digest_b64: str) -> None:
        self._rel = rel_posix
        self.hash = types.SimpleNamespace(mode="sha256", value=digest_b64)

    def as_posix(self) -> str:
        return self._rel


class _FakeDist:
    def __init__(self, root: Path, version: str, files: list[_FakeRecordItem], direct_url: dict | None = None) -> None:
        self._root = root
        self.version = version
        self.files = files
        self._direct_url = direct_url

    def read_text(self, name: str) -> str | None:
        if name == "direct_url.json" and self._direct_url is not None:
            return json.dumps(self._direct_url)
        return None

    def locate_file(self, item) -> Path:
        rel = item.as_posix() if hasattr(item, "as_posix") else str(item)
        return self._root / rel


class _FakeSessionDB:
    def __init__(self, db_path: Path, *, read_only: bool = True) -> None:
        self.db_path = db_path
        self.read_only = read_only
        self.sessions: dict[str, list[dict]] = {}
        self.leases: dict[str, str] = {}

    def resolve_resume_session_id(self, session_id: str) -> str:
        return session_id

    def get_messages_as_conversation(self, session_id: str, *, include_row_ids: bool = False) -> list[dict]:
        return list(self.sessions.get(session_id, []))

    def acquire_session_turn_lease(self, session_id: str, holder: str, *, wait_seconds: float = 0.0) -> bool:
        if session_id in self.leases and self.leases[session_id] != holder:
            return False
        self.leases[session_id] = holder
        return True

    def release_session_turn_lease(self, session_id: str, holder: str) -> None:
        if self.leases.get(session_id) == holder:
            del self.leases[session_id]

    def append_message(
        self,
        session_id: str,
        role: str,
        *,
        content: str,
        tool_name: str = "",
        tool_call_id: str = "",
        turn_lease_holder: str = "",
    ) -> None:
        if self.read_only:
            raise RuntimeError("read-only")
        if self.leases.get(session_id) != turn_lease_holder:
            raise RuntimeError("missing lease")
        self.sessions.setdefault(session_id, []).append(
            {
                "role": role,
                "content": content,
                "tool_name": tool_name,
                "tool_call_id": tool_call_id,
            }
        )


class HermesInstallationAndSessionTests(unittest.TestCase):
    def test_verify_hermes_supports_real_semver_and_v0236_editable_000_checkout(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            hermes_dir = root / "hermes-agent"
            (hermes_dir / "hermes_cli").mkdir(parents=True)
            state_py = hermes_dir / "hermes_state.py"
            pa_py = hermes_dir / "persistence_assembly.py"
            plug_py = hermes_dir / "hermes_cli" / "plugins.py"
            state_py.write_text("# v0.23.6 state\n", encoding="utf-8")
            pa_py.write_text("# v0.23.6 persistence_assembly\n", encoding="utf-8")
            plug_py.write_text("# plugins\n", encoding="utf-8")

            # Case 1: Live Hermes v0.23.6 editable checkout reports version="0.0.0" in metadata
            editable_dist = _FakeDist(
                hermes_dir,
                version="0.0.0",
                files=[],
                direct_url={"url": hermes_dir.as_uri(), "dir_info": {"editable": True}},
            )
            info = verify_hermes_installation(
                dist_finder=lambda _n: editable_dist,
                modules_map={},
                git_probe_fn=lambda _p: {"tag": "v0.23.6", "commit": "abc123def456"},
            )
            self.assertEqual(info["metadata_version"], "0.0.0")
            self.assertEqual(info["version"], "0.23.6")
            self.assertEqual(info["git_tag"], "v0.23.6")
            self.assertTrue(info["editable"])

            # Case 2: "0.0.0" with old tag v0.21.5 must be refused
            with self.assertRaises(HermesVerificationError):
                verify_hermes_installation(
                    dist_finder=lambda _n: editable_dist,
                    modules_map={},
                    git_probe_fn=lambda _p: {"tag": "v0.21.5", "commit": "old"},
                )

            # Case 3: Real wheel distribution >= 0.23.6 with RECORD hashes & sys.modules origin check
            items = [
                _FakeRecordItem("hermes_state.py", _b64_sha256(state_py.read_bytes())),
                _FakeRecordItem("persistence_assembly.py", _b64_sha256(pa_py.read_bytes())),
            ]
            wheel_dist = _FakeDist(hermes_dir, version=HERMES_MIN_VERSION, files=items)
            ok = verify_hermes_installation(
                require_regular_wheel=True,
                dist_finder=lambda _n: wheel_dist,
                modules_map={"hermes_state": types.SimpleNamespace(__file__=str(state_py))},
            )
            self.assertEqual(ok["version"], "0.23.6")

            # Shadowed module from outside installed RECORD must fail
            rogue = root / "rogue_hermes_state.py"
            rogue.write_text("# rogue\n", encoding="utf-8")
            with self.assertRaises(HermesVerificationError):
                verify_hermes_installation(
                    dist_finder=lambda _n: wheel_dist,
                    modules_map={"hermes_state": types.SimpleNamespace(__file__=str(rogue))},
                )

            # Missing .py file listed in RECORD must raise HermesVerificationError (not FileNotFoundError)
            missing_dist = _FakeDist(
                hermes_dir,
                version=HERMES_MIN_VERSION,
                files=[
                    *items,
                    _FakeRecordItem("missing_module.py", _b64_sha256(b"missing")),
                ],
            )
            with self.assertRaisesRegex(HermesVerificationError, "missing_module\\.py"):
                verify_hermes_installation(
                    dist_finder=lambda _n: missing_dist,
                    modules_map={},
                )

    def test_verify_hermes_editable_uv_sync_record_and_site_packages_paths(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            hermes_dir = root / "hermes-agent"
            (hermes_dir / "hermes_cli").mkdir(parents=True)
            state_py = hermes_dir / "hermes_state.py"
            pa_py = hermes_dir / "persistence_assembly.py"
            plug_py = hermes_dir / "hermes_cli" / "plugins.py"
            state_py.write_text("# v0.23.6 state\n", encoding="utf-8")
            pa_py.write_text("# v0.23.6 persistence_assembly\n", encoding="utf-8")
            plug_py.write_text("# plugins\n", encoding="utf-8")

            site_packages = root / "worker_venv" / "lib" / "python3.13" / "site-packages"
            dist_info = site_packages / "hermes_agent-0.0.0.dist-info"
            dist_info.mkdir(parents=True)
            metadata_bytes = (
                b"Metadata-Version: 2.1\n"
                b"Name: hermes-agent\n"
                b"Version: 0.0.0\n"
            )
            (dist_info / "METADATA").write_bytes(metadata_bytes)
            wheel_bytes = b"Wheel-Version: 1.0\nGenerator: uv\nRoot-Is-Purelib: true\nTag: py3-none-any\n"
            (dist_info / "WHEEL").write_bytes(wheel_bytes)
            direct_url_bytes = json.dumps(
                {"url": hermes_dir.as_uri(), "dir_info": {"editable": True}}
            ).encode("utf-8")
            (dist_info / "direct_url.json").write_bytes(direct_url_bytes)
            pth_bytes = (str(hermes_dir) + "\n").encode("utf-8")
            (site_packages / "hermes_agent.pth").write_bytes(pth_bytes)

            def _record_line(rel_posix: str, data: bytes) -> str:
                return f"{rel_posix},sha256={_b64_sha256(data)},{len(data)}"

            # Case 1: uv sync editable RECORD with only .pth / dist-info non-.py entries
            record_entries = [
                _record_line("hermes_agent.pth", pth_bytes),
                _record_line("hermes_agent-0.0.0.dist-info/METADATA", metadata_bytes),
                _record_line("hermes_agent-0.0.0.dist-info/WHEEL", wheel_bytes),
                _record_line("hermes_agent-0.0.0.dist-info/direct_url.json", direct_url_bytes),
                "hermes_agent-0.0.0.dist-info/RECORD,,",
            ]
            (dist_info / "RECORD").write_text("\n".join(record_entries) + "\n", encoding="utf-8")

            info = verify_hermes_installation(
                site_packages_paths=[site_packages],
                modules_map={"hermes_state": types.SimpleNamespace(__file__=str(state_py))},
                git_probe_fn=lambda _p: {"tag": "v0.23.6", "commit": "uvsync0236"},
            )
            self.assertEqual(info["metadata_version"], "0.0.0")
            self.assertEqual(info["version"], "0.23.6")
            self.assertEqual(info["git_tag"], "v0.23.6")
            self.assertTrue(info["editable"])
            self.assertIn("hermes_state.py", info["pins"])
            self.assertIn("persistence_assembly.py", info["pins"])

            # Case 2: Editable RECORD also includes _hermes_agent_finder.py (no package .py entries)
            finder_bytes = b"# editable finder\n"
            (site_packages / "_hermes_agent_finder.py").write_bytes(finder_bytes)
            record_entries_with_finder = [
                _record_line("_hermes_agent_finder.py", finder_bytes),
                *record_entries,
            ]
            (dist_info / "RECORD").write_text(
                "\n".join(record_entries_with_finder) + "\n", encoding="utf-8"
            )

            info_with_finder = verify_hermes_installation(
                site_packages_paths=[site_packages],
                modules_map={"hermes_state": types.SimpleNamespace(__file__=str(state_py))},
                git_probe_fn=lambda _p: {"tag": "v0.23.6", "commit": "uvsync0236"},
            )
            self.assertEqual(info_with_finder["version"], "0.23.6")
            self.assertIn("_hermes_agent_finder.py", info_with_finder["pins"])
            self.assertIn("hermes_state.py", info_with_finder["pins"])
            self.assertIn("persistence_assembly.py", info_with_finder["pins"])

            # Case 3: site_packages_paths pointing to an empty site-packages dir raises HermesVerificationError
            empty_site = root / "empty_site_packages"
            empty_site.mkdir()
            with self.assertRaises(HermesVerificationError):
                verify_hermes_installation(site_packages_paths=[empty_site], modules_map={})

    def test_session_adapter_supports_persistence_assembly_and_sessiondb_and_rejects_fuse(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            db_path = root / "hermes_sessions.db"
            conn = sqlite3.connect(db_path)
            conn.execute("CREATE TABLE sessions (id TEXT PRIMARY KEY)")
            conn.commit()
            conn.close()

            mounts = root / "mounts"
            mounts.write_text("/dev/sda1 / ext4 rw 0 0\nDriveFS /content/drive fuse.drivefs rw 0 0\n", encoding="utf-8")

            # Local POSIX path succeeds via persistence_assembly.open_persistence_reader
            pa_mod = types.SimpleNamespace(
                open_persistence_reader=lambda p: _FakeSessionDB(Path(p), read_only=True),
                open_persistence=lambda p: _FakeSessionDB(Path(p), read_only=False),
            )
            adapter_ro = HermesSessionAdapter.open(
                db_path,
                persistence_assembly=pa_mod,
                read_only=True,
                verify_local_posix=False,
            )
            self.assertTrue(adapter_ro.read_only)
            self.assertTrue(adapter_ro.acquire_turn_lease("sess-1", "holder-1"))
            adapter_ro.release_turn_lease("sess-1", "holder-1")

            # Direct SessionDB(db_path=..., read_only=...) works cleanly
            adapter_rw = HermesSessionAdapter.open(
                db_path,
                session_db_cls=_FakeSessionDB,
                read_only=False,
                verify_local_posix=False,
            )
            self.assertFalse(adapter_rw.read_only)

            # FUSE mount check refuses non-local DB path
            with self.assertRaises(NonLocalStorageError):
                HermesSessionAdapter.open(
                    "/content/drive/MyDrive/hermes.db",
                    session_db_cls=_FakeSessionDB,
                    verify_local_posix=True,
                    proc_mounts_path=mounts,
                )

            # Unverified fake DB missing required methods is refused
            with self.assertRaises(ReconciliationRequired):
                HermesSessionAdapter(object(), read_only=True)

    def test_session_adapter_supports_hermes_v0236_persistence_store_and_contextmanager(self):
        import contextlib

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            db_path = root / "state.db"
            conn = sqlite3.connect(db_path)
            conn.execute("CREATE TABLE sessions (id TEXT PRIMARY KEY)")
            conn.commit()
            conn.close()

            lifecycle: list[str] = []
            appended: list[tuple] = []
            leases: list[tuple] = []

            class _FakeConvMsg:
                def __init__(self, role: str, content: str, row_id: int) -> None:
                    self.role = role
                    self.content = content
                    self.row_id = row_id

                def as_openai_message(self) -> dict:
                    return {"role": self.role, "content": self.content, "_row_id": self.row_id}

            class _FakePersistence:
                def __init__(self, *, read_only: bool) -> None:
                    self.read_only = read_only
                    self.lineage = types.SimpleNamespace(
                        resolve_resume_target=lambda sid: "sess-shifted" if sid == "shifted" else sid,
                    )
                    self.messages = types.SimpleNamespace(
                        read_conversation=lambda sid: (_FakeConvMsg("user", "hello", 1),),
                        append=lambda sid, msg, *, turn_lease_holder=None: (
                            appended.append((sid, msg, turn_lease_holder)) or 42
                        ),
                    )
                    self.coordination = types.SimpleNamespace(
                        try_acquire_turn_lease=lambda *, session_id, holder, ttl_seconds=300.0, patience_s=None: (
                            leases.append(("acq", session_id, holder, patience_s)) or True
                        ),
                        release_turn_lease=lambda *, session_id, holder: leases.append(
                            ("rel", session_id, holder)
                        ),
                    )

                def close(self) -> None:
                    lifecycle.append(f"close:ro={self.read_only}")

            @contextlib.contextmanager
            def _open_reader(target):
                lifecycle.append(f"reader_enter:{Path(target).name}")
                handle = _FakePersistence(read_only=True)
                try:
                    yield handle
                finally:
                    handle.close()
                    lifecycle.append("reader_exit")

            def _profile_scope(*, home=None):
                return types.SimpleNamespace(hermes_home_key=str(home), profile_dir=Path(home))

            def _open_persistence(scope, *, eager: bool = False):
                lifecycle.append(f"writer_open:{scope.profile_dir.name}:eager={eager}")
                return _FakePersistence(read_only=False)

            pa_v0236 = types.SimpleNamespace(
                profile_scope=_profile_scope,
                open_persistence=_open_persistence,
                open_persistence_reader=_open_reader,
            )

            with HermesSessionAdapter.open(
                db_path, persistence_assembly=pa_v0236, read_only=True, verify_local_posix=False
            ) as ro:
                self.assertEqual(
                    ro.native_history("sess-1"),
                    [{"role": "user", "content": "hello", "_row_id": 1}],
                )
                with self.assertRaises(ReconciliationRequired):
                    ro.native_history("shifted")
                with self.assertRaises(ReconciliationRequired):
                    ro.append_tool_message(
                        "sess-1",
                        content="x",
                        tool_name="read_file",
                        tool_call_id="c1",
                        turn_lease_holder="h1",
                    )

            with HermesSessionAdapter.open(
                db_path, persistence_assembly=pa_v0236, read_only=False, verify_local_posix=False
            ) as rw:
                self.assertTrue(rw.acquire_turn_lease("sess-1", "h1", wait_seconds=1.5))
                row_id = rw.append_tool_message(
                    "sess-1",
                    content="23 units",
                    tool_name="build_and_test",
                    tool_call_id="tc-1",
                    turn_lease_holder="h1",
                )
                self.assertEqual(row_id, 42)
                rw.release_turn_lease("sess-1", "h1")

            self.assertIn("reader_exit", lifecycle)
            self.assertIn("close:ro=False", lifecycle)
            self.assertEqual(leases, [("acq", "sess-1", "h1", 1.5), ("rel", "sess-1", "h1")])
            self.assertEqual(len(appended), 1)
            self.assertEqual(appended[0][2], "h1")

            # Deprecated SessionDB lacking turn-lease fencing remains strictly refused
            legacy_no_lease = types.SimpleNamespace(
                resolve_session_id=lambda s: s,
                get_messages_as_conversation=lambda s: [],
                append_message=lambda *a, **k: 1,
            )
            with self.assertRaises(ReconciliationRequired):
                HermesSessionAdapter(legacy_no_lease, read_only=False)

    def test_register_colab_tools_registers_read_write_and_recipe_tool(self):
        recorded: list[dict] = []

        class _FakeCtx:
            def register_tool(self, **kwargs):
                recorded.append(kwargs)

        recipe_schema = {
            "name": "build_and_test",
            "description": "Compile and test C++17 recipe",
            "parameters": {"type": "object", "properties": {"recipe_id": {"type": "string"}}, "required": ["recipe_id"]},
        }
        res = register_colab_tools(
            _FakeCtx(),
            include_default_file_handlers={"read_file": lambda args: "ok", "write_file": lambda args: "ok"},
            recipe_tool=RegisteredToolSpec(
                name="build_and_test",
                toolset="adaptive_compiler",
                schema=recipe_schema,
                handler=lambda args: "ok",
            ),
        )
        self.assertEqual([t["name"] for t in res["registered_tools"]], ["read_file", "write_file", "build_and_test"])
        self.assertEqual(len(recorded), 3)


class DelegationAuditTests(unittest.TestCase):
    def _valid_cfg(self, *, backend: str = "profile_routes") -> dict:
        return {
            "delegation": {
                "backend": backend,
                "max_concurrent": 1,
                "remote_fallback": False,
                "fallback_models": [],
                "routes": {
                    "supervisor": {
                        "base_url": "http://127.0.0.1:18100/v1",
                        "model": EXPECTED_IQ3S_MODEL,
                        "max_concurrent": 1,
                        "max_context": 65536,
                        "max_tokens": 10923,
                        "reasoning_effort": "high",
                        "reasoning_budget_tokens": 8192,
                        "experimental_speed_projection": False,
                        "tool_requirements": {"ram_gib": 4.0, "commit_gib": 4.0, "vram_mib": 8000.0},
                    },
                    "media_worker": {
                        "base_url": "http://127.0.0.1:18100/background/v1",
                        "model": EXPECTED_IQ3S_MODEL,
                        "max_concurrent": 1,
                        "max_context": 65536,
                        "max_tokens": 10923,
                        "reasoning_effort": "high",
                        "reasoning_budget_tokens": 8192,
                        "experimental_speed_projection": False,
                        "tool_requirements": {"ram_gib": 24.0, "commit_gib": 24.0, "vram_mib": 18000.0},
                    },
                },
            }
        }

    def test_valid_sequential_single_iq3s_endpoint_passes_for_advanced_and_default(self):
        res_adv = audit_advanced_delegation(self._valid_cfg(backend="profile_routes"))
        self.assertTrue(res_adv["passed"])
        self.assertTrue(res_adv["sequential_verified"])
        self.assertEqual(res_adv["single_local_endpoint"], "http://127.0.0.1:18100")

        res_def = audit_advanced_delegation(self._valid_cfg(backend="default"))
        self.assertTrue(res_def["passed"])

    def test_rejects_parallel_workers_remote_fallback_alt_model_or_missing_requirements(self):
        # Parallel concurrency > 1
        bad_conc = self._valid_cfg()
        bad_conc["delegation"]["max_concurrent"] = 2
        with self.assertRaises(DelegationAuditError) as ctx:
            audit_advanced_delegation(bad_conc)
        self.assertTrue(any("max_concurrent" in v for v in ctx.exception.violations))

        # Remote endpoint / fallback
        bad_remote = self._valid_cfg()
        bad_remote["delegation"]["routes"]["media_worker"]["base_url"] = "https://api.example.com/v1"
        with self.assertRaises(DelegationAuditError):
            audit_advanced_delegation(bad_remote)

        # Alternative model downgrade
        bad_model = self._valid_cfg()
        bad_model["delegation"]["routes"]["media_worker"]["model"] = "some-other-q4"
        with self.assertRaises(DelegationAuditError):
            audit_advanced_delegation(bad_model)

        # Missing ToolRequirements
        bad_req = self._valid_cfg()
        del bad_req["delegation"]["routes"]["media_worker"]["tool_requirements"]
        with self.assertRaises(DelegationAuditError):
            audit_advanced_delegation(bad_req)


class EffectReconciliationTests(unittest.TestCase):
    def _seed_pending_op(self, store: TaskStore, task_id: str, session_id: str, tool_call_id: str) -> tuple[str, dict]:
        cp = store.create(task_id, "Compile C++ program", max_attempts=4)
        initial_state = {
            "status": "pending",
            "messages": [{"role": "user", "content": "Compile C++ program"}],
            "attempts": 1,
            "feedback": [],
            "output": "",
            "phase": "tool_running",
            "session_id": session_id,
            "native_history": [
                {"role": "user", "content": "Compile C++ program"},
                {
                    "role": "assistant",
                    "tool_calls": [
                        {
                            "id": tool_call_id,
                            "type": "function",
                            "function": {"name": "build_and_test", "arguments": '{"recipe_id":"cpp17-stdout.v1"}'},
                        }
                    ],
                },
            ],
            "tools": [],
        }
        details = {
            "name": "build_and_test",
            "tool_call_id": tool_call_id,
            "recipe_id": "cpp17-stdout.v1",
            "session_id": session_id,
        }
        with store.claim(task_id, expected_revision=cp.revision, owner_id="worker-1") as owned:
            cp2 = owned.begin_operation(
                "effect", details=details, state=initial_state, expected_revision=owned.checkpoint.revision
            )
            op_id = cp2.operation["id"]
        return op_id, initial_state["native_history"]

    def test_reconcile_completed_and_interrupted_operations_and_refuse_unconfirmed(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            store = TaskStore(root / "tasks.sqlite3")

            # 1) Completed effect whose commit was interrupted -> reconciles as completed without replay
            op_pass, hist_pass = self._seed_pending_op(store, "task-pass", "sess-pass", "call-pass")
            db_pass = _FakeSessionDB(root / "s1.db", read_only=False)
            db_pass.sessions["sess-pass"] = list(hist_pass)
            receipt_pass_path = root / "receipt_pass.json"
            receipt_pass = {
                "operation_id": op_pass,
                "recipe_id": "cpp17-stdout.v1",
                "status": "passed",
                "owned_processes_exited": True,
                "artifact_sha256": "f" * 64,
            }
            receipt_pass_path.write_text(json.dumps(receipt_pass), encoding="utf-8")

            cp = store.load("task-pass")
            self.assertTrue(cp.requires_reconciliation)
            with store.claim("task-pass", expected_revision=cp.revision, owner_id="reconciler") as owned:
                res = reconcile_colab_operation(
                    owned,
                    HermesSessionAdapter(db_pass, read_only=False),
                    expected_operation_id=op_pass,
                    receipt_path=receipt_pass_path,
                )
            self.assertEqual(res["resolution"], "completed")
            self.assertFalse(res["retry_permitted"])
            self.assertFalse(res["requires_reconciliation"])
            # Native SessionDB received exact tool message and TaskStore recorded completed tool
            self.assertEqual(len(db_pass.sessions["sess-pass"]), 3)
            self.assertEqual(len(store.load("task-pass").state["tools"]), 1)

            # 2) Interrupted PGID operation -> reconciles as not_performed with durable feedback
            op_int, hist_int = self._seed_pending_op(store, "task-int", "sess-int", "call-int")
            db_int = _FakeSessionDB(root / "s2.db", read_only=False)
            db_int.sessions["sess-int"] = list(hist_int)
            receipt_int = {
                "operation_id": op_int,
                "recipe_id": "cpp17-stdout.v1",
                "status": "interrupted",
                "owned_processes_exited": True,
                "interrupted_pgids": [4242],
                "task_deadline": 900.0,
            }
            cp_int = store.load("task-int")
            with store.claim("task-int", expected_revision=cp_int.revision, owner_id="reconciler") as owned:
                res_int = reconcile_colab_operation(
                    owned,
                    HermesSessionAdapter(db_int, read_only=False),
                    expected_operation_id=op_int,
                    receipt=receipt_int,
                )
            self.assertEqual(res_int["resolution"], "not_performed")
            self.assertTrue(res_int["retry_permitted"])
            reloaded = store.load("task-int")
            self.assertFalse(reloaded.requires_reconciliation)
            self.assertEqual(len(reloaded.state["tools"]), 0)
            self.assertEqual(len(reloaded.state["feedback"]), 1)

            # 3) Unconfirmed exit (`owned_processes_exited=False`) MUST stay blocked
            op_unc, hist_unc = self._seed_pending_op(store, "task-unc", "sess-unc", "call-unc")
            db_unc = _FakeSessionDB(root / "s3.db", read_only=False)
            db_unc.sessions["sess-unc"] = list(hist_unc)
            cp_unc = store.load("task-unc")
            with store.claim("task-unc", expected_revision=cp_unc.revision, owner_id="reconciler") as owned:
                with self.assertRaises(ReconciliationRequired):
                    reconcile_colab_operation(
                        owned,
                        HermesSessionAdapter(db_unc, read_only=False),
                        expected_operation_id=op_unc,
                        receipt={
                            "operation_id": op_unc,
                            "recipe_id": "cpp17-stdout.v1",
                            "status": "interrupted",
                            "owned_processes_exited": False,
                        },
                    )
            self.assertTrue(store.load("task-unc").requires_reconciliation)


if __name__ == "__main__":
    unittest.main()
