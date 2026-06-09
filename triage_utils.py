"""Shared helpers for triage rule modules."""

from __future__ import annotations

from datetime import UTC, datetime

from schemas import TriageIssue, TriageIssueEvidence


def make_issue(
    category: str,
    description: str,
    source: str,
    details: str,
    *,
    source_value: object | None = None,
) -> TriageIssue:
    rendered_source_value: str | None = None
    if source_value is not None:
        if isinstance(source_value, str):
            stripped = source_value.strip()
            if stripped:
                rendered_source_value = stripped
        else:
            rendered_source_value = str(source_value)

    return TriageIssue(
        category=category,
        description=description,
        evidence=TriageIssueEvidence(
            source=source,
            details=details,
            source_value=rendered_source_value,
        ),
    )


def dedupe_issues(issues: list[TriageIssue]) -> list[TriageIssue]:
    seen: set[tuple[str, str, str, str, str | None]] = set()
    deduped: list[TriageIssue] = []
    for issue in issues:
        key = (
            issue.category,
            issue.description,
            issue.evidence.source,
            issue.evidence.details,
            issue.evidence.source_value,
        )
        if key in seen:
            continue
        seen.add(key)
        deduped.append(issue)
    return deduped


def parse_datetime(value: str | None) -> datetime | None:
    if not value or not isinstance(value, str):
        return None
    raw = value.strip()
    if not raw:
        return None
    try:
        if raw.endswith("Z"):
            raw = raw[:-1] + "+00:00"
        dt = datetime.fromisoformat(raw)
    except ValueError:
        try:
            dt = datetime.strptime(raw, "%Y-%m-%d")
        except ValueError:
            return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def parse_datetime_value(value: object | None) -> datetime | None:
    if value is None:
        return None
    return parse_datetime(str(value))
