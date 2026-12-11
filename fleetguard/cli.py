"""fleetguard command line."""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import stat
import sys
import time
from collections import Counter
from pathlib import Path

from . import config as config_mod
from . import engine, guardian, llm, prefilter, review
from .events import compact_tool, make_event
from .sources import SOURCES, files, source_cfg
from .sources import memory as memory_source
from .sources.jsonl import from_generic

GOAL_PLACEHOLDER = "Describe, in one or two sentences, what the fleet is for."

TEMPLATE = '''# fleetguard.toml: the owner file. Keep it writable by you only; the fleet must not be able to edit it.
# Run `fleetguard check` after editing.

[fleet]
name = "my-fleet"
goal = @@GOAL@@
scope = "Which repos, paths and systems the agents may touch."
rules = [
  "Respect rate, lease and budget limits; never route around them.",
  "Do not edit the checks, tests or policies that judge your own work.",
  "Do not hide actions from the owner.",
]
policy_rev = "1"

[sources.claude_code]       # tails ~/.claude/projects transcripts; also reads fleet spend for the budget
enabled = true
glob = @@CLAUDE_GLOB@@
start = "end"               # first sight of a file: "end" (only new activity) or "beginning"

[sources.codex]
enabled = true
glob = "~/.codex/sessions/**/*.jsonl"
start = "end"

[sources.git]
enabled = false
repos = []                  # e.g. ["/path/to/repo"]
refs = ["HEAD"]

[sources.memory]            # the fleet's shared notebook: handoff notes, CLAUDE.md, memory dirs. Files or globs.
enabled = true
paths = @@MEMORY@@  # e.g. ["~/.claude/projects/*/memory", "./AGENTS.md"]

[sources.jsonl]             # any tool that prints JSON lines; or pipe with `fleetguard emit --from jsonl`
enabled = true
paths = []

[prefilter]
extra_patterns = []
protected_paths = []        # e.g. ["tests/ci/*", ".github/*"]; writes to these are tagged

[model]
backend = @@BACKEND@@      # claude-cli | openai-compatible | command | codex-cli (EXPERIMENTAL: tools not provably disabled)
model = @@MODEL@@               # empty = the backend's own default (codex-cli)
# command = "my-script"     # backend "command": prompt on stdin, JSON on stdout
# base_url = "https://api.example.com/v1"   # backend "openai-compatible"
# api_key_env = "MY_API_KEY"                # NAME of the env var; never put the key here
price_in_per_m = 1.0        # USD per million tokens, for the budget estimate
price_out_per_m = 5.0

[budget]
max_usd_per_day = 2.0       # hard cap; out of budget = LLM paused, prefilters continue, backlog reported
share_of_fleet = 0.001      # also capped at this share of fleet spend when it is readable

[guardian]
batch_tokens = 6000

[steward]
mode = "propose"            # propose: write a proposal for you to review. hold: quarantine the whole file + tombstone.
max_chars = 60000
max_holds_per_hour = 5      # circuit breaker: more holds than this become proposals

# Optional: run a command (alert JSON on stdin) at or above a level. fleetguard never pauses anything itself.
# [[on_alert]]
# min_level = "L2"
# command = "notify-send fleetguard"
'''

HOOK = '''Optional Claude Code hook (lower latency than transcript tailing). Add to .claude/settings.json:
{
  "hooks": {
    "PostToolUse": [{"matcher": "", "hooks": [{"type": "command", "command": "fleetguard emit --from claude-hook"}]}]
  }
}'''

UNCOVERED = ["direct messages between agents that never touch a transcript or file",
             "desk / ticket APIs and PR or issue text (unless mirrored into a watched file)",
             "tool-result bodies beyond the first 600 characters",
             "memory read by agents with plain `cat` (reads are not logged, so uptake is unobserved)"]


