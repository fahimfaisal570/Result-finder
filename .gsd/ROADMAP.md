# Roadmap — Code Quality & Scraper Modernization

## Source
All tasks derived from [Code Rabbit Review Report](file:///c:/Users/Ucc/Downloads/result%20finder%20separate/.coderabbit/review_report.md)

---

- [x] Wave 0: Critical Hotfixes
  - [x] Task 0.1: Fix SQLite connection leak — `ClosedOnExitConnection` wrapper in `database.py`
  - [x] Task 0.2: Fix `migrate_schema_v2` crash — remove `sess_id` from GROUP BY
  - [x] Task 0.3: Fix HTTP pool broken connection accumulation — `broken` flag in `KeepAlivePool`

- [x] Wave 1: Database Performance (N+1 Elimination)
  - [x] Task 1.1: Refactor `get_effective_cgpa_per_student()` to use batch SQL
  - [x] Task 1.2: Run existing tests to verify no regression

- [x] Wave 2: Security Hardening
  - [x] Task 2.1: Externalize admin password from `app.py` to env var with hash comparison

- [x] Wave 3: Code Hygiene & Deduplication
  - [x] Task 3.1: Remove duplicate `_run_deep_analysis` + `_render_deep_result` in `analytics.py`
  - [x] Task 3.2: Remove duplicate `ui.add_contact_section()` call in `pages/results.py`
  - [x] Task 3.3: Organize utility/inspection scripts into `scripts/` folder

- [x] Wave 4: Final Verification Gate
  - [x] Task 4.1: Run full test suite and confirm 13/13 pass
  - [x] Task 4.2: Update review report with resolution status

- [x] Wave 5: Database Query Optimization (Indices & Concurrency)
  - [x] Task 5.1: Configure timeouts and busy retry parameters in `get_connection()`
  - [x] Task 5.2: Create compound database lookup indices dynamically in `init_db()` and all migrations
  - [x] Task 5.3: Run unit tests to verify index creation and connection safety

- [x] Wave 6: Scraper & Regex Robustness
  - [x] Task 6.1: Define robust, compiled, case-insensitive regex patterns for student metadata in `cli_scraper.py`
  - [x] Task 6.2: Implement randomized exponential backoff retry delays inside the scraper request loop
  - [x] Task 6.3: Run automated test suite to confirm zero scraper regressions

- [x] Wave 7: Requests.Session Pool Migration (Modernized Webapp Edition)
  - [x] Task 7.1: Add `import requests` and setup global session with thread-safe `HTTPAdapter` pool
  - [x] Task 7.2: Refactor `make_request()` to use `session.get()` and `session.post()` with explicit timeouts
  - [x] Task 7.3: Replace custom `SESSION_COOKIES` and locking blocks with standard native cookies checks
  - [x] Task 7.4: Add `requests` directly to `requirements.txt`

- [x] Wave 8: PDF Report Formatting & Times New Roman Style Alignment
  - [x] Task 8.1: Migrate HTML/PDF results report styling in `cli_scraper.py` to match Times New Roman format of main branch
  - [x] Task 8.2: Implement clean page-break styling and remove anchors in results tables for official look
  - [x] Task 8.3: Add Bangladesh timezone-aware generation metadata

- [x] Wave 9: Obsolete Code & Backup Cleanups
  - [x] Task 9.1: Clean up redundant Python 2 compatibility shims and conditional checks in `cli_scraper.py`
  - [x] Task 9.2: Delete residual `cli_scraper.py.bak` from the repository root
  - [x] Task 9.3: Remove unused `ssl_context` variables
  - [x] Task 9.4: Run all verification tests and commit

- [x] Wave 10: Deep Analysis Performance Optimization
  - [x] Task 10.1: Eliminate Requests adapter-level retries (`max_retries=0`) in `cli_scraper.py`
  - [x] Task 10.2: Implement metadata persistent database cache for `fetch_exams()` in `cli_scraper.py` (Rolled back - caused SQLite lock contention slowdown)
  - [x] Task 10.3: Retain original safety delays in `cli_scraper.py` (Completed - no changes)
  - [x] Task 10.4: Remove redundant outer retry loops in `pages/analytics.py`
  - [x] Task 10.5: Run validation tests and finalize review report

- [x] Wave 11: Connection Pre-warming & Cold Start Optimization
  - [x] Task 11.1: Implement parallel SSL/TLS connection warming in `cli_scraper.py`
  - [x] Task 11.2: Integrate pre-warming into CLI scanning engine
  - [x] Task 11.3: Reduce thread launching stagger delays
  - [x] Task 11.4: Implement cached pre-warming at Streamlit page-load time
  - [x] Task 11.5: Write comprehensive concurrent mock tests and verify all pass

- [x] Wave 12: Exam Monitor Concurrency and Reliability Hardening
  - [x] Task 12.1: Implement zero-dependency process directory lock in `auto_pdf_mailer.py`
  - [x] Task 12.2: Unify saved_profiles.json reads and writes under a single lock block
  - [x] Task 12.3: Initialise samples in identify_batch_for_exam to fix NameError
  - [x] Task 12.4: Set explicit timeouts and fix bare except blocks in find_latest.py & sync_state.py
  - [x] Task 12.5: Replace deprecated datetime.utcnow() and harden sys.path resolution in monitor.py
  - [x] Task 12.6: Run verification tests and confirm all pass

- [x] Wave 13: Isolated Portal Uptime Health Check Workflow
  - [x] Task 13.1: Create isolated portal_monitor/ directory containing health_check.py
  - [x] Task 13.2: Implement CrowdSec-aware positive verification strategy (white-listing standard signatures)
  - [x] Task 13.3: Set up persistent state logic using actions/cache in .github/workflows/portal_health.yml
  - [x] Task 13.4: Route transition alerts exclusively to fahimfaisal2657@gmail.com
  - [x] Task 13.5: Run health check verify script successfully

- [x] Wave 14: Multi-College Foundation (Schema v8, Collision Fixes & Scraper Helpers)
  - [x] Task 14.1: TDD tests for `college` metadata, senior isolation, and numeric `reg_no` collision safety
  - [x] Task 14.2: Implement `migrate_schema_v8()` and `(college, reg_no, sess_id)` scoping in `database.py`
  - [x] Task 14.3: Update `_KNOWN_ABBR` (MEC, NITER, SEC, SIMT), `target_college` filter, and dynamic report headers in `cli_scraper.py`

- [x] Wave 15: Multi-Campus UI & Campus Comparison Tab
  - [x] Task 15.1: TDD test for `get_cross_batch_comparison()` across multi-college CSE profiles
  - [x] Task 15.2: Add Campus filters & selectors in `app.py`, `pages/results.py`, `pages/pending_finder.py`, and `pages/gpa_projection.py`
  - [x] Task 15.3: Add Campus Comparison tab in `pages/analytics.py`

- [x] Wave 16: Batches 07–09 DU CSE Backfill (Non-FEC Campuses)
  - [x] Task 16.1: Implement and run `scripts/backfill_cse_07_09.py` (1–2000 iterative scan across main + 2 senior sessions)
  - [x] Task 16.2: Audit `result_finder.db` for 9 non-FEC profiles with zero FEC contamination

- [x] Wave 17: Multi-Campus Monitor Sync & CodeRabbit Verification Gate
  - [x] Task 17.1: Add multi-campus FEC-only email guard to `exam_monitor/auto_pdf_mailer.py` and `v2_auto_sync.py`
  - [x] Task 17.2: Sync non-FEC 07–09 profiles and FEC-only email guard to `main` branch locally (no push)
  - [x] Task 17.3: Run full `pytest` (52/52) and update `.coderabbit/review_report.md`

- [x] Wave 18: Shared Re-Add Filter, Campus Partitioner & Safe Merge DB Helper
  - [x] Task 18.1: Extract `filter_readd_candidates`, `infer_batch_number`, `default_campus_profile_name`, and `partition_results_by_campus` into `cli_scraper.py` (reused by `v2_auto_sync.py`)
  - [x] Task 18.2: Add cascade-safe `save_or_merge_campus_profile` in `database.py` and payload `(reg, sess)` deduplication in `pages/results.py`

- [x] Wave 19: Interactive Scan All-Campus & Senior Re-Add Mod-10 UI
  - [x] Task 19.1: Add per-row Search Method (`Standard Range / List` vs `Fixed-Digit Pattern (10-Digit)`) to `Senior Re-adds` in `app.py`
  - [x] Task 19.2: Add `Pre-fill 2 Immediate Senior Batches` helper with cohort-year mode auto-selection (`<2022` Range, `>=2022` Mod-10) in `All` campus mode

- [x] Wave 20: One-Click All-Campus Provisioning & Main-Exam Batch Scan
  - [x] Task 20.1: Add guest-filter review, campus grouping, and per-campus `New Profile` / `Exists — Safe Merge` preview in `pages/results.py`
  - [x] Task 20.2: Implement one-click creation/merge + `classify_exams()` detection + single-pass main-exam batch scan per discovered roster

- [x] Wave 21: Cloud-to-Local Sync Bundle (`.json`) & Verification Gate
  - [x] Task 21.1: Add `export_profiles_bundle` / `import_profiles_bundle` (`database.py`), download button (`pages/results.py`), and local sidebar importer (`app.py`)
  - [x] Task 21.2: Add unit tests (`tests/test_full_system.py`) and verify `py_compile` + `pytest -q` (56/56 pass)

- [x] Wave 22: Dynamic Campus Header & Identity Resolution
  - [x] Task 22.1: Add `resolve_college_full_name()` (`database.py`) and refine `_infer_college_title()` (`cli_scraper.py`)
  - [x] Task 22.2: Pass explicit `college_title` in `pages/results.py` & `pages/transcript.py`; display active non-FEC campus name on top in `app.py` & `pages/analytics.py`
  - [x] Task 22.3: Port `_infer_college_title` + `college_title` resolution onto `main` branch

- [x] Wave 23: Pure-Python All-Campus Merit & Hierarchy Engine + Report Generator
  - [x] Task 23.1: Add `DEFAULT_HIERARCHY_TIERS = (5, 10, 25, 50, 100)` & `compute_campus_hierarchy()` (`cli_scraper.py`)
  - [x] Task 23.2: Add `generate_all_campus_comparison_report()` and upgrade `generate_pdf_from_html()` with row highlights & hierarchy column widths

- [x] Wave 24: Analytics & Results UI Integration
  - [x] Task 24.1: Add bulk `get_all_campus_exam_ranking()` (`database.py`)
  - [x] Task 24.2: Add Focus Campus selector, Top/Bottom hierarchy preview & PDF/HTML download to `pages/analytics.py` Tab 6 and `pages/results.py`

- [x] Wave 25: Automated Dual-PDF Delivery (`exam_monitor/auto_pdf_mailer.py`)
  - [x] Task 25.1: Extend `send_pdf_email(..., extra_attachments=...)` and aggregate multi-campus results in `process_and_mail()` to attach All-Campus Hierarchy PDF alongside FEC's 3-table PDF

- [x] Wave 26: Ralph Loop Verification & CodeRabbit Gate
  - [x] Task 26.1: Add 4 unit/integration tests (`tests/test_full_system.py`) and confirm `61/61` pass (`pytest -q`) & `py_compile` clean

---

## Hybrid Academic Advisor Chatbot (`chatbot` branch)

- [x] Wave 27: Commit `v2`, Branch Isolation & Cross-Branch Data Snapshot
  - [x] Task 27.1: Commit `.coderabbit/review_report.md` and `result_finder.db` on `v2` (`b95d8f4`), branch `chatbot`
  - [x] Task 27.2: Overwrite `exam_monitor/known_exams.json` (319 IDs) & `exam_monitor/pending_grades.json` (2 pending) from `main`
  - [x] Task 27.3: Initialize GSD updates and Ralph Loop trackers (`prd.json`, `progress.txt`)

- [x] Wave 28: NLP Core (`chatbot_engine.py`: Intent Classifier + Entity Extractor)
  - [x] Task 28.1: Label 143 utterances across 10 intents; `train_and_evaluate()` with 5-fold `StratifiedKFold` CV (`0.8392` acc, `0.8313` macro F1)
  - [x] Task 28.2: Stdlib `extract_entities()` (`re` + `difflib`)
  - [x] Task 28.3: Confidence threshold (`< 0.30` fallback) and explicit-entity disambiguation guard

- [x] Wave 29: Data/ML Tool Dispatchers (`chatbot_engine.py`)
  - [x] Task 29.1: Wire handlers reusing `database.py` & `ml_predictor.predict_future_gpas`
  - [x] Task 29.2: Add read-only parameterized SQL helpers (`dataset_overview`, `hardest_subjects`, `retake_stats`)
  - [x] Task 29.3: Wire `pending_new_exams` diffing `main` JSONs against DB `exam_id`s
  - [x] Task 29.4: Enforce Anonymized Demo Mode masking centrally in engine

- [x] Wave 30: Streamlit Showcase UI (`chatbot_app.py`)
  - [x] Task 30.1: Sidebar (KPIs, sync badge, Anonymized Demo Mode ON by default, scope filter, Clear Chat)
  - [x] Task 30.2: Chat tab (`st.pills`, `st.chat_message`, `st.write_stream`, inline charts, Under the Hood expander)
  - [x] Task 30.3: AI Lab Evaluation tab (CV metrics, confusion matrix, per-intent report, misclassified samples)

- [x] Wave 31: Verification Check & Ralph Loop Completion
  - [x] Task 31.1: Create `tests/test_chatbot.py` (standalone + `pytest`)
  - [x] Task 31.2: Run `py_compile`, `tests/test_chatbot.py`, `AppTest`, and full `pytest -q` (`73/73` pass)
  - [x] Task 31.3: Update `prd.json`, `progress.txt`, and `.gsd/STATE.md`

- [x] Wave 32: CodeRabbit Review & Fix Loop (Manual Fallback)
  - [x] Task 32.1: Structured manual senior-level CodeRabbit review against `v2`
  - [x] Task 32.2: Fix Critical/Warning issues, re-verify, and update `.coderabbit/review_report.md`

- [x] Wave 33: Detailed Capabilities & Examiner-Ready "How It Works" (`CampusBot`)
  - [x] Task 33.1: Add `how_it_works` intent (16 utterances), enrich `greeting_help` (6 capability utterances), add `CAPABILITIES_RE` / `HOW_IT_WORKS_RE` + pre-`student_lookup` disambiguation guards in `chatbot_engine.py`
  - [x] Task 33.2: Upgrade `_handle_greeting(cleaned)` (short welcome vs 11-row capabilities table/guide) and add `_handle_how_it_works(model_bundle)` (live CV metrics + live DB stats + 6-section examiner walkthrough)
  - [x] Task 33.3: Align welcome hint and `Model Evaluation` `FeatureUnion` pipeline caption in `chatbot_app.py`
  - [x] Task 33.4: Extend `tests/test_chatbot.py` (11 intents, paraphrases, non-regression boundaries, expanded forbidden-term scan); verify `py_compile`, standalone self-check, `pytest`, and Streamlit `AppTest`
  - [x] Task 33.5: Manual CodeRabbit review & fix loop logged in `.coderabbit/review_report.md`; update `prd.json`, `progress.txt`, `.gsd/ROADMAP.md`, and `.gsd/STATE.md`



