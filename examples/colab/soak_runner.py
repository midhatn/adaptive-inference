# SPDX-License-Identifier: Apache-2.0
"""M6 mixed-workload and fault-injection soak runner for Colab T4 & L4.

Scope note: `run_soak` uses an in-process `_MockAdapter` for deterministic
controller, `TaskStore`, and snapshot soak verification
(`"evidence_tier": "component_and_simulated"`), distinct from live
`Strata v0.2.29` end-to-end runs.
"""
from __future__ import annotations

import argparse
import asyncio
import json
from pathlib import Path
import sys
import tempfile
import time
from typing import Any

from adaptive_inference.colab.boot_state import (
    BoottimeClock,
    restore_state_snapshot,
    sync_state_snapshot,
)
from adaptive_inference.colab.colab_host import ColabCapacityController
from adaptive_inference.colab.linux_activity import ColabContentionPolicy
from adaptive_inference.config import Config
from adaptive_inference.demand import DemandRegistry
from adaptive_inference.gateway import GATEWAY, create_app
from adaptive_inference.handoff import ToolRequirements
from adaptive_inference.task_store import TaskStore


async def run_soak(
    *,
    cycles: int = 5,
    local_dir: Path | None = None,
    persist_dir: Path | None = None,
    inject_faults: bool = True,
    max_db_bytes: int = 8 * 1024 * 1024,
) -> dict[str, Any]:
    """Run bounded mixed-activity + snapshot + fault-injection soak cycles."""
    temp_ctx = tempfile.TemporaryDirectory(prefix="colab-soak-") if local_dir is None else None
    root = Path(temp_ctx.name) if temp_ctx is not None else local_dir.expanduser().resolve()
    assert root is not None
    state_dir = root / "local_state"
    snap_dir = (persist_dir.expanduser().resolve() if persist_dir is not None else root / "persist_dir")
    state_dir.mkdir(parents=True, exist_ok=True)
    snap_dir.mkdir(parents=True, exist_ok=True)

    started = time.monotonic()
    clock = BoottimeClock(clock_gettime=lambda _cid: time.monotonic()) if sys.platform.startswith("linux") else None
    store = TaskStore(state_dir / "tasks.sqlite3")

    class _MockAdapter:
        def __init__(self) -> None:
            self.running = False

        async def status(self) -> dict[str, Any]:
            return {"running": self.running, "ready": self.running, "loaded": self.running}

        async def start(self) -> dict[str, Any]:
            self.running = True
            return {"owner_id": "soak-owner", "running": True, "ready": True, "loaded": True}

        async def stop(self, _expected: Any) -> dict[str, Any]:
            self.running = False
            return {"released": True, "confirmed_process_exits": 1, "port_free": True}

        async def prepare_parked(self) -> dict[str, Any]:
            self.running = False
            return {
                "state": "parked",
                "running": False,
                "ready": False,
                "loaded": False,
                "owner_id": None,
                "previous_owner_id": None,
                "startup_barrier_held": True,
                "owner_lock_observed_idle": True,
                "backend_port_free": True,
                "containing_job_empty": True,
                "native_launch_attempted": False,
                "release": None,
            }

        async def fresh_capacity(self) -> dict[str, Any]:
            return {
                "complete": True,
                "sampled_at": time.monotonic(),
                "available_ram_gib": 16.0,
                "available_commit_gib": 16.0,
                "available_vram_mib": 12000.0,
            }

    adapter = _MockAdapter()
    policy = ColabContentionPolicy(ignored_identities=[(100, 10)], recovery_s=0.0)
    controller = ColabCapacityController(
        adapter,
        policy,
        clock=time.monotonic,
        demand=DemandRegistry([]),
        restore_requirements=ToolRequirements(ram_gib=4.0, commit_gib=4.0, vram_mib=2048.0),
    )
    app = create_app(Config(backend_kind="llamacpp"), capacity=controller)
    controller.bind_scheduler(app[GATEWAY].scheduler)
    await controller.initialize(parked=True)

    observations: list[dict[str, Any]] = []
    try:
        for idx in range(cycles):
            task_id = f"soak-task-{idx}"
            cp = store.create(task_id, f"Soak cycle {idx}", max_attempts=3)
            with store.claim(task_id, expected_revision=cp.revision, owner_id="soak-runner") as owned:
                next_state = dict(owned.checkpoint.state)
                next_state["output"] = f"cycle-{idx}"
                owned.save_checkpoint(next_state, expected_revision=owned.checkpoint.revision)

            # Healthy idle sample
            controller.observe(
                {
                    "schema": "adaptive.foreground-sample.v2",
                    "monotonic_s": time.monotonic(),
                    "foreground": {"pid": 100, "creation_time_100ns": 10, "valid": True, "cpu_cores_used": 0.0, "cpu_window_s": 1.0},
                    "session_input_idle_s": 60.0,
                    "host": {"cpu_busy_fraction": 0.1, "ram_available_gib": 16.0, "commit_available_gib": 16.0},
                    "psi": {"cpu_some_avg10": 0.0, "memory_some_avg10": 0.0},
                    "gpu": {"external_compute_pids": [], "external_graphics_pids": []},
                    "interactive_requests_active": False,
                    "errors": [],
                }
            )
            await controller.step()

            # Optional fault injection: stale/unavailable sensor -> must deny admission cleanly
            if inject_faults and idx % 2 == 1:
                controller.observe({"errors": ["NvmlUnavailable"]})
                await controller.step()
                assert not policy.allows_class("background")

            sync_info = sync_state_snapshot(state_dir, snap_dir, verify_local_posix=False)
            db_bytes = (state_dir / "tasks.sqlite3").stat().st_size
            if db_bytes > max_db_bytes:
                raise RuntimeError(f"SQLite DB exceeded bound: {db_bytes} > {max_db_bytes}")

            observations.append(
                {
                    "cycle": idx,
                    "db_bytes": db_bytes,
                    "snapshot_generation": sync_info["generation"],
                    "clock_s": clock.now() if clock is not None else time.monotonic(),
                    "controller_state": controller.state,
                }
            )

        # Verify clean restore from latest snapshot
        restore_dir = root / "restored_state"
        restore_info = restore_state_snapshot(snap_dir, restore_dir, verify_local_posix=False)
        restored_store = TaskStore(restore_dir / "tasks.sqlite3")
        restored_last = restored_store.load(f"soak-task-{cycles - 1}")
        assert restored_last.state["status"] == "pending"

        return {
            "schema": "adaptive.colab.soak-report.v1",
            "evidence_tier": "component_and_simulated",
            "simulated_mock_adapter": True,
            "passed": True,
            "cycles": cycles,
            "inject_faults": inject_faults,
            "elapsed_s": round(time.monotonic() - started, 4),
            "final_db_bytes": observations[-1]["db_bytes"] if observations else 0,
            "max_db_bytes": max_db_bytes,
            "restored_generation": restore_info["generation"],
            "observations": observations,
        }
    finally:
        if temp_ctx is not None:
            temp_ctx.cleanup()


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cycles", type=int, default=5)
    parser.add_argument("--local-dir", type=Path)
    parser.add_argument("--persist-dir", type=Path)
    parser.add_argument("--no-faults", action="store_true")
    parser.add_argument("--max-db-bytes", type=int, default=8 * 1024 * 1024)
    parser.add_argument("--output", type=Path)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        report = asyncio.run(
            run_soak(
                cycles=max(1, args.cycles),
                local_dir=args.local_dir,
                persist_dir=args.persist_dir,
                inject_faults=not args.no_faults,
                max_db_bytes=args.max_db_bytes,
            )
        )
        rendered = json.dumps(report, indent=2) + "\n"
        if args.output is not None:
            args.output.parent.mkdir(parents=True, exist_ok=True)
            args.output.write_text(rendered, encoding="utf-8")
        print(rendered, end="")
        return 0
    except Exception as exc:
        print(f"soak_runner: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
