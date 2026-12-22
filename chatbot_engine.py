"""
chatbot_engine.py — CampusBot NLP & Analytics Engine.
Combines TF-IDF + LogisticRegression intent classification, stdlib entity extraction,
read-only SQLite analytics, ML GPA forecasting, and pending-exam tracking.
"""
from __future__ import annotations

import difflib
import hashlib
import json
import logging
import os
import re
import sqlite3
from typing import Any

import numpy as np
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import accuracy_score, classification_report, confusion_matrix, f1_score
from sklearn.model_selection import StratifiedKFold, cross_val_predict
from sklearn.pipeline import FeatureUnion, Pipeline

import database as db
import ml_predictor

logger = logging.getLogger(__name__)

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
PENDING_GRADES_PATH = os.path.join(BASE_DIR, "exam_monitor", "pending_grades.json")
EXCLUDED_BATCH_RE = re.compile(r"\b0?[56]$")
MIN_RESEARCH_SESSION = 20
CONFIDENCE_THRESHOLD = 0.30

INTENT_LABELS: dict[str, str] = {
    "greeting_help": "Greeting & Help",
    "dataset_overview": "Dataset Overview",
    "student_lookup": "Student Lookup",
    "gpa_prediction": "GPA Prediction & Target",
    "hardest_subjects": "Hardest Subjects",
    "retake_stats": "Retake & Improvement Stats",
    "batch_campus_compare": "Batch & Campus Comparison",
    "credit_curriculum": "Credits & Curriculum",
    "pending_new_exams": "Pending Exams",
    "top_performers": "Top Performers",
    "how_it_works": "How It Works",
}

# ponytail: ~140 in-code utterances trained on startup (<100 ms); move to external JSON/joblib if corpus exceeds ~2k rows.
INTENT_CORPUS: list[tuple[str, str]] = [
    # greeting_help
    ("hi", "greeting_help"),
    ("hello", "greeting_help"),
    ("hey", "greeting_help"),
    ("hello there", "greeting_help"),
    ("hey chatbot", "greeting_help"),
    ("hi assistant", "greeting_help"),
    ("good morning", "greeting_help"),
    ("help", "greeting_help"),
    ("help me", "greeting_help"),
    ("what can you do", "greeting_help"),
    ("how do i use this chatbot", "greeting_help"),
    ("show me example questions", "greeting_help"),
    ("list your features and help", "greeting_help"),
    ("who are you", "greeting_help"),
    ("what commands can i ask", "greeting_help"),
    ("tell me what things you can do", "greeting_help"),
    ("what things can you do", "greeting_help"),
    ("list all your functionalities", "greeting_help"),
    ("what does this app do", "greeting_help"),
    ("show all your features and capabilities", "greeting_help"),
    ("find out what you can do", "greeting_help"),
    ("thanks for the help", "greeting_help"),
    ("thank you", "greeting_help"),
    # dataset_overview
    ("dataset overview", "dataset_overview"),
    ("how many students are in the database", "dataset_overview"),
    ("database summary statistics", "dataset_overview"),
    ("which colleges are covered", "dataset_overview"),
    ("list all available batches and profiles", "dataset_overview"),
    ("how many profiles and exams do we have", "dataset_overview"),
    ("show total grades stored in sqlite", "dataset_overview"),
    ("what departments are included in this dataset", "dataset_overview"),
    ("tell me about the data sources", "dataset_overview"),
    ("summary of academic database", "dataset_overview"),
    ("how big is the dataset", "dataset_overview"),
    ("count students exams and subjects", "dataset_overview"),
    ("overview of all colleges and sessions", "dataset_overview"),
    ("what data is loaded in the advisor", "dataset_overview"),
    # student_lookup
    ("find student 908 in cse 09", "student_lookup"),
    ("lookup student registration 959", "student_lookup"),
    ("show cgpa of student 912 cse 09", "student_lookup"),
    ("academic history of 908", "student_lookup"),
    ("student profile details for 920", "student_lookup"),
    ("search for student fahim", "student_lookup"),
    ("find student name israt jahan", "student_lookup"),
    ("show semester gpa breakdown for 908 cse 09", "student_lookup"),
    ("what is the current cgpa of 937 cse 09", "student_lookup"),
    ("get transcript summary of 909 cse 09", "student_lookup"),
    ("check result of reg 913", "student_lookup"),
    ("who is student 918 in cse 09", "student_lookup"),
    ("lookup reg no 579 civil 07", "student_lookup"),
    ("show grades of student 924", "student_lookup"),
    # gpa_prediction
    ("predict graduation cgpa for 908 cse 09", "gpa_prediction"),
    ("forecast future gpa of student 959", "gpa_prediction"),
    ("what will my final cgpa be", "gpa_prediction"),
    ("predict next semester gpa for 912 cse 09", "gpa_prediction"),
    ("what gpa do i need to reach 3.50 cgpa", "gpa_prediction"),
    ("target cgpa 3.75 calculation for 908 cse 09", "gpa_prediction"),
    ("how much gpa required to hit 3.60", "gpa_prediction"),
    ("graduation projection for 920 cse 09", "gpa_prediction"),
    ("estimate final cgpa for 913 cse 09", "gpa_prediction"),
    ("can i reach 3.80 cgpa before graduation", "gpa_prediction"),
    ("predict remaining semesters for 909 cse 09", "gpa_prediction"),
    ("ml forecast of cgpa trend for 908", "gpa_prediction"),
    ("gpa goal calculator for 3.5", "gpa_prediction"),
    ("what if projection to get 3.7 cgpa", "gpa_prediction"),
    # hardest_subjects
    ("hardest cse subjects", "hardest_subjects"),
    ("which subjects have the highest fail rate", "hardest_subjects"),
    ("toughest courses in eee", "hardest_subjects"),
    ("lowest average grade point subjects", "hardest_subjects"),
    ("most failed subjects in civil", "hardest_subjects"),
    ("show difficult courses with high failure percentage", "hardest_subjects"),
    ("worst performing subjects overall", "hardest_subjects"),
    ("top 10 hardest subjects in cse", "hardest_subjects"),
    ("which course do students fail most often", "hardest_subjects"),
    ("subjects with lowest pass rate in eee", "hardest_subjects"),
    ("find hardest subjects for cse 09", "hardest_subjects"),
    ("what are the hardest subjects across all colleges", "hardest_subjects"),
    ("courses with lowest average gp", "hardest_subjects"),
    ("failure rate ranking of subjects", "hardest_subjects"),
    # retake_stats
    ("retake rates by department", "retake_stats"),
    ("retake statistics in eee", "retake_stats"),
    ("improvement exam stats for cse", "retake_stats"),
    ("which department has the most retakes", "retake_stats"),
    ("how many students take retake exams", "retake_stats"),
    ("compare retake and improvement counts", "retake_stats"),
    ("civil retake percentage", "retake_stats"),
    ("show research records retake summary", "retake_stats"),
    ("percentage of improvement attempts in cse", "retake_stats"),
    ("department wise retake analysis", "retake_stats"),
    ("which courses have the most retakes", "retake_stats"),
    ("retake and improvement breakdown", "retake_stats"),
    ("how frequent are retakes across departments", "retake_stats"),
    ("show retake statistics", "retake_stats"),
    # batch_campus_compare
    ("compare fec vs mec cse 09", "batch_campus_compare"),
    ("compare batches cse 08 and cse 09", "batch_campus_compare"),
    ("campus comparison for cse 09", "batch_campus_compare"),
    ("compare all colleges for 3rd year 2nd semester", "batch_campus_compare"),
    ("how does fec perform against niter and sec", "batch_campus_compare"),
    ("cross batch performance comparison", "batch_campus_compare"),
    ("compare mec vs simt vs fec", "batch_campus_compare"),
    ("which college performs best in cse 08", "batch_campus_compare"),
    ("average gpa across campuses", "batch_campus_compare"),
    ("compare civil 07 and civil 08", "batch_campus_compare"),
    ("compare eee 08 vs eee 09", "batch_campus_compare"),
    ("campus ranking comparison", "batch_campus_compare"),
    ("all campus exam comparison", "batch_campus_compare"),
    ("compare college performance in semester 5", "batch_campus_compare"),
    # credit_curriculum
    ("how many credits is ce-700 2nd semester", "credit_curriculum"),
    ("what is the credit weight of cse-2201", "credit_curriculum"),
    ("list cse semester 5 courses", "credit_curriculum"),
    ("show curriculum courses for eee 3rd semester", "credit_curriculum"),
    ("how many total credits in cse semester 6", "credit_curriculum"),
    ("credit hours of eee-1103", "credit_curriculum"),
    ("syllabus courses for civil 4th year 1st semester", "credit_curriculum"),
    ("what courses are in cse 2-2", "credit_curriculum"),
    ("check credit mapping for math-1207", "credit_curriculum"),
    ("credits of ce-700 in 1st semester", "credit_curriculum"),
    ("total required credits for eee semester 4", "credit_curriculum"),
    ("show subject credits for cse-3101", "credit_curriculum"),
    ("which courses belong to semester 1 cse", "credit_curriculum"),
    ("credit breakdown of civil semester 8", "credit_curriculum"),
    # pending_new_exams
    ("any pending exams", "pending_new_exams"),
    ("which exams are pending", "pending_new_exams"),
    ("show pending grades monitor status", "pending_new_exams"),
    ("pending exam tracker summary", "pending_new_exams"),
    ("how many exams are awaiting grade sheets", "pending_new_exams"),
    ("are there any new exam results waiting", "pending_new_exams"),
    ("check currently tracked pending exams", "pending_new_exams"),
    ("list exams currently tracked as pending", "pending_new_exams"),
    ("status of pending examination results", "pending_new_exams"),
    ("which exam results are still pending", "pending_new_exams"),
    ("new publications awaiting results", "pending_new_exams"),
    ("show pending exam ids", "pending_new_exams"),
    ("list pending grade sheet alerts", "pending_new_exams"),
    ("pending grades tracker status", "pending_new_exams"),
    # top_performers
    ("top 5 in cse 09", "top_performers"),
    ("who has the highest cgpa in cse 09", "top_performers"),
    ("top performers in mec cse 08", "top_performers"),
    ("show top 10 students in civil 07", "top_performers"),
    ("best students in eee 08", "top_performers"),
    ("who topped exam 1889", "top_performers"),
    ("merit list top 5 for cse 08", "top_performers"),
    ("leaderboard of highest cgpa", "top_performers"),
    ("top rankers across all campuses", "top_performers"),
    ("show class toppers for cse 10", "top_performers"),
    ("highest scoring students in exam", "top_performers"),
    ("top 3 students by cgpa", "top_performers"),
    ("rank the best students in fec cse 09", "top_performers"),
    ("who is rank 1 in cse 09", "top_performers"),
    # how_it_works
    ("tell me how you work", "how_it_works"),
    ("how do you work", "how_it_works"),
    ("explain how this project works", "how_it_works"),
    ("how does campusbot work", "how_it_works"),
    ("describe your architecture for my examiner", "how_it_works"),
    ("what algorithm do you use", "how_it_works"),
    ("how were you built", "how_it_works"),
    ("explain your nlp pipeline", "how_it_works"),
    ("how does your gpa prediction model work", "how_it_works"),
    ("tell me about my project", "how_it_works"),
    ("what model and libraries do you use", "how_it_works"),
    ("explain how intent classification works here", "how_it_works"),
    ("how does entity extraction work", "how_it_works"),
    ("describe the system design and workflow", "how_it_works"),
    ("what tech stack powers this chatbot", "how_it_works"),
    ("how is this assistant implemented", "how_it_works"),
]

