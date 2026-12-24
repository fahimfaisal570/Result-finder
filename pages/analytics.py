import streamlit as st
import pandas as pd
import numpy as np
import os
import re
import altair as alt
import sys
import time
import json
import ui_components as ui

st.set_page_config(page_title="Result Analytics", page_icon="favicon.ico", layout="wide")
ui.inject_essential_ui()

# Add parent dir for database import
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import database as db
import cli_scraper as cs

# ---------------------------------------------------------------------------
# Helper Logic
# ---------------------------------------------------------------------------

@st.cache_data(ttl=60)
def load_base_df(profile_name, exam_id):
  results = db.get_student_data_for_exam(profile_name, exam_id)
  df = pd.DataFrame(results)
  return df

@st.cache_data(ttl=60)
def load_subject_df(profile_name, exam_id):
  results = db.get_subject_data_for_exam(profile_name, exam_id)
  return pd.DataFrame(results)

@st.cache_data(ttl=300)
def load_exams(profile_name):
  return db.get_exams_for_profile(profile_name)

@st.cache_data(ttl=300)
def load_retake_stats(profile_name):
  return db.get_retake_success_stats(profile_name)

@st.cache_data(ttl=300)
def load_batch_max_semester(profile_name):
  val = db.get_batch_max_semester(profile_name)
  return val if val > 0 else None

@st.cache_data(ttl=60)
def load_longitudinal(profile_name, max_semester):
  return db.get_longitudinal_data(profile_name, max_semester)

# ponytail: per-profile cached loop (<=5 campuses, ttl=60 for live edits);
# switch to single SQL IN query if Streamlit Cloud latency >500ms.
@st.cache_data(ttl=60)
def load_unified_exams(profile_names: tuple):
  return db.merge_unified_exams({p: db.get_exams_for_profile(p) for p in profile_names})

@st.cache_data(ttl=60)
def load_unified_base_df(profile_names: tuple, profile_colleges: tuple, exam_id: str):
  rows = []
  for pname, col in zip(profile_names, profile_colleges):
    for r in db.get_student_data_for_exam(pname, exam_id):
      r = dict(r)
      r["campus"] = col
      r["profile_name"] = pname
      r["student_key"] = db.make_unified_student_key(col, r.get("sess_id", "AUTO"), r["reg_no"])
      r["display_label"] = f"{r['name']} ({col} · {r['reg_no']})"
      rows.append(r)
  return pd.DataFrame(rows)

@st.cache_data(ttl=60)
def load_unified_subject_df(profile_names: tuple, profile_colleges: tuple, exam_id: str):
  rows = []
  for pname, col in zip(profile_names, profile_colleges):
    for r in db.get_subject_data_for_exam(pname, exam_id, exclude_retakes=False):
      r = dict(r)
      r["campus"] = col
      r["profile_name"] = pname
      r["student_key"] = db.make_unified_student_key(col, r.get("sess_id", "AUTO"), r["reg_no"])
      rows.append(r)
  return pd.DataFrame(db.filter_unified_cohort_subjects(rows, key_col="student_key"))

@st.cache_data(ttl=60)
def load_unified_max_semester(profile_names: tuple):
  vals = [db.get_batch_max_semester(p) for p in profile_names]
  mx = max(vals) if vals else 0
  return mx if mx > 0 else None

@st.cache_data(ttl=60)
def load_unified_longitudinal(profile_names: tuple, profile_colleges: tuple, max_semester):
  out = []
  for pname, col in zip(profile_names, profile_colleges):
    raw = db.get_longitudinal_data(pname, max_semester) or {}
    for reg, entries in raw.items():
      skey = db.make_unified_student_key(col, "BATCH", reg)
      for entry in entries:
        out.append({
          **entry,
          "reg_no": reg,
          "campus": col,
          "profile_name": pname,
          "student_key": skey,
          "display_label": f"{entry.get('name', 'Unknown')} ({col} · {reg})",
        })
  return pd.DataFrame(out) if out else None

def get_promotion_rules(exam_label):
  promo_target = None
  is_even_sem = False
  yr = None
  
  yr_match = re.search(r"(\d)[a-z]{2}\s*Yr", exam_label, re.IGNORECASE)
  if not yr_match:
    yr_match = re.search(r"(\d)[a-z]{2}\s*Year", exam_label, re.IGNORECASE)
    
  sem_match = re.search(r"(\d)[a-z]{2}\s*Sem", exam_label, re.IGNORECASE)
  if not sem_match:
    sem_match = re.search(r"(\d)[a-z]{2}\s*Semester", exam_label, re.IGNORECASE)
    
  if sem_match:
    sem = int(sem_match.group(1))
    is_even_sem = (sem % 2 == 0)
    if not yr_match:
      yr = (sem - 1) // 2 + 1
      
  if yr_match:
    yr = int(yr_match.group(1))
    
  # Tier system abolished: all years now use the same 2.0 floor (was 2.0/2.25/2.5/None).
  # Year 4 still has no promotion check (graduation criteria differ).
  if yr is not None:
    if yr in (1, 2, 3): promo_target = 2.00
    # yr == 4: promo_target stays None

  return promo_target, is_even_sem, yr

# ---------------------------------------------------------------------------
# UI Setup
# ---------------------------------------------------------------------------

st.page_link("app.py", label="← Back to Dashboard", icon=":material/arrow_back:")
_analytics_campus_banner = st.empty()
st.title("Integrated Batch Analytics")
st.markdown("Measuring first-chance performance, cohort bottlenecks, and strategic eligibility.")

profiles = db.get_profiles()
if not profiles:
  st.warning("No saved profiles found. Run a scan first.")
  st.stop()

# ---------------------------------------------------------------------------
# SIDEBAR — Connectivity & Selection
# ---------------------------------------------------------------------------
st.sidebar.header("Slice & Dice (OLAP)")

avail_colleges = sorted({(p.get("college") or "FEC").upper() for p in profiles.values()})
campus_opts = ["All"] + avail_colleges if len(avail_colleges) > 1 else avail_colleges
default_c_idx = campus_opts.index("FEC") if "FEC" in campus_opts else 0
_prev_campus_val = st.session_state.get("analytics_campus_sel", campus_opts[default_c_idx])
if _prev_campus_val not in campus_opts:
  _prev_campus_val = campus_opts[default_c_idx]
  st.session_state["analytics_campus_sel"] = _prev_campus_val

# Initialize Department multi-select state (All = toggle, CSE/EEE/Civil = radio)
if "analytics_all_mode" not in st.session_state:
  st.session_state["analytics_all_mode"] = False
if "analytics_dept_val" not in st.session_state:
  st.session_state["analytics_dept_val"] = "CSE"
if "analytics_dept_multi" not in st.session_state:
  st.session_state["analytics_dept_multi"] = ["CSE"]

def _on_analytics_dept_change():
  new_all, new_dept = db.resolve_dept_multi_state(
    st.session_state.get("analytics_dept_multi"),
    prev_all=st.session_state.get("analytics_all_mode", False),
    prev_dept=st.session_state.get("analytics_dept_val", "CSE"),
    selected_campus=st.session_state.get("analytics_campus_sel", "FEC"),
  )
  st.session_state["analytics_all_mode"] = new_all
  st.session_state["analytics_dept_val"] = new_dept
  st.session_state["analytics_dept_multi"] = (["All", new_dept] if new_all else [new_dept])

selected_campus = st.sidebar.selectbox(
  "Select Campus:",
  campus_opts,
  index=campus_opts.index(_prev_campus_val),
  key="analytics_campus_sel",
  disabled=bool(st.session_state.get("analytics_all_mode", False)),
)

# Enforce non-FEC clamp before rendering segmented_control
_is_non_fec_sel = str(selected_campus).strip().upper() not in ("FEC", "ALL", "ALL CAMPUSES")
if _is_non_fec_sel and st.session_state.get("analytics_dept_val") != "CSE":
  st.session_state["analytics_dept_val"] = "CSE"
  st.session_state["analytics_dept_multi"] = (["All", "CSE"] if st.session_state.get("analytics_all_mode") else ["CSE"])

_blackout_eee_civil = bool(st.session_state.get("analytics_all_mode", False)) or _is_non_fec_sel
if _blackout_eee_civil:
  st.markdown(
    "<style>[data-testid='stSidebar'] .st-key-analytics_dept_multi button:nth-of-type(n+3){opacity:0.22!important;pointer-events:none!important;background:var(--background-color)!important;}</style>",
    unsafe_allow_html=True,
  )

st.sidebar.segmented_control(
  "Department",
  ["All", "CSE", "EEE", "Civil"],
  selection_mode="multi",
  key="analytics_dept_multi",
  on_change=_on_analytics_dept_change,
)

is_unified_mode = bool(st.session_state.get("analytics_all_mode", False))
selected_dept = "CSE" if is_unified_mode else st.session_state.get("analytics_dept_val", "CSE")
_id_col = "student_key" if is_unified_mode else "reg_no"
_unified_batch_num = None

if is_unified_mode:
  _cse_batch_groups = db.group_profiles_by_batch(profiles, dept="CSE")
  if not _cse_batch_groups:
    st.warning("No CSE batches found for unified all-campus analytics.")
    st.stop()
  _u_batch_nums = sorted(_cse_batch_groups.keys())
  _u_batch_key = "analytics_unified_batch_sel"
  if _u_batch_key in st.session_state and st.session_state[_u_batch_key] not in _u_batch_nums:
    st.session_state[_u_batch_key] = _u_batch_nums[-1]
  _unified_batch_num = st.sidebar.selectbox(
    "Select Batch:",
    _u_batch_nums,
    index=len(_u_batch_nums) - 1,
    format_func=lambda b: f"CSE {b:02d} ({len(_cse_batch_groups[b])} campus{'es' if len(_cse_batch_groups[b]) != 1 else ''})",
    key=_u_batch_key,
  )
  active_profiles = db.sort_profile_names(_cse_batch_groups[_unified_batch_num])
  active_profiles_t = tuple(active_profiles)
  active_colleges_t = tuple((profiles.get(p, {}).get("college") or "FEC").upper() for p in active_profiles)
  profile_name = active_profiles[0]
  scope_key = f"ALL_{selected_dept}_{_unified_batch_num:02d}"
  exams = load_unified_exams(active_profiles_t)
  _is_provisional = all(profiles.get(p, {}).get("is_provisional", False) for p in active_profiles)
