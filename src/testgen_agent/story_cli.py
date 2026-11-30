"""`story2tests --story story.md --spec openapi.json --base-url http://127.0.0.1:3000`"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

from testgen_agent import __version__
from testgen_agent.agent import Result, finish
from testgen_agent.cli import md_escape, parse_mutants, write_report
from testgen_agent.spec import load_spec, operations
from testgen_agent.story import FakeTeam, OllamaBrain, StoryResult, run_team


def report(res: StoryResult, model: str, mutants: dict[str, list[str]]) -> str:
    sections = [
        _traceability(res, model),
        _questions(res),
        _review(res),
        _manual(res),
        _mutants(mutants),
        _notes(res),
        _dropped(res),
        _errors(res),
    ]
    return "\n".join(line for section in sections for line in section) + "\n"


def _traceability(res: StoryResult, model: str) -> list[str]:
    testable = [c for c in res.criteria if c.testable]
    covered = [c for c in testable if res.coverage(c) == "covered"]
    lines = [
        "## story2tests report",
        "",
        f"Team on `{model}` · {len(res.criteria)} criteria · {len(res.kept)} tests kept · "
        f"**{len(covered)} of {len(testable)} testable criteria covered**",
        "",
        "### Traceability",
        "",
        "| Criterion | From the story | Tests kept | Status |",
        "|---|---|---|---|",
    ]
    labels = {"covered": "covered", "manual": "manual check", "gap": "**gap**"}
    for c in res.criteria:
        tests = ", ".join(f"`{t.name}`" for t in res.cases.get(c.id, [])) or "-"
        status = labels[res.coverage(c)] if c.testable else "**question**"
        lines.append(f"| {c.id} | {md_escape(c.quote)} | {tests} | {status} |")
    return [*lines, ""]


def _questions(res: StoryResult) -> list[str]:
    if not res.questions:
        return []
    items = [f"- **{c.id}** ({md_escape(c.quote)}): {md_escape(c.question)}" for c in res.questions]
    return ["### Questions for the product owner", "", *items, ""]


def _review(res: StoryResult) -> list[str]:
    if not res.review:
        return []
    rows = [f"| {cid} | `{f.case.name}` | {md_escape('; '.join(f.problems))} |" for cid, f in res.review]
    return [
        "### Needs human review",
        "",
        "Failed every run: a bug in the API, or a wrong expectation.",
        "",
        "| Criterion | Test | Problem |",
        "|---|---|---|",
        *rows,
        "",
    ]


def _manual(res: StoryResult) -> list[str]:
    if not res.manual:
        return []
    return ["### Manual checks", "", *[f"- **{m.criterion}**: {md_escape(m.steps)}" for m in res.manual], ""]


def _mutants(mutants: dict[str, list[str]]) -> list[str]:
    if not mutants:
        return []
    caught = sum(bool(f) for f in mutants.values())
    rows = [
        f"| {md_escape(name)} | {md_escape(', '.join(failing[:3])) or '**survived**'} |"
        for name, failing in mutants.items()
    ]
    return [
        f"### Mutation score: {caught} of {len(mutants)} caught",
        "",
        "| Mutant | Caught by |",
        "|---|---|",
        *rows,
        "",
    ]


def _notes(res: StoryResult) -> list[str]:
    if not res.notes:
        return []
    return ["### Reviewer notes", "", *[f"- **{md_escape(a)}**: {md_escape(n)}" for a, n in res.notes], ""]


def _dropped(res: StoryResult) -> list[str]:
    if not (res.invented or res.invalid or res.flaky):
        return []
    return [
        "### Dropped",
        "",
        *[f"- {cid}: invented, its quote isn't in the story: {md_escape(q)}" for cid, q in res.invented],
        *[f"- `{md_escape(n)}`: {md_escape(r)}" for n, r in res.invalid],
        *[f"- `{f.case.name}` ({cid}): flaky, {f.problems[0]}" for cid, f in res.flaky],
        "",
    ]


def _errors(res: StoryResult) -> list[str]:
    if not res.errors:
        return []
    return ["### Errors", "", *[f"- {md_escape(e)}" for e in res.errors], ""]


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(
        prog="story2tests",
        description="Turn a user story into API tests with an analyst, a designer and a reviewer, verified live.",
    )
    p.add_argument("--story", required=True, help="the user story, as a text or markdown file")
    p.add_argument("--spec", required=True, help="OpenAPI JSON file or URL")
    p.add_argument("--base-url", required=True, help="the running API to verify tests against")
    p.add_argument("--out", default="story_tests")
    p.add_argument("--provider", choices=["ollama", "fake"], default="ollama")
    p.add_argument("--model", default="qwen2.5-coder:14b")
    p.add_argument("--ollama-url", default=os.getenv("OLLAMA_URL", "http://localhost:11434"))
    p.add_argument("--runs", type=int, default=3)
    p.add_argument("--mutant", action="append", default=[], metavar="NAME=URL")
    p.add_argument("--require-coverage", action="store_true", help="exit 1 if a testable criterion has no test")
    p.add_argument("--md", help="write the report here")
    p.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    args = p.parse_args(argv)

    try:
        story = Path(args.story).read_text(encoding="utf-8")
        ops = operations(load_spec(args.spec))
    except Exception as exc:  # noqa: BLE001 - a missing or broken input is a usage error
        print(f"story2tests: can't read input: {exc}", file=sys.stderr)
        return 2
    mutants = parse_mutants(args.mutant)
    if mutants is None:
        print("story2tests: --mutant must be NAME=URL", file=sys.stderr)
        return 2

    brain = FakeTeam() if args.provider == "fake" else OllamaBrain(args.model, args.ollama_url)
    log = lambda m: print(m, file=sys.stderr)  # noqa: E731
    res = run_team(story, ops, brain, args.base_url, args.runs, log)
    written = finish(Result(kept=res.kept), args.out, args.base_url, mutants, log)

    text = report(res, brain.model, written.mutants)
    write_report(text, args.md)

    if written.pytest_ok is False:
        print("story2tests: generated tests failed when re-run - not trustworthy", file=sys.stderr)
        return 1
    if args.require_coverage and res.gaps:
        print(f"story2tests: no test for {', '.join(c.id for c in res.gaps)}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
