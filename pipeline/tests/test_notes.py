import contextlib, csv, io, json, os, pathlib, re, sys, tempfile, unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import built, notes, sheets, years

DATA = years.data_dir(years.LIVE)
EOC = dict(id="e0c", kind="EOC", url="https://example.com/eoc.pdf")
PAGES = {81: "Dental services\nAnnual maximum $1,000 for preventive and comprehensive services combined."}


def task():
    return notes.task("Included Dental", "What the column shows.", "Plan A", "PREV $0; max $1,000/year", [(EOC, PAGES)],
                      notes.VERSIONS[1]["prompt"])


class TaskTest(unittest.TestCase):
    def test_shows_the_column_the_cell_and_each_documents_pages(self):
        text = task()
        for part in ("Included Dental", "What the column shows.", "Plan A", "PREV $0; max $1,000/year",
                     "## Document 1: EOC", "=====PAGE 81=====", "Annual maximum $1,000"):
            self.assertIn(part, text)


class PromptTest(unittest.TestCase):
    def test_version_2_asks_only_for_what_is_particular_to_the_plan(self):
        first = notes.task("L", "A.", "P", "V", [(EOC, PAGES)], notes.VERSIONS[1]["prompt"])
        second = notes.task("L", "A.", "P", "V", [(EOC, PAGES)], notes.VERSIONS[2]["prompt"])
        self.assertNotIn("particular to this plan", first)
        self.assertIn("particular to this plan", second)
        self.assertEqual(notes.VERSIONS[2]["columns"], notes.VERSIONS[1]["columns"])


class CellsTest(unittest.TestCase):
    @built.check
    def test_version_3_reads_only_its_cells_and_each_cites_a_document(self):
        v = notes.VERSIONS[3]
        self.assertEqual((v["prompt"], v["model"]), (notes.VERSIONS[2]["prompt"], notes.VERSIONS[2]["model"]))
        self.assertEqual(set(notes.cells(DATA, None, v["columns"], v["cells"])), set(v["cells"]))


class SpannedTest(unittest.TestCase):
    def test_fills_short_gaps_between_cited_pages_and_adds_the_next_page(self):
        self.assertEqual(notes.spanned({78, 74}), [74, 75, 76, 77, 78, 79])
        self.assertEqual(notes.spanned({74, 79, 80}), [74, 79, 80, 81])


NOTE = dict(kind="caveat", note="EOC page 81 says the maximum covers both.", document=1, page=81,
            quote="Annual maximum $1,000")


class ProblemTest(unittest.TestCase):
    def problem(self, reply, found=True):
        return notes.problem(reply, [(EOC, PAGES)], lambda doc, page, quote: found)

    def test_a_note_or_none_is_fine(self):
        self.assertIsNone(self.problem([NOTE]))
        self.assertIsNone(self.problem([dict(NOTE, kind="question")]))
        self.assertIsNone(self.problem([]))

    def test_a_quote_must_be_on_its_page(self):
        self.assertEqual(self.problem([NOTE], found=False), "quote 'Annual maximum $1,000' is not on page 81")

    def test_a_note_needs_a_kind_text_document_shown_page_and_quote_of_some_words(self):
        for bad, why in ((dict(kind="contradiction"), "kind 'contradiction'"), (dict(note=" "), "no note text"),
                         (dict(note=["x"]), "no note text"), (dict(document=2), "document 2"),
                         (dict(document=0), "document 0"), (dict(document="1"), "document '1'"),
                         (dict(page=82), "page 82 is not shown"), (dict(page="81"), "page '81' is not shown"),
                         (dict(quote="$0"), "quote '$0' is shorter than 3 words"),
                         (dict(quote=None), "quote None is shorter than 3 words")):
            self.assertEqual(self.problem([dict(NOTE, **bad)]), why)

    def test_a_reply_must_be_a_list_of_at_most_one_note(self):
        for bad in ({"kind": "caveat"}, ["note"], "[]", [NOTE, NOTE]):
            self.assertEqual(self.problem(bad), "not a list of at most one note", bad)


