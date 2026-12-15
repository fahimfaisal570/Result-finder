#!/usr/bin/env python3
"""
Dynamic DUCMC Scraper - Android (Pydroid 3) Edition
---------------------------------------------------
Instructions for Pydroid 3:
1. Copy this entire script.
2. Open Pydroid 3 on your Android phone.
3. Create a new file, paste this code, and save it (e.g., as ducmc.py).
4. Press the "Play" button to run.
5. The HTML report will automatically open in your default browser.
"""

import os
import sys
import time
import re
import collections
import itertools
import random
import queue
import json
try:
    import database as db
except ImportError:
    class _DummyDB:
        def get_meta_cache(self, *args, **kwargs): return None
        def set_meta_cache(self, *args, **kwargs): pass
        def has_exam_results_for_profile(self, *args, **kwargs): return False
        def get_profiles(self, *args, **kwargs):
            p = os.path.join(os.path.dirname(os.path.abspath(__file__)), "saved_profiles.json")
            if os.path.exists(p):
                try:
                    with open(p, "r", encoding="utf-8") as f:
                        return json.load(f)
                except Exception:
                    pass
            return {}
        def __getattr__(self, name): return lambda *args, **kwargs: None
    db = _DummyDB()
try:
    from streamlit.runtime.scriptrunner import get_script_run_ctx, add_report_ctx
except ImportError:
    get_script_run_ctx = add_report_ctx = lambda *args, **kwargs: None

import threading

# --- Scraper Configuration ---
BASE_URL = "https://ducmc.du.ac.bd/"
AJAX_URL = "https://ducmc.du.ac.bd/ajax/get_program_by_exam.php"
PROGRAM_AJAX_URL = "https://ducmc.du.ac.bd/ajax/get_program_by_course.php"
USER_AGENTS = [
    'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36',
    'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/121.0.0.0 Safari/537.36',
    'Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36',
    'Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:123.0) Gecko/20100101 Firefox/123.0',
    'Mozilla/5.0 (iPhone; CPU iPhone OS 17_3 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.2 Mobile/15E148 Safari/604.1'
]

# Shared Caches (for Web Dashboard integration)
SESSIONS_CACHE = {}
PROGRAMS_CACHE = {}

HEADERS = {
    'Accept': 'text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,image/apng,*/*;q=0.8,application/signed-exchange;v=b3;q=0.7',
    'Accept-Language': 'en-US,en;q=0.9',
    'Cache-Control': 'max-age=0',
    'Connection': 'keep-alive',
    'Origin': 'https://ducmc.du.ac.bd',
    'Referer': 'https://ducmc.du.ac.bd/result.php',
    'Sec-Fetch-Dest': 'document',
    'Sec-Fetch-Mode': 'navigate',
    'Sec-Fetch-Site': 'same-origin',
    'Sec-Fetch-User': '?1',
    'X-Requested-With': 'XMLHttpRequest'
}

# Session Globals
SESSION_UA = random.choice(USER_AGENTS)


import requests
from requests.adapters import HTTPAdapter

session = requests.Session()
adapter = HTTPAdapter(pool_connections=20, pool_maxsize=100, max_retries=0)
session.mount("https://", adapter)
session.mount("http://", adapter)

# Thread-local session for high concurrency without socket contention or CookieJar locking
_thread_local = threading.local()

def get_session():
    """Returns a thread-local requests.Session with connection pooling for maximum thread throughput."""
    if not hasattr(_thread_local, 'session'):
        s = requests.Session()
        ad = HTTPAdapter(pool_connections=5, pool_maxsize=20, max_retries=0)
        s.mount("https://", ad)
        s.mount("http://", ad)
        if session.cookies:
            s.cookies.update(session.cookies.get_dict())
        _thread_local.session = s
    return _thread_local.session

import concurrent.futures

def warm_connection_pool(num_connections=6):
    """
    Concurrently warms the requests session connection pool to minimize cold-start SSL/TLS handshake latency.
    Runs (num_connections - 1) HEAD requests and 1 GET request in parallel.
    """
    req_headers = HEADERS.copy()
    req_headers['User-Agent'] = SESSION_UA

    def _warm_single(method):
        try:
            if method == "GET":
                response = session.get(BASE_URL, headers=req_headers, timeout=15)
                return response.status_code
            else:
                response = session.request("HEAD", BASE_URL, headers=req_headers, timeout=15)
                return response.status_code
        except Exception:
            return None

    # Prepare methods: 1 GET (to fetch and establish cookies) and remaining as HEAD
    methods = ["GET"] + ["HEAD"] * max(0, num_connections - 1)
    
    with concurrent.futures.ThreadPoolExecutor(max_workers=num_connections) as executor:
        futures = [executor.submit(_warm_single, m) for m in methods]
        concurrent.futures.wait(futures)

# Compiled regular expressions for robust, zero-dependency HTML parsing
PAT_PUB_DATE_1 = re.compile(r"(?:Publication\s*Date|Date\s*of\s*Publication|Result\s*Publish(?:ed)?(?:\s*Date)?|Published\s*(?:On|Date)?)[^\d]*?(\d{2}[-/\.]\d{2}[-/\.]\d{4}|\d{4}[-/\.]\d{2}[-/\.]\d{2})", re.I | re.S)
PAT_PUB_DATE_2 = re.compile(r"(?:Date|Published)[^\d]*?(\d{2}[-/\.]\d{2}[-/\.]\d{4}|\d{4}[-/\.]\d{2}[-/\.]\d{2})", re.I | re.S)
# Strict: requires "Student's Name" label — never matches "College Name" regardless of html order
PAT_STUDENT_NAME_STRICT = re.compile(r"Student'?s?\s+Name\b.*?<td[^>]*>\s*(.*?)\s*</td>", re.I | re.S)
# Fallback: old pattern (buggy with dotall lookahead but kept for edge-case portals)
PAT_STUDENT_NAME = re.compile(r"(?:Student\'?s?\s*)?\bName\b(?!.*College).*?<td[^>]*>\s*(.*?)\s*</td>", re.I | re.S)
PAT_STUDENT_NAME_FB = re.compile(r"(?:Student\'?s?\s+)?Name\s*[:\-]?\s*<[^>]+>\s*([^<]+)", re.I)
PAT_GPA_CGPA = re.compile(r'(?:C\.?G\.?P\.?A\.?|G\.?P\.?A\.?|S\.?G\.?P\.?A\.?|Y\.?G\.?P\.?A\.?)[^\d]*([\d\.]+)', re.I)
PAT_OVERALL_RESULT = re.compile(r'(?:Overall\s+)?Result[^\w]*<td[^>]*>(.*?)</td>', re.I | re.S)
PAT_STATUS_MATCH = re.compile(r'\b(Promoted|Passed|Failed|Withheld|Not Promoted)\b', re.I)
PAT_TABLE_ROWS = re.compile(r'<tr[^>]*>(.*?)</tr>', re.I | re.S)
PAT_TABLE_CELLS = re.compile(r'<(?:td|th)[^>]*>(.*?)</(?:td|th)>', re.I | re.S)
PAT_TAGS = re.compile(r'<[^>]*>')
PAT_SUBJECT_CODE = re.compile(r'^[A-Z]{2,6}[\-\s]*\d{3,4}[\*]*$', re.I)
PAT_SUBJECT_GP = re.compile(r'^[\d\.]+$')
PAT_SUBJECT_GRADE = re.compile(r'^[A-D][\+\-]?$|^\bF\b$|^\bI\b$|^\bW\b$', re.I)
PAT_COLLEGE = re.compile(r'College\s*(?:Name)?\b.*?<td[^>]*>\s*(.*?)\s*</td>', re.I | re.S)

_KNOWN_ABBR = {
    'faridpur engineering college': 'FEC',
    'mymensingh engineering college': 'MEC',
    'national institute of textile engineering and research': 'NITER',
    'shyamoli engineering college': 'SEC',
    'shyamoli textile engineering college': 'STEC',
    'saic institute of management and technology': 'SIMT',
    'saic institute of management & technology': 'SIMT',
    'dhaka university of engineering & technology': 'DUET',
    'rajshahi university of engineering & technology': 'RUET',
    'khulna university of engineering & technology': 'KUET',
    'chittagong university of engineering & technology': 'CUET',
}
_ABBR_STOP = {'of', 'the', 'and', 'in', 'for', 'a', 'an', 'at', 'by', '&'}

def college_to_initials(name):
    """Return short abbreviation for an institution name (e.g. 'FEC', 'NITER')."""
    if not name:
        return '?'
    lower = name.strip().lower()
    if lower in _KNOWN_ABBR:
        return _KNOWN_ABBR[lower]
    words = re.sub(r'[^a-z\s]', ' ', lower).split()
    abbr = ''.join(w[0].upper() for w in words if w not in _ABBR_STOP)
    return abbr or '?'

def infer_batch_number(sess_label):
    """Infer DU batch number (e.g. '22-23' -> 10, '24-25' -> 12) from a session label."""
    s = str(sess_label or "").strip()
    m4 = re.search(r"(20\d{2})", s)
    if m4:
        batch = int(m4.group(1)) - 2012
        return batch if batch > 0 else None
    m2 = re.match(r"^(\d{2})\s*[-/]", s)
    if m2:
        batch = 2000 + int(m2.group(1)) - 2012
        return batch if batch > 0 else None
    return None

def default_campus_profile_name(campus_abbr, dept, batch_num):
    """Build canonical profile name ('cse 10' for FEC, 'mec cse 10' for other campuses)."""
    abbr = str(campus_abbr or "FEC").strip().upper()
    d = str(dept or "cse").strip().lower()
    b = f"{int(batch_num):02d}"
    return f"{d} {b}" if abbr == "FEC" else f"{abbr.lower()} {d} {b}"

def partition_results_by_campus(results):
    """Group portal result dicts by campus initials via college_to_initials()."""
    grouped = {}
    for r in (results or []):
        abbr = college_to_initials(r.get("College", ""))
        if abbr == "?":
            abbr = "UNKNOWN"
        grouped.setdefault(abbr, []).append(r)
    return grouped

def filter_readd_candidates(results, main_sess_id=None, reference_results=None):
    """Partition results into (main_results, valid_readds, skipped_guests) using subject-load fingerprinting."""
    if reference_results is None:
        if main_sess_id is not None:
            main_results = [r for r in results if str(r.get('_sess_id', main_sess_id)) == str(main_sess_id)]
            senior_candidates = [r for r in results if str(r.get('_sess_id', main_sess_id)) != str(main_sess_id)]
        else:
            main_results = list(results)
            senior_candidates = []
        ref_pool = main_results
    else:
        main_results = []
        senior_candidates = list(results)
        ref_pool = reference_results

    subject_freq = {}
    valid_student_count = 0
    for r in ref_pool:
        subjects = r.get('Subjects', [])
        if len(subjects) >= 4:
            valid_student_count += 1
            for s in subjects:
                code = s.get('code', '').strip()
                if code:
                    subject_freq[code] = subject_freq.get(code, 0) + 1

    if valid_student_count > 0:
        min_freq = max(1, valid_student_count * 0.3)
        reference_codes = {code for code, count in subject_freq.items() if count >= min_freq}
    else:
        reference_codes = set()

    valid_readds = []
    skipped_guests = []
    for r in senior_candidates:
        subjects = r.get('Subjects', [])
        if reference_codes:
            if len(subjects) < 4:
                skipped_guests.append(r)
                continue
            candidate_codes = {s.get('code', '').strip() for s in subjects if s.get('code', '').strip()}
            overlap = candidate_codes & reference_codes
            overlap_ratio = len(overlap) / len(reference_codes)
            subject_load_ratio = len(candidate_codes) / len(reference_codes)
            if overlap_ratio >= 0.5 and subject_load_ratio >= 0.7:
                valid_readds.append(r)
            else:
                skipped_guests.append(r)
        else:
            has_valid = (r.get('GPA') not in ('-', None, '')) or (r.get('Overall Result') not in ('-', 'Unknown', None, ''))
            if has_valid:
                valid_readds.append(r)
            else:
                skipped_guests.append(r)

    return main_results, valid_readds, skipped_guests

