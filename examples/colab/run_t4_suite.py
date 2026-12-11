# SPDX-License-Identifier: Apache-2.0
"""Gate 2 Google Colab T4 preflight, capacity refusal, durability, and simulated soak runner.

Scope note: Emits `"evidence_tier": "preflight_and_simulated_soak"`, distinct
from live `Strata v0.2.29` end-to-end qualification runs.
"""
from __future__ import annotations

import argparse
import asyncio
import json
from pathlib import Path
import shutil
import sys
import tempfile
import time
from typing import Any

from adaptive_inference.colab.boot_state import (
    assert_local_posix_storage,
    create_linux_budget,
    observe_linux_boot,
    reopen_linux_budget,
    restore_state_snapshot,
    sync_state_snapshot,
    tighten_linux_budget,
    verify_posix_clock,
)
from adaptive_inference.colab.hermes_bridge import verify_hermes_installation
from adaptive_inference.colab.linux_recipes import (
    check_comfy_media_capacity,
)
from adaptive_inference.colab.nvml_linux import LinuxNvmlReader, NvmlUnavailableError
from adaptive_inference.colab.profile import ColabProfile, validate_hardware_envelope, verify_colab_environment
from adaptive_inference.colab.llamacpp_adapter import read_container_memory, validate_llamacpp_assets
from adaptive_inference.colab.strata_adapter import validate_iq3s_pack
from adaptive_inference.task_store import TaskStore

try:
    from examples.colab.autonomous_media_runner import DEFAULT_VIDEO_BUNDLE_BYTES, run_step0_preflight
    from examples.colab.soak_runner import run_soak
except ImportError:
    _colab_examples_dir = str(Path(__file__).resolve().parent)
    if _colab_examples_dir not in sys.path:
        sys.path.insert(0, _colab_examples_dir)
    from autonomous_media_runner import DEFAULT_VIDEO_BUNDLE_BYTES, run_step0_preflight
    from soak_runner import run_soak


def _verify_t4_insufficient_media_refusal(available_ram_gib: float, available_vram_mib: float, available_disk_gib: float) -> dict[str, Any]:
    """Verify T4 refuses MiniMax-H3 Ref2VA Q8 cleanly without quantization downgrade."""
    report = check_comfy_media_capacity(
        stage="video",
        available_ram_gib=available_ram_gib,
        available_commit_gib=available_ram_gib,
        available_vram_mib=available_vram_mib,
        available_disk_gib=available_disk_gib,
        bundle_bytes=DEFAULT_VIDEO_BUNDLE_BYTES,
    )
    if report["fits"] or report["waiting_reason"] != "insufficient_resources" or report["quant_downgrade_permitted"]:
        raise RuntimeError("T4 capacity check failed to enforce honest insufficient-resources refusal")
    return report


def evaluate_t4_suite_report(report: dict[str, Any], *, platform: str = sys.platform) -> tuple[bool, list[str]]:
    """Fail-closed evaluation of all T4 suite gates (hardware envelope, refusal, durability, soak)."""
    failures: list[str] = []
    stages = report.get("stages")
    if not isinstance(stages, dict):
        return False, ["missing_stages"]

    dry_run = bool(report.get("dry_run", False))
    preflight = stages.get("preflight")
    if not isinstance(preflight, dict):
        failures.append("preflight_missing")
    else:
        if preflight.get("nvml_error"):
            failures.append(f"preflight_nvml_error:{preflight['nvml_error']}")
        env = preflight.get("hardware_envelope")
        if isinstance(env, dict):
            if env.get("fits") is not True:
                failures.append("preflight_hardware_envelope_failed")
        elif not dry_run and platform.startswith("linux"):
            failures.append("preflight_hardware_envelope_missing")

    step0 = stages.get("media_preflight_step0")
    if not isinstance(step0, dict) or step0.get("passed") is not True:
        failures.append("media_preflight_step0_failed")

    refusal = stages.get("t4_media_refusal")
    if (
        not isinstance(refusal, dict)
        or refusal.get("fits") is not False
        or refusal.get("waiting_reason") != "insufficient_resources"
        or refusal.get("quant_downgrade_permitted") is not False
    ):
        failures.append("t4_media_refusal_failed")

    durability = stages.get("durability_restart")
    if (
        not isinstance(durability, dict)
        or durability.get("task_prompt_preserved") is not True
        or durability.get("budget_tightened") is not True
        or durability.get("snapshot_generation") != durability.get("restored_generation")
    ):
        failures.append("durability_restart_failed")

    soak = stages.get("soak")
    if not isinstance(soak, dict) or soak.get("passed") is not True:
        failures.append("soak_failed")

    return len(failures) == 0, failures


