"""
database.py — Result Finder SQLite Layer
ACID-safe, idempotent, retake-aware.
All writes use INSERT OR REPLACE or explicit DELETE+INSERT to prevent duplicates.
"""
import sqlite3
import json
import os
import time
import logging
import re
from collections import defaultdict
import threading
import statistics
from functools import lru_cache

logger = logging.getLogger(__name__)

# --- Database Configuration ---
DB_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "result_finder.db")
CREDIT_MAP_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "credit_mapping.json")



# Load Credit Mapping if exists
_credit_map = {}
if os.path.exists(CREDIT_MAP_PATH):
    try:
        with open(CREDIT_MAP_PATH, 'r') as f:
            _credit_map = json.load(f)
    except (json.JSONDecodeError, OSError) as e:
        logger.warning("Failed to load credit mapping from %s: %s", CREDIT_MAP_PATH, e)

DU_COLLEGES = {
    "FEC": "Faridpur Engineering College",
    "MEC": "Mymensingh Engineering College",
    "NITER": "National Institute of Textile Engineering and Research",
    "SEC": "Shyamoli Engineering College",
    "SIMT": "Saic Institute of Management and Technology",
}


def resolve_college_full_name(college_code: str = None, profile_name: str = None, profiles: dict = None) -> str:
    """Resolve full institution name from an abbreviation, profile dict, or profile name."""
    code = str(college_code or "").strip().upper()
    if not code and profile_name:
        if profiles and profile_name in profiles:
            code = str(profiles[profile_name].get("college") or "").strip().upper()
        if not code:
            low = str(profile_name).strip().lower()
            for abbr in DU_COLLEGES:
                if abbr != "FEC" and low.startswith(abbr.lower() + " "):
                    code = abbr
                    break
            if not code:
                code = "FEC"
    if code in DU_COLLEGES:
        return DU_COLLEGES[code]
    return code or DU_COLLEGES["FEC"]


def get_dept_from_profile(profile_name: str) -> str:
    """Map profile names like 'cse 09' or 'eee 09' to PDF department keys."""
    p = str(profile_name).lower()
    if 'cse' in p: return "CSE"
    if 'eee' in p: return "EEE"
    if 'civil' in p: return "Civil"
    return "CSE" # Default fallback

def get_subject_credits(subject_code: str, profile_name: str, exam_name: str = None) -> float:
    """Lookup credits from the nested PDF mapping with semester-aware override support."""
    code = str(subject_code).strip().upper().replace(' ', '-')
    dept = get_dept_from_profile(profile_name)
    
    # 1. Semester-aware hard overrides for multi-part subjects (like Thesis)
    if code == "CE-700" and exam_name:
        if "2nd Semester" in exam_name:
            return 3.0
        if "1st Semester" in exam_name:
            return 1.5

    # 2. Check for specific Exam Overrides first
    if exam_name:
        overrides = _credit_map.get("Overrides", {})
        # Try to find a match in the exam name
        for exam_key, subjects in overrides.items():
            if exam_key in exam_name:
                if code in subjects:
                    return subjects[code]
    
    # 3. Check the standard department bucket
    dept_map = _credit_map.get(dept, {})
    if code in dept_map:
        return dept_map[code]
    
    # 5. Global Fallback Policy
    # We NO LONGER default to 3.0. Returning None allows the caller
    # to detect missing mappings and fall back to portal data if needed.
    return None
_thread_local = threading.local()

def get_connection():
    """Returns a local SQLite database connection from a thread-local pool."""
    conns = getattr(_thread_local, 'conns', {})
    conn = conns.get(DB_PATH)
    if conn is None:
        conn = sqlite3.connect(DB_PATH, timeout=30.0, check_same_thread=False)
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("PRAGMA busy_timeout = 30000")
        conns[DB_PATH] = conn
        _thread_local.conns = conns
    return conn



def ensure_database_indices(conn):
    """Creates optimized compound indices on major query and lookup keys to eliminate full table scans."""
    indices = [
        "CREATE INDEX IF NOT EXISTS idx_subject_grades_lookup ON subject_grades(profile_name, reg_no, sess_id)",
        "CREATE INDEX IF NOT EXISTS idx_exam_results_lookup ON exam_results(profile_name, reg_no, sess_id)",
        "CREATE INDEX IF NOT EXISTS idx_students_lookup ON students(profile_name, reg_no, sess_id)",
        "CREATE INDEX IF NOT EXISTS idx_subject_grades_exam ON subject_grades(profile_name, exam_id)",
        "CREATE INDEX IF NOT EXISTS idx_exam_results_exam ON exam_results(profile_name, exam_id)",
    ]
    for sql in indices:
        try:
            conn.execute(sql)
        except sqlite3.OperationalError:
            pass


def init_db():
    """Create base schema (v1 tables) — safe to call on every startup."""
    with get_connection() as conn:
        conn.execute("PRAGMA journal_mode = WAL")
        conn.executescript("""
            CREATE TABLE IF NOT EXISTS profiles (
                name     TEXT PRIMARY KEY,
                pro_id   TEXT NOT NULL,
                sess_id  TEXT,
                timestamp REAL,
                college  TEXT NOT NULL DEFAULT 'FEC'
            );

            CREATE TABLE IF NOT EXISTS students (
                id           INTEGER PRIMARY KEY AUTOINCREMENT,
                profile_name TEXT NOT NULL,
                reg_no       INTEGER NOT NULL,
                name         TEXT,
                sess_id      TEXT,
                FOREIGN KEY(profile_name) REFERENCES profiles(name) ON DELETE CASCADE,
                UNIQUE(profile_name, reg_no)
            );

            CREATE TABLE IF NOT EXISTS exam_results (
                id            INTEGER PRIMARY KEY AUTOINCREMENT,
                profile_name  TEXT NOT NULL,
                reg_no        INTEGER NOT NULL,
                exam_id       TEXT NOT NULL,
                exam_name     TEXT,
                result_status TEXT,
                gpa          REAL DEFAULT 0.0,
                cgpa          REAL DEFAULT 0.0,
                raw_json      TEXT,
                FOREIGN KEY(profile_name) REFERENCES profiles(name) ON DELETE CASCADE,
                UNIQUE(profile_name, reg_no, exam_id)
            );

            CREATE TABLE IF NOT EXISTS meta_cache (
                key       TEXT PRIMARY KEY,
                value     TEXT NOT NULL,
                cached_at REAL NOT NULL
            );
        """)
        conn.commit()
        ensure_database_indices(conn)
        conn.commit()


def migrate_schema_v2():
    """
    Idempotent migration to v2:
    - Adds subject_grades table (per-subject, per-exam, per-student)
    - Adds scan_log table (tracks when each profile+exam was last auto-scanned)
    - Drops duplicate rows from legacy data before the UNIQUE constraint was added
    """
    with get_connection() as conn:
        cur = conn.cursor()

        # --- subject_grades ---
        cur.execute("""
            CREATE TABLE IF NOT EXISTS subject_grades (
                id           INTEGER PRIMARY KEY AUTOINCREMENT,
                profile_name TEXT NOT NULL,
                reg_no       INTEGER NOT NULL,
                exam_id      TEXT NOT NULL,
                subject_code TEXT NOT NULL,
                subject_name TEXT,
                grade_point  REAL DEFAULT 0.0,
                credit_hours REAL DEFAULT 3.0,
                FOREIGN KEY(profile_name) REFERENCES profiles(name) ON DELETE CASCADE,
                UNIQUE(profile_name, reg_no, subject_code, exam_id)
            )
        """)

        # --- scan_log ---
        cur.execute("""
            CREATE TABLE IF NOT EXISTS scan_log (
                profile_name  TEXT NOT NULL,
                exam_id       TEXT NOT NULL,
                scanned_at    REAL NOT NULL,
                student_count INTEGER DEFAULT 0,
                PRIMARY KEY(profile_name, exam_id)
            )
        """)

        # --- De-duplicate legacy exam_results rows (keep lowest id per unique key) ---
        cur.execute("""
            DELETE FROM exam_results
            WHERE id NOT IN (
                SELECT MIN(id)
                FROM exam_results
                GROUP BY profile_name, reg_no, exam_id
            )
        """)

        # --- De-duplicate legacy students rows ---
        cur.execute("""
            DELETE FROM students
            WHERE id NOT IN (
                SELECT MIN(id)
                FROM students
                GROUP BY profile_name, reg_no, sess_id
            )
        """)

        conn.commit()
        logger.info("Schema v2 migration complete.")


def migrate_schema_v3():
    """
    Idempotent migration to v3:
    - Adds portal_gpa to exam_results for shadow auditing.
    - Adds portal_cgpa to exam_results for shadow auditing.
    """
    with get_connection() as conn:
        # PRAGMA table_info returns (id, name, type, notnull, dflt_value, pk)
        cur = conn.execute("PRAGMA table_info(exam_results)")
        cols = [row[1] for row in cur.fetchall()]
        
        if 'portal_gpa' not in cols:
            conn.execute("ALTER TABLE exam_results ADD COLUMN portal_gpa REAL")
            logger.info("Added portal_gpa column to exam_results.")
        
        if 'portal_cgpa' not in cols:
            conn.execute("ALTER TABLE exam_results ADD COLUMN portal_cgpa REAL")
            logger.info("Added portal_cgpa column to exam_results.")
            
        conn.commit()


def migrate_schema_v4():
    """
    Idempotent migration to v4:
    - Adds sess_id to exam_results and subject_grades tables.
    - Recreates students, exam_results, and subject_grades with updated
      UNIQUE constraints that include sess_id, allowing two students
      with the same reg_no but different sessions in the same profile.
    """
    with get_connection() as conn:
        conn.execute("PRAGMA foreign_keys = OFF")

        # --- Add sess_id column to exam_results if missing ---
        er_cols = [r[1] for r in conn.execute("PRAGMA table_info(exam_results)").fetchall()]
        if 'sess_id' not in er_cols:
            conn.execute("ALTER TABLE exam_results ADD COLUMN sess_id TEXT NOT NULL DEFAULT 'AUTO'")
            # Backfill sess_id from students table
            conn.execute("""
                UPDATE exam_results
                SET sess_id = COALESCE(
                    (SELECT s.sess_id FROM students s
                     WHERE s.profile_name = exam_results.profile_name
                       AND s.reg_no = exam_results.reg_no
                     LIMIT 1),
                    'AUTO'
                )
                WHERE sess_id = 'AUTO'
            """)

        # --- Add sess_id column to subject_grades if missing ---
        sg_cols = [r[1] for r in conn.execute("PRAGMA table_info(subject_grades)").fetchall()]
        if 'sess_id' not in sg_cols:
            conn.execute("ALTER TABLE subject_grades ADD COLUMN sess_id TEXT NOT NULL DEFAULT 'AUTO'")
            conn.execute("""
                UPDATE subject_grades
                SET sess_id = COALESCE(
                    (SELECT s.sess_id FROM students s
                     WHERE s.profile_name = subject_grades.profile_name
                       AND s.reg_no = subject_grades.reg_no
                     LIMIT 1),
                    'AUTO'
                )
                WHERE sess_id = 'AUTO'
            """)

        # --- Recreate students with UNIQUE(profile_name, reg_no, sess_id) ---
        students_sql = conn.execute(
            "SELECT sql FROM sqlite_master WHERE type='table' AND name='students'"
        ).fetchone()[0]
        if 'UNIQUE(profile_name, reg_no, sess_id)' not in students_sql:
            conn.execute("""
                CREATE TABLE students_v4 (
                    id           INTEGER PRIMARY KEY AUTOINCREMENT,
                    profile_name TEXT NOT NULL,
                    reg_no       INTEGER NOT NULL,
                    name         TEXT,
                    sess_id      TEXT NOT NULL DEFAULT 'AUTO',
                    FOREIGN KEY(profile_name) REFERENCES profiles(name) ON DELETE CASCADE,
                    UNIQUE(profile_name, reg_no, sess_id)
                )
            """)
            conn.execute("""
                INSERT OR IGNORE INTO students_v4 (id, profile_name, reg_no, name, sess_id)
                SELECT id, profile_name, reg_no, name, COALESCE(NULLIF(sess_id,''), 'AUTO') FROM students
            """)
            conn.execute("DROP TABLE students")
            conn.execute("ALTER TABLE students_v4 RENAME TO students")

        # --- Recreate exam_results with UNIQUE(profile_name, reg_no, exam_id, sess_id) ---
        er_sql = conn.execute(
            "SELECT sql FROM sqlite_master WHERE type='table' AND name='exam_results'"
        ).fetchone()[0]
        if 'UNIQUE(profile_name, reg_no, exam_id, sess_id)' not in er_sql:
            conn.execute("""
                CREATE TABLE exam_results_v4 (
                    id            INTEGER PRIMARY KEY AUTOINCREMENT,
                    profile_name  TEXT NOT NULL,
                    reg_no        INTEGER NOT NULL,
                    exam_id       TEXT NOT NULL,
                    exam_name     TEXT,
                    result_status TEXT,
                    gpa          REAL DEFAULT 0.0,
                    cgpa          REAL DEFAULT 0.0,
                    raw_json      TEXT,
                    portal_gpa   REAL,
                    portal_cgpa   REAL,
                    sess_id       TEXT NOT NULL DEFAULT 'AUTO',
                    FOREIGN KEY(profile_name) REFERENCES profiles(name) ON DELETE CASCADE,
                    UNIQUE(profile_name, reg_no, exam_id, sess_id)
                )
            """)
            conn.execute("""
                INSERT OR IGNORE INTO exam_results_v4
                SELECT id, profile_name, reg_no, exam_id, exam_name, result_status,
                       gpa, cgpa, raw_json, portal_gpa, portal_cgpa,
                       COALESCE(NULLIF(sess_id,''), 'AUTO')
                FROM exam_results
            """)
            conn.execute("DROP TABLE exam_results")
            conn.execute("ALTER TABLE exam_results_v4 RENAME TO exam_results")

        # --- Recreate subject_grades with UNIQUE(profile_name, reg_no, subject_code, exam_id, sess_id) ---
        sg_sql = conn.execute(
            "SELECT sql FROM sqlite_master WHERE type='table' AND name='subject_grades'"
        ).fetchone()[0]
        if 'UNIQUE(profile_name, reg_no, subject_code, exam_id, sess_id)' not in sg_sql:

            conn.execute("""
                CREATE TABLE subject_grades_v4 (
                    id           INTEGER PRIMARY KEY AUTOINCREMENT,
                    profile_name TEXT NOT NULL,
                    reg_no       INTEGER NOT NULL,
                    exam_id      TEXT NOT NULL,
                    subject_code TEXT NOT NULL,
                    subject_name TEXT,
                    grade_point  REAL DEFAULT 0.0,
                    credit_hours REAL DEFAULT 3.0,
                    sess_id      TEXT NOT NULL DEFAULT 'AUTO',
                    FOREIGN KEY(profile_name) REFERENCES profiles(name) ON DELETE CASCADE,
                    UNIQUE(profile_name, reg_no, subject_code, exam_id, sess_id)
                )
            """)
            conn.execute("""
                INSERT OR IGNORE INTO subject_grades_v4
                SELECT id, profile_name, reg_no, exam_id, subject_code, subject_name,
                       grade_point, credit_hours,
                       COALESCE(NULLIF(sess_id,''), 'AUTO')
                FROM subject_grades
            """)
            conn.execute("DROP TABLE subject_grades")
            conn.execute("ALTER TABLE subject_grades_v4 RENAME TO subject_grades")

        conn.execute("PRAGMA foreign_keys = ON")
        ensure_database_indices(conn)
        conn.commit()
        logger.info("Schema v4 migration complete.")


# ---------------------------------------------------------------------------
# Core Upsert Helpers (idempotent — safe to call multiple times)
# ---------------------------------------------------------------------------

def _parse_gp(value) -> float:
    try:
        val = float(value)
        # Multi-layered safeguard: Cap at 4.0 to prevent marks/corrupted data from inflating GPA
        return min(val, 4.0) if val > 0 else 0.0
    except (TypeError, ValueError):
        return 0.0


def upsert_subject_grades(profile_name: str, reg_no: int, exam_id: str, subjects: list, exam_name: str = None, statement_list: list = None, sess_id: str = 'AUTO'):
    """
    Insert or replace individual subject grades.
    Includes 'Syllabus-Aware' failure inference.
    """
    # 1. Normalize all incoming codes to DEPT-XXXX
    for s in subjects:
        if s.get('code'):
            s['code'] = str(s['code']).strip().upper().replace(' ', '-')

    scraped_codes = {s['code'] for s in subjects if s.get('code')}
    
    # Identify "Hidden Failures" (In syllabus but not in scrape)
    # CRITICAL: We only infer failure if the subject was found in OTHER students in THIS scan.
    # This prevents mapping subjects from different semesters (e.g. EEE 2101 vs EEE 2109).
    if len(subjects) >= 2:
        # Get common subjects for this specific exam_id & profile to avoid semester bleeding
        with get_connection() as conn:
            common_cur = conn.execute("""
                SELECT subject_code, subject_name, COUNT(*) as occurs
                FROM subject_grades
                WHERE profile_name=? AND exam_id=?
                GROUP BY subject_code
                HAVING occurs >= 3
            """, (profile_name, exam_id))
            exam_subjects = {row[0]: row[1] for row in common_cur.fetchall()}

        for code, name in exam_subjects.items():
            if code not in scraped_codes:
                subjects.append({
                    'code': code,
                    'name': name, # Use the actual name found in other students
                    'grade': 'F', 'gp': 0.0, 'is_inferred': True
                })

    _sess = sess_id or 'AUTO'
    sql = """
        INSERT OR REPLACE INTO subject_grades
        (profile_name, reg_no, exam_id, subject_code, subject_name, grade_point, credit_hours, sess_id)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
    """
    
    for s in subjects:
        code = str(s.get('code', '')).strip().upper().replace(' ', '-')
        if not code: continue
        subj_name = str(s.get('name', '')).strip()
        gp = _parse_gp(s.get('gp', 0))
        ch = get_subject_credits(code, profile_name, exam_name)
        params = (profile_name, reg_no, exam_id, code, subj_name, gp, ch, _sess)
        
        if statement_list is not None:
            statement_list.append((sql, params))
        else:
            with get_connection() as conn:
                conn.execute(sql, params)


def upsert_exam_result(profile_name: str, res: dict, exam_id: str, exam_name: str, statement_list: list = None, sess_id: str = 'AUTO'):
    """
    Verified Source of Truth: Calculates GPA locally using verified credits.
    Stores the portal value in 'portal_gpa' for background auditing.
    """
    reg_no = int(res.get('Registration No', res.get('Reg', 0)))
    raw_gpa_str = str(res.get('GPA', res.get('SGPA', '-'))).strip()
    raw_cgpa_str = str(res.get('CGPA', '-')).strip()
    
    # Shadow values (what the website claims)
    portal_gpa = _parse_gp(raw_gpa_str)
    portal_cgpa = _parse_gp(raw_cgpa_str)
    
    status = str(res.get('Result', res.get('Overall Result', 'Unknown')))
    subjects = res.get('Subjects', [])

    # Local Verification Logic: Calculate GPA from our mapping
    gpa = 0.0
    tc = 0.0
    is_mapping_incomplete = False
    
    if subjects:
        tp = 0.0
        for s in subjects:
            code = str(s.get('code', '')).strip().upper().replace(' ', '-')
            gp = _parse_gp(s.get('gp', 0))
            ch = get_subject_credits(code, profile_name, exam_name)
            
            if ch is None:
                is_mapping_incomplete = True
                logger.warning(f"Unknown subject observed: {code} in {profile_name}. Calibration needed.")
                break
            tp += gp * ch
            tc += ch
        
        if not is_mapping_incomplete and tc > 0:
            gpa = round(tp / tc, 2)
            
            # Shadow Audit: Logging drift between local math and portal math
            if raw_gpa_str not in ['-', '', 'None'] and abs(gpa - portal_gpa) > 0.01:
                logger.warning(f"Credit Drift Detected [Reg {reg_no} | {profile_name}]: Portal says {portal_gpa}, We calculated {gpa}.")
        else:
            # Fallback to portal GPA IF we can't calculate it locally (mapping missing)
            gpa = portal_gpa
    else:
        # Fallback if no subjects list was extracted at all
        gpa = portal_gpa

    # CGPA remains primarily portal-sourced as it requires multi-exam history
    cgpa = portal_cgpa

    _sess = sess_id or 'AUTO'
    sql = """
        INSERT OR REPLACE INTO exam_results
            (profile_name, reg_no, exam_id, exam_name, result_status, gpa, cgpa, portal_gpa, portal_cgpa, raw_json, sess_id)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
    """
    params = (profile_name, reg_no, exam_id, exam_name, status, gpa, cgpa, portal_gpa, portal_cgpa, json.dumps(res), _sess)

    if statement_list is not None:
        statement_list.append((sql, params))
    else:
        with get_connection() as conn:
            conn.execute(sql, params)

    # Now upsert subject grades
    upsert_subject_grades(profile_name, reg_no, exam_id, subjects, exam_name, statement_list, sess_id=_sess)