_stealth_lock = None

def get_stealth_lock():
    global _stealth_lock
    if _stealth_lock is None:
        _stealth_lock = threading.Lock()
    return _stealth_lock


class BatchManager:
    @property
    def profiles(self):
        """Returns dict keyed by profile name, fetched from SQLite."""
        return db.get_profiles()
        
    def save_new_batch(self, name, regs_data, sess_id=None, pro_id=None, latest_exam_id=None):
        # Prepare a dummy results list for save_profile_and_results
        results_list = []
        for item in regs_data:
            if isinstance(item, (list, tuple)):
                results_list.append({
                    "Registration No": int(item[0]),
                    "_sess_id": str(item[1]),
                    "Name": item[2] if len(item) > 2 else "Unknown"
                })
            else:
                results_list.append({
                    "Registration No": int(item),
                    "_sess_id": str(sess_id or "AUTO"),
                    "Name": "Unknown"
                })
        db.save_profile_and_results(name, pro_id or "0", sess_id or "AUTO", results_list, latest_exam_id or "0", "Initial Scan")
    def update_batch_info(self, name, sess_id=None, pro_id=None, latest_exam_id=None):
        db.update_profile_metadata(name, pro_id=pro_id, sess_id=sess_id)
            
    def add_to_batch(self, name, regs_data):
        for item in regs_data:
            if isinstance(item, (list, tuple)):
                db.upsert_student(name, int(item[0]), str(item[2] if len(item) > 2 else "Unknown"), str(item[1]))
            else:
                db.upsert_student(name, int(item), "Unknown", "AUTO")
            
    def remove_from_batch(self, name, rs_rem):
        for r in rs_rem:
            reg = int(r)
            # Query all session variants for this reg_no
            with db.get_connection() as conn:
                variants = conn.execute(
                    "SELECT sess_id, name FROM students WHERE profile_name=? AND reg_no=?",
                    (name, reg)
                ).fetchall()
            if not variants:
                print(f"  Student {reg} not found in '{name}'.")
                continue
            if len(variants) == 1:
                db.remove_student_from_profile(name, reg, variants[0][0])
            else:
                print(f"\n  Multiple entries found for reg {reg}:")
                for i, (sid, sname) in enumerate(variants, 1):
                    print(f"    [{i}] {sname} (session: {sid})")
                print("    [A] Remove ALL")
                choice = input(f"  Which one to remove? (1-{len(variants)} or A): ").strip()
                if choice.upper() == 'A':
                    for sid, _ in variants:
                        db.remove_student_from_profile(name, reg, sid)
                else:
                    try:
                        idx = int(choice) - 1
                        if 0 <= idx < len(variants):
                            db.remove_student_from_profile(name, reg, variants[idx][0])
                        else:
                            print("  Invalid choice. Skipped.")
                    except ValueError:
                        print("  Invalid choice. Skipped.")
            
    def delete_batch(self, name):
        db.delete_profile(name)

batch_manager = BatchManager()

_cooldown_lock = threading.Lock()
_cooldown_until = 0.0
LAST_SCAN_FAILED_TASKS = []
_ENGINE_VER = 2

def _bump_cooldown(seconds=0.5):
    global _cooldown_until
    with _cooldown_lock:
        _cooldown_until = max(_cooldown_until, time.time() + seconds)

def make_request(url, data=None, headers=None, retries=4, timeout=15):
    """Makes HTTP requests with full session awareness using thread-local requests.Session."""
    req_headers = HEADERS.copy()
    req_headers['User-Agent'] = SESSION_UA
    
    if headers: 
        req_headers.update(headers)
        
    sess = get_session()
    for attempt in range(retries):
        wait_s = _cooldown_until - time.time()
        if wait_s > 0:
            time.sleep(min(wait_s, 1.0))
        try:
            if data:
                response = sess.post(url, data=data, headers=req_headers, timeout=timeout)
            else:
                response = sess.get(url, headers=req_headers, timeout=timeout)
                
            if response.status_code in (200, 301, 302):
                if not session.cookies and sess.cookies:
                    session.cookies.update(sess.cookies.get_dict())
                return response.content.decode('utf-8', 'ignore')
            if response.status_code in (429, 503):
                _bump_cooldown(0.5)
        except Exception:
            pass
            
        if attempt < retries - 1:
            sleep_time = (2 ** attempt) + random.uniform(0.1, 0.5)
            time.sleep(sleep_time)
            
    return None


def get_relevant_exams(sess_id, sessions, all_exams):
    """
    Consolidated cohort exam year filtering logic.
    Given a session ID, matches the start year and filters exams
    to only probe exams from the student's cohort year onward (with a 1-year buffer).
    """
    import re
    start_search_year = 0
    if sess_id and sess_id != "AUTO":
        sess_name = sessions.get(sess_id, "")
        # Try 4-digit year first (e.g. "2021"), then 2-digit (e.g. "21-22" -> 2021)
        y_match = re.search(r"20(\d{2})", sess_name)
        if y_match:
            start_search_year = int("20" + y_match.group(1))
        else:
            y2_match = re.match(r"(\d{2})-\d{2}", sess_name)
            if y2_match:
                start_search_year = 2000 + int(y2_match.group(1))

    EXAM_YEAR_PATTERN = re.compile(r'\b(20\d{2})\b')
    filtered_exam_ids = []
    for eid, ename in all_exams.items():
        if start_search_year:
            matches = EXAM_YEAR_PATTERN.findall(ename)
            ey = int(matches[-1]) if matches else 0
            if ey and ey < (start_search_year - 1):
                continue
        filtered_exam_ids.append(eid)
    return filtered_exam_ids

def format_session(sess_id):
    """Transforms session notation into the standard '21-22' format."""
    # Handle already formatted strings or session names
    if "-" in str(sess_id) and len(str(sess_id)) <= 5: return sess_id
    
    # Try to extract a 4-digit year (e.g. 2021)
    s_str = str(sess_id)
    year_match = re.search(r"(20\d{2})", s_str)
    if year_match:
        y = int(year_match.group(1))
        return "{}-{}".format(y-2000, y-1999)
    
    # Handle 2-digit numeric input
    if s_str.isdigit() and len(s_str) == 2:
        y = int(s_str)
        return "{}-{}".format(y, y+1)
        
    return sess_id

def extract_options_from_html(html):
    pattern = r'<option[^>]+value\s*=\s*["\']?([^"\'>\s]*)["\']?[^>]*>(.*?)</option>'
    matches = re.findall(pattern, html, re.DOTALL | re.IGNORECASE)
    results = []
    for val, text in matches:
        clean_text = re.sub(r'<[^>]*>', '', text).strip()
        if val: results.append((val, clean_text))
    return results

def fetch_programs_and_sessions():
    """Fetches sessions and programs, ensuring a valid session cookie exists."""
    cached = db.get_meta_cache("portal_meta", ttl_seconds=86400)
    if cached and cached.get("programs") and cached.get("sessions"):
        PROGRAMS_CACHE.update(cached["programs"])
        SESSIONS_CACHE.update(cached["sessions"])
        return collections.OrderedDict(cached["programs"]), collections.OrderedDict(cached["sessions"])

    # Ensure a session handshake (visit BASE_URL) if cookies are missing when reaching out to portal.
    if not session.cookies:
        make_request(BASE_URL)

    html = make_request("https://ducmc.du.ac.bd/result.php")
    if not html: 
        print("[!] Failed to connect to {} - Check your internet.".format("result.php"))
        return collections.OrderedDict(), collections.OrderedDict()
    
    programs = collections.OrderedDict()
    sessions = collections.OrderedDict()
    
    select_blocks = re.findall(r'<select.*?</select>', html, re.DOTALL | re.IGNORECASE)
    for block in select_blocks:
        options = extract_options_from_html(block)
        if not options: continue
        
        block_lower = block.lower()
        first_opt_text = options[0][1].lower() if options else ""
        
        if 'id="sess_id"' in block_lower or 'session' in first_opt_text or 'session_id' in block_lower:
            for val, text in options: sessions[val] = text
        elif 'id="pro_id"' in block_lower or 'course name' in first_opt_text or 'course_name' in block_lower:
             for val, text in options: 
                 if val != "0": programs[val] = text
                
    # Apply Sorting, Formatting, and Discipline Filtering
    if programs:
        whitelist = ["computer science", "civil engineering", "electrical and electronic"]
        filtered = {k: v for k, v in programs.items() 
                   if "b.sc." in v.lower() and any(w in v.lower() for w in whitelist)}
        # Sort programs alphabetically by name
        sorted_pgs = sorted(filtered.items(), key=lambda x: x[1])
        programs = collections.OrderedDict(sorted_pgs)
        
    if sessions:
        # Format session names and sort by year descending
        formatted_sess = []
        for sid, sname in sessions.items():
            fname = format_session(sname)
            # Filter: only keep sessions starting from 2016-17 onwards
            # Matches "2016", "2017", or "16", "17" in the formatted string
            year_match = re.search(r"(\d{2,4})", fname)
            if year_match:
                year_val = int(year_match.group(1))
                if year_val >= 2016 or (year_val >= 16 and year_val < 100):
                    formatted_sess.append((sid, fname))
        
        # Sort by the formatted name descending (e.g. 21-22 > 20-21)
        formatted_sess.sort(key=lambda x: x[1], reverse=True)
        sessions = collections.OrderedDict(formatted_sess)
                    
    if not programs: 
        print("[!] Warning: Zero programs identified. Chained menu crawl failed.")
    else:
        db.set_meta_cache("portal_meta", {"programs": dict(programs), "sessions": dict(sessions)})
    
    PROGRAMS_CACHE.update(programs)
    SESSIONS_CACHE.update(sessions)
    return programs, sessions

def fetch_exams(pro_id):
    cache_key = "exams_{}".format(pro_id)
    try:
        cached = db.get_meta_cache(cache_key, ttl_seconds=3600)  # Cache hourly
        if cached:
            return collections.OrderedDict(cached)
    except Exception:
        pass
    url = "{0}?program_id={1}&pedata=99".format(AJAX_URL, pro_id)
    html = make_request(url)
    if not html: return collections.OrderedDict()
    options = extract_options_from_html(html)
    res = collections.OrderedDict(options)
    try:
        db.set_meta_cache(cache_key, dict(res))
    except Exception:
        pass
    return res

