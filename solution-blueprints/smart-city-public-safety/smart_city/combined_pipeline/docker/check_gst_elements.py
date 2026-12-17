# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

"""Exits with an error unless GStreamer can load every element named on the command line."""

import sys

import gi

gi.require_version("Gst", "1.0")
from gi.repository import Gst  # noqa: E402

Gst.init(None)
missing = [name for name in sys.argv[1:] if Gst.ElementFactory.find(name) is None]
if missing:
    sys.exit("GStreamer cannot load: " + ", ".join(missing))
print(Gst.version_string(), "loads", ", ".join(sys.argv[1:]))
