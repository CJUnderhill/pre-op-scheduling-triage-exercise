# Repository Guidelines

## Project Structure & Module Organization
This repository is a focused Python take-home exercise for pre-op triage.
- `core.py`: shared policy, schema models, prompt helpers, and `triage_submission(...)` (primary implementation target).
- `run_baseline.py`: runs model inference and writes JSONL outputs.
- `run_evals.py`: computes local eval metrics and determinism checks.
- `view_report.py`: terminal report viewer for eval results.
- `data/`: input fixture (`patients_sample_50.jsonl`) and generated outputs/reports.

Keep logic changes concentrated in `core.py` unless the task explicitly requires pipeline changes.

## Build, Test, and Development Commands
Use `uv` for all execution.
- `make baseline`: run triage over input cases and write `data/baseline_outputs.jsonl`.
- `make evals`: score baseline outputs against oracle labels and write `data/eval_report.json`.
- `make determinism`: replay a case repeatedly and write `data/determinism_report.json`.
- `make score`: print the aggregate score from the eval report.
- `make report`: open the interactive TUI report viewer.
- `make all`: run baseline + evals + determinism + score.
- `make clean`: remove generated output/report files.

## Coding Style & Naming Conventions
Target Python 3.11+ with explicit type hints.
- Follow PEP 8: 4-space indentation, `snake_case` for functions/variables, `PascalCase` for classes.
- Preserve existing patterns: Pydantic models for schemas, `Literal` for controlled enums, small pure helpers.
- Prefer clear, deterministic logic over prompt-only behavior when adjusting triage rules.

## Testing Guidelines
There is no separate `tests/` suite; validation is workflow-driven.
- Run `make baseline && make evals` for correctness.
- Run `make determinism` for stability/regression checks.
- Treat score regressions and non-deterministic output as blockers before opening a PR.

## Commit & Pull Request Guidelines
History follows Conventional Commit-style prefixes (examples: `chore: ...`, `python(feat): ...`).
- Use concise, imperative commit messages with a type prefix.
- PRs should include: purpose, key logic changes, before/after score (`make score`), and determinism impact.
- If UI/report behavior changes, include a short screenshot or terminal capture.
