"""PreToolUse hook that keeps a file-reading agent inside the workspace.

Claude Code's Read, Grep and Glob will open any path the user can, wherever the
agent was started. This hook runs before every tool call of a local agent and
refuses any path that resolves outside the workspace root, symlinks included.

  python -m nightdesk.pathguard /abs/workspace      (hook JSON on stdin)

Exit 0 lets the call through; exit 2 blocks it and shows stderr to the model.
Anything it cannot understand is blocked.
"""
import json
import os
import re
import sys

PATH_KEYS = ("file_path", "path", "notebook_path")
WILDCARD = re.compile(r"[*?\[{]")
# a ".." segment anywhere, or a brace alternative that starts at the filesystem root or the home directory
ESCAPE = re.compile(r"(^|[/{,])\.\.($|[/},])|[{,]\s*[/~]")


def inside(root, cwd, path):
    full = os.path.realpath(os.path.join(cwd, os.path.expanduser(path)))
    return full == root or full.startswith(root + os.sep)


def verdict(root, event):
    """None when the call may go ahead, otherwise the reason it may not."""
    root = os.path.realpath(root)
    cwd = event.get("cwd") or root
    args = event.get("tool_input")
    if not isinstance(args, dict):
        return "tool input is not an object"
    if not inside(root, root, cwd):
        return "working directory is outside the workspace"
    for key in PATH_KEYS:
        value = args.get(key)
        if value is None:
            continue
        if not isinstance(value, str) or not inside(root, cwd, value):
            return f"{key} is outside the workspace"
    if event.get("tool_name") == "Glob":  # a glob can name a directory in the pattern itself
        pattern = args.get("pattern")
        if not isinstance(pattern, str):
            return "pattern is not a string"
        base = os.path.join(cwd, args["path"]) if isinstance(args.get("path"), str) else cwd
        literal = WILDCARD.split(os.path.expanduser(pattern), maxsplit=1)[0]
        if not inside(root, base, literal) or ESCAPE.search(pattern.replace("\\", "/")):
            return "pattern reaches outside the workspace"
    return None


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    try:
        reason = verdict(argv[0], json.load(sys.stdin))
    except Exception as e:  # fail closed
        reason = f"could not check the call ({type(e).__name__})"
    if reason:
        print(f"nightdesk: blocked, {reason}. Only files under the workspace can be read.", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
