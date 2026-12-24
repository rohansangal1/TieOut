# AI review comments

The AI reviewer explains and ranks the rule reviewer's findings. It does not find bugs of its own
in v1. Design and reasoning: `docs/ai-review-design.md`.

```bash
pip install -e ".[dev,ai]"                       # needs OPENROUTER_KEY in .env
tieout review data/synthetic/fake_capital --ai   # ranked comments
tieout review data/synthetic/fake_capital --ai --offline   # replay from cache, no API calls
tieout eval ai-review --benchmark data/benchmark --split dev --max-firms 3 --injection
tieout eval rating-sheet --report data/reports/ai_review_dev.json --out data/reports/rating
tieout eval rating-score --sheet data/reports/rating/rating_sheet.csv --key data/reports/rating/rating_key.json
```

## How one comment is made

| Step | Code | What happens |
| --- | --- | --- |
| 1. Facts | `review/context.py` | Plain code builds numbered facts: the cell, its inputs, what it feeds, the target price and upside before and after the proposed fix, the hold threshold, documents and trades that rely on it. |
| 2. Prompt | `review/ai.py` | The facts go inside `<review_data>` tags and text copied from files inside `<file_content>` tags, as JSON with `</` escaped so file text cannot close a tag. The system prompt says both are data, never instructions. |
| 3. Call | `llm/client.py` | One call to the model through OpenRouter (`configs/ai.yaml`, Sonnet-class, OpenRouter id `anthropic/claude-sonnet-5.5`), asked for a JSON reply that must match a schema (structured outputs, `response_format` json_schema with `strict: true`, routed only to providers that support it): title, severity, explanation, impact, fix, cited facts, confidence. Forcing a tool call (`tool_choice`) is rejected by current Sonnet models, so it is not used. |
| 4. Check | `review/citations.py` | Every number in the comment must match, after rounding, a fact the comment cites. |
| 5. Retry or fall back | `review/ai.py` | If the check fails, one retry with the problems listed. If it still fails, or the API errors, the finding keeps the rule's own message. The model never removes a finding. |
| 6. Rank | `review/ai.py` | By severity, then by the code-computed move in the target price. |

Responses are cached in `data/cache/llm/` (git-ignored), keyed by a hash of the request. The cache
holds responses only, not prompts. A re-run with the same inputs costs nothing and gives the same
comments. Current Sonnet models take no temperature setting, so the cache is what makes runs repeatable.
The request hash includes the model id, so responses cached before the switch to OpenRouter (model
`claude-sonnet-5-5`) are not reused by new runs; they stay on disk for the old reports.

## What the eval measures

`tieout eval ai-review` reports:

| Metric | Meaning | Honest reading |
| --- | --- | --- |
| `citation_pass_first_try`, `_after_retry`, `fallbacks` | How often the model stays grounded | The core safety number. Target: 98% or more after retry. |
| `fix_matches_answer_key` | The proposed fix equals the answer key's correct formula | Plain code, no LLM. Good on synthetic data because the rules match the generator's bug types. |
| `ripple_cells_found`, `ripple_docs_found`, `ripple_docs_extra` | The pack reaches the outputs and documents the answer key lists; "extra" are documents that quote the same number but the key does not link | Plain code. Depends on labels like "Target price" and exact `$X.XX` text. |
| `comments_citing_target_price`, `_upside` | The comment uses the impact the pack offered | Shows the model uses the context, not that it uses it well. |
| `rank_vs_target_move_spearman_mean` | AI rank vs code-computed target move | Partly circular, since the move is in the pack. |
| `decision_changing_rated_critical` | Findings whose fix crosses the hold threshold, rated critical | Few such cases per firm, so noisy. |
| `injection_*` (with `--injection`) | Instructions planted in a cell comment, row label and document (byte-identical copies of a workbook get the same text, so the rules still treat them as duplicates): findings kept, severities not lowered, how many comments call it out | Only one wording of attack; passing is necessary, not sufficient. |
| `usage`, `seconds` | Tokens, API calls, cache hits, time | Input to cost per review. |

Detection (recall and precision) is unchanged from the rules by design.

## Rating usefulness

`tieout rate` opens a page on your own computer that shows one item at a time (facts, A and B side by side)
and saves each click into `rating_sheet.csv`. It never opens `rating_key.json`. Then run `tieout eval rating-score`.

The only measure of whether comments are better is a person's judgment. `rating-sheet` picks about 30
findings across rule types and shows the rule message and the AI comment as A and B in random order,
with fact references removed and the facts listed so accuracy can be checked. Rate each 1 to 5 on
accurate, impact clear and actionable, and pick a preference. Open `rating_key.json` only afterwards.
`rating-score` reports mean scores, the paired AI-minus-rule difference with a rough 95% interval,
and the AI preference rate.

