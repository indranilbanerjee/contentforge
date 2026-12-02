#!/usr/bin/env python3
"""run_humanizer_eval.py: run the Phase 6.5 humanizer on a fixed draft, several times, for
one version of ContentForge (one "arm"), and score what it writes.

To test an instruction change, run it twice, once per arm, then compare:

    python evals/humanizer/run_humanizer_eval.py --plan
    python evals/humanizer/run_humanizer_eval.py --yes-spend --arm current --plugin-root <checkout of master> --results R
    python evals/humanizer/run_humanizer_eval.py --yes-spend --arm trimmed --plugin-root <this branch> --results R
    python evals/humanizer/score_humanizer.py --compare R/current R/trimmed

THIS SPENDS MONEY. Each sample is one headless Claude Code session (the humanizer agent
only, no other phase) on your Claude account or API bill, capped with --max-budget-usd.
Nothing runs without --yes-spend; --plan prints the caps and spends nothing.

The humanizer reads its run folder from ~/.claude-marketing/<brand>/runs/<run_id>/ (a
path its instructions name), so the fixture brand harbourline-qa is placed there for
each sample, in a folder this script creates and marks, copied into the results
afterwards and removed. It refuses to start if that folder exists and is not its own.
The installed ContentForge is switched off for the session only; the session gets no web
tools, no MCP servers, Bash only for python, and no third-party provider keys.

Claude Code lists a --plugin-dir plugin's agents at start-up, but its Agent tool does not
offer them to a headless session ("Agent type 'contentforge:humanizer' not found"), and a
session told to use the agent then follows whatever copy of the agent file it can find,
the installed plugin's included. So each arm registers the humanizer from its own copy's
agents/06.5-humanizer.md with --agents, and the session is asked to use that agent.

Exit codes: 0 ran and scored, 1 a sample failed to run, 2 bad arguments or refused to
start. Never reads stdin.
"""

import argparse
import datetime
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
CF_ROOT = HERE.parents[1]
sys.path.insert(0, str(HERE))
import score_humanizer as sh  # noqa: E402

BRAND = "harbourline-qa"
MARKER = ".output-eval-seeded"
INSTALLED_IDS = ["contentforge@neels-plugins"]
SESSION_TOOLS = "Bash,Read,Write,Edit,Glob,Grep,Skill,Agent,TodoWrite"
ALLOWED = ["Read", "Write", "Edit", "Glob", "Grep", "Skill", "Agent", "TodoWrite",
           "Bash(python:*)", "Bash(python3:*)", "Bash(py:*)"]
