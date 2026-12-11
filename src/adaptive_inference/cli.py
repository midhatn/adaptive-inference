import argparse
import asyncio
import contextlib
from dataclasses import asdict
import json
import os
from pathlib import Path
import shutil
import signal
import stat
import sys
from urllib.parse import urlsplit
import uuid

from aiohttp import ClientError, ClientSession, ClientTimeout, UnixConnector, web

from . import __version__
from .adapters import list_profiles
from .config import env_secret, load_config
from .context_budget import plan_context_budget
from .demo import run_demo
from .gateway import create_app


_COLAB_CONTROL_MAX_BYTES = 4 * 1024 * 1024
_COLAB_CONTROL_STATE_NAME = "control-state.json"
_COLAB_CONTROL_SCHEMA = "adaptive.colab.control-state.v1"


def _write_atomic_json(path: Path, payload: dict, *, mode: int = 0o600) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.tmp.{uuid.uuid4().hex}")
    encoded = (json.dumps(payload, indent=2, sort_keys=True) + "\n").encode("utf-8")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, mode)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(encoded)
            stream.flush()
            os.fsync(stream.fileno())
    except BaseException:
        with contextlib.suppress(OSError):
            tmp.unlink()
        raise
    os.replace(tmp, path)
    if os.name != "nt":
        os.chmod(path, mode)


def _redact_secret(text: str, secret: str | None) -> str:
    if not secret:
        return text
    return text.replace(secret, "[REDACTED]")