def upsert_student(profile_name: str, reg_no: int, name: str, sess_id: str, statement_list: list = None):
    """Idempotent student upsert — keyed by (profile_name, reg_no, sess_id)."""
    sess_id = sess_id or 'AUTO'
    sql = """
        INSERT INTO students (profile_name, reg_no, name, sess_id)
        VALUES (?, ?, ?, ?)
        ON CONFLICT(profile_name, reg_no, sess_id) DO UPDATE SET name=excluded.name
    """
    params = (profile_name, reg_no, name, sess_id)
    if statement_list is not None:
        statement_list.append((sql, params))
    else:
        with get_connection() as conn:
            conn.execute(sql, params)


def update_scan_log(profile_name: str, exam_id: str, student_count: int, statement_list: list = None):
    sql = """
        INSERT OR REPLACE INTO scan_log (profile_name, exam_id, scanned_at, student_count)
        VALUES (?, ?, ?, ?)
    """
    params = (profile_name, exam_id, time.time(), student_count)
    if statement_list is not None:
        statement_list.append((sql, params))
    else:
        with get_connection() as conn:
            conn.execute(sql, params)



def should_rescan(profile_name: str, exam_id: str, interval_minutes: int) -> bool:
    """Return True if this exam hasn't been scanned within interval_minutes."""
    with get_connection() as conn:
        cur = conn.execute(
            "SELECT scanned_at FROM scan_log WHERE profile_name=? AND exam_id=?",
            (profile_name, exam_id)
        )
        row = cur.fetchone()
        if row is None:
            return True
        return (time.time() - row[0]) >= (interval_minutes * 60)


def save_profile_and_results(profile_name: str, pro_id: str, sess_id: str,
                              results_list: list, exam_id: str, exam_name: str,
                              college: str = "FEC"):
    """
    Saves a newly scraped batch as a new profile.
    Uses BATCHING for cloud performance.
    """
    college_norm = (college or "FEC").strip().upper()
    stmts = []
    stmts.append((
        "INSERT OR REPLACE INTO profiles (name, pro_id, sess_id, timestamp, is_provisional, batch_source, college) VALUES (?, ?, ?, ?, 0, 'portal', ?)",
        (profile_name, pro_id, sess_id, time.time(), college_norm)
    ))

    for res in results_list:
        reg_no = int(res.get('Registration No', res.get('Reg', 0)))
        student_name = str(res.get('Name', res.get('Student Name', 'Unknown')))
        student_sess = str(res.get('_sess_id', sess_id))
        upsert_student(profile_name, reg_no, student_name, student_sess, stmts)
        upsert_exam_result(profile_name, res, exam_id, exam_name, stmts, sess_id=student_sess)

    update_scan_log(profile_name, exam_id, len(results_list), stmts)

    with get_connection() as conn:
        if hasattr(conn, 'batch'):
            conn.batch(stmts)
        else:
            # Fallback for sqlite3 (sequential)
            for sql, params in stmts:
                conn.execute(sql, params)
    return True


def save_or_merge_campus_profile(profile_name: str, pro_id: str, sess_id: str,
                                 results_list: list, exam_id: str, exam_name: str,
                                 college: str = "FEC") -> str:
    """Create a new campus profile or safely merge students/results into an existing one (avoids ON DELETE CASCADE)."""
    if not profile_exists(profile_name):
        save_profile_and_results(profile_name, pro_id, sess_id, results_list, exam_id, exam_name, college=college)
        return "created"

    stmts = []
    for res in results_list:
        reg_no = int(res.get('Registration No', res.get('Reg', 0)))
        student_name = str(res.get('Name', res.get('Student Name', 'Unknown')))
        student_sess = str(res.get('_sess_id', sess_id))
        if reg_no > 0:
            upsert_student(profile_name, reg_no, student_name, student_sess, stmts)
    with get_connection() as conn:
        if hasattr(conn, 'batch'):
            conn.batch(stmts)
        else:
            for sql, params in stmts:
                conn.execute(sql, params)
    save_exam_analytics_only(profile_name, exam_id, exam_name, results_list)
    return "merged"


def export_profiles_bundle(profile_names: list[str]) -> dict:
    """Serialize selected profiles and all their students/exams/grades/scan_log rows into a JSON-safe dict."""
    names = [str(n).strip() for n in (profile_names or []) if str(n).strip()]
    if not names:
        return {"version": 1, "exported_at": time.time(), "profiles": [], "students": [], "exam_results": [], "subject_grades": [], "scan_log": []}
    ph = ",".join("?" * len(names))
    with get_connection() as conn:
        profiles = conn.execute(
            f"SELECT name, pro_id, sess_id, timestamp, COALESCE(is_provisional, 0), COALESCE(batch_source, 'portal'), COALESCE(college, 'FEC') FROM profiles WHERE name IN ({ph})",
            names
        ).fetchall()
        students = conn.execute(
            f"SELECT profile_name, reg_no, name, COALESCE(sess_id, 'AUTO'), COALESCE(is_archived, 0) FROM students WHERE profile_name IN ({ph})",
            names
        ).fetchall()
        exam_results = conn.execute(
            f"SELECT profile_name, reg_no, exam_id, exam_name, result_status, gpa, cgpa, raw_json, portal_gpa, portal_cgpa, COALESCE(sess_id, 'AUTO') FROM exam_results WHERE profile_name IN ({ph})",
            names
        ).fetchall()
        subject_grades = conn.execute(
            f"SELECT profile_name, reg_no, exam_id, subject_code, subject_name, grade_point, credit_hours, COALESCE(sess_id, 'AUTO') FROM subject_grades WHERE profile_name IN ({ph})",
            names
        ).fetchall()
        scan_log = conn.execute(
            f"SELECT profile_name, exam_id, scanned_at, student_count FROM scan_log WHERE profile_name IN ({ph})",
            names
        ).fetchall()
    return {
        "version": 1,
        "exported_at": time.time(),
        "profiles": [list(r) for r in profiles],
        "students": [list(r) for r in students],
        "exam_results": [list(r) for r in exam_results],
        "subject_grades": [list(r) for r in subject_grades],
        "scan_log": [list(r) for r in scan_log],
    }


def import_profiles_bundle(bundle: dict) -> dict[str, str]:
    """Idempotently merge an exported profiles bundle into the local SQLite database."""
    if not isinstance(bundle, dict) or not isinstance(bundle.get("profiles"), list):
        raise ValueError("Invalid sync bundle format.")
    status_map = {}
    with get_connection() as conn:
        for row in bundle.get("profiles", []):
            p_name = str(row[0])
            exists = conn.execute("SELECT 1 FROM profiles WHERE LOWER(name) = LOWER(?)", (p_name.strip(),)).fetchone() is not None
            if not exists:
                conn.execute(
                    "INSERT INTO profiles (name, pro_id, sess_id, timestamp, is_provisional, batch_source, college) VALUES (?, ?, ?, ?, ?, ?, ?)",
                    tuple(row[:7])
                )
                status_map[p_name] = "created"
            else:
                status_map[p_name] = "merged"

        for row in bundle.get("students", []):
            conn.execute(
                """INSERT INTO students (profile_name, reg_no, name, sess_id, is_archived)
                   VALUES (?, ?, ?, ?, ?)
                   ON CONFLICT(profile_name, reg_no, sess_id) DO UPDATE SET
                       name=excluded.name, is_archived=excluded.is_archived""",
                tuple(row[:5])
            )
        for row in bundle.get("exam_results", []):
            conn.execute(
                """INSERT OR REPLACE INTO exam_results
                   (profile_name, reg_no, exam_id, exam_name, result_status, gpa, cgpa, raw_json, portal_gpa, portal_cgpa, sess_id)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                tuple(row[:11])
            )
        for row in bundle.get("subject_grades", []):
            conn.execute(
                """INSERT OR REPLACE INTO subject_grades
                   (profile_name, reg_no, exam_id, subject_code, subject_name, grade_point, credit_hours, sess_id)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                tuple(row[:8])
            )
        for row in bundle.get("scan_log", []):
            conn.execute(
                "INSERT OR REPLACE INTO scan_log (profile_name, exam_id, scanned_at, student_count) VALUES (?, ?, ?, ?)",
                tuple(row[:4])
            )
        conn.commit()
    return status_map


def save_provisional_profile(profile_name: str, pro_id: str, sess_id: str,
                             reg_list: list, batch_source: str = 'manual',
                             college: str = "FEC"):
    """
    Creates a batch profile from a student roster WITHOUT requiring exam results.
    reg_list: list of reg_nos (int) or (reg_no, name) tuples.
    Students get name='Unknown' if name not provided.
    """
    college_norm = (college or "FEC").strip().upper()
    stmts = []
    stmts.append((
        """INSERT OR REPLACE INTO profiles 
           (name, pro_id, sess_id, timestamp, is_provisional, batch_source, college) 
           VALUES (?, ?, ?, ?, 1, ?, ?)""",
        (profile_name, pro_id, sess_id, time.time(), batch_source, college_norm)
    ))
    for item in reg_list:
        if isinstance(item, (list, tuple)) and len(item) >= 2:
            reg_no, name = int(item[0]), str(item[1])
        elif isinstance(item, (list, tuple)):
            reg_no, name = int(item[0]), 'Unknown'
        else:
            reg_no, name = int(item), 'Unknown'
        upsert_student(profile_name, reg_no, name, sess_id, stmts)

    with get_connection() as conn:
        for sql, params in stmts:
            conn.execute(sql, params)
    return True


def promote_provisional_profile(profile_name: str):
    """Clears the provisional flag after exam results are successfully ingested."""
    with get_connection() as conn:
        conn.execute(
            "UPDATE profiles SET is_provisional=0, batch_source='portal' WHERE name=?",
            (profile_name,)
        )
        conn.commit()
    logger.info("Promoted provisional profile '%s' to full.", profile_name)


def save_exam_analytics_only(profile_name: str, exam_id: str, exam_name: str, results_list: list):
    """
    Saves ONLY exam results (and subject grades) for an existing profile.
    Uses BATCHING for cloud performance.
    """
    stmts = []
    for res in results_list:
        student_sess = str(res.get('_sess_id', 'AUTO'))
        upsert_exam_result(profile_name, res, exam_id, exam_name, stmts, sess_id=student_sess)
    update_scan_log(profile_name, exam_id, len(results_list), stmts)

    with get_connection() as conn:
        if hasattr(conn, 'batch'):
            conn.batch(stmts)
        else:
            for sql, params in stmts:
                conn.execute(sql, params)

    # Auto-promote provisional profiles on first exam ingest (V2 branch)
    try:
        with get_connection() as conn:
            row = conn.execute(
                "SELECT is_provisional FROM profiles WHERE name=?", (profile_name,)
            ).fetchone()
            if row and row[0]:
                conn.execute(
                    "UPDATE profiles SET is_provisional=0, batch_source='portal' WHERE name=?",
                    (profile_name,)
                )
                conn.commit()
                logger.info("Auto-promoted provisional profile '%s' (V2).", profile_name)
    except Exception as e:
        logger.error("Auto-promotion error during save_exam_analytics_only: %s", e)
    return True


def update_profile_metadata(name: str, pro_id: str = None, sess_id: str = None):
    """Updates only the metadata fields for an existing profile."""
    with get_connection() as conn:
        if pro_id and sess_id:
            conn.execute("UPDATE profiles SET pro_id=?, sess_id=? WHERE name=?", (pro_id, sess_id, name))
        elif pro_id:
            conn.execute("UPDATE profiles SET pro_id=? WHERE name=?", (pro_id, name))
        elif sess_id:
            conn.execute("UPDATE profiles SET sess_id=? WHERE name=?", (sess_id, name))
        conn.commit()


def remove_student_from_profile(profile_name: str, reg_no: int, sess_id: str):
    """Removes a student and all their associated results from a profile."""
    with get_connection() as conn:
        conn.execute("DELETE FROM subject_grades WHERE profile_name=? AND reg_no=? AND sess_id=?", (profile_name, reg_no, sess_id))
        conn.execute("DELETE FROM exam_results WHERE profile_name=? AND reg_no=? AND sess_id=?", (profile_name, reg_no, sess_id))
        conn.execute("DELETE FROM students WHERE profile_name=? AND reg_no=? AND sess_id=?", (profile_name, reg_no, sess_id))
        conn.commit()

# ---------------------------------------------------------------------------
# Read functions
# ---------------------------------------------------------------------------

def profile_exists(profile_name: str) -> bool:
    """Checks if a profile name already exists in the profiles table (case-insensitive)."""
    with get_connection() as conn:
        cur = conn.execute("SELECT 1 FROM profiles WHERE LOWER(name) = LOWER(?)", (profile_name.strip(),))
        return cur.fetchone() is not None

def get_profiles() -> dict:
    """Returns dict keyed by profile name, compatible with legacy app.py usage.
    Active (non-archived) students go into 'regs'; archived ones go into 'archived_regs'."""
    profiles = {}
    try:
        with get_connection() as conn:
            cur = conn.execute(
                "SELECT name, pro_id, sess_id, timestamp, is_provisional, batch_source, COALESCE(college, 'FEC') FROM profiles"
            )
            for row in cur.fetchall():
                p_name, pro_id, sess_id, ts = row[0], row[1], row[2], row[3]
                is_prov = row[4] if len(row) > 4 else 0
                b_source = row[5] if len(row) > 5 else 'portal'
                college = (row[6] if len(row) > 6 and row[6] else 'FEC').upper()
                profiles[p_name] = {
                    "pro_id": pro_id,
                    "sess_id": sess_id,
                    "timestamp": ts,
                    "regs": [],
                    "archived_regs": [],
                    "is_provisional": bool(is_prov),
                    "batch_source": b_source or 'portal',
                    "college": college,
                }
            if profiles:
                # is_archived column added in v7; COALESCE handles older DBs gracefully
                stu_cur = conn.execute(
                    "SELECT profile_name, reg_no, sess_id, name, COALESCE(is_archived, 0) FROM students ORDER BY profile_name, reg_no ASC, sess_id ASC"
                )
                for p_name, reg_no, sess_id, name, is_archived in stu_cur.fetchall():
                    if p_name in profiles:
                        entry = [reg_no, sess_id, name]
                        if is_archived:
                            profiles[p_name]["archived_regs"].append(entry)
                        else:
                            profiles[p_name]["regs"].append(entry)
    except Exception as e:
        logger.error("get_profiles error: %s", e)
    return profiles


def get_student_raw_records_from_db(profile_name: str, reg_no: int) -> list:
    """Reconstruct raw_records from DB for compute_deep_analysis."""
    records = []
    try:
        with get_connection() as conn:
            cur = conn.execute("""
                SELECT exam_id, exam_name, raw_json
                FROM exam_results
                WHERE profile_name = ? AND reg_no = ?
            """, (profile_name, reg_no))
            for eid, ename, rj in cur.fetchall():
                if not rj:
                    continue
                try:
                    rec = json.loads(rj)
                    rec['_exam_id'] = str(eid)
                    rec['_exam_name'] = ename or ''
                    records.append(rec)
                except Exception:
                    pass
    except Exception as e:
        logger.error("get_student_raw_records_from_db error for %s %s: %s", profile_name, reg_no, e)
    return records


def search_students_across_profiles(query: str = "", filter_profile: str = None) -> list:
    """
    Search students by name or reg_no across all profiles.
    Deduplicates readmitted students (who appear in multiple profiles) so that
    only their latest active batch is shown as a single card, while capturing
    their main/original batch for clear display (e.g. 'Main: civil 09 → Readd: civil 10').
    """
    results = []
    if not query and not filter_profile:
        return results

    q_str = query.strip() if query else ""
    is_num = q_str.isdigit()
    reg_val = int(q_str) if is_num else -1
    like_pat = f"%{q_str}%"

    try:
        with get_connection() as conn:
            sql = """
                SELECT s.reg_no, s.name, s.sess_id, s.profile_name,
                       p.pro_id, p.is_provisional,
                       latest.gpa AS latest_gpa, latest.cgpa AS latest_cgpa,
                       COALESCE(latest.max_eid, 0) AS max_eid,
                       COALESCE(ec.exam_count, 0) AS exam_count,
                       COALESCE(p.college, 'FEC') AS college
                FROM students s
                JOIN profiles p ON s.profile_name = p.name
                LEFT JOIN (
                    SELECT profile_name, reg_no, sess_id, gpa, cgpa,
                           MAX(CAST(exam_id AS INTEGER)) AS max_eid
                    FROM exam_results
                    GROUP BY profile_name, reg_no, sess_id
                ) latest ON s.profile_name = latest.profile_name
                         AND s.reg_no = latest.reg_no
                         AND s.sess_id = latest.sess_id
                LEFT JOIN (
                    SELECT profile_name, reg_no, sess_id, COUNT(DISTINCT exam_id) AS exam_count
                    FROM exam_results
                    GROUP BY profile_name, reg_no, sess_id
                ) ec ON s.profile_name = ec.profile_name
                     AND s.reg_no = ec.reg_no
                     AND s.sess_id = ec.sess_id
                WHERE 1=1
            """
            params = []
            if q_str:
                if is_num:
                    sql += " AND (s.reg_no = ? OR CAST(s.reg_no AS TEXT) LIKE ? OR s.name LIKE ?)"
                    params.extend([reg_val, like_pat, like_pat])
                else:
                    sql += " AND (s.name LIKE ? OR CAST(s.reg_no AS TEXT) LIKE ?)"
                    params.extend([like_pat, like_pat])

            if filter_profile:
                sql += " AND s.profile_name = ?"
                params.append(filter_profile)

            sql += " ORDER BY CASE WHEN s.reg_no = ? THEN 0 ELSE 1 END, s.name, s.reg_no"
            params.append(reg_val if is_num else -1)

            cur = conn.execute(sql, tuple(params))
            raw_rows = cur.fetchall()

            # Group rows by (college, dept, reg_no) to detect readds within the same campus/department
            grouped = defaultdict(list)
            for row in raw_rows:
                p_name = row[3]
                dept = get_dept_from_profile(p_name)
                reg_no = row[0]
                college = (row[10] if len(row) > 10 and row[10] else "FEC").upper()
                group_key = (college, dept, reg_no)
                grouped[group_key].append({
                    "reg_no": row[0],
                    "name": row[1] or f"Reg {row[0]}",
                    "sess_id": row[2] or "AUTO",
                    "profile_name": row[3],
                    "pro_id": row[4],
                    "is_provisional": bool(row[5]),
                    "latest_gpa": round(float(row[6] or 0.0), 2),
                    "latest_cgpa": round(float(row[7] or 0.0), 2),
                    "max_eid": int(row[8] or 0),
                    "exam_count": int(row[9] or 0),
                    "college": college,
                })

            for key, entries in grouped.items():
                if len(entries) == 1:
                    results.append(entries[0])
                else:
                    # Sort entries by (max_eid DESC, profile_name DESC)
                    # The entry with the highest exam participation is the active/current batch
                    entries.sort(key=lambda x: (x["max_eid"], x["profile_name"]), reverse=True)
                    results.append(entries[0])

    except Exception as e:
        logger.error("search_students_across_profiles error: %s", e)

    return results





