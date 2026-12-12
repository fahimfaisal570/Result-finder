# EduNexus — Academic Intelligence & Predictive Analytics Platform (`v2`)

[![Python 3.10+](https://img.shields.io/badge/Python-3.10%2B-blue.svg)](https://www.python.org/)
[![Streamlit](https://img.shields.io/badge/Streamlit-1.30%2B-FF4B4B.svg)](https://streamlit.io/)
[![SQLite WAL](https://img.shields.io/badge/Database-SQLite%20WAL-003B57.svg)](https://www.sqlite.org/)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)

**EduNexus (`v2`)** is an academic analytics, multi-campus benchmarking, and predictive intelligence platform built for **Faridpur Engineering College (FEC)** and affiliated **University of Dhaka (DU) Engineering & Technology** colleges.

While the official university portal ([DUCMC](https://ducmc.du.ac.bd/)) restricts access to single-student, single-exam queries without historical aggregation, **EduNexus** transforms portal data into a normalized SQLite relational database. It recomputes credit-weighted True CGPA metrics locally, detects re-admitted students via subject fingerprinting, compares CSE cohorts across DU-affiliated campuses, and forecasts future academic performance using hybrid machine learning models.

---

## Key Features & Product Capabilities

### 1. Multi-Campus DU CSE Support & Interactive Campus Pills (`app.py`, `pages/results.py`)
* **Multi-College Coverage (Batches 07–09)**: Supports CSE cohorts across DU-affiliated engineering colleges alongside FEC's CSE, EEE, and Civil profiles, with backfilled datasets via [`scripts/backfill_cse_07_09.py`](scripts/backfill_cse_07_09.py).
* **Interactive Campus Pills & Filtering**: Filter saved profiles by campus using interactive pills, with natural ascending sorting for profile selectors and registration-number ascending sorting for student rosters.
* **Campus-Aware Student Scanning**: Enforces campus filtering when adding students to profiles, caches scan results across Streamlit reruns, and provides one-click **profile rescan** and **delete** controls.

### 2. Interactive 6-Tab Analytics Dashboard (`pages/analytics.py`)
* **Baseline Insight**: Current semester GPA distribution, batch mean/median, active student counts, honours roster, subject difficulty ranking, first-chance pass ratio, and subject grade breakdown (`A+` to `F`).
* **Trends**: Multi-semester GPA trajectories, median overlays, individual student spotlights, peak/valley/consistency classifications, and retake clearing success rates.
* **Advanced Patterns**: Subject variance analysis, strategic quadrant mapping (High Performers, Improvers, Declining, Specialists), performance personas, and Pearson correlation heatmaps for subject dependency.
* **Cube Pivot**: Interactive student-by-subject and subject-by-student transposed grade matrices for instant classroom inspection.
* **Clearing List**: Departmental clearing summary displaying GPA, CGPA, result status, retake count, and improvement count with one-click CSV export.
* **Campus Comparison**: Cross-campus cohort benchmarking for DU CSE batches (07–09) with preloaded batch profiles, auto-selected latest exam, boxplots with red whiskers, and `CGPA >= 3.5` / `CGPA < 3.0` cohort breakdown columns.

### 3. GPA Projection & Graduation Planner (`pages/gpa_projection.py`)
* **True CGPA Audit**: Compares official portal summaries against locally recomputed credit-weighted True CGPA.
* **Hybrid ML Forecasting (`ml_predictor.py`)**: Blends 1st-degree polynomial linear regression (`np.polyfit`) with Exponential Moving Average (EMA, α = 0.6) to forecast remaining semester GPAs and graduation CGPA with 95% confidence intervals.
* **Interactive Course Planner**: Per-course grade projection, elective selection, target CGPA calculator, and credit-cap enforcement.

### 4. Dedicated Pending Retake & Improvement Finder (`pages/pending_finder.py`)
A multi-stage search engine for department heads and academic advisors to track uncleared failures and improvement-eligible courses across batches:
* **Stage 1 — Batch Eligibility Filter**: Automatically scans department profiles to identify cohorts that completed the target semester.
* **Stage 2 — Database Candidate Extraction**: Filters students by exact grade point criteria (`GP < 2.0` for failing retakes vs `2.0 <= GP <= 2.75` for improvement candidates).
* **Stage 3 — Live Portal Verification (Concurrent Engine)**: Queries missing exam schedules and retake publications in real time and caches fresh records into SQLite.
* **Stage 4 — Special Retake Classification**: Differentiates regular retakes from Special Retakes and exports downloadable CSV reports.

### 5. Retake-Aware Credit Engine & Automated Sync (`database.py`, `v2_auto_sync.py`)
* **Granular Subject Schema**: Stores individual course grades, credit hours, and attempt timestamps using syllabus credit mappings from [`credit_mapping.json`](credit_mapping.json). Best recorded grades are used for effective CGPA while failed subjects remain tracked until cleared.
* **Re-Admitted Student Detection**: Compares candidate subject patterns against regular batch fingerprints (≥ 50% subject overlap and ≥ 70% credit load ratio) to detect re-admitted students and filter retake guests.
* **Pure-Python PDF Reports (`cli_scraper.py`)**: Generates downloadable PDF academic reports with `fpdf2` without external system browser or C-library dependencies.
* **Background Auto-Sync & Alerts (`v2_auto_sync.py`, `exam_monitor/`)**: Ingests automated scan tasks, updates re-admitted rosters in [`readd_notifications.json`](readd_notifications.json), and promotes provisional profiles when first results publish.

---

## Architecture & System Design

```text
                                +------------------------------+
                                | DUCMC Portal (ducmc.du.ac.bd)|
                                +---------------+--------------+
                                                |
                                                v
                                +---------------+--------------+
                                | cli_scraper.py (Requests)    |
                                +---------------+--------------+
                                                |
                                                v
                                +---------------+--------------+
                                | SQLite database.py (WAL)     |
                                | Storage: result_finder.db    |
                                +---------------+--------------+
                                                |
       +--------------------+-------------------+--------------------+--------------------+
       |                    |                   |                    |                    |
       v                    v                   v                    v                    v
 app.py (Dashboard)   pages/results.py    pages/transcript.py  pages/analytics.py   pages/pending_finder.py
 (Campus Pills &      (Batch Scraper &    (Student History)    (6 Analytics Tabs    (Retake/Impr Engine)
  Profile Manager)     Rescan/Delete)                           + Campus Compare)
                                                                     |
                                                                     v
                                                             pages/gpa_projection.py
                                                             + ml_predictor.py
                                                             (EMA + Polyfit)
```

---

## Database Model & Schema

The application uses SQLite in **Write-Ahead Logging (WAL)** mode with thread-local connections, busy timeouts, and idempotent schema migrations.

| Table | Primary Keys / Constraints | Description |
|---|---|---|
| `profiles` | `profile_name` | Batch metadata (campus, department, session, registration range, provisional flags). |
| `students` | `(profile_name, reg_no, sess_id)` | Student roster belonging to each batch profile, sorted by registration number. |
| `exam_results` | `(profile_name, reg_no, exam_id, sess_id)` | Exam summary metrics (GPA, CGPA, pass status, total points, credits). |
| `subject_grades` | `(profile_name, reg_no, exam_id, subject_code, sess_id)` | Granular course grade records (Grade Point, Letter Grade, Credit Hours). |
| `meta_cache` | `key` | Expiring key-value cache for portal exam catalogs and session metadata. |
| `scan_log` | `id` (Auto-increment) | Audit log for batch scan runs and sync execution. |

---

## Directory Structure & Core Modules

```text
├── app.py                          # EduNexus Streamlit entry point, campus pills & profile manager
├── cli_scraper.py                  # Multi-threaded portal scraping, parsing & fpdf2 PDF engine
├── database.py                     # SQLite schema (WAL), natural sorting & credit math
├── ml_predictor.py                 # Hybrid EMA + Polyfit grade forecasting model with 95% CI
├── ui_components.py                # Design tokens, CSS injection & reusable UI helpers
├── v2_auto_sync.py                 # Auto-sync worker for external monitor tasks
├── credit_mapping.json             # Department & semester course credit mappings
├── readd_notifications.json        # Persistent store for detected re-admitted students
├── requirements.txt                # Python dependencies
├── Launch_Dashboard.bat            # One-click Windows launch script
│
├── pages/
│   ├── analytics.py                # 6-tab analytics dashboard & Campus Comparison
│   ├── gpa_projection.py           # True CGPA audit & graduation GPA planner
│   ├── pending_finder.py           # Multi-stage retake & improvement search engine
│   ├── results.py                  # Live batch scanning, caching & profile rescan/delete UI
│   └── transcript.py               # Single-student multi-session academic transcript
│
├── exam_monitor/                   # Automated exam monitoring & PDF email alerts
├── scripts/
│   └── backfill_cse_07_09.py       # Multi-college DU CSE (07–09) backfill utility
│
└── tests/                          # Automated unit and integration test suite
    ├── test_database.py
    ├── test_exam_monitor_workflow.py
    ├── test_full_system.py
    ├── test_interactive_exam_dropdown.py
    └── test_ml_predictor.py
```

---

## Installation & Setup

### Prerequisites
* Python 3.10 or higher
* Git

### Step-by-Step Installation

```bash
# 1. Clone the repository and switch to v2 branch
git clone https://github.com/fahimfaisal570/Result-finder.git
cd Result-finder
git checkout v2

# 2. Create and activate a virtual environment
python -m venv .venv

# On Windows PowerShell:
.\.venv\Scripts\Activate.ps1

# On Linux/macOS:
source .venv/bin/activate

# 3. Install required dependencies
pip install -r requirements.txt
```

### Launching the Dashboard

```bash
streamlit run app.py
```
Alternatively, on Windows systems, double-click `Launch_Dashboard.bat`.

---

## Running Tests

```bash
pytest
```

---

## How `main` and `v2` Work Together

Both branches run in tandem:

| Feature / Aspect | `main` Branch | `v2` Branch |
|---|---|---|
| **Storage Backend** | Flat-file JSON (`saved_profiles.json`) | Relational Database (`result_finder.db` SQLite WAL) |
| **Primary Focus** | Live batch viewing, PDF reports, 24/7 Portal Watcher | EduNexus Analytics, Multi-Campus Comparison & ML Forecasting |
| **Deployed App** | `fec-result-finder.streamlit.app` | `fec-result-analytics.streamlit.app` |

---

## License & Credits

This project is licensed under the **MIT License** — see the [LICENSE](LICENSE) file for details.

Developed for academic excellence by **[Fahim Faisal](https://www.linkedin.com/in/fahimfaisal09)**.
