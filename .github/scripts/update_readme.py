"""Generate the root README.md dashboard from .leetcode-sync-state.json."""

from __future__ import annotations

import json
from collections import Counter
from pathlib import Path
from typing import Any

STATE_FILE = Path(".leetcode-sync-state.json")
README_FILE = Path("README.md")
PROBLEMS_DIR = Path("problems")

LANG_DISPLAY: dict[str, str] = {
    "bash": "Bash",
    "c": "C",
    "cpp": "C++",
    "csharp": "C#",
    "dart": "Dart",
    "elixir": "Elixir",
    "erlang": "Erlang",
    "golang": "Go",
    "java": "Java",
    "javascript": "JavaScript",
    "kotlin": "Kotlin",
    "mssql": "MS SQL Server",
    "mysql": "MySQL",
    "oraclesql": "Oracle SQL",
    "pandas": "Pandas",
    "php": "PHP",
    "postgresql": "PostgreSQL",
    "python": "Python",
    "python3": "Python 3",
    "pythondata": "Pandas",
    "racket": "Racket",
    "ruby": "Ruby",
    "rust": "Rust",
    "scala": "Scala",
    "swift": "Swift",
    "typescript": "TypeScript",
}

DIFFICULTY_ORDER = ("Easy", "Medium", "Hard")


def progress_bar(count: int, total: int, width: int = 20) -> str:
    if total <= 0:
        return "░" * width
    filled = round((count / total) * width)
    filled = max(0, min(width, filled))
    return ("█" * filled) + ("░" * (width - filled))


def pct(count: int, total: int) -> str:
    if total <= 0:
        return "0.0%"
    return f"{(count / total) * 100:.1f}%"


def sort_key(entry: dict[str, Any]) -> tuple[int, str]:
    raw = str(entry.get("number") or "0")
    return (int(raw) if raw.isdigit() else 999999, str(entry.get("slug") or ""))


def load_state(state_path: Path = STATE_FILE) -> dict[str, Any]:
    if not state_path.exists():
        return {"problems": {}, "updated_at": None}
    with state_path.open("r", encoding="utf-8") as handle:
        data = json.load(handle)
    return data if isinstance(data, dict) else {"problems": {}, "updated_at": None}


