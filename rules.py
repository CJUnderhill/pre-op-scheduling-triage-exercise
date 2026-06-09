"""Triage rule engine: deterministic rules plus Rule 3 LLM review."""

from __future__ import annotations

from copy import deepcopy
from datetime import date, datetime
import json
import re
from typing import Any, cast

from pydantic import BaseModel

from constants import (
    ANTICOAG_KEYWORDS,
    ANTICOAG_PLAN_KEYWORDS,
    CONSENT_KEYWORDS,
    CONSENT_SIGNED_NEGATIVE_KEYWORDS,
    CONSENT_SIGNED_POSITIVE_KEYWORDS,
    HP_ABBREV_PATTERN,
    HP_CANONICAL_ALIASES,
    MULTISPACE_PATTERN,
    NON_ALNUM_PATTERN,
    RULE2_WINDOWS_BY_RISK,
    RULE3_SYSTEM_PROMPT,
    SAFETY_EXCLUSION_THRESHOLDS,
)
from schemas import Rule3JudgeOutput, TriageIssue
from triage_utils import make_issue, parse_datetime_value


def _latest_item_by_date(
    items: list[tuple[int, dict[str, Any], datetime]],
) -> tuple[int, dict[str, Any], datetime] | None:
    if not items:
        return None
    return max(items, key=lambda item: item[2])


def _contains_any(text: str | None, keywords: list[str] | set[str]) -> bool:
    if not text:
        return False
    lower = text.lower()
    return any(token in lower for token in keywords)


def _trim(value: str | None, limit: int = 220) -> str:
    if not value:
        return ""
    return re.sub(r"\s+", " ", value).strip()[:limit]


def _doc_type(doc: dict[str, Any]) -> str:
    return str(doc.get("type") or "")


def _doc_text(doc: dict[str, Any]) -> str:
    return str(doc.get("text") or "")


def _doc_blob(doc: dict[str, Any]) -> str:
    return f"{_doc_type(doc)}\n{_doc_text(doc)}".lower()


def _normalize_doc_type(text: str | None) -> str:
    if not text:
        return ""
    normalized = text.lower()
    normalized = HP_ABBREV_PATTERN.sub(" h and p ", normalized)
    normalized = normalized.replace("&", " and ").replace("/", " ").replace("+", " ")
    normalized = NON_ALNUM_PATTERN.sub(" ", normalized)
    return MULTISPACE_PATTERN.sub(" ", normalized).strip()


def _is_hp_document(doc: dict[str, Any]) -> bool:
    normalized_type = _normalize_doc_type(_doc_type(doc))
    return any(alias in normalized_type for alias in HP_CANONICAL_ALIASES)


def _lab_kind(lab: dict[str, Any]) -> str | None:
    code = str(lab.get("code") or "").upper()
    display = str(lab.get("display") or "").upper()
    if "CBC" in code or "COMPLETE BLOOD COUNT" in display:
        return "CBC"
    if "CMP" in code or "COMPREHENSIVE METABOLIC PANEL" in display:
        return "CMP"
    return None


