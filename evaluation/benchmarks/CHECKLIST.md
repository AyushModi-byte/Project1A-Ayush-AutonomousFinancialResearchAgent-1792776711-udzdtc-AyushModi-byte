# Checklist for authoring a gold summary

Do this once per company (Microsoft, Apple, Tesla). Tick every box before setting `status: AUTHORED`.

## Sources

- [ ] I am using the company's own filings from sec.gov (EDGAR), not a news site or a data vendor.
- [ ] I have the latest 10-K and I know its **accession number** (EDGAR lists it as
      `0001234567-26-000001`; it is also in the filing's URL without the dashes).
- [ ] I picked one fiscal year and wrote it in the company's own calendar (for example Microsoft's
      fiscal year ends in June, so `FY2025` is the year ended June 2025).

## Key facts (at least 5)

- [ ] Each number was read by me from the filing's financial statements or notes.
- [ ] Each fact has: `metric` (a name from `config/metrics_registry.yaml`), `period`, `value`
      exactly as printed, `unit`, `scale` as printed (a statement "in millions" is `scale: millions`),
      and a `citation` with the filing's accession number.
- [ ] Revenue, operating income, net income and diluted EPS are among them.
- [ ] No fact came from a report this system produced.

## Themes (at least 3)

- [ ] Each theme is something a good analyst's report on this company must cover.
- [ ] Each has two or more `terms` (words or phrases the filing itself uses) so a report that covers
      the theme in other words still matches.

## Risk factors (at least 3)

- [ ] I copied the headings from Item 1A of the same 10-K and recorded its accession number.

## Finish

- [ ] `authored_by` and `authored_on` are filled in.
- [ ] `python -m scripts.check_gold` prints OK.
- [ ] I did not leave a `<placeholder>` anywhere.
