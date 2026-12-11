# SPDX-License-Identifier: Apache-2.0
"""Portable unit tests for adaptive_inference.colab.profile (zero skips)."""
from __future__ import annotations

import base64
import hashlib
from importlib import metadata
import json
from pathlib import Path
import sys
import tempfile
import types
import unittest
from unittest.mock import patch

from adaptive_inference.colab.profile import (
    COLAB_PROFILE_SCHEMA,
    COMFYUI_TARGET_VERSION,
    HERMES_TARGET_VERSION,
    IQ3S_CHECKPOINT_REPO,
    REQUIRED_COLAB_WHEEL_MODULES,
    STRATA_TARGET_VERSION,
    ColabProfile,
    ColabProfileError,
    ToolBinaryPin,
    WheelVerificationError,
    validate_hardware_envelope,
    verify_colab_environment,
    verify_colab_wheel_installation,
    verify_tool_pins,
)


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _b64_sha256(data: bytes) -> str:
    return base64.urlsafe_b64encode(hashlib.sha256(data).digest()).rstrip(b"=").decode("ascii")


class _FakeRecordItem:
    def __init__(self, rel_posix: str, b64_digest: str) -> None:
        self._rel = rel_posix
        self.hash = types.SimpleNamespace(mode="sha256", value=b64_digest)

    def as_posix(self) -> str:
        return self._rel


class _FakeDist:
    def __init__(
        self,
        site_packages: Path,
        *,
        version: str,
        files: list[_FakeRecordItem] | None = None,
        direct_url: dict | None = None,
    ) -> None:
        self._site = site_packages
        self.version = version
        self.files = files or []
        self._direct_url = direct_url

    def read_text(self, name: str) -> str | None:
        if name == "direct_url.json" and self._direct_url is not None:
            return json.dumps(self._direct_url)
        return None

    def locate_file(self, item) -> Path:
        rel = item.as_posix() if hasattr(item, "as_posix") else str(item)
        return self._site / rel


def _build_fake_wheel_site(site_packages: Path) -> tuple[_FakeDist, dict[str, str]]:
    pkg_dir = site_packages / "adaptive_inference"
    items: list[_FakeRecordItem] = []
    pins: dict[str, str] = {}
    for rel in sorted(REQUIRED_COLAB_WHEEL_MODULES):
        target = pkg_dir / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        content = f"# module {rel}\n".encode("utf-8")
        target.write_bytes(content)
        items.append(_FakeRecordItem(f"adaptive_inference/{rel}", _b64_sha256(content)))
        pins[rel] = _sha256_bytes(content)
    dist = _FakeDist(site_packages, version="0.4.0a1", files=items, direct_url=None)
    return dist, pins