async def run_t4_suite(args: argparse.Namespace) -> dict[str, Any]:
    started = time.monotonic()
    local_dir = args.local_dir.expanduser().resolve()
    persist_dir = args.persist_dir.expanduser().resolve() if args.persist_dir else None
    profile = ColabProfile.load(args.profile) if args.profile else ColabProfile.t4_preset(
        local_state_dir=local_dir,
        persist_dir=persist_dir,
    )
    if profile.runtime_tier != "t4":
        raise ValueError(f"Expected runtime_tier='t4', got {profile.runtime_tier!r}")

    report: dict[str, Any] = {
        "schema": "adaptive.colab.t4-suite.v1",
        "evidence_tier": "preflight_and_simulated_soak",
        "dry_run": bool(args.dry_run),
        "stages": {},
    }

    # Stage 1: Preflight & Asset Verification
    stage1: dict[str, Any] = {"profile_tier": profile.runtime_tier}
    measured_ram_gib: float | None = None
    measured_vram_mib: float | None = None
    measured_disk_gib: float | None = None
    if not args.dry_run and sys.platform.startswith("linux"):
        local_dir.mkdir(parents=True, exist_ok=True)
        stage1["wheel"] = verify_colab_environment(profile)
        if profile.backend_kind == "llamacpp":
            shards = sorted(p for p in profile.model_dir.glob("*.gguf") if "mmproj" not in p.name.lower())
            mmprojs = sorted(p for p in profile.model_dir.glob("*mmproj*.gguf"))
            stage1["iq3s_gguf"] = validate_llamacpp_assets(
                model_path=shards[0] if shards else (profile.model_dir / "missing.gguf"),
                mmproj_path=mmprojs[0] if mmprojs else None,
            )
        else:
            stage1["iq3s_pack"] = validate_iq3s_pack(profile.pack_dir)
        worker_site_dirs = sorted((profile.worker_python.parent.parent / "lib").glob("python*/site-packages"))
        stage1["hermes"] = verify_hermes_installation(
            min_version=profile.hermes_version,
            site_packages_paths=worker_site_dirs or None,
        )
        stage1["posix_clock"] = verify_posix_clock()
        stage1["boot"] = observe_linux_boot()
        stage1["local_posix"] = str(assert_local_posix_storage(local_dir))
        mem = read_container_memory()
        disk_gib = shutil.disk_usage(local_dir).free / (1024 * 1024 * 1024)
        measured_ram_gib = mem.available_ram_gib
        measured_disk_gib = disk_gib
        try:
            nvml = LinuxNvmlReader()
            try:
                gpu = nvml.sample(0)
            finally:
                nvml.close()
            measured_vram_mib = gpu.free_mib
            stage1["hardware_envelope"] = validate_hardware_envelope(
                profile,
                available_ram_gib=mem.available_ram_gib,
                total_vram_mib=gpu.total_mib,
                available_disk_gib=disk_gib,
                gpu_name=gpu.name,
            )
        except NvmlUnavailableError as exc:
            stage1["nvml_error"] = str(exc)
    else:
        stage1["note"] = "dry-run or non-Linux preflight check"
    report["stages"]["preflight"] = stage1

    # Stage 2 & 3: Autonomous preflight + T4 insufficient-resource refusal for Q8 media
    report["stages"]["media_preflight_step0"] = run_step0_preflight()
    live_measured = (
        measured_ram_gib is not None
        and measured_vram_mib is not None
        and measured_disk_gib is not None
    )
    refusal = _verify_t4_insufficient_media_refusal(
        available_ram_gib=measured_ram_gib if live_measured else 11.5,
        available_vram_mib=measured_vram_mib if live_measured else 14900.0,
        available_disk_gib=measured_disk_gib if live_measured else 150.0,
    )
    refusal["measured_live_resources"] = live_measured
    report["stages"]["t4_media_refusal"] = refusal

    # Stage 4: Durable local TaskStore + snapshot sync/restore + Linux budget transition
    with tempfile.TemporaryDirectory(prefix="t4-durability-") as tmp:
        tmp_root = Path(tmp)
        l_dir = tmp_root / "local"
        p_dir = tmp_root / "persist"
        l_dir.mkdir()
        store = TaskStore(l_dir / "tasks.sqlite3")
        store.create("t4-restart-1", "T4 durability verification", max_attempts=3)
        sync_res = sync_state_snapshot(l_dir, p_dir, verify_local_posix=False)
        (l_dir / "tasks.sqlite3").unlink()
        restored = restore_state_snapshot(p_dir, l_dir, verify_local_posix=False)
        reloaded = TaskStore(l_dir / "tasks.sqlite3").load("t4-restart-1")
        boot_a = {
            "source": "linux-proc-boot_id-btime.v1",
            "boot_id": "11111111-2222-4333-8444-555555555555",
            "btime": 1793560000,
            "hostname": "colab-t4",
            "colab_release_tag": "colab-t4",
            "cgroup": "/jupyter-children",
        }
        obs0 = {"utc_ns": 1_793_568_000_000_000_000, "qpc_before": 100.0, "qpc_after": 100.01}
        obs1 = {"utc_ns": 1_793_568_010_000_000_000, "qpc_before": 110.0, "qpc_after": 110.01}
        obs2 = {"utc_ns": 1_793_568_020_000_000_000, "qpc_before": 120.0, "qpc_after": 120.01}
        budget = create_linux_budget(boot_info=boot_a, deadline=300.0, observation=obs0)
        tightened = tighten_linux_budget(budget, boot_info=boot_a, observation=obs1)
        reopened = reopen_linux_budget(tightened, boot_info=boot_a, observation=obs2)
        report["stages"]["durability_restart"] = {
            "snapshot_generation": sync_res["generation"],
            "restored_generation": restored["generation"],
            "task_prompt_preserved": reloaded.prompt == "T4 durability verification",
            "budget_tightened": tightened["remaining_cap_ns"] < budget["remaining_cap_ns"],
            "budget_reopened_remaining_ns": reopened["remaining_cap_ns"],
        }

    # Stage 5: Bounded M6 Soak
    report["stages"]["soak"] = await run_soak(cycles=3)
    report["elapsed_s"] = round(time.monotonic() - started, 4)
    passed, failures = evaluate_t4_suite_report(report)
    report["passed"] = passed
    report["failures"] = failures
    return report


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--profile", type=Path)
    parser.add_argument("--local-dir", type=Path, default=Path("/tmp/adaptive_state"))
    parser.add_argument("--persist-dir", type=Path)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--output", type=Path)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        report = asyncio.run(run_t4_suite(args))
        rendered = json.dumps(report, indent=2) + "\n"
        if args.output is not None:
            args.output.parent.mkdir(parents=True, exist_ok=True)
            args.output.write_text(rendered, encoding="utf-8")
        print(rendered, end="")
        return 0 if report.get("passed") is True else 1
    except Exception as exc:
        print(f"run_t4_suite: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
