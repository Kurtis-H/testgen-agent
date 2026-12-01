"""story2tests: from a user story (a file or a GitHub issue) to verified API and browser tests.

story2tests --story story.md --spec openapi.json --base-url http://127.0.0.1:3000
story2tests --issue OWNER/REPO#12 --pr OWNER/REPO#13 --spec ... --base-url ... --ui-page /signup.html
story2tests ... --plan-out plan.json          plan only, for a person to approve
story2tests approve plan.json --by NAME
story2tests ... --plan plan.json              run the approved plan
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

from testgen_agent import __version__
from testgen_agent.agent import run_pytest
from testgen_agent.cli import md_escape, parse_mutants, write_report
from testgen_agent.flows import write_flow_tests
from testgen_agent.github import load_issue, load_pr
from testgen_agent.plan import PlanError, approve, load_plan, plan_doc, results_doc
from testgen_agent.render import write_tests
from testgen_agent.spec import load_spec, operations
from testgen_agent.story import FakeTeam, OllamaBrain, StoryResult, plan_team, prove
from testgen_agent.ui import describe, page_outline, write_ui_tests


def report(
    res: StoryResult,
    model: str,
    mutants: dict[str, list[str]],
    source: dict | None = None,
    approval: dict | None = None,
    results_path: str | None = None,
) -> str:
    sections = [
        _traceability(res, model, source or {}, approval, results_path),
        _pull_request(res),
        _questions(res),
        _review(res),
        _manual(res),
        _mutants(mutants),
        _screenshots(res),
        _notes(res),
        _trimmed(res),
        _dropped(res),
        _errors(res),
    ]
    return "\n".join(line for section in sections for line in section) + "\n"


def _traceability(
    res: StoryResult, model: str, source: dict, approval: dict | None, results_path: str | None
) -> list[str]:
    testable = [c for c in res.criteria if c.testable]
    covered = [c for c in testable if res.coverage(c) == "covered"]
    kinds = [f"{len(res.kept)} API"]
    if res.proposed_flows:
        kinds.append(f"{len(res.kept_flows)} multi-step")
    if res.proposed_ui:
        kinds.append(f"{len(res.kept_ui)} browser")
    kept = kinds[0] if len(kinds) == 1 else ", ".join(kinds[:-1]) + " and " + kinds[-1]
    lines = [
        "## story2tests report",
        "",
        f"Team on `{model}` · {len(res.criteria)} criteria · {kept} tests kept · "
        f"**{len(covered)} of {len(testable)} testable criteria covered**",
    ]
    meta = []
    for key, label in (("issue", "Story"), ("pr", "Pull request")):
        if source.get(key):
            ref, url = source[key].get("ref", ""), source[key].get("url", "")
            meta.append(f"- {label}: [{md_escape(ref)}]({url})" if url else f"- {label}: {md_escape(ref)}")
    if approval:
        note = f" ({md_escape(approval['note'])})" if approval.get("note") else ""
        meta.append(
            f"- Plan approved by **{md_escape(approval['by'])}** at {approval.get('at', '')}, before it ran{note}"
        )
    if results_path:
        meta.append(f"- Results: awaiting sign-off (`story2tests approve {md_escape(results_path)} --by NAME`)")
    lines += ["", *meta, ""] if meta else [""]
    lines += [
        "### Traceability",
        "",
        "| Criterion | From the story | Tests kept | Status |",
        "|---|---|---|---|",
    ]
    labels = {"covered": "covered", "manual": "manual check", "gap": "**gap**"}
    for c in res.criteria:
        names = [f"`{t.name}`" for t in res.cases.get(c.id, [])]
        names += [f"`flow: {t.name}`" for t in res.flows.get(c.id, [])]
        names += [f"`ui: {t.name}`" for t in res.ui_cases.get(c.id, [])]
        tests = ", ".join(names) or "-"
        status = labels[res.coverage(c)] if c.testable else "**question**"
        lines.append(f"| {c.id} | {md_escape(c.quote)} | {tests} | {status} |")
    return [*lines, ""]


def _pull_request(res: StoryResult) -> list[str]:
    if not res.pr_notes:
        return []
    return ["### Pull request vs. the story", "", *[f"- {md_escape(n)}" for n in res.pr_notes], ""]


def _screenshots(res: StoryResult) -> list[str]:
    if not res.shots:
        return []
    lines = [
        "### Browser runs",
        "",
        "A screenshot after every step of the last of the 3 runs. The last one shows the final check.",
        "",
        "| Criterion | Browser case | Steps | Result | Screenshots |",
        "|---|---|---|---|---|",
    ]
    flagged = {f.case.name: f.problems for _, f in res.ui_review}
    for cid, case in res.proposed_ui:
        shots = res.shots.get(case.name, [])
        result = "**review**: " + md_escape("; ".join(flagged[case.name])) if case.name in flagged else "kept"
        links = " ".join(f"[{i}]({s})" for i, s in enumerate(shots, 1)) or "-"
        steps = md_escape("; ".join(describe(s) for s in case.steps))
        lines.append(f"| {cid} | `{case.name}` | {steps} | {result} | {links} |")
    return [*lines, ""]


def _questions(res: StoryResult) -> list[str]:
    if not res.questions:
        return []
    items = [f"- **{c.id}** ({md_escape(c.quote)}): {md_escape(c.question)}" for c in res.questions]
    return ["### Questions for the product owner", "", *items, ""]


def _review(res: StoryResult) -> list[str]:
    if not (res.review or res.flow_review or res.ui_review):
        return []
    rows = [f"| {cid} | `{f.case.name}` | {md_escape('; '.join(f.problems))} |" for cid, f in res.review]
    rows += [f"| {cid} | `flow: {f.case.name}` | {md_escape('; '.join(f.problems))} |" for cid, f in res.flow_review]
    rows += [f"| {cid} | `ui: {f.case.name}` | {md_escape('; '.join(f.problems))} |" for cid, f in res.ui_review]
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


def _trimmed(res: StoryResult) -> list[str]:
    if not res.trimmed:
        return []
    return [
        "### Assertions removed",
        "",
        "Expected text that the story, spec and test data never state. The status check stays.",
        "",
        *[f"- `{md_escape(n)}`: {md_escape(a)}" for n, a in res.trimmed],
        "",
    ]


def _dropped(res: StoryResult) -> list[str]:
    if not (res.invented or res.invalid or res.flaky or res.flow_flaky or res.ui_flaky):
        return []
    return [
        "### Dropped",
        "",
        *[f"- {cid}: invented, its quote isn't in the story: {md_escape(q)}" for cid, q in res.invented],
        *[f"- `{md_escape(n)}`: {md_escape(r)}" for n, r in res.invalid],
        *[f"- `{f.case.name}` ({cid}): flaky, {f.problems[0]}" for cid, f in res.flaky],
        *[f"- `flow: {f.case.name}` ({cid}): flaky, {f.problems[0]}" for cid, f in res.flow_flaky],
        *[f"- `ui: {f.case.name}` ({cid}): flaky, {f.problems[0]}" for cid, f in res.ui_flaky],
        "",
    ]


def _errors(res: StoryResult) -> list[str]:
    if not res.errors:
        return []
    return ["### Errors", "", *[f"- {md_escape(e)}" for e in res.errors], ""]


def approve_main(argv: list[str]) -> int:
    p = argparse.ArgumentParser(prog="story2tests approve", description="Approve a plan, or sign off results.")
    p.add_argument("file", help="plan.json or results.json")
    p.add_argument("--by", required=True, help="who approves")
    p.add_argument("--note", default="")
    args = p.parse_args(argv)
    try:
        a = approve(args.file, args.by, args.note)
    except (PlanError, OSError, json.JSONDecodeError) as exc:
        print(f"story2tests: {exc}", file=sys.stderr)
        return 2
    print(f"approved by {a['by']} at {a['at']} (sha256 {a['sha256'][:12]})")
    return 0


def _args(argv: list[str] | None) -> argparse.Namespace:
    p = argparse.ArgumentParser(
        prog="story2tests",
        description="Turn a user story into API and browser tests with an analyst, a designer and a reviewer, "
        "verified live. `story2tests approve FILE --by NAME` approves a plan or signs off results.",
    )
    src = p.add_mutually_exclusive_group(required=True)
    src.add_argument("--story", help="the user story, as a text or markdown file")
    src.add_argument("--issue", help="a GitHub issue as the story: OWNER/REPO#N, or a JSON file saved from the API")
    src.add_argument("--plan", help="run this approved plan instead of asking the team")
    p.add_argument("--pr", help="the pull request for the story: OWNER/REPO#N or a saved JSON file")
    p.add_argument("--spec", required=True, help="OpenAPI JSON file or URL")
    p.add_argument("--base-url", required=True, help="the running API to verify tests against")
    p.add_argument("--ui-url", help="the web app, if not served from --base-url")
    p.add_argument(
        "--ui-page", action="append", default=[], metavar="PATH", help="a page the team may test in a browser"
    )
    p.add_argument("--plan-out", help="plan only: write the plan here (and a .md next to it) for approval")
    p.add_argument("--results", help="write the results here, for sign-off")
    p.add_argument("--out", default="story_tests")
    p.add_argument("--provider", choices=["ollama", "fake"], default="ollama")
    p.add_argument("--model", default="qwen2.5-coder:14b")
    p.add_argument("--ollama-url", default=os.getenv("OLLAMA_URL", "http://localhost:11434"))
    p.add_argument("--runs", type=int, default=3)
    p.add_argument("--mutant", action="append", default=[], metavar="NAME=URL")
    p.add_argument("--require-coverage", action="store_true", help="exit 1 if a testable criterion has no test")
    p.add_argument("--md", help="write the report here")
    p.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    return p.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if argv[:1] == ["approve"]:
        return approve_main(argv[1:])
    args = _args(argv)
    log = lambda m: print(m, file=sys.stderr)  # noqa: E731
    mutants = parse_mutants(args.mutant)
    if mutants is None:
        print("story2tests: --mutant must be NAME=URL", file=sys.stderr)
        return 2
    ui_url = args.ui_url or args.base_url
    try:
        ops = operations(load_spec(args.spec))
        if args.plan:
            res, plan = load_plan(args.plan, ops)
            model, source, approval = str(plan.get("model", "?")), plan.get("source") or {}, plan["approval"]
            log(f"running the plan approved by {approval['by']}")
        else:
            res, plan, model, source, approval = _plan(args, ops, ui_url, log)
    except PlanError as exc:
        print(f"story2tests: {exc}", file=sys.stderr)
        return 1
    except Exception as exc:  # noqa: BLE001 - a missing or broken input is a usage error
        print(f"story2tests: can't read input: {exc}", file=sys.stderr)
        return 2

    if args.plan_out:
        _write_plan(args.plan_out, plan)
        log(f"plan written to {args.plan_out}; approve it with `story2tests approve {args.plan_out} --by NAME`")
        return 0 if not res.errors else 1

    prove(res, args.base_url, ui_url, args.runs, Path(args.out) / "proof-screenshots", log)
    suite_ok, caught = _write_and_score(res, args.out, args.base_url, mutants, log)
    write_report(report(res, model, caught, source, approval, args.results), args.md)
    if args.results:
        Path(args.results).write_text(
            json.dumps(results_doc(res, plan if args.plan else None, caught, suite_ok), indent=1) + "\n",
            encoding="utf-8",
        )

    if suite_ok is False:
        print("story2tests: generated tests failed when re-run - not trustworthy", file=sys.stderr)
        return 1
    if args.require_coverage and res.gaps:
        print(f"story2tests: no test for {', '.join(c.id for c in res.gaps)}", file=sys.stderr)
        return 1
    return 0


def _plan(args: argparse.Namespace, ops, ui_url: str, log):
    source: dict = {}
    issue = pr = None
    if args.issue:
        issue = load_issue(args.issue)
        story = issue.story
        source["issue"] = {"ref": issue.ref, "url": issue.url}
    else:
        story = Path(args.story).read_text(encoding="utf-8")
        source["story"] = {"ref": args.story}
    if args.pr:
        pr = load_pr(args.pr)
        source["pr"] = {"ref": pr.ref, "url": pr.url}
    source["text"] = story
    pages = [page_outline(ui_url, path) for path in args.ui_page]
    brain = FakeTeam() if args.provider == "fake" else OllamaBrain(args.model, args.ollama_url)
    res = plan_team(story, ops, brain, pages=pages, pr=pr, issue=issue, log=log)
    return res, plan_doc(res, source, brain.model), brain.model, source, None


def _write_plan(path: str, plan: dict) -> None:
    Path(path).write_text(json.dumps(plan, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    Path(path).with_suffix(".md").write_text(plan_markdown(plan), encoding="utf-8")


def plan_markdown(plan: dict) -> str:
    """The plan for a person to read before approving it."""
    lines = ["## story2tests plan: for approval", "", f"Team on `{plan.get('model')}`. Nothing has run yet.", ""]
    lines += ["### Acceptance criteria", "", "| Criterion | From the story | Testable |", "|---|---|---|"]
    for c in plan["criteria"]:
        testable = "yes" if c["testable"] else "question: " + md_escape(c["question"])
        lines.append(f"| {c['id']} | {md_escape(c['quote'])} | {testable} |")
    lines += ["", "### API cases", ""]
    for c in plan["api_cases"]:
        body = f" with `{md_escape(json.dumps(c['body']))}`" if c.get("body") is not None else ""
        lines.append(f"- **{c['criterion']}** `{c['name']}`: {c['operation_id']}{body}, expect {c['expect_status']}")
    if plan.get("flows"):
        lines += ["", "### Multi-step flows", ""]
        for f in plan["flows"]:
            steps = "; then ".join(_step_text(s) for s in f["flow"])
            lines.append(f"- **{f['criterion']}** `{f['name']}`: {md_escape(steps)}")
    if plan["ui_cases"]:
        lines += ["", "### Browser cases", ""]
        for c in plan["ui_cases"]:
            steps = "; ".join(describe(s) for s in c["ui"])
            lines.append(f"- **{c['criterion']}** `{c['name']}`: {md_escape(steps)}")
    for title, items in (
        ("Manual checks", [f"**{m['criterion']}**: {md_escape(m['steps'])}" for m in plan["manual"]]),
        ("Reviewer notes", [f"**{md_escape(a)}**: {md_escape(n)}" for a, n in plan["reviewer_notes"]]),
        ("Pull request vs. the story", [md_escape(n) for n in plan["pull_request_notes"]]),
        (
            "Dropped by the checks",
            [f"{md_escape(n)}: {md_escape(r)}" for n, r in plan["dropped"]["invalid"]]
            + [f"{cid}: invented, not in the story" for cid, _ in plan["dropped"]["invented"]],
        ),
    ):
        if items:
            lines += ["", f"### {title}", "", *[f"- {i}" for i in items]]
    lines += ["", "Edit the JSON to drop or fix a case, then: `story2tests approve <plan.json> --by NAME`", ""]
    return "\n".join(lines)


def _step_text(s: dict) -> str:
    params = ", ".join(f"{k}={v}" for k, v in (s.get("path_params") or {}).items())
    body = f" with {json.dumps(s['body'])}" if s.get("body") is not None else ""
    auth = " as the signed-in user" if s.get("auth") else ""
    save = f", keep {', '.join(s['save'])}" if s.get("save") else ""
    return f"{s['operation_id']}({params}){body}{auth} expect {s['expect_status']}{save}"


def _write_and_score(res: StoryResult, out: str, base_url: str, mutants: dict[str, str], log):
    """Write the kept tests, re-run them as plain pytest, and score them against the mutants."""
    write_tests(res.kept, out)
    write_flow_tests(res.kept_flows, out)
    write_ui_tests(res.kept_ui, out)
    if not (res.kept or res.kept_flows or res.kept_ui):
        return None, {}
    ok, failing = run_pytest(out, base_url)
    log(f"generated suite against {base_url}: {'pass' if ok else 'FAIL ' + ', '.join(failing)}")
    caught: dict[str, list[str]] = {}
    for name, url in mutants.items():
        _, caught[name] = run_pytest(out, url)
        log(f"mutant {name}: {'caught by ' + ', '.join(caught[name]) if caught[name] else 'SURVIVED'}")
    return ok, caught


if __name__ == "__main__":
    sys.exit(main())
