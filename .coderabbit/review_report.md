# Code Rabbit Review Report
**Author:** Senior Review Agent (Code Rabbit Superpower)
**Target Branch:** `v2` (Unified All-Campus Analytics Mode)

## Severity Breakdown
- 🔴 **Critical**: 0
- 🟡 **Major**: 0
- 🟢 **Minor**: 2
- 🔵 **Style/Info**: 1

## Findings

### 🔴 Critical
*None.*

### 🟡 Major
*None.*

### 🟢 Minor
- **File:** `pages/analytics.py` (L90-L103)
  - **Issue:** `load_unified_longitudinal` uses literal `"BATCH"` for the `sess_id` component of `student_key` because `db.get_longitudinal_data` does not return `sess_id`.
  - **Assessment:** Safe today (0 `(exam_id, reg_no)` collisions across CSE campuses within a batch). Upgrade path if a single campus ever hosts two different students with the same `reg_no` in one batch: include `sess_id` in `get_longitudinal_data`.
- **File:** `pages/analytics.py` (L55-L103)
  - **Issue:** Per-profile cached loops (`<=5` campuses, `ttl=60`) execute 5 sequential DB queries on cache miss instead of one SQL `IN (...)` query.
  - **Assessment:** Deliberate Ponytail simplification (reuses existing DB functions with zero SQL duplication). Marked with `# ponytail:` comment; upgrade if Streamlit Cloud latency exceeds 500ms.

### 🔵 Style/Info
- **Verification:** `py_compile` passed for `database.py`, `ui_components.py`, `pages/analytics.py`; `pytest tests/test_unified_analytics.py tests/test_full_system.py tests/test_database.py -q` passed (`54 passed in 3.59s`); real-DB smoke test for `CSE 09` exam `1889` verified 201 students across all 5 campuses (`NITER: 90, MEC: 38, FEC: 35, SEC: 31, SIMT: 7`), 9 subjects, 201 archetypes, 37 honours.
- **Safety:** Danger Zone `Delete This Exam Scan` is hidden in Unified Mode; `EEE`/`Civil` are blacked out and clamped to `CSE` while `All` is ON or campus is non-FEC; `Dynamic (Live Portal)` is disabled in Unified Mode to prevent portal rate-limiting; `num_threads` unchanged; no emojis added at UI label starts.
- **Git Hygiene:** `result_finder.db` is excluded from commit.
