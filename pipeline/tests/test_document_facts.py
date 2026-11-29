import contextlib, glob, io, json, os, pathlib, re, sys, threading, unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import document_facts, extract, facts, present, review
from test_extract import SHA, X_RAYS, StepsTest, answer


class StepTest(StepsTest):
    def setUp(self):
        super().setUp()
        self.enterContext(contextlib.redirect_stdout(io.StringIO()))

    def test_writes_the_facts_the_versions_verifier_accepts(self):
        asked = []
        version = dict(groups=("imaging",), reader=("r", "high"), verifier=("v", "low"))

        def fake(task_dir, model, effort):
            asked.append((os.path.basename(task_dir), model, effort))
            for task in glob.glob(f"{task_dir}/*.md"):
                text = pathlib.Path(task).read_text()
                if os.path.basename(task).startswith("v-"):
                    reply = [{"id": n, "ok": True} for n in range(text.count('{"id": '))]
                else:
                    reply = ([answer(page=1, cost_kind="covered", amount="")] if "## Earlier answers" in text
                             else [answer(page=1), answer(page=1, amount="$5")])
                with open(task[:-3] + ".json", "w") as f:
                    json.dump(reply, f)

        with mock.patch.dict(document_facts.VERSIONS, {9: version}):
            document_facts.step(self.data, self.work, self.dir, fake, 9)
        rows = facts.read(self.data / "machine" / "document_facts.csv")
        self.assertEqual(sorted((r["cost_kind"], r["amount"], r["source"]) for r in rows),
                         [("copay", "$0-$40", "EOC"), ("covered", "", "EOC")])
        self.assertEqual(asked, [("read", "r", "high"), ("read", "r", "high"), ("check", "v", "low")])

    def test_a_version_names_the_groups_that_read_a_kind_about_one_benefit_and_its_note(self):
        dental = self.add_dental_details().name[:-3]
        covered = answer(benefit="dental.comprehensive", covered_by="supplemental", cost_kind="covered", amount="",
                         condition="teledentistry", page=2, quotes=["D9995 Teledentistry"])
        for kinds, read in (({}, False), ({"dental": {"DENTAL": "Kind note."}}, True)):
            prompts = {}

            def fake(task_dir, model, effort):
                for task in glob.glob(f"{task_dir}/*.md"):
                    name = os.path.basename(task)
                    prompts[f"{os.path.basename(task_dir)}/{name}"] = text = pathlib.Path(task).read_text()
                    reply = ([{"id": n, "ok": True} for n in range(text.count('{"id": '))] if name.startswith("v-")
                             else [] if ".retry" in name else [covered, dict(covered, quotes=["not on the page"])])
                    with open(task[:-3] + ".json", "w") as f:
                        json.dump(reply, f)

            version = dict(groups=("dental",), reader=("r", "high"), verifier=("v", "low"), kinds=kinds,
                           notes={"dental": "Group note."}, plan_notes={"dental": {"H1036-306-0": "Plan note."}})
            with mock.patch.dict(document_facts.VERSIONS, {9: version}):
                document_facts.step(self.data, self.work, self.dir, fake, 9)
            mine = {name: text for name, text in prompts.items() if dental in name}
            self.assertEqual(sorted(mine), [f"check/v-{dental}.md", f"read/{dental}.md", f"read/{dental}.retry.md"]
                             if read else [], kinds)
            self.assertEqual([n for n, t in mine.items() if "Kind note." not in t or "Group note." in t or "Plan note." in t], [])
            self.assertEqual([n for n, t in prompts.items() if n not in mine and "Group note." not in t], [])

    def test_a_versions_notes_reach_every_prompt(self):
        with open(self.data / "generated" / "documents_checked.csv", "w") as f:
            f.write(f"plan_ids,kind,sha256\nH1036-306-0;H1036-307-0,EOC,{SHA}\n")
        with open(self.data / "generated" / "plans.csv", "w") as f:
            f.write("plan_id,plan_name,organization\nH1036-306-0,Gold,Humana\nH1036-307-0,Silver,Humana\n")
        with open(self.work / "layout" / f"{SHA[:16]}.txt", "a") as f:
            f.write("=====PAGE 2=====\nThe list goes on.\n=====PAGE 0=====\nThe list starts.\n")
        prompts = {}

        def fake(task_dir, model, effort):
            for task in glob.glob(f"{task_dir}/*.md"):
                text = pathlib.Path(task).read_text()
                prompts[f"{os.path.basename(task_dir)}/{os.path.basename(task)}"] = text
                if os.path.basename(task).startswith("v-"):
                    items = json.loads(pathlib.Path(f"{task_dir}/items.json").read_text())
                    reply = [{"id": n, "ok": not c["decoy"]} for n, c in enumerate(items)]
                elif "## Facts already found" in text:
                    reply = [answer(page=1, network="out", amount="$0", quotes=["Outpatient X-rays $0"])] + (
                        [] if "## Earlier answers" in text else [answer(page=1, network="out", amount="$99")])
                else:
                    reply = [answer(page=1)] + ([] if "## Earlier answers" in text else [answer(page=1, amount="$99")])
                with open(task[:-3] + ".json", "w") as f:
                    json.dump(reply, f)

        version = dict(groups=("imaging",), reader=("r", "high"), verifier=("v", "low"), notes={"imaging": "Read this."},
                       check_notes={"imaging": "Check this."}, recheck_notes={"imaging": "Look again."},
                       check_after={"imaging": 1}, check_before={"imaging": 1}, recheck={"imaging": ("H1036-306-0",)},
                       recheck_plan_notes={"imaging": {"H1036-306-0": "Mind page 2.", "H1036-307-0": "Other plan."}},
                       plan_notes={"imaging": {"H1036-306-0": "Every reader.", "H1036-307-0": "Elsewhere."}})
        with mock.patch.dict(document_facts.VERSIONS, {9: version}):
            document_facts.step(self.data, self.work, self.dir, fake, 9)
        self.assertEqual({name.split("/")[0] for name in prompts}, {"read", "check", "reread", "recheck"})
        self.assertEqual({name.split("/")[0] for name in prompts if name.endswith(".retry.md")}, {"read", "reread"})
        expected = {"read": version["notes"], "check": review.checker_notes(version),
                    "reread": review.joined(version["notes"], version["recheck_notes"]), "recheck": review.second_notes(version)}
        self.assertEqual([name for name, text in prompts.items()
                          if facts.describe("imaging", expected[name.split("/")[0]]) not in text], [])
        checking = {name: name.split("/")[0] in ("check", "recheck") for name in prompts}
        second = {name: name.split("/")[0] in ("reread", "recheck") for name in prompts}
        self.assertEqual([name for name, text in prompts.items() if ("Check this." in text) != checking[name]], [])
        self.assertEqual([name for name, text in prompts.items() if ("Look again." in text) != second[name]], [])
        self.assertEqual([name for name, text in prompts.items() if ("Look again. Every reader. Mind page 2." in text) != second[name]], [])
        self.assertEqual([name for name, text in prompts.items() if "Every reader." not in text], [])
        self.assertEqual([name for name, text in prompts.items() if "Other plan." in text], [])
        # The first reader reads the whole document, which covers both plans.
        self.assertEqual([name for name, text in prompts.items() if "Elsewhere." in text], [f"read/{SHA[:16]}.md"])
        self.assertEqual([name for name, text in prompts.items() if ("=====PAGE 2=====" in text) != checking[name]], [])
        self.assertEqual([name for name, text in prompts.items() if ("=====PAGE 0=====" in text) != checking[name]], [])

    def test_a_versions_zero_groups_let_every_reading_price_zeros_in_words(self):
        text = "There is no copayment for X-rays."
        for sub in ("text", "layout"):
            (self.work / sub / f"{SHA[:16]}.txt").write_text(f"=====PAGE 1=====\n{text}\n")
        (self.work / "items" / f"{SHA[:16]}.json").write_text(json.dumps({"1": {"strs": [text], "lefts": [0]}}))
        free = answer(page=1, amount="$0", quotes=["no copayment for X-rays"])

        def fake(task_dir, model, effort):
            for task in glob.glob(f"{task_dir}/*.md"):
                text = pathlib.Path(task).read_text()
                if os.path.basename(task).startswith("v-"):
                    reply = [{"id": n, "ok": True} for n in range(text.count('{"id": '))]
                else:
                    reply = [dict(free, network="out")] if "## Facts already found" in text else [free]
                with open(task[:-3] + ".json", "w") as f:
                    json.dump(reply, f)
        for zero, networks in (((), []), (("imaging",), ["in", "out"])):
            version = dict(groups=("imaging",), reader=("r", "high"), verifier=("v", "low"), zero_groups=zero,
                           recheck={"imaging": ("H1036-306-0",)})
            with mock.patch.dict(document_facts.VERSIONS, {9: version}):
                document_facts.step(self.data, self.work, self.dir, fake, 9)
            self.assertEqual(sorted(r["network"] for r in facts.read(self.data / "machine" / "document_facts.csv")), networks, zero)

    def test_a_version_keeps_the_facts_of_the_version_it_inherits(self):
        """The parent reads $0-$40 for x-rays. The child reads a covered fact, and $5 where the parent read $0-$40."""
        asked = []

        def fake(task_dir, model, effort):
            asked.append((os.path.relpath(task_dir, self.dir), model))
            for task in glob.glob(f"{task_dir}/*.md"):
                text = pathlib.Path(task).read_text()
                reply = ([{"id": n, "ok": True} for n in range(text.count('{"id": '))] if os.path.basename(task).startswith("v-")
                         else [answer(page=1)] if model == "parent" else
                         [answer(page=1, amount="$5", quotes=["X-rays $5 copay"]), answer(page=1, cost_kind="covered", amount="")])
                with open(task[:-3] + ".json", "w") as f:
                    json.dump(reply, f)

        parent = dict(groups=("imaging",), reader=("parent", "high"), verifier=("v", "low"))
        child = dict(parent, groups=("imaging", "dental"), reader=("child", "high"), inherits=8)
        for sub in ("text", "layout"):
            (self.work / sub / f"{SHA[:16]}.txt").write_text(f"=====PAGE 1=====\n{X_RAYS}\nX-rays $5 copay\n")
        (self.work / "items" / f"{SHA[:16]}.json").write_text(json.dumps({"1": {"strs": [X_RAYS, "X-rays $5 copay"], "lefts": [0, 0]}}))
        with mock.patch.dict(document_facts.VERSIONS, {8: parent, 9: child}):
            document_facts.step(self.data, self.work, self.dir, fake, 9)
        rows = facts.read(self.data / "machine" / "document_facts.csv")
        self.assertEqual(sorted((r["cost_kind"], r["amount"]) for r in rows), [("copay", "$0-$40"), ("covered", "")])
        self.assertIn(("inherited/imaging/read", "parent"), asked)
        self.assertNotIn(("inherited/dental/read", "parent"), asked)

    def test_a_version_can_read_a_group_fresh_instead_of_inheriting_it(self):
        def fake(task_dir, model, effort):
            for task in glob.glob(f"{task_dir}/*.md"):
                text = pathlib.Path(task).read_text()
                reply = ([{"id": n, "ok": True} for n in range(text.count('{"id": '))] if os.path.basename(task).startswith("v-")
                         else [answer(page=1)] if model == "parent" else [answer(page=1, amount="$5", quotes=["X-rays $5 copay"])])
                with open(task[:-3] + ".json", "w") as f:
                    json.dump(reply, f)

        parent = dict(groups=("imaging",), reader=("parent", "high"), verifier=("v", "low"))
        child = dict(parent, reader=("child", "high"), inherits=8, fresh=("imaging",))
        for sub in ("text", "layout"):
            (self.work / sub / f"{SHA[:16]}.txt").write_text(f"=====PAGE 1=====\n{X_RAYS}\nX-rays $5 copay\n")
        (self.work / "items" / f"{SHA[:16]}.json").write_text(json.dumps({"1": {"strs": [X_RAYS, "X-rays $5 copay"], "lefts": [0, 0]}}))
        with mock.patch.dict(document_facts.VERSIONS, {8: parent, 9: child}):
            document_facts.step(self.data, self.work, self.dir, fake, 9)
        self.assertEqual([r["amount"] for r in facts.read(self.data / "machine" / "document_facts.csv")], ["$5"])

    def test_a_version_cannot_inherit_a_version_that_inherits(self):
        version = dict(groups=("imaging",), reader=("r", "high"), verifier=("v", "low"))
        with mock.patch.dict(document_facts.VERSIONS, {7: version, 8: dict(version, inherits=7), 9: dict(version, inherits=8)}), \
                self.assertRaises(ValueError):
            document_facts.step(self.data, self.work, self.dir, lambda *a: None, 9)

    def test_a_merge_prices_version_keeps_answers_that_differ_in_unit(self):
        def fake(task_dir, model, effort):
            for task in glob.glob(f"{task_dir}/*.md"):
                text = pathlib.Path(task).read_text()
                reply = ([{"id": n, "ok": True} for n in range(text.count('{"id": '))] if os.path.basename(task).startswith("v-")
                         else [answer(page=1, unit="per visit"), answer(page=1, unit="per exam")])
                with open(task[:-3] + ".json", "w") as f:
                    json.dump(reply, f)

        for more, count in ((dict(merge_limits=("imaging",)), 0), (dict(merge_prices=("imaging",)), 1)):
            version = dict(groups=("imaging",), reader=("r", "high"), verifier=("v", "low"), **more)
            with mock.patch.dict(document_facts.VERSIONS, {9: version}):
                document_facts.step(self.data, self.work, self.dir, fake, 9)
            self.assertEqual(len(facts.read(self.data / "machine" / "document_facts.csv")), count, more)

    def test_a_merge_version_keeps_answers_that_differ_only_in_notes(self):
        def fake(task_dir, model, effort):
            for task in glob.glob(f"{task_dir}/*.md"):
                text = pathlib.Path(task).read_text()
                reply = ([{"id": n, "ok": True} for n in range(text.count('{"id": '))] if os.path.basename(task).startswith("v-")
                         else [answer(page=1, note="a"), answer(page=1, note="b")])
                with open(task[:-3] + ".json", "w") as f:
                    json.dump(reply, f)

        for more, count in ((dict(merge=False), 0), (dict(merge=True), 1), (dict(merge_limits=("imaging",)), 1),
                            (dict(merge_limits=("dental",)), 0)):
            version = dict(groups=("imaging",), reader=("r", "high"), verifier=("v", "low"), **more)
            with mock.patch.dict(document_facts.VERSIONS, {9: version}):
                document_facts.step(self.data, self.work, self.dir, fake, 9)
            self.assertEqual(len(facts.read(self.data / "machine" / "document_facts.csv")), count, more)

    def test_a_second_reader_adds_new_facts_for_the_plans_it_rechecks(self):
        with open(self.data / "generated" / "documents_checked.csv", "w") as f:
            f.write(f"plan_ids,kind,sha256\nH1036-306-0;H1036-307-0,EOC,{SHA}\n")
        with open(self.data / "generated" / "plans.csv", "w") as f:
            f.write("plan_id,plan_name,organization\nH1036-306-0,Gold,Humana\nH1036-307-0,Silver,Humana\n")
        asked, rechecked = [], []
        version = dict(groups=("imaging",), reader=("r", "high"), verifier=("v", "low"),
                       recheck={"imaging": ("H1036-306-0",)})

        def fake(task_dir, model, effort):
            asked.append(os.path.basename(task_dir))
            if asked[-1] == "recheck":
                rechecked.extend(json.loads(pathlib.Path(f"{task_dir}/items.json").read_text()))
            for task in glob.glob(f"{task_dir}/*.md"):
                text = pathlib.Path(task).read_text()
                if os.path.basename(task).startswith("v-"):
                    items = json.loads(pathlib.Path(f"{task_dir}/items.json").read_text())
                    reply = [{"id": n, "ok": not c["decoy"]} for n, c in enumerate(items)]
                elif "## Facts already found" in text:
                    reply = [answer(page=1), answer(page=1, amount="$5"), answer(page=1, network="out", amount="$0", quotes=["Outpatient X-rays $0"]),
                             answer(page=1, plan_id="H1036-307-0", network="out", amount="$0", quotes=["Outpatient X-rays $0"])]
                else:
                    reply = [answer(page=1), answer(page=1, plan_id="H1036-307-0")]
                with open(task[:-3] + ".json", "w") as f:
                    json.dump(reply, f)

        with mock.patch.dict(document_facts.VERSIONS, {9: version}):
            document_facts.step(self.data, self.work, self.dir, fake, 9)
        rows = facts.read(self.data / "machine" / "document_facts.csv")
        self.assertEqual(sorted((r["plan_id"], r["network"], r["amount"]) for r in rows),
                         [("H1036-306-0", "in", "$0-$40"), ("H1036-306-0", "out", "$0"),
                          ("H1036-307-0", "in", "$0-$40")])
        self.assertEqual(asked, ["read", "read", "check", "reread", "reread", "recheck"])
        with open(self.dir / "imaging/reread" / extract.OUTCOMES) as f:
            self.assertEqual([o.get("skipped") for o in json.load(f)][:4],
                             [document_facts.FOUND_BEFORE, None, None, document_facts.NOT_RECHECKED])
        self.assertEqual([c["network"] for c in rechecked if not c["decoy"]], ["out"])
        self.assertTrue(any(c["decoy"] for c in rechecked))

    def test_writes_the_facts_the_reviewer_keeps(self):
        def fake(task_dir, model, effort):
            for task in glob.glob(f"{task_dir}/*.md"):
                text = pathlib.Path(task).read_text()
                reply = ([{"id": n, "ok": True} for n in range(text.count('{"id": '))] if os.path.basename(task).startswith("v-")
                         else [] if "## Earlier answers" in text else [answer(page=1), answer(page=1, amount="$5")])
                with open(task[:-3] + ".json", "w") as f:
                    json.dump(reply, f)

        def gate(data, texts, work, answer_, rows, v, present_version):
            self.assertEqual(present_version, 2)
            return rows[:0]

        version = dict(groups=("imaging",), reader=("r", "high"), verifier=("v", "low"), reviewer=("m", "e"))
        with mock.patch.dict(document_facts.VERSIONS, {9: version}), \
                mock.patch.object(review, "gate", gate):
            document_facts.step(self.data, self.work, self.dir, fake, 9, present_version=2)
            self.assertEqual(facts.read(self.data / "machine" / "document_facts.csv"), [])
            document_facts.step(self.data, self.work, self.dir, fake, 9, reviewed=False)
            self.assertEqual(len(facts.read(self.data / "machine" / "document_facts.csv")), 1)

    def test_clears_the_outcomes_of_an_earlier_run(self):
        def fake(task_dir, model, effort):
            for task in glob.glob(f"{task_dir}/*.md"):
                with open(task[:-3] + ".json", "w") as f:
                    json.dump([], f)

        for groups in (("imaging", "ambulance"), ("imaging",)):
            with mock.patch.dict(document_facts.VERSIONS, {9: dict(groups=groups, reader=("r", "high"), verifier=("v", "low"))}):
                document_facts.step(self.data, self.work, self.dir, fake, 9)
        self.assertEqual(os.listdir(self.dir), ["imaging"])

    def test_groups_run_at_the_same_time(self):
        both_reading = threading.Barrier(2, timeout=10)

        def fake(task_dir, model, effort):
            if task_dir.endswith("read"):
                both_reading.wait()
            for task in glob.glob(f"{task_dir}/*.md"):
                with open(task[:-3] + ".json", "w") as f:
                    json.dump([], f)

        version = dict(groups=("imaging", "ambulance"), reader=("r", "high"), verifier=("v", "low"))
        with mock.patch.dict(document_facts.VERSIONS, {9: version}):
            document_facts.step(self.data, self.work, self.dir, fake, 9)

    def test_version_3_adds_ambulance_with_the_same_models(self):
        self.assertEqual(document_facts.VERSIONS[3], dict(document_facts.VERSIONS[1], groups=("imaging", "ambulance")))

    def test_version_4_adds_surgery_with_the_same_models(self):
        self.assertEqual(document_facts.VERSIONS[4],
                         dict(document_facts.VERSIONS[1], groups=("imaging", "ambulance", "surgery")))

    def test_version_6_adds_tests_visits_rehab_and_inpatient(self):
        self.assertEqual(document_facts.VERSIONS[6], dict(document_facts.VERSIONS[4], groups=document_facts.VERSIONS[4]["groups"]
                                                          + ("tests", "visits", "rehab", "inpatient")))

    def test_version_7_adds_part_b_deductible_dental_and_extras(self):
        self.assertEqual(document_facts.VERSIONS[7], dict(document_facts.VERSIONS[6], groups=document_facts.VERSIONS[6]["groups"]
                                                          + ("giveback", "part_b_drugs", "medical_deductible", "dental", "extras")))

    def test_version_8_is_7_without_dental(self):
        self.assertEqual(document_facts.VERSIONS[8], dict(document_facts.VERSIONS[7], groups=tuple(
            g for g in document_facts.VERSIONS[7]["groups"] if g != "dental")))

    def test_version_14_rechecks_hearing_for_plans_with_no_routine_exam_price(self):
        v13, v14 = document_facts.VERSIONS[13], document_facts.VERSIONS[14]
        self.assertEqual(dict(v14, recheck=v13["recheck"]), v13)
        self.assertIn("H6815-038-0", v14["recheck"]["hearing"])
        self.assertIn("H9003-009-0", v14["recheck"]["hearing"])

    def test_version_15_merges_answers_that_differ_only_in_quotes(self):
        self.assertEqual(document_facts.VERSIONS[15], dict(document_facts.VERSIONS[14], merge=True))

    def test_version_16_reads_the_moop_and_part_d_deductible(self):
        v15 = document_facts.VERSIONS[15]
        self.assertEqual(document_facts.VERSIONS[16], dict(v15, groups=v15["groups"] + ("moop", "part_d_deductible")))

    def test_version_17_notes_how_to_read_dental_and_emergency_networks(self):
        v16, v17 = document_facts.VERSIONS[16], document_facts.VERSIONS[17]
        self.assertEqual(dict(v17, notes=None, review_cap=None), dict(v16, notes=None, review_cap=None))
        self.assertEqual(set(v17["notes"]), {"dental", "emergency"})

    def test_version_18_merges_dental_limits_and_notes_how_to_check_reimbursement(self):
        v17, v18 = document_facts.VERSIONS[17], document_facts.VERSIONS[18]
        self.assertEqual(dict(v18, merge_limits=None, check_notes=None), dict(v17, merge_limits=None, check_notes=None))
        self.assertEqual((v18["merge_limits"], set(v18["check_notes"])), (("dental",), {"dental"}))

    def test_version_19_shows_dental_checkers_the_next_page(self):
        v18, v19 = document_facts.VERSIONS[18], document_facts.VERSIONS[19]
        self.assertEqual(dict(v19, check_after=None), dict(v18, check_after=None))
        self.assertEqual(v19["check_after"], {"dental": 1})

    def test_version_20_takes_a_second_look_at_the_cells_readers_left_short(self):
        v19, v20 = document_facts.VERSIONS[19], document_facts.VERSIONS[20]
        more = ("zero_groups", "check_before", "recheck_notes", "recheck")
        self.assertEqual(dict(v20, **dict.fromkeys(more)), dict(v19, **dict.fromkeys(more)))
        self.assertEqual(v20["zero_groups"], extract.ZERO_GROUPS + ("part_d_deductible", "plan_premium"))
        self.assertEqual(v20["check_before"], {"hearing": 1})
        self.assertEqual(v20["recheck"], v19["recheck"] | {"plan_premium": ("H3817-010-0",),
                                                            "emergency": v19["recheck"]["emergency"] + ("H5439-019-0",)})
        self.assertEqual(set(v20["recheck_notes"]), {"plan_premium", "emergency", "tests", "surgery"})
        self.assertLessEqual(set(v20["recheck_notes"]), set(v20["recheck"]))

    def test_version_21_adds_second_look_notes_for_hearing_tests_ambulance_and_care_abroad(self):
        v20, v21 = document_facts.VERSIONS[20], document_facts.VERSIONS[21]
        self.assertEqual(dict(v21, recheck_notes=None, recheck=None), dict(v20, recheck_notes=None, recheck=None))
        self.assertEqual(v21["recheck"], v20["recheck"] | {"ambulance": ("H9003-001-0", "H9003-006-0", "H9003-009-0")})
        notes = v21["recheck_notes"]
        self.assertEqual({g: n for g, n in notes.items() if n != v20["recheck_notes"].get(g)}.keys(),
                         {"hearing", "tests", "emergency", "ambulance"})
        self.assertTrue(all(notes[g].startswith(v20["recheck_notes"][g]) for g in ("tests", "emergency")))
        self.assertLessEqual(set(notes), set(v21["recheck"]))

    def test_version_22_says_a_hearing_price_list_can_cross_a_page_break(self):
        v21, v22 = document_facts.VERSIONS[21], document_facts.VERSIONS[22]
        self.assertEqual(dict(v22, recheck_notes=None), dict(v21, recheck_notes=None))
        notes = v22["recheck_notes"]
        self.assertEqual({g for g in notes if notes[g] != v21["recheck_notes"][g]}, {"hearing"})
        self.assertTrue(notes["hearing"].startswith(v21["recheck_notes"]["hearing"]))
        self.assertIn("Value plan members", notes["hearing"])

    def test_version_23_gives_22s_hearing_note_to_kaisers_value_plan_only(self):
        v21, v22, v23 = (document_facts.VERSIONS[v] for v in (21, 22, 23))
        self.assertEqual(dict(v23, recheck_plan_notes=None, targets=None), dict(v21, recheck_plan_notes=None, targets=None))
        note = v23["recheck_plan_notes"]["hearing"]["H9003-009-0"]
        self.assertEqual(v22["recheck_notes"]["hearing"], v21["recheck_notes"]["hearing"] + " " + note)
        self.assertEqual(v23["recheck_plan_notes"], {"hearing": {"H9003-009-0": note}})
        self.assertEqual(v23["targets"], {"hearing": ("H9003-009-0",)})

    def test_version_24_inherits_23_and_merges_hearing_dental_and_vision_prices(self):
        self.assertEqual(document_facts.VERSIONS[24], dict(document_facts.VERSIONS[23], inherits=23,
                                                           merge_prices=("hearing", "dental", "vision"),
                                                           targets=document_facts.VERSIONS[24]["targets"]))

    def test_version_25_adds_dental_notes_for_three_plans(self):
        v24, v25 = document_facts.VERSIONS[24], document_facts.VERSIONS[25]
        self.assertEqual(dict(v25, recheck_plan_notes=None, targets=None), dict(v24, recheck_plan_notes=None, targets=None))
        notes = v25["recheck_plan_notes"]
        self.assertEqual(dict(notes, dental=None), dict(v24["recheck_plan_notes"], dental=None))
        self.assertEqual(set(notes["dental"]), set(v25["targets"]["dental"]))
        self.assertIn("`0% or 50%`", notes["dental"]["H1036-306-0"])
        self.assertIn("`0% or 30%`", notes["dental"]["H5216-427-2"])
        self.assertIn("`dental.preventive` coinsurance 0%", notes["dental"]["H7199-002-0"])
        self.assertLessEqual(set(notes["dental"]), set(v25["recheck"]["dental"]))

    def test_version_26_shows_two_humana_readers_the_code_table_pages_and_takes_reimbursements(self):
        v25, v26 = document_facts.VERSIONS[25], document_facts.VERSIONS[26]
        self.assertEqual(dict(v26, recheck_plan_after=None, recheck_reimburses=None), dict(v25, recheck_plan_after=None, recheck_reimburses=None))
        self.assertEqual(v26["recheck_plan_after"], {"dental": {"H1036-306-0": 2, "H5216-427-2": 3}})
        self.assertEqual(v26["recheck_reimburses"], ("dental",))

    def test_version_27_asks_readers_to_count_tier_6_in_the_tiers_a_drug_deductible_skips(self):
        v26, v27 = document_facts.VERSIONS[26], document_facts.VERSIONS[27]
        self.assertEqual(dict(v27, notes=None, targets=None), dict(v26, notes=None, targets=None))
        self.assertEqual(v27["notes"], v26["notes"] | {"part_d_deductible": document_facts.EVERY_TIER})
        self.assertIn("tier 6", document_facts.EVERY_TIER)
        self.assertEqual(list(v27["targets"]), ["part_d_deductible"])
        self.assertEqual(len(v27["targets"]["part_d_deductible"]), 32)

    def test_version_28_shows_drug_deductible_readers_and_checkers_the_pages_that_list_tier_6(self):
        v27, v28 = document_facts.VERSIONS[27], document_facts.VERSIONS[28]
        self.assertEqual(dict(v28, find=None, check_after=None, fresh=None), dict(v27, find=None, check_after=None, fresh=None))
        self.assertEqual(v28["fresh"], ("part_d_deductible",))
        pages = {1: "Tier 6 - Select Care Drugs", 2: "Cost-Sharing Tier 6 – Select", 3: "Tier 6 (Select Care Drugs)",
                 4: "Tier 16 - Specialty", 5: "Cost Sharing Tier 6    $0", 6: "Tier 5 - Specialty", 7: "Stier 6 - x"}
        self.assertEqual(sorted(extract.relevant(pages, "part_d_deductible", v28["find"]["part_d_deductible"])), [1, 2, 3])
        self.assertEqual(v28["check_after"], v27["check_after"] | {"part_d_deductible": 1})

    def test_version_29_tells_every_tests_reader_of_one_wellcare_plan_that_its_ekg_row_prices_imaging(self):
        v28, v29 = document_facts.VERSIONS[28], document_facts.VERSIONS[29]
        changed = dict(plan_notes=None, fresh=None, targets=None)
        self.assertEqual(dict(v29, **changed), dict(v28, **changed))
        self.assertEqual(list(v29["plan_notes"]), ["tests"])
        self.assertEqual(list(v29["plan_notes"]["tests"]), ["H6815-038-0"])
        self.assertIn("EKGs", v29["plan_notes"]["tests"]["H6815-038-0"])
        self.assertEqual(v29["fresh"], ("part_d_deductible", "tests"))
        self.assertEqual(v29["targets"], {"tests": ("H6815-038-0",)})

    def test_version_30_points_readers_to_comprehensive_dental_and_spirometry_prices_they_missed(self):
        v29, v30 = document_facts.VERSIONS[29], document_facts.VERSIONS[30]
        changed = dict(plan_notes=None, recheck_plan_notes=None, recheck_plan_after=None, targets=None)
        self.assertEqual(dict(v30, **changed), dict(v29, **changed))
        notes = v30["recheck_plan_notes"]
        self.assertEqual(dict(notes, dental=None), dict(v29["recheck_plan_notes"], dental=None))
        dental = notes["dental"]
        self.assertEqual(dict(dental, **{"H5216-455-0": None, "H1372-003-0": None}),
                         dict(v29["recheck_plan_notes"]["dental"], **{"H5216-455-0": None, "H1372-003-0": None}))
        self.assertIn("`dental.comprehensive` coinsurance 0%", dental["H5216-455-0"])
        self.assertIn("`dental.comprehensive` copay $0", dental["H1372-003-0"])
        self.assertEqual(v30["recheck_plan_after"]["dental"],
                         v29["recheck_plan_after"]["dental"] | {"H5216-455-0": 3})
        tests = v30["plan_notes"]["tests"]
        wellcare = ("H6815-038-0", "H5439-019-0", "H5439-010-0")
        self.assertEqual(tuple(tests), wellcare)
        self.assertTrue(all("`tests.diagnostic`" in tests[p] and "Spirometry" in tests[p] for p in wellcare))
        self.assertIn(document_facts.WELLCARE_EKG, tests["H6815-038-0"])
        self.assertEqual(v30["targets"], {"dental": ("H5216-455-0", "H1372-003-0"), "tests": wellcare})
        self.assertLessEqual({"H5216-455-0", "H1372-003-0"}, set(v30["recheck"]["dental"]))

    def test_version_31_points_one_wellcare_reader_to_its_in_network_price_for_other_tests(self):
        v30, v31 = document_facts.VERSIONS[30], document_facts.VERSIONS[31]
        self.assertEqual(dict(v31, plan_notes=None), dict(v30, plan_notes=None))
        tests = v31["plan_notes"]["tests"]
        self.assertEqual(dict(tests, **{"H5439-019-0": None}), dict(v30["plan_notes"]["tests"], **{"H5439-019-0": None}))
        self.assertIn(document_facts.SPIROMETRY, tests["H5439-019-0"])
        self.assertIn("`tests.diagnostic` coinsurance 20% fact with no `condition`", tests["H5439-019-0"])

    def test_version_32_reads_programs_and_some_plans_dental_frequencies(self):
        v31, v32 = document_facts.VERSIONS[31], document_facts.VERSIONS[32]
        changed = ("notes", "find", "plan_notes", "targets")
        self.assertEqual({k: v for k, v in v32.items() if k not in changed}, {k: v for k, v in v31.items() if k not in changed})
        self.assertEqual(v32["notes"], v31["notes"] | {"other_supplemental": document_facts.PROGRAMS})
        find = [re.compile(p, re.I) for p in v32["find"]["other_supplemental"]]
        for page in ("My Wellcare Rewards", "the Go365 program", "Earn rewards for healthy activities",
                     "24-hour nurse line", "Nurse Advice Line", "speak with an advice nurse", "a social support platform"):
            self.assertTrue(any(p.search(page) for p in find), page)
        for page in ("does not reward practitioners for issuing denials", "ExtraBucks® Rewards", "psychosocial support"):
            self.assertFalse(any(p.search(page) for p in find), page)
        self.assertEqual(dict(v32["find"], other_supplemental=None), dict(v31["find"], other_supplemental=None))
        self.assertEqual(dict(v32["plan_notes"], dental=None), dict(v31["plan_notes"], dental=None))
        self.assertEqual(set(v32["plan_notes"]["dental"].values()), {document_facts.DENTAL_FREQUENCIES})
        self.assertEqual(set(v32["targets"]), {"other_supplemental", "dental"})

    def test_version_32_frequencies_of_services_on_one_page_are_different_facts(self):
        self.assertIn("the service in `condition`", document_facts.DENTAL_FREQUENCIES)

        def limit(service, amount):
            row = dict.fromkeys(facts.COLUMNS, "") | dict(
                plan_id="H1", benefit="dental.preventive", setting="any", network="in", condition=service,
                covered_by="supplemental", cost_kind="visit_limit", amount=amount, limit="per year", source="EOC",
                doc_sha=SHA, page="3")
            return row | {"fact_id": facts.fact_id(row)}
        self.assertEqual(facts.conflicts([limit("oral exams", "2"), limit("cleanings", "2"), limit("bitewing X-rays", "1")]),
                         [])

    def test_version_33_reads_hearing_details_for_every_plan_with_hearing_benefits(self):
        v32, v33 = document_facts.VERSIONS[32], document_facts.VERSIONS[33]
        self.assertEqual(dict(v33, notes=None, targets=None), dict(v32, notes=None, targets=None))
        self.assertEqual(v33["notes"], v32["notes"] | {"hearing": document_facts.HEARING_DETAILS})
        self.assertEqual(v33["targets"], {"hearing": document_facts.EVERY_PLAN})
        self.assertEqual(len(set(document_facts.EVERY_PLAN)), 39)

    def test_version_33_hearing_details_are_valid_facts_with_different_identities(self):
        def detail(benefit, condition, cost_kind, amount="", limit=""):
            row = dict.fromkeys(facts.COLUMNS, "") | dict(
                plan_id="H1036-153-0", benefit=benefit, setting="any", network="in", condition=condition,
                covered_by="supplemental", cost_kind=cost_kind, amount=amount, limit=limit, source="EOC",
                doc_sha=SHA, page="3", quotes='["q"]')
            return row | {"fact_id": facts.fact_id(row)}
        details = [detail("hearing.exam", "fitting/evaluation", "copay", "$0"),
                   detail("hearing.exam", "fitting/evaluation", "visit_limit", "1", "per year"),
                   detail("hearing.exam", "follow-up visits", "covered", limit="the first year"),
                   detail("hearing.aids", "trial period", "covered", limit="60 days"),
                   detail("hearing.aids", "warranty", "covered", limit="3 years"),
                   detail("hearing.aids", "batteries", "covered", limit="80 batteries per aid")]
        self.assertEqual([facts.check(f) for f in details], [[]] * len(details))
        self.assertEqual(facts.conflicts(details), [])
        for words in ("`condition`", "`fitting/evaluation`", "`follow-up visits`", "`trial period`", "`warranty`",
                      "`batteries`", "`covered` fact when the page gives no count"):
            self.assertIn(words, document_facts.HEARING_DETAILS)

    def test_version_34_reads_allowance_network_and_dental_maximum_details_for_every_plan(self):
        v33, v34 = document_facts.VERSIONS[33], document_facts.VERSIONS[34]
        self.assertEqual(dict(v34, notes=None, targets=None), dict(v33, notes=None, targets=None))
        self.assertEqual(dict(v34["notes"], otc=None, vision=None, dental=None),
                         dict(v33["notes"], otc=None, vision=None, dental=None))
        self.assertTrue(v34["notes"]["dental"].startswith(v33["notes"]["dental"]))
        for group, words in (("otc", ("fact for `otc` with `condition` `rollover`", "`also pays for`")),
                             ("vision", ("one `vision` `covered` fact with `condition` `provider network`",
                                         "`condition` `glasses`", "fact for `vision.eyewear` with `condition` `rollover`")),
                             ("dental", ("one `dental` `covered` fact with `condition` `provider network`",
                                         "`no annual maximum`", "fact for `dental` with `condition` `rollover`"))):
            for word in words:
                self.assertIn(word, v34["notes"][group])
        self.assertEqual(v34["targets"], dict.fromkeys(("otc", "vision", "dental"), document_facts.EVERY_PLAN))

    def test_version_35_reads_medical_alerts_and_national_networks_for_plans_whose_documents_mention_them(self):
        v34, v35 = document_facts.VERSIONS[34], document_facts.VERSIONS[35]
        self.assertEqual(dict(v35, plan_notes=None, find=None, targets=None),
                         dict(v34, plan_notes=None, find=None, targets=None))
        self.assertEqual(dict(v35["plan_notes"], other_supplemental=None), dict(v34["plan_notes"], other_supplemental=None))
        plans = v35["targets"]["other_supplemental"]
        self.assertEqual(set(v35["plan_notes"]["other_supplemental"]), set(plans))
        for note in v35["plan_notes"]["other_supplemental"].values():
            for word in ("personal emergency response system", "A discount on one is not a fact",
                         "in-network costs at network providers across the country"):
                self.assertIn(word, note)
        self.assertEqual(dict(v35["find"], other_supplemental=None), dict(v34["find"], other_supplemental=None))
        for text in ("Personal emergency response system (PERS)", "wearable medical alert",
                     "UnitedHealthcare® Medicare National Network", "The PPO national network gives you"):
            self.assertTrue(any(re.search(p, text, re.I) for p in v35["find"]["other_supplemental"]), text)
        self.assertFalse(any(re.search(p, "a national network of gyms", re.I) for p in v35["find"]["other_supplemental"]))
        self.assertEqual(set(v35["targets"]), {"other_supplemental"})
        self.assertLessEqual(set(plans), set(document_facts.EVERY_PLAN))

    def test_version_36_points_second_readers_of_its_targets_to_facts_they_missed(self):
        v35, v36 = document_facts.VERSIONS[35], document_facts.VERSIONS[36]
        changed = dict(recheck=None, recheck_plan_notes=None, recheck_zero=None, targets=None)
        self.assertEqual(dict(v36, **changed), dict(v35, **changed))
        self.assertEqual(v36["recheck_zero"], ("dental",))
        for group, plans in v36["targets"].items():
            self.assertLessEqual(set(plans), set(v36["recheck"][group]), group)
            self.assertEqual(set(v36["recheck_plan_notes"][group]) - set(v35["recheck_plan_notes"].get(group, {})),
                             set(plans) - set(v35["recheck_plan_notes"].get(group, {})), group)
        for group, notes in v35["recheck_plan_notes"].items():
            self.assertEqual({p: n for p, n in v36["recheck_plan_notes"][group].items() if p not in v36["targets"].get(group, ())},
                             {p: n for p, n in notes.items() if p not in v36["targets"].get(group, ())}, group)
        self.assertEqual({g: plans for g, plans in v36["recheck"].items() if g not in v36["targets"]},
                         {g: plans for g, plans in v35["recheck"].items() if g not in v36["targets"]})
        self.assertIn("There is no coinsurance or copayment", v36["recheck_plan_notes"]["dental"]["H1372-003-0"])

    def test_version_41_points_second_dental_readers_to_what_a_plans_dental_notes_name(self):
        v40, v41 = document_facts.VERSIONS[40], document_facts.VERSIONS[41]
        changed = dict(recheck=None, recheck_plan_notes=None, targets=None)
        self.assertEqual(dict(v41, **changed), dict(v40, **changed))
        targets = v41["targets"]["dental"]
        self.assertEqual(set(v41["targets"]), {"dental"})
        self.assertLessEqual(set(targets), set(v41["recheck"]["dental"]))
        self.assertEqual(dict(v41["recheck"], dental=None), dict(v40["recheck"], dental=None))
        self.assertEqual(dict(v41["recheck_plan_notes"], dental=None), dict(v40["recheck_plan_notes"], dental=None))
        notes, earlier = v41["recheck_plan_notes"]["dental"], v40["recheck_plan_notes"]["dental"]
        self.assertEqual({p: n for p, n in notes.items() if p not in targets}, {p: n for p, n in earlier.items() if p not in targets})
        for plan_id in targets:
            self.assertTrue(notes[plan_id].startswith(earlier.get(plan_id, "")), plan_id)
        for condition, plan_id in (("replaces included dental", "H2406-070-0"), ("outside deductible and maximum", "H9003-001-0"),
                                   ("any licensed dentist", "H2923-001-0")):
            self.assertIn(f"`{condition}`", notes[plan_id])

    def test_version_40_shows_the_reviewer_the_dental_benefit_details_note(self):
        self.assertEqual(document_facts.VERSIONS[40], dict(document_facts.VERSIONS[39], reviewer_sees_kinds=True))

    def test_version_38_points_one_vision_reader_to_the_evidence_of_coverage(self):
        v37, v38 = document_facts.VERSIONS[37], document_facts.VERSIONS[38]
        changed = dict(recheck_plan_notes=None, targets=None)
        self.assertEqual(dict(v38, **changed), dict(v37, **changed))
        self.assertEqual(v38["targets"], {"vision": ("H5216-428-2",)})
        self.assertEqual(dict(v38["recheck_plan_notes"], vision=None), dict(v37["recheck_plan_notes"], vision=None))
        self.assertIn("Page 85 of the Evidence of Coverage", v38["recheck_plan_notes"]["vision"]["H5216-428-2"])

    def test_version_37_points_second_readers_to_hearing_and_dental_details(self):
        v36, v37 = document_facts.VERSIONS[36], document_facts.VERSIONS[37]
        changed = dict(recheck=None, recheck_plan_notes=None, recheck_zero=None, recheck_no_cost=None, targets=None)
        self.assertEqual(dict(v37, **changed), dict(v36, **changed))
        self.assertEqual(v37["recheck_zero"], ("dental", "other_supplemental"))
        self.assertIs(v37["recheck_no_cost"], extract.NO_COST_37)
        for group, plans in v37["targets"].items():
            self.assertLessEqual(set(plans), set(v37["recheck"][group]), group)
            self.assertLessEqual(set(plans), set(v37["recheck_plan_notes"][group]), group)
        self.assertEqual(dict(v37["recheck"], dental=None), dict(v36["recheck"], dental=None))
        self.assertEqual(v37["recheck"]["dental"][:len(v36["recheck"]["dental"])], v36["recheck"]["dental"])
        for group, notes in v36["recheck_plan_notes"].items():
            kept = {p: n for p, n in notes.items() if p not in v37["targets"].get(group, ())}
            self.assertEqual({p: v37["recheck_plan_notes"][group][p] for p in kept}, kept, group)
        self.assertTrue(v37["recheck_plan_notes"]["dental"]["H7199-002-0"].startswith(
            v36["recheck_plan_notes"]["dental"]["H7199-002-0"]))
        self.assertIn("`condition` `rechargeable`", v37["recheck_plan_notes"]["hearing"]["H2923-009-0"])
        self.assertIn("`condition` `excludes`", v37["recheck_plan_notes"]["dental"]["H6815-038-0"])

    def test_a_second_reader_may_state_0_in_words_as_its_version_says(self):
        page = "There is no coinsurance or copayment for X-rays, and fluoride is at no cost to you."
        for sub in ("text", "layout"):
            with open(self.work / sub / f"{SHA[:16]}.txt", "a") as f:
                f.write(f"=====PAGE 2=====\n{page}\n")
        items = self.work / "items" / f"{SHA[:16]}.json"
        items.write_text(json.dumps(json.loads(items.read_text()) | {"2": {"strs": [page], "lefts": [0]}}))
        free = answer(page=2, network="out", amount="$0", quotes=["There is no coinsurance or copayment for X-rays"])
        fluoride = answer(page=2, network="out", setting="office", amount="$0", quotes=["fluoride is at no cost to you"])

        def fake(task_dir, model, effort):
            for task in glob.glob(f"{task_dir}/*.md"):
                if os.path.basename(task).startswith("v-"):
                    items = json.loads(pathlib.Path(f"{task_dir}/items.json").read_text())
                    reply = [{"id": n, "ok": not c["decoy"]} for n, c in enumerate(items)]
                else:
                    reply = [free, fluoride, answer(page=1)]
                with open(task[:-3] + ".json", "w") as f:
                    json.dump(reply, f)

        version = dict(groups=("imaging",), reader=("r", "high"), verifier=("v", "low"), recheck={"imaging": ("H1036-306-0",)})
        in_words = dict(recheck_zero=("imaging",), recheck_no_cost=extract.NO_COST_37)
        for more, found in ((in_words, ["any", "office"]), (dict(in_words, recheck_no_cost=extract.NO_COST), ["any"]),
                            ({}, [])):
            with mock.patch.dict(document_facts.VERSIONS, {9: version | more}):
                document_facts.step(self.data, self.work, self.dir, fake, 9)
            rows = facts.read(self.data / "machine" / "document_facts.csv")
            self.assertEqual(sorted(r["setting"] for r in rows if r["amount"] == "$0" and r["network"] == "out"),
                             found, more)

    def test_version_34_details_are_valid_facts_that_do_not_offer_a_benefit(self):
        def detail(benefit, condition, cost_kind, amount="", limit=""):
            row = dict.fromkeys(facts.COLUMNS, "") | dict(
                plan_id="H1036-153-0", benefit=benefit, setting="any", network="in", condition=condition,
                covered_by="supplemental", cost_kind=cost_kind, amount=amount, limit=limit, source="EOC",
                doc_sha=SHA, page="3", quotes='["q"]')
            return row | {"fact_id": facts.fact_id(row)}
        details = [detail("otc", "rollover", "covered", limit="to the next quarter until the end of the year"),
                   detail("otc", "also pays for", "covered", limit="groceries"),
                   detail("otc", "also pays for members with certain chronic conditions", "covered", limit="rent"),
                   detail("vision", "provider network", "covered", limit="VSP"),
                   detail("vision.eyewear", "rollover", "not_covered"),
                   detail("dental", "provider network", "covered", limit="Delta Dental PPO"),
                   detail("dental", "no annual maximum", "covered"),
                   detail("dental", "rollover", "not_covered")]
        pairs = [detail("vision.eyewear", "glasses", "visit_limit", "1", "per year"),
                 detail("vision.eyewear", "contact lenses", "visit_limit", "1", "every 2 years")]
        self.assertEqual([facts.check(f) for f in details + pairs], [[]] * len(details + pairs))
        self.assertEqual(facts.conflicts(details + pairs), [])
        self.assertTrue(all(present.DETAIL.match(f["condition"]) for f in details))

    def test_a_second_reader_sees_the_pages_after_and_takes_reimbursements_as_its_version_says(self):
        page = "Members receive 100% reimbursement."
        for sub in ("text", "layout"):
            with open(self.work / sub / f"{SHA[:16]}.txt", "a") as f:
                f.write(f"=====PAGE 2=====\n{page}\n")
        items = self.work / "items" / f"{SHA[:16]}.json"
        items.write_text(json.dumps(json.loads(items.read_text()) | {"2": {"strs": [page], "lefts": [0]}}))
        reimbursed = answer(page=2, network="out", cost_kind="coinsurance", amount="0%",
                            quotes=["Members receive 100% reimbursement."])
        rereads = {}

        def fake(task_dir, model, effort):
            for task in glob.glob(f"{task_dir}/*.md"):
                text = pathlib.Path(task).read_text()
                if os.path.basename(task).startswith("v-"):
                    items = json.loads(pathlib.Path(f"{task_dir}/items.json").read_text())
                    reply = [{"id": n, "ok": not c["decoy"]} for n, c in enumerate(items)]
                elif os.path.basename(task_dir) == "reread":
                    rereads[os.path.basename(task)] = text
                    reply = [reimbursed] + ([] if "## Earlier answers" in text else [answer(page=1, amount="$99")])
                else:
                    reply = [answer(page=1)]
                with open(task[:-3] + ".json", "w") as f:
                    json.dump(reply, f)

        version = dict(groups=("imaging",), reader=("r", "high"), verifier=("v", "low"), recheck={"imaging": ("H1036-306-0",)})
        for more, found in ((dict(recheck_plan_after={"imaging": {"H1036-306-0": 1}}, recheck_reimburses=("imaging",)), True),
                            ({}, False)):
            rereads.clear()
            with mock.patch.dict(document_facts.VERSIONS, {9: version | more}):
                document_facts.step(self.data, self.work, self.dir, fake, 9)
            rows = facts.read(self.data / "machine" / "document_facts.csv")
            self.assertEqual(any(r["amount"] == "0%" for r in rows), found, more)
            self.assertEqual({name: "=====PAGE 2=====" in text for name, text in rereads.items()},
                             {f"{SHA[:16]}.md": found, f"{SHA[:16]}.retry.md": found}, more)

    def test_readers_see_the_pages_their_version_finds(self):
        page = "Tier 6 Select Care Drugs"
        for sub in ("text", "layout"):
            with open(self.work / sub / f"{SHA[:16]}.txt", "a") as f:
                f.write(f"=====PAGE 2=====\n{page}\n")
        items = self.work / "items" / f"{SHA[:16]}.json"
        items.write_text(json.dumps(json.loads(items.read_text()) | {"2": {"strs": [page], "lefts": [0]}}))
        seen = {}

        def fake(task_dir, model, effort):
            for task in glob.glob(f"{task_dir}/*.md"):
                text = pathlib.Path(task).read_text()
                if os.path.basename(task).startswith("v-"):
                    items = json.loads(pathlib.Path(f"{task_dir}/items.json").read_text())
                    reply = [{"id": n, "ok": not c["decoy"]} for n, c in enumerate(items)]
                else:
                    seen[os.path.basename(task_dir), os.path.basename(task)] = page in text
                    reply = [answer(page=1)] + ([] if "## Earlier answers" in text else [answer(page=1, amount="$99")])
                with open(task[:-3] + ".json", "w") as f:
                    json.dump(reply, f)

        version = dict(groups=("imaging",), reader=("r", "high"), verifier=("v", "low"), recheck={"imaging": ("H1036-306-0",)})
        for more, found in ((dict(find={"imaging": (r"tier 6",)}), True), ({}, False)):
            seen.clear()
            with mock.patch.dict(document_facts.VERSIONS, {9: version | more}):
                document_facts.step(self.data, self.work, self.dir, fake, 9)
            self.assertEqual(seen, {(stage, f"{SHA[:16]}{retry}.md"): found
                                    for stage in ("read", "reread") for retry in ("", ".retry")}, more)

    def test_version_9_adds_vision_hearing_fitness_otc_and_packages_to_7(self):
        self.assertEqual(document_facts.VERSIONS[9], dict(document_facts.VERSIONS[7], groups=document_facts.VERSIONS[7]["groups"]
                                                          + ("vision", "hearing", "fitness", "otc", "packages")))

    def test_version_10_rechecks_the_cells_whose_readers_missed_a_price(self):
        v = document_facts.VERSIONS[10]
        self.assertEqual(dict(v, recheck=None), dict(document_facts.VERSIONS[9], recheck=None))
        kaiser = ("H9003-001-0", "H9003-006-0", "H9003-009-0")
        self.assertEqual(v["recheck"], {
            "tests": ("H2406-070-0", "H2923-009-0", "H3817-008-1", "H5439-010-0", "H5439-011-0", "H5439-015-0",
                      "H5439-019-0", "H7006-021-0"),
            "part_b_drugs": kaiser, "hearing": ("H9003-009-0",), "surgery": kaiser + ("H3817-008-1",)})

    def test_version_12_adds_the_dvha_groups_to_11(self):
        self.assertEqual(document_facts.VERSIONS[12], dict(document_facts.VERSIONS[11], groups=document_facts.VERSIONS[11]["groups"]
                         + ("plan_premium", "emergency", "foot_care", "meals", "other_supplemental")))

    def test_version_1_uses_the_models_the_evaluation_picked(self):
        self.assertEqual(document_facts.VERSIONS[1], dict(groups=("imaging",), reader=("claude-opus-5-5", "high"),
                                                          verifier=("claude-opus-5-5", "medium")))


del StepsTest

if __name__ == "__main__":
    unittest.main()