def evaluate_rule1_required_documentation(
    *,
    procedure_date: date | None,
    documents: list[Any],
) -> list[TriageIssue]:
    """Deterministic Rule 1 evaluation for H&P recency and consent signature clarity."""
    if procedure_date is None:
        return []

    issues: list[TriageIssue] = []
    docs = [doc for doc in documents if isinstance(doc, dict)]
    reviewed_types = ", ".join(_trim(_doc_type(doc), limit=70) for doc in docs[:3])

    # Find all H&P docs with parseable dates, then enforce the 30-day window.
    hp_candidates: list[tuple[int, date]] = []
    for idx, doc in enumerate(documents):
        if not isinstance(doc, dict) or not _is_hp_document(doc):
            continue
        hp_date = parse_datetime_value(doc.get("date"))
        if hp_date is None:
            continue
        hp_candidates.append((idx, hp_date.date()))

    if not hp_candidates:
        details = "No History and Physical document with valid date found"
        if reviewed_types:
            details = f"{details}; reviewed document types: {reviewed_types}"
        issues.append(
            make_issue(
                "REQUIRED_DOCUMENTATION",
                "History and Physical document missing",
                "documents",
                details,
                source_value=reviewed_types or None,
            )
        )
    else:
        in_window = [
            (idx, hp_date)
            for idx, hp_date in hp_candidates
            if 0 <= (procedure_date - hp_date).days <= 30
        ]
        if not in_window:
            hp_idx, hp_date = max(hp_candidates, key=lambda item: item[1])
            days_prior = (procedure_date - hp_date).days
            issues.append(
                make_issue(
                    "REQUIRED_DOCUMENTATION",
                    "H&P outside 30-day window",
                    f"documents[{hp_idx}]",
                    (
                        f"H&P date {hp_date.isoformat()} vs procedure_date {procedure_date.isoformat()} "
                        f"({days_prior} days prior; must be within 30)"
                    ),
                    source_value=hp_date.isoformat(),
                )
            )

    # Find consent-like docs and require clear signed language.
    consent_candidates: list[tuple[int, dict[str, Any]]] = []
    for idx, doc in enumerate(documents):
        if not isinstance(doc, dict):
            continue
        if _contains_any(_doc_blob(doc), CONSENT_KEYWORDS):
            consent_candidates.append((idx, doc))

    if not consent_candidates:
        details = "No Surgical Consent document found"
        if reviewed_types:
            details = f"{details}; reviewed document types: {reviewed_types}"
        issues.append(
            make_issue(
                "REQUIRED_DOCUMENTATION",
                "Signed surgical consent missing",
                "documents",
                details,
                source_value=reviewed_types or None,
            )
        )
    else:
        has_signed = False
        ambiguous_idx: int | None = None
        ambiguous_doc: dict[str, Any] | None = None

        for idx, doc in consent_candidates:
            blob = _doc_blob(doc)
            has_positive = _contains_any(blob, CONSENT_SIGNED_POSITIVE_KEYWORDS)
            has_negative = _contains_any(blob, CONSENT_SIGNED_NEGATIVE_KEYWORDS)
            if has_positive and not has_negative:
                has_signed = True
                break
            if ambiguous_idx is None:
                ambiguous_idx = idx
                ambiguous_doc = doc

        if not has_signed:
            details = "Consent document text does not clearly indicate signed consent"
            source_value: str | None = None
            if ambiguous_doc is not None:
                snippet = _trim(_doc_text(ambiguous_doc))
                if snippet:
                    details = f"{details}: {snippet}"
                    source_value = snippet
                if not source_value:
                    source_value = _trim(_doc_type(ambiguous_doc), limit=120) or None
            issues.append(
                make_issue(
                    "REQUIRED_DOCUMENTATION",
                    "Surgical consent not clearly signed",
                    (
                        f"documents[{ambiguous_idx}]"
                        if ambiguous_idx is not None
                        else "documents"
                    ),
                    details,
                    source_value=source_value,
                )
            )

    return issues


def evaluate_required_data(procedure_date: date | None, procedure_risk: str | None) -> list[TriageIssue]:
    """Return missing-data issues for required top-level triage fields."""
    issues: list[TriageIssue] = []
    if procedure_date is None:
        issues.append(
            make_issue(
                "MISSING_REQUIRED_DATA",
                "Missing procedure date",
                "procedure.procedure_date",
                "procedure.procedure_date is null",
            )
        )
    if not procedure_risk:
        issues.append(
            make_issue(
                "MISSING_REQUIRED_DATA",
                "Missing procedure risk",
                "procedure.procedure_risk",
                "procedure.procedure_risk is null",
            )
        )
    return issues


