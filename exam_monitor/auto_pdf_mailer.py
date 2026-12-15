import os
import sys
import json
import smtplib
import re
import threading
from datetime import datetime
# import pdfkit  # Moved inside function for fast-boot optimization
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart
from email.mime.application import MIMEApplication

# Module-level lock to prevent concurrent corruption of shared JSON state files.
# Both saved_profiles.json and v2_sync_tasks.json are read+written during
# multi-department parallel workflow runs, so all writes must be serialised.
_file_write_lock = threading.Lock()

# Dynamic Scraper Jitter Monkeypatch for Workflow Performance (Wave 10 Alignment)
import random
_orig_uniform = random.uniform
def _workflow_uniform(a, b):
    # Scale down safety & jitter delays <= 1.0s by 85% to accelerate automated monitor scans
    if b <= 1.0:
        return _orig_uniform(a * 0.15, b * 0.15)
    return _orig_uniform(a, b)
random.uniform = _workflow_uniform

# Add parent dir to path to import cli_scraper
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import cli_scraper as cs

# Department mapping to Github Secrets for Email Routing
DEPT_EMAIL_SECRETS = {
    "12": "CIVIL_HEAD_EMAIL", # Civil Engineering
    "13": "EEE_HEAD_EMAIL",   # EEE
    "14": "CSE_HEAD_EMAIL"    # CSE
}

def _is_fec_profile(profile_name, p_data):
    """Return True only when the profile belongs to Faridpur Engineering College."""
    col = (p_data.get("college") or "").strip().upper()
    if col:
        return col == "FEC"
    low = str(profile_name or "").strip().lower()
    return not any(low.startswith(p + " ") for p in ("mec", "niter", "sec", "simt", "stec"))


