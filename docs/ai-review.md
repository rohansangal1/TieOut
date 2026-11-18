# AI review comments

The AI reviewer explains and ranks the rule reviewer's findings. It does not find bugs of its own
in v1. Design and reasoning: `docs/ai-review-design.md`.

```bash
pip install -e ".[dev,ai]"                       # needs ANTHROPIC_API_KEY in .env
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
| 3. Call | `llm/client.py` | One call to the model (`configs/ai.yaml`, Sonnet-class), asked for a JSON reply that must match a schema (structured outputs, `output_config.format`): title, severity, explanation, impact, fix, cited facts, confidence. Forcing a tool call (`tool_choice`) is rejected by current Sonnet models, so it is not used. |
| 4. Check | `review/citations.py` | Every number in the comment must match, after rounding, a fact cited in the same sentence. |
| 5. Retry or fall back | `review/ai.py` | If the check fails, one retry with the problems listed. If it still fails, or the API errors, the finding keeps the rule's own message. The model never removes a finding. |
| 6. Rank | `review/ai.py` | By severity, then by the code-computed move in the target price. |

Responses are cached in `data/cache/llm/` (git-ignored), keyed by a hash of the request. The cache
holds responses only, not prompts. A re-run with the same inputs costs nothing and gives the same
comments. The SDK has no temperature setting, so the cache is what makes runs repeatable.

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
