import streamlit as st
import sys, os, json, time, base64, importlib
import ui_components as ui

# Add parent dir to path for imports
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import cli_scraper as cs
import database as db
if getattr(cs, "_ENGINE_VER", 0) < 2:
    cs = importlib.reload(cs)

st.set_page_config(page_title="Exam Results", layout="wide")
ui.inject_essential_ui()

# --- Read URL params ---
params          = st.query_params
profile_name    = params.get("profile", "")
exam_id         = params.get("exam_id", "")
exam_name       = params.get("exam_name", "Examination")
payload_b64     = params.get("payload", "") # Multi-batch payload
batch_exams_b64 = params.get("batch_exams", "")
target_college  = params.get("college", "all")

if not exam_id and not batch_exams_b64:
    st.error("Missing Exam ID. Please navigate from the main dashboard.")
    st.stop()

# --- Load data source ---
regs = []
pro_id = ""
sess_id = "" # Master session for report tagging
report_college_title = None

# 1. Source: Multi-Batch Payload (High Priority)
if payload_b64:
    try:
        batch_data = json.loads(base64.b64decode(payload_b64).decode())
        pro_id = params.get("pro_id", "") # Always provided with payload
        # batch_data structure: [[range_str, sess_id], ...]
        for r_str, s_id in batch_data:
            if not sess_id: sess_id = s_id # Use first batch as primary
            parsed = cs.parse_range(r_str)
            regs.extend([[r, s_id] for r in parsed])
        regs = [list(pair) for pair in dict.fromkeys((int(r), str(s)) for r, s in regs)]
    except Exception as e:
        st.error(f"Failed to parse scan payload: {e}")
        st.stop()

# 2. Source: Saved Profile (Batch or Single)
elif profile_name:
    try:
        profiles = db.get_profiles()
        if profile_name in profiles:
            p_data = profiles[profile_name]
            pro_id = p_data.get("pro_id")
            sess_id = p_data.get("sess_id")
            p_col = (p_data.get("college") or "FEC").upper()
            report_college_title = db.resolve_college_full_name(p_col)
            if target_college == "all":
                target_college = "all" if p_col == "FEC" else p_col 
            regs_raw = p_data.get("regs", [])
            for r in regs_raw:
                if isinstance(r, (list, tuple)): regs.append((int(r[0]), str(r[1])))
                else: regs.append((int(r), "AUTO"))
        else:
            st.error(f"Profile '{profile_name}' not found.")
            st.stop()
    except Exception as e:
        st.error(f"Could not load profiles: {e}")
        st.stop()
else:
    # Source: Manual Range (Interactive Scan)
    pro_id_manual  = params.get("pro_id", "")
    range_manual   = params.get("range", "")
    sess_id_manual = params.get("sess_id", "")
    if not pro_id_manual or not range_manual:
        st.error("Incomplete scan parameters.")
        st.stop()
    pro_id = pro_id_manual
    manual_regs = cs.parse_range(range_manual)
    if not manual_regs:
        st.error("Invalid registration range.")
        st.stop()
    sess_id = sess_id_manual or "AUTO" # Ensure sess_id is defined for report links
    regs = [(r, sess_id) for r in manual_regs]
    profile_name = "Manual Scan"
    if str(target_college or "").strip().lower() != "all":
        report_college_title = db.resolve_college_full_name(target_college)

if not regs:
    st.error("No student registrations to scan.")
    st.stop()

# --- Initialization ---
with st.spinner("Initializing session with university portal..."):
    programs, sessions = cs.fetch_programs_and_sessions()

def update_progress(current, total, status_text=None):
    # This will be used inside the loop
    val = current / total if total > 0 else 0
    if status_text:
        progress_bar.progress(val, text=f"Scanning… {status_text}")
        status_msg.caption(f"🔍 {status_text}")
    else:
        progress_bar.progress(val, text=f"Processed {current}/{total} students.")
        status_msg.caption(f"Processed {current}/{total} students.")