def identify_all_batches_for_exam(pro_id, exam_name, exam_id=None):
    """Find ALL saved profiles (FEC + non-FEC campuses) that have results for exam_id."""
    if not exam_id:
        return []

    profiles_path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "saved_profiles.json")
    if not os.path.exists(profiles_path):
        print("saved_profiles.json not found")
        return []

    try:
        with open(profiles_path, "r") as f:
            profiles = json.load(f)
    except Exception as e:
        print(f"Error loading profiles: {e}")
        return []

    candidates = {
        p_name: p_data for p_name, p_data in profiles.items()
        if str(p_data.get("pro_id")) == str(pro_id) and len(p_data.get("regs", [])) > 0
    }
    if not candidates:
        return []

    print(f"Probing {len(candidates)} profiles to identify target batches for Exam {exam_id}...")
    cs.fetch_programs_and_sessions()

    sorted_candidates = sorted(candidates.items(), key=lambda x: int(x[1].get('sess_id', 0)), reverse=True)
    matched = []
    for p_name, p_data in sorted_candidates:
        sess_id = str(p_data.get("sess_id"))
        regs_raw = p_data.get("regs", [])
        is_provisional = bool(p_data.get("is_provisional"))
        std_regs = [str(r[0]) if isinstance(r, (list, tuple)) else str(r) for r in regs_raw]
        max_samples = len(std_regs) if is_provisional else 15
        step = max(1, len(std_regs) // max_samples)
        samples = std_regs[::step][:max_samples]
        target_col = "all" if _is_fec_profile(p_name, p_data) else (p_data.get("college") or "all")

        for test_reg in samples:
            res_data, success = cs.fetch_student_result(test_reg, pro_id, sess_id, exam_id, target_college=target_col)
            if success and isinstance(res_data, dict):
                has_subjects = len(res_data.get('Subjects', [])) >= 4
                has_gpa_or_result = (res_data.get('GPA') not in ('-', None, '')) or (res_data.get('Overall Result') not in ('-', 'Unknown', None, ''))
                if has_subjects or has_gpa_or_result:
                    print(f"Empirical Match! Profile '{p_name}' owns this exam.")
                    matched.append((p_name, p_data))
                    break

    if not matched:
        print("Empirical probe failed. No profiles contain results for this exam.")
    return matched


def identify_batch_for_exam(pro_id, exam_name, exam_id=None):
    """Backwards-compatible single-match wrapper around identify_all_batches_for_exam."""
    matches = identify_all_batches_for_exam(pro_id, exam_name, exam_id=exam_id)
    return matches[0] if matches else (None, None)


def send_pdf_email(dept_name, pro_id, exam_name, pdf_bytes, profile_name, extra_attachments=None):
    smtp_user = os.getenv("EMAIL_USER")
    smtp_pass = os.getenv("EMAIL_PASS")
    admin_receiver = os.getenv("RECEIVER_EMAIL")
    
    head_secret_key = DEPT_EMAIL_SECRETS.get(str(pro_id))
    head_email = os.getenv(head_secret_key) if head_secret_key else None

    if not smtp_user or not smtp_pass or not admin_receiver:
        print("Missing basic SMTP credentials. Cannot send PDF email.")
        return

    subject = f"📊 Official Exam Results: {exam_name}"
    
    body = f"Please find the automated academic results batch report attached.\n\n"
    body += f"Department: {dept_name}\n"
    body += f"Examination: {exam_name}\n"
    body += f"Discovered Batch Profile: {profile_name}\n\n"
    body += "🌐 Quick Access Dashboards:\n"
    body += "• Result Finder: https://fec-result-finder.streamlit.app/\n"
    body += "• Academic Analytics: https://fec-result-analytics.streamlit.app/\n\n"
    body += "This is an automated delivery from the Result Finder monitoring system."
    
    msg = MIMEMultipart()
    msg['From'] = smtp_user
    
    recipients = [admin_receiver]
    if head_email:
        recipients.append(head_email)
    msg['To'] = ", ".join(recipients)
    msg['Subject'] = subject
    
    msg.attach(MIMEText(body, 'plain'))
    
    # Attach PDF
    pdf_attachment = MIMEApplication(pdf_bytes, _subtype="pdf")
    pdf_attachment.add_header('Content-Disposition', 'attachment', filename=f"{profile_name.replace(' ', '_')}_Results.pdf")
    msg.attach(pdf_attachment)

    for att_name, att_bytes in (extra_attachments or []):
        if att_bytes:
            extra_part = MIMEApplication(att_bytes, _subtype="pdf")
            extra_part.add_header('Content-Disposition', 'attachment', filename=att_name)
            msg.attach(extra_part)

    try:
        server = smtplib.SMTP_SSL('smtp.gmail.com', 465)
        server.login(smtp_user, smtp_pass)
        server.send_message(msg, to_addrs=recipients)
        server.quit()
        print(f"✅ PDF Report sent successfully to {', '.join(recipients)}")
    except Exception as e:
        print(f"❌ Failed to send PDF email: {e}")

# Pre-compiled pattern: captures a department prefix (letters/dots/spaces) and a
# trailing batch number, tolerating any common separators (space, dash, underscore).
_PROFILE_NAME_PAT = re.compile(
    r'^([A-Za-z][A-Za-z.\s]*)\s*[-_]?\s*(\d+)',
    re.IGNORECASE
)

def _parse_profile_parts(name):
    """Return (dept_prefix_str, batch_int) or (None, None) if the name cannot be parsed.

    Handles all common naming formats, e.g.:
        'CSE 15'   -> ('cse', 15)
        'CSE-15'   -> ('cse', 15)
        'EEE_13'   -> ('eee', 13)
        'B.Sc CSE 15' -> ('bsccse', 15)   (dots/spaces stripped from prefix)
    """
    m = _PROFILE_NAME_PAT.match(name.strip())
    if not m:
        return None, None
    # Normalise dept prefix: lower-case, strip dots and internal spaces
    dept = re.sub(r'[^a-z]', '', m.group(1).lower())
    try:
        return dept, int(m.group(2))
    except ValueError:
        return None, None


def _get_senior_profiles_json(profiles, profile_name):
    """Find senior batch profiles from saved_profiles.json (same dept, lower batch#).

    Uses regex-based name parsing so profile names like 'CSE 15', 'CSE-15',
    'EEE_13', or 'B.Sc CSE 15' are all matched correctly regardless of the
    separator or prefix casing used when the profile was created.
    """
    dept_prefix, batch_num = _parse_profile_parts(profile_name)
    if dept_prefix is None:
        print(f"  [Readd] Could not parse department/batch from profile name '{profile_name}'. Skipping senior search.")
        return {}

    senior = {}
    for p_name, p_data in profiles.items():
        p_dept, p_batch = _parse_profile_parts(p_name)
        if p_dept == dept_prefix and p_batch is not None and p_batch < batch_num:
            senior[p_name] = p_data
    return senior


def detect_readds_main_branch(profiles, profile_name, pro_id, exam_id, existing_results):
    """
    Readd detection using subject-overlap fingerprinting.
    Scans senior batch students against the exam. A student is a genuine readd
    only if their subjects significantly overlap with the regular batch's courses.
    This filters out seniors who only took retake/improvement exams.
    """
    # --- Step 1: Build reference subject fingerprint from regular batch ---
    subject_freq = {}
    valid_student_count = 0
    for r in existing_results:
        subjects = r.get('Subjects', [])
        if len(subjects) >= 4:
            valid_student_count += 1
            for s in subjects:
                code = s.get('code', '').strip()
                if code:
                    subject_freq[code] = subject_freq.get(code, 0) + 1

    if valid_student_count == 0:
        print("  [Readd] Regular students have no subject breakdown yet (preliminary results mode).")
        reference_codes = set()
    else:
        # Reference = subject codes taken by >=30% of valid regular students
        min_freq = max(1, valid_student_count * 0.3)
        reference_codes = {code for code, count in subject_freq.items() if count >= min_freq}
        print(f"  [Readd] Reference fingerprint: {len(reference_codes)} subjects from {valid_student_count} regular students")

    # --- Step 2: Collect existing reg numbers ---
    existing_regs = set()
    p_data = profiles.get(profile_name, {})
    for r in p_data.get("regs", []):
        existing_regs.add(int(r[0]) if isinstance(r, list) else int(r))
    for res in existing_results:
        existing_regs.add(int(res.get('Registration No', res.get('Reg', 0))))

    # --- Step 3: Find & scan senior profiles ---
    senior_profiles = _get_senior_profiles_json(profiles, profile_name)
    if not senior_profiles:
        print(f"  [Readd] No senior batch profiles found for '{profile_name}'.")
        return [], []

    print(f"  [Readd] Scanning {len(senior_profiles)} senior profile(s): "
          f"{', '.join(sorted(senior_profiles.keys()))}")

    scan_tasks = []
    reg_to_source = {}
    for sp_name, sp_data in senior_profiles.items():
        for r in sp_data.get("regs", []):
            if isinstance(r, list):
                reg, sid = int(r[0]), str(r[1])
            else:
                reg, sid = int(r), str(sp_data.get("sess_id", "AUTO"))
            if reg not in existing_regs:
                scan_tasks.append((reg, sid, str(exam_id)))
                reg_to_source[reg] = sp_name
                existing_regs.add(reg)

    if not scan_tasks:
        print("  [Readd] All senior students already accounted for.")
        return [], []

    print(f"  [Readd] Probing {len(scan_tasks)} senior students against exam {exam_id}...")
    readd_results = cs.run_batch_scan_engine(
        tasks=scan_tasks, pro_id=pro_id, exam_id=exam_id,
        target_college="all", num_threads=10
    )

    # --- Step 4: Subject-overlap ghost filter ---
    # A genuine readd takes the SAME courses as the regular batch (high overlap).
    # A retake/improvement student takes DIFFERENT or FEWER courses (low overlap).
    filtered_readds = []
    for r in readd_results:
        reg = r.get('Registration No', r.get('Reg', '?'))
        name = r.get('Name', 'Unknown')
        subjects = r.get('Subjects', [])

        if reference_codes:
            if len(subjects) < 4:
                continue

            candidate_codes = {s.get('code', '').strip() for s in subjects if s.get('code', '').strip()}
            overlap = candidate_codes & reference_codes
            overlap_ratio = len(overlap) / len(reference_codes) if reference_codes else 0

            if overlap_ratio >= 0.5:
                filtered_readds.append(r)
                print(f"    [READD] {name} ({reg}) - {len(overlap)}/{len(reference_codes)} subject overlap ({overlap_ratio:.0%})")
            else:
                print(f"    [GHOST] {name} ({reg}) - {len(overlap)}/{len(reference_codes)} subject overlap ({overlap_ratio:.0%}) -> skipped")
        else:
            # Course grades pending: accept senior students with confirmed GPA or overall status in main exam
            has_valid = (r.get('GPA') not in ('-', None, '')) or (r.get('Overall Result') not in ('-', 'Unknown', None, ''))
            if has_valid:
                filtered_readds.append(r)
                print(f"    [READD-PRELIMINARY] {name} ({reg}) - confirmed in main exam (grades pending)")

    if not filtered_readds:
        print("  [Readd] No genuine readd students detected.")
        return [], []

    # --- Step 5: Persist readds into saved_profiles.json ---
    readd_info = []
    for res in filtered_readds:
        reg = int(res.get('Registration No', res.get('Reg', 0)))
        name = str(res.get('Name', res.get('Student Name', 'Unknown')))
        sess_id = str(res.get('_sess_id', 'AUTO'))
        source = reg_to_source.get(reg, 'unknown')

        profiles[profile_name].setdefault("regs", []).append([reg, sess_id, name])
        readd_info.append({'reg_no': reg, 'name': name, 'source': source})

    profiles_path = os.path.join(
        os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
        "saved_profiles.json"
    )
    try:
        # Serialise the write so concurrent department runs cannot clobber each other.
        with _file_write_lock:
            with open(profiles_path, "w") as f:
                json.dump(profiles, f, indent=2)
        print(f"  [Readd] Persisted {len(readd_info)} readd(s) to saved_profiles.json.")
    except Exception as e:
        print(f"  [Readd] WARNING: Failed to persist readds: {e}")

    return filtered_readds, readd_info



PENDING_GRADES_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'pending_grades.json')


