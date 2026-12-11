# SPDX-License-Identifier: Apache-2.0
"""Linux/Colab tool recipes, active-tool PGID interruption, and ComfyUI v0.47.4 validation.

Preserves `TaskSpec` (`task_spec.py`) recipe IDs `cpp17-stdout.v1` and
`nvenc-testclip.v1` and their exact oracles while parameterizing Linux execution
(`cmake` with `Unix Makefiles`, `g++`, `ctest`, `program` without `.exe`, and
`ffmpeg` `h264_nvenc` + `ffprobe`) under `PosixJob` PGID/pidfd containment and
Colab-accurate `ToolRequirements` (T4/L4).

Also implements the ComfyUI `v0.47.4` media recipe preflight capacity refusal
(preserving `Turbo Q8_0` and `MiniMax-H3 Ref2VA Q8` without quant downgrades),
the `ffprobe`/`ffmpeg` technical + content A/V sync validator (`validate_media_output`),
and the explicit semantic audio-review preflight contract.
"""
from __future__ import annotations

import asyncio
from copy import deepcopy
from dataclasses import dataclass, field
import hashlib
import json
import math
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import signal
import stat
import struct
import subprocess
import time
from typing import Any, Callable, Sequence
import xml.etree.ElementTree as ET

from adaptive_inference.colab.posix_process import (
    PosixJob,
    PosixOps,
    PosixProcessHandle,
    UnsupportedPlatformError,
)
from adaptive_inference.handoff import ToolRequirements
from adaptive_inference.task_spec import (
    COMPILER_RECIPE,
    COMPILER_STATUSES,
    VIDEO_MEDIA,
    VIDEO_RECIPE,
    TaskSpec,
    digest as task_digest,
    strict_json,
)

CPP_RECIPE_ID = COMPILER_RECIPE  # "cpp17-stdout.v1"
VIDEO_RECIPE_ID = VIDEO_RECIPE  # "nvenc-testclip.v1"
CPP_TEST_NAME = "program_stdout"
CPP_ARTIFACT_NAME = "program"
VIDEO_ARTIFACT_NAME = "handoff-video.mp4"

COMFYUI_TARGET_VERSION = "0.47.4"
TURBO_IMAGE_MODEL_NAME = "Unsloth Qwen Image 2.1 Turbo Q8_0"
MINIMAX_H3_VIDEO_MODEL_NAME = "MiniMax-H3 Ref2VA Q8"
TURBO_IMAGE_SPEC: dict[str, Any] = {
    "model": TURBO_IMAGE_MODEL_NAME,
    "quant": "Q8_0",
    "text_encoder": "INT8",
    "vae": "BF16",
    "width": 1024,
    "height": 576,
    "sigma_intervals": 8,
    "sampler": "Euler",
    "cfg": 1.0,
    "reserve_vram_gib": 1.0,
}
MINIMAX_H3_VIDEO_SPEC: dict[str, Any] = {
    "model": MINIMAX_H3_VIDEO_MODEL_NAME,
    "quant": "Q8",
    "text_encoder": "Q4_K_M",
    "video_vae": "INT8",
    "audio_vae": "FP32",
    "width": 960,
    "height": 544,
    "frames": 141,
    "fps": 24.0,
    "steps": 20,
    "native_audio": True,
    "reserve_vram_gib": 0.5,
}
REQUIRED_H3_PROMPT_FIELDS = (
    "subject_definitions",
    "summary",
    "retention_analysis",
    "detailed_description",
    "overall_soundscape",
    "non_diegetic_music",
)

# Colab-accurate ToolRequirements (no Windows 12 GiB commit assumption).
COLAB_CPP_REQUIREMENTS_T4 = ToolRequirements(ram_gib=1.5, commit_gib=1.5, vram_mib=0.0)
COLAB_CPP_REQUIREMENTS_L4 = ToolRequirements(ram_gib=2.0, commit_gib=2.0, vram_mib=0.0)
COLAB_NVENC_REQUIREMENTS_T4 = ToolRequirements(ram_gib=1.5, commit_gib=1.5, vram_mib=1024.0)
COLAB_NVENC_REQUIREMENTS_L4 = ToolRequirements(ram_gib=2.0, commit_gib=2.0, vram_mib=1024.0)
COLAB_COMFY_IMAGE_REQUIREMENTS = ToolRequirements(ram_gib=16.0, commit_gib=16.0, vram_mib=12000.0)
COLAB_COMFY_VIDEO_REQUIREMENTS = ToolRequirements(ram_gib=24.0, commit_gib=24.0, vram_mib=18000.0)

LINUX_CMAKE_TEMPLATE = """cmake_minimum_required(VERSION 3.22)
project(adaptive_cpp LANGUAGES CXX)
set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
add_executable(program program.cpp)
enable_testing()
add_test(NAME program_stdout COMMAND "${CMAKE_COMMAND}"
  "-DPROGRAM=$<TARGET_FILE:program>"
  "-DRECORD_DIR=${CMAKE_CURRENT_BINARY_DIR}"
  "-DEXPECTED=${CMAKE_CURRENT_SOURCE_DIR}/expected.stdout"
  -P "${CMAKE_CURRENT_SOURCE_DIR}/check.cmake")
set_tests_properties(program_stdout PROPERTIES TIMEOUT 15)
"""

LINUX_CHECK_TEMPLATE = """execute_process(COMMAND "${PROGRAM}" RESULT_VARIABLE status
  OUTPUT_FILE "${RECORD_DIR}/program.stdout"
  ERROR_FILE "${RECORD_DIR}/program.stderr" TIMEOUT 10)
file(WRITE "${RECORD_DIR}/program.exit" "${status}")
if(NOT "${status}" STREQUAL "0")
  message(FATAL_ERROR "Program did not exit successfully")
endif()
file(SHA256 "${EXPECTED}" expected_hash)
file(SHA256 "${RECORD_DIR}/program.stdout" actual_hash)
if(NOT "${actual_hash}" STREQUAL "${expected_hash}")
  message(FATAL_ERROR "Program stdout did not match the task's exact expected bytes")
endif()
"""

_GIB = 1024 * 1024 * 1024
_MIB = 1024 * 1024
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")


class RecipeInterrupted(RuntimeError):
    """Raised when `grant.interruption` fires mid-stage and PGID cleanup runs."""


class RecipeCleanupError(RuntimeError):
    """Raised when tool PGID exit or pidfd join remains unconfirmed."""


class InsufficientHardwareCapacityError(RuntimeError):
    """Raised when hardware RAM/VRAM/disk is below unaltered model requirements."""

    def __init__(self, message: str, *, deficit_report: dict[str, Any]) -> None:
        super().__init__(message)
        self.deficit_report = deepcopy(deficit_report)
        self.waiting_reason = "insufficient_resources"
        self.error_code = "insufficient_hardware_capacity"


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with Path(path).open("rb") as stream:
        while True:
            chunk = stream.read(64 * 1024)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def _is_sha256(value: Any) -> bool:
    return type(value) is str and _SHA256_RE.fullmatch(value) is not None


def _is_safe_relative(value: Any) -> bool:
    return (
        type(value) is str
        and bool(value)
        and "\\" not in value
        and ":" not in value
        and not PurePosixPath(value).is_absolute()
        and all(part not in ("", ".", "..") for part in value.split("/"))
    )


def _plain_workspace_path(path: Path, *, directory: bool = False) -> None:
    info = path.lstat()
    if getattr(info, "st_file_attributes", 0) & 0x400:
        raise ValueError(f"Reparse/offline path rejected: {path}")
    ok = stat.S_ISDIR(info.st_mode) if directory else stat.S_ISREG(info.st_mode)
    if not ok:
        raise ValueError(f"Expected ordinary {'directory' if directory else 'file'} without symlinks: {path}")


def _validate_env_tuple(environment: tuple[tuple[str, str], ...]) -> None:
    if (
        type(environment) is not tuple
        or any(
            type(pair) is not tuple
            or len(pair) != 2
            or any(type(v) is not str or "\x00" in v for v in pair)
            or not pair[0]
            or "=" in pair[0]
            for pair in environment
        )
        or len({pair[0].casefold() for pair in environment}) != len(environment)
    ):
        raise ValueError("Explicit unambiguous environment tuple required")


@dataclass(frozen=True)
class LinuxExecutable:
    """Pinned Linux tool binary allowing standard distribution symlinks (e.g. g++ -> g++-13)."""

    path: Path
    sha256: str

    @classmethod
    def from_path(cls, path: Path | str) -> LinuxExecutable:
        """Resolve an existing executable path and pin its current SHA-256."""
        raw = Path(path)
        if not raw.is_absolute():
            raise ValueError(f"Explicit absolute executable path required, got {path!r}")
        resolved = raw.resolve(strict=True)
        if not resolved.is_file():
            raise ValueError(f"Executable does not resolve to a regular file: {raw}")
        exe = cls(path=raw, sha256=_sha256_file(resolved))
        exe.verify()
        return exe

    def verify(self) -> Path:
        if not isinstance(self.path, Path):
            raise ValueError("Explicit Path required for LinuxExecutable")
        if not self.path.is_absolute() or not _is_sha256(self.sha256):
            raise ValueError("Explicit absolute executable path and lowercase SHA-256 required")
        resolved = self.path.resolve(strict=True)
        if not resolved.is_file():
            raise ValueError(f"Pinned executable does not resolve to a regular file: {self.path}")
        if _sha256_file(resolved) != self.sha256:
            raise ValueError(f"Prepared Linux executable SHA-256 mismatch: {self.path}")
        return resolved


