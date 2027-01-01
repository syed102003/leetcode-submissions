"""Unit tests for multi-submission archiving, deduplication, migration, and README generation."""

from __future__ import annotations

import importlib.util
import shutil
import sys
import tempfile
import unittest
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = ROOT / ".github" / "scripts"


def _load_module(name: str, filename: str):
    spec = importlib.util.spec_from_file_location(name, SCRIPTS_DIR / filename)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


sync_mod = _load_module("sync_leetcode_mod", "sync_leetcode.py")
readme_mod = _load_module("update_readme_mod", "update_readme.py")


class FakeClient:
    """Mock paginated LeetCode GraphQL client."""

    def __init__(self, pages: list[dict]):
        self.pages = pages
        self.offsets_called: list[int] = []

    def graphql(self, query: str, variables: dict, max_retries: int = 5) -> dict:
        offset = int(variables["offset"])
        self.offsets_called.append(offset)
        idx = offset // int(variables["limit"])
        if idx < len(self.pages):
            return {"submissionList": self.pages[idx]}
        return {"submissionList": {"hasNext": False, "submissions": []}}


def _question(num="1", slug="two-sum", title="Two Sum", difficulty="Easy"):
    return {
        "questionId": num,
        "questionFrontendId": num,
        "title": title,
        "titleSlug": slug,
        "difficulty": difficulty,
        "topicTags": [{"name": "Array"}, {"name": "Hash Table"}],
    }


def _summary(sub_id: str, lang: str, ts: int, slug="two-sum", status="Accepted"):
    return {
        "id": sub_id,
        "lang": lang,
        "timestamp": ts,
        "statusDisplay": status,
        "runtime": "2 ms",
        "memory": "44 MB",
        "title": "Two Sum",
        "titleSlug": slug,
    }


def _details(code: str, ts: int, q=None, rt="2 ms", rt_pct=95.0, mem="44 MB", mem_pct=60.0):
    return {
        "code": code,
        "runtimeDisplay": rt,
        "runtimePercentile": rt_pct,
        "memoryDisplay": mem,
        "memoryPercentile": mem_pct,
        "timestamp": ts,
        "question": q or _question(),
    }