class ColabProfileSchemaAndPinsTests(unittest.TestCase):
    def test_t4_and_l4_presets_roundtrip_and_reject_quality_downgrades(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            bin_dir = root / "bin"
            bin_dir.mkdir()
            ffmpeg = bin_dir / "ffmpeg"
            ffmpeg.write_bytes(b"ffmpeg-bin")
            ffprobe = bin_dir / "ffprobe"
            ffprobe.write_bytes(b"ffprobe-bin")

            pins = {
                "ffmpeg": {"path": str(ffmpeg), "sha256": _sha256_bytes(ffmpeg.read_bytes())},
                "ffprobe": {"path": str(ffprobe), "sha256": _sha256_bytes(ffprobe.read_bytes())},
            }
            t4 = ColabProfile.t4_preset(
                strata_dir=root / "strata",
                model_dir=root / "models" / "iq3_s",
                pack_dir=root / "packs" / "iq3_s",
                local_state_dir=root / "state",
                persist_dir=root / "drive_persist",
                host_python=root / "ai_venv" / "bin" / "python",
                worker_python=root / "hermes" / ".venv" / "bin" / "python",
                hermes_source_dir=root / "hermes",
                tool_pins=pins,
            )
            self.assertEqual(t4.model_repo, IQ3S_CHECKPOINT_REPO)
            self.assertEqual(t4.strata_version, STRATA_TARGET_VERSION)
            self.assertEqual(t4.hermes_version, HERMES_TARGET_VERSION)
            self.assertEqual(t4.comfyui_version, COMFYUI_TARGET_VERSION)
            self.assertEqual(t4.max_context, 65536)
            self.assertEqual(t4.max_tokens, 10923)
            self.assertEqual(t4.reasoning_effort, "high")
            self.assertEqual(t4.reasoning_budget_tokens, 8192)
            self.assertFalse(t4.experimental_speed_projection)
            self.assertEqual(t4.ple_io, "direct")

            # Round-trip JSON serialization
            profile_file = root / "profile.json"
            profile_file.write_text(json.dumps(t4.to_dict(), indent=2), encoding="utf-8")
            loaded = ColabProfile.load(profile_file)
            self.assertEqual(loaded, t4)

            # L4 preset has comfy_media_capable=True while T4 has False
            l4 = ColabProfile.l4_preset(
                strata_dir=root / "strata",
                model_dir=root / "models" / "iq3_s",
                pack_dir=root / "packs" / "iq3_s",
                local_state_dir=root / "state",
            )
            self.assertFalse(t4.hardware_envelope["comfy_media_capable"])
            self.assertTrue(l4.hardware_envelope["comfy_media_capable"])

            # Verify tool binary pins pass, then catch binary tampering
            verified = verify_tool_pins(t4, required_tools=("ffmpeg", "ffprobe"))
            self.assertEqual(set(verified), {"ffmpeg", "ffprobe"})
            ffmpeg.write_bytes(b"tampered")
            with self.assertRaises(ColabProfileError):
                verify_tool_pins(t4, required_tools=("ffmpeg",))

            # Downgrading context/reasoning/speed_projection/quant must raise ColabProfileError
            bad_dict = t4.to_dict()
            bad_dict["experimental_speed_projection"] = True
            with self.assertRaises(ColabProfileError):
                ColabProfile.from_dict(bad_dict)

            bad_ctx = t4.to_dict()
            bad_ctx["max_context"] = 32768
            with self.assertRaises(ColabProfileError):
                ColabProfile.from_dict(bad_ctx)

            bad_tier = t4.to_dict()
            bad_tier["runtime_tier"] = "v100"
            with self.assertRaises(ColabProfileError):
                ColabProfile.from_dict(bad_tier)

    def test_hardware_envelope_validation_t4_and_l4(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            t4 = ColabProfile.t4_preset(
                strata_dir=root / "strata",
                model_dir=root / "models",
                pack_dir=root / "packs",
                local_state_dir=root / "state",
            )
            ok = validate_hardware_envelope(
                t4, available_ram_gib=11.5, total_vram_mib=15360.0, available_disk_gib=152.0, gpu_name="Tesla T4"
            )
            self.assertTrue(ok["fits"])
            low = validate_hardware_envelope(
                t4, available_ram_gib=6.0, total_vram_mib=15360.0, available_disk_gib=152.0
            )
            self.assertFalse(low["fits"])
            self.assertEqual(low["waiting_reason"], "insufficient_resources")
            self.assertIn("ram_gib", low["capacity_deficit"]["deficit"])


class WheelRecordVerificationTests(unittest.TestCase):
    def test_regular_wheel_record_allows_venv_and_refuses_editable_or_checkout_shadow(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            site = root / "venv" / "lib" / "python3.13" / "site-packages"
            dist, pins = _build_fake_wheel_site(site)
            aiohttp_dist = _FakeDist(site, version="3.14.5")
            psutil_dist = _FakeDist(site, version="7.2.2")

            def finder(name: str):
                if name == "adaptive-inference":
                    return dist
                if name == "aiohttp":
                    return aiohttp_dist
                if name == "psutil":
                    return psutil_dist
                raise metadata.PackageNotFoundError(name)

            loaded_mods = {
                "adaptive_inference": types.SimpleNamespace(__file__=str(site / "adaptive_inference" / "__init__.py")),
                "adaptive_inference.colab.profile": types.SimpleNamespace(
                    __file__=str(site / "adaptive_inference" / "colab" / "profile.py")
                ),
            }

            # Explicitly verify sys.prefix != sys.base_prefix (uv/venv) is PERMITTED!
            with patch.object(sys, "prefix", str(root / "venv")), patch.object(sys, "base_prefix", "/usr"):
                res = verify_colab_wheel_installation(
                    require_regular_wheel=True,
                    dist_finder=finder,
                    modules_map=loaded_mods,
                    sys_path=[str(site)],
                    expected_pins=pins,
                )
                self.assertTrue(res["virtualenv_active"])
                self.assertTrue(res["regular_wheel"])
                self.assertEqual(res["dependencies"], {"aiohttp": "3.14.5", "psutil": "7.2.2"})

            # 1) Editable direct_url.json MUST be refused
            editable_dist = _FakeDist(
                site,
                version="0.4.0a1",
                files=dist.files,
                direct_url={"url": "file:///content/adaptive-inference", "dir_info": {"editable": True}},
            )
            with self.assertRaises(WheelVerificationError):
                verify_colab_wheel_installation(
                    require_regular_wheel=True,
                    dist_finder=lambda n: editable_dist if n == "adaptive-inference" else finder(n),
                    modules_map=loaded_mods,
                    sys_path=[str(site)],
                )

            # 2) Checkout-injected sys.path (/content/adaptive-inference/src) MUST be refused
            dirty_checkout_src = root / "dirty_checkout" / "src"
            (dirty_checkout_src / "adaptive_inference").mkdir(parents=True)
            with self.assertRaises(WheelVerificationError):
                verify_colab_wheel_installation(
                    require_regular_wheel=True,
                    dist_finder=finder,
                    modules_map=loaded_mods,
                    sys_path=[str(dirty_checkout_src), str(site)],
                )

            # 3) Pre-loaded module from outside wheel RECORD MUST be refused
            shadow_mod = dirty_checkout_src / "adaptive_inference" / "profile_shadow.py"
            shadow_mod.write_text("# shadow\n", encoding="utf-8")
            with self.assertRaises(WheelVerificationError):
                verify_colab_wheel_installation(
                    require_regular_wheel=True,
                    dist_finder=finder,
                    modules_map={
                        **loaded_mods,
                        "adaptive_inference.colab.profile": types.SimpleNamespace(__file__=str(shadow_mod)),
                    },
                    sys_path=[str(site)],
                )

            # 4) Dependency pin mismatch (psutil != 7.2.2) MUST be refused
            bad_psutil = _FakeDist(site, version="5.9.5")
            with self.assertRaises(WheelVerificationError):
                verify_colab_wheel_installation(
                    require_regular_wheel=True,
                    dist_finder=lambda n: bad_psutil if n == "psutil" else finder(n),
                    modules_map=loaded_mods,
                    sys_path=[str(site)],
                )

            # 5) RECORD file tampering MUST be refused
            (site / "adaptive_inference" / "colab" / "profile.py").write_bytes(b"# tampered\n")
            with self.assertRaises(WheelVerificationError):
                verify_colab_wheel_installation(
                    require_regular_wheel=True,
                    dist_finder=finder,
                    modules_map=loaded_mods,
                    sys_path=[str(site)],
                )

    def test_verify_colab_environment_combines_wheel_and_tool_pins(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            site = root / "venv" / "site-packages"
            dist, _pins = _build_fake_wheel_site(site)
            cmake_bin = root / "bin" / "cmake"
            cmake_bin.parent.mkdir(parents=True)
            cmake_bin.write_bytes(b"cmake-elf")

            profile = ColabProfile.t4_preset(
                strata_dir=root / "strata",
                model_dir=root / "models",
                pack_dir=root / "packs",
                local_state_dir=root / "state",
                tool_pins={"cmake": ToolBinaryPin("cmake", cmake_bin, _sha256_bytes(cmake_bin.read_bytes()))},
            )

            def finder(name: str):
                if name == "adaptive-inference":
                    return dist
                if name == "aiohttp":
                    return _FakeDist(site, version="3.14.5")
                if name == "psutil":
                    return _FakeDist(site, version="7.2.2")
                raise metadata.PackageNotFoundError(name)

            env_res = verify_colab_environment(
                profile,
                required_tools=("cmake",),
                dist_finder=finder,
                modules_map={},
                sys_path=[str(site)],
            )
            self.assertEqual(env_res["schema"], COLAB_PROFILE_SCHEMA)
            self.assertEqual(env_res["runtime_tier"], "t4")
            self.assertIn("cmake", env_res["tools"])

    def test_operational_restore_disk_gib_is_separated_from_fresh_install_min_disk_gib(self):
        t4 = ColabProfile.t4_preset()
        l4 = ColabProfile.l4_preset()
        self.assertEqual(t4.hardware_envelope["min_disk_gib"], 40.0)
        self.assertEqual(t4.operational_restore_disk_gib, 2.0)
        self.assertEqual(l4.hardware_envelope["min_disk_gib"], 80.0)
        self.assertEqual(l4.operational_restore_disk_gib, 4.0)
        # Provisioning envelope check still enforces fresh-install min_disk_gib
        low_disk = validate_hardware_envelope(
            l4,
            available_ram_gib=48.0,
            total_vram_mib=23034.0,
            available_disk_gib=25.0,
            gpu_name="NVIDIA L4",
        )
        self.assertFalse(low_disk["fits"])
        self.assertIn("disk_gib", low_disk["capacity_deficit"]["deficit"])


    def test_llamacpp_profile_guardrails_and_legacy_strata_roundtrip(self) -> None:
        t4 = ColabProfile.t4_preset()
        self.assertEqual(t4.backend_kind, "llamacpp")
        self.assertEqual(t4.load_mode, "mmap")
        self.assertEqual(t4.lazy_mode, "on")
        self.assertEqual(t4.cache_ram_mib, 0)
        self.assertFalse(t4.vram_elastic)
        self.assertEqual(ColabProfile.from_dict(t4.to_dict()), t4)

        l4 = ColabProfile.l4_preset()
        self.assertEqual(l4.backend_kind, "llamacpp")
        self.assertEqual(l4.load_mode, "auto")
        self.assertEqual(l4.lazy_mode, "auto")
        self.assertFalse(l4.vram_elastic)

        for field_name, bad_val in (
            ("load_mode", "dio"),
            ("load_mode", "auto"),
            ("lazy_mode", "off"),
            ("cache_ram_mib", 4096),
            ("vram_elastic", True),
        ):
            bad = t4.to_dict()
            bad[field_name] = bad_val
            with self.subTest(field=field_name, val=bad_val):
                with self.assertRaises(ColabProfileError):
                    ColabProfile.from_dict(bad)

        legacy = ColabProfile.t4_preset(backend_kind="strata")
        legacy_dict = legacy.to_dict()
        legacy_dict.pop("backend_kind", None)
        loaded_legacy = ColabProfile.from_dict(legacy_dict)
        self.assertEqual(loaded_legacy.backend_kind, "strata")
        self.assertTrue(loaded_legacy.vram_elastic)


if __name__ == "__main__":
    unittest.main()
