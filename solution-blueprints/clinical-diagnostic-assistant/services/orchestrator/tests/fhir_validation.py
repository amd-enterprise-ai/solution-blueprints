# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

"""
Round-trip conformance check for FHIR resources built by app.fhir.*.
Construction already validates structurally (fhir.resources raises on a
missing required field or an invalid value for the library's own enums);
this additionally confirms a resource's own serialized JSON re-parses back
into an equal resource, catching asymmetric serialize/parse bugs that
construction-time validation alone would miss.

For a deeper check against the same validation engine HAPI FHIR itself uses,
run the official FHIR validator CLI manually (it requires a JVM, so it is not
wired into the automated tests):
    java -jar validator_cli.jar bundle.json -version 4.0
(download from https://github.com/hapifhir/org.hl7.fhir.core/releases)
"""

from __future__ import annotations

import json


def assert_conforms(resource) -> None:
    dumped = resource.model_dump_json()
    restored = type(resource).model_validate_json(dumped)
    assert (
        restored.model_dump() == json.loads(dumped) or restored.model_dump_json() == dumped
    ), f"{type(resource).__name__} did not round-trip through its own JSON serialization"