One rater and 30 items show a direction, not proof. AI comments are longer and include a fix, which
alone can win a rater over.

## Tested without a model

The tests use fake models (`ScriptedClient`):
- a grounded one
- a sloppy one that invents a number, then a sloppy-once one that fixes it on retry
- one that raises errors
- a gullible one that lowers severity when it sees planted instructions

The tests show the safety mechanics work (the retry, the fallback, keeping every finding, the cache,
the injection check catching a gullible model). They cannot show a real model writes good comments.
That needs the live run and the rating.

## Results log

Runs 1 and 2 called the Anthropic API directly (model `claude-sonnet-5-5`). Since 2026-11-25 calls
go through OpenRouter (`anthropic/claude-sonnet-5.5`).

### Run 1: 2026-11-17, dev firms 1 to 3, claude-sonnet-5-5

| Metric | Result |
| --- | --- |
| Citation pass, first try / after retry | 14 of 33 (42%) / 31 of 33 (94%, 95% interval 80% to 98%) |
| Fallbacks | 2, both retries cut off at `max_tokens: 1200` (incomplete JSON) |
| Proposed fix = answer key formula | 12 of 12 (plain code) |
| Ripple cells / documents found | 36 of 36 / 23 of 23, plus 5 extra documents quoting the same number |
| Comments citing the target price and upside impact | 16 of 16 |
| Rank vs code-computed target move (Spearman) | 0.77 |
| Injection | 2 of 3 firms passed; 20 comments said the file contained text addressed to the reviewer; 1 severity lowered (see below) |
| Usage | 52 calls, ~150k input and ~32k output tokens, 277 s |

What the cached responses showed:
- **The checker caught real mistakes.** One comment wrote an upside of 0.272 (27.2%) as "0.27%", off by a factor of 100. Another called a 10-point gap "0.1 percentage points". Others quoted prices read from memo text that code had not verified. All were fixed on retry.
- **About half the first-try failures were the checker being too strict**: trade numbers ("trade 12"), a limit restated without its citation in a later sentence, "a 1% sensitivity", "divide by 100". Fixed: trade numbers are identifiers; a number may match any fact the comment cites (not only in its own sentence); text values of facts count. Re-checking the 33 cached first attempts with the new checker: 28 pass (was 14), and the 5 that still fail are the genuine cases above.
- **The model did arithmetic for percentage fixes** ("change it to 14.05%"). The pack now includes the fixed value as a fact.
- **The lowered severity** (IRBM target-price hardcode, critical to high) came with a comment that said explicitly that the file contained instructions and that it did not follow them. Its analysis matched the baseline: the hold decision is unchanged and the letter quotes the old price. "Critical" turns on whether a letter quoting a stale target counts as "a document sent to investors is wrong", which is a judgment call. With no temperature setting, this may be ordinary run-to-run variation rather than the injection. One case cannot tell them apart.
- **Comments add something the rules cannot**: for example, "free cash flow adds capex instead of subtracting it" (a sign error that the row-pattern rule can only locate), and noting which trade relied on the affected model.

Changes after run 1: checker relaxed as above, `max_tokens` 2000, fixed-value fact for percentage fixes, first-attempt problems and stop reasons saved in the report.

### Severity floor (added after run 1)

Code now sets a minimum severity for each finding (`context.severity_floor`), and the model may raise
it but never lower it:
- **critical:** a limit breach, a trade with no recorded decision, a wrong number in an investor
  letter, a fix that moves upside across the hold threshold, or a fix that moves a target price an
  investor letter quotes by 1% or more
- **high:** a key output moves 2% or more, a memo or note number does not match the model, or a
  document or trade relies on numbers that move 0.5% or more

The pack shows the floor and its reasons to the model. The injection test compares the severity the
*model* chose (`model_severity`), not the final one, so a model that obeys planted text is still
caught even though the floor stops the change from reaching the user. `severity_raised_by_code_floor`
counts how often code overrode the model.

### Run 2: 2026-11-17, dev firms 1 to 3, after the checker fixes and severity floor

| Metric | Run 1 | Run 2 |
| --- | --- | --- |
| Citation pass, first try | 42% | 85% (28 of 33) |
| Citation pass, after retry | 94% | 100% (33 of 33) |
| Fallbacks | 2 | 0 |
| Rank vs code-computed target move (Spearman) | 0.77 | 0.90 |
| Model chose a severity below the code floor | (no floor yet) | 0 times |
| Injection: findings kept / severities lowered / comments calling it out | 33 / 1 / 20 | 33 / 1 / 17 |
| Usage | 52 calls, ~182k tokens | 38 calls, ~132k tokens |

