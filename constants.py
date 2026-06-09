"""Policy prompts and keyword/threshold constants for pre-op triage."""

from __future__ import annotations

import re

RULE3_SYSTEM_PROMPT = """
You are a policy-constrained pre-op triage judge for Rule 3 only.
Use only provided data. Do not use outside medical knowledge.

Rule 3 requirements:
- If patient is currently taking an anticoagulant, a documented perioperative plan is required.
- The plan must clearly describe management before and after procedure.
- You are not writing issues directly.
- Return only normalized Rule 3 finding in the output schema.

Output strict JSON matching the provided schema.
When setting plan_doc_index, use doc_index values from the provided documents list.
""".strip()

ANTICOAG_KEYWORDS = {
    "warfarin",
    "apixaban",
    "rivaroxaban",
    "dabigatran",
    "edoxaban",
    "enoxaparin",
    "heparin",
}

CONSENT_KEYWORDS = ["consent", "signed consent", "consent form"]
ANTICOAG_PLAN_KEYWORDS = ["anticoag", "periop", "peri-operative", "perioperative", "medication plan"]
CONSENT_SIGNED_POSITIVE_KEYWORDS = [
    "signed",
    "signature on file",
    "electronically signed",
    "signed by patient",
]
CONSENT_SIGNED_NEGATIVE_KEYWORDS = [
    "unsigned",
    "awaiting patient signature",
    "awaiting signature",
    "signature not yet on file",
    "not yet on file",
    "requested signature",
    "needs signature",
]
RULE2_WINDOWS_BY_RISK: dict[str, dict[str, int]] = {
    "LOW": {"CBC": 30},
    "MODERATE": {"CBC": 30},
    "HIGH": {"CBC": 14, "CMP": 14},
}

SAFETY_EXCLUSION_THRESHOLDS = {
    "systolic": 180.0,
    "diastolic": 110.0,
    "temperature_f": 100.4,
}

SOURCE_PATH_RE = re.compile(
    r"^(?P<base>[a-z_]+)(?:\[(?P<index>\d+)\])?(?:\.(?P<field>[a-z_][\w]*))?$"
)

HP_CANONICAL_ALIASES = (
    "history and physical",
    "history physical",
    "physical examination",
    "h and p",
)
HP_ABBREV_PATTERN = re.compile(r"\bh\s*(?:&|and|\+|\/)\s*p\b")
NON_ALNUM_PATTERN = re.compile(r"[^a-z0-9\s]")
MULTISPACE_PATTERN = re.compile(r"\s+")