def evaluate_rule2_required_testing(
    *,
    procedure_date: date | None,
    procedure_risk: str | None,
    labs: list[Any],
) -> list[TriageIssue]:
    """Evaluate required CBC/CMP testing windows from structured lab data."""
    issues: list[TriageIssue] = []
    if procedure_date is None or not procedure_risk:
        return issues

    windows = RULE2_WINDOWS_BY_RISK.get(procedure_risk)
    if windows is None:
        issues.append(
            make_issue(
                "MISSING_REQUIRED_DATA",
                "Unknown procedure risk",
                "procedure.procedure_risk",
                f"procedure.procedure_risk={procedure_risk}",
            )
        )
        return issues

    # Keep the latest valid result per required lab kind.
    matched: dict[str, list[tuple[int, dict[str, Any], datetime]]] = {"CBC": [], "CMP": []}
    for idx, lab in enumerate(labs):
        if not isinstance(lab, dict):
            continue
        kind = _lab_kind(lab)
        if kind is None:
            continue
        effective_raw = lab.get("effective_at")
        effective = parse_datetime_value(effective_raw)
        if effective is None:
            issues.append(
                make_issue(
                    "MISSING_REQUIRED_DATA",
                    f"Invalid {kind} date",
                    f"labs[{idx}].effective_at",
                    f"labs[{idx}].effective_at={effective_raw}",
                )
            )
            continue
        matched[kind].append((idx, lab, effective))

    for test_name, window in windows.items():
        latest = _latest_item_by_date(matched[test_name])
        if latest is None:
            issues.append(
                make_issue(
                    "REQUIRED_TESTING",
                    f"{test_name} missing",
                    "procedure.procedure_date",
                    (
                        f"No {test_name} result with valid effective_at found for procedure_date "
                        f"{procedure_date.isoformat()} and procedure_risk {procedure_risk}"
                    ),
                    source_value=procedure_date.isoformat(),
                )
            )
            continue

        idx, lab, effective = latest
        days_delta = (procedure_date - effective.date()).days
        if days_delta < 0 or days_delta > window:
            effective_at = str(lab.get("effective_at") or effective.isoformat())
            if procedure_risk == "HIGH" and window == 14:
                description = f"{test_name} outside 14-day window for HIGH risk procedure"
            else:
                description = f"{test_name} outside required window"
            issues.append(
                make_issue(
                    "REQUIRED_TESTING",
                    description,
                    f"labs[{idx}]",
                    (
                        f"{test_name} effective_at {effective_at} vs procedure_date {procedure_date.isoformat()} "
                        f"({days_delta} days prior; must be within {window})"
                    ),
                    source_value=effective_at,
                )
            )

    return issues


def _collect_latest_vitals(
    vitals: list[dict[str, Any]],
) -> tuple[
    tuple[int, dict[str, Any], datetime] | None,
    tuple[int, dict[str, Any], datetime] | None,
]:
    bp_candidates: list[tuple[int, dict[str, Any], datetime]] = []
    temp_candidates: list[tuple[int, dict[str, Any], datetime]] = []

    for idx, vital in enumerate(vitals):
        dt = parse_datetime_value(vital.get("date"))
        if dt is None:
            continue

        vital_type = str(vital.get("type") or "").lower()
        has_bp = "blood_pressure" in vital_type or (
            vital.get("systolic") is not None and vital.get("diastolic") is not None
        )
        has_temp = "temperature" in vital_type or vital.get("value_f") is not None

        if has_bp:
            bp_candidates.append((idx, vital, dt))
        if has_temp:
            temp_candidates.append((idx, vital, dt))

    return _latest_item_by_date(bp_candidates), _latest_item_by_date(temp_candidates)


def evaluate_rule4_acute_safety(vitals: list[dict[str, Any]]) -> list[TriageIssue]:
    """Evaluate acute safety exclusion thresholds from the most recent vitals."""
    issues: list[TriageIssue] = []
    latest_bp, latest_temp = _collect_latest_vitals(vitals)

    if latest_bp is None:
        issues.append(
            make_issue(
                "MISSING_REQUIRED_DATA",
                "Missing latest blood pressure",
                "vitals",
                "No blood_pressure vital with valid date found",
            )
        )
    else:
        bp_idx, bp_vital, _bp_dt = latest_bp
        systolic = bp_vital.get("systolic")
        diastolic = bp_vital.get("diastolic")
        if systolic is None or diastolic is None:
            issues.append(
                make_issue(
                    "MISSING_REQUIRED_DATA",
                    "Incomplete blood pressure vital",
                    f"vitals[{bp_idx}]",
                    f"vitals[{bp_idx}] missing systolic/diastolic values",
                )
            )
        else:
            systolic_high = float(systolic) >= SAFETY_EXCLUSION_THRESHOLDS["systolic"]
            diastolic_high = float(diastolic) >= SAFETY_EXCLUSION_THRESHOLDS["diastolic"]
            if systolic_high or diastolic_high:
                issues.append(
                    make_issue(
                        "ACUTE_SAFETY_EXCLUSION",
                        "Blood pressure meets exclusion threshold",
                        f"vitals[{bp_idx}]",
                        (
                            f"latest BP systolic={systolic}, diastolic={diastolic}; "
                            "threshold systolic>=180 or diastolic>=110"
                        ),
                        source_value=f"systolic={systolic}, diastolic={diastolic}",
                    )
                )

    if latest_temp is None:
        issues.append(
            make_issue(
                "MISSING_REQUIRED_DATA",
                "Missing latest temperature",
                "vitals",
                "No temperature vital with valid date found",
            )
        )
    else:
        temp_idx, temp_vital, _temp_dt = latest_temp
        value_f = temp_vital.get("value_f")
        if value_f is None:
            issues.append(
                make_issue(
                    "MISSING_REQUIRED_DATA",
                    "Incomplete temperature vital",
                    f"vitals[{temp_idx}]",
                    f"vitals[{temp_idx}] missing value_f",
                )
            )
        elif float(value_f) > SAFETY_EXCLUSION_THRESHOLDS["temperature_f"]:
            issues.append(
                make_issue(
                    "ACUTE_SAFETY_EXCLUSION",
                    "Temperature exceeds exclusion threshold",
                    f"vitals[{temp_idx}]",
                    f"latest temperature value_f={value_f}; threshold is > 100.4",
                    source_value=f"value_f={value_f}",
                )
            )

    return issues


