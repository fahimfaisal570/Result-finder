import html as _html
import re
import streamlit as st

def inject_essential_ui():
    """
    Injects essential UI fixes while rolling back the "Midnight Glass" styling.
    Features:
    - Responsive column stacking for mobile screens (< 768px).
    - Hiding the 'Fork' button and default Streamlit footer.
    - Keeping the dark/light mode toggle (MainMenu) visible.
    """
    minimal_css = """
    <link rel="preconnect" href="https://fonts.googleapis.com">
    <link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
    <link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=Fira+Code:wght@400;500&family=Inter:wght@400;500;600&family=Outfit:wght@500;600;700&display=swap">
    <style>
        /* Design tokens (single-accent emerald + measured ENTER_SNAP easing) */
        :root {
            --en-accent: #10b981;
            --en-accent-light: #34d399;
            --en-accent-soft: rgba(16, 185, 129, 0.12);
            --en-accent-border: rgba(16, 185, 129, 0.35);
            --en-ease: cubic-bezier(0.16, 1, 0.3, 1);
        }

        /* Typography */
        html, body, [class*="css"] {
            font-family: 'Inter', sans-serif !important;
        }
        h1, h2, h3, h4, h5, h6 {
            font-family: 'Outfit', sans-serif !important;
            font-weight: 600 !important;
            letter-spacing: -0.02em !important;
        }
        h1 { font-weight: 700 !important; }
        code, pre, .st-key-reg_no, [data-testid="stMetricValue"] {
            font-family: 'Fira Code', monospace !important;
        }

        /* Hide Streamlit Branding */
        [data-testid="stHeader"] a { display: none !important; }
        #MainMenu { visibility: hidden !important; }
        footer { visibility: hidden !important; height: 0 !important; }
        [data-testid="stSidebarNav"] { display: none !important; }

        /* Responsive Mobile Polish (let Streamlit 1.58 handle stColumn stacking natively at 640px) */
        @media screen and (max-width: 768px) {
            [data-testid="stMetric"] {
                padding: 12px 14px !important;
                margin-bottom: 0.5rem !important;
            }
            [data-testid="stMetricValue"] {
                font-size: 1.4rem !important;
                white-space: normal !important;
                overflow-wrap: anywhere !important;
            }
            [data-testid="stMetricLabel"] {
                font-size: 0.68rem !important;
            }
        }

        /* Metric Cards with Emerald Accent */
        [data-testid="stMetric"] {
            background: var(--secondary-background-color) !important;
            border: 1px solid rgba(255, 255, 255, 0.08) !important;
            border-left: 3px solid var(--en-accent) !important;
            border-radius: 12px;
            padding: 16px !important;
            box-shadow: 0 4px 6px -1px rgba(0, 0, 0, 0.1);
            transition: transform 180ms var(--en-ease), border-color 180ms var(--en-ease);
        }
        @media (hover: hover) {
            [data-testid="stMetric"]:hover {
                transform: translateY(-2px);
                border-color: var(--en-accent-border) !important;
            }
        }
        [data-testid="stMetricValue"] {
            font-family: 'Fira Code', monospace !important;
            font-variant-numeric: tabular-nums !important;
        }
        [data-testid="stMetricLabel"] {
            font-weight: 500 !important;
            opacity: 0.8;
            text-transform: uppercase;
            font-size: 0.75rem !important;
            letter-spacing: 0.05em;
        }

        /* Expanders (One-accent emerald hairline) */
        [data-testid="stExpander"] {
            border: 1px solid rgba(255, 255, 255, 0.08) !important;
            border-left: 3px solid var(--en-accent-border) !important;
            border-radius: 8px !important;
            background: var(--secondary-background-color) !important;
            transition: border-color 160ms var(--en-ease);
        }
        @media (hover: hover) {
            [data-testid="stExpander"]:hover {
                border-color: rgba(16, 185, 129, 0.5) !important;
            }
        }
        [data-testid="stExpander"] summary {
            font-family: 'Outfit', sans-serif !important;
            font-weight: 500 !important;
        }

        /* Inline Code Tags (One-accent emerald pill; skip fenced pre code blocks) */
        [data-testid="stExpander"] :not(pre) > code,
        [data-testid="stVerticalBlock"] :not(pre) > code {
            font-family: 'Fira Code', monospace !important;
            font-size: 0.82rem !important;
            background: var(--en-accent-soft) !important;
            color: var(--en-accent-light) !important;
            padding: 2px 7px !important;
            border-radius: 5px !important;
            border: 1px solid rgba(16, 185, 129, 0.2) !important;
        }

        /* Buttons & Link Buttons (Streamlit 1.58 testids; guard disabled state) */
        [data-testid="stBaseButton-secondary"],
        [data-testid="stBaseLinkButton-secondary"] {
            border-radius: 8px !important;
            border: 1px solid rgba(255, 255, 255, 0.12) !important;
            transition: transform 120ms var(--en-ease), background-color 140ms var(--en-ease), border-color 140ms var(--en-ease);
        }
        @media (hover: hover) {
            [data-testid="stBaseButton-secondary"]:not(:disabled):hover,
            [data-testid="stBaseLinkButton-secondary"]:not([aria-disabled="true"]):hover {
                border-color: var(--en-accent-border) !important;
            }
        }
        [data-testid="stBaseButton-primary"],
        [data-testid="stBaseLinkButton-primary"] {
            border-radius: 8px !important;
            background: var(--en-accent) !important;
            color: #09090B !important;
            border: none !important;
            font-weight: 600 !important;
            text-decoration: none !important;
            transition: transform 120ms var(--en-ease), background-color 140ms var(--en-ease), box-shadow 140ms var(--en-ease);
        }
        [data-testid="stBaseButton-primary"]:disabled,
        [data-testid="stBaseLinkButton-primary"][aria-disabled="true"] {
            background: rgba(255, 255, 255, 0.08) !important;
            color: rgba(226, 232, 240, 0.4) !important;
            cursor: not-allowed !important;
            box-shadow: none !important;
        }
        @media (hover: hover) {
            [data-testid="stBaseButton-primary"]:not(:disabled):hover,
            [data-testid="stBaseLinkButton-primary"]:not([aria-disabled="true"]):hover {
                background: var(--en-accent-light) !important;
                color: #09090B !important;
                text-decoration: none !important;
                box-shadow: 0 4px 10px -2px rgba(16, 185, 129, 0.35) !important;
                transform: translateY(-1px);
            }
        }
        [data-testid="stBaseButton-primary"]:not(:disabled):active,
        [data-testid="stBaseButton-secondary"]:not(:disabled):active,
        [data-testid="stBaseLinkButton-primary"]:not([aria-disabled="true"]):active,
        [data-testid="stBaseLinkButton-secondary"]:not([aria-disabled="true"]):active {
            transform: scale(0.985) !important;
            transition-duration: 70ms;
        }

        /* Plain Links (exclude Streamlit link buttons) */
        a:not([data-testid^="stBaseLinkButton"]) {
            color: inherit !important;
            text-decoration: none !important;
            font-weight: 500 !important;
            transition: opacity 140ms var(--en-ease);
        }
        a:not([data-testid^="stBaseLinkButton"]):hover {
            text-decoration: underline !important;
            opacity: 0.85;
        }

        /* Full Width Tabs (desktop; mobile scrolls horizontally below) */
        div[data-testid="stTabs"] [role="tablist"] {
            display: flex !important;
            width: 100% !important;
        }
        div[data-testid="stTabs"] [role="tablist"] button {
            flex: 1 1 0% !important;
            min-width: 0 !important;
            text-align: center !important;
            justify-content: center !important;
            white-space: nowrap !important;
            overflow: hidden !important;
            text-overflow: ellipsis !important;
            font-size: clamp(0.72rem, 1.4vw, 0.85rem) !important;
            padding-left: 4px !important;
            padding-right: 4px !important;
        }

        /* Compact Scrollable Breakdown Table (keeps columns side-by-side on mobile) */
        .en-table-wrap {
            width: 100%;
            overflow-x: auto;
            -webkit-overflow-scrolling: touch;
        }
        .en-table {
            width: 100%;
            border-collapse: collapse;
            font-size: 0.86rem;
            font-variant-numeric: tabular-nums;
        }
        .en-table th,
        .en-table td {
            padding: 8px 10px;
            border-bottom: 1px solid rgba(255, 255, 255, 0.08);
            white-space: nowrap;
            text-align: right;
        }
        .en-table th:first-child,
        .en-table td:first-child {
            text-align: left;
            font-weight: 600;
        }
        .en-table th {
            font-family: 'Outfit', sans-serif;
            font-size: 0.78rem;
            text-transform: uppercase;
            letter-spacing: 0.03em;
            opacity: 0.75;
            border-bottom: 1px solid rgba(255, 255, 255, 0.16);
        }
        .en-table tbody tr:last-child td {
            border-bottom: none;
        }
        .en-delta-pos { color: #34d399; font-size: 0.8em; }
        .en-delta-neg { color: #f87171; font-size: 0.8em; }

        /* Mobile overrides placed AFTER base rules so cascade order wins */
        @media screen and (max-width: 768px) {
            div[data-testid="stTabs"] [role="tablist"] {
                overflow-x: auto !important;
                overflow-y: hidden !important;
                -webkit-overflow-scrolling: touch;
                scrollbar-width: none;
            }
            div[data-testid="stTabs"] [role="tablist"]::-webkit-scrollbar {
                display: none;
            }
            div[data-testid="stTabs"] [role="tablist"] button {
                flex: 0 0 auto !important;
                font-size: 0.78rem !important;
                padding-left: 12px !important;
                padding-right: 12px !important;
            }
            .en-table { font-size: 0.78rem; }
            .en-table th, .en-table td { padding: 6px 8px; }
        }

        /* Reduced motion accessibility */
        @media (prefers-reduced-motion: reduce) {
            [data-testid="stMetric"],
            [data-testid="stExpander"],
            [data-testid="stBaseButton-primary"],
            [data-testid="stBaseButton-secondary"],
            [data-testid="stBaseLinkButton-primary"],
            [data-testid="stBaseLinkButton-secondary"],
            a,
            .social-btn {
                transition-duration: 0.01ms !important;
                animation-duration: 0.01ms !important;
            }
        }
    </style>
    """
    st.markdown(minimal_css, unsafe_allow_html=True)

    # JavaScript for Hover-to-Open selectboxes (maintained from original)
    hover_js = """
    <script>
        (function() {
            const doc = (window.parent && window.parent.document) ? window.parent.document : document;
            const trigger = (el) => {
                ['mousedown', 'mouseup', 'click'].forEach(name => {
                    const evt = new MouseEvent(name, { bubbles: true, cancelable: true, view: window.parent || window });
                    el.dispatchEvent(evt);
                });
            };

            const handleHover = (e) => {
                const selectbox = e.target.closest('div[data-testid="stSelectbox"]');
                if (selectbox && !selectbox.dataset.hoverLock) {
                     const btn = selectbox.querySelector('div[role="button"]') || selectbox.querySelector('input');
                     const isOpen = !!doc.querySelector('div[role="listbox"]');
                     
                     if (btn && !isOpen) {
                          trigger(btn);
                          selectbox.dataset.hoverLock = "true";
                          setTimeout(() => { selectbox.dataset.hoverLock = ""; }, 500);
                     }
                }
            };

            doc.addEventListener('mouseover', handleHover);
        })();
    </script>
    """
    st.markdown(hover_js, unsafe_allow_html=True)

