import streamlit as st
import os
import base64
import time
import re
import json
from urllib.parse import quote as _quote
import cli_scraper as cs
import database as db
import ui_components as ui

# --- Essential Design System ---
st.set_page_config(page_title="EduNexus", page_icon="favicon.ico", layout="wide")
ui.inject_essential_ui()

# --- Logic Blocks ---

# --- Branded Header ---
_hdr_mode = st.session_state.get("app_mode_radio", "Saved Profiles")
_hdr_campus = "FEC"
if _hdr_mode == "Interactive Scan":
    _hdr_campus = st.session_state.get("interactive_campus_pills", "FEC") or "FEC"
else:
    _sel_cmp = st.session_state.get("app_campus_filter", "FEC")
    if _sel_cmp and _sel_cmp != "All":
        _hdr_campus = _sel_cmp
    elif st.session_state.get("app_profile_select"):
        _hdr_campus = db.resolve_college_full_name(profile_name=st.session_state.get("app_profile_select"))
        # Normalize back to abbr if full name returned
        for _abbr, _full in db.DU_COLLEGES.items():
            if _hdr_campus == _full:
                _hdr_campus = _abbr
                break

_hdr_is_non_fec = _hdr_campus not in ("FEC", "All")
if _hdr_is_non_fec:
    _hdr_full = db.resolve_college_full_name(_hdr_campus)
    st.markdown(
        f'<div style="font-family: Outfit, sans-serif; font-size: 2.1rem; font-weight: 700; line-height: 1.15; letter-spacing: -0.02em; color: var(--text-color);">'
        f'{_hdr_full} <span style="font-size: 1.15rem; opacity: 0.7;">({_hdr_campus})</span></div>',
        unsafe_allow_html=True
    )
    st.caption("EduNexus — Multi-campus academic result analytics and cohort intelligence.")
else:
    logo_col, text_col = st.columns([1, 6], vertical_alignment="center")
    with logo_col:
        if os.path.exists("college_logo.png"):
            st.image("college_logo.png", width=85)
    with text_col:
        st.markdown(
            '<div style="font-family: Outfit, sans-serif; font-size: 2.35rem; font-weight: 700; line-height: 1.1; letter-spacing: -0.03em; color: var(--text-color);">'
            'Edu<span style="background: linear-gradient(135deg, #10b981 0%, #34d399 50%, #38bdf8 100%); -webkit-background-clip: text; -webkit-text-fill-color: transparent;">Nexus</span>'
            '</div>',
            unsafe_allow_html=True
        )
        st.caption("A premium web dashboard for academic result analytics and cohort intelligence.")

if 'programs' not in st.session_state:
    # Try the DB meta-cache first — avoids a live HTTP round-trip on every wakeup from sleep.
    # fetch_programs_and_sessions() also checks this cache, but calling it unconditionally
    # still opens a requests.Session and may fire a cookie handshake before the cache read.
    _cached_meta = db.get_meta_cache("portal_meta", ttl_seconds=86400)
    if _cached_meta and _cached_meta.get("programs") and _cached_meta.get("sessions"):
        import collections
        st.session_state.programs = collections.OrderedDict(_cached_meta["programs"])
        st.session_state.sessions = collections.OrderedDict(_cached_meta["sessions"])
        # Keep the shared module-level caches in sync so classify_exams / other callers work
        cs.PROGRAMS_CACHE.update(st.session_state.programs)
        cs.SESSIONS_CACHE.update(st.session_state.sessions)
    else:
        with st.spinner("Connecting..."):
            st.session_state.programs, st.session_state.sessions = cs.fetch_programs_and_sessions()

@st.cache_resource
def _start_startup_exam_prewarm(_sessions_snapshot: dict):
    """Pre-warm exam catalogs and batch main-exam classifications once per server launch."""
    import threading
    _profiles_snap = db.get_profiles()
    if _profiles_snap:
        t = threading.Thread(
            target=cs.prewarm_all_batch_classifications,
            args=(_profiles_snap, dict(_sessions_snapshot or {})),
            daemon=True,
        )
        t.start()
    return True

_start_startup_exam_prewarm(dict(st.session_state.get("sessions") or {}))

