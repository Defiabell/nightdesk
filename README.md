# Nightdesk

[![CI](https://github.com/Defiabell/nightdesk/actions/workflows/ci.yml/badge.svg)](https://github.com/Defiabell/nightdesk/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)

English | [简体中文](README.zh-CN.md)

Queue research and drafting tasks before you leave, read one-minute answers when you are back.

Nightdesk runs each task through four headless [Claude Code](https://docs.claude.com/en/docs/claude-code) agents. A guard decides whether the task is safe to take, a scout searches the web, a writer produces the document, and a judge scores it against a checklist. Drafts under 90 points go back to the writer with the judge's notes. A local console shows the line working in real time.

![The console, showing tasks moving through guard, scout, writer and judge](docs/console.png)

> **The console and all prompts are in Chinese**, and so are the documents it writes. An English locale is not there yet.

## What you get

Every task ends as one Markdown file with a fixed shape: an answer in one to three sentences, at most five key points, next steps, what could not be confirmed, and an appendix with the evidence. The part before the appendix is capped at 350 characters. A draft that runs over scores zero on readability, whatever the judge thought of it.

![A finished deliverable in the reading view](docs/reading.png)

When the queue empties, Nightdesk writes a brief that lists every task with its answer, so most of the time you do not open the files at all.

## What it will not do

- **It only reads.** No agent can write files, run commands, or use MCP servers. Tasks that need to send, merge, deploy, delete, or pay are refused by the guard.
- **A score is not correctness.** The judge is a model checking a draft against a checklist. It opens sources and it catches a lot, and it can still be wrong.
- **It is not cheap for research.** See the numbers below.

## When things go wrong overnight

- **Out of quota.** When Claude Code reports a usage limit, the whole line waits for the reset and then carries on. Nothing is marked failed, and the console shows when work resumes.
- **Restarts.** Every finished stage is checkpointed. After a restart, tasks continue from the last finished stage instead of starting over.
- **Failures.** A failed task keeps its checkpoint. The console has a button to retry it from there.
- **Runaway cost.** `--task-budget` stops revising a task once it has cost that much and ships the best draft. `--budget` pauses the whole line once a run has cost that much.
- **Rounds that change nothing.** If a revision gains fewer than three points, the task ships its best draft instead of paying for another round.

## Quick start

You need Python 3.10 or later, macOS or Linux, and the `claude` CLI installed and signed in.

```bash
pipx install git+https://github.com/Defiabell/nightdesk
cd ~/some/project          # local tasks may read files under this directory
nightdesk serve
```

Open http://127.0.0.1:8791 and type a task into the box, or queue one from another terminal:

```bash
nightdesk add "调研 OAuth 2.1 相比 2.0 去掉了哪些授权方式"
```

Deliverables land in `nightdesk-out/<date>/`. The event log lives in `.nightdesk/`. Add both to `.gitignore` if the directory is a repository.

With the server running, http://127.0.0.1:8791/?mock plays sample events built into the page. It calls no model and touches no real task.

The console comes in six skins: three with the neon look (neon, sunset, terminal) and three quieter ones (midnight, amber, paper). Pick one from the button next to the clock; the reading view follows.

![The six skins](docs/skins.png)

Running from a checkout works too, with no install step and no dependencies:

```bash
git clone https://github.com/Defiabell/nightdesk && cd nightdesk
python3 -m nightdesk serve --workspace ~/some/project
```

## How it works

```mermaid
flowchart LR
    Q[queue] --> G[guard]
    G -- refused --> X[rejected]
    G --> S[scout]
    S --> W[writer]
    W --> J[judge]
    J -- "below 90: notes" --> W
    J -- "missing facts" --> S
    J -- "90 or more" --> D[ready to use]
    J -- "out of rounds" --> R[needs your review]
```

1. **Guard** reads the task and answers three things: can this be done by reading and writing a document only, is it research or local drafting or both, and what two to four checks would tell a finished answer from an unfinished one.
2. **Scout** searches and reads the web and returns notes with URLs and dates. Skipped for tasks that only need local files.
3. **Writer** produces the deliverable from the notes, or from files in the workspace for local tasks.
4. **Judge** scores the draft out of 100: the checklist (50), evidence that holds up when opened (30), and readability (20). It also lists what is wrong and what facts are still missing.
5. Below the pass line, missing facts go back to the scout and the notes go back to the writer. After three rounds, or as soon as the score stops rising, the best draft ships anyway, marked as needing your review, with the unresolved notes at the bottom.

Everything the console shows is rebuilt from an append-only event log, so restarting the server loses nothing that finished.

## Safety model

The design rule: **no agent holds private files and a way out at the same time.**

| Role | Tools | Runs in |
|---|---|---|
| Guard | none | empty temp directory |
| Scout | `WebSearch`, `WebFetch` | empty temp directory |
| Writer, research task | none | empty temp directory |
| Writer, local task | `Read`, `Grep`, `Glob` | your workspace |
| Judge, research task | `WebSearch`, `WebFetch` | empty temp directory |
| Judge, local task | `Read`, `Grep`, `Glob` | your workspace |

Agents are started with `--tools` restricted to the list above, `--strict-mcp-config` with no servers, and the default permission mode, so anything not listed is denied. They load no user or project settings, so hooks and settings in the workspace's own `.claude/` directory are not run.

Claude Code's read tools are not limited to the directory an agent starts in. Local agents therefore run behind a hook, [`nightdesk/pathguard.py`](nightdesk/pathguard.py), that refuses any `Read`, `Grep`, or `Glob` whose path resolves outside the workspace, symlinks included.

The test suite checks this table, the settings flag, and the hook against the actual command line of every call.

The console binds to `127.0.0.1` only. It rejects requests whose `Host` or `Origin` is not local, requires `Content-Type: application/json` on writes, serves deliverables as plain text, and renders them under a strict Content Security Policy with an HTML allowlist.

Two things to know before pointing it at a directory:

- By default deliverables, the event log, and task checkpoints are written inside the workspace, so a later local task can read earlier deliverables and research notes, including ones built from web pages. Point `--out` and `--data` somewhere else to keep them apart.
- A task that mixes web research with local files hands web-derived notes to an agent that can read your files. That agent has no network access, but its output is a document you will read. Treat links in such a document with the care you would give any link.

More in [SECURITY.md](SECURITY.md).

## Cost and quality, measured

These are the first seven real tasks run through it with Claude Sonnet. Costs are what the Claude Code CLI reports, which is the API list-price equivalent.

| Tasks | Result | Time | Cost per task |
|---|---|---|---|
| 1 asked to push code | refused by the guard | under 10 seconds | $0.01 |
| 1 local drafting | 92, ready to use | 2 minutes | $0.82 |
| 5 web research | 78 to 87, needs review | 7 to 14 minutes | $1.05 to $2.60 |

None of the five research tasks reached 90 in three rounds. The usual blocker was the judge opening a source and finding it did not quite say what the draft said, or that a number had only been seen in a search snippet. That is the pipeline doing its job, and it also means the "ready to use" lane is narrow for research. Lower the bar with `--pass` if you prefer more drafts in that lane.

## Options

```
nightdesk serve [--workspace DIR] [--out DIR] [--data DIR] [--port 8791]
                [--workers 3] [--pass 90] [--rounds 3] [--task-budget USD] [--budget USD]
                [--model sonnet] [--model-guard M] [--model-scout M] [--model-writer M] [--model-judge M]
                [--fallback-model M] [--claude-bin claude]
nightdesk add [--workspace DIR] [--data DIR] TEXT
```

| Flag | Default | Meaning |
|---|---|---|
| `--workspace` | current directory | What local tasks may read |
| `--out` | `<workspace>/nightdesk-out` | Where deliverables and briefs are written |
| `--data` | `<workspace>/.nightdesk` | Event log, inbox file, task checkpoints |
| `--workers` | 3 | Tasks handled at the same time |
| `--pass` | 90 | Score a draft needs to count as ready |
| `--rounds` | 3 | Most times the judge reviews one task |
| `--task-budget` | none | Dollars one task may cost before it ships its best draft |
| `--budget` | none | Dollars one run may cost before the whole line pauses |
| `--model` | `sonnet` | Passed to `claude --model` for every role |
| `--model-guard`, `-scout`, `-writer`, `-judge` | `--model` | A different model for one role, for example a small one for the guard |
| `--fallback-model` | none | Passed to `claude --fallback-model`, used when the main model is overloaded |

Costs are what the CLI reports, the API list-price equivalent. On a subscription the budgets are a relative brake, not a bill.

## Development

No dependencies, standard library only.

```bash
python3 -m unittest discover -s tests -t .
```

The tests run the whole pipeline against `tests/fake_claude.py`, a stand-in for the CLI that speaks the same stream-json protocol, so they need no account and cost nothing. See [CONTRIBUTING.md](CONTRIBUTING.md).

## License

[MIT](LICENSE). Bundles [marked](https://github.com/markedjs/marked), also MIT; see [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