def evaluate_anticoag_gate(medications: list[Any]) -> tuple[list[int], list[TriageIssue]]:
    """Return active anticoagulant indices and missing-data issues about med activity."""
    active_indices: list[int] = []
    issues: list[TriageIssue] = []

    for idx, med in enumerate(medications):
        if not isinstance(med, dict):
            continue
        name = str(med.get("name") or "").lower()
        if not any(token in name for token in ANTICOAG_KEYWORDS):
            continue

        active = med.get("active")
        if active is True:
            active_indices.append(idx)
        elif active is None:
            issues.append(
                make_issue(
                    "MISSING_REQUIRED_DATA",
                    "Unknown anticoagulant active status",
                    f"medications[{idx}]",
                    (
                        f"Medication {med.get('name')} has active=null; "
                        "cannot determine if currently taking"
                    ),
                )
            )

    return active_indices, issues


def _rule3_candidates(documents: list[Any]) -> list[dict[str, Any]]:
    selected: list[dict[str, Any]] = []
    for idx, doc in enumerate(documents):
        if not isinstance(doc, dict):
            continue
        blob = _doc_blob(doc)
        if _contains_any(blob, ANTICOAG_PLAN_KEYWORDS) or _contains_any(blob, ANTICOAG_KEYWORDS):
            selected.append(
                {
                    "doc_index": idx,
                    "doc_id": doc.get("doc_id"),
                    "type": doc.get("type"),
                    "date": doc.get("date"),
                    "text": _trim(doc.get("text"), limit=700),
                }
            )
    return selected


def _rule_unavailable_issue(rule: str, err: str | None) -> TriageIssue:
    error_detail = err if err else "unknown_error"
    return make_issue(
        "MISSING_REQUIRED_DATA",
        f"{rule} unstructured review unavailable",
        "metadata",
        f"{rule} LLM review failed: {error_detail}",
    )


def _to_openai_strict_json_schema(schema: dict[str, Any]) -> dict[str, Any]:
    """Normalize Pydantic JSON schema to OpenAI strict structured-output requirements."""
    normalized = deepcopy(schema)

    def _walk(node: Any) -> None:
        if isinstance(node, dict):
            properties = node.get("properties")
            if isinstance(properties, dict):
                node["required"] = list(properties.keys())
                node["additionalProperties"] = False
            elif node.get("type") == "object":
                node["additionalProperties"] = False
                node.setdefault("required", [])

            for value in node.values():
                _walk(value)
            return

        if isinstance(node, list):
            for value in node:
                _walk(value)

    _walk(normalized)
    return normalized


def _call_rule_judge(
    *,
    client: Any,
    model: str,
    instructions: str,
    payload: dict[str, Any],
    schema_name: str,
    schema_model: type[BaseModel],
) -> tuple[BaseModel | None, str | None]:
    """Run a schema-constrained LLM judge call with one retry."""
    last_error: str | None = None
    strict_schema = _to_openai_strict_json_schema(schema_model.model_json_schema())

    for attempt in range(2):
        user_sections = [
            "Evaluate only the provided rule scope and return strict JSON.",
            "Payload JSON:",
            json.dumps(payload, sort_keys=True),
        ]
        if attempt > 0 and last_error:
            user_sections.append("Previous output was invalid. Return only valid JSON matching schema exactly.")
            user_sections.append(f"Validation error: {last_error}")

        request_kwargs: dict[str, Any] = {
            "model": model,
            "instructions": instructions,
            "input": [
                {
                    "type": "message",
                    "role": "user",
                    "content": [{"type": "input_text", "text": "\n".join(user_sections)}],
                }
            ],
            "text": {
                "format": {
                    "type": "json_schema",
                    "name": schema_name,
                    "schema": strict_schema,
                    "strict": True,
                }
            },
        }

        try:
            response = client.responses.create(**request_kwargs)
            parsed = schema_model.model_validate_json(response.output_text)
            return parsed, None
        except Exception as exc:  # pragma: no cover
            last_error = str(exc)

    return None, last_error