def add_contact_section():
    """
    Adds a stylized social contact footer (LinkedIn & Facebook).
    """
    contact_html = """
    <style>
    .premium-footer {
        margin-top: 4rem;
        padding: 2rem 1rem;
        border-top: 1px solid rgba(255, 255, 255, 0.08);
        text-align: center;
        display: flex;
        flex-direction: column;
        align-items: center;
        gap: 1.5rem;
    }
    .footer-socials {
        display: flex;
        gap: 1rem;
    }
    .social-btn {
        display: flex;
        align-items: center;
        justify-content: center;
        width: 44px;
        height: 44px;
        border-radius: 12px;
        background: var(--secondary-background-color);
        border: 1px solid rgba(255, 255, 255, 0.08);
        color: var(--text-color) !important;
        opacity: 0.7;
        transition: transform 160ms var(--en-ease), opacity 160ms var(--en-ease), border-color 160ms var(--en-ease), box-shadow 160ms var(--en-ease);
    }
    .social-btn:hover {
        background: var(--secondary-background-color);
        opacity: 1;
        transform: translateY(-2px);
        border-color: var(--en-accent-border);
        box-shadow: 0 4px 12px rgba(0, 0, 0, 0.2);
    }
    .social-btn:active {
        transform: scale(0.96);
        transition-duration: 70ms;
    }
    .social-btn svg {
        width: 20px;
        height: 20px;
        fill: currentColor;
    }
    .footer-text {
        font-family: 'Inter', sans-serif;
        font-size: 0.85rem;
        color: var(--text-color);
        opacity: 0.5;
        letter-spacing: 0.02em;
    }
    </style>
    <div class="premium-footer">
        <div class="footer-socials">
            <a href="https://www.linkedin.com/in/fahimfaisal09" target="_blank" class="social-btn" title="LinkedIn">
                <svg viewBox="0 0 24 24"><path d="M19 0h-14c-2.761 0-5 2.239-5 5v14c0 2.761 2.239 5 5 5h14c2.762 0 5-2.239 5-5v-14c0-2.761-2.238-5-5-5zm-11 19h-3v-11h3v11zm-1.5-12.268c-.966 0-1.75-.79-1.75-1.764s.784-1.764 1.75-1.764 1.75.79 1.75 1.764-.783 1.764-1.75 1.764zm13.5 12.268h-3v-5.604c0-3.368-4-3.113-4 0v5.604h-3v-11h3v1.765c1.396-2.586 7-2.777 7 2.476v6.759z"/></svg>
            </a>
            <a href="https://www.facebook.com/share/17EJzb4i2E/" target="_blank" class="social-btn" title="Facebook">
                <svg viewBox="0 0 24 24"><path d="M9 8h-3v4h3v12h5v-12h3.642l.358-4h-4v-1.667c0-.955.192-1.333 1.115-1.333h2.885v-5h-3.808c-3.596 0-5.192 1.583-5.192 4.615v3.385z"/></svg>
            </a>
        </div>
        <div class="footer-text">
            Developed for Academic Excellence
        </div>
    </div>
    """
    st.markdown(contact_html, unsafe_allow_html=True)


