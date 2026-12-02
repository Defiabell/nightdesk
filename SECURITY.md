# Security

## Reporting a vulnerability

Report privately through [GitHub's vulnerability reporting](https://github.com/Defiabell/nightdesk/security/advisories/new). Please do not open a public issue.

Only the latest release is supported.

## What Nightdesk defends against

**An agent misusing what it can see.** Agents read untrusted web pages, so any of them may end up following instructions that are not yours. The design assumes this will happen and limits what it can cost:

- No agent has both file access and network access. The scout and the checker see the web and run in an empty temporary directory; the research judge has no tools at all. The local writer and local judge can read the workspace and have no network tool.
- Reads stop at the workspace. Claude Code's `Read`, `Grep`, and `Glob` accept any path on disk, so local agents run behind a `PreToolUse` hook (`nightdesk/pathguard.py`) that resolves each path, symlinks included, and refuses anything outside the workspace. If the hook cannot understand a call, it refuses it.
- Agents load no user or project settings (`--setting-sources ""`), so hooks in a workspace's own `.claude/` directory do not run.
- No agent has a tool that writes files, runs commands, or talks to an MCP server. Agents run in the default permission mode with an explicit tool list, so everything else is denied.
- Links in a research deliverable are an allowlist. Only addresses of pages the checker opened and confirmed survive; every other link, image, or bare address is reduced to its text before the file is written. A local-only task has no cards, so its links are left as written.
- The only thing an agent produces is text. Nightdesk writes that text to a Markdown file under the output directory, under a filename it builds itself.

**Other web pages reaching the local console.** The server listens on `127.0.0.1` only, and browsers will still let any site send requests there. So it refuses requests with a non-local `Host` (DNS rebinding) or a non-local `Origin`, and accepts writes only as `application/json`, which a cross-site form cannot send.

**Agent-written text running as code in your browser.** Deliverables are served as `text/plain`. The reading view renders them through an allowlist of tags, keeps only `http` and `https` links, drops images, and runs under a Content Security Policy that allows no inline or third-party script.

## What it does not defend against

- **A misleading document.** Injected instructions can still shape what a deliverable says. The checker opens the page behind each claim and catches some of it. Read with the same care you would give any unreviewed draft.
- **Text in a mixed task.** A task that needs both the web and local files gives web-derived text to an agent that can read your workspace. That agent cannot send anything out, it is not given the addresses of the pages, and links it writes are removed unless they point at a page the checker confirmed. It could still be talked into putting file contents into the visible text of the document, which stays on your disk.
- **Earlier output inside the workspace.** By default `nightdesk-out/` and `.nightdesk/` live in the workspace, so a local task can read earlier deliverables, the event log, and the checkpoints of tasks in progress (which hold evidence cards). Some of that text came from web pages. Use `--out` and `--data` to move them out if that matters to you.
- **Changes in Claude Code itself.** The tool list, the permission mode, and the path guard all rely on the `claude` CLI honouring its flags and hooks. Nightdesk does not sandbox the process.
- **Other users on the same machine.** Anyone who can reach `127.0.0.1:8791` on your machine can queue tasks and read deliverables. There is no login.
- **What you put in a task.** Task text is sent to the model, and for research tasks it shapes web searches. Do not paste secrets into it.
