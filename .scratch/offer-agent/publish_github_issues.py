"""Publish the local tickets as GitHub issues with native blocking edges.

Run from the repository root: python .scratch/offer-agent/publish_github_issues.py
"""

from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
ISSUES_DIR = ROOT / ".scratch" / "offer-agent" / "issues"
MAPPING_FILE = ROOT / ".scratch" / "offer-agent" / "GITHUB_ISSUES.md"

LABELS = [
    ("needs-triage", "fbca04", "Maintainer needs to evaluate this issue"),
    ("needs-info", "d4c5f9", "Waiting on reporter for more information"),
    ("ready-for-agent", "0e8a16", "Fully specified, ready for an AFK agent"),
    ("ready-for-human", "1d76db", "Requires human implementation"),
    ("wontfix", "ffffff", "Will not be actioned"),
]

EXPECTED_REPO = "Monsteravom/chuzhi-offer-agent"


def gh(*args: str) -> str:
    result = subprocess.run(
        ["gh", *args],
        cwd=ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    if result.returncode != 0:
        raise SystemExit(f"gh {' '.join(args)} failed:\n{result.stderr}")
    return result.stdout.strip()


def ensure_labels() -> None:
    existing = {item["name"] for item in json.loads(gh("label", "list", "--json", "name", "--limit", "100"))}
    for name, color, description in LABELS:
        if name not in existing:
            gh("label", "create", name, "--color", color, "--description", description)
            print(f"created label {name}")


def parse_ticket(path: Path) -> tuple[str, str, list[str], str]:
    text = path.read_text(encoding="utf-8")
    match = re.match(r"# (\d{2}): (.+)", text.splitlines()[0])
    if not match:
        raise SystemExit(f"cannot parse title in {path.name}")
    number, title = match.group(1), match.group(2).strip()

    what = text.split("**What to build:**", 1)[1].split("**Blocked by:**", 1)[0].strip()
    blocked_line = re.search(r"\*\*Blocked by:\*\* (.+)", text).group(1).strip()
    blocked = (
        []
        if blocked_line.startswith("None")
        else re.findall(r"(?:^|、)(\d{2})（", blocked_line)
    )
    criteria = "\n".join(
        line for line in text.splitlines() if line.startswith("- [ ]")
    )
    body = f"## What to build\n\n{what}\n\n## Acceptance criteria\n\n{criteria}\n"
    return number, title, blocked, body


def main() -> None:
    repo = gh("repo", "view", "--json", "nameWithOwner", "--jq", ".nameWithOwner")
    if repo != EXPECTED_REPO:
        raise SystemExit(
            f"refusing to publish: target repo is {repo}, expected {EXPECTED_REPO}"
        )
    ensure_labels()

    mapping: dict[str, int] = {}
    expected_blockers: dict[str, list[str]] = {}
    rows: list[str] = []
    for path in sorted(ISSUES_DIR.glob("[0-9][0-9]-*.md")):
        number, title, blocked, body = parse_ticket(path)
        expected_blockers[number] = blocked
        missing = [blocker for blocker in blocked if blocker not in mapping]
        if missing:
            raise SystemExit(f"ticket {number} lists blockers not yet published: {missing}")

        args = [
            "issue",
            "create",
            "--title",
            title,
            "--body",
            body,
            "--label",
            "ready-for-agent",
        ]
        if blocked:
            args += ["--blocked-by", ",".join(str(mapping[blocker]) for blocker in blocked)]

        url = gh(*args)
        issue_number = int(url.rstrip("/").split("/")[-1])
        mapping[number] = issue_number
        rows.append(f"| {number} | [#{issue_number}]({url}) | {title} |")
        print(f"{number} -> #{issue_number}  {title}")

    MAPPING_FILE.write_text(
        "# GitHub Issues 映射\n\n"
        f"仓库：[{repo}](https://github.com/{repo})\n\n"
        "| 本地 ticket | GitHub Issue | 标题 |\n| --- | --- | --- |\n"
        + "\n".join(rows)
        + "\n",
        encoding="utf-8",
    )

    print("\nverifying native blocking edges")
    for number, issue_number in mapping.items():
        payload = gh(
            "api",
            f"repos/{repo}/issues/{issue_number}",
            "--jq",
            ".issue_dependencies_summary.blocked_by",
        )
        expected = len(expected_blockers[number])
        status = "ok" if int(payload) == expected else "MISMATCH"
        print(f"#{issue_number}: blocked_by={payload} expected={expected} {status}")


if __name__ == "__main__":
    main()