else:
  sorted_profiles = db.sort_profile_names(
      k for k, v in profiles.items()
      if (selected_campus == "All" or (v.get("college") or "FEC").upper() == selected_campus)
      and db.get_dept_from_profile(k).upper() == selected_dept.upper()
  )
  if not sorted_profiles:
    sorted_profiles = db.sort_profile_names(profiles.keys())
  profile_name = st.sidebar.selectbox("Select Batch:", sorted_profiles)
  active_profiles = [profile_name]
  active_profiles_t = (profile_name,)
  active_colleges_t = ((profiles.get(profile_name, {}).get("college") or "FEC").upper(),)
  scope_key = profile_name
  _active_col_abbr = active_colleges_t[0]
  _active_col_full = db.resolve_college_full_name(_active_col_abbr)
  _analytics_campus_banner.caption(f"Campus: **{_active_col_full} ({_active_col_abbr})**")
  exams = load_exams(profile_name)
  _is_provisional = profiles.get(profile_name, {}).get('is_provisional', False)

if not exams and not _is_provisional:
  st.warning("No exam data found for this batch. Ingest a semester first.")
  st.stop()

if not exams and _is_provisional:
  st.info(
    "🔶 **Provisional Batch** — No exam results published yet. "
    "The exam monitor will auto-detect, scan, run readd detection, "
    "and promote this batch when results appear on the portal."
  )
  
  # --- Student Roster ---
  if is_unified_mode:
    roster = [
      {"Campus": (profiles.get(p, {}).get("college") or "FEC").upper(), "Reg No": r[0], "Session": r[1], "Name": r[2]}
      for p in active_profiles
      for r in profiles.get(p, {}).get("regs", [])
    ]
  else:
    p_data = profiles.get(profile_name, {})
    roster = [{"Reg No": r[0], "Session": r[1], "Name": r[2]} for r in p_data.get("regs", [])]
  if roster:
    with st.expander(f"📋 Student Roster ({len(roster)} students)", expanded=False):
      st.dataframe(pd.DataFrame(roster), hide_index=True, width="stretch")
  
  # --- Link to GPA Projection Page ---
  st.divider()
  st.page_link("pages/gpa_projection.py", label="Open GPA Projection & Graduation Planner →", icon=":material/trending_up:")
  st.caption("Use the standalone GPA Projection page to simulate graduation CGPA for this batch.")
  
  ui.add_contact_section()
  st.stop()

exam_options = {ui.format_exam_label(e): e for e in exams}
selected_label = st.sidebar.selectbox("Select Semester:", list(exam_options.keys()))
selected_exam = exam_options[selected_label]
exam_id    = selected_exam['exam_id']

st.sidebar.divider()

# ---------------------------------------------------------------------------
# Exam Management expander
# ---------------------------------------------------------------------------
with st.sidebar.expander("Exam Management", expanded=False):
  scanned_at = selected_exam.get('scanned_at')
  scan_time = time.strftime('%Y-%m-%d %H:%M', time.localtime(scanned_at)) if scanned_at else "Unknown"
  st.markdown(f"**Exam ID:** `{exam_id}`")
  if is_unified_mode:
    st.markdown(f"**Campuses in batch:** {len(active_profiles)}")
    st.markdown(f"**Last scanned:** {scan_time}")
    st.caption("Switch to an individual campus to delete an exam scan.")
  else:
    st.markdown(f"**Students ingested:** {selected_exam.get('student_count','?')}")
    st.markdown(f"**Last scanned:** {scan_time}")
    st.markdown("---")
    st.markdown("**Danger Zone**")
    confirm_delete = st.checkbox("Confirm — I want to delete this exam scan", key=f"del_confirm_{exam_id}")
    if st.button("Delete This Exam Scan", type="primary", disabled=not confirm_delete):
      db.delete_exam(profile_name, exam_id)
      st.cache_data.clear()
      st.success(f"Exam `{exam_id}` deleted. Student roster preserved.")
      st.rerun()

# ---------------------------------------------------------------------------
# Load data scoped to selected exam
# ---------------------------------------------------------------------------
if is_unified_mode:
  df_raw = load_unified_base_df(active_profiles_t, active_colleges_t, exam_id)
  df_sub_raw = load_unified_subject_df(active_profiles_t, active_colleges_t, exam_id)
  max_semester = load_unified_max_semester(active_profiles_t)
  df_longitudinal = load_unified_longitudinal(active_profiles_t, active_colleges_t, max_semester)
  if not df_raw.empty:
    _col_counts = df_raw.groupby("campus")["student_key"].nunique()
    _present_cols = set(_col_counts.index)
    _ordered_parts = [f"{c} ({int(_col_counts[c])})" for c in sorted(_present_cols)]
    _analytics_campus_banner.caption(
      f"Scope: **Unified All-Campus CSE {_unified_batch_num:02d}** — "
      + " · ".join(_ordered_parts)
      + f" | **{len(df_raw)} students**"
    )
    _missing_cols = [c for c in sorted(set(active_colleges_t)) if c not in _present_cols]
    if _missing_cols:
      st.caption(f"Missing results for this exam: {', '.join(_missing_cols)}")
  else:
    _analytics_campus_banner.caption(f"Scope: **Unified All-Campus CSE {_unified_batch_num:02d}** — No results for this exam")
else:
  df_raw   = load_base_df(profile_name, exam_id)
  df_sub_raw = load_subject_df(profile_name, exam_id)
  max_semester = load_batch_max_semester(profile_name)
  _longitudinal_raw = load_longitudinal(profile_name, max_semester)
  if _longitudinal_raw:
    df_longitudinal = pd.DataFrame([
      {**entry,'reg_no': reg}
      for reg, entries in _longitudinal_raw.items()
      for entry in entries
    ])
  else:
    df_longitudinal = None

if df_raw.empty:
  st.info("No exam results found for this semester. Try selecting a different exam or rescanning.")
  st.stop()

# --- Readd Notification Disclaimer ---
notify_file = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "readd_notifications.json")
try:
  if os.path.exists(notify_file):
    with open(notify_file, "r") as nf:
      notif_data = json.load(nf)
    _readd_labels = []
    for _np in active_profiles:
      _nkey = f"{_np}_{exam_id}"
      if _nkey in notif_data and notif_data[_nkey]:
        _ncol = (profiles.get(_np, {}).get("college") or "FEC").upper()
        for r in notif_data[_nkey]:
          _tag = f" [{_ncol}]" if is_unified_mode else ""
          _readd_labels.append(f"{r['name']} ({r['reg_no']}){_tag}")
    if _readd_labels:
      st.caption(f"**Note:** {', '.join(_readd_labels)} joined this batch in this exam (Readmitted).")
except Exception:
  pass
# --------------------------------------


# ---------------------------------------------------------------------------
# SIDEBAR — Slice & Dice filters
# ---------------------------------------------------------------------------
if not df_sub_raw.empty:
  _tot_stus = df_raw[_id_col].nunique() if not df_raw.empty else len(df_sub_raw[_id_col].unique())
  _counts = df_sub_raw.groupby('subject_code')[_id_col].nunique()
  _min_th = max(2, int(_tot_stus * 0.15)) if _tot_stus >= 5 else 1
  default_cohort_subjects = sorted(_counts[_counts >= _min_th].index.tolist())
  subjects_available = sorted(df_sub_raw['subject_code'].unique().tolist())
else:
  default_cohort_subjects = []
  subjects_available = []

selected_subjects = st.sidebar.multiselect("Slice by Subjects:", subjects_available, default=default_cohort_subjects)
cgpa_range     = st.sidebar.slider("CGPA Range:", 0.0, 4.0, (0.0, 4.0))

st.sidebar.divider()
show_strategic_brief = st.sidebar.toggle("Strategic Insights Mode", value=False, help="Display an executive summary for the Department Head.")
st.sidebar.info("Analytics engine optimized for university graduation standards.")

# ---------------------------------------------------------------------------
# INCOMPLETE HISTORY DETECTION (Readd / Cross-Batch Students)
# Checks if any student has fewer exam records than the profile's scan count.
# This is the signature of a readd student whose previous batch semesters
# were never scanned into this profile.
# ---------------------------------------------------------------------------
_incomplete_students = []
for _ip in active_profiles:
  _icol = (profiles.get(_ip, {}).get("college") or "FEC").upper()
  for _item in db.get_incomplete_history_students(_ip):
    _item["source_profile"] = _ip
    _item["campus"] = _icol
    _incomplete_students.append(_item)
if _incomplete_students:
  with st.expander(
    f"Incomplete Scan History Detected — {len(_incomplete_students)} Student(s)",
    expanded=False
  ):
    st.warning(
      "The following student(s) have fewer semester records than this batch has published. "
      "They are likely **readd or newly added students** whose results were not scanned into this profile yet. "
      "Click **Scan & Fix** to retrieve their full academic history from the portal and recalculate their CGPA accurately."
    )

    for _s in _incomplete_students:
      _src_prof = _s["source_profile"]
      _p_data = profiles.get(_src_prof, {})
      _pro_id = _p_data.get("pro_id", "")
      _col1, _col2 = st.columns([4, 1])
      _campus_tag = f" `[{_s['campus']}]`" if is_unified_mode else ""
      _col1.markdown(
        f"**{_s['name']}** &nbsp; `{_s['reg_no']}`{_campus_tag} &nbsp;|&nbsp; "
        f"Found **{_s['student_exam_count']}** / **{_s['profile_exam_count']}** semester(s)"
      )
      _fix_key = f"fix_{_src_prof}_{_s['reg_no']}_{_s.get('sess_id', 'AUTO')}"
      if _col2.button("Scan & Fix", key=_fix_key, type="primary"):

        st.info(f"Scanning full academic history for **{_s['name']}** ({_s['reg_no']})…")

        # Fetch portal session list and full exam catalogue for this program
        with st.spinner("Fetching portal data…"):
          _programs, _sessions = cs.fetch_programs_and_sessions()
          _all_exams = cs.fetch_exams(_pro_id) if _pro_id else {}

        if not _all_exams:
          st.error("Could not load exam list. Portal may be down.")
        else:
          # Smart Scope: filter exams to the student's cohort year
          _sess_id = _s.get("sess_id", "AUTO") or "AUTO"
          _filtered_eids = cs.get_relevant_exams(_sess_id, _sessions, _all_exams)
          _tasks = [(_s['reg_no'], _sess_id, _eid) for _eid in _filtered_eids]

          _prog_bar = st.progress(0, text=f"Scanning {len(_filtered_eids)} exams…")
          def _fix_progress(cur, tot, txt=None):
            _prog_bar.progress(cur / tot if tot else 0,
                      text=txt or f"Scanned {cur}/{tot}")

          with st.spinner("Running deep scan (1–3 min)…"):
            _history = cs.run_batch_scan_engine(
              tasks=_tasks,
              pro_id=_pro_id,
              exam_id="0",
              all_sessions=_sessions,
              progress_callback=_fix_progress,
              num_threads=30
            )
          _prog_bar.empty()

          if not _history:
            st.warning("No results found. Portal may be busy. Try again later.")
          else:
            _saved = db.save_cross_batch_history(
              profile_name=_src_prof,
              reg_no=_s['reg_no'],
              scanned_history=_history,
              exam_name_map=_all_exams
            )
            if _saved:
              st.success(
                f"Successfully resolved **{_saved}** semester(s) for "
                f"**{_s['name']}**. Analytics will now reflect the correct CGPA."
              )
              st.cache_data.clear()
              st.rerun()
            else:
              st.warning("Scan completed but no new main semester data was found for this student.")