def run_batch_scan_engine(tasks, pro_id, exam_id="0", all_sessions=None, progress_callback=None, target_college="all", num_threads=5):
    """
    Unified CLI-Native scanning engine. 
    Tasks can be (reg, sess) or (reg, sess, exam).
    """
    # Ensure session handshake and connection pool are warmed up
    if not session.cookies:
        warm_connection_pool(num_connections=6)
    if not all_sessions:
        fetch_programs_and_sessions()
        
    # Immediate Startup Feedback: Update the UI right now so user knows we are active
    if progress_callback:
        try: progress_callback(0, len(tasks), "Engine firing up... Probing portal.")
        except: pass
    
    results_lock = threading.Lock()
    print_lock = threading.Lock()
    all_results = []
    
    progress_queue = queue.Queue()
    def wrapped_callback(current, total, status_text=None):
        progress_queue.put((current, total, status_text))

    def _run_pass(pass_tasks, pass_workers, stagger=0.005):
        if not pass_tasks:
            return []
        pass_queue = queue.Queue()
        for pt in pass_tasks:
            pass_queue.put(pt)
        pass_done = [0]
        pass_failed = []
        p_args = (pass_queue, pro_id, exam_id, all_results, results_lock, print_lock, len(pass_tasks), pass_done, target_college, all_sessions, wrapped_callback, pass_failed)
        p_threads = []
        for _ in range(min(pass_workers, len(pass_tasks))):
            time.sleep(stagger)
            pt_thread = threading.Thread(target=worker_thread, args=p_args)
            pt_thread.daemon = True; pt_thread.start(); p_threads.append(pt_thread)
        while any(t.is_alive() for t in p_threads) or not progress_queue.empty():
            try:
                p_data = progress_queue.get(timeout=0.1)
                if progress_callback:
                    try: progress_callback(*p_data)
                    except: pass
                progress_queue.task_done()
            except queue.Empty:
                continue
        for t in p_threads: t.join()
        return pass_failed

    LAST_SCAN_FAILED_TASKS.clear()
    remaining_failed = _run_pass(tasks, num_threads, stagger=0.005)
    if remaining_failed:
        # ponytail: single 1s cooldown + 10-worker recovery pass; UI Retry button handles anything still dropped
        time.sleep(1.0)
        if progress_callback:
            try: progress_callback(0, len(remaining_failed), f"Recovery pass: retrying {len(remaining_failed)} dropped candidate(s)...")
            except: pass
        remaining_failed = _run_pass(remaining_failed, 10, stagger=0.02)
    LAST_SCAN_FAILED_TASKS.extend(remaining_failed)
    return all_results

def fetch_student_result(reg_no, pro_id, sess_id, exam_id, target_college="all"):
    data = {'pro_id': str(pro_id), 'sess_id': str(sess_id), 'exam_id': str(exam_id), 'gdata': '99', 'reg_no': str(reg_no)}
    html = make_request(AJAX_URL, data=data)
    if html is None: return "NETWORK_ERROR", False
    
    html = html.replace('&nbsp;', ' ').replace('&amp;', '&').replace('&#039;', "'")
    
    if "Student's Name" not in html:
        if "no record found" in html.lower() or "not found" in html.lower() or "no data found" in html.lower():
            return "NOT_FOUND", False
        if "challenge" in html.lower() or "captcha" in html.lower() or "blocked" in html.lower():
            return "BLOCKED", False
        return "PARSING_ERROR (No Table Found)", False
    
    is_student_found = True
    info = {'Registration No': reg_no, 'Name': 'Unknown', 'Overall Result': '-', 'GPA': '-', 'CGPA': '-', 'Pub Date': '-'}
    
    # Resilient Publication Date Extraction
    pub_match = PAT_PUB_DATE_1.search(html) or PAT_PUB_DATE_2.search(html)
    if pub_match:
        info['Pub Date'] = pub_match.group(1)

    # Resilient Name Matching — strict first (requires 'Student's Name' label, avoids College Name)
    name_match = PAT_STUDENT_NAME_STRICT.search(html) or PAT_STUDENT_NAME.search(html)
    if name_match:
        info['Name'] = PAT_TAGS.sub('', name_match.group(1)).strip()
    else:
        name_fb = PAT_STUDENT_NAME_FB.search(html)
        if name_fb:
            info['Name'] = PAT_TAGS.sub('', name_fb.group(1)).strip()
        else:
            return "PARSING_ERROR (Name Not Found)", False

    # College / Institution extraction (for multi-college INST column & campus filtering)
    college_match = PAT_COLLEGE.search(html)
    if college_match:
        info['College'] = PAT_TAGS.sub('', college_match.group(1)).strip()
    else:
        info['College'] = ''

    if target_college and str(target_college).strip().lower() != "all":
        tc = str(target_college).strip().lower()
        col_val = info['College'].lower()
        col_abbr = college_to_initials(info['College']).lower()
        if tc != col_abbr and tc not in col_val:
            return None, is_student_found

    # Flexible GPA/CGPA Extraction
    gp_m = PAT_GPA_CGPA.findall(html)
    if gp_m:
        if len(gp_m) == 1:
            info['GPA'] = gp_m[0]
        else:
            info['GPA'] = gp_m[0]
            info['CGPA'] = gp_m[1]
    
    # Overall Result
    res_explicit = PAT_OVERALL_RESULT.search(html)
    if res_explicit:
        info['Overall Result'] = PAT_TAGS.sub('', res_explicit.group(1)).strip()
    else:
        status_match = PAT_STATUS_MATCH.search(html)
        if status_match:
            info['Overall Result'] = status_match.group(1).strip()
            
    # Robust Subject Extraction Logic
    subjects = []
    rows = PAT_TABLE_ROWS.findall(html)
    
    for row_content in rows:
        cells = PAT_TABLE_CELLS.findall(row_content)
        cells = [PAT_TAGS.sub('', c).strip() for c in cells]
        
        if len(cells) < 3:
            continue
            
        code = None
        for c in cells:
            if PAT_SUBJECT_CODE.match(c):
                code = c
                break
        
        if not code:
            continue
            
        gp_val = "0.00"
        grade_val = "-"
        
        try:
            code_idx = cells.index(code)
            search_area = cells[code_idx+1:]
        except:
            search_area = cells
            
        for c in reversed(search_area):
            if PAT_SUBJECT_GP.match(c) or c == '-' or c.lower() in ['f', 'w', 'wh']:
                try:
                    gp_val = str(round(min(float(c), 4.0), 2))
                except (ValueError, TypeError):
                    gp_val = "0.00"
                break
        
        for c in search_area:
            if PAT_SUBJECT_GRADE.match(c):
                grade_val = c
                break
                
        subj_name = "Unknown"
        if len(cells) >= 3:
            try:
                code_idx = cells.index(code)
                candidates = [c for i, c in enumerate(cells) if i != code_idx and len(c) > 3 and not re.match(r'^[\d\.\-]+$', c)]
                if candidates:
                    subj_name = max(candidates, key=len)
            except:
                pass

        subjects.append({
            'code': code.strip().upper().replace(' ', '-'),
            'name': subj_name.strip(),
            'grade': grade_val.strip(),
            'gp': gp_val
        })
    info['Subjects'] = subjects
    
    info['_sess_id'] = sess_id
    return info, is_student_found

def _bd_timestamp():
    import datetime
    return (datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(hours=6)).strftime("%Y-%m-%d %H:%M:%S")


def _report_css(root_id, extra_css="", h2_size="17px", h2_margin="22px 0 8px 0", table_margin="8px"):
    return f"""
    #{root_id} {{
        background-color: transparent !important;
        color: #000000 !important;
        font-family: 'Times New Roman', Times, 'Georgia', serif !important;
        line-height: 1.5 !important;
        margin: 0 !important;
        padding: 10px 0 !important;
    }}
    #{root_id} .report-block {{
        background: #ffffff !important;
        color: #000000 !important;
        padding: 30px 35px !important;
        border-radius: 0px !important;
        margin-bottom: 30px !important;
        border: 1px solid #000000 !important;
        box-shadow: 0 4px 15px rgba(0, 0, 0, 0.25) !important;
        display: block !important;
        box-sizing: border-box !important;
    }}
    #{root_id} .title-section {{
        text-align: center !important;
        margin-bottom: 22px !important;
        border-bottom: 2px solid #000000 !important;
        padding-bottom: 14px !important;
    }}
    #{root_id} h1 {{
        color: #000000 !important;
        font-size: 24px !important;
        font-weight: 800 !important;
        margin: 0 0 4px 0 !important;
        text-transform: uppercase !important;
        letter-spacing: 1.5px !important;
        font-family: 'Times New Roman', serif !important;
    }}
    #{root_id} .title-section h2 {{
        text-align: center !important;
        border-left: none !important;
        padding-left: 0 !important;
        margin: 2px 0 6px 0 !important;
    }}
    #{root_id} h2 {{
        color: #000000 !important;
        font-size: {h2_size} !important;
        font-weight: 700 !important;
        margin: {h2_margin} !important;
        border-left: 5px solid #000000 !important;
        padding-left: 12px !important;
        font-family: 'Times New Roman', serif !important;
    }}
    #{root_id} .summary-text {{
        font-size: 13px !important;
        font-weight: 600 !important;
        color: #333333 !important;
        letter-spacing: 0.5px !important;
    }}
    #{root_id} table {{
        width: 100% !important;
        border-collapse: collapse !important;
        font-size: 13.5px !important;
        margin-bottom: {table_margin} !important;
        background: #ffffff !important;
        border: 1px solid #000000 !important;
    }}
    #{root_id} th {{
        background: #f4f4f4 !important;
        color: #000000 !important;
        font-weight: 700 !important;
        text-align: center !important;
        text-transform: uppercase !important;
        font-size: 12.5px !important;
        letter-spacing: 0.8px !important;
        padding: 8px 10px !important;
        border: 1px solid #000000 !important;
    }}
    #{root_id} td {{
        padding: 8px 10px !important;
        text-align: left !important;
        border: 1px solid #000000 !important;
        color: #000000 !important;
        background: #ffffff !important;
    }}
    #{root_id} tr:nth-child(even) td {{ background: #fafafa !important; }}
    {extra_css}
    """


def _infer_college_title(results, college_title=None):
    """Return explicit college_title or infer a clean <h1> header from result College fields."""
    if college_title:
        return college_title
    colleges = {str(r.get('College', '')).strip() for r in (results or []) if str(r.get('College', '')).strip()}
    if len(colleges) == 1:
        return next(iter(colleges))
    if len(colleges) > 1:
        return "DU Constituent Engineering Colleges"
    return "Faridpur Engineering College"


