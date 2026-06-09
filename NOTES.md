# Architecture Decision Notes

## ADR-001: Hybrid Rule Architecture (Deterministic-First)
### Context
The triage policy has four rules. Most rule logic is structured and repeatable, but anticoagulation planning often depends on unstructured clinical narrative.

### Decision
Implement a hybrid pipeline where Rules 1, 2, and 4 are handled deterministically, and Rule 3 is LLM-assisted only when anticoagulant context requires unstructured interpretation.

### Consequences
- Three of four rules execute without LLM involvement, improving determinism and reducing cost/latency.
- LLM use is limited to the highest-ambiguity policy surface (perioperative anticoagulation plan clarity).
- Rule ownership is explicit: deterministic modules own policy math/threshold checks; LLM path owns constrained narrative judgment.

## ADR-002: Deterministic Extraction and Normalization Layer
### Context
Submission records contain heterogeneous document types, timestamps, and structured elements that must be interpreted consistently across cases.

### Decision
Use deterministic extraction and normalization helpers before rule checks:
- Canonicalize document type text for robust H&P detection.
- Use keyword-driven document and medication filtering for consent and anticoag context.
- Parse timestamps to normalized datetimes and evaluate latest or in-window evidence deterministically.
- Map labs/vitals to rule-specific semantic kinds (CBC/CMP, BP/temperature) before policy evaluation.

### Consequences
- Reduces model dependence for data interpretation that is fundamentally structural.
- Prevents brittle behavior from formatting and wording variation in source records.
- Creates a reusable deterministic substrate for future rule additions.

## ADR-003: Rule Orchestration and Decision Precedence
### Context
Multiple rule outputs can coexist and must be merged into one triage decision with predictable behavior.

### Decision
Orchestrate checks in a fixed sequence:
1. Deterministic required-data checks.
2. Deterministic Rules 1 and 2.
3. Deterministic anticoag gate to determine whether Rule 3 LLM review is needed.
4. LLM Rule 3 review (conditional).
5. Deterministic Rule 4 safety checks.
6. Issue deduplication and final decision derivation.

Decision precedence: any `ACUTE_SAFETY_EXCLUSION` yields `NOT_CLEARED`; otherwise issues yield `NEEDS_FOLLOW_UP`; no issues yields `READY`.

### Consequences
- Produces stable, explainable outcomes across runs.
- Ensures high-severity safety findings dominate final disposition.
- Keeps LLM output additive and scoped rather than authoritative over all policy rules.

## ADR-004: Evidence Grounding Contract for Every Issue
### Context
Scoring and operational trust both require that each issue be traceable to concrete submission evidence.

### Decision
Treat grounded evidence as a contract: each issue must include a resolvable `source` and concrete `details` (and optional `source_value`) tied to submission values.

### Consequences
- Enables deterministic validation of value grounding.
- Improves explainability for triage operators and downstream auditability.
- Reduces false passes from vague issue text.

## ADR-005: Evaluator Grounding Fix for Blood Pressure Values
### Context
`run_evals.py` grounding previously ignored short numeric values because matching required length >= 4. This could miss valid BP evidence such as `117` or `72`.

### Decision
Update `_details_mentions_value(...)` in `run_evals.py` to accept candidate values with length >= 2 so blood pressure values can be matched in issue details.

### Consequences
- Correctly scores BP-related grounding that uses realistic short numeric values.
- Aligns evaluator behavior with expected clinical evidence representation.
- Removes a known source of false grounding failures.

## ADR-006: Token-Minimization Strategy for LLM Rule 3
### Context
Unbounded payloads increase token spend and variability without improving Rule 3 signal quality.

### Decision
Optimize Rule 3 LLM calls for minimum effective context:
- Skip LLM calls when no active anticoagulant is present.
- Send only active anticoagulant fields and anticoag-relevant candidate documents.
- Trim document text to bounded length before request construction.
- Keep prompt scope explicitly limited to Rule 3.

### Consequences
- Lower token usage and reduced latency/cost per triage call.
- Smaller prompt surface lowers off-target reasoning risk.
- Determinism improves because fewer irrelevant inputs are exposed to the model.

## ADR-007: OpenAI API Interaction Hardening
### Context
Reliable production behavior requires schema-safe outputs, controlled retries, and graceful degradation when API calls fail.

### Decision
Use OpenAI Responses API with strict JSON schema enforcement and validation-first handling:
- Normalize schemas to strict object requirements (`required` fields and `additionalProperties=false`).
- Parse output directly into typed Pydantic models.
- Retry once with explicit validation-error feedback if parsing fails.
- Emit structured fallback issues when unstructured review is unavailable.

### Consequences
- Enforces shape correctness for LLM outputs before they influence triage decisions.
- Bounds failure modes and prevents silent corruption from malformed responses.
- Preserves pipeline continuity even during transient model/API failure conditions.

## ADR-008: Misspelled H&P Type Handling (`case_00002`)
### Context
`case_00002` includes a potentially valid History and Physical record where the document type is misspelled. The oracle expectation treats this as not valid for deterministic Rule 1 satisfaction.

### Decision
Keep deterministic document-type matching strict and discard the misspelled type for Rule 1 pass criteria. Although fuzzy matching could recover likely intent, classify this scenario as `NEEDS_FOLLOW_UP` to require human confirmation instead of auto-clearing.

### Consequences
- Maintains conservative clinical safety posture for ambiguous documentation quality.
- Avoids false-ready decisions caused by over-permissive fuzzy normalization.
- Preserves a clear extension path: fuzzy matching can be added later behind explicit review-oriented safeguards.
