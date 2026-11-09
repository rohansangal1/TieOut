# Vision and problem

## One line

Tieout is Greptile for finance: a living graph of a firm's models, data, positions, documents and decisions, with an agent that reviews every change and tells every affected role what it means.

## The problem

Finance work breaks at the handoffs between roles, and nothing checks those handoffs automatically.

- **Handoffs run on email and copied numbers.** An analyst's model feeds the portfolio manager's decision, the trade, the risk report and the investor letter. Each step re-types or pastes the number from the step before.
- **There is no pull request.** Spreadsheets have no version control, no diffs, no tests and no CI. Files end up named `Nike_model_v12_FINAL_jd_edits_FINAL2.xlsx`.
- **Review is manual.** Seniors "tick and tie" decks by hand, investment committees question conclusions rather than formulas, and bank model validation takes weeks.
- **Errors are common.** In a public set of over 15,000 Enron spreadsheets, 24% of those with formulas contained an Excel error (Hermans and Murphy-Hill, ICSE 2015).
- **Firms forget why.** Two years on, nobody can say which model version justified a position.

## How the work flows today

1. Research: an analyst finds an idea in filings, calls and industry data.
2. Model: the analyst builds an Excel forecast and valuation. This is finance's "code".
3. Decide: the analyst pitches the portfolio manager (PM) or investment committee. This is the closest thing to a PR review.
4. Execute: a trader places the order.
5. Settle: operations confirms shares and cash moved and reconciles records.
6. Monitor risk: the risk team checks exposure and limits daily.
7. Report: investor letters and regulatory filings, built from everything above.

## What Tieout does

One graph of the whole firm, and an agent at every handoff, in four modes:

| Mode | What it does |
| --- | --- |
| Reviewer | Checks each change before it goes out (the Greptile part) |
| Watcher | Pushes a change to every role it affects downstream |
| Librarian | Answers questions and explains connections, with sources |
| Assistant | Drafts follow-up work for a person to approve |

## Worked example

An analyst cuts a company's China revenue forecast:

| Role | What Tieout says |
| --- | --- |
| Analyst | Revenue falls 6% and the target price drops from $120 to $108; cell D14 still uses last quarter's FX rate |
| PM | The thesis behind the position changed; upside is now 14%, below the 15% hold rule |
| Risk | Adding to the position would take sector exposure to 23% against a 25% limit |
| Investor relations | The draft letter still quotes the old $120 target |
| Anyone, later | "Why do we own this?" answered from the graph, with the memo and model version |

Figures are illustrative. Only a graph that spans every role can produce rows two to five.

## First customer

Small hedge funds and investment firms with 5 to 30 people: a short chain from analyst to letter, people who cover several roles, quick decisions, and no expensive lineage tools.

## Market

| Player | Focus | Gap Tieout targets |
| --- | --- | --- |
| Greptile | AI review of code PRs using a codebase graph | Code only |
| Solidatus | Data lineage for large banks (BCBS 239) | Databases and pipelines; spreadsheets are hard to parse automatically |
| Collibra, Atlan, Informatica, Purview | Data catalogs and governance | Built for data teams, not analysts or PMs |
| Coherent, Mitratech | Spreadsheet discovery and risk control | Governance and audit, not per-change AI review |
| Copilot in Excel and similar | Help build one spreadsheet | No firm-wide context |