def generate_html_report(results, report_title, pro_id=None, sess_id=None, college_title=None):
    """Builds a responsive HTML report optimized for Mobile."""
    
    # Sort results by Registration No
    def get_reg_sort_key(res):
        try: return (0, int(res['Registration No']))
        except Exception: return (1, str(res['Registration No']))
    results.sort(key=get_reg_sort_key)
    
    # Ranking logic
    def _has_f(res):
        return any(str(s.get('grade', '')).strip().upper() == 'F'
                   for s in res.get('Subjects', []))

    valid_gpa_results = []
    for res in results:
        try:
            gpa = float(res['GPA'])
            valid_gpa_results.append((gpa, res))
        except (ValueError, TypeError): pass
    valid_gpa_results.sort(key=lambda x: x[0], reverse=True)
    # Scholarship: top-50% cutoff is on ALL participants (including F-grade students);
    # F-grade disqualifies from receiving it; tie rule extends to all at the boundary GPA.
    top_half_count = (len(valid_gpa_results) + 1) // 2
    _sch_boundary_gpa = valid_gpa_results[top_half_count - 1][0] if valid_gpa_results else None

    valid_cgpa_results = []
    for res in results:
        try:
            cgpa = float(res['CGPA'])
            valid_cgpa_results.append((cgpa, res))
        except (ValueError, TypeError): pass
    valid_cgpa_results.sort(key=lambda x: x[0], reverse=True)
    css = "<style>" + _report_css(
        "cli-report-root",
        h2_size="18px",
        h2_margin="18px 0 10px 0",
        table_margin="18px",
        extra_css="""
        #cli-report-root .container { max-width: 920px !important; margin: 0 auto !important; }
        #cli-report-root .table-container { overflow-x: auto !important; margin-top: 12px !important; }
        #cli-report-root td.center { text-align: center !important; }
        #cli-report-root .col-sl { width: 45px !important; text-align: center !important; color: #000000 !important; }
        #cli-report-root .col-reg { width: 95px !important; text-align: center !important; font-weight: 700 !important; font-family: 'Courier New', monospace !important; color: #000000 !important; }
        #cli-report-root .col-res { width: 95px !important; text-align: center !important; color: #000000 !important; }
        #cli-report-root .col-gpa, #cli-report-root .col-cgpa { width: 70px !important; text-align: center !important; font-weight: 700 !important; color: #000000 !important; }
        #cli-report-root .col-inst { width: 55px !important; text-align: center !important; font-weight: 700 !important; font-size: 11.5px !important; color: #444444 !important; }
        #cli-report-root .data-bold { font-weight: 700 !important; color: #000000 !important; }
        #cli-report-root .award-text { font-weight: 700 !important; color: #000000 !important; font-style: italic !important; }
        #cli-report-root .fec-row td { background: #f5f7f0 !important; }
        """,
    ) + "</style>"

    timestamp_str = _bd_timestamp()

    html = ["<div id='cli-report-root'>", css, "<div class='container'>"]
    
    # --- Data Categorization (Main vs Re-adds) ---
    main_list = []
    readd_list = []
    for r in results:
        s_id_final = r.get('_sess_id', sess_id)
        if sess_id and str(s_id_final) != str(sess_id):
            readd_list.append(r)
        else:
            main_list.append(r)

    # Detect if multiple distinct institutions are present across both lists.
    # FEC is the default; only show INST column when non-FEC colleges appear.
    _FEC_LOWER = 'faridpur engineering college'
    def _get_college(res):
        c = res.get('College', '').strip()
        if not c:
            # Fallback: if Name looks like an institution (long, no spaces typical of a person), treat it as college
            n = res.get('Name', '')
            if len(n) > 30 and any(w in n.lower() for w in ('institute', 'college', 'university', 'engineering')):
                return n
        return c

    all_colleges = {_get_college(r).lower() for r in (main_list + readd_list) if _get_college(r)}
    non_fec = {c for c in all_colleges if c and c != _FEC_LOWER}
    show_inst = bool(non_fec)  # Only show INST column when there are non-FEC colleges

    def render_results_table(data_list, title_text, is_readd=False):
        if not data_list: return ""
        sec_html = f"<h2>{title_text} ({len(data_list)})</h2>"
        # Build header
        inst_th = "<th class='col-inst'>Inst</th>" if show_inst else ""
        sec_html += f"<div class='table-container'><table><thead><tr><th class='col-sl'>Sl</th><th class='col-reg'>Reg No</th><th>Name</th>{inst_th}<th class='col-res'>Result</th><th class='col-gpa'>SGPA</th><th class='col-cgpa'>CGPA</th></tr></thead><tbody>"
        
        for sl, res in enumerate(data_list, 1):
            reg_val = str(res['Registration No'])
            s_id_final = res.get('_sess_id', sess_id)
            name_display = res['Name']
            
            # Show session tag for re-adds
            reg_display = reg_val
            if is_readd:
                reg_display = f"{reg_val} <small style='font-size:0.8em;'>[{s_id_final}]</small>"

            # Build INST cell
            inst_td = ""
            if show_inst:
                college_raw = _get_college(res)
                abbr = college_to_initials(college_raw) if college_raw else 'FEC'
                inst_td = f"<td class='col-inst center'>{abbr}</td>"

            sec_html += "<tr><td class='col-sl center'>{0}</td><td class='col-reg data-bold'>{1}</td><td>{2}</td>{3}<td class='col-res center'>{4}</td><td class='col-gpa data-bold'>{5}</td><td class='col-cgpa data-bold'>{6}</td></tr>".format(
                sl, reg_display, name_display, inst_td, res['Overall Result'], res['GPA'], res['CGPA']
            )
        sec_html += "</tbody></table></div>"
        return sec_html

    # Block 1: Results Summary (Categorized)
    header_college = _infer_college_title(results, college_title)
    html.append(f"<div class='report-block'><div class='title-section'><h1>{header_college}</h1>")
    html.append(f"<h2>{report_title}</h2>")
    html.append(f"<span class='summary-text'>Official Batch Report &nbsp;|&nbsp; Generated: {timestamp_str}</span></div>")
    
    # 1. Main Batch Table (Registration Wise SGPA/CGPA)
    html.append(render_results_table(main_list, "Registration-Wise Result (Regular Batch)"))
    
    # 2. Re-adds Table
    html.append(render_results_table(readd_list, "Registration-Wise Result (Re-adds & Seniors)", is_readd=True))
    
    html.append("</div>") # End block 1
    
    # Block 2: Scholarship Eligibility (Ranked by SGPA)
    if valid_gpa_results:
        inst_th = "<th class='col-inst'>Inst</th>" if show_inst else ""
        html.append("<div class='report-block'><h2>Scholarship Eligibility List (Ranked by SGPA)</h2>")
        html.append(f"<div class='table-container'><table><thead><tr><th class='col-sl'>Rank</th><th class='col-reg'>Reg No</th><th>Name</th>{inst_th}<th class='col-gpa'>SGPA</th><th class='col-award'>Status</th></tr></thead><tbody>")
        for sl, item in enumerate(valid_gpa_results, 1):
            res = item[1]
            _is_elig = (not _has_f(res)) and (_sch_boundary_gpa is not None) and (item[0] >= _sch_boundary_gpa)
            scholarship = "<span class='award-text'>Eligible</span>" if _is_elig else ""
            inst_td = f"<td class='col-inst center'>{college_to_initials(_get_college(res)) or 'FEC'}</td>" if show_inst else ""
            is_fec = _get_college(res).lower() in (_FEC_LOWER, '') if show_inst else False
            row_class = " class='fec-row'" if is_fec else ""
            html.append("<tr{0}><td class='col-sl center'>{1}</td><td class='col-reg data-bold center'>{2}</td><td>{3}</td>{4}<td class='col-gpa data-bold'>{5}</td><td class='col-award center'>{6}</td></tr>".format(
                row_class, sl, res['Registration No'], res['Name'], inst_td, res['GPA'], scholarship
            ))
        html.append("</tbody></table></div></div>")
    
    # Block 3: CGPA Ranking List
    if valid_cgpa_results:
        inst_th = "<th class='col-inst'>Inst</th>" if show_inst else ""
        html.append("<div class='report-block'><h2>Overall Batch CGPA Ranking</h2>")
        html.append(f"<div class='table-container'><table><thead><tr><th class='col-sl'>Rank</th><th class='col-reg'>Reg No</th><th>Name</th>{inst_th}<th class='col-cgpa'>CGPA</th></tr></thead><tbody>")
        for sl, item in enumerate(valid_cgpa_results, 1):
            res = item[1]
            inst_td = f"<td class='col-inst center'>{college_to_initials(_get_college(res)) or 'FEC'}</td>" if show_inst else ""
            is_fec = _get_college(res).lower() in (_FEC_LOWER, '') if show_inst else False
            row_class = " class='fec-row'" if is_fec else ""
            html.append("<tr{0}><td class='col-sl center'>{1}</td><td class='col-reg data-bold center'>{2}</td><td>{3}</td>{4}<td class='col-cgpa data-bold'>{5}</td></tr>".format(
                row_class, sl, res['Registration No'], res['Name'], inst_td, res['CGPA']
            ))
        html.append("</tbody></table></div></div>")


    
    html.append("</div></div>")
    return "".join(html)


DEFAULT_HIERARCHY_TIERS = (5, 10, 25, 50, 100)


def compute_campus_hierarchy(results, focus_college="FEC", tiers=DEFAULT_HIERARCHY_TIERS):
    """Compute combined merit ranking, per-campus KPIs, and Top/Bottom tier hierarchy."""
    import statistics as _stats

    raw_focus = str(focus_college or "FEC").strip()
    if raw_focus.upper() in ("FEC", "MEC", "NITER", "SEC", "SIMT", "STEC"):
        focus = raw_focus.upper()
    else:
        focus = college_to_initials(raw_focus)
        if focus == "?":
            focus = "FEC"

    def _row_campus(r):
        raw_c = str(r.get("College") or r.get("_college") or "").strip()
        if not raw_c:
            return "FEC"
        up = raw_c.upper()
        if up in ("FEC", "MEC", "NITER", "SEC", "SIMT", "STEC", "DUET", "RUET", "KUET", "CUET"):
            return up
        abbr = college_to_initials(raw_c)
        return abbr if abbr != "?" else "UNKNOWN"

    dedup = {}
    for r in (results or []):
        abbr = _row_campus(r)
        reg = str(r.get("Registration No", r.get("Reg", ""))).strip()
        sid = str(r.get("_sess_id", "AUTO")).strip()
        key = (abbr, reg, sid)
        if key not in dedup:
            dedup[key] = (abbr, r)

    ranked_raw = []
    unranked = []
    for abbr, r in dedup.values():
        try:
            gpa_val = float(r.get("GPA"))
        except (ValueError, TypeError):
            gpa_val = None
        try:
            cgpa_val = float(r.get("CGPA"))
        except (ValueError, TypeError):
            cgpa_val = 0.0

        status_str = str(r.get("Overall Result") or "-").strip()
        status_low = status_str.lower()
        has_fail = (
            "fail" in status_low
            or "not promoted" in status_low
            or "withheld" in status_low
            or any(str(s.get("grade", "")).strip().upper() == "F" for s in (r.get("Subjects") or []))
        )
        # ponytail: exclude ungraded '0.00 Promoted' portal artifacts from Bottom-100 ranking
        if gpa_val is not None and (gpa_val > 0.0 or has_fail):
            reg_str = str(r.get("Registration No", r.get("Reg", ""))).strip()
            reg_sort = (0, int(reg_str)) if reg_str.isdigit() else (1, reg_str)
            ranked_raw.append({
                "reg_no": reg_str,
                "name": str(r.get("Name") or r.get("Student Name") or "Unknown").strip(),
                "campus": abbr,
                "status": status_str,
                "gpa": round(gpa_val, 2),
                "cgpa": round(cgpa_val, 2),
                "_reg_sort": reg_sort,
            })
        else:
            unranked.append({
                "reg_no": str(r.get("Registration No", r.get("Reg", ""))).strip(),
                "name": str(r.get("Name") or r.get("Student Name") or "Unknown").strip(),
                "campus": abbr,
                "status": status_str,
            })

    ranked_raw.sort(key=lambda x: (-x["gpa"], -x["cgpa"], x["_reg_sort"]))
    for idx, item in enumerate(ranked_raw, 1):
        item["rank"] = idx
        item.pop("_reg_sort", None)

    n_total = len(ranked_raw)
    known_order = ["FEC", "MEC", "NITER", "SEC", "SIMT"]
    present = {x["campus"] for x in ranked_raw}
    campuses = []
    if focus in present:
        campuses.append(focus)
    for c in known_order:
        if c in present and c not in campuses:
            campuses.append(c)
    for c in sorted(present):
        if c not in campuses:
            campuses.append(c)

    campus_totals = {c: sum(1 for x in ranked_raw if x["campus"] == c) for c in campuses}
    valid_tiers = [t for t in tiers if t <= n_total]
    if n_total > 0 and not valid_tiers:
        valid_tiers = [n_total]

    def _build_tiers(seq):
        rows = []
        for k in valid_tiers:
            sl = seq[:k]
            cutoff = sl[-1]["gpa"] if sl else 0.0
            counts = {c: sum(1 for x in sl if x["campus"] == c) for c in campuses}
            f_cnt = counts.get(focus, 0)
            f_tot = campus_totals.get(focus, 0)
            rows.append({
                "k": k,
                "cutoff": cutoff,
                "counts": counts,
                "focus_count": f_cnt,
                "focus_bracket_pct": round(f_cnt / k * 100, 1) if k else 0.0,
                "focus_batch_pct": round(f_cnt / f_tot * 100, 1) if f_tot else 0.0,
            })
        return rows

    top_tiers = _build_tiers(ranked_raw)
    bottom_tiers = _build_tiers(list(reversed(ranked_raw)))

    top_lookup = {t["k"]: t["counts"] for t in top_tiers}
    bot_lookup = {t["k"]: t["counts"] for t in bottom_tiers}

    campus_stats = []
    for c in campuses:
        clist = [x for x in ranked_raw if x["campus"] == c]
        gpas = [x["gpa"] for x in clist]
        cgpas = [x["cgpa"] for x in clist if x["cgpa"] > 0]
        pass_cnt = 0
        for x in clist:
            st_low = x["status"].lower()
            if "not promoted" in st_low or "fail" in st_low or "withheld" in st_low:
                continue
            if "promoted" in st_low or "passed" in st_low or x["gpa"] >= 2.0:
                pass_cnt += 1
        hon_cnt = sum(1 for g in gpas if g >= 3.50)
        b3_cnt = sum(1 for g in gpas if g < 3.00)
        campus_stats.append({
            "campus": c,
            "appeared": len(clist),
            "mean_sgpa": round(_stats.mean(gpas), 2) if gpas else 0.0,
            "median_sgpa": round(_stats.median(gpas), 2) if gpas else 0.0,
            "highest_sgpa": round(max(gpas), 2) if gpas else 0.0,
            "lowest_sgpa": round(min(gpas), 2) if gpas else 0.0,
            "pass_count": pass_cnt,
            "pass_rate": round(pass_cnt / len(clist) * 100, 1) if clist else 0.0,
            "honours_count": hon_cnt,
            "honours_pct": round(hon_cnt / len(clist) * 100, 1) if clist else 0.0,
            "below_3_count": b3_cnt,
            "mean_cgpa": round(_stats.mean(cgpas), 2) if cgpas else 0.0,
            "top_10": top_lookup.get(min(10, valid_tiers[-1]) if valid_tiers else 0, {}).get(c, 0),
            "top_25": top_lookup.get(min(25, valid_tiers[-1]) if valid_tiers else 0, {}).get(c, 0),
            "top_50": top_lookup.get(min(50, valid_tiers[-1]) if valid_tiers else 0, {}).get(c, 0),
            "top_100": top_lookup.get(min(100, valid_tiers[-1]) if valid_tiers else 0, {}).get(c, 0),
            "bottom_100": bot_lookup.get(min(100, valid_tiers[-1]) if valid_tiers else 0, {}).get(c, 0),
        })

    standing_sorted = sorted(
        campus_stats,
        key=lambda s: (-s["mean_sgpa"], -s["pass_rate"], -s["median_sgpa"], s["campus"])
    )
    for pos, st_row in enumerate(standing_sorted, 1):
        st_row["standing_rank"] = pos

    has_overlap = bool(valid_tiers and n_total < 2 * max(valid_tiers))
    return {
        "focus": focus,
        "total_ranked": n_total,
        "campuses": campuses,
        "campus_totals": campus_totals,
        "ranked": ranked_raw,
        "unranked": unranked,
        "campus_stats": standing_sorted,
        "top_tiers": top_tiers,
        "bottom_tiers": bottom_tiers,
        "has_overlap": has_overlap,
    }


