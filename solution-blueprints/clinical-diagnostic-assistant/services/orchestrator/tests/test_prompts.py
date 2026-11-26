# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT


def test_candidates_prompt_includes_graph_hints():
    from app.pipeline.step6_graph_context import GraphHint
    from app.prompts import candidates

    hints = [GraphHint(source_name="cough", related_name="Pneumonia", relationship_type="ASSOCIATED_WITH")]
    messages = candidates.build_messages(["cough"], [], [], graph_hints=hints)

    user_content = messages[1]["content"]
    assert "cough" in user_content
    assert "Pneumonia" in user_content
    assert "ASSOCIATED_WITH" in user_content


def test_candidates_prompt_omits_graph_section_when_empty():
    from app.prompts import candidates

    messages = candidates.build_messages(["cough"], [], [], graph_hints=[])

    assert "Knowledge graph" not in messages[1]["content"]


def test_candidates_prompt_includes_other_bucket_entities():
    from app.prompts import candidates

    messages = candidates.build_messages(["cough"], [], [], other=["diabetes mellitus"])

    assert "diabetes mellitus" in messages[1]["content"]


def test_candidates_prompt_omits_other_section_when_empty():
    from app.prompts import candidates

    messages = candidates.build_messages(["cough"], [], [])

    assert "Other clinically relevant" not in messages[1]["content"]


def test_reasoning_prompt_includes_graph_hints():
    from app.pipeline.step6_graph_context import GraphHint
    from app.prompts import reasoning

    hints = [GraphHint(source_name="cough", related_name="Pneumonia", relationship_type="ASSOCIATED_WITH")]
    messages = reasoning.build_messages(
        "note text", {"symptoms": ["cough"]}, [{"name": "Pneumonia"}], graph_hints=hints
    )

    assert "Pneumonia" in messages[1]["content"]
    assert "ASSOCIATED_WITH" in messages[1]["content"]


def test_intake_gate_prompt_includes_the_submitted_text():
    from app.prompts import intake_gate

    messages = intake_gate.build_messages("Patient reports headache for 3 days.")

    assert "Patient reports headache for 3 days." in messages[1]["content"]


def test_intake_gate_prompt_instructs_against_requiring_every_section():
    from app.prompts import intake_gate

    messages = intake_gate.build_messages("some note")

    # The prompt must not push the model toward requiring labs/imaging/full vitals
    # to be present -- it must explicitly say partial info is fine (see the
    # calibration note in app/prompts/intake_gate.py).
    assert "missing" in messages[1]["content"].lower()
    assert "sufficient" in messages[1]["content"].lower()


def test_intake_gate_prompt_defines_all_three_verdicts():
    from app.prompts import intake_gate

    messages = intake_gate.build_messages("some note")
    content = messages[1]["content"]

    assert '"sufficient"' in content
    assert '"insufficient"' in content
    assert '"off_topic"' in content
