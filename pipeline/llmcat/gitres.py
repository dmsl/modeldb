"""Resolve files in public GitHub repositories with plain git.

git tells us the current commit of a branch and, for sources that publish dated files,
which file is the newest. The file itself is then downloaded over HTTPS from
raw.githubusercontent.com at that exact commit, so every pull records its revision.
No GitHub API token is needed.
"""
from __future__ import annotations

import os
import re
import subprocess
from pathlib import Path

GIT_ENV = {**os.environ, "GIT_TERMINAL_PROMPT": "0", "GIT_ASKPASS": "true"}


class GitError(Exception):
    pass


def _git(args: list[str], cwd: Path | None = None, timeout: int = 180) -> str:
    try:
        p = subprocess.run(["git", *args], cwd=cwd, env=GIT_ENV, capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        raise GitError(f"git {args[0]} timed out after {timeout}s") from None
    if p.returncode != 0:
        msg = (p.stderr or p.stdout).strip().splitlines()
        raise GitError(f"git {args[0]} failed: {msg[-1] if msg else p.returncode}")
    return p.stdout


def head_commit(repo: str, branch: str) -> str:
    out = _git(["ls-remote", f"https://github.com/{repo}", f"refs/heads/{branch}"], timeout=60)
    if not out.strip():
        raise GitError(f"branch {branch} not found in {repo}")
    return out.split()[0]


def _mirror(repo: str, branch: str, cache: Path) -> Path:
    """A blob-less, depth-1 bare clone: tree and commit metadata only, no file contents."""
    d = cache / "git" / repo.replace("/", "__")
    if not (d / "HEAD").exists():
        d.parent.mkdir(parents=True, exist_ok=True)
        _git(["clone", "--bare", "--filter=blob:none", "--depth", "1", "--branch", branch,
              f"https://github.com/{repo}", str(d)])
    else:
        _git(["fetch", "--depth", "1", "--filter=blob:none", "origin", f"+refs/heads/{branch}:refs/heads/{branch}"], cwd=d)
    return d


def tree(repo: str, branch: str, cache: Path) -> tuple[str, str, list[str]]:
    """(commit sha, commit date ISO, list of file paths) for the branch head."""
    d = _mirror(repo, branch, cache)
    sha = _git(["rev-parse", f"refs/heads/{branch}"], cwd=d).strip()
    date = _git(["log", "-1", "--format=%cI", sha], cwd=d).strip()
    files = _git(["ls-tree", "-r", "--name-only", sha], cwd=d).splitlines()
    return sha, date, files


def latest_matching(files: list[str], pattern: str) -> str:
    """The path whose first regex group sorts last (dated folders and files)."""
    rx = re.compile(pattern)
    hits = [(m.group(1), f) for f in files if (m := rx.search(f))]
    if not hits:
        raise GitError(f"no file matches {pattern}")
    return max(hits)[1]


def raw_url(repo: str, sha: str, path: str) -> str:
    return f"https://raw.githubusercontent.com/{repo}/{sha}/{path}"
