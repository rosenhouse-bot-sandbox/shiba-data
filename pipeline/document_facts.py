"""Writes data/<year>/machine/document_facts.csv: the facts a version's reader states and its verifier accepts."""
import concurrent.futures, json, os, pathlib, shutil, sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import extract, facts, review

VERSIONS = {
    # evaluate.py picked these models.
    1: dict(groups=("imaging",), reader=("claude-opus-5-5", "high"), verifier=("claude-opus-5-5", "medium")),
}
VERSIONS[3] = dict(VERSIONS[1], groups=("imaging", "ambulance"))
VERSIONS[4] = dict(VERSIONS[1], groups=("imaging", "ambulance", "surgery"))
# Version 6 replaced 5, whose inpatient readers had to drop day tiers: tiers differ only in `limit`, which is not
# part of a fact's identity.
VERSIONS[6] = dict(VERSIONS[4], groups=VERSIONS[4]["groups"] + ("tests", "visits", "rehab", "inpatient"))
VERSIONS[7] = dict(VERSIONS[6], groups=VERSIONS[6]["groups"] + ("giveback", "part_b_drugs", "medical_deductible", "dental", "extras"))
VERSIONS[8] = dict(VERSIONS[7], groups=tuple(g for g in VERSIONS[7]["groups"] if g != "dental"))
VERSIONS[9] = dict(VERSIONS[7], groups=VERSIONS[7]["groups"] + ("vision", "hearing", "fitness", "otc", "packages"))
# A second reader looks again at the documents of plans whose cells the first readers left short.
# It can only add facts, so cells with wrong facts are not here.
KAISER = ("H9003-001-0", "H9003-006-0", "H9003-009-0")
VERSIONS[10] = dict(VERSIONS[9], recheck={
    "tests": ("H2406-070-0", "H2923-009-0", "H3817-008-1", "H5439-010-0", "H5439-011-0", "H5439-015-0", "H5439-019-0",
              "H7006-021-0"),
    "part_b_drugs": KAISER, "hearing": ("H9003-009-0",),
    "surgery": KAISER + ("H3817-008-1",)})
# A reviewer checks each fact that a cell cites (review.py). The cap stops a run that would ask about too many.
VERSIONS[11] = dict(VERSIONS[10], reviewer=("claude-opus-5-5", "high"), review_cap=100)
VERSIONS[12] = dict(VERSIONS[11], groups=VERSIONS[11]["groups"] + ("plan_premium", "emergency", "foot_care", "meals",
                                                             "other_supplemental"))


def fresh(path):
    shutil.rmtree(path, ignore_errors=True)
    os.makedirs(path)
    return path


def zero(v):
    return v.get("zero_groups", extract.ZERO_GROUPS)


def merging(v, group):
    if group in v.get("merge_prices", ()):
        return "prices"
    return "limits" if group in v.get("merge_limits", ()) else v.get("merge", False)


def group_facts(texts, work, group, answer, v, data):
    read, check = fresh(f"{work}/{group}/read"), fresh(f"{work}/{group}/check")
    found = f"{read}/facts.json"
    notes, find, plan_notes = v.get("notes", {}), v.get("find", {}).get(group, ()), v.get("plan_notes", {})
    kinds = v.get("kinds", {}).get(group, {})
    extract.read(texts, read, group, data, notes=notes, find=find, plan_notes=plan_notes, kinds=kinds)
    for _ in range(2):
        answer(read, *v["reader"])
        extract.extract_facts(texts, read, group, found, data, merging(v, group), notes, zero=zero(v), find=find,
                              plan_notes=plan_notes, kinds=kinds)
    extract.verify(texts, found, check, data, notes=review.checker_notes(v), after=v.get("check_after", {}),
                   before=v.get("check_before", {}), plan_notes=plan_notes, kinds=kinds)
    answer(check, *v["verifier"])
    extract.accept(check, f"{check}/accepted.csv")
    accepted = facts.read(f"{check}/accepted.csv")
    recheck = v.get("recheck", {}).get(group)
    return accepted + (second_facts(texts, work, group, answer, v, data, recheck, accepted) if recheck else [])


# The second reader's verifier skips a fact that passed the code checks for one of these reasons.
FOUND_BEFORE, NOT_RECHECKED = "an earlier reader found the same fact", "the second reader does not recheck its plan"