def get_effective_cgpa_per_student(profile_name: str) -> list:
    """
    Retake-aware CGPA calculation.
    For each student in the profile, for each subject, takes the BEST grade_point
    ever recorded across ALL exams. Then computes weighted GPA from those bests.
    Returns list of dicts: {reg_no, name, effective_cgpa, raw_cgpa, improvement_count}
    """
    results = []
    with get_connection() as conn:
        # Get all students in this profile
        students_cur = conn.execute(
            "SELECT reg_no, name, sess_id FROM students WHERE profile_name=?", (profile_name,)
        )
        students = students_cur.fetchall()
        if not students:
            return []

        # Batch Query 1: Get best grade per subject across all exams for all students in profile
        best_cur = conn.execute("""
            SELECT reg_no, sess_id, subject_code, MAX(grade_point) as best_gp, credit_hours
            FROM subject_grades
            WHERE profile_name=?
            GROUP BY reg_no, sess_id, subject_code
        """, (profile_name,))
        best_rows = best_cur.fetchall()

        best_grades_by_student = defaultdict(list)
        for reg_no_r, sess_id_r, subject_code, best_gp, credit_hours in best_rows:
            best_grades_by_student[(reg_no_r, sess_id_r)].append((subject_code, best_gp, credit_hours))

        # Batch Query 2: Batch check for any grade < 2.0 (failed history) for all students in profile
        fail_cur = conn.execute("""
            SELECT DISTINCT reg_no, sess_id
            FROM subject_grades
            WHERE profile_name=? AND grade_point < 2.0
        """, (profile_name,))
        failed_students = {(r[0], r[1]) for r in fail_cur.fetchall()}

        # Batch Query 3: Latest raw CGPA and status from exam_results for all students in profile
        # Uses modern ROW_NUMBER() window function to avoid table self-joins.
        raw_cur = conn.execute("""
            SELECT reg_no, sess_id, cgpa, result_status
            FROM (
                SELECT reg_no, sess_id, cgpa, result_status,
                       ROW_NUMBER() OVER (
                           PARTITION BY reg_no, sess_id 
                           ORDER BY CAST(exam_id AS INTEGER) DESC
                       ) as rn
                FROM exam_results
                WHERE profile_name = ?
            )
            WHERE rn = 1
        """, (profile_name,))
        raw_rows = raw_cur.fetchall()
        raw_by_student = {}
        for r_reg, r_sess, r_cgpa, r_status in raw_rows:
            raw_by_student[(r_reg, r_sess)] = (r_cgpa, r_status)

        for reg_no, name, sess_id in students:
            student_key = (reg_no, sess_id)
            best_grades = best_grades_by_student.get(student_key)
            if not best_grades:
                continue

            # Weighted GPA: sum(gp * ch) / sum(ch)
            total_points = sum((row[1] or 0.0) * (row[2] if row[2] is not None else 3.0) for row in best_grades)
            total_credits = sum((row[2] if row[2] is not None else 3.0) for row in best_grades)
            effective_cgpa = round(total_points / total_credits, 2) if total_credits > 0 else 0.0

            # Calculate Improvement/Retake counts based on defined thresholds
            # Improvement: 2.0 <= GP <= 2.75
            # Retake: GP < 2.0 (Fail)
            improvement_count = sum(1 for row in best_grades if 2.0 <= (row[1] or 0.0) <= 2.75)
            retake_count = sum(1 for row in best_grades if (row[1] or 0.0) < 2.0)

            # First-Chance Failure Detection: 
            # Did they have ANY grade < 2.0 in any attempt for this profile?
            has_ever_failed = student_key in failed_students

            # Latest raw CGPA from exam_results for comparison
            raw_info = raw_by_student.get(student_key)
            raw_cgpa = round(raw_info[0], 2) if raw_info else 0.0
            
            # Robust mapping for Pass/Fail detection
            db_status = str(raw_info[1]) if raw_info else "Unknown"
            if "Promoted" in db_status or "Passed" in db_status or "P" == db_status:
                status = "Passed/Promoted"
            elif "Failed" in db_status or "Withheld" in db_status:
                status = "Failed/Withheld"
            else:
                # If CGPA is > 0, they likely passed but status was missing in portal
                status = "Passed/Promoted" if effective_cgpa > 0 else "Unknown"

            results.append({
                "reg_no": reg_no,
                "sess_id": sess_id,
                "name": name,
                "effective_cgpa": effective_cgpa,
                "raw_cgpa": raw_cgpa,
                "result_status": status,
                "improvement_count": improvement_count,
                "retake_count": retake_count,
                "first_chance_fail": has_ever_failed
            })

    results.sort(key=lambda x: x["effective_cgpa"], reverse=True)
    return results




# ---------------------------------------------------------------------------
# Per-Exam Scoped Functions (Semester-Isolated Analytics)
# ---------------------------------------------------------------------------

def get_exams_for_profile(profile_name: str) -> list:
    """
    Returns all exams ingested for a profile, sorted latest-first (by exam_id DESC).
    Each entry = {exam_id, exam_name, scanned_at, student_count}
    """
    with get_connection() as conn:
        cur = conn.execute("""
            SELECT sl.exam_id, er.exam_name, sl.scanned_at, sl.student_count
            FROM scan_log sl
            LEFT JOIN (
                SELECT exam_id, exam_name FROM exam_results
                WHERE profile_name=?
                GROUP BY exam_id
            ) er ON sl.exam_id = er.exam_id
            WHERE sl.profile_name=?
            ORDER BY CAST(sl.exam_id AS INTEGER) DESC
        """, (profile_name, profile_name))
        cols = [d[0] for d in cur.description]
        return [dict(zip(cols, row)) for row in cur.fetchall()]


def get_student_data_for_exam(profile_name: str, exam_id: str) -> list:
    """
    Returns per-student analytics strictly scoped to one exam (semester).
    - gpa: from raw_json['GPA'] (semester GPA as reported by portal)
    - cgpa: from exam_results.cgpa (cumulative since semester 1, as stored by the portal)
    - first_chance_fail: True if the student has any grade < 2.0 IN THIS EXAM
    - improvement_count: subjects with 2.0 <= gp <= 2.75 IN THIS EXAM
    - retake_count: subjects with gp < 2.0 IN THIS EXAM
    No cross-semester data is used.
    """
    results = []
    with get_connection() as conn:
        # Pull raw_json so we can extract GPA (gpa) which may be 0 in the gpa column for legacy rows
        students_cur = conn.execute("""
            SELECT s.reg_no, s.name, er.gpa, er.cgpa, er.result_status, er.raw_json, s.sess_id
            FROM students s
            JOIN exam_results er ON s.profile_name = er.profile_name
                                AND s.reg_no = er.reg_no
                                AND s.sess_id = er.sess_id
            WHERE s.profile_name=? AND er.exam_id=?
        """, (profile_name, exam_id))
        students = students_cur.fetchall()

        if not students:
            return []

        # Bulk query 1: Pull all grades for this exam and profile in one go
        grades_cur = conn.execute("""
            SELECT reg_no, subject_code, grade_point, credit_hours
            FROM subject_grades
            WHERE profile_name=? AND exam_id=?
        """, (profile_name, exam_id))
        all_grades = grades_cur.fetchall()

        # Group grades by reg_no
        grades_by_student = defaultdict(list)
        for r_no, subject_code, gp, ch in all_grades:
            grades_by_student[r_no].append((subject_code, gp, ch))

        c_row = conn.execute(
            "SELECT COALESCE(college, 'FEC') FROM profiles WHERE name=?",
            (profile_name,)
        ).fetchone()
        target_college = (c_row[0] if c_row and c_row[0] else "FEC").upper()

        # Bulk query 2: Retrieve historical best grades up to this exam
        # scoped to the same campus and (reg_no, sess_id) to prevent pre-2022 reg_no collisions.
        historical_grades_by_student = defaultdict(list)
        try:
            exam_id_int = int(exam_id)
            
            # Fetch all exam_ids globally <= exam_id_int to support cross-profile/readd historical lookups
            cur = conn.execute("SELECT DISTINCT exam_id FROM scan_log")
            matched_ids = []
            for (eid,) in cur.fetchall():
                try:
                    if int(eid) <= exam_id_int:
                        matched_ids.append(eid)
                except (ValueError, TypeError):
                    pass
            if exam_id not in matched_ids:
                matched_ids.append(exam_id)
                
            if matched_ids:
                placeholders = ",".join(["?"] * len(matched_ids))
                hist_cur = conn.execute(f"""
                    SELECT sg.reg_no, sg.sess_id, MAX(sg.grade_point) as best_gp, sg.credit_hours
                    FROM subject_grades sg
                    JOIN profiles p ON sg.profile_name = p.name
                    WHERE sg.exam_id IN ({placeholders})
                      AND COALESCE(p.college, 'FEC') = ?
                    GROUP BY sg.reg_no, sg.sess_id, sg.subject_code
                """, tuple(matched_ids) + (target_college,))
                for r_no, r_sess, best_gp, ch in hist_cur.fetchall():
                    historical_grades_by_student[(r_no, r_sess or 'AUTO')].append((best_gp, ch))
        except ValueError:
            # If exam_id is non-integer, historical query is skipped
            pass

        # Bulk query 3: Retrieve prior CGPA from the most recent exam for each student within the same campus
        prev_cgpa_map = {}
        try:
            exam_id_int = int(exam_id)
            prev_cur = conn.execute("""
                SELECT er.reg_no, er.sess_id, er.cgpa
                FROM exam_results er
                JOIN profiles p ON er.profile_name = p.name
                JOIN (
                    SELECT er2.reg_no, er2.sess_id, MAX(CAST(er2.exam_id AS INTEGER)) as max_eid
                    FROM exam_results er2
                    JOIN profiles p2 ON er2.profile_name = p2.name
                    WHERE CAST(er2.exam_id AS INTEGER) < ?
                      AND COALESCE(p2.college, 'FEC') = ?
                    GROUP BY er2.reg_no, er2.sess_id
                ) latest ON er.reg_no = latest.reg_no
                       AND er.sess_id = latest.sess_id
                       AND CAST(er.exam_id AS INTEGER) = latest.max_eid
                WHERE COALESCE(p.college, 'FEC') = ?
            """, (exam_id_int, target_college, target_college))
            for r_no, r_sess, p_cgpa in prev_cur.fetchall():
                if p_cgpa and p_cgpa > 0:
                    prev_cgpa_map[(r_no, r_sess or 'AUTO')] = p_cgpa
        except (ValueError, TypeError):
            pass

        for reg_no, name, gpa_col, cgpa, db_status, raw_json_str, sess_id in students:
            # Get grades from memory
            grades = grades_by_student.get(reg_no)
            if not grades:
                continue

            improvement_count = sum(1 for _, gp, _ in grades if 2.0 <= gp <= 2.75)
            retake_count      = sum(1 for _, gp, _ in grades if gp < 2.0)
            first_chance_fail = retake_count > 0

            # Extract GPA: prefer raw_json GPA field (always stored correctly by scraper)
            gpa = gpa_col
            raw_gpa_str = None
            raw_cgpa_str = None
            if raw_json_str:
                try:
                    raw = json.loads(raw_json_str)
                    raw_gpa_str = str(raw.get('GPA', raw.get('SGPA', '-')))
                    raw_cgpa_str = str(raw.get('CGPA', '-'))
                    if gpa == 0.0:
                        gpa = _parse_gp(raw_gpa_str)
                except Exception:
                    pass

            # Fallback for missing GPA IFF it was truly omitted in the scrape
            if gpa == 0.0 and grades and (raw_gpa_str in ['-', '', 'None']):
                total_points = sum((gp or 0.0) * (ch if ch is not None else 3.0) for _, gp, ch in grades)
                total_credits = sum((ch if ch is not None else 3.0) for _, _, ch in grades)
                if total_credits > 0:
                    gpa = round(total_points / total_credits, 2)

            # Fallback for missing CGPA IFF it was truly omitted in the scrape
            if (cgpa is None or cgpa == 0.0) and (raw_cgpa_str in ['-', '', 'None']):
                # Dynamically calculate the retake-aware CGPA up to this specific exam instance
                best_grades = historical_grades_by_student.get((reg_no, sess_id or 'AUTO'))
                if best_grades:
                    total_cgpa_points = sum((gp or 0.0) * (ch if ch is not None else 3.0) for gp, ch in best_grades if ch is None or ch > 0)
                    total_cgpa_credits = sum((ch if ch is not None else 3.0) for gp, ch in best_grades if ch is None or ch > 0)
                    if total_cgpa_credits > 0:
                        cgpa = round(total_cgpa_points / total_cgpa_credits, 2)

            # Calculate momentum compared to previous CGPA
            prev_cgpa = prev_cgpa_map.get((reg_no, sess_id or 'AUTO'), 0.0)
            has_prior = prev_cgpa > 0
            if has_prior and gpa > 0:
                momentum = round(float(gpa) - float(prev_cgpa), 2)
            else:
                momentum = 0.0

            # Robust status mapping
            db_status = str(db_status)
            if "Promoted" in db_status or "Passed" in db_status or db_status == "P":
                status = "Passed/Promoted"
            elif "Failed" in db_status or "Withheld" in db_status:
                status = "Failed/Withheld"
            else:
                status = "Passed/Promoted" if (cgpa or 0) > 0 else "Unknown"

            results.append({
                "reg_no":            reg_no,
                "sess_id":           sess_id,
                "name":              name,
                "gpa":              round(float(gpa  or 0), 2),
                "cgpa":              round(float(cgpa  or 0), 2),
                "result_status":     status,
                "improvement_count": improvement_count,
                "retake_count":      retake_count,
                "first_chance_fail": first_chance_fail,
                "momentum":          momentum,
                "has_prior":         has_prior,
            })

    results.sort(key=lambda x: x["cgpa"], reverse=True)
    return results


def get_subject_data_for_exam(profile_name: str, exam_id: str, exclude_retakes: bool = True) -> list:
    """
    Returns flat subject-grade rows for one specific exam.
    If exclude_retakes is True (default), isolates and filters out retake-only subjects
    (subjects taken by < 15% of the total cohort in the exam) so they do not distort batch analytics.
    """
    with get_connection() as conn:
        cur = conn.execute("""
            SELECT sg.reg_no, sg.sess_id, s.name, sg.subject_code, sg.subject_name,
                   sg.grade_point as gp, sg.credit_hours
            FROM subject_grades sg
            JOIN students s ON sg.profile_name = s.profile_name
                           AND sg.reg_no = s.reg_no
                           AND sg.sess_id = s.sess_id
            WHERE sg.profile_name=? AND sg.exam_id=?
        """, (profile_name, exam_id))
        cols = [d[0] for d in cur.description]
        rows = [dict(zip(cols, row)) for row in cur.fetchall()]

        if exclude_retakes and rows:
            total_stus = len(set(r['reg_no'] for r in rows))
            if total_stus >= 5:
                sub_counts = defaultdict(set)
                for r in rows:
                    sub_counts[r['subject_code']].add(r['reg_no'])
                min_th = max(2, int(total_stus * 0.15))
                cohort_subs = {code for code, stus in sub_counts.items() if len(stus) >= min_th}
                rows = [r for r in rows if r['subject_code'] in cohort_subs]

        return rows



def is_old_curriculum_profile(profile_name: str = "", effective_grades: dict | None = None) -> bool:
    """Returns True ONLY if the profile or course set belongs to an old curriculum batch (05, 06 batch)."""
    p_lower = str(profile_name).strip().lower()
    if any(p_lower.endswith(b) or f" {b}" in p_lower for b in ("05", "06", "batch 5", "batch 6", "batch 05", "batch 06")):
        return True
    if effective_grades:
        for code in effective_grades.keys():
            m = re.match(r'^[A-Z]{2,6}[-\s]?(\d{3})\**$', str(code).strip().upper())
            if m:
                return True
    return False


# ---------------------------------------------------------------------------
# Deep Analysis Engine (Precise Credit-Weighted Computation)
# ---------------------------------------------------------------------------

@lru_cache(maxsize=512)
def get_semester_from_code(code: str, dept: str) -> int:
    """
    Derives the absolute semester number (1–8) from a subject code.
    CSE/EEE use 4-digit codes: DEPT-XYZZ → semester = (X-1)*2 + Y
    Civil uses 3-digit codes: DEPT-XYZ → semester = X
    Returns 0 if unable to parse.
    """
    match = re.match(r'^([A-Z]{2,6})[-\s]?(\d{3,4})\**$', code.strip().upper())
    if not match:
        return 0
    _, num_str = match.groups()

    if dept.strip().lower() == "civil":
        # Civil: 3-digit codes like CE-101 or CE101 → first digit = semester
        try:
            return int(num_str[0])
        except (ValueError, IndexError):
            return 0
    else:
        # CSE/EEE:
        # Old curriculum: 3-digit codes like CSE-301, CSE-501 → first digit = semester (same as Civil)
        # New curriculum: 4-digit codes like CSE-2101 → (year-1)*2 + sem_within_year
        if len(num_str) == 3:
            try:
                sem = int(num_str[0])
                if 1 <= sem <= 8:
                    return sem
            except (ValueError, IndexError):
                pass
            return 0
        if len(num_str) < 2:
            return 0
        try:
            year = int(num_str[0])
            sem_within_year = int(num_str[1])
            if 1 <= year <= 4 and sem_within_year in (1, 2):
                return (year - 1) * 2 + sem_within_year
        except (ValueError, IndexError):
            pass
        return 0


def get_semester_total_credits(dept: str, semester_num: int) -> float:
    """
    Returns the standard required total credits for a given semester (1-8).
    This avoids the over-counting bug where summing all subjects in credit_mapping.json 
    would accidentally sum all elective options (causing 4th year to report 90+ credits).
    """
    STANDARD_CREDITS = {
        "CSE": {
            1: 20.5, 2: 21.5, 3: 22.25, 4: 19.25,
            5: 19.5, 6: 19.5, 7: 20.5, 8: 17.5
        },
        "Civil": {
            1: 20.25, 2: 20.75, 3: 21.0, 4: 20.5,
            5: 20.5, 6: 20.5, 7: 19.0, 8: 17.5
        },
        "EEE": {
            1: 21.0, 2: 22.5, 3: 21.0, 4: 19.5,
            5: 21.0, 6: 19.5, 7: 21.0, 8: 16.5
        }
    }
    
    # Normalize dept
    d_clean = str(dept).strip().upper()
    dept_key = "CSE"
    if "CIVIL" in d_clean:
        dept_key = "Civil"
    elif "EEE" in d_clean:
        dept_key = "EEE"
        
    dept_map = STANDARD_CREDITS.get(dept_key, STANDARD_CREDITS["CSE"])
    return dept_map.get(semester_num, 0.0)


# Hardcoded clean curriculum for CSE semesters that have elective over-count.
# Structure: {'code': str, 'credit': float, 'is_elective': bool, 'label': str}
_CSE_ELECTIVE_SEMESTERS = {
    7: {
        'core': [
            {'code': 'CSE-4101', 'credit': 3.0},
            {'code': 'CSE-4102', 'credit': 3.0},
            {'code': 'CSE-4111', 'credit': 1.5},
            {'code': 'CSE-4113', 'credit': 1.5},
            {'code': 'CSE-4114', 'credit': 2.0},
            {'code': 'SS-4103',  'credit': 2.0},
        ],
        'elective_slots': [
            {'code': 'ELEC-7-T1', 'credit': 3.0, 'label': 'Elective Theory I'},
            {'code': 'ELEC-7-T2', 'credit': 3.0, 'label': 'Elective Theory II'},
            {'code': 'ELEC-7-L1', 'credit': 1.5, 'label': 'Elective Lab I'},
        ],
    },
    8: {
        'core': [
            {'code': 'CSE-4202', 'credit': 2.0},
            {'code': 'CSE-4203', 'credit': 2.0},
            {'code': 'CSE-4214', 'credit': 4.0},
            {'code': 'ECO-4201', 'credit': 2.0},
        ],
        'elective_slots': [
            {'code': 'ELEC-8-T1', 'credit': 3.0, 'label': 'Elective Theory I'},
            {'code': 'ELEC-8-T2', 'credit': 3.0, 'label': 'Elective Theory II'},
            {'code': 'ELEC-8-L1', 'credit': 1.5, 'label': 'Elective Lab I'},
        ],
    },
}

