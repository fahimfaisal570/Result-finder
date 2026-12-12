import os
import json
import tempfile
import cli_scraper as cs
import smtplib
import database as db
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart
SYNC_FILE = os.getenv("SYNC_FILE_PATH", os.path.join(tempfile.gettempdir(), "v2_sync_tasks.json"))

def detect_and_add_readds(profile_name, pro_id, exam_id, exam_name, existing_results):
    """
    After scanning the target batch, checks ALL senior batch profiles of the
    same department.  Any student found in a senior batch whose registration
    number is NOT already in the target profile AND who returns a valid result
    for this exam is treated as a readmitted (readd) student, IF their subjects overlap.

    Actions:
      1. Adds the readd student to the target profile's student roster.
      2. Saves the readd student's exam results to the analytics database.
      3. Returns a summary list for logging / notification.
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

    # Build set of regs already covered (profile roster + current results)
    existing_regs = db.get_profile_student_regs(profile_name)
    for res in existing_results:
        reg = int(res.get('Registration No', res.get('Reg', 0)))
        existing_regs.add(reg)

    # Find all senior batch profiles for same department
    senior_profiles = db.get_senior_batch_profiles(profile_name)
    if not senior_profiles:
        print(f"  [Readd] No senior batch profiles found for '{profile_name}'.")
        return []

    print(f"  [Readd] Scanning {len(senior_profiles)} senior profile(s): "
          f"{', '.join(sorted(senior_profiles.keys()))}")

    # Collect senior students not already in the target profile
    scan_tasks = []
    reg_to_source = {}
    for sp_name, sp_data in senior_profiles.items():
        for r in sp_data.get('regs', []):
            if isinstance(r, list):
                reg = int(r[0])
                sid = str(r[1])
            else:
                reg = int(r)
                sid = str(sp_data.get('sess_id', 'AUTO'))
            if reg not in existing_regs:
                scan_tasks.append((reg, sid, str(exam_id)))
                reg_to_source[reg] = sp_name
                existing_regs.add(reg)  # prevent cross-profile duplicates

    if not scan_tasks:
        print("  [Readd] All senior students already accounted for.")
        return []

    print(f"  [Readd] Probing {len(scan_tasks)} senior students against exam {exam_id}...")

    p_college = db.get_profiles().get(profile_name, {}).get("college", "all")
    readd_results = cs.run_batch_scan_engine(
        tasks=scan_tasks,
        pro_id=pro_id,
        exam_id=exam_id,
        target_college="all" if p_college == "FEC" else p_college,
        num_threads=10
    )

    # --- Step 4: Subject-overlap ghost filter ---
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

            candidate_subject_count = len(candidate_codes)
            reference_subject_count = len(reference_codes)
            subject_load_ratio = candidate_subject_count / reference_subject_count if reference_subject_count else 0

            if overlap_ratio >= 0.5 and subject_load_ratio >= 0.7:
                filtered_readds.append(r)
                print(f"    [READD] {name} ({reg}) - {len(overlap)}/{len(reference_codes)} subject overlap ({overlap_ratio:.0%})")
            else:
                print(f"    [IMPROVEMENT GUEST / GHOST] {name} ({reg}) - {candidate_subject_count}/{reference_subject_count} subjects ({subject_load_ratio:.0%} load), {overlap_ratio:.0%} overlap -> skipped")
        else:
            # Subjects pending: accept senior students with confirmed GPA or overall status in main exam
            has_valid = (r.get('GPA') not in ('-', None, '')) or (r.get('Overall Result') not in ('-', 'Unknown', None, ''))
            if has_valid:
                filtered_readds.append(r)
                print(f"    [READD-PRELIMINARY] {name} ({reg}) - confirmed in main exam (grades pending)")
    
    readd_results = filtered_readds

    if not readd_results:
        print("  [Readd] No readd students with valid results detected.")
        return []

    # --- Persist readd students ---
    readd_info = []
    for res in readd_results:
        reg = int(res.get('Registration No', res.get('Reg', 0)))
        name = str(res.get('Name', res.get('Student Name', 'Unknown')))
        sess_id = str(res.get('_sess_id', 'AUTO'))
        source = reg_to_source.get(reg, 'unknown')

        # 1. Add student to target profile roster
        db.upsert_student(profile_name, reg, name, sess_id)

        readd_info.append({
            'reg_no': reg,
            'name': name,
            'sess_id': sess_id,
            'source_profile': source,
        })
        print(f"    [READD] {name} ({reg}) <- from '{source}'")

    # 2. Save all readd exam results to analytics database
    db.save_exam_analytics_only(profile_name, exam_id, exam_name, readd_results)
    print(f"  [Readd] Saved {len(readd_results)} readd result(s) to analytics.")

    return readd_info



def _send_grade_backfill_email(exam_name, profile_name, count):
    # Email RECEIVER_EMAIL that deferred grades are now in the v2 DB.
    # Dept heads are NOT notified here.
    smtp_user = os.getenv('EMAIL_USER')
    smtp_pass = os.getenv('EMAIL_PASS')
    to_addr   = os.getenv('RECEIVER_EMAIL')
    if not smtp_user or not smtp_pass or not to_addr:
        print('  [GradeBackfill] Missing SMTP creds/RECEIVER_EMAIL - skipping notification.')
        return
    msg = MIMEMultipart()
    msg['From']    = smtp_user
    msg['To']      = to_addr
    msg['Subject'] = '[Result Finder] Grades Now Added: ' + exam_name
    body = (
        'The individual subject grades for the following exam have been '
        'published on the DUCMC portal and have now been added to the v2 '
        'analytics database.\n\n'
        'Exam:              ' + exam_name + '\n'
        'Profile:           ' + profile_name + '\n'
        'Students updated:  ' + str(count) + '\n\n'
        'Dashboard: https://fec-result-analytics.streamlit.app/\n\n'
        '(Silent automated notification - department heads were NOT contacted.)'
    )
    msg.attach(MIMEText(body, 'plain'))
    try:
        with smtplib.SMTP_SSL('smtp.gmail.com', 465) as server:
            server.login(smtp_user, smtp_pass)
            server.sendmail(smtp_user, [to_addr], msg.as_string())
        print('  [GradeBackfill] Notification sent to ' + to_addr + '.')
    except Exception as e:
        print('  [GradeBackfill] Email failed: ' + str(e))


def _handle_grade_backfill(task):
    # Write subject_grades for an exam previously synced without grades.
    # Does NOT touch exam_results, readd detection, or dept head emails.
    pro_id       = task['pro_id']
    exam_id      = task['exam_id']
    exam_name    = task['exam_name']
    profile_name = task['profile_name']

    profiles = db.get_profiles()
    if profile_name not in profiles:
        print('  [GradeBackfill] Profile not in DB - skipping: ' + profile_name)
        return

    p_data   = profiles[profile_name]
    regs_raw = p_data.get('regs', [])
    sess_id  = p_data.get('sess_id')

    scan_tasks = []
    for item in regs_raw:
        if isinstance(item, list):
            scan_tasks.append((int(item[0]), str(item[1]), str(exam_id)))
        else:
            scan_tasks.append((int(item), str(sess_id), str(exam_id)))

    if not scan_tasks:
        print('  [GradeBackfill] No students in profile - skipping: ' + profile_name)
        return

    print('  [GradeBackfill] Fetching grades for ' + str(len(scan_tasks)) + ' students (exam ' + str(exam_id) + ')...')
    cs.fetch_programs_and_sessions()
    results = cs.run_batch_scan_engine(
        tasks=scan_tasks, pro_id=pro_id, exam_id=exam_id,
        target_college='all', num_threads=10
    )

    if not results:
        print('  [GradeBackfill] No results returned - aborting.')
        return

    students_updated = 0
    for res in results:
        subjects = res.get('Subjects') or []
        if not subjects:
            continue
        reg_no = int(res.get('Registration No', res.get('Reg', 0)))
        _sess  = str(res.get('_sess_id', sess_id or 'AUTO'))
        # Ensure student row exists (covers readds added after initial sync)
        db.upsert_student(profile_name, reg_no, str(res.get('Name', 'Unknown')), _sess)
        db.upsert_subject_grades(profile_name, reg_no, exam_id, subjects,
                                 exam_name=exam_name, sess_id=_sess)
        students_updated += 1

    print('  [GradeBackfill] Updated subject_grades for ' + str(students_updated) + ' students.')
    _send_grade_backfill_email(exam_name, profile_name, students_updated)


def main():
    if not os.path.exists(SYNC_FILE):
        print(f"No sync file found at {SYNC_FILE}")
        return

    try:
        try:
            with open(SYNC_FILE, "r") as f:
                tasks_list = json.load(f)
        except Exception as e:
            print(f"Failed to load {SYNC_FILE}: {e}")
            return

        if not tasks_list:
            print("No tasks in sync file.")
            return

        print(f"Found {len(tasks_list)} sync task(s). Starting sync to database...")

        profiles = db.get_profiles()
        
        for task in tasks_list:
            if task.get('task_type') == 'grade_backfill':
                _handle_grade_backfill(task)
                continue

            pro_id = task.get("pro_id")
            exam_id = task.get("exam_id")
            exam_name = task.get("exam_name")
            profile_name = task.get("profile_name")
            
            print(f"\n--- Syncing {exam_name} for Profile: {profile_name} ---")
            
            if profile_name not in profiles:
                print(f"Error: Profile '{profile_name}' not found in database. Skipping.")
                continue
                
            p_data = profiles[profile_name]
            regs_raw = p_data.get("regs", [])
            if not regs_raw:
                print(f"Error: Profile '{profile_name}' has no registered students. Skipping.")
                continue
                
            sess_id = p_data.get("sess_id")
            scan_tasks = []
            for item in regs_raw:
                if isinstance(item, list):
                    scan_tasks.append((int(item[0]), str(item[1]), str(exam_id)))
                else:
                    scan_tasks.append((int(item), str(sess_id), str(exam_id)))
                    
            print(f"Fetching results for {len(scan_tasks)} students...")
            
            p_college = p_data.get("college", "all")
            results = cs.run_batch_scan_engine(
                tasks=scan_tasks,
                pro_id=pro_id,
                exam_id=exam_id,
                target_college="all" if p_college == "FEC" else p_college,
                num_threads=10
            )
            
            if not results:
                print(f"No valid results downloaded for {exam_name}.")
                continue
                
            print(f"Downloaded {len(results)} records. Saving to analytics database...")
            db.save_exam_analytics_only(profile_name, exam_id, exam_name, results)
            print("Save complete.")

            # Auto-promote provisional profiles (V2 branch) with name resolution + archiving
            was_provisional = task.get("was_provisional", False)
            try:
                p_meta = db.get_profiles()
                if p_meta.get(profile_name, {}).get('is_provisional') or was_provisional:
                    # Update names from the found_names map produced by auto_pdf_mailer
                    found_names = task.get("found_names", {})  # {reg_no(int): name}
                    if found_names:
                        for reg_no, name in found_names.items():
                            if name and name != "Unknown":
                                db.update_student_name(profile_name, int(reg_no), name,
                                                       str(p_meta.get(profile_name, {}).get('sess_id', 'AUTO')))
                        print(f"  [Promotion] Updated names for {len(found_names)} students in DB.")

                    # Archive students who didn't appear in this exam
                    found_reg_set = set(found_names.keys()) if found_names else {
                        int(r.get('Registration No', r.get('Reg', 0))) for r in results
                        if int(r.get('Registration No', r.get('Reg', 0))) > 0
                    }
                    archived = db.archive_absent_students(profile_name, found_reg_set)
                    if archived:
                        print(f"  [Promotion] Archived {len(archived)} absent students in DB.")

                    db.promote_provisional_profile(profile_name)
                    print(f"  [Promotion] '{profile_name}' promoted from provisional to full (V2 branch).")
            except Exception as e:
                print(f"  [Promotion] Warning: {e}")

            # --- Readd Detection Phase ---
            readd_info = detect_and_add_readds(
                profile_name, pro_id, exam_id, exam_name, results
            )
            if readd_info:
                print(f"\n  [Readd Summary] for {profile_name}:")
                for ri in readd_info:
                    print(f"     + {ri['name']} ({ri['reg_no']}) <- {ri['source_profile']}")
                
                # Save to notifications JSON for the analytics dashboard
                notify_file = os.path.join(os.path.dirname(os.path.abspath(__file__)), "readd_notifications.json")
                try:
                    if os.path.exists(notify_file):
                        with open(notify_file, "r") as nf:
                            notif_data = json.load(nf)
                    else:
                        notif_data = {}
                    
                    key = f"{profile_name}_{exam_id}"
                    if key not in notif_data:
                        notif_data[key] = []
                    notif_data[key].extend(readd_info)
                    
                    with open(notify_file, "w") as nf:
                        json.dump(notif_data, nf, indent=4)
                    print("  [Readd] Saved notification data for dashboard.")
                except Exception as e:
                    print(f"  [Readd] Failed to save notification: {e}")
    finally:
        # Optional cleanup (the workflow may also clean this up)
        try:
            if os.path.exists(SYNC_FILE):
                os.remove(SYNC_FILE)
                print("Removed temporary sync tasks file.")
        except Exception as e:
            print(f"Failed to clean up sync file: {e}")

if __name__ == "__main__":
    main()