# --- Mode 1: Batch Exam Mode ---
if batch_exams_b64:
    try:
        batch_exams = json.loads(base64.b64decode(batch_exams_b64).decode())
    except:
        st.error("Failed to decode batch exams payload.", icon=":material/error:")
        st.stop()
    
    st.title("Automated Batch Scan")
    st.caption(f"**Profile:** {profile_name} &nbsp;|&nbsp; **Exams to Scan:** {len(batch_exams)} &nbsp;|&nbsp; **Students:** {len(regs)}")
    st.info("The engine will now sequentially scan all main semester exams for this profile and prepare them for your analytics dashboard.", icon=":material/info:")
    st.divider()

    if "batch_results" not in st.session_state:
        st.session_state.batch_results = {} # exam_id -> results_list

    # Overall Batch Progress
    overall_progress = st.progress(0, text="Starting overall batch process...")
    
    # Per-Exam Progress
    progress_bar = st.progress(0, text="Waiting to start scan...")
    status_msg = st.empty()

    for i, (eid, ename) in enumerate(batch_exams):
        pct = (i) / len(batch_exams)
        overall_progress.progress(pct, text=f"Overall Progress: {i}/{len(batch_exams)} Exams Finished")
        
        if eid in st.session_state.batch_results:
            st.success(f"Already scanned: {ename}")
            continue
            
        st.write(f"### Scanning: {ename}")
        results = cs.run_batch_scan_engine(
            tasks=regs,
            pro_id=pro_id,
            exam_id=eid,
            all_sessions=sessions,
            progress_callback=update_progress,
            num_threads=30
        )
        if results:
            st.session_state.batch_results[eid] = {"name": ename, "data": results}
            st.success(f"Finished {ename} ({len(results)} records found)")
        else:
            st.warning(f"No records found for {ename}")
        
        st.divider()

    overall_progress.progress(1.0, text="Batch Scan Complete!")
    progress_bar.empty()
    status_msg.empty()

    # Summary and Save
    if st.session_state.batch_results:
        st.markdown("### Batch Summary")
        summary_data = []
        for eid, info in st.session_state.batch_results.items():
            summary_data.append({"Exam": info["name"], "Students Found": len(info["data"]), "Status": "Ready for Analytics"})
        st.table(summary_data)

        st.divider()
        if st.button("Save All to Analytics Dashboard", width='stretch', type="primary"):
            success_count = 0
            with st.spinner("Persisting results to database..."):
                for eid, info in st.session_state.batch_results.items():
                    try:
                        db.save_exam_analytics_only(profile_name, eid, info["name"], info["data"])
                        success_count += 1
                    except Exception as e:
                        st.error(f"Failed to save {info['name']}: {e}")
            
            if success_count > 0:
                st.cache_data.clear()
                st.balloons()
                msg_placeholder = st.empty()
                for seconds in range(3, 0, -1):
                    msg_placeholder.success(f"Successfully saved {success_count} exams to '{profile_name}'! Redirecting to dashboard in {seconds} seconds...")
                    time.sleep(1)
                
                # Clear session state and redirect
                del st.session_state.batch_results
                st.query_params.clear()
                st.switch_page("app.py")
    else:
        st.error("No results were captured during the batch scan.")

