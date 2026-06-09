"""Canonical triage orchestration module.

Deterministic and LLM rule implementations live in `rules.py`.
"""

from __future__ import annotations

from typing import Any

from rules import (
    evaluate_anticoag_gate,
    evaluate_required_data,
    evaluate_rule1_required_documentation,
    evaluate_rule2_required_testing,
    evaluate_rule4_acute_safety,
    review_unstructured_rules,
)
from schemas import (
    Decision,
    IssueCategory,
    PatientSubmission,
    PreparedPatientCase,
    TriageIssue,
    TriageOutput,
)
from triage_utils import dedupe_issues, make_issue, parse_datetime_value


def _decision_from_issues(issues: list[TriageIssue]) -> Decision:
    if any(issue.category == "ACUTE_SAFETY_EXCLUSION" for issue in issues):
        return "NOT_CLEARED"
    if issues:
        return "NEEDS_FOLLOW_UP"
    return "READY"


def _build_explanation(issues: list[TriageIssue]) -> str:
    if not issues:
        return "All required documentation, testing, anticoagulation planning, and safety checks are satisfied."

    ordered: list[str] = []
    seen: set[str] = set()
    for issue in issues:
        label = f"{issue.category}: {issue.description}"
        if label in seen:
            continue
        seen.add(label)
        ordered.append(label)
    return " | ".join(ordered)


def triage_submission(
    submission: dict[str, object] | PatientSubmission,
    *,
    model: str,
    client: Any | None = None,
) -> TriageOutput:
    """Run end-to-end triage with deterministic checks and LLM-assisted unstructured review."""
    if isinstance(submission, PatientSubmission):
        submission_payload = submission.model_dump()
    else:
        submission_payload = PatientSubmission.model_validate(submission).model_dump()

    # Pull procedure info
    procedure = submission_payload.get("procedure") or {}
    procedure_date_raw = procedure.get("procedure_date")
    parsed_procedure_date = parse_datetime_value(procedure_date_raw)
    procedure_date = parsed_procedure_date.date() if parsed_procedure_date else None
    procedure_risk = procedure.get("procedure_risk")
    risk = str(procedure_risk) if procedure_risk is not None else None

    # Pull data related to deterministic checks
    labs = submission_payload.get("labs") or []
    vitals = [vital for vital in (submission_payload.get("vitals") or []) if isinstance(vital, dict)]
    medications = submission_payload.get("medications") or []

    deterministic_issues: list[TriageIssue] = []
    deterministic_issues.extend(evaluate_required_data(procedure_date, risk))
    deterministic_issues.extend(
        evaluate_rule1_required_documentation(
            procedure_date=procedure_date,
            documents=submission_payload.get("documents") or [],
        )
    )
    deterministic_issues.extend(
        evaluate_rule2_required_testing(
            procedure_date=procedure_date,
            procedure_risk=risk,
            labs=labs,
        )
    )
    anticoag_active_indices, anticoag_gate_issues = evaluate_anticoag_gate(medications)
    deterministic_issues.extend(anticoag_gate_issues)

    if client is None:
        from openai import OpenAI

        client = OpenAI()

    try:
        # LLM review is scoped to Rule 3 only (unstructured anticoag plan clarity)
        llm_issues = review_unstructured_rules(
            client=client,
            submission=submission_payload,
            model=model,
            anticoag_med_indices=anticoag_active_indices,
        )
    except Exception as exc:  # pragma: no cover
        llm_issues = [
            make_issue(
                "MISSING_REQUIRED_DATA",
                "Unstructured LLM review unavailable",
                "metadata",
                f"LLM review error={exc}",
            )
        ]

    deterministic_issues.extend(evaluate_rule4_acute_safety(vitals))

    combined = deterministic_issues + llm_issues
    final_issues = dedupe_issues(combined)

    decision = _decision_from_issues(final_issues)
    explanation = _build_explanation(final_issues)

    return TriageOutput(decision=decision, issues=final_issues, explanation=explanation)


__all__ = [
    "Decision",
    "IssueCategory",
    "PatientSubmission",
    "PreparedPatientCase",
    "TriageIssue",
    "TriageOutput",
    "triage_submission",
]