def _mark_exam_grade_pending(pro_id, exam_id, exam_name, profile_name):
    # Write an entry to pending_grades.json so the cron re-checks this exam
    # each cycle until DUCMC publishes individual subject grades.
    entry = {
        'pro_id':       str(pro_id),
        'exam_id':      str(exam_id),
        'exam_name':    exam_name,
        'profile_name': profile_name,
        'added_at':     datetime.utcnow().isoformat(),
    }
    with _file_write_lock:
        data = {}
        if os.path.exists(PENDING_GRADES_FILE):
            try:
                with open(PENDING_GRADES_FILE, 'r') as f:
                    data = json.load(f)
            except Exception:
                data = {}
        data[f"{exam_id}_{profile_name}"] = entry
        with open(PENDING_GRADES_FILE, 'w') as f:
            json.dump(data, f, indent=4)
    print(f'  [GradePending] Exam {exam_id} ({profile_name}) marked for deferred grade backfill.')


def backfill_grades(exam_key):
    # Re-scan a pending exam and queue a grade_backfill sync task for v2.
    # Called from monitor.py when the probe confirms grades are now available.
    # Does NOT re-send PDF or notify dept heads.
    # Returns True if grades were found and the sync task was queued.
    if not os.path.exists(PENDING_GRADES_FILE):
        return False
    try:
        with open(PENDING_GRADES_FILE, 'r') as f:
            pending = json.load(f)
    except Exception:
        return False

    entry = pending.get(str(exam_key))
    if not entry:
        return False

    pro_id       = entry['pro_id']
    exam_id      = entry.get('exam_id', str(exam_key))
    exam_name    = entry['exam_name']
    profile_name = entry['profile_name']

    profiles_path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'saved_profiles.json')
    try:
        with open(profiles_path, 'r') as f:
            profiles = json.load(f)
    except Exception as e:
        print(f'  [GradeBackfill] Cannot load saved_profiles.json: {e}')
        return False

    p_data = profiles.get(profile_name)
    if not p_data:
        print(f'  [GradeBackfill] Profile not found: {profile_name}')
        return False

    regs_raw = p_data.get('regs', [])
    sess_id  = p_data.get('sess_id')
    tasks = []
    for item in regs_raw:
        if isinstance(item, list):
            tasks.append((int(item[0]), str(item[1]), str(exam_id)))
        else:
            tasks.append((int(item), str(sess_id), str(exam_id)))

    if not tasks:
        return False

    print(f'  [GradeBackfill] Scanning {len(tasks)} students for grades on exam {exam_id}...')
    cs.fetch_programs_and_sessions()
    results = cs.run_batch_scan_engine(
        tasks=tasks, pro_id=pro_id, exam_id=exam_id,
        target_college='all', num_threads=10
    )

    if not results:
        print('  [GradeBackfill] No results returned.')
        return False

    students_with_grades = sum(1 for r in results if r.get('Subjects'))
    if students_with_grades == 0:
        print(f'  [GradeBackfill] Grades still not published for exam {exam_id}.')
        return False

    print(f'  [GradeBackfill] {students_with_grades} students have grades. Queuing backfill sync.')

    sync_file = 'v2_sync_tasks.json'
    task_data = {
        'task_type':      'grade_backfill',
        'pro_id':         pro_id,
        'exam_id':        exam_id,
        'exam_name':      exam_name,
        'profile_name':   profile_name,
        'was_provisional': False,
        'found_names':    {},
    }
    with _file_write_lock:
        existing_tasks = []
        if os.path.exists(sync_file):
            try:
                with open(sync_file, 'r') as f:
                    existing_tasks = json.load(f)
            except Exception:
                existing_tasks = []
        existing_tasks.append(task_data)
        with open(sync_file, 'w') as f:
            json.dump(existing_tasks, f)

    # Remove from pending
    del pending[str(exam_key)]
    with _file_write_lock:
        with open(PENDING_GRADES_FILE, 'w') as f:
            json.dump(pending, f, indent=4)
    print(f'  [GradeBackfill] {exam_key} removed from pending_grades.json.')
    return True