def second_facts(texts, work, group, answer, v, data, plan_ids, known):
    """The facts a second reader adds for plan_ids and its verifier accepts."""
    read, check = fresh(f"{work}/{group}/reread"), fresh(f"{work}/{group}/recheck")
    found = f"{read}/facts.json"
    notes = review.joined(v.get("notes", {}), v.get("recheck_notes", {}))
    plan_notes = review.plan_notes(v)
    after, find = v.get("recheck_plan_after", {}).get(group, {}), v.get("find", {}).get(group, ())
    extract.reread(texts, read, group, plan_ids, known, data, notes, plan_notes, after, find)
    for _ in range(2):
        answer(read, *v["reader"])
        extract.extract_facts(texts, read, group, found, data, merging(v, group), notes,
                              zero=zero(v) + v.get("recheck_zero", ()), plan_notes=plan_notes,
                              plan_after=after, reimburses=v.get("recheck_reimburses", ()), find=find,
                              no_cost=v.get("recheck_no_cost", extract.NO_COST))
    seen = {tuple(f[c] for c in facts.KEY) for f in known}

    def skipped(r):
        return NOT_RECHECKED if r["plan_id"] not in plan_ids else FOUND_BEFORE if tuple(r[c] for c in facts.KEY) in seen else None
    with open(found) as f:
        stated = json.load(f)
    with open(found, "w") as f:
        json.dump([r for r in stated if not skipped(r)], f, indent=1)
    why = {facts.identity(r): skipped(r) for r in stated if skipped(r)}
    with open(f"{read}/{extract.OUTCOMES}") as f:
        outcomes = json.load(f)
    extract.write_outcomes(read, [dict(o, skipped=why[tuple(o["fact"][c] for c in facts.IDENTITY)])
                                  if o["fact"] and tuple(o["fact"][c] for c in facts.IDENTITY) in why else o for o in outcomes])
    extract.verify(texts, found, check, data, known, notes=review.second_notes(v), after=v.get("check_after", {}),
                   before=v.get("check_before", {}), plan_notes=plan_notes)
    answer(check, *v["verifier"])
    extract.accept(check, f"{check}/accepted.csv")
    return facts.read(f"{check}/accepted.csv")


def inherited(texts, work, group, answer, v, data):
    """The group's facts: those of the version it inherits, and its own whose identity that version lacks.
    A group the version reads fresh inherits nothing."""
    own = group_facts(texts, work, group, answer, v, data)
    parent = VERSIONS.get(v.get("inherits"))
    if not parent or group not in parent["groups"] or group in v.get("fresh", ()):
        return own
    if "inherits" in parent:
        raise ValueError("A version cannot inherit a version that inherits.")
    rows = group_facts(texts, f"{work}/inherited", group, answer, parent, data)
    ids = {facts.identity(r) for r in rows}
    return rows + [r for r in own if facts.identity(r) not in ids]


def step(data, texts, work, answer, version, reviewed=True, present_version=None):
    """answer(task_dir, model, effort) answers every task file in task_dir. The groups run at the same time.
    reviewed=False skips the version's reviewer. The reviewer sees the cells that present_version presents."""
    v = VERSIONS[version]
    shutil.rmtree(work, ignore_errors=True)
    with concurrent.futures.ThreadPoolExecutor(len(v["groups"])) as pool:
        found = list(pool.map(lambda group: inherited(texts, work, group, answer, v, data), v["groups"]))
    rows = [row for rows in found for row in rows]
    data = pathlib.Path(data)
    path = data / "machine/document_facts.csv"
    os.makedirs(data / "machine", exist_ok=True)
    if reviewed and "reviewer" in v:
        rows = review.gate(data, texts, work, answer, rows, v, present_version)
    facts.write(str(path), rows)
VERSIONS[13] = dict(VERSIONS[12], review_cap=200, recheck=VERSIONS[12]["recheck"] | {
    "dental": ("H3805-041-0", "H2406-042-0", "H1372-003-0", "H2406-073-0", "H7199-002-0", "H2923-025-0", "H1036-153-0",
               "H1036-306-0", "H1036-317-0", "H5216-427-2", "H5216-455-0"),
    "emergency": ("H7006-018-0", "H7006-021-0"), "meals": ("H1036-306-0",),
    "other_supplemental": ("H1036-323-0", "H1036-317-0", "H5216-455-0")})
HEARING_EXAM = ("H7006-018-0", "H6815-038-0", "H5439-019-0", "H5439-011-0", "H1372-003-0", "H7006-021-0", "H5439-010-0",
                "H7199-002-0", "H2923-001-0", "H2923-028-3", "H2923-025-0", "H2923-005-0", "H2923-009-0", "H2923-019-0")
VERSIONS[14] = dict(VERSIONS[13], recheck=VERSIONS[13]["recheck"] | {"hearing": VERSIONS[13]["recheck"]["hearing"] + HEARING_EXAM})
# Readers often state one fact twice on a page, once per quote. Version 15 merges such answers instead of dropping both.
VERSIONS[15] = dict(VERSIONS[14], merge=True)
# Version 16 reads the costs that only CMS facts gave, so the sheets can cite them.
VERSIONS[16] = dict(VERSIONS[15], groups=VERSIONS[15]["groups"] + ("moop", "part_d_deductible"))
# Verifiers rejected true facts whose network another page gave, and readers took urgent care for emergency care.
# Its notes change every dental and emergency prompt, so more facts need review.
VERSIONS[17] = dict(VERSIONS[16], review_cap=250, notes={
    "dental": "A dental chart row that names no network gives in-network costs, even when another page says members "
              "may see any dentist.",
    "emergency": "Care outside the U.S. has `network` `any`, even under a network heading. A cost only for urgently "
                 "needed care, as at an urgent care center, has the page's name for that care as its `condition`, such "
                 "as `urgently needed services`. A cost for both emergency and urgently needed care has none."})