@dataclass(frozen=True)
class LinuxCompilerSettings:
    """Host-prepared Linux CMake/g++/CTest settings with Colab-accurate requirements."""

    cmake: LinuxExecutable
    ctest: LinuxExecutable
    compiler: LinuxExecutable
    environment: tuple[tuple[str, str], ...] = ()
    make: LinuxExecutable | None = None
    parallel_jobs: int = 2
    job_memory_mib: int | None = 2048
    max_seconds: float = 90.0
    requirements: ToolRequirements = COLAB_CPP_REQUIREMENTS_T4


@dataclass(frozen=True)
class LinuxCompilerRecipe:
    """Immutable Linux `cpp17-stdout.v1` recipe using Unix Makefiles and g++."""

    cmake: LinuxExecutable
    ctest: LinuxExecutable
    compiler: LinuxExecutable
    source: Path
    source_files: tuple[tuple[str, str], ...]
    run: Path
    artifact: str = CPP_ARTIFACT_NAME
    expected_tests: tuple[str, ...] = (CPP_TEST_NAME,)
    parallel_jobs: int = 2
    requirements: ToolRequirements = COLAB_CPP_REQUIREMENTS_T4
    job_memory_mib: int | None = 2048
    max_seconds: float = 90.0
    environment: tuple[tuple[str, str], ...] = ()
    make: LinuxExecutable | None = None
    operation_id: str | None = None

    @property
    def recipe_id(self) -> str:
        return CPP_RECIPE_ID

    @property
    def build(self) -> Path:
        return self.run / "build"

    def verify(self, *, fresh: bool = False) -> None:
        if (
            not isinstance(self.source, Path)
            or not isinstance(self.run, Path)
            or not self.source.is_absolute()
            or not self.run.is_absolute()
            or type(self.parallel_jobs) is not int
            or not 1 <= self.parallel_jobs <= 16
            or (
                self.job_memory_mib is not None
                and (type(self.job_memory_mib) is not int or not 64 <= self.job_memory_mib <= 65536)
            )
            or type(self.max_seconds) not in (int, float)
            or not math.isfinite(self.max_seconds)
            or not 0 < self.max_seconds <= 900
            or not isinstance(self.requirements, ToolRequirements)
            or not _is_safe_relative(self.artifact)
            or type(self.expected_tests) is not tuple
            or not 1 <= len(self.expected_tests) <= 64
            or any(type(v) is not str or not v or len(v) > 256 for v in self.expected_tests)
            or len(set(self.expected_tests)) != len(self.expected_tests)
        ):
            raise ValueError("Bounded trusted Linux compiler recipe required")

        _plain_workspace_path(self.source, directory=True)
        _plain_workspace_path(self.run.parent, directory=True)
        src_res, run_res = self.source.resolve(), self.run.resolve()
        if src_res == run_res or src_res in run_res.parents or run_res in src_res.parents:
            raise ValueError("Separate source and output directories required")
        if fresh and self.run.exists():
            raise ValueError("Recipe output already exists; no replay or overwrite")

        _validate_env_tuple(self.environment)
        for tool in (self.cmake, self.ctest, self.compiler):
            if not isinstance(tool, LinuxExecutable):
                raise ValueError("Pinned LinuxExecutable required")
            tool.verify()
        if self.make is not None:
            if not isinstance(self.make, LinuxExecutable):
                raise ValueError("Pinned LinuxExecutable required for make")
            self.make.verify()

        if (
            type(self.source_files) is not tuple
            or not 1 <= len(self.source_files) <= 256
            or any(
                type(row) is not tuple or len(row) != 2 or not _is_safe_relative(row[0]) or not _is_sha256(row[1])
                for row in self.source_files
            )
            or len(dict(self.source_files)) != len(self.source_files)
        ):
            raise ValueError("Complete bounded source manifest required")

        found: dict[str, str] = {}
        total = 0
        dirs = [self.source]
        while dirs:
            for p in dirs.pop().iterdir():
                if p.is_dir():
                    _plain_workspace_path(p, directory=True)
                    dirs.append(p)
                else:
                    _plain_workspace_path(p)
                    total += p.stat().st_size
                    if len(found) >= 256 or total > 4 * 1024 * 1024:
                        raise ValueError("Recipe source exceeds bounds")
                    found[p.relative_to(self.source).as_posix()] = _sha256_file(p)
        if found != dict(self.source_files) or "CMakeLists.txt" not in found:
            raise ValueError("Prepared compiler source changed")

    def commands(self) -> tuple[tuple[str, list[str]], ...]:
        """Fixed Unix Makefiles CMake/g++/CTest stages (no ninja/clang++)."""
        configure_cmd = [
            str(self.cmake.path),
            "-S",
            str(self.source),
            "-B",
            str(self.build),
            "-G",
            "Unix Makefiles",
            "-DCMAKE_BUILD_TYPE=Release",
            "-DCMAKE_CXX_COMPILER=" + self.compiler.path.as_posix(),
        ]
        if self.make is not None:
            configure_cmd.append("-DCMAKE_MAKE_PROGRAM=" + self.make.path.as_posix())
        return (
            ("configure", configure_cmd),
            (
                "build",
                [
                    str(self.cmake.path),
                    "--build",
                    str(self.build),
                    "--parallel",
                    str(self.parallel_jobs),
                ],
            ),
            (
                "test",
                [
                    str(self.ctest.path),
                    "--test-dir",
                    str(self.build),
                    "--parallel",
                    str(self.parallel_jobs),
                    "--output-on-failure",
                    "--no-tests=error",
                    "--output-junit",
                    str(self.run / "tests.xml"),
                ],
            ),
        )


def _cpp_content(spec: TaskSpec, args: dict[str, Any]) -> dict[str, bytes]:
    if type(spec) is not TaskSpec or spec.compiler is None:
        raise ValueError("Explicit compiler TaskSpec contract required")
    verdict = spec.validate_compiler_args(args)
    if not verdict.accepted:
        raise ValueError(verdict.feedback)
    return {
        "CMakeLists.txt": LINUX_CMAKE_TEMPLATE.encode("utf-8"),
        "check.cmake": LINUX_CHECK_TEMPLATE.encode("utf-8"),
        "program.cpp": args["source"].encode("utf-8"),
        "expected.stdout": spec.compiler["expected_stdout"].encode("utf-8"),
    }


def prepare_linux_cpp_recipe(
    settings: LinuxCompilerSettings,
    *,
    spec: TaskSpec,
    args: dict[str, Any],
    operation_id: str,
    root: Path | str,
) -> LinuxCompilerRecipe:
    """Prepare one immutable Linux `cpp17-stdout.v1` snapshot for an authorized operation."""
    if not isinstance(settings, LinuxCompilerSettings) or not re.fullmatch(r"[0-9a-f]{32}", operation_id):
        raise ValueError("Trusted LinuxCompilerSettings and 32-hex operation_id required")
    content = _cpp_content(spec, args)
    root_path = Path(root)
    _plain_workspace_path(root_path, directory=True)
    if not root_path.is_absolute() or root_path.resolve() != root_path:
        raise ValueError("Absolute ordinary operation root required")
    for tool in (settings.cmake, settings.ctest, settings.compiler):
        tool.verify()
    if settings.make is not None:
        settings.make.verify()

    area = root_path / operation_id
    area.mkdir()
    source = area / "source"
    source.mkdir()
    for name, raw in content.items():
        with (source / name).open("xb") as stream:
            stream.write(raw)
            stream.flush()
            os.fsync(stream.fileno())

    recipe = LinuxCompilerRecipe(
        cmake=settings.cmake,
        ctest=settings.ctest,
        compiler=settings.compiler,
        make=settings.make,
        source=source,
        source_files=tuple(sorted((name, hashlib.sha256(raw).hexdigest()) for name, raw in content.items())),
        run=area / "run",
        artifact=CPP_ARTIFACT_NAME,
        expected_tests=(CPP_TEST_NAME,),
        parallel_jobs=settings.parallel_jobs,
        requirements=settings.requirements,
        job_memory_mib=settings.job_memory_mib,
        max_seconds=settings.max_seconds,
        environment=settings.environment,
        operation_id=operation_id,
    )
    recipe.verify(fresh=True)
    return recipe


def _inspect_cpp_outputs(recipe: LinuxCompilerRecipe) -> dict[str, Any]:
    artifact = recipe.build / recipe.artifact
    if recipe.build.resolve() not in artifact.resolve().parents:
        raise ValueError("Compiler artifact escaped its build directory")
    _plain_workspace_path(artifact)
    if not 0 < artifact.stat().st_size <= 64 * 1024 * 1024:
        raise ValueError("Compiler artifact is absent, empty, or exceeds bounds")
    report = recipe.run / "tests.xml"
    _plain_workspace_path(report)
    if report.stat().st_size > 1024 * 1024:
        raise ValueError("CTest report exceeds bounds")
    root = ET.fromstring(report.read_bytes())
    cases = list(root.iter("testcase"))
    if (
        len(cases) != len(recipe.expected_tests)
        or {case.get("name") for case in cases} != set(recipe.expected_tests)
        or any(case.find(tag) is not None for case in cases for tag in ("failure", "error", "skipped"))
    ):
        raise ValueError("CTest did not pass the exact declared tests")
    stdout_path = recipe.build / "program.stdout"
    exit_path = recipe.build / "program.exit"
    _plain_workspace_path(stdout_path)
    _plain_workspace_path(exit_path)
    if exit_path.read_bytes().strip() != b"0":
        raise ValueError("Compiled program did not exit zero")
    return {
        "artifact_sha256": _sha256_file(artifact),
        "artifact_bytes": artifact.stat().st_size,
        "stdout_sha256": _sha256_file(stdout_path),
        "test_report_sha256": _sha256_file(report),
        "tests_passed": list(recipe.expected_tests),
    }