def _process_single_profile(pro_id, dept_name, exam_id, exam_name, profile_name, p_data, defer_email=False):
    is_fec = _is_fec_profile(profile_name, p_data)
    target_college = "all" if is_fec else (p_data.get("college") or "all")
    print(f"Target Profile Locked: {profile_name} (college={p_data.get('college', 'FEC')}, email_head={is_fec})")
    
    regs_raw = p_data.get("regs", [])
    if not regs_raw:
        print("Profile has no students.")
        return False
        
    tasks = []
    sess_id = p_data.get("sess_id")
    for item in regs_raw:
        if isinstance(item, list):
            tasks.append((int(item[0]), str(item[1]), str(exam_id)))
        else:
            tasks.append((int(item), str(sess_id), str(exam_id)))
            
    print(f"Firing up CLI Scraper Engine for {len(tasks)} students...")
    # Initialize the CLI scraper sessions so it has cookies
    cs.fetch_programs_and_sessions()
    
    results = cs.run_batch_scan_engine(
        tasks=tasks,
        pro_id=pro_id,
        exam_id=exam_id,
        target_college=target_college,
        num_threads=10
    )
    
    if not results:
        print("Scraper yielded no valid results. It might still be uploading.")
        return False
        
    # Filter results to participating students (have subjects OR published GPA/Result)
    results = [
        r for r in results
        if (r.get('Subjects') and len(r['Subjects']) > 0)
        or (r.get('GPA') not in ('-', None, ''))
        or (r.get('Overall Result') not in ('-', 'Unknown', None, ''))
    ]
    
    print(f"Filtered to {len(results)} participating students.")

    # Detect gradeless results: if no student has Subjects, DUCMC hasnt published grades yet.
    # We still run the full pipeline (PDF + dept head email + v2 sync for GPA/CGPA),
    # but mark the exam for a later grade-only backfill.
    _grades_available = any(r.get("Subjects") for r in results)

    profiles_path = os.path.join(
        os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
        "saved_profiles.json"
    )

    # --- Provisional → Main Batch Promotion (name resolution + absent archiving) ---
    # Only runs when the matched profile is currently provisional.
    if p_data.get("is_provisional"):
        # Build reg→name map from portal results
        name_map = {
            int(r.get('Registration No', r.get('Reg', 0))): str(r.get('Name', r.get('Student Name', 'Unknown')))
            for r in results
            if int(r.get('Registration No', r.get('Reg', 0))) > 0
        }
        found_reg_set = set(name_map.keys())

        # Separate the provisional roster into found vs absent
        found_regs, archived_regs = [], []
        for item in p_data.get("regs", []):
            reg = int(item[0]) if isinstance(item, list) else int(item)
            sess = str(item[1]) if isinstance(item, list) else str(sess_id)
            if reg in found_reg_set:
                found_regs.append([reg, sess, name_map[reg]])
            else:
                archived_regs.append([reg, sess, "Unknown"])

        # Carry forward any already-archived regs from previous partial runs
        archived_regs = p_data.get("archived_regs", []) + archived_regs

        print(f"  [Promotion] Found {len(found_regs)} students, archiving {len(archived_regs)} absent regs.")

        with _file_write_lock:
            with open(profiles_path, "r") as f:
                all_profiles_fresh = json.load(f)
            all_profiles_fresh[profile_name]["regs"] = found_regs
            all_profiles_fresh[profile_name]["archived_regs"] = archived_regs
            all_profiles_fresh[profile_name]["is_provisional"] = False
            with open(profiles_path, "w") as f:
                json.dump(all_profiles_fresh, f, indent=2)
            # Refresh local reference so readd detection uses updated roster
            all_profiles = all_profiles_fresh
        print(f"  [Promotion] '{profile_name}' promoted in saved_profiles.json with real student names.")

    # --- Readd Detection Phase (Subject-Overlap Fingerprinting) ---
    # (all_profiles already loaded above — reuse it; read fresh only if not provisional path)
    if not p_data.get("is_provisional"):
        with open(profiles_path, "r") as f:
            all_profiles = json.load(f)
        
    readd_results, readd_info = detect_readds_main_branch(
        all_profiles, profile_name, pro_id, exam_id, results
    )
    if readd_results:
        results.extend(readd_results)
        print(f"  [Readd] {len(readd_results)} readd student(s) merged into report.")

    pdf_bytes = None
    if is_fec:
        print("Generating Printable Thesis HTML format...")
        # Inject profile_name into title so it appears nicely in the central PDF rendering engine
        full_title = f"Department: {dept_name} | Exam: {exam_name} | Target Batch: {profile_name}"
        html_report = cs.generate_html_report(results, full_title, pro_id=pro_id, sess_id=sess_id)
        
        import pdfkit  # Defer import for fast-boot optimization
        print("📄 Rendering HTML to PDF Format...")
        try:
            # options to ensure CSS renders correctly and fits the page
            options = {
                'page-height': '5000mm', # Force continuous one-page scroll
                'page-width': '230mm',  # Slightly wider for aesthetics
                'margin-top': '0mm',
                'margin-right': '0mm',
                'margin-bottom': '0mm',
                'margin-left': '0mm',
                'encoding': "UTF-8",
                'enable-local-file-access': None,
                'quiet': ''
            }
            pdf_bytes = pdfkit.from_string(html_report, False, options=options)
        except Exception as e:
            print(f"PDF Generation failed: {e}")
            return False if not defer_email else {"ok": False}
            
        if not defer_email:
            print("Dispatching PDF via Secure Email...")
            send_pdf_email(dept_name, pro_id, exam_name, pdf_bytes, profile_name)
    else:
        print(f"Skipping PDF email for non-FEC campus '{profile_name}' (syncing to v2 DB only).")
    
    # Mark for deferred grade backfill if subject grades were absent at scan time.
    if not _grades_available:
        _mark_exam_grade_pending(pro_id, exam_id, exam_name, profile_name)

    # --- ADDED FOR V2 SYNC CROSS-BRANCH WORKFLOW ---
    sync_file = "v2_sync_tasks.json"
    # Pass found_names so v2_auto_sync can update student names in DB without rescanning
    found_names = {
        int(r.get('Registration No', r.get('Reg', 0))): str(r.get('Name', r.get('Student Name', 'Unknown')))
        for r in results
        if int(r.get('Registration No', r.get('Reg', 0))) > 0
    } if p_data.get("is_provisional") else {}
    task_data = {
        "pro_id": pro_id,
        "exam_id": exam_id,
        "exam_name": exam_name,
        "profile_name": profile_name,
        "was_provisional": bool(p_data.get("is_provisional")),
        "found_names": found_names,  # reg_no(str) → name, for v2 DB name update
    }
    
    try:
        # Serialise the read-modify-write so parallel department workflow jobs
        # cannot interleave and produce a truncated or duplicate sync task list.
        with _file_write_lock:
            existing_tasks = []
            if os.path.exists(sync_file):
                with open(sync_file, "r") as f:
                    existing_tasks = json.load(f)
            existing_tasks.append(task_data)
            with open(sync_file, "w") as f:
                json.dump(existing_tasks, f)
        print("Sync task queued for v2 analytics database.")
    except Exception as e:
        print(f"Failed to queue sync task: {e}")
    # -----------------------------------------------

    if defer_email:
        return {
            "ok": True,
            "is_fec": is_fec,
            "profile_name": profile_name,
            "college": (p_data.get("college") or ("FEC" if is_fec else "UNKNOWN")).upper(),
            "results": results,
            "pdf_bytes": pdf_bytes,
        }
    return True