def _load_colab_control_connection(local_dir: Path) -> tuple[str, str]:
    root = Path(local_dir).expanduser().resolve()
    state_path = root / _COLAB_CONTROL_STATE_NAME
    if not state_path.is_file():
        raise FileNotFoundError(f"Colab control state not found at {state_path}")
    try:
        state = json.loads(state_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ValueError(f"Invalid Colab control state file: {exc}") from exc
    if not isinstance(state, dict):
        raise ValueError("Colab control state must be a JSON object")

    control_url = state.get("control_url")
    if not isinstance(control_url, str) or not control_url.strip():
        raise ValueError("Colab control state missing control_url")
    control_url = control_url.strip()

    raw_token_path = state.get("token_path")
    if raw_token_path is None:
        token_path = root / "control.token"
    elif isinstance(raw_token_path, str) and raw_token_path.strip():
        token_path = Path(raw_token_path).expanduser().resolve()
        if not token_path.is_relative_to(root):
            raise ValueError("Control token path escapes local_dir")
    else:
        raise ValueError("Invalid token_path in Colab control state")

    if not token_path.is_file():
        raise FileNotFoundError(f"Colab control bearer token missing at {token_path}")
    if os.name != "nt":
        mode = stat.S_IMODE(token_path.stat().st_mode)
        if mode & 0o077:
            raise ValueError("Colab control token permissions are too permissive; expected 0600")
    token = token_path.read_text(encoding="utf-8").strip()
    if not token:
        raise ValueError("Colab control bearer token is empty")
    return control_url, token


async def _colab_control_request(
    local_dir: Path,
    method: str,
    endpoint: str,
    payload: dict | None = None,
    *,
    timeout_s: float = 15.0,
) -> dict:
    control_url, token = _load_colab_control_connection(local_dir)
    connector = None
    if control_url.startswith("unix://"):
        sock_path = control_url[len("unix://"):]
        if not sock_path:
            raise ValueError("Empty unix:// control socket path")
        connector = UnixConnector(path=sock_path)
        base_url = "http://localhost"
    else:
        parsed = urlsplit(control_url)
        host = (parsed.hostname or "").lower()
        if (
            parsed.scheme != "http"
            or host not in ("127.0.0.1", "localhost", "::1")
            or parsed.port is None
            or parsed.username
            or parsed.password
        ):
            raise ValueError("Control URL must target local loopback HTTP or unix:// socket")
        base_url = f"{parsed.scheme}://{parsed.netloc}".rstrip("/")

    headers = {"Authorization": f"Bearer {token}"}
    try:
        async with ClientSession(
            connector=connector,
            timeout=ClientTimeout(total=timeout_s),
            trust_env=False,
        ) as session:
            req_kwargs: dict = {"headers": headers, "allow_redirects": False}
            if payload is not None:
                req_kwargs["json"] = payload
            async with session.request(method, base_url + endpoint, **req_kwargs) as resp:
                if resp.content_length is not None and resp.content_length > _COLAB_CONTROL_MAX_BYTES:
                    raise RuntimeError("Colab control response exceeds 4 MiB")
                buf = bytearray()
                async for chunk in resp.content.iter_chunked(64 * 1024):
                    if len(buf) + len(chunk) > _COLAB_CONTROL_MAX_BYTES:
                        raise RuntimeError("Colab control response exceeds 4 MiB")
                    buf.extend(chunk)
                try:
                    data = json.loads(buf.decode("utf-8")) if buf else {}
                except (UnicodeDecodeError, ValueError) as exc:
                    raise RuntimeError(f"Colab control returned invalid JSON (HTTP {resp.status})") from exc
                if not isinstance(data, dict):
                    raise RuntimeError(f"Colab control returned unexpected JSON shape (HTTP {resp.status})")
                if resp.status >= 400:
                    err = data.get("error") if isinstance(data.get("error"), dict) else {}
                    code = err.get("code") or f"http_{resp.status}"
                    msg = err.get("message") or code
                    raise RuntimeError(_redact_secret(f"Colab control error ({code}): {msg}", token))
                return data
    except (ClientError, OSError, ValueError, RuntimeError) as exc:
        if isinstance(exc, RuntimeError):
            raise RuntimeError(_redact_secret(str(exc), token)) from None
        raise type(exc)(_redact_secret(str(exc), token)) from None


def _resolve_llamacpp_config_path(profile, local_dir: Path, profile_path: Path) -> Path:
    for candidate in (
        local_dir / "llamacpp.json",
        profile.llamacpp_dir / "llamacpp.json",
        profile_path.expanduser().resolve().parent / "llamacpp.json",
    ):
        if candidate.is_file():
            return candidate
    return local_dir / "llamacpp.json"


def _resolve_llamacpp_preset_path(profile, local_dir: Path, profile_path: Path) -> Path:
    for candidate in (
        local_dir / "llamacpp-models.ini",
        profile.llamacpp_dir / "llamacpp-models.ini",
        profile_path.expanduser().resolve().parent / "llamacpp-models.ini",
    ):
        if candidate.is_file():
            return candidate
    return local_dir / "llamacpp-models.ini"


def _resolve_llamacpp_executable(profile) -> tuple[str, tuple[str, ...]]:
    for candidate in (
        profile.llamacpp_dir / "build" / "bin" / "llama-server",
        profile.llamacpp_dir / "bin" / "llama-server",
        profile.llamacpp_dir / "llama-server",
    ):
        if candidate.is_file():
            lib_dirs = (str(candidate.parent),)
            return str(candidate), lib_dirs
    which = shutil.which("llama-server")
    if which:
        return which, (str(Path(which).parent),)
    return "llama-server", ()


def _build_llamacpp_launch_spec(profile, local_dir: Path, profile_path: Path):
    from .colab.llamacpp_adapter import LlamaCppLaunchSpec

    cfg_path = _resolve_llamacpp_config_path(profile, local_dir, profile_path)
    if cfg_path.is_file():
        return LlamaCppLaunchSpec.from_config_file(cfg_path)

    exe, lib_dirs = _resolve_llamacpp_executable(profile)
    preset_path = _resolve_llamacpp_preset_path(profile, local_dir, profile_path)
    model_path = profile.model_dir / "Qwen3.8-Flash-Next-GSQ-RCO-IQ3_S-00001-of-00002.gguf"
    mmproj_path: Path | None = None
    if profile.model_dir.is_dir():
        ggufs = sorted(p for p in profile.model_dir.glob("*.gguf") if p.is_file())
        mmprojs = [p for p in ggufs if "mmproj" in p.name.lower()]
        weights = [p for p in ggufs if "mmproj" not in p.name.lower()]
        if weights:
            model_path = weights[0]
        if mmprojs:
            mmproj_path = mmprojs[0]

    return LlamaCppLaunchSpec(
        executable=exe,
        model_path=model_path,
        preset_path=preset_path,
        mmproj_path=mmproj_path,
        port=profile.backend_port,
        low_ram_t4=(profile.runtime_tier == "t4"),
        load_mode=profile.load_mode,
        lazy_mode=profile.lazy_mode,
        moe_cache_mib=profile.moe_cache_mib,
        moe_cache_cpu_share=profile.moe_cache_cpu_share,
        cache_ram_mib=profile.cache_ram_mib,
        ctx_size=profile.max_context,
        max_tokens=profile.max_tokens,
        cache_type_k=profile.kv_cache_type,
        cache_type_v=profile.kv_cache_type,
        no_mmproj_offload=profile.no_mmproj_offload,
        reasoning_effort=profile.reasoning_effort,
        reasoning_budget_tokens=profile.reasoning_budget_tokens,
        split_mode=profile.split_mode,
        tensor_split=profile.tensor_split,
        cwd=profile.llamacpp_dir if profile.llamacpp_dir.is_dir() else None,
        lib_dirs=lib_dirs,
    )


def _resolve_strata_config_path(profile, local_dir: Path, profile_path: Path) -> Path:
    for candidate in (
        local_dir / "strata.json",
        profile.strata_dir / "strata.json",
        profile_path.expanduser().resolve().parent / "strata.json",
    ):
        if candidate.is_file():
            return candidate
    return local_dir / "strata.json"


def _resolve_strata_executable(profile) -> tuple[str, str, Path | None]:
    control_dir = profile.strata_dir / "control"
    resolved_control = control_dir if control_dir.is_dir() else None
    py_exe = str(profile.host_python) if profile.host_python.is_file() else sys.executable
    if resolved_control is not None:
        for bundled in (
            resolved_control / "python" / "bin" / "python3",
            resolved_control / "python" / "bin" / "python",
            resolved_control / "python" / "python.exe",
        ):
            if bundled.is_file():
                py_exe = str(bundled)
                break
        if (resolved_control / "serve" / "server.py").is_file():
            return py_exe, "serve_module", resolved_control
        if (resolved_control / "strata.py").is_file():
            return py_exe, "strata_py", resolved_control
    engine_bin = profile.strata_dir / "engine" / "strata"
    if engine_bin.is_file():
        return str(engine_bin), "strata_cli", resolved_control
    root_bin = profile.strata_dir / "strata"
    if root_bin.is_file():
        return str(root_bin), "strata_cli", resolved_control
    return "strata", "strata_cli", resolved_control


async def _colab_start(args) -> dict:
    from .colab.colab_host import ColabHost
    from .colab.linux_activity import ColabContentionPolicy, LinuxActivityReader
    from .colab.nvml_linux import LinuxNvmlReader, NvmlUnavailableError
    from .colab.llamacpp_adapter import LlamaCppLinuxAdapter
    from .colab.profile import ColabProfile
    from .colab.strata_adapter import StrataLaunchSpec, StrataLinuxAdapter

    profile = ColabProfile.load(args.profile)
    local_dir = args.local_dir.expanduser().resolve()
    persist_dir = args.persist_dir.expanduser().resolve() if args.persist_dir is not None else profile.persist_dir

    nvml_reader = None
    try:
        nvml_reader = LinuxNvmlReader()
    except NvmlUnavailableError:
        nvml_reader = None

    parked = bool(args.parked)
    raw_timeout = getattr(args, "startup_timeout", None)
    startup_timeout_s = (
        float(raw_timeout)
        if raw_timeout is not None
        else (30.0 if parked else 300.0)
    )
    adapter_ready_timeout_s = (
        float(raw_timeout)
        if raw_timeout is not None
        else (120.0 if parked else 300.0)
    )

    if profile.backend_kind == "llamacpp":
        spec = _build_llamacpp_launch_spec(profile, local_dir, args.profile)
        adapter = LlamaCppLinuxAdapter(
            spec,
            nvml_reader=nvml_reader,
            require_low_ram_flags=bool(profile.hardware_envelope.get("require_low_ram_flags", False)),
            state_dir=local_dir,
            ready_timeout_s=adapter_ready_timeout_s,
        )
    else:
        strata_cfg = _resolve_strata_config_path(profile, local_dir, args.profile)
        strata_exe, strata_mode, strata_control_dir = _resolve_strata_executable(profile)
        spec = StrataLaunchSpec(
            executable=strata_exe,
            config_path=strata_cfg,
            ready_file=local_dir / "strata-ready.json",
            port=profile.strata_port,
            mode=strata_mode,
            vram_elastic=profile.vram_elastic,
            low_ram_t4=(profile.runtime_tier == "t4"),
            cwd=strata_control_dir,
            strata_control_dir=strata_control_dir,
        )
        adapter = StrataLinuxAdapter(
            spec,
            nvml_reader=nvml_reader,
            require_low_ram_flags=bool(profile.hardware_envelope.get("require_low_ram_flags", False)),
            state_dir=local_dir,
            ready_timeout_s=adapter_ready_timeout_s,
        )
    policy = ColabContentionPolicy()
    host_ref: list[ColabHost] = []

    def _owned_pgids() -> set[int]:
        if host_ref:
            return host_ref[0].owned_pgids()
        return adapter.owned_pgids()

    reader = LinuxActivityReader(
        nvml_reader=nvml_reader,
        owned_pgids_fn=_owned_pgids,
        interactive_active_fn=lambda: bool(host_ref and host_ref[0].interactive_requests_active()),
    )
    host = ColabHost(
        profile.gateway,
        local_dir=local_dir,
        persist_dir=persist_dir,
        adapter=adapter,
        policy=policy,
        reader=reader,
        restore_requirements=profile.restore_requirements,
        restore_disk_gib=profile.operational_restore_disk_gib,
    )
    host_ref.append(host)

    state_file = local_dir / _COLAB_CONTROL_STATE_NAME
    loop = asyncio.get_running_loop()
    stop_event = asyncio.Event()

    def _request_stop() -> None:
        stop_event.set()

    for sig_name in ("SIGINT", "SIGTERM"):
        sig = getattr(signal, sig_name, None)
        if sig is not None:
            with contextlib.suppress(NotImplementedError, RuntimeError, ValueError):
                loop.add_signal_handler(sig, _request_stop)

    started_backend_before_host = False
    try:
        if not parked:
            local_dir.mkdir(parents=True, exist_ok=True)
            pre_status = await adapter.status()
            if not (isinstance(pre_status, dict) and pre_status.get("ready") is True):
                await asyncio.wait_for(adapter.start(), timeout=startup_timeout_s)
                started_backend_before_host = True
        startup = await host.start(
            parked=parked,
            timeout_s=min(600.0, max(30.0, startup_timeout_s)),
        )
        started_backend_before_host = False
        state_payload = {
            "schema": _COLAB_CONTROL_SCHEMA,
            "host_pid": os.getpid(),
            "local_dir": str(local_dir),
            "persist_dir": str(persist_dir) if persist_dir is not None else None,
            "control_url": host.bound_control_url,
            "gateway_url": host.bound_gateway_url,
            "token_path": str(host.control_token_path),
            "host_phase": startup.get("host_phase"),
            "waiting_reason": startup.get("waiting_reason"),
        }
        _write_atomic_json(state_file, state_payload, mode=0o600)
        if args.ready_file is not None:
            _write_atomic_json(args.ready_file.expanduser().resolve(), state_payload, mode=0o600)
        print(json.dumps(state_payload), flush=True)

        while not host.closed and not host.closing and not stop_event.is_set():
            await asyncio.sleep(0.1)
    finally:
        await host.close()
        if started_backend_before_host:
            with contextlib.suppress(Exception):
                post_status = await adapter.status()
                owner_id = post_status.get("owner_id") if isinstance(post_status, dict) else None
                if isinstance(post_status, dict) and post_status.get("running") and owner_id:
                    await adapter.stop(owner_id)
        with contextlib.suppress(OSError):
            if state_file.is_file():
                existing = json.loads(state_file.read_text(encoding="utf-8"))
                if isinstance(existing, dict) and existing.get("host_pid") == os.getpid():
                    state_file.unlink()
        if nvml_reader is not None:
            with contextlib.suppress(Exception):
                nvml_reader.close()
    return host.close_result or {"closed": True}


def _handle_colab_command(args) -> int:
    cmd = args.colab_command
    if cmd == "start":
        result = asyncio.run(_colab_start(args))
        print(json.dumps(result, indent=2))
        return 0
    if cmd == "status":
        result = asyncio.run(_colab_control_request(args.local_dir, "GET", "/control/status"))
        print(json.dumps(result, indent=2))
        return 0
    if cmd == "new-task":
        result = asyncio.run(
            _colab_control_request(
                args.local_dir,
                "POST",
                "/control/new_task",
                {
                    "task_id": args.task_id,
                    "prompt": args.objective,
                    "initial_demand": args.demand,
                },
            )
        )
        print(json.dumps(result, indent=2))
        return 0
    if cmd in ("pause", "resume", "cancel", "continue"):
        result = asyncio.run(
            _colab_control_request(
                args.local_dir,
                "POST",
                f"/control/{cmd}",
                {"task_id": args.task_id},
            )
        )
        print(json.dumps(result, indent=2))
        return 0
    if cmd == "stop":
        result = asyncio.run(_colab_control_request(args.local_dir, "POST", "/control/stop", {}))
        print(json.dumps(result, indent=2))
        return 0
    if cmd == "verify-profile":
        from .colab.profile import ColabProfile, verify_colab_environment

        profile = ColabProfile.load(args.profile)
        result = verify_colab_environment(profile, required_tools=args.require_tool)
        print(json.dumps(result, indent=2))
        return 0
    if cmd == "sync-state":
        from .colab.boot_state import restore_state_snapshot, sync_state_snapshot

        if args.restore:
            result = restore_state_snapshot(args.persist_dir, args.local_dir)
        else:
            result = sync_state_snapshot(args.local_dir, args.persist_dir)
        print(json.dumps(result, indent=2))
        return 0
    raise ValueError(f"Unsupported colab subcommand: {cmd!r}")


async def doctor(config):
    key = env_secret(config.backend_key_env)
    headers = {"Authorization": "Bearer " + key} if key else {}
    async with ClientSession(timeout=ClientTimeout(total=15), trust_env=False) as client:
        async with client.get(config.backend_url + "/models", headers=headers, allow_redirects=False) as response:
            if response.status != 200:
                raise ValueError(f"Backend model discovery failed (HTTP {response.status})")
            limit = 1024 * 1024
            if response.content_length is not None and response.content_length > limit:
                raise ValueError("Backend model discovery exceeds 1 MiB")
            data = bytearray()
            async for chunk in response.content.iter_chunked(64 * 1024):
                if len(data) + len(chunk) > limit:
                    raise ValueError("Backend model discovery exceeds 1 MiB")
                data.extend(chunk)
            models = json.loads(data)
            if (not isinstance(models, dict) or not isinstance(models.get("data"), list)
                    or any(not isinstance(row, dict) or not isinstance(row.get("id"), str)
                           or not row["id"].strip() for row in models["data"])):
                raise ValueError("Backend model discovery returned an invalid model list")
    return {"reachable": True, "backend": config.backend_kind,
            "models": [row["id"] for row in models["data"]],
            "inference_tested": False}


def main(argv=None):
    parser = argparse.ArgumentParser(description="Adaptive scheduling for existing inference servers")
    parser.add_argument("--version", action="version", version=__version__)
    sub = parser.add_subparsers(dest="command", required=True)
    for name in ("serve", "doctor"):
        sub.add_parser(name).add_argument("--config", required=True)
    sub.add_parser("profiles")
    sub.add_parser("demo").add_argument("--output", type=Path)
    desktop = sub.add_parser("desktop", help="Run an explicit Windows IQ3_S file task, initially paused")
    desktop.add_argument("--profile", type=Path, required=True)
    desktop.add_argument("--run", type=Path, required=True, help="Fresh local state directory")
    desktop.add_argument("--task-spec", type=Path, help="TaskSpec JSON; omit to use the retained orders example")
    desktop.add_argument("--task-inputs", type=Path, help="Directory containing only the task's declared input sources")
    prepare = sub.add_parser("prepare-task", help="Prepare an objective and selected files for the desktop host")
    prepare.add_argument("--destination", type=Path, required=True, help="New task folder under an existing parent")
    objective = prepare.add_mutually_exclusive_group(required=True)
    objective.add_argument("--prompt", help="Original task objective")
    objective.add_argument("--prompt-file", type=Path, help="UTF-8 file containing the original objective")
    prepare.add_argument("--input", type=Path, action="append", default=[], help="Selected input file; repeat for each file")
    prepare.add_argument("--output", default="answer.txt", help="Create-only output filename (default: answer.txt)")
    prepare.add_argument("--format", choices=("text", "json"), default="text", help="Output format (default: text)")
    prepare.add_argument("--max-chars", type=int, default=4096, help="Output character limit, at most 4096")
    budget = sub.add_parser("budget", help="Plan output room from a complete rendered prompt token count")
    for name in ("context-tokens", "prompt-tokens", "required-output-tokens"):
        budget.add_argument("--" + name, type=int, required=True)
    for name in ("reasoning-tokens", "answer-tokens"):
        budget.add_argument("--" + name, type=int, default=0)

    colab = sub.add_parser("colab", help="Run or control the headless Colab T4/L4 host")
    colab_sub = colab.add_subparsers(dest="colab_command", required=True)

    colab_start = colab_sub.add_parser("start", help="Start the persistent headless ColabHost")
    colab_start.add_argument("--profile", type=Path, required=True)
    colab_start.add_argument("--local-dir", type=Path, required=True)
    colab_start.add_argument("--persist-dir", type=Path)
    colab_start.add_argument("--parked", action="store_true")
    colab_start.add_argument("--ready-file", type=Path)
    colab_start.add_argument(
        "--startup-timeout",
        type=float,
        default=None,
        help="Optional startup/load timeout in seconds (default: 30 parked, 300 unparked)",
    )

    colab_status = colab_sub.add_parser("status", help="Fetch live ColabHost control status")
    colab_status.add_argument("--local-dir", type=Path, required=True)

    colab_new = colab_sub.add_parser("new-task", help="Create a durable task on ColabHost")
    colab_new.add_argument("--local-dir", type=Path, required=True)
    colab_new.add_argument("--task-id", required=True)
    colab_new.add_argument("--objective", required=True)
    colab_new.add_argument("--demand", choices=("waiting", "active"), default="waiting")

    for cmd_name in ("pause", "resume", "cancel", "continue"):
        cmd_parser = colab_sub.add_parser(cmd_name, help=f"Send {cmd_name} command to ColabHost")
        cmd_parser.add_argument("--local-dir", type=Path, required=True)
        cmd_parser.add_argument("--task-id", required=True)

    colab_stop = colab_sub.add_parser("stop", help="Request clean shutdown of ColabHost")
    colab_stop.add_argument("--local-dir", type=Path, required=True)

    colab_verify = colab_sub.add_parser("verify-profile", help="Verify ColabProfile, wheel RECORD, and tool SHA-256s")
    colab_verify.add_argument("--profile", type=Path, required=True)
    colab_verify.add_argument("--require-tool", action="append", default=[])

    colab_sync = colab_sub.add_parser("sync-state", help="Atomically sync or restore state snapshots")
    colab_sync.add_argument("--local-dir", type=Path, required=True)
    colab_sync.add_argument("--persist-dir", type=Path, required=True)
    colab_sync.add_argument("--restore", action="store_true")

    args = parser.parse_args(argv)
    try:
        if args.command == "colab":
            return _handle_colab_command(args)
        elif args.command == "prepare-task":
            from .task_prepare import prepare_task
            result = prepare_task(args.destination, prompt=args.prompt, prompt_file=args.prompt_file,
                                  inputs=args.input, output=args.output, output_format=args.format,
                                  max_chars=args.max_chars)
            print(json.dumps(result, indent=2))
        elif args.command == "desktop":
            from .desktop.composition import execute
            options = {} if args.task_spec is None and args.task_inputs is None else {
                "task_spec":args.task_spec, "task_inputs":args.task_inputs}
            result = execute(args.profile, args.run, **options)
            print(json.dumps({key: result.get(key) for key in
                              ("clean_stop", "task_completed", "worker_outcome",
                               "semantic_validation", "validated_artifacts")}))
            return 0 if result["clean_stop"] else 1
        elif args.command == "budget":
            plan = plan_context_budget(context_tokens=args.context_tokens, prompt_tokens=args.prompt_tokens,
                        required_output_tokens=args.required_output_tokens,
                        reasoning_tokens=args.reasoning_tokens, answer_tokens=args.answer_tokens)
            print(json.dumps(asdict(plan), indent=2))
            return 0 if plan.status == "ready" else 1
        elif args.command == "profiles":
            print(json.dumps([{"id": p.id, "name": p.name, "base_url": p.base_url,
                               "endpoints": sorted(p.endpoints), "documentation": p.docs_url} for p in list_profiles()], indent=2))
        elif args.command == "demo":
            result = asyncio.run(run_demo())
            text = json.dumps(result, indent=2) + "\n"
            if args.output:
                args.output.write_text(text, encoding="utf-8")
            print(text, end="")
        else:
            config = load_config(args.config)
            if args.command == "doctor":
                print(json.dumps(asyncio.run(doctor(config)), indent=2))
            else:
                web.run_app(create_app(config), host=config.host, port=config.port,
                            access_log=None, handler_cancellation=False, shutdown_timeout=30)
    except (ValueError, TypeError, OSError, ClientError, RuntimeError) as exc:
        print(f"adaptive-inference: {exc}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        print("adaptive-inference: interrupted", file=sys.stderr)
        return 130
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