def verify_linux_cpp_artifacts(
    root: Path | str,
    *,
    spec: TaskSpec,
    args: dict[str, Any],
    operation_id: str,
    result: dict[str, Any],
) -> dict[str, Any]:
    """Read-only verification of prepared source, terminal receipt, and Linux `program` artifacts."""
    if not re.fullmatch(r"[0-9a-f]{32}", operation_id):
        raise ValueError("Exact 32-hex operation_id required")
    content = _cpp_content(spec, args)
    root_path = Path(root)
    _plain_workspace_path(root_path, directory=True)
    if not root_path.is_absolute() or root_path.resolve() != root_path:
        raise ValueError("Absolute ordinary operation root required")
    area = root_path / operation_id
    source, run = area / "source", area / "run"
    for d in (area, source, run):
        _plain_workspace_path(d, directory=True)
    if {p.name for p in source.iterdir()} != set(content):
        raise ValueError("Prepared compiler source set changed")
    for name, raw in content.items():
        path = source / name
        _plain_workspace_path(path)
        if path.stat().st_size != len(raw) or _sha256_file(path) != hashlib.sha256(raw).hexdigest():
            raise ValueError("Prepared compiler input changed")
    if (
        type(result) is not dict
        or result.get("operation_id") != operation_id
        or result.get("recipe_id") != CPP_RECIPE_ID
        or result.get("owned_processes_exited") is not True
        or result.get("status") not in COMPILER_STATUSES
    ):
        raise ValueError("Known joined Linux compiler result required")
    receipt_path = run / "receipt.json"
    _plain_workspace_path(receipt_path)
    if _sha256_file(receipt_path) != result.get("receipt_sha256"):
        raise ValueError("Terminal recipe receipt SHA-256 mismatch")

    answer = {"source_sha256": hashlib.sha256(content["program.cpp"]).hexdigest()}
    if result["status"] == "passed":
        build = run / "build"
        _plain_workspace_path(build, directory=True)
        expected_stdout_sha = hashlib.sha256(content["expected.stdout"]).hexdigest()
        for name, expected in (
            (CPP_ARTIFACT_NAME, result.get("artifact_sha256")),
            ("program.stdout", expected_stdout_sha),
        ):
            p = build / name
            _plain_workspace_path(p)
            if _sha256_file(p) != expected:
                raise ValueError("Linux compiler artifact or exact stdout changed")
        _plain_workspace_path(build / "program.exit")
        if (build / "program.exit").read_bytes().strip() != b"0":
            raise ValueError("Executed program did not exit zero")
        _plain_workspace_path(run / "tests.xml")
        if _sha256_file(run / "tests.xml") != result.get("test_report_sha256"):
            raise ValueError("CTest report changed")
        answer["stdout_sha256"] = expected_stdout_sha
    return answer


@dataclass(frozen=True)
class LinuxVideoSettings:
    """Host-prepared Linux FFmpeg/ffprobe settings for `nvenc-testclip.v1`."""

    ffmpeg: LinuxExecutable
    ffprobe: LinuxExecutable
    environment: tuple[tuple[str, str], ...] = ()
    job_memory_mib: int | None = 2048
    max_seconds: float = 90.0
    requirements: ToolRequirements = COLAB_NVENC_REQUIREMENTS_T4


@dataclass(frozen=True)
class LinuxVideoRecipe:
    """Immutable Linux `nvenc-testclip.v1` recipe using `h264_nvenc` + `ffprobe`."""

    ffmpeg: LinuxExecutable
    ffprobe: LinuxExecutable
    run: Path
    environment: tuple[tuple[str, str], ...] = ()
    job_memory_mib: int | None = 2048
    max_seconds: float = 90.0
    requirements: ToolRequirements = COLAB_NVENC_REQUIREMENTS_T4
    artifact: str = VIDEO_ARTIFACT_NAME
    operation_id: str | None = None

    @property
    def recipe_id(self) -> str:
        return VIDEO_RECIPE_ID

    def verify(self, *, fresh: bool = False) -> None:
        if not isinstance(self.run, Path) or not self.run.is_absolute():
            raise ValueError("Absolute video run directory required")
        _plain_workspace_path(self.run.parent, directory=True)
        if fresh and self.run.exists():
            raise ValueError("Recipe output already exists; consumed runs are never replayed")
        if self.run.exists():
            _plain_workspace_path(self.run, directory=True)
        if self.job_memory_mib is not None and (
            type(self.job_memory_mib) is not int or not 64 <= self.job_memory_mib <= 65536
        ):
            raise ValueError("Bounded job memory limit required")
        if (
            type(self.max_seconds) not in (int, float)
            or not math.isfinite(self.max_seconds)
            or not 0 < self.max_seconds <= 900
        ):
            raise ValueError("Bounded max_seconds required")
        if not isinstance(self.requirements, ToolRequirements):
            raise ValueError("ToolRequirements required")
        _validate_env_tuple(self.environment)
        for tool in (self.ffmpeg, self.ffprobe):
            if not isinstance(tool, LinuxExecutable):
                raise TypeError("Pinned LinuxExecutable required")
            tool.verify()

    def commands(self) -> tuple[tuple[str, list[str]], ...]:
        video = str(self.run / self.artifact)
        return (
            (
                "encode",
                [
                    str(self.ffmpeg.path),
                    "-hide_banner",
                    "-nostdin",
                    "-n",
                    "-f",
                    "lavfi",
                    "-i",
                    "testsrc2=size=1280x720:rate=30",
                    "-t",
                    "3",
                    "-c:v",
                    "h264_nvenc",
                    "-pix_fmt",
                    "yuv420p",
                    "-an",
                    video,
                ],
            ),
            (
                "probe",
                [
                    str(self.ffprobe.path),
                    "-v",
                    "error",
                    "-count_frames",
                    "-select_streams",
                    "v:0",
                    "-show_entries",
                    "stream=codec_name,width,height,nb_read_frames",
                    "-of",
                    "json",
                    video,
                ],
            ),
            (
                "decode",
                [
                    str(self.ffmpeg.path),
                    "-hide_banner",
                    "-nostdin",
                    "-v",
                    "error",
                    "-i",
                    video,
                    "-f",
                    "null",
                    "-",
                ],
            ),
        )


def prepare_linux_video_recipe(
    settings: LinuxVideoSettings,
    *,
    spec: TaskSpec,
    args: dict[str, Any],
    operation_id: str,
    root: Path | str,
) -> LinuxVideoRecipe:
    if (
        type(spec) is not TaskSpec
        or spec.video is None
        or not spec.validate_video_args(args).accepted
        or not re.fullmatch(r"[0-9a-f]{32}", operation_id)
    ):
        raise ValueError("Explicit fixed video TaskSpec and operation_id required")
    if not isinstance(settings, LinuxVideoSettings):
        raise ValueError("Trusted LinuxVideoSettings required")
    root_path = Path(root)
    _plain_workspace_path(root_path, directory=True)
    if not root_path.is_absolute() or root_path.resolve() != root_path:
        raise ValueError("Absolute ordinary video operation root required")
    settings.ffmpeg.verify()
    settings.ffprobe.verify()
    area = root_path / operation_id
    area.mkdir()
    recipe = LinuxVideoRecipe(
        ffmpeg=settings.ffmpeg,
        ffprobe=settings.ffprobe,
        run=area / "run",
        environment=settings.environment,
        job_memory_mib=settings.job_memory_mib,
        max_seconds=settings.max_seconds,
        requirements=settings.requirements,
        operation_id=operation_id,
    )
    recipe.verify(fresh=True)
    return recipe


def _inspect_video_outputs(recipe: LinuxVideoRecipe) -> dict[str, Any]:
    artifact = recipe.run / recipe.artifact
    _plain_workspace_path(artifact)
    if not 0 < artifact.stat().st_size <= 64 * 1024 * 1024:
        raise ValueError("Video artifact is empty or exceeds bounds")
    probe = recipe.run / "probe.log"
    _plain_workspace_path(probe)
    if probe.stat().st_size > 1024 * 1024:
        raise ValueError("Video probe log exceeds bounds")
    body = json.loads(probe.read_bytes().decode("utf-8"))
    expected = {"codec_name": "h264", "width": 1280, "height": 720, "nb_read_frames": "90"}
    if type(body) is not dict or body.get("streams") != [expected]:
        raise ValueError("Video probe did not confirm exact H264 1280x720 90-frame clip")
    decode = recipe.run / "decode.log"
    _plain_workspace_path(decode)
    if decode.stat().st_size != 0:
        raise ValueError("Video decode reported errors")
    return {
        "artifact": recipe.artifact,
        "artifact_sha256": _sha256_file(artifact),
        "artifact_bytes": artifact.stat().st_size,
        "probe": expected,
        "probe_sha256": _sha256_file(probe),
        "decode_sha256": _sha256_file(decode),
        "media": dict(VIDEO_MEDIA),
    }


