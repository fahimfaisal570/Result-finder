"""
tests/test_chatbot.py — Runnable self-check & pytest suite for chatbot_engine.py.
Run with either:
  python tests/test_chatbot.py
  pytest tests/test_chatbot.py -q
"""
from __future__ import annotations

from contextlib import contextmanager
import os
import sys

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
REAL_DB_PATH = os.path.join(ROOT_DIR, "result_finder.db")
sys.path.insert(0, ROOT_DIR)

import chatbot_engine as engine
import database as db


@contextmanager
def _real_db():
    """Guard against sibling test modules that monkeypatch db.DB_PATH at import time."""
    prev = db.DB_PATH
    db.DB_PATH = REAL_DB_PATH
    try:
        yield
    finally:
        db.DB_PATH = prev


def _bundle():
    return engine.train_and_evaluate()


def test_classifier_cv_quality():
    b = _bundle()
    assert b["accuracy"] >= 0.80, f"CV accuracy too low: {b['accuracy']:.3f}"
    assert b["macro_f1"] >= 0.78, f"CV macro F1 too low: {b['macro_f1']:.3f}"
    assert len(b["labels"]) == 11
    assert len(b["confusion_matrix"]) == 11


def test_entity_extraction_edge_cases():
    with _real_db():
        e1 = engine.extract_entities("how many credits is ce-700 2nd semester?")
        assert e1["subject_code"] == "CE-700"
        assert e1["semester_num"] == 2
        assert "dept" not in e1  # CE-700 must not falsely force Civil

        e2 = engine.extract_entities("compare mec cse 09 vs cse 09 in 3rd year 2nd semester 2024")
        assert "mec cse 09" in e2["profiles"] and "cse 09" in e2["profiles"]
        assert "reg_no" not in e2  # 2024 is a calendar year, not a reg_no
        assert e2["semester_num"] == 6

        e3 = engine.extract_entities("predict graduation cgpa for 908 cse 09 to reach 3.75")
        assert e3["reg_no"] == 908
        assert e3["profile_name"] == "cse 09"
        assert e3["target_cgpa"] == 3.75

        e4 = engine.extract_entities("top 10 who topped exam 1889")
        assert e4["top_n"] == 10
        assert e4["exam_id"] == "1889"
        assert "reg_no" not in e4


def test_all_intents_and_fallback():
    b = _bundle()
    cases = [
        ("hello there", "greeting_help"),
        ("dataset overview", "dataset_overview"),
        ("find student 908 in cse 09", "student_lookup"),
        ("predict graduation cgpa for 908 cse 09", "gpa_prediction"),
        ("hardest cse subjects", "hardest_subjects"),
        ("retake rates by department", "retake_stats"),
        ("compare fec vs mec cse 09", "batch_campus_compare"),
        ("how many credits is ce-700 2nd semester", "credit_curriculum"),
        ("any pending exams", "pending_new_exams"),
        ("top 5 in cse 09", "top_performers"),
        ("tell me how you work", "how_it_works"),
    ]
    with _real_db():
        for prompt, expected_intent in cases:
            resp = engine.answer_query(prompt, b, anonymized=True)
            assert resp["intent"] == expected_intent, f"{prompt!r} -> {resp['intent']} != {expected_intent}"
            assert resp["answer_md"], f"Empty answer for {prompt!r}"

        fb = engine.answer_query("zxqwv banana telescope orbit", b, anonymized=True)
        assert fb["intent"] == "fallback", f"Expected fallback, got {fb['intent']} ({fb['confidence']})"


def test_anonymized_demo_mode_masks_names():
    b = _bundle()
    with _real_db():
        # Student 908 in cse 09 has real name "K M Asif Shariar Tashin"
        masked = engine.answer_query("find student 908 in cse 09", b, anonymized=True)
        assert "Asif" not in masked["answer_md"]
        assert "Student #" in masked["answer_md"]

        # Name-based lookup must be blocked when anonymized
        blocked = engine.answer_query("search for student israt jahan", b, anonymized=True)
        assert "Anonymized Demo Mode is ON" in blocked["answer_md"]

        # Top performers table must not leak real names when anonymized
        top = engine.answer_query("top 5 in cse 09", b, anonymized=True)
        assert top["table"]
        assert all(str(r["Student"]).startswith("Student #") for r in top["table"])

        # Default demo mode is OFF and common name search returns all matches for manual selection
        fahim = engine.answer_query("find fahim", b)
        assert fahim["intent"] == "student_lookup" and len(fahim["table"]) > 1
        assert {"Name", "Reg", "Batch"}.issubset(fahim["table"][0].keys())


