# Copyright (c) 2019-2026
# SPDX-License-Identifier: MIT

"""Create a pull request coverage comment and expose the coverage gate result."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

COMPONENT_PREFIX = "custom_components/proxmoxve_custom/"


def load_report(path: str) -> dict:
    """Load a coverage.py JSON report from disk."""
    with Path(path).open(encoding="utf-8") as report_file:
        return json.load(report_file)


def percentage(value: float) -> str:
    """Format a coverage percentage with two decimal places."""
    return f"{value:.2f}"


def main() -> None:
    """Build the PR comment, job summary, and coverage gate output."""
    pull_report = load_report(sys.argv[1])
    main_report = load_report(sys.argv[2])
    pull_total = pull_report["totals"]["percent_covered"]
    main_total = main_report["totals"]["percent_covered"]
    difference = pull_total - main_total
    files = []

    for path, report in sorted(pull_report["files"].items()):
        normalized_path = path.replace("\\", "/")
        if not normalized_path.startswith(
            COMPONENT_PREFIX
        ) or not normalized_path.endswith(".py"):
            continue
        summary = report["summary"]
        files.append(
            f"| `{normalized_path}` | {percentage(summary['percent_covered'])}% "
            f"| {summary['covered_lines']} | {summary['missing_lines']} |"
        )

    diff_text = f"{difference:+.2f}"
    lines = [
        "## Test coverage",
        "",
        "| Branch | Coverage |",
        "| --- | ---: |",
        f"| Pull request | {percentage(pull_total)}% |",
        f"| `main` | {percentage(main_total)}% |",
        f"| Difference | {diff_text}% |",
        "",
        "### `custom_components/proxmoxve_custom` files",
        "",
        "| File | Coverage | Lines covered | Lines missing |",
        "| --- | ---: | ---: | ---: |",
        *files,
    ]
    if not files:
        lines.append("| No Python files found in the coverage report | — | — | — |")
    body = "\n".join(lines) + "\n"
    Path("coverage-comment.md").write_text(body, encoding="utf-8")
    summary_path = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary_path:
        with Path(summary_path).open("a", encoding="utf-8") as summary_file:
            summary_file.write(body)

    output_path = os.environ.get("GITHUB_OUTPUT")
    if output_path:
        with Path(output_path).open("a", encoding="utf-8") as output_file:
            output_file.write(f"pr={percentage(pull_total)}\n")
            output_file.write(f"main={percentage(main_total)}\n")
            output_file.write(
                f"below={'true' if pull_total < main_total else 'false'}\n"
            )


if __name__ == "__main__":
    main()
