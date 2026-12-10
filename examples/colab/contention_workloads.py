# SPDX-License-Identifier: Apache-2.0
"""Foreground contention workloads and M3 comparison measurements for Colab T4/L4."""
from __future__ import annotations

import argparse
import asyncio
import contextlib
import json
import math
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time
from typing import Any

from aiohttp import ClientSession, ClientTimeout

from adaptive_inference.colab.linux_activity import LinuxActivityReader


def percentile(values: list[float], pct: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    idx = min(len(ordered) - 1, max(0, int(math.ceil((pct / 100.0) * len(ordered))) - 1))
    return round(ordered[idx], 6)


def _nvenc_subprocess_env(base_env: dict[str, str] | None = None) -> dict[str, str]:
    """Ensure Colab's `/usr/lib64-nvidia` shared library directory is visible to ffmpeg NVENC."""
    env = dict(os.environ if base_env is None else base_env)
    nvidia_lib = "/usr/lib64-nvidia"
    if sys.platform.startswith("linux") and Path(nvidia_lib).is_dir():
        cur = env.get("LD_LIBRARY_PATH", "")
        parts = [p for p in cur.split(":") if p]
        if nvidia_lib not in parts:
            env["LD_LIBRARY_PATH"] = f"{nvidia_lib}:{cur}" if cur else nvidia_lib
    return env


def _background_gateway_url(gateway_url: str) -> str:
    """Map an OpenAI gateway `/v1` base URL onto `/background/v1` without clobbering earlier path segments."""
    base = gateway_url.rstrip("/")
    if base.endswith("/v1"):
        return base[: -len("/v1")] + "/background/v1"
    return base + "/background/v1"


async def run_cpu_contention_pulse(*, duration_s: float = 3.0, workers: int = 2) -> dict[str, Any]:
    """Run an external Python CPU busy pulse in isolated child sessions and measure completion."""
    script = (
        "import time; end = time.monotonic() + float(__import__('sys').argv[1]); x = 0\n"
        "while time.monotonic() < end:\n"
        "    x = (x + 1) & 0xFFFF\n"
    )
    started = time.monotonic()
    procs = [
        await asyncio.create_subprocess_exec(
            sys.executable, "-c", script, str(duration_s),
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.DEVNULL,
            start_new_session=(os.name != "nt"),
        )
        for _ in range(max(1, workers))
    ]
    codes = await asyncio.gather(*(p.wait() for p in procs))
    return {
        "workload": "cpu_pulse",
        "workers": max(1, workers),
        "requested_duration_s": duration_s,
        "elapsed_s": round(time.monotonic() - started, 4),
        "exit_codes": list(codes),
        "passed": all(c == 0 for c in codes),
    }


async def run_memory_contention_pulse(*, mib: int = 512, hold_s: float = 2.0) -> dict[str, Any]:
    """Allocate and touch bounded memory in a child process, releasing cleanly on exit."""
    script = (
        "import sys, time\n"
        "n = int(sys.argv[1]) * 1024 * 1024\n"
        "buf = bytearray(n)\n"
        "for i in range(0, n, 4096): buf[i] = 1\n"
        "time.sleep(float(sys.argv[2]))\n"
    )
    started = time.monotonic()
    proc = await asyncio.create_subprocess_exec(
        sys.executable, "-c", script, str(max(1, mib)), str(max(0.1, hold_s)),
        stdout=asyncio.subprocess.DEVNULL,
        stderr=asyncio.subprocess.DEVNULL,
        start_new_session=(os.name != "nt"),
    )
    code = await proc.wait()
    return {
        "workload": "memory_pulse",
        "allocated_mib": mib,
        "elapsed_s": round(time.monotonic() - started, 4),
        "exit_code": code,
        "passed": code == 0,
    }


async def run_gpu_nvenc_contention(*, duration_s: float = 3.0, deadline_fps: float = 30.0) -> dict[str, Any]:
    """Run an external FFmpeg h264_nvenc encode to generate measurable GPU/NVENC contention."""
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        return {
            "workload": "gpu_nvenc",
            "available": False,
            "passed": False,
            "reason": "ffmpeg executable not found on PATH",
        }
    started = time.monotonic()
    proc = await asyncio.create_subprocess_exec(
        ffmpeg, "-hide_banner", "-nostdin", "-f", "lavfi",
        "-i", f"testsrc2=size=1280x720:rate={int(deadline_fps)}",
        "-t", str(max(1, int(round(duration_s)))),
        "-c:v", "h264_nvenc", "-f", "null", "-",
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        env=_nvenc_subprocess_env(),
        start_new_session=(os.name != "nt"),
    )
    _out, err = await proc.communicate()
    elapsed = time.monotonic() - started
    target_budget = duration_s * 2.0
    return {
        "workload": "gpu_nvenc",
        "available": True,
        "elapsed_s": round(elapsed, 4),
        "budget_s": round(target_budget, 4),
        "within_budget": elapsed <= target_budget,
        "exit_code": proc.returncode,
        "passed": proc.returncode == 0 and elapsed <= target_budget,
        "stderr_tail": err.decode("utf-8", errors="replace")[-240:],
    }


async def measure_interactive_vs_background(
    gateway_url: str,
    *,
    model: str = "iq3_s",
    iterations: int = 4,
    latency_budget_s: float = 10.0,
) -> dict[str, Any]:
    """Measure interactive `/v1` latency under concurrent `/background/v1` load."""
    base = gateway_url.rstrip("/")
    v1_url = base + "/chat/completions"
    bg_url = _background_gateway_url(base) + "/chat/completions"
    fg_latencies: list[float] = []
    bg_statuses: list[int] = []
    missed_budget = 0

    async def _post_bg(client: ClientSession, idx: int) -> int:
        async with client.post(
            bg_url,
            json={"model": model, "messages": [{"role": "user", "content": f"bg-load-{idx}"}], "max_tokens": 32},
        ) as bg_resp:
            await bg_resp.read()
            return bg_resp.status

    async with ClientSession(timeout=ClientTimeout(total=60), trust_env=False) as client:
        for idx in range(iterations):
            bg_task = asyncio.create_task(_post_bg(client, idx))
            try:
                await asyncio.sleep(0.02)
                t0 = time.monotonic()
                async with client.post(
                    v1_url,
                    json={"model": model, "messages": [{"role": "user", "content": f"fg-ping-{idx}"}], "max_tokens": 32},
                ) as fg_resp:
                    await fg_resp.read()
                    dt = time.monotonic() - t0
                    if fg_resp.status == 200:
                        fg_latencies.append(dt)
                        if dt > latency_budget_s:
                            missed_budget += 1
                bg_statuses.append(await bg_task)
            except BaseException:
                bg_task.cancel()
                with contextlib.suppress(asyncio.CancelledError, Exception):
                    await bg_task
                raise

    return {
        "workload": "interactive_v1_vs_background",
        "iterations": iterations,
        "fg_count": len(fg_latencies),
        "fg_p50_s": percentile(fg_latencies, 50),
        "fg_p95_s": percentile(fg_latencies, 95),
        "fg_p99_s": percentile(fg_latencies, 99),
        "missed_budget_count": missed_budget,
        "latency_budget_s": latency_budget_s,
        "bg_statuses": bg_statuses,
    }


async def run_suite(args: argparse.Namespace) -> dict[str, Any]:
    results: dict[str, Any] = {
        "schema": "adaptive.colab.contention-workloads.v1",
        "mode": args.mode,
        "workload": args.workload,
        "runs": [],
    }
    if args.workload in ("cpu", "all"):
        results["runs"].append(await run_cpu_contention_pulse(duration_s=args.duration_s))
    if args.workload in ("memory", "all"):
        results["runs"].append(await run_memory_contention_pulse(mib=args.memory_mib, hold_s=args.duration_s))
    if args.workload in ("gpu_nvenc", "all"):
        results["runs"].append(await run_gpu_nvenc_contention(duration_s=args.duration_s))
    if args.workload in ("interactive_v1", "all") and args.gateway_url:
        results["runs"].append(
            await measure_interactive_vs_background(args.gateway_url, iterations=args.iterations)
        )
    if args.dry_run:
        reader = LinuxActivityReader(clock=time.monotonic)
        results["dry_run_activity_keys"] = sorted(reader.sample().keys()) if sys.platform.startswith("linux") else [
            "schema", "monotonic_s", "foreground", "session_input_idle_s", "host", "psi", "gpu"
        ]
    return results


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mode", choices=("no_ai_control", "uncontrolled_ai", "adaptive_controlled"), default="adaptive_controlled")
    parser.add_argument("--workload", choices=("cpu", "memory", "gpu_nvenc", "interactive_v1", "all"), default="cpu")
    parser.add_argument("--gateway-url", default="")
    parser.add_argument("--duration-s", type=float, default=2.0)
    parser.add_argument("--memory-mib", type=int, default=256)
    parser.add_argument("--iterations", type=int, default=4)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--output", type=Path)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        report = asyncio.run(run_suite(args))
        rendered = json.dumps(report, indent=2) + "\n"
        if args.output is not None:
            args.output.parent.mkdir(parents=True, exist_ok=True)
            args.output.write_text(rendered, encoding="utf-8")
        print(rendered, end="")
        return 0
    except Exception as exc:
        print(f"contention_workloads: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