# ---------------------------------------------------------------------------
# Apply filters
# ---------------------------------------------------------------------------
df_sub = df_sub_raw[df_sub_raw['subject_code'].isin(selected_subjects)].copy() if not df_sub_raw.empty else df_sub_raw
df_main = df_raw[(df_raw['cgpa'] >= cgpa_range[0]) & (df_raw['cgpa'] <= cgpa_range[1])].copy()

# Resilience Detection: Is this the first semester scan?
# In 1st Sem, portal often repeats GPA as CGPA. Detect by equality or sum.
is_first_sem = (df_main['cgpa'].sum() == 0) or \
        (df_main['gpa'].equals(df_main['cgpa'])) or \
        ("1st Yr 1st Sem" in selected_label)

def get_clean_subject_pivot(df_sub, mode="standardized", show_code=False, hide_rare_retakes=True, index_col="reg_no"):
    if df_sub.empty:
        return pd.DataFrame(), []
        
    total_students = df_sub[index_col].nunique()
    if total_students == 0:
        return pd.DataFrame(), []
        
    counts = df_sub.groupby('subject_code')[index_col].nunique()
    
    min_cohort_threshold = max(2, int(total_students * 0.15)) if total_students >= 5 else 1
    retake_subs = counts[counts < min_cohort_threshold].index.tolist()
    
    if mode == "full_raw":
        return df_sub.pivot_table(index=index_col, columns='subject_code', values='gp', aggfunc='first'), retake_subs

    df_clean = df_sub[~df_sub['subject_code'].isin(retake_subs)] if hide_rare_retakes else df_sub
    
    if mode == "raw_cohort":
        if df_clean.empty:
            return pd.DataFrame(), retake_subs
        return df_clean.pivot_table(index=index_col, columns='subject_code', values='gp', aggfunc='first'), retake_subs

    clean_counts = df_clean.groupby('subject_code')[index_col].nunique()
    core_subs = clean_counts[clean_counts >= max(2, int(total_students * 0.6))].index.tolist()
    elec_subs = clean_counts[clean_counts < max(2, int(total_students * 0.6))].index.tolist()
    
    records = []
    for key_val, grp in df_clean.groupby(index_col):
        row = {index_col: key_val}
        for cs in core_subs:
            sub_row = grp[grp['subject_code'] == cs]
            row[cs] = sub_row['gp'].iloc[0] if not sub_row.empty else None
            
        elec_grp = grp[grp['subject_code'].isin(elec_subs)].sort_values('subject_code')
        for i, (_, erow) in enumerate(elec_grp.iterrows(), 1):
            col_name = f'Elective {i}'
            val = erow['gp']
            row[col_name] = f'{val:.2f} ({erow["subject_code"]})' if show_code else val
            
        records.append(row)
        
    df_out = pd.DataFrame(records)
    if not df_out.empty:
        df_out = df_out.set_index(index_col)
    return df_out, retake_subs

df_pivot, _retake_subs_detected = get_clean_subject_pivot(df_sub, mode="raw_cohort", hide_rare_retakes=True, index_col=_id_col)

# Extract promotion conditions
promo_target, is_even_sem, promo_yr = get_promotion_rules(selected_label)


# ---------------------------------------------------------------------------
# STRATEGIC INSIGHT BRIEF
# ---------------------------------------------------------------------------
# ---------------------------------------------------------------------------
# Deep Analysis Helpers (shared by Strategic Insights + GPA Projection tab)
# ---------------------------------------------------------------------------
if '_deep_cache' not in st.session_state:
  st.session_state._deep_cache = {} # keyed by f"{profile_name}_{reg}"

_p_data_init = profiles.get(profile_name, {})
_pro_id_init = _p_data_init.get("pro_id", "")
if _pro_id_init:
  ui.pre_warm_resources(_pro_id_init)


def _render_deep_result(result, reg, name="", sess_id="AUTO", src_profile=None):
  """Render the deep analysis result inline."""
  _target_prof = src_profile or profile_name
  if result is None:
    cache_key = f"{_target_prof}_{reg}_{sess_id}"
    retry_key = f"retry_{_target_prof}_{exam_id}_{reg}_{sess_id}"
    cols_err = st.columns([0.05, 0.55, 0.4])
    with cols_err[1]:
      st.caption("⚠ Could not fetch records — portal may be busy or student not found.")
    with cols_err[2]:
      if st.button("Retry", key=retry_key, help="Re-run deep analysis for this student"):
        del st.session_state._deep_cache[cache_key]
        st.rerun()
    return

  # --- True CGPA vs Official ---
  diff = result['cgpa_diff']
  diff_str = f"+{diff:.2f}" if diff > 0 else f"{diff:.2f}"

  cols = st.columns([1, 1, 1])
  with cols[0]:
    st.metric(
      "True CGPA",
      f"{result['true_cgpa']:.2f}",
      delta=f"{diff_str} vs official {result['official_cgpa']:.2f}",
      delta_color="normal" if diff >= 0 else "inverse"
    )
  with cols[1]:
    if result['precise_target_gpa'] > 0:
      target_val = result['precise_target_gpa']
      if target_val > 4.0:
        st.metric("Precise Target GPA", "Impossible", delta=f"{target_val:.2f} > 4.00", delta_color="inverse")
      else:
        st.metric("Precise Target GPA", f"{target_val:.2f}",
             delta=f"Next sem ({result['next_sem_credits']:.2f} cr)")
    else:
      st.metric("Target GPA", "N/A", delta="Even sem / computed")
  with cols[2]:
    st.metric("Pending Retakes", f"{result['pending_retake_count']}",
         delta=f"{result['total_credits']:.2f} cr completed")

  # --- Pending retakes detail ---
  if result['pending_retakes']:
    with st.expander(f" {result['pending_retake_count']} Subject(s) Still Failing"):
      for pr in result['pending_retakes']:
        gp_display = f"{pr['gp']:.2f}" if pr['gp'] > 0 else "F"
        badge = "—" if pr['source'] =='retake_improved' else "—"
        st.markdown(f"{badge} **{pr['code']}** — GP: {gp_display} ({pr['credit']:.2f} cr)")

  st.caption(f"&nbsp;&nbsp;&nbsp;&nbsp; Analyzed {result['effective_grade_count']} subjects across {result['semesters_found']} semester(s)")

# Pre-calculate personas and insights for the brief and tabs
archetypes = db.get_performance_archetypes(df_pivot, df_main, promo_target=promo_target, is_even_sem=is_even_sem, is_first_sem=is_first_sem, promo_yr=promo_yr, id_col=_id_col)
insights = db.get_strategic_insights(df_main, df_sub, df_pivot, archetypes, is_first_sem=is_first_sem, id_col=_id_col)

if show_strategic_brief:
  
  with st.container(border=True):
    st.subheader("Strategic Analysis Brief")
    
    m_col1, m_col2, m_col3, m_col4 = st.columns(4)
    
    # Metric 1: Performance / Momentum
    if is_first_sem:
      m_col1.metric("Mean Semester GPA", f"{insights.get('mean_gpa', 0):.2f}", 
             delta="Initial Baseline")
    else:
      momentum = insights.get('batch_momentum', 0)
      rounded_mom = round(momentum, 2)
      delta_text = "Improving" if rounded_mom > 0 else ("Declining" if rounded_mom < 0 else "Steady")
      m_col1.metric("Batch Momentum", f"{momentum:+.2f}" if rounded_mom != 0.0 else "0.00", 
             delta=delta_text,
             delta_color="normal" if rounded_mom != 0.0 else "off")
    
    # Metric 2: Honours Pipeline
    m_col2.metric("Honours Pipeline", f"{insights.get('honours_count', 0)}", 
           f"{insights.get('honours_pct', 0):.1f}% of batch")
    
    # Metric 3: Active Risk
    m_col3.metric("Active Risk Case", f"{insights.get('risk_count', 0)}" if not is_first_sem else "N/A", 
           "Slipping / Critical" if not is_first_sem else "Baseline Semester")
    
    # Metric 4: Discovery / Trend
    m_col4.metric("Rising Stars" if not is_first_sem else "Top Potential", 
           f"{insights.get('improving_count', 0)}" if not is_first_sem else f"{insights.get('honours_count', 0)}", 
           "Positive Trend" if not is_first_sem else "High Performers")

    st.markdown("---")
    
    # Narrative Section
    b_col1, b_col2 = st.columns(2)
    
    with b_col1:
      st.markdown("##### Academic Pressures")
      
      def _render_student_list(student_data):
        for reg, name, target, sess_id in student_data:
          show_target = not is_even_sem or target > 4.0
          _src_prof = profile_name
          _campus_tag = ""
          if is_unified_mode and not df_main.empty:
            _match = df_main[(df_main["reg_no"] == reg) & (df_main["sess_id"] == sess_id) & (df_main["name"] == name)]
            if _match.empty:
              _match = df_main[(df_main["reg_no"] == reg) & (df_main["sess_id"] == sess_id)]
            if not _match.empty:
              _src_prof = str(_match.iloc[0]["profile_name"])
              _campus_tag = f" `[{_match.iloc[0]['campus']}]`"
          
          if show_target:
            target_str = f"Target: **{target:.2f}**" if target <= 4.0 else "**Impossible (>4.0)**"
            st.markdown(f"&nbsp;&nbsp;&nbsp;&nbsp;• **{name}** `{reg}`{_campus_tag} &nbsp;|&nbsp; Next Sem {target_str}")
          else:
            st.markdown(f"&nbsp;&nbsp;&nbsp;&nbsp;• **{name}** `{reg}`{_campus_tag}")

          # Deep Analysis button
          cache_key = f"{_src_prof}_{reg}_{sess_id}"
          btn_key = f"deep_{_src_prof}_{exam_id}_{reg}_{sess_id}"

          if cache_key in st.session_state._deep_cache:
            cached = st.session_state._deep_cache[cache_key]
            _render_deep_result(cached, reg, name, sess_id, src_profile=_src_prof)
          else:
            if st.button("Deep Analysis", key=btn_key, help=f"Fetch full record for {name} and compute precise CGPA, target, and pending retakes"):
              with st.spinner(f"Scanning full academic history for {name} ({reg})… This takes 1-2 minutes."):
                _pro_id = profiles.get(_src_prof, {}).get("pro_id", "")
                result = ui.run_deep_analysis(reg, sess_id, _src_prof, _pro_id, selected_label)
              st.session_state._deep_cache[cache_key] = result
              st.rerun()

      m_ct = len(insights.get('readd_students', []))
      f_ct = len(insights.get('failed_students', []))
      c_ct = len(insights.get('critical_students', []))
      r_ct = len(insights.get('risk_students', []))

      if m_ct > 0:
        st.error(f"**Readd Alert:** {m_ct} Student(s) have too high of a credit/GP deficit to meet Year {promo_yr} {promo_target} CGPA threshold.")
        _render_student_list(insights.get('readd_students', []))
      if f_ct > 0:
        st.error(f"**Failed Promotion:** {f_ct} Student(s) did not meet the Year {promo_yr} {promo_target} CGPA promotion threshold.")
        _render_student_list(insights.get('failed_students', []))
      if c_ct > 0:
        st.error(f"**Critically At-Risk:** {c_ct} Student(s) are below the Year {promo_yr} {promo_target} CGPA threshold. High probability of failing promotion.")
        _render_student_list(insights.get('critical_students', []))
      if r_ct > 0:
        st.warning(f"**At-Risk:** {r_ct} Student(s) are hovering dangerously close (+0.15 margin) to the Year {promo_yr} {promo_target} cutoff.")
        _render_student_list(insights.get('risk_students', []))
      
      if 'bottleneck' in insights:
        st.warning(f"**Bottleneck Identified:** The subject **{insights['bottleneck']}** has the lowest cohort average (**{insights['bottleneck_gp']} GP**).")
      
      if 'synergy' in insights:
        s1, s2, val = insights['synergy']
        st.info(f"**Syllabus Synergy:** High performance correlation (**{val}**) detected between **{s1}** and **{s2}**.")

    with b_col2:
      st.markdown("##### Leadership Intelligence")
      if is_first_sem:
        st.info("**Initial Talent Discovery:** This is the baseline semester. Use this scan to identify the natural technical aptitude of the new cohort.")
      else:
        momentum = insights.get('batch_momentum', 0)
        mom_str = f"{momentum:+.2f}" if round(momentum, 2) != 0.0 else "0.00"
        st.info(f"**Batch Momentum:** {mom_str} GP points shift compared to historical CGPA.")