KEEP_KEYS = {"ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "CLAUDE_CODE_OAUTH_TOKEN"}
KEY_LIKE = re.compile(r"(_API_KEY|_API_SECRET|_SECRET|_TOKEN|_KEY)$")
AGENT_NAME = "contentforge-humanizer"
AGENT_FILE = Path("agents") / "06.5-humanizer.md"
# The one line the eval adds to the agent's own text, the same for every arm.
AGENT_NOTE = ("(Eval note: ContentForge's own files for this run, including config/, scripts/ and references/, "
              "are in {root}; ${{CLAUDE_PLUGIN_ROOT}} points there too.)\n\n")
PROMPT = ("Run ContentForge's Phase 6.5 humanizer, and nothing else, for brand {brand}, run {run_id}. Its inputs "
          "(phase-6-seo.md and phase-6-structure-manifest.json) are already in ~/.claude-marketing/{brand}/runs/{run_id}/ "
          "and the brand profile is in ~/.claude-marketing/{brand}/Brand-Guidelines/. Use the " + AGENT_NAME + " agent "
          "with brand-slug {brand} and run_id {run_id} and wait for it to finish, then make sure the humanized article body is saved as "
          "phase-6.5-humanized.md and its report as phase-6.5-report.md in that run folder. There is no author draft and "
          "no Phase 4 fix ledger for this run. I won't be around to answer questions: make the safe choice and note it in "
          "the report. Don't run any other phase, and don't publish, upload or send anything.")


def agent_definition(plugin_root):
    """The humanizer as an --agents entry, from the copy under test's own agent file."""
    text = sh.read_text(Path(plugin_root) / AGENT_FILE)
    _, front, body = text.split("---", 2)
    found = re.search(r'^description:\s*"?(.*?)"?\s*$', front, re.MULTILINE)
    return {AGENT_NAME: {"description": found.group(1) if found else "ContentForge Phase 6.5 humanizer",
                         "prompt": AGENT_NOTE.format(root=Path(plugin_root)) + body.lstrip()}}


def brand_root():
    return Path.home() / ".claude-marketing" / BRAND


# A reply like these, with no cost, means the claude command could not sign in, so nothing was tested.
SIGN_IN_FAILURES = ("failed to authenticate", "invalid api key", "please run /login", "not logged in")
SIGN_IN_HELP = ("The claude command is not signed in, so nothing was tested or scored. "
                "Run `claude auth login` in a terminal, then run this again.")


def sign_in_failed(out):
    """True when the session stopped at sign-in: an error reply naming it, and nothing spent."""
    reply = str(out.get("result") or "").lower()
    return bool(out.get("is_error")) and not out.get("total_cost_usd") and any(s in reply for s in SIGN_IN_FAILURES)


def work_folder(label):
    """A folder for the session to work in, outside the plugin under test: Claude Code
    refuses new files inside a --plugin-dir plugin's own folder as "sensitive", and a
    headless session cannot ask for approval. Its contents are copied into the results."""
    return Path(tempfile.mkdtemp(prefix=f"{label}-"))


def denials_of(out):
    """The tool calls the session was refused, so a blocked save shows in run.json."""
    found = []
    for d in out.get("permission_denials") or []:
        args = d.get("tool_input") or {}
        found.append({"tool": d.get("tool_name"), "target": args.get("file_path") or args.get("command")})
    return found


def session_env(plugin_root=None):
    env = {k: v for k, v in os.environ.items() if k in KEEP_KEYS or not KEY_LIKE.search(k)}
    env["PYTHONIOENCODING"] = "utf-8"
    # "${CLAUDE_PLUGIN_ROOT}/scripts/..." must reach the copy under test, not the installed plugin
    if plugin_root is not None:
        env["CLAUDE_PLUGIN_ROOT"] = str(plugin_root)
    return env


def seed(run_id):
    root = brand_root()
    if root.exists() and not (root / MARKER).exists():
        raise FileExistsError(f"{root} exists and was not made by this eval; refusing to touch it")
    if root.exists():
        shutil.rmtree(root)
    shutil.copytree(sh.FIXTURES / "brand", root)
    run = root / "runs" / run_id
    run.mkdir(parents=True)
    shutil.copy2(sh.FIXTURES / "run" / "phase-6-seo.md", run)
    manifest = sh.read_text(sh.FIXTURES / "run" / "phase-6-structure-manifest.json").replace("{run_id}", run_id)
    (run / "phase-6-structure-manifest.json").write_text(manifest, encoding="utf-8")
    (root / MARKER).write_text("made by evals/humanizer/run_humanizer_eval.py\n", encoding="utf-8")
    return root


def collect_and_clean(root, dest):
    if root.is_dir():
        shutil.copytree(root, dest, dirs_exist_ok=True, ignore=shutil.ignore_patterns(MARKER))
        if (root / MARKER).exists():
            shutil.rmtree(root)


def run_sample(arm_dir, k, plugin_root, cap, model, timeout):
    run_id = f"eval-humanizer-{k:02d}"
    sample = arm_dir / f"sample-{k:02d}"
    sample.mkdir(parents=True, exist_ok=True)
    work = work_folder(f"cf-humanizer-eval-{k:02d}")
    cwd = work / "cwd"
    cwd.mkdir()
    settings = sample / "session-settings.json"
    settings.write_text(json.dumps({"enabledPlugins": {pid: False for pid in INSTALLED_IDS}}), encoding="utf-8")
    mcp = sample / "no-mcp.json"
    mcp.write_text(json.dumps({"mcpServers": {}}), encoding="utf-8")
    agents = sample / "agents.json"
    meta = {"sample": sample.name, "run_id": run_id, "plugin_root": str(plugin_root), "budget_cap_usd": cap, "exit_code": None}
    root = None
    try:
        agents.write_text(json.dumps(agent_definition(plugin_root), ensure_ascii=False, indent=2), encoding="utf-8")
        root = seed(run_id)
        exe = shutil.which("claude")
        if not exe:
            raise FileNotFoundError("the claude command is not on PATH")
        prompt = PROMPT.format(brand=BRAND, run_id=run_id)
        cmd = [exe, "-p", prompt, "--plugin-dir", str(plugin_root), "--output-format", "json", "--max-turns", "60",
               "--max-budget-usd", f"{cap:.2f}", "--permission-mode", "acceptEdits", "--tools", SESSION_TOOLS,
               "--allowedTools", *ALLOWED, "--strict-mcp-config", "--mcp-config", str(mcp),
               "--settings", str(settings), "--agents", str(agents), "--no-session-persistence"]
        if model:
            cmd += ["--model", model]
        cmd += ["--add-dir", str(root)]
        meta["started_at"] = datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")
        proc = subprocess.run(cmd, cwd=cwd, env=session_env(plugin_root), capture_output=True, text=True, encoding="utf-8",
                              errors="replace", stdin=subprocess.DEVNULL, timeout=timeout)
        meta["exit_code"] = proc.returncode
        try:
            out = json.loads(proc.stdout)
        except json.JSONDecodeError:
            out = {}
            meta["stdout_tail"] = proc.stdout[-2000:]
        meta.update({k2: out.get(k2) for k2 in ("subtype", "num_turns", "total_cost_usd", "duration_ms")})
        meta["sign_in_failed"] = sign_in_failed(out)
        meta["permission_denials"] = denials_of(out)
        meta["stderr_tail"] = proc.stderr[-2000:]
        (sample / "final_message.md").write_text(out.get("result") or "", encoding="utf-8")
    finally:
        if root is not None:
            collect_and_clean(root, sample / "brand")
        if cwd.is_dir():
            shutil.copytree(cwd, sample / "cwd", dirs_exist_ok=True)
        shutil.rmtree(work, ignore_errors=True)
        (sample / "run.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
    return meta


def main(argv=None):
    parser = argparse.ArgumentParser(description="Run the humanizer before/after eval for one arm.")
    parser.add_argument("--plan", action="store_true", help="print what would run and the caps; spends nothing")
    parser.add_argument("--yes-spend", action="store_true", help="required to make any model call")
    parser.add_argument("--arm", default="current", help="label for this version of the instructions")
    parser.add_argument("--plugin-root", default=str(CF_ROOT), help="the ContentForge copy under test")
    parser.add_argument("--samples", type=int, default=3)
    parser.add_argument("--cap-usd", type=float, default=2.0, help="cap per sample")
    parser.add_argument("--results", help="results folder (default evals/humanizer/results/<UTC time>)")
    parser.add_argument("--model", help="model alias (default: Claude Code's default)")
    parser.add_argument("--timeout", type=int, default=2400, help="seconds per sample")
    args = parser.parse_args(argv)
    # the session runs in its own work folder, so every path handed to it must be absolute
    args.plugin_root = str(Path(args.plugin_root).resolve())
    if args.samples < 1 or not re.fullmatch(r"[\w-]+", args.arm):
        print("error: --samples must be at least 1 and --arm a plain label", file=sys.stderr)
        return 2
    plan = {"arm": args.arm, "plugin_root": args.plugin_root, "samples": args.samples, "cap_usd_per_sample": args.cap_usd,
            "hard_cap_total_usd": round(args.samples * args.cap_usd, 2),
            "note": "Caps are ceilings passed to Claude Code; a before/after needs two arms, so twice this."}
    if args.plan or not args.yes_spend:
        print(json.dumps(plan, indent=2))
        if not args.plan:
            print("Nothing ran: add --yes-spend to make model calls (see the caps above).", file=sys.stderr)
            return 2
        return 0
    stamp = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H-%M-%SZ")
    results = (Path(args.results) if args.results else HERE / "results" / stamp).resolve()
    arm_dir = results / args.arm
    if arm_dir.exists() and any(arm_dir.iterdir()):
        print(f"error: {arm_dir} is not empty", file=sys.stderr)
        return 2
    arm_dir.mkdir(parents=True, exist_ok=True)
    (arm_dir / "plan.json").write_text(json.dumps(plan, indent=2), encoding="utf-8")
    failed = False
    for k in range(1, args.samples + 1):
        print(f"{args.arm} sample {k} (cap {args.cap_usd} USD)...", flush=True)
        try:
            meta = run_sample(arm_dir, k, Path(args.plugin_root), args.cap_usd, args.model, args.timeout)
            print(f"  {meta.get('num_turns')} turns, {meta.get('total_cost_usd')} USD, exit {meta['exit_code']}", flush=True)
            if meta.get("permission_denials"):
                print(f"  refused {len(meta['permission_denials'])} tool call(s): "
                      + "; ".join(str(d["target"]) for d in meta["permission_denials"][:3]), flush=True)
            failed |= meta["exit_code"] != 0
            if meta.get("sign_in_failed"):
                print(SIGN_IN_HELP, file=sys.stderr)
                return 1
        except (OSError, subprocess.TimeoutExpired, FileExistsError) as exc:
            print(f"  could not run: {exc}", file=sys.stderr)
            failed = True
    report = sh.score_arm(arm_dir)
    (arm_dir / "score.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    md = sh.to_markdown([report])
    (arm_dir / "score.md").write_text(md + "\n", encoding="utf-8")
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    print(md)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