# Version 18 merges dental prices whose limits differ, as when a page prices each service with its own limit.
# It tells dental checkers that reimbursement gives coinsurance and that an any-provider allowance has network any.
VERSIONS[18] = dict(VERSIONS[17], merge_limits=("dental",), check_notes={
    "dental": "A page that says the plan reimburses a percent of a cost gives the member the rest as `coinsurance`: 50% "
              "reimbursement is 50% coinsurance. A cost under an allowance that members may use with any licensed "
              "provider may have `network` `any`, though its row names no network."})
# A dental price list can go on past its page, so version 19 shows dental checkers the next page too.
VERSIONS[19] = dict(VERSIONS[18], check_after={"dental": 1})
# Version 20 takes a second look at the cells readers left short. Part D deductibles and plan premiums may be $0 in words.
# Hearing checkers see the page before, where a price's row can start.
VERSIONS[20] = dict(VERSIONS[19], zero_groups=extract.ZERO_GROUPS + ("part_d_deductible", "plan_premium"),
                    check_before={"hearing": 1}, recheck=VERSIONS[19]["recheck"] | {
                        "plan_premium": ("H3817-010-0",), "emergency": VERSIONS[19]["recheck"]["emergency"] + ("H5439-019-0",)},
                    recheck_notes={
    "plan_premium": "When a page says in words that the member pays no plan premium, quote those words.",
    "emergency": "A page that says the plan covers emergency care worldwide gives a `covered` fact with `setting` "
                 "`outside_us`.",
    "tests": "A dedicated or independent testing laboratory is `freestanding`.",
    "surgery": "A price for outpatient surgery that names no place has `setting` `any`."})
# Version 21 rechecks ambulance prices for Kaiser members in a home treatment plan. Its recheck notes say that care
# abroad is supplemental, that a unit keeps the page's words, and that rows with one price may share a fact.
VERSIONS[21] = dict(VERSIONS[20], recheck=VERSIONS[20]["recheck"] | {
    "ambulance": ("H9003-001-0", "H9003-006-0", "H9003-009-0")}, recheck_notes=VERSIONS[20]["recheck_notes"] | {
    "ambulance": "A price for members in a home treatment plan has that plan in `condition`.",
    "emergency": VERSIONS[20]["recheck_notes"]["emergency"] + " Care outside the U.S. has `covered_by` `supplemental`.",
    "tests": VERSIONS[20]["recheck_notes"]["tests"] + " A `unit` keeps the page's words, such as `per provider per day`.",
    "hearing": "Rows that give the same price may share one fact, whatever each row's visit limit."})
KAISER_HEARING = ("A price list can continue across a page break. `$0 for Value plan members` at the top of page 65 "
                  "ends page 64's list of routine hearing exam prices. The Value plan and the Value Lane plan are "
                  "different plans.")
# Version 22 says that a hearing price list can continue across a page break, as in Kaiser's EOC.
VERSIONS[22] = dict(VERSIONS[21], recheck_notes=VERSIONS[21]["recheck_notes"] | {
    "hearing": VERSIONS[21]["recheck_notes"]["hearing"] + " " + KAISER_HEARING})
# Version 23 gives 22's note only to tasks about Kaiser's Value plan, since 22 moved other plans' prices.
VERSIONS[23] = dict(VERSIONS[21], recheck_plan_notes={"hearing": {"H9003-009-0": KAISER_HEARING}},
                    targets={"hearing": ("H9003-009-0",)})
# Version 24 merges hearing, dental and vision prices that differ only in unit or limit, instead of dropping both.
# It keeps version 23's facts. A merge changes the retry and verifier tasks of the merged prices' documents, so their
# new answers can add other facts of those documents too.
# Its targets are the plans whose tasks a dry run (blast.py) found it asks about.
VERSIONS[24] = dict(VERSIONS[23], inherits=23, merge_prices=("hearing", "dental", "vision"), targets={
    "dental": ("H1036-317-0", "H5439-011-0", "H5439-015-0", "H5439-019-0", "H6815-038-0"),
    "hearing": HEARING_EXAM + ("H5439-015-0",),
    "vision": ("H2056-003-0", "H2056-018-0", "H2406-042-0", "H3805-048-0", "H5439-011-0", "H6815-038-0", "H7006-018-0")})
# Humana dental code tables price comprehensive codes at one rate, but a few codes at 0%.
CODE_TABLE = ("Pages {pages} give the dental code table. In-network, most comprehensive codes cost {most}, and some, such "
              "as recementation and root canal retreatment, cost 0%. Prices that differ by code are one "
              "`dental.comprehensive` fact with amount `0% or {most}`. Page {both} has rows at both prices.")