def get_semester_courses(dept: str, semester_num: int, include_all_electives: bool = False) -> list[dict]:
    """
    Returns a clean course list for a semester.
    Each entry: {'code': str, 'credit': float, 'is_elective': bool, 'label': str, 'name': str}

    For CSE sems 7 & 8: returns confirmed core courses + 3 named elective slots
    (2 theory × 3.0 cr + 1 lab × 1.5 cr) instead of all 30+ elective variants when include_all_electives is False.
    If include_all_electives is True, returns all actual elective options.
    For all other sems: derives courses from credit_mapping.json directly
    (those semesters have exact 1:1 mappings — no over-count issue).
    """
    # Normalize department key
    dept_clean = str(dept).strip().upper()
    dept_key = "CSE"
    if "CIVIL" in dept_clean:
        dept_key = "Civil"
    elif "EEE" in dept_clean:
        dept_key = "EEE"

    # Fetch names mapping from database (department-aware and frequency-based)
    code_to_name = {
        'CSE-4203': 'Engineering Ethics'
    }
    try:
        with get_connection() as conn:
            # Query the names for the given department, sorting by frequency so the most common one wins
            query = """
                SELECT subject_code, subject_name, COUNT(*) as c 
                FROM subject_grades 
                WHERE subject_name IS NOT NULL 
                  AND subject_name != '' 
                  AND LOWER(profile_name) LIKE ?
                GROUP BY subject_code, subject_name 
                ORDER BY c ASC
            """
            cur = conn.execute(query, (f'%{dept_key.lower()}%',))
            for r in cur:
                code_to_name[r[0]] = r[1]
    except Exception:
        pass

    if dept_key == 'CSE' and semester_num in _CSE_ELECTIVE_SEMESTERS:
        sem_def = _CSE_ELECTIVE_SEMESTERS[semester_num]
        result = []
        core_codes = set()
        for c in sem_def['core']:
            core_codes.add(c['code'])
            name = code_to_name.get(c['code'], '')
            result.append({'code': c['code'], 'credit': c['credit'],
                           'is_elective': False, 'label': c['code'], 'name': name})
        
        if include_all_electives:
            dept_map = _credit_map.get('CSE', {})
            for code, credit in dept_map.items():
                if get_semester_from_code(code, 'CSE') == semester_num:
                    if code not in core_codes:
                        name = code_to_name.get(code, '')
                        result.append({'code': code, 'credit': credit,
                                       'is_elective': True, 'label': code, 'name': name})
        else:
            for slot in sem_def['elective_slots']:
                result.append({'code': slot['code'], 'credit': slot['credit'],
                               'is_elective': True, 'label': slot['label'], 'name': ''})
        
        result.sort(key=lambda c: (c['is_elective'], c['code']))
        return result

    # For Civil 8th semester, if include_all_electives is True, treat all as electives
    if dept_key == 'Civil' and semester_num == 8 and include_all_electives:
        dept_map = _credit_map.get('Civil', {})
        result = []
        for code, credit in dept_map.items():
            if get_semester_from_code(code, 'Civil') == semester_num:
                name = code_to_name.get(code, '')
                result.append({'code': code, 'credit': credit,
                               'is_elective': True, 'label': code, 'name': name})
        result.sort(key=lambda c: c['code'])
        return result

    # For semesters 1-6 (and EEE/Civil): derive directly — no elective over-count
    dept_map = _credit_map.get(dept_key, {})
    courses = []
    for code, credit in dept_map.items():
        if get_semester_from_code(code, dept_key) == semester_num:
            name = code_to_name.get(code, '')
            courses.append({'code': code, 'credit': credit,
                            'is_elective': False, 'label': code, 'name': name})
    courses.sort(key=lambda c: c['code'])
    return courses

def compute_graduation_cgpa_from_inputs(
    adj_cgpa: float,
    adj_credits: float,
    remaining_semester_inputs: list[dict],
    dept: str,
) -> dict:
    """
    Computes projected graduation CGPA from user-provided semester inputs.

    remaining_semester_inputs: list of dicts, one per remaining semester:
        {
            'semester': int,                    # absolute semester number (1-8)
            'mode': 'summary' | 'detailed',     # input mode
            'gpa': float | None,               # if mode='summary', the expected GPA
            'course_grades': list[dict] | None,  # if mode='detailed', list of
                                                 #   {'code': str, 'credit': float, 'gp': float}
        }

    Returns:
        {
            'graduation_cgpa': float,
            'total_new_points': float,
            'total_new_credits': float,
            'per_semester_detail': list[dict],  # [{semester, gpa, credits, points}, ...]
            'grand_total_credits': float,
            'grand_total_points': float,
        }
    """
    adj_points = adj_cgpa * adj_credits
    total_new_points = 0.0
    total_new_credits = 0.0
    per_semester_detail = []

    for sem_input in remaining_semester_inputs:
        sem_num = sem_input['semester']
        mode = sem_input.get('mode', 'summary')
        sem_credits = get_semester_total_credits(dept, sem_num)

        if mode == 'detailed' and sem_input.get('course_grades'):
            # Calculate GPA from individual course grades
            course_points = 0.0
            course_credits = 0.0
            for cg in sem_input['course_grades']:
                credit = cg.get('credit', 0)
                if credit > 0:
                    course_points += cg.get('gp', 0.0) * credit
                    course_credits += credit

            if course_credits > 0:
                calculated_gpa = round(course_points / course_credits, 2)
            else:
                calculated_gpa = 0.0

            # Use the actual credits filled in for the CGPA calculation
            # (handles elective subsets correctly)
            sem_points = course_points
            effective_credits = course_credits
        else:
            # Summary mode: use input GPA × standard semester credits
            gpa = sem_input.get('gpa', 0.0) or 0.0
            calculated_gpa = gpa
            sem_points = gpa * sem_credits
            effective_credits = sem_credits

        total_new_points += sem_points
        total_new_credits += effective_credits
        per_semester_detail.append({
            'semester': sem_num,
            'gpa': round(calculated_gpa, 2),
            'credits': round(effective_credits, 2),
            'points': round(sem_points, 2),
        })

    grand_total_credits = adj_credits + total_new_credits
    grand_total_points = adj_points + total_new_points
    graduation_cgpa = round(grand_total_points / grand_total_credits, 2) if grand_total_credits > 0 else 0.0

    return {
        'graduation_cgpa': graduation_cgpa,
        'total_new_points': round(total_new_points, 2),
        'total_new_credits': round(total_new_credits, 2),
        'per_semester_detail': per_semester_detail,
        'grand_total_credits': round(grand_total_credits, 2),
        'grand_total_points': round(grand_total_points, 2),
    }


def compute_deep_analysis(raw_records: list, profile_name: str, current_exam_label: str) -> dict:
    """
    Processes a student's full academic history (raw portal records) to compute:
    - True CGPA (credit-weighted, considering retake improvements)
    - Pending retakes (subjects still failing after all attempts)
    - Precise target GPA for next semester

    Rules:
    1. Main semester exams: grouped by semester label, latest exam_id wins
       (handles readd students — current batch exam supersedes old batch).
    2. Retake/improvement exams: applied only if the grade is STRICTLY BETTER
       than the current effective grade for that subject.
    3. Target GPA: computed using actual next-semester credit weight, not
       the old 1.1 approximation.
    """
    dept = get_dept_from_profile(profile_name)

    RETAKE_KEYWORDS = [
        "retake", "re-take", "improvement", "special",
        "make-up", "makeup", "supplementary"
    ]
    SEM_PATTERN = re.compile(
        r'(\d+(?:st|nd|rd|th)\s+year\s+\d+(?:st|nd|rd|th)\s+semester)',
        re.IGNORECASE
    )

    # --- Step 1: Classify records into main vs retake ---
    main_records = []
    retake_records = []
    for rec in raw_records:
        ename = rec.get('_exam_name', '')
        if any(kw in ename.lower() for kw in RETAKE_KEYWORDS):
            retake_records.append(rec)
        else:
            main_records.append(rec)

    # --- Step 2: Group main exams by semester, keep latest exam_id ---
    semester_groups = {}  # sem_label -> (exam_id_int, record)
    for rec in main_records:
        ename = rec.get('_exam_name', '')
        m = SEM_PATTERN.search(ename)
        sem_label = m.group(1).lower().strip() if m else ename.lower().strip()

        try:
            eid_int = int(rec.get('_exam_id', 0))
        except (ValueError, TypeError):
            eid_int = 0

        if sem_label not in semester_groups:
            semester_groups[sem_label] = (eid_int, rec)
        else:
            current_eid, _ = semester_groups[sem_label]
            if eid_int > current_eid:
                semester_groups[sem_label] = (eid_int, rec)

    # --- Step 2.5: Filter voided future semesters for readmitted students ---
    # A student's current progression is dictated by their MOST RECENT main exam.
    # Any main exams from older batches that are for a higher semester are voided.
    _dept_for_sem = get_dept_from_profile(profile_name)  # compute once, not per call
    def _get_abs_sem(rec):
        for subj in rec.get('Subjects', []):
            code = str(subj.get('code', '')).strip()
            s = get_semester_from_code(code, _dept_for_sem)
            if s > 0: return s
        # Fallback when subject grades are not published yet (e.g. "4th year 2nd semester")
        m_sem = SEM_PATTERN.search(rec.get('_exam_name', ''))
        if m_sem:
            nums = re.findall(r'\d+', m_sem.group(1))
            if len(nums) == 2:
                return (int(nums[0]) - 1) * 2 + int(nums[1])
        return 0

    # Precompute abs_sem for each group once (called up to 2x per group otherwise)
    _sem_cache = {sem_label: _get_abs_sem(rec) for sem_label, (_, rec) in semester_groups.items()}

    global_max_eid = 0
    current_progression_sem = 0
    for sem_label, (eid_int, rec) in semester_groups.items():
        if eid_int > global_max_eid:
            global_max_eid = eid_int
            current_progression_sem = _sem_cache[sem_label]

    if current_progression_sem > 0:
        semester_groups = {
            sl: v for sl, v in semester_groups.items()
            if _sem_cache[sl] <= current_progression_sem
        }

    # --- Step 3: Build effective grades from winning main exams ---
    effective_grades = {}  # code -> {gp, credit, source}
    for sem_label, (eid_int, rec) in semester_groups.items():
        ename = rec.get('_exam_name', '')
        for subj in rec.get('Subjects', []):
            code = str(subj.get('code', '')).strip().upper().replace(' ', '-')
            if not code:
                continue
            try:
                gp = min(float(subj.get('gp', 0)), 4.0)
                if gp < 0:
                    gp = 0.0
            except (ValueError, TypeError):
                gp = 0.0

            credit = get_subject_credits(code, profile_name, ename)
            if credit is None:
                credit = 3.0  # fallback for unmapped subjects

            effective_grades[code] = {
                'gp': gp,
                'credit': credit,
                'source': 'main',
                'exam_id': eid_int,
                'name': subj.get('name', '')
            }

    # --- Step 3.5: Collect official GPA/CGPA per semester from portal records ---
    official_semester_records = {}  # sem_num -> {gpa, cgpa}
    for sem_label, (eid_int, rec) in semester_groups.items():
        abs_sem = _sem_cache.get(sem_label, _get_abs_sem(rec))
        if abs_sem > 0:
            raw_gpa = rec.get('GPA', rec.get('SGPA', 0))
            raw_cgpa = rec.get('CGPA', 0)
            
            try:
                if isinstance(raw_gpa, str): raw_gpa = raw_gpa.strip()
                o_gpa = round(float(raw_gpa or 0), 2)
            except (ValueError, TypeError):
                o_gpa = 0.0
                
            try:
                if isinstance(raw_cgpa, str): raw_cgpa = raw_cgpa.strip()
                o_cgpa = round(float(raw_cgpa or 0), 2)
            except (ValueError, TypeError):
                o_cgpa = 0.0
                
            # Fallback for 1st semester if CGPA is completely missing or 0 but GPA exists
            if abs_sem == 1 and o_cgpa == 0.0 and o_gpa > 0:
                o_cgpa = o_gpa
                
            official_semester_records[abs_sem] = {'gpa': o_gpa, 'cgpa': o_cgpa}

    # --- Step 4: Apply retake improvements (only if strictly better) ---
    retake_records.sort(key=lambda r: int(r.get('_exam_id', 0) or 0))
    for rec in retake_records:
        for subj in rec.get('Subjects', []):
            code = str(subj.get('code', '')).strip().upper().replace(' ', '-')
            if not code:
                continue
            try:
                gp = min(float(subj.get('gp', 0)), 4.0)
                if gp < 0:
                    gp = 0.0
            except (ValueError, TypeError):
                gp = 0.0

            if code in effective_grades:
                original_gp = effective_grades[code]['gp']
                # Only apply if retake grade is strictly better
                if gp > original_gp:
                    # Classify based on the ORIGINAL grade, not the exam name:
                    # - Original GP < 2.0 (was failing) → retake to clear
                    # - Original GP >= 2.0 (was passing) → improvement to boost
                    clear_type = (
                        'improvement_cleared' if original_gp >= 2.0
                        else 'retake_cleared'
                    )
                    effective_grades[code]['original_gp'] = original_gp  # preserve pre-retake GP
                    effective_grades[code]['gp'] = gp
                    effective_grades[code]['source'] = clear_type
            # else: subject only in retake but not in any main exam → skip
            # (this avoids counting subjects from a different batch's curriculum)

    # --- Step 5: Calculate true CGPA ---
    dept = get_dept_from_profile(profile_name)
    total_points = sum(g['gp'] * g['credit'] for g in effective_grades.values())
    total_credits = sum(g['credit'] for g in effective_grades.values())

    # ponytail: include published semester GPA when individual subject grades are missing (e.g. eee 08 4-2)
    graded_sems = {s for code in effective_grades if (s := get_semester_from_code(code, dept)) > 0}
    for sem_num, o_rec in official_semester_records.items():
        if sem_num not in graded_sems and o_rec.get('gpa', 0) > 0:
            sem_cr = get_semester_total_credits(dept, sem_num)
            if sem_cr > 0:
                total_points += o_rec['gpa'] * sem_cr
                total_credits += sem_cr

    # Detect if early semesters are missing from scanned history
    scanned_sems = [s for code in effective_grades if (s := get_semester_from_code(code, dept)) > 0]
    min_scanned_sem = min(scanned_sems) if scanned_sems else 1

    # --- Step 6: Get official CGPA from the latest main exam for comparison ---
    official_cgpa = 0.0
    latest_main_eid = 0
    for sem_label, (eid_int, rec) in semester_groups.items():
        if eid_int > latest_main_eid:
            latest_main_eid = eid_int
            try:
                official_cgpa = round(float(rec.get('CGPA', 0) or 0), 2)
            except (ValueError, TypeError):
                official_cgpa = 0.0

    # Fallback if official CGPA from portal is missing or 0.0:
    # Compute pre-retake cumulative CGPA across all completed semesters
    if official_cgpa <= 0.0:
        pre_retake_points = 0.0
        pre_retake_credits = 0.0
        for code, g in effective_grades.items():
            orig_gp = g.get('original_gp', g['gp'])
            cr = g['credit']
            pre_retake_points += orig_gp * cr
            pre_retake_credits += cr
        if pre_retake_credits > 0:
            official_cgpa = round(pre_retake_points / pre_retake_credits, 2)

    # Prior Baseline Anchoring for True CGPA:
    # ONLY applied for old curriculum main batch profiles (05, 06 batch) where early semesters (1..min_scanned_sem-1) are missing
    is_old_batch = is_old_curriculum_profile(profile_name, effective_grades)
    if is_old_batch and min_scanned_sem > 1 and official_semester_records and min_scanned_sem in official_semester_records:
        prior_credits = sum(get_semester_total_credits(dept, s) for s in range(1, min_scanned_sem))
        full_total_credits = prior_credits + total_credits
        improvement_points = sum((g['gp'] - g.get('original_gp', g['gp'])) * g['credit'] for g in effective_grades.values())
        if full_total_credits > 0 and official_cgpa > 0:
            base_points = official_cgpa * full_total_credits
            true_cgpa = round((base_points + improvement_points) / full_total_credits, 2)
            total_credits = full_total_credits
        else:
            true_cgpa = round(total_points / total_credits, 2) if total_credits > 0 else 0.0
    else:
        true_cgpa = round(total_points / total_credits, 2) if total_credits > 0 else 0.0

    cgpa_diff = round(true_cgpa - official_cgpa, 2)

    # --- Step 7: Identify pending retakes (GP < 2.0 = still failing) ---
    pending_retakes = []
    for code, g in effective_grades.items():
        if g['gp'] < 2.0:
            pending_retakes.append({
                'code': code,
                'gp': g['gp'],
                'credit': g['credit'],
                'source': g['source']
            })
    pending_retakes.sort(key=lambda x: x['code'])

    # --- Step 8: Calculate precise target GPA ---
    # Parse current semester from exam label
    yr_match = re.search(r'(\d)[a-z]{2}\s*(?:Yr|year)', current_exam_label, re.IGNORECASE)
    sem_match = re.search(r'(\d)[a-z]{2}\s*(?:Sem|semester)', current_exam_label, re.IGNORECASE)

    precise_target_gpa = 0.0
    next_sem_credits = 0.0
    promo_target = None
    current_abs_sem = 0

    if yr_match and sem_match:
        yr = int(yr_match.group(1))
        sem_in_yr = int(sem_match.group(1))
        current_abs_sem = (yr - 1) * 2 + sem_in_yr
    else:
        # Fallback: derive max absolute semester from scanned main exams
        max_s = 0
        for sem_label in semester_groups:
            s = _sem_cache.get(sem_label, 0)
            if s > max_s:
                max_s = s
        current_abs_sem = max_s
        yr = (current_abs_sem - 1) // 2 + 1 if current_abs_sem > 0 else 0
        sem_in_yr = 1 if current_abs_sem % 2 == 1 else 2

    if official_semester_records:
        max_official_sem = max(official_semester_records.keys())
        if max_official_sem > current_abs_sem:
            current_abs_sem = max_official_sem
            yr = (current_abs_sem - 1) // 2 + 1
            sem_in_yr = 1 if current_abs_sem % 2 == 1 else 2

    if current_abs_sem > 0:
        next_abs_sem = current_abs_sem + 1

        # Tier system abolished: all years use the same 2.0 floor (was 2.0/2.25/2.5/2.75).
        # Year 4 has no promotion threshold (graduation criteria differ).
        if yr in (1, 2, 3): promo_target = 2.00
        # yr == 4: promo_target stays None

        # Only compute target if we're on an odd semester (promotion check is at year-end)
        is_even_sem = (sem_in_yr == 2)
        if promo_target is not None and not is_even_sem and next_abs_sem <= 8:
            next_sem_credits = get_semester_total_credits(dept, next_abs_sem)
            if next_sem_credits > 0 and total_credits > 0:
                precise_target_gpa = (
                    promo_target * (total_credits + next_sem_credits) -
                    true_cgpa * total_credits
                ) / next_sem_credits
                precise_target_gpa = max(0.0, round(precise_target_gpa, 2))

    return {
        'true_cgpa': true_cgpa,
        'official_cgpa': official_cgpa,
        'cgpa_diff': cgpa_diff,
        'total_credits': total_credits,
        'semesters_found': len(semester_groups),
        'current_semester': current_abs_sem,
        'promo_target': promo_target,
        'pending_retakes': pending_retakes,
        'pending_retake_count': len(pending_retakes),
        'precise_target_gpa': precise_target_gpa,
        'next_sem_credits': next_sem_credits,
        'effective_grade_count': len(effective_grades),
        'effective_grades': effective_grades,
        'retake_records': retake_records,
        'official_semester_records': official_semester_records,
    }


def compute_graduation_projection(
    deep_result: dict,
    target_grad_cgpa: float,
    dept: str,
    total_semesters: int = 8,
    adj_cgpa: float | None = None,
    adj_credits: float | None = None,
) -> dict:
    """
    Given the output of compute_deep_analysis() and a user target graduation CGPA,
    calculates the minimum average GPA required across ALL remaining semesters.

    Math:
        current_points    = true_cgpa * total_credits_completed
        remaining_credits = sum(get_semester_total_credits(dept, sem)
                            for sem in range(current_semester+1, total_semesters+1))
        required_avg_gpa = (target_grad_cgpa * (total_credits + remaining_credits)
                            - current_points) / remaining_credits
    """
    true_cgpa        = adj_cgpa if adj_cgpa is not None else deep_result.get("true_cgpa", 0.0)
    total_credits    = adj_credits if adj_credits is not None else deep_result.get("total_credits", 0.0)
    current_semester = deep_result.get("current_semester", 0)

    current_points = true_cgpa * total_credits

    # Build per-semester remaining credit breakdown
    remaining_breakdown = []
    remaining_credits   = 0.0
    for sem in range(current_semester + 1, total_semesters + 1):
        sem_cr = get_semester_total_credits(dept, sem)
        if sem_cr > 0:
            remaining_breakdown.append({"semester": sem, "credits": sem_cr})
            remaining_credits += sem_cr

    # Edge case: no remaining semesters (graduated / final sem)
    if remaining_credits <= 0:
        already_met = true_cgpa >= target_grad_cgpa
        return {
            "target_cgpa": target_grad_cgpa,
            "current_true_cgpa": true_cgpa,
            "credits_completed": total_credits,
            "remaining_semesters": 0,
            "remaining_credits": 0.0,
            "remaining_credits_breakdown": [],
            "required_avg_gpa": 0.0,
            "is_achievable": already_met,
            "already_met": already_met,
            "deficit_points": 0.0,
        }

    total_all_credits = total_credits + remaining_credits
    required_points   = target_grad_cgpa * total_all_credits - current_points
    required_avg_gpa = round(required_points / remaining_credits, 2)

    already_met = required_avg_gpa <= 0.0

    return {
        "target_cgpa": target_grad_cgpa,
        "current_true_cgpa": true_cgpa,
        "credits_completed": total_credits,
        "remaining_semesters": len(remaining_breakdown),
        "remaining_credits": round(remaining_credits, 1),
        "remaining_credits_breakdown": remaining_breakdown,
        "required_avg_gpa": required_avg_gpa,
        "is_achievable": required_avg_gpa <= 4.0,
        "already_met": already_met,
        "deficit_points": 0.0,
    }


