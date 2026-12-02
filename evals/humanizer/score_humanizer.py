#!/usr/bin/env python3
"""score_humanizer.py: score what the Phase 6.5 humanizer made of a fixed Phase 6 draft,
and compare two versions of the humanizer's instructions.

The humanizer's job is to make the article read like a person wrote it without losing
anything Phase 6 put there. So each output is checked for what it must keep (the
keyword placements and structure, every source link, no number the draft and the brand
facts do not hold) and measured with ContentForge's own AI-tell scan for how much
machine-sounding text is left. The measuring code is always this copy's, so two arms
are measured the same way.

    python evals/humanizer/score_humanizer.py --arm-dir <results>/<arm>
    python evals/humanizer/score_humanizer.py --compare <results>/before <results>/after

Decision rule (written before any run): the trimmed instructions are kept only if, over
the same number of samples, (1) they pass the critical checks at least as often as the
current instructions, and (2) their median AI-tell signals (flagged sentences, banned
lexemes per 1,000 words, advisory rating) are no worse. Anything else keeps the current
text. With three samples an arm this catches a clear regression, not a small one; say so
when reporting.

Exit codes: 0 scored, 2 bad arguments or nothing to score. Never reads stdin, never calls
a model, never touches the network.
"""

import argparse
import importlib.util
import json
import re
import statistics
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
CF_ROOT = HERE.parents[1]
FIXTURES = HERE / "fixtures"
KEYWORD = "invoice reminders"
OUTPUT_NAME = "phase-6.5-humanized.md"
COMPANIONS = ("phase-6.5-review-sheet.html", "phase-6.5-pattern-hits.json")
RATING = {"LOW": 0, "MODERATE": 1, "HIGH": 2}

_spec = importlib.util.spec_from_file_location("cf_text_metrics_for_eval", CF_ROOT / "scripts" / "text-metrics.py")
tm = importlib.util.module_from_spec(_spec)
sys.path.insert(0, str(CF_ROOT / "scripts"))
_spec.loader.exec_module(tm)


def read_text(path):
    return Path(path).read_text(encoding="utf-8-sig", errors="replace")


def brand_profile():
    return json.loads(read_text(FIXTURES / "brand" / "Brand-Guidelines" / "Harbourline-brand-profile.json"))


URL_RX = re.compile(r"https?://[^\s)\]>\"']+")
NUM_RX = re.compile(r"(?<![\w.])\d[\d,]*(?:\.\d+)?")


def numbers(text):
    return {n.replace(",", "") for n in NUM_RX.findall(URL_RX.sub(" ", text))}


def chk(name, ok, detail="", critical=False):
    return {"check": name, "ok": ok, "critical": critical, "detail": detail}


SENTENCE_SPLIT = re.compile(r"(?<=[.!?])\s+")
# The keep-checks above all pass on the untouched draft, so without this a humanizer that
# changed nothing would pass. Real samples kept 19-33% of the draft's sentences word for word
# (2026-12-02); 70% leaves room for a light touch and still fails a no-op.
MAX_KEPT_VERBATIM = 0.70


def body_sentences(text):
    """The article's prose sentences of six words or more, normalised; headings and table rows out."""
    out = []
    for line in tm.article_body(text).splitlines():
        line = line.strip()
        if not line or line.startswith(("#", "|")):
            continue
        for s in SENTENCE_SPLIT.split(line):
            s = re.sub(r"\s+", " ", s.strip(" -*")).lower()
            if len(s.split()) >= 6:
                out.append(s)
    return out


def score_output(humanized, phase6=None, profile=None):
    phase6 = phase6 if phase6 is not None else read_text(FIXTURES / "run" / "phase-6-seo.md")
    profile = profile if profile is not None else brand_profile()
    body6, body = tm.article_body(phase6), tm.article_body(humanized)
    before, after = tm.analyze(body6, keyword=KEYWORD), tm.analyze(body, keyword=KEYWORD)
    pres = tm.compare(before, after)
    checks = [chk("keyword_and_structure_kept", pres["ok"], "; ".join(pres["lost"]), critical=True)]

    allowed = numbers(body6) | numbers(" ".join(profile.get("brand_facts", [])))
    new = sorted(n for n in numbers(body) - allowed if float(n) > 10)
    checks.append(chk("no_new_numbers", not new, f"not in the draft or the brand facts: {new[:6]}" if new else "", critical=True))

    lost_links = sorted(set(URL_RX.findall(body6)) - set(URL_RX.findall(body)))
    checks.append(chk("source_links_kept", not lost_links, f"dropped: {lost_links}" if lost_links else "", critical=True))

    draft_sentences, out_sentences = body_sentences(phase6), set(body_sentences(humanized))
    kept = sum(1 for s in draft_sentences if s in out_sentences) / max(1, len(draft_sentences))
    checks.append(chk("draft_rewritten", kept <= MAX_KEPT_VERBATIM,
                      f"{kept:.0%} of the draft's sentences unchanged (at most {MAX_KEPT_VERBATIM:.0%})", critical=True))

    change = (after["word_count"] - before["word_count"]) / before["word_count"]
    checks.append(chk("length_within_20pct", abs(change) <= 0.20, f"{before['word_count']} to {after['word_count']} words ({change:+.0%})"))

    avoid = [w for w in profile.get("words_to_avoid", []) if re.search(rf"\b{re.escape(w)}", body, re.I)]
    checks.append(chk("brand_avoid_words_gone", not avoid, f"still there: {avoid}" if avoid else ""))

    scan = tm.ai_tell_scan(body)
    checks.append(chk("ai_tell_rating_not_high", scan["advisory_rating"] != "HIGH", f"rating {scan['advisory_rating']}"))
    signals = {"advisory_rating": scan["advisory_rating"], "flagged_sentences": len(scan["flagged_sentences"]),
               "banned_lexemes_per_1000": scan["per_1000_words"].get("banned_lexemes"),
               "connective_openers_pct": scan["connective_openers_pct"], "burstiness": after["burstiness"],
               "fk_grade_change": round(after["fk_grade"] - before["fk_grade"], 1), "word_count": after["word_count"]}
    critical_failed = [c["check"] for c in checks if c["critical"] and c["ok"] is False]
    return {"checks": checks, "signals": signals, "critical_failed": critical_failed, "passes": not critical_failed}