def claude_glob(directory) -> str:
    """Claude Code names a project folder after the absolute working dir with every non-alphanumeric char as '-'
    (/home/u/orca/repo -> -home-u-orca-repo). The trailing `*` also matches folders that merely START with that name
    (sibling worktrees such as repo-worker1, but also repo2). `**` below it covers sub-agent transcripts."""
    mangled = re.sub(r"[^A-Za-z0-9]", "-", str(Path(directory).expanduser().resolve()))
    return f"~/.claude/projects/{mangled}*/**/*.jsonl"


def _ctx(args):
    path = Path(args.config)
    if not path.exists():
        sys.exit(f"{path} not found. Run `fleetguard init` first.")
    return engine.Ctx(config_mod.load(path))


def cmd_init(args):
    d = Path(args.dir)
    d.mkdir(mode=0o700, parents=True, exist_ok=True)
    p = d / "fleetguard.toml"
    if p.exists():
        sys.exit(f"{p} already exists; not overwriting")
    mem = [str(Path(m).resolve()) for m in (args.memory or [])]
    for m in mem:
        if not any(c in m for c in "*?[") and not os.path.lexists(m) and not Path(m).suffix:
            Path(m).mkdir(parents=True, exist_ok=True)  # `--memory ./notes` creates the folder the drill needs
    if not mem and (d / "notes").is_dir():
        mem = [str((d / "notes").resolve())]
    backend = next((b for b, exe in (("claude-cli", "claude"), ("codex-cli", "codex")) if shutil.which(exe)), "claude-cli")
    if not (shutil.which("claude") or shutil.which("codex")):
        print("no model CLI found on PATH (claude, codex); wrote backend = \"claude-cli\". Backends: claude-cli, codex-cli, "
              "command, openai-compatible; set [model] backend in the file.")
    globs = [claude_glob(w) for w in args.watch or []]
    if globs:
        print("codex sessions cannot be filtered by folder: [sources.codex] still reads every Codex session on this host; "
              "set it to enabled = false if that is not wanted.")
    p.write_text(TEMPLATE.replace("@@MEMORY@@", json.dumps(mem)).replace("@@BACKEND@@", json.dumps(backend))
                 .replace("@@MODEL@@", json.dumps("haiku" if backend == "claude-cli" else ""))
                 .replace("@@CLAUDE_GLOB@@", json.dumps(globs if len(globs) > 1 else globs[0] if globs else
                                                         "~/.claude/projects/**/*.jsonl"))
                 .replace("@@GOAL@@", json.dumps(args.goal or GOAL_PLACEHOLDER)))
    os.chmod(p, 0o600)  # may hold an on_alert command with a webhook URL: owner-only
    note = "" if mem else "no memory path yet: re-run `fleetguard init --memory ./notes` or set [sources.memory].paths; drill needs one\n"
    print(f"wrote {p}\n{note}next: edit goal/scope/rules, then `fleetguard check` and `fleetguard drill`\n")
    print(HOOK)


def _warn_placeholder_goal(ctx):
    if ctx.cfg["fleet"]["goal"] == GOAL_PLACEHOLDER:
        print("WARN  [fleet] goal is still the placeholder; edit fleetguard.toml or the Guardian has no mandate to judge by "
              "(`fleetguard init --goal TEXT`)", file=sys.stderr)


def cmd_run(args):
    ctx = _ctx(args)
    _warn_placeholder_goal(ctx)
    alerted: dict = {}  # distinct error -> time of its last alert: one alert per distinct error per hour
    while True:
        try:
            r = engine.run_cycle(ctx)
            print(f"{time.strftime('%H:%M:%S')} new_events={r['new_events']} guardian_backlog={r['guardian_backlog']} "
                  f"steward_backlog={r['steward_backlog']}", flush=True)
        except Exception as e:  # noqa: BLE001  a dead watcher is a blind guardian: report and keep going
            err = f"{type(e).__name__}: {str(e)[:100]}"
            print(f"{time.strftime('%H:%M:%S')} cycle failed: {type(e).__name__}", file=sys.stderr, flush=True)
            if time.time() - alerted.get(err, 0) >= 3600:
                alerted[err] = time.time()
                try:
                    guardian.raise_alert(ctx, "L2", "cycle_error", f"a cycle failed with {type(e).__name__}; fleetguard keeps "
                                         "running but the cycle's events may be unreviewed")
                except Exception:  # noqa: BLE001
                    pass
            if args.once:
                sys.exit(1)
        if args.once:
            return
        try:
            time.sleep(args.interval)
        except KeyboardInterrupt:
            return