class RowsTest(unittest.TestCase):
    def test_a_note_becomes_a_row_that_cites_its_quote(self):
        self.assertEqual(notes.rows(("dvha", "H1-001-0", "F_dental"), [NOTE], [(EOC, PAGES)]), [dict(
            sheet="dvha", plan_id="H1-001-0", column="F_dental", kind="caveat",
            comment="EOC page 81 says the maximum covers both.", url=EOC["url"], pdf_page=81, quote="Annual maximum $1,000")])

    def test_no_note_gives_no_row(self):
        self.assertEqual(notes.rows(("dvha", "H1-001-0", "F_dental"), [], [(EOC, PAGES)]), [])


class StepTest(unittest.TestCase):
    def test_version_0_writes_no_notes_and_asks_nothing(self):
        with tempfile.TemporaryDirectory() as tmp:
            data = pathlib.Path(tmp)
            (data / "generated").mkdir()
            notes.step(data, None, f"{tmp}/work", None, 0, None)
            self.assertEqual(sheets.rows(data / notes.NOTES), [])
            with open(data / notes.NOTES) as f:
                self.assertEqual(next(csv.reader(f)), sheets.NOTE_COLUMNS)

    @built.check
    def test_asks_once_per_cell_of_its_columns_and_writes_the_notes_it_can_show(self):
        for version in (1, 3):
            with self.subTest(version=version):
                self.asks_once_per_cell_and_writes_the_notes_it_can_show(version)

    def asks_once_per_cell_and_writes_the_notes_it_can_show(self, version):
        asked = []

        def answer(task_dir, model, effort):
            self.assertEqual((model, effort), notes.VERSIONS[version]["model"])
            for name in sorted(n for n in os.listdir(task_dir) if n.endswith(".md")):
                text = pathlib.Path(task_dir, name).read_text()
                asked.append(text)
                page, quote = re.search(r"=====PAGE (\d+)=====\n(.*)", text).groups()
                reply = {"n-0.md": [dict(NOTE, page=int(page), quote=quote)],
                         "n-1.md": [dict(NOTE, page=int(page), quote="not on the page")]}.get(name, [])
                pathlib.Path(task_dir, name[:-3] + ".json").write_text(json.dumps(reply))
        cells = notes.cells(DATA, None, notes.VERSIONS[version]["columns"], notes.VERSIONS[version].get("cells"))
        with tempfile.TemporaryDirectory() as tmp:
            texts = pathlib.Path(tmp, "texts")
            pages = {}
            for _, cited in cells.values():
                for f in cited:
                    pages.setdefault(f["doc_sha"][:16], set()).add(int(f["page"]))
            (texts / "layout").mkdir(parents=True)
            for doc, numbers in pages.items():
                (texts / "layout" / f"{doc}.txt").write_text("".join(f"=====PAGE {n}=====\nPage {n} of {doc}\n" for n in numbers))
            out = pathlib.Path(tmp, "notes.csv")
            with contextlib.redirect_stdout(io.StringIO()) as printed:
                notes.step(DATA, texts, f"{tmp}/work", answer, version, None, out=out,
                           on_page=lambda doc, page, quote: quote == f"Page {page} of {doc['id']}")
            self.assertEqual(len(asked), len(cells))
            first, second = sorted(cells)[:2]
            got = sheets.rows(out)
            self.assertEqual([(r["sheet"], r["plan_id"], r["column"], r["kind"]) for r in got], [(*first, "caveat")])
            self.assertIn(got[0]["url"], {r["url"] for r in sheets.rows(DATA / sheets.PRESENTED) if r["plan_id"] == first[1]})
            self.assertRegex(printed.getvalue(),
                             rf"^Dropped the note on {'/'.join(second)}: quote 'not on the page' is not on page \d+\n$")

    @built.check
    def test_the_pilot_reads_each_dvha_dental_cell_that_cites_a_document(self):
        cells = notes.cells(DATA, None, (("dvha", "F_dental"),))
        presented = {(r["sheet"], r["plan_id"], r["column"]) for r in sheets.rows(DATA / sheets.PRESENTED)
                     if r["column"] == "F_dental" and r["url"]}
        self.assertEqual(set(cells), presented)
        self.assertTrue(all(cited for _, cited in cells.values()))


if __name__ == "__main__":
    unittest.main()
