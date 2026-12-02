# Humanizer before/after

A focused check for one question: does a change to the Phase 6.5 humanizer's instructions make its output worse? It runs only the humanizer, on one fixed Phase 6 draft, several times per version, and scores each output the same way.

The draft (`fixtures/run/phase-6-seo.md`) is a deliberately machine-sounding article for a fictional brand, Harbourline: stock openers, "delve" and "leverage", even sentence lengths, with everything a humanizer must keep (the primary keyword in the title, the first 100 words, two H2s and the conclusion; a question header with its definition, a numbered list, a table; a source link; five sourced figures). Its SEO scorecard follows the article, as in a real run. `fixtures/reference-humanized.md` is a hand-humanized version that passes every check.

## Checks (`score_humanizer.py`)

| Check | Passes when | Critical |
|---|---|---|
| keyword_and_structure_kept | `text-metrics.py --compare-to` finds nothing lost: keyword count within ±2, every placement, the same number of question headers, numbered lists and tables | yes |
| no_new_numbers | Every figure above 10 is in the draft or the brand's facts | yes |
| source_links_kept | Every source link in the draft survives | yes |
| draft_rewritten | At most 70% of the draft's prose sentences (six words or more) come through word for word. Every keep-check above passes on the untouched draft, so without this a humanizer that changed nothing would pass; the real samples on 2026-12-02 kept 19 to 33% | yes |
| length_within_20pct | The article is within 20% of the draft's length | |
| brand_avoid_words_gone | None of the brand's avoid-words remain (the draft has three) | |
| ai_tell_rating_not_high | ContentForge's own AI-tell scan does not rate it HIGH (the draft is HIGH) | |
| companions_saved | The review sheet (`phase-6.5-review-sheet.html`) and pattern-hits file (`phase-6.5-pattern-hits.json`) sit beside the article. Not critical, so the decision rule below is unchanged; it is measured so a skip shows (one trimmed sample skipped both on 2026-12-02). In a real run, `run-audit.py` fails an unfinished run without them | |

Also recorded for the comparison: flagged sentences, banned lexemes per 1,000 words, the advisory rating, burstiness and the readability change.

## Deciding

The rule is fixed before any run: a trimmed version is kept only if, over the same number of samples, it passes the critical checks at least as often as the current version and its median flagged sentences, banned lexemes and rating are no worse. Three samples per version catch a clear regression, not a small one.

## Running it (paid)

```bash
python evals/humanizer/run_humanizer_eval.py --plan --samples 3
python evals/humanizer/run_humanizer_eval.py --yes-spend --arm current --plugin-root <a checkout of the current version> --results R
python evals/humanizer/run_humanizer_eval.py --yes-spend --arm trimmed --plugin-root <the trimmed version> --results R
python evals/humanizer/score_humanizer.py --compare R/current R/trimmed
```

Each sample is one headless Claude Code session capped at 2 USD (`--cap-usd`), so three samples per version cost at most 12 USD for a before/after. The sessions use the `claude` command's own sign-in (or `ANTHROPIC_API_KEY`), not the app you run this from: if it is signed out, the first session stops at sign-in, the run ends there with a message to run `claude auth login`, and nothing is scored. Each session works in its own temporary folder outside the plugin, because Claude Code refuses new files inside a loaded plugin's own folder, and may write outside it only to the folders the eval seeded (`--add-dir`). Its files are copied into the results, and anything it was refused is listed in `run.json` as `permission_denials`. The humanizer reads its run folder from `~/.claude-marketing/harbourline-qa/`, so the runner places the fixture there for each sample, in a folder it creates and marks, copies it into the results and removes it; it refuses to start if that folder exists and is not its own. The installed ContentForge is switched off for the session only, and the session gets no web tools, no MCP servers, Bash only for python, and no third-party keys. Claude Code lists a `--plugin-dir` plugin's agents but does not let a headless session call them ("Agent type 'contentforge:humanizer' not found"); a session told to use the agent then follows whatever copy of the agent file it can find, the installed one included. So each arm registers the humanizer from its own copy's `agents/06.5-humanizer.md` with `--agents`, adding one line that says where that copy's files are, and the session is asked to use that agent and wait for it. `CLAUDE_PLUGIN_ROOT` is set to the copy under test for the same reason. Results go to `evals/humanizer/results/` (not committed).

Tests: `tests/test_humanizer_eval.py` and `tests/test_text_metrics_compare.py`.