def verify_linux_video_artifacts(
    root: Path | str,
    *,
    spec: TaskSpec,
    args: dict[str, Any],
    operation_id: str,
    result: dict[str, Any],
) -> dict[str, Any]:
    if (
        type(spec) is not TaskSpec
        or spec.video is None
        or not spec.validate_video_args(args).accepted
        or not re.fullmatch(r"[0-9a-f]{32}", operation_id)
    ):
        raise ValueError("Explicit fixed video TaskSpec and operation_id required")
    root_path = Path(root)
    _plain_workspace_path(root_path, directory=True)
    area = root_path / operation_id
    run = area / "run"
    _plain_workspace_path(area, directory=True)
    _plain_workspace_path(run, directory=True)
    if (
        type(result) is not dict
        or result.get("operation_id") != operation_id
        or result.get("recipe_id") != VIDEO_RECIPE_ID
        or result.get("owned_processes_exited") is not True
        or result.get("status") not in COMPILER_STATUSES
    ):
        raise ValueError("Known joined Linux video result required")
    receipt_path = run / "receipt.json"
    _plain_workspace_path(receipt_path)
    if _sha256_file(receipt_path) != result.get("receipt_sha256"):
        raise ValueError("Terminal video receipt SHA-256 mismatch")
    if result["status"] == "passed":
        artifact = run / VIDEO_ARTIFACT_NAME
        probe = run / "probe.log"
        decode = run / "decode.log"
        for p in (artifact, probe, decode):
            _plain_workspace_path(p)
        if _sha256_file(artifact) != result.get("artifact_sha256"):
            raise ValueError("Video artifact SHA-256 mismatch")
        if _sha256_file(probe) != result.get("probe_sha256"):
            raise ValueError("Video probe SHA-256 mismatch")
        if decode.stat().st_size != 0:
            raise ValueError("Video decode log is non-empty")
        if result.get("media") != VIDEO_MEDIA:
            raise ValueError("Video media summary differs from fixed clip oracle")
    return {}


class _PosixStageRunner:
    """Executes one recipe's stages inside `PosixJob` with PGID-only interruption."""

    def __init__(
        self,
        *,
        job_name: str,
        environment: dict[str, str],
        memory_limit_bytes: int | None,
        posix_ops: PosixOps | None = None,
        clock: Callable[[], float] = time.monotonic,
        async_sleep: Callable[[float], Any] = asyncio.sleep,
        interrupt_grace_s: float = 2.0,
        on_pgid_started: Callable[[int], None] | None = None,
        on_pgid_finished: Callable[[int], None] | None = None,
    ) -> None:
        self._ops = posix_ops or PosixOps()
        self.job = PosixJob(job_name, ops=self._ops, cleanup_on_exit=False)
        self.environment = dict(environment)
        self.memory_limit_bytes = memory_limit_bytes
        self._clock = clock
        self._async_sleep = async_sleep
        self.interrupt_grace_s = float(interrupt_grace_s)
        self._on_pgid_started = on_pgid_started
        self._on_pgid_finished = on_pgid_finished
        self._registered_pgids: set[int] = set()
        self.children: list[dict[str, Any]] = []
        self.termination_proofs: list[dict[str, Any]] = []
        self.interrupted_pgids: list[int] = []
        self.closed = False

    def check(self, deadline: float, interruption: asyncio.Event) -> None:
        if interruption.is_set():
            raise RecipeInterrupted("Foreground or host interruption requested")
        if self._clock() >= deadline:
            raise TimeoutError("Original recipe/task deadline expired")

    async def run_stage(
        self,
        stage: str,
        command: Sequence[str],
        *,
        cwd: Path,
        log_path: Path,
        separate_stderr_path: Path | None = None,
        deadline: float,
        interruption: asyncio.Event,
    ) -> int:
        if self.closed:
            raise RuntimeError("Stage runner is closed")
        self.check(deadline, interruption)
        if self.job.active_pids():
            raise RuntimeError("PosixJob is not empty before next stage")

        stderr_target: Any = subprocess.STDOUT
        err_stream = None
        with log_path.open("xb") as out_stream:
            if separate_stderr_path is not None:
                err_stream = separate_stderr_path.open("xb")
                stderr_target = err_stream
            try:
                handle: PosixProcessHandle = self.job.spawn(
                    list(command),
                    cwd=cwd,
                    env=self.environment,
                    stdin=subprocess.DEVNULL,
                    stdout=out_stream,
                    stderr=stderr_target,
                    start_new_session=True,
                    memory_limit_bytes=self.memory_limit_bytes,
                    label=stage,
                )
            finally:
                if err_stream is not None:
                    err_stream.close()

        rec: dict[str, Any] = {
            "stage": stage,
            "pid": handle.pid,
            "pgid": handle.pgid,
            "starttime_ticks": handle.starttime_ticks,
            "pidfd_open": handle.pidfd is not None,
            "joined": False,
            "exit_code": None,
            "interrupted": False,
            "pgid_terminated": False,
        }
        self.children.append(rec)
        if self._on_pgid_started is not None:
            self._on_pgid_started(handle.pgid)
            self._registered_pgids.add(handle.pgid)

        try:
            while True:
                code = handle.poll()
                if code is not None and not self._ops.list_pgid_pids(handle.pgid):
                    handle.wait_pidfd(0.0)
                    rec["joined"] = True
                    rec["exit_code"] = int(code)
                    return int(code)

                if interruption.is_set():
                    rec["interrupted"] = True
                    self.interrupted_pgids.append(handle.pgid)
                    proof = handle.terminate_group(grace_s=self.interrupt_grace_s)
                    self.termination_proofs.append(proof)
                    rec["pgid_terminated"] = True
                    rec["joined"] = bool(proof["exited"])
                    rec["exit_code"] = proof["returncode"]
                    rec["termination_proof"] = proof
                    raise RecipeInterrupted(
                        f"Stage {stage!r} interrupted; signalled PGID {handle.pgid} only"
                    )

                if self._clock() >= deadline:
                    proof = handle.terminate_group(grace_s=self.interrupt_grace_s)
                    self.termination_proofs.append(proof)
                    rec["pgid_terminated"] = True
                    rec["joined"] = bool(proof["exited"])
                    rec["exit_code"] = proof["returncode"]
                    rec["termination_proof"] = proof
                    raise TimeoutError("Original recipe/task deadline expired")

                handle.wait_pidfd(0.02)
                await self._async_sleep(0.02)
        finally:
            if (
                handle.pgid in self._registered_pgids
                and (rec["joined"] or not self._ops.list_pgid_pids(handle.pgid))
            ):
                self._registered_pgids.discard(handle.pgid)
                if self._on_pgid_finished is not None:
                    self._on_pgid_finished(handle.pgid)
            handle.close()

    async def close(self) -> dict[str, Any]:
        if self.closed:
            return {"cleanup_confirmed": True, "handles": self.termination_proofs}
        try:
            summary = self.job.terminate_all(grace_s=self.interrupt_grace_s)
            if not summary["cleanup_confirmed"]:
                raise RecipeCleanupError(
                    f"Recipe PGID cleanup unconfirmed: remaining={summary['remaining_pgid_pids']}"
                )
            for idx, handle_proof in enumerate(summary["handles"]):
                if idx < len(self.children):
                    self.children[idx]["joined"] = bool(handle_proof["exited"])
                    if self.children[idx]["exit_code"] is None:
                        self.children[idx]["exit_code"] = handle_proof["returncode"]
            if self._on_pgid_finished is not None:
                for pgid in list(self._registered_pgids):
                    self._registered_pgids.discard(pgid)
                    self._on_pgid_finished(pgid)
            self.closed = True
            return summary
        finally:
            self.job.close()


def _write_receipt_atomic(path: Path, receipt: dict[str, Any]) -> str:
    tmp = path.with_name(f".{path.name}.tmp")
    encoded = json.dumps(receipt, indent=2, sort_keys=True, ensure_ascii=False) + "\n"
    with tmp.open("w", encoding="utf-8", newline="\n") as stream:
        stream.write(encoded)
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(tmp, path)
    return _sha256_file(path)


def build_interruption_feedback(receipt: dict[str, Any]) -> dict[str, Any]:
    """Build durable feedback payload from an interrupted Linux recipe receipt."""
    return {
        "status": receipt.get("status", "interrupted"),
        "recipe_id": receipt.get("recipe_id"),
        "task_deadline": receipt.get("task_deadline"),
        "owned_processes_exited": bool(receipt.get("owned_processes_exited", False)),
        "interrupted_pgids": list(receipt.get("interrupted_pgids", [])),
        "failure_stage": receipt.get("failure_stage"),
        "retry_allowed": receipt.get("status") == "interrupted" and bool(receipt.get("owned_processes_exited")),
        "message": (
            "Tool interrupted by foreground/host policy; owned PGID terminated cleanly. "
            "Retry may proceed within the original task_deadline without replaying completed effects."
        ),
    }


def _to_task_spec_receipt(
    receipt: dict[str, Any],
    *,
    operation_id: str,
    tool_call_id: str,
    spec: TaskSpec,
    source_sha256: str | None = None,
) -> dict[str, Any]:
    base: dict[str, Any] = {
        "operation_id": operation_id,
        "tool_call_id": tool_call_id,
        "spec_sha256": spec.sha256,
        "recipe_id": receipt["recipe_id"],
        "status": receipt["status"],
        "owned_processes_exited": bool(receipt["owned_processes_exited"]),
    }
    if spec.compiler is not None:
        if source_sha256 is None:
            raise ValueError("source_sha256 required for compiler TaskSpec receipt")
        base["source_sha256"] = source_sha256
        if receipt["status"] == "passed":
            base["stdout_sha256"] = receipt["stdout_sha256"]
            base["artifact_sha256"] = receipt["artifact_sha256"]
            base["test_report_sha256"] = receipt["test_report_sha256"]
    elif spec.video is not None:
        if receipt["status"] == "passed":
            base["artifact_sha256"] = receipt["artifact_sha256"]
            base["probe_sha256"] = receipt["probe_sha256"]
            base["media"] = dict(receipt["media"])
    return base