# --- Mode 2: Single Exam Mode ---
else:
    st.title(f"{exam_name}")
    st.caption(f"**Source:** {profile_name} &nbsp;|&nbsp; **Students:** {len(regs)}")

    if len(regs) > 0:
        st.info(f"Loaded {len(regs)} students for scanning. Starting CLI engine...", icon=":material/info:")
    st.divider()

    _scan_cache_key = f"single_scan_{pro_id}_{exam_id}_{target_college}_{payload_b64}_{profile_name}_{params.get('range', '')}"
    _fail_cache_key = f"single_fail_{_scan_cache_key}"
    if _scan_cache_key in st.session_state:
        results = st.session_state[_scan_cache_key]
        failed_after_recovery = st.session_state.get(_fail_cache_key, [])
        if st.button("Re-run Live Scan", key=f"rescan_btn_{_scan_cache_key}"):
            del st.session_state[_scan_cache_key]
            st.session_state.pop(_fail_cache_key, None)
            st.rerun()
    else:
        progress_bar = st.progress(0, text="Firing up CLI engine for background scan…")
        status_msg = st.empty()

        results = cs.run_batch_scan_engine(
            tasks=regs,
            pro_id=pro_id,
            exam_id=exam_id,
            all_sessions=sessions,
            progress_callback=update_progress,
            target_college=target_college,
            num_threads=30
        )
        failed_after_recovery = list(getattr(cs, "LAST_SCAN_FAILED_TASKS", []))

        progress_bar.empty()
        status_msg.empty()
        st.session_state[_scan_cache_key] = results
        st.session_state[_fail_cache_key] = failed_after_recovery

    if failed_after_recovery:
        _sample_failed = ", ".join(str(x[0] if isinstance(x, (list, tuple)) else x) for x in failed_after_recovery[:15])
        _more_failed = f" (+{len(failed_after_recovery) - 15} more)" if len(failed_after_recovery) > 15 else ""
        st.warning(f"{len(failed_after_recovery)} registration(s) still failed due to portal timeouts after automatic recovery: {_sample_failed}{_more_failed}")
        if st.button(f"Retry {len(failed_after_recovery)} Failed Only", key=f"retry_failed_btn_{_scan_cache_key}"):
            _rec_bar = st.progress(0, text="Retrying failed registrations...")
            _rec_res = cs.run_batch_scan_engine(
                tasks=failed_after_recovery,
                pro_id=pro_id,
                exam_id=exam_id,
                all_sessions=sessions,
                progress_callback=update_progress,
                target_college=target_college,
                num_threads=4
            )
            _rec_bar.empty()
            _seen = {(str(r.get("Registration No", r.get("Reg", ""))), str(r.get("_sess_id", ""))) for r in results}
            for _r in (_rec_res or []):
                _rk = (str(_r.get("Registration No", _r.get("Reg", ""))), str(_r.get("_sess_id", "")))
                if _rk not in _seen:
                    results.append(_r)
                    _seen.add(_rk)
            st.session_state[_scan_cache_key] = results
            st.session_state[_fail_cache_key] = list(getattr(cs, "LAST_SCAN_FAILED_TASKS", []))
            st.rerun()

    # Detect if this is a retake/improvement/special exam
    _ename_lower = exam_name.lower()
    is_retake_exam = any(kw in _ename_lower for kw in [
        "retake", "improvement", "clearance", "special", "backlog", "junior"
    ])

    if is_retake_exam:
        # --- Retake/Improvement Exam: transcript-style per-student output ---
        html_out = cs.generate_retake_report(results or [], exam_name, return_html=True, college_title=report_college_title)
        st.html(html_out)
    else:
        if not results:
            st.warning("No results found. The portal might be busy or the session expired. Try again or check the CLI.")
            st.stop()
        html_out = cs.generate_html_report(results, exam_name, pro_id=pro_id, sess_id=sess_id, college_title=report_college_title)
        st.html(html_out)

    if results:
        st.divider()
        if profile_name and profile_name != "Manual Scan":
            st.markdown("### Save Analytics to database")
            st.caption(f"Save these exam grades to **'{profile_name}'** to visualize them on the Analytics Dashboard.")
            if st.button("Save Exam Analytics", width='stretch'):
                try:
                    db.save_exam_analytics_only(profile_name, exam_id, exam_name, results)
                    st.cache_data.clear()
                    st.success(f"Exam Analytics saved to '{profile_name}'! Head to the Analytics tab to view trends.")
                    
                    # Add redirect here too if wanted, but user only asked for batch
                except Exception as e:
                    st.error(f"Failed to save analytics: {e}")
        else:
            is_all_campus = str(target_college or "").strip().lower() == "all"
            if is_all_campus:
                all_save_mode = st.radio(
                    "Save Mode",
                    ["Create / Update All Campuses & Batch Scan Main Exams", "Save Single Profile (Legacy)"],
                    horizontal=True,
                    key="all_campus_save_mode"
                )
            else:
                all_save_mode = "Save Single Profile (Legacy)"

            if is_all_campus and all_save_mode == "Create / Update All Campuses & Batch Scan Main Exams":
                st.markdown("### All-Campus Batch Provisioning & Main Exam Scan")
                filter_guests = st.checkbox(
                    "Filter out senior improvement/retake guests (<70% subject load)",
                    value=True,
                    key="all_campus_filter_guests",
                    help="Keeps full-load senior re-adds while excluding regular senior students retaking 1–3 courses in this exam."
                )
                main_res, valid_readds, skipped_guests = cs.filter_readd_candidates(results, main_sess_id=sess_id)
                kept_results = (main_res + valid_readds) if filter_guests else results

                if skipped_guests:
                    if filter_guests:
                        st.info(
                            f"Kept **{len(main_res)}** main batch + **{len(valid_readds)}** full-load re-add student(s); "
                            f"excluded **{len(skipped_guests)}** senior improvement/retake guest(s)."
                        )
                    with st.expander(f"Excluded Senior Improvement/Retake Guests ({len(skipped_guests)})"):
                        guest_rows = [
                            {
                                "Reg No": g.get("Registration No", g.get("Reg", "-")),
                                "Name": g.get("Name", "Unknown"),
                                "Campus": cs.college_to_initials(g.get("College", "")),
                                "Session": sessions.get(str(g.get("_sess_id", "")), str(g.get("_sess_id", ""))),
                                "Subjects": len(g.get("Subjects", [])),
                            }
                            for g in skipped_guests
                        ]
                        st.table(guest_rows)

                sess_label = sessions.get(str(sess_id), str(sess_id))
                inferred_batch = cs.infer_batch_number(sess_label) or 10
                dept_slug = {"14": "cse", "13": "eee", "12": "civil"}.get(
                    str(pro_id),
                    db.get_dept_from_profile(programs.get(str(pro_id), "cse")).lower()
                )
                batch_num = int(st.number_input(
                    "Batch Number",
                    min_value=1,
                    max_value=99,
                    value=int(inferred_batch),
                    step=1,
                    key="all_campus_batch_num"
                ))

                campus_groups = cs.partition_results_by_campus(kept_results)
                known_order = list(db.DU_COLLEGES.keys())
                ordered_campuses = [c for c in known_order if c in campus_groups] + sorted(
                    c for c in campus_groups if c not in known_order
                )

                selected_campus_plans = []
                for c_abbr in ordered_campuses:
                    c_res = campus_groups[c_abbr]
                    n_main = sum(1 for r in c_res if str(r.get("_sess_id", sess_id)) == str(sess_id))
                    n_readd = len(c_res) - n_main
                    default_pname = cs.default_campus_profile_name(c_abbr, dept_slug, batch_num)
                    c_col1, c_col2, c_col3 = st.columns([1.2, 2.2, 2.0])
                    with c_col1:
                        include_c = st.checkbox(
                            f"{c_abbr} ({len(c_res)})",
                            value=(c_abbr in db.DU_COLLEGES),
                            key=f"all_cmp_chk_{c_abbr}"
                        )
                    with c_col2:
                        target_pname = st.text_input(
                            f"Profile ({c_abbr})",
                            value=default_pname,
                            key=f"all_cmp_name_{c_abbr}_{batch_num}",
                            label_visibility="collapsed"
                        ).strip().lower()
                    with c_col3:
                        exists_flag = db.profile_exists(target_pname) if target_pname else False
                        badge = "Exists — Safe Merge" if exists_flag else "New Profile"
                        st.caption(f"**{badge}** • {n_main} main, {n_readd} re-add")
                    if include_c and target_pname:
                        selected_campus_plans.append((c_abbr, target_pname, c_res))

                if st.button(
                    "Create / Update Selected Campuses & Batch Scan Main Exams",
                    type="primary",
                    width="stretch",
                    disabled=not selected_campus_plans,
                    key="btn_provision_all_campuses"
                ):
                    prov_summary = []
                    owner_map = {}
                    for c_abbr, target_pname, c_res in selected_campus_plans:
                        action = db.save_or_merge_campus_profile(
                            target_pname, pro_id, sess_id, c_res, exam_id, exam_name, college=c_abbr
                        )
                        for r in c_res:
                            r_no = int(r.get("Registration No", r.get("Reg", 0)))
                            r_sid = str(r.get("_sess_id", sess_id))
                            if r_no > 0:
                                owner_map[(r_no, r_sid)] = (c_abbr, target_pname)
                        prov_summary.append({
                            "Campus": c_abbr,
                            "Profile": target_pname,
                            "Action": action.capitalize(),
                            "Students": len(c_res),
                            "Main Exams Saved": 1,
                        })

                    # Detect all published main exams for this cohort
                    exams_raw = cs.fetch_exams(pro_id)
                    sample_regs = [
                        int(r.get("Registration No", r.get("Reg", 0)))
                        for r in kept_results
                        if str(r.get("_sess_id", sess_id)) == str(sess_id)
                    ][:5]
                    if not sample_regs:
                        sample_regs = [int(r.get("Registration No", r.get("Reg", 0))) for r in kept_results][:5]
                    mains_dict, _ = cs.classify_exams(exams_raw, sess_label, probe_regs=sample_regs, pro_id=pro_id)
                    remaining_mains = [(eid, ename) for eid, ename in mains_dict.items() if str(eid) != str(exam_id)]

                    if remaining_mains and owner_map:
                        scan_tasks_base = sorted(owner_map.keys())
                        overall_bar = st.progress(0, text=f"Scanning {len(remaining_mains)} remaining main exam(s)...")
                        exam_bar = st.progress(0, text="Preparing batch scan...")
                        exam_status = st.empty()

                        def _prov_progress(cur, tot, msg=None):
                            pct = min(cur / tot, 1.0) if tot else 0.0
                            exam_bar.progress(pct, text=msg or f"Processed {cur}/{tot}")
                            if msg:
                                exam_status.caption(msg)

                        for idx, (eid, ename) in enumerate(remaining_mains):
                            overall_bar.progress(
                                idx / len(remaining_mains),
                                text=f"Main Exam {idx + 1}/{len(remaining_mains)}: {cs.format_exam_name(ename)}"
                            )
                            ex_res = cs.run_batch_scan_engine(
                                tasks=[(reg, sid, eid) for reg, sid in scan_tasks_base],
                                pro_id=pro_id,
                                exam_id=eid,
                                all_sessions=sessions,
                                progress_callback=_prov_progress,
                                target_college="all",
                                num_threads=30,
                            )
                            if ex_res:
                                per_profile_bucket = {}
                                for r in ex_res:
                                    r_no = int(r.get("Registration No", r.get("Reg", 0)))
                                    r_sid = str(r.get("_sess_id", sess_id))
                                    owner = owner_map.get((r_no, r_sid))
                                    if not owner:
                                        continue
                                    exp_abbr, tgt_prof = owner
                                    if cs.college_to_initials(r.get("College", "")) != exp_abbr:
                                        continue
                                    per_profile_bucket.setdefault(tgt_prof, []).append(r)

                                for tgt_prof, bucket_res in per_profile_bucket.items():
                                    db.save_exam_analytics_only(tgt_prof, eid, ename, bucket_res)
                                    for row in prov_summary:
                                        if row["Profile"] == tgt_prof:
                                            row["Main Exams Saved"] += 1

                        overall_bar.progress(1.0, text="All Main Exams Batch Scanned!")
                        exam_bar.empty()
                        exam_status.empty()

                    st.cache_data.clear()
                    st.session_state[f"prov_profiles_{_scan_cache_key}"] = [p["Profile"] for p in prov_summary]
                    st.session_state[f"prov_summary_{_scan_cache_key}"] = prov_summary
                    st.success(f"Provisioned {len(prov_summary)} campus profile(s) and saved all main exams!")

                _saved_summary = st.session_state.get(f"prov_summary_{_scan_cache_key}")
                _saved_profiles = st.session_state.get(f"prov_profiles_{_scan_cache_key}")
                if _saved_summary:
                    st.table(_saved_summary)
                if _saved_profiles:
                    bundle_bytes = json.dumps(db.export_profiles_bundle(_saved_profiles), indent=2).encode("utf-8")
                    st.download_button(
                        label="Download Sync Bundle (.json) for Local App",
                        data=bundle_bytes,
                        file_name=f"edunexus_sync_batch_{batch_num:02d}.json",
                        mime="application/json",
                        width="stretch",
                        key=f"dl_sync_bundle_{_scan_cache_key}"
                    )
            else:
                st.markdown("### Save / Add Results to Campus Profile")
                college_keys = list(db.DU_COLLEGES.keys())
                default_col = target_college.upper() if target_college and target_college.upper() in college_keys else "FEC"
                all_profiles_map = db.get_profiles()
                campus_profiles = db.sort_profile_names(
                    k for k, v in all_profiles_map.items()
                    if (v.get("college") or "FEC").upper() == default_col and str(v.get("pro_id", "")) == str(pro_id)
                )

                save_mode = st.radio(
                    "Action",
                    ["Add to Existing Campus Profile", "Save as New Profile"] if campus_profiles else ["Save as New Profile"],
                    horizontal=True,
                    key="manual_save_mode"
                )

                if save_mode == "Add to Existing Campus Profile" and campus_profiles:
                    with st.form("merge_profile_form"):
                        dest_profile = st.selectbox(f"Target {default_col} Profile", options=campus_profiles)
                        merge_submitted = st.form_submit_button(f"Add {len(results)} Student(s) & Save Exam Results", width='stretch', type="primary")
                        if merge_submitted:
                            try:
                                for res in results:
                                    r_no = int(res.get('Registration No', res.get('Reg', 0)))
                                    r_name = str(res.get('Name', res.get('Student Name', 'Unknown')))
                                    r_sess = str(res.get('_sess_id', sess_id or 'AUTO'))
                                    if r_no > 0:
                                        db.upsert_student(dest_profile, r_no, r_name, r_sess)
                                db.save_exam_analytics_only(dest_profile, exam_id, exam_name, results)
                                st.cache_data.clear()
                                st.success(f"Added/updated {len(results)} student(s) and exam results in '{dest_profile}' ({default_col})!")
                            except Exception as e:
                                st.error(f"Failed to merge results: {e}")
                else:
                    with st.form("save_profile_form"):
                        col_idx = college_keys.index(default_col) if default_col in college_keys else 0
                        save_college = st.selectbox("Campus", options=college_keys, index=col_idx, key="save_profile_college")
                        batch_name = st.text_input("Profile Name", placeholder="e.g., cse 11 or mec cse 11")
                        submitted = st.form_submit_button("Save Profile Permanently", width='stretch')
                        
                        if submitted:
                            if not batch_name:
                                st.error("Please provide a name for the profile.")
                            else:
                                try:
                                    db.save_profile_and_results(batch_name, pro_id, sess_id, results, exam_id, exam_name, college=save_college)
                                    st.cache_data.clear()
                                    st.success(f"Profile '{batch_name}' ({save_college}) saved! You can now access it from the Sidebar.")
                                except Exception as e:
                                    st.error(f"Failed to save profile: {e}")

    # --- Download Buttons (Side by Side) ---
    col_dl1, col_dl2 = st.columns(2)
    with col_dl1:
        st.download_button(
            label="Download CLI Results HTML",
            data=html_out.encode("utf-8"),
            file_name=f"Results_{profile_name.replace(' ','_')}_{exam_id}.html",
            mime="text/html",
            width='stretch'
        )
    with col_dl2:
        try:
            pdf_bytes = cs.generate_pdf_from_html(html_out)
            st.download_button(
                label="Download CLI Results PDF",
                data=pdf_bytes,
                file_name=f"Results_{profile_name.replace(' ','_')}_{exam_id}.pdf",
                mime="application/pdf",
                width='stretch'
            )
        except Exception as pe:
            st.error(f"PDF generation failed: {pe}")

    # --- All-Campus Merit & Hierarchy Comparison PDF (when >=2 campuses exist) ---
    if not is_retake_exam:
        _cmp_pool = []
        _cmp_focus = "FEC"
        _res_campuses = {cs.college_to_initials(r.get("College", "")) for r in (results or []) if r.get("College")} - {"?"}
        if len(_res_campuses) >= 2:
            _cmp_pool = results
        elif profile_name and profile_name != "Manual Scan" and exam_id:
            _p_meta = db.get_profiles().get(profile_name, {})
            _cmp_focus = (_p_meta.get("college") or "FEC").upper()
            _cmp_pool, _ = db.get_all_campus_exam_ranking(
                exam_id=exam_id,
                dept=db.get_dept_from_profile(profile_name),
                batch_num=db._extract_batch_number(profile_name),
            )
        _pool_campuses = {cs.college_to_initials(r.get("College", "")) for r in _cmp_pool if r.get("College")} - {"?"}
        if len(_pool_campuses) >= 2:
            try:
                _cmp_html = cs.generate_all_campus_comparison_report(_cmp_pool, exam_name, focus_college=_cmp_focus)
                _cmp_pdf = cs.generate_pdf_from_html(_cmp_html)
                st.download_button(
                    label="Download All-Campus Hierarchy PDF",
                    data=_cmp_pdf,
                    file_name=f"AllCampus_{profile_name.replace(' ', '_')}_{exam_id}_Hierarchy.pdf",
                    mime="application/pdf",
                    width='stretch',
                    key=f"dl_allcampus_pdf_{profile_name}_{exam_id}"
                )
            except Exception as ce:
                st.error(f"All-Campus PDF failed: {ce}")

ui.add_contact_section()