# Version 25 adds the comprehensive dental prices that two Humana code tables give, and Devoted's preventive dental price.
# It keeps version 23's facts.
VERSIONS[25] = dict(VERSIONS[24], recheck_plan_notes=VERSIONS[24]["recheck_plan_notes"] | {"dental": {
    "H1036-306-0": CODE_TABLE.format(pages="78 to 80", most="50%", both="79"),
    "H5216-427-2": CODE_TABLE.format(pages="72 to 75", most="30%", both="74"),
    "H7199-002-0": "Page 63 says members get 100% reimbursement for covered preventive services, which is "
                   "`dental.preventive` coinsurance 0%."}},
    targets={"dental": ("H1036-306-0", "H5216-427-2", "H7199-002-0")})
# Version 26 shows the second dental readers of those plans the pages after each dental page, where Humana's code tables
# go on without saying "dental". Their code check takes "100% reimbursement" as 0% coinsurance.
VERSIONS[26] = dict(VERSIONS[25], recheck_plan_after={"dental": {"H1036-306-0": 2, "H5216-427-2": 3}},
                    recheck_reimburses=("dental",))
# Version 27 asks readers to name every tier a drug deductible skips. Readers assumed five tiers and left out tier 6.
EVERY_TIER = ("Name every tier the deductible skips, including tier 6 or higher when the plan has them, "
              "such as `not tiers 1,2,6`.")
PART_D_PLANS = (
    "H1036-153-0", "H1036-306-0", "H1036-317-0", "H1036-323-0", "H1372-003-0", "H2001-045-0",
    "H2056-003-0", "H2406-042-0", "H2406-070-0", "H2923-001-0", "H2923-005-0", "H2923-009-0",
    "H2923-019-0", "H2923-025-0", "H2923-028-3", "H3805-040-0", "H3805-041-0", "H3805-048-0",
    "H3817-008-1", "H3817-009-1", "H3817-011-1", "H5216-048-0", "H5216-428-2", "H5439-011-0",
    "H5439-015-0", "H5439-019-0", "H6815-038-0", "H7006-018-0", "H7199-002-0", "H9003-001-0",
    "H9003-006-0", "H9003-009-0")
# Its targets are the plans a dry run (blast.py) found it asks about: every plan with Part D.
VERSIONS[27] = dict(VERSIONS[26], notes=VERSIONS[26]["notes"] | {"part_d_deductible": EVERY_TIER},
                    targets={"part_d_deductible": PART_D_PLANS})
# Version 28 also shows those readers the pages that name tier 6, which rarely mention the deductible.
# Its checkers see the page after the cited one, where those plans name tier 6.
# It reads drug deductibles fresh, since version 23's tier lists leave out tier 6.
VERSIONS[28] = dict(VERSIONS[27], find={"part_d_deductible": (r"\btier 6\s*[-–—(]",)},
                    check_after=VERSIONS[27]["check_after"] | {"part_d_deductible": 1}, fresh=("part_d_deductible",))
WELLCARE_EKG = ("In the Evidence of Coverage, page 83's row for diagnostic non-laboratory tests such as CT scans, MRIs, "
                "EKGs and PET scans gives imaging prices, so it gives no `tests` fact. Its $200 in other settings is the "
                "imaging price outside a hospital. Page 84's row for other outpatient diagnostic tests gives the "
                "`tests.diagnostic` coinsurance.")
# Version 29 tells every tests reader of one Wellcare plan that its EKG row prices imaging, as other Wellcare plans read it.
# It reads tests fresh, since version 23 took that row's $200 for tests.
VERSIONS[29] = dict(VERSIONS[28], plan_notes={"tests": {"H6815-038-0": WELLCARE_EKG}},
                    fresh=VERSIONS[28]["fresh"] + ("tests",), targets={"tests": ("H6815-038-0",)})
SPIROMETRY = ("In the Evidence of Coverage, the spirometry row prices a diagnostic test: it gives a `tests.diagnostic` "
              "coinsurance fact with `condition` `Spirometry` for each network it prices.")
# Version 30 adds prices that readers missed: two plans' comprehensive dental and three Wellcare plans' spirometry,
# which other Wellcare plans read.
VERSIONS[30] = dict(VERSIONS[29], recheck_plan_notes=VERSIONS[29]["recheck_plan_notes"] | {"dental": VERSIONS[29][
    "recheck_plan_notes"]["dental"] | {
    "H5216-455-0": "Pages 71 to 75 give the dental code table. Every code under `Comprehensive Services`, such as "
                   "fillings, extractions and crowns, costs 0% in-network and out-of-network: a `dental.comprehensive` "
                   "coinsurance 0% fact for each network.",
    "H1372-003-0": "The Summary of Benefits row for preventive and comprehensive dental services gives `$0 copay for:`, "
                   "and page 57 of the Evidence of Coverage says there is no coinsurance or copayment for supplemental "
                   "dental benefits, including the comprehensive services on page 58. So the Summary's row also gives a "
                   "`dental.comprehensive` copay $0 fact."}},
    recheck_plan_after={"dental": VERSIONS[29]["recheck_plan_after"]["dental"] | {"H5216-455-0": 3}},
    plan_notes={"tests": {"H6815-038-0": WELLCARE_EKG + " " + SPIROMETRY, "H5439-019-0": SPIROMETRY,
                          "H5439-010-0": SPIROMETRY}},
    targets={"dental": ("H5216-455-0", "H1372-003-0"), "tests": ("H6815-038-0", "H5439-019-0", "H5439-010-0")})