COLLEGE_ALIASES: dict[str, str] = {
    "fec": "FEC",
    "faridpur": "FEC",
    "mec": "MEC",
    "mymensingh": "MEC",
    "niter": "NITER",
    "textile": "NITER",
    "sec": "SEC",
    "shyamoli": "SEC",
    "simt": "SIMT",
    "saic": "SIMT",
}

SUBJECT_RE = re.compile(
    r"\b(CSE|EEE|CE|CHE|ENG|MATH|PHY|HUM|ECO|STAT|ME|IPE|IEE|IEEE|IN)[-\s]?(\d{3,4})\b",
    re.IGNORECASE,
)
REG_NUM_RE = re.compile(r"\b(\d{3,10})\b")
EXAM_ID_RE = re.compile(r"\bexam(?:\s+id)?\s+#?(\d{3,5})\b", re.IGNORECASE)
TOP_N_RE = re.compile(r"\btop\s+(\d{1,2})\b", re.IGNORECASE)
TARGET_CGPA_RE = re.compile(
    r"(?:target|reach|hit|need|want|goal|get|achieve)\s+(?:a\s+)?([0-4](?:\.\d{1,2})?)\b",
    re.IGNORECASE,
)
YEAR_SEM_RE = re.compile(
    r"\b([1-4])(?:st|nd|rd|th)?\s*(?:year|yr)?\s*[-/\s]\s*([12])(?:st|nd)?(?:\s*(?:sem(?:ester)?))?\b",
    re.IGNORECASE,
)
SEM_ONLY_RE = re.compile(
    r"\b(?:sem(?:ester)?\s*([1-8])|([1-8])(?:st|nd|rd|th)\s+sem(?:ester)?)\b",
    re.IGNORECASE,
)
ORDINAL_YEAR = {1: "1st", 2: "2nd", 3: "3rd", 4: "4th"}
ORDINAL_SEM = {1: "1st", 2: "2nd"}

CAPABILITIES_RE = re.compile(
    r"\b("
    r"what\s+(?:things\s+|all\s+)?(?:can\s+you|you\s+can)\s+do"
    r"|what\s+does\s+this\s+(?:app|bot|chatbot|assistant|project)\s+do"
    r"|your\s+(?:features|capabilities|functionalities|functions|commands)"
    r"|(?:list|show)\s+(?:all\s+)?(?:your\s+)?(?:features|capabilities|functionalities|commands|example\s+questions)"
    r"|how\s+do\s+i\s+use\s+this"
    r"|help"
    r")\b",
    re.IGNORECASE,
)
HOW_IT_WORKS_RE = re.compile(
    r"\b("
    r"how\s+(?:do\s+you|does\s+(?:it|this|campusbot|the\s+(?:app|bot|chatbot|system|project)))\s+work"
    r"|how\s+(?:you|this|it)\s+(?:are|were|was|is)\s+(?:built|made|designed|trained|implemented)"
    r"|(?:explain|describe|tell\s+me\s+about|show|search|view)\s+(?:your|the|this|my)\s+(?:project|architecture|pipeline|model|workflow|design|implementation|system|tech\s+stack|nlp)"
    r"|what\s+(?:algorithm|model|ml|tech\s+stack|libraries)\s+do\s+you\s+use"
    r"|how\s+does\s+(?:your\s+)?(?:gpa\s+prediction|intent\s+classifier|entity\s+extraction)\s+work"
    r")\b",
    re.IGNORECASE,
)


def _is_allowed_profile(profile_name: str | None) -> bool:
    """Exclude legacy batches 05 and 06 from chatbot scope."""
    name = str(profile_name or "").strip().lower()
    return bool(name) and not EXCLUDED_BATCH_RE.search(name)


def get_allowed_profiles() -> dict[str, Any]:
    """Return profiles excluding legacy batches 05 and 06."""
    return {k: v for k, v in db.get_profiles().items() if _is_allowed_profile(k)}


def _ro_connect() -> sqlite3.Connection:
    """Open the local SQLite database in strict read-only URI mode."""
    return sqlite3.connect(f"file:{db.DB_PATH}?mode=ro", uri=True, timeout=10.0)


def _mask_name(name: str | None, reg_no: Any, anonymized: bool) -> str:
    """Deterministically mask student names when Anonymized Demo Mode is active."""
    clean = str(name or "").strip() or "Unknown"
    if not anonymized:
        return clean
    digest = hashlib.sha256(f"{reg_no}:{clean}".encode("utf-8")).hexdigest()[:6].upper()
    return f"Student #{digest}"


def _mask_reg(reg_no: Any, anonymized: bool) -> str:
    """Keep suffix visible for academic traceability while obscuring prefix in demo mode."""
    s = str(reg_no or "")
    if not anonymized or len(s) <= 3:
        return s
    return f"•••{s[-3:]}"


