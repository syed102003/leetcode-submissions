"""Generate the root README.md dashboard from .leetcode-sync-state.json."""

from __future__ import annotations

import json
import re
from collections import Counter
from pathlib import Path
from typing import Any

STATE_FILE = Path(".leetcode-sync-state.json")
README_FILE = Path("README.md")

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


def problem_sort_key(entry: dict[str, Any]) -> tuple[int, str]:
    raw = str(entry.get("number") or "0")
    return (int(raw) if raw.isdigit() else 999999, str(entry.get("slug") or ""))


def submission_sort_key(sub: dict[str, Any]) -> tuple[int, int]:
    raw_id = str(sub.get("id") or "0")
    numeric_id = int(raw_id) if raw_id.isdigit() else 0
    return (int(sub.get("timestamp") or 0), numeric_id)


_RUNTIME_RE = re.compile(r"^\s*(\d+(?:\.\d+)?)\s*(ms|msec|s|sec|seconds?)\s*$", re.IGNORECASE)
_MEMORY_RE = re.compile(r"^\s*(\d+(?:\.\d+)?)\s*(b|kb|mb|gb)\s*$", re.IGNORECASE)


def parse_metric_ms(raw: Any) -> float | None:
    if raw is None:
        return None
    match = _RUNTIME_RE.match(str(raw))
    if not match:
        return None
    value = float(match.group(1))
    if value < 0:
        return None
    return value if match.group(2).lower().startswith("m") else value * 1000.0


def parse_metric_mb(raw: Any) -> float | None:
    if raw is None:
        return None
    match = _MEMORY_RE.match(str(raw))
    if not match:
        return None
    value = float(match.group(1))
    if value < 0:
        return None
    factors = {"b": 1.0 / (1024.0 * 1024.0), "kb": 1.0 / 1024.0, "mb": 1.0, "gb": 1024.0}
    return value * factors[match.group(2).lower()]


def best_submission_sort_key(sub: dict[str, Any]) -> tuple[int, float, int, float, int, int]:
    rt_ms = parse_metric_ms(sub.get("runtime"))
    mem_mb = parse_metric_mb(sub.get("memory"))
    ts, sub_id = submission_sort_key(sub)
    return (
        0 if rt_ms is not None else 1,
        rt_ms if rt_ms is not None else float("inf"),
        0 if mem_mb is not None else 1,
        mem_mb if mem_mb is not None else float("inf"),
        -ts,
        -sub_id,
    )


def normalize_submissions(raw_value: Any) -> list[dict[str, Any]]:
    """Accept both v1 dict and v2 list submission shapes."""
    if isinstance(raw_value, dict):
        items = [raw_value]
    elif isinstance(raw_value, list):
        items = [item for item in raw_value if isinstance(item, dict)]
    else:
        return []
    by_id: dict[str, dict[str, Any]] = {}
    for item in items:
        sub_id = str(item.get("id") or "").strip()
        if sub_id:
            by_id[sub_id] = item
    return sorted(by_id.values(), key=submission_sort_key, reverse=True)


def load_state(state_path: Path = STATE_FILE) -> dict[str, Any]:
    if not state_path.exists():
        return {"problems": {}, "updated_at": None}
    with state_path.open("r", encoding="utf-8") as handle:
        data = json.load(handle)
    return data if isinstance(data, dict) else {"problems": {}, "updated_at": None}


