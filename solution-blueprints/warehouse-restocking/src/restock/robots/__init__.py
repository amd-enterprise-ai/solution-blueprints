# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

"""Robot embodiments.

A robot is anything that can be added to the scene spec and then driven by skills.
Register new embodiments (another arm, a mobile manipulator, a humanoid with a
locomotion policy) with `@register_robot("name")`.
"""

from __future__ import annotations

from restock.robots.base import Robot

_REGISTRY: dict[str, type[Robot]] = {}


def register_robot(name: str):
    def deco(cls: type[Robot]) -> type[Robot]:
        _REGISTRY[name] = cls
        cls.kind = name
        return cls

    return deco


def get_robot_class(name: str) -> type[Robot]:
    if name not in _REGISTRY:
        # import built-ins lazily so the registry fills itself
        from restock.robots import ur5e_2f85  # noqa: F401
    try:
        return _REGISTRY[name]
    except KeyError as e:
        raise KeyError(f"unknown robot kind {name!r}; known: {sorted(_REGISTRY)}") from e


__all__ = ["Robot", "register_robot", "get_robot_class"]
