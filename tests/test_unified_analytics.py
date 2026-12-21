import os
import sys
import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import database as db


def test_resolve_dept_multi_state():
    # Default toggle All ON
    assert db.resolve_dept_multi_state(["CSE", "All"], prev_all=False, prev_dept="CSE") == (True, "CSE")
    # Toggle All OFF
    assert db.resolve_dept_multi_state(["CSE"], prev_all=True, prev_dept="CSE") == (False, "CSE")
    # Switch dept while All OFF
    assert db.resolve_dept_multi_state(["CSE", "EEE"], prev_all=False, prev_dept="CSE") == (False, "EEE")
    assert db.resolve_dept_multi_state(["EEE", "Civil"], prev_all=False, prev_dept="EEE") == (False, "Civil")
    # While All ON, EEE/Civil are clamped to CSE (blacked out in UI)
    assert db.resolve_dept_multi_state(["All", "CSE", "EEE"], prev_all=True, prev_dept="CSE") == (True, "CSE")
    assert db.resolve_dept_multi_state(["All", "EEE"], prev_all=False, prev_dept="EEE") == (True, "CSE")
    # Cannot deselect last dept
    assert db.resolve_dept_multi_state([], prev_all=False, prev_dept="CSE") == (False, "CSE")
    assert db.resolve_dept_multi_state(["All"], prev_all=True, prev_dept="CSE") == (True, "CSE")
    # Non-FEC campus forces CSE while still allowing All toggle
    assert db.resolve_dept_multi_state(["All", "CSE"], prev_all=False, prev_dept="CSE", selected_campus="MEC") == (True, "CSE")
    assert db.resolve_dept_multi_state(["EEE"], prev_all=False, prev_dept="CSE", selected_campus="MEC") == (False, "CSE")


def test_group_profiles_by_batch():
    profiles = {
        "cse 09": {"college": "FEC"},
        "mec cse 09": {"college": "MEC"},
        "niter cse 09": {"college": "NITER"},
        "sec cse 09": {"college": "SEC"},
        "simt cse 09": {"college": "SIMT"},
        "cse 07": {"college": "FEC"},
        "mec cse 07": {"college": "MEC"},
        "niter cse 07": {"college": "NITER"},
        "sec cse 07": {"college": "SEC"},
        "cse 12": {"college": "FEC", "is_provisional": True},
        "eee 09": {"college": "FEC"},
    }
    groups = db.group_profiles_by_batch(profiles, dept="CSE")
    assert sorted(groups.keys()) == [7, 9, 12]
    assert len(groups[9]) == 5
    assert len(groups[7]) == 4
    assert groups[12] == ["cse 12"]


def test_merge_unified_exams_and_partial_campus():
    exams_by_profile = {
        "cse 09": [{"exam_id": "1889", "exam_name": "3rd year 2nd Sem", "scanned_at": 100, "student_count": 35}],
        "mec cse 09": [{"exam_id": "1889", "exam_name": "3rd year 2nd Sem", "scanned_at": 120, "student_count": 38}],
        "simt cse 09": [{"exam_id": "1699", "exam_name": "3rd year 1st Sem", "scanned_at": 90, "student_count": 7}],
    }
    merged = db.merge_unified_exams(exams_by_profile)
    assert [e["exam_id"] for e in merged] == ["1889", "1699"]
    assert merged[0]["student_count"] == 73
    assert merged[0]["scanned_at"] == 120


def test_student_key_collision_proof():
    k1 = db.make_unified_student_key("FEC", "22", 123)
    k2 = db.make_unified_student_key("MEC", "22", 123)
    assert k1 != k2
    assert k1 == "FEC:22:123"


def test_filter_unified_cohort_subjects_preserves_small_campus():
    # Combined cohort of 10 students: 7 FEC + 3 SIMT
    # All 10 take CSE-3201 (kept); 1 retake student takes CSE-1101 (dropped)
    rows = [{"student_key": f"FEC:22:{i}", "subject_code": "CSE-3201", "gp": 3.5} for i in range(7)]
    rows += [{"student_key": f"SIMT:22:{i}", "subject_code": "CSE-3201", "gp": 3.25} for i in range(3)]
    rows += [{"student_key": "FEC:22:0", "subject_code": "CSE-1101", "gp": 2.5}]
    filtered = db.filter_unified_cohort_subjects(rows)
    codes = {r["subject_code"] for r in filtered}
    assert codes == {"CSE-3201"}
    assert len(filtered) == 10


def test_archetypes_and_insights_with_custom_id_col():
    df_main = pd.DataFrame([
        {"student_key": "FEC:22:1", "reg_no": 1, "name": "A", "sess_id": "22", "gpa": 3.8, "cgpa": 3.7, "momentum": 0.1, "has_prior": True},
        {"student_key": "MEC:22:1", "reg_no": 1, "name": "B", "sess_id": "22", "gpa": 2.1, "cgpa": 1.9, "momentum": 0.2, "has_prior": True},
        {"student_key": "NITER:22:2", "reg_no": 2, "name": "C", "sess_id": "22", "gpa": 3.1, "cgpa": 3.0, "momentum": 0.1, "has_prior": True},
        {"student_key": "SEC:22:3", "reg_no": 3, "name": "D", "sess_id": "22", "gpa": 3.5, "cgpa": 3.4, "momentum": 0.1, "has_prior": True},
    ])
    df_pivot = pd.DataFrame(
        {"CSE-3201": [3.75, 2.0, 3.0, 3.5], "CSE-3203": [4.0, 2.25, 3.25, 3.5]},
        index=["FEC:22:1", "MEC:22:1", "NITER:22:2", "SEC:22:3"],
    )
    df_pivot.index.name = "student_key"
    df_sub = pd.DataFrame([
        {"student_key": "FEC:22:1", "subject_code": "CSE-3201", "subject_name": "Algo", "gp": 3.75},
        {"student_key": "MEC:22:1", "subject_code": "CSE-3201", "subject_name": "Algo", "gp": 2.0},
    ])
    arch = db.get_performance_archetypes(df_pivot, df_main, promo_target=2.0, is_even_sem=False, is_first_sem=False, promo_yr=3, id_col="student_key")
    assert arch is not None and len(arch) == 4
    assert set(arch.index) == {"FEC:22:1", "MEC:22:1", "NITER:22:2", "SEC:22:3"}
    ins = db.get_strategic_insights(df_main, df_sub, df_pivot, arch, is_first_sem=False, id_col="student_key")
    assert len(ins["critical_students"]) + len(ins["risk_students"]) + len(ins["failed_students"]) + len(ins["readd_students"]) == 1
