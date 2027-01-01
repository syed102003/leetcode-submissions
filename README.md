# LeetCode Solutions — @syed102003

> Automated repository for accepted [LeetCode](https://leetcode.com) submissions synced via GitHub Actions.
> Companion repository to [`neetcode-submissions`](https://github.com/syed102003/neetcode-submissions).

---

## Progress Dashboard

- **Unique Problems Solved:** 0
- **Total Synced Solutions (across languages):** 0
- **Last Sync Update (UTC):** `Not synced yet`

### Difficulty Breakdown

| Difficulty | Solved | Share | Distribution |
|---|---:|---:|---|
| Easy | 0 | 0.0% | `░░░░░░░░░░░░░░░░░░░░` |
| Medium | 0 | 0.0% | `░░░░░░░░░░░░░░░░░░░░` |
| Hard | 0 | 0.0% | `░░░░░░░░░░░░░░░░░░░░` |

### Language Breakdown

| Language | Solutions | Share | Distribution |
|---|---:|---:|---|
| _No submissions synced yet_ | 0 | 0.0% | `░░░░░░░░░░░░░░░░░░░░` |

---

## Problem Index

| # | Problem | Difficulty | Language | Runtime | Memory | Submitted (UTC) | Solution |
|---:|---|---|---|---|---|---|---|
| - | _Run the **Sync LeetCode Submissions** workflow after adding repository secrets._ | - | - | - | - | - | - |

---

## Repository Structure

```text
problems/
  0001-two-sum/
    README.md         # Problem metadata, difficulty, topics, and submission stats
    solution.java     # Latest accepted solution per language (deduplicated)
.github/
  scripts/
    sync_leetcode.py  # Stdlib-only LeetCode GraphQL sync (no third-party HTTP deps)
    update_readme.py  # Stdlib-only README dashboard generator
  workflows/
    sync-leetcode.yml # SHA-pinned scheduled & manual GitHub Actions workflow
.leetcode-sync-state.json
README.md
```

## Setup & Secrets

1. Open **Settings → Secrets and variables → Actions → New repository secret**.
2. Add these two secrets (never commit cookies or tokens to source control):
   - `LEETCODE_SESSION`
   - `LEETCODE_CSRF_TOKEN`
3. Go to **Actions → Sync LeetCode Submissions → Run workflow**.
   - First run performs a full historical import of accepted submissions.
   - Subsequent daily scheduled runs sync incrementally.
   - Use the `full_backfill` checkbox anytime you need to re-scan full history.

### Security Notes

- All third-party GitHub Actions are pinned to immutable commit SHAs.
- Workflow permissions are scoped to `contents: write` only.
- Sync scripts use Python's standard library only and block cross-origin redirects.
- Session cookies are read only from environment variables and never logged.
