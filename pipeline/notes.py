"""Writes generated/notes.csv: a model's note on each presented cell of a version's columns, from the pages the cell cites."""
import csv, os, shutil

import eoc, extract, fields, present, sheets

NOTES = sheets.NOTES
VERSIONS = {
    0: dict(columns=()),
    1: dict(columns=(("dvha", "F_dental"),), model=("claude-opus-5-5", "high"), prompt="notes_prompt.md"),
}
# Version 1 noted 35 of 39 cells, often with what most plans share.
VERSIONS[2] = dict(VERSIONS[1], prompt="notes_prompt_2.md")
# The cells that Claude sessions noted in pull requests before version 3.
COMMENTED = (
    ("dvha", "H1036-306-0", "F_dental"), ("dvha", "H1036-317-0", "F_dental"), ("dvha", "H1036-323-0", "F_dental"),
    ("dvha", "H1372-003-0", "F_dental"), ("dvha", "H2001-045-0", "H_hearing"),
    ("dvha", "H2406-070-0", "E_optional_packages"), ("dvha", "H2406-070-0", "F_dental"),
    ("dvha", "H2923-009-0", "I_alt_care_otc_travel"), ("dvha", "H3805-040-0", "E_optional_packages"),
    ("dvha", "H3805-040-0", "F_dental"), ("dvha", "H3805-048-0", "E_optional_packages"),
    ("dvha", "H5216-048-0", "F_dental"), ("dvha", "H5216-048-0", "I_alt_care_otc_travel"),
    ("dvha", "H5216-428-2", "F_dental"), ("dvha", "H5439-015-0", "F_dental"), ("dvha", "H5439-015-0", "G_vision"),
    ("dvha", "H5439-019-0", "F_dental"), ("dvha", "H7006-018-0", "J_extra_benefits"),
    ("dvha", "H9003-001-0", "H_hearing"), ("main", "H2001-045-0", "M_part_b_drugs"),
    ("main", "H2923-009-0", "I_outpatient_surgery"), ("main", "H3817-009-1", "K_tests_labs"),
    ("main", "H7006-018-0", "I_outpatient_surgery"), ("main", "H7006-021-0", "K_tests_labs"))
VERSIONS[3] = dict(VERSIONS[2], columns=tuple(dict.fromkeys((s, c) for s, _, c in COMMENTED)), cells=COMMENTED)
KINDS = ("caveat", "question")
MIN_WORDS = 3
DOCUMENT_NAMES = {"EOC": "EOC", "SB": "SB", "RIDER": "Rider", "DENTAL": "Dental Benefit Details"}


def cells(data, present_version, columns, only=None):
    """{(sheet, plan_id, column): (value, document facts)} of the cells in columns, or only those in only, that cite a
    document."""
    out = {}
    for sheet, plan_id, column, _, value, cited in present.presented_lines(data, present_version):
        if (sheet, column) in columns and (only is None or (sheet, plan_id, column) in only):
            values, facts = out.setdefault((sheet, plan_id, column), ([], []))
            values.append(value)
            facts.extend(f for f in cited if present.presents([f]) and f not in facts)
    return {key: (" | ".join(v for v in values if v), facts) for key, (values, facts) in out.items() if facts}


GAP = 3


def spanned(pages):
    """The pages, the runs of up to GAP pages between two of them, and the page after the last, since a benefit's table
    can span pages."""
    pages = sorted(pages)
    out = pages[:1]
    for a, b in zip(pages, pages[1:]):
        out += list(range(a + 1, b + 1)) if b - a <= GAP + 1 else [b]
    return out + [pages[-1] + 1]


def task(label, about, plan_name, value, docs, prompt):
    """docs: [(doc, {page: text})] in the order the reply numbers them. prompt names the template."""
    with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), prompt)) as f:
        text = f.read()
    for k, v in dict(LABEL=label, ABOUT=about, PLAN=plan_name, VALUE=value).items():
        text = text.replace("{" + k + "}", v)
    return text + "".join(f"\n## Document {n}: {DOCUMENT_NAMES[doc['kind']]}\n\n{extract.page_text(pages)}\n"
                          for n, (doc, pages) in enumerate(docs, 1))


