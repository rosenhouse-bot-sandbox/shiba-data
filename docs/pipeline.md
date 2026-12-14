# How the pipeline makes the plan sheets

SHIBA volunteers help people in Multnomah and Clackamas counties pick a Medicare Advantage plan.
They compare plans on two sheets.
The **main sheet** shows premiums, copays and benefits.
The **DVHA sheet** shows dental, vision, hearing and other extras.

This page shows how the pipeline builds those sheets from public sources.
Every example is real 2027 data, and most examples follow one cell.
Each example names its table. Paths are relative to `data/2027/`.

## Terms

- **Medicare Advantage** plans are private plans that replace Original Medicare. Each plan sets its copays and extra benefits.
- **CMS** (the Centers for Medicare & Medicaid Services) publishes two files each year. The **Landscape** file lists plans and premiums. The **PBP** (plan benefit package) file holds what each plan told CMS it covers.
- Each plan publishes an **SB** (Summary of Benefits) of about 10 to 30 pages. Each plan also publishes an **EOC** (Evidence of Coverage), which has the full legal terms in about 200 pages. Some plans also publish a **rider** for optional benefits.
- A **cell** is one plan's entry in one column. Its **value** is the text it shows. A value can have several **lines**, with ` | ` between them.
- A **quote** is text copied exactly from one page of a PDF.
- A **fact** is one cost that a document states for one plan, such as "ground ambulance, in network, $325 copay". Each fact carries its quotes and their page.
- A **citation** is a quote and its page, attached to one line of a cell. It shows a volunteer where the value comes from.
- The **volunteer chart** is the draft of the sheets that SHIBA volunteers made. `final_chart.csv` holds its main sheet.

## The example cell

This page follows the Ambulance cell of **Humana Total Complete (HMO)**, plan `H1036-153-0`. Its final value is:

```
Ambulance:  $325 or 20% | $325
            └─ in the U.S.  └─ outside the U.S.
```

