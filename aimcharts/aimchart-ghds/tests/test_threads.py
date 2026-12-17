# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

import pytest
from ghds.nli_wrap import MAX_AUTO_THREADS, nli_threads


def test_a_cgroup_cpu_limit_sets_the_thread_count():
    assert nli_threads({}, cpu_limit="400000 100000", affinity=160) == 4


def test_a_fractional_limit_rounds_up():
    assert nli_threads({}, cpu_limit="150000 100000", affinity=160) == 2


def test_no_limit_uses_the_cpus_the_process_may_run_on():
    assert nli_threads({}, cpu_limit="max 100000", affinity=3) == 3
    assert nli_threads({}, cpu_limit=None, affinity=2) == 2


def test_a_huge_host_is_capped_because_short_texts_gain_nothing_from_more_threads():
    assert nli_threads({}, cpu_limit="max 100000", affinity=160) == MAX_AUTO_THREADS
    assert nli_threads({}, cpu_limit="64000000 100000", affinity=160) == MAX_AUTO_THREADS


def test_the_environment_overrides_the_automatic_choice():
    assert nli_threads({"NLI_THREADS": "12"}, cpu_limit="400000 100000", affinity=160) == 12


@pytest.mark.parametrize("bad", ["0", "-2", "many", "1.5", ""])
def test_an_invalid_override_is_ignored(bad):
    assert nli_threads({"NLI_THREADS": bad}, cpu_limit="400000 100000", affinity=160) == 4


def test_the_count_is_never_below_one():
    assert nli_threads({}, cpu_limit="10000 100000", affinity=160) == 1
    assert nli_threads({}, cpu_limit="garbage", affinity=0) == 1


@pytest.mark.parametrize("limit", ["400000", "400000 0", "-1 100000", "abc def", "1 2 3"])
def test_a_malformed_cpu_limit_is_ignored_instead_of_failing(limit):
    assert nli_threads({}, cpu_limit=limit, affinity=5) == 5
