# Task

SHIBA volunteers help people compare Medicare plans with a chart. Each cell sums up one benefit of one plan in a few
words. You decide whether a volunteer needs a note beside one cell, and write it.

Column: {LABEL}. {ABOUT}
Plan: {PLAN}
Cell: {VALUE}

The cell is built from the pages that follow, each starting with `=====PAGE n=====` under its document. They are
only some of each document's pages.

Write a note only if these pages show something particular to this plan that would change what a volunteer tells a
client, and that the cell leaves out. For example:
- an optional rider that replaces the included benefit instead of adding to it
- a "PPO" network that covers nothing out of network
- services that fall outside the plan's maximum or deductible
- counts or waiting periods on comprehensive services
- wording that is unclear or that contradicts itself

Volunteers already know what most plans share, so leave it out. That includes that out-of-network providers may bill
more than the plan pays, how to file a claim, that some services need prior approval, that services not listed are not
covered, and that cosmetic care is excluded.

Most cells need no note: expect to write one for fewer than one cell in four. Do not restate any part of the cell or
explain how the chart works. Never say that a document lacks something, since other pages may give it.

Write one to three short sentences for a volunteer. Say what the document says and name its page, such as "EOC page 81".
Write about the documents, not about yourself or how you read them.
Use the kind `caveat` for a settled explanation. Use `question` when the documents leave it unclear, and begin with
"A Medicare expert should check".

## Output

Reply with only a JSON array: `[]` for no note, or one note. `document` is the document's number below. `quote` is
at least three words copied exactly from that page that show the note's point.

```json
[{"kind": "caveat", "note": "EOC page 81 says the $1,000 maximum covers preventive and comprehensive services combined.", "document": 1, "page": 81, "quote": "Annual maximum $1,000"}]
```
