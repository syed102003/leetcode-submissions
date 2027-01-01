"""Zero-dependency LeetCode accepted-submission synchronizer.

Uses only the Python standard library so there are no third-party HTTP or
redirect-handling vulnerabilities. Security properties:
- Reads LEETCODE_SESSION and LEETCODE_CSRF_TOKEN strictly from env vars.
- Never prints or embeds cookie/token values in logs, files, or exceptions.
- Enforces HTTPS-only requests to leetcode.com and blocks cross-origin redirects.
- Sanitizes problem slugs and validates numeric submission IDs against traversal.
- Preserves EVERY Accepted submission under submissions/<lang>/submission-<id>.<ext>,
  while keeping solution.<ext> (latest) and best-solution.<ext> (best-performing
  per language by lowest reported runtime, then memory).
- Deduplicates strictly by submission ID, with a safe timestamp overlap window.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

LEETCODE_ORIGIN = "https://leetcode.com"
GRAPHQL_URL = f"{LEETCODE_ORIGIN}/graphql/"
PROBLEMS_DIR = Path("problems")
STATE_FILE = Path(".leetcode-sync-state.json")
STATE_VERSION = 2
OVERLAP_WINDOW_SECONDS = 300  # 5-minute overlap to guard same-second/delayed indexing

LANG_TO_EXTENSION: dict[str, str] = {
    "bash": "sh",
    "c": "c",
    "cpp": "cpp",
    "csharp": "cs",
    "dart": "dart",
    "elixir": "ex",
    "erlang": "erl",
    "golang": "go",
    "java": "java",
    "javascript": "js",
    "kotlin": "kt",
    "mssql": "sql",
    "mysql": "sql",
    "oraclesql": "sql",
    "pandas": "py",
    "php": "php",
    "postgresql": "sql",
    "python": "py",
    "python3": "py",
    "pythondata": "py",
    "racket": "rkt",
    "ruby": "rb",
    "rust": "rs",
    "scala": "scala",
    "swift": "swift",
    "typescript": "ts",
}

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

SUBMISSION_LIST_QUERY = """
query submissionList($offset: Int!, $limit: Int!) {
  submissionList(offset: $offset, limit: $limit) {
    hasNext
    submissions {
      id
      lang
      timestamp
      statusDisplay
      runtime
      memory
      title
      titleSlug
    }
  }
}
"""

SUBMISSION_DETAILS_QUERY = """
query submissionDetails($submissionId: Int!) {
  submissionDetails(submissionId: $submissionId) {
    runtimeDisplay
    runtimePercentile
    memoryDisplay
    memoryPercentile
    timestamp
    code
    question {
      questionId
      questionFrontendId
      title
      titleSlug
      difficulty
      topicTags {
        name
        slug
      }
    }
  }
}
"""


class SameOriginHTTPSRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Block redirects that downgrade HTTPS or leave leetcode.com."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        parsed = urllib.parse.urlparse(newurl)
        if parsed.scheme != "https" or parsed.netloc != "leetcode.com":
            raise urllib.error.HTTPError(
                GRAPHQL_URL,
                code,
                "Blocked unexpected redirect away from https://leetcode.com",
                headers,
                fp,
            )
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def log(message: str) -> None:
    ts = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
    print(f"[{ts}] {message}", flush=True)


def sanitize_slug(slug: str) -> str:
    cleaned = re.sub(r"[^a-z0-9-]+", "-", slug.lower()).strip("-")
    if not cleaned:
        raise ValueError("Invalid empty problem slug")
    return cleaned


def sanitize_submission_id(raw_id: Any) -> str:
    text = str(raw_id or "").strip()
    if not text.isdigit():
        raise ValueError(f"Invalid submission ID: {text!r}")
    return text


def pad_problem_number(raw_number: str | int | None) -> str:
    text = str(raw_number or "0").strip()
    if text.isdigit():
        return text.zfill(4)
    cleaned = re.sub(r"[^A-Za-z0-9]+", "", text)
    return cleaned or "0000"


def format_percentile(value: Any) -> str:
    if isinstance(value, (int, float)):
        return f"{value:.2f}%"
    return "N/A"


def format_timestamp(epoch_seconds: int) -> str:
    return datetime.fromtimestamp(epoch_seconds, tz=timezone.utc).strftime("%Y-%m-%d")


_RUNTIME_RE = re.compile(r"^\s*(\d+(?:\.\d+)?)\s*(ms|msec|s|sec|seconds?)\s*$", re.IGNORECASE)
_MEMORY_RE = re.compile(r"^\s*(\d+(?:\.\d+)?)\s*(b|kb|mb|gb)\s*$", re.IGNORECASE)


def parse_metric_ms(raw: Any) -> float | None:
    """Parse a LeetCode runtime string into milliseconds. Missing/invalid -> None."""
    if raw is None:
        return None
    match = _RUNTIME_RE.match(str(raw))
    if not match:
        return None
    value = float(match.group(1))
    unit = match.group(2).lower()
    if value < 0:
        return None
    if unit.startswith("m"):
        return value
    return value * 1000.0


def parse_metric_mb(raw: Any) -> float | None:
    """Parse a LeetCode memory string into megabytes. Missing/invalid -> None."""
    if raw is None:
        return None
    match = _MEMORY_RE.match(str(raw))
    if not match:
        return None
    value = float(match.group(1))
    unit = match.group(2).lower()
    if value < 0:
        return None
    factors = {
        "b": 1.0 / (1024.0 * 1024.0),
        "kb": 1.0 / 1024.0,
        "mb": 1.0,
        "gb": 1024.0,
    }
    return value * factors[unit]


def submission_sort_key(sub: dict[str, Any]) -> tuple[int, int]:
    raw_id = str(sub.get("id") or "0")
    numeric_id = int(raw_id) if raw_id.isdigit() else 0
    return (int(sub.get("timestamp") or 0), numeric_id)


def best_submission_sort_key(sub: dict[str, Any]) -> tuple[int, float, int, float, int, int]:
    """Ranking key for selecting the best submission WITHIN a single language.

    Lower runtime wins; equal runtime breaks ties by lower memory. Missing
    metrics always rank behind present metrics (never treated as 0). Remaining
    ties favor the newer submission, then higher numeric submission ID.
    """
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


def select_best_submission(sub_list: list[dict[str, Any]]) -> dict[str, Any] | None:
    """Select the best-performing submission from a single-language list."""
    if not sub_list:
        return None
    return min(sub_list, key=best_submission_sort_key)


def normalize_lang_submissions(raw_value: Any) -> list[dict[str, Any]]:
    """Convert v1 dict or v2 list into a deduplicated newest-first list."""
    if isinstance(raw_value, dict):
        items = [dict(raw_value)]
    elif isinstance(raw_value, list):
        items = [dict(item) for item in raw_value if isinstance(item, dict)]
    else:
        return []

    by_id: dict[str, dict[str, Any]] = {}
    for item in items:
        sub_id = str(item.get("id") or "").strip()
        if not sub_id:
            continue
        by_id[sub_id] = item
    return sorted(by_id.values(), key=submission_sort_key, reverse=True)


def archive_relpath(lang: str, sub_id: str) -> str:
    ext = LANG_TO_EXTENSION[lang]
    return f"submissions/{lang}/submission-{sub_id}.{ext}"


def latest_filename(lang: str) -> str:
    return f"solution.{LANG_TO_EXTENSION[lang]}"


def best_filename(lang: str) -> str:
    return f"best-solution.{LANG_TO_EXTENSION[lang]}"


def collect_archived_submission_ids(
    state: dict[str, Any],
    problems_dir: Path = PROBLEMS_DIR,
) -> set[str]:
    """Return submission IDs recorded in state whose archive file exists on disk."""
    known: set[str] = set()
    for folder_name, entry in (state.get("problems") or {}).items():
        if not isinstance(entry, dict):
            continue
        folder = problems_dir / str(entry.get("folder") or folder_name)
        subs_map = entry.get("submissions") or {}
        for lang_key, raw_subs in subs_map.items():
            for sub in normalize_lang_submissions(raw_subs):
                sub_id = str(sub.get("id") or "").strip()
                if not sub_id or not sub_id.isdigit():
                    continue
                rel = sub.get("file") or (
                    archive_relpath(lang_key, sub_id)
                    if lang_key in LANG_TO_EXTENSION
                    else ""
                )
                if rel and (folder / rel).is_file():
                    known.add(sub_id)
    return known


def find_latest_submission_for_ext(
    submissions_map: dict[str, list[dict[str, Any]]],
    ext: str,
) -> dict[str, Any] | None:
    """Return the newest submission across all languages sharing a file extension."""
    candidates: list[dict[str, Any]] = []
    for lang_key, sub_list in submissions_map.items():
        if LANG_TO_EXTENSION.get(lang_key) != ext:
            continue
        candidates.extend(sub_list)
    if not candidates:
        return None
    return max(candidates, key=submission_sort_key)


def select_best_submission_for_ext(
    submissions_map: dict[str, list[dict[str, Any]]],
    ext: str,
) -> dict[str, Any] | None:
    """Select best submission for a shared file extension without cross-language ranking.

    If multiple language keys share an extension (e.g. python and python3),
    select the language with the most recent accepted submission and return
    that language's own best-performing submission.
    """
    latest_for_ext = find_latest_submission_for_ext(submissions_map, ext)
    if latest_for_ext is None:
        return None
    active_lang = str(latest_for_ext.get("lang") or "").lower()
    lang_subs = submissions_map.get(active_lang) or []
    return select_best_submission(lang_subs)


def sync_convenience_files(folder: Path, entry: dict[str, Any]) -> bool:
    """Update latest_by_language, best_by_language, solution.<ext>, and best-solution.<ext>.

    Copies strictly from archived files under submissions/<lang>/ so no archived
    approach is ever modified or deleted. Returns True if any file or pointer changed.
    """
    raw_subs_map = entry.get("submissions") or {}
    subs_map: dict[str, list[dict[str, Any]]] = {
        str(lang_key).lower(): normalize_lang_submissions(raw_val)
        for lang_key, raw_val in raw_subs_map.items()
    }
    subs_map = {k: v for k, v in subs_map.items() if v}

    new_latest_map: dict[str, str] = {}
    new_best_map: dict[str, str] = {}
    exts: set[str] = set()

    for lang_key in sorted(subs_map):
        sub_list = subs_map[lang_key]
        new_latest_map[lang_key] = str(sub_list[0]["id"])
        best_sub = select_best_submission(sub_list)
        if best_sub is not None:
            new_best_map[lang_key] = str(best_sub["id"])
        if lang_key in LANG_TO_EXTENSION:
            exts.add(LANG_TO_EXTENSION[lang_key])

    changed = (
        entry.get("latest_by_language") != new_latest_map
        or entry.get("best_by_language") != new_best_map
    )
    entry["latest_by_language"] = new_latest_map
    entry["best_by_language"] = new_best_map

    if not folder.is_dir():
        return changed

    for ext in sorted(exts):
        latest_sub = find_latest_submission_for_ext(subs_map, ext)
        if latest_sub is not None:
            src = folder / str(latest_sub.get("file") or "")
            dst = folder / f"solution.{ext}"
            if src.is_file() and (not dst.is_file() or dst.read_bytes() != src.read_bytes()):
                shutil.copyfile(src, dst)
                changed = True

        best_sub = select_best_submission_for_ext(subs_map, ext)
        if best_sub is not None:
            src = folder / str(best_sub.get("file") or "")
            dst = folder / f"best-solution.{ext}"
            if src.is_file() and (not dst.is_file() or dst.read_bytes() != src.read_bytes()):
                shutil.copyfile(src, dst)
                changed = True

    return changed


def load_state(path: Path = STATE_FILE) -> dict[str, Any]:
    if not path.exists():
        return {"version": STATE_VERSION, "last_synced_timestamp": 0, "problems": {}}
    with path.open("r", encoding="utf-8") as handle:
        data = json.load(handle)
    if not isinstance(data, dict):
        return {"version": STATE_VERSION, "last_synced_timestamp": 0, "problems": {}}
    data.setdefault("version", 1)
    data.setdefault("last_synced_timestamp", 0)
    data.setdefault("problems", {})
    return data


def save_state(state: dict[str, Any], path: Path = STATE_FILE) -> None:
    state["version"] = STATE_VERSION
    state["updated_at"] = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    with path.open("w", encoding="utf-8") as handle:
        json.dump(state, handle, indent=2, sort_keys=True)
        handle.write("\n")


def write_problem_readme(folder: Path, entry: dict[str, Any]) -> None:
    number = entry["number"]
    title = entry["title"]
    slug = entry["slug"]
    difficulty = entry.get("difficulty", "Unknown")
    topics = entry.get("topics") or []
    url = f"https://leetcode.com/problems/{slug}/"

    raw_subs_map = entry.get("submissions") or {}
    subs_map: dict[str, list[dict[str, Any]]] = {
        lang_key: normalize_lang_submissions(raw_val)
        for lang_key, raw_val in raw_subs_map.items()
    }
    subs_map = {k: v for k, v in subs_map.items() if v}
    total_count = sum(len(v) for v in subs_map.values())

    # Identify convenience latest and best files per extension.
    latest_links: list[str] = []
    best_links: list[str] = []
    seen_exts: set[str] = set()
    for lang_key in sorted(subs_map):
        if lang_key not in LANG_TO_EXTENSION:
            continue
        ext = LANG_TO_EXTENSION[lang_key]
        if ext in seen_exts:
            continue
        seen_exts.add(ext)
        latest_links.append(f"[`solution.{ext}`](./solution.{ext})")
        best_links.append(f"[`best-solution.{ext}`](./best-solution.{ext})")

    lines = [
        f"# {number}. {title}",
        "",
        f"- **LeetCode:** [{url}]({url})",
        f"- **Difficulty:** {difficulty}",
        f"- **Total Accepted Submissions:** {total_count}",
    ]
    if topics:
        lines.append(f"- **Topics:** {', '.join(topics)}")
    if latest_links:
        lines.append(f"- **Latest Solution:** {', '.join(latest_links)}")
    if best_links:
        lines.append(f"- **Best Recorded Solution:** {', '.join(best_links)}")

    lines.extend(
        [
            "",
            "## Accepted Submissions",
            "",
            "> **Note:** **Latest** is the most recently accepted submission. **Best** is selected within each language by lowest LeetCode-reported runtime, breaking ties by lowest memory (missing values never count as `0`). Single-run judge timings fluctuate and do not by themselves prove algorithmic superiority.",
            "",
        ]
    )

    if not subs_map:
        lines.append("_No accepted submissions archived yet._")
        lines.append("")
        (folder / "README.md").write_text("\n".join(lines), encoding="utf-8")
        return

    for lang_key in sorted(subs_map):
        lang_name = LANG_DISPLAY.get(lang_key, lang_key)
        sub_list = subs_map[lang_key]
        latest_id = str(sub_list[0].get("id") or "")
        best_sub = select_best_submission(sub_list)
        best_id = str(best_sub.get("id") or "") if best_sub is not None else ""

        lines.extend(
            [
                f"### {lang_name} ({len(sub_list)})",
                "",
                "| Status | Submission ID | File | Runtime | Memory | Submitted (UTC) |",
                "|---|---|---|---|---|---|",
            ]
        )
        for sub in sub_list:
            sub_id = str(sub.get("id") or "N/A")
            is_latest = sub_id == latest_id
            is_best = sub_id == best_id
            if is_latest and is_best:
                status = "**Latest, Best**"
            elif is_latest:
                status = "**Latest**"
            elif is_best:
                status = "**Best**"
            else:
                status = "Archived"
            file_rel = sub.get("file", "")
            file_label = Path(file_rel).name if file_rel else "solution"
            file_cell = f"[`{file_label}`](./{file_rel})" if file_rel else "-"
            runtime = sub.get("runtime", "N/A")
            runtime_pct = sub.get("runtime_percentile", "N/A")
            memory = sub.get("memory", "N/A")
            memory_pct = sub.get("memory_percentile", "N/A")
            submitted = sub.get("submitted_date", "N/A")

            rt_cell = f"{runtime} ({runtime_pct})" if runtime_pct != "N/A" else runtime
            mem_cell = f"{memory} ({memory_pct})" if memory_pct != "N/A" else memory
            lines.append(
                f"| {status} | `{sub_id}` | {file_cell} | {rt_cell} | {mem_cell} | {submitted} |"
            )
        lines.append("")

    (folder / "README.md").write_text("\n".join(lines), encoding="utf-8")


def migrate_state_and_archive(
    state: dict[str, Any],
    problems_dir: Path = PROBLEMS_DIR,
) -> bool:
    """Migrate v1 single-submission state and files to v2 archive layout.

    Copies existing problems/<folder>/solution.<ext> files into
    problems/<folder>/submissions/<lang>/submission-<id>.<ext> without
    deleting convenience solution.<ext> files or losing metadata.
    Idempotent: returns False if already migrated and all archives exist.
    """
    changed = int(state.get("version") or 1) != STATE_VERSION
    problems_map = state.setdefault("problems", {})

    for folder_name, entry in sorted(problems_map.items()):
        if not isinstance(entry, dict):
            continue
        folder = problems_dir / str(entry.get("folder") or folder_name)
        raw_subs_map = entry.get("submissions") or {}
        new_subs_map: dict[str, list[dict[str, Any]]] = {}
        entry_changed = False

        for lang_key, raw_value in raw_subs_map.items():
            if not isinstance(raw_value, list):
                changed = True
                entry_changed = True
            norm_lang = str(lang_key).lower()
            sub_list = normalize_lang_submissions(raw_value)
            if norm_lang not in LANG_TO_EXTENSION:
                new_subs_map[norm_lang] = sub_list
                continue

            conv_name = latest_filename(norm_lang)
            conv_path = folder / conv_name
            migrated_list: list[dict[str, Any]] = []

            for sub in sub_list:
                sub_id = sanitize_submission_id(sub.get("id"))
                rel_archive = archive_relpath(norm_lang, sub_id)
                archive_path = folder / rel_archive

                if not archive_path.is_file() and conv_path.is_file():
                    archive_path.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copyfile(conv_path, archive_path)
                    changed = True
                    entry_changed = True

                updated_sub = dict(sub)
                updated_sub["id"] = sub_id
                updated_sub["lang"] = norm_lang
                if updated_sub.get("file") != rel_archive:
                    updated_sub["file"] = rel_archive
                    changed = True
                    entry_changed = True
                if updated_sub.get("latest_file") != conv_name:
                    updated_sub["latest_file"] = conv_name
                    changed = True
                    entry_changed = True
                migrated_list.append(updated_sub)

            migrated_list.sort(key=submission_sort_key, reverse=True)
            new_subs_map[norm_lang] = migrated_list

        entry["submissions"] = new_subs_map
        conv_changed = sync_convenience_files(folder, entry)
        if conv_changed:
            changed = True
            entry_changed = True
        if entry_changed or not (folder / "README.md").is_file():
            if folder.is_dir():
                write_problem_readme(folder, entry)

    state["version"] = STATE_VERSION
    return changed


def refresh_best_and_latest(
    state: dict[str, Any],
    problems_dir: Path = PROBLEMS_DIR,
) -> bool:
    """Recompute latest/best pointers, convenience files, and per-problem READMEs."""
    changed = False
    for folder_name, entry in sorted((state.get("problems") or {}).items()):
        if not isinstance(entry, dict):
            continue
        folder = problems_dir / str(entry.get("folder") or folder_name)
        entry_changed = sync_convenience_files(folder, entry)
        if entry_changed:
            changed = True
        if folder.is_dir():
            old_readme = (
                (folder / "README.md").read_text(encoding="utf-8")
                if (folder / "README.md").is_file()
                else None
            )
            write_problem_readme(folder, entry)
            new_readme = (folder / "README.md").read_text(encoding="utf-8")
            if new_readme != old_readme:
                changed = True
    return changed


class LeetCodeClient:
    def __init__(self, session_cookie: str, csrf_token: str) -> None:
        self._headers = {
            "Content-Type": "application/json",
            "Origin": LEETCODE_ORIGIN,
            "Referer": LEETCODE_ORIGIN,
            "User-Agent": "leetcode-submissions-sync/2.0",
            "X-CSRFToken": csrf_token,
            "Cookie": f"csrftoken={csrf_token}; LEETCODE_SESSION={session_cookie};",
        }
        self._opener = urllib.request.build_opener(SameOriginHTTPSRedirectHandler)

    def graphql(
        self,
        query: str,
        variables: dict[str, Any],
        max_retries: int = 5,
    ) -> dict[str, Any]:
        payload = json.dumps({"query": query, "variables": variables}).encode("utf-8")
        last_error = "Unknown error"

        for attempt in range(max_retries + 1):
            request = urllib.request.Request(
                GRAPHQL_URL,
                data=payload,
                headers=self._headers,
                method="POST",
            )
            try:
                with self._opener.open(request, timeout=30) as response:
                    body = response.read().decode("utf-8")
                parsed = json.loads(body)
                if "errors" in parsed and parsed["errors"]:
                    err_msgs = "; ".join(
                        str(e.get("message", "GraphQL error"))
                        for e in parsed["errors"]
                        if isinstance(e, dict)
                    )
                    if "not authenticated" in err_msgs.lower() or "forbidden" in err_msgs.lower():
                        raise PermissionError(
                            "LeetCode authentication failed. Refresh LEETCODE_SESSION and "
                            "LEETCODE_CSRF_TOKEN in repository Actions secrets."
                        )
                    raise RuntimeError(f"LeetCode GraphQL error: {err_msgs}")
                return parsed.get("data") or {}
            except urllib.error.HTTPError as exc:
                status = exc.code
                if status in (401, 403):
                    raise PermissionError(
                        f"LeetCode returned HTTP {status}. Verify or refresh LEETCODE_SESSION "
                        "and LEETCODE_CSRF_TOKEN in repository Actions secrets."
                    ) from None
                if status == 429 or status >= 500:
                    last_error = f"HTTP {status}"
                    if attempt < max_retries:
                        wait_s = min(60, 2 ** (attempt + 1))
                        log(f"Transient {last_error} from LeetCode; retrying in {wait_s}s...")
                        time.sleep(wait_s)
                        continue
                raise RuntimeError(f"LeetCode request failed with HTTP {status}.") from None
            except urllib.error.URLError:
                last_error = "Network/TLS error"
                if attempt < max_retries:
                    wait_s = min(60, 2 ** (attempt + 1))
                    log(f"Transient network error reaching LeetCode; retrying in {wait_s}s...")
                    time.sleep(wait_s)
                    continue
                raise RuntimeError("Failed to reach LeetCode after retries.") from None

        raise RuntimeError(f"LeetCode request failed after retries ({last_error}).")


def fetch_new_accepted_submissions(
    client: LeetCodeClient,
    since_timestamp: int,
    known_submission_ids: set[str] | None = None,
    overlap_seconds: int = OVERLAP_WINDOW_SECONDS,
    page_size: int = 20,
    delay_seconds: float = 1.0,
) -> list[dict[str, Any]]:
    """Fetch ALL accepted submissions not yet archived.

    - Deduplicates strictly by submission ID (never by problem/language).
    - Uses an overlapping window before since_timestamp and stops only on rows
      strictly older than the cutoff so same-timestamp submissions are never missed.
    - Returns candidates sorted oldest-first by (timestamp, submission_id).
    """
    offset = 0
    seen_ids: set[str] = set(known_submission_ids or ())
    candidates: list[dict[str, Any]] = []
    cutoff_ts = max(0, since_timestamp - overlap_seconds) if since_timestamp > 0 else 0
    reached_before_cutoff = False

    while True:
        log(f"Fetching submission list (offset={offset})...")
        data = client.graphql(
            SUBMISSION_LIST_QUERY,
            {"offset": offset, "limit": page_size},
            max_retries=0 if offset == 0 else 5,
        )
        sub_list = data.get("submissionList")
        if not sub_list:
            raise PermissionError(
                "LeetCode returned empty submissionList. Your LEETCODE_SESSION cookie "
                "may be expired or invalid."
            )

        rows = sub_list.get("submissions") or []
        for row in rows:
            ts = int(row.get("timestamp") or 0)
            if cutoff_ts > 0 and ts < cutoff_ts:
                reached_before_cutoff = True
                continue
            if row.get("statusDisplay") != "Accepted":
                continue

            raw_id = str(row.get("id") or "").strip()
            if not raw_id.isdigit():
                log(f"Skipping submission with invalid ID ({raw_id!r}).")
                continue
            if raw_id in seen_ids:
                continue

            lang = str(row.get("lang") or "").lower()
            slug = str(row.get("titleSlug") or "")
            if not slug or lang not in LANG_TO_EXTENSION:
                log(f"Skipping unsupported submission (slug={slug or 'unknown'}, lang={lang or 'unknown'}, id={raw_id}).")
                continue

            seen_ids.add(raw_id)
            candidates.append(row)

        if reached_before_cutoff or not sub_list.get("hasNext") or not rows:
            break

        offset += page_size
        time.sleep(delay_seconds)

    candidates.sort(key=submission_sort_key)
    return candidates


def apply_submission(
    state: dict[str, Any],
    summary: dict[str, Any],
    details: dict[str, Any],
    problems_dir: Path = PROBLEMS_DIR,
) -> bool:
    code = details.get("code")
    question = details.get("question") or {}
    if not code or not question:
        log(f"Skipping submission #{summary.get('id')} due to missing code or metadata (possibly locked).")
        return False

    sub_id = sanitize_submission_id(summary.get("id"))
    raw_slug = str(question.get("titleSlug") or summary.get("titleSlug") or "")
    slug = sanitize_slug(raw_slug)
    raw_number = question.get("questionFrontendId") or question.get("questionId")
    padded_num = pad_problem_number(raw_number)
    folder_name = f"{padded_num}-{slug}"

    lang = str(summary.get("lang") or "").lower()
    if lang not in LANG_TO_EXTENSION:
        return False

    ext = LANG_TO_EXTENSION[lang]
    conv_name = latest_filename(lang)
    rel_archive = archive_relpath(lang, sub_id)

    sub_ts = int(details.get("timestamp") or summary.get("timestamp") or 0)
    submitted_date = format_timestamp(sub_ts) if sub_ts > 0 else "N/A"

    problems_map = state.setdefault("problems", {})
    existing_entry = problems_map.get(folder_name, {})
    raw_existing_subs = existing_entry.get("submissions") or {}
    subs_map: dict[str, list[dict[str, Any]]] = {
        k: normalize_lang_submissions(v) for k, v in raw_existing_subs.items()
    }
    lang_subs = subs_map.get(lang, [])

    problem_folder = problems_dir / folder_name
    archive_path = problem_folder / rel_archive
    conv_path = problem_folder / conv_name

    # Idempotency check: skip if this submission ID is already archived on disk.
    already_recorded = any(str(s.get("id")) == sub_id for s in lang_subs)
    if already_recorded and archive_path.is_file():
        return False

    formatted_code = f"{code.rstrip()}\n"
    archive_path.parent.mkdir(parents=True, exist_ok=True)
    archive_path.write_text(formatted_code, encoding="utf-8")

    topic_tags = [
        str(tag.get("name"))
        for tag in (question.get("topicTags") or [])
        if isinstance(tag, dict) and tag.get("name")
    ]

    new_record = {
        "id": sub_id,
        "lang": lang,
        "file": rel_archive,
        "latest_file": conv_name,
        "runtime": str(details.get("runtimeDisplay") or summary.get("runtime") or "N/A"),
        "runtime_percentile": format_percentile(details.get("runtimePercentile")),
        "memory": str(details.get("memoryDisplay") or summary.get("memory") or "N/A"),
        "memory_percentile": format_percentile(details.get("memoryPercentile")),
        "timestamp": sub_ts,
        "submitted_date": submitted_date,
    }

    updated_lang_subs = [s for s in lang_subs if str(s.get("id")) != sub_id]
    updated_lang_subs.append(new_record)
    updated_lang_subs.sort(key=submission_sort_key, reverse=True)
    subs_map[lang] = updated_lang_subs

    entry = {
        "number": str(raw_number or "0"),
        "padded_number": padded_num,
        "title": str(question.get("title") or summary.get("title") or slug),
        "slug": slug,
        "difficulty": str(question.get("difficulty") or "Unknown"),
        "topics": topic_tags,
        "folder": folder_name,
        "submissions": subs_map,
    }

    sync_convenience_files(problem_folder, entry)
    problems_map[folder_name] = entry
    write_problem_readme(problem_folder, entry)
    if sub_ts > int(state.get("last_synced_timestamp") or 0):
        state["last_synced_timestamp"] = sub_ts
    return True


def main() -> int:
    session_cookie = os.environ.get("LEETCODE_SESSION", "").strip()
    csrf_token = os.environ.get("LEETCODE_CSRF_TOKEN", "").strip()
    full_backfill = os.environ.get("FULL_BACKFILL", "false").strip().lower() == "true"

    if not session_cookie or not csrf_token:
        log("ERROR: LEETCODE_SESSION and LEETCODE_CSRF_TOKEN environment variables are required.")
        return 1

    state = load_state()
    migrated = migrate_state_and_archive(state, PROBLEMS_DIR)
    refreshed = refresh_best_and_latest(state, PROBLEMS_DIR)
    if migrated:
        log("Migrated existing state and solution files to v2 per-submission archive layout.")
        save_state(state)
    elif refreshed:
        log("Refreshed best/latest convenience files and per-problem READMEs.")
        save_state(state)

    since_ts = 0 if full_backfill else int(state.get("last_synced_timestamp") or 0)
    known_ids = collect_archived_submission_ids(state, PROBLEMS_DIR)
    log(
        f"Starting full historical backfill ({len(known_ids)} submission(s) already archived)..."
        if since_ts == 0
        else (
            f"Starting incremental sync (last_ts={since_ts}, overlap={OVERLAP_WINDOW_SECONDS}s, "
            f"{len(known_ids)} submission(s) already archived)."
        )
    )

    client = LeetCodeClient(session_cookie, csrf_token)
    candidates = fetch_new_accepted_submissions(
        client,
        since_timestamp=since_ts,
        known_submission_ids=known_ids,
    )
    log(f"Found {len(candidates)} new accepted submission(s) to archive.")

    PROBLEMS_DIR.mkdir(parents=True, exist_ok=True)
    updated_count = 0

    try:
        for idx, summary in enumerate(candidates, start=1):
            sub_id = sanitize_submission_id(summary["id"])
            slug = summary.get("titleSlug", "unknown")
            lang = summary.get("lang", "unknown")
            log(f"[{idx}/{len(candidates)}] Fetching details for {slug} ({lang}, id={sub_id})...")
            data = client.graphql(SUBMISSION_DETAILS_QUERY, {"submissionId": int(sub_id)})
            details = data.get("submissionDetails") or {}
            if apply_submission(state, summary, details):
                updated_count += 1
                if updated_count % 10 == 0:
                    save_state(state)
            time.sleep(0.75)
    finally:
        if updated_count > 0 or migrated or not STATE_FILE.exists():
            save_state(state)

    log(f"Sync complete. Archived {updated_count} new accepted submission(s).")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (PermissionError, RuntimeError, ValueError) as exc:
        log(f"ERROR: {exc}")
        sys.exit(1)
