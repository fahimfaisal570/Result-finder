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

---

## Chatbot Branch Review (`chatbot` vs `v2` @ `b95d8f4`)
**Method:** Structured Manual Senior-Engineer CodeRabbit Review Fallback (`coderabbit` CLI not installed locally; install source: https://www.coderabbit.ai/cli)
**Date:** 2026-12-22

### Severity Breakdown
- **Critical:** 0 unresolved
- **Warning:** 0 unresolved (4 caught & resolved during verification)
- **Info:** 3

### Resolved During Verification
1. **[Warning -> Fixed] `chatbot_engine.py` — `effective_cgpa` key mismatch:** `db.get_effective_cgpa_per_student()` returns `effective_cgpa` / `raw_cgpa` (not `cgpa`), causing empty top-performer tables and fallback comparisons. Fixed both callers.
2. **[Warning -> Fixed] `chatbot_engine.py` — Python <3.12 f-string backslash:** Extracted `exam_title` before formatting in `_handle_top_performers`.
3. **[Warning -> Fixed] `chatbot_engine.py` — Low baseline CV accuracy (`0.7286`):** Upgraded from word-only TF-IDF to `FeatureUnion` (`word` 1–2 n-grams excluding pure numeric tokens + `char_wb` 3–5 n-grams) + refined `greeting_help` utterances -> **`0.8392` accuracy / `0.8313` macro F1**.
4. **[Warning -> Fixed] `tests/test_chatbot.py` — Sibling `db.DB_PATH` mutation:** `tests/test_database.py` and `tests/test_full_system.py` override `db.DB_PATH` at import time during `pytest` collection. Added `_real_db()` context manager to isolate `test_chatbot.py` without disturbing existing tests.

### Verified Security, Stability & Performance Checks
- All custom SQL is parameterized (`?`) and executed on a strict read-only SQLite URI (`?mode=ro`).
- Zero `unsafe_allow_html=True` calls in `chatbot_app.py` / `chatbot_engine.py` (no XSS sink).
- Zero API keys or secrets added.
- Anonymized Demo Mode defaults to `True` at the engine layer (`chatbot_engine.answer_query`) and in the Streamlit sidebar toggle.
- `research_records` corrupted numeric-department rows (`3` rows) are excluded in both `get_dataset_stats()` and `_handle_retake_stats()`.
- Streamlit performance guarded with `@st.cache_resource` (model training) and `@st.cache_data(ttl=300)` (DB overview/profiles).

### Info
- `ponytail:` comments document intentional simplifications (in-code corpus, `re`+`difflib` extractor, streaming sleep, explicit-entity disambiguation).
- `ui_components.inject_essential_ui()` includes Google Fonts `<link>` tags that degrade cleanly to system fonts when running offline in an exam lab.
- `.gsd/PROJECT.md` notes `db.get_connection()` returns `ClosedOnExitConnection`, though actual `database.py` returns a raw thread-local connection; chatbot avoids it for custom SQL via `_ro_query`.

### Re-Review After CodeRabbit + Ponytail Cleanup (2026-12-22)
- **Net change:** `-229` lines (`chatbot_engine.py`: `1385 → 1171`, `chatbot_app.py`: `308 → 293`).
- **Resolved:**
  - Collapsed `get_dataset_stats()` from 9 read-only connections into 1 connection with 2 aggregate queries.
  - Filtered `research_records` to `CAST(session AS INTEGER) >= 20` (excluding batches 05/06 and legacy sessions `16`/`17`: `25,715 → 25,578`).
  - Renamed `INTENT_LABELS["pending_new_exams"]` to `"Pending Exams"`.
  - Exposed public `get_allowed_profiles()` and passed cached dict from `chatbot_app.py` into `engine.answer_query()`.
  - Deleted unused `VALID_DEPTS`, `EXCLUDED_PROFILES`, `EXCLUDED_SESSIONS`, `prefix`, `idx`, `_stream_words()` fake-sleep streamer, and all dead Under-the-Hood trace fields (`source_tags`, `tool_used`, `suggestions`, `warnings`, `top_intents`).
  - Restored unreferenced `exam_monitor/known_exams.json` from `v2`.
- **Verification:** `py_compile` clean · `python tests/test_chatbot.py` passed · Streamlit `AppTest` OK (`Profiles: 39`, `Students: 1,772`, `Grades: 66,806`, `Research: 25,578`) · `pytest -q` **73/73 passed (7.92s)**.
- **Open findings:** **0 Critical · 0 Warning · 0 Info**.

### Wave 33 Review — Detailed Capabilities & Examiner-Ready `how_it_works` (2026-12-22)
- **Method:** Structured Manual Senior-Engineer CodeRabbit Review (`coderabbit` CLI `NOT_INSTALLED`).
- **Severity Breakdown:** **0 Critical · 0 Warning unresolved (2 caught & fixed during verification) · 0 Info**.
- **Resolved During Verification:**
  1. **[Warning -> Fixed] `chatbot_engine.py` — `CAPABILITIES_RE` word order:** Matched `can you do` but missed `you can do` (e.g. `"tell me what things you can do"`), causing the short greeting to return instead of the 11-row capabilities table. Fixed to `(?:can\s+you|you\s+can)\s+do`.
  2. **[Warning -> Fixed] `chatbot_engine.py` — `HOW_IT_WORKS_RE` verb coverage:** `"search your architecture"` bypassed `HOW_IT_WORKS_RE` and was hijacked by the `student_lookup` guard. Added `show|search|view` alternatives to `HOW_IT_WORKS_RE`.
- **Verified Checks:**
  - Security: Zero `unsafe_allow_html`, zero new SQL, zero secrets/API keys, zero PII exposed; hard read-only SQLite URI (`?mode=ro`) unchanged.
  - Forbidden-term scan: Passed across `"hello there"`, `"tell me what things you can do"`, `"tell me how you work"`, `"dataset overview"`, `"any pending exams"`, `"retake rates by department"` (zero leaks of `v2`, `ingested`, `known_exams`, `result_finder`, `main branch`, `main snapshot`, `ai lab`, `academic advisor`, `under the hood`, `200 published`).
  - Accuracy & live state: Live CV metrics (`165` utterances, `11` intents, `0.8545` acc, `0.8545` macro F1) and live DB stats computed dynamically; Anonymized Demo Mode default accurately documented as **OFF**; `chatbot_app.py` caption accurately describes `FeatureUnion(word 1–2 n-grams + char_wb 3–5 n-grams, sublinear TF)`.
  - Performance & UI: `get_dataset_stats()` runs only when `how_it_works` is triggered; `st.container(height=480)` unchanged; `AppTest` passed for `'hi'` (3 dfs, 8 metrics), `'tell me what things you can do'` (4 dfs, 8 metrics), `'tell me how you work'` (3 dfs, 12 metrics) with `0` exceptions.
- **Verification:** `py_compile` clean · `python tests/test_chatbot.py` passed · `pytest tests/test_chatbot.py -q` **6 passed (12.34s)** · Streamlit `AppTest` OK.