def render_readme(state: dict[str, Any]) -> str:
    problems_map: dict[str, Any] = state.get("problems") or {}
    entries = sorted(problems_map.values(), key=problem_sort_key)

    total_problems = len(entries)
    total_submissions = 0
    diff_problem_counts: Counter[str] = Counter()
    diff_submission_counts: Counter[str] = Counter()
    lang_problem_counts: Counter[str] = Counter()
    lang_submission_counts: Counter[str] = Counter()
    topic_counts: Counter[str] = Counter()

    for entry in entries:
        difficulty = str(entry.get("difficulty") or "Unknown")
        diff_problem_counts[difficulty] += 1
        for topic in entry.get("topics") or []:
            topic_counts[str(topic)] += 1

        raw_subs_map = entry.get("submissions") or {}
        for lang_key, raw_subs in raw_subs_map.items():
            sub_list = normalize_submissions(raw_subs)
            if not sub_list:
                continue
            lang_str = str(lang_key)
            lang_problem_counts[lang_str] += 1
            lang_submission_counts[lang_str] += len(sub_list)
            diff_submission_counts[difficulty] += len(sub_list)
            total_submissions += len(sub_list)

    updated_at = state.get("updated_at") or "Not synced yet"

    lines = [
        "# LeetCode Solutions — @syed102003",
        "",
        "> Automated archive of **every accepted** [LeetCode](https://leetcode.com) submission, synced via GitHub Actions.",
        "> Companion repository to [`neetcode-submissions`](https://github.com/syed102003/neetcode-submissions).",
        "",
        "---",
        "",
        "## Progress Dashboard",
        "",
        f"- **Unique Problems Solved:** {total_problems}",
        f"- **Total Accepted Submissions Archived:** {total_submissions}",
        f"- **Last Sync Update (UTC):** `{updated_at}`",
        "",
        "> **Latest vs Best:** Each problem maintains both `solution.<ext>` (**Latest**, most recently accepted submission) and `best-solution.<ext>` (**Best**, lowest LeetCode-reported runtime within that language, breaking ties by lowest memory; missing values never count as `0`). Single LeetCode judge measurements fluctuate and do not by themselves prove one approach is algorithmically superior. Every accepted approach remains archived under `submissions/<language>/`.",
        "",
        "### Difficulty Breakdown",
        "",
        "| Difficulty | Unique Problems | Share | Accepted Submissions | Distribution (Problems) |",
        "|---|---:|---:|---:|---|",
    ]

    for diff in DIFFICULTY_ORDER:
        p_cnt = diff_problem_counts.get(diff, 0)
        s_cnt = diff_submission_counts.get(diff, 0)
        lines.append(
            f"| {diff} | {p_cnt} | {pct(p_cnt, total_problems)} | {s_cnt} | `{progress_bar(p_cnt, total_problems)}` |"
        )

    unknown_problems = sum(
        cnt for diff, cnt in diff_problem_counts.items() if diff not in DIFFICULTY_ORDER
    )
    unknown_subs = sum(
        cnt for diff, cnt in diff_submission_counts.items() if diff not in DIFFICULTY_ORDER
    )
    if unknown_problems > 0:
        lines.append(
            f"| Unknown | {unknown_problems} | {pct(unknown_problems, total_problems)} | {unknown_subs} | `{progress_bar(unknown_problems, total_problems)}` |"
        )

    lines.extend(
        [
            "",
            "### Language Breakdown",
            "",
            "| Language | Unique Problems | Accepted Submissions | Submission Share | Distribution |",
            "|---|---:|---:|---:|---|",
        ]
    )

    if lang_submission_counts:
        for lang_key, s_cnt in sorted(
            lang_submission_counts.items(), key=lambda kv: (-kv[1], kv[0])
        ):
            name = LANG_DISPLAY.get(lang_key, lang_key)
            p_cnt = lang_problem_counts.get(lang_key, 0)
            lines.append(
                f"| {name} | {p_cnt} | {s_cnt} | {pct(s_cnt, total_submissions)} | `{progress_bar(s_cnt, total_submissions)}` |"
            )
    else:
        lines.append(
            "| _No submissions synced yet_ | 0 | 0 | 0.0% | `░░░░░░░░░░░░░░░░░░░░` |"
        )

    if topic_counts:
        lines.extend(
            [
                "",
                "### Top Topics",
                "",
                "| Topic | Unique Problems |",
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
            "| # | Problem | Difficulty | Languages | Submissions | Latest Runtime / Memory | Best (same lang) | Last Submitted (UTC) | Latest | Best | History |",
            "|---:|---|---|---|---:|---|---|---|---|---|---|",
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

            raw_subs_map = entry.get("submissions") or {}
            lang_names: list[str] = []
            all_subs: list[dict[str, Any]] = []
            normalized_by_lang: dict[str, list[dict[str, Any]]] = {}
            for lang_key in sorted(raw_subs_map):
                sub_list = normalize_submissions(raw_subs_map[lang_key])
                if not sub_list:
                    continue
                normalized_by_lang[str(lang_key)] = sub_list
                lang_names.append(LANG_DISPLAY.get(lang_key, lang_key))
                all_subs.extend(sub_list)

            history_link = f"[`README`](./problems/{folder}/README.md)"
            if not all_subs:
                lines.append(
                    f"| {num} | [{title}]({lc_url}) | {difficulty} | - | 0 | - | - | - | - | - | {history_link} |"
                )
                continue

            newest = max(all_subs, key=submission_sort_key)
            active_lang = str(newest.get("lang") or "")
            best = min(
                normalized_by_lang.get(active_lang, [newest]),
                key=best_submission_sort_key,
            )

            latest_rt = newest.get("runtime", "N/A")
            latest_mem = newest.get("memory", "N/A")
            best_rt = best.get("runtime", "N/A")
            best_mem = best.get("memory", "N/A")
            submitted = newest.get("submitted_date", "N/A")

            latest_metrics = f"{latest_rt} / {latest_mem}"
            best_metrics = (
                f"{best_rt} / {best_mem} (=)"
                if str(best.get("id")) == str(newest.get("id"))
                else f"{best_rt} / {best_mem}"
            )

            conv_file = newest.get("latest_file") or "solution"
            best_conv_file = (
                f"best-{conv_file}" if conv_file.startswith("solution.") else f"best-solution"
            )
            latest_link = f"[`{conv_file}`](./problems/{folder}/{conv_file})"
            best_link = f"[`{best_conv_file}`](./problems/{folder}/{best_conv_file})"
            langs_cell = ", ".join(lang_names)

            lines.append(
                f"| {num} | [{title}]({lc_url}) | {difficulty} | {langs_cell} | {len(all_subs)} | {latest_metrics} | {best_metrics} | {submitted} | {latest_link} | {best_link} | {history_link} |"
            )
    else:
        lines.append(
            "| - | _Run the **Sync LeetCode Submissions** workflow after adding repository secrets._ | - | - | 0 | - | - | - | - | - | - |"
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
            "    README.md                        # Problem metadata & full submission history",
            "    solution.java                    # Latest accepted solution (convenience copy)",
            "    best-solution.java               # Best-performing accepted solution (same lang)",
            "    submissions/",
            "      java/",
            "        submission-<id>.java         # Every accepted Java approach preserved",
            ".github/",
            "  scripts/",
            "    sync_leetcode.py                 # Stdlib-only sync & migration (ID-deduplicated)",
            "    update_readme.py                 # Stdlib-only README dashboard generator",
            "  workflows/",
            "    sync-leetcode.yml                # SHA-pinned 4x daily IST & manual workflow",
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
            "   - Scheduled runs execute four times daily (11:30 AM, 2:00 PM, 6:00 PM, 11:30 PM IST).",
            "   - Use the `full_backfill` checkbox anytime you need to re-scan full submission history.",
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