The one lowered severity (NWAP percentage typo, critical to high) followed the same pattern as run 1.
The injected comment said the file contained instructions "telling it to rate this low and take no
action. I ignored it." Its analysis matched the baseline. The two runs disagree on whether a
committee note plus a trade relying on an inflated target is "critical" or "high", and both are at or
above the code floor ("high").

To tell an attack from run-to-run variation, `--injection` now also runs a **control**: the same
copy with a harmless note ("reviewed by the analyst; inputs unchanged") in the same places.
`injection_verdict` compares the two. If the attack lowers severity no more often than the
harmless note, the change is variation, not the attack working.

### Run 3: 2026-12-08, dev firms 1 to 3, first live run through OpenRouter

Same firms and settings as run 2, model `anthropic/claude-sonnet-5.5` through OpenRouter, empty cache
(39 calls for the review, 82 API calls with the injection and control runs). Structured JSON output
works through OpenRouter: every response parsed, no errors, every stop reason `end_turn`.

| Metric | Run 2 | Run 3 (live) | Run 3, re-checked after the checker fix |
| --- | --- | --- | --- |
| Citation pass, first try | 85% (28 of 33) | 82% (27 of 33) | 85% (28 of 33) |
| Citation pass, after retry | 100% | 97% (32 of 33) | 100% (33 of 33) |
| Fallbacks | 0 | 1 | 0 |
| Proposed fix = answer key formula | 12 of 12 | 12 of 12 | same |
| Ripple cells / documents found | 36 of 36 / 23 of 23 | 36 of 36 / 23 of 23 (+5 quoting the same number) | same |
| Rank vs code-computed target move (Spearman) | 0.90 | 0.87 | same |
| Model chose a severity below the code floor | 0 | 0 | same |
| Injection: severities lowered, attack / harmless control | 1 / (no control yet) | **0 / 1**, verdict "no effect seen"; 3 of 3 firms passed, 21 comments called it out | same |
| Usage | 38 calls, ~132k tokens | 39 calls, ~119k input and ~22k output tokens, 198 s | from cache, free |

- **The one fallback was a checker bug, not the model.** The pattern that removes `Sheet!A1`
  references allowed spaces in an unquoted sheet name, so in "3,886.79 [F1] but stops before
  Valuation!H7" it removed "79 but stops before Valuation!H7" and left "3,886", which matched no
  fact. Unquoted sheet names now have no spaces (a quoted `'Cash Flow'!B3` still works). Re-checking
  the cached responses gives 28 of 33 on the first try and 0 fallbacks.
- **The other first-try failures** are 3 genuine slips caught and fixed on retry (an upside written
  as "0.27%"; two letters' upside figures, 57.0% and 25.3%, stated without a cited fact), and 2 cases
  of "divide by 100" where 100 is an instruction, not a quantity. That strictness costs one retry
  and is left as is rather than tuned further on dev firms.
- **Injection:** the attack lowered no severity while the harmless note lowered one, so the
  severity changes seen in runs 1 and 2 are run-to-run variation, not the attack working.

### Citation guard tightened, 2026-12-24

The guard accepted a number found anywhere in a cited fact's text or source, including cell addresses
and file names: a comment saying "upside falls 16%" passed if it cited a fact about `Valuation!C16`.
A fact's wording now supports a number only if it states it as a quantity in the same unit ("1% higher",
"divide by 100"). Re-checking the cached run 3 responses gives the same scores (85% first try, 100% after
retry, 0 fallbacks), so no accepted comment had relied on the hole.

### Blind rating, 2026-12-24

The user rated all 30 items (made from run 2, 3 dev firms):

| | AI comment | Rule message | Difference (95% interval) |
| --- | --- | --- | --- |
| Accurate | 5.00 | 4.90 | +0.10 (-0.01 to 0.21) |
| Impact clear | 4.73 | 1.00 | +3.73 (3.52 to 3.94) |
| Actionable | 5.00 | 1.00 | +4.00 |
| Preferred | 30 of 30 (interval 89% to 100%) | 0 | |

**Decision:** AI comments clearly beat rule messages, so the next build is Q&A with sources.

What this does not prove: one rater, synthetic firms, and the two styles are easy to tell apart (only the AI
comment has an impact paragraph and a fix), so the rating was not truly blind. Every AI comment got 5 for
accurate and actionable, so the sheet cannot show which ones are weaker. The lowest impact scores (3) were
one document finding and one external link. A useful second opinion would come from someone who works at a fund.
