"""Zero-dependency LeetCode accepted-submission synchronizer.

Uses only the Python standard library so there are no third-party HTTP or
redirect-handling vulnerabilities. Security properties:
- Reads LEETCODE_SESSION and LEETCODE_CSRF_TOKEN strictly from env vars.
- Never prints or embeds cookie/token values in logs, files, or exceptions.
- Enforces HTTPS-only requests to leetcode.com and blocks cross-origin redirects.
- Sanitizes problem slugs to prevent path traversal.
- Deduplicates submissions in place (one solution.<ext> per problem & language).
"""

from __future__ import annotations

import json
import os
import re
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


def load_state(path: Path = STATE_FILE) -> dict[str, Any]:
    if not path.exists():
        return {"version": 1, "last_synced_timestamp": 0, "problems": {}}
    with path.open("r", encoding="utf-8") as handle:
        data = json.load(handle)
    if not isinstance(data, dict):
        return {"version": 1, "last_synced_timestamp": 0, "problems": {}}
    data.setdefault("version", 1)
    data.setdefault("last_synced_timestamp", 0)
    data.setdefault("problems", {})
    return data


def save_state(state: dict[str, Any], path: Path = STATE_FILE) -> None:
    state["version"] = 1
    state["updated_at"] = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    with path.open("w", encoding="utf-8") as handle:
        json.dump(state, handle, indent=2, sort_keys=True)
        handle.write("\n")


class LeetCodeClient:
    def __init__(self, session_cookie: str, csrf_token: str) -> None:
        self._headers = {
            "Content-Type": "application/json",
            "Origin": LEETCODE_ORIGIN,
            "Referer": LEETCODE_ORIGIN,
            "User-Agent": "leetcode-submissions-sync/1.0",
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
        last_error: str = "Unknown error"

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
    page_size: int = 20,
    delay_seconds: float = 1.0,
) -> list[dict[str, Any]]:
    """Fetch accepted submissions newer than since_timestamp.

    Returns the latest accepted submission per (titleSlug, lang) sorted oldest-first.
    """
    offset = 0
    latest_per_problem_lang: dict[tuple[str, str], dict[str, Any]] = {}
    reached_old = False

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
            if since_timestamp > 0 and ts <= since_timestamp:
                reached_old = True
                break
            if row.get("statusDisplay") != "Accepted":
                continue

            lang = str(row.get("lang") or "").lower()
            slug = str(row.get("titleSlug") or "")
            if not slug or lang not in LANG_TO_EXTENSION:
                log(f"Skipping unsupported submission (slug={slug or 'unknown'}, lang={lang or 'unknown'}).")
                continue

            key = (slug, lang)
            existing = latest_per_problem_lang.get(key)
            if existing is None or ts > int(existing.get("timestamp") or 0):
                latest_per_problem_lang[key] = row

        if reached_old or not sub_list.get("hasNext") or not rows:
            break

        offset += page_size
        time.sleep(delay_seconds)

    deduped = sorted(
        latest_per_problem_lang.values(),
        key=lambda item: (int(item.get("timestamp") or 0), int(item.get("id") or 0)),
    )
    return deduped