def build_special_exam_lookup(dept: str) -> dict:
    """
    Returns {sem_key: [2021, 2022, 2023, ...]} for all main exams
    with published results for the given department.
    sem_key is like "1-1", "2-2", etc.
    """
    # ponytail: O(N) scan over distinct exams, database queries are cached/fast enough for standard analytics
    import re
    sem_pattern = re.compile(r'(\d+)(?:st|nd|rd|th)\s+year\s+(\d+)(?:st|nd|rd|th)\s+semester', re.IGNORECASE)
    year_pattern = re.compile(r'of\s+(\d{4})')
    
    ret_dict = {}
    dept_lower = dept.strip().lower()
    with get_connection() as conn:
        cur = conn.execute("""
            SELECT DISTINCT er.exam_id, er.exam_name
            FROM exam_results er
            JOIN scan_log sl ON er.profile_name = sl.profile_name AND er.exam_id = sl.exam_id
            WHERE LOWER(er.exam_name) NOT LIKE '%retake%'
              AND LOWER(er.exam_name) NOT LIKE '%re-take%'
              AND LOWER(er.exam_name) NOT LIKE '%improvement%'
              AND LOWER(er.exam_name) NOT LIKE '%special%'
              AND LOWER(er.exam_name) NOT LIKE '%make-up%'
              AND LOWER(er.exam_name) NOT LIKE '%makeup%'
              AND LOWER(er.exam_name) NOT LIKE '%supplementary%'
        """)
        for _, exam_name in cur.fetchall():
            ename_lower = exam_name.lower()
            if dept_lower == 'cse' and 'computer' not in ename_lower:
                continue
            elif dept_lower == 'eee' and 'electrical' not in ename_lower:
                continue
            elif dept_lower == 'civil' and 'civil' not in ename_lower:
                continue
                
            sem_m = sem_pattern.search(exam_name)
            yr_m = year_pattern.search(exam_name)
            if sem_m and yr_m:
                sem_key = f"{sem_m.group(1)}-{sem_m.group(2)}"
                year = int(yr_m.group(1))
                if sem_key not in ret_dict:
                    ret_dict[sem_key] = set()
                ret_dict[sem_key].add(year)
                
    for k in ret_dict:
        ret_dict[k] = sorted(list(ret_dict[k]))
    return ret_dict


def get_batch_first_participation_years(profile_name: str) -> dict:
    """
    Returns {sem_num: calendar_year} for the given batch.
    e.g. for 'cse 09': {1: 2022, 2: 2022, 3: 2023, 4: 2023, 5: 2024}
    """
    # ponytail: Selects the exam per semester with the highest student count (COUNT(reg_no)) to avoid readmitted student data skew.
    import re
    sem_pattern = re.compile(r'(\d+)(?:st|nd|rd|th)\s+year\s+(\d+)(?:st|nd|rd|th)\s+semester', re.IGNORECASE)
    year_pattern = re.compile(r'of\s+(\d{4})')
    
    ret_dict = {}
    with get_connection() as conn:
        cur = conn.execute("""
            SELECT exam_id, exam_name, COUNT(reg_no) AS student_count
            FROM exam_results
            WHERE profile_name = ?
              AND LOWER(exam_name) NOT LIKE '%retake%'
              AND LOWER(exam_name) NOT LIKE '%re-take%'
              AND LOWER(exam_name) NOT LIKE '%improvement%'
              AND LOWER(exam_name) NOT LIKE '%special%'
              AND LOWER(exam_name) NOT LIKE '%make-up%'
              AND LOWER(exam_name) NOT LIKE '%makeup%'
              AND LOWER(exam_name) NOT LIKE '%supplementary%'
            GROUP BY exam_id, exam_name
        """, (profile_name,))
        
        sem_exams = {}
        for exam_id_str, exam_name, count in cur.fetchall():
            sem_m = sem_pattern.search(exam_name)
            if not sem_m:
                continue
            
            yr = int(sem_m.group(1))
            sem_in_yr = int(sem_m.group(2))
            sem_num = (yr - 1) * 2 + sem_in_yr
            
            if sem_num not in sem_exams or count > sem_exams[sem_num][0]:
                sem_exams[sem_num] = (count, exam_name)
                
        for sem_num, (_, exam_name) in sem_exams.items():
            yr_m = year_pattern.search(exam_name)
            if yr_m:
                ret_dict[sem_num] = int(yr_m.group(1))
                
    return ret_dict


def compute_advanced_projection(
    deep_result: dict,
    effective_grades: dict,
    retake_records: list,
    profile_name: str = '',
    retake_clear_gp: float = 2.0,
    improvement_target_gp: float | None = None,
    special_exam_lookup: dict | None = None,
    batch_first_years: dict | None = None,
) -> dict:
    """
    Computes advanced projection details including retake clears and improvement eligibility.

    Classification rules (v2):
      - GP < 2.0  → pending_retakes (still failing)
      - GP >= 3.0 AND source is retake/improvement → ineligible_retake_cleared (well cleared)
      - 2.0 <= GP <= 2.75 → improvement_candidates (eligible, with GP widgets)
            ALSO if attempted before → already_attempted (informational, read-only, non-exclusive)
      - 2.76 <= GP <= 2.99 AND source is retake/improvement → ineligible_retake_cleared
      - 2.76 <= GP <= 2.99 AND source is main → not shown (fine as-is)
    """
    dept = get_dept_from_profile(profile_name) if profile_name else 'CSE'

    attempted_subjects = {}
    for rec in retake_records:
        for subj in rec.get('Subjects', []):
            code = str(subj.get('code', '')).strip().upper().replace(' ', '-')
            if not code: continue
            gp = min(float(subj.get('gp', 0) or 0), 4.0)
            grade = str(subj.get('grade', '')).strip().upper()
            eid = int(rec.get('_exam_id', 0) or 0)
            attempted_subjects.setdefault(code, []).append({'gp': gp, 'grade': grade, 'exam_id': eid})

    def _attempt_reason(attempts, curr_gp, orig_gp_val):
        latest = max(attempts, key=lambda a: a['exam_id'])
        if latest['gp'] == 0.0 and latest['grade'] not in ('F', 'I', 'W', 'WH'):
            if orig_gp_val is not None and curr_gp > orig_gp_val:
                return f"Didn't attend latest (previously increased to {curr_gp:.2f} from {orig_gp_val:.2f})"
            return "Didn't attend"
        if latest['gp'] == 0.0:
            return f"Attempted ({latest['grade']}) \u2014 {'still failing' if curr_gp < 2.0 else f'kept {curr_gp:.2f}'}"
        if orig_gp_val is not None and curr_gp > orig_gp_val:
            return f"Increased by {curr_gp - orig_gp_val:.2f} (from {orig_gp_val:.2f}), but still improvable"
        return f"Attempted ({latest['gp']:.2f}) \u2014 still {curr_gp:.2f}"

    pending_retakes = []
    improvement_candidates = []
    already_attempted = []
    ineligible_retake_cleared = []

    total_points = deep_result['true_cgpa'] * deep_result['total_credits']
    total_credits = deep_result['total_credits']
    
    projected_points_retakes = total_points
    projected_points_all = total_points

    for code, g in effective_grades.items():
        curr_gp = g['gp']
        credit = g['credit']
        source = g['source']
        subj_name = g.get('name', '')
        sem_num = get_semester_from_code(code, dept)

        # Determine is_special
        is_special = False
        if special_exam_lookup and batch_first_years:
            first_year = batch_first_years.get(sem_num)
            sem_key = f"{(sem_num - 1) // 2 + 1}-{1 if sem_num % 2 == 1 else 2}"
            if first_year and sem_key in special_exam_lookup:
                subsequent = sum(1 for y in special_exam_lookup[sem_key] if y > first_year)
                is_special = (subsequent >= 2)

        if curr_gp < 2.0:
            # --- Still failing ---
            simulated_gp = retake_clear_gp
            cgpa_impact = ((simulated_gp - curr_gp) * credit) / total_credits if total_credits > 0 else 0
            pending_retakes.append({
                'code': code, 'name': subj_name, 'current_gp': curr_gp, 'credit': credit,
                'simulated_gp': simulated_gp, 'cgpa_impact': cgpa_impact, 'semester': sem_num,
                'is_special': is_special
            })
            projected_points_retakes += (simulated_gp - curr_gp) * credit
            projected_points_all += (simulated_gp - curr_gp) * credit

        elif curr_gp >= 3.0 and source in ('retake_cleared', 'improvement_cleared', 'retake_improved'):
            # --- Well cleared (GP >= 3.0 via retake/improvement) ---
            if source == 'improvement_cleared':
                reason = "Cleared via improvement \u2014 cannot improve again"
            else:
                reason = "Cleared via retake \u2014 cannot improve"
            ineligible_retake_cleared.append({
                'code': code, 'name': subj_name, 'current_gp': curr_gp, 'credit': credit,
                'original_gp': g.get('original_gp', curr_gp),
                'reason': reason, 'clear_type': source, 'semester': sem_num
            })

        elif 2.0 <= curr_gp <= 2.75:
            # --- Eligible for improvement (regardless of past attempts) ---
            improvement_candidates.append({
                'code': code, 'name': subj_name, 'current_gp': curr_gp, 'credit': credit,
                'max_potential_gp': 4.0, 'source': source, 'semester': sem_num,
                'is_special': is_special
            })
            if improvement_target_gp is not None:
                simulated_gp = max(curr_gp, improvement_target_gp)
                projected_points_all += (simulated_gp - curr_gp) * credit

            # --- ALSO log in already_attempted if a retake/improvement was taken before ---
            if code not in attempted_subjects and source in ('retake_cleared', 'improvement_cleared', 'retake_improved'):
                # Retake improved it but still <= 2.75 (no raw retake_records passed)
                orig_gp_val = g.get('original_gp')
                reason_str = f"Increased by {curr_gp - orig_gp_val:.2f} (from {orig_gp_val:.2f}), but still improvable" if orig_gp_val is not None and curr_gp > orig_gp_val else f"Attempted but still {curr_gp:.2f}"
                already_attempted.append({
                    'code': code, 'name': subj_name, 'current_gp': curr_gp, 'credit': credit,
                    'attempt_gp': curr_gp,
                    'reason': reason_str,
                    'semester': sem_num
                })

        elif 2.76 <= curr_gp <= 2.99 and source in ('retake_cleared', 'improvement_cleared', 'retake_improved'):
            # --- Retake pushed GP above 2.75 but below 3.0 → treat as cleared ---
            if source == 'improvement_cleared':
                reason = "Cleared via improvement \u2014 cannot improve again"
            else:
                reason = "Cleared via retake \u2014 cannot improve"
            ineligible_retake_cleared.append({
                'code': code, 'name': subj_name, 'current_gp': curr_gp, 'credit': credit,
                'original_gp': g.get('original_gp', curr_gp),
                'reason': reason, 'clear_type': source, 'semester': sem_num
            })

        if code in attempted_subjects and not (curr_gp >= 2.76 and source in ('retake_cleared', 'improvement_cleared', 'retake_improved')):
            already_attempted.append({
                'code': code, 'name': subj_name, 'current_gp': curr_gp, 'credit': credit,
                'attempt_gp': max((a['gp'] for a in attempted_subjects[code]), default=0),
                'reason': _attempt_reason(attempted_subjects[code], curr_gp, g.get('original_gp')),
                'semester': sem_num
            })

        # else: 2.76 <= GP <= 2.99 or >= 3.0 from main exam with no retake attempts → not shown

    proj_cgpa_retakes = projected_points_retakes / total_credits if total_credits > 0 else 0.0
    proj_cgpa_all = projected_points_all / total_credits if total_credits > 0 else 0.0

    improvement_candidates.sort(key=lambda x: (x.get('semester', 0), x['code']))
    already_attempted.sort(key=lambda x: (x.get('semester', 0), x['code']))
    ineligible_retake_cleared.sort(key=lambda x: (x.get('semester', 0), x['code']))
    pending_retakes.sort(key=lambda x: (x.get('semester', 0), x['code']))

    return {
        "current_true_cgpa": deep_result['true_cgpa'],
        "projected_cgpa_after_retakes": round(proj_cgpa_retakes, 2),
        "projected_cgpa_after_all": round(proj_cgpa_all, 2),
        "cgpa_gain_from_retakes": round(proj_cgpa_retakes - deep_result['true_cgpa'], 2),
        "cgpa_gain_from_improvements": round(proj_cgpa_all - proj_cgpa_retakes, 2),
        "retake_clear_gp": retake_clear_gp,
        "improvement_target_gp": improvement_target_gp,
        "pending_retakes": pending_retakes,
        "improvement_candidates": improvement_candidates,
        "already_attempted": already_attempted,
        "ineligible_retake_cleared": ineligible_retake_cleared,
    }


def compute_adjusted_cgpa(
    effective_grades: dict,
    overrides: dict,
    official_records: dict | None = None,
    dept: str | None = None,
) -> tuple[float, float]:
    """
    Recompute CGPA after applying per-subject GP overrides.
    Returns (adjusted_cgpa, total_credits).
    Override only applies if target_gp > current_gp (R3: result stays unless better).
    """
    total_points = 0.0
    total_credits = 0.0
    for code, g in effective_grades.items():
        credit = g['credit']
        gp = g['gp']
        if code in overrides:
            target = overrides[code]
            if target > gp:  # only replace if strictly better
                gp = target
        total_points += gp * credit
        total_credits += credit
    if official_records and dept:
        graded_sems = {s for code in effective_grades if (s := get_semester_from_code(code, dept)) > 0}
        for sem_num, o_rec in official_records.items():
            if sem_num not in graded_sems and o_rec.get('gpa', 0) > 0:
                sem_cr = get_semester_total_credits(dept, sem_num)
                if sem_cr > 0:
                    total_points += o_rec['gpa'] * sem_cr
                    total_credits += sem_cr
    adjusted_cgpa = round(total_points / total_credits, 2) if total_credits > 0 else 0.0
    return adjusted_cgpa, total_credits


def compute_per_semester_breakdown(
    effective_grades: dict,
    dept: str,
    current_semester: int,
    overrides: dict | None = None,
    official_records: dict | None = None,
    profile_name: str = "",
) -> list[dict]:
    """
    Computes per-semester GPA and cumulative CGPA from effective grades.

    Args:
        effective_grades: code -> {gp, credit, source, ...} from deep analysis
        dept: department string (CSE, EEE, Civil)
        current_semester: absolute semester number (1-8)
        overrides: optional per-code GP overrides (for Adjusted CGPA mode)
        official_records: optional dict of {semester_num: {gpa, cgpa}} from portal
        profile_name: optional profile name to scope old curriculum logic

    Returns:
        List of dicts sorted by semester:
        [{'semester': 1, 'label': '1-1', 'computed_gpa': 3.12, 'computed_cgpa': 3.12,
          'official_gpa': 3.10, 'official_cgpa': 3.10, 'credits': 20.5, 'points': 63.96}, ...]
    """
    def _sem_label(sem_num):
        yr = (sem_num - 1) // 2 + 1
        s = 1 if sem_num % 2 == 1 else 2
        return f"{yr}-{s}"

    # Group effective grades by semester
    sem_courses = {}  # sem_num -> [(code, original_gp, adjusted_gp, credit), ...]
    for code, g in effective_grades.items():
        sem = get_semester_from_code(code, dept)
        if sem <= 0:
            continue
        orig_gp = g.get('original_gp', g['gp'])
        gp = g['gp']
        # Apply override if present (Adjusted CGPA mode)
        if overrides and code in overrides:
            override_gp = overrides[code]
            if override_gp > gp:
                gp = override_gp
        if sem not in sem_courses:
            sem_courses[sem] = []
        sem_courses[sem].append((code, orig_gp, gp, g['credit']))

    # Build per-semester breakdown with running CGPA
    result = []
    cumulative_points_orig = 0.0
    cumulative_credits_orig = 0.0
    cumulative_points_adj = 0.0
    cumulative_credits_adj = 0.0

    target_max_sem = current_semester
    if target_max_sem <= 0:
        if sem_courses:
            target_max_sem = max(sem_courses.keys())
        elif official_records:
            target_max_sem = max(official_records.keys())
        else:
            target_max_sem = 8
    if official_records:
        target_max_sem = max(target_max_sem, max(official_records.keys()))

    # Prior Baseline Anchoring: ONLY for old curriculum main batch profiles (05, 06 batch).
    # If early semesters are missing from scanned history, seed cumulative points & credits
    # using the official CGPA record of the first available semester so running CGPA isn't
    # artificially inflated over a cherry-picked subset of upper semesters.
    min_scanned_sem = min(sem_courses.keys()) if sem_courses else 1
    is_old_batch = is_old_curriculum_profile(profile_name, effective_grades)
    if is_old_batch and min_scanned_sem > 1 and official_records and min_scanned_sem in official_records:
        o_cgpa = official_records[min_scanned_sem].get('cgpa', 0.0)
        o_gpa = official_records[min_scanned_sem].get('gpa', 0.0)
        if o_cgpa > 0 and o_gpa > 0:
            c_m = sum(cr for _, _, _, cr in sem_courses[min_scanned_sem])
            c_prior = sum(get_semester_total_credits(dept, s) for s in range(1, min_scanned_sem))
            p_prior = max(0.0, o_cgpa * (c_prior + c_m) - o_gpa * c_m)
            cumulative_credits_orig = c_prior
            cumulative_points_orig = p_prior
            cumulative_credits_adj = c_prior
            cumulative_points_adj = p_prior

    for sem_num in range(1, target_max_sem + 1):
        courses = sem_courses.get(sem_num, [])
        if not courses:
            official = official_records.get(sem_num, {}) if official_records else {}
            o_gpa = official.get('gpa')
            sem_cr = get_semester_total_credits(dept, sem_num) if (o_gpa and o_gpa > 0) else 0.0
            if sem_cr > 0:
                sem_pts = o_gpa * sem_cr
                cumulative_points_orig += sem_pts
                cumulative_credits_orig += sem_cr
                cumulative_points_adj += sem_pts
                cumulative_credits_adj += sem_cr
                cum_orig = round(cumulative_points_orig / cumulative_credits_orig, 2)
                cum_adj = round(cumulative_points_adj / cumulative_credits_adj, 2)
                o_cgpa = official.get('cgpa')
                result.append({
                    'semester': sem_num,
                    'label': _sem_label(sem_num),
                    'computed_gpa': o_gpa,
                    'computed_cgpa': cum_adj,
                    'official_gpa': o_gpa,
                    'official_cgpa': o_cgpa if (o_cgpa and o_cgpa > 0) else cum_orig,
                    'credits': round(sem_cr, 2),
                    'points': round(sem_pts, 2),
                    'course_count': 0,
                })
            continue

        sem_points_original = sum(orig_gp * cr for _, orig_gp, _, cr in courses)
        sem_points_adjusted = sum(adj_gp * cr for _, _, adj_gp, cr in courses)
        sem_credits = sum(cr for _, _, _, cr in courses)
        
        sem_gpa_orig = round(sem_points_original / sem_credits, 2) if sem_credits > 0 else 0.0
        sem_gpa_adj = round(sem_points_adjusted / sem_credits, 2) if sem_credits > 0 else 0.0

        cumulative_points_orig += sem_points_original
        cumulative_credits_orig += sem_credits
        cumulative_cgpa_orig = round(cumulative_points_orig / cumulative_credits_orig, 2) if cumulative_credits_orig > 0 else 0.0

        cumulative_points_adj += sem_points_adjusted
        cumulative_credits_adj += sem_credits
        cumulative_cgpa_adj = round(cumulative_points_adj / cumulative_credits_adj, 2) if cumulative_credits_adj > 0 else 0.0

        # Get official values if available
        official = official_records.get(sem_num, {}) if official_records else {}
        o_gpa = official.get('gpa')
        o_cgpa = official.get('cgpa')

        # Fallback if official GPA/CGPA is missing or <= 0
        if o_gpa is None or o_gpa <= 0.0:
            o_gpa = sem_gpa_orig
        if o_cgpa is None or o_cgpa <= 0.0:
            o_cgpa = cumulative_cgpa_orig

        result.append({
            'semester': sem_num,
            'label': _sem_label(sem_num),
            'computed_gpa': sem_gpa_adj,      # "computed_gpa" key represents Adjusted GPA
            'computed_cgpa': cumulative_cgpa_adj,  # "computed_cgpa" key represents Adjusted CGPA
            'official_gpa': o_gpa,
            'official_cgpa': o_cgpa,
            'credits': round(sem_credits, 2),
            'points': round(sem_points_original, 2),
            'course_count': len(courses),
        })

    return result


# ---------------------------------------------------------------------------
# Readd / Incomplete History Resolution
# ---------------------------------------------------------------------------