def generate_all_campus_comparison_report(results, report_title, focus_college="FEC", tiers=DEFAULT_HIERARCHY_TIERS):
    """Build combined all-campus SGPA merit table followed by campus hierarchy matrices (ASCII/PDF-safe)."""
    import html as _html

    data = compute_campus_hierarchy(results, focus_college=focus_college, tiers=tiers)
    focus = data["focus"]
    campuses = data["campuses"]
    ranked = data["ranked"]
    n_total = data["total_ranked"]
    timestamp_str = _bd_timestamp()

    css = "<style>" + _report_css(
        "cli-campus-cmp-root",
        h2_size="17px",
        h2_margin="16px 0 8px 0",
        table_margin="14px",
        extra_css="""
        #cli-campus-cmp-root .container { max-width: 960px !important; margin: 0 auto !important; }
        #cli-campus-cmp-root td.center { text-align: center !important; }
        #cli-campus-cmp-root .data-bold { font-weight: 700 !important; color: #000000 !important; }
        #cli-campus-cmp-root .fec-row td { background: #e8f5e9 !important; font-weight: 600 !important; }
        #cli-campus-cmp-root .summary-row { font-size: 13px !important; font-weight: 700 !important; margin: 6px 0 12px 0 !important; }
        """,
    ) + "</style>"

    campuses_str = ", ".join(f"{c} ({data['campus_totals'][c]})" for c in campuses) or "None"
    html = [
        "<div id='cli-campus-cmp-root'>", css, "<div class='container'>",
        "<div class='report-block'><div class='title-section'>",
        "<h1>DU Constituent &amp; Affiliated Engineering Colleges</h1>",
        f"<h2>All-Campus Merit Ranking &amp; Hierarchy Comparison</h2>",
        f"<span class='summary-text'>{_html.escape(str(report_title))}</span><br>",
        f"<span class='summary-text'>Focus Campus: {_html.escape(focus)} | Campuses: {_html.escape(campuses_str)} | Ranked: {n_total} | Generated: {timestamp_str}</span>",
        "</div>",
    ]

    if not ranked:
        html.append("<div class='no-participants'>No rankable GPA records found across participating campuses.</div></div></div></div>")
        return "".join(html)

    # 1. Combined All-Campus Merit Ranking (Published Together)
    html.append(f"<h2>Combined All-Campus SGPA Merit List ({n_total})</h2>")
    html.append(
        "<table><thead><tr>"
        "<th>Rank</th><th>Reg No</th><th>Name</th><th>Inst</th><th>Result</th><th>SGPA</th><th>CGPA</th>"
        "</tr></thead><tbody>"
    )
    for row in ranked:
        rc = " class='fec-row'" if row["campus"] == focus else ""
        html.append(
            f"<tr{rc}><td class='center'>{row['rank']}</td>"
            f"<td class='center data-bold'>{_html.escape(row['reg_no'])}</td>"
            f"<td>{_html.escape(row['name'])}</td>"
            f"<td class='center'>{_html.escape(row['campus'])}</td>"
            f"<td class='center'>{_html.escape(row['status'])}</td>"
            f"<td class='center data-bold'>{row['gpa']:.2f}</td>"
            f"<td class='center data-bold'>{row['cgpa']:.2f}</td></tr>"
        )
    html.append("</tbody></table></div>")

    # 2. Below Combined Ranking: Dept-Head Insights + Standing + Top/Bottom Hierarchy
    html.append("<div class='report-block'><h2>Campus Performance &amp; Hierarchy Analysis</h2>")

    focus_stat = next((s for s in data["campus_stats"] if s["campus"] == focus), None)
    if focus_stat and data["top_tiers"]:
        parts = []
        for t in data["top_tiers"]:
            parts.append(f"Top {t['k']}: {t['focus_count']}/{t['k']}")
        bot_last = data["bottom_tiers"][-1] if data["bottom_tiers"] else None
        bot_txt = f" | Bottom {bot_last['k']}: {bot_last['focus_count']}/{bot_last['k']}" if bot_last else ""
        html.append(
            f"<div class='summary-row'>Focus Summary ({_html.escape(focus)}): "
            f"Standing #{focus_stat['standing_rank']}/{len(campuses)} by Mean SGPA ({focus_stat['mean_sgpa']:.2f}, Pass {focus_stat['pass_rate']:.1f}%) | "
            f"{' | '.join(parts)}{bot_txt}</div>"
        )
    if data["has_overlap"]:
        html.append(
            f"<div class='summary-text'>Note: Total ranked students ({n_total}) is below 200; upper and lower tiers share middle ranks.</div>"
        )

    # 2B. Campus Performance Snapshot
    html.append("<h2>Campus Performance Snapshot</h2>")
    html.append(
        "<table><thead><tr>"
        "<th>Campus</th><th>Appr</th><th>Mean</th><th>Med</th><th>High</th>"
        "<th>Pass%</th><th>&gt;=3.5</th><th>Top 10</th><th>Top 25</th><th>Top 50</th><th>Top 100</th><th>Bot 100</th>"
        "</tr></thead><tbody>"
    )
    for st_row in data["campus_stats"]:
        rc = " class='fec-row'" if st_row["campus"] == focus else ""
        html.append(
            f"<tr{rc}><td class='center data-bold'>{_html.escape(st_row['campus'])} (#{st_row['standing_rank']})</td>"
            f"<td class='center'>{st_row['appeared']}</td>"
            f"<td class='center data-bold'>{st_row['mean_sgpa']:.2f}</td>"
            f"<td class='center'>{st_row['median_sgpa']:.2f}</td>"
            f"<td class='center'>{st_row['highest_sgpa']:.2f}</td>"
            f"<td class='center'>{st_row['pass_rate']:.1f}%</td>"
            f"<td class='center'>{st_row['honours_count']} ({st_row['honours_pct']:.0f}%)</td>"
            f"<td class='center'>{st_row['top_10']}</td>"
            f"<td class='center'>{st_row['top_25']}</td>"
            f"<td class='center'>{st_row['top_50']}</td>"
            f"<td class='center'>{st_row['top_100']}</td>"
            f"<td class='center'>{st_row['bottom_100']}</td></tr>"
        )
    html.append("</tbody></table>")

    # 2C & 2D. Top and Bottom Hierarchy Matrices
    def _render_tier_table(title, label_prefix, tier_rows):
        if not tier_rows:
            return ""
        c_ths = "".join(f"<th>{_html.escape(c)}</th>" for c in campuses)
        out = [
            f"<h2>{title}</h2>",
            f"<table><thead><tr><th>Tier</th><th>Cutoff</th>{c_ths}<th>{_html.escape(focus)} Batch %</th></tr></thead><tbody>"
        ]
        for tr in tier_rows:
            c_tds = ""
            for c in campuses:
                cnt = tr["counts"].get(c, 0)
                tot_c = data["campus_totals"].get(c, 0)
                pct_c = round(cnt / tot_c * 100) if tot_c else 0
                cell_cls = " class='center data-bold'" if c == focus else " class='center'"
                c_tds += f"<td{cell_cls}>{cnt} ({pct_c}%)</td>"
            out.append(
                f"<tr><td class='center data-bold'>{label_prefix} {tr['k']}</td>"
                f"<td class='center'>{tr['cutoff']:.2f}</td>{c_tds}"
                f"<td class='center data-bold'>{tr['focus_batch_pct']:.1f}%</td></tr>"
            )
        out.append("</tbody></table>")
        return "".join(out)

    html.append(_render_tier_table("Top Merit Hierarchy (Top 5 to Top 100)", "Top", data["top_tiers"]))
    html.append(_render_tier_table("Bottom Merit Hierarchy (Bottom 5 to Bottom 100)", "Bottom", data["bottom_tiers"]))

    if data["unranked"]:
        html.append(
            f"<div class='summary-text'>Excluded from numeric merit tiers ({len(data['unranked'])} pending/ungraded portal record(s) without valid SGPA).</div>"
        )

    html.append("</div></div></div>")
    return "".join(html)

def generate_du_checksum_regs(year, suffix_start, suffix_end):
    """Generate 10-digit DU Modulo-10 checksum registration numbers (YYYY + C + SSSSS)."""
    y_str = str(year)
    regs = []
    for suffix in range(int(suffix_start), int(suffix_end) + 1):
        s_str = str(suffix).zfill(5)
        c = (10 - (sum(int(d) for d in y_str + s_str) % 10)) % 10
        regs.append(f"{y_str}{c}{s_str}")
    return regs


_PATTERN_WILDCARDS = frozenset("?*xX_")
MAX_PATTERN_ITERATIONS = 100_000


def _parse_pattern_token(pattern_str):
    """Strip whitespace and optional '@mod10' suffix, returning (clean_pattern, has_mod10_tag)."""
    raw = str(pattern_str or "").strip()
    if raw.lower().endswith("@mod10"):
        return raw[:-6].strip(), True
    return raw, False


