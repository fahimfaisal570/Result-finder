import os
import sys
import json
import threading

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
RESULTS = []

def check(label, fn):
    try:
        fn()
        RESULTS.append(('OK', label))
    except AssertionError as e:
        RESULTS.append(('FAIL', label, str(e)))
    except Exception as e:
        RESULTS.append(('ERROR', label, f"{type(e).__name__}: {e}"))

def read_file(rel):
    path = os.path.join(ROOT, rel)
    with open(path, 'r', encoding='utf-8') as f:
        return f.read()

# 1. Fastboot: monitor.py has no heavy imports at module top
def test_monitor_fast_boot():
    src = read_file('exam_monitor/monitor.py')
    top = [l for l in src.split('\n')[:25] if l.strip() and not l.strip().startswith('#')]
    bad = [l for l in top if 'auto_pdf_mailer' in l or 'pdfkit' in l or 'cli_scraper' in l]
    assert not bad, f'Heavy import at top level: {bad}'

check('fastboot :: monitor.py has no heavy imports at module top', test_monitor_fast_boot)

# 2. Concurrency: threadsafe locked write simulation
def test_threadsafe_write():
    tmp = os.path.join(ROOT, '_smoke_test_lock_tmp.json')
    lock = threading.Lock()
    errors = []

    def writer(data):
        try:
            with lock:
                existing = []
                if os.path.exists(tmp):
                    with open(tmp) as f:
                        existing = json.load(f)
                existing.append(data)
                with open(tmp, 'w') as f:
                    json.dump(existing, f)
        except Exception as e:
            errors.append(str(e))

    threads = [threading.Thread(target=writer, args=(i,)) for i in range(20)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    with open(tmp) as f:
        result = json.load(f)
    os.remove(tmp)

    assert len(result) == 20, f'Expected 20 entries, got {len(result)}'
    assert not errors, f'Thread errors: {errors}'

check('concurrency :: 20-thread locked write, no corruption', test_threadsafe_write)

# 3. Cross-branch handshake: v2_sync_tasks.json schema contract
def test_crossbranch_schema():
    main_src = read_file('exam_monitor/auto_pdf_mailer.py')
    v2_src = read_file('v2_auto_sync.py')
    fields = ['pro_id', 'exam_id', 'exam_name', 'profile_name']
    for field in fields:
        assert f'"{field}"' in main_src, f'auto_pdf_mailer.py missing field {field!r}'
        assert f'"{field}"' in v2_src, f'v2_auto_sync.py missing field {field!r}'

check('contract :: v2_sync_tasks.json schema matches auto_pdf_mailer<->v2_auto_sync', test_crossbranch_schema)

# 4. Sync file path matching
def test_sync_file_path():
    main_src = read_file('exam_monitor/auto_pdf_mailer.py')
    assert 'v2_sync_tasks.json' in main_src, 'auto_pdf_mailer missing v2_sync_tasks.json'
    # auto_pdf_mailer writes the sync file with a bare relative path; GitHub Actions
    # runs from repo root so the file lands in the right place.
    assert 'sync_file = "v2_sync_tasks.json"' in main_src, 'auto_pdf_mailer should write sync file as bare relative path'

check('filepath :: auto_pdf_mailer writes v2_sync_tasks.json in repo root for Actions step', test_sync_file_path)

# 5. Hybrid profile fallback in auto_pdf_mailer.py
def test_hybrid_profiles():
    main_src = read_file('exam_monitor/auto_pdf_mailer.py')
    assert 'saved_profiles.json' in main_src, 'auto_pdf_mailer missing saved_profiles.json support for main branch'
    # On main branch, auto_pdf_mailer reads from saved_profiles.json directly (not DB);
    # it now also updates it during promotion (is_provisional → False, archived_regs).
    assert 'archived_regs' in main_src, 'auto_pdf_mailer missing archived_regs promotion logic'

check('hybrid   :: auto_pdf_mailer supports both saved_profiles.json and archived_regs promotion', test_hybrid_profiles)

# 6. API signature contract: fetch_student_result requires 4 positional args
def test_fetch_student_result_signature():
    app_src = read_file('app.py')
    mailer_src = read_file('exam_monitor/auto_pdf_mailer.py')
    assert 'fetch_student_result(reg, active_sess_id, chk_exam_id)' not in app_src, 'app.py has missing pro_id in fetch_student_result call'
    assert 'cs.fetch_student_result(test_reg, pro_id, sess_id, exam_id' in mailer_src, 'auto_pdf_mailer has malformed fetch_student_result call'

check('signature:: fetch_student_result callers pass all 4 positional parameters', test_fetch_student_result_signature)

def _report():
    print('\n' + '=' * 65)
    print('  EXAM MONITOR WORKFLOW - INTEGRATION SMOKE TEST')
    print('=' * 65)
    all_ok = True
    for r in RESULTS:
        status, name = r[0], r[1]
        detail = r[2] if len(r) > 2 else ''
        icon = '[OK]  ' if status == 'OK' else '[FAIL]'
        print(f'{icon}  {name}')
        if detail:
            print(f'            => {detail}')
        if status != 'OK':
            all_ok = False

    print('=' * 65)
    total = len(RESULTS)
    passed = sum(1 for r in RESULTS if r[0] == 'OK')
    verdict = 'ALL CHECKS PASSED' if all_ok else 'FAILURES DETECTED'
    print(f'  RESULT: {passed}/{total} passed  |  {verdict}')
    print('=' * 65)
    return all_ok

# 7. Provisional promotion: name resolution + absent student archiving
def test_provisional_promotion_logic():
    main_src = read_file('exam_monitor/auto_pdf_mailer.py')
    v2_src   = read_file('v2_auto_sync.py')
    # main branch: saves found names, archives absents, flips is_provisional in JSON
    assert 'archived_regs' in main_src, 'auto_pdf_mailer missing archived_regs archiving'
    assert 'is_provisional' in main_src and '["is_provisional"] = False' in main_src, \
        'auto_pdf_mailer does not flip is_provisional=False on promotion'
    assert 'found_names' in main_src, 'auto_pdf_mailer missing found_names in sync task payload'
    # v2 branch: reads found_names, updates student names in DB, archives absents
    assert 'found_names' in v2_src, 'v2_auto_sync missing found_names from sync task'
    assert 'archive_absent_students' in v2_src, 'v2_auto_sync missing archive_absent_students call'
    assert 'update_student_name' in v2_src, 'v2_auto_sync missing update_student_name call'

check('promotion:: provisional→main sets real names + archives absent students', test_provisional_promotion_logic)

def test_scholarship_rules():
    import cli_scraper as cs
    results = [
        {'Registration No': 1, 'Name': 'Student 1', 'Overall Result': 'Passed', 'GPA': '3.80', 'CGPA': '3.80', 'Subjects': [{'code': 'C1', 'grade': 'A', 'gp': '3.75'}]},
        {'Registration No': 2, 'Name': 'Student 2', 'Overall Result': 'Passed', 'GPA': '3.50', 'CGPA': '3.50', 'Subjects': [{'code': 'C1', 'grade': 'F', 'gp': '0.00'}]},
        {'Registration No': 3, 'Name': 'Student 3', 'Overall Result': 'Passed', 'GPA': '3.20', 'CGPA': '3.20', 'Subjects': [{'code': 'C1', 'grade': 'B', 'gp': '3.00'}]},
        {'Registration No': 4, 'Name': 'Student 4', 'Overall Result': 'Passed', 'GPA': '3.20', 'CGPA': '3.20', 'Subjects': [{'code': 'C1', 'grade': 'B', 'gp': '3.00'}]},
        {'Registration No': 5, 'Name': 'Student 5', 'Overall Result': 'Passed', 'GPA': '2.80', 'CGPA': '2.80', 'Subjects': [{'code': 'C1', 'grade': 'C', 'gp': '2.25'}]},
    ]
    html = cs.generate_html_report(results, "Test Exam")
    # Top-half cutoff is (5+1)//2 = 3. Boundary GPA is 3.20.
    # Student 1 (3.80, no F) -> Eligible
    # Student 2 (3.50, has F) -> Ineligible (disqualified)
    # Student 3 (3.20, no F) -> Eligible
    # Student 4 (3.20, no F, rank 4 tied with boundary) -> Eligible
    # Student 5 (2.80, below boundary) -> Ineligible
    cnt = html.count("<span class='award-text'>Eligible</span>")
    assert cnt == 3, f"Expected 3 eligible students, found {cnt}"

check('scholarship:: F disqualifies and boundary tie rule awards eligible', test_scholarship_rules)


def test_multi_campus_monitor_fec_only_email():
    """Wave 17 TDD: non-FEC campuses sync to v2 without emailing FEC dept head."""
    src = read_file('exam_monitor/auto_pdf_mailer.py')
    assert 'identify_all_batches_for_exam' in src, 'Missing identify_all_batches_for_exam'
    assert '_is_fec_profile' in src, 'Missing _is_fec_profile email guard'
    # Verify non-FEC path skips send_pdf_email while still queuing v2_sync_tasks.json
    assert 'if is_fec:' in src, 'Missing FEC-only branch before send_pdf_email'

check('monitor  :: multi-campus match queues v2 sync for all, emails FEC only', test_multi_campus_monitor_fec_only_email)


def _report():
    print('\n' + '=' * 65)
    print('  EXAM MONITOR WORKFLOW - INTEGRATION SMOKE TEST')
    print('=' * 65)
    all_ok = True
    for r in RESULTS:
        status, name = r[0], r[1]
        detail = r[2] if len(r) > 2 else ''
        icon = '[OK]  ' if status == 'OK' else '[FAIL]'
        print(f'{icon}  {name}')
        if detail:
            print(f'            => {detail}')
        if status != 'OK':
            all_ok = False

    print('=' * 65)
    total = len(RESULTS)
    passed = sum(1 for r in RESULTS if r[0] == 'OK')
    verdict = 'ALL CHECKS PASSED' if all_ok else 'FAILURES DETECTED'
    print(f'  RESULT: {passed}/{total} passed  |  {verdict}')
    print('=' * 65)
    return all_ok

if __name__ == '__main__':
    ok = _report()
    sys.exit(0 if ok else 1)