# Version 31 adds the in-network price for other tests that one Wellcare reader missed in version 30.
# It keeps version 30's targets, since version 30 is not pinned.
VERSIONS[31] = dict(VERSIONS[30], plan_notes={"tests": VERSIONS[30]["plan_notes"]["tests"] | {
    "H5439-019-0": SPIROMETRY + " Page 92's in-network column also gives `20% coinsurance for all other Medicare-covered "
                   "services`: a `tests.diagnostic` coinsurance 20% fact with no `condition`."}})
DENTAL_FREQUENCIES = ("Give how often the plan covers each preventive service it lists, such as 2 cleanings per year or "
                      "1 panoramic X-ray every 5 years, as a `dental.preventive` `visit_limit` fact: the count in "
                      "`amount`, the service in `condition`, such as `cleanings`, and the period in `limit`.")
PROGRAMS = ("A rewards program, a nurse advice line and a social support program are each an `other_supplemental` fact "
            "with `pool` set to the name the document gives: an `allowance` when the page gives the most a member can "
            "earn, a `copay` when it gives a price, or else `covered`.")
PROGRAM_PLANS = (
    "H1036-153-0", "H1036-306-0", "H1036-317-0", "H1036-323-0", "H1372-003-0", "H2001-045-0", "H2056-003-0",
    "H2056-018-0", "H2406-042-0", "H2406-070-0", "H2406-073-0", "H2923-001-0", "H2923-005-0", "H2923-009-0",
    "H2923-019-0", "H2923-025-0", "H2923-028-3", "H3805-040-0", "H3805-041-0", "H3805-048-0", "H3817-008-1",
    "H3817-009-1", "H3817-010-0", "H3817-011-1", "H5216-048-0", "H5216-427-2", "H5216-428-2", "H5216-455-0",
    "H5439-010-0", "H5439-011-0", "H5439-015-0", "H5439-019-0", "H6815-038-0", "H7006-018-0", "H7006-021-0",
    "H9003-001-0", "H9003-006-0", "H9003-009-0")
# Version 32 reads details that the final volunteer sheets show: rewards, nurse lines and social support for every
# plan, and dental frequencies for the plans whose sheet cells show them.
# Its targets are the plans a dry run (blast.py) found it asks about.
VERSIONS[32] = dict(
    VERSIONS[31], notes=VERSIONS[31]["notes"] | {"other_supplemental": PROGRAMS},
    find=VERSIONS[31]["find"] | {"other_supplemental": (
        r"\bmy \w+ rewards\b", r"\bgo365\b", r"\bearn\w*\b[^\n]{0,60}\brewards?\b", r"\brewards? program",
        r"nurse (?:advice )?(?:line|hotline)", r"advice nurse", r"\bsocial support")},
    plan_notes=VERSIONS[31]["plan_notes"] | {"dental": dict.fromkeys((
        "H1036-153-0", "H1036-306-0", "H1036-317-0", "H1036-323-0", "H5216-428-2", "H5216-048-0", "H5216-455-0",
        "H5216-427-2", "H3817-008-1", "H3817-009-1", "H3817-010-0", "H3817-011-1", "H6815-038-0", "H5439-015-0",
        "H5439-019-0", "H5439-011-0", "H5439-010-0", "H1372-003-0"), DENTAL_FREQUENCIES)})
VERSIONS[32]["targets"] = {"other_supplemental": PROGRAM_PLANS, "dental": tuple(VERSIONS[32]["plan_notes"]["dental"])}
HEARING_DETAILS = ("Give a hearing aid fitting or evaluation and a follow-up visit each as `hearing.exam` facts with "
                   "the visit in `condition`, such as `fitting/evaluation` or `follow-up visits`. Give its price as "
                   "one fact. Give how many the plan covers as a `visit_limit` fact with the period in `limit`, or as a "
                   "`covered` fact when the page gives no count, such as `unlimited visits` or `the first year`. Give a "
                   "hearing aid trial period, warranty and batteries each as a `hearing.aids` `covered` fact with the "
                   "item in `condition`, such as `trial period`, `warranty` or `batteries`, and its length or count in "
                   "`limit`, such as `60 days`, `3 years` or `80 batteries per aid`.")
EVERY_PLAN = PROGRAM_PLANS + ("H7199-002-0",)
# Version 33 reads hearing details that the final volunteer sheets show.
VERSIONS[33] = dict(VERSIONS[32], notes=VERSIONS[32]["notes"] | {"hearing": HEARING_DETAILS},
                    targets={"hearing": EVERY_PLAN})
