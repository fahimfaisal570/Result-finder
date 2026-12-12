"""
scripts/backfill_cse_07_09.py
-----------------------------
Discovers and backfills DU CSE (pro_id='14') batches 07, 08, and 09 for all
non-FEC campuses (MEC, NITER, SEC, SIMT, etc.) using iterative 1..2000 scanning
over the main session and 2 immediate senior sessions (for readds).

Never modifies FEC profiles. Exports non-FEC profile metadata to a JSON file
for syncing into main:saved_profiles.json.
"""
import argparse
import json
import os
import sqlite3
import sys
from collections import defaultdict

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import cli_scraper as cs
import database as db

BATCH_CONFIG = {
    7: {"sess": "20", "seniors": ["19", "18"], "fec_profile": "cse 07"},
    8: {"sess": "21", "seniors": ["20", "19"], "fec_profile": "cse 08"},
    9: {"sess": "22", "seniors": ["21", "20"], "fec_profile": "cse 09"},
}


def get_fec_main_exams(fec_profile: str) -> list[tuple[str, str]]:
    """Return [(exam_id, exam_name), ...] newest-first for an FEC reference profile."""
    with db.get_connection() as conn:
        rows = conn.execute(
            """
            SELECT er.exam_id, er.exam_name, COUNT(*) AS cnt
            FROM exam_results er
            WHERE er.profile_name = ?
              AND LOWER(er.exam_name) NOT LIKE '%retake%'
              AND LOWER(er.exam_name) NOT LIKE '%re-take%'
              AND LOWER(er.exam_name) NOT LIKE '%improvement%'
              AND LOWER(er.exam_name) NOT LIKE '%special%'
              AND LOWER(er.exam_name) NOT LIKE '%clearance%'
            GROUP BY er.exam_id, er.exam_name
            HAVING cnt >= 10
            ORDER BY CAST(er.exam_id AS INTEGER) DESC
            """,
            (fec_profile,),
        ).fetchall()
    return [(str(r[0]), str(r[1])) for r in rows]


def backfill_batch(batch_num: int, max_reg: int = 2000, num_threads: int = 25, dry_run: bool = False) -> dict:
    """Discover non-FEC CSE students for one batch and backfill their main exams."""
    cfg = BATCH_CONFIG[batch_num]
    main_sess = cfg["sess"]
    sessions_to_scan = [main_sess] + cfg["seniors"]
    main_exams = get_fec_main_exams(cfg["fec_profile"])
    if not main_exams:
        print(f"[Batch {batch_num:02d}] No reference main exams found for {cfg['fec_profile']}.")
        return {}

    probe_eid, probe_ename = main_exams[0]
    print(f"\n=== Batch {batch_num:02d} (sess {main_sess}, seniors {cfg['seniors']}) ===")
    print(f"Discovery exam: [{probe_eid}] {probe_ename} | Reg range: 1..{max_reg}")

    if dry_run:
        print(f"  [DRY-RUN] Would scan {max_reg * len(sessions_to_scan)} tasks, then {len(main_exams)-1} remaining exams.")
        return {}

    cs.fetch_programs_and_sessions()
    tasks = [(reg, sid, probe_eid) for sid in sessions_to_scan for reg in range(1, max_reg + 1)]
    raw_results = cs.run_batch_scan_engine(
        tasks=tasks,
        pro_id="14",
        exam_id=probe_eid,
        all_sessions=cs.SESSIONS_CACHE,
        target_college="all",
        num_threads=num_threads,
    )

    by_college = defaultdict(list)
    for r in raw_results:
        col_abbr = cs.college_to_initials(r.get("College", ""))
        if col_abbr not in ("MEC", "NITER", "SEC", "SIMT"):
            continue
        by_college[col_abbr].append(r)

    exported = {}
    for col_abbr, col_results in sorted(by_college.items()):
        profile_name = f"{col_abbr.lower()} cse {batch_num:02d}"
        # Deduplicate roster by (reg_no, sess_id)
        roster_map = {}
        for r in col_results:
            reg_no = int(r.get("Registration No", r.get("Reg", 0)))
            sid = str(r.get("_sess_id", main_sess))
            name = str(r.get("Name", "Unknown"))
            if reg_no > 0:
                roster_map[(reg_no, sid)] = name

        print(f"  [{col_abbr}] Discovered {len(roster_map)} student(s) -> saving '{profile_name}'")
        db.save_profile_and_results(
            profile_name, "14", main_sess, col_results, probe_eid, probe_ename, college=col_abbr
        )

        # Backfill remaining main exams strictly for this campus's discovered roster
        roster_tasks_base = [(reg, sid) for (reg, sid) in sorted(roster_map.keys())]
        for eid, ename in main_exams[1:]:
            exam_tasks = [(reg, sid, eid) for reg, sid in roster_tasks_base]
            ex_res = cs.run_batch_scan_engine(
                tasks=exam_tasks,
                pro_id="14",
                exam_id=eid,
                all_sessions=cs.SESSIONS_CACHE,
                target_college=col_abbr,
                num_threads=min(num_threads, max(1, len(exam_tasks))),
            )
            if ex_res:
                db.save_exam_analytics_only(profile_name, eid, ename, ex_res)
                print(f"    [{col_abbr}] Exam [{eid}] saved ({len(ex_res)} records)")

        exported[profile_name] = {
            "pro_id": "14",
            "sess_id": main_sess,
            "college": col_abbr,
            "is_provisional": False,
            "batch_source": "portal",
            "regs": [[reg, sid, name] for (reg, sid), name in sorted(roster_map.items())],
        }

    return exported


def main():
    parser = argparse.ArgumentParser(description="Backfill DU non-FEC CSE batches 07-09.")
    parser.add_argument("--batches", default="7,8,9", help="Comma-separated batch numbers (default: 7,8,9)")
    parser.add_argument("--max-reg", type=int, default=2000, help="Max numeric reg_no to scan (default: 2000)")
    parser.add_argument("--threads", type=int, default=25, help="Scraper thread count (default: 25)")
    parser.add_argument("--dry-run", action="store_true", help="Print plan without hitting portal")
    parser.add_argument("--export-json", default="non_fec_profiles_07_09.json", help="Output JSON for main branch sync")
    args = parser.parse_args()

    batches = [int(b.strip()) for b in args.batches.split(",") if b.strip()]
    all_exported = {}
    for b in batches:
        all_exported.update(backfill_batch(b, max_reg=args.max_reg, num_threads=args.threads, dry_run=args.dry_run))

    if all_exported and not args.dry_run:
        out_path = os.path.join(ROOT, args.export_json)
        with open(out_path, "w", encoding="utf-8") as f:
            json.dump(all_exported, f, indent=2)
        print(f"\nExported {len(all_exported)} non-FEC profile(s) to {out_path}")


if __name__ == "__main__":
    main()