# --- Sidebar ---
with st.sidebar:
    st.markdown(
        '<div style="font-family: Outfit, sans-serif; font-size: 1.25rem; font-weight: 700; '
        'letter-spacing: -0.02em; padding: 0.5rem 0 0.75rem 0; color: var(--text-color);">'
        'Edu<span style="background: linear-gradient(135deg, #10b981 0%, #34d399 55%, #38bdf8 100%); -webkit-background-clip: text; -webkit-text-fill-color: transparent;">Nexus</span></div>',
        unsafe_allow_html=True
    )
    mode = st.radio("Mode", ["Interactive Scan", "Saved Profiles"], index=1, key="app_mode_radio")

if mode == "Interactive Scan":
    with st.sidebar:
        p_list = list(st.session_state.programs.values())
        program_name = st.selectbox("Program", options=p_list if p_list else ["No Programs"])
        pro_id = [k for k, v in st.session_state.programs.items() if v == program_name][0] if p_list and program_name != "No Programs" else None
        
        s_list = list(st.session_state.sessions.values())
        session_name = st.selectbox("Session", options=s_list)
        sess_id = [k for k, v in st.session_state.sessions.items() if v == session_name][0]
        
        exams_raw = cs.fetch_exams(pro_id) if pro_id else {}
        mains = cs.get_all_main_exams(exams_raw)
        exam_type = st.radio("Exam Category", ["Main Exams", "Retake / All Exams"], horizontal=True)
        
        if exam_type == "Main Exams" and mains:
            exam_id = st.selectbox(
                "Examination",
                options=list(mains.keys()),
                format_func=lambda eid: cs.format_exam_name(mains[eid]),
                key=f"interactive_exam_{pro_id}_{exam_type}"
            )
            exam_name = mains[exam_id]
        elif exams_raw:
            exam_id = st.selectbox(
                "Examination (All)",
                options=list(exams_raw.keys()),
                format_func=lambda eid: cs.format_exam_name(exams_raw[eid]),
                key=f"interactive_exam_{pro_id}_{exam_type}"
            )
            exam_name = exams_raw[exam_id]
        else:
            st.selectbox("Examination", options=["No Exams"])
            exam_name = None
            exam_id = None

    st.header("Start New Scan")

    scan_campus = st.pills(
        "Campus",
        options=list(db.DU_COLLEGES.keys()) + ["All"],
        default="FEC",
        key="interactive_campus_pills"
    ) or "FEC"
    if scan_campus == "All":
        st.caption("Scanning for **All Campuses** — discover main + senior re-add cohorts together, then split & create per-campus profiles and batch-scan main exams on the results page.")
    else:
        st.caption(f"Scanning for **{db.DU_COLLEGES[scan_campus]} ({scan_campus})**")
    
    if 'ra_items' not in st.session_state:
        st.session_state.ra_items = []

    st.markdown(f"**Main Batch ({session_name})**")
    main_search_mode = st.radio(
        "Search Method",
        ["Standard Range / List", "Fixed-Digit Pattern (10-Digit)"],
        horizontal=True,
        key="interactive_search_mode"
    )
    main_iters = 0
    main_pattern_ok = True
    if main_search_mode == "Standard Range / List":
        main_range = st.text_input(
            "Registration Numbers (e.g., 210101-210150 or 2022?54???)",
            key="main_range_input"
        )
    else:
        main_range, main_iters, main_pattern_ok = ui.render_pattern_search_input("interactive_main")
        if not main_range and not st.session_state.get("interactive_main_pattern_mask", "").strip():
            main_pattern_ok = True
    
    st.divider()
    st.markdown("**Senior Re-adds**")
    s_options = list(st.session_state.sessions.values())
    to_delete = []
    for i, ra in enumerate(st.session_state.ra_items):
        r_col1, r_col2, r_col3 = st.columns([3, 2, 0.5])
        with r_col2:
            s_idx = s_options.index(ra['sess']) if ra.get('sess') in s_options else 0
            ra['sess'] = st.selectbox(f"Session {i+1}", options=s_options, index=s_idx, key=f"ra_sess_{i}")
        with r_col1:
            ra_mode_key = f"ra_mode_{i}"
            if ra_mode_key not in st.session_state:
                b_num_ra = cs.infer_batch_number(ra['sess'])
                st.session_state[ra_mode_key] = (
                    "Fixed-Digit Pattern (10-Digit)"
                    if (ra.get('mode') == "Fixed-Digit Pattern (10-Digit)" or (b_num_ra is not None and b_num_ra >= 10))
                    else "Standard Range / List"
                )
            ra_mode = st.radio(
                f"Senior {i+1} Search Method",
                ["Standard Range / List", "Fixed-Digit Pattern (10-Digit)"],
                horizontal=True,
                key=ra_mode_key
            )
            ra['mode'] = ra_mode
            if ra_mode == "Standard Range / List":
                ra['range'] = st.text_input(f"Range {i+1}", value=ra.get('range', ''), placeholder="e.g., 1-2000", key=f"ra_range_{i}")
                ra['iters'] = 0
                ra['_ok'] = True
            else:
                ra_tok, ra_it, ra_ok = ui.render_pattern_search_input(f"interactive_ra_{i}")
                if not ra_tok and not st.session_state.get(f"interactive_ra_{i}_pattern_mask", "").strip():
                    ra_ok = True
                ra['range'] = ra_tok
                ra['iters'] = ra_it
                ra['_ok'] = ra_ok
        with r_col3:
            st.write("") 
            if st.button("", key=f"ra_del_{i}", icon=":material/delete:"):
                to_delete.append(i)
    
    if to_delete:
        for idx in sorted(to_delete, reverse=True):
            st.session_state.ra_items.pop(idx)
        for k in list(st.session_state.keys()):
            if k.startswith(("ra_mode_", "ra_range_", "ra_sess_", "interactive_ra_")):
                del st.session_state[k]
        st.rerun()

    ra_btn_cols = st.columns([1, 1]) if scan_campus == "All" else [st.container()]
    with ra_btn_cols[0]:
        if st.button("Add Senior Batch Range", width='stretch'):
            st.session_state.ra_items.append({'range': '', 'sess': session_name})
            st.rerun()
    if scan_campus == "All":
        with ra_btn_cols[1]:
            if st.button("Pre-fill 2 Immediate Senior Batches", width='stretch', help="Adds the 2 sessions immediately older than the Main Batch and picks Range (<10) or Mod-10 Pattern (>=10) automatically."):
                cur_idx = s_options.index(session_name) if session_name in s_options else 0
                existing_sess = {ra.get('sess') for ra in st.session_state.ra_items}
                for offset in (1, 2):
                    if cur_idx + offset < len(s_options):
                        cand_sess = s_options[cur_idx + offset]
                        if cand_sess not in existing_sess:
                            b_num_cand = cs.infer_batch_number(cand_sess)
                            default_mode = "Fixed-Digit Pattern (10-Digit)" if (b_num_cand is not None and b_num_cand >= 10) else "Standard Range / List"
                            st.session_state.ra_items.append({'range': '', 'sess': cand_sess, 'mode': default_mode})
                st.rerun()

    all_ra_ok = all(ra.get('_ok', True) for ra in st.session_state.ra_items)
    if exam_id and main_pattern_ok and all_ra_ok and (main_range or any(ra.get('range') for ra in st.session_state.ra_items)):
        payload = []
        if main_range: payload.append([main_range, sess_id])
        for ra in st.session_state.ra_items:
            if ra.get('range'):
                ra_sid = [k for k, v in st.session_state.sessions.items() if v == ra['sess']][0]
                payload.append([ra['range'], ra_sid])
        
        if payload:
            payload_str = base64.b64encode(json.dumps(payload).encode()).decode()
            res_url = f"/results?pro_id={pro_id}&exam_id={exam_id}&exam_name={_quote(exam_name)}&college={_quote(scan_campus)}&payload={payload_str}"
            total_pat_iters = main_iters + sum(ra.get('iters', 0) for ra in st.session_state.ra_items if ra.get('range'))
            if total_pat_iters:
                st.caption(f"Ready to scan **{total_pat_iters:,}** pattern candidates (plus any standard ranges).")
            st.link_button(f"Run Scraper & View Results ({len(payload)} Batches)", url=res_url, width='stretch')

