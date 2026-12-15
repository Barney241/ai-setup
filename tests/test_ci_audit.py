import json
import pathlib
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "skills" / "ci-audit" / "scripts" / "ci-compare"
FIXTURES = pathlib.Path(__file__).resolve().parent / "ci_audit"
COVERED = FIXTURES / "covered.txt"
WARM = ("--cache-before", "warm", "--cache-after", "warm")


def listed(before, after, control, repeats=3):
    return ("--covered-before", *[before] * repeats, "--covered-after", *[after] * repeats, "--covered-control", *[control] * repeats)


SAME = listed(COVERED, COVERED, COVERED)
MATCHED = (*SAME, *WARM)


def compare(*arguments):
    return subprocess.run([sys.executable, str(SCRIPT), *map(str, arguments)], capture_output=True, text=True, timeout=60)


def split(report, repeats=3):
    parts = [dict(report, rows=[], skipped_records=report["skipped_records"] if index == 0 else 0) for index in range(repeats)]
    for row in report["rows"]:
        unplaced = {field: row[field] for field in row if field in ("failed", "cancelled") or field.endswith("_measured")}
        for index, part in enumerate(parts):
            runs = row["runs"] // repeats + (index < row["runs"] % repeats)
            share = dict(row, runs=runs, total_seconds=row["total_seconds"] * runs / row["runs"])
            for field in ("cpu_seconds", "read_bytes", "write_bytes"):
                if share.get(field) is not None:
                    share[field] = share[field] * runs / row["runs"]
            for field in unplaced:
                share[field] = min(unplaced[field], runs)
                unplaced[field] -= share[field]
            if runs:
                part["rows"].append(share)
    return parts


def timing_files(folder, side):
    lines = (FIXTURES / f"{side}.tsv").read_text().splitlines(True)
    paths = []
    for index in range(3):
        paths.append(pathlib.Path(folder) / f"{side}-{index}.tsv")
        paths[-1].write_text("".join(lines[index::3]))
    return paths


class DiffTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.tmp = pathlib.Path(temporary.name)
        self.before = json.loads((FIXTURES / "before.json").read_text())
        self.after = json.loads((FIXTURES / "after.json").read_text())
        everything = COVERED.read_text().split()
        self.per_step = self.keyed({f"unit/{step}": everything for step in ("setup", "test", "pytest")})

    def keyed(self, steps, name="keyed.ids"):
        path = self.tmp / name
        path.write_text("".join(f"{step}\t{test}\n" for step, tests in steps.items() for test in tests))
        return path

    def files(self, name, reports):
        paths = []
        for index, report in enumerate(reports if isinstance(reports, list) else split(reports)):
            paths.append(self.tmp / f"{name}-{index}.json")
            paths[-1].write_text(json.dumps(report))
        return paths

    def diff(self, *options, before=None, after=None, control=None):
        options = options or (*WARM, *listed(self.per_step, self.per_step, self.per_step))
        if control is not False:
            options = (*options, "--control", *self.files("control", control or before or self.before))
        result = compare("diff", "--before", *self.files("before", before or self.before), "--after", *self.files("after", after or self.after), "--json", *options)
        return result.returncode, json.loads(result.stdout)

    def steps(self, result):
        return {step["step"]: step for step in result["steps"]}

    def test_a_faster_step_does_not_hide_a_slower_job(self):
        status, result = self.diff()
        job = result["jobs"][0]
        self.assertEqual((status, job["verdict"]), (0, "slower"))
        self.assertEqual(job["step_seconds_per_repeat"], [100, 129])
        self.assertEqual(job["cpu_seconds_per_repeat"], [80, 319 / 3])
        self.assertEqual(job["read_bytes_per_repeat"], [8 * 1024**2, 12 * 1024**2])
        self.assertEqual(self.steps(result)["setup"]["verdict"], "faster")
        self.assertEqual(self.steps(result)["test"]["verdict"], "no clear change")
        self.assertEqual(self.steps(result)["test"]["runs_per_repeat"], [1, 2])

    def test_a_changed_or_unstated_workload_claims_nothing(self):
        swapped = self.tmp / "swapped.ids"
        swapped.write_text(COVERED.read_text().replace("tests.test_unit.Case.test_1\n", "tests.test_unit.Case.test_other\n"))
        (self.tmp / "empty.ids").write_text("")
        cases = {
            "covered tests differ: 1 only before, 1 only after": (*WARM, *listed(COVERED, swapped, COVERED)),
            "a covered list is empty": (*WARM, *listed(self.tmp / "empty.ids", self.tmp / "empty.ids", self.tmp / "empty.ids")),
            "covered tests not listed, so the workloads may differ": WARM,
            "cache state changed from cold to warm": (*SAME, "--cache-before", "cold", "--cache-after", "warm"),
            "cache state not stated, so the workloads may differ": SAME,
        }
        for reason, options in cases.items():
            status, result = self.diff(*options)
            self.assertEqual(status, 3, reason)
            self.assertEqual({entry["verdict"] for entry in result["jobs"] + result["steps"]}, {"uncertain"}, reason)
            self.assertIn(reason, result["jobs"][0]["reasons"])

    def test_the_order_and_repeats_of_a_covered_list_do_not_matter(self):
        shuffled = self.tmp / "shuffled.ids"
        shuffled.write_text("".join(sorted(COVERED.read_text().splitlines(True), reverse=True) * 2))
        status, result = self.diff(*WARM, *listed(COVERED, shuffled, COVERED))
        self.assertEqual((status, result["jobs"][0]["reasons"]), (0, []))

    def test_a_missing_or_drifting_control_claims_nothing(self):
        status, result = self.diff(control=False)
        self.assertEqual((status, result["jobs"][0]["reasons"]), (3, ["no control run, so drift on this machine is unmeasured"]))
        drifted = json.loads(json.dumps(self.before))
        drifted["rows"][1].update(p50_seconds=90.0, total_seconds=270.0)
        status, result = self.diff(control=drifted)
        self.assertEqual((status, result["jobs"][0]["reasons"]), (3, ["the baseline moved from 100.00 s to 130.00 s between runs"]))
        self.assertEqual(self.steps(result)["test"]["verdict"], "uncertain")
        self.assertEqual(self.steps(result)["setup"]["verdict"], "faster")
        drifted["rows"][1]["failed"] = 1
        self.assertIn("1 failed runs in the control", self.diff(control=drifted)[1]["jobs"][0]["reasons"])

    def test_a_change_within_the_run_to_run_spread_claims_nothing(self):
        for report in (self.before, self.after):
            report["rows"] = [report["rows"][0]]
        self.after["rows"][0].update(p50_seconds=34.0, p95_seconds=35.0, total_seconds=102.0)
        status, result = self.diff()
        self.assertEqual((status, result["jobs"][0]["verdict"]), (0, "faster"))
        self.before["rows"][0]["p95_seconds"] = 90.0
        status, result = self.diff()
        self.assertEqual(status, 3)
        self.assertEqual(result["jobs"][0]["reasons"], ["the change is within the run-to-run spread of 50.00 s"])
        self.assertEqual(result["steps"][0]["verdict"], "uncertain")

    def test_each_repeat_and_the_control_must_cover_the_same_tests(self):
        names = COVERED.read_text().split()

        def ids(name, chosen):
            path = self.tmp / name
            path.write_text("".join(f"{test}\n" for test in chosen))
            return path

        rotated = [ids(f"rotated-{index}.ids", [test for number, test in enumerate(names) if number != index]) for index in range(3)]
        swapped = ids("swapped.ids", [*names[1:], "tests.test_unit.Case.test_other"])
        single = ("--covered-before", COVERED, COVERED, COVERED)
        cases = {
            "covered tests differ between the repeats after": (*WARM, *single, "--covered-after", *rotated, "--covered-control", COVERED, COVERED, COVERED),
            "covered tests differ between the repeats before": (*WARM, "--covered-before", COVERED, COVERED, swapped, "--covered-after", COVERED, COVERED, COVERED, "--covered-control", COVERED, COVERED, COVERED),
            "covered tests differ: 1 only before, 1 only in the control": (*WARM, *listed(COVERED, COVERED, swapped)),
            "covered tests not listed in the control, so the control may measure another workload": (*WARM, *single, "--covered-after", COVERED, COVERED, COVERED),
            "1 covered lists for 3 repeats before": (*WARM, "--covered-before", COVERED, "--covered-after", COVERED, COVERED, COVERED, "--covered-control", COVERED, COVERED, COVERED),
            "2 covered lists for 3 repeats in the control": (*WARM, *single, "--covered-after", COVERED, COVERED, COVERED, "--covered-control", COVERED, COVERED),
        }
        for reason, options in cases.items():
            status, result = self.diff(*options)
            self.assertEqual(status, 3, reason)
            self.assertEqual({entry["verdict"] for entry in result["jobs"] + result["steps"]}, {"uncertain"}, reason)
            self.assertIn(reason, result["jobs"][0]["reasons"])
        status, result = self.diff(*WARM, *listed(COVERED, COVERED, COVERED))
        self.assertEqual((status, result["jobs"][0]["reasons"]), (0, []))

    def test_a_swap_inside_one_step_blocks_the_job_even_when_another_step_covers_both_tests(self):
        names = COVERED.read_text().split()
        steps = {f"unit/{step}": names for step in ("setup", "test", "pytest")}
        whole = self.keyed(steps, "whole.ids")
        swapped = self.keyed({**steps, "unit/test": names[:-1], "unit/pytest": [*names, names[-1]]}, "swapped.ids")
        for position in range(3):
            lists = [whole, whole, whole]
            lists[position] = swapped
            for flag in ("after", "control"):
                options = {"before": [whole] * 3, "after": [whole] * 3, "control": [whole] * 3}
                options[flag] = lists
                status, result = self.diff(*WARM, "--covered-before", *options["before"], "--covered-after", *options["after"], "--covered-control", *options["control"])
                self.assertEqual(status, 3, (position, flag))
                self.assertEqual(result["jobs"][0]["verdict"], "uncertain", (position, flag))
                self.assertTrue(any(reason.startswith("step test: covered tests differ between the repeats") for reason in result["jobs"][0]["reasons"]), result["jobs"][0]["reasons"])

    def test_a_retried_repeat_cannot_stand_in_for_a_missing_one(self):
        def report(runs):
            row = dict(self.before["rows"][0], runs=runs, p50_seconds=6.0, p95_seconds=6.0, total_seconds=6.0 * runs)
            return {"schema": 1, "skipped_records": 0, "rows": [row] if runs else []}

        complete = [report(1), report(1), report(1)]
        status, result = self.diff(before=complete, after=complete)
        self.assertEqual((status, result["jobs"][0]["verdict"]), (0, "no clear change"))
        status, result = self.diff(before=[report(2), report(2), report(2)], after=complete)
        self.assertEqual((status, result["jobs"][0]["verdict"]), (0, "faster"))
        for counts in ((2, 0, 1), (1, 0, 1), (2, 1, 1)):
            uneven = [report(runs) for runs in counts]
            for side, name in (("before", "before"), ("after", "after"), ("control", "in the control")):
                status, result = self.diff(**{"before": complete, "after": complete, side: uneven})
                reason = f"setup ran {'/'.join(map(str, counts))} times in the repeats {name}"
                self.assertEqual((status, result["jobs"][0]["verdict"], result["steps"][0]["verdict"]), (3, "uncertain", "uncertain"), reason)
                self.assertIn(reason, result["jobs"][0]["reasons"])

    def test_one_aggregate_report_is_one_repeat_and_a_file_counts_once(self):
        status, result = self.diff(before=[self.before], after=[self.after], control=[self.before])
        self.assertEqual(status, 3)
        self.assertIn("only 1 repeats before", result["jobs"][0]["reasons"])
        path = self.files("twice", self.before)[0]
        repeated = compare("diff", "--before", path, path, "--after", path)
        self.assertEqual(repeated.returncode, 1)
        self.assertIn("the same file is given twice before", repeated.stderr)

    def test_tests_moved_between_steps_or_jobs_are_seen(self):
        everything = COVERED.read_text().split()
        first, second = everything[:4], everything[4:]
        old = self.keyed({"unit/setup": first, "unit/test": second}, "old.ids")
        new = self.keyed({"unit/setup": [*first[:3], second[0]], "unit/test": [first[3], *second[1:]]}, "new.ids")
        _, result = self.diff(*WARM, *listed(old, new, old))
        for step in ("setup", "test"):
            self.assertEqual(self.steps(result)[step]["verdict"], "uncertain")
            self.assertIn("covered tests differ: 1 only before, 1 only after", self.steps(result)[step]["reasons"])
        _, result = self.diff(*MATCHED)
        self.assertIn("covered tests not listed for this step", self.steps(result)["setup"]["reasons"])
        for report in (self.before, self.after):
            report["rows"] = [dict(report["rows"][0], job=job) for job in ("a", "b")]
        old = self.keyed({"a/setup": first, "b/setup": second}, "old.ids")
        new = self.keyed({"a/setup": second, "b/setup": first}, "new.ids")
        status, result = self.diff(*WARM, *listed(old, new, old))
        self.assertEqual((status, {job["verdict"] for job in result["jobs"]}), (3, {"uncertain"}))
        status, result = self.diff(*MATCHED)
        self.assertIn("covered tests not listed for this job", result["jobs"][0]["reasons"])

    def test_tests_moved_between_steps_with_the_same_pooled_ids_block_the_job_verdict(self):
        everything = COVERED.read_text().split()
        first, second = everything[:4], everything[4:]
        old = self.keyed({"unit/setup": first, "unit/test": second}, "old.ids")
        moved = self.keyed({"unit/setup": [*first[:3], second[0]], "unit/test": [first[3], *second[1:]]}, "moved.ids")
        for flag in ("before", "after", "control"):
            for position in range(3):
                options = {"before": [old] * 3, "after": [old] * 3, "control": [old] * 3}
                options[flag] = [moved if index == position else old for index in range(3)]
                status, result = self.diff(*WARM, "--covered-before", *options["before"], "--covered-after", *options["after"], "--covered-control", *options["control"])
                self.assertEqual(status, 3, (flag, position))
                self.assertEqual(result["jobs"][0]["verdict"], "uncertain", (flag, position))
                self.assertTrue(result["jobs"][0]["reasons"], (flag, position))
                self.assertEqual({self.steps(result)[step]["verdict"] for step in ("setup", "test")}, {"uncertain"}, (flag, position))
        status, result = self.diff(*WARM, *listed(old, old, old))
        self.assertEqual((status, result["jobs"][0]["reasons"]), (0, []))
        self.assertNotEqual(result["jobs"][0]["verdict"], "uncertain")

    def test_failed_or_dropped_nested_runs_block_the_job_verdict(self):
        self.after["rows"][2]["failed"] = 3
        status, result = self.diff()
        self.assertEqual((status, result["jobs"][0]["verdict"], result["jobs"][0]["reasons"]), (3, "uncertain", ["3 failed runs after"]))
        del self.after["rows"][2]
        status, result = self.diff()
        self.assertEqual((status, result["jobs"][0]["reasons"]), (3, ["steps added or removed: pytest"]))

    def test_failures_dropped_steps_and_few_runs_are_uncertain(self):
        self.after["rows"][1]["failed"] = 1
        status, result = self.diff()
        self.assertEqual((status, result["jobs"][0]["reasons"]), (3, ["1 failed runs after"]))
        self.after["rows"][1]["failed"] = 0
        del self.after["rows"][0]
        status, result = self.diff()
        self.assertEqual((status, result["jobs"][0]["reasons"]), (3, ["steps added or removed: setup"]))
        self.assertIn("not run after", self.steps(result)["setup"]["reasons"])
        status, result = self.diff(*MATCHED, "--min-runs", "4")
        self.assertIn("only 3 repeats before", result["jobs"][0]["reasons"])
        self.assertIn("only 3 repeats before", self.steps(result)["test"]["reasons"])

    def test_a_partly_measured_resource_stays_unknown(self):
        self.after["rows"][1].update(cpu_measured=5, io_measured=0, read_bytes=None, tree_rss_measured=0, sampled_tree_rss_bytes=None)
        _, result = self.diff()
        job = result["jobs"][0]
        self.assertEqual(job["cpu_seconds_per_repeat"], [80, None])
        self.assertEqual((job["read_bytes_per_repeat"][1], job["tree_rss_bytes"][1]), (None, None))
        self.assertIsNone(self.steps(result)["test"]["read_bytes_per_run"][1])

    def test_a_metric_missing_from_one_attempt_is_unknown_for_the_step_too(self):
        row = self.after["rows"][1]
        row.update(cpu_measured=row["runs"] - 1, io_measured=row["runs"] - 1, tree_rss_measured=row["runs"] - 1, queue_measured=row["runs"] - 1)
        _, result = self.diff()
        step = self.steps(result)["test"]
        self.assertEqual((step["cpu_seconds_per_run"][1], step["read_bytes_per_run"][1], step["tree_rss_bytes"][1], step["p50_queue_seconds"][1]), (None, None, None, None))
        self.assertIsNotNone(step["cpu_seconds_per_run"][0])

    def test_a_measured_zero_is_a_value_not_an_absence(self):
        for report in (self.before, self.after):
            row = report["rows"][1]
            row.update(cpu_seconds=0.0, cpu_measured=row["runs"], read_bytes=0, io_measured=row["runs"])
        _, result = self.diff()
        step = self.steps(result)["test"]
        self.assertEqual((step["cpu_seconds_per_run"], step["read_bytes_per_run"]), ([0.0, 0.0], [0.0, 0.0]))

    def test_more_time_with_the_same_cpu_points_at_waiting(self):
        after = json.loads(json.dumps(self.before))
        after["rows"][1].update(p50_seconds=90.0, total_seconds=270.0)
        _, result = self.diff(after=after)
        self.assertTrue(result["jobs"][0]["waiting_or_contention"])
        self.assertTrue(self.steps(result)["test"]["waiting_or_contention"])
        self.assertFalse(self.steps(result)["setup"]["waiting_or_contention"])

    def test_timings_without_the_wrapper_report_time_only(self):
        before, after = (timing_files(self.tmp, side) for side in ("before", "after"))
        control = [shutil.copy(path, f"{path}.again") for path in before]
        result = compare("diff", "--before", *before, "--after", *after, "--control", *control, "--json", *MATCHED)
        job = json.loads(result.stdout)["jobs"][0]
        self.assertEqual((result.returncode, job["verdict"], job["step_seconds_per_repeat"]), (0, "faster", [21, 11]))
        self.assertEqual((job["cpu_seconds_per_repeat"], job["tree_rss_bytes"], job["read_bytes_per_repeat"]), ([None, None], [None, None], [None, None]))
        mixed = compare("diff", "--before", *before, "--after", *self.files("after", self.after), *MATCHED)
        self.assertEqual(mixed.returncode, 3)
        self.assertIn("one side was timed without ai-setup-ci", mixed.stdout)

    def reports(self, field_values, **fixed):
        reports = []
        for values in field_values:
            rows = [dict(self.before["rows"][0], runs=1, failed=0, cancelled=0, total_seconds=values[0], p50_seconds=values[0], p95_seconds=values[0], **fixed)]
            rows += [dict(self.before["rows"][1], runs=1, failed=0, cancelled=0, total_seconds=value, p50_seconds=value, p95_seconds=value, **fixed) for value in values[1:]]
            reports.append({"schema": 1, "skipped_records": 0, "rows": rows})
        return reports

    def test_a_shard_move_is_seen_even_when_only_one_step_is_timed(self):
        names = COVERED.read_text().split()
        first, second = names[:4], names[4:]
        old = self.keyed({"unit/setup": first, "unit/test": second}, "old.ids")
        moved = self.keyed({"unit/setup": second, "unit/test": first}, "moved.ids")
        timed = [dict(report, rows=[report["rows"][0]]) for report in (self.before, self.after)]
        self.before, self.after = timed
        for position in range(3):
            lists = [moved if index == position else old for index in range(3)]
            status, result = self.diff(*WARM, "--covered-before", old, old, old, "--covered-after", *lists, "--covered-control", old, old, old)
            self.assertEqual((status, result["jobs"][0]["verdict"], result["steps"][0]["verdict"]), (3, "uncertain", "uncertain"), position)

    def test_a_control_with_other_steps_cannot_vouch_for_the_job(self):
        control = json.loads(json.dumps(self.before))
        del control["rows"][2]
        status, result = self.diff(control=control)
        self.assertEqual((status, result["jobs"][0]["verdict"]), (3, "uncertain"))
        self.assertIn("steps differ in the control: pytest", result["jobs"][0]["reasons"])

    def test_a_median_of_repeat_medians_cannot_reverse_the_measured_direction(self):
        before = self.reports([(10, 10), (10, 10), (100, 100)])
        after = self.reports([(30, 30), (30, 30), (30, 30)])
        status, result = self.diff(*MATCHED, before=before, after=after, control=before)
        self.assertEqual(status, 3)
        self.assertEqual({self.steps(result)["setup"]["verdict"], self.steps(result)["test"]["verdict"], result["jobs"][0]["verdict"]}, {"uncertain"})

    def test_job_spread_comes_from_whole_job_totals_in_each_repeat(self):
        before = self.reports([(10, 10), (50, 50), (10, 10)])
        after = self.reports([(20, 20), (20, 20), (20, 20)])
        status, result = self.diff(*WARM, *listed(COVERED, COVERED, COVERED), before=before, after=after, control=before)
        self.assertEqual((status, result["jobs"][0]["verdict"]), (3, "uncertain"))
        self.assertTrue(any("run-to-run spread" in reason for reason in result["jobs"][0]["reasons"]), result["jobs"][0]["reasons"])

    def test_a_control_measured_in_only_some_runs_cannot_support_a_contention_claim(self):
        after = json.loads(json.dumps(self.before))
        after["rows"][1].update(p50_seconds=90.0, total_seconds=270.0)
        control = json.loads(json.dumps(self.before))
        control["rows"][1].update(cpu_measured=1, io_measured=1, tree_rss_measured=1)
        status, result = self.diff(after=after, control=control)
        self.assertEqual(status, 3)
        self.assertFalse(result["jobs"][0]["waiting_or_contention"])
        self.assertIn("resources were measured in only some control runs", result["jobs"][0]["reasons"])

    def test_invalid_numbers_and_labels_are_refused_without_echoing_them(self):
        for text in ("unit\ttest\tnan\t0\n", "unit\ttest\t-1\t0\n", "unit\ttest\tinf\t0\n", "/home/secret\ttest\t5\t0\n"):
            (self.tmp / "bad").write_text(text)
            result = compare("diff", "--before", self.tmp / "bad", "--after", FIXTURES / "after.json", *MATCHED)
            self.assertEqual(result.returncode, 1, text)
            self.assertNotIn("secret", result.stderr + result.stdout)
            self.assertNotIn(str(self.tmp), result.stderr + result.stdout)
        for field, value in (("total_seconds", float("nan")), ("p50_seconds", -1.0), ("job", "/home/secret"), ("cpu_seconds", float("inf"))):
            broken = json.loads(json.dumps(self.before))
            broken["rows"][0][field] = value
            (self.tmp / "bad.json").write_text(json.dumps(broken))
            result = compare("diff", "--before", self.tmp / "bad.json", "--after", FIXTURES / "after.json", *MATCHED)
            self.assertEqual(result.returncode, 1, (field, value))
            self.assertNotIn("secret", result.stderr + result.stdout)
            self.assertNotIn(str(self.tmp), result.stderr + result.stdout)

    def test_one_measurement_cannot_stand_in_for_an_independent_control(self):
        before = self.files("before", self.before)
        linked = self.tmp / "linked.json"
        linked.hardlink_to(before[0])
        copy = self.tmp / "copy.json"
        copy.symlink_to(before[1])
        for other in (linked, copy):
            result = compare("diff", "--before", *before, "--after", *self.files("after", self.after), "--control", other, *before[1:], "--json", *MATCHED)
            self.assertEqual(result.returncode, 1, other)
            self.assertIn("give separate measurements", result.stderr)
        result = compare("diff", "--before", *before, "--after", *before, "--json", *MATCHED)
        self.assertEqual(result.returncode, 1)
        missing = compare("diff", "--before", self.tmp / "absent.json", "--after", *self.files("after", self.after), *MATCHED)
        self.assertEqual((missing.returncode, "cannot read a measurement file" in missing.stderr), (1, True))
        self.assertNotIn(str(self.tmp), missing.stderr)

    def test_a_name_used_by_several_projects_cannot_borrow_coverage(self):
        for report in (self.before, self.after):
            report["rows"] = [*report["rows"], *[dict(row, project="other") for row in report["rows"]]]
        status, result = self.diff()
        self.assertEqual(status, 3)
        self.assertIn("several projects use this name, so covered tests cannot be assigned to it", result["jobs"][0]["reasons"])
        self.assertIn("several projects use this name, so covered tests cannot be assigned to it", self.steps(result)["test"]["reasons"])

    def test_a_missing_covered_list_is_refused(self):
        result = compare("diff", "--before", *self.files("before", self.before), "--after", *self.files("after", self.after), *WARM, "--covered-before", self.tmp / "gone.ids", self.tmp / "gone.ids", self.tmp / "gone.ids")
        self.assertEqual(result.returncode, 1)
        self.assertNotIn(str(self.tmp), result.stderr)

    def test_a_zero_minimum_of_repeats_is_refused(self):
        result = compare("diff", "--before", *self.files("before", self.before), "--after", *self.files("after", self.after), "--min-runs", "0")
        self.assertEqual(result.returncode, 2)

    def test_unreadable_input_is_refused(self):
        for content in ("", "not a timing line", '{"schema": 2, "rows": []}', '{"schema": 1, "skipped_records": 0, "rows": [{}]}'):
            (self.tmp / "bad").write_text(content)
            result = compare("diff", "--before", self.tmp / "bad", "--after", FIXTURES / "after.json", *MATCHED)
            self.assertEqual(result.returncode, 1, content)
            self.assertTrue(result.stderr.startswith("ci-compare: "), result.stderr)
        self.assertEqual(compare("diff", "--before", FIXTURES / "before.json").returncode, 2)


