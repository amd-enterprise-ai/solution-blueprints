# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

import re
from pathlib import Path

TEMPLATES = Path(__file__).resolve().parent.parent / "templates"


def test_every_named_template_is_prefixed_with_the_chart_name():
    """Helm template names are global across a parent chart and its subcharts, so unprefixed names can collide."""
    names = [name for path in TEMPLATES.glob("*") for name in re.findall(r'define\s+"([^"]+)"', path.read_text())]
    assert names, "no named templates found"
    assert [n for n in names if not n.startswith("aimchart-ghds.")] == []
