# Result Finder PRO — Batch Scraping & Automated Exam Monitoring (`main`)

[![Python 3.10+](https://img.shields.io/badge/Python-3.10%2B-blue.svg)](https://www.python.org/)
[![Streamlit](https://img.shields.io/badge/Streamlit-1.30%2B-FF4B4B.svg)](https://streamlit.io/)
[![GitHub Actions](https://img.shields.io/badge/GitHub%20Actions-24%2F7%20Monitoring-2088FF.svg)](.github/workflows/exam_monitor.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)

**Result Finder PRO (`main`)** is a multi-threaded academic result scraper, live Streamlit viewer, PDF report generator, and 24/7 automated exam publication monitor for **Faridpur Engineering College (FEC)** (Constituent College of University of Dhaka).

Because the official [DUCMC portal](https://ducmc.du.ac.bd/) restricts queries to one student and one exam at a time, **`main`** automates batch acquisition, tracks new exam publications every 10 minutes via GitHub Actions, mails print-ready PDF packages to department heads, backfills deferred subject grades, and triggers cross-branch syncing into the **`v2`** EduNexus analytics database.

> **Branch Scope:** This repository operates with two active core branches:
> - **`main`** (this branch) — Live batch scraping, `wkhtmltopdf` PDF report mailing, and 24/7 GitHub Actions exam monitoring (`fec-result-finder.streamlit.app`).
> - **`v2`** — EduNexus analytics dashboard, SQLite WAL storage, multi-campus comparison, retake/improvement finder, and ML GPA projection (`fec-result-analytics.streamlit.app`).

---

## Key Features & Core Capabilities

### 1. Modular Scraping Engine (`scraper_core/`)
* **`scraper_core/network.py`**: Thread-safe keep-alive connection pooling (`KeepAlivePool`), cookie/stealth locking (`get_cookie_lock`, `get_stealth_lock`), retries, and Bangladesh time formatting (`get_bd_time`).
* **`scraper_core/parser.py`**: Program/session/exam discovery, HTML result parsing (`fetch_student_result`), exam classification (`classify_exams`), range parsing (`parse_range`), and multi-threaded batch scanning (`run_batch_scan_engine`, `worker_thread`).
* **`scraper_core/profiles.py`**: Flat-file roster management in `saved_profiles.json` (`BatchManager`) and metadata caching (`MetaCacheManager`).
* **`scraper_core/reports.py`**: Responsive HTML report generation for batch results (`generate_html_report`) and individual academic histories (`generate_transcript_report`).

### 2. Streamlit Web Dashboard (`app.py`, `pages/`)
* **Saved Profiles & Interactive Scan (`app.py`)**:
  * Run ad-hoc scans with main batch and senior re-add registration ranges.
  * Manage saved profiles (view student lists, rename, delete, and browse main vs. retake/other exams).
* **Results Viewer (`pages/results.py`)**: Parameter-driven live batch scraper rendering inline HTML reports with downloadable output.
* **Student Transcript (`pages/transcript.py`)**: Deep CLI-native scan across relevant sessions and exams for an individual student with downloadable transcript output.

### 3. Standalone CLI (`cli_scraper.py`)
Terminal interface for running batch scans and generating reports outside the web dashboard.

### 4. 24/7 Automated Exam Monitor & Deferred Grade Backfill (`exam_monitor/`, `.github/workflows/exam_monitor.yml`)
Runs every **10 minutes** on GitHub Actions (`ubuntu-22.04`, `concurrency: exam-monitor`):
1. **Fast Detection (`exam_monitor/monitor.py --check-only`)**: Lightweight check using only `requests` against `exam_monitor/known_exams.json` and `exam_monitor/pending_grades.json`.
2. **Heavy Dependencies (Only When Needed)**: Installs `wkhtmltopdf`, `xvfb`, `libfontconfig`, and `pdfkit` only when `new_exams == 'true'`.
3. **PDF Generation & Department Mailing (`exam_monitor/auto_pdf_mailer.py`)**:
   * Identifies matching FEC and non-FEC batch profiles (`identify_all_batches_for_exam`, `_is_fec_profile`).
   * Detects senior re-admitted students (`detect_readds_main_branch`).
   * Generates print-ready PDFs under `xvfb-run` and emails recipients configured in repository secrets.
4. **Deferred Grade Backfill (`auto_pdf_mailer.py --backfill`)**:
   * When an exam publishes initially without individual subject grades, it is tracked in `exam_monitor/pending_grades.json`.
   * Once grades appear on the portal, `check_pending_grades()` triggers `backfill_grades()` and queues a `grade_backfill` sync task for `v2`.
5. **Cross-Branch Sync to `v2`**:
   * Copies `v2_sync_tasks.json`, checks out `v2`, runs `python v2_auto_sync.py`, commits and pushes updated `result_finder.db` and `readd_notifications.json` to `origin/v2`, then returns to `main`.
6. **State Commit**: Commits updated `exam_monitor/known_exams.json`, `saved_profiles.json`, and `exam_monitor/pending_grades.json` on `main`.

| Department | Program ID | Primary Recipients |
|---|---|---|
| **Civil Engineering** | `12` | `RECEIVER_EMAIL` + `CIVIL_HEAD_EMAIL` |
| **Electrical & Electronic Engineering (EEE)** | `13` | `RECEIVER_EMAIL` + `EEE_HEAD_EMAIL` |
| **Computer Science & Engineering (CSE)** | `14` | `RECEIVER_EMAIL` + `CSE_HEAD_EMAIL` |

---

## How `main` and `v2` Work Together

| Aspect | `main` Branch | `v2` Branch |
|---|---|---|
| **Storage** | Flat-file JSON (`saved_profiles.json`) | Relational SQLite WAL (`result_finder.db`) |
| **Primary Role** | Live scraping, `wkhtmltopdf` PDF mailing, 24/7 exam monitor | EduNexus analytics, multi-campus comparison, retake finder, ML GPA projection |
| **PDF Engine** | `wkhtmltopdf` + `pdfkit` (automated mailer) | Pure-Python `fpdf2` |
| **GitHub Actions** | `exam_monitor.yml` (every 10 min + grade backfill + sync to `v2`) | `portal_health.yml` (uptime & WAF check) |
| **Live App** | `fec-result-finder.streamlit.app` | `fec-result-analytics.streamlit.app` |

---

## Repository Structure

```text
├── app.py                              # Streamlit dashboard entry point
├── cli_scraper.py                      # Standalone CLI scraper & engine entry point
├── saved_profiles.json                 # Flat-file batch roster storage
├── requirements.txt                    # Python deps (streamlit, starlette<1.0.0, pandas, requests)
├── college_logo.png & favicon.ico      # Branding assets
├── Launch_Dashboard.bat                # One-click Windows launcher
│
├── pages/
│   ├── results.py                      # Parameter-driven batch scan & report viewer
│   └── transcript.py                   # Individual student transcript deep scan
│
├── scraper_core/
│   ├── network.py                      # KeepAlivePool, locks, retries & BD timestamps
│   ├── parser.py                       # HTML extraction, exam classification & thread workers
│   ├── profiles.py                     # BatchManager & MetaCacheManager
│   └── reports.py                      # Batch & transcript HTML report generators
│
├── exam_monitor/
│   ├── monitor.py                      # Exam publication & pending-grade detector
│   ├── auto_pdf_mailer.py              # Multi-batch scraper, re-add detector, PDF mailer & backfill
│   ├── find_latest.py                  # Latest exam ID lookup helper
│   ├── sync_state.py                   # Monitor state reset/sync helper
│   ├── known_exams.json                # Tracked exam catalog per department
│   └── pending_grades.json             # Exams awaiting subject-grade publication
│
├── .github/workflows/
│   └── exam_monitor.yml                # 10-min monitor, grade backfill & v2 sync workflow
└── tests/
    └── test_exam_monitor_workflow.py   # Automated exam monitor workflow tests
```

---

## Installation & Setup

### Prerequisites
* Python 3.10 or higher
* `wkhtmltopdf` (only required for automated PDF generation in `exam_monitor/auto_pdf_mailer.py`)

```bash
# 1. Clone the repository (main branch)
git clone https://github.com/fahimfaisal570/Result-finder.git -b main
cd Result-finder

# 2. Create and activate a virtual environment
python -m venv .venv
# Windows PowerShell:
.\.venv\Scripts\Activate.ps1
# Linux / macOS:
source .venv/bin/activate

# 3. Install dependencies
pip install -r requirements.txt
```

### Launch Options
* **Streamlit Web Dashboard**: `streamlit run app.py` (or double-click `Launch_Dashboard.bat` on Windows)
* **Interactive CLI**: `python cli_scraper.py`

### GitHub Secrets (for Automation & Emailing)

| Secret Name | Description |
|---|---|
| `EMAIL_USER` | Gmail address for SMTP_SSL dispatch. |
| `EMAIL_PASS` | Gmail App Password. |
| `RECEIVER_EMAIL` | Default administrator notification email. |
| `CSE_HEAD_EMAIL` | CSE department head recipient. |
| `EEE_HEAD_EMAIL` | EEE department head recipient. |
| `CIVIL_HEAD_EMAIL` | Civil department head recipient. |

---

## Running Tests

```bash
python -m unittest tests/test_exam_monitor_workflow.py -v
```

---

## License & Credits

Licensed under the **MIT License** — see [LICENSE](LICENSE).

Developed by **[Fahim Faisal](https://www.linkedin.com/in/fahimfaisal09)**.
