# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

"""Standalone entrypoint for product-search's Postgres role/schema/extension
bootstrap (ps_db.bootstrap_role_and_schema). Run as its own initContainer
(see templates/main-deployment.yaml) with POSTGRES_ADMIN_USER/PASSWORD in
its env -- the main product-search container never gets those, see
ps_db.py's module docstring."""

import asyncio
import logging

import ps_db

logging.basicConfig(level=logging.INFO)

if __name__ == "__main__":
    asyncio.run(ps_db.bootstrap_role_and_schema())
