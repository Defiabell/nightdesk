# Contributing

Issues and pull requests are welcome. For anything larger than a bug fix, open an issue first so the direction can be agreed before you write code.

## Setup

There is nothing to install. The project uses the Python standard library only, and it should stay that way.

```bash
git clone https://github.com/Defiabell/nightdesk && cd nightdesk
python3 -m unittest discover -s tests -t .
python3 -m nightdesk serve --workspace /tmp/scratch     # a real run; needs the claude CLI
```

Lint with [ruff](https://docs.astral.sh/ruff/): `uvx ruff check .` or `pipx run ruff check .`

## Tests

The tests drive the real pipeline against `tests/fake_claude.py`, which accepts the same flags as `claude -p` and emits the same stream-json, with no model behind it. Markers in the task text such as `[reject]` or `[never]` steer what it does; the file's docstring lists them.

- A change in behaviour comes with a test that fails without it.
- Write tests around ways the thing can break: a malformed reply, a killed process, a hostile request. A test that cannot fail is not worth having.
- `tests/test_pipeline.py::ToolBoundary` and `tests/test_pathguard.py` check the command line of every agent call and the read boundary against the safety model. If your change makes them fail, the change is probably wrong, not the test.

To work on the console without a backend, open `http://127.0.0.1:8791/?mock`. `?mock=60` plays sixty times faster, `&scenario=empty|single|many` picks a data set, and `&skin=paper` shows a skin without saving it.

A skin is a block of colour tokens in `nightdesk/web/skins.css` plus one line in `skin.js`. Pages use the tokens only, never a literal colour; a test checks that every skin defines every token.

## What will not be merged

- Giving any agent a tool that writes, executes, or reaches the network from inside the workspace. The read-only boundary is the product.
- Runtime dependencies.
- Binding the console to anything other than loopback.

## Pull requests

- One change per pull request.
- Commit messages follow [Conventional Commits](https://www.conventionalcommits.org/): `fix(judge): ...`, `feat(console): ...`.
- Add a line under `Unreleased` in `CHANGELOG.md` when users would notice the change.
- CI must be green.

## Layout

```
nightdesk/
  cli.py        argument parsing, startup checks
  pipeline.py   the line: roles, tool boundaries, scoring, brief
  pathguard.py  hook that keeps local agents' reads inside the workspace
  prompts.py    every prompt, in one place
  store.py      append-only event log
  server.py     local HTTP server for the console
  text.py       length counting and parsing helpers
  web/          console (index.html), reading view (read.html, read.js), skins (skins.css, skin.js)
tests/
  fake_claude.py   stand-in for the claude CLI
```

## Security issues

Please do not open a public issue. See [SECURITY.md](SECURITY.md).