class RecordTests(unittest.TestCase):
    def test_record_keeps_output_and_status_and_notes_only_time(self):
        with tempfile.TemporaryDirectory() as temporary:
            timings = pathlib.Path(temporary) / "timings.tsv"
            code = "import sys; print(sys.stdin.read().upper(), end=''); sys.exit(7)"
            result = subprocess.run([sys.executable, str(SCRIPT), "record", "--file", str(timings), "--job", "unit", "--step", "test", "--", sys.executable, "-c", code], input="secret-input", capture_output=True, text=True, timeout=60)
            self.assertEqual((result.returncode, result.stdout), (7, "SECRET-INPUT"))
            missing = compare("record", "--file", timings, "--job", "unit", "--step", "test", "--", pathlib.Path(temporary) / "absent")
            self.assertEqual(missing.returncode, 127)
            lines = [line.split("\t") for line in timings.read_text().splitlines()]
            self.assertEqual([(line[0], line[1], line[3]) for line in lines], [("unit", "test", "7"), ("unit", "test", "127")])
            self.assertNotIn(code, timings.read_text())

    def test_a_cancelled_record_still_writes_its_row(self):
        with tempfile.TemporaryDirectory() as temporary:
            timings = pathlib.Path(temporary) / "timings.tsv"
            ready = pathlib.Path(temporary) / "ready"
            code = f"import pathlib, time; pathlib.Path({str(ready)!r}).write_text('x'); time.sleep(60)"
            process = subprocess.Popen([sys.executable, str(SCRIPT), "record", "--file", str(timings), "--job", "unit", "--step", "test", "--", sys.executable, "-c", code])
            for _ in range(200):
                if ready.exists():
                    break
                time.sleep(0.05)
            process.send_signal(signal.SIGTERM)
            self.assertEqual(process.wait(timeout=30), 143)
            self.assertEqual([line.split("\t")[::3] for line in timings.read_text().splitlines()], [["unit", "143"]])


if __name__ == "__main__":
    unittest.main()