st.divider()

# ---------------------------------------------------------------------------
# TABS
# ---------------------------------------------------------------------------
tabs = st.tabs(["Baseline Insight", "Trends", "Advanced Patterns", "Cube Pivot", "Clearing List", "Campus Comparison"])

# =========================================================================
# TAB 1: BASELINE
# =========================================================================
with tabs[0]:
  has_failed_count = int(df_main['first_chance_fail'].sum())
  all_passed_count = len(df_main) - has_failed_count
  pass_rate = (all_passed_count / len(df_main)) * 100 if not df_main.empty else 0

  # Calculate medians and total active students
  valid_gpas = df_main[df_main['gpa'] > 0]['gpa']
  valid_cgpas = df_main[df_main['cgpa'] > 0]['cgpa']
  mean_gpa = valid_gpas.mean() if not valid_gpas.empty else 0.0
  mean_cgpa = valid_cgpas.mean() if not valid_cgpas.empty else 0.0
  total_active_students = len(df_main)

  # High-End Metric Cards Row 1
  met_row1 = st.columns(3)
  with met_row1[0]:
    if is_first_sem:
      st.metric("Batch Mean GPA", f"{insights.get('mean_gpa', 0.0):.2f}")
    else:
      mom_val = insights.get('batch_momentum', 0.0)
      mom_str = f"{mom_val:+.2f} GP" if round(mom_val, 2) != 0.0 else "0.00 GP"
      st.metric("Batch Momentum", mom_str, help="Shift compared to historical baseline CGPA")
  with met_row1[1]:
    st.metric("Honours Roster", f"{insights.get('honours_count', 0)} ({insights.get('honours_pct', 0.0):.1f}%)", help="Students with CGPA >= 3.50")
  with met_row1[2]:
    st.metric("Active Students", f"{total_active_students}", help="Total students with active results in this semester")

  # High-End Metric Cards Row 2
  met_row2 = st.columns(3)
  with met_row2[0]:
    st.metric("Average CGPA", f"{mean_cgpa:.2f}" if not is_first_sem else "N/A", help="Average CGPA value of the batch up to this semester")
  with met_row2[1]:
    st.metric("Average GPA", f"{mean_gpa:.2f}", help="Average GPA value of this semester's results")
  with met_row2[2]:
    st.metric("Overall Pass Rate (1st Attempt)", f"{pass_rate:.1f}%", help="Percentage of students who passed all subjects in their first attempt.")

  st.divider()

  # Row 1: GPA Distribution & First-Chance Pass Ratio aligned side-by-side
  row1_c1, spacer, row1_c2 = st.columns([1.2, 0.1, 1.2])

  with row1_c1:
    st.markdown("#### GPA Distribution (This Semester Only)")
    st.markdown("<div style='height: 18px;'></div>", unsafe_allow_html=True)
    dist_df = df_main[df_main['gpa'] > 0].copy()
    
    # High-leverage axis anchoring: Remove the'0.0 - 2.0' void
    curr_min = dist_df['gpa'].min() if not dist_df.empty else 0.0
    axis_start = max(0.0, float(np.floor(curr_min * 5) / 5) - 0.2)
    
    dist_chart = alt.Chart(dist_df).mark_bar().encode(
      alt.X("gpa:Q",
         bin=alt.Bin(maxbins=40, extent=[axis_start, 4.0], step=0.05), # Preciser bins
         title="Semester GPA (GPA)",
         scale=alt.Scale(domain=[axis_start, 4], nice=False)),
      alt.Y('count()', title='Student Count'),
      tooltip=[
        alt.Tooltip('gpa:Q', bin=alt.Bin(maxbins=40, extent=[axis_start, 4.0], step=0.05), title='GPA Band'),
        alt.Tooltip('count()', title='Students')
      ]
    ).properties(height=300)
    st.altair_chart(dist_chart, width='stretch')
    st.caption(f"Visualized spread from {axis_start:.2f} (Semester Minimum Focus)")

  with row1_c2:
    st.markdown("#### Batch Performance Breakdown")

    # --- Tier color mapping ---
    tier_colors = {
      'Distinction (3.7–4.00)': '#166534',
      '1st Class (3.5–3.69)': '#22c55e',
      '2nd Class (3.0–3.49)': '#3b82f6',
      '3rd Class (2.0–2.99)': '#f59e0b',
      'Failed (Subject)': '#ef4444',
      'Non-Promoted': '#ef4444',
      'At Risk': '#ef4444',
    }

    def classify_gpa_tiers(df, failed_count=0):
      """Classify students into semester GPA tiers."""
      passed = df[df['first_chance_fail'] == False] if 'first_chance_fail' in df.columns else df
      counts = {
        'Distinction (3.7–4.00)': int((passed['gpa'] >= 3.70).sum()),
        '1st Class (3.5–3.69)': int(((passed['gpa'] >= 3.50) & (passed['gpa'] < 3.70)).sum()),
        '2nd Class (3.0–3.49)': int(((passed['gpa'] >= 3.00) & (passed['gpa'] < 3.50)).sum()),
        '3rd Class (2.0–2.99)': int(((passed['gpa'] >= 2.00) & (passed['gpa'] < 3.00)).sum()),
      }
      if failed_count > 0:
        counts['Failed (Subject)'] = failed_count
      return [{'Tier': k, 'Count': v} for k, v in counts.items() if v > 0]

    def classify_cgpa_tiers(df, promo_target_val, is_even_sem_val, promo_yr_val):
      """Classify students into CGPA tiers. Red tier adapts by context."""
      show_red = promo_target_val is not None and promo_yr_val != 4
      red_label = 'Non-Promoted' if is_even_sem_val else 'At Risk'

      if show_red and promo_target_val:
        non_promoted_count = int((df['cgpa'] < promo_target_val).sum())
        promoted = df[df['cgpa'] >= promo_target_val]
      else:
        non_promoted_count = 0
        promoted = df

      counts = {
        'Distinction (3.7–4.00)': int((promoted['cgpa'] >= 3.70).sum()),
        '1st Class (3.5–3.69)': int(((promoted['cgpa'] >= 3.50) & (promoted['cgpa'] < 3.70)).sum()),
        '2nd Class (3.0–3.49)': int(((promoted['cgpa'] >= 3.00) & (promoted['cgpa'] < 3.50)).sum()),
        '3rd Class (2.0–2.99)': int(((promoted['cgpa'] >= 2.00) & (promoted['cgpa'] < 3.00)).sum()),
      }
      if non_promoted_count > 0:
        counts[red_label] = non_promoted_count
      return [{'Tier': k, 'Count': v} for k, v in counts.items() if v > 0]

    # --- Build charts ---
    gpa_tiers = classify_gpa_tiers(df_main, failed_count=has_failed_count)
    gpa_df = pd.DataFrame(gpa_tiers)

    all_tier_domain = list(tier_colors.keys())
    all_tier_range = list(tier_colors.values())

    if is_first_sem:
        # ---- SINGLE RING (1st semester) ----
        chart = alt.Chart(gpa_df).mark_arc(innerRadius=60, outerRadius=80, y=100).encode(
            theta="Count:Q",
            color=alt.Color("Tier:N",
                scale=alt.Scale(domain=all_tier_domain, range=all_tier_range),
                legend=alt.Legend(
                    orient="none",
                    legendX=0,
                    legendY=200,
                    columns=2,
                    title="GPA Tier",
                    labelFontSize=10.2,
                    titleFontSize=11.4,
                    symbolSize=48
                )),
            order=alt.Order("Count:Q", sort="descending"),
            tooltip=['Tier', 'Count']
        ).properties(height=320, padding={"top": 15, "bottom": 5, "left": 10, "right": 10})
        st.altair_chart(chart, width='stretch')
        st.caption("First semester — single ring shows semester GPA tiers only.")
    else:
        # ---- DUAL RING ----
        cgpa_tiers = classify_cgpa_tiers(df_main, promo_target, is_even_sem, promo_yr)
        cgpa_df = pd.DataFrame(cgpa_tiers)

        gpa_df['Ring'] = 'Semester GPA'
        cgpa_df['Ring'] = 'Cumulative CGPA'

        # Outer ring: GPA
        outer = alt.Chart(gpa_df).mark_arc(innerRadius=70, outerRadius=85, y=100).encode(
            theta="Count:Q",
            color=alt.Color("Tier:N",
                scale=alt.Scale(domain=all_tier_domain, range=all_tier_range),
                legend=alt.Legend(
                    orient="none",
                    legendX=0,
                    legendY=200,
                    columns=2,
                    title="Tier",
                    labelFontSize=10.2,
                    titleFontSize=11.4,
                    symbolSize=48
                )),
            order=alt.Order("Count:Q", sort="descending"),
            tooltip=[alt.Tooltip('Ring', title='Ring'), 'Tier', 'Count']
        )

        # Inner ring: CGPA
        inner = alt.Chart(cgpa_df).mark_arc(innerRadius=45, outerRadius=60, y=100).encode(
            theta="Count:Q",
            color=alt.Color("Tier:N",
                scale=alt.Scale(domain=all_tier_domain, range=all_tier_range),
                legend=None),
            order=alt.Order("Count:Q", sort="descending"),
            tooltip=[alt.Tooltip('Ring', title='Ring'), 'Tier', 'Count']
        )

        chart = (outer + inner).properties(height=320, padding={"top": 15, "bottom": 5, "left": 10, "right": 10})
        st.altair_chart(chart, width='stretch')

        # Context-aware caption
        if promo_yr == 4:
            st.caption("Outer ring: Semester GPA | Inner ring: Cumulative CGPA.")
        elif is_even_sem:
            st.caption("Outer: Semester GPA | Inner: Cumulative CGPA. Non-Promoted = CGPA below promotion threshold (confirmed).")
        else:
            st.caption("Outer: Semester GPA | Inner: Cumulative CGPA. At Risk = CGPA currently below promotion threshold.")

  st.divider()

  # Row 2: Subject Difficulty Ranking
  st.markdown("#### Subject Difficulty Ranking (Bottleneck Capacity)")
  if not df_sub.empty:
    df_sub_pass = df_sub[df_sub['gp'] >= 2.0]
    sub_avg = df_sub_pass.groupby('subject_code')['gp'].mean().reset_index()
    # Map codes to names from the data for tooltips
    code_to_name = df_sub.set_index('subject_code')['subject_name'].to_dict()
    sub_avg['subject_name'] = sub_avg['subject_code'].map(code_to_name)
    sub_avg = sub_avg.sort_values('gp')
    sub_avg['base_gp'] = 2.0

    bar = alt.Chart(sub_avg).mark_bar(color="#f59e0b", cornerRadiusEnd=4).encode(
      x=alt.X('gp:Q', title='Mean Grade Point (Pass Only)', scale=alt.Scale(domain=[2, 4])),
      x2='base_gp:Q',
      y=alt.Y('subject_code:N', sort='-x', title='Subject',
          axis=alt.Axis(labelPadding=15, labelLimit=400)),
      tooltip=['subject_code','subject_name', alt.Tooltip('gp:Q', format='.2f')]
    ).properties(height=max(250, len(sub_avg) * 40))
    st.altair_chart(bar, width='stretch')
    st.caption("Lower average GPA = systemic difficulty. Only passing grades (≥2.0) are averaged.")
  else:
    st.info("No subject data available.")

  st.divider()

  # End of Stethoscope baseline tab

  # Row 4: Grade Distribution Breakdown
  st.markdown("#### Grade Distribution Breakdown")
  if not df_sub.empty:
    def gp_to_letter(gp):
      if gp >= 4.0: return'A+'
      elif gp >= 3.75: return'A'
      elif gp >= 3.5: return'A-'
      elif gp >= 3.25: return'B+'
      elif gp >= 3.0: return'B'
      elif gp >= 2.75: return'B-'
      elif gp >= 2.5: return'C+'
      elif gp >= 2.25: return'C'
      elif gp >= 2.0: return'D'
      else: return'F'

    def gp_to_order(gp):
      if gp >= 4.0: return 1
      elif gp >= 3.75: return 2
      elif gp >= 3.5: return 3
      elif gp >= 3.25: return 4
      elif gp >= 3.0: return 5
      elif gp >= 2.75: return 6
      elif gp >= 2.5: return 7
      elif gp >= 2.25: return 8
      elif gp >= 2.0: return 9
      else: return 10
      
    dist_df = df_sub.copy()
    dist_df['letter'] = dist_df['gp'].apply(gp_to_letter)
    dist_df['letter_order'] = dist_df['gp'].apply(gp_to_order)

    # 100% Stacked Bar
    color_scale = alt.Scale(
      domain=['A+','A','A-','B+','B','B-','C+','C','D','F'],
      range=[
       '#166534','#15803d','#22c55e', # Greens (A)
       '#1e3a8a','#1d4ed8','#3b82f6', # Blues (B)
       '#b45309','#d97706','#f59e0b', # Ambers/Oranges (C, D)
       '#ef4444' # Red (F)
      ]
    )

    dist_bar = alt.Chart(dist_df).mark_bar().encode(
      x=alt.X('count(reg_no):Q', stack='normalize', title='Percentage of Students', axis=alt.Axis(format='%')),
      y=alt.Y('subject_code:N', title='Subject'),
      color=alt.Color('letter:N', scale=color_scale, legend=alt.Legend(title="Grade", orient="right")),
      order=alt.Order('letter_order:Q', sort='ascending'),
      tooltip=['subject_code','subject_name','letter','count(reg_no)']
    ).properties(height=max(250, len(dist_df['subject_code'].unique()) * 40))
    
    st.altair_chart(dist_bar, width='stretch')
  else:
    st.info("No subject data available.")