else: # Saved Profiles Mode
    st.sidebar.divider()
    st.sidebar.page_link("pages/analytics.py", label="Open Data Analytics", icon=":material/analytics:")
    st.sidebar.page_link("pages/pending_finder.py", label="Pending Finder", icon=":material/search:")
    st.sidebar.page_link("pages/gpa_projection.py", label="GPA Projection", icon=":material/trending_up:")
    st.sidebar.divider()
    
    # --- Create Manual Batch in Sidebar ---
    with st.sidebar.expander("Create Manual Batch", expanded=False, icon=":material/construction:"):
        st.write("Create a provisional batch without portal results.")
        PROFILE_NAME_PATTERN = re.compile(r'^(?:(?:mec|niter|sec|simt|fec)\s+)?(cse|eee|civil)\s+\d+$', re.IGNORECASE)
        
        if st.session_state.pop("clear_prov_inputs", False):
            st.session_state.prov_name_input = ""
            st.session_state.prov_regs_input = ""

        prov_college = st.selectbox("Campus", options=list(db.DU_COLLEGES.keys()), key="prov_college_sel")
        prov_name = st.text_input("Profile Name (e.g. cse 12 or mec cse 12)", placeholder="cse 12", key="prov_name_input")
        
        # Programs & Sessions
        p_list_prov = list(st.session_state.programs.values())
        p_keys_prov = list(st.session_state.programs.keys())
        p_sel_prov = st.selectbox("Program", options=p_list_prov, key="prov_pro_sel")
        pro_id_prov = p_keys_prov[p_list_prov.index(p_sel_prov)] if p_sel_prov in p_list_prov else ""
        
        s_list_prov = list(st.session_state.sessions.values())
        s_keys_prov = list(st.session_state.sessions.keys())
        s_sel_prov = st.selectbox("Session", options=s_list_prov, key="prov_sess_sel")
        sess_id_prov = s_keys_prov[s_list_prov.index(s_sel_prov)] if s_sel_prov in s_list_prov else ""
        
        regs_input = st.text_input("Registration Numbers", placeholder="e.g. 220101-220160", key="prov_regs_input")
        
        if st.button("Create Batch", type="primary", width="stretch", key="btn_create_prov"):
            if not prov_name or not regs_input or not pro_id_prov or not sess_id_prov:
                st.error("Please fill in all fields.")
            elif not PROFILE_NAME_PATTERN.match(prov_name):
                st.error("Must follow format: 'cse 12' or 'mec cse 12'")
            elif db.profile_exists(prov_name.lower().strip()):
                st.error("Profile already exists")
            else:
                parsed_regs = cs.parse_range(regs_input)
                if not parsed_regs:
                    st.error("Invalid registration range.")
                else:
                    # Remove duplicate registration numbers (ensure uniqueness)
                    parsed_regs = list(dict.fromkeys(parsed_regs))
                    db.save_provisional_profile(prov_name.lower().strip(), pro_id_prov, sess_id_prov, [(r,) for r in parsed_regs], college=prov_college)
                    st.session_state.clear_prov_inputs = True
                    st.success(f"Provisional batch '{prov_name}' created!")
                    st.cache_data.clear()
                    time.sleep(1)
                    st.rerun()

    with st.sidebar.expander("Import Sync Bundle", expanded=False, icon=":material/upload_file:"):
        st.caption("Import profiles & exam results exported from the online app into your local database.")
        sync_file = st.file_uploader("Sync Bundle (.json)", type=["json"], key="sync_bundle_uploader")
        if sync_file is not None and st.button("Import to Local Database", width="stretch", key="btn_import_sync_bundle"):
            try:
                bundle_data = json.loads(sync_file.getvalue().decode("utf-8"))
                import_status = db.import_profiles_bundle(bundle_data)
                st.cache_data.clear()
                st.success(f"Imported {len(import_status)} profile(s): {', '.join(f'{k} ({v})' for k, v in import_status.items())}")
                time.sleep(1)
                st.rerun()
            except Exception as exc:
                st.error(f"Import failed: {exc}")

    profiles = db.get_profiles()
    if not profiles:
        st.info("No saved profiles found. Run a scan or create a manual batch in the sidebar first!")
    else:
        st.sidebar.header("Profiles")
        avail_colleges = sorted({(p.get("college") or "FEC").upper() for p in profiles.values()})
        campus_opts = ["All"] + avail_colleges if len(avail_colleges) > 1 else avail_colleges
        default_c_idx = campus_opts.index("FEC") if "FEC" in campus_opts else 0
        selected_campus = st.sidebar.selectbox("Campus", campus_opts, index=default_c_idx, key="app_campus_filter")
        filtered_profiles = db.sort_profile_names(
            k for k in profiles.keys()
            if selected_campus == "All" or (profiles[k].get("college") or "FEC").upper() == selected_campus
        )
        p_selected = st.sidebar.selectbox("Select Profile", filtered_profiles or db.sort_profile_names(profiles.keys()), key="app_profile_select")
        profile_data = profiles[p_selected]
        is_prov = profile_data.get('is_provisional', False)
        _p_col_abbr = (profile_data.get('college') or 'FEC').upper()
        _p_col_full = db.resolve_college_full_name(_p_col_abbr)

        st.caption(f"Campus: **{_p_col_full} ({_p_col_abbr})**")
        st.header(f"Profile: {p_selected}")
        # Fetch exams once for this profile — reused by provisional check, classify, and add-student below
        exams_raw = cs.fetch_exams(profile_data.get('pro_id')) if profile_data.get('pro_id') else {}

        if is_prov:
            st.warning("**Provisional Batch** — Waiting for portal results to publish.", icon=":material/schedule:")
            
            # --- Check Portal CTA ---
            st.markdown("### Check Portal for Results")
            st.info("Check if DUCMC portal has published the first exam results for this batch.")
            
            if exams_raw:
                chk_exam_name = st.selectbox("Select Exam to Check Against", options=list(exams_raw.values()), key="chk_portal_exam")
                chk_exam_id = [k for k, v in exams_raw.items() if v == chk_exam_name][0]
                
                if st.button("Check Portal & Import", type="primary", width="stretch", key="btn_chk_prov"):
                    p_regs = profile_data.get('regs', [])
                    active_sess_id = profile_data.get('sess_id')
                    probe_regs = [r[0] for r in p_regs if str(r[1]) == str(active_sess_id)][:5]
                    
                    with st.spinner("Probing portal with sample students..."):
                        matched = False
                        for reg in probe_regs:
                            res_data, success = cs.fetch_student_result(reg, profile_data.get('pro_id'), active_sess_id, chk_exam_id)
                            if success and isinstance(res_data, dict) and 'GPA' in res_data:
                                matched = True
                                break
                        
                        if not matched:
                            st.warning("No results found on portal yet for this exam.", icon=":material/search_off:")
                        else:
                            st.success("Results found on portal! Redirecting to scraper...", icon=":material/check_circle:")
                            payload = [[f"{p_regs[0][0]}-{p_regs[-1][0]}", active_sess_id]]
                            payload_str = base64.b64encode(json.dumps(payload).encode()).decode()
                            st.markdown(f'<meta http-equiv="refresh" content="0; url=/results?profile={_quote(p_selected)}&exam_id={chk_exam_id}&exam_name={_quote(chk_exam_name)}">', unsafe_allow_html=True)
                            st.link_button("Launch Full Import & Promotion", url=f"/results?profile={_quote(p_selected)}&exam_id={chk_exam_id}&exam_name={_quote(chk_exam_name)}")
            st.divider()
 
        st.write(f"Students: {len(profile_data.get('regs', []))}")
        
        with st.expander("View Student List", icon=":material/list:"):
            p_regs = profile_data.get('regs', [])
            pro_id_p = profile_data.get('pro_id', '')
            links = []
            for r in p_regs:
                reg_no = r[0] if isinstance(r, list) else r
                name   = r[2] if isinstance(r, list) and len(r) > 2 else f"Reg {reg_no}"
                url = f"/transcript?reg={reg_no}&pro_id={_quote(str(pro_id_p))}&profile={_quote(p_selected)}"
                links.append(f"• [{name} ({reg_no})]({url})")
            st.markdown("\n".join(links))
 
        if exams_raw:
            p_regs = profile_data.get('regs', [])
            active_sess_id = profile_data.get('sess_id') or (p_regs[0][1] if p_regs else "Any")
            if not cs.SESSIONS_CACHE:
                cs.fetch_programs_and_sessions()
            active_sess_name = cs.SESSIONS_CACHE.get(str(active_sess_id), str(active_sess_id))
            probe_regs = [r[0] for r in p_regs if str(r[1]) == str(active_sess_id)][:5]
            _classify_key = f"classify_{profile_data.get('pro_id')}_{active_sess_id}"
            if _classify_key not in st.session_state:
                st.session_state[_classify_key] = cs.classify_exams(
                    exams_raw,
                    active_sess_name,
                    probe_regs=probe_regs,
                    pro_id=profile_data.get('pro_id'),
                    profile_name=p_selected
                )
            mains_dict, others_dict = st.session_state[_classify_key]
            
            st.markdown("<div style='text-align: center; color: var(--text-color); opacity: 0.6; font-size: 0.8rem; letter-spacing: 0.1em; margin-bottom: 20px; text-transform: uppercase;'>Main Batch Exams</div>", unsafe_allow_html=True)
            for eid, ename in mains_dict.items():
                url = f"/results?profile={_quote(p_selected)}&exam_id={eid}&exam_name={_quote(ename)}"
                st.markdown(f"• **[{ename}]({url})**")
            
            # --- NEW: Batch Scan Feature ---
            if mains_dict:
                st.write("")
                # Prepare batch payload: list of [id, name]
                batch_payload = [[eid, ename] for eid, ename in mains_dict.items()]
                batch_b64 = base64.b64encode(json.dumps(batch_payload).encode()).decode()
                batch_url = f"/results?profile={_quote(p_selected)}&batch_exams={batch_b64}"
                
                st.link_button("Batch Scan All Main Exams", url=batch_url, width='stretch', type="primary")
                st.caption("Automatic one-click scan of all detected main semester exams for this profile.")

            if others_dict:
                with st.expander("Other / Retake Exams"):
                    for eid, ename in others_dict.items():
                        url = f"/results?profile={_quote(p_selected)}&exam_id={eid}&exam_name={_quote(ename)}"
                        st.markdown(f"• **[{ename}]({url})**")

            # --- Add Student Feature ---
            with st.expander("Add Student to Profile"):
                st.caption("Manually add unknown or cross-session students to this profile by scanning the portal.")

                add_search_mode = st.radio(
                    "Search Method",
                    ["Standard Range / List", "Fixed-Digit Pattern (10-Digit)"],
                    horizontal=True,
                    key=f"add_search_mode_{p_selected}"
                )
                if add_search_mode == "Standard Range / List":
                    add_reg_input = st.text_input(
                        "Registration Number(s)",
                        placeholder="e.g., 937, 935-940, or 2022?54???",
                        key="add_student_regs"
                    )
                else:
                    add_reg_input, _, _ = ui.render_pattern_search_input(f"add_student_{p_selected}")
                
                # Session selection
                s_list_add = list(st.session_state.sessions.values())
                s_keys_add = list(st.session_state.sessions.keys())
                add_sess_name = st.selectbox("Session of Student(s)", options=s_list_add, key="add_student_sess")
                add_sess_id = s_keys_add[s_list_add.index(add_sess_name)] if add_sess_name in s_list_add else ""
                
                # Exam selection (all exams for this department)
                all_exam_names = list(exams_raw.values()) if exams_raw else []
                add_exam_name = st.selectbox("Scan Against Exam", options=all_exam_names, key="add_student_exam")
                add_exam_id = [k for k, v in exams_raw.items() if v == add_exam_name][0] if exams_raw and add_exam_name else ""

                skip_existing = st.checkbox(
                    "Skip students already in this profile",
                    value=True,
                    key=f"add_skip_existing_{p_selected}"
                )
                
                if st.button("Scan Students", key="add_student_scan_btn", width='stretch'):
                    if not add_reg_input or not add_exam_id:
                        st.error("Please provide valid registration number(s) / pattern and select an exam.")
                    else:
                        parsed_regs = cs.parse_range(add_reg_input)
                        if not parsed_regs:
                            st.error("Invalid registration number(s) or pattern.")
                        else:
                            if skip_existing:
                                existing_regs_set = {
                                    (int(r[0]), str(r[1])) if isinstance(r, (list, tuple)) else (int(r), 'AUTO')
                                    for r in profile_data.get('regs', [])
                                }
                                parsed_regs = [
                                    r for r in parsed_regs
                                    if (int(r), str(add_sess_id)) not in existing_regs_set
                                    and (int(r), 'AUTO') not in existing_regs_set
                                ]
                            if not parsed_regs:
                                st.info("All matching registration numbers are already in this profile for the selected session.")
                            else:
                                scan_tasks = [(int(r), str(add_sess_id), str(add_exam_id)) for r in parsed_regs]
                                add_target_col = (profile_data.get('college') or 'FEC').upper()
                                scan_threads = 30 if len(scan_tasks) > 50 else 15
                                use_pbar = len(scan_tasks) > 20
                                add_pbar = st.progress(0, text=f"Scanning 0/{len(scan_tasks)} candidates...") if use_pbar else None
                                add_status = st.empty() if use_pbar else None

                                def _add_progress(cur, tot, msg=None):
                                    pct = min(cur / tot, 1.0) if tot else 0.0
                                    add_pbar.progress(pct, text=f"Scanning {cur}/{tot} candidates...")
                                    if msg:
                                        add_status.caption(msg)

                                with st.spinner(f"Scanning {len(scan_tasks)} candidate(s) against portal..."):
                                    found_results = cs.run_batch_scan_engine(
                                        tasks=scan_tasks,
                                        pro_id=profile_data.get('pro_id'),
                                        exam_id=add_exam_id,
                                        all_sessions=st.session_state.sessions,
                                        progress_callback=_add_progress if use_pbar else None,
                                        target_college=add_target_col,
                                        num_threads=scan_threads
                                    )
                                if use_pbar:
                                    add_pbar.empty()
                                    add_status.empty()
                                if found_results:
                                    st.session_state['add_student_found'] = found_results
                                    st.session_state['add_student_sess_id'] = add_sess_id
                                    st.rerun()
                                else:
                                    st.warning("No new students found for those registrations in the selected exam.")
                
                # Display found students with checkboxes
                if 'add_student_found' in st.session_state and st.session_state['add_student_found']:
                    found = st.session_state['add_student_found']
                    existing_regs_set = {(r[0], str(r[1])) if isinstance(r, list) else (r, 'AUTO') for r in profile_data.get('regs', [])}
                    stored_sess_id = st.session_state.get('add_student_sess_id', 'AUTO')
                    new_in_found = sum(1 for res in found if (int(res.get('Registration No', res.get('Reg', 0))), str(stored_sess_id)) not in existing_regs_set)
                    dup_in_found = len(found) - new_in_found
                    
                    if dup_in_found:
                        st.warning(f"Found {len(found)} student(s) — {dup_in_found} already in profile (will update info if re-added).")
                    else:
                        st.success(f"Found {len(found)} new student(s):")
                    
                    selected = []
                    for i, res in enumerate(found):
                        reg = int(res.get('Registration No', res.get('Reg', '0')))
                        name = res.get('Name', 'Unknown')
                        is_dup = (reg, str(stored_sess_id)) in existing_regs_set
                        label = f"{'[Update] ' if is_dup else ''}{name} ({reg}){' — already in profile' if is_dup else ''}"
                        checked = st.checkbox(
                            label,
                            value=not is_dup,  # New students checked by default, duplicates unchecked
                            key=f"add_student_check_{i}"
                        )
                        if checked:
                            selected.append(res)
                    
                    col_confirm, col_cancel = st.columns(2)
                    with col_confirm:
                        if st.button("Confirm & Add Selected", width='stretch', type="primary"):
                            if not selected:
                                st.error("No students selected.")
                            else:
                                stored_sess_id = st.session_state.get('add_student_sess_id', 'AUTO')
                                # Check which students already exist in the profile
                                existing_regs = {(r[0], str(r[1])) if isinstance(r, list) else (r, 'AUTO') for r in profile_data.get('regs', [])}
                                new_count = 0
                                updated_count = 0
                                for res in selected:
                                    reg = int(res.get('Registration No', res.get('Reg', 0)))
                                    name = str(res.get('Name', 'Unknown'))
                                    if (reg, str(stored_sess_id)) in existing_regs:
                                        updated_count += 1
                                    else:
                                        new_count += 1
                                    db.upsert_student(p_selected, reg, name, str(stored_sess_id))
                                
                                # Cleanup
                                del st.session_state['add_student_found']
                                if 'add_student_sess_id' in st.session_state:
                                    del st.session_state['add_student_sess_id']
                                st.cache_data.clear()
                                # Informative feedback
                                if new_count and updated_count:
                                    st.success(f"Added {new_count} new student(s) and updated {updated_count} existing student(s) in '{p_selected}'.")
                                elif new_count:
                                    st.success(f"Added {new_count} new student(s) to '{p_selected}'!")
                                else:
                                    st.info(f"All {updated_count} student(s) already existed in '{p_selected}'. Their info has been refreshed.")
                                time.sleep(1.5)
                                st.rerun()
                    
                    with col_cancel:
                        if st.button("Cancel", width='stretch'):
                            del st.session_state['add_student_found']
                            if 'add_student_sess_id' in st.session_state:
                                del st.session_state['add_student_sess_id']
                            st.rerun()

            # --- Rescan & Manage Profile (Remove Students / Delete Profile) ---
            with st.expander("Rescan / Manage Profile", icon=":material/tune:"):
                rescan_opts = list(exams_raw.keys())
                rescan_eid = st.selectbox(
                    "Rescan or Scan Any Exam for This Profile",
                    options=rescan_opts,
                    format_func=lambda eid: cs.format_exam_name(exams_raw[eid]),
                    key=f"rescan_sel_{p_selected}"
                )
                if rescan_eid:
                    rescan_url = f"/results?profile={_quote(p_selected)}&exam_id={rescan_eid}&exam_name={_quote(exams_raw[rescan_eid])}"
                    st.link_button("Rescan Selected Exam", url=rescan_url, width='stretch')

                st.divider()
                p_regs_mgr = profile_data.get('regs', [])
                if p_regs_mgr:
                    stu_choices = {
                        f"{(r[2] if isinstance(r, list) and len(r) > 2 else 'Unknown')} ({r[0] if isinstance(r, list) else r}) [{r[1] if isinstance(r, list) and len(r) > 1 else 'AUTO'}]": (
                            int(r[0] if isinstance(r, list) else r),
                            str(r[1] if isinstance(r, list) and len(r) > 1 else 'AUTO')
                        )
                        for r in p_regs_mgr
                    }
                    to_remove = st.multiselect(
                        "Remove Student(s) from Profile",
                        options=list(stu_choices.keys()),
                        key=f"rm_stu_sel_{p_selected}"
                    )
                    if to_remove and st.button("Remove Selected Student(s)", key=f"rm_stu_btn_{p_selected}", width='stretch'):
                        for lbl in to_remove:
                            r_no, s_id = stu_choices[lbl]
                            db.remove_student_from_profile(p_selected, r_no, s_id)
                        st.cache_data.clear()
                        st.success(f"Removed {len(to_remove)} student(s) from '{p_selected}'.")
                        time.sleep(0.8)
                        st.rerun()

                st.divider()
                del_confirm = st.checkbox(f"Confirm permanent delete of '{p_selected}'", key=f"del_prof_chk_{p_selected}")
                if st.button("Delete Profile", type="primary", disabled=not del_confirm, key=f"del_prof_btn_{p_selected}", width='stretch'):
                    db.delete_profile(p_selected)
                    st.cache_data.clear()
                    st.success(f"Deleted profile '{p_selected}'.")
                    time.sleep(0.8)
                    st.rerun()
 
    st.divider()

ui.add_contact_section()
