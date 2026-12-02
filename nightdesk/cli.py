"""nightdesk serve | add"""
import argparse
import fcntl
import os
import shutil
import signal
import sys
import threading
import time
from dataclasses import dataclass, field

from . import __version__
from .pipeline import Pipeline
from .server import make_server
from .store import Store

ROLES = ("guard", "scout", "checker", "writer", "judge")


@dataclass
class Config:
    workspace: str
    out: str
    data: str
    port: int = 8791
    workers: int = 3
    passing: int = 90
    rounds: int = 3
    model: str = "sonnet"
    claude_bin: str = "claude"
    models: dict = field(default_factory=dict)  # role -> model, for roles that should not use `model`
    fallback_model: str = ""
    task_budget: float = 0.0  # USD; 0 means no limit
    budget: float = 0.0


def paths(args):
    workspace = os.path.abspath(args.workspace)
    data = os.path.abspath(args.data) if args.data else os.path.join(workspace, ".nightdesk")
    out = getattr(args, "out", None)
    return workspace, (os.path.abspath(out) if out else os.path.join(workspace, "nightdesk-out")), data


def serve(args):
    workspace, out, data = paths(args)
    if not os.path.isdir(workspace):
        sys.exit(f"nightdesk: workspace is not a directory: {workspace}")
    claude = shutil.which(args.claude_bin)
    if not claude:
        sys.exit(f"nightdesk: cannot find `{args.claude_bin}`. Install Claude Code and sign in first: "
                 "https://docs.claude.com/en/docs/claude-code")
    models = {role: m for role in ROLES if (m := getattr(args, "model_" + role))}
    cfg = Config(workspace, out, data, args.port, args.workers, args.passing, args.rounds, args.model,
                 os.path.abspath(claude) if os.sep in claude else claude,  # agents start in other directories
                 models, args.fallback_model or "", args.task_budget, args.budget)
    os.makedirs(cfg.data, exist_ok=True)
    lock = open(os.path.join(cfg.data, "lock"), "w")  # two pipelines on one event log would corrupt it
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        sys.exit(f"nightdesk: another nightdesk is already using {cfg.data}")
    store = Store(cfg.data)
    pipe = Pipeline(store, cfg)
    try:
        server = make_server(store, pipe, cfg)
    except OSError as e:
        pipe.stop()
        sys.exit(f"nightdesk: cannot listen on 127.0.0.1:{cfg.port} ({e.strerror}). Is it already running? Try --port.")
    pipe.resume()  # only now: a second copy that failed to start must not redo (and pay for) anything
    threading.Thread(target=server.serve_forever, daemon=True).start()
    print(f"夜班已开工：http://127.0.0.1:{cfg.port}  （Ctrl-C 收工）\n"
          f"  本地任务只读：{cfg.workspace}\n  交付物：{cfg.out}", flush=True)

    def bye(*_):
        pipe.stop()
        os._exit(0)
    signal.signal(signal.SIGINT, bye)
    signal.signal(signal.SIGTERM, bye)
    while True:
        pipe.tick()
        time.sleep(2)


def add(args):
    _, _, data = paths(args)
    os.makedirs(data, exist_ok=True)
    with open(os.path.join(data, "inbox.txt"), "a", encoding="utf-8") as f:
        f.write(" ".join(args.text).replace("\n", " ") + "\n")
    print("已放进队列；流水线在跑的话两秒内接走。")


def main(argv=None):
    ap = argparse.ArgumentParser(prog="nightdesk", description="An unattended research-and-drafting pipeline "
                                 "on headless Claude Code, with a live console.")
    ap.add_argument("--version", action="version", version=f"nightdesk {__version__}")
    where = argparse.ArgumentParser(add_help=False)
    where.add_argument("--workspace", default=".", help="directory local tasks may read (default: current directory)")
    where.add_argument("--data", help="where the event log and inbox live (default: <workspace>/.nightdesk)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("serve", parents=[where], help="start the pipeline and the console")
    s.add_argument("--out", help="where deliverables are written (default: <workspace>/nightdesk-out)")
    s.add_argument("--port", type=int, default=8791)
    s.add_argument("--workers", type=int, default=3, help="tasks handled at the same time")
    s.add_argument("--pass", dest="passing", type=int, default=90, help="score a draft needs to ship (0-100)")
    s.add_argument("--rounds", type=int, default=3, help="most times the judge reviews one task")
    s.add_argument("--model", default="sonnet", help="model for every role, as `claude --model` takes it")
    for role in ROLES:
        s.add_argument(f"--model-{role}", metavar="MODEL", help=f"model for the {role} only (default: --model)")
    s.add_argument("--fallback-model", metavar="MODEL", help="model to fall back to when the main one is overloaded")
    s.add_argument("--task-budget", type=float, default=0, metavar="USD",
                   help="stop revising a task once it has cost this much and ship the best draft (default: no limit)")
    s.add_argument("--budget", type=float, default=0, metavar="USD",
                   help="pause the whole line once this run has cost this much (default: no limit)")
    s.add_argument("--claude-bin", default="claude", help="the Claude Code executable")
    a = sub.add_parser("add", parents=[where], help="queue a task; the running pipeline picks it up within two seconds")
    a.add_argument("text", nargs="+")
    args = ap.parse_args(argv)
    if args.cmd == "serve":
        if args.workers < 1 or args.rounds < 1:
            ap.error("--workers and --rounds must be at least 1")
        if not 0 <= args.passing <= 100:
            ap.error("--pass must be between 0 and 100")
        if args.task_budget < 0 or args.budget < 0:
            ap.error("--task-budget and --budget cannot be negative")
    (serve if args.cmd == "serve" else add)(args)
