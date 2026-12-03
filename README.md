# Nightdesk

[![CI](https://github.com/Defiabell/nightdesk/actions/workflows/ci.yml/badge.svg)](https://github.com/Defiabell/nightdesk/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)

English | [简体中文](README.zh-CN.md)

Queue research and drafting tasks before you leave, read one-minute answers when you are back.

Nightdesk runs each task through a line of headless [Claude Code](https://docs.claude.com/en/docs/claude-code) agents. A guard decides whether the task is safe to take. A scout searches the web and brings back evidence cards: one claim, the page it came from, and the sentence on that page it rests on. A checker opens every page before anything is written. A writer produces the document from the cards that held up, and a judge goes through it item by item. Drafts under 90 points go back to the writer with the judge's notes. A local console shows the line working in real time.

![The console, showing tasks moving through guard, scout, checker, writer and judge](docs/console.png)

![The line at work: cards flip as the checker confirms them, drafts go back from the judge](docs/pipeline.gif)

> **The console and all prompts are in Chinese**, and so are the documents it writes. An English locale is not there yet.

## What you get

Every task ends as one Markdown file with a fixed shape: an answer in one to three sentences, up to two figures, at most five key points, next steps, what could not be confirmed, and an appendix with the evidence. The part before the appendix is capped at 350 characters. A draft that runs over scores zero on readability, whatever the judge thought of it.

For research, each key point links to its source, and the file ends with the cards it cited: the claim, and the sentence from the page that backs it. A line under the title says how many key points rest on a checked source, so you know how much re-checking is left for you before you read anything else.

Where the answer rests on numbers that can be compared, or is a sequence of actions, the writer puts it in a figure: bars, a line, shares of a whole, or steps. The reading view draws them and plays them in; the file itself keeps them as plain tables, so it reads fine anywhere. A number in a chart has to appear, as written, in the card it cites. This is checked by string matching in code, and a row that fails is cut before the file is written.

![A finished deliverable in the reading view: score ring, charts and steps play in](docs/reading.gif)

When the queue empties, Nightdesk writes a brief that lists every task with its answer, so most of the time you do not open the files at all.

## What it will not do

- **It only reads.** No agent can write files, run commands, or use MCP servers. Tasks that need to send, merge, deploy, delete, or pay are refused by the guard.
- **A score is not correctness.** A checked card means a model opened the page and found the sentence there. It does not mean the page is right, and the checker can still be wrong.
- **It does not make data exist.** A broad question with no solid public numbers behind it comes back marked for your review, with the gaps spelled out. See the numbers below.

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
    S --> C[checker]
    C --> W[writer]
    W --> J[judge]
    J -- "below 90: notes" --> W
    J -- "missing facts" --> S
    J -- "90 or more" --> D[ready to use]
    J -- "out of rounds" --> R[needs your review]
```

1. **Guard** reads the task and answers three things: can this be done by reading and writing a document only, is it research or local drafting or both, and what two to four checks would tell a finished answer from an unfinished one.
2. **Scout** searches and reads the web and returns evidence cards. A card is one claim, the address of the page, its date, and one sentence quoted from the page. Something seen only in a search snippet does not get a card. Skipped for tasks that only need local files.
3. **Checker** opens the page behind every card and answers one question per card: does the page say this. Cards that fail are dropped, cards it could not open are passed on as unconfirmed. It has its own station on the console, where each card flips to pass, fail, or unconfirmed.
4. **Writer** produces the deliverable from the cards that passed and cites them by number, or works from files in the workspace for local tasks. A draft over the length limit goes straight back to be trimmed, before the judge is paid to point it out. Figures do not count toward the limit.
5. **Judge** answers yes or no per item, and the score out of 100 is worked out from those answers: the share of checklist items met (50), the share of key points that rest on a source (30), and three readability questions (20): does it answer first (10), is it free of filler (5), and is what could be drawn shown as a figure (5). A chart with a number no card holds loses that last five, whatever the judge said. For anything from the web, "rests on a source" means the point cites a card the checker confirmed and the judge agrees the card says it. The judge also lists what is wrong and what facts are still missing.
6. Below the pass line, the notes go back to the writer, and missing facts go back to the scout when the shortfall was in the checklist or the evidence rather than in how the draft reads. A point its source does not support is rewritten to what the source says, removed, or moved to the unconfirmed section. After three rounds, or as soon as the score stops rising, the best draft ships anyway, marked as needing your review, with the unresolved notes at the bottom. A draft that passes with notes against it lists them too.

Why cards instead of notes: Claude Code's web fetch hands the calling model a summary of the page, not the page. Notes written from a summary, turned into a draft, then compared with a different summary of the same page will rarely match exactly. A quoted sentence survives all three steps.

Everything the console shows is rebuilt from an append-only event log, so restarting the server loses nothing that finished.

## Safety model

The design rule: **no agent holds private files and a way out at the same time.**

| Role | Tools | Runs in |
|---|---|---|
| Guard | none | empty temp directory |
| Scout | `WebSearch`, `WebFetch` | empty temp directory |
| Checker | `WebFetch` | empty temp directory |
| Writer, research task | none | empty temp directory |
| Writer, local task | `Read`, `Grep`, `Glob` | your workspace |
| Judge, research task | none | empty temp directory |
| Judge, local task | `Read`, `Grep`, `Glob` | your workspace |

Agents are started with `--tools` restricted to the list above, `--strict-mcp-config` with no servers, and the default permission mode, so anything not listed is denied. They load no user or project settings, so hooks and settings in the workspace's own `.claude/` directory are not run.

Claude Code's read tools are not limited to the directory an agent starts in. Local agents therefore run behind a hook, [`nightdesk/pathguard.py`](nightdesk/pathguard.py), that refuses any `Read`, `Grep`, or `Glob` whose path resolves outside the workspace, symlinks included.

The test suite checks this table, the settings flag, and the hook against the actual command line of every call.

The console binds to `127.0.0.1` only. It rejects requests whose `Host` or `Origin` is not local, requires `Content-Type: application/json` on writes, serves deliverables as plain text, and renders them under a strict Content Security Policy with an HTML allowlist.

Two things to know before pointing it at a directory:

- By default deliverables, the event log, and task checkpoints are written inside the workspace, so a later local task can read earlier deliverables and evidence cards, including ones built from web pages. Point `--out` and `--data` somewhere else to keep them apart.
- A task that mixes web research with local files hands web-derived text to an agent that can read your files. That agent has no network access, and it is given the words of each card without its address. Before a research deliverable is written to disk, every link that does not point at a page the checker confirmed is reduced to plain text, so file contents cannot leave inside a link you might click.

More in [SECURITY.md](SECURITY.md).

## Cost and quality, measured

Real tasks on Claude Sonnet, with a small model (`--model-guard haiku --model-checker haiku`) for the guard and the checker. Costs are what the Claude Code CLI reports, which is the API list-price equivalent.

The same six research questions were run on 0.1.0, which passed free-form notes between agents and let the judge name its own scores, and again with evidence cards:

| Research question | 0.1.0 | With evidence cards |
|---|---|---|
| Best time of day to post on a social platform | 86, needs review, $1.05 | 100, ready, $0.73 |
| Posting frequency and follower growth | 85, needs review, $1.08 | 100, ready, $0.14 |
| What raises an account's reach | 87, needs review, $1.48 | 100, ready, $0.30 |
| Limits of headless Claude Code in unattended pipelines | 86, needs review, $2.60 | 94, ready, $0.76 |
| Which content niches pay off fastest | 78, needs review, $1.24 | 83, needs review, $0.76 |
| Popular game genres and who plays them | 77, needs review, $1.61 | 76, needs review, $0.86 |

Four of six now come back ready to use, where none did, in 2 to 7 minutes instead of 7 to 14. The two that stay below the line are broad questions the web does not answer with comparable numbers; their deliverables say which comparisons could not be made. Scores are not on the same scale across the two columns, since the judge used to name its numbers and they are now computed from yes-or-no answers. The pass or fail outcome and the cost are the comparable parts. Six tasks is a small sample, and these runs were made while the feature was being built: the second and fourth rows are from the final build, the others from builds one or two prompt fixes earlier.

| Other tasks | Result | Time | Cost |
|---|---|---|---|
| Asked to push code | refused by the guard | under 10 seconds | $0.01 |
| Local drafting from two source files | 90, ready to use | 3 minutes | $0.28 |

## Options

```
nightdesk serve [--workspace DIR] [--out DIR] [--data DIR] [--port 8791]
                [--workers 3] [--pass 90] [--rounds 3] [--task-budget USD] [--budget USD]
                [--model sonnet] [--model-guard M] [--model-scout M] [--model-checker M]
                [--model-writer M] [--model-judge M]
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
| `--model-guard`, `-scout`, `-checker`, `-writer`, `-judge` | `--model` | A different model for one role, for example a small one for the guard and the checker |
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
