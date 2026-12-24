# EduNexus — Academic Intelligence & Predictive Analytics Platform (`v2`)

[![Python 3.10+](https://img.shields.io/badge/Python-3.10%2B-blue.svg)](https://www.python.org/)
[![Streamlit](https://img.shields.io/badge/Streamlit-1.30%2B-FF4B4B.svg)](https://streamlit.io/)
[![SQLite WAL](https://img.shields.io/badge/Database-SQLite%20WAL-003B57.svg)](https://www.sqlite.org/)
[![GitHub Actions](https://img.shields.io/badge/GitHub%20Actions-Uptime%20Monitor-2088FF.svg)](.github/workflows/portal_health.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)

**EduNexus (`v2`)** is a multi-campus academic analytics, benchmarking, retake tracking, and predictive GPA platform built for **Faridpur Engineering College (FEC)** and constituent/affiliated **University of Dhaka (DU)** engineering colleges:

| Code | Institution |
|---|---|
| `FEC` | Faridpur Engineering College |
| `MEC` | Mymensingh Engineering College |
| `NITER` | National Institute of Textile Engineering and Research |
| `SEC` | Shyamoli Engineering College |
| `SIMT` | Saic Institute of Management and Technology |

The official university portal ([DUCMC](https://ducmc.du.ac.bd/)) limits queries to one student and one exam at a time with no historical aggregation. **EduNexus (`v2`)** ingests portal results into a normalized SQLite relational database (`result_finder.db`, currently holding **48 profiles**, **2,201 students**, **9,140 exam results**, and **80,107 subject grade records**), recomputes credit-weighted True CGPA locally, detects re-admitted students via subject fingerprinting, compares cohorts across DU campuses, and forecasts future GPAs.

> **Branch Scope:** This repository operates with two active core branches:
> - **`main`** — Live batch scraping, `wkhtmltopdf` PDF report mailing, and 24/7 GitHub Actions exam monitoring (`fec-result-finder.streamlit.app`).
> - **`v2`** (this branch) — EduNexus analytics dashboard, SQLite WAL storage, multi-campus comparison, retake/improvement finder, and ML GPA projection (`fec-result-analytics.streamlit.app`).

---

## Key Features & Product Capabilities

### 1. Interactive Scanning, Pattern Search & Profile Manager (`app.py`, `pages/results.py`)
* **Two Dashboard Modes**: Toggle between **Saved Profiles** and **Interactive Scan** from the sidebar.
* **Multi-Campus Selection & Responsive Dept Control**:
  * Interactive campus pills (`FEC`, `MEC`, `NITER`, `SEC`, `SIMT`, `All`) with dynamic branding header.
  * Responsive sidebar **Department** segmented control (`All`, `CSE`, `EEE`, `Civil`) that automatically disables `EEE`/`Civil` for non-FEC campuses.
* **Fixed-Digit 10-Digit Pattern Search & DU Mod-10 Checksum**:
  * Scan either standard ranges/lists (`210101-210150`) or 10-digit wildcard masks (`2022?54???` using `?`, `*`, `x`, or `_`).
  * Live 10-position visual badge strip and iteration counter with optional **DU Modulo-10 Checksum** pruning (~10× faster for 10-digit registration numbers).
* **Senior Re-add Ranges & Pre-fill**: Attach multiple senior batch session ranges; in `All` campus mode, one-click **Pre-fill 2 Immediate Senior Batches** auto-selects Range (`batch < 10`) or Mod-10 Pattern (`batch >= 10`).
* **All-Campus Batch Provisioning & Safe Merge** (`pages/results.py`):
  * Automatically partitions discovered students by campus, optionally filters out senior improvement/retake guests (`< 70%` subject load), creates or safely merges per-campus profiles, and batch-scans all remaining published main exams.
  * Generates downloadable **Sync Bundle (`.json`)** exports (`export_profiles_bundle`) for transferring profiles and exam results from the online app to a local database.
* **Portal Timeout Recovery**: Failed registrations after a live scan are surfaced with a **Retry Failed Only** button that merges recovered results without losing already-scanned records.
* **Saved Profile Management**:
  * Natural ascending profile sorting, provisional manual batch creation, and automatic portal-check promotion workflow.
  * **Batch Scan All Main Exams** one-click action for any saved profile.
  * **Add Student to Profile**: Supports range or 10-digit pattern search, skip-existing filtering, duplicate detection, and update confirmation.
  * **Rescan / Manage Profile**: Rescan any exam, remove individual students, or permanently delete a profile (with confirmation checkbox).
  * **Import Sync Bundle (`.json`)** directly from the sidebar.
* **Student Transcript Page** (`pages/transcript.py`): Deep exhaustive per-student scan across all relevant exams for a pinned `sess_id` (preventing reg-number collisions across re-admitted sessions), with chronological HTML & `fpdf2` PDF downloads.

### 2. Interactive 6-Tab Analytics Dashboard (`pages/analytics.py`)
Supports both single-profile mode and unified **`All` department** mode across campuses:
1. **Baseline Insight**: Semester GPA distribution, batch mean/median, active student counts, honours roster, GPA/CGPA tier classification, subject difficulty ranking, first-chance pass ratio, and subject grade breakdown (`A+` to `F`).
2. **Trends**: Multi-semester longitudinal GPA trajectories, median overlays, individual student spotlights with dynamic opacity/dash highlighting, and retake clearing success rates.
3. **Advanced Patterns**: Subject variance analysis, strategic analysis brief, performance archetypes (High Performers, Improvers, Declining, Specialists), and correlation patterns.
4. **Cube Pivot**: Transposed student-by-subject and subject-by-student grade matrices with standardized/raw mode toggles, course code display, and rare-retake hiding.
5. **Clearing List**: Semester-end clearing table displaying GPA, CGPA, result status, retake count, and improvement count with one-click CSV export.
6. **Campus Comparison (DU CSE)**:
   * Cross-campus cohort benchmarking for DU CSE batches (`07–13`) with auto-selected latest semester and customizable profile multiselect.
   * Summary table & Altair charts: Mean GPA & Pass Rate bar chart plus GPA spread boxplot with red min–max whiskers.
   * Merit tier breakdown columns (`Honours >=3.5`, `Below 3.0`, `CGPA >=3.5`, `CGPA <3.0`).
   * **All-Campus Merit Ranking & Hierarchy Export**: Focus-campus selector, 3×2 hierarchy KPI grid (`Ranked Total`, `Top 5`, `Top 10`, `Top 25`, `Top 50`, `Top 100 / Bot 100`), preview tables, and downloadable **All-Campus Hierarchy PDF / Combined HTML Report**.

### 3. GPA Projection & Graduation Planner (`pages/gpa_projection.py`, `ml_predictor.py`)
* **True CGPA Audit**: Searches any student across campuses/batches (paginated 10 cards per page) and compares official portal CGPA against locally recomputed credit-weighted True CGPA.
* **Semester-wise Breakdown**: Side-by-side Official vs. Adjusted GPA and CGPA per semester with credit totals and colored deltas.
* **Hybrid ML Forecasting** (`ml_predictor.py`): Blends 1st-degree polynomial linear regression (`np.polyfit`) with recency-biased Exponential Moving Average (EMA, `α = 0.6`) to forecast remaining semester GPAs and graduation CGPA with 95% confidence margins. Automatically hidden when insufficient history (`< 2` completed semesters) or no remaining semesters exist.
* **Retake & Improvement Planning**: Categorizes subjects into **Still Failing** (interactive pass checkboxes + target GP), **Improvement Candidates** (adjustable target GP), **Already Attempted**, and **Cleared** (with improvement badges).
* **Graduation Target Calculator & Simulator**:
  * Slider-based target graduation CGPA calculator showing required average GPA or impossibility warning.
  * Per-semester simulator supporting **Summary** (expected GPA) and **Detailed** (per-course GP sliders with elective credit-cap enforcement for CSE 7th/8th & Civil 8th semesters), include/exclude toggles, and one-click **Reset Simulation**.
  * Standalone **Provisional Batch Simulator** for pre-result cohorts (no portal requests needed).
  * **Save as PDF** projection report (`generate_student_projection_pdf`) and inline **Student Transcript** generator (HTML/PDF).

### 4. Pending Retake & Improvement Finder (`pages/pending_finder.py`)
A 4-stage advisory search engine across department batches with campus, optional batch multiselect, semester, course code, criteria (`Retake` / `Improvement` / `All`), and special retake (`Special` / `Normal` / `All`) filters:
* **Stage 1 — Batch Eligibility Filter**: Identifies cohorts with completed main exams for the selected semester.
* **Stage 2 — Database Candidate Extraction**: Queries `subject_grades` for failing (`GP < 2.0`) or improvement-eligible (`2.0 <= GP <= 2.75`) courses.
* **Stage 3 — Concurrent Live Portal Verification**: Parallel-fetches missing exam schedules scoped to the selected semester and caches newly discovered records into SQLite.
* **Stage 4 — Deep History & Special Retake Classification**: Evaluates true uncleared status and distinguishes regular vs. Special Retakes.
* **Interactive Results Explorer**: Stale-result auto-clearing on filter change, **Quick Search** (name, reg no, subject code/name, campus, batch), CSV download, and 3 views:
  * **By Student** — Grouped counts, retake/improvement course lists, and lowest GP bar.
  * **By Course** — Aggregate counts across campuses plus an interactive **Course Roster Inspector**.
  * **Full Table** — Complete filtered row-level view.

### 5. Retake-Aware Engine, Pure-Python PDFs, Auto-Sync & Health Monitoring
* **Pure-Python PDF Reports** (`cli_scraper.py`): Generates batch, retake, transcript, and all-campus hierarchy PDFs with `fpdf2` (no `wkhtmltopdf` or headless browser required on `v2`).
* **Re-admitted Student Detection** (`filter_readd_candidates`): Subject-overlap and credit-load ghost filter (`>= 50%` overlap / `>= 70%` load) to separate genuine re-admitted students from senior improvement guests.
* **Automated Cross-Branch Sync Worker** (`v2_auto_sync.py`):
  * Consumes `v2_sync_tasks.json` dispatched by `main`'s GitHub Actions monitor.
  * Syncs exam results, resolves/updates names and archives absent students when promoting provisional profiles, probes senior profiles for re-adds, and records alerts in `readd_notifications.json`.
  * Handles deferred **`grade_backfill`** tasks (`_handle_grade_backfill`) to populate `subject_grades` once the portal publishes individual grades, emailing `RECEIVER_EMAIL` silently without re-notifying department heads.
* **Portal Uptime Health Check** (`portal_monitor/health_check.py`, `.github/workflows/portal_health.yml`): Triggered via `repository_dispatch` (`check_uptime`) or manual `workflow_dispatch`; verifies positive DUCMC HTML signatures, detects CrowdSec/WAF blocks, persists state via Actions cache, and sends high-priority BST-timestamped email alerts on state transitions.
* **Backfill Utility** (`scripts/backfill_cse_07_09.py`): Discovers and backfills DU non-FEC CSE batches 07–09 (`MEC`, `NITER`, `SEC`, `SIMT`) without touching FEC profiles, exporting JSON metadata for `main` branch syncing.

---

## Architecture & Data Flow

```text
                        +------------------------------+
                        | DUCMC Portal (ducmc.du.ac.bd)|
                        +---------------+--------------+
                                        |
                    +-------------------+-------------------+
                    |                                       |
                    v                                       v
       +------------+-------------+            +------------+-------------+
       | cli_scraper.py           |            | portal_monitor/          |
       | (Requests pool, Mod-10,  |            | health_check.py          |
       |  fpdf2 PDF engine)       |            | (Uptime & WAF watcher)   |
       +------------+-------------+            +--------------------------+
                    |
                    v
       +------------+-------------+            +--------------------------+
       | database.py              |<-----------+ v2_auto_sync.py          |
       | SQLite WAL               |            | (Sync + grade backfill   |
       | (result_finder.db)       |            |  from main Actions)      |
       +------------+-------------+            +--------------------------+
                    |
   +--------+-------+--------+--------+--------+
   |        |                |        |        |
   v        v                v        v        v
app.py   results.py   transcript.py  analytics.py   pending_finder.py
(Scan &  (Provision,  (Deep Student  (6 Tabs +      (4-Stage Retake/
 Profiles) Merge, PDF) Transcript)    Campus Cmp)    Impr Search)
                                          |
                                          v
                                  gpa_projection.py
                                  + ml_predictor.py
                                  (EMA + Polyfit)
```

---

## Database Schema (`result_finder.db`)

SQLite in **WAL mode** with thread-local cached connections, busy timeouts, and idempotent migrations (`v2`–`v8`).

| Table | Purpose |
|---|---|
| `profiles` | Batch metadata (campus, department, session, program ID, provisional flag). |
| `students` | Student rosters per profile (`profile_name`, `reg_no`, `sess_id`, `name`, archive state). |
| `exam_results` | Per-exam summary metrics (GPA, CGPA, pass/fail status, total credits/points). |
| `subject_grades` | Granular course grades (code, grade point, letter grade, credit hours, attempt metadata). |
| `meta_cache` | Expiring key-value cache for portal programs, sessions, and exam catalogs. |
| `scan_log` | Audit log tracking batch scan runs and timestamps. |

> Note: The committed `result_finder.db` also contains legacy/supplementary `record_lineage` and `research_records` tables not created by `database.py` migrations on a fresh database.

---

## Directory Structure

```text
├── app.py                          # EduNexus entry point, campus pills, pattern scan & profile manager
├── cli_scraper.py                  # Multi-threaded scraper, Mod-10 pattern engine & fpdf2 PDF generator
├── database.py                     # SQLite WAL layer, migrations, True CGPA math & unified analytics helpers
├── ml_predictor.py                 # Hybrid EMA (α=0.6) + linear polyfit GPA forecasting (95% CI)
├── ui_components.py                # Fonts, CSS system, dept segmented control & pattern search widget
├── v2_auto_sync.py                 # Cross-branch sync worker, re-add detector & grade backfill handler
├── credit_mapping.json             # Syllabus credit mappings per department & semester
├── readd_notifications.json        # Persistent re-admitted student notifications
├── result_finder.db                # SQLite WAL database (48 profiles, 2,201 students, 80k+ grades)
├── requirements.txt                # Python deps (streamlit, pandas, numpy, altair, requests, fpdf2, pyarrow<25)
├── Launch_Dashboard.bat            # One-click Windows launcher
│
├── pages/
│   ├── analytics.py                # 6-tab analytics dashboard, unified All mode & Campus Comparison
│   ├── gpa_projection.py           # True CGPA audit, ML forecast, simulator & PDF export
│   ├── pending_finder.py           # 4-stage retake & improvement finder (3 views + quick search)
│   ├── results.py                  # Live scan, All-Campus provisioning, Sync Bundle & hierarchy PDF
│   └── transcript.py               # Pinned-session student transcript (HTML & PDF)
│
├── exam_monitor/                   # Monitor helpers & known exam catalog
├── portal_monitor/
│   ├── health_check.py             # Portal uptime & CrowdSec/WAF checker with email alerts
│   └── state.json                  # Cached health state
├── scripts/
│   └── backfill_cse_07_09.py       # Non-FEC DU CSE (07–09) discovery & backfill CLI
├── .github/workflows/
│   └── portal_health.yml           # Dispatch-triggered portal uptime workflow
└── tests/
    ├── test_database.py
    ├── test_exam_monitor_workflow.py
    ├── test_full_system.py
    ├── test_interactive_exam_dropdown.py
    ├── test_ml_predictor.py
    └── test_unified_analytics.py
```

---

## Installation & Setup

```bash
# 1. Clone the repository and switch to v2
git clone https://github.com/fahimfaisal570/Result-finder.git
cd Result-finder
git checkout v2

# 2. Create and activate a virtual environment
python -m venv .venv
# Windows PowerShell:
.\.venv\Scripts\Activate.ps1
# Linux / macOS:
source .venv/bin/activate

# 3. Install dependencies
pip install -r requirements.txt

# 4. Run the dashboard (or double-click Launch_Dashboard.bat on Windows)
streamlit run app.py
```

### Backfill Utility (Optional)
```bash
# Preview the scan plan without hitting the portal
python scripts/backfill_cse_07_09.py --batches 7,8,9 --dry-run

# Run the live backfill
python scripts/backfill_cse_07_09.py --batches 7,8,9
```

### Running Tests
```bash
pytest
```

---

## How `main` and `v2` Work Together

| Aspect | `main` Branch | `v2` Branch |
|---|---|---|
| **Storage** | Flat-file JSON (`saved_profiles.json`) | Relational SQLite WAL (`result_finder.db`) |
| **Primary Role** | Live scraping, `wkhtmltopdf` PDF mailing, 24/7 exam monitor | EduNexus analytics, multi-campus comparison, retake finder, ML GPA projection |
| **PDF Engine** | `wkhtmltopdf` + `pdfkit` (automated mailer) | Pure-Python `fpdf2` |
| **GitHub Actions** | `exam_monitor.yml` (every 10 min + grade backfill + sync to `v2`) | `portal_health.yml` (uptime & WAF check) |
| **Live App** | `fec-result-finder.streamlit.app` | `fec-result-analytics.streamlit.app` |

**Automated Cross-Branch Sync:**
1. `main`'s scheduled monitor detects newly published exams (or newly available subject grades for previously gradeless exams).
2. `exam_monitor/auto_pdf_mailer.py` scrapes results, mails PDFs to department heads, and writes `v2_sync_tasks.json`.
3. The workflow checks out `v2`, runs `python v2_auto_sync.py` (updating `result_finder.db` and `readd_notifications.json`), pushes to `origin/v2`, and returns to `main`.

---

## License & Credits

Licensed under the **MIT License** — see [LICENSE](LICENSE).

Developed by **[Fahim Faisal](https://www.linkedin.com/in/fahimfaisal09)**.
