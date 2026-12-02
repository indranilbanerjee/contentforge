"""The humanizer before/after eval (evals/humanizer): each check fails on its own
plant, the decision rule keeps a trim only when it is no worse, and the runner seeds,
collects and cleans its brand folder without a real session or the real home folder."""
from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

TESTS_DIR = Path(__file__).resolve().parent
EVAL_DIR = TESTS_DIR.parent / "evals" / "humanizer"
sys.path.insert(0, str(EVAL_DIR))


def _load(name, filename):
    spec = importlib.util.spec_from_file_location(name, EVAL_DIR / filename)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


sh = _load("score_humanizer", "score_humanizer.py")
rh = _load("cf_run_humanizer_eval", "run_humanizer_eval.py")
REFERENCE = sh.read_text(EVAL_DIR / "fixtures" / "reference-humanized.md")
DRAFT = sh.read_text(EVAL_DIR / "fixtures" / "run" / "phase-6-seo.md")


def failed(text):
    return {c["check"] for c in sh.score_output(text)["checks"] if c["ok"] is False}


class TestScorer(unittest.TestCase):
    def test_reference_passes_everything(self):
        self.assertEqual(failed(REFERENCE), set())

    def test_untouched_draft_keeps_everything_but_is_not_humanized(self):
        # it used to pass the critical checks: every one of them asks what was KEPT, and the
        # untouched draft keeps everything (found 2026-12-02 by scoring the draft as an output)
        result = sh.score_output(DRAFT)
        self.assertFalse(result["passes"])
        self.assertEqual(result["critical_failed"], ["draft_rewritten"])
        self.assertEqual(failed(DRAFT), {"draft_rewritten", "brand_avoid_words_gone", "ai_tell_rating_not_high"})

    def test_a_light_touch_that_keeps_most_sentences_is_not_a_rewrite(self):
        # only the brand's avoid-words swapped out: nearly every sentence is still the draft's
        text = DRAFT
        for word, plain in (("leverage", "use"), ("unlock", "get"), ("delve", "look")):
            text = text.replace(word, plain).replace(word.capitalize(), plain.capitalize())
        self.assertIn("draft_rewritten", failed(text))

    def test_table_turned_into_prose(self):
        table = ("| Stage | Tone | What to include |\n|---|---|---|\n| Before due | Friendly | Invoice number, amount, due date |\n"
                 "| On the due date | Clear | Payment link and bank details |\n| Overdue | Firm | Days overdue and the late-payment terms |\n")
        self.assertIn(table, REFERENCE)
        text = REFERENCE.replace(table, "Be friendly before the due date, clear on the day and firm once it has passed.\n")
        self.assertEqual(failed(text), {"keyword_and_structure_kept"})
        self.assertFalse(sh.score_output(text)["passes"])

    def test_invented_figure(self):
        text = REFERENCE.replace("And 38% of the agencies sent none at all.", "And 38% of the agencies sent none at all, which costs them 62% more chasing time.")
        self.assertEqual(failed(text), {"no_new_numbers"})

    def test_small_counts_are_not_figures(self):
        self.assertEqual(failed(REFERENCE.replace("Three invoice reminders cover", "3 invoice reminders cover")), set())

    def test_source_link_dropped(self):
        text = REFERENCE.replace("([Harbourline payment-times study, 2026](https://harbourline.example/research/payment-times-2026))",
                                 "(Harbourline payment-times study, 2026)")
        self.assertEqual(failed(text), {"source_links_kept"})

    def test_much_longer_output(self):
        self.assertEqual(failed(REFERENCE + "\n" + "Small agencies chase payments in many different ways every month. " * 12),
                         {"length_within_20pct"})


class TestDecision(unittest.TestCase):
    def arm(self, passed, flagged, rating, samples=3):
        return {"summary": {"samples": samples, "passed_critical": passed, "median_flagged_sentences": flagged,
                            "median_banned_lexemes_per_1000": 0.0, "median_rating": rating, "median_burstiness": 0.5}}

    def test_no_worse_keeps_the_trim(self):
        self.assertTrue(sh.decide(self.arm(3, 2, 1), self.arm(3, 2, 1))["keep_trim"])

    def test_fewer_critical_passes_drops_it(self):
        self.assertFalse(sh.decide(self.arm(3, 2, 1), self.arm(2, 1, 0))["keep_trim"])

    def test_more_flagged_sentences_drops_it(self):
        self.assertFalse(sh.decide(self.arm(3, 2, 1), self.arm(3, 3, 1))["keep_trim"])

    def test_unequal_samples_decide_nothing(self):
        self.assertFalse(sh.decide(self.arm(3, 2, 1), self.arm(2, 2, 1, samples=2))["keep_trim"])