async def run_linux_cpp_recipe(
    controller: Any,
    recipe: LinuxCompilerRecipe,
    *,
    task_deadline: float,
    posix_ops: PosixOps | None = None,
    clock: Callable[[], float] = time.monotonic,
    async_sleep: Callable[[float], Any] = asyncio.sleep,
    interrupt_grace_s: float = 2.0,
) -> dict[str, Any]:
    """Execute `LinuxCompilerRecipe` under `ToolGrant` and `PosixJob` PGID containment."""
    if not isinstance(recipe, LinuxCompilerRecipe):
        raise TypeError("Prepared LinuxCompilerRecipe required")
    recipe.verify(fresh=True)
    started = float(clock())
    if type(task_deadline) not in (int, float) or not math.isfinite(task_deadline) or task_deadline <= started:
        raise ValueError("Live original execution deadline required")
    deadline = min(float(task_deadline), started + recipe.max_seconds)
    recipe.run.mkdir()

    receipt: dict[str, Any] = {
        "schema": "linux-compiler-recipe.v1",
        "operation_id": recipe.operation_id or recipe.run.parent.name,
        "recipe_id": recipe.recipe_id,
        "status": "failed",
        "passed": False,
        "dispatched": False,
        "task_deadline": float(task_deadline),
        "deadline": deadline,
        "started": started,
        "parallel_jobs": recipe.parallel_jobs,
        "job_memory_mib": recipe.job_memory_mib,
        "stages": [],
        "children": [],
        "interrupted_pgids": [],
        "owned_processes_exited": False,
    }
    grant = None
    runner: _PosixStageRunner | None = None
    cancelled = False
    cleanup_error: Exception | None = None
    try:
        grant = await controller.acquire_tool(recipe.requirements, timeout_s=max(0.01, deadline - float(clock())))
        receipt["grant_token"] = grant.token
        env = dict(recipe.environment)
        env["CMAKE_BUILD_PARALLEL_LEVEL"] = str(recipe.parallel_jobs)
        env["CTEST_PARALLEL_LEVEL"] = str(recipe.parallel_jobs)
        mem_bytes = recipe.job_memory_mib * _MIB if recipe.job_memory_mib is not None else None
        register_pgid = getattr(controller, "register_active_tool_pgid", None)
        unregister_pgid = getattr(controller, "unregister_active_tool_pgid", None)
        runner = _PosixStageRunner(
            job_name="colab-cpp-recipe",
            environment=env,
            memory_limit_bytes=mem_bytes,
            posix_ops=posix_ops,
            clock=clock,
            async_sleep=async_sleep,
            interrupt_grace_s=interrupt_grace_s,
            on_pgid_started=(lambda pgid, tok=grant.token, fn=register_pgid: fn(tok, pgid)) if callable(register_pgid) else None,
            on_pgid_finished=(lambda pgid, tok=grant.token, fn=unregister_pgid: fn(tok, pgid)) if callable(unregister_pgid) else None,
        )
        for stage, command in recipe.commands():
            recipe.verify()
            runner.check(deadline, grant.interruption)
            row: dict[str, Any] = {"stage": stage, "argv": list(command), "started": float(clock())}
            receipt["stages"].append(row)
            receipt["dispatched"] = True
            try:
                code = await runner.run_stage(
                    stage,
                    command,
                    cwd=recipe.run,
                    log_path=recipe.run / f"{stage}.log",
                    deadline=deadline,
                    interruption=grant.interruption,
                )
            except RecipeInterrupted:
                row.update(exit_code=runner.children[-1]["exit_code"], finished=float(clock()), interrupted=True)
                receipt["failure_stage"] = stage
                raise
            row.update(exit_code=code, finished=float(clock()))
            if code != 0:
                receipt.update(status="failed", failure_stage=stage)
                break
        else:
            runner.check(deadline, grant.interruption)
            recipe.verify()
            receipt.update(_inspect_cpp_outputs(recipe))
            receipt.update(status="passed", passed=True)
    except asyncio.CancelledError:
        cancelled = True
        receipt["status"] = "cancelled"
    except RecipeInterrupted as exc:
        receipt.update(status="interrupted", passed=False, error=str(exc))
    except TimeoutError as exc:
        receipt.update(status="timed_out", passed=False, error=str(exc))
    except Exception as exc:
        receipt.update(status="failed", passed=False, error={"type": type(exc).__name__, "message": str(exc)})
    finally:
        if runner is not None:
            try:
                summary = await runner.close()
                receipt["job_cleanup"] = summary
                receipt["owned_processes_exited"] = bool(summary.get("cleanup_confirmed"))
            except Exception as exc:
                cleanup_error = exc
                receipt["cleanup_error"] = {"type": type(exc).__name__, "message": str(exc)}
                receipt["owned_processes_exited"] = False
            receipt["children"] = runner.children
            receipt["interrupted_pgids"] = runner.interrupted_pgids
        else:
            receipt["owned_processes_exited"] = True

        if grant is not None:
            try:
                controller.complete_tool(grant, owned_processes_exited=receipt["owned_processes_exited"])
            except Exception as exc:
                cleanup_error = exc
                receipt["release_error"] = {"type": type(exc).__name__, "message": str(exc)}

        if cancelled or cleanup_error:
            receipt.update(passed=False, status="cleanup_unconfirmed" if cleanup_error else "cancelled")

        if receipt["status"] == "interrupted":
            receipt["durable_feedback"] = build_interruption_feedback(receipt)

        receipt["finished"] = float(clock())
        receipt["receipt_sha256"] = _write_receipt_atomic(recipe.run / "receipt.json", receipt)

    if cleanup_error is not None:
        err = RecipeCleanupError("Linux compiler recipe PGID cleanup unconfirmed")
        err.receipt = receipt  # type: ignore[attr-defined]
        raise err from cleanup_error
    if cancelled:
        raise asyncio.CancelledError
    return receipt


async def run_linux_video_recipe(
    controller: Any,
    recipe: LinuxVideoRecipe,
    *,
    task_deadline: float,
    posix_ops: PosixOps | None = None,
    clock: Callable[[], float] = time.monotonic,
    async_sleep: Callable[[float], Any] = asyncio.sleep,
    interrupt_grace_s: float = 2.0,
) -> dict[str, Any]:
    """Execute `LinuxVideoRecipe` (`nvenc-testclip.v1`) under `ToolGrant` and `PosixJob`."""
    if not isinstance(recipe, LinuxVideoRecipe):
        raise TypeError("Prepared LinuxVideoRecipe required")
    recipe.verify(fresh=True)
    started = float(clock())
    if type(task_deadline) not in (int, float) or not math.isfinite(task_deadline) or task_deadline <= started:
        raise ValueError("Live original execution deadline required")
    deadline = min(float(task_deadline), started + recipe.max_seconds)
    recipe.run.mkdir()

    receipt: dict[str, Any] = {
        "schema": "linux-video-recipe.v1",
        "operation_id": recipe.operation_id or recipe.run.parent.name,
        "recipe_id": recipe.recipe_id,
        "status": "failed",
        "passed": False,
        "dispatched": False,
        "task_deadline": float(task_deadline),
        "deadline": deadline,
        "started": started,
        "job_memory_mib": recipe.job_memory_mib,
        "tools": {"ffmpeg_sha256": recipe.ffmpeg.sha256, "ffprobe_sha256": recipe.ffprobe.sha256},
        "stages": [],
        "children": [],
        "interrupted_pgids": [],
        "owned_processes_exited": False,
    }
    grant = None
    runner: _PosixStageRunner | None = None
    cancelled = False
    cleanup_error: Exception | None = None
    try:
        grant = await controller.acquire_tool(recipe.requirements, timeout_s=max(0.01, deadline - float(clock())))
        receipt["grant_token"] = grant.token
        mem_bytes = recipe.job_memory_mib * _MIB if recipe.job_memory_mib is not None else None
        register_pgid = getattr(controller, "register_active_tool_pgid", None)
        unregister_pgid = getattr(controller, "unregister_active_tool_pgid", None)
        runner = _PosixStageRunner(
            job_name="colab-video-recipe",
            environment=dict(recipe.environment),
            memory_limit_bytes=mem_bytes,
            posix_ops=posix_ops,
            clock=clock,
            async_sleep=async_sleep,
            interrupt_grace_s=interrupt_grace_s,
            on_pgid_started=(lambda pgid, tok=grant.token, fn=register_pgid: fn(tok, pgid)) if callable(register_pgid) else None,
            on_pgid_finished=(lambda pgid, tok=grant.token, fn=unregister_pgid: fn(tok, pgid)) if callable(unregister_pgid) else None,
        )
        for stage, command in recipe.commands():
            recipe.verify()
            runner.check(deadline, grant.interruption)
            row: dict[str, Any] = {"stage": stage, "argv": list(command), "started": float(clock())}
            receipt["stages"].append(row)
            receipt["dispatched"] = True
            stderr_path = recipe.run / f"{stage}.stderr.log" if stage == "probe" else None
            try:
                code = await runner.run_stage(
                    stage,
                    command,
                    cwd=recipe.run,
                    log_path=recipe.run / f"{stage}.log",
                    separate_stderr_path=stderr_path,
                    deadline=deadline,
                    interruption=grant.interruption,
                )
            except RecipeInterrupted:
                row.update(exit_code=runner.children[-1]["exit_code"], finished=float(clock()), interrupted=True)
                receipt["failure_stage"] = stage
                raise
            row.update(exit_code=code, finished=float(clock()))
            if code != 0:
                receipt.update(status="failed", failure_stage=stage)
                break
        else:
            runner.check(deadline, grant.interruption)
            recipe.verify()
            receipt.update(_inspect_video_outputs(recipe))
            receipt.update(status="passed", passed=True)
    except asyncio.CancelledError:
        cancelled = True
        receipt["status"] = "cancelled"
    except RecipeInterrupted as exc:
        receipt.update(status="interrupted", passed=False, error=str(exc))
    except TimeoutError as exc:
        receipt.update(status="timed_out", passed=False, error=str(exc))
    except Exception as exc:
        receipt.update(status="failed", passed=False, error={"type": type(exc).__name__, "message": str(exc)})
    finally:
        if runner is not None:
            try:
                summary = await runner.close()
                receipt["job_cleanup"] = summary
                receipt["owned_processes_exited"] = bool(summary.get("cleanup_confirmed"))
            except Exception as exc:
                cleanup_error = exc
                receipt["cleanup_error"] = {"type": type(exc).__name__, "message": str(exc)}
                receipt["owned_processes_exited"] = False
            receipt["children"] = runner.children
            receipt["interrupted_pgids"] = runner.interrupted_pgids
        else:
            receipt["owned_processes_exited"] = True

        if grant is not None:
            try:
                controller.complete_tool(grant, owned_processes_exited=receipt["owned_processes_exited"])
            except Exception as exc:
                cleanup_error = exc
                receipt["release_error"] = {"type": type(exc).__name__, "message": str(exc)}

        if cancelled or cleanup_error:
            receipt.update(passed=False, status="cleanup_unconfirmed" if cleanup_error else "cancelled")

        if receipt["status"] == "interrupted":
            receipt["durable_feedback"] = build_interruption_feedback(receipt)

        receipt["finished"] = float(clock())
        receipt["receipt_sha256"] = _write_receipt_atomic(recipe.run / "receipt.json", receipt)

    if cleanup_error is not None:
        err = RecipeCleanupError("Linux video recipe PGID cleanup unconfirmed")
        err.receipt = receipt  # type: ignore[attr-defined]
        raise err from cleanup_error
    if cancelled:
        raise asyncio.CancelledError
    return receipt


