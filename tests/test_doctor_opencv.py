"""`rushes doctor` warns when two OpenCV distributions share the `cv2` module (the last one installed wins)."""

from __future__ import annotations

from rushes import hardware

from .test_doctor_remote import _doctor_json, _doctor_text, cpu_box  # noqa: F401 - the fixture


def test_opencv_distributions_normalises_names():
    names = ["numpy", "opencv_contrib_python", "OpenCV-Python-Headless", "opencv.python"]
    assert hardware.opencv_distributions(names) == ["opencv-python", "opencv-python-headless", "opencv-contrib-python"]
    assert hardware.opencv_distributions(["numpy"]) == []


def test_one_opencv_is_fine_two_are_a_warning():
    assert hardware.opencv_conflict([]) is None
    assert hardware.opencv_conflict(["opencv-python-headless"]) is None
    warning = hardware.opencv_conflict(["opencv-python-headless", "opencv-contrib-python"])
    assert warning is not None
    assert "opencv-python-headless, opencv-contrib-python" in warning
    assert "pip install --force-reinstall --no-deps opencv-python-headless" in warning


def test_doctor_reports_two_opencv_builds(cpu_box, monkeypatch, capsys):  # noqa: F811
    both = ["opencv-python-headless", "opencv-contrib-python"]
    monkeypatch.setattr(hardware, "opencv_distributions", lambda: both)
    env = _doctor_json(capsys)
    assert env["data"]["opencv"] == {"distributions": both, "conflict": True}
    assert any("2 OpenCV distributions are installed" in w for w in env["warnings"])
    text = _doctor_text(capsys)
    assert "opencv: opencv-python-headless, opencv-contrib-python" in text
    assert "warning: 2 OpenCV distributions are installed" in text


def test_doctor_is_quiet_about_a_single_opencv(cpu_box, monkeypatch, capsys):  # noqa: F811
    monkeypatch.setattr(hardware, "opencv_distributions", lambda: ["opencv-python-headless"])
    env = _doctor_json(capsys)
    assert env["data"]["opencv"] == {"distributions": ["opencv-python-headless"], "conflict": False}
    assert not any("OpenCV distributions" in w for w in env["warnings"])