def rollover(benefit):
    return (f"Say whether an unused `{benefit}` allowance or maximum carries over, as a fact for `{benefit}` with "
            "`condition` `rollover`: `covered` with how long in `limit`, such as `to the next quarter until the end "
            "of the year`, or `not_covered` when it does not carry over.")


def provider_network(benefit, examples):
    return (f"Give the company or network whose providers the plan uses for the `{benefit}` benefits it covers, such "
            f"as {examples}, as one `{benefit}` `covered` fact with `condition` `provider network` and every name in "
            "`limit`. It is not a `provider_tier`.")


ALSO_PAYS_FOR = ("When the `otc` allowance also pays for things other than over-the-counter items, give one `otc` "
                 "`covered` fact with `condition` `also pays for` and every such thing in `limit`, such as `groceries and "
                 "utilities`. When only some members may use it for them, add those members to `condition`, such as "
                 "`also pays for members with certain chronic conditions`.")
PAIRS = ("Give how many pairs of routine glasses or contact lens supplies the plan covers as `vision.eyewear` "
         "`visit_limit` facts with `condition` `glasses`, `frames`, `lenses` or `contact lenses` and the period in "
         "`limit`.")
NO_MAXIMUM = ("A plan that says its dental coverage has no annual maximum gives a `dental` `covered` fact with "
              "`condition` `no annual maximum`.")
# Version 34 reads the allowance, network and dental maximum details that the final volunteer sheets show.
VERSIONS[34] = dict(VERSIONS[33], notes=VERSIONS[33]["notes"] | {
    "otc": f"{rollover('otc')} {ALSO_PAYS_FOR}",
    "vision": f"{provider_network('vision', 'VSP or EyeMed')} {PAIRS} {rollover('vision.eyewear')}",
    "dental": f"{VERSIONS[33]['notes']['dental']} {provider_network('dental', 'Delta Dental PPO')} {NO_MAXIMUM} "
              f"{rollover('dental')}"},
    targets=dict.fromkeys(("otc", "vision", "dental"), EVERY_PLAN))
MEDICAL_ALERT = ("A personal emergency response system or wearable medical alert device is an `other_supplemental` "
                 "fact with `pool` set to the name the document gives, priced as a program is. A discount on one is "
                 "not a fact.")
NATIONAL_NETWORK = ("When members pay in-network costs at network providers across the country, give one "
                    "`other_supplemental` `covered` fact with `pool` set to the name the document gives that network or "
                    "travel benefit, such as `UnitedHealthcare Medicare National Network`.")
# Version 35 reads medical alert devices and travel coverage from the plans whose documents mention them.
ALERT_OR_NATIONAL_PLANS = (
    "H1036-317-0", "H2406-073-0", "H3805-040-0", "H3805-041-0", "H3805-048-0", "H5216-048-0", "H5216-427-2",
    "H5216-428-2", "H5216-455-0", "H7006-018-0", "H7006-021-0", "H9003-001-0", "H9003-006-0", "H9003-009-0")
VERSIONS[35] = dict(
    VERSIONS[34],
    plan_notes=VERSIONS[34]["plan_notes"] | {"other_supplemental": dict.fromkeys(
        ALERT_OR_NATIONAL_PLANS, f"{MEDICAL_ALERT} {NATIONAL_NETWORK}")},
    find=VERSIONS[34]["find"] | {"other_supplemental": VERSIONS[34]["find"]["other_supplemental"] + (
        r"personal emergency response", r"medical alert", r"medicare national network", r"ppo national network")},
    targets={"other_supplemental": ALERT_OR_NATIONAL_PLANS})
REIMBURSED_HALF = ("Page {page} of the Evidence of Coverage says members are reimbursed 50% of their costs for covered "
                   "alternative therapies, up to the allowance they share with dental: an `extras.acupuncture`, "
                   "`extras.massage` and `extras.naturopathy` coinsurance 50% fact, each with the allowance's `pool`.")
WELLCARE_TELEHEALTH = ("The Evidence of Coverage's row for certain telehealth services, on page {page}, gives `$0 copay for "
                       "virtual visit services performed through your plan's virtual visit provider(s)`: a `visits` copay "
                       "$0 fact with `setting` `telehealth` and that condition.")
REGENCE_NURSE_LINE = ("Page {page} of the Evidence of Coverage lists the 24-Hour Nurse Advice Line at no cost to members: "
                      "an `other_supplemental` copay $0 fact with `pool` `24-Hour Nurse Advice Line`.")
DEVOTED_DOLLARS = ("The Summary of Benefits' Devoted Dollars row is a rewards program: an `other_supplemental` `covered` "
                   "fact with `pool` `Devoted Dollars`, and an `allowance` fact with that `pool` for each reward, with "
                   "the step that earns it in `condition`, such as `yearly check-up with your Primary Care Provider`.")