# ---------------------------------------------------------------------------
# ComfyUI v0.47.4 Media Recipe, Capacity Refusal, & Autonomous A/V Validation
# ---------------------------------------------------------------------------


def validate_h3_prompt_spec(prompt_spec: dict[str, Any]) -> dict[str, Any]:
    """Validate `MiniMax-H3 Ref2VA Q8` prompt contract fields per autonomous-test spec."""
    if not isinstance(prompt_spec, dict):
        raise ValueError("H3 prompt spec must be a dictionary")
    missing = [f for f in REQUIRED_H3_PROMPT_FIELDS if f not in prompt_spec or not prompt_spec[f]]
    if missing:
        raise ValueError(f"H3 prompt spec missing required fields: {missing}")
    summary = prompt_spec.get("summary")
    if not isinstance(summary, str) or not summary.strip().startswith("[reference generation]"):
        raise ValueError("H3 prompt spec summary must start with '[reference generation]'")
    return deepcopy(prompt_spec)


def check_comfy_media_capacity(
    *,
    stage: str,
    available_ram_gib: float,
    available_commit_gib: float,
    available_vram_mib: float,
    available_disk_gib: float,
    bundle_bytes: int,
    revalidated_ram_floor_gib: float | None = None,
    revalidated_vram_floor_mib: float | None = None,
    required_disk_gib: float | None = None,
) -> dict[str, Any]:
    """Check RAM/commit/VRAM/disk against unaltered Turbo Q8_0 or MiniMax-H3 Q8 requirements.

    Never downgrades quantization, resolution, frame count, or step count.
    Uses either the historical `2 * bundle_bytes + 7 GiB` envelope or an
    explicit pre-run revalidated Linux envelope (`revalidated_ram_floor_gib`).
    """
    if stage not in ("image", "video"):
        raise ValueError("stage must be 'image' or 'video'")
    if isinstance(bundle_bytes, bool) or not isinstance(bundle_bytes, int) or bundle_bytes <= 0:
        raise ValueError("Positive bundle_bytes required")
    for val in (available_ram_gib, available_commit_gib, available_vram_mib, available_disk_gib):
        if type(val) not in (int, float) or not math.isfinite(val) or val < 0:
            raise ValueError("Available resource values must be finite non-negative numbers")

    model_spec = TURBO_IMAGE_SPEC if stage == "image" else MINIMAX_H3_VIDEO_SPEC
    base_req = COLAB_COMFY_IMAGE_REQUIREMENTS if stage == "image" else COLAB_COMFY_VIDEO_REQUIREMENTS
    historical_ram_floor_gib = (2.0 * bundle_bytes / _GIB) + 7.0

    if revalidated_ram_floor_gib is not None:
        if (
            type(revalidated_ram_floor_gib) not in (int, float)
            or not math.isfinite(revalidated_ram_floor_gib)
            or revalidated_ram_floor_gib <= 0
        ):
            raise ValueError("revalidated_ram_floor_gib must be a finite positive number")
        ram_floor = max(float(revalidated_ram_floor_gib), base_req.ram_gib)
        envelope_mode = "revalidated_linux"
    else:
        ram_floor = max(historical_ram_floor_gib, base_req.ram_gib)
        envelope_mode = "historical_2x_plus_7gib"

    if revalidated_vram_floor_mib is not None:
        if (
            type(revalidated_vram_floor_mib) not in (int, float)
            or not math.isfinite(revalidated_vram_floor_mib)
            or revalidated_vram_floor_mib <= 0
        ):
            raise ValueError("revalidated_vram_floor_mib must be a finite positive number")

    if required_disk_gib is not None:
        if (
            type(required_disk_gib) not in (int, float)
            or not math.isfinite(required_disk_gib)
            or required_disk_gib <= 0
        ):
            raise ValueError("required_disk_gib must be a finite positive number")

    vram_floor = (
        max(float(revalidated_vram_floor_mib), 6500.0, base_req.vram_mib)
        if revalidated_vram_floor_mib is not None
        else max(6500.0, base_req.vram_mib)
    )
    disk_floor = float(required_disk_gib) if required_disk_gib is not None else max(2.0 * bundle_bytes / _GIB, 20.0)

    required = {
        "ram_gib": round(ram_floor, 4),
        "commit_gib": round(ram_floor, 4),
        "vram_mib": round(vram_floor, 2),
        "disk_gib": round(disk_floor, 4),
    }
    available = {
        "ram_gib": float(available_ram_gib),
        "commit_gib": float(available_commit_gib),
        "vram_mib": float(available_vram_mib),
        "disk_gib": float(available_disk_gib),
    }
    deficit: dict[str, float] = {}
    for key, req_val in required.items():
        if available[key] < req_val:
            deficit[key] = round(req_val - available[key], 4)

    fits = not deficit
    return {
        "fits": fits,
        "stage": stage,
        "model": deepcopy(model_spec),
        "comfyui_version": COMFYUI_TARGET_VERSION,
        "envelope_mode": envelope_mode,
        "historical_ram_floor_gib": round(historical_ram_floor_gib, 4),
        "waiting_reason": None if fits else "insufficient_resources",
        "error_code": None if fits else "insufficient_hardware_capacity",
        "quant_downgrade_permitted": False,
        "capacity_deficit": None
        if fits
        else {
            "required": required,
            "available": available,
            "deficit": deficit,
            "unit": "MiB|GiB",
            "units": {
                "ram_gib": "GiB",
                "commit_gib": "GiB",
                "vram_mib": "MiB",
                "disk_gib": "GiB",
            },
        },
    }


@dataclass(frozen=True)
class ComfyMediaConfig:
    """Configuration for ComfyUI v0.47.4 media generation without quant downgrades."""

    comfy_root: Path
    python_exe: LinuxExecutable
    output_dir: Path
    comfy_version: str = COMFYUI_TARGET_VERSION
    image_spec: dict[str, Any] = field(default_factory=lambda: deepcopy(TURBO_IMAGE_SPEC))
    video_spec: dict[str, Any] = field(default_factory=lambda: deepcopy(MINIMAX_H3_VIDEO_SPEC))
    lowvram: bool = False
    max_seconds: float = 5700.0

    def validate(self) -> None:
        if self.comfy_version != COMFYUI_TARGET_VERSION:
            raise ValueError(f"ComfyUI version must be {COMFYUI_TARGET_VERSION}")
        if self.image_spec != TURBO_IMAGE_SPEC:
            raise ValueError("Turbo Q8_0 image baseline cannot be downgraded or altered")
        if self.video_spec != MINIMAX_H3_VIDEO_SPEC:
            raise ValueError("MiniMax-H3 Ref2VA Q8 video baseline cannot be downgraded or altered")
        if not 0 < self.max_seconds <= 5700.0:
            raise ValueError("ComfyUI protected stage bound must stay within 5700s")
        self.python_exe.verify()