def count_pattern_iterations(pattern, mod10=False, max_results=MAX_PATTERN_ITERATIONS):
    """Validate a digit/wildcard pattern and return (iteration_count, fixed_positions, wildcard_positions)."""
    clean = str(pattern or "").strip()
    if not clean or len(clean) > 12:
        raise ValueError("Pattern must be 1 to 12 characters long.")
    if not all(ch.isdigit() or ch in _PATTERN_WILDCARDS for ch in clean):
        raise ValueError("Pattern may only contain digits (0-9) and wildcards (?, *, x, _).")

    fixed_pos = [i + 1 for i, ch in enumerate(clean) if ch.isdigit()]
    wild_idx = [i for i, ch in enumerate(clean) if ch in _PATTERN_WILDCARDS]
    k = len(wild_idx)
    if k == 0:
        valid = (sum(int(ch) for ch in clean) % 10 == 0) if mod10 else True
        return (1 if valid else 0), fixed_pos, []

    count = 10 ** (k - 1 if mod10 else k)
    if count > max_results:
        raise ValueError(f"Pattern expands to {count:,} iterations (limit: {max_results:,}). Fix more digits.")
    return count, fixed_pos, [i + 1 for i in wild_idx]


def expand_reg_pattern(pattern, mod10=False, max_results=MAX_PATTERN_ITERATIONS):
    """Expand a fixed-digit + wildcard pattern (e.g. '2022?54???') into integer registration numbers."""
    clean = str(pattern or "").strip()
    count, _, wild_pos = count_pattern_iterations(clean, mod10=mod10, max_results=max_results)
    if count == 0:
        return []
    if not wild_pos:
        return [int(clean)]

    wild_idx = [p - 1 for p in wild_pos]
    chars = list(clean)
    if mod10:
        # ponytail: first wildcard absorbs the Modulo-10 checksum digit, cutting iterations 10x
        chk_idx, free_idx = wild_idx[0], wild_idx[1:]
        fixed_sum = sum(int(ch) for ch in clean if ch.isdigit())
        results = []
        for combo in itertools.product("0123456789", repeat=len(free_idx)):
            buf = chars.copy()
            free_sum = 0
            for idx, d in zip(free_idx, combo):
                buf[idx] = d
                free_sum += int(d)
            buf[chk_idx] = str((10 - (fixed_sum + free_sum) % 10) % 10)
            results.append(int("".join(buf)))
        return sorted(results)

    results = []
    for combo in itertools.product("0123456789", repeat=len(wild_idx)):
        buf = chars.copy()
        for idx, d in zip(wild_idx, combo):
            buf[idx] = d
        results.append(int("".join(buf)))
    return results


def parse_range(range_str):
    if not range_str or not str(range_str).strip():
        return []
    result = []
    parts = [p.strip() for p in str(range_str).split(',') if p.strip()]
    for part in parts:
        try:
            clean_part, has_mod10 = _parse_pattern_token(part)
            if has_mod10 or any(ch in _PATTERN_WILDCARDS for ch in clean_part):
                result.extend(expand_reg_pattern(clean_part, mod10=has_mod10))
                continue
            bounds = part.split('-')
            if len(bounds) == 1: result.append(int(bounds[0].strip()))
            elif len(bounds) == 2: result.extend(list(range(int(bounds[0].strip()), int(bounds[1].strip()) + 1)))
        except ValueError as err:
            print("Ignoring invalid part: '{}' ({})".format(part, err))
    return list(dict.fromkeys(result))

def parse_exam_info(name):
    name_lower = name.lower()
    legacy_map = {"part-i": 1, "part-ii": 2, "part-iii": 3, "part-iv": 4, "part i": 1, "part ii": 2, "part iii": 3, "part iv": 4}
    y = None
    for k, v in legacy_map.items():
        if k in name_lower: y = v; break
    if not y:
        y_match = re.search(r"(\d+)(?:st|nd|rd|th)?\s+Year|Year\s*[-\s]*(\d+)", name, re.I)
        y = int(y_match.group(1) or y_match.group(2)) if y_match else None
    s_match = re.search(r"(\d+)(?:st|nd|rd|th)?\s+Sem|Sem\s*[-\s]*(\d+)", name, re.I)
    sem = int(s_match.group(1) or s_match.group(2)) if s_match else 0
    
    # Normalize absolute semesters (1-8) used by older batches (e.g. 6th Sem -> Year 3, Sem 2)
    if sem > 2:
        if not y: y = (sem + 1) // 2
        sem = 1 if sem % 2 != 0 else 2
        
    ey_match = re.search(r"(?:Examination|Exam)[-\s]*(\d{4})|(?:\b|[^0-9])(20\d{2})(?:\b|[^0-9])", name, re.I)
    ey = int(ey_match.group(1) or ey_match.group(2)) if ey_match else None
    if "professional" in name_lower and not sem: sem = 1
    return y, sem, ey

def format_exam_name(name):
    """
    Format exam name for UI dropdowns:
    Discards department name, shortens year & semester to 'Y-S' (e.g. '1-1'),
    and writes the exam year along with it (e.g. '1-1 Exam 2024 (New Curriculum)').
    """
    if not name:
        return ""
    y, sem, ey = parse_exam_info(name)
    if not (y and sem):
        # Fallback: remove B.Sc. in ... prefix if present
        clean = re.sub(r'^(?:B\.Sc\.\s+in\s+[^0-9]+|Bachelor\s+of\s+[^0-9]+)', '', name, flags=re.I).strip()
        return clean or name

    # Identify special/improvement/retake descriptor if present in the main title
    exam_type_label = "Exam"
    enl = name.lower()
    main_title = re.sub(r'\(.*?\)', '', enl)
    if "special improvement" in main_title or "special imp" in main_title:
        exam_type_label = "Special Imp. Exam"
    elif "retake" in main_title and "improvement" in main_title:
        exam_type_label = "Retake/Imp. Exam"
    elif "retake" in main_title:
        exam_type_label = "Retake Exam"
    elif "improvement" in main_title or "imp." in main_title:
        exam_type_label = "Imp. Exam"
    elif "special" in main_title:
        exam_type_label = "Special Exam"
    elif "clearance" in main_title:
        exam_type_label = "Clearance Exam"
    elif "special improvement" in enl or "special imp" in enl:
        exam_type_label = "Special Imp. Exam"
    elif "retake" in enl:
        exam_type_label = "Retake Exam"
    elif "improvement" in enl:
        exam_type_label = "Imp. Exam"

    # ponytail: Preserves parenthetical notes (e.g., '(New Curriculum)', '(Old Syllabus)', '(2020-2021)')
    # to disambiguate multiple exams sharing the same semester and year.
    extras = re.findall(r'(\(.*?\))', name)
    extra_str = (' ' + ' '.join(extras)) if extras else ''

    if ey:
        return f"{y}-{sem} {exam_type_label} {ey}{extra_str}"
    return f"{y}-{sem} {exam_type_label}{extra_str}"

def get_all_main_exams(exams_dict):
    """
    Returns OrderedDict of (exam_id -> exam_name) containing all available main exams,
    sorted chronologically newest-first (exam year desc, academic year desc, semester desc, exam id desc).
    """
    # ponytail: Full scan of exams_dict (<200 items per program) without artificial 8-semester clipping
    if not exams_dict:
        return collections.OrderedDict()
    exclusions = ["retake", "improvement", "clearance", "junior", "special", "backlog", "short", "carry", "re-take", "make-up", "makeup", "supplementary"]
    main_list = []
    for eid, ename in exams_dict.items():
        enl = ename.lower()
        if any(x in enl for x in exclusions):
            continue
        y, sem, ey = parse_exam_info(ename)
        if y and sem:
            main_list.append((eid, ename, y, sem, ey))
    main_list.sort(
        key=lambda x: (
            x[4] or 0,
            x[2] or 0,
            x[3] or 0,
            int(x[0]) if str(x[0]).isdigit() else 0
        ),
        reverse=True
    )
    res = collections.OrderedDict()
    for item in main_list:
        res[item[0]] = item[1]
    return res

def classify_exams(exams_dict, batch_session=None, probe_regs=None, pro_id=None, profile_name=None):
    """
    Precision Exam Classification System.
    Groups exams into exactly 8 'Main' semester slots and handles retakes/legacy formats.
    """
    mains_slots = {} # slot_idx -> list of [id, name, y, sem, ey, score]
    retakes = collections.OrderedDict()
    if not exams_dict: return collections.OrderedDict(), retakes

    # --- DB Cache ---
    import hashlib
    dict_sig = hashlib.md5(json.dumps(sorted(list(exams_dict.keys()))).encode()).hexdigest()
    if probe_regs and pro_id:
        # ponytail: key by (pro_id, batch_session, dict_sig) so sibling campuses reuse 1 probe; dict_sig invalidates on new exams
        cache_key = f"classify_probe_{pro_id}_{batch_session}_{dict_sig}"
    else:
        cache_key = f"classify_fast_{batch_session}_{dict_sig}"
    cached = db.get_meta_cache(cache_key, ttl_seconds=86400)
    if cached and "mains" in cached and "retakes" in cached:
        return collections.OrderedDict(cached["mains"]), collections.OrderedDict(cached["retakes"])
    
    # Identify batch start year
    batch_start_year = None
    if batch_session:
        s_str = str(batch_session).strip()
        if s_str in SESSIONS_CACHE:
            s_str = str(SESSIONS_CACHE[s_str])
            
        s_match = re.search(r"(\d{4})", s_str)
        if s_match:
            batch_start_year = int(s_match.group(1))
        elif re.match(r"^\d{1,2}$", s_str):
            s_num = int(s_str)
            if 10 <= s_num <= 40:
                batch_start_year = 2000 + s_num - 1

    # Extended Exclusion List
    exclusions = ["retake", "improvement", "clearance", "junior", "special", "backlog", "short", "carry"]
    
    for k, v in exams_dict.items():
        v_l = v.lower()
        if any(x in v_l for x in exclusions):
            retakes[k] = v; continue
            
        curr_y, curr_sem, curr_ey = parse_exam_info(v)
        
        # Look for explicit session year in parentheses like (2018-2019)
        name_sess_match = re.search(r"\((\d{4})[-\s]*\d{4}\)", v)
        name_sess_year = int(name_sess_match.group(1)) if name_sess_match else None
        
        # Determine if it's a 'Main' exam candidate
        is_candidate = False
        if not batch_start_year:
            is_candidate = True # Allow all if no session pinning
        elif name_sess_year is not None:
            # IF session is explicit, it MUST match exactly
            if name_sess_year == batch_start_year:
                is_candidate = True
            else:
                is_candidate = False # Hard-exclude mismatch
        elif curr_y and curr_ey:
            calc_inc = curr_ey - curr_y
            # Adaptive Year Tolerance fallback (only for exams without session tags)
            if batch_start_year < 2019:
                if calc_inc in [batch_start_year, batch_start_year + 1, batch_start_year - 1]:
                    is_candidate = True
            else:
                if calc_inc == batch_start_year:
                    is_candidate = True
        
        if is_candidate and curr_y:
            # Enforce 8-Exam Constraint (4 years * 2 semesters)
            # Default to sem 1 if missing for mapping
            s_idx = max(0, curr_sem - 1) if curr_sem else 0
            slot_idx = (curr_y - 1) * 2 + s_idx
            
            if 0 <= slot_idx < 8:
                # Scoring for de-duplication
                score = 0
                if batch_session and str(batch_session) in v: score += 10 # Session Tag Match
                
                # Boost if calendar offset matches explicit batch start year
                if batch_start_year and curr_y and curr_ey:
                    if (curr_ey - curr_y) == batch_start_year:
                        score += 20
                        
                v_slug = re.sub(r'\s+', ' ', v_l)
                if "new curriculum" in v_slug: score += 5
                if "old syllabus" in v_slug or "old curriculum" in v_slug: score -= 5
                
                if slot_idx not in mains_slots: mains_slots[slot_idx] = []
                mains_slots[slot_idx].append({'id': k, 'name': v, 'y': curr_y, 'sem': curr_sem, 'ey': curr_ey, 'score': score})
            else:
                retakes[k] = v
        else:
            retakes[k] = v

    # Final De-duplication & Probe Verification (Pick best passing candidate per slot)
    mains_final_list = []

    probe_sess_id = "AUTO"
    if probe_regs and pro_id:
        for ks, vs in SESSIONS_CACHE.items():
            if str(vs) == str(batch_session):
                probe_sess_id = ks
                break

    sorted_slots = sorted(mains_slots.keys())
    for slot_idx in sorted_slots:
        mains_slots[slot_idx].sort(key=lambda x: (x['score'], int(x['id'])), reverse=True)

    db_valid_slots = {}
    probe_targets = []  # [(slot_idx, cand_idx, cand_id)]
    if probe_regs and pro_id:
        # ponytail: single bulk DB lookup across all peer campuses sharing (pro_id, sess_id)
        known_eids = db.get_known_exam_ids_for_program_session(pro_id, probe_sess_id)
        for slot_idx in sorted_slots:
            candidates = mains_slots[slot_idx]
            resolved_db = None
            for cand_idx, cand in enumerate(candidates):
                eid_str = str(cand['id'])
                if eid_str in known_eids or (profile_name and db.has_exam_results_for_profile(profile_name, eid_str)):
                    resolved_db = cand_idx
                    break
            if resolved_db is not None:
                db_valid_slots[slot_idx] = resolved_db
            else:
                for cand_idx, cand in enumerate(candidates):
                    probe_targets.append((slot_idx, cand_idx, cand['id']))

    probe_valid = {}
    if probe_targets:
        import concurrent.futures
        sample_regs = list(probe_regs)[:2]

        def _probe_candidate(slot_idx, cand_idx, eid):
            for pr in sample_regs:
                try:
                    res, is_found = fetch_student_result(pr, pro_id, probe_sess_id, eid)
                    if is_found and res is not None and res not in ("NOT_FOUND", "NETWORK_ERROR", "BLOCKED"):
                        return (slot_idx, cand_idx, True)
                except Exception:
                    pass
            return (slot_idx, cand_idx, False)

        # ponytail: single parallel burst across all unresolved slots instead of sequential slot-by-slot waits
        executor = concurrent.futures.ThreadPoolExecutor(max_workers=min(12, len(probe_targets)))
        try:
            futures = [executor.submit(_probe_candidate, s, c, eid) for s, c, eid in probe_targets]
            for f in concurrent.futures.as_completed(futures):
                s_idx, c_idx, ok = f.result()
                probe_valid[(s_idx, c_idx)] = ok
        finally:
            executor.shutdown(wait=False)

    for slot_idx in sorted_slots:
        candidates = mains_slots[slot_idx]
        best = None
        if not (probe_regs and pro_id):
            best = candidates[0] if candidates else None
        elif slot_idx in db_valid_slots:
            best = candidates[db_valid_slots[slot_idx]]
        else:
            for cand_idx, cand in enumerate(candidates):
                if probe_valid.get((slot_idx, cand_idx)):
                    best = cand
                    break
                else:
                    retakes[cand['id']] = cand['name']

        if best:
            mains_final_list.append((best['id'], best['name'], best['y'], best['sem'], best['ey']))
            for cand in candidates:
                if cand['id'] != best['id'] and cand['id'] not in retakes:
                    retakes[cand['id']] = cand['name']

    # Final result sorting (Newest exams first for display)
    mains_final_list.sort(key=lambda x: (x[2], x[3], x[4]), reverse=True)
    mains = collections.OrderedDict()
    for i in mains_final_list: mains[i[0]] = i[1]
    
    if cache_key:
        db.set_meta_cache(cache_key, {"mains": dict(mains), "retakes": dict(retakes)})

    return mains, retakes