# Version 36 points second readers to facts that the final volunteer sheets show and the documents give: Devoted's 50%
# rate for alternative therapies, Wellcare's $0 virtual visits, Regence's nurse line, Devoted Dollars, a Humana eye exam
# maximum and AgeRight's $0 comprehensive dental. Its second dental readers may state $0 in words.
VERSIONS[36] = dict(
    VERSIONS[35],
    recheck=VERSIONS[35]["recheck"] | {
        "extras": ("H2923-001-0", "H2923-005-0", "H2923-025-0"),
        "visits": ("H6815-038-0", "H5439-011-0", "H5439-015-0"),
        "other_supplemental": VERSIONS[35]["recheck"]["other_supplemental"] + (
            "H3817-009-1", "H3817-011-1", "H3817-010-0", "H2923-028-3", "H2923-025-0"),
        "vision": ("H5216-428-2",)},
    recheck_plan_notes=VERSIONS[35]["recheck_plan_notes"] | {
        "extras": {"H2923-001-0": REIMBURSED_HALF.format(page=61), "H2923-005-0": REIMBURSED_HALF.format(page=62),
                   "H2923-025-0": REIMBURSED_HALF.format(page=62)},
        "visits": {"H6815-038-0": WELLCARE_TELEHEALTH.format(page=92),
                   "H5439-011-0": WELLCARE_TELEHEALTH.format(page=104),
                   "H5439-015-0": WELLCARE_TELEHEALTH.format(page=102)},
        "other_supplemental": {"H3817-009-1": REGENCE_NURSE_LINE.format(page=30),
                               "H3817-011-1": REGENCE_NURSE_LINE.format(page=30),
                               "H3817-010-0": REGENCE_NURSE_LINE.format(page=20),
                               "H2923-028-3": DEVOTED_DOLLARS, "H2923-025-0": DEVOTED_DOLLARS},
        "vision": {"H5216-428-2": "Page 13 of the Summary of Benefits gives a `$75 combined maximum benefit coverage "
                                  "amount per year for routine exam`: a `vision.exam` max $75 fact per year for each "
                                  "network."},
        "dental": VERSIONS[35]["recheck_plan_notes"]["dental"] | {
            "H1372-003-0": "Page 57 of the Evidence of Coverage says `There is no coinsurance or copayment for "
                           "supplemental dental benefits`, which include the comprehensive services on page 58. Quoting "
                           "that sentence, give a `dental.comprehensive` copay $0 fact."}},
    recheck_zero=("dental",),
    targets={"extras": ("H2923-001-0", "H2923-005-0", "H2923-025-0"),
             "visits": ("H6815-038-0", "H5439-011-0", "H5439-015-0"),
             "other_supplemental": ("H3817-009-1", "H3817-011-1", "H3817-010-0", "H2923-028-3", "H2923-025-0"),
             "vision": ("H5216-428-2",), "dental": ("H1372-003-0",)})
RECHARGEABLE = ("The extra cost per aid for optional hearing aid rechargeability is a `hearing.aids` copay fact with "
                "`condition` `rechargeable` and `unit` `per aid`.")
EXCLUDES = ("Give the dental services the plan says it does not cover, such as implants or cosmetic procedures, as one "
            "`dental` `not_covered` fact with `condition` `excludes` and every such service in `limit`.")
WELLCARE_EXCLUDES = EXCLUDES + (" Page {page} of the Evidence of Coverage lists the routine dental care the plan does "
                                "not cover, such as fillings and implant services.")
REIMBURSED = ("When members pay for dental care up front and the plan reimburses them, give a `dental` `covered` fact "
              "with `condition` `reimbursement` and `limit` `pay up front, then reimbursed`.")
DEVOTED_REIMBURSED = ("H2923-001-0", "H2923-005-0", "H2923-019-0", "H2923-025-0", "H2923-028-3", "H7199-002-0")
DEVOTED_HEARING = DEVOTED_REIMBURSED + ("H2923-009-0",)
# Version 37 points second readers to more details the final volunteer sheets show: rechargeable hearing aids, dental
# exclusions, dental reimbursement and a dental deductible.
VERSIONS[37] = dict(
    VERSIONS[36],
    recheck=VERSIONS[36]["recheck"] | {"dental": VERSIONS[36]["recheck"]["dental"] + tuple(
        p for p in DEVOTED_REIMBURSED + ("H6815-038-0", "H5439-015-0", "H5439-019-0", "H7006-018-0", "H7006-021-0",
                                         "H3805-041-0") if p not in VERSIONS[36]["recheck"]["dental"])},
    recheck_plan_notes=VERSIONS[36]["recheck_plan_notes"] | {
        "hearing": VERSIONS[36]["recheck_plan_notes"]["hearing"] | dict.fromkeys(DEVOTED_HEARING, RECHARGEABLE),
        "dental": VERSIONS[36]["recheck_plan_notes"]["dental"] | {
            p: " ".join(n for n in (VERSIONS[36]["recheck_plan_notes"]["dental"].get(p), REIMBURSED, EXCLUDES) if n)
            for p in DEVOTED_REIMBURSED} | {
            "H6815-038-0": WELLCARE_EXCLUDES.format(page=108), "H5439-015-0": WELLCARE_EXCLUDES.format(page=124),
            "H5439-019-0": WELLCARE_EXCLUDES.format(page=125), "H7006-018-0": EXCLUDES, "H7006-021-0": EXCLUDES,
            "H3805-041-0": "The Summary of Benefits' dental row says `No annual deductible`: a `dental` deductible $0 "
                           "fact with `limit` `per year`."}},
    recheck_zero=VERSIONS[36]["recheck_zero"] + ("other_supplemental",),
    recheck_no_cost=extract.NO_COST_37,
    targets={"hearing": DEVOTED_HEARING,
             "dental": DEVOTED_REIMBURSED + ("H6815-038-0", "H5439-015-0", "H5439-019-0", "H7006-018-0", "H7006-021-0",
                                             "H3805-041-0"),
             "other_supplemental": ("H3817-009-1", "H3817-011-1", "H3817-010-0")})
