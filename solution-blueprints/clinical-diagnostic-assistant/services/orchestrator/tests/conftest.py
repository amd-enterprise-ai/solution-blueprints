# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

"""Test configuration and fixtures."""

from fhir.resources.R4B.resource import Resource


def pytest_configure(config):
    """Add resource_type property to FHIR Resource classes."""
    # Add a resource_type property that exposes __resource_type__
    # This allows tests to access resource_type as an attribute
    if not hasattr(Resource, "resource_type"):
        Resource.resource_type = property(lambda self: self.__resource_type__)