# =========================================================================
# TAB 2: TRENDS
# =========================================================================
with tabs[1]:
  st.subheader("Longitudinal Trends & Benchmarking")
  
  if df_longitudinal is None or df_longitudinal.empty:
    st.info("No longitudinal data available for this profile. Try scanning more semesters.")
  else:
    if is_unified_mode:
      # ponytail: Dynamic Live Portal disabled in unified mode (~200 students * 8 exams risks rate limits)
      dynamic_mode = False
      st.caption("Static DB trends shown for all campuses. Switch to an individual campus to use Dynamic (Live Portal).")
    else:
      dynamic_mode = st.toggle("Dynamic (Live Portal)", key="trends_dynamic_mode")

    if dynamic_mode:
      # ── Dynamic Mode (Deep Analysis Live Fetch) ──────────────────────
      cache_key = f"_trends_dynamic_{profile_name}"

      if st.button("Fetch Latest", key="trends_fetch_btn"):
        _p_data = profiles.get(profile_name, {})
        _pro_id = _p_data.get("pro_id", "")
        if not _pro_id:
          st.warning("Portal ID not configured for this profile. Use static mode.")
        else:
          dept = db.get_dept_from_profile(profile_name)
          sess_id = _p_data.get("sess_id", "AUTO")
          all_regs = df_longitudinal['reg_no'].unique()

          # Fetch portal metadata once
          _programs, _sessions = cs.fetch_programs_and_sessions()
          _all_exams = cs.fetch_exams(_pro_id) if _pro_id else {}
          if not _all_exams:
            st.warning("Could not fetch exam list from portal.")
          else:
            _filtered_eids = cs.get_relevant_exams(sess_id, _sessions, _all_exams)

            # ponytail: batch ALL students × ALL exams into one engine call
            # instead of N sequential _run_deep_analysis calls.
            # 15 threads now process ~(students × exams) tasks concurrently.
            batch_tasks = [
              (int(reg), sess_id, eid)
              for reg in all_regs
              for eid in _filtered_eids
            ]

            progress = st.progress(0, text="Fetching live data from portal...")
            def _update_progress(current, total, status_text=None):
              frac = current / total if total > 0 else 0
              progress.progress(frac, text=f"Portal scan: {current}/{total} requests...")

            all_history = cs.run_batch_scan_engine(
              tasks=batch_tasks,
              pro_id=_pro_id,
              exam_id="0",
              all_sessions=_sessions,
              progress_callback=_update_progress,
              num_threads=30
            )

            # Attach exam names
            for rec in all_history:
              eid = rec.get('_exam_id')
              if eid and eid in _all_exams:
                rec['_exam_name'] = _all_exams[eid]

            # Group results by student reg_no
            from collections import defaultdict
            student_records = defaultdict(list)
            for rec in all_history:
              sreg = rec.get('Registration No')
              if sreg is not None:
                student_records[int(sreg)].append(rec)

            # Build name lookup
            name_lookup = df_longitudinal.drop_duplicates('reg_no').set_index('reg_no')['name'].to_dict()

            # Compute deep analysis per student
            progress.progress(0.0, text="Computing deep analysis...")
            all_rows = []
            processed = 0
            for reg, records in student_records.items():
              result = db.compute_deep_analysis(records, profile_name, selected_label)
              if result and result.get('effective_grades'):
                breakdown = db.compute_per_semester_breakdown(
                  result['effective_grades'], dept,
                  result['current_semester'],
                  official_records=result.get('official_semester_records')
                )
                stu_name = name_lookup.get(reg, 'Unknown')
                for sem in breakdown:
                  all_rows.append({
                    'reg_no': reg,
                    'name': stu_name,
                    'semester_num': sem['semester'],
                    'semester_label': sem['label'],
                    'gpa': sem['computed_gpa'],
                    'official_gpa': sem['official_gpa'],
                  })
              processed += 1
              progress.progress(processed / len(student_records), text=f"Analysis: {processed}/{len(student_records)} students...")

            progress.empty()
            if all_rows:
              st.session_state[cache_key] = pd.DataFrame(all_rows)
              st.rerun()
            else:
              st.warning("No data could be fetched from portal.")

      # Render from cache
      if cache_key in st.session_state:
        df_dynamic = st.session_state[cache_key]
        st.caption("**Dynamic Mode:** True GPA (retake-adjusted) vs Official GPA live from portal")

        if max_semester:
          st.caption(f"**Batch Progress Cap:** Showing data up to Semester {max_semester}")
        st.markdown("#### Batch GPA Trajectory (Dynamic)")

        # Prepare dual-line chart data: true GPA + official GPA per student
        true_df = df_dynamic[['reg_no','name','semester_num','semester_label','gpa']].copy()
        true_df['line_type'] = 'true'
        true_df['is_median'] = False

        off_df = df_dynamic[['reg_no','name','semester_num','semester_label','official_gpa']].copy()
        off_df = off_df.rename(columns={'official_gpa': 'gpa'})
        off_df['line_type'] = 'official'
        off_df['is_median'] = False

        # Compute median based on True GPA
        median_df = true_df.groupby('semester_num')['gpa'].median().reset_index()
        median_df['name'] = 'Batch Median'
        median_df['reg_no'] = 0
        median_df['is_median'] = True
        median_df['line_type'] = 'median'

        chart_df = pd.concat([true_df, off_df, median_df], ignore_index=True)

        student_list = ["None"] + sorted(df_dynamic['name'].unique().tolist())
        spotlight = st.selectbox("Spotlight Student:", student_list, key="dyn_spotlight")

        def get_dyn_opacity(row):
          if row['is_median']: return 1.0
          if spotlight == "None": return 0.45
          return 1.0 if row['name'] == spotlight else 0.05

        def get_dyn_color(row):
          if row['is_median']:
            return '#ef4444' if spotlight != 'None' else '#f59e0b'  # Red median when spotlight active, else gold
          if row['line_type'] == 'official':
            return '#9ca3af' if row['name'] == spotlight else '#f97316'  # Ashen for spotlight official, orange otherwise
          return '#22c55e'  # True GPA always green

        def get_dyn_stroke_dash(row):
          if row['is_median']: return [5, 5]
          if row['line_type'] == 'official': return [2, 4]
          return [0]

        chart_df['opacity'] = chart_df.apply(get_dyn_opacity, axis=1)
        chart_df['color'] = chart_df.apply(get_dyn_color, axis=1)
        chart_df['strokeDash'] = chart_df.apply(get_dyn_stroke_dash, axis=1)
        chart_df['line_id'] = chart_df['reg_no'].astype(str) + '_' + chart_df['line_type']
        chart_df['strokeWidth'] = chart_df['is_median'].apply(lambda x: 3 if x else 1.5)

        if spotlight != 'None':
          st.caption("**Class Median** (Red Dashed)  ·  **True GPA** (Green Solid)  ·  **Official GPA** (Ash Dotted)  ·  Other students dimmed")
        else:
          st.caption("**Class Median** (Gold Dashed)  ·  **True GPA** (Green Solid)  ·  **Official GPA** (Orange Dotted)")

        traj_chart = alt.Chart(chart_df).mark_line(point=True).encode(
          x=alt.X('semester_num:O', title='Semester Index'),
          y=alt.Y('gpa:Q', title='GPA', scale=alt.Scale(domain=[1.5, 4.0], clamp=True)),
          detail='line_id:N',
          color=alt.Color('color:N', scale=None),
          opacity=alt.Opacity('opacity:Q', scale=None),
          strokeDash=alt.StrokeDash('strokeDash:N', scale=None),
          strokeWidth=alt.StrokeWidth('strokeWidth:Q', scale=None),
          tooltip=['name','reg_no','semester_label','gpa','line_type']
        ).properties(height=400)

        st.altair_chart(traj_chart, width='stretch')

        st.divider()

        # Dynamic Metrics Table (using True GPA)
        st.markdown("#### Student Trajectory Metrics (True GPA)")
        
        metrics = []
        for reg, group in df_dynamic.groupby('reg_no'):
          if len(group) < 2:
            metrics.append({
             'reg_no': reg, 'name': group.iloc[0]['name'], 'peak': group['gpa'].max(),
             'valley': group['gpa'].min(), 'consistency': 1.0, 'trajectory': 'Stable'
            })
            continue
            
          sorted_group = group.sort_values('semester_num')
          gpas = sorted_group['gpa'].tolist()
          sem_nums = sorted_group['semester_num'].tolist()
          peak = max(gpas)
          valley = min(gpas)
          consistency = max(0.0, 1.0 - float(np.std(gpas)))
          
          try:
            if len(set(sem_nums)) >= 2:
              slope, _ = np.polyfit(sem_nums, gpas, 1)
            else:
              slope = 0.0
          except Exception:
            slope = 0.0
          
          if slope > 0.08:
            traj = "Rising"
          elif slope < -0.08:
            traj = "Declining"
          else:
            valley_idx = gpas.index(valley)
            if 0 < valley_idx < len(gpas) - 1:
              if gpas[0] - valley > 0.2 and gpas[-1] - valley > 0.2:
                traj = "Recovery (V-shape)"
              else:
                traj = "Stable"
            else:
              traj = "Stable"
              
          metrics.append({
           'reg_no': reg, 'name': sorted_group.iloc[0]['name'], 'peak': round(peak, 2),
           'valley': round(valley, 2), 'consistency': round(consistency, 2),
           'trajectory': traj
          })
          
        metrics_df = pd.DataFrame(metrics).sort_values('consistency', ascending=False)
        st.dataframe(metrics_df, hide_index=True, width='stretch')
      else:
        st.info("Click 'Fetch Latest' to perform deep analysis and load live portal data for all students.")

    else:
      # ── Static Mode (Database Cached Results) ────────────────────────
      if max_semester:
        st.caption(f"**Batch Progress Cap:** Showing data up to Semester {max_semester} (excluding future results of readmitted students)")
      st.markdown("#### Batch GPA Trajectory (Static)")
      
      median_df = df_longitudinal.groupby('semester_num')['gpa'].median().reset_index()
      median_df['name'] = 'Batch Median'
      median_df['reg_no'] = 0
      if is_unified_mode:
        median_df['campus'] = 'ALL'
        median_df['student_key'] = '__MEDIAN__'
        median_df['display_label'] = 'Batch Median'
      median_df['is_median'] = True
      
      chart_df = df_longitudinal.copy()
      chart_df['is_median'] = False
      chart_df = pd.concat([chart_df, median_df], ignore_index=True)
      
      _spot_col = 'display_label' if is_unified_mode else 'name'
      _detail_col = 'student_key' if is_unified_mode else 'reg_no'
      student_list = ["None"] + sorted(df_longitudinal[_spot_col].dropna().unique().tolist())
      spotlight = st.selectbox("Spotlight Student:", student_list, key=f"trends_spot_{scope_key}_{exam_id}")
      
      def get_opacity(row):
        if row['is_median']: return 1.0
        if spotlight == "None": return 0.35
        return 1.0 if row[_spot_col] == spotlight else 0.05
        
      def get_color(row):
        if row['is_median']: return '#f59e0b'        # Gold for Class Median
        return '#ef4444' if row[_spot_col] == spotlight else '#6366f1' # Red spotlight / Indigo students

      def get_stroke_dash(row):
        return [5, 5] if row['is_median'] else [0]
        
      chart_df['opacity'] = chart_df.apply(get_opacity, axis=1)
      chart_df['color'] = chart_df.apply(get_color, axis=1)
      chart_df['strokeDash'] = chart_df.apply(get_stroke_dash, axis=1)
      chart_df['strokeWidth'] = chart_df['is_median'].apply(lambda x: 3 if x else 1.5)

      st.caption("**Class Median** (Gold Dashed)  ·  **Student Lines** (Indigo Solid)  ·  **Spotlight Student** (Red Solid)")
      _traj_tooltip = (['campus', 'name', 'reg_no', 'semester_label', 'gpa'] if is_unified_mode else ['name', 'reg_no', 'semester_label', 'gpa'])

      traj_chart = alt.Chart(chart_df).mark_line(point=True).encode(
        x=alt.X('semester_num:O', title='Semester Index'),
        y=alt.Y('gpa:Q', title='GPA', scale=alt.Scale(domain=[1.5, 4.0], clamp=True)),
        detail=f'{_detail_col}:N',
        color=alt.Color('color:N', scale=None),
        opacity=alt.Opacity('opacity:Q', scale=None),
        strokeDash=alt.StrokeDash('strokeDash:N', scale=None),
        strokeWidth=alt.StrokeWidth('strokeWidth:Q', scale=None),
        tooltip=_traj_tooltip
      ).properties(height=400)
      
      st.altair_chart(traj_chart, width='stretch')
      
      st.divider()

      # Section 3.2: Student Trajectory Metrics Table
      st.markdown("#### Student Trajectory Metrics")
      
      metrics = []
      for _grp_key, group in df_longitudinal.groupby(_detail_col):
        _reg_val = group.iloc[0]['reg_no']
        _campus_val = group.iloc[0]['campus'] if is_unified_mode else None
        if len(group) < 2:
          row_m = {
           'reg_no': _reg_val,'name': group.iloc[0]['name'],'peak': group['gpa'].max(),
           'valley': group['gpa'].min(),'consistency': 1.0,'trajectory':'Stable'
          }
          if is_unified_mode:
            row_m = {'campus': _campus_val, **row_m}
          metrics.append(row_m)
          continue
          
        sorted_group = group.sort_values('semester_num')
        gpas = sorted_group['gpa'].tolist()
        sem_nums = sorted_group['semester_num'].tolist()
        peak = max(gpas)
        valley = min(gpas)
        consistency = max(0.0, 1.0 - float(np.std(gpas)))
        
        try:
          if len(set(sem_nums)) >= 2:
            slope, _ = np.polyfit(sem_nums, gpas, 1)
          else:
            slope = 0.0
        except Exception:
          slope = 0.0
        
        if slope > 0.08:
          traj = "Rising"
        elif slope < -0.08:
          traj = "Declining"
        else:
          valley_idx = gpas.index(valley)
          if 0 < valley_idx < len(gpas) - 1:
            if gpas[0] - valley > 0.2 and gpas[-1] - valley > 0.2:
              traj = "Recovery (V-shape)"
            else:
              traj = "Stable"
          else:
            traj = "Stable"
            
        row_m = {
         'reg_no': _reg_val,'name': sorted_group.iloc[0]['name'],'peak': round(peak, 2),
         'valley': round(valley, 2),'consistency': round(consistency, 2),
         'trajectory': traj
        }
        if is_unified_mode:
          row_m = {'campus': _campus_val, **row_m}
        metrics.append(row_m)
        
      metrics_df = pd.DataFrame(metrics).sort_values('consistency', ascending=False)
      st.dataframe(metrics_df, hide_index=True, width='stretch')



