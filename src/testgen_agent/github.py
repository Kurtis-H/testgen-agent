"""Read the story from a GitHub issue, and what changed from its pull request.

    --issue Kurtis-H/bug-hunt-lab#12       the issue's title and body are the story
    --pr    Kurtis-H/bug-hunt-lab#13       the PR's description and changed files

Only api.github.com is called, read-only, with GITHUB_TOKEN if it's set (needed for
private repos and higher rate limits). Either argument can also be a JSON file saved
from the same API, which is how CI and the tests run without network access.

The issue is the story, so criteria must still quote its words. The pull request is
context: the designer and the reviewer see its description and diff, so the reviewer
can point out a criterion the change doesn't implement. Code checks one thing itself:
that the pull request mentions the issue it claims to implement.
"""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, field
from pathlib import Path

import httpx

REF = re.compile(r"^(?P<owner>[A-Za-z0-9-]{1,39})/(?P<repo>[A-Za-z0-9._-]{1,100})#(?P<number>\d{1,7})$")
API = "https://api.github.com"
MAX_FILES = 40
MAX_PATCH_CHARS = 1500


@dataclass
class Issue:
    ref: str
    title: str
    body: str
    url: str = ""

    @property
    def story(self) -> str:
        return f"# {self.title}\n\n{self.body}".strip()


@dataclass
class PullRequest:
    ref: str
    title: str
    body: str
    url: str = ""
    files: list[dict] = field(default_factory=list)  # {"filename", "additions", "deletions", "patch"}

    def describe(self) -> str:
        """What changed, short enough for a prompt."""
        lines = [f"Pull request: {self.title}", self.body.strip()[:1500], "", "Changed files:"]
        for f in self.files[:MAX_FILES]:
            lines.append(f"- {f['filename']} (+{f.get('additions', 0)} -{f.get('deletions', 0)})")
            patch = str(f.get("patch") or "")[:MAX_PATCH_CHARS]
            if patch:
                lines.append("```diff\n" + patch + "\n```")
        return "\n".join(lines)


class GitHubError(Exception):
    pass


def _client() -> httpx.Client:
    headers = {"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28"}
    if os.getenv("GITHUB_TOKEN"):
        headers["Authorization"] = f"Bearer {os.environ['GITHUB_TOKEN']}"
    return httpx.Client(base_url=API, headers=headers, timeout=20)


def _parse(ref: str) -> tuple[str, str, str]:
    m = REF.match(ref.strip())
    if not m:
        raise GitHubError(f"expected OWNER/REPO#NUMBER or a saved JSON file, got {ref!r}")
    return m["owner"], m["repo"], m["number"]


def _get(client: httpx.Client, path: str) -> object:
    resp = client.get(path)
    if resp.status_code == 404:
        raise GitHubError(f"{path}: not found (a private repo needs GITHUB_TOKEN)")
    resp.raise_for_status()
    return resp.json()


def _saved(ref: str) -> dict | None:
    """A JSON file saved from the API, if `ref` names one."""
    path = Path(ref)
    if path.suffix == ".json" and path.is_file():
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            raise GitHubError(f"{ref}: expected a JSON object")
        return data
    return None


def load_issue(ref: str) -> Issue:
    data = _saved(ref)
    if data is None:
        owner, repo, number = _parse(ref)
        with _client() as client:
            raw = _get(client, f"/repos/{owner}/{repo}/issues/{number}")
        if not isinstance(raw, dict):
            raise GitHubError("unexpected reply for the issue")
        if "pull_request" in raw:
            raise GitHubError(f"{ref} is a pull request; pass it with --pr")
        data = {"ref": ref, "title": raw.get("title"), "body": raw.get("body"), "url": raw.get("html_url")}
    return Issue(
        ref=str(data.get("ref") or ref),
        title=str(data.get("title") or ""),
        body=str(data.get("body") or ""),
        url=str(data.get("url") or ""),
    )


def load_pr(ref: str) -> PullRequest:
    data = _saved(ref)
    if data is None:
        owner, repo, number = _parse(ref)
        with _client() as client:
            raw = _get(client, f"/repos/{owner}/{repo}/pulls/{number}")
            files = _get(client, f"/repos/{owner}/{repo}/pulls/{number}/files?per_page={MAX_FILES}")
        if not isinstance(raw, dict) or not isinstance(files, list):
            raise GitHubError("unexpected reply for the pull request")
        data = {
            "ref": ref,
            "title": raw.get("title"),
            "body": raw.get("body"),
            "url": raw.get("html_url"),
            "files": [
                {k: f.get(k) for k in ("filename", "additions", "deletions", "patch")}
                for f in files
                if isinstance(f, dict)
            ],
        }
    files = [f for f in data.get("files") or [] if isinstance(f, dict) and f.get("filename")]
    return PullRequest(
        ref=str(data.get("ref") or ref),
        title=str(data.get("title") or ""),
        body=str(data.get("body") or ""),
        url=str(data.get("url") or ""),
        files=files[:MAX_FILES],
    )


def links_issue(pr: PullRequest, issue: Issue) -> bool:
    """True if the PR's title or description mentions the issue (#12, or OWNER/REPO#12)."""
    m = REF.match(issue.ref)
    number = m["number"] if m else issue.ref.rsplit("#", 1)[-1]
    if not number.isdigit():
        return True  # an issue from a file with no number: nothing to check
    return re.search(rf"(?<![\w/])(?:[\w.-]+/[\w.-]+)?#{number}\b", f"{pr.title}\n{pr.body}") is not None
