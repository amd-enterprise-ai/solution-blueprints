# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

"""Browser UI: live camera stream, orders, stock, agent chat and vision checks."""

from restock.web.app import WebApp, attach_web

__all__ = ["WebApp", "attach_web"]