class TestMultiSubmissionSync(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp())
        self.problems_dir = self.tmp / "problems"
        self.problems_dir.mkdir()

    def tearDown(self) -> None:
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_multiple_submissions_same_problem_and_language_preserved(self):
        state = {"version": 2, "last_synced_timestamp": 0, "problems": {}}
        s1 = _summary("1001", "java", 1700000100)
        s2 = _summary("1002", "java", 1700000200)
        s3 = _summary("1000", "java", 1700000050)  # older submission recovered later

        self.assertTrue(sync_mod.apply_submission(state, s1, _details("class V1 {}", 1700000100), self.problems_dir))
        self.assertTrue(sync_mod.apply_submission(state, s2, _details("class V2 {}", 1700000200, rt="1 ms", rt_pct=100.0), self.problems_dir))
        self.assertTrue(sync_mod.apply_submission(state, s3, _details("class V0 {}", 1700000050, rt="5 ms", rt_pct=40.0), self.problems_dir))

        folder = self.problems_dir / "0001-two-sum"
        archived = sorted(p.name for p in (folder / "submissions" / "java").glob("*.java"))
        self.assertEqual(archived, ["submission-1000.java", "submission-1001.java", "submission-1002.java"])
        # Convenience file must remain the NEWEST submission even after recovering older V0.
        self.assertEqual((folder / "solution.java").read_text(encoding="utf-8"), "class V2 {}\n")

        readme_text = (folder / "README.md").read_text(encoding="utf-8")
        self.assertIn("### Java (3)", readme_text)
        self.assertIn("| **Latest, Best** | `1002` |", readme_text)
        self.assertIn("| Archived | `1001` |", readme_text)
        self.assertIn("| Archived | `1000` |", readme_text)
        self.assertIn("Total Accepted Submissions:** 3", readme_text)
        self.assertEqual((folder / "best-solution.java").read_text(encoding="utf-8"), "class V2 {}\n")

    def test_multiple_languages_including_shared_extension(self):
        state = {"version": 2, "last_synced_timestamp": 0, "problems": {}}
        self.assertTrue(
            sync_mod.apply_submission(
                state, _summary("2001", "java", 1700000100), _details("class J {}", 1700000100), self.problems_dir
            )
        )
        self.assertTrue(
            sync_mod.apply_submission(
                state, _summary("2002", "python", 1700000150), _details("class Py2: pass", 1700000150), self.problems_dir
            )
        )
        self.assertTrue(
            sync_mod.apply_submission(
                state, _summary("2003", "python3", 1700000200), _details("class Py3: pass", 1700000200), self.problems_dir
            )
        )

        folder = self.problems_dir / "0001-two-sum"
        self.assertTrue((folder / "submissions" / "java" / "submission-2001.java").is_file())
        self.assertTrue((folder / "submissions" / "python" / "submission-2002.py").is_file())
        self.assertTrue((folder / "submissions" / "python3" / "submission-2003.py").is_file())
        self.assertEqual((folder / "solution.py").read_text(encoding="utf-8"), "class Py3: pass\n")

        readme_text = (folder / "README.md").read_text(encoding="utf-8")
        self.assertIn("### Java (1)", readme_text)
        self.assertIn("### Python (1)", readme_text)
        self.assertIn("### Python 3 (1)", readme_text)

    def test_identical_timestamps_different_ids_all_kept(self):
        page1 = {
            "hasNext": False,
            "submissions": [
                _summary("3003", "java", 1700000500),
                _summary("3002", "java", 1700000500),
                _summary("3001", "java", 1700000500, status="Wrong Answer"),
                _summary("3000", "java", 1700000500),
            ],
        }
        client = FakeClient([page1])
        found = sync_mod.fetch_new_accepted_submissions(client, since_timestamp=0, delay_seconds=0)
        self.assertEqual([r["id"] for r in found], ["3000", "3002", "3003"])

    def test_duplicate_submission_ids_across_repeated_runs(self):
        state = {"version": 2, "last_synced_timestamp": 0, "problems": {}}
        s1 = _summary("4001", "java", 1700000100)
        self.assertTrue(sync_mod.apply_submission(state, s1, _details("class One {}", 1700000100), self.problems_dir))
        self.assertFalse(sync_mod.apply_submission(state, s1, _details("class One {}", 1700000100), self.problems_dir))

        known = sync_mod.collect_archived_submission_ids(state, self.problems_dir)
        self.assertEqual(known, {"4001"})

        client = FakeClient([{"hasNext": False, "submissions": [s1]}])
        found = sync_mod.fetch_new_accepted_submissions(
            client, since_timestamp=1700000100, known_submission_ids=known, delay_seconds=0
        )
        self.assertEqual(found, [])

    def test_incremental_overlap_window_catches_same_timestamp_and_late_entries(self):
        since_ts = 1700001000
        pages = [
            {
                "hasNext": True,
                "submissions": [
                    _summary("5005", "java", 1700001100),  # new after since_ts
                    _summary("5004", "java", 1700001000),  # same ts as since_ts (new ID)
                ],
            },
            {
                "hasNext": True,
                "submissions": [
                    _summary("5003", "java", 1700000800),  # inside 300s overlap window
                    _summary("5002", "java", 1700000700),  # exact cutoff boundary (included!)
                ],
            },
            {
                "hasNext": False,
                "submissions": [
                    _summary("5001", "java", 1700000699),  # strictly older than cutoff
                ],
            },
        ]
        client = FakeClient(pages)
        found = sync_mod.fetch_new_accepted_submissions(
            client,
            since_timestamp=since_ts,
            known_submission_ids={"5009"},
            overlap_seconds=300,
            page_size=2,
            delay_seconds=0,
        )
        self.assertEqual([r["id"] for r in found], ["5002", "5003", "5004", "5005"])

    def test_migration_from_v1_preserves_metadata_and_is_idempotent(self):
        folder = self.problems_dir / "0001-two-sum"
        folder.mkdir()
        (folder / "solution.java").write_text("class Legacy {}\n", encoding="utf-8")

        v1_state = {
            "version": 1,
            "last_synced_timestamp": 1794968696,
            "problems": {
                "0001-two-sum": {
                    "number": "1",
                    "padded_number": "0001",
                    "title": "Two Sum",
                    "slug": "two-sum",
                    "difficulty": "Easy",
                    "topics": ["Array", "Hash Table"],
                    "folder": "0001-two-sum",
                    "submissions": {
                        "java": {
                            "id": "2198372109",
                            "lang": "java",
                            "file": "solution.java",
                            "runtime": "2 ms",
                            "runtime_percentile": "99.37%",
                            "memory": "46.6 MB",
                            "memory_percentile": "57.47%",
                            "timestamp": 1794968696,
                            "submitted_date": "2026-11-18",
                        }
                    },
                }
            },
        }

        self.assertTrue(sync_mod.migrate_state_and_archive(v1_state, self.problems_dir))
        self.assertEqual(v1_state["version"], 2)
        archived_file = folder / "submissions" / "java" / "submission-2198372109.java"
        self.assertTrue(archived_file.is_file())
        self.assertEqual(archived_file.read_text(encoding="utf-8"), "class Legacy {}\n")
        # Convenience file untouched.
        self.assertEqual((folder / "solution.java").read_text(encoding="utf-8"), "class Legacy {}\n")
        # Second migration run is a no-op.
        self.assertFalse(sync_mod.migrate_state_and_archive(v1_state, self.problems_dir))

    def test_root_readme_distinguishes_problems_from_submissions(self):
        state = {"version": 2, "last_synced_timestamp": 0, "problems": {}}
        sync_mod.apply_submission(state, _summary("6001", "java", 1700000100), _details("class A {}", 1700000100), self.problems_dir)
        sync_mod.apply_submission(state, _summary("6002", "java", 1700000200), _details("class B {}", 1700000200), self.problems_dir)
        sync_mod.apply_submission(state, _summary("6003", "python3", 1700000300), _details("class C: pass", 1700000300), self.problems_dir)

        md_first = readme_mod.render_readme(state)
        md_second = readme_mod.render_readme(state)
        self.assertEqual(md_first, md_second)  # idempotent
        self.assertIn("**Unique Problems Solved:** 1", md_first)
        self.assertIn("**Total Accepted Submissions Archived:** 3", md_first)
        self.assertIn("| Easy | 1 | 100.0% | 3 |", md_first)
        self.assertIn("| Java | 1 | 2 | 66.7% |", md_first)
        self.assertIn("| Python 3 | 1 | 1 | 33.3% |", md_first)

    def test_full_backfill_recovers_older_without_overwriting_existing(self):
        state = {"version": 2, "last_synced_timestamp": 1700000500, "problems": {}}
        latest = _summary("7002", "java", 1700000500)
        older = _summary("7001", "java", 1700000100)
        sync_mod.apply_submission(state, latest, _details("class Latest {}", 1700000500), self.problems_dir)
        known = sync_mod.collect_archived_submission_ids(state, self.problems_dir)

        client = FakeClient([{"hasNext": False, "submissions": [latest, older]}])
        to_fetch = sync_mod.fetch_new_accepted_submissions(
            client, since_timestamp=0, known_submission_ids=known, delay_seconds=0
        )
        self.assertEqual([r["id"] for r in to_fetch], ["7001"])
        sync_mod.apply_submission(state, older, _details("class Older {}", 1700000100), self.problems_dir)

        folder = self.problems_dir / "0001-two-sum"
        self.assertEqual((folder / "solution.java").read_text(encoding="utf-8"), "class Latest {}\n")
        self.assertEqual((folder / "submissions" / "java" / "submission-7001.java").read_text(encoding="utf-8"), "class Older {}\n")

    def test_best_selection_faster_runtime_and_memory_tiebreaker(self):
        state = {"version": 2, "last_synced_timestamp": 0, "problems": {}}
        # Latest is slower (24 ms, 81.3 MB); older is faster (17 ms, 108.2 MB) -> 17 ms wins Best!
        sync_mod.apply_submission(
            state,
            _summary("8001", "java", 1700000100),
            _details("class Fast {}", 1700000100, rt="17 ms", mem="108.2 MB"),
            self.problems_dir,
        )
        sync_mod.apply_submission(
            state,
            _summary("8002", "java", 1700000200),
            _details("class LatestSlow {}", 1700000200, rt="24 ms", mem="81.3 MB"),
            self.problems_dir,
        )
        folder = self.problems_dir / "0001-two-sum"
        self.assertEqual((folder / "solution.java").read_text(encoding="utf-8"), "class LatestSlow {}\n")
        self.assertEqual((folder / "best-solution.java").read_text(encoding="utf-8"), "class Fast {}\n")
        entry = state["problems"]["0001-two-sum"]
        self.assertEqual(entry["latest_by_language"]["java"], "8002")
        self.assertEqual(entry["best_by_language"]["java"], "8001")
        readme_text = (folder / "README.md").read_text(encoding="utf-8")
        self.assertIn("| **Latest** | `8002` |", readme_text)
        self.assertIn("| **Best** | `8001` |", readme_text)

        # Equal runtime tie-break uses lower memory!
        sync_mod.apply_submission(
            state,
            _summary("8003", "java", 1700000050),
            _details("class EqualRtLessMem {}", 1700000050, rt="17 ms", mem="90.0 MB"),
            self.problems_dir,
        )
        entry = state["problems"]["0001-two-sum"]
        self.assertEqual((folder / "solution.java").read_text(encoding="utf-8"), "class LatestSlow {}\n")
        self.assertEqual((folder / "best-solution.java").read_text(encoding="utf-8"), "class EqualRtLessMem {}\n")
        self.assertEqual(entry["best_by_language"]["java"], "8003")

    def test_best_selection_missing_metrics_never_treated_as_zero(self):
        state = {"version": 2, "last_synced_timestamp": 0, "problems": {}}
        sync_mod.apply_submission(
            state,
            _summary("8101", "java", 1700000200),
            _details("class MissingRt {}", 1700000200, rt="N/A", mem="10 MB"),
            self.problems_dir,
        )
        sync_mod.apply_submission(
            state,
            _summary("8102", "java", 1700000100),
            _details("class RealRt {}", 1700000100, rt="10 ms", mem="60 MB"),
            self.problems_dir,
        )
        sync_mod.apply_submission(
            state,
            _summary("8103", "java", 1700000050),
            _details("class SameRtMissingMem {}", 1700000050, rt="10 ms", mem="N/A"),
            self.problems_dir,
        )
        entry = state["problems"]["0001-two-sum"]
        self.assertEqual(entry["latest_by_language"]["java"], "8101")
        self.assertEqual(entry["best_by_language"]["java"], "8102")
        folder = self.problems_dir / "0001-two-sum"
        self.assertEqual((folder / "solution.java").read_text(encoding="utf-8"), "class MissingRt {}\n")
        self.assertEqual((folder / "best-solution.java").read_text(encoding="utf-8"), "class RealRt {}\n")

    def test_best_selection_does_not_compare_across_languages(self):
        state = {"version": 2, "last_synced_timestamp": 0, "problems": {}}
        sync_mod.apply_submission(
            state,
            _summary("8201", "java", 1700000100),
            _details("class SlowJava {}", 1700000100, rt="50 ms", mem="80 MB"),
            self.problems_dir,
        )
        sync_mod.apply_submission(
            state,
            _summary("8202", "python3", 1700000200),
            _details("class FastPy: pass", 1700000200, rt="1 ms", mem="10 MB"),
            self.problems_dir,
        )
        entry = state["problems"]["0001-two-sum"]
        # Each language tracks its own best independently!
        self.assertEqual(entry["best_by_language"], {"java": "8201", "python3": "8202"})
        folder = self.problems_dir / "0001-two-sum"
        self.assertEqual((folder / "best-solution.java").read_text(encoding="utf-8"), "class SlowJava {}\n")
        self.assertEqual((folder / "best-solution.py").read_text(encoding="utf-8"), "class FastPy: pass\n")

        # Shared extension (python vs python3): active/latest language determines best-solution.py
        # without comparing python runtime against python3 runtime.
        sync_mod.apply_submission(
            state,
            _summary("8203", "python", 1700000300),
            _details("class SlowerPy2: pass", 1700000300, rt="99 ms", mem="99 MB"),
            self.problems_dir,
        )
        entry = state["problems"]["0001-two-sum"]
        self.assertEqual(entry["best_by_language"]["python"], "8203")
        self.assertEqual(entry["best_by_language"]["python3"], "8202")
        self.assertEqual((folder / "best-solution.py").read_text(encoding="utf-8"), "class SlowerPy2: pass\n")

    def test_best_and_latest_idempotent_refresh_and_backfill_safety(self):
        state = {"version": 2, "last_synced_timestamp": 0, "problems": {}}
        sync_mod.apply_submission(
            state,
            _summary("8301", "java", 1700000200),
            _details("class Latest {}", 1700000200, rt="10 ms", mem="50 MB"),
            self.problems_dir,
        )
        # Recover an older faster approach during backfill -> Latest stays 8301, Best becomes 8300!
        sync_mod.apply_submission(
            state,
            _summary("8300", "java", 1700000100),
            _details("class OlderFaster {}", 1700000100, rt="2 ms", mem="60 MB"),
            self.problems_dir,
        )
        folder = self.problems_dir / "0001-two-sum"
        self.assertEqual((folder / "solution.java").read_text(encoding="utf-8"), "class Latest {}\n")
        self.assertEqual((folder / "best-solution.java").read_text(encoding="utf-8"), "class OlderFaster {}\n")
        # Refreshing twice produces zero changes (idempotent).
        self.assertFalse(sync_mod.refresh_best_and_latest(state, self.problems_dir))
        self.assertFalse(sync_mod.refresh_best_and_latest(state, self.problems_dir))

    def test_security_guards(self):
        self.assertEqual(sync_mod.sanitize_slug("../../Two Sum!!"), "two-sum")
        with self.assertRaises(ValueError):
            sync_mod.sanitize_submission_id("../123")
        handler = sync_mod.SameOriginHTTPSRedirectHandler()
        req = urllib.request.Request("https://leetcode.com/graphql/")
        with self.assertRaises(urllib.error.HTTPError):
            handler.redirect_request(req, None, 302, "Found", {}, "https://evil.example/leak")


if __name__ == "__main__":
    unittest.main(verbosity=2)