def prewarm_all_batch_classifications(profiles: dict, sessions: dict):
    """Fetch exam lists and pre-classify all unique (pro_id, sess_id) cohorts in parallel."""
    import concurrent.futures
    if not profiles:
        return
    if sessions:
        SESSIONS_CACHE.update(sessions)

    cohort_probes = {}  # (pro_id, sess_id) -> (profile_name, sess_name, probe_regs)
    for p_name, p_data in profiles.items():
        pid = str(p_data.get("pro_id") or "").strip()
        sid = str(p_data.get("sess_id") or "").strip()
        if not pid or not sid:
            continue
        p_regs = p_data.get("regs", [])
        sample = [r[0] if isinstance(r, (list, tuple)) else r for r in p_regs if not isinstance(r, (list, tuple)) or str(r[1]) == sid][:2]
        if (pid, sid) not in cohort_probes or (len(sample) > len(cohort_probes[(pid, sid)][2])):
            sname = SESSIONS_CACHE.get(sid, sid)
            cohort_probes[(pid, sid)] = (p_name, sname, sample)

    unique_pids = sorted({pid for pid, _ in cohort_probes})
    if not unique_pids:
        return

    exams_by_pid = {}
    with concurrent.futures.ThreadPoolExecutor(max_workers=min(3, len(unique_pids))) as ex_pool:
        fut_map = {ex_pool.submit(fetch_exams, pid): pid for pid in unique_pids}
        for f in concurrent.futures.as_completed(fut_map):
            pid = fut_map[f]
            try:
                exams_by_pid[pid] = f.result() or {}
            except Exception:
                exams_by_pid[pid] = {}

    def _warm_one(item):
        (pid, _sid), (p_name, sname, sample) = item
        ex_dict = exams_by_pid.get(pid)
        if ex_dict:
            classify_exams(ex_dict, sname, probe_regs=sample, pro_id=pid, profile_name=p_name)

    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as cls_pool:
        list(cls_pool.map(_warm_one, cohort_probes.items()))
def worker_thread(task_queue, pro_id, exam_id_default, all_results, results_lock, print_lock, total_tasks, completed_tasks, target_college, all_sessions=None, progress_callback=None, failed_tasks=None):
    while True:
        try: item = task_queue.get_nowait()
        except queue.Empty: break
        
        # Minimal initial delay (Jitter) for balanced concurrency
        time.sleep(random.uniform(0.005, 0.015))
        
        # Flex-tasks: (reg, sess) or (reg, sess, exam)
        if len(item) == 3:
            reg_no, sess_id, exam_id = item
        else:
            reg_no, sess_id = item
            exam_id = exam_id_default
        
        sessions_to_try = [sess_id]
        if sess_id == "AUTO" and all_sessions:
            sessions_to_try = list(all_sessions.keys())
            
        student_found_in_any_session = False
        transient_error = False
        
        for tsid in sessions_to_try:
            if progress_callback:
                try: 
                    # Report granular status so user knows it's NOT stuck
                    progress_callback(completed_tasks[0], total_tasks, "Exam {0}: Checking Session {1}...".format(str(exam_id)[:10], tsid))
                except: pass
            res, is_any = fetch_student_result(reg_no, pro_id, tsid, exam_id, target_college)
            if res in ("NETWORK_ERROR", "BLOCKED"):
                transient_error = True
                res = None
            # Robust Discovery Logic: Match CLI baseline (GPA or Subjects)
            elif res and isinstance(res, dict) and (res.get('GPA', res.get('SGPA', '-')) != '-' or res.get('Subjects')):
                student_found_in_any_session = True
                transient_error = False
                break
            else:
                res = None
            if student_found_in_any_session: break
        
        with results_lock:
            completed_tasks[0] += 1
            current = completed_tasks[0]
            if res: 
                res['_exam_id'] = str(exam_id)
                res['_sess_id'] = str(tsid) # Store the session where student was found
                all_results.append(res)
            elif transient_error and failed_tasks is not None:
                failed_tasks.append(item)
            if progress_callback:
                try: progress_callback(current, total_tasks, "Finished Exam {0}".format(str(exam_id)[:10]))
                except: pass
                
        with print_lock:
            if res:
                print("[Checked: {0} / {1}] Reg {2} -> OK: {3}... | {4}".format(current, total_tasks, reg_no, res['Name'][:15], res['GPA']))
            else:
                print("[Checked: {0} / {1}] Reg {2} -> SKIP (Not found/Filtered)".format(current, total_tasks, reg_no))
            sys.stdout.flush()

def parse_exam_semester_sort_key(record):
    """
    Chronologically sort exams from 1st Year 1st Sem to 4th Year 2nd Sem,
    placing retakes/improvements of the same semester right next to each other.
    """
    ename = str(record.get('_exam_name', '')).strip()
    ename_lower = ename.lower()
    
    yr_m = re.search(r'(\d)(?:st|nd|rd|th)?\s*year', ename_lower)
    sem_m = re.search(r'(\d)(?:st|nd|rd|th)?\s*sem', ename_lower)
    
    yr = int(yr_m.group(1)) if yr_m else 0
    sem = int(sem_m.group(1)) if sem_m else 0
    
    if yr == 0 or sem == 0:
        subjects = record.get('Subjects', [])
        for s in subjects:
            code = str(s.get('code', '')).upper()
            m = re.search(r'([A-Z]+)[-_\s]*(\d)', code)
            if m:
                digit = int(m.group(2))
                calc_yr = (digit - 1) // 2 + 1
                calc_sem = 1 if digit % 2 == 1 else 2
                if 1 <= calc_yr <= 4 and 1 <= calc_sem <= 2:
                    yr, sem = calc_yr, calc_sem
                    break
    
    abs_sem = (yr - 1) * 2 + sem if (yr > 0 and sem > 0) else 99
    is_extra = 1 if any(kw in ename_lower for kw in ["retake", "improvement", "clearance", "special", "backlog", "junior"]) else 0
    
    raw_eid = record.get('_exam_id')
    try:
        eid = int(raw_eid) if raw_eid is not None else 0
    except (ValueError, TypeError):
        eid = 0
        
    return (abs_sem, is_extra, eid, ename_lower)


def generate_retake_report(results, exam_name, return_html=False, college_title=None):
    """
    Renders a retake/improvement/special exam in per-student transcript style
    (same CSS as generate_transcript_report). Each student gets their own section.
    Shows 'No participants' message when results list is empty.
    """
    timestamp_str = _bd_timestamp()
    css = _report_css(
        "cli-retake-root",
        extra_css="""
    #cli-retake-root .container { max-width: 920px !important; margin: 0 auto !important; }
    #cli-retake-root .no-participants { text-align: center !important; font-size: 15px !important; color: #555555 !important; font-style: italic !important; padding: 30px 0 !important; }
    #cli-retake-root td.col-code { font-weight: 700 !important; color: #000000 !important; font-family: 'Courier New', monospace !important; font-size: 13px !important; width: 120px !important; }
    #cli-retake-root td.col-grade { font-weight: 700 !important; color: #000000 !important; width: 70px !important; text-align: center !important; }
    #cli-retake-root td.col-gp { font-weight: 700 !important; color: #000000 !important; width: 70px !important; text-align: center !important; }
    #cli-retake-root .summary-row { font-size: 13px !important; font-weight: 700 !important; color: #000000 !important; margin-top: 4px !important; padding: 4px 0 14px 0 !important; }
        """,
    )

    html = "<div id='cli-retake-root'><style>" + css + "</style><div class='container'><div class='report-block'>"
    html += "<div class='title-section'>"
    html += f"<h1>{_infer_college_title(results, college_title)}</h1>"
    html += "<span class='summary-text'>{}</span><br>".format(exam_name)
    count_str = "No participants from this profile" if not results else "{} participant(s)".format(len(results))
    html += "<span class='summary-text'>{} &nbsp;|&nbsp; Generated: {}</span>".format(count_str, timestamp_str)
    html += "</div>"

    if not results:
        html += "<div class='no-participants'>No students from this profile participated in this examination.</div>"
    else:
        for r in sorted(results, key=lambda x: str(x.get('Name', ''))):
            name = r.get('Name') or r.get('Student Name') or 'Unknown'
            reg = r.get('Registration No') or r.get('Reg', '-')
            html += "<h2>{} &nbsp;<span style='font-size:13px; font-weight:normal; font-style:italic;'>(Reg: {})</span></h2>".format(name, reg)
            if r.get('Subjects'):
                html += "<table><thead><tr>"
                html += "<th style='width:120px; text-align:left;'>Course Code</th>"
                html += "<th style='text-align:left;'>Course Title</th>"
                html += "<th style='width:70px;'>Grade</th>"
                html += "<th style='width:70px;'>GP</th>"
                html += "</tr></thead><tbody>"
                for s in r['Subjects']:
                    html += "<tr><td class='col-code'>{}</td><td>{}</td><td class='col-grade'>{}</td><td class='col-gp'>{}</td></tr>".format(
                        s.get('code', '-'), s.get('name', '-'), s.get('grade', '-'), s.get('gp', '-')
                    )
                html += "</tbody></table>"
            overall = r.get('Overall Result', '-')
            if overall and overall != '-':
                html += "<div class='summary-row'>Result: <b>{}</b></div>".format(overall)

    html += "</div></div></div>"
    return html