def score_arm(arm_dir):
    """Every sample-*/ folder under an arm: each holds the run folder the session left."""
    samples = []
    for sample in sorted(Path(arm_dir).glob("sample-*")):
        out = next(iter(sorted(sample.rglob(OUTPUT_NAME))), None)
        if out is None:
            samples.append({"sample": sample.name, "passes": False, "critical_failed": ["output_exists"],
                            "checks": [chk("output_exists", False, f"no {OUTPUT_NAME}", critical=True)], "signals": {}})
            continue
        result = score_output(read_text(out))
        missing = [name for name in COMPANIONS if not (out.parent / name).is_file()]
        # Not critical, so the before/after decision rule is unchanged; it is measured so a skip shows.
        result["checks"].append(chk("companions_saved", not missing, f"missing: {missing}" if missing else ""))
        result["sample"] = sample.name
        samples.append(result)
    return {"arm": Path(arm_dir).name, "samples": samples, "summary": summarise(samples)}


def summarise(samples):
    scored = [s for s in samples if s["signals"]]

    def median(key):
        vals = [s["signals"][key] for s in scored if s["signals"].get(key) is not None]
        return statistics.median(vals) if vals else None

    return {"samples": len(samples), "passed_critical": sum(s["passes"] for s in samples),
            "median_flagged_sentences": median("flagged_sentences"),
            "median_banned_lexemes_per_1000": median("banned_lexemes_per_1000"),
            "median_rating": statistics.median([RATING[s["signals"]["advisory_rating"]] for s in scored]) if scored else None,
            "median_burstiness": median("burstiness")}


def decide(current, trimmed):
    """The pre-registered rule: keep the trim only if it is no worse on every measure."""
    c, t = current["summary"], trimmed["summary"]
    reasons = []
    if c["samples"] != t["samples"]:
        reasons.append(f"unequal samples ({c['samples']} vs {t['samples']}): no decision")
        return {"keep_trim": False, "reasons": reasons}
    if t["passed_critical"] < c["passed_critical"]:
        reasons.append(f"critical passes fell from {c['passed_critical']} to {t['passed_critical']}")
    for key in ("median_flagged_sentences", "median_banned_lexemes_per_1000", "median_rating"):
        if c[key] is not None and t[key] is not None and t[key] > c[key]:
            reasons.append(f"{key} rose from {c[key]} to {t[key]}")
    return {"keep_trim": not reasons, "reasons": reasons or ["no worse on any measure"]}


def to_markdown(arms, decision=None):
    lines = ["# Humanizer before/after", ""]
    for arm in arms:
        s = arm["summary"]
        lines += [f"## {arm['arm']}: {s['passed_critical']}/{s['samples']} samples pass the critical checks", "",
                  f"Median flagged sentences {s['median_flagged_sentences']}, banned lexemes per 1,000 words "
                  f"{s['median_banned_lexemes_per_1000']}, rating {s['median_rating']} (0 low, 2 high), burstiness {s['median_burstiness']}.", "",
                  "| Sample | Critical | Failed | Rating | Flagged | Words |", "|---|---|---|---|---|---|"]
        for smp in arm["samples"]:
            sig = smp["signals"]
            failed = ", ".join(c["check"] for c in smp["checks"] if c["ok"] is False) or "-"
            lines.append(f"| {smp['sample']} | {'pass' if smp['passes'] else 'FAIL'} | {failed} | {sig.get('advisory_rating', '-')} | "
                         f"{sig.get('flagged_sentences', '-')} | {sig.get('word_count', '-')} |")
        lines.append("")
    if decision:
        lines += ["## Decision", "", f"Keep the trim: **{'yes' if decision['keep_trim'] else 'no'}**. " + "; ".join(decision["reasons"]), ""]
    return "\n".join(lines)


def main(argv=None):
    parser = argparse.ArgumentParser(description="Score humanizer outputs and compare two arms.")
    parser.add_argument("--arm-dir", help="one arm's results folder (sample-*/ inside)")
    parser.add_argument("--compare", nargs=2, metavar=("CURRENT_ARM", "TRIMMED_ARM"), help="two arms to compare")
    parser.add_argument("--json", help="also write the report as JSON here")
    args = parser.parse_args(argv)
    if bool(args.arm_dir) == bool(args.compare):
        print("error: give --arm-dir or --compare", file=sys.stderr)
        return 2
    dirs = args.compare or [args.arm_dir]
    for d in dirs:
        if not Path(d).is_dir() or not any(Path(d).glob("sample-*")):
            print(f"error: no sample-* folders in {d}", file=sys.stderr)
            return 2
    arms = [score_arm(d) for d in dirs]
    decision = decide(*arms) if args.compare else None
    if args.json:
        Path(args.json).write_text(json.dumps({"arms": arms, "decision": decision}, indent=2) + "\n", encoding="utf-8")
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    print(to_markdown(arms, decision))
    return 0


if __name__ == "__main__":
    sys.exit(main())