def write_problem_readme(folder: Path, entry: dict[str, Any]) -> None:
    number = entry["number"]
    title = entry["title"]
    slug = entry["slug"]
    difficulty = entry.get("difficulty", "Unknown")
    topics = entry.get("topics") or []
    url = f"https://leetcode.com/problems/{slug}/"

    lines = [
        f"# {number}. {title}",
        "",
        f"- **LeetCode:** [{url}]({url})",
        f"- **Difficulty:** {difficulty}",
    ]
    if topics:
        lines.append(f"- **Topics:** {', '.join(topics)}")

    lines.extend(
        [
            "",
            "## Accepted Submissions",
            "",
            "| Language | File | Runtime | Memory | Submitted (UTC) | Submission ID |",
            "|---|---|---|---|---|---|",
        ]
    )

    submissions = entry.get("submissions") or {}
    for lang_key in sorted(submissions):
        sub = submissions[lang_key]
        lang_name = LANG_DISPLAY.get(lang_key, lang_key)
        filename = sub["file"]
        runtime = sub.get("runtime", "N/A")
        runtime_pct = sub.get("runtime_percentile", "N/A")
        memory = sub.get("memory", "N/A")
        memory_pct = sub.get("memory_percentile", "N/A")
        submitted = sub.get("submitted_date", "N/A")
        sub_id = sub.get("id", "N/A")

        rt_cell = f"{runtime} ({runtime_pct})" if runtime_pct != "N/A" else runtime
        mem_cell = f"{memory} ({memory_pct})" if memory_pct != "N/A" else memory
        lines.append(
            f"| {lang_name} | [`{filename}`](./{filename}) | {rt_cell} | {mem_cell} | {submitted} | `{sub_id}` |"
        )

    lines.append("")
    (folder / "README.md").write_text("\n".join(lines), encoding="utf-8")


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

    raw_slug = str(question.get("titleSlug") or summary.get("titleSlug") or "")
    slug = sanitize_slug(raw_slug)
    raw_number = question.get("questionFrontendId") or question.get("questionId")
    padded_num = pad_problem_number(raw_number)
    folder_name = f"{padded_num}-{slug}"

    lang = str(summary.get("lang") or "").lower()
    ext = LANG_TO_EXTENSION[lang]
    solution_filename = f"solution.{ext}"

    sub_id = str(summary.get("id"))
    sub_ts = int(details.get("timestamp") or summary.get("timestamp") or 0)
    submitted_date = format_timestamp(sub_ts) if sub_ts > 0 else "N/A"

    problems_map = state.setdefault("problems", {})
    existing_entry = problems_map.get(folder_name, {})
    existing_subs = existing_entry.get("submissions", {})
    prev_sub = existing_subs.get(lang)
    if prev_sub and str(prev_sub.get("id")) == sub_id:
        return False
    if prev_sub and int(prev_sub.get("timestamp") or 0) > sub_ts:
        return False

    problem_folder = problems_dir / folder_name
    problem_folder.mkdir(parents=True, exist_ok=True)
    (problem_folder / solution_filename).write_text(f"{code.rstrip()}\n", encoding="utf-8")

    topic_tags = [
        str(tag.get("name"))
        for tag in (question.get("topicTags") or [])
        if isinstance(tag, dict) and tag.get("name")
    ]

    entry = {
        "number": str(raw_number or "0"),
        "padded_number": padded_num,
        "title": str(question.get("title") or summary.get("title") or slug),
        "slug": slug,
        "difficulty": str(question.get("difficulty") or "Unknown"),
        "topics": topic_tags,
        "folder": folder_name,
        "submissions": dict(existing_subs),
    }
    entry["submissions"][lang] = {
        "id": sub_id,
        "lang": lang,
        "file": solution_filename,
        "runtime": str(details.get("runtimeDisplay") or summary.get("runtime") or "N/A"),
        "runtime_percentile": format_percentile(details.get("runtimePercentile")),
        "memory": str(details.get("memoryDisplay") or summary.get("memory") or "N/A"),
        "memory_percentile": format_percentile(details.get("memoryPercentile")),
        "timestamp": sub_ts,
        "submitted_date": submitted_date,
    }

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
    since_ts = 0 if full_backfill else int(state.get("last_synced_timestamp") or 0)
    log(
        "Starting full historical backfill..."
        if since_ts == 0
        else f"Starting incremental sync after timestamp {since_ts} ({format_timestamp(since_ts)})."
    )

    client = LeetCodeClient(session_cookie, csrf_token)
    candidates = fetch_new_accepted_submissions(client, since_timestamp=since_ts)
    log(f"Found {len(candidates)} candidate accepted submission(s) to check.")

    PROBLEMS_DIR.mkdir(parents=True, exist_ok=True)
    updated_count = 0

    try:
        for idx, summary in enumerate(candidates, start=1):
            sub_id = int(summary["id"])
            slug = summary.get("titleSlug", "unknown")
            lang = summary.get("lang", "unknown")
            log(f"[{idx}/{len(candidates)}] Fetching details for {slug} ({lang}, id={sub_id})...")
            data = client.graphql(SUBMISSION_DETAILS_QUERY, {"submissionId": sub_id})
            details = data.get("submissionDetails") or {}
            if apply_submission(state, summary, details):
                updated_count += 1
                if updated_count % 10 == 0:
                    save_state(state)
            time.sleep(0.75)
    finally:
        if updated_count > 0 or not STATE_FILE.exists():
            save_state(state)

    log(f"Sync complete. Updated {updated_count} problem submission(s).")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (PermissionError, RuntimeError, ValueError) as exc:
        log(f"ERROR: {exc}")
        sys.exit(1)
