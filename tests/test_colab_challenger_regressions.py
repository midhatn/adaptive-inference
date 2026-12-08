# SPDX-License-Identifier: Apache-2.0
"""Gate 2 challenger regression tests for boundary bugs in Colab Linux modules."""
from __future__ import annotations

import json
import math
from pathlib import Path
import struct
import subprocess
import tempfile
import unittest

from adaptive_inference.colab.boot_state import (
    NonLocalStorageError,
    assert_local_posix_storage,
    open_local_task_store,
)
from adaptive_inference.colab.linux_recipes import (
    check_comfy_media_capacity,
    validate_media_output,
)
from adaptive_inference.colab.strata_adapter import (
    StrataAttestationError,
    compute_launch_attestation,
    verify_launch_attestation,
)


class ColabChallengerRegressionTests(unittest.TestCase):
    def test_verify_launch_attestation_rejects_non_dict_instance_and_non_ascii_cleanly(self) -> None:
        expected = compute_launch_attestation(b"0123456789abcdef", b"{}", ["--port", "18098"])
        for bad_payload in (
            {"instance": "not-an-object"},
            {"instance": ["not", "an", "object"]},
            {"instance": {"launch_attestation": "\u00e9" * 16}},
        ):
            with self.subTest(payload=bad_payload):
                with self.assertRaises(StrataAttestationError):
                    verify_launch_attestation(bad_payload, expected)

    def test_assert_local_posix_storage_rejects_dotdot_traversal_into_fuse(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            mounts = Path(td) / "mounts"
            mounts.write_text(
                "overlay / overlay rw 0 0\n"
                "overlay /content overlay rw 0 0\n"
                "drive /content/drive fuse.drive rw,nosuid,nodev 0 0\n",
                encoding="utf-8",
            )
            fuse_traversal = "/content/local/../drive/MyDrive/adaptive_state/tasks.db"
            with self.assertRaises(NonLocalStorageError):
                assert_local_posix_storage(fuse_traversal, proc_mounts_path=mounts)
            with self.assertRaises(NonLocalStorageError):
                open_local_task_store(fuse_traversal, proc_mounts_path=mounts)

    def test_validate_media_output_fails_when_gray_motion_extraction_fails_or_empty(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            clip = Path(td) / "clip.mp4"
            clip.write_bytes(b"MP4")
            samples = [int(10000 * math.sin(2 * math.pi * 1000 * i / 16000)) for i in range(16000)]
            pcm = struct.pack(f"<{len(samples)}h", *samples)
            probe_payload = json.dumps(
                {
                    "streams": [
                        {
                            "codec_type": "video",
                            "width": 960,
                            "height": 544,
                            "nb_read_frames": "141",
                            "avg_frame_rate": "24/1",
                            "start_time": "0.0",
                            "duration": "5.875",
                        },
                        {
                            "codec_type": "audio",
                            "start_time": "0.0",
                            "duration": "5.875",
                        },
                    ],
                    "format": {},
                }
            ).encode("utf-8")

            def fake_runner(cmd, **_kw):
                if "ffprobe" in cmd[0]:
                    return subprocess.CompletedProcess(cmd, 0, stdout=probe_payload, stderr=b"")
                if "rawvideo" in cmd:
                    return subprocess.CompletedProcess(cmd, 1, stdout=b"", stderr=b"scale filter failed")
                if "s16le" in cmd:
                    return subprocess.CompletedProcess(cmd, 0, stdout=pcm, stderr=b"")
                return subprocess.CompletedProcess(cmd, 0, stdout=b"", stderr=b"")

            result = validate_media_output(clip, subprocess_runner=fake_runner)
            self.assertFalse(result["passed"])
            self.assertTrue(result["errors"])

    def test_check_comfy_media_capacity_rejects_nan_revalidated_floors(self) -> None:
        with self.assertRaises(ValueError):
            check_comfy_media_capacity(
                stage="video",
                available_ram_gib=20.0,
                available_commit_gib=50.0,
                available_vram_mib=22000.0,
                available_disk_gib=150.0,
                bundle_bytes=32 * 1024**3,
                revalidated_ram_floor_gib=float("nan"),
            )
        with self.assertRaises(ValueError):
            check_comfy_media_capacity(
                stage="video",
                available_ram_gib=80.0,
                available_commit_gib=80.0,
                available_vram_mib=14913.0,
                available_disk_gib=150.0,
                bundle_bytes=32 * 1024**3,
                revalidated_vram_floor_mib=float("nan"),
            )


if __name__ == "__main__":
    unittest.main()
