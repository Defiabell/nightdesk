# Changelog

All notable changes to this project are documented here. The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and the project uses [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Added

- Six skins for the console and the reading view (neon, sunset, terminal, midnight, amber, paper), with a picker next to the clock. The choice is remembered in the browser; `?skin=<name>` shows one without saving it.

- The line waits out a usage limit instead of failing every queued task, and the console shows when work resumes.
- Stage checkpoints: a restart continues each task from its last finished stage, and what it already cost still counts.
- Retry for failed tasks, from the console or `POST /api/retry`, continuing from the checkpoint.
- `--task-budget` and `--budget`.
- `--model-guard`, `--model-scout`, `--model-writer`, `--model-judge`, and `--fallback-model`.

- Evidence cards. The scout returns claims with the page and the quoted sentence each rests on, a new checker role opens every page before writing, and only confirmed cards reach the writer. `--model-checker` picks its model.
- Research deliverables link each key point to its source, list the cited cards with their quoted sentences, and say under the title how many key points rest on a checked source.
- Links in a research deliverable that do not point at a confirmed page are reduced to plain text before the file is written.
- The checker has its own station on the console, where the last batch of cards flips to pass, fail, or unconfirmed. The task panel shows the score as a three-part ring.
- A draft over the length limit is sent back for trimming before it is judged, so no round is spent finding out it was too long.

- Figures in deliverables. The writer can put up to two under a new 图表 section: bars, a line, shares of a whole, or steps. They are written to the file as plain tables and do not count toward the length limit.
- A number in a chart must appear, as written, in a confirmed card it cites. Rows that fail are cut before the file is written and listed for the writer to fix.
- The reading view draws figures and plays them in, shows the score, checked key points and checked cards as a strip of marks under the answer, turns key points, next steps and open questions into marked cards, and lists evidence cards in their own fold. Motion is off under `prefers-reduced-motion`.

### Changed

- Readability is now three questions: answer first (10), no filler (5), shown as a figure where there was something to show (5).
- The judge answers yes or no per checklist item, per key point, and on the readability questions; the score is computed from those answers. It no longer names its own numbers, and for research it no longer needs web access.
- Checkpoints written by 0.1.0-era builds are ignored: an interrupted task from before the upgrade starts over.
- Missing facts go back to the scout only when the checklist or the evidence fell short, not when the draft merely read badly.
- Notes the judge left on a draft that passed are listed at the end of the deliverable.
- A revision that gains fewer than three points ends the task with its best draft instead of another round.
- Text is sharper: the full-screen scanline overlay, the glow behind text, and the background blur are gone. Secondary text has more contrast.

### Fixed

- A relative `--claude-bin` path was not found once agents started in their own directories.

## [0.1.0] - 2026-12-03

First public release.

### Added

- Four-role pipeline on headless Claude Code: guard, scout, writer, judge. Drafts scoring under the pass line go back with the judge's notes, and missing facts go back to the scout.
- Per-role tool boundaries: no agent has both file access and web access, and none can write, run commands, or use MCP servers.
- Path guard hook that keeps local agents' reads inside the workspace. Agents load no settings files, so a workspace's own hooks do not run.
- Fixed deliverable format with a 350-character cap on the part before the appendix. Over the cap scores zero on readability.
- Live console at `127.0.0.1:8791`, rebuilt from an append-only event log, with a built-in `?mock` mode that calls no model.
- Reading view for deliverables and briefs, rendered under a strict Content Security Policy with an HTML allowlist.
- Brief written when the queue empties, carrying each task's answer.
- Archive and restore finished tasks from the console.
- `nightdesk add` and an inbox file for queueing tasks without the browser.
- Tasks interrupted by a shutdown are redone on the next start. A second copy on the same data directory or port exits without redoing anything.

[Unreleased]: https://github.com/Defiabell/nightdesk/compare/v0.1.0...HEAD
[0.1.0]: https://github.com/Defiabell/nightdesk/releases/tag/v0.1.0