On [pdxplans.org](https://pdxplans.org), a volunteer can click the cell.
The plan's EOC then opens beside the sheet and highlights this citation:

> **EOC page 46:** "In-Network: Emergency Ambulance $325 copayment per date of service regardless of the number of trips – Ground Ambulance 20% coinsurance regardless of the number of trips – Air Ambulance"

The plan's documents are the source of truth. CMS data fills some gaps, but a volunteer cannot check a value without a citation. So rules prefer the documents' facts and cite their quotes.

## Who does what

- **A SHIBA domain expert** decided which information goes into each column of the sheets.
- **SHIBA volunteers** found plan document PDFs and made the volunteer chart.
- **Claude** did these tasks:
  - It found the official sources of the PDFs on carrier websites.
  - It wrote all code in this repository. This code downloads the PDFs and makes the website and the sheets.
  - Some of that code calls Claude models through the API. These models read facts from the PDFs and check them.

## Steps

```mermaid
flowchart TD
  cms[(CMS Landscape and PBP files)] --> plans[1. List the plans]
  carriers[(Carrier websites)] --> find[2. Find each plan's PDFs]
  plans --> find
  find --> text[3. Download PDFs, extract page text]
  cms --> cmsfacts[4. Read facts from CMS data]
  text --> read[5. Claude reads facts from the PDFs]
  read --> check[6. Code and Claude check each fact]
  text --> check
  check --> present[7. Rules turn facts into values]
  cmsfacts --> present
  rules[(Rule code in git)] --> present
  present --> notes[8. Claude writes notes]
  present --> publish[9. Publish the site and Google Sheet]
  notes --> publish
```

## 1. List the plans

The CMS Landscape file, `CY2027_Landscape_202610.csv`, has one row per plan per county, with about 50 fields. Here is part of the example plan's Multnomah row:

```
Contract Plan Segment ID          = H1036_153_0
Plan Name                         = Humana Total Complete (HMO)
Organization Marketing Name       = Humana
Plan Type                         = HMO
Special Needs Plan (SNP) Indicator = No
Part C Premium                    = $0.00
In-Network Maximum Out-of-Pocket (MOOP) Amount = $5,150.00
Annual Part D Deductible Amount   = $700.00
Overall Star Rating               = 4.5
```

The pipeline keeps the plans that both counties sell. It removes plans that only people with Medicaid or people in institutions can get. 39 plans remain for 2027. `generated/plans.csv`, selected columns:

```
plan_id,plan_name,plan_type,organization,premium,moop_in_network,part_d_deductible,...
H1036-153-0,Humana Total Complete (HMO),HMO,Humana,$0,"$5,150",$700,...
```

## 2. Find each plan's PDFs

CMS does not link the PDFs. The URLs come from three sources:

1. Carrier websites. Claude sessions used a headless browser to read each carrier's plan pages. They wrote the links to `found.csv`. Humana needed no browser search, so this row is for a UnitedHealthcare plan:
   ```
   plan_ids,kind,url,found_via
   H3805-048-0,EOC,https://www.aarpmedicareplans.com/alphadog/AAOR27HP0418846_000,carrier plan page https://www.aarpmedicareplans.com/health-plans/details.html/97201/051/H3805048000/2027
   ```
2. The volunteers' Links sheet, copied to `links.csv`:
   ```
   plan_ids,kind,url
   H1036-153-0,EOC,https://assets.humana.com/is/content/humana/H1036153000EOC27pdf
   ```
3. URL patterns, for carriers that use a fixed pattern, such as Humana's `H1036153000EOC27pdf`.

For each plan and kind of document, the pipeline uses the first URL that it finds, in that order. `generated/documents.csv`:

```
plan_ids,kind,url,found_via
H1036-153-0,SB,https://assets.humana.com/is/content/humana/H1036153000SB27pdf,volunteers' Links sheet
H1036-153-0,EOC,https://assets.humana.com/is/content/humana/H1036153000EOC27pdf,volunteers' Links sheet
```

## 3. Download the PDFs and extract their text

The pipeline downloads each PDF. Code checks that the cover names the plan and says SB or EOC. Code also records the SHA-256 hash of the PDF. `generated/documents_checked.csv`, selected columns:

```
plan_ids,kind,...,sha256,pages,...
H1036-153-0,SB,...,ce13e925c0384896d725da85a06c14dfbd268b422134b85b58640c8d7c494220,24,...
H1036-153-0,EOC,...,64e05773e847b56e0eeb5425979d54996c5f1975307c9ae186f5af4fecafc44c,188,...
```

Then code turns each page into text that keeps the page's columns. Models read this text. The name of each text file is the hash of its PDF. `generated/texts.csv` records the hashes of the text files. Part of SB page 9, from `ce13e925c0384896.txt`:

```
=====PAGE 9=====
 SKILLED NURSING FACILITY (SNF)
 This plan covers up to 100 days in a SNF                  $10 copay per day for days 1-20
                                                           $221 copay per day for days 21-100
 AMBULANCE
 Air                                                       20% of the cost
 Ground                                                    $325 copay per date of service
 TRANSPORTATION
                                                           Not Covered
```

A Cloudflare R2 bucket keeps the PDFs, texts and CMS files. Each file has its hash as its name, so every later run reads the same bytes.

## 4. Read facts from CMS data

Plan documents rarely state some values, such as a $0 deductible. Code turns the plan's Landscape and PBP fields into facts whose source is `Landscape` or `PBP`. These facts rank below every document. A rule uses one only when no document gives the value. The example plan's CMS facts in `generated/pbp_facts.csv`, selected rows and columns:

```
benefit             network  condition        cost_kind          amount  source     quotes
medical_deductible  in                        deductible         $0      PBP        pbp_d_inn_deduct_yn
moop                in                        out_of_pocket_max  $5,150  PBP        pbp_d_out_pocket_amt
part_d_deductible   any      not tiers 1,2,3  deductible         $700    Landscape  Part D Coverage Indicator, Annual Part D Deductible Amount, …
```

The quotes of a CMS fact name fields, not document text. So a value that comes from a CMS fact has no citation.

## 5. Claude reads facts from the PDFs

For each document and each benefit group, such as ambulance, the pipeline sends one prompt to Claude. This Claude is the **reader**. The prompt holds:

- the task and the rules for quoting,
- the words each field of a fact may use,
- only the pages that mention the group.

Here is the real prompt for the example plan's SB and the ambulance group. `…` marks the parts that this page leaves out:

```markdown
# Task

You help Medicare counselors compare plans. Read the pages below from a plan's SB for plan year 2027, and list every
benefit fact they state about the benefits named below. A wrong fact is much worse than a missing one.

The document covers these plans:
- H1036-153-0: Humana Total Complete (HMO)

Seen in Humana documents: A benefit row lists each setting's cost on its own line, as in "$450 copayment – Outpatient Hospital".
…
benefit:
- `ambulance`: Ambulance services, ground and air, priced together
- `ambulance.ground`: Ground ambulance
- `ambulance.air`: Air ambulance, by airplane or helicopter

setting:
- `any`: The document names no setting, or one cost covers every setting
- `outside_us`: Outside the United States and its territories, as in a worldwide emergency benefit, …
…
A quote is text copied exactly from one page … Code checks that each quote occurs exactly once on its page, and that
the quotes show every number in the amount.
…
## Pages

=====PAGE 6=====
 WORLDWIDE COVERAGE
 If you have an emergency or urgently needed                • Emergency ambulance: $325 copay per date of
 service outside of the U.S and its territories, you will     service
…
=====PAGE 9=====
…
 AMBULANCE
 Air                                                       20% of the cost
 Ground                                                    $325 copay per date of service
```

Claude Opus (high effort) answered with three facts. It used 3,479 input tokens and 954 output tokens:

```json
[{"plan_id": "H1036-153-0", "benefit": "ambulance.air", "setting": "any", "network": "in", "covered_by": "medicare",
  "cost_kind": "coinsurance", "amount": "20%", "page": 9, "quotes": ["20% of the cost"]},
 {"plan_id": "H1036-153-0", "benefit": "ambulance.ground", "setting": "any", "network": "in", "covered_by": "medicare",
  "cost_kind": "copay", "amount": "$325", "unit": "per date of service", "page": 9,
  "quotes": ["$325 copay per date of service"]},
 {"plan_id": "H1036-153-0", "benefit": "ambulance", "setting": "outside_us", "network": "in", "covered_by": "medicare",
  "cost_kind": "copay", "amount": "$325", "unit": "per date of service", "page": 6,
  "quotes": ["Emergency ambulance: $325 copay per date of"],
  "note": "Worldwide coverage row. The network is not stated, so the in-network default is used. ..."}]
```

The same prompt for the 188-page EOC got five facts, including:

```json
{"plan_id": "H1036-153-0", "benefit": "ambulance.ground", "setting": "any", "network": "in", "covered_by": "medicare",
 "cost_kind": "copay", "amount": "$325", "unit": "per date of service", "condition": "Emergency Ambulance", "page": 46,
 "quotes": ["In-Network: Emergency Ambulance $325 copayment per date of service regardless of the number of trips – Ground Ambulance"]}
```

The pipeline saves every answer under a hash of its model, effort and prompt. A rerun with the same prompts uses the saved answers again and calls no model. R2 keeps the saved answers as packs, and `lock.json` pins the packs. `pipeline/store.py` copies them into `answers/`. `answers/e920fcee050a431f.json` holds the SB answer above:

```json
{"model": "claude-opus-5-5", "effort": "high", "task": "ce13e925c0384896.md",
 "reply": "```json\n[{\"plan_id\": \"H1036-153-0\", \"benefit\": \"ambulance.air\", ...}]\n```",
 "usage": {"input_tokens": 3479, "output_tokens": 954}}
```

The reader misses some facts. Some plans have values with missing parts. For a few of these plans, a second prompt lists the facts that the reader found. It asks for the missing facts.

## 6. Code and Claude check each fact

**Code** checks that each quote occurs exactly once on its page, so the site can highlight it. It also checks that the quotes show every number in the amount.
If a fact fails, the pipeline sends it back to the reader one time, with the reason. Every ambulance fact for the example plan passed, so this retry is from a UnitedHealthcare SB:

```
Failed:  {"benefit": "extras.chiropractic", "amount": "$15", "page": 6, "quotes": ["Medicare-covered $15 copay"]}
         -> quote not found exactly once on its page: "Medicare-covered $15 copay"
Retry:   {"benefit": "extras.chiropractic", "amount": "$15", "page": 6,
          "quotes": ["$15 copay", "manual manipulation of the spine to correct"]}
```

The page text shows those words on one line, but the PDF keeps them apart. So the site cannot highlight that quote.

**A verifier** (Claude Opus, medium effort) compares every fact with its pages. Code adds **decoys** to the facts. A decoy is a real fact with a different plan, network or setting. If the verifier accepts a decoy, the run fails.
The SB's ambulance facts got no decoys. Here are two of the 14 items from the lab and test facts of the same SB:

```json
{"id": 3,  "benefit": "tests.diagnostic", "setting": "office.specialist", "amount": "$30", "page": "6", "quotes": ["… Specialist's office: $30 copay • Urgent care center: $40 …"]}
{"id": 12, "benefit": "tests.diagnostic", "setting": "office.specialist", "amount": "$40", "page": "6", "quotes": ["… Specialist's office: $30 copay • Urgent care center: $ …"]}
```

Item 12 is a decoy, made from the urgent care fact. The verifier answered:

```json
{"id": 3,  "ok": true,  "reason": "Page 6 Diagnostic procedures and tests row: specialist's office $30 copay."},
{"id": 12, "ok": false, "reason": "Page 6 Diagnostic procedures and tests row: specialist's office is $30. The $40 is the urgent care center."}
```

The verifier also rejects real facts it doubts. It rejected the SB's worldwide ambulance fact:

```json
{"id": 1, "ok": false, "reason": "The page 6 Worldwide Coverage section does list emergency ambulance at $325 per date of service.
  However, Medicare does not cover care outside the U.S., so this is a supplemental benefit, not 'medicare'. ..."}
```

The EOC's worldwide fact, which says `supplemental`, passed.

**A reviewer** (Claude Opus, high effort) checks facts last. Code runs the rules of step 7 on the verified facts. Then the reviewer checks each fact that a value would cite, with one fact in each prompt. A rerun uses the saved answers again.

The reviewer rejects some facts that the pipeline keeps, mostly because of how a value shows them. `machine/kept_rejected.csv` lists these facts. The list can only get shorter. A real rejection, from another plan:

```json
{"id": 0, "ok": false, "reason": "Page 6, Diagnostic Tests and Procedures row: office or freestanding cost is '$0 or 50% coinsurance'.
  Reporting only a $0 copay leaves out the 50% coinsurance alternative, and the page does not say when $0 applies."}
```

The accepted ambulance facts of the example plan, in `machine/document_facts.csv`, selected columns:

```
benefit           setting     network  condition                covered_by    cost_kind    amount  source  page
ambulance.ground  any         in       Emergency Ambulance      medicare      copay        $325    EOC     46
ambulance.ground  any         in       Non-Emergency Ambulance  medicare      copay        $325    EOC     46
ambulance.air     any         in       Emergency Ambulance      medicare      coinsurance  20%     EOC     46
ambulance.air     any         in       Non-Emergency Ambulance  medicare      coinsurance  20%     EOC     46
ambulance         outside_us  out      Emergency Ambulance      supplemental  copay        $325    EOC     46
ambulance.ground  any         in                                medicare      copay        $325    SB      9
ambulance.air     any         in                                medicare      coinsurance  20%     SB      9
```

2027 has about 7,800 accepted facts for 39 plans.

## 7. Rules turn facts into values

Each column has a rule. Claude wrote each rule in code from the domain expert's instructions. In `pipeline/present.py`, `COLUMNS` names the rule of each main column. `DVHA` names the rule of each DVHA column:

```python
COLUMNS = {..., "AB_ambulance": ambulance, ...}
```

The Ambulance rule, in pseudocode:

```
line 1 (in the U.S.):
  facts = ground and air trips, in network, Medicare-covered, priced
  keep the facts from the best source: EOC, then rider, then SB, then CMS
  show the dollar range, "or", the percent range        -> "$325 or 20%"

line 2 (outside the U.S.), first match wins:
  facts = trips with setting outside_us, from the best source
  priced       -> show the range                        -> "$325"
  covered      -> line 1's value
  not_covered  -> "not covered"
  no facts     -> the EOC's emergency care abroad: covered -> "EOC unclear", excluded -> "not covered"
```

Each line cites the quotes of the facts it used. `generated/presented.csv` has one row per citation:

```
sheet,plan_id,column,line,value,url,pdf_page,quote
main,H1036-153-0,AB_ambulance,1,$325 or 20%,…H1036153000EOC27pdf,46,In-Network: Emergency Ambulance $325 copayment per date of service regardless of the number of trips – Ground Ambulance
main,H1036-153-0,AB_ambulance,1,$325 or 20%,…H1036153000EOC27pdf,46,Non-Emergency Ambulance $325 copayment per date of service regardless of the number of trips – Ground Ambulance
…
main,H1036-153-0,AB_ambulance,2,$325,…H1036153000EOC27pdf,46,Worldwide Coverage $325 copayment per date of service regardless of the number of trips – Emergency Ambulance
```

Rules write every value to the sheets, `generated/main_chart.csv` and `generated/dvha.csv`. If only CMS facts support a line, that line has no citation.

Some rules also use the plan's facts to write a `caveat` to `generated/caveats.csv`. If only genetic tests give a lab price, the Tests/Labs rule tells the volunteer:

```
sheet,plan_id,column,kind,comment,pdf_page,quote
main,H2923-001-0,K_tests_labs,caveat,"In the labs range, the 20% is for genetic testing (EOC page 86).",86,Office or Freestanding location: 20% coinsurance
```

Since present 37, the rules also write a `contradiction` note in some main cells. They do this where the volunteer chart shows a price that the cell does not show. This note goes before any caveat.

## 8. Claude writes notes

Some values need an explanation that no rule gives. In `pipeline/notes.py`, Claude Opus reads a cell and the pages that the cell cites. Then it writes one note or no note to `generated/notes.csv`. Version 3 reads 24 cells. The pipeline keeps a note only if its quote is on its page.

A **note** explains a cell to volunteers. The site shows Claude's note only if no caveat from a rule and no comment from a Claude session explains the cell. A `caveat`, in lavender, gives a known detail that the value leaves out. A `question`, in yellow, points to something that the documents do not make clear. A `contradiction`, in orange, is for a cell where the volunteer chart and the documents disagree. It says what each one shows. `generated/notes.csv`, selected columns:

```
sheet,plan_id,column,kind,comment,pdf_page,quote
main,H2923-009-0,I_outpatient_surgery,caveat,"EOC page 95 lists ASC surgery as two charges: 50% coinsurance for the facility plus 30% coinsurance for the professional services. …",95,surgery at an ASC - professional
dvha,H2923-009-0,I_alt_care_otc_travel,caveat,"EOC page 70 says the $25,000 limit on care outside the U.S. is per lifetime, not per year. …",70,"up to $25,000 per lifetime"
```

The notes step never sees the volunteer chart. So where the volunteer chart of the DVHA sheet is different from the documents, a Claude session writes the note in `comments.csv`. The cell shows this note before any caveat. The `cell` column of each comment holds the value that the comment explains. If the cell shows a different value, a test fails. `note_facts.csv` lists the cited facts of the cell that each comment is about.

## 9. Publish

A merge to main builds the site from the sheets, `presented.csv`, the notes and the caveats. If an EOC or rider cites a cell, the site leaves out the SB citations of that cell.
The `pdxplans` Cloudflare Worker serves the site at [pdxplans.org](https://pdxplans.org). It also serves the PDFs from R2. The same build updates the volunteers' Google Sheet in place, so their comments stay on their cells. The Details tab of the Sheet lists every fact.

## Reproducible runs

- **Pinned versions.** `steps.json` pins each model step's version, such as `{"document_facts": 38, "present": 32}`.
- **Three-stage deploys.** Only workflows on main can call the Claude API. A new version goes through three stages:
  1. The new version merges, but `steps.json` does not pin it.
  2. The Pipeline workflow runs the new version on main and uploads a pack of the new answers. Then it pushes a branch whose `lock.json` names the pack, such as `pipeline/2027-41966948424`.
  3. A pull request from that branch pins the version.
- **Built tables.** Git keeps the inputs, the rules and `lock.json`, which pins the packs of saved answers in R2. Git does not keep the tables that the steps write. `pipeline/tables.py` builds these tables again from the files in git, in about 2 minutes, with no API access. These tables are the CMS tables, `documents.csv`, `document_facts.csv`, the sheets, `presented.csv` and `caveats.csv`. Each main build loads all of them into D1, and the site's Tables view shows them. "How it's made" links to each D1 table there.
- **Pull request checks.** `reproduce` runs the pipeline again from R2 and the saved answers, with no API access. Then it runs the checks on the data that it built. Its summary lists each sheet cell that the pull request changes. `build` runs the code tests, which see no built data. It also builds the site and opens each linked PDF.