def _pdf_safe(text):
    import html as _html
    s = _html.unescape(str(text or "")).replace("\xa0", " ").replace("—", "-").replace("–", "-")
    return " ".join(s.split()).encode("latin-1", "replace").decode("latin-1")


def generate_pdf_from_html(html_str):
    """Converts HTML report string into PDF bytes via fpdf2 (pure Python, zero OS deps)."""
    from html.parser import HTMLParser
    from fpdf import FPDF
    from fpdf.fonts import FontFace

    class _Parser(HTMLParser):
        def __init__(self):
            super().__init__()
            self.blocks = []
            self._skip = False
            self._tag = None
            self._cls = ""
            self._buf = []
            self._table = None
            self._row = None
            self._row_hl = False
            self._in_title = False

        def handle_starttag(self, tag, attrs):
            cls = dict(attrs).get("class", "")
            if tag == "style":
                self._skip = True
            elif tag == "div" and "title-section" in cls:
                self._in_title = True
            elif tag == "table":
                self._table = []
            elif tag == "tr" and self._table is not None:
                self._row = []
                self._row_hl = ("fec-row" in cls) or ("focus-row" in cls)
            elif tag in ("th", "td") and self._row is not None:
                self._buf = []
            elif tag == "br" and self._tag:
                self._buf.append("\n")
            elif tag in ("h1", "h2") or (tag in ("span", "div") and any(k in cls for k in ("summary-text", "summary-row", "no-participants"))):
                self._tag, self._cls, self._buf = tag, cls, []

        def handle_data(self, data):
            if not self._skip and (self._row is not None or self._tag):
                self._buf.append(data)

        def handle_endtag(self, tag):
            if tag == "style":
                self._skip = False
            elif tag in ("th", "td") and self._row is not None:
                self._row.append((tag == "th", _pdf_safe("".join(self._buf))))
                self._buf = []
            elif tag == "tr" and self._table is not None and self._row:
                self._table.append((self._row_hl, self._row))
                self._row = None
                self._row_hl = False
            elif tag == "table" and self._table is not None:
                self.blocks.append(("table", self._table))
                self._table = None
            elif tag == self._tag:
                txt = "\n".join(_pdf_safe(part) for part in "".join(self._buf).split("\n") if _pdf_safe(part))
                if txt:
                    kind = "h1" if tag == "h1" else ("h2-center" if (tag == "h2" and self._in_title) else ("h2" if tag == "h2" else self._cls))
                    self.blocks.append((kind, txt))
                self._tag, self._cls, self._buf = None, "", []
            elif tag == "div" and self._in_title:
                self._in_title = False

    parser = _Parser()
    parser.feed(html_str or "")

    # ponytail: uses fpdf2 + stdlib HTMLParser instead of pdfkit/weasyprint to avoid OS binary/apt deps
    pdf = FPDF(orientation="P", unit="mm", format="A4")
    pdf.set_margins(12, 12, 12)
    pdf.set_auto_page_break(auto=True, margin=12)
    pdf.add_page()
    pdf.set_text_color(0, 0, 0)
    pdf.set_draw_color(0, 0, 0)

    head_face = FontFace(emphasis="BOLD", fill_color=(244, 244, 244), size_pt=9)
    hl_face = FontFace(emphasis="BOLD", fill_color=(232, 245, 233))
    col_spec = {
        "sl": (10, "CENTER"), "rank": (12, "CENTER"), "inst": (14, "CENTER"),
        "grade": (16, "CENTER"), "gp": (14, "CENTER"), "sgpa": (15, "CENTER"),
        "cgpa": (15, "CENTER"), "status": (20, "CENTER"), "result": (22, "CENTER"),
        "reg no": (24, "CENTER"), "course code": (26, "LEFT"),
        "name": (58, "LEFT"), "course title": (58, "LEFT"),
        "campus": (22, "CENTER"), "appr": (13, "CENTER"), "mean": (14, "CENTER"),
        "med": (14, "CENTER"), "high": (14, "CENTER"), "pass%": (15, "CENTER"),
        ">=3.5": (18, "CENTER"), "top 10": (14, "CENTER"), "top 25": (14, "CENTER"),
        "top 50": (14, "CENTER"), "top 100": (15, "CENTER"), "bot 100": (15, "CENTER"),
        "tier": (22, "CENTER"), "cutoff": (16, "CENTER"),
    }

    for kind, content in parser.blocks:
        pdf.set_x(pdf.l_margin)
        if kind == "h1":
            pdf.set_font("Times", "B", 16)
            pdf.multi_cell(pdf.epw, 7, content, align="C", new_x="LMARGIN", new_y="NEXT")
        elif "summary-text" in kind:
            pdf.set_font("Times", "", 9)
            pdf.set_text_color(51, 51, 51)
            pdf.multi_cell(pdf.epw, 4.5, content, align="C", new_x="LMARGIN", new_y="NEXT")
            pdf.set_text_color(0, 0, 0)
            pdf.ln(1.5)
        elif kind == "h2-center":
            pdf.set_font("Times", "B", 11.5)
            pdf.multi_cell(pdf.epw, 5.5, content, align="C", new_x="LMARGIN", new_y="NEXT")
            pdf.ln(1)
        elif kind == "h2":
            pdf.ln(2.5)
            pdf.set_font("Times", "B", 11)
            pdf.multi_cell(pdf.epw, 5.5, content, align="L", new_x="LMARGIN", new_y="NEXT")
            pdf.ln(1)
        elif "no-participants" in kind:
            pdf.ln(4)
            pdf.set_font("Times", "I", 10)
            pdf.multi_cell(pdf.epw, 6, content, align="C", new_x="LMARGIN", new_y="NEXT")
        elif "summary-row" in kind:
            pdf.set_font("Times", "B", 9)
            pdf.multi_cell(pdf.epw, 5.5, content, align="L", new_x="LMARGIN", new_y="NEXT")
            pdf.ln(2)
        elif kind == "table" and content:
            first_row = content[0][1]
            headers = [cell[1] for cell in first_row]
            specs = [col_spec.get(h.lower(), (20, "CENTER")) for h in headers]
            total_w = sum(w for w, _ in specs) or 1
            col_widths = tuple(pdf.epw * (w / total_w) for w, _ in specs)
            text_align = tuple(a for _, a in specs)
            pdf.set_font("Times", "", 8.0 if len(headers) >= 8 else 8.5)
            with pdf.table(
                col_widths=col_widths,
                text_align=text_align,
                headings_style=head_face,
                cell_fill_color=(250, 250, 250),
                cell_fill_mode="ROWS",
                line_height=5.0,
                padding=1.3,
            ) as table:
                for is_hl, row in content:
                    trow = table.row(style=hl_face if is_hl else None)
                    for _, val in row:
                        trow.cell(val)
            pdf.ln(2)

    return bytes(pdf.output())


def generate_transcript_report(records, title, name, return_html=False, college_title=None):
    if records:
        records.sort(key=parse_exam_semester_sort_key)
        
    css = _report_css(
        "cli-transcript-root",
        extra_css="""
    #cli-transcript-root .transcript-paper { max-width: 920px !important; margin: 0 auto !important; }
    #cli-transcript-root .pub-date-text { font-size: 13px !important; font-weight: normal !important; color: #333333 !important; font-style: italic !important; }
    #cli-transcript-root .exam-type-tag { font-size: 12px !important; font-weight: 700 !important; color: #333333 !important; font-style: italic !important; }
    #cli-transcript-root td.col-code { font-weight: 700 !important; color: #000000 !important; font-family: 'Courier New', monospace !important; font-size: 13px !important; width: 120px !important; }
    #cli-transcript-root td.col-grade { font-weight: 700 !important; color: #000000 !important; width: 70px !important; text-align: center !important; }
    #cli-transcript-root td.col-gp { font-weight: 700 !important; color: #000000 !important; width: 70px !important; text-align: center !important; }
    #cli-transcript-root .summary-row { font-size: 13px !important; font-weight: 700 !important; color: #000000 !important; margin-top: 4px !important; padding: 4px 0 14px 0 !important; }
        """,
    )
    timestamp_str = _bd_timestamp()

    css_wrapped = "<div id='cli-transcript-root'><style>" + css + "</style><div class='transcript-paper'>"

    reg_val = records[0].get('Registration No', '-') if records else '-'

    html = css_wrapped + "<div class='report-block'>"
    html += "<div class='title-section'>"
    html += f"<h1>{_infer_college_title(records, college_title)}</h1>"
    html += "<span class='summary-text'>Student Academic Transcript &nbsp;|&nbsp; Name: <b>{}</b> &nbsp;|&nbsp; Reg No: <b>{}</b></span><br>".format(str(name), str(reg_val))
    html += "<span class='summary-text'>Generated: {}</span>".format(timestamp_str)
    html += "</div>"

    for r in records:
        exam_name_parsed = r.get('_exam_name', title)
        e_name = exam_name_parsed.lower()
        is_extra = any(x in e_name for x in ["retake", "improvement", "clearance", "special", "backlog", "junior"])

        pub_date = r.get('Pub Date') or r.get('pub_date') or r.get('publish_date') or r.get('Result Published')
        date_str = ""
        if pub_date and str(pub_date).strip() not in ('-', '', 'None'):
            date_str = " &nbsp;|&nbsp; <span class='pub-date-text'>Published: {}</span>".format(pub_date)

        type_tag = " &nbsp;<span class='exam-type-tag'>[Retake / Improvement]</span>" if is_extra else ""

        html += "<h2>{}{}{}</h2>".format(exam_name_parsed, type_tag, date_str)

        if r.get('Subjects'):
            html += "<table><thead><tr>"
            html += "<th style='width:120px; text-align:left;'>Course Code</th>"
            html += "<th style='text-align:left;'>Course Title</th>"
            html += "<th style='width:70px;'>Grade</th>"
            html += "<th style='width:70px;'>GP</th>"
            html += "</tr></thead><tbody>"
            for s in r['Subjects']:
                html += "<tr><td class='col-code'>{}</td><td>{}</td><td class='col-grade'>{}</td><td class='col-gp'>{}</td></tr>".format(
                    s.get('code', '-'), s['name'], s['grade'], s['gp']
                )
            html += "</tbody></table>"

        if not is_extra:
            res_val = r.get('Overall Result', '-')
            gpa_val = r.get('GPA', r.get('SGPA', '-'))
            cgpa_val = r.get('CGPA', '-')
            html += "<div class='summary-row'>Result: <b>{}</b> &nbsp;&nbsp; Semester GPA: <b>{}</b> &nbsp;&nbsp; Cumulative CGPA: <b>{}</b></div>".format(
                res_val, gpa_val, cgpa_val
            )

    html += "</div>"  # close report-block
    html += "</div></div>"  # close transcript-paper and cli-transcript-root
    return html