def preflight_comfy_media_stage(
    config: ComfyMediaConfig,
    *,
    stage: str,
    available_ram_gib: float,
    available_commit_gib: float,
    available_vram_mib: float,
    available_disk_gib: float,
    bundle_bytes: int,
    strata_parked_verified: bool,
    revalidated_ram_floor_gib: float | None = None,
    revalidated_vram_floor_mib: float | None = None,
    required_disk_gib: float | None = None,
) -> dict[str, Any]:
    """Verify Strata is parked and hardware capacity fits unaltered Q8_0/Q8 ComfyUI stage."""
    config.validate()
    if strata_parked_verified is not True:
        raise RuntimeError("ComfyUI stage requires Strata IQ3_S to be fully parked (confirmed_process_exits>=1, port_free=True)")
    report = check_comfy_media_capacity(
        stage=stage,
        available_ram_gib=available_ram_gib,
        available_commit_gib=available_commit_gib,
        available_vram_mib=available_vram_mib,
        available_disk_gib=available_disk_gib,
        bundle_bytes=bundle_bytes,
        revalidated_ram_floor_gib=revalidated_ram_floor_gib,
        revalidated_vram_floor_mib=revalidated_vram_floor_mib,
        required_disk_gib=required_disk_gib,
    )
    if not report["fits"]:
        raise InsufficientHardwareCapacityError(
            f"Insufficient hardware capacity for unaltered {report['model']['model']} "
            f"(deficit={report['capacity_deficit']['deficit']}); refusing quantization downgrade",
            deficit_report=report,
        )
    return report


@dataclass(frozen=True)
class MediaValidationTolerances:
    """Predeclared numerical tolerances for `MiniMax-H3 Ref2VA Q8` output checks."""

    expected_width: int = 960
    expected_height: int = 544
    expected_frames: int = 141
    expected_fps: float = 24.0
    fps_tolerance: float = 0.05
    expected_duration_s: float = 141.0 / 24.0
    duration_tolerance_s: float = 0.25
    max_stream_start_delta_s: float = 0.10
    max_stream_duration_delta_s: float = 0.25
    min_audio_rms_dbfs: float = -55.0
    max_audio_peak_dbfs: float = -0.05
    audio_active_threshold_dbfs: float = -45.0
    video_motion_threshold: float = 0.015
    max_av_onset_delta_s: float = 0.35
    max_pts_gap_s: float = 0.10


def _parse_rate(raw: Any) -> float | None:
    if isinstance(raw, (int, float)) and math.isfinite(raw):
        return float(raw)
    if isinstance(raw, str) and "/" in raw:
        num_s, den_s = raw.split("/", 1)
        try:
            num, den = float(num_s), float(den_s)
            if den != 0:
                return num / den
        except ValueError:
            return None
    elif isinstance(raw, str):
        try:
            return float(raw)
        except ValueError:
            return None
    return None


def _dbfs_from_linear_rms(rms: float) -> float:
    if rms <= 1e-9:
        return -120.0
    return 20.0 * math.log10(min(1.0, rms))


def _compute_pcm_window_dbfs(
    pcm_s16le: bytes,
    *,
    sample_rate: int = 16000,
    window_s: float = 0.1,
) -> tuple[list[tuple[float, float]], float, float]:
    """Compute per-window RMS dBFS, overall RMS dBFS, and peak dBFS from mono s16le PCM."""
    total_samples = len(pcm_s16le) // 2
    if total_samples == 0:
        return [], -120.0, -120.0
    samples = struct.unpack(f"<{total_samples}h", pcm_s16le[: total_samples * 2])
    win_len = max(1, int(round(sample_rate * window_s)))
    windows: list[tuple[float, float]] = []
    sum_sq_all = 0.0
    peak_abs = 0
    for idx in range(0, total_samples, win_len):
        chunk = samples[idx : idx + win_len]
        if not chunk:
            continue
        sq = sum(s * s for s in chunk)
        sum_sq_all += sq
        chunk_peak = max(abs(s) for s in chunk)
        if chunk_peak > peak_abs:
            peak_abs = chunk_peak
        rms_norm = math.sqrt(sq / len(chunk)) / 32768.0
        windows.append((idx / sample_rate, _dbfs_from_linear_rms(rms_norm)))
    overall_rms = math.sqrt(sum_sq_all / total_samples) / 32768.0
    peak_norm = peak_abs / 32768.0
    return windows, _dbfs_from_linear_rms(overall_rms), _dbfs_from_linear_rms(peak_norm)


def _compute_gray_motion_windows(
    raw_frames: bytes,
    *,
    width: int,
    height: int,
    fps: float,
) -> list[tuple[float, float]]:
    """Compute normalized frame-to-frame luminance MAD motion curve."""
    frame_size = width * height
    if frame_size <= 0 or len(raw_frames) < frame_size * 2:
        return []
    count = len(raw_frames) // frame_size
    motion: list[tuple[float, float]] = []
    prev = raw_frames[:frame_size]
    for idx in range(1, count):
        cur = raw_frames[idx * frame_size : (idx + 1) * frame_size]
        mad = sum(abs(a - b) for a, b in zip(cur, prev)) / (255.0 * frame_size)
        motion.append((idx / fps, mad))
        prev = cur
    return motion