# =========================================================================
# TAB 3: ADVANCED PATTERNS
# =========================================================================
with tabs[2]:
  st.subheader("Academic Variance & Pattern Extraction")

  st.markdown("#### Subject Performance Variance")
  if not df_sub.empty:
    df_sub_boxplot = df_sub[df_sub['gp'] >= 2.0]
    if not df_sub_boxplot.empty:
      # Fix: Altair mark_boxplot components are'box','median','rule','outliers','ticks'
      box = alt.Chart(df_sub_boxplot).mark_boxplot(
        extent='min-max', 
        clip=True,
        median={'color':'white','thickness': 2},
        rule={'color':'white'},
        ticks={'color':'white'}
      ).encode(
        x=alt.X('subject_code:N', title='Subject',
            axis=alt.Axis(labelAngle=-45, labelPadding=10)),
        y=alt.Y('gp:Q', title='Grade Point',
            scale=alt.Scale(domain=[2.0, 4.0], clamp=True)),
        color=alt.value("#ec4899")
      ).properties(height=450)
      st.altair_chart(box, width='stretch')
    else:
      st.info("No passing grades to display in this view.")
  else:
    st.info("No subject data available.")

  st.divider()

  col_m1, col_m2 = st.columns(2)

  with col_m1:
    st.markdown("#### Performance Personas (Strategic Quadrant)")
    if not df_pivot.empty:
      # Use the new compound persona logic
      clusters = db.get_performance_archetypes(df_pivot, df_main, promo_target=promo_target, is_even_sem=is_even_sem, is_first_sem=is_first_sem, promo_yr=promo_yr, id_col=_id_col)
      if clusters is not None:
        clust_df = df_main.merge(clusters, left_on=_id_col, right_index=True)
        
        # Strategic Quadrant (Y: Performance, X: Momentum/Variance)
        x_col ='momentum' if not is_first_sem else'std_gp'
        x_title ='Academic Momentum' if not is_first_sem else'Subject Variance (Lower = More Consistent)'
        
        # Mobile-first locator selectbox
        _q_spot_col = 'display_label' if is_unified_mode else 'name'
        student_list = ["None"] + sorted(clust_df[_q_spot_col].dropna().unique().tolist())
        spotlight_student = st.selectbox("Spotlight Focus (Find Student)", student_list, index=0, key=f"quad_spot_{scope_key}_{exam_id}")
        
        # Space-Themed Visual Color Mapping grouped by status
        color_map = {
          "Vanguards": "#10b981",          # Vibrant Mint (Consistent top performers)
          "Rising Stars": "#06b6d4",       # Electric Teal (On track to topper)
          "Fading Stars": "#f59e0b",       # Golden Amber (Toppers falling from grace)
          "Stable Orbits": "#3b82f6",      # Classic Blue (Stable average)
          "Drifting Orbits": "#ff0055",    # Neon Crimson Red (At risk of failing promotion)
          "Grounded Orbits": "#881337"     # Deep Crimson Wine (Failed promotion)
        }
 
        danger_archetypes = ["Grounded Orbits"]
        _quad_tooltip = (['campus'] if is_unified_mode else []) + [
          'name', alt.Tooltip('reg_no:N', title='Reg No'), 'Archetype',
          alt.Tooltip('gpa:Q', format='.2f', title='Current GPA'),
          alt.Tooltip('cgpa:Q', format='.2f', title='Historical Average'),
          alt.Tooltip(f'{x_col}:Q', format='.2f', title=x_title),
        ]
        
        base_scatter = alt.Chart(clust_df).mark_circle(size=130).encode(
          x=alt.X(f'{x_col}:Q', title=x_title, 
              axis=alt.Axis(grid=True),
              scale=alt.Scale(domain=[clust_df[x_col].min()-0.1, clust_df[x_col].max()+0.1])),
          y=alt.Y('gpa:Q', title='Semester GPA (GPA)', 
              scale=alt.Scale(domain=[clust_df['gpa'].min()-0.2, 4.1])),
          color=alt.Color('Detailed_Status:N', 
                  scale=alt.Scale(domain=list(color_map.keys()), range=list(color_map.values())),
                  legend=alt.Legend(orient="bottom", columns=2, titleLimit=0, labelLimit=0),
                  title='Status'),
          opacity=alt.condition(
            alt.FieldOneOfPredicate(field='Detailed_Status', oneOf=danger_archetypes),
            alt.value(0.0),
            alt.value(1.0)
          ),
          tooltip=_quad_tooltip
        )
        
        df_danger = clust_df[clust_df['Detailed_Status'].isin(danger_archetypes)]
        if not df_danger.empty:
          danger_overlay = alt.Chart(df_danger).mark_text(text='⚠', size=14, color='#f59e0b').encode(
            x=f'{x_col}:Q', y='gpa:Q',
            tooltip=_quad_tooltip
          )
          scatter = (base_scatter + danger_overlay).properties(height=450).interactive()
        else:
          scatter = base_scatter.properties(height=450).interactive()
          
        if spotlight_student != "None":
          df_spot = clust_df[clust_df[_q_spot_col] == spotlight_student]
          if not df_spot.empty:
            spot_overlay = alt.Chart(df_spot).mark_circle(
              size=400, color='transparent', stroke='#fbbf24', strokeWidth=3
            ).encode(x=f'{x_col}:Q', y='gpa:Q')
            scatter = scatter + spot_overlay
        
        # Add a vertical zero-line for clarity in momentum mode
        final_chart = scatter
        if not is_first_sem:
          v_line = alt.Chart(pd.DataFrame({'x': [0]})).mark_rule(color='gray', strokeDash=[5,5]).encode(x='x')
          final_chart = v_line + scatter
        
        st.altair_chart(final_chart, width='stretch')
        caption = "**Right of center**: Improving performance | **Top Quadrant**: Excellence" if not is_first_sem else "**Top Quadrant**: Excellence | **Specialists**: Identified by subject variance."
        st.caption(caption)
        
        # Mobile-Friendly Companion Data Table
        with st.expander("View Quadrant Data Matrix (Tap-Free)"):
          _mat_cols = (['campus'] if is_unified_mode else []) + ['reg_no','name','gpa','cgpa','Archetype']
          st_view_df = clust_df[_mat_cols].sort_values('gpa', ascending=False)
          st_view_df = st_view_df.rename(columns={'campus':'Campus','reg_no':'Reg','name':'Name','gpa':'GPA','cgpa':'CGPA','Archetype':'Status'})
          st.dataframe(st_view_df, width='stretch', hide_index=True)
      else:
        st.info("Not enough students for clustering (need ≥4 with complete subject data).")
    else:
      st.info("No pivot data available.")

  with col_m2:
    st.markdown("#### Subject Dependency Heatmap")
    if not df_pivot.empty and len(selected_subjects) > 1:
      corr_matrix = df_pivot.corr()
      corr_matrix.index.name  ='Subject A'
      corr_matrix.columns.name ='Subject B'
      corr_flat = corr_matrix.stack().reset_index()
      corr_flat.columns = ['Subject A','Subject B','Correlation']
      heatmap = alt.Chart(corr_flat).mark_rect().encode(
        x=alt.X('Subject A:N', axis=alt.Axis(labelAngle=-45)),
        y='Subject B:N',
        color=alt.Color('Correlation:Q', scale=alt.Scale(scheme='redblue', domain=[-1, 1]), legend=alt.Legend(orient="bottom", title="Correlation", gradientLength=200, titleLimit=0)),
        tooltip=['Subject A','Subject B', alt.Tooltip('Correlation:Q', format='.2f')]
      ).properties(height=400, width='container')
      st.altair_chart(heatmap, width='stretch')
    else:
      st.info("Select ≥2 subjects for the correlation heatmap.")