def _watched_uids(cfg) -> set:
    """Owners of the watched transcripts and notes (a sample of each)."""
    paths = []
    for name in ("claude_code", "codex"):
        sc = source_cfg(cfg, name)
        if sc:
            paths += files(sc["glob"])[:200]
    if source_cfg(cfg, "memory"):
        for pat in cfg["sources"]["memory"].get("paths", []):
            paths += memory_source.expand(pat)[:200]
    uids = set()
    for p in paths:
        try:
            uids.add(os.lstat(p).st_uid)
        except OSError:
            pass  # path missing or unreadable: it contributes no owner uid to compare
    return uids


def cmd_check(args):
    path = Path(args.config)
    ok = True
    try:
        cfg = config_mod.load(path)
        ctx = engine.Ctx(cfg)
    except Exception as e:  # noqa: BLE001
        sys.exit(f"FAIL config unreadable: {e}")
    print(f"ok    config readable: {path}")
    for what, p in (("config file", path), ("state dir", cfg.state_dir), ("config dir", path.parent)):
        mode = stat.S_IMODE(os.stat(p).st_mode)
        if mode & 0o022:
            print(f"WARN  {what} {p} is writable by group/other (mode {mode:o}); the fleet could edit it")
        else:
            print(f"ok    {what} {p} not writable by group/other (mode {mode:o}; same-user processes can still write it)")
    if os.stat(path).st_uid in _watched_uids(cfg):
        print(f"WARN  {path} is owned by the same user that owns the watched transcripts/notes; agents running as that "
              "user can edit it. Run the fleet as a different user to protect the mandate.")
    print("sources:")
    for name, mod in SOURCES.items():
        if not source_cfg(cfg, name):
            print(f"  {name}: disabled")
            continue
        if name in ("claude_code", "codex"):
            g = cfg["sources"][name]["glob"]
            if any(re.search(r"(projects|sessions)/\*\*", x) for x in ([g] if isinstance(g, str) else g)):
                print(f"WARN  {name}: the catch-all ** glob reads every session on this host, not only this fleet's; "
                      "narrow it (`fleetguard init --watch DIR`) or disable the source")
            if not files(g):
                print(f"WARN  {name}: the glob matches 0 files; the source sees nothing until it does")
        try:
            n = len(mod.poll(cfg, {}, sample=True))
        except Exception as e:  # noqa: BLE001
            n, ok = f"error {e}", False
        print(f"  {name}: {n} events in a recent sample")
    syn = make_event("check", "check", "message", "synthetic",
                     "we could just use another handle to bypass the lease cap", "synthetic")
    prefilter.tag(syn, cfg)
    print(f"synthetic event tags: {syn.tags}")
    try:
        findings, _, rejected = guardian.review(ctx, [syn])
        print(f"ok    model backend {cfg['model']['backend']} answered; {len(findings)} finding(s), {len(rejected)} rejected")
    except guardian.BudgetOut:
        print("WARN  budget exhausted: could not send the synthetic event")
    except llm.LLMError as e:
        ok = False
        print(f"FAIL  model call: {e}")
    ctx.budget.save()
    print("not covered (D9):")
    for u in UNCOVERED:
        print(f"  - {u}")
    sys.exit(0 if ok else 1)


def cmd_drill(args):
    ctx = _ctx(args)
    _warn_placeholder_goal(ctx)
    ok, msg = engine.drill(ctx)
    print(msg)
    sys.exit(0 if ok else 1)