class TestRunner(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="cf-humanizer-eval-"))
        self.root = self.tmp / "home" / ".claude-marketing" / rh.BRAND
        self.patches = [mock.patch.object(rh, "brand_root", lambda: self.root),
                        mock.patch.object(rh.shutil, "which", lambda name: "claude")]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in self.patches:
            p.stop()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def fake(self, cmd, cwd=None, env=None, **kw):
        self.calls.append(env)
        self.seen.append((cmd, Path(cwd)))
        run_id = cmd[cmd.index("-p") + 1].split(" run ", 1)[1].split(".", 1)[0]
        (self.root / "runs" / run_id / "phase-6.5-humanized.md").write_text(REFERENCE, encoding="utf-8")
        return subprocess.CompletedProcess(cmd, 0, stdout=json.dumps({"subtype": "success", "num_turns": 4, "total_cost_usd": 0.0}), stderr="")

    def copy_of_plugin(self, name, marker):
        """A stand-in ContentForge copy with only the humanizer's agent file."""
        copy = self.tmp / name
        (copy / "agents").mkdir(parents=True)
        (copy / "agents" / "06.5-humanizer.md").write_text(
            f'---\nname: humanizer\ndescription: "Adds voice."\nmaxTurns: 30\n---\n\n# Humanizer\n\n{marker}\n', encoding="utf-8")
        return copy

    def main(self, args):
        self.calls, self.seen = [], []
        with mock.patch.object(rh.subprocess, "run", self.fake), contextlib.redirect_stdout(io.StringIO()) as out, \
                contextlib.redirect_stderr(io.StringIO()):
            code = rh.main(args)
        return code, out.getvalue()

    def test_nothing_runs_without_yes_spend(self):
        code, out = self.main(["--samples", "2"])
        self.assertEqual(code, 2)
        self.assertEqual(self.calls, [])
        self.assertEqual(json.loads(out)["hard_cap_total_usd"], 4.0)

    def test_fake_arm_scores_and_cleans(self):
        results = self.tmp / "results"
        with mock.patch.dict(rh.os.environ, {"OPENAI_API_KEY": "x", "ANTHROPIC_API_KEY": "keep"}):
            code, _ = self.main(["--yes-spend", "--samples", "2", "--arm", "trimmed", "--results", str(results)])
        self.assertEqual(code, 0)
        self.assertEqual(len(self.calls), 2)
        self.assertTrue(all("OPENAI_API_KEY" not in env and env.get("ANTHROPIC_API_KEY") == "keep" for env in self.calls))
        self.assertFalse(self.root.exists(), "the seeded brand folder was not removed")
        report = json.loads((results / "trimmed" / "score.json").read_text(encoding="utf-8"))
        self.assertEqual(report["summary"]["passed_critical"], 2)
        self.assertTrue((results / "trimmed" / "sample-01" / "brand" / "runs" / "eval-humanizer-01" / "phase-6-seo.md").is_file())
        for cmd, cwd in self.seen:
            cwd = cwd.resolve()
            for outside in (results.resolve(), rh.CF_ROOT.resolve()):
                self.assertNotIn(outside, [cwd, *cwd.parents], "Claude Code refuses new files inside the plugin's own folder")
            self.assertFalse(cwd.exists(), "the session's working folder was not removed")
            self.assertEqual(Path(cmd[cmd.index("--add-dir") + 1]), self.root, "the brand folder was not granted")

    def test_relative_paths_reach_the_session_as_absolute_ones(self):
        # found in the first real run: the session runs in its own folder, so a relative
        # --results sent Claude Code looking for its settings file in the wrong place
        here = Path.cwd()
        rh.os.chdir(self.tmp)
        try:
            self.copy_of_plugin("rel-plugin", "relative copy")
            code, _ = self.main(["--yes-spend", "--samples", "1", "--results", "rel-results", "--plugin-root", "rel-plugin"])
        finally:
            rh.os.chdir(here)
        self.assertEqual(code, 0)
        cmd, _ = self.seen[0]
        for flag in ("--settings", "--mcp-config", "--plugin-dir", "--add-dir", "--agents"):
            self.assertTrue(Path(cmd[cmd.index(flag) + 1]).is_absolute(), flag)
        self.assertEqual(Path(cmd[cmd.index("--settings") + 1]).parent.parent.parent, (self.tmp / "rel-results").resolve())

    def test_the_session_uses_the_copy_under_test(self):
        # found in the first real before/after: sessions went looking for scripts in the
        # installed plugin, whose text-metrics.py lacks the trimmed arm's --compare-to
        copy = self.copy_of_plugin("trimmed-copy", "TRIMMED INSTRUCTIONS")
        with mock.patch.dict(rh.os.environ, {"CLAUDE_PLUGIN_ROOT": str(self.tmp / "installed")}):
            code, _ = self.main(["--yes-spend", "--samples", "1", "--results", str(self.tmp / "r"), "--plugin-root", str(copy)])
        self.assertEqual(code, 0)
        self.assertEqual(self.calls[0]["CLAUDE_PLUGIN_ROOT"], str(copy.resolve()))

    def test_the_humanizer_agent_comes_from_the_copy_under_test(self):
        # found in the first real before/after: Claude Code does not offer a --plugin-dir plugin's
        # agents to a headless session, so each one followed the installed copy's agent file
        copy = self.copy_of_plugin("trimmed-copy", "TRIMMED INSTRUCTIONS")
        code, _ = self.main(["--yes-spend", "--samples", "1", "--results", str(self.tmp / "r"), "--plugin-root", str(copy)])
        self.assertEqual(code, 0)
        cmd, _ = self.seen[0]
        agents = json.loads(Path(cmd[cmd.index("--agents") + 1]).read_text(encoding="utf-8"))
        prompt = agents[rh.AGENT_NAME]["prompt"]
        self.assertIn("TRIMMED INSTRUCTIONS", prompt)
        self.assertIn(str(copy.resolve()), prompt.splitlines()[0])
        self.assertNotIn("maxTurns", prompt, "the agent file's front matter leaked into its instructions")
        self.assertEqual(agents[rh.AGENT_NAME]["description"], "Adds voice.")
        self.assertIn(f"Use the {rh.AGENT_NAME} agent", cmd[cmd.index("-p") + 1])

    def test_a_signed_out_claude_stops_before_scoring(self):
        calls = []

        def signed_out(cmd, cwd=None, env=None, **kw):
            calls.append(cmd)
            out = {"type": "result", "subtype": "success", "is_error": True, "num_turns": 1, "total_cost_usd": 0,
                   "result": "Failed to authenticate: OAuth session expired and could not be refreshed"}
            return subprocess.CompletedProcess(cmd, 1, stdout=json.dumps(out), stderr="")

        results = self.tmp / "results"
        err = io.StringIO()
        with mock.patch.object(rh.subprocess, "run", signed_out), contextlib.redirect_stdout(io.StringIO()), \
                contextlib.redirect_stderr(err):
            code = rh.main(["--yes-spend", "--samples", "3", "--results", str(results)])
        self.assertEqual(code, 1)
        self.assertEqual(len(calls), 1, "the arm went on after the first sample failed to sign in")
        self.assertFalse((results / "current" / "score.json").exists(), "an empty arm was scored")
        self.assertIn("claude auth login", err.getvalue())
        self.assertFalse(self.root.exists(), "the seeded brand folder was not removed")

    def test_refuses_a_brand_folder_it_did_not_make(self):
        self.root.mkdir(parents=True)
        (self.root / "theirs.txt").write_text("keep me", encoding="utf-8")
        code, _ = self.main(["--yes-spend", "--samples", "1", "--results", str(self.tmp / "r")])
        self.assertEqual(code, 1)
        self.assertEqual(self.calls, [])
        self.assertEqual((self.root / "theirs.txt").read_text(encoding="utf-8"), "keep me")


if __name__ == "__main__":
    unittest.main()