def process_and_mail(pro_id, dept_name, exam_id, exam_name):
    print(f"\n--- Initiating Auto-Scan Flow for {exam_name} ---")
    matches = identify_all_batches_for_exam(pro_id, exam_name, exam_id=exam_id)
    if not matches:
        print(f"No matching automated batch profile found for {exam_name}.")
        return False

    outcomes = []
    for profile_name, p_data in matches:
        res = _process_single_profile(pro_id, dept_name, exam_id, exam_name, profile_name, p_data, defer_email=True)
        if isinstance(res, dict) and res.get("ok"):
            outcomes.append(res)

    if not outcomes:
        return False

    combined_pool = []
    for item in outcomes:
        col = item["college"]
        for r in item.get("results", []):
            row_copy = dict(r)
            if not row_copy.get("College"):
                row_copy["_college"] = col
            combined_pool.append(row_copy)

    distinct_campuses = {
        (cs.college_to_initials(r.get("College", "")) if r.get("College") else r.get("_college", ""))
        for r in combined_pool
    } - {"", "?"}

    comp_pdf = None
    if len(distinct_campuses) >= 2 and any(o["is_fec"] for o in outcomes):
        try:
            import pdfkit
            comp_title = f"Department: {dept_name} | Exam: {exam_name}"
            comp_html = cs.generate_all_campus_comparison_report(combined_pool, comp_title, focus_college="FEC")
            comp_pdf = pdfkit.from_string(comp_html, False, options={
                'page-size': 'A4', 'margin-top': '8mm', 'margin-right': '8mm',
                'margin-bottom': '8mm', 'margin-left': '8mm', 'encoding': "UTF-8", 'quiet': ''
            })
        except Exception as exc:
            print(f"All-Campus Comparison PDF generation failed: {exc}")

    for item in outcomes:
        if item["is_fec"] and item.get("pdf_bytes"):
            extra = []
            if comp_pdf:
                extra.append((f"AllCampus_{item['profile_name'].replace(' ', '_')}_Comparison_Hierarchy.pdf", comp_pdf))
            print(f"Dispatching PDF(s) for '{item['profile_name']}' via Secure Email...")
            send_pdf_email(dept_name, pro_id, exam_name, item["pdf_bytes"], item["profile_name"], extra_attachments=extra)

    return True

if __name__ == "__main__":
    # Backfill runner: called by exam_monitor.yml when grades_ready=true.
    # Usage: python auto_pdf_mailer.py --backfill 1898,1762
    import sys
    if "--backfill" in sys.argv:
        idx = sys.argv.index("--backfill")
        ids_str = os.getenv("READY_IDS", "")
        if idx + 1 < len(sys.argv):
            ids_str = sys.argv[idx + 1]
        for eid in ids_str.split(","):
            eid = eid.strip()
            if eid:
                print(f"[Backfill] Processing exam {eid}...")
                backfill_grades(eid)
# Force trigger - Clean version v2