# Version 38 points H5216-428-2's second vision reader to the Evidence of Coverage, since its Summary of Benefits page
# has two columns that quotes do not match.
VERSIONS[38] = dict(
    VERSIONS[37],
    recheck_plan_notes=VERSIONS[37]["recheck_plan_notes"] | {
        "vision": {"H5216-428-2": "Page 85 of the Evidence of Coverage gives the in-network routine eye exam a `$75 "
                                  "allowance`: a `vision.exam` max $75 fact with `limit` `per year`."}},
    targets={"vision": ("H5216-428-2",)})
BRONZE_DENTAL = ("This document lists by code every dental service the plan covers, and gives no prices. Each heading of "
                 "services that are not diagnostic or preventive is one `dental.comprehensive` `supplemental` `covered` "
                 "fact with `network` `any`, `condition` naming the services under it in plain words, such as "
                 "`teledentistry`, and the heading as its quote, such as `Adjunctive General Services`. No other fact "
                 "comes from this document.")
# Version 39 reads the comprehensive dental services that Wellcare's Bronze Dental Benefit Details lists.
VERSIONS[39] = dict(VERSIONS[38], kinds={"dental": {"DENTAL": BRONZE_DENTAL}},
                    targets={"dental": ("H5439-015-0", "H5439-019-0", "H6815-038-0")})
# The reviewer of version 39 rejected its Bronze facts without the note its readers saw. Version 40 shows it the note.
VERSIONS[40] = dict(VERSIONS[39], reviewer_sees_kinds=True)
RIDER_REPLACES = ("Page {page} of the Evidence of Coverage says the Platinum Dental Rider replaces the plan's included "
                  "dental benefit instead of adding to it. Quoting the words that say so, give one `dental` "
                  "`supplemental` `covered` fact with `package` `Platinum Dental Rider` and `condition` "
                  "`replaces included dental`.")
OUTSIDE_MAX = ("Page 109 of the Evidence of Coverage says neither the Advantage Plus dental deductible nor its yearly "
               "maximum applies to night guards and nitrous oxide. Give one `dental` `supplemental` `covered` fact with "
               "`package` `Advantage Plus`, `condition` `outside deductible and maximum` and `limit` "
               "`night guards and nitrous oxide`. Start each quote with the service's name, such as `Night guards`, since "
               "the page says the same sentence about each service.")
ANY_DENTIST = ("If a page says members can use the dental allowance with any licensed dentist, quote those words in one "
               "`dental` `supplemental` `covered` fact with `network` `any` and `condition` `any licensed dentist`.")
DENTAL_NOTES_41 = ({"H2406-070-0": RIDER_REPLACES.format(page=111), "H3805-040-0": RIDER_REPLACES.format(page=102)}
                   | dict.fromkeys(("H9003-001-0", "H9003-006-0", "H9003-009-0"), OUTSIDE_MAX)
                   | dict.fromkeys(DEVOTED_REIMBURSED, ANY_DENTIST))
# Version 41 reads the dental details that plan-specific notes name: a rider that replaces the included benefit,
# services outside the maximum, and an allowance for any licensed dentist.
VERSIONS[41] = dict(
    VERSIONS[40],
    recheck=VERSIONS[40]["recheck"] | {"dental": VERSIONS[40]["recheck"]["dental"] + tuple(
        p for p in DENTAL_NOTES_41 if p not in VERSIONS[40]["recheck"]["dental"])},
    recheck_plan_notes=VERSIONS[40]["recheck_plan_notes"] | {"dental": VERSIONS[40]["recheck_plan_notes"]["dental"] | {
        p: " ".join(n for n in (VERSIONS[40]["recheck_plan_notes"]["dental"].get(p), note) if n)
        for p, note in DENTAL_NOTES_41.items()}},
    targets={"dental": tuple(DENTAL_NOTES_41)})