def get_incomplete_history_students(profile_name: str) -> list:
    """
    Detects students whose exam result count is less than the number of
    exam scans in this profile's scan_log.

    A student with fewer results than the profile's exam count is likely a
    readd student whose earlier semesters (from a previous batch) were never
    scanned into this profile.

    Returns list of dicts: {reg_no, name, sess_id, student_exam_count, profile_exam_count}
    """
    with get_connection() as conn:
        profile_exam_count = conn.execute(
            "SELECT COUNT(*) FROM scan_log WHERE profile_name=?",
            (profile_name,)
        ).fetchone()[0]

        if profile_exam_count == 0:
            return []

        cur = conn.execute("""
            SELECT s.reg_no, s.name, s.sess_id,
                   COUNT(DISTINCT er.exam_id) as student_exam_count
            FROM students s
            LEFT JOIN exam_results er
                   ON s.profile_name = er.profile_name
                  AND s.reg_no = er.reg_no
                  AND s.sess_id = er.sess_id
            WHERE s.profile_name=?
            GROUP BY s.reg_no, s.sess_id
            HAVING COUNT(DISTINCT er.exam_id) < ?
            ORDER BY student_exam_count ASC
        """, (profile_name, profile_exam_count))

        results = []
        for row in cur.fetchall():
            results.append({
                "reg_no":               row[0],
                "name":                 row[1],
                "sess_id":              row[2],
                "student_exam_count":   row[3],
                "profile_exam_count":   profile_exam_count,
            })
        return results


def save_cross_batch_history(
    profile_name: str,
    reg_no: int,
    scanned_history: list,
    exam_name_map: dict,
    sess_id: str = None
) -> int:
    """
    Saves intelligently filtered cross-batch history for a readd student.

    Process:
    1. Attaches exam names from exam_name_map and filters out retake/improvement exams.
    2. Groups remaining (main) exams by their semester label
       (e.g. "1st year 1st Semester") extracted from the exam name.
    3. For each semester group, keeps only the result with the highest numeric exam_id
       ('latest exam wins' — handles students who repeated a semester due to readd).
    4. Saves the winning results under (profile_name, reg_no) via the standard upsert
       pipeline, so the existing CGPA calculation works automatically.

    Returns the number of semester results saved.
    """
    RETAKE_KEYWORDS = [
        "retake", "re-take", "improvement", "special",
        "make-up", "makeup", "supplementary"
    ]
    # Matches patterns like "1st year 1st Semester", "2nd year 2nd Semester", etc.
    SEM_PATTERN = re.compile(
        r'(\d+(?:st|nd|rd|th)\s+year\s+\d+(?:st|nd|rd|th)\s+semester)',
        re.IGNORECASE
    )

    # Step 1: Attach resolved exam names and filter retake/improvement exams
    main_exams = []
    for res in scanned_history:
        eid = str(res.get('_exam_id', ''))
        ename = exam_name_map.get(eid, res.get('_exam_name', ''))
        if not ename:
            continue
        if any(kw in ename.lower() for kw in RETAKE_KEYWORDS):
            continue
        # Work on a copy to avoid mutating the caller's data
        r = dict(res)
        r['_resolved_exam_name'] = ename
        r['_exam_id'] = eid
        main_exams.append(r)

    if not main_exams:
        return 0

    # Resolve sess_id: use provided value, or look up from students table
    if not sess_id:
        with get_connection() as conn:
            row = conn.execute(
                "SELECT sess_id FROM students WHERE profile_name=? AND reg_no=? LIMIT 1",
                (profile_name, reg_no)
            ).fetchone()
            sess_id = row[0] if row else 'AUTO'

    # Step 2: Group by semester label, keep latest exam_id per group
    semester_groups = {}  # sem_label -> (exam_id_int, result_dict)
    for res in main_exams:
        ename = res['_resolved_exam_name']
        m = SEM_PATTERN.search(ename)
        sem_label = m.group(1).lower().strip() if m else ename.lower()

        try:
            eid_int = int(res['_exam_id'])
        except (ValueError, TypeError):
            eid_int = 0

        if sem_label not in semester_groups:
            semester_groups[sem_label] = (eid_int, res)
        else:
            current_eid, _ = semester_groups[sem_label]
            if eid_int > current_eid:
                semester_groups[sem_label] = (eid_int, res)

    # Step 3: Save each winning semester result under the current profile
    stmts = []
    for sem_label, (eid_int, res) in semester_groups.items():
        exam_id  = str(res['_exam_id'])
        exam_name = res['_resolved_exam_name']
        upsert_exam_result(profile_name, res, exam_id, exam_name, stmts, sess_id=sess_id)

    if stmts:
        with get_connection() as conn:
            for sql, params in stmts:
                conn.execute(sql, params)

    logger.info(
        f"save_cross_batch_history: saved {len(semester_groups)} semester(s) "
        f"for reg_no={reg_no} under profile='{profile_name}'"
    )
    return len(semester_groups)


def delete_exam(profile_name: str, exam_id: str):

    """
    Permanently deletes all data for a specific exam scan.
    Student roster is preserved — only exam_results, subject_grades,
    and scan_log rows for this (profile_name, exam_id) are removed.
    Safe to call multiple times (idempotent).
    """
    with get_connection() as conn:
        conn.execute(
            "DELETE FROM subject_grades WHERE profile_name=? AND exam_id=?",
            (profile_name, exam_id)
        )
        conn.execute(
            "DELETE FROM exam_results WHERE profile_name=? AND exam_id=?",
            (profile_name, exam_id)
        )
        conn.execute(
            "DELETE FROM scan_log WHERE profile_name=? AND exam_id=?",
            (profile_name, exam_id)
        )
        conn.commit()


# ---------------------------------------------------------------------------
# Readd Detection Helpers
# ---------------------------------------------------------------------------

def _extract_batch_number(profile_name: str) -> int | None:
    """Extract trailing batch number from profile names like 'cse 10' or 'mec cse 08'."""
    m = re.search(r'(\d+)\s*$', str(profile_name).strip())
    return int(m.group(1)) if m else None


def sort_profile_names(names) -> list[str]:
    """Sort profile names in natural ascending order (prefix, then numeric batch)."""
    def _key(name: str):
        b = _extract_batch_number(name)
        prefix = re.sub(r'\d+\s*$', '', str(name).strip().lower()).strip()
        return (prefix, b if b is not None else float('inf'), str(name).lower())
    return sorted(names, key=_key)


def get_senior_batch_profiles(profile_name: str) -> dict:
    """
    Given a profile like 'cse 10' or 'mec cse 09', returns all profiles with the
    same college and department but a LOWER batch number (senior/older batches).
    """
    batch_num = _extract_batch_number(profile_name)
    if batch_num is None:
        return {}
    dept_prefix = get_dept_from_profile(profile_name).lower()

    all_profiles = get_profiles()
    target_college = (all_profiles.get(profile_name, {}).get("college") or "FEC").upper()
    senior = {}
    for p_name, p_data in all_profiles.items():
        if p_name == profile_name:
            continue
        p_college = (p_data.get("college") or "FEC").upper()
        if p_college != target_college:
            continue
        if get_dept_from_profile(p_name).lower() != dept_prefix:
            continue
        p_batch = _extract_batch_number(p_name)
        if p_batch is not None and p_batch < batch_num:
            senior[p_name] = p_data
    return senior


def get_profile_student_regs(profile_name: str, include_archived: bool = False) -> set:
    """Returns the set of registration numbers currently in a profile.
    By default excludes archived (absent-on-first-exam) students."""
    regs = set()
    with get_connection() as conn:
        sql = "SELECT reg_no FROM students WHERE profile_name=?"
        if not include_archived:
            sql += " AND COALESCE(is_archived, 0) = 0"
        cur = conn.execute(sql, (profile_name,))
        for row in cur.fetchall():
            regs.add(int(row[0]))
    return regs


# ---------------------------------------------------------------------------
# Profile management
# ---------------------------------------------------------------------------

def delete_profile(profile_name: str):
    with get_connection() as conn:
        # Manually cascade since WAL mode may buffer
        conn.execute("DELETE FROM exam_results WHERE profile_name=?", (profile_name,))
        conn.execute("DELETE FROM subject_grades WHERE profile_name=?", (profile_name,))
        conn.execute("DELETE FROM students WHERE profile_name=?", (profile_name,))
        conn.execute("DELETE FROM profiles WHERE name=?", (profile_name,))
        conn.execute("DELETE FROM scan_log WHERE profile_name=?", (profile_name,))
        conn.commit()


def rename_profile(old_name: str, new_name: str):
    with get_connection() as conn:
        # Insert new profile by copying old
        conn.execute("""
            INSERT INTO profiles (name, pro_id, sess_id, timestamp, is_provisional, batch_source, college)
            SELECT ?, pro_id, sess_id, timestamp, is_provisional, batch_source, COALESCE(college, 'FEC')
            FROM profiles WHERE name=?
        """, (new_name, old_name))
        
        # Move all children to new profile
        conn.execute("UPDATE students SET profile_name=? WHERE profile_name=?", (new_name, old_name))
        conn.execute("UPDATE exam_results SET profile_name=? WHERE profile_name=?", (new_name, old_name))
        conn.execute("UPDATE subject_grades SET profile_name=? WHERE profile_name=?", (new_name, old_name))
        conn.execute("UPDATE scan_log SET profile_name=? WHERE profile_name=?", (new_name, old_name))
        
        # Delete old profile
        conn.execute("DELETE FROM profiles WHERE name=?", (old_name,))
        conn.commit()


# ---------------------------------------------------------------------------
# Advanced Analytics (Trends & Grade Distribution)
# ---------------------------------------------------------------------------

