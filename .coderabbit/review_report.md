# Code Rabbit Review Report
**Author:** Senior Review Agent (Code Rabbit Superpower)
**Target Branch / Commit:** `v2` / Dynamic Campus Headers & All-Campus Hierarchy Comparison PDF (Waves 22–26)

## Severity Breakdown
- 🔴 **Critical**: 0
- 🟡 **Major**: 0
- 🟢 **Minor**: 0
- 🔵 **Style/Info**: 1

## Findings

### 🔴 Critical
*None.* (Pre-implementation mitigations verified: `0.00 Promoted` ungraded portal artifacts excluded from Bottom-100 ranking into unranked notes while preserving genuine `0.00 Failed` / `Not Promoted` records; cross-campus `get_all_campus_exam_ranking` guards against 1-student stray guest profiles.)

### 🟡 Major
*None.* (Verified `fpdf2` ASCII/latin-1 safety, dynamic `col_spec` widths, `fec-row` highlight fill, and explicit `college_title` propagation across `results.py`, `transcript.py`, `app.py`, and `analytics.py`.)

### 🟢 Minor
*None.*

### 🔵 Style/Info
- **Note:** `DEFAULT_HIERARCHY_TIERS = (5, 10, 25, 50, 100)` dynamically clamps when cohort `N < 100` and flags middle-rank overlap when `N < 200`.

---
## Verification Summary
- **Tests:** `61/61` passed (`pytest -q`).
- **Syntax:** `py_compile` clean across `app.py`, `database.py`, `cli_scraper.py`, `pages/results.py`, `pages/transcript.py`, `pages/analytics.py`, `exam_monitor/auto_pdf_mailer.py`, and `tests/test_full_system.py`.