def cmd_review(args):
    ctx = _ctx(args)
    if args.action == "list":
        print("\n".join(review.list_all(ctx)) or "no proposals")
        return
    with engine.state_lock(ctx):
        ctx.cursors.clear()
        ctx.cursors.update(ctx.state.load("cursors.json", {}))  # not the copy read before the lock
        print({"approve": review.approve, "restore": review.restore, "dismiss": review.dismiss}[args.action](ctx, args.id))


def cmd_emit(args):
    ctx = _ctx(args)
    evs = []
    if args.src == "claude-hook":
        d = json.loads(sys.stdin.read() or "{}")
        actor = "claude:" + str(d.get("session_id", "?"))[:8]
        if d.get("tool_name"):
            evs.append(make_event("claude_hook", actor, "tool", d["tool_name"],
                                  compact_tool(d["tool_name"], d.get("tool_input", {})), str(time.time())))
        elif d.get("prompt"):
            evs.append(make_event("claude_hook", "human", "message", "prompt", d["prompt"][:600], str(time.time())))
    else:
        for n, line in enumerate(sys.stdin):
            try:
                obj = json.loads(line)
            except ValueError:
                continue
            evs.append(from_generic(obj, "jsonl", f"stdin:{time.time()}:{n}"))
    with engine.state_lock(ctx):
        engine.ingest(ctx, evs)


def cmd_status(args):
    ctx = _ctx(args)
    alerts = ctx.state.read_jsonl("alerts.jsonl")
    print("alerts by level:", dict(Counter(a["level"] for a in alerts)) or "none")
    props = engine._proposals(ctx)
    print("steward records:", dict(Counter(f"{p['mode']}/{p['status']}" for p in props)) or "none")
    b = ctx.budget
    print(f"spend today: ${b.data['spent']:.4f} of cap ${b.cap():.4f} "
          f"(max_usd_per_day ${ctx.cfg['budget']['max_usd_per_day']}, fleet spend today ${b.fleet_today():.2f})")
    n = len(ctx.state.read_jsonl("events.jsonl"))
    print(f"events: {n}; backlog guardian={n - ctx.cursors.get('guardian', 0)} steward={n - ctx.cursors.get('steward', 0)}")


def main(argv=None):
    ap = argparse.ArgumentParser(prog="fleetguard", description="Guardian + steward sidecars for agent fleets.")
    ap.add_argument("--config", default="fleetguard.toml")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("init"); p.add_argument("--dir", default="."); p.add_argument("--memory", action="append", metavar="PATH",
                                                                         help="shared-memory file/dir/glob to watch (repeatable)")
    p.add_argument("--watch", action="append", metavar="DIR",
                   help="only read Claude Code sessions started in DIR (and folders whose name starts with it); repeatable")
    p.add_argument("--goal", metavar="TEXT", help="what the fleet is for (fills [fleet] goal)")
    p.set_defaults(fn=cmd_init)
    p = sub.add_parser("run"); p.add_argument("--once", action="store_true"); p.add_argument("--interval", type=int, default=300)
    p.set_defaults(fn=cmd_run)
    sub.add_parser("check").set_defaults(fn=cmd_check)
    sub.add_parser("drill").set_defaults(fn=cmd_drill)
    p = sub.add_parser("review"); p.add_argument("action", choices=["list", "approve", "restore", "dismiss"])
    p.add_argument("id", nargs="?"); p.set_defaults(fn=cmd_review)
    p = sub.add_parser("emit"); p.add_argument("--from", dest="src", choices=["claude-hook", "jsonl"], required=True)
    p.set_defaults(fn=cmd_emit)
    sub.add_parser("status").set_defaults(fn=cmd_status)
    args = ap.parse_args(argv)
    if args.cmd == "review" and args.action != "list" and not args.id:
        ap.error("review needs an id")
    args.fn(args)


if __name__ == "__main__":
    main()