def _rule3_issues_from_judgment(
    *,
    judgment: Rule3JudgeOutput,
    anticoag_med_indices: list[int],
    documents: list[Any],
    medications: list[Any],
) -> list[TriageIssue]:
    if judgment.plan_status != "missing_or_ambiguous" or not anticoag_med_indices:
        return []

    med_idx = anticoag_med_indices[0]
    source = f"medications[{med_idx}]"
    source_value: str | None = None
    details = (
        "Active anticoagulant medication present "
        f"(medications[{med_idx}]) but no clear perioperative plan document found"
    )

    plan_doc_index = judgment.plan_doc_index
    if plan_doc_index is not None and 0 <= plan_doc_index < len(documents):
        plan_doc = documents[plan_doc_index]
        if isinstance(plan_doc, dict):
            source = f"documents[{plan_doc_index}]"
            doc_type = _trim(str(plan_doc.get("type") or ""), limit=120)
            doc_date = _trim(str(plan_doc.get("date") or ""), limit=120)
            source_value = (
                doc_type
                or doc_date
                or _trim(str(plan_doc.get("doc_id") or ""), limit=120)
                or _trim(_doc_text(plan_doc), limit=120)
                or None
            )
            grounded_fields: list[str] = []
            if doc_type:
                grounded_fields.append(f"type={doc_type}")
            if doc_date:
                grounded_fields.append(f"date={doc_date}")
            if grounded_fields:
                details = f"{details}; reviewed {source} " + ", ".join(grounded_fields)

    if source_value is None and 0 <= med_idx < len(medications):
        med = medications[med_idx]
        if isinstance(med, dict):
            med_name = _trim(str(med.get("name") or ""), limit=120)
            source_value = med_name or None
            if med_name:
                details = f"{details}; active anticoagulant medication={med_name}"

    return [
        make_issue(
            "ANTICOAGULATION_MANAGEMENT",
            "Missing perioperative anticoagulation plan",
            source,
            details,
            source_value=source_value,
        )
    ]


def review_unstructured_rules(
    *,
    client: Any,
    submission: dict[str, Any],
    model: str,
    anticoag_med_indices: list[int],
) -> list[TriageIssue]:
    """Evaluate Rule 3 using filtered docs + schema-constrained LLM judgment."""
    if not anticoag_med_indices:
        return []

    docs = submission.get("documents") or []
    meds = submission.get("medications") or []

    # Keep the model payload compact and focused on active anticoagulants plus candidate docs.
    active_anticoags = [
        {
            "med_index": idx,
            "name": (meds[idx] or {}).get("name"),
            "active": (meds[idx] or {}).get("active"),
        }
        for idx in anticoag_med_indices
    ]
    payload_rule3 = {
        "rule": "RULE_3_ANTICOAG_PLAN",
        "active_anticoagulants": active_anticoags,
        "documents": _rule3_candidates(docs),
        "notes": "Determine whether perioperative anticoagulation guidance is clear.",
    }

    parsed, err = _call_rule_judge(
        client=client,
        model=model,
        instructions=RULE3_SYSTEM_PROMPT,
        payload=payload_rule3,
        schema_name="rule3_anticoag_judgment",
        schema_model=Rule3JudgeOutput,
    )
    if parsed is None:
        return [_rule_unavailable_issue("RULE_3_ANTICOAG_PLAN", err)]

    judgment = cast(Rule3JudgeOutput, parsed)
    return _rule3_issues_from_judgment(
        judgment=judgment,
        anticoag_med_indices=anticoag_med_indices,
        documents=docs,
        medications=meds,
    )


__all__ = [
    "evaluate_anticoag_gate",
    "evaluate_required_data",
    "evaluate_rule1_required_documentation",
    "evaluate_rule2_required_testing",
    "evaluate_rule4_acute_safety",
    "review_unstructured_rules",
]