def render_readme(state: dict[str, Any]) -> str:
    problems_map: dict[str, Any] = state.get("problems") or {}
    entries = sorted(problems_map.values(), key=sort_key)

    total_problems = len(entries)
    difficulty_counts: Counter[str] = Counter()
    language_counts: Counter[str] = Counter()
    topic_counts: Counter[str] = Counter()
    total_solutions = 0

    for entry in entries:
        difficulty = str(entry.get("difficulty") or "Unknown")
        difficulty_counts[difficulty] += 1
        for topic in entry.get("topics") or []:
            topic_counts[str(topic)] += 1
        subs = entry.get("submissions") or {}
        for lang_key in subs:
            language_counts[str(lang_key)] += 1
            total_solutions += 1

    updated_at = state.get("updated_at") or "Not synced yet"

    lines = [
        "# LeetCode Solutions — @syed102003",
        "",
        "> Automated repository for accepted [LeetCode](https://leetcode.com) submissions synced via GitHub Actions.",
        "> Companion repository to [`neetcode-submissions`](https://github.com/syed102003/neetcode-submissions).",
        "",
        "---",
        "",
        "## Progress Dashboard",
        "",
        f"- **Unique Problems Solved:** {total_problems}",
        f"- **Total Synced Solutions (across languages):** {total_solutions}",
        f"- **Last Sync Update (UTC):** `{updated_at}`",
        "",
        "### Difficulty Breakdown",
        "",
        "| Difficulty | Solved | Share | Distribution |",
        "|---|---:|---:|---|",
    ]

    for diff in DIFFICULTY_ORDER:
        cnt = difficulty_counts.get(diff, 0)
        lines.append(f"| {diff} | {cnt} | {pct(cnt, total_problems)} | `{progress_bar(cnt, total_problems)}` |")

    unknown_cnt = sum(
        cnt for diff, cnt in difficulty_counts.items() if diff not in DIFFICULTY_ORDER
    )
    if unknown_cnt > 0:
        lines.append(
            f"| Unknown | {unknown_cnt} | {pct(unknown_cnt, total_problems)} | `{progress_bar(unknown_cnt, total_problems)}` |"
        )

    lines.extend(
        [
            "",
            "### Language Breakdown",
            "",
            "| Language | Solutions | Share | Distribution |",
            "|---|---:|---:|---|",
        ]
    )

    if language_counts:
        for lang_key, cnt in sorted(language_counts.items(), key=lambda kv: (-kv[1], kv[0])):
            name = LANG_DISPLAY.get(lang_key, lang_key)
            lines.append(f"| {name} | {cnt} | {pct(cnt, total_solutions)} | `{progress_bar(cnt, total_solutions)}` |")
    else:
        lines.append("| _No submissions synced yet_ | 0 | 0.0% | `░░░░░░░░░░░░░░░░░░░░` |")

    if topic_counts:
        lines.extend(
            [
                "",
                "### Top Topics",
                "",
                "| Topic | Problems |",
                "|---|---:|",
            ]
        )
        for topic, cnt in sorted(topic_counts.items(), key=lambda kv: (-kv[1], kv[0]))[:15]:
            lines.append(f"| {topic} | {cnt} |")

    lines.extend(
        [
            "",
            "---",
            "",
            "## Problem Index",
            "",
            "| # | Problem | Difficulty | Language | Runtime | Memory | Submitted (UTC) | Solution |",
            "|---:|---|---|---|---|---|---|---|",
        ]
    )

    if entries:
        for entry in entries:
            num = entry.get("number", "?")
            title = entry.get("title", entry.get("slug", "Unknown"))
            slug = entry.get("slug", "")
            difficulty = entry.get("difficulty", "Unknown")
            folder = entry.get("folder", f"{entry.get('padded_number', '0000')}-{slug}")
            lc_url = f"https://leetcode.com/problems/{slug}/"
            subs = entry.get("submissions") or {}

            if not subs:
                lines.append(
                    f"| {num} | [{title}]({lc_url}) | {difficulty} | - | - | - | - | [`README`](./problems/{folder}/README.md) |"
                )
                continue

            for lang_key in sorted(subs):
                sub = subs[lang_key]
                lang_name = LANG_DISPLAY.get(lang_key, lang_key)
                filename = sub.get("file", "solution")
                runtime = sub.get("runtime", "N/A")
                runtime_pct = sub.get("runtime_percentile", "N/A")
                memory = sub.get("memory", "N/A")
                memory_pct = sub.get("memory_percentile", "N/A")
                submitted = sub.get("submitted_date", "N/A")

                rt_cell = f"{runtime} ({runtime_pct})" if runtime_pct != "N/A" else runtime
                mem_cell = f"{memory} ({memory_pct})" if memory_pct != "N/A" else memory
                sol_link = f"[`{filename}`](./problems/{folder}/{filename})"
                lines.append(
                    f"| {num} | [{title}]({lc_url}) | {difficulty} | {lang_name} | {rt_cell} | {mem_cell} | {submitted} | {sol_link} |"
                )
    else:
        lines.append(
            "| - | _Run the **Sync LeetCode Submissions** workflow after adding repository secrets._ | - | - | - | - | - | - |"
        )

    lines.extend(
        [
            "",
            "---",
            "",
            "## Repository Structure",
            "",
            "```text",
            "problems/",
            "  0001-two-sum/",
            "    README.md         # Problem metadata, difficulty, topics, and submission stats",
            "    solution.java     # Latest accepted solution per language (deduplicated)",
            ".github/",
            "  scripts/",
            "    sync_leetcode.py  # Stdlib-only LeetCode GraphQL sync (no third-party HTTP deps)",
            "    update_readme.py  # Stdlib-only README dashboard generator",
            "  workflows/",
            "    sync-leetcode.yml # SHA-pinned scheduled & manual GitHub Actions workflow",
            ".leetcode-sync-state.json",
            "README.md",
            "```",
            "",
            "## Setup & Secrets",
            "",
            "1. Open **Settings → Secrets and variables → Actions → New repository secret**.",
            "2. Add these two secrets (never commit cookies or tokens to source control):",
            "   - `LEETCODE_SESSION`",
            "   - `LEETCODE_CSRF_TOKEN`",
            "3. Go to **Actions → Sync LeetCode Submissions → Run workflow**.",
            "   - First run performs a full historical import of accepted submissions.",
            "   - Subsequent daily scheduled runs sync incrementally.",
            "   - Use the `full_backfill` checkbox anytime you need to re-scan full history.",
            "",
            "### Security Notes",
            "",
            "- All third-party GitHub Actions are pinned to immutable commit SHAs.",
            "- Workflow permissions are scoped to `contents: write` only.",
            "- Sync scripts use Python's standard library only and block cross-origin redirects.",
            "- Session cookies are read only from environment variables and never logged.",
            "",
        ]
    )

    return "\n".join(lines)


def main() -> int:
    state = load_state()
    README_FILE.write_text(render_readme(state), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
