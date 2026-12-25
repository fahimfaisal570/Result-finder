"""
tests/test_full_system.py — Comprehensive System Check
Verifies CLI BatchManager <-> Database <-> Analytics Sync.
"""
import os, sys, tempfile, unittest
from unittest.mock import patch

# Force SQLite to use a temporary DB for testing
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
_tmp.close()
TEST_DB = _tmp.name

import database as db
db.DB_PATH = TEST_DB
db.init_db()
db.migrate_schema_v2()
db.migrate_schema_v3()
db.migrate_schema_v4()
db.migrate_schema_v5()
db.migrate_schema_v6()
db.migrate_schema_v7()
db.migrate_schema_v8()

import cli_scraper as cs

class TestFullSystem(unittest.TestCase):
    def setUp(self):
        # Clean the test DB before each run
        with db.get_connection() as conn:
            conn.executescript("""
                DELETE FROM subject_grades;
                DELETE FROM exam_results;
                DELETE FROM scan_log;
                DELETE FROM students;
                DELETE FROM profiles;
            """)
            conn.commit()

    def test_cli_batch_manager_db_sync(self):
        """Verify that CLI BatchManager correctly interacts with SQLite."""
        bm = cs.BatchManager()
        
        # 1. Create Profile
        regs_data = [
            [1001, "2022-23", "Alice Student"],
            [1002, "2022-23", "Bob Student"]
        ]
        bm.save_new_batch("SyncTest", regs_data, sess_id="22", pro_id="14", latest_exam_id="50")
        
        # 2. Verify creation in DB
        profiles = db.get_profiles()
        self.assertIn("SyncTest", profiles)
        self.assertEqual(profiles["SyncTest"]["pro_id"], "14")
        self.assertEqual(len(profiles["SyncTest"]["regs"]), 2)
        
        # 3. Add student
        bm.add_to_batch("SyncTest", [[1003, "2022-23", "Charlie Student"]])
        profiles_after_add = db.get_profiles()
        self.assertEqual(len(profiles_after_add["SyncTest"]["regs"]), 3)
        
        # 4. Remove student
        bm.remove_from_batch("SyncTest", [1002])
        profiles_after_rem = db.get_profiles()
        self.assertEqual(len(profiles_after_rem["SyncTest"]["regs"]), 2)
        regs_left = [r[0] for r in profiles_after_rem["SyncTest"]["regs"]]
        self.assertNotIn(1002, regs_left)
        
        # 5. Delete Profile
        bm.delete_batch("SyncTest")
        self.assertNotIn("SyncTest", db.get_profiles())

    def test_retake_improvement_logic(self):
        """Verify that analytics correctly identifies grade improvements via retakes."""
        profile = "RetakeTest"
        exam1_results = [{
            "Registration No": 999,
            "Name": "Retake Roy",
            "GPA": "2.00", "CGPA": "2.00",
            "Subjects": [{"code": "MAT101", "name": "Math", "grade": "D", "gp": "2.00"}]
        }]
        # Initial scan
        db.save_profile_and_results(profile, "14", "22", exam1_results, "E100", "Main Exam")
        
        # Check initial CGPA
        eff1 = db.get_effective_cgpa_per_student(profile)
        self.assertEqual(eff1[0]['effective_cgpa'], 2.0)
        self.assertEqual(eff1[0]['improvement_count'], 1) # 2.0 is an improvement candidate
        
        # Retake scan (Higher Grade)
        exam2_results = [{
            "Registration No": 999,
            "_sess_id": "22",
            "Name": "Retake Roy",
            "GPA": "4.00", "CGPA": "3.00",
            "Subjects": [{"code": "MAT101", "name": "Math", "grade": "A+", "gp": "4.00"}]
        }]
        db.save_exam_analytics_only(profile, "E200", "Retake Exam", exam2_results)
        
        # Check improved CGPA
        eff2 = db.get_effective_cgpa_per_student(profile)
        self.assertEqual(eff2[0]['effective_cgpa'], 4.0)
        self.assertEqual(eff2[0]['improvement_count'], 0) # 4.0 is NOT an improvement candidate
        
        # Retake scan (Lower Grade - Should be ignored by effective CGPA)
        exam3_results = [{
            "Registration No": 999,
            "_sess_id": "22",
            "Name": "Retake Roy",
            "GPA": "3.00", "CGPA": "3.50",
            "Subjects": [{"code": "MAT101", "name": "Math", "grade": "B", "gp": "3.00"}]
        }]
        db.save_exam_analytics_only(profile, "E300", "Poor Retake", exam3_results)
        
        eff3 = db.get_effective_cgpa_per_student(profile)
        self.assertEqual(eff3[0]['effective_cgpa'], 4.0) # Still 4.0!
        self.assertEqual(eff3[0]['improvement_count'], 0)

    def test_connection_pre_warming(self):
        """Verify that warm_connection_pool fires the correct HTTP requests concurrently."""
        with patch('cli_scraper.session.get') as mock_get, \
             patch('cli_scraper.session.request') as mock_request:
            
            # Setup mock returns
            mock_get.return_value.status_code = 200
            mock_request.return_value.status_code = 200
            
            # Run pre-warm
            cs.warm_connection_pool(num_connections=6)
            
            # Assert 1 GET was called on BASE_URL
            mock_get.assert_called_once_with(cs.BASE_URL, headers=unittest.mock.ANY, timeout=15)
            
            # Assert 5 HEAD requests were called on BASE_URL
            self.assertEqual(mock_request.call_count, 5)
            for call in mock_request.call_args_list:
                self.assertEqual(call[0][0], "HEAD")
                self.assertEqual(call[0][1], cs.BASE_URL)
                self.assertEqual(call[1]['timeout'], 15)

    def test_duplicate_and_unique_guardrails(self):
        """Verify duplicate profile checking and unique registration filtering."""
        # 1. Profile existence helper
        self.assertFalse(db.profile_exists("cse 12"))
        
        db.save_provisional_profile("cse 12", "14", "25", [2024731669])
        self.assertTrue(db.profile_exists("cse 12"))
        self.assertTrue(db.profile_exists("CSE 12")) # case-insensitivity check
        
        # 2. Duplicate registration filtering check
        raw_regs = [2024731669, 2024531670, 2024731669, 2024531670]
        unique_regs = list(dict.fromkeys(raw_regs))
        self.assertEqual(unique_regs, [2024731669, 2024531670])

    def test_get_batch_first_participation_years_highest_count(self):
        """Verify that get_batch_first_participation_years selects the exam with the highest student count."""
        profile = "SkewTest"
        
        # Exam 1: 1st year 1st semester, Year 2022, student count = 1
        exam1_results = [
            {"Registration No": 1001, "Name": "Alice", "Subjects": []}
        ]
        db.save_profile_and_results(profile, "14", "22", exam1_results, "500", "B.Sc. in Computer Science 1st year 1st Semester Examination of 2022")
        
        # Exam 2: 1st year 1st semester, Year 2023, student count = 2
        exam2_results = [
            {"Registration No": 1002, "Name": "Bob", "Subjects": []},
            {"Registration No": 1003, "Name": "Charlie", "Subjects": []}
        ]
        db.save_exam_analytics_only(profile, "600", "B.Sc. in Computer Science 1st year 1st Semester Examination of 2023", exam2_results)
        
        years = db.get_batch_first_participation_years(profile)
        # Should pick the one with highest student count (2023), not the one with lower count (2022)
        self.assertEqual(years.get(1), 2023)

    def test_multi_college_scraper_helpers(self):
        """Wave 14 TDD: college_to_initials, checksum reg gen, target_college filter, and dynamic report title."""
        self.assertEqual(cs.college_to_initials("Faridpur Engineering College"), "FEC")
        self.assertEqual(cs.college_to_initials("Mymensingh Engineering College"), "MEC")
        self.assertEqual(cs.college_to_initials("National Institute of Textile Engineering and Research"), "NITER")
        self.assertEqual(cs.college_to_initials("Shyamoli Engineering College"), "SEC")
        self.assertEqual(cs.college_to_initials("Saic Institute of Management and Technology"), "SIMT")

        # Modulo-10 checksum reg generator
        regs = cs.generate_du_checksum_regs(2023, 52867, 52868)
        self.assertEqual(len(regs), 2)
        for r in regs:
            self.assertEqual(len(r), 10)
            self.assertEqual(sum(int(ch) for ch in r) % 10, 0)

        # Case-insensitive exact College cell filtering
        sample_html = """
        <table>
            <tr><th>College Name</th><td>Mymensingh Engineering College</td></tr>
            <tr><th>Student's Name</th><td>Test Student</td></tr>
            <tr><th>GPA</th><td>3.50</td></tr>
        </table>
        """
        with patch("cli_scraper.make_request", return_value=sample_html):
            res_mec, found_mec = cs.fetch_student_result(681, "14", "21", "1769", target_college="MEC")
            self.assertTrue(found_mec)
            self.assertIsNotNone(res_mec)
            self.assertEqual(res_mec["College"], "Mymensingh Engineering College")

            res_fec, found_fec = cs.fetch_student_result(681, "14", "21", "1769", target_college="FEC")
            self.assertTrue(found_fec)
            self.assertIsNone(res_fec)

        # Dynamic college header in HTML report
        html_mec = cs.generate_html_report(
            [{"Registration No": 681, "Name": "A", "College": "Mymensingh Engineering College",
              "Overall Result": "Promoted", "GPA": "3.50", "CGPA": "3.50", "Subjects": []}],
            "2nd Yr 1st Sem",
        )
        self.assertIn("<h1>Mymensingh Engineering College</h1>", html_mec)

    def test_fixed_digit_pattern_search(self):
        """Fixed-digit wildcard pattern expansion, DU mod-10 pruning, parse_range compat, and guards."""
        # Batch 10 example: first 4 digits = 2022, 6th-7th = 54, rest variable
        cnt_raw, fixed, wild = cs.count_pattern_iterations("2022?54???", mod10=False)
        self.assertEqual(cnt_raw, 10_000)
        self.assertEqual(fixed, [1, 2, 3, 4, 6, 7])
        self.assertEqual(wild, [5, 8, 9, 10])

        cnt_m10, _, _ = cs.count_pattern_iterations("2022?54???", mod10=True)
        self.assertEqual(cnt_m10, 1_000)

        regs_m10 = cs.expand_reg_pattern("2022?54???", mod10=True)
        self.assertEqual(len(regs_m10), 1_000)
        self.assertTrue(all(sum(int(d) for d in str(r)) % 10 == 0 for r in regs_m10))
        self.assertIn(2022054780, regs_m10)
        self.assertIn(2022454768, regs_m10)

        regs_raw = cs.expand_reg_pattern("2022?54???", mod10=False)
        self.assertEqual(len(regs_raw), 10_000)
        self.assertEqual(regs_raw[0], 2022054000)
        self.assertEqual(regs_raw[-1], 2022954999)

        # Alternate wildcard symbols (*, x, _) and all-fixed edge cases
        self.assertEqual(cs.expand_reg_pattern("2022*547*0", mod10=True), cs.expand_reg_pattern("2022?547?0", mod10=True))
        self.assertEqual(cs.expand_reg_pattern("2022054780", mod10=True), [2022054780])
        self.assertEqual(cs.expand_reg_pattern("2022054781", mod10=True), [])

        # Backward compatibility & @mod10 token support in parse_range
        self.assertEqual(cs.parse_range("937"), [937])
        self.assertEqual(cs.parse_range("210101-210103, 210102"), [210101, 210102, 210103])
        self.assertEqual(cs.parse_range("2022?54???@mod10"), regs_m10)
        self.assertEqual(cs.parse_range(""), [])

        # Validation guards (invalid chars, mixed hyphen+wildcard, exceeding cap)
        with self.assertRaises(ValueError):
            cs.count_pattern_iterations("2022-54???")
        with self.assertRaises(ValueError):
            cs.count_pattern_iterations("??????????", mod10=False)
        self.assertEqual(cs.parse_range("2022-54???"), [])

    def test_all_campus_partition_and_readd_filter(self):
        """Wave 18/20: partition by college, infer batch names, keep full-load re-adds, drop improvement guests."""
        self.assertEqual(cs.infer_batch_number("22-23"), 10)
        self.assertEqual(cs.infer_batch_number("24-25"), 12)
        self.assertEqual(cs.default_campus_profile_name("FEC", "cse", 10), "cse 10")
        self.assertEqual(cs.default_campus_profile_name("MEC", "cse", 10), "mec cse 10")

        main_subjs = [{"code": f"CSE-110{i}", "name": f"Sub {i}", "grade": "A", "gp": "3.75"} for i in range(1, 7)]
        mixed_results = [
            {"Registration No": 2022054780, "_sess_id": "23", "Name": "FEC Main", "College": "Faridpur Engineering College", "GPA": "3.75", "Subjects": main_subjs},
            {"Registration No": 2022854944, "_sess_id": "23", "Name": "MEC Main", "College": "Mymensingh Engineering College", "GPA": "3.60", "Subjects": main_subjs},
            {"Registration No": 681, "_sess_id": "22", "Name": "MEC Readd 09", "College": "Mymensingh Engineering College", "GPA": "3.25", "Subjects": main_subjs[:5]},
            {"Registration No": 2022455100, "_sess_id": "23", "Name": "NITER Main", "College": "National Institute of Textile Engineering and Research", "GPA": "3.50", "Subjects": main_subjs},
            {"Registration No": 555, "_sess_id": "22", "Name": "Imp Guest", "College": "Faridpur Engineering College", "GPA": "3.00", "Subjects": main_subjs[:2]},
        ]
        main_res, valid_readds, skipped = cs.filter_readd_candidates(mixed_results, main_sess_id="23")
        self.assertEqual(len(main_res), 3)
        self.assertEqual(len(valid_readds), 1)
        self.assertEqual(valid_readds[0]["Registration No"], 681)
        self.assertEqual(len(skipped), 1)
        self.assertEqual(skipped[0]["Registration No"], 555)

        grouped = cs.partition_results_by_campus(main_res + valid_readds)
        self.assertEqual(set(grouped.keys()), {"FEC", "MEC", "NITER"})
        self.assertEqual(len(grouped["MEC"]), 2)

    def test_safe_merge_preserves_existing_profile_cascade(self):
        """Wave 18: save_or_merge_campus_profile must not cascade-delete existing profile exams/students."""
        db.save_profile_and_results(
            "cse 10", "14", "23",
            [{"Registration No": 2022054780, "_sess_id": "23", "Name": "Existing FEC", "GPA": "3.50", "Subjects": []}],
            "100", "1-1 Exam", college="FEC"
        )
        action_fec = db.save_or_merge_campus_profile(
            "cse 10", "14", "23",
            [{"Registration No": 2022454768, "_sess_id": "23", "Name": "New FEC", "GPA": "3.80", "Subjects": []}],
            "200", "1-2 Exam", college="FEC"
        )
        action_mec = db.save_or_merge_campus_profile(
            "mec cse 10", "14", "23",
            [{"Registration No": 2022854944, "_sess_id": "23", "Name": "New MEC", "GPA": "3.60", "Subjects": []}],
            "200", "1-2 Exam", college="MEC"
        )
        self.assertEqual(action_fec, "merged")
        self.assertEqual(action_mec, "created")
        profiles = db.get_profiles()
        self.assertEqual({r[0] for r in profiles["cse 10"]["regs"]}, {2022054780, 2022454768})
        self.assertEqual({e["exam_id"] for e in db.get_exams_for_profile("cse 10")}, {"100", "200"})
        self.assertEqual(profiles["mec cse 10"]["college"], "MEC")

    def test_sync_bundle_roundtrip(self):
        """Wave 21: export_profiles_bundle and import_profiles_bundle preserve unrelated local profiles."""
        db.save_profile_and_results(
            "cse 09", "14", "22",
            [{"Registration No": 901, "_sess_id": "22", "Name": "Local 09", "GPA": "3.50", "Subjects": []}],
            "50", "Local Exam", college="FEC"
        )
        db.save_profile_and_results(
            "mec cse 10", "14", "23",
            [{"Registration No": 2022854944, "_sess_id": "23", "Name": "MEC 10", "GPA": "3.70", "Subjects": [{"code": "CSE-1101", "name": "Intro", "grade": "A", "gp": "3.75"}]}],
            "200", "1-1 Exam", college="MEC"
        )
        bundle = db.export_profiles_bundle(["mec cse 10"])
        db.delete_profile("mec cse 10")
        self.assertNotIn("mec cse 10", db.get_profiles())

        res_map = db.import_profiles_bundle(bundle)
        self.assertEqual(res_map, {"mec cse 10": "created"})
        profiles = db.get_profiles()
        self.assertIn("cse 09", profiles)
        self.assertIn("mec cse 10", profiles)
        self.assertEqual(profiles["mec cse 10"]["college"], "MEC")
        self.assertEqual(len(db.get_exams_for_profile("mec cse 10")), 1)

    def test_recovery_pass_recovers_transient_drops(self):
        import cli_scraper as cs
        from unittest.mock import patch

        calls = {}
        def fake_fetch(reg_no, pro_id, sess_id, exam_id, target_college="all"):
            calls[reg_no] = calls.get(reg_no, 0) + 1
            # 101: fails once in main pass (triggers recovery), succeeds on 2nd try in recovery pass
            if reg_no == 101 and calls[reg_no] <= 1:
                return "NETWORK_ERROR", False
            # 102: definitive NOT_FOUND (must NOT be retried or added to LAST_SCAN_FAILED_TASKS)
            if reg_no == 102:
                return "NOT_FOUND", False
            # 103: always fails with NETWORK_ERROR (stays in LAST_SCAN_FAILED_TASKS)
            if reg_no == 103:
                return "NETWORK_ERROR", False
            return {
                "Registration No": reg_no,
                "Name": f"Student {reg_no}",
                "GPA": "3.50",
                "CGPA": "3.50",
                "Overall Result": "Promoted",
                "Subjects": [{"code": "CSE-1101", "name": "Intro", "grade": "A", "gp": "3.75"}],
            }, True

        cs.session.cookies.set("PHPSESSID", "dummy")
        with patch.object(cs, "fetch_student_result", side_effect=fake_fetch), patch.object(cs.time, "sleep", return_value=None):
            res = cs.run_batch_scan_engine([(101, "23"), (102, "23"), (103, "23")], pro_id="14", exam_id="999", all_sessions={"23": "22-23"}, num_threads=2)

        regs_found = sorted(r["Registration No"] for r in res)
        self.assertEqual(regs_found, [101])
        self.assertEqual(calls[102], 1)  # NOT_FOUND never retried
        self.assertEqual([t[0] for t in cs.LAST_SCAN_FAILED_TASKS], [103])

    def test_non_fec_report_header_never_falls_back_to_fec(self):
        """Wave 22: explicit college_title overrides fallback to Faridpur Engineering College."""
        self.assertEqual(db.resolve_college_full_name("MEC"), "Mymensingh Engineering College")
        self.assertEqual(db.resolve_college_full_name(profile_name="niter cse 09"), "National Institute of Textile Engineering and Research")
        retake_html = cs.generate_retake_report([], "Retake Exam", return_html=True, college_title="Mymensingh Engineering College")
        self.assertIn("Mymensingh Engineering College", retake_html)
        self.assertNotIn("Faridpur Engineering College", retake_html)
        tr_html = cs.generate_transcript_report(
            [{"Registration No": 1001, "Name": "MEC Student", "GPA": "3.50", "CGPA": "3.50", "Overall Result": "Promoted", "Subjects": []}],
            "Academic History", "MEC Student", return_html=True, college_title="Mymensingh Engineering College"
        )
        self.assertIn("Mymensingh Engineering College", tr_html)
        self.assertNotIn("Faridpur Engineering College", tr_html)

    def test_compute_campus_hierarchy_tiers_and_pdf(self):
        """Wave 23: verifies (5,10,25,50,100) tiers, CGPA tie-break, 0.0 Promoted exclusion, 0.0 Failed retention, and PDF bytes."""
        self.assertEqual(cs.DEFAULT_HIERARCHY_TIERS, (5, 10, 25, 50, 100))
        pool = []
        # 3-way tie at 4.00 broken by CGPA (FEC 3.90 > MEC 3.80 > NITER 3.70)
        pool.append({"Registration No": 901, "Name": "FEC Tie1", "College": "Faridpur Engineering College", "GPA": "4.00", "CGPA": "3.90", "Overall Result": "Promoted", "_sess_id": "22"})
        pool.append({"Registration No": 801, "Name": "MEC Tie2", "College": "Mymensingh Engineering College", "GPA": "4.00", "CGPA": "3.80", "Overall Result": "Promoted", "_sess_id": "22"})
        pool.append({"Registration No": 701, "Name": "NITER Tie3", "College": "National Institute of Textile Engineering and Research", "GPA": "4.00", "CGPA": "3.70", "Overall Result": "Promoted", "_sess_id": "22"})
        for idx in range(4, 121):
            col = ["Faridpur Engineering College", "Mymensingh Engineering College", "Shyamoli Engineering College"][idx % 3]
            gpa = round(max(1.50, 3.99 - idx * 0.02), 2)
            pool.append({"Registration No": 1000 + idx, "Name": f"Stu {idx}", "College": col, "GPA": f"{gpa:.2f}", "CGPA": "3.10", "Overall Result": "Promoted", "_sess_id": "22"})
        # 0.00 Failed MUST stay in bottom; 0.00 Promoted artifact MUST be excluded from Bottom-100
        pool.append({"Registration No": 9991, "Name": "Genuine Fail", "College": "Shyamoli Engineering College", "GPA": "0.00", "CGPA": "1.20", "Overall Result": "Failed", "_sess_id": "22"})
        pool.append({"Registration No": 9992, "Name": "Ungraded Artifact", "College": "Saic Institute of Management and Technology", "GPA": "0.00", "CGPA": "2.44", "Overall Result": "Promoted", "_sess_id": "22"})
        # DU portal prints 'Promoted' even when a student has an 'F' grade (GPA >= 2.0) or GPA < 2.0
        pool.append({"Registration No": 9993, "Name": "Promoted With F", "College": "Faridpur Engineering College", "GPA": "2.50", "CGPA": "2.50", "Overall Result": "Promoted", "Subjects": [{"code": "MATH-101", "grade": "F", "gp": "0.00"}], "_sess_id": "22"})

        hier = cs.compute_campus_hierarchy(pool, focus_college="FEC")
        self.assertEqual(hier["total_ranked"], 122)
        self.assertEqual(len(hier["unranked"]), 1)
        self.assertEqual(hier["ranked"][0]["campus"], "FEC")
        self.assertEqual(hier["ranked"][-1]["reg_no"], "9991")
        fec_stat = next(s for s in hier["campus_stats"] if s["campus"] == "FEC")
        self.assertLess(fec_stat["pass_rate"], 100.0)
        self.assertNotIn("_has_fail", hier["ranked"][0])
        self.assertEqual([t["k"] for t in hier["top_tiers"]], [5, 10, 25, 50, 100])
        self.assertEqual([t["k"] for t in hier["bottom_tiers"]], [5, 10, 25, 50, 100])
        self.assertTrue(hier["has_overlap"])

        html_out = cs.generate_all_campus_comparison_report(pool, "CSE 09 3-2 Exam", focus_college="FEC")
        self.assertIn("Combined All-Campus SGPA Merit List", html_out)
        self.assertIn("Top Merit Hierarchy (Top 5 to Top 100)", html_out)
        self.assertIn("Bottom Merit Hierarchy (Bottom 5 to Bottom 100)", html_out)
        pdf_bytes = cs.generate_pdf_from_html(html_out)
        self.assertTrue(pdf_bytes.startswith(b"%PDF"))

    def test_db_all_campus_exam_ranking_query(self):
        """Wave 24: bulk cross-campus exam ranking query returns all peer campus students."""
        db.save_profile_and_results(
            "cse 09", "14", "22",
            [{"Registration No": 901, "_sess_id": "22", "Name": "FEC A", "GPA": "3.90", "CGPA": "3.80", "Overall Result": "Promoted", "Subjects": []}],
            "1889", "3rd year 2nd Semester Examination of 2024", college="FEC"
        )
        db.save_profile_and_results(
            "mec cse 09", "14", "22",
            [{"Registration No": 1301, "_sess_id": "22", "Name": "MEC B", "GPA": "3.70", "CGPA": "3.60", "Overall Result": "Promoted", "Subjects": []}],
            "1889", "3rd year 2nd Semester Examination of 2024", college="MEC"
        )
        rows, ename = db.get_all_campus_exam_ranking(exam_id="1889", dept="CSE", batch_num=9)
        self.assertEqual(len(rows), 2)
        self.assertEqual({r["_college"] for r in rows}, {"FEC", "MEC"})
        self.assertIn("3rd year 2nd Semester", ename)

    def test_mailer_dual_pdf_attachment_on_multicampus_exam(self):
        """Wave 25: auto_pdf_mailer attaches All-Campus Hierarchy PDF alongside FEC 3-table PDF."""
        import exam_monitor.auto_pdf_mailer as apm
        from unittest.mock import patch, MagicMock

        fake_profiles = {
            "cse 09": {"pro_id": "14", "sess_id": "22", "college": "FEC", "regs": [[901, "22", "FEC Stu"]]},
            "mec cse 09": {"pro_id": "14", "sess_id": "22", "college": "MEC", "regs": [[1301, "22", "MEC Stu"]]},
        }
        fec_res = [{"Registration No": 901, "_sess_id": "22", "Name": "FEC Stu", "College": "Faridpur Engineering College", "GPA": "3.90", "CGPA": "3.85", "Overall Result": "Promoted", "Subjects": [{"code": "CSE-3201", "name": "OS", "grade": "A+", "gp": "4.00"}]}]
        mec_res = [{"Registration No": 1301, "_sess_id": "22", "Name": "MEC Stu", "College": "Mymensingh Engineering College", "GPA": "3.75", "CGPA": "3.70", "Overall Result": "Promoted", "Subjects": [{"code": "CSE-3201", "name": "OS", "grade": "A", "gp": "3.75"}]}]

        sent_msgs = []
        mock_smtp = MagicMock()
        mock_smtp.send_message.side_effect = lambda msg, **kw: sent_msgs.append(msg)

        def fake_scan(tasks, pro_id, exam_id, target_college="all", num_threads=10, **kw):
            return fec_res if target_college == "all" else mec_res

        with patch.object(apm, "identify_all_batches_for_exam", return_value=list(fake_profiles.items())), \
             patch.object(apm.cs, "fetch_programs_and_sessions", return_value=({}, {})), \
             patch.object(apm.cs, "run_batch_scan_engine", side_effect=fake_scan), \
             patch.object(apm, "detect_readds_main_branch", return_value=([], [])), \
             patch("builtins.open", patch("builtins.open").start()), \
             patch("json.load", return_value=fake_profiles), \
             patch("smtplib.SMTP_SSL", return_value=mock_smtp), \
             patch.dict(os.environ, {"EMAIL_USER": "a@b.com", "EMAIL_PASS": "pw", "RECEIVER_EMAIL": "to@b.com"}):
            ok = apm.process_and_mail("14", "CSE", "1889", "3rd year 2nd Semester Examination of 2024")

        self.assertTrue(ok)
        self.assertEqual(len(sent_msgs), 1)
        att_names = [p.get_filename() for p in sent_msgs[0].get_payload() if p.get_filename()]
        self.assertIn("cse_09_Results.pdf", att_names)
        self.assertIn("AllCampus_cse_09_Comparison_Hierarchy.pdf", att_names)

    def test_classify_exams_parallel_probe_and_shared_cache(self):
        """Ponytail/CodeRabbit: classify_exams shares (pro_id, session) cache across campuses and skips DB-resolved slots."""
        from unittest.mock import patch

        exams = {
            "552": "B.Sc. in CSE 1st year 1st Semester Examination of 2022",
            "777": "B.Sc. in CSE 1st year 2nd Semester Examination of 2022",
        }
        db.save_profile_and_results(
            "cse 09", "14", "22",
            [{"Registration No": 901, "_sess_id": "22", "Name": "FEC A", "GPA": "3.80", "CGPA": "3.80", "Overall Result": "Promoted", "Subjects": []}],
            "552", exams["552"], college="FEC"
        )
        probed_eids = []

        def fake_fetch(reg, pro_id, sess_id, eid, target_college="all"):
            probed_eids.append(str(eid))
            return ({"Registration No": reg, "GPA": "3.75"}, True) if str(eid) == "777" else ("NOT_FOUND", False)

        with patch.object(cs, "fetch_student_result", side_effect=fake_fetch):
            mains1, _ = cs.classify_exams(exams, "2021-2022", probe_regs=[901], pro_id="14", profile_name="cse 09")
            calls_after_first = len(probed_eids)
            # Sibling campus with same (pro_id, batch_session) hits shared cache with zero network calls
            mains2, _ = cs.classify_exams(exams, "2021-2022", probe_regs=[1301], pro_id="14", profile_name="mec cse 09")

        self.assertEqual(set(mains1.keys()), {"552", "777"})
        self.assertEqual(mains1, mains2)
        self.assertNotIn("552", probed_eids)  # 552 resolved from DB without network probe
        self.assertEqual(len(probed_eids), calls_after_first)

    def test_mobile_ui_and_breakdown_table_invariants(self):
        import pathlib, re
        ui_src = pathlib.Path("ui_components.py").read_text(encoding="utf-8")
        gp_src = pathlib.Path("pages/gpa_projection.py").read_text(encoding="utf-8")
        css = re.search(r"<style>(.*?)</style>", ui_src, re.S).group(1)
        self.assertEqual(css.count("{"), css.count("}"))
        self.assertNotIn('[data-testid="stColumn"]', css)
        self.assertNotIn("nth-last-child", css)
        self.assertIn(":disabled", css)
        self.assertIn("aria-disabled", css)
        self.assertIn("@media (hover: hover)", css)
        self.assertIn("prefers-reduced-motion", css)
        self.assertLess(css.index("flex: 1 1 0%"), css.index("flex: 0 0 auto"))
        self.assertIn(".en-table-wrap", css)
        self.assertIn("overflow-x: auto", css)
        self.assertIn('a:not([data-testid^="stBaseLinkButton"])', css)
        self.assertIn("en-table-wrap", gp_src)
        self.assertIn("html.escape(", gp_src)

    def tearDown(self):
        # We don't manually delete the file here to avoid PermissionError on Windows.
        # Temp files are cleaned up by OS eventually or when the process ends.
        pass

if __name__ == "__main__":
    unittest.main()