def format_exam_label(e):
    """Condenses exam title with exam ID for dropdowns."""
    name = e.get('exam_name') or f"Exam {e['exam_id']}"
    match = re.search(r'(?i)(\d[A-Za-z]+)\s+year\s+(\d[A-Za-z]+)\s+Semester.*?(?:of\s+)?(\d{4})', name)
    if match:
        name = f"{match.group(1).capitalize()} Yr {match.group(2).capitalize()} Sem'{match.group(3)[-2:]}"
    elif len(name) > 40:
        name = name[:37] + "…"
    return f"{name} [{e['exam_id']}]"


@st.cache_data(ttl=3600)
def pre_warm_resources(pro_id):
    """Concurrently pre-warm the connection pool and pre-fetch program/session/exam metadata."""
    import cli_scraper as cs
    cs.warm_connection_pool(num_connections=6)
    cs.fetch_programs_and_sessions()
    if pro_id:
        cs.fetch_exams(pro_id)
    return True


def run_deep_analysis(reg_no, sess_id, profile_name, pro_id, exam_label_str):
    """Fetch full student record from portal and compute precise analysis."""
    if not pro_id:
        return None
    import cli_scraper as cs
    import database as db
    _, _sessions = cs.fetch_programs_and_sessions()
    _all_exams = cs.fetch_exams(pro_id)
    if not _all_exams:
        return None

    _filtered_eids = cs.get_relevant_exams(sess_id, _sessions, _all_exams)
    _history = cs.run_batch_scan_engine(
        tasks=[(int(reg_no), sess_id, _eid) for _eid in _filtered_eids],
        pro_id=pro_id,
        exam_id="0",
        all_sessions=_sessions,
        num_threads=20,
    )
    if not _history:
        return None

    for rec in _history:
        eid = rec.get('_exam_id')
        if eid and eid in _all_exams:
            rec['_exam_name'] = _all_exams[eid]
    result = db.compute_deep_analysis(_history, profile_name, exam_label_str)
    if result is not None:
        result['_history'] = _history
    return result