def test_data_integrity_and_scope():
    b = _bundle()
    with _real_db():
        stats = engine.get_dataset_stats()
        assert stats["research_excluded"] >= 3
        assert stats["profiles"] == 42  # 48 total minus 6 legacy batch 05/06 profiles
        assert "1964" in stats["pending_grades"]
        assert "1960" not in stats["pending_grades"]  # civil 05 excluded

        allowed = engine.get_allowed_profiles()
        for bad in ("civil 05", "civil 06", "cse 05", "cse 06", "eee 05", "eee 06"):
            assert bad not in allowed
        for p12 in ("mec cse 12", "niter cse 12", "sec cse 12"):
            assert p12 in allowed

        retakes = engine.answer_query("retake rates by department", b, anonymized=True)
        depts = {r["Department"] for r in retakes["table"]}
        assert depts == {"CSE", "EEE", "Civil"}
        assert sum(r["Records"] for r in retakes["table"]) == stats["research_clean"]

        # Ensure zero branch/repo leaks in user-facing responses
        for prompt in (
            "hello there",
            "tell me what things you can do",
            "tell me how you work",
            "dataset overview",
            "any pending exams",
            "retake rates by department",
        ):
            resp = engine.answer_query(prompt, b, anonymized=True)
            blob = resp["answer_md"].lower()
            for forbidden in (
                "v2",
                "ingested",
                "known_exams",
                "result_finder",
                "main branch",
                "main snapshot",
                "ai lab",
                "academic advisor",
                "under the hood",
                "200 published",
            ):
                assert forbidden not in blob, f"Leaked {forbidden!r} in {prompt!r}: {blob}"

        # Regression checks for exam_id ranking keys, college intersection, and explicit 05/06 blocking
        top_ex = engine.answer_query("who topped exam 1889", b, anonymized=True)
        assert len(top_ex["table"]) == 5 and all(str(r["Student"]).startswith("Student #") for r in top_ex["table"])

        cmp_col = engine.answer_query("compare fec vs mec", b, anonymized=True)
        assert len(cmp_col["table"]) == 2

        # Regression check: college + shared batch suffix resolves both colleges and uses real DB keys (students, mean_gpa)
        for q_cmp in ("compare mec and fec cse 09", "compare fec vs mec cse 09"):
            cmp_09 = engine.answer_query(q_cmp, b, anonymized=True)
            assert {r["Profile"] for r in cmp_09["table"]} == {"mec cse 09", "cse 09"}, q_cmp
            assert all(r["Students"] > 0 and r["Avg GPA"] > 0 for r in cmp_09["table"]), cmp_09["table"]

        b05 = engine.answer_query("find student 579 civil 05", b, anonymized=True)
        assert b05["intent"] == "out_of_scope_batch" and "excluded" in b05["answer_md"].lower()

        # Regression check: semester credits table uses real keys (credit, name, is_elective)
        sem_tbl = engine.answer_query("list cse semester 5 courses", b, anonymized=True)["table"]
        assert sem_tbl and all(r["Credits"] > 0 for r in sem_tbl)
        assert all("Course Name" in r and r["Type"] in ("Core", "Elective") for r in sem_tbl)

        # CE-700 semester-aware override
        c2 = engine.answer_query("how many credits is ce-700 2nd semester", b, anonymized=True)
        assert "3.00" in c2["answer_md"]
        c1 = engine.answer_query("how many credits is ce-700 1st semester", b, anonymized=True)
        assert "1.50" in c1["answer_md"]


def test_capabilities_and_how_it_works():
    b = _bundle()
    with _real_db():
        hi = engine.answer_query("hi", b)
        assert hi["intent"] == "greeting_help"
        assert not hi["table"], "Short greeting should not include full capabilities table"

        for prompt in (
            "tell me what things you can do",
            "what does this app do",
            "list all your features",
            "find out what you can do",
        ):
            resp = engine.answer_query(prompt, b)
            assert resp["intent"] == "greeting_help", f"{prompt!r} -> {resp['intent']}"
            assert len(resp["table"]) >= 10, f"Expected full capabilities table for {prompt!r}"

        for prompt in (
            "tell me how you work",
            "explain how this project works",
            "describe your architecture for my examiner",
            "what algorithm do you use",
            "search your architecture",
            "tell me about my project",
        ):
            resp = engine.answer_query(prompt, b)
            assert resp["intent"] == "how_it_works", f"{prompt!r} -> {resp['intent']}"
            assert len(resp["metrics"]) == 4, f"Expected 4 live KPI metrics for {prompt!r}"
            md = resp["answer_md"]
            for tok in ("FeatureUnion", "LogisticRegression", "difflib", "mode=ro", "EMA", "0.30"):
                assert tok in md, f"Missing {tok!r} in how_it_works for {prompt!r}"

        # Non-regression boundary checks
        assert engine.answer_query("tell me about the data sources", b)["intent"] == "dataset_overview"
        assert engine.answer_query("predict graduation cgpa for 908 cse 09", b)["intent"] == "gpa_prediction"
        assert engine.answer_query("find fahim", b)["intent"] == "student_lookup"

        # Natural name + batch + filler phrasing must match exact student lookup
        for q_fahim in (
            "find fahim cse 09",
            "find fahim cse 09, his results",
            "find fahim cse09",
            "fahim cse 09 results",
        ):
            r_f = engine.answer_query(q_fahim, b)
            assert r_f["intent"] == "student_lookup", f"{q_fahim!r} -> {r_f['intent']}"
            assert "Fahim Faisal" in r_f["answer_md"] and "959" in r_f["answer_md"], q_fahim


if __name__ == "__main__":
    test_classifier_cv_quality()
    test_entity_extraction_edge_cases()
    test_all_intents_and_fallback()
    test_anonymized_demo_mode_masks_names()
    test_data_integrity_and_scope()
    test_capabilities_and_how_it_works()
    print("ALL CHATBOT SELF-CHECKS PASSED.")