# =========================================================================
# TAB 4: CUBE PIVOT
# =========================================================================
with tabs[3]:
  st.subheader("Interactive Pivot Dimension")
  
  col_p1, col_p2 = st.columns([2, 1])
  with col_p1:
    pivot_mode = st.radio(
      "View Mode / Structure:",
      [
        "Standardized View (Core + Elective Slots)",
        "Raw Subject Codes (Clean Batch)",
        "Full Raw Matrix (Includes Retakes)",
        "Show Summary per Subject"
      ],
      index=0,
      horizontal=False
    )
  with col_p2:
    show_code_in_elective = st.checkbox("Show Course Code in Elective Slots", value=True, help="Display e.g. '3.75 (CE-801)' instead of plain GP")
    hide_retakes_cb = st.checkbox("Filter Retake-Only Courses (<15% Cohort)", value=True, help="Exclude courses taken by isolated retake/backlog students")

  if not df_sub.empty:
    def _fmt_pivot_idx(df_p):
      if not is_unified_mode or df_p.empty:
        return df_p
      df_p = df_p.copy()
      def _lbl(k):
        parts = str(k).split(":")
        return f"{parts[0]} · {parts[-1]}" if len(parts) >= 3 else str(k)
      df_p.index = [_lbl(k) for k in df_p.index]
      df_p.index.name = "campus · reg"
      return df_p

    if "Standardized" in pivot_mode:
      df_display, ret_found = get_clean_subject_pivot(df_sub, mode="standardized", show_code=show_code_in_elective, hide_rare_retakes=hide_retakes_cb, index_col=_id_col)
      st.dataframe(_fmt_pivot_idx(df_display), width='stretch')
      if ret_found:
        st.caption(f"Note: Retake Course(s) Isolated: `{', '.join(ret_found)}` (taken by single retake/backlog student, excluded from main grid).")
    elif "Raw Subject Codes" in pivot_mode:
      df_display, ret_found = get_clean_subject_pivot(df_sub, mode="raw_cohort", hide_rare_retakes=hide_retakes_cb, index_col=_id_col)
      st.dataframe(_fmt_pivot_idx(df_display), width='stretch')
      if ret_found:
        st.caption(f"Note: Retake Course(s) Excluded: `{', '.join(ret_found)}`.")
    elif "Full Raw Matrix" in pivot_mode:
      df_display, ret_found = get_clean_subject_pivot(df_sub, mode="full_raw", index_col=_id_col)
      st.dataframe(_fmt_pivot_idx(df_display), width='stretch')
    else:
      flipped = df_sub.pivot_table(
        index='subject_code', columns=_id_col, values='gp', aggfunc='first'
      )
      if is_unified_mode and not flipped.empty:
        flipped.columns = [f"{str(c).split(':')[0]} · {str(c).split(':')[-1]}" if len(str(c).split(':')) >= 3 else str(c) for c in flipped.columns]
      st.dataframe(flipped, width='stretch')
  else:
    st.info("No data to pivot.")

# =========================================================================
# TAB 5: CLEARING LIST
# =========================================================================
with tabs[4]:
  st.subheader("Semester-End Clearing List")
  st.markdown("Track eligibility for improvements and retakes after this semester's main exam.")

  csv = df_main.to_csv(index=False).encode('utf-8')
  st.download_button(
    "Export Clearing List",
    csv,
    f"clearing_list_{scope_key}_{exam_id}.csv",
    "text/csv"
  )

  sort_map = {
    "CGPA (High → Low)": ("cgpa", False),
    "GPA (High → Low)": ("gpa", False),
    "Reg No": ("reg_no", True),
    "Retakes": ("retake_count", False),
    "Improvements": ("improvement_count", False),
  }
  pill_choice = st.pills(
    "Sort By",
    options=list(sort_map.keys()),
    default="CGPA (High → Low)",
    label_visibility="collapsed"
  ) or "CGPA (High → Low)"

  sort_col, sort_asc = sort_map.get(pill_choice, ("cgpa", False))
  disp_df = df_main.sort_values(sort_col, ascending=sort_asc).reset_index(drop=True)
  disp_df.insert(0, '#', range(1, len(disp_df) + 1))

  disp_cols = ['#', 'reg_no', 'name'] + (['campus'] if is_unified_mode else []) + ['gpa', 'cgpa', 'result_status', 'improvement_count', 'retake_count']
  st.dataframe(disp_df[disp_cols], hide_index=True, width='stretch')