def render_pattern_search_input(key_prefix: str) -> tuple[str, int, bool]:
    """Render a 10-digit fixed/variable pattern input with live position guide and iteration count."""
    import cli_scraper as cs

    pattern = st.text_input(
        "10-Digit Pattern Mask",
        placeholder="e.g., 2022?54??? (digits = fixed, ? or * = variable 0-9)",
        max_chars=20,
        key=f"{key_prefix}_pattern_mask",
        help="Enter 10 characters: fix known digits (0-9) and put ?, *, x, or _ for unknown digits."
    )
    mod10 = st.checkbox(
        "Use DU Modulo-10 Checksum (10x faster for 10-digit regs)",
        value=True,
        key=f"{key_prefix}_pattern_mod10",
        help="All valid 10-digit DU registration numbers have digits summing to a multiple of 10. Uncheck to brute-force every combination."
    )

    clean = pattern.strip()
    if not clean:
        st.caption("Example for Batch 10 (all campuses): `2022?54???` -> 1,000 iterations with Mod-10 (or 10,000 without).")
        return "", 0, False

    # Live 10-position visual badge strip so positions 1..10 cannot be miscounted
    cells = []
    for idx in range(10):
        ch = clean[idx] if idx < len(clean) else "·"
        if ch.isdigit():
            bg, fg, bd = "rgba(16,185,129,0.16)", "#10b981", "rgba(16,185,129,0.45)"
        elif ch in cs._PATTERN_WILDCARDS:
            bg, fg, bd = "rgba(6,182,212,0.16)", "#06b6d4", "rgba(6,182,212,0.45)"
        else:
            bg, fg, bd = "rgba(148,163,184,0.10)", "var(--text-color)", "rgba(148,163,184,0.25)"
        cells.append(
            f"<div style='flex:1;min-width:26px;text-align:center;padding:4px 2px;border-radius:6px;"
            f"background:{bg};border:1px solid {bd};'>"
            f"<div style='font-size:0.62rem;opacity:0.65;'>{idx + 1}</div>"
            f"<div style='font-family:Fira Code,monospace;font-weight:600;color:{fg};'>{_html.escape(ch)}</div>"
            f"</div>"
        )
    st.markdown(f"<div style='display:flex;gap:4px;margin:4px 0 8px 0;'>{''.join(cells)}</div>", unsafe_allow_html=True)

    if len(clean) != 10:
        st.warning(f"Enter all 10 characters ({len(clean)}/10 entered). Example: `2022?54???`.")
        return "", 0, False

    try:
        cnt, fixed_pos, wild_pos = cs.count_pattern_iterations(clean, mod10=mod10)
    except ValueError as exc:
        st.error(str(exc))
        return "", 0, False

    if cnt == 0:
        st.warning("All 10 digits are fixed and do not satisfy DU Modulo-10 checksum (0 iterations). Uncheck Modulo-10 or adjust digits.")
        return "", 0, False

    raw_cnt = 10 ** len(wild_pos)
    fixed_str = ", ".join(map(str, fixed_pos)) if fixed_pos else "None"
    wild_str = ", ".join(map(str, wild_pos)) if wild_pos else "None"
    if mod10 and wild_pos:
        st.info(f"**{cnt:,} iterations** (DU Mod-10 pruned from {raw_cnt:,}) • Fixed pos: `{fixed_str}` • Variable pos: `{wild_str}`")
    else:
        st.info(f"**{cnt:,} iterations** (brute-force) • Fixed pos: `{fixed_str}` • Variable pos: `{wild_str}`")

    if clean[0] == "0" or clean[0] in cs._PATTERN_WILDCARDS:
        st.caption("⚠️ Position 1 is `0` or variable; DU 10-digit regs usually start with the cohort year digit (e.g. `2`).")

    token = f"{clean}@mod10" if mod10 else clean
    return token, cnt, True


def render_dept_selector(selected_campus: str, key: str, include_all: bool = False) -> str:
    """Responsive sidebar department segmented control; blacks out EEE/Civil for non-FEC campuses."""
    dept_opts = (["All"] if include_all else []) + ["CSE", "EEE", "Civil"]
    default_val = "All" if include_all else "CSE"
    is_non_fec = str(selected_campus).strip().upper() not in ("FEC", "ALL", "ALL CAMPUSES")
    if key not in st.session_state:
        st.session_state[key] = default_val
    if is_non_fec:
        st.session_state[key] = "CSE"
        nth_start = 3 if include_all else 2
        st.markdown(
            f"<style>[data-testid='stSidebar'] .st-key-{key} button:nth-of-type(n+{nth_start}){{opacity:0.22!important;pointer-events:none!important;background:var(--background-color)!important;}}</style>",
            unsafe_allow_html=True,
        )
    selected = st.sidebar.segmented_control("Department", dept_opts, key=key) or default_val
    return "CSE" if is_non_fec else selected
