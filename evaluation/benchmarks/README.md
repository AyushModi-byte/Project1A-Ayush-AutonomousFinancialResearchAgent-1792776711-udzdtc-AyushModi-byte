# Gold benchmark summaries (P41; PRD §66)

The benchmark compares a research report with a **human-written gold summary** of the same company.
The ZeTheta human benchmark reports were not supplied, so **you** write concise gold summaries for
Microsoft, Apple and Tesla from their primary SEC filings. The system builds the machinery to load,
validate and compare them; it never writes gold content, because a benchmark the system wrote
would only measure the system against itself (CLAUDE.md §0.2).

## State today

`gold/microsoft.yaml`, `gold/apple.yaml` and `gold/tesla.yaml` are **NOT_AUTHORED stubs**. A stub
must stay empty (the validator refuses a stub with content). While a company's summary is a stub,
every benchmark metric for that company reports `NOT_AVAILABLE` with that reason, and the dashboard
shows them as such.

## What to write (about two hours per company)

Follow `CHECKLIST.md`. In short, from the company's latest 10-K (and 10-Q if you want the latest
quarter):

1. **At least 5 numeric key facts** - revenue, operating income, net income, diluted EPS, and one or
   two more you consider essential - each with the fiscal period, the value as printed, its scale,
   and the filing's **accession number** (and the sec.gov link). Read each number from the filing
   yourself; do not copy it from a report the system produced.
2. **At least 3 required themes** - what a good analyst's report on this company must cover - each
   with the words or phrases whose presence shows it is covered.
3. **The risk-factor reference** - the 10-K accession and at least 3 risk headings copied from
   Item 1A.

Start from `templates/gold_template.yaml`, save as `gold/<company>.yaml`, set `status: AUTHORED`.

## Check your file

```
python -m scripts.check_gold            # validates every file under gold/
```

The validator refuses, and lists, every problem: a fact without an SEC accession number, an unknown
unit or scale, a repeated id, too few facts/themes/risks, a missing author or date, a stub with
content. Fix and re-run until it says OK.

## Then

```
python -m scripts.evaluate_run <run-dir> --challenge 1 --benchmark          # comparison metrics
python -m scripts.evaluate_run <run-dir> --challenge 1 --benchmark --judge  # and the pairwise judge
```

Once at least one summary is authored, the judge can be calibrated against your reading (TD-207) and
the benchmark section of the dashboard fills in.
