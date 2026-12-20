"""Rushes: the open-source AI video editor."""

import os

__version__ = "0.3.1"

# Libraries Rushes loads that report usage to their maker unless told not to. Set here, before any of them is imported
# and inherited by every child process: ONNX Runtime sends events to Microsoft by default in its official builds, and
# reads this only when it initializes. A value you set yourself is kept.
LIBRARY_TELEMETRY_OFF = {"ORT_DISABLE_TELEMETRY": "1", "HF_HUB_DISABLE_TELEMETRY": "1"}
for _name, _value in LIBRARY_TELEMETRY_OFF.items():
    os.environ.setdefault(_name, _value)
