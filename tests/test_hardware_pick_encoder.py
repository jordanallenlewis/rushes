"""Unit tests for rushes.hardware.pick_encoder and rushes.hardware.mezzanine_pix_fmt."""

from __future__ import annotations

import unittest

from rushes.hardware import ENCODERS, STAGE_BACKENDS, mezzanine_pix_fmt, pick_encoder


class TestMezzaninePixFmt(unittest.TestCase):
    def test_defaults_to_yuv420p_for_none_or_8bit(self) -> None:
        self.assertEqual(mezzanine_pix_fmt(None), "yuv420p")
        self.assertEqual(mezzanine_pix_fmt(""), "yuv420p")
        self.assertEqual(mezzanine_pix_fmt("yuv420p"), "yuv420p")
        self.assertEqual(mezzanine_pix_fmt("nv12"), "yuv420p")

    def test_preserves_high_bit_depth_formats(self) -> None:
        for fmt in ("yuv420p10le", "yuv422p10be", "yuv444p12le", "p010le", "gbrp16le"):
            self.assertEqual(mezzanine_pix_fmt(fmt), fmt)


class TestPickEncoder(unittest.TestCase):
    def test_explicit_cpu(self) -> None:
        accel, enc = pick_encoder("cpu", codec="h264", caps={"ffmpeg": {"working_encoders": {}}})
        self.assertEqual((accel, enc), ("cpu", ENCODERS["cpu"]["h264"]))

    def test_auto_picks_first_working_gpu_encoder(self) -> None:
        first_gpu = next(a for a in STAGE_BACKENDS["render"]["encode"] if a != "cpu" and "h264" in ENCODERS.get(a, {}))
        gpu_enc = ENCODERS[first_gpu]["h264"]
        caps = {"ffmpeg": {"working_encoders": {gpu_enc: True}}}
        self.assertEqual(pick_encoder("auto", codec="h264", caps=caps), (first_gpu, gpu_enc))

    def test_auto_falls_back_to_cpu_when_no_gpu_works(self) -> None:
        caps = {"ffmpeg": {"working_encoders": {}}}
        self.assertEqual(pick_encoder("auto", codec="h264", caps=caps), ("cpu", ENCODERS["cpu"]["h264"]))

    def test_named_accel_falls_back_to_cpu_when_unavailable(self) -> None:
        caps = {"ffmpeg": {"working_encoders": {}}}
        self.assertEqual(pick_encoder("cuda", codec="h264", caps=caps), ("cpu", ENCODERS["cpu"]["h264"]))


if __name__ == "__main__":
    unittest.main()