def problem(reply, docs, on_page):
    """Why a reply's note cannot be shown, if it cannot. on_page(doc, page, quote) says whether quote is on the page."""
    if not isinstance(reply, list) or len(reply) > 1 or reply and not isinstance(reply[0], dict):
        return "not a list of at most one note"
    if not reply:
        return None
    note = reply[0]
    n, page, quote = note.get("document"), note.get("page"), note.get("quote")
    if note.get("kind") not in KINDS:
        return f"kind {note.get('kind')!r}"
    if not isinstance(note.get("note"), str) or not note["note"].strip():
        return "no note text"
    if type(n) is not int or not 1 <= n <= len(docs):
        return f"document {n!r}"
    if type(page) is not int or page not in docs[n - 1][1]:
        return f"page {page!r} is not shown"
    if not isinstance(quote, str) or len(quote.split()) < MIN_WORDS:
        return f"quote {quote!r} is shorter than {MIN_WORDS} words"
    if not on_page(docs[n - 1][0], page, quote):
        return f"quote {quote!r} is not on page {page}"
    return None


def rows(key, reply, docs):
    """The note row of a reply that problem finds none in."""
    if not reply:
        return []
    note = reply[0]
    doc = docs[note["document"] - 1][0]
    return [dict(zip(("sheet", "plan_id", "column"), key), kind=note["kind"], comment=note["note"], url=doc["url"],
                 pdf_page=note["page"], quote=note["quote"])]


def documents(data):
    """Each checked document by sha256, with a URL the site links to."""
    url = {d["sha256"]: d["url"] for d in sheets.rows(data / "generated" / "documents_checked.csv") if d["sha256"]}
    return {d["sha256"]: dict(d, url=url[d["sha256"]]) for d in extract.documents(data)}


def step(data, texts, work, answer, version, present_version, out=None, on_page=None):
    out = out or data / NOTES
    v = VERSIONS[version]
    found = []
    if v["columns"]:
        on_page = on_page or (lambda doc, page, quote: eoc.highlights(texts, [dict(doc=doc["id"], page=page, quote=quote)], "found")[0])
        found = ask(data, texts, work, answer, v, present_version, on_page)
    with open(out, "w", newline="") as f:
        w = csv.DictWriter(f, sheets.NOTE_COLUMNS, lineterminator="\n")
        w.writeheader()
        w.writerows(found)


def ask(data, texts, work, answer, version, present_version, on_page):
    by_sha, plan_rows = documents(data), extract.plans(data)
    pages, tasks = {}, []
    for key, (value, cited) in sorted(cells(data, present_version, version["columns"], version.get("cells")).items()):
        sheet, plan_id, column = key
        docs = []
        for sha in dict.fromkeys(f["doc_sha"] for f in cited):
            doc = by_sha[sha]
            if doc["id"] not in pages:
                pages[doc["id"]] = eoc.Doc(texts, doc["id"]).pages("layout")
            shown = spanned({int(f["page"]) for f in cited if f["doc_sha"] == sha})
            docs.append((doc, {p: pages[doc["id"]][p] for p in shown if p in pages[doc["id"]]}))
        text = task(fields.labels(sheet)[column], fields.ABOUT[sheet, column], plan_rows[plan_id]["plan_name"], value, docs,
                    version["prompt"])
        tasks.append((key, docs, text))
    shutil.rmtree(work, ignore_errors=True)
    os.makedirs(work)
    for n, (_, _, text) in enumerate(tasks):
        with open(f"{work}/n-{n}.md", "w") as f:
            f.write(text)
    answer(work, *version["model"])
    out = []
    for n, (key, docs, _) in enumerate(tasks):
        reply = extract.answers(f"{work}/n-{n}.json")
        if why := problem(reply, docs, on_page):
            print(f"Dropped the note on {'/'.join(key)}: {why}")
        else:
            out += rows(key, reply, docs)
    return out