# =========================================================================
# TAB 6: CAMPUS COMPARISON (DU CSE)
# =========================================================================
with tabs[5]:
  st.subheader("DU Engineering Campus Comparison")
  st.caption("Compare DU constituent and affiliated engineering campuses across batches, semesters, and merit tiers.")

  cse_profiles = {
    k: v for k, v in profiles.items()
    if db.get_dept_from_profile(k) == "CSE"
  }
  batch_groups = {}
  for pname in sorted(cse_profiles.keys()):
    b_num = db._extract_batch_number(pname)
    if b_num is not None and b_num >= 7:
      batch_groups.setdefault(b_num, []).append(pname)

  if not batch_groups:
    st.info("No CSE batch profiles (07–13) found for comparison.")
  else:
    c_col1, c_col2 = st.columns([1, 1])
    with c_col1:
      batch_nums = sorted(batch_groups.keys(), reverse=True)
      cur_b = _unified_batch_num if is_unified_mode else db._extract_batch_number(profile_name)
      def_b_idx = batch_nums.index(cur_b) if cur_b in batch_nums else 0
      sel_batch = st.selectbox(
        "CSE Batch:",
        batch_nums,
        index=def_b_idx,
        format_func=lambda b: f"Batch {b:02d} ({len(batch_groups[b])} campus profile(s))",
        key="cmp_batch_sel"
      )
    with c_col2:
      sem_patterns = [
        "1st year 1st Semester", "1st year 2nd Semester",
        "2nd year 1st Semester", "2nd year 2nd Semester",
        "3rd year 1st Semester", "3rd year 2nd Semester",
        "4th year 1st Semester", "4th year 2nd Semester",
      ]
      batch_exam_names = [
        (ex.get("exam_name") or "").lower()
        for p in batch_groups.get(sel_batch, [])
        for ex in db.get_exams_for_profile(p)
      ]
      latest_sem_idx = 0
      for idx, pat in enumerate(sem_patterns):
        if any(pat.lower() in ename for ename in batch_exam_names):
          latest_sem_idx = idx
      sel_sem_pat = st.selectbox(
        "Semester:",
        sem_patterns,
        index=latest_sem_idx,
        key=f"cmp_sem_sel_{sel_batch}"
      )

    default_cmp_profiles = batch_groups.get(sel_batch, [])
    custom_cmp = st.multiselect(
      "Profiles Included:",
      options=db.sort_profile_names(cse_profiles.keys()),
      default=default_cmp_profiles,
      key=f"cmp_profiles_multi_{sel_batch}"
    )

    if not custom_cmp:
      st.info("Select at least one CSE profile to compare.")
    else:
      comp_data = db.get_cross_batch_comparison(custom_cmp, sel_sem_pat)
      if not comp_data:
        st.warning(f"No scanned results found matching '{sel_sem_pat}' for the selected profiles.")
      else:
        rows_cmp = []
        dist_rows = []
        for pname, stats in comp_data.items():
          col_code = (cse_profiles.get(pname, {}).get("college") or "FEC").upper()
          gpas = [float(g) for g in stats.get("gpa_list", []) if g is not None]
          cgpas = [float(c) for c in stats.get("cgpa_list", []) if c is not None]
          total_stu = len(gpas)
          total_cgpa_stu = len(cgpas)
          honours_cnt = sum(1 for g in gpas if g >= 3.5)
          below_3_cnt = sum(1 for g in gpas if g < 3.0)
          cgpa_honours_cnt = sum(1 for c in cgpas if c >= 3.5)
          cgpa_below_3_cnt = sum(1 for c in cgpas if c < 3.0)
          honours_pct = round(honours_cnt / total_stu * 100, 1) if total_stu else 0.0
          below_3_pct = round(below_3_cnt / total_stu * 100, 1) if total_stu else 0.0
          cgpa_honours_pct = round(cgpa_honours_cnt / total_cgpa_stu * 100, 1) if total_cgpa_stu else 0.0
          cgpa_below_3_pct = round(cgpa_below_3_cnt / total_cgpa_stu * 100, 1) if total_cgpa_stu else 0.0
          rows_cmp.append({
            "Campus": col_code,
            "Students": stats["students"],
            "Mean GPA": stats["mean_gpa"],
            "Median GPA": stats["median_gpa"],
            "Pass Rate (%)": stats["pass_rate"],
            "Honours (>=3.5)": f"{honours_cnt} ({honours_pct}%)",
            "Below 3.0": f"{below_3_cnt} ({below_3_pct}%)",
            "CGPA >=3.5": f"{cgpa_honours_cnt} ({cgpa_honours_pct}%)",
            "CGPA <3.0": f"{cgpa_below_3_cnt} ({cgpa_below_3_pct}%)",
            "_is_fec": 0 if col_code == "FEC" else 1,
          })
          for g in gpas:
            if g > 0:
              dist_rows.append({"Campus": f"{col_code} ({pname})", "GPA": g, "IsFEC": col_code == "FEC"})

        df_cmp = pd.DataFrame(rows_cmp).sort_values(["_is_fec", "Mean GPA"], ascending=[True, False]).drop(columns=["_is_fec"])
        st.dataframe(df_cmp, hide_index=True, width='stretch')

        missing_p = [p for p in custom_cmp if p not in comp_data]
        if missing_p:
          st.caption(f"No '{sel_sem_pat}' data yet for: {', '.join(missing_p)}")

        ch1, ch2 = st.columns(2)
        with ch1:
          st.markdown("#### Mean GPA & Pass Rate by Campus")
          bar_cmp = alt.Chart(df_cmp).mark_bar(cornerRadiusTopLeft=4, cornerRadiusTopRight=4).encode(
            x=alt.X("Campus:N", sort=None, title="Campus"),
            y=alt.Y("Mean GPA:Q", scale=alt.Scale(domain=[0, 4.0]), title="Mean GPA"),
            color=alt.condition(
              alt.datum.Campus == "FEC",
              alt.value("#16A34A"),
              alt.value("#3b82f6"),
            ),
            tooltip=["Campus", "Students", "Mean GPA", "Median GPA", "Pass Rate (%)", "Honours (>=3.5)", "Below 3.0", "CGPA >=3.5", "CGPA <3.0"]
          ).properties(height=340)
          st.altair_chart(bar_cmp, width='stretch')

        with ch2:
          st.markdown("#### GPA Spread Across Campuses")
          if dist_rows:
            df_dist = pd.DataFrame(dist_rows)
            box_cmp = alt.Chart(df_dist).mark_boxplot(
              extent="min-max",
              rule={"color": "#ef4444", "strokeWidth": 1.5},
              ticks={"color": "#ef4444"},
            ).encode(
              x=alt.X("Campus:N", title="Campus"),
              y=alt.Y("GPA:Q", scale=alt.Scale(domain=[1.5, 4.0], clamp=True), title="GPA"),
              color=alt.condition(
                alt.datum.IsFEC == True,
                alt.value("#16A34A"),
                alt.value("#6366f1"),
              ),
            ).properties(height=340)
            st.altair_chart(box_cmp, width='stretch')

        # --- All-Campus Merit Ranking & Hierarchy Export ---
        if len(comp_data) >= 2:
          st.divider()
          st.markdown("#### All-Campus Merit Ranking & Hierarchy PDF")
          cmp_col_opts = sorted({(cse_profiles.get(p, {}).get("college") or "FEC").upper() for p in comp_data})
          def_focus = selected_campus if selected_campus in cmp_col_opts else ("FEC" if "FEC" in cmp_col_opts else cmp_col_opts[0])
          focus_cmp = st.selectbox(
            "Focus Campus for Hierarchy & Highlight:",
            options=cmp_col_opts,
            index=cmp_col_opts.index(def_focus),
            key=f"cmp_focus_{sel_batch}_{sel_sem_pat}"
          )
          all_campus_rows, cmp_exam_title = db.get_all_campus_exam_ranking(
            profile_names=list(comp_data.keys()),
            semester_pattern=sel_sem_pat
          )
          if all_campus_rows:
            hier = cs.compute_campus_hierarchy(all_campus_rows, focus_college=focus_cmp)
            top_map = {t["k"]: t for t in hier["top_tiers"]}
            bot_map = {t["k"]: t for t in hier["bottom_tiers"]}
            hk_items = [
              ("Ranked Total", str(hier["total_ranked"])),
              ("Top 5", f"{top_map[5]['focus_count']}/5" if 5 in top_map else "-"),
              ("Top 10", f"{top_map[10]['focus_count']}/10" if 10 in top_map else "-"),
              ("Top 25", f"{top_map[25]['focus_count']}/25" if 25 in top_map else "-"),
              ("Top 50", f"{top_map[50]['focus_count']}/50" if 50 in top_map else "-"),
              ("Top 100 / Bot 100", f"{top_map.get(100, {}).get('focus_count', '-')} / {bot_map.get(100, {}).get('focus_count', '-')}"),
            ]
            for row_start in (0, 3):
              for col_w, (lbl, val) in zip(st.columns(3), hk_items[row_start:row_start + 3]):
                col_w.metric(lbl, val)

            with st.expander("Preview Combined Ranking & Hierarchy Tables", expanded=False):
              st.dataframe(pd.DataFrame(hier["ranked"])[["rank", "reg_no", "name", "campus", "status", "gpa", "cgpa"]], hide_index=True, width='stretch')
              if hier["top_tiers"]:
                st.caption("Top Merit Hierarchy (5, 10, 25, 50, 100)")
                st.dataframe(pd.DataFrame([{"Tier": f"Top {t['k']}", "Cutoff": t["cutoff"], **t["counts"], f"{focus_cmp} Batch %": f"{t['focus_batch_pct']:.1f}%"} for t in hier["top_tiers"]]), hide_index=True, width='stretch')
              if hier["bottom_tiers"]:
                st.caption("Bottom Merit Hierarchy (5, 10, 25, 50, 100)")
                st.dataframe(pd.DataFrame([{"Tier": f"Bottom {t['k']}", "Cutoff": t["cutoff"], **t["counts"], f"{focus_cmp} Batch %": f"{t['focus_batch_pct']:.1f}%"} for t in hier["bottom_tiers"]]), hide_index=True, width='stretch')

            cmp_report_title = cmp_exam_title or f"CSE Batch {sel_batch:02d} - {sel_sem_pat}"
            cmp_html = cs.generate_all_campus_comparison_report(all_campus_rows, cmp_report_title, focus_college=focus_cmp)
            dl_c1, dl_c2 = st.columns(2)
            with dl_c1:
              try:
                cmp_pdf = cs.generate_pdf_from_html(cmp_html)
                st.download_button(
                  label="Download All-Campus Hierarchy PDF",
                  data=cmp_pdf,
                  file_name=f"AllCampus_CSE_{sel_batch:02d}_{sel_sem_pat.replace(' ', '_')}_Hierarchy.pdf",
                  mime="application/pdf",
                  width='stretch',
                  key=f"dl_cmp_pdf_{sel_batch}_{sel_sem_pat}_{focus_cmp}"
                )
              except Exception as pe:
                st.error(f"Comparison PDF failed: {pe}")
            with dl_c2:
              st.download_button(
                label="Download Combined HTML Report",
                data=cmp_html.encode("utf-8"),
                file_name=f"AllCampus_CSE_{sel_batch:02d}_{sel_sem_pat.replace(' ', '_')}_Hierarchy.html",
                mime="text/html",
                width='stretch',
                key=f"dl_cmp_html_{sel_batch}_{sel_sem_pat}_{focus_cmp}"
              )


ui.add_contact_section()