def _load_json_safe(path: str) -> tuple[dict[str, Any], str | None]:
    """Load a JSON object safely without crashing if missing or malformed."""
    try:
        with open(path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        return (data if isinstance(data, dict) else {}), None
    except (OSError, json.JSONDecodeError) as exc:
        logger.warning("Failed to load %s: %s", path, exc)
        return {}, f"Could not read `{os.path.basename(path)}`: {exc}"


def train_and_evaluate() -> dict[str, Any]:
    """Train TF-IDF + LogisticRegression intent classifier and compute 5-fold CV metrics."""
    texts = [t for t, _ in INTENT_CORPUS]
    labels = [y for _, y in INTENT_CORPUS]
    label_order = list(INTENT_LABELS.keys())

    def _make_pipe() -> Pipeline:
        features = FeatureUnion([
            (
                "word",
                TfidfVectorizer(
                    ngram_range=(1, 2),
                    sublinear_tf=True,
                    token_pattern=r"(?u)\b[a-zA-Z]{2,}\b",
                ),
            ),
            (
                "char",
                TfidfVectorizer(
                    analyzer="char_wb",
                    ngram_range=(3, 5),
                    sublinear_tf=True,
                ),
            ),
        ])
        return Pipeline([
            ("features", features),
            ("clf", LogisticRegression(max_iter=1000, C=4.0, random_state=42)),
        ])

    skf = StratifiedKFold(n_splits=5, shuffle=True, random_state=42)
    y_pred = cross_val_predict(_make_pipe(), texts, labels, cv=skf)
    return {
        "model": _make_pipe().fit(texts, labels),
        "labels": label_order,
        "corpus": INTENT_CORPUS,
        "accuracy": float(accuracy_score(labels, y_pred)),
        "macro_f1": float(f1_score(labels, y_pred, average="macro")),
        "report": classification_report(
            labels, y_pred, labels=label_order, output_dict=True, zero_division=0
        ),
        "confusion_matrix": confusion_matrix(labels, y_pred, labels=label_order).tolist(),
        "misclassified": [
            {"text": texts[i], "true": labels[i], "predicted": str(y_pred[i])}
            for i in range(len(texts))
            if labels[i] != y_pred[i]
        ],
    }


def extract_entities(text: str, profiles: dict[str, Any] | None = None) -> dict[str, Any]:
    """Extract structured academic entities using stdlib regex and difflib only."""
    # ponytail: regex + difflib fuzzy match; handles typoed names/batches up to ~2k students in <20 ms; switch to FTS5 if >50k.
    if profiles is None:
        profiles = get_allowed_profiles()
    low = text.lower().strip()
    entities: dict[str, Any] = {}

    if (m := SUBJECT_RE.search(text)):
        entities["subject_code"] = f"{m.group(1).upper()}-{m.group(2)}"
    if (m := EXAM_ID_RE.search(text)):
        entities["exam_id"] = m.group(1)

    # Profile names — longest substring first so "mec cse 09" beats "cse 09"
    matched_profiles: list[str] = []
    remaining = low
    for key in sorted(profiles.keys(), key=len, reverse=True):
        pat = rf"\b{re.escape(key.lower())}\b"
        if re.search(pat, remaining):
            matched_profiles.append(key)
            remaining = re.sub(pat, " ", remaining)
    if not matched_profiles:
        for tok in re.findall(r"[a-z]+\s*\d{2}", low):
            norm = re.sub(r"\s+", " ", tok.strip())
            hit = difflib.get_close_matches(norm, list(profiles.keys()), n=1, cutoff=0.78)
            if hit and hit[0] not in matched_profiles:
                matched_profiles.append(hit[0])
    if matched_profiles:
        entities["profiles"] = matched_profiles
        entities["profile_name"] = matched_profiles[0]

    colleges = []
    for alias, code in COLLEGE_ALIASES.items():
        if re.search(rf"\b{re.escape(alias)}\b", low) and code not in colleges:
            colleges.append(code)
    if colleges:
        entities["colleges"] = colleges
        entities["college"] = colleges[0]

    # Department (scrub subject code so CE-700 does not falsely force Civil)
    text_wo_subj = SUBJECT_RE.sub(" ", low)
    if re.search(r"\bcse\b|computer science", text_wo_subj):
        entities["dept"] = "CSE"
    elif re.search(r"\beee\b|electrical", text_wo_subj):
        entities["dept"] = "EEE"
    elif re.search(r"\bcivil\b|\bce\b", text_wo_subj):
        entities["dept"] = "Civil"

    if (ys := YEAR_SEM_RE.search(text)):
        yr, sm = int(ys.group(1)), int(ys.group(2))
        entities["semester_num"] = (yr - 1) * 2 + sm
        entities["semester_pattern"] = f"{ORDINAL_YEAR[yr]} year {ORDINAL_SEM[sm]} Semester"
    elif (so := SEM_ONLY_RE.search(text)):
        snum = int(so.group(1) or so.group(2))
        yr, sm = (snum - 1) // 2 + 1, (1 if snum % 2 == 1 else 2)
        entities["semester_num"] = snum
        entities["semester_pattern"] = f"{ORDINAL_YEAR[yr]} year {ORDINAL_SEM[sm]} Semester"

    if (tn := TOP_N_RE.search(text)):
        entities["top_n"] = max(1, min(25, int(tn.group(1))))

    if (tc := TARGET_CGPA_RE.search(text)):
        val = float(tc.group(1))
        if 0.0 < val <= 4.0:
            entities["target_cgpa"] = round(val, 2)

    scrubbed = TARGET_CGPA_RE.sub(" ", EXAM_ID_RE.sub(" ", SUBJECT_RE.sub(" ", text)))
    for num in REG_NUM_RE.findall(scrubbed):
        n_int = int(num)
        if 2015 <= n_int <= 2035 and len(num) == 4:
            continue
        if num == entities.get("exam_id"):
            continue
        entities["reg_no"] = n_int
        break

    name_scrub = re.sub(r"\b(?:cse|eee|civil)\s*\d{2}\b", " ", text_wo_subj, flags=re.IGNORECASE)
    name_scrub = re.sub(
        r"\b(find|lookup|look|up|search|for|show|get|give|me|tell|please|student|name|reg|registration|no|number|"
        r"details|profile|cgpa|gpa|history|transcript|grades|results?|records?|summary|info|academic|full|all|"
        r"check|who|is|of|in|from|with|about|his|her|their|my|the|and|what|current|semester|breakdown|"
        r"cse|eee|civil|mec|fec|niter|sec|simt)\b",
        " ",
        name_scrub,
        flags=re.IGNORECASE,
    )
    name_scrub = re.sub(r"\s+", " ", re.sub(r"\b\d+\b|[^a-zA-Z\s.]", " ", name_scrub)).strip()
    if len(name_scrub) >= 3:
        entities["name_query"] = name_scrub

    return entities


def _disambiguate_intent(
    raw_intent: str, confidence: float, text: str, entities: dict[str, Any]
) -> tuple[str, float]:
    """Apply lightweight explicit-entity guards to boost demo precision."""
    # ponytail: explicit keyword/entity overrides layered over TF-IDF probabilities; remove once corpus >1k labeled rows.
    low = text.lower()
    if entities.get("subject_code") and re.search(r"\b(credit|credits|course|syllabus|hour|hours)\b", low):
        return "credit_curriculum", max(confidence, 0.85)
    if re.search(r"\b(pending|awaiting grade)\b", low):
        return "pending_new_exams", max(confidence, 0.85)
    if (entities.get("reg_no") or entities.get("target_cgpa")) and re.search(
        r"\b(predict|forecast|target|reach|hit|need|graduation|projection|future)\b", low
    ):
        return "gpa_prediction", max(confidence, 0.85)
    if re.search(r"\bretake|improvement\b", low):
        return "retake_stats", max(confidence, 0.80)
    if re.search(r"\b(hardest|toughest|most failed|fail rate|lowest pass)\b", low):
        return "hardest_subjects", max(confidence, 0.80)
    if re.search(r"\b(compare|comparison|vs)\b", low) and (
        len(entities.get("profiles", [])) >= 2 or len(entities.get("colleges", [])) >= 2
    ):
        return "batch_campus_compare", max(confidence, 0.82)
    if (
        not entities.get("reg_no")
        and not entities.get("target_cgpa")
        and not entities.get("subject_code")
        and HOW_IT_WORKS_RE.search(low)
    ):
        return "how_it_works", max(confidence, 0.85)
    if (
        not entities.get("reg_no")
        and not entities.get("subject_code")
        and CAPABILITIES_RE.search(low)
    ):
        return "greeting_help", max(confidence, 0.85)
    if (entities.get("reg_no") or entities.get("name_query")) and (
        re.search(r"\b(find|lookup|look up|search|who is|name of)\b", low)
        or (entities.get("profile_name") and re.search(r"\b(results?|cgpa|gpa|grades|transcript)\b", low))
    ):
        return "student_lookup", max(confidence, 0.80)
    return raw_intent, confidence


def _base_response(
    intent: str,
    confidence: float,
    answer_md: str,
    metrics: list[dict[str, Any]] | None = None,
    table: list[dict[str, Any]] | None = None,
    chart: dict[str, Any] | None = None,
) -> dict[str, Any]:
    return {
        "intent": intent,
        "confidence": round(float(confidence), 4),
        "answer_md": answer_md,
        "metrics": metrics or [],
        "table": table or [],
        "chart": chart,
    }


def get_dataset_stats() -> dict[str, Any]:
    """Return read-only DB counts (excluding batches 05/06 and sessions < 20) and pending exam summary."""
    conn = _ro_connect()
    try:
        profiles_cnt, students_cnt, exam_results_cnt, unique_exams_cnt, subject_grades_cnt, unique_subjects_cnt = conn.execute(
            """
            SELECT
                (SELECT COUNT(*) FROM profiles WHERE LOWER(name) NOT GLOB '* 0[56]'),
                (SELECT COUNT(*) FROM students WHERE LOWER(profile_name) NOT GLOB '* 0[56]'),
                (SELECT COUNT(*) FROM exam_results WHERE LOWER(profile_name) NOT GLOB '* 0[56]'),
                (SELECT COUNT(DISTINCT exam_id) FROM exam_results WHERE LOWER(profile_name) NOT GLOB '* 0[56]'),
                (SELECT COUNT(*) FROM subject_grades WHERE LOWER(profile_name) NOT GLOB '* 0[56]'),
                (SELECT COUNT(DISTINCT subject_code) FROM subject_grades WHERE LOWER(profile_name) NOT GLOB '* 0[56]')
            """
        ).fetchone()
        clean_research_cnt, bad_research_cnt = conn.execute(
            """
            SELECT
                SUM(CASE WHEN department IN ('CSE', 'EEE', 'Civil') AND CAST(session AS INTEGER) >= ? THEN 1 ELSE 0 END),
                SUM(CASE WHEN department NOT IN ('CSE', 'EEE', 'Civil') OR department IS NULL THEN 1 ELSE 0 END)
            FROM research_records
            """,
            (MIN_RESEARCH_SESSION,),
        ).fetchone()
        colleges = [
            r[0]
            for r in conn.execute(
                "SELECT DISTINCT college FROM profiles WHERE LOWER(name) NOT GLOB '* 0[56]' ORDER BY college"
            ).fetchall()
        ]
    finally:
        conn.close()

    raw_pending, pg_err = _load_json_safe(PENDING_GRADES_PATH)
    pending_grades = {
        k: v
        for k, v in raw_pending.items()
        if isinstance(v, dict) and _is_allowed_profile(v.get("profile_name"))
    }
    return {
        "profiles": int(profiles_cnt or 0),
        "students": int(students_cnt or 0),
        "exam_results": int(exam_results_cnt or 0),
        "unique_exams": int(unique_exams_cnt or 0),
        "subject_grades": int(subject_grades_cnt or 0),
        "unique_subjects": int(unique_subjects_cnt or 0),
        "research_clean": int(clean_research_cnt or 0),
        "research_excluded": int(bad_research_cnt or 0),
        "colleges": colleges,
        "pending_grades": pending_grades,
        "json_errors": [pg_err] if pg_err else [],
    }


def _handle_greeting(query: str = "") -> dict[str, Any]:
    # ponytail: live regex split inside greeting_help keeps casual "hi" terse and capability questions detailed without adding a 12th intent; promote to separate intent if corpus/confusion matrix warrants it.
    if not CAPABILITIES_RE.search(query):
        return {
            "answer_md": (
                "Hi! I'm **CampusBot - your smart academic assistant**, running locally with zero API keys.\n\n"
                "Ask me about academic results, or try **\"what can you do\"** for a full feature guide "
                "and **\"how do you work\"** for a simple explanation of the project."
            ),
        }

    table = [
        {"Area": "Dataset Overview", "What You Can Ask / Get": "Total profiles, students, exams, subjects, colleges, and clean anonymized records", "Example Query": "dataset overview"},
        {"Area": "Student Lookup", "What You Can Ask / Get": "Search by registration number or real name; shows CGPA, latest GPA, exams, and semester GPA trend chart", "Example Query": "find student 908 in cse 09"},
        {"Area": "Multi-Match Student Picker", "What You Can Ask / Get": "When a common name matches multiple students, lists all matches with an interactive dropdown and View button", "Example Query": "find fahim"},
        {"Area": "GPA Prediction & Target Calculator", "What You Can Ask / Get": "Forecasts remaining semester GPAs and graduation CGPA; calculates required GPA to reach a target CGPA", "Example Query": "what gpa do i need to reach 3.50 for 908 cse 09"},
        {"Area": "Hardest Subjects", "What You Can Ask / Get": "Ranks courses by fail rate (GP = 0.0) then lowest average GP (min 10 attempts), filterable by dept, college, batch, or top N", "Example Query": "hardest cse subjects"},
        {"Area": "Retake & Improvement Stats", "What You Can Ask / Get": "Department-level retake and improvement percentages from anonymized records (sessions 20+) with grouped bar chart", "Example Query": "retake rates by department"},
        {"Area": "Batch & Campus Comparison", "What You Can Ask / Get": "Compares batches or colleges for a semester (or overall effective CGPA fallback) with bar chart", "Example Query": "compare fec vs mec cse 09"},
        {"Area": "Credits & Curriculum", "What You Can Ask / Get": "Single-course credit weight (including CE-700 semester-aware override: 1.5 Sem 1 / 3.0 Sem 2) or full semester course table", "Example Query": "list cse semester 5 courses"},
        {"Area": "Top Performers", "What You Can Ask / Get": "Effective-CGPA leaderboard for a batch or cross-campus merit ranking for a specific exam ID (top 1–25)", "Example Query": "top 5 in cse 09 / who topped exam 1889"},
        {"Area": "Pending Grade Sheets", "What You Can Ask / Get": "Lists exams currently awaiting published grade sheets", "Example Query": "any pending exams"},
        {"Area": "Project & Architecture Explanation", "What You Can Ask / Get": "Explains how CampusBot is built in plain English so you can present it to an examiner", "Example Query": "tell me how you work"},
    ]
    return {
        "answer_md": (
            "### What CampusBot Can Do\n"
            "I am **CampusBot - your smart academic assistant**. I answer academic questions locally "
            "using machine learning, simple text matching, and a read-only database — with **no API keys**.\n\n"
            "**Controls & UI Features**\n"
            "- Clickable **sample query chips** above the chat box\n"
            "- Fixed header, tabs, chips, and input bar with a **scrollable chat box**\n"
            "- **Default Batch Scope** dropdown in the sidebar (used when you skip a batch name)\n"
            "- **Anonymized Demo Mode** toggle in the sidebar (**OFF by default**; turn ON to hide student names, mask registration prefixes, and block name searches)\n"
            "- **Clear Chat** button and **Model Evaluation** tab (shows live accuracy, F1 score, confusion matrix, and training examples)\n\n"
            "**Scope & Boundaries**\n"
            "- Covers 5 colleges (FEC, MEC, NITER, SEC, SIMT) and 3 departments (CSE, EEE, Civil)\n"
            "- Legacy batches 05 and 06 are excluded; retake stats use anonymized sessions 20+ only\n\n"
            "Want to explain how I'm built to an examiner? Ask **\"tell me how you work\"**."
        ),
        "table": table,
    }


def _handle_how_it_works(model_bundle: dict[str, Any]) -> dict[str, Any]:
    st = get_dataset_stats()
    intent_cnt = len(model_bundle.get("labels", []))
    corpus_cnt = len(model_bundle.get("corpus", []))
    acc_pct = float(model_bundle.get("accuracy", 0.0)) * 100.0
    f1_pct = float(model_bundle.get("macro_f1", 0.0)) * 100.0
    mis_cnt = len(model_bundle.get("misclassified", []))

    return {
        "answer_md": (
            "### How CampusBot Works\n\n"
            "CampusBot is a **local academic chatbot** built with Python, scikit-learn, SQLite, and Streamlit. "
            "It does **not** use ChatGPT, any paid AI, or any API key — everything runs directly on this project's own code and data.\n\n"
            "**How it answers your question**\n"
            "1. **Check input:** Cleans your message and blocks old batches (05 and 06).\n"
            "2. **Convert text to numbers:** Uses TF-IDF (FeatureUnion of 1–2 word pairs and 3–5 letter chunks) so it still works well with short phrases and small typos.\n"
            f"3. **Guess your topic:** A LogisticRegression model trained on {corpus_cnt} example questions picks from {intent_cnt} topics. "
            f"If confidence is below {CONFIDENCE_THRESHOLD:.2f}, it asks you to rephrase instead of guessing blindly.\n"
            "4. **Find key details:** Uses regex rules and difflib fuzzy matching to pull out reg numbers, names, batches, colleges, subject codes, semesters, and target CGPA. "
            "A few simple rule checks help when a sentence could mean two things.\n"
            "5. **Fetch and show the answer:** Runs the right query or GPA calculation and replies with plain text, key numbers, tables, or charts.\n\n"
            "**How GPA prediction works**\n"
            "- Takes your past semester GPAs (needs at least 2 semesters).\n"
            "- Combines two simple estimates 50/50: a straight-line trend and a recent weighted average (EMA, alpha = 0.6).\n"
            "- Uses credit weights to predict final CGPA, and can solve what GPA you need to reach a target CGPA.\n\n"
            "**Data, speed, and safety**\n"
            f"- **Data covered:** {st['profiles']} profiles, {st['students']:,} students, {st['unique_exams']} exams ({st['exam_results']:,} results), "
            f"{st['unique_subjects']} subjects ({st['subject_grades']:,} grades), {st['research_clean']:,} clean retake/improvement records "
            f"({st['research_excluded']} bad rows removed), {len(st['colleges'])} colleges ({', '.join(st['colleges'])}), "
            f"and {len(st['pending_grades'])} pending sheet(s).\n"
            "- **Safe database access:** Opens SQLite in read-only mode (mode=ro) with parameterized queries, so it cannot edit data or break from bad input.\n"
            "- **Privacy toggle:** Anonymized Demo Mode is OFF by default. Turning it ON hides real names, masks reg numbers, and blocks name searches.\n"
            "- **Fast UI:** The model trains once and stays cached. Database counts cache for 5 minutes.\n\n"
            "**Simple limits to mention to your examiner**\n"
            f"- It handles {intent_cnt} fixed topics instead of open-ended chat — so it is predictable and never makes up fake grades.\n"
            f"- On 5-fold cross-validation it gets **{acc_pct:.1f}% accuracy** (**{f1_pct:.1f}% macro F1**, {mis_cnt} mistakes out of {corpus_cnt} examples), shown honestly in the Model Evaluation tab.\n"
            "- More training examples later would reduce the need for rule checks.\n\n"
            "Want a list of everything you can ask? Try **\"tell me what things you can do\"**."
        ),
        "metrics": [
            {"label": "Intents", "value": f"{intent_cnt}"},
            {"label": "Training Examples", "value": f"{corpus_cnt}"},
            {"label": "5-Fold CV Accuracy", "value": f"{acc_pct:.1f}%"},
            {"label": "Macro F1", "value": f"{f1_pct:.1f}%"},
        ],
    }


def _handle_overview() -> dict[str, Any]:
    st = get_dataset_stats()
    college_rows = [
        {"College": c, "Full Name": db.resolve_college_full_name(college_code=c)}
        for c in st["colleges"]
    ]
    return {
        "answer_md": (
            f"The academic database covers **{st['profiles']} profiles** across "
            f"**{len(st['colleges'])} colleges** (`{', '.join(st['colleges'])}`), "
            f"**{st['students']:,} students**, **{st['unique_exams']} unique exams** "
            f"({st['exam_results']:,} exam result rows), and **{st['unique_subjects']} unique subjects** "
            f"({st['subject_grades']:,} subject grades), plus **{st['research_clean']:,} clean anonymized `research_records`**."
        ),
        "metrics": [
            {"label": "Profiles", "value": f"{st['profiles']}"},
            {"label": "Students", "value": f"{st['students']:,}"},
            {"label": "Subject Grades", "value": f"{st['subject_grades']:,}"},
            {"label": "Pending Sheets", "value": f"{len(st['pending_grades'])}"},
        ],
        "table": college_rows,
    }


def _find_student_matches(
    entities: dict[str, Any], default_profile: str | None
) -> list[dict[str, Any]]:
    filter_prof = entities.get("profile_name") or default_profile
    q = str(entities["reg_no"]) if "reg_no" in entities else entities.get("name_query", "")
    if not q:
        return []
    hits = [
        h for h in db.search_students_across_profiles(query=q, filter_profile=filter_prof)
        if _is_allowed_profile(h.get("profile_name"))
    ]
    if not hits and filter_prof:
        hits = [
            h for h in db.search_students_across_profiles(query=q, filter_profile=None)
            if _is_allowed_profile(h.get("profile_name"))
        ]
    if len(hits) > 1 and "reg_no" in entities:
        exact = [h for h in hits if str(h.get("reg_no")) == str(entities["reg_no"])]
        if exact:
            hits = exact
    return hits


def _handle_student_lookup(
    entities: dict[str, Any], anonymized: bool, default_profile: str | None
) -> dict[str, Any]:
    if anonymized and "name_query" in entities and "reg_no" not in entities:
        return {
            "answer_md": (
                "**Anonymized Demo Mode is ON**, so student lookups by real name are disabled to protect privacy. "
                "Toggle it OFF in the sidebar for personal testing, or query by registration number + batch (e.g. `908 cse 09`)."
            ),
        }

    hits = _find_student_matches(entities, default_profile)
    if not hits:
        return {
            "answer_md": "I couldn't find a matching student. Try specifying a registration number and batch, e.g. `find student 908 in cse 09`.",
        }

    if len(hits) > 1:
        query_label = entities.get("name_query") or entities.get("reg_no")
        table = [
            {
                "Name": _mask_name(h.get("name"), h.get("reg_no"), anonymized),
                "Reg": _mask_reg(h.get("reg_no"), anonymized),
                "Batch": h.get("profile_name", ""),
                "College": h.get("college", ""),
                "CGPA": round(float(h.get("latest_cgpa") or 0.0), 2),
                "Latest GPA": round(float(h.get("latest_gpa") or 0.0), 2),
                "Exams": int(h.get("exam_count") or 0),
            }
            for h in hits
        ]
        return {
            "answer_md": (
                f"Found **{len(hits)} matching students** for **`{query_label}`**. "
                "Select one below (or ask `find student <reg> <batch>`) to view full semester details."
            ),
            "metrics": [{"label": "Matches Found", "value": f"{len(hits)}"}],
            "table": table,
        }

    top = hits[0]
    prof = top["profile_name"]
    reg = int(top["reg_no"])
    display_name = _mask_name(top.get("name"), reg, anonymized)
    display_reg = _mask_reg(reg, anonymized)

    raw_recs = db.get_student_raw_records_from_db(prof, reg)
    dept = db.get_dept_from_profile(prof)
    deep = db.compute_deep_analysis(raw_recs, prof, "") if raw_recs else None
    breakdown = (
        db.compute_per_semester_breakdown(
            effective_grades=deep.get("effective_grades", {}),
            dept=dept,
            current_semester=deep.get("current_semester", 0),
            official_records=deep.get("official_semester_records", {}),
            profile_name=prof,
        )
        if deep and deep.get("current_semester", 0) >= 1
        else []
    )

    cgpa = deep.get("true_cgpa", top.get("latest_cgpa") or 0.0) if deep else (top.get("latest_cgpa") or 0.0)
    latest_gpa = top.get("latest_gpa") or 0.0
    exams_cnt = top.get("exam_count") or len(raw_recs)
    college_full = db.resolve_college_full_name(top.get("college"), prof)

    table = [
        {"Semester": f"Sem {b['semester']}", "GPA": round(float(b["computed_gpa"]), 2), "Credits": round(float(b["credits"]), 2)}
        for b in breakdown
    ]
    return {
        "answer_md": (
            f"**{display_name}** (`Reg: {display_reg}`)\n\n"
            f"- **Batch / College:** `{prof}` · {college_full}\n"
            f"- **True / Latest CGPA:** `{cgpa:.2f}` · **Latest GPA:** `{latest_gpa:.2f}`\n"
            f"- **Exams Recorded:** `{exams_cnt}`"
        ),
        "metrics": [
            {"label": "CGPA", "value": f"{cgpa:.2f}"},
            {"label": "Latest GPA", "value": f"{latest_gpa:.2f}"},
            {"label": "Exams", "value": f"{exams_cnt}"},
            {"label": "Department", "value": dept},
        ],
        "table": table,
        "chart": (
            {"type": "line", "title": f"Semester GPA Trend — {display_name} ({prof})", "data": table, "x": "Semester", "y": "GPA"}
            if table
            else None
        ),
    }


def _handle_gpa_prediction(
    entities: dict[str, Any], anonymized: bool, default_profile: str | None
) -> dict[str, Any]:
    hits = _find_student_matches(entities, default_profile)
    if not hits:
        return {
            "answer_md": (
                "To forecast graduation CGPA, please give a registration number and batch, e.g. "
                "`predict graduation cgpa for 908 cse 09` or `what gpa do i need to reach 3.50 for 908 cse 09`."
            ),
        }

    if len(hits) > 1:
        query_label = entities.get("name_query") or entities.get("reg_no")
        table = [
            {
                "Name": _mask_name(h.get("name"), h.get("reg_no"), anonymized),
                "Reg": _mask_reg(h.get("reg_no"), anonymized),
                "Batch": h.get("profile_name", ""),
                "College": h.get("college", ""),
                "CGPA": round(float(h.get("latest_cgpa") or 0.0), 2),
                "Latest GPA": round(float(h.get("latest_gpa") or 0.0), 2),
                "Exams": int(h.get("exam_count") or 0),
            }
            for h in hits
        ]
        return {
            "answer_md": (
                f"Found **{len(hits)} matching students** for **`{query_label}`**. "
                "Select one below (or ask `find student <reg> <batch>`) to view full semester details."
            ),
            "metrics": [{"label": "Matches Found", "value": f"{len(hits)}"}],
            "table": table,
        }

    top = hits[0]
    prof = top["profile_name"]
    reg = int(top["reg_no"])
    dept = db.get_dept_from_profile(prof)
    display_name = _mask_name(top.get("name"), reg, anonymized)
    display_reg = _mask_reg(reg, anonymized)

    raw_recs = db.get_student_raw_records_from_db(prof, reg)
    deep = db.compute_deep_analysis(raw_recs, prof, "") if raw_recs else None
    pred = ml_predictor.predict_future_gpas(deep, dept=dept, total_sems=8) if deep else None

    if not pred:
        return {
            "answer_md": f"Not enough completed semesters (<2) for **{display_name}** (`{prof}`) to run trend forecasting.",
        }

    chart_rows = [
        {"Semester": f"Sem {s}", "GPA": round(float(g), 2), "Type": "Actual"}
        for s, g in zip(pred["completed_sems"], pred["completed_gpas"])
    ] + [
        {"Semester": f"Sem {sem_num}", "GPA": round(float(p_gpa), 2), "Type": "Predicted"}
        for sem_num, p_gpa in sorted(pred["predictions"].items())
    ]

    msg = (
        f"### ML Forecast for **{display_name}** (`Reg: {display_reg}`, `{prof}`)\n"
        f"- **Current CGPA:** `{pred['current_cgpa']:.2f}` ({pred['semesters_completed']} semesters completed)\n"
        f"- **Predicted Graduation CGPA:** **`{pred['predicted_grad_cgpa']:.2f}`** "
        f"(trend slope: `{pred['trend_slope']:+.4f}` / sem, confidence: `{pred['prediction_confidence'] * 100:.1f}%`)\n"
        f"- **Method:** 50/50 blend of linear regression trend + EMA (α = 0.6)."
    )

    target = entities.get("target_cgpa")
    if target is not None and pred["predictions"]:
        breakdown = db.compute_per_semester_breakdown(
            effective_grades=deep.get("effective_grades", {}),
            dept=dept,
            current_semester=deep.get("current_semester", 0),
            official_records=deep.get("official_semester_records", {}),
            profile_name=prof,
        )
        done_credits = sum(float(b["credits"]) for b in breakdown)
        done_points = sum(float(b["computed_gpa"]) * float(b["credits"]) for b in breakdown)
        rem_credits = sum((db.get_semester_total_credits(dept, s) or 20.0) for s in pred["predictions"])
        if rem_credits > 0:
            req_gpa = (target * (done_credits + rem_credits) - done_points) / rem_credits
            feasibility = "achievable" if req_gpa <= 4.0 else "exceeds 4.00 max"
            msg += (
                f"\n- **To reach `{target:.2f}` CGPA:** average **`{max(0.0, req_gpa):.2f}` GPA** "
                f"over the remaining `{rem_credits:.1f}` credits ({feasibility})."
            )

    return {
        "answer_md": msg,
        "metrics": [
            {"label": "Current CGPA", "value": f"{pred['current_cgpa']:.2f}"},
            {"label": "Predicted Grad CGPA", "value": f"{pred['predicted_grad_cgpa']:.2f}", "delta": f"{pred['predicted_grad_cgpa'] - pred['current_cgpa']:+.2f}"},
            {"label": "Trend / Sem", "value": f"{pred['trend_slope']:+.3f}"},
            {"label": "Confidence", "value": f"{pred['prediction_confidence'] * 100:.1f}%"},
        ],
        "table": chart_rows,
        "chart": {
            "type": "line_series",
            "title": f"Actual vs Predicted Semester GPA — {display_name}",
            "data": chart_rows,
            "x": "Semester",
            "y": "GPA",
            "color": "Type",
        },
    }


def _handle_hardest_subjects(entities: dict[str, Any], default_profile: str | None) -> dict[str, Any]:
    top_n = entities.get("top_n", 8)
    where = ["sg.subject_code IS NOT NULL", "LOWER(sg.profile_name) NOT GLOB '* 0[56]'"]
    params: list[Any] = []
    scope_label = "All Colleges & Departments"

    if entities.get("profile_name"):
        where.append("sg.profile_name = ?")
        params.append(entities["profile_name"])
        scope_label = f"Profile `{entities['profile_name']}`"
    elif entities.get("dept"):
        where.append("LOWER(sg.profile_name) LIKE ?")
        params.append(f"%{entities['dept'].lower()}%")
        scope_label = f"{entities['dept']} Department"
    elif default_profile:
        where.append("sg.profile_name = ?")
        params.append(default_profile)
        scope_label = f"Profile `{default_profile}`"

    if entities.get("college") and not entities.get("profile_name"):
        where.append("sg.profile_name IN (SELECT name FROM profiles WHERE college = ?)")
        params.append(entities["college"])
        scope_label += f" ({entities['college']})"

    sql = f"""
        SELECT sg.subject_code,
               COALESCE(MAX(NULLIF(TRIM(sg.subject_name), '')), sg.subject_code) AS subj_name,
               COUNT(*) AS attempts,
               AVG(sg.grade_point) AS avg_gp,
               SUM(CASE WHEN sg.grade_point = 0.0 THEN 1 ELSE 0 END) AS fails
        FROM subject_grades sg
        WHERE {' AND '.join(where)}
        GROUP BY sg.subject_code
        HAVING COUNT(*) >= 10
        ORDER BY (CAST(fails AS REAL) / COUNT(*)) DESC, avg_gp ASC
        LIMIT ?
    """
    params.append(top_n)
    conn = _ro_connect()
    try:
        rows = conn.execute(sql, tuple(params)).fetchall()
    finally:
        conn.close()

    if not rows:
        return {"answer_md": f"No subjects with at least 10 recorded attempts found for {scope_label}."}

    table = [
        {
            "Code": r[0],
            "Subject": (r[1][:42] + "…") if len(str(r[1])) > 43 else r[1],
            "Attempts": int(r[2]),
            "Avg GP": round(float(r[3] or 0.0), 2),
            "Fail %": round(100.0 * int(r[4]) / int(r[2]), 1),
        }
        for r in rows
    ]
    hardest = table[0]
    return {
        "answer_md": (
            f"Hardest subjects for **{scope_label}** (minimum 10 attempts, ranked by fail rate then lowest average GP):\n\n"
            f"Top bottleneck: **`{hardest['Code']}`** ({hardest['Subject']}) with **`{hardest['Fail %']}%` fail rate** "
            f"and **`{hardest['Avg GP']:.2f}`** average GP across `{hardest['Attempts']}` attempts."
        ),
        "metrics": [
            {"label": "Hardest Subject", "value": hardest["Code"]},
            {"label": "Highest Fail %", "value": f"{hardest['Fail %']}%"},
            {"label": "Avg GP", "value": f"{hardest['Avg GP']:.2f}"},
            {"label": "Attempts", "value": f"{hardest['Attempts']}"},
        ],
        "table": table,
        "chart": {"type": "bar", "title": f"Fail Rate (%) — {scope_label}", "data": table, "x": "Code", "y": "Fail %"},
    }


def _handle_retake_stats(entities: dict[str, Any]) -> dict[str, Any]:
    dept = entities.get("dept")
    params: list[Any] = [MIN_RESEARCH_SESSION]
    dept_filter = ""
    if dept:
        dept_filter = "AND department = ?"
        params.append(dept)

    conn = _ro_connect()
    try:
        rows = conn.execute(
            f"""
            SELECT department,
                   COUNT(*) AS total,
                   SUM(CASE WHEN retake_flag = 1 THEN 1 ELSE 0 END) AS retakes,
                   SUM(CASE WHEN improvement_flag = 1 THEN 1 ELSE 0 END) AS improvements
            FROM research_records
            WHERE department IN ('CSE', 'EEE', 'Civil')
              AND CAST(session AS INTEGER) >= ?
              {dept_filter}
            GROUP BY department
            ORDER BY (CAST(retakes AS REAL) / COUNT(*)) DESC
            """,
            tuple(params),
        ).fetchall()
    finally:
        conn.close()

    table = [
        {
            "Department": str(r[0]),
            "Records": int(r[1]),
            "Retakes": int(r[2]),
            "Retake %": round(100.0 * int(r[2]) / int(r[1]), 2),
            "Improvements": int(r[3]),
            "Improve %": round(100.0 * int(r[3]) / int(r[1]), 2),
        }
        for r in rows
    ]
    if not table:
        return {"answer_md": "No retake records matched your filter."}

    chart_rows = [
        item
        for row in table
        for item in (
            {"Department": row["Department"], "Rate %": row["Retake %"], "Category": "Retake %"},
            {"Department": row["Department"], "Rate %": row["Improve %"], "Category": "Improvement %"},
        )
    ]
    lead = table[0]
    return {
        "answer_md": (
            f"Retake & improvement statistics from anonymized **`research_records`** (sessions {MIN_RESEARCH_SESSION}+):\n\n"
            f"Highest retake rate is **{lead['Department']}** at **`{lead['Retake %']}%`** "
            f"(`{lead['Retakes']:,}` retakes / `{lead['Improvements']:,}` improvements across `{lead['Records']:,}` records)."
        ),
        "metrics": [
            {"label": "Highest Retake Dept", "value": lead["Department"]},
            {"label": "Peak Retake %", "value": f"{lead['Retake %']}%"},
            {"label": "Total Retakes", "value": f"{sum(r['Retakes'] for r in table):,}"},
            {"label": "Total Improvements", "value": f"{sum(r['Improvements'] for r in table):,}"},
        ],
        "table": table,
        "chart": {
            "type": "grouped_bar",
            "title": "Retake vs Improvement Rate (%) by Department",
            "data": chart_rows,
            "x": "Department",
            "y": "Rate %",
            "color": "Category",
        },
    }


def _handle_batch_campus_compare(
    entities: dict[str, Any], default_profile: str | None, profiles_dict: dict[str, Any]
) -> dict[str, Any]:
    requested = list(entities.get("profiles", []))

    colleges = entities.get("colleges", [])
    if colleges and len(requested) < len(colleges):
        dept = (entities.get("dept") or "CSE").lower()
        explicit_batch = next(
            (m.group(1) for p in requested if (m := re.search(r"(\d{2})$", p.strip()))),
            None,
        )
        by_college: dict[str, dict[str, str]] = {}
        for col in colleges:
            cmap: dict[str, str] = {}
            for p, info in profiles_dict.items():
                if info.get("college") == col and dept in p.lower():
                    m_num = re.search(r"(\d{2})$", p.strip())
                    if m_num:
                        cmap[m_num.group(1)] = p
            if cmap:
                by_college[col] = cmap
        if explicit_batch and all(explicit_batch in m for m in by_college.values()) and by_college:
            requested = [by_college[c][explicit_batch] for c in by_college]
        else:
            # Pick the most recent batch shared by all requested colleges that has results
            common_batches = sorted(
                set.intersection(*(set(m.keys()) for m in by_college.values())) if by_college else set(),
                reverse=True,
            )
            chosen_batch = next(
                (b for b in common_batches if any(db.get_effective_cgpa_per_student(by_college[c][b]) for c in by_college)),
                common_batches[0] if common_batches else None,
            )
            if chosen_batch:
                requested = [by_college[c][chosen_batch] for c in by_college]
            elif by_college:
                requested = [sorted(m.values(), reverse=True)[0] for m in by_college.values()]
        if len(requested) < 2 and entities.get("dept"):
            requested = [p for p in profiles_dict if dept in p.lower()][:5]

    if not requested:
        requested = [p for p in ("cse 09", "mec cse 09", "niter cse 09", "sec cse 09", "simt cse 09") if p in profiles_dict]
        if default_profile and default_profile not in requested:
            requested.insert(0, default_profile)

    sem_pattern = entities.get("semester_pattern") or "3rd year 2nd Semester"
    comp = db.get_cross_batch_comparison(requested, sem_pattern)
    if not comp:
        table = []
        for p in requested:
            eff = db.get_effective_cgpa_per_student(p)
            cgpas = [
                float(s.get("effective_cgpa") or s.get("raw_cgpa") or 0.0)
                for s in (eff or [])
                if float(s.get("effective_cgpa") or s.get("raw_cgpa") or 0.0) > 0
            ]
            if not cgpas:
                continue
            table.append({
                "Profile": p,
                "College": profiles_dict.get(p, {}).get("college", "FEC"),
                "Students": len(cgpas),
                "Avg CGPA": round(float(np.mean(cgpas)), 2),
                "Top CGPA": round(float(np.max(cgpas)), 2),
            })
        if not table:
            return {"answer_md": "No comparable exam results were found for the requested profiles/semester."}
        table.sort(key=lambda r: r["Avg CGPA"], reverse=True)
        leader = table[0]
        return {
            "answer_md": (
                f"No exact match for `{sem_pattern}`, so here is the **overall effective CGPA comparison** "
                f"across `{', '.join(r['Profile'] for r in table)}`.\n\n"
                f"Leader: **`{leader['Profile']}`** (`{leader['College']}`) with **`{leader['Avg CGPA']:.2f}`** average CGPA."
            ),
            "metrics": [
                {"label": "Profiles Compared", "value": f"{len(table)}"},
                {"label": "Leading Profile", "value": leader["Profile"]},
                {"label": "Best Avg CGPA", "value": f"{leader['Avg CGPA']:.2f}"},
            ],
            "table": table,
            "chart": {"type": "bar", "title": "Average Effective CGPA Comparison", "data": table, "x": "Profile", "y": "Avg CGPA"},
        }

    table = [
        {
            "Profile": prof,
            "College": profiles_dict.get(prof, {}).get("college", "FEC"),
            "Students": int(stats.get("students", stats.get("count", stats.get("total_students", 0))) or 0),
            "Avg GPA": round(float(stats.get("mean_gpa", stats.get("avg_gpa", 0.0)) or 0.0), 2),
            "Pass %": round(float(stats.get("pass_rate", 0.0) or 0.0), 1),
        }
        for prof, stats in comp.items()
    ]
    table.sort(key=lambda r: r["Avg GPA"], reverse=True)
    leader = table[0]
    return {
        "answer_md": (
            f"Comparison for **{sem_pattern}** across `{', '.join(r['Profile'] for r in table)}`:\n\n"
            f"Leader: **`{leader['Profile']}`** (`{leader['College']}`) with **`{leader['Avg GPA']:.2f}`** average GPA "
            f"and **`{leader['Pass %']:.1f}%`** pass rate."
        ),
        "metrics": [
            {"label": "Profiles Compared", "value": f"{len(table)}"},
            {"label": "Leading Profile", "value": leader["Profile"]},
            {"label": "Best Avg GPA", "value": f"{leader['Avg GPA']:.2f}"},
            {"label": "Best Pass %", "value": f"{leader['Pass %']:.1f}%"},
        ],
        "table": table,
        "chart": {"type": "bar", "title": f"Average GPA — {sem_pattern}", "data": table, "x": "Profile", "y": "Avg GPA"},
    }


def _handle_credit_curriculum(entities: dict[str, Any], default_profile: str | None) -> dict[str, Any]:
    dept = entities.get("dept")
    code = entities.get("subject_code")
    sem_num = entities.get("semester_num")
    sem_pat = entities.get("semester_pattern")

    if code:
        if not dept:
            if code.startswith("CE-"):
                dept = "Civil"
            elif code.startswith("EEE-"):
                dept = "EEE"
            else:
                dept = db.get_dept_from_profile(default_profile) if default_profile else "CSE"
        credits = db.get_subject_credits(code, f"{dept.lower()} 09", exam_name=sem_pat)
        if credits is None:
            return {"answer_md": f"No credit mapping found for **`{code}`** in `{dept}` (`credit_mapping.json`)."}
        sem_note = f" ({sem_pat})" if sem_pat else ""
        override_note = (
            "\n\n*Note: `CE-700` uses a semester-aware hard override (`1.5` in 1st Semester, `3.0` in 2nd Semester).*"
            if code == "CE-700"
            else ""
        )
        return {
            "answer_md": f"**`{code}`** (`{dept}`){sem_note} is worth **`{credits:.2f}` credit hours**.{override_note}",
            "metrics": [
                {"label": "Subject Code", "value": code},
                {"label": "Credits", "value": f"{credits:.2f}"},
                {"label": "Department", "value": dept},
            ],
        }

    dept = dept or (db.get_dept_from_profile(default_profile) if default_profile else "CSE")
    if sem_num:
        courses = db.get_semester_courses(dept, sem_num)
        total_cr = db.get_semester_total_credits(dept, sem_num)
        table = [
            {
                "Code": c.get("code", ""),
                "Course Name": re.sub(r"\s+", " ", str(c.get("name") or "")).strip() or "—",
                "Credits": float(c.get("credit", 0.0) or 0.0),
                "Type": "Elective" if c.get("is_elective") else "Core",
            }
            for c in courses
        ]
        return {
            "answer_md": f"**{dept} Semester {sem_num}** requires **`{total_cr:.2f}` total credits** across `{len(table)}` mapped courses.",
            "metrics": [
                {"label": "Department", "value": dept},
                {"label": "Semester", "value": f"{sem_num}"},
                {"label": "Total Credits", "value": f"{total_cr:.2f}"},
                {"label": "Courses", "value": f"{len(table)}"},
            ],
            "table": table,
        }

    return {
        "answer_md": "Ask about a specific course code (e.g. `how many credits is CE-700 2nd semester?`) or semester (e.g. `list CSE semester 5 courses`).",
    }


def _handle_pending_new_exams() -> dict[str, Any]:
    st = get_dataset_stats()
    pending_rows = [
        {
            "Exam ID": str(eid),
            "Profile": str(info.get("profile_name", "")),
            "Exam Name": str(info.get("exam_name", "")),
            "Tracked Since": str(info.get("added_at", ""))[:10],
        }
        for eid, info in st["pending_grades"].items()
        if isinstance(info, dict)
    ]
    return {
        "answer_md": (
            f"### Pending Grade Sheets\n"
            f"- **Pending exams tracked:** **`{len(pending_rows)}`**\n"
            f"- **Total exams in database:** `{st['unique_exams']}`"
        ),
        "metrics": [
            {"label": "Pending Sheets", "value": f"{len(pending_rows)}"},
            {"label": "Exams in DB", "value": f"{st['unique_exams']}"},
        ],
        "table": pending_rows,
    }


def _handle_top_performers(
    entities: dict[str, Any], anonymized: bool, default_profile: str | None
) -> dict[str, Any]:
    top_n = entities.get("top_n", 5)

    if entities.get("exam_id"):
        rows, title = db.get_all_campus_exam_ranking(exam_id=entities["exam_id"])
        ranked = sorted(
            (r for r in rows if float(r.get("GPA") or 0.0) > 0 and _is_allowed_profile(r.get("profile_name"))),
            key=lambda r: float(r.get("GPA") or 0.0),
            reverse=True,
        )
        table = [
            {
                "Rank": i + 1,
                "Student": _mask_name(r.get("Name"), r.get("Registration No"), anonymized),
                "Reg": _mask_reg(r.get("Registration No"), anonymized),
                "Profile": r.get("profile_name", ""),
                "GPA": round(float(r.get("GPA") or 0.0), 2),
            }
            for i, r in enumerate(ranked[:top_n])
        ]
        if not table:
            return {"answer_md": f"No graded student records found for exam `{entities['exam_id']}`."}
        exam_title = title or f"Exam {entities['exam_id']}"
        return {
            "answer_md": f"Top **{len(table)}** performers for **{exam_title}** across all campuses:",
            "table": table,
            "chart": {"type": "bar", "title": f"Top {len(table)} — Exam {entities['exam_id']}", "data": table, "x": "Student", "y": "GPA"},
        }

    prof = entities.get("profile_name") or default_profile or "cse 09"
    eff = sorted(
        (s for s in db.get_effective_cgpa_per_student(prof) if float(s.get("effective_cgpa") or s.get("raw_cgpa") or 0.0) > 0),
        key=lambda s: float(s.get("effective_cgpa") or s.get("raw_cgpa") or 0.0),
        reverse=True,
    )
    table = [
        {
            "Rank": i + 1,
            "Student": _mask_name(s.get("name"), s.get("reg_no"), anonymized),
            "Reg": _mask_reg(s.get("reg_no"), anonymized),
            "CGPA": round(float(s.get("effective_cgpa") or s.get("raw_cgpa") or 0.0), 2),
        }
        for i, s in enumerate(eff[:top_n])
    ]
    if not table:
        return {"answer_md": f"No effective CGPA rankings available for `{prof}`."}
    return {
        "answer_md": f"Top **{len(table)}** performers in **`{prof}`** by effective CGPA (retake-aware):",
        "metrics": [
            {"label": "Profile", "value": prof},
            {"label": "#1 CGPA", "value": f"{table[0]['CGPA']:.2f}"},
            {"label": "Cutoff CGPA", "value": f"{table[-1]['CGPA']:.2f}"},
        ],
        "table": table,
        "chart": {"type": "bar", "title": f"Top {len(table)} Effective CGPA — {prof}", "data": table, "x": "Student", "y": "CGPA"},
    }


def answer_query(
    query: str,
    model_bundle: dict[str, Any],
    *,
    anonymized: bool = False,
    default_profile: str | None = None,
    profiles: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Classify intent, extract entities, route to read-only tools, and return structured reply."""
    cleaned = str(query or "").strip()
    if not cleaned or not re.search(r"[a-zA-Z0-9]", cleaned):
        return _base_response("greeting_help", 1.0, **_handle_greeting())

    model: Pipeline = model_bundle["model"]
    probs = model.predict_proba([cleaned])[0]
    ranked = sorted(zip(model.classes_, probs), key=lambda kv: kv[1], reverse=True)
    raw_intent, raw_conf = str(ranked[0][0]), float(ranked[0][1])

    allowed_profiles = profiles if profiles is not None else get_allowed_profiles()
    if re.search(r"\b(?:cse|eee|civil)\s*0?[56]\b", cleaned, re.IGNORECASE):
        return _base_response(
            intent="out_of_scope_batch",
            confidence=1.0,
            answer_md="Legacy batches **05** and **06** are excluded from this advisor. Please query batch **07 or newer**.",
        )
    entities = extract_entities(cleaned, profiles=allowed_profiles)
    intent, conf = _disambiguate_intent(raw_intent, raw_conf, cleaned, entities)

    if conf < CONFIDENCE_THRESHOLD:
        top_labels = [INTENT_LABELS.get(k, k) for k, _ in ranked[:3]]
        return _base_response(
            intent="fallback",
            confidence=raw_conf,
            answer_md=(
                "I'm not fully confident I understood that question (it may be outside my academic results scope). "
                f"Closest topics I can help with: **{', '.join(top_labels)}**."
            ),
        )

    if intent == "greeting_help":
        payload = _handle_greeting(cleaned)
    elif intent == "how_it_works":
        payload = _handle_how_it_works(model_bundle)
    elif intent == "dataset_overview":
        payload = _handle_overview()
    elif intent == "student_lookup":
        payload = _handle_student_lookup(entities, anonymized, default_profile)
    elif intent == "gpa_prediction":
        payload = _handle_gpa_prediction(entities, anonymized, default_profile)
    elif intent == "hardest_subjects":
        payload = _handle_hardest_subjects(entities, default_profile)
    elif intent == "retake_stats":
        payload = _handle_retake_stats(entities)
    elif intent == "batch_campus_compare":
        payload = _handle_batch_campus_compare(entities, default_profile, allowed_profiles)
    elif intent == "credit_curriculum":
        payload = _handle_credit_curriculum(entities, default_profile)
    elif intent == "pending_new_exams":
        payload = _handle_pending_new_exams()
    elif intent == "top_performers":
        payload = _handle_top_performers(entities, anonymized, default_profile)
    else:
        payload = _handle_greeting()

    return _base_response(intent, conf, **payload)