def get_batch_max_semester(profile_name: str) -> int:
    """
    Determines the maximum semester number that the batch as a whole has published results for.
    It counts how many students have results for each semester_num, and returns the highest
    semester_num that has at least a significant portion of the cohort.
    """
    RETAKE_KEYWORDS = [
        "retake", "re-take", "improvement", "special",
        "make-up", "makeup", "supplementary"
    ]
    SEM_PATTERN = re.compile(
        r'(\d+(?:st|nd|rd|th)\s+year\s+\d+(?:st|nd|rd|th)\s+semester)',
        re.IGNORECASE
    )

    with get_connection() as conn:
        cur = conn.execute("""
            SELECT e.reg_no, e.exam_name
            FROM exam_results e
            JOIN students s ON e.profile_name = s.profile_name
                           AND e.reg_no = s.reg_no
                           AND e.sess_id = s.sess_id
            WHERE e.profile_name = ?
              AND LOWER(e.exam_name) NOT LIKE '%retake%'
              AND LOWER(e.exam_name) NOT LIKE '%re-take%'
              AND LOWER(e.exam_name) NOT LIKE '%improvement%'
              AND LOWER(e.exam_name) NOT LIKE '%special%'
              AND LOWER(e.exam_name) NOT LIKE '%make-up%'
              AND LOWER(e.exam_name) NOT LIKE '%makeup%'
              AND LOWER(e.exam_name) NOT LIKE '%supplementary%'
        """, (profile_name,))
        rows = cur.fetchall()

    if not rows:
        return 0

    sem_counts = defaultdict(set)
    for reg_no, exam_name in rows:
        safe_exam_name = str(exam_name) if exam_name is not None and exam_name == exam_name else ""
        if any(kw in safe_exam_name.lower() for kw in RETAKE_KEYWORDS):
            continue

        m = SEM_PATTERN.search(safe_exam_name)
        sem_label = m.group(1).title().strip() if m else safe_exam_name.title().strip()

        # Attempt to parse semester num from label
        sem_num = 0
        yr_match = re.search(r'(\d)[a-z]{2}\s*Yr', sem_label, re.IGNORECASE)
        sem_match = re.search(r'(\d)[a-z]{2}\s*Sem', sem_label, re.IGNORECASE)
        if not yr_match:
            yr_match = re.search(r'(\d)[a-z]{2}\s*Year', sem_label, re.IGNORECASE)
        if not sem_match:
            sem_match = re.search(r'(\d)[a-z]{2}\s*Semester', sem_label, re.IGNORECASE)

        if yr_match and sem_match:
            yr = int(yr_match.group(1))
            sem_in_yr = int(sem_match.group(1))
            if sem_in_yr > 2:
                sem_num = sem_in_yr
            else:
                sem_num = (yr - 1) * 2 + sem_in_yr
        elif sem_match:
            sem_num = int(sem_match.group(1))

        if sem_num > 0:
            sem_counts[sem_num].add(reg_no)

    if not sem_counts:
        return 0

    max_cohort_size = max(len(regs) for regs in sem_counts.values())
    threshold = min(5, max(1, max_cohort_size // 2))

    valid_sems = [sem for sem, regs in sem_counts.items() if len(regs) >= threshold]
    return max(valid_sems) if valid_sems else 0


def get_longitudinal_data(profile_name: str, max_semester: int = None) -> dict:
    """
    Retrieves longitudinal data for all students in a profile, filtering out
    retake exams, ensuring "latest exam_id wins" for readmitted students,
    and optionally capping at a max_semester to filter future semester data.
    Returns: dict mapping reg_no -> list of semester records (sorted by semester_num)
    """
    RETAKE_KEYWORDS = [
        "retake", "re-take", "improvement", "special",
        "make-up", "makeup", "supplementary"
    ]
    SEM_PATTERN = re.compile(
        r'(\d+(?:st|nd|rd|th)\s+year\s+\d+(?:st|nd|rd|th)\s+semester)',
        re.IGNORECASE
    )

    with get_connection() as conn:
        # Fetch all exams and students for this profile
        cur = conn.execute("""
            SELECT e.reg_no, s.name, e.exam_id, e.exam_name, e.gpa, e.cgpa, e.result_status
            FROM exam_results e
            JOIN students s ON e.profile_name = s.profile_name
                           AND e.reg_no = s.reg_no
                           AND e.sess_id = s.sess_id
            WHERE e.profile_name = ?
              AND LOWER(e.exam_name) NOT LIKE '%retake%'
              AND LOWER(e.exam_name) NOT LIKE '%re-take%'
              AND LOWER(e.exam_name) NOT LIKE '%improvement%'
              AND LOWER(e.exam_name) NOT LIKE '%special%'
              AND LOWER(e.exam_name) NOT LIKE '%make-up%'
              AND LOWER(e.exam_name) NOT LIKE '%makeup%'
              AND LOWER(e.exam_name) NOT LIKE '%supplementary%'
        """, (profile_name,))
        
        all_records = cur.fetchall()

    student_groups = {} # reg_no -> {sem_label -> record_dict}

    for row in all_records:
        reg_no, name, exam_id, exam_name, gpa, cgpa, result_status = row
        
        # Safeguard: if exam_name is NaN (float) or int, force to string
        safe_exam_name = str(exam_name) if exam_name is not None and exam_name == exam_name else ""
        
        if any(kw in safe_exam_name.lower() for kw in RETAKE_KEYWORDS):
            continue
            
        m = SEM_PATTERN.search(safe_exam_name)
        sem_label = m.group(1).title().strip() if m else safe_exam_name.title().strip()
        
        try:
            eid_int = int(exam_id)
        except (ValueError, TypeError):
            eid_int = 0

        # Attempt to parse semester num from label
        sem_num = 0
        yr_match = re.search(r'(\d)[a-z]{2}\s*Yr', sem_label, re.IGNORECASE)
        sem_match = re.search(r'(\d)[a-z]{2}\s*Sem', sem_label, re.IGNORECASE)
        # Fallback to older patterns if 'Yr' isn't used
        if not yr_match:
            yr_match = re.search(r'(\d)[a-z]{2}\s*Year', sem_label, re.IGNORECASE)
        if not sem_match:
            sem_match = re.search(r'(\d)[a-z]{2}\s*Semester', sem_label, re.IGNORECASE)
            
        if yr_match and sem_match:
            yr = int(yr_match.group(1))
            sem_in_yr = int(sem_match.group(1))
            if sem_in_yr > 2:
                # Consecutively numbered semesters (e.g. 3rd year 6th Semester -> semester 6)
                sem_num = sem_in_yr
            else:
                sem_num = (yr - 1) * 2 + sem_in_yr
        elif sem_match:
            # Fallback when year title is missing (e.g. "1st Semester Examination" -> semester 1)
            sem_num = int(sem_match.group(1))

        rec = {
            'reg_no': reg_no,
            'name': name,
            'exam_id': eid_int,
            'exam_name': exam_name,
            'gpa': gpa or 0.0,
            'cgpa': cgpa or 0.0,
            'result_status': result_status,
            'semester_num': sem_num,
            'semester_label': sem_label
        }

        if reg_no not in student_groups:
            student_groups[reg_no] = {}
        
        # Latest exam_id wins for the same semester label
        if sem_label not in student_groups[reg_no]:
            student_groups[reg_no][sem_label] = rec
        else:
            if eid_int > student_groups[reg_no][sem_label]['exam_id']:
                student_groups[reg_no][sem_label] = rec

    # Convert to sorted list per student
    # CR5-001: Filter out records where sem_num=0 (unparseable exam names).
    # A sem_num=0 record sorts to position-0 of the timeline and acts as a spurious
    # anchor for np.polyfit, corrupting trajectory slope calculations.
    final_data = {}
    for reg_no, sem_dict in student_groups.items():
        if not sem_dict:
            continue
        sorted_records = sorted(
            (r for r in sem_dict.values() if r['semester_num'] > 0 and (max_semester is None or r['semester_num'] <= max_semester)),
            key=lambda x: (x['semester_num'], x['exam_id'])
        )
        if sorted_records:
            final_data[reg_no] = sorted_records

    return final_data


def get_retake_success_stats(profile_name: str) -> list[dict]:
    """
    Computes success rates for retakes and improvements across the batch.
    Requires at least 2 attempts for a subject.
    Determines first attempt chronologically using a window function.
    """
    with get_connection() as conn:
        cur = conn.execute("""
            SELECT reg_no, subject_code,
                   MAX(CASE WHEN rn_asc = 1 THEN grade_point END) as first_gp,
                   MAX(grade_point) as best_gp,
                   COUNT(*) as attempts
            FROM (
                SELECT reg_no, subject_code, grade_point,
                       ROW_NUMBER() OVER (
                           PARTITION BY reg_no, subject_code 
                           ORDER BY CAST(exam_id AS INTEGER) ASC
                       ) as rn_asc
                FROM subject_grades
                WHERE profile_name = ?
            )
            GROUP BY reg_no, subject_code
            HAVING COUNT(*) > 1
        """, (profile_name,))
        
        rows = cur.fetchall()

    stats = []
    for reg, code, first_gp, best_gp, attempts in rows:
        fgp = float(first_gp or 0.0)
        bgp = float(best_gp or 0.0)
        passed_after = (fgp < 2.0 and bgp >= 2.0)
        gp_gain = bgp - fgp
        stats.append({
            'reg_no': reg,
            'subject_code': code,
            'attempts': attempts,
            'first_gp': fgp,
            'best_gp': bgp,
            'gp_gain': gp_gain,
            'passed_after_retake': passed_after
        })
    return stats


def get_cross_batch_comparison(profile_names: list[str], semester_pattern: str) -> dict:
    """
    Compares the performance of multiple batches on a specific semester.
    Finds the main exam (highest student count) matching the pattern for each profile.
    Uses BULK fetches to optimize connection and latency on Streamlit Cloud.
    """
    if not profile_names:
        return {}

    RETAKE_KEYWORDS = [
        "retake", "re-take", "improvement", "special",
        "make-up", "makeup", "supplementary"
    ]
    
    results = {}
    
    # 1. Bulk query to find all exams matching the pattern for all selected profiles
    placeholders = ",".join(["?"] * len(profile_names))
    query1 = f"""
        SELECT profile_name, exam_id, exam_name, COUNT(reg_no) as student_count
        FROM exam_results
        WHERE profile_name IN ({placeholders}) AND exam_name LIKE ?
        GROUP BY profile_name, exam_id, exam_name
    """
    params1 = tuple(profile_names) + (f"%{semester_pattern}%",)
    
    profile_exams = defaultdict(list)
    with get_connection() as conn:
        cur = conn.execute(query1, params1)
        for profile, eid, ename, scount in cur.fetchall():
            profile_exams[profile].append((eid, ename, scount))
            
    # 2. In Python, identify the main exam (highest student count) for each profile
    main_exams = {} # profile_name -> (eid, ename)
    for profile in profile_names:
        exams = profile_exams.get(profile, [])
        main_exam = None
        max_students = 0
        
        for eid, ename, scount in exams:
            if any(kw in (ename or '').lower() for kw in RETAKE_KEYWORDS):
                continue
            
            # Safe parsing of exam_id as int
            try:
                eid_val = int(eid)
            except (ValueError, TypeError):
                eid_val = 0
                
            try:
                main_eid_val = int(main_exam[0]) if main_exam else 0
            except (ValueError, TypeError):
                main_eid_val = 0
                
            if scount > max_students or (scount == max_students and main_exam and eid_val > main_eid_val):
                max_students = scount
                main_exam = (eid, ename)
                
        if main_exam:
            main_exams[profile] = main_exam
            
    if not main_exams:
        return {}
        
    # 3. Bulk fetch all GPAs for all matched main exams in one single query
    gpa_clauses = []
    gpa_params = []
    for profile, (eid, _) in main_exams.items():
        gpa_clauses.append("(profile_name = ? AND exam_id = ?)")
        gpa_params.extend([profile, eid])
        
    query2 = f"""
        SELECT profile_name, gpa, cgpa, result_status, raw_json
        FROM exam_results
        WHERE {" OR ".join(gpa_clauses)}
    """
    
    gpas_by_profile = defaultdict(list)
    cgpas_by_profile = defaultdict(list)
    pass_by_profile = defaultdict(int)
    with get_connection() as conn:
        cur = conn.execute(query2, tuple(gpa_params))
        for profile, gpa, cgpa, status, raw_json in cur.fetchall():
            if gpa is not None:
                gpas_by_profile[profile].append(gpa)
                st_low = (status or "").lower()
                try:
                    subjects = json.loads(raw_json).get("Subjects", []) if raw_json else []
                except (ValueError, TypeError, AttributeError):
                    subjects = []
                # ponytail: DU odd-semester portal prints 'Promoted' even with F grades / GPA < 2.0
                has_fail = (
                    "fail" in st_low
                    or "not promoted" in st_low
                    or "withheld" in st_low
                    or any(str(s.get("grade", "")).strip().upper() == "F" for s in subjects)
                )
                if not has_fail and gpa >= 2.0:
                    pass_by_profile[profile] += 1
            if cgpa is not None:
                cgpas_by_profile[profile].append(cgpa)
                
    # 4. Compute statistics for each profile
    for profile, (eid, ename) in main_exams.items():
        gpas = gpas_by_profile.get(profile, [])
        if not gpas:
            continue
            
        results[profile] = {
            'exam_name': ename,
            'students': len(gpas),
            'mean_gpa': round(statistics.mean(gpas), 2),
            'median_gpa': round(statistics.median(gpas), 2),
            'pass_rate': round(pass_by_profile[profile] / len(gpas) * 100, 1),
            'honours_count': sum(1 for s in gpas if s >= 3.75),
            'gpa_list': gpas,
            'cgpa_list': cgpas_by_profile.get(profile, [])
        }
        
    return results


def get_all_campus_exam_ranking(
    profile_names: list[str] = None,
    semester_pattern: str = None,
    exam_id: str = None,
    dept: str = None,
    batch_num: int = None,
) -> tuple[list[dict], str]:
    """Fetch combined student rows across multiple campus profiles for hierarchy ranking."""
    RETAKE_KEYWORDS = ("retake", "re-take", "improvement", "special", "make-up", "makeup", "supplementary")
    target_pairs = []  # [(profile_name, exam_id, exam_name)]
    resolved_exam_name = ""

    with get_connection() as conn:
        if profile_names and semester_pattern:
            ph = ",".join("?" * len(profile_names))
            rows = conn.execute(
                f"""SELECT profile_name, exam_id, exam_name, COUNT(reg_no) AS cnt
                    FROM exam_results
                    WHERE profile_name IN ({ph}) AND exam_name LIKE ?
                    GROUP BY profile_name, exam_id, exam_name""",
                tuple(profile_names) + (f"%{semester_pattern}%",),
            ).fetchall()
            by_prof = defaultdict(list)
            for pname, eid, ename, cnt in rows:
                by_prof[pname].append((eid, ename, cnt))
            for pname in profile_names:
                best = None
                best_cnt = -1
                best_eid_int = -1
                for eid, ename, cnt in by_prof.get(pname, []):
                    if any(kw in (ename or "").lower() for kw in RETAKE_KEYWORDS):
                        continue
                    try:
                        eid_int = int(eid)
                    except (ValueError, TypeError):
                        eid_int = 0
                    if cnt > best_cnt or (cnt == best_cnt and eid_int > best_eid_int):
                        best_cnt = cnt
                        best_eid_int = eid_int
                        best = (eid, ename)
                if best:
                    target_pairs.append((pname, best[0], best[1]))
                    if not resolved_exam_name:
                        resolved_exam_name = best[1] or ""
        elif exam_id:
            rows = conn.execute(
                """SELECT er.profile_name, er.exam_name, COUNT(er.reg_no) AS cnt
                   FROM exam_results er
                   JOIN profiles p ON er.profile_name = p.name
                   WHERE er.exam_id = ?
                   GROUP BY er.profile_name, er.exam_name""",
                (str(exam_id),),
            ).fetchall()
            eligible = []
            for pname, ename, cnt in rows:
                if dept and get_dept_from_profile(pname).upper() != dept.upper():
                    continue
                if batch_num is not None:
                    pb = _extract_batch_number(pname)
                    if pb is not None and pb != batch_num:
                        continue
                eligible.append((pname, ename, cnt))
            max_cnt = max((c for _, _, c in eligible), default=0)
            for pname, ename, cnt in eligible:
                # Guard against 1-student stray guest profiles when real cohorts exist
                if max_cnt >= 5 and cnt < 3 and batch_num is None:
                    continue
                target_pairs.append((pname, str(exam_id), ename))
                if not resolved_exam_name and ename:
                    resolved_exam_name = ename

        if not target_pairs:
            return [], resolved_exam_name

        clauses = []
        params = []
        for pname, eid, _ in target_pairs:
            clauses.append("(er.profile_name = ? AND er.exam_id = ?)")
            params.extend([pname, str(eid)])

        sql = f"""
            SELECT er.reg_no,
                   COALESCE(s.name, 'Unknown') AS student_name,
                   COALESCE(p.college, 'FEC') AS college_code,
                   er.result_status,
                   er.gpa,
                   er.cgpa,
                   er.sess_id,
                   er.profile_name,
                   er.raw_json
            FROM exam_results er
            JOIN profiles p ON er.profile_name = p.name
            LEFT JOIN students s ON er.profile_name = s.profile_name
                                AND er.reg_no = s.reg_no
                                AND er.sess_id = s.sess_id
            WHERE {" OR ".join(clauses)}
        """
        fetched = conn.execute(sql, tuple(params)).fetchall()

    records = []
    for reg_no, sname, col_code, status, gpa, cgpa, sid, pname, raw_json in fetched:
        col_norm = (col_code or "FEC").strip().upper()
        try:
            subjects = json.loads(raw_json).get("Subjects", []) if raw_json else []
        except (ValueError, TypeError, AttributeError):
            subjects = []
        records.append({
            "Registration No": reg_no,
            "Name": sname or "Unknown",
            "College": resolve_college_full_name(col_norm),
            "_college": col_norm,
            "Overall Result": status or "-",
            "GPA": gpa if gpa is not None else "-",
            "CGPA": cgpa if cgpa is not None else "-",
            "Subjects": subjects,
            "_sess_id": sid or "AUTO",
            "profile_name": pname,
        })
    return records, resolved_exam_name


# ---------------------------------------------------------------------------
# Cache Helpers
# ---------------------------------------------------------------------------

def get_profile_known_exams(profile_name: str) -> dict:
    """Returns dict of {exam_id: exam_name} stored in DB for this profile."""
    res = {}
    with get_connection() as conn:
        try:
            rows = conn.execute(
                "SELECT DISTINCT exam_id, exam_name FROM exam_results WHERE profile_name = ?",
                (str(profile_name),)
            ).fetchall()
            for r in rows:
                if r[0]:
                    res[str(r[0])] = r[1] or ""
        except (sqlite3.Error, Exception):
            pass
    return res

def has_exam_results_for_profile(profile_name: str, exam_id: str) -> bool:
    """Fast check if DB already has saved exam results for this profile & exam_id."""
    if not profile_name or not exam_id:
        return False
    with get_connection() as conn:
        try:
            row = conn.execute(
                "SELECT 1 FROM exam_results WHERE profile_name=? AND exam_id=? LIMIT 1",
                (str(profile_name), str(exam_id))
            ).fetchone()
            return row is not None
        except (sqlite3.Error, Exception):
            return False

def get_meta_cache(key: str, ttl_seconds: int = 86400) -> dict | None:
    """Returns cached JSON value if within TTL, else None."""
    with get_connection() as conn:
        try:
            row = conn.execute(
                "SELECT value, cached_at FROM meta_cache WHERE key=?", (key,)
            ).fetchone()
            if row and (time.time() - row[1]) < ttl_seconds:
                return json.loads(row[0])
        except (sqlite3.Error, Exception):
            pass # Table might not be created yet during first boot or DB error
    return None

def set_meta_cache(key: str, value: dict):
    """Stores a JSON-serializable value in the persistent cache."""
    with get_connection() as conn:
        try:
            conn.execute(
                "INSERT OR REPLACE INTO meta_cache (key, value, cached_at) VALUES (?, ?, ?)",
                (key, json.dumps(value), time.time())
            )
            conn.commit()
        except (sqlite3.Error, Exception):
            pass # Table might not be created yet or DB error

def migrate_schema_v5():
    """Adds provisional batch support columns to profiles table."""
    with get_connection() as conn:
        cols = [r[1] for r in conn.execute("PRAGMA table_info(profiles)").fetchall()]
        if 'is_provisional' not in cols:
            conn.execute("ALTER TABLE profiles ADD COLUMN is_provisional INTEGER DEFAULT 0")
        if 'batch_source' not in cols:
            conn.execute("ALTER TABLE profiles ADD COLUMN batch_source TEXT DEFAULT 'portal'")
        conn.commit()
    logger.info("Schema v5 migration complete.")

def migrate_schema_v6():
    """Retained as a no-op for schema version continuity after removing research tables."""
    pass

_CURRENT_SCHEMA_VERSION = 8
_bootstrapped = False

def migrate_schema_v7():
    """Adds is_archived column to students for provisional → main promotion tracking.
    Archived students (absent on first exam) stay in the DB so the workflow can
    detect them in future exams as late joiners or readds."""
    with get_connection() as conn:
        cols = [r[1] for r in conn.execute("PRAGMA table_info(students)").fetchall()]
        if 'is_archived' not in cols:
            conn.execute("ALTER TABLE students ADD COLUMN is_archived INTEGER DEFAULT 0")
        conn.commit()
    logger.info("Schema v7 migration complete.")


def migrate_schema_v8():
    """Adds college column to profiles table (default 'FEC') for multi-campus isolation."""
    with get_connection() as conn:
        cols = [r[1] for r in conn.execute("PRAGMA table_info(profiles)").fetchall()]
        if 'college' not in cols:
            conn.execute("ALTER TABLE profiles ADD COLUMN college TEXT NOT NULL DEFAULT 'FEC'")
        conn.commit()
    logger.info("Schema v8 migration complete.")


def update_student_name(profile_name: str, reg_no: int, name: str, sess_id: str):
    """Updates the name of an existing student (e.g. 'Unknown' → real name from portal)."""
    with get_connection() as conn:
        conn.execute(
            "UPDATE students SET name=? WHERE profile_name=? AND reg_no=? AND sess_id=?",
            (name, profile_name, int(reg_no), str(sess_id or 'AUTO'))
        )
        conn.commit()


def archive_absent_students(profile_name: str, found_regs: set) -> set:
    """Marks students in profile who are NOT in found_regs as is_archived=1.
    Returns the set of archived reg_nos."""
    with get_connection() as conn:
        all_regs = {
            int(r[0]) for r in
            conn.execute("SELECT reg_no FROM students WHERE profile_name=? AND is_archived=0", (profile_name,)).fetchall()
        }
        absent = all_regs - {int(r) for r in found_regs}
        if absent:
            conn.execute(
                f"UPDATE students SET is_archived=1 WHERE profile_name=? AND reg_no IN ({','.join('?'*len(absent))})",
                (profile_name, *absent)
            )
            conn.commit()
        return absent


def _bootstrap():
    global _bootstrapped
    if _bootstrapped:
        return
    init_db()

    # Read the stored schema version first — if we're already up-to-date, skip
    # all migration functions entirely (saves 7 PRAGMA round-trips on every wakeup).
    current_v = 0
    try:
        with get_connection() as conn:
            row = conn.execute(
                "SELECT value FROM meta_cache WHERE key='schema_version'"
            ).fetchone()
            if row:
                current_v = int(json.loads(row[0]))
    except Exception:
        pass

    if current_v >= _CURRENT_SCHEMA_VERSION:
        # DB is fully migrated — nothing to do.
        _bootstrapped = True
        return

    if current_v < 2: migrate_schema_v2()
    if current_v < 3: migrate_schema_v3()
    if current_v < 4: migrate_schema_v4()
    if current_v < 5: migrate_schema_v5()
    if current_v < 6: migrate_schema_v6()
    if current_v < 7: migrate_schema_v7()
    if current_v < 8: migrate_schema_v8()

    set_meta_cache("schema_version", _CURRENT_SCHEMA_VERSION)
    _bootstrapped = True

_bootstrap()



# ---------------------------------------------------------------------------
# Unified All-Campus Analytics Helpers
# ---------------------------------------------------------------------------

def make_unified_student_key(college: str, sess_id: str, reg_no) -> str:
    """Collision-proof composite key for cross-campus/readd student rows."""
    return f"{str(college or 'FEC').strip().upper()}:{str(sess_id or 'AUTO').strip()}:{reg_no}"


def resolve_dept_multi_state(
    raw_selection: list[str] | None,
    prev_all: bool,
    prev_dept: str,
    selected_campus: str = "FEC",
) -> tuple[bool, str]:
    """
    Pure state machine for analytics Department multi-select segmented_control.
    `All` acts as an independent toggle; CSE/EEE/Civil behave as a radio group.
    When `All` is ON or campus is non-FEC, EEE/Civil are clamped to CSE.
    """
    opts = ("CSE", "EEE", "Civil")
    sel = [str(x) for x in (raw_selection or [])]
    all_on = "All" in sel
    depts_now = [x for x in sel if x in opts]
    is_non_fec = str(selected_campus).strip().upper() not in ("FEC", "ALL", "ALL CAMPUSES")

    if all_on or is_non_fec:
        return all_on, "CSE"

    if not depts_now:
        chosen = prev_dept if prev_dept in opts else "CSE"
    elif len(depts_now) == 1:
        chosen = depts_now[0]
    else:
        # Newly clicked dept wins over previously active dept
        new_ones = [d for d in depts_now if d != prev_dept]
        chosen = new_ones[-1] if new_ones else depts_now[-1]
    return False, chosen


def group_profiles_by_batch(profiles: dict, dept: str = "CSE") -> dict[int, list[str]]:
    """Group all campus profiles for a department by extracted batch number."""
    groups: dict[int, list[str]] = defaultdict(list)
    target = str(dept).strip().upper()
    for pname in sort_profile_names(profiles.keys()):
        if get_dept_from_profile(pname).upper() != target:
            continue
        b_num = _extract_batch_number(pname)
        if b_num is not None:
            groups[b_num].append(pname)
    return dict(groups)


def merge_unified_exams(exams_by_profile: dict[str, list[dict]]) -> list[dict]:
    """Aggregate exams across multiple campus profiles keyed by exam_id (DESC)."""
    merged: dict[str, dict] = {}
    for exams in exams_by_profile.values():
        for ex in exams:
            eid = str(ex.get("exam_id", ""))
            if not eid:
                continue
            scount = int(ex.get("student_count") or 0)
            ts = ex.get("scanned_at") or 0
            ename = ex.get("exam_name") or ""
            if eid not in merged:
                merged[eid] = {
                    "exam_id": eid,
                    "exam_name": ename,
                    "scanned_at": ts,
                    "student_count": scount,
                }
            else:
                merged[eid]["student_count"] += scount
                if ts > (merged[eid]["scanned_at"] or 0):
                    merged[eid]["scanned_at"] = ts
                if not merged[eid]["exam_name"] and ename:
                    merged[eid]["exam_name"] = ename

    def _sort_key(e):
        try:
            return int(e["exam_id"])
        except (ValueError, TypeError):
            return 0

    return sorted(merged.values(), key=_sort_key, reverse=True)


def filter_unified_cohort_subjects(rows: list[dict], key_col: str = "student_key") -> list[dict]:
    """Apply the 15% cohort retake filter AFTER merging campuses so small campuses aren't dropped."""
    if not rows:
        return rows
    total_stus = len({r.get(key_col) for r in rows})
    if total_stus < 5:
        return rows
    sub_counts: dict[str, set] = defaultdict(set)
    for r in rows:
        sub_counts[r["subject_code"]].add(r.get(key_col))
    min_th = max(2, int(total_stus * 0.15))
    cohort_subs = {code for code, stus in sub_counts.items() if len(stus) >= min_th}
    return [r for r in rows if r["subject_code"] in cohort_subs]


def get_performance_archetypes(df_pivot, df_main, promo_target=None, is_even_sem=False, is_first_sem=False, promo_yr=None, id_col="reg_no"):
    """
    Identifies academic personas based on State (current), Pattern (variance), and Trend (trajectory).
    Categorizes students using astronomical/space-inspired terminology:
    - Vanguards (Consistent top performers)
    - Rising Stars (Ascending to the top tier)
    - Fading Stars (Toppers falling from grace)
    - Stable Orbits (Consistent average performers)
    - Drifting Orbits (At risk of failing promotion)
    - Grounded Orbits (Failed promotion)
    """
    import pandas as pd
    import numpy as np
    
    if df_pivot.empty or df_main.empty: 
        return None
    
    data = df_pivot.copy()
    if len(data) < 4: 
        return None

    features = pd.DataFrame(index=data.index)
    features['std_gp'] = data.std(axis=1).fillna(0)
    
    merge_cols = [id_col, 'gpa', 'cgpa'] if id_col in df_main.columns else ['reg_no', 'gpa', 'cgpa']
    features = features.merge(df_main[merge_cols], left_index=True, right_on=id_col, how='left')
    features.set_index(id_col, inplace=True)
    features['momentum'] = features['gpa'] - features['cgpa'] if not is_first_sem else 0.0
    
    # Calculate cohort stats for dynamic topper threshold
    mean_cgpa = features['cgpa'].mean()
    std_cgpa = features['cgpa'].std()
    std_cgpa = std_cgpa if (pd.notna(std_cgpa) and std_cgpa > 0.05) else 0.35
    topper_threshold = max(3.00, mean_cgpa + 0.75 * std_cgpa)
    
    def get_compound_status(row):
        base = "Stable Orbits"
        detail = "Stable Orbits"
        target_gpa = 0.0
        
        if promo_target is not None and promo_yr is not None:
            sem_index = (promo_yr * 2) - 1
            target_gpa = (promo_target * (sem_index + 1.1) - row['cgpa'] * sem_index) / 1.1
            target_gpa = max(0.0, round(target_gpa, 2))
            
        # 1. Check promotion risk/failure categories (untouched math, updated names)
        is_risk = False
        if promo_target is not None and promo_yr != 4:
            if row['cgpa'] < promo_target:
                if is_even_sem:
                    base = "Grounded Orbits"
                else:
                    if promo_yr is not None:
                        sem_index = (promo_yr * 2) - 1
                        max_possible_cgpa = ((row['cgpa'] * sem_index) + (4.00 * 1.1)) / (sem_index + 1.1)
                        if max_possible_cgpa < promo_target:
                            base = "Grounded Orbits"
                        else:
                            base = "Drifting Orbits"
                    else:
                        base = "Drifting Orbits"
                detail = base
                is_risk = True
            elif row['cgpa'] <= (promo_target + 0.15):
                base = "Drifting Orbits"
                detail = base
                is_risk = True
                    
        # 2. Non-risk categories (Vanguards, Rising Stars, Fading Stars, Stable Orbits)
        if not is_risk:
            # Historical Topper status
            is_historical_topper = row['cgpa'] >= topper_threshold
            
            if is_historical_topper:
                if row['momentum'] <= -0.25:
                    base = "Fading Stars"
                else:
                    base = "Vanguards"
            else:
                # Rising Star status: historically below topper, but scored in topper tier this semester with high momentum
                if row['gpa'] >= topper_threshold and row['momentum'] >= 0.25:
                    base = "Rising Stars"
                else:
                    base = "Stable Orbits"
            detail = base
                
        trend = ""
        if not is_first_sem and row['cgpa'] > 0:
            variance_ratio = (row['gpa'] - row['cgpa']) / row['cgpa']
            if variance_ratio >= 0.05:
                trend = " ↑ (Improving)"
            elif variance_ratio <= -0.05:
                trend = " ↓ (Declining)"
                
        return pd.Series([f"{base}{trend}", detail, target_gpa])

    features[['Archetype', 'Detailed_Status', 'Target_GPA']] = features.apply(get_compound_status, axis=1)
    return features[['Archetype', 'Detailed_Status', 'std_gp', 'Target_GPA']]


def get_strategic_insights(df_main, df_sub, df_pivot, archetypes, is_first_sem=False, id_col="reg_no"):
    """
    Generates high-level leadership insights for the Department Head.
    """
    import pandas as pd
    
    insights = {}
    
    valid_main = df_main[df_main['gpa'] > 0].copy()
    if not valid_main.empty:
        if is_first_sem:
            insights['mean_gpa'] = valid_main['gpa'].mean().round(2)
        else:
            if 'has_prior' in valid_main.columns:
                valid_mom = valid_main[valid_main['has_prior'] == True]
                if not valid_mom.empty:
                    insights['batch_momentum'] = valid_mom['momentum'].mean().round(2)
                else:
                    insights['batch_momentum'] = 0.0
            else:
                # Fallback if has_prior is missing (e.g. in tests)
                insights['batch_momentum'] = 0.0
            
        insights['honours_count'] = len(valid_main[valid_main['cgpa'] >= 3.5 if not is_first_sem else valid_main['gpa'] >= 3.5])
        insights['honours_pct'] = (insights['honours_count'] / len(valid_main)) * 100
        
    if archetypes is not None:
        risk_mask = archetypes['Detailed_Status'].isin(["Drifting Orbits", "Grounded Orbits"])
        insights['risk_count'] = risk_mask.sum()
        insights['improving_count'] = archetypes['Archetype'].str.contains("Improving", case=False).sum()
        
        # Detailed alert count mapping
        insights['promo_risk_count'] = archetypes['Detailed_Status'].str.contains("Drifting Orbits", case=False).sum()
        insights['critical_count'] = ((archetypes['Detailed_Status'] == "Drifting Orbits") & (archetypes['Target_GPA'] > 3.75)).sum()
        insights['math_fail_count'] = ((archetypes['Detailed_Status'] == "Grounded Orbits") & (archetypes['Target_GPA'] > 4.00)).sum()
        insights['failed_count'] = ((archetypes['Detailed_Status'] == "Grounded Orbits") & (archetypes['Target_GPA'] <= 4.00)).sum()
        
        info_cols = [id_col, 'name', 'sess_id'] if id_col == 'reg_no' else [id_col, 'reg_no', 'name', 'sess_id']
        arc_with_info = archetypes.merge(df_main[info_cols], left_index=True, right_on=id_col, how='left').set_index(id_col)
        def _student_list(mask_series):
            keys = archetypes[mask_series].index.tolist()
            cols = ['name', 'Target_GPA', 'sess_id'] if id_col == 'reg_no' else ['reg_no', 'name', 'Target_GPA', 'sess_id']
            rows = arc_with_info.loc[arc_with_info.index.isin(keys), cols].reset_index()
            if id_col == 'reg_no':
                return [(r[id_col], r['name'], r['Target_GPA'], r['sess_id']) for _, r in rows.iterrows()]
            return [(r['reg_no'], r['name'], r['Target_GPA'], r['sess_id']) for _, r in rows.iterrows()]
            
        insights['readd_students'] = _student_list((archetypes['Detailed_Status'] == "Grounded Orbits") & (archetypes['Target_GPA'] > 4.00))
        insights['failed_students'] = _student_list((archetypes['Detailed_Status'] == "Grounded Orbits") & (archetypes['Target_GPA'] <= 4.00))
        insights['critical_students'] = _student_list((archetypes['Detailed_Status'] == "Drifting Orbits") & (archetypes['Target_GPA'] > 3.75))
        insights['risk_students'] = _student_list((archetypes['Detailed_Status'] == "Drifting Orbits") & (archetypes['Target_GPA'] <= 3.75))
        
    if not df_sub.empty:
        sub_stats = df_sub[df_sub['gp'] >= 0].groupby(['subject_code','subject_name'])['gp'].mean().reset_index()
        if not sub_stats.empty:
            bottleneck = sub_stats.iloc[sub_stats['gp'].idxmin()]
            star = sub_stats.iloc[sub_stats['gp'].idxmax()]
            insights['bottleneck'] = f"{bottleneck['subject_code']} ({bottleneck['subject_name']})"
            insights['bottleneck_gp'] = bottleneck['gp'].round(2)
            insights['star'] = f"{star['subject_code']} ({star['subject_name']})"
            insights['star_gp'] = star['gp'].round(2)
            
    if not df_pivot.empty and len(df_pivot.columns) > 1:
        corr_matrix = df_pivot.corr()
        corr_matrix.index.name ='s1'
        corr_matrix.columns.name ='s2'
        corr = corr_matrix.unstack().reset_index()
        corr.columns = ['s1','s2','coeff']
        
        corr = corr[corr['s1'] != corr['s2']]
        if not corr.empty:
            top_corr = corr.sort_values('coeff', ascending=False).iloc[0]
            insights['synergy'] = (top_corr['s1'], top_corr['s2'], top_corr['coeff'].round(2))
            
    return insights


def generate_student_projection_pdf(
    student_name: str,
    reg_no: int,
    profile_name: str,
    deep_res: dict,
    adv_proj: dict,
    overrides: dict,
    adj_cgpa: float,
    adj_credits: float,
    precise_target_gpa: float,
    sem_breakdown: list,
    grad_proj: dict,
    dept: str
) -> bytes:
    from fpdf import FPDF
    import datetime

    class StudentReportPDF(FPDF):
        def header(self):
            # Banner
            self.set_fill_color(26, 54, 93)  # Dark Navy
            self.rect(0, 0, 210, 30, "F")
            self.set_y(8)
            self.set_font("Helvetica", "B", 14)
            self.set_text_color(255, 255, 255)
            self.cell(0, 6, "OFFICIAL ACADEMIC ANALYSIS & PROJECTION REPORT", new_x="LMARGIN", new_y="NEXT", align="C")
            self.set_font("Helvetica", "I", 9)
            self.set_text_color(200, 214, 229)
            self.cell(0, 5, f"Generated: {datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S')} | Analytical Forecast System", new_x="LMARGIN", new_y="NEXT", align="C")
            self.ln(12)
            
        def footer(self):
            self.set_y(-15)
            self.set_font("Helvetica", "I", 8)
            self.set_text_color(150, 150, 150)
            self.cell(0, 10, f"Page {self.page_no()}/{{nb}} | Confidential Student Progress Report", align="C")

    pdf = StudentReportPDF(orientation='P', unit='mm', format='A4')
    pdf.alias_nb_pages()
    pdf.add_page()
    pdf.set_margins(15, 15, 15)
    pdf.set_y(35) # Start after header banner

    # Colors
    c_navy = (26, 54, 93)
    c_light_blue = (235, 243, 250)
    c_gray_border = (200, 200, 200)

    # 1. Student Profile Box
    pdf.set_font("Helvetica", "B", 11)
    pdf.set_text_color(*c_navy)
    pdf.cell(0, 6, "STUDENT PROFILE", new_x="LMARGIN", new_y="NEXT")
    pdf.ln(1)
    
    # Render metadata table
    pdf.set_font("Helvetica", "", 10)
    pdf.set_text_color(50, 50, 50)
    
    col_w = 45
    pdf.set_fill_color(*c_light_blue)
    pdf.set_draw_color(*c_gray_border)
    
    # Row 1
    pdf.cell(col_w, 7, " Student Name:", border=1, fill=True)
    pdf.cell(col_w * 3, 7, f" {student_name}", border=1, new_x="LMARGIN", new_y="NEXT")
    
    # Row 2
    pdf.cell(col_w, 7, " Registration No:", border=1, fill=True)
    pdf.cell(col_w, 7, f" {reg_no}", border=1)
    pdf.cell(col_w, 7, " Department:", border=1, fill=True)
    pdf.cell(col_w, 7, f" {dept.upper()}", border=1, new_x="LMARGIN", new_y="NEXT")
    
    # Row 3
    pdf.cell(col_w, 7, " Batch Profile:", border=1, fill=True)
    pdf.cell(col_w, 7, f" {profile_name}", border=1)
    pdf.cell(col_w, 7, " Current Semester:", border=1, fill=True)
    pdf.cell(col_w, 7, f" {deep_res.get('current_semester', 'N/A')}", border=1, new_x="LMARGIN", new_y="NEXT")
    pdf.ln(6)

    # 2. Key Projection Summary Box
    pdf.set_font("Helvetica", "B", 11)
    pdf.set_text_color(*c_navy)
    pdf.cell(0, 6, "ACADEMIC SUMMARY & SIMULATION RESULTS", new_x="LMARGIN", new_y="NEXT")
    pdf.ln(1)

    pdf.set_font("Helvetica", "", 10)
    pdf.set_text_color(50, 50, 50)
    
    # KPI Grid Headers
    kpi_w = 45
    pdf.cell(kpi_w, 6, " Metric", border=1, fill=True)
    pdf.cell(kpi_w, 6, " Baseline (Official)", border=1, fill=True)
    pdf.cell(kpi_w, 6, " Simulated (Adjusted)", border=1, fill=True)
    pdf.cell(kpi_w, 6, " Shift / Target Status", border=1, fill=True, new_x="LMARGIN", new_y="NEXT")

    # CGPA KPI Row
    pdf.cell(kpi_w, 7, " Cumulative CGPA", border=1)
    pdf.cell(kpi_w, 7, f" {deep_res.get('official_cgpa', 0.0):.2f}", border=1)
    pdf.cell(kpi_w, 7, f" {adj_cgpa:.2f}", border=1)
    diff = adj_cgpa - deep_res.get('official_cgpa', 0.0)
    diff_str = f"+{diff:.2f}" if diff >= 0 else f"{diff:.2f}"
    pdf.cell(kpi_w, 7, f" {diff_str}", border=1, new_x="LMARGIN", new_y="NEXT")

    # Completed Credits Row
    pdf.cell(kpi_w, 7, " Completed Credits", border=1)
    pdf.cell(kpi_w, 7, f" {deep_res.get('total_credits', 0.0):.2f} Cr", border=1)
    pdf.cell(kpi_w, 7, f" {adj_credits:.2f} Cr", border=1)
    pdf.cell(kpi_w, 7, f" {adj_credits - deep_res.get('total_credits', 0.0):+.2f} Cr", border=1, new_x="LMARGIN", new_y="NEXT")

    # Pending Retakes Row
    baseline_retakes = len(adv_proj.get('pending_retakes', []))
    simulated_retakes = 0
    for pr in adv_proj.get('pending_retakes', []):
        if overrides.get(pr['code'], 0.0) < 2.0:
            simulated_retakes += 1
    pdf.cell(kpi_w, 7, " Pending Retakes", border=1)
    pdf.cell(kpi_w, 7, f" {baseline_retakes} subject(s)", border=1)
    pdf.cell(kpi_w, 7, f" {simulated_retakes} subject(s)", border=1)
    pdf.cell(kpi_w, 7, " Cleared" if simulated_retakes == 0 else f" {simulated_retakes} Remaining", border=1, new_x="LMARGIN", new_y="NEXT")

    # Next-Semester GPA Row
    pdf.cell(kpi_w, 7, " Next Semester GPA", border=1)
    pdf.cell(kpi_w, 7, " N/A", border=1)
    if precise_target_gpa > 0:
        if precise_target_gpa > 4.0:
            status_text = " Impossible (>4.0)"
        else:
            status_text = f" Required: {precise_target_gpa:.2f}"
    else:
        status_text = " N/A"
    pdf.cell(kpi_w, 7, f" {precise_target_gpa:.2f}" if precise_target_gpa > 0 else " N/A", border=1)
    pdf.cell(kpi_w, 7, f"{status_text}", border=1, new_x="LMARGIN", new_y="NEXT")
    pdf.ln(6)

    # 3. Simulated Subject Overrides
    sim_subjects = []
    # Retakes
    for pr in adv_proj.get('pending_retakes', []):
        override_val = overrides.get(pr['code'])
        if override_val is not None and override_val != pr['current_gp']:
            sim_subjects.append({
                'code': pr['code'],
                'name': pr.get('name', 'N/A'),
                'credit': pr['credit'],
                'type': 'Retake',
                'original': pr['current_gp'],
                'simulated': override_val
            })
    # Improvements
    for ic in adv_proj.get('improvement_candidates', []):
        override_val = overrides.get(ic['code'])
        if override_val is not None and override_val != ic['current_gp']:
            sim_subjects.append({
                'code': ic['code'],
                'name': ic.get('name', 'N/A'),
                'credit': ic['credit'],
                'type': 'Improvement',
                'original': ic['current_gp'],
                'simulated': override_val
            })

    if sim_subjects:
        pdf.set_font("Helvetica", "B", 11)
        pdf.set_text_color(*c_navy)
        pdf.cell(0, 6, "SIMULATED SUBJECT OVERRIDES", new_x="LMARGIN", new_y="NEXT")
        pdf.ln(1)
        
        pdf.set_font("Helvetica", "", 9)
        pdf.set_text_color(50, 50, 50)
        
        w_code = 25
        w_name = 65
        w_credit = 20
        w_type = 28
        w_orig = 26
        w_sim = 26
        
        pdf.cell(w_code, 6, " Code", border=1, fill=True)
        pdf.cell(w_name, 6, " Course Title", border=1, fill=True)
        pdf.cell(w_credit, 6, " Credits", border=1, fill=True)
        pdf.cell(w_type, 6, " Override Type", border=1, fill=True)
        pdf.cell(w_orig, 6, " Original GP", border=1, fill=True)
        pdf.cell(w_sim, 6, " Simulated GP", border=1, fill=True, new_x="LMARGIN", new_y="NEXT")

        for sub in sim_subjects:
            orig_str = "F (0.00)" if sub['original'] < 2.0 else f"{sub['original']:.2f}"
            sim_str = "F (0.00)" if sub['simulated'] < 2.0 else f"{sub['simulated']:.2f}"
            
            pdf.cell(w_code, 6.5, f" {sub['code']}", border=1)
            # Clip title to avoid line wraps
            name_txt = sub['name']
            if len(name_txt) > 30:
                name_txt = name_txt[:27] + "..."
            pdf.cell(w_name, 6.5, f" {name_txt}", border=1)
            pdf.cell(w_credit, 6.5, f" {sub['credit']:.2f}", border=1)
            pdf.cell(w_type, 6.5, f" {sub['type']}", border=1)
            pdf.cell(w_orig, 6.5, f" {orig_str}", border=1)
            pdf.cell(w_sim, 6.5, f" {sim_str}", border=1, new_x="LMARGIN", new_y="NEXT")
        pdf.ln(6)

    # 4. Semester-wise Academic Timeline
    if sem_breakdown:
        pdf.set_font("Helvetica", "B", 11)
        pdf.set_text_color(*c_navy)
        pdf.cell(0, 6, "SEMESTER-WISE ACADEMIC TIMELINE", new_x="LMARGIN", new_y="NEXT")
        pdf.ln(1)
        
        pdf.set_font("Helvetica", "", 9)
        pdf.set_text_color(50, 50, 50)
        
        sw = 30.0
        pdf.cell(sw, 6, " Semester", border=1, fill=True)
        pdf.cell(sw, 6, " Official GPA", border=1, fill=True)
        pdf.cell(sw, 6, " Adjusted GPA", border=1, fill=True)
        pdf.cell(sw, 6, " Official CGPA", border=1, fill=True)
        pdf.cell(sw, 6, " Adjusted CGPA", border=1, fill=True)
        pdf.cell(sw, 6, " Completed Credits", border=1, fill=True, new_x="LMARGIN", new_y="NEXT")

        for sb in sem_breakdown:
            o_gpa = sb.get('official_gpa')
            o_gpa_str = f"{o_gpa:.2f}" if o_gpa is not None else "—"
            
            o_cgpa = sb.get('official_cgpa')
            o_cgpa_str = f"{o_cgpa:.2f}" if o_cgpa is not None else "—"
            
            pdf.cell(sw, 6.5, f" {sb['label']}", border=1)
            pdf.cell(sw, 6.5, f" {o_gpa_str}", border=1)
            
            # Adjusted GPA Cell with colored delta
            curr_x = pdf.get_x()
            curr_y = pdf.get_y()
            pdf.cell(sw, 6.5, "", border=1)
            pdf.set_xy(curr_x + 2, curr_y)
            pdf.set_text_color(50, 50, 50)
            pdf.write(6.5, f"{sb['computed_gpa']:.2f}")
            if o_gpa is not None and o_gpa > 0:
                delta_g = sb['computed_gpa'] - o_gpa
                if abs(delta_g) >= 0.01:
                    if delta_g > 0:
                        pdf.set_text_color(34, 197, 94)  # Green
                    else:
                        pdf.set_text_color(239, 68, 68)  # Red
                    pdf.write(6.5, f" ({delta_g:+.2f})")
            pdf.set_text_color(50, 50, 50)
            pdf.set_xy(curr_x + sw, curr_y)
            
            pdf.cell(sw, 6.5, f" {o_cgpa_str}", border=1)
            
            # Adjusted CGPA Cell with colored delta
            curr_x = pdf.get_x()
            curr_y = pdf.get_y()
            pdf.cell(sw, 6.5, "", border=1)
            pdf.set_xy(curr_x + 2, curr_y)
            pdf.set_text_color(50, 50, 50)
            pdf.write(6.5, f"{sb['computed_cgpa']:.2f}")
            if o_cgpa is not None and o_cgpa > 0:
                delta_cg = sb['computed_cgpa'] - o_cgpa
                if abs(delta_cg) >= 0.01:
                    if delta_cg > 0:
                        pdf.set_text_color(34, 197, 94)  # Green
                    else:
                        pdf.set_text_color(239, 68, 68)  # Red
                    pdf.write(6.5, f" ({delta_cg:+.2f})")
            pdf.set_text_color(50, 50, 50)
            pdf.set_xy(curr_x + sw, curr_y)
            
            pdf.cell(sw, 6.5, f" {sb['credits']:.2f}", border=1, new_x="LMARGIN", new_y="NEXT")
        pdf.ln(6)

    # 5. Graduation Target calculator
    if grad_proj:
        pdf.set_font("Helvetica", "B", 11)
        pdf.set_text_color(*c_navy)
        pdf.cell(0, 6, "GRADUATION TARGET CALCULATOR & ML PROJECTION", new_x="LMARGIN", new_y="NEXT")
        pdf.ln(1)
        
        pdf.set_font("Helvetica", "", 10)
        pdf.set_text_color(50, 50, 50)
        
        gw = 95
        pdf.cell(gw, 6, " Graduation Target Metric", border=1, fill=True)
        pdf.cell(gw, 6, " Projection Value / Status", border=1, fill=True, new_x="LMARGIN", new_y="NEXT")
        
        pdf.cell(gw, 7, " Target Graduation CGPA", border=1)
        pdf.cell(gw, 7, f" {grad_proj.get('target_grad_cgpa', 0.0):.2f}", border=1, new_x="LMARGIN", new_y="NEXT")
        
        pdf.cell(gw, 7, " Required Average GPA per Remaining Sem.", border=1)
        if grad_proj.get('already_met'):
            val_txt = " Already Met"
        elif not grad_proj.get('is_achievable'):
            val_txt = f" Impossible (Requires {grad_proj.get('required_avg_gpa', 0.0):.2f})"
        else:
            val_txt = f" {grad_proj.get('required_avg_gpa', 0.0):.2f}"
        pdf.cell(gw, 7, val_txt, border=1, new_x="LMARGIN", new_y="NEXT")

        # ML Forecast
        import ml_predictor
        pred = ml_predictor.predict_future_gpas(deep_res, dept, overrides=overrides)
        if pred:
            pdf.cell(gw, 7, " ML Forecasted Graduation CGPA", border=1)
            pdf.cell(gw, 7, f" {pred['predicted_grad_cgpa']:.2f}", border=1, new_x="LMARGIN", new_y="NEXT")
            
            trend_label = "Improving" if pred['trend_slope'] > 0.05 else "Declining" if pred['trend_slope'] < -0.05 else "Stable"
            pdf.cell(gw, 7, " Academic Trajectory Trend", border=1)
            pdf.cell(gw, 7, f" {trend_label} (Slope: {pred['trend_slope']:.4f})", border=1, new_x="LMARGIN", new_y="NEXT")

    # Confidentiality notice
    pdf.ln(10)
    pdf.set_font("Helvetica", "I", 8)
    pdf.set_text_color(120, 120, 120)
    pdf.multi_cell(0, 4, "Disclaimer: This report is an analytical projection and simulation tool based on results fetched from the student portal. Official institutional grading transcripts and university guidelines should be consulted for official degree confirmation.", align="C")

    return bytes(pdf.output())