def validate_media_output(
    media_path: Path | str,
    *,
    ffprobe_path: Path | str = "ffprobe",
    ffmpeg_path: Path | str = "ffmpeg",
    tolerances: MediaValidationTolerances | None = None,
    telemetry: dict[str, Any] | None = None,
    subprocess_runner: Callable[..., subprocess.CompletedProcess[bytes]] | None = None,
) -> dict[str, Any]:
    """Validate technical stream properties, decode health, and content A/V sync.

    Fails BOTH:
    1. Timestamp/stream-offset faulty fixtures (start_time/duration/PTS drift)
    2. Content-delayed-audio-with-valid-timestamps fixtures (container timestamps
       match 0.0s / 5.875s, yet audible energy is delayed past visual motion onset).
    """
    tol = tolerances or MediaValidationTolerances()
    path = Path(media_path)

    if telemetry is None:
        if not path.is_file():
            raise FileNotFoundError(f"Media file does not exist: {path}")
        runner = subprocess_runner or subprocess.run
        probe_res = runner(
            [
                str(ffprobe_path),
                "-v",
                "error",
                "-count_frames",
                "-show_streams",
                "-show_format",
                "-of",
                "json",
                str(path),
            ],
            capture_output=True,
            check=False,
        )
        if probe_res.returncode != 0:
            return {
                "passed": False,
                "errors": [f"ffprobe_failed:rc={probe_res.returncode}"],
                "checks": {},
            }
        probe_json = json.loads(probe_res.stdout.decode("utf-8", errors="replace"))

        decode_res = runner(
            [str(ffmpeg_path), "-hide_banner", "-nostdin", "-v", "error", "-i", str(path), "-f", "null", "-"],
            capture_output=True,
            check=False,
        )
        decode_err_text = decode_res.stderr.decode("utf-8", errors="replace").strip()
        decode_errors = [line for line in decode_err_text.splitlines() if line.strip()] if decode_err_text else []
        if decode_res.returncode != 0 and not decode_errors:
            decode_errors = [f"ffmpeg_decode_rc={decode_res.returncode}"]

        # Extract mono 16kHz PCM for deterministic audio energy envelope & clipping check
        pcm_res = runner(
            [
                str(ffmpeg_path),
                "-hide_banner",
                "-nostdin",
                "-v",
                "error",
                "-i",
                str(path),
                "-vn",
                "-ac",
                "1",
                "-ar",
                "16000",
                "-f",
                "s16le",
                "-",
            ],
            capture_output=True,
            check=False,
        )
        extraction_errors: list[str] = []
        if pcm_res.returncode == 0:
            audio_windows, overall_rms_dbfs, peak_dbfs = _compute_pcm_window_dbfs(
                pcm_res.stdout, sample_rate=16000
            )
        else:
            audio_windows, overall_rms_dbfs, peak_dbfs = [], -120.0, -120.0
            extraction_errors.append(f"audio_extraction_failed:rc={pcm_res.returncode}")

        # Extract 160x90 gray frames for deterministic visual motion onset curve
        gray_w, gray_h = 160, 90
        gray_res = runner(
            [
                str(ffmpeg_path),
                "-hide_banner",
                "-nostdin",
                "-v",
                "error",
                "-i",
                str(path),
                "-an",
                "-vf",
                f"scale={gray_w}:{gray_h},format=gray",
                "-f",
                "rawvideo",
                "-",
            ],
            capture_output=True,
            check=False,
        )
        if gray_res.returncode == 0:
            video_motion_windows = _compute_gray_motion_windows(
                gray_res.stdout, width=gray_w, height=gray_h, fps=tol.expected_fps
            )
        else:
            video_motion_windows = []
            extraction_errors.append(f"video_motion_extraction_failed:rc={gray_res.returncode}")
        data = {
            "streams": probe_json.get("streams", []),
            "format": probe_json.get("format", {}),
            "decode_errors": decode_errors,
            "extraction_errors": extraction_errors,
            "audio_windows_dbfs": audio_windows,
            "audio_overall_rms_dbfs": overall_rms_dbfs,
            "audio_peak_dbfs": peak_dbfs,
            "video_motion_windows": video_motion_windows,
        }
    else:
        data = deepcopy(telemetry)

    errors: list[str] = list(data.get("extraction_errors") or [])
    streams = data.get("streams", [])
    v_stream = next((s for s in streams if s.get("codec_type") == "video"), None)
    a_stream = next((s for s in streams if s.get("codec_type") == "audio"), None)

    if v_stream is None:
        errors.append("missing_video_stream")
    if a_stream is None:
        errors.append("missing_audio_stream")

    decode_errors = data.get("decode_errors") or []
    if decode_errors:
        errors.append(f"decode_errors_present:{len(decode_errors)}")

    v_metrics: dict[str, Any] = {}
    a_metrics: dict[str, Any] = {}

    if v_stream is not None:
        width = int(v_stream.get("width") or 0)
        height = int(v_stream.get("height") or 0)
        raw_frames = v_stream.get("nb_read_frames") or v_stream.get("nb_frames") or 0
        nb_frames = int(raw_frames)
        fps = _parse_rate(v_stream.get("avg_frame_rate") or v_stream.get("r_frame_rate"))
        v_start = float(v_stream.get("start_time") or 0.0)
        v_dur = float(v_stream.get("duration") or 0.0)
        v_metrics = {
            "width": width,
            "height": height,
            "frames": nb_frames,
            "fps": fps,
            "start_time_s": v_start,
            "duration_s": v_dur,
        }
        if width != tol.expected_width or height != tol.expected_height:
            errors.append(f"unexpected_dimensions:{width}x{height}")
        if nb_frames != tol.expected_frames:
            errors.append(f"unexpected_frame_count:{nb_frames}")
        if fps is None or abs(fps - tol.expected_fps) > tol.fps_tolerance:
            errors.append(f"unexpected_fps:{fps}")
        if abs(v_dur - tol.expected_duration_s) > tol.duration_tolerance_s:
            errors.append(f"unexpected_video_duration:{v_dur:.4f}")
        max_pts_gap = data.get("max_pts_gap_s")
        if max_pts_gap is not None and float(max_pts_gap) > tol.max_pts_gap_s:
            errors.append(f"pts_gap_exceeded:{max_pts_gap}")

    if a_stream is not None:
        a_start = float(a_stream.get("start_time") or 0.0)
        a_dur = float(a_stream.get("duration") or 0.0)
        overall_rms = float(data.get("audio_overall_rms_dbfs", -120.0))
        peak_db = float(data.get("audio_peak_dbfs", -120.0))
        a_metrics = {
            "start_time_s": a_start,
            "duration_s": a_dur,
            "overall_rms_dbfs": overall_rms,
            "peak_dbfs": peak_db,
        }
        if overall_rms < tol.min_audio_rms_dbfs:
            errors.append(f"silent_or_low_audio:{overall_rms:.2f}dBFS")
        if peak_db > tol.max_audio_peak_dbfs:
            errors.append(f"audio_clipping:{peak_db:.2f}dBFS")

    # 1) Container/timestamp alignment check
    timestamp_delta_s = None
    duration_delta_s = None
    if v_stream is not None and a_stream is not None:
        timestamp_delta_s = abs(v_metrics["start_time_s"] - a_metrics["start_time_s"])
        duration_delta_s = abs(v_metrics["duration_s"] - a_metrics["duration_s"])
        if timestamp_delta_s > tol.max_stream_start_delta_s:
            errors.append(f"timestamp_offset_exceeded:{timestamp_delta_s:.4f}s")
        if duration_delta_s > tol.max_stream_duration_delta_s:
            errors.append(f"stream_duration_mismatch:{duration_delta_s:.4f}s")

    # 2) Content onset / A-V energy alignment check (catches valid-timestamp delayed audio & slideshows)
    video_windows = data.get("video_motion_windows") or []
    audio_windows = data.get("audio_windows_dbfs") or []
    video_onset_s: float | None = None
    audio_onset_s: float | None = None
    for t_s, motion in video_windows:
        if float(motion) >= tol.video_motion_threshold:
            video_onset_s = float(t_s)
            break
    for t_s, db in audio_windows:
        if float(db) >= tol.audio_active_threshold_dbfs:
            audio_onset_s = float(t_s)
            break

    content_onset_delta_s: float | None = None
    if (
        v_stream is not None
        and "video_motion_windows" in data
        and not video_windows
        and not any(e.startswith("video_motion_extraction_failed") for e in errors)
    ):
        errors.append("video_motion_extraction_empty")
    if (
        a_stream is not None
        and "audio_windows_dbfs" in data
        and not audio_windows
        and not any(e.startswith("audio_extraction_failed") for e in errors)
    ):
        errors.append("audio_extraction_empty")
    if video_windows and video_onset_s is None:
        errors.append("slideshow_or_static_video")
    if audio_windows and audio_onset_s is None:
        errors.append("silent_audio_content")
    if video_onset_s is not None and audio_onset_s is not None:
        content_onset_delta_s = abs(audio_onset_s - video_onset_s)
        if content_onset_delta_s > tol.max_av_onset_delta_s:
            errors.append(
                f"content_av_onset_mismatch:video={video_onset_s:.3f}s,audio={audio_onset_s:.3f}s,delta={content_onset_delta_s:.3f}s"
            )

    return {
        "passed": len(errors) == 0,
        "errors": errors,
        "tolerances": {
            "expected_width": tol.expected_width,
            "expected_height": tol.expected_height,
            "expected_frames": tol.expected_frames,
            "expected_fps": tol.expected_fps,
            "max_stream_start_delta_s": tol.max_stream_start_delta_s,
            "max_stream_duration_delta_s": tol.max_stream_duration_delta_s,
            "max_av_onset_delta_s": tol.max_av_onset_delta_s,
            "min_audio_rms_dbfs": tol.min_audio_rms_dbfs,
        },
        "checks": {
            "video": v_metrics,
            "audio": a_metrics,
            "timestamp_start_delta_s": timestamp_delta_s,
            "stream_duration_delta_s": duration_delta_s,
            "video_onset_s": video_onset_s,
            "audio_onset_s": audio_onset_s,
            "content_av_onset_delta_s": content_onset_delta_s,
        },
    }


def evaluate_audio_review_preflight(
    *,
    method: str | None,
    available: bool,
    executed: bool = False,
    technical_checks_passed: bool = False,
    listening_verdict: str | None = None,
    supported_methods: Sequence[str] = ("audio_listening_model", "human_audio_review", "calibrated_audio_classifier"),
) -> dict[str, Any]:
    """Enforce explicit audio-review preflight contract (complete vs incomplete, never fabricated)."""
    method_clean = method.strip() if isinstance(method, str) and method.strip() else None
    method_supported = method_clean is not None and method_clean in set(supported_methods)

    if method_supported and available and executed and listening_verdict in ("pass", "fail"):
        semantic_status = "complete"
        semantic_passed = listening_verdict == "pass"
        reason = "verified_audio_review_completed"
    else:
        semantic_status = "incomplete"
        semantic_passed = None
        if not method_supported:
            reason = "no_supported_listening_method_declared"
        elif not available:
            reason = "declared_listening_method_unavailable"
        elif not executed:
            reason = "declared_listening_method_not_executed"
        else:
            reason = "missing_explicit_listening_verdict"

    return {
        "schema": "adaptive.audio-review-preflight.v1",
        "method": method_clean,
        "method_supported": method_supported,
        "available": bool(available),
        "executed": bool(executed),
        "technical_audio_checks": "complete" if technical_checks_passed else "incomplete",
        "semantic_audio_acceptance": semantic_status,
        "semantic_audio_passed": semantic_passed,
        "reason": reason,
        "vision_cannot_substitute_for_audio": True,
    }


__all__ = [
    "COLAB_COMFY_IMAGE_REQUIREMENTS",
    "COLAB_COMFY_VIDEO_REQUIREMENTS",
    "COLAB_CPP_REQUIREMENTS_L4",
    "COLAB_CPP_REQUIREMENTS_T4",
    "COLAB_NVENC_REQUIREMENTS_L4",
    "COLAB_NVENC_REQUIREMENTS_T4",
    "COMFYUI_TARGET_VERSION",
    "CPP_ARTIFACT_NAME",
    "CPP_RECIPE_ID",
    "CPP_TEST_NAME",
    "ComfyMediaConfig",
    "InsufficientHardwareCapacityError",
    "LinuxCompilerRecipe",
    "LinuxCompilerSettings",
    "LinuxExecutable",
    "LinuxVideoRecipe",
    "LinuxVideoSettings",
    "MINIMAX_H3_VIDEO_MODEL_NAME",
    "MINIMAX_H3_VIDEO_SPEC",
    "MediaValidationTolerances",
    "REQUIRED_H3_PROMPT_FIELDS",
    "RecipeCleanupError",
    "RecipeInterrupted",
    "TURBO_IMAGE_MODEL_NAME",
    "TURBO_IMAGE_SPEC",
    "VIDEO_ARTIFACT_NAME",
    "VIDEO_RECIPE_ID",
    "build_interruption_feedback",
    "check_comfy_media_capacity",
    "evaluate_audio_review_preflight",
    "preflight_comfy_media_stage",
    "prepare_linux_cpp_recipe",
    "prepare_linux_video_recipe",
    "run_linux_cpp_recipe",
    "run_linux_video_recipe",
    "validate_h3_prompt_spec",
    "validate_media_output",
    "verify_linux_cpp_artifacts",
    "verify_linux_video_artifacts",
]
