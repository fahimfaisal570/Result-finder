# Active State

## Current Wave
- None (All Waves Completed)

## Active Files
- None

## Decided Architectures
- Exclusively standardise on Python 3 features (remove Python 2.x shims and conditional branches).
- Clean up unused variables (`ssl_context`) that were left after the KeepAlivePool socket deletion.
- Rely strictly on Git for version history rather than root backup files (`cli_scraper.py.bak`).
- Avoid multi-tiered retries (HTTPAdapter vs custom exponential backoff logic) to prevent network resource contention.

## Next Immediate Tasks
- None (All Waves and cleanups finalized, project pristine)

## Completed Waves
- Wave 0: All 3 Critical/Major hotfixes applied and verified (13/13 tests pass)
- Wave 1: Database Performance (N+1 Elimination) completed (13/13 tests pass)
- Wave 2: Security Hardening completed (13/13 tests pass)
- Wave 3: Code Hygiene & Deduplication completed (13/13 tests pass)
- Wave 4: Final Verification Gate completed (13/13 tests pass)
- Wave 5: Database Query Optimization completed (13/13 tests pass)
- Wave 6: Scraper & Regex Robustness completed (13/13 tests pass)
- Wave 7: Requests.Session Pool Migration completed (13/13 tests pass)
- Wave 8: PDF Report Formatting & Style Alignment completed (13/13 tests pass)
- Wave 9: Obsolete Code & Backup Cleanups completed (13/13 tests pass)
- Wave 10: Deep Analysis Performance Optimization completed (13/13 tests pass, caching rolled back, Level 3 aggressive jitter reductions applied, verified safe and pushed online)
- Wave 11: Connection Pre-warming & Cold Start Optimization completed (21/21 tests pass, parallel connection pre-warming and Streamlit page-load cache-data warming implemented, verified safe)
- Wave 12: Exam Monitor Concurrency and Reliability Hardening completed (22/22 tests pass, process atomic directory locking, timeout safety, and robust path resolution implemented, verified safe)
- Wave 13: Isolated Portal Uptime Health Check Workflow completed (completely isolated portal_monitor/ suite with positive verification, CrowdSec handling, Actions state cache, and transaction emails implemented, verified safe)
- Wave 14: Multi-College Foundation completed (`migrate_schema_v8`, `(college, reg_no, sess_id)` isolation, `cli_scraper.py` MEC/NITER/SEC/SIMT support)
- Wave 15: Multi-Campus UI & Campus Comparison Tab completed (`pages/analytics.py` Campus Comparison tab + campus filters across pages)
- Wave 16: Batches 07–09 DU CSE Backfill completed (9 non-FEC profiles populated in `result_finder.db` via 1–2000 scan)
- Wave 17: Multi-Campus Monitor Sync & CodeRabbit Gate completed (52/52 tests pass, `main` + `v2` updated locally without pushing)
- Waves 18–21: All-Campus Discovery Mode, Senior Re-Add Mod-10 UI, One-Click Campus Provisioning + Main Exam Batch Scan, and Cloud-to-Local JSON Sync Bundle completed (56/56 tests pass)
- Waves 22–26: Dynamic Campus Top Headers (all surfaces) & All-Campus Merit Ranking + Hierarchy Comparison PDF (`Top/Bottom 5, 10, 25, 50, 100`) completed across Analytics, Results, and Exam Monitor (61/61 tests pass)
- Waves 27–32 (`chatbot` branch): Zero-API-key Hybrid Academic Advisor Chatbot (`chatbot_engine.py`, `chatbot_app.py`, `tests/test_chatbot.py`), `main` JSON snapshots (`known_exams.json` 319 IDs, `pending_grades.json` 2 pending), 5-fold CV `0.8392` acc / `0.8313` macro F1, Anonymized Demo Mode ON by default, manual CodeRabbit gate passed (73/73 tests pass, Streamlit AppTest OK)
- Wave 33 (`chatbot` branch): **CampusBot** detailed capabilities (`greeting_help` 11-row table + controls/scope guide) and examiner-ready `how_it_works` intent (live CV metrics + live DB stats + 6-section walkthrough); **165 utterances / 11 intents**, 5-fold CV **`0.8545` acc / `0.8545` macro F1** (`24` misclassified); Anonymized Demo Mode defaults to **OFF** in live code; `chatbot_app.py` `FeatureUnion` caption aligned; `tests/test_chatbot.py` **6/6 passed**, Streamlit `AppTest` OK (0 exceptions), manual CodeRabbit Wave 33 review passed (0 unresolved Critical/Warning).

