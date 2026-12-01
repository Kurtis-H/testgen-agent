"""A team of three agents that turns a user story into verified API tests.

    story --> analyst --> criteria --> designer --> cases --> reviewer --> notes
                              \\                       |
                               `---- code checks -----+--> run 3x --> traceability

Each role is a separate model call with one job and its own instructions, and
each returns JSON data, never code. Between the roles, code enforces the rules
a model can't be trusted to keep:

* Every criterion must quote the story word for word. A criterion the analyst
  made up (one whose quote isn't in the story) is dropped.
* A criterion that can't be tested as written becomes a question for the
  product owner, not a guess.
* Every test case must name a criterion that exists, and is validated against
  the OpenAPI spec like any testgen case. A check that needs more than one
  request is listed for a human to test, not faked.
* Every case runs 3 times and is kept only if it passes all 3. One that fails
  every run is a bug or a wrong expectation, and goes to review, unchanged.
* Coverage is computed from what was kept, not from what the reviewer says:
  a testable criterion with no kept test is a gap, whatever the team believes.

Planning and proving are separate steps (`plan_team`, then `prove`), so a person
can read and approve the plan before anything runs (see plan.py). Browser cases
(ui.py) and the pull request's changes (github.py) are optional inputs.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol

import httpx

from testgen_agent.agent import Flagged
from testgen_agent.cases import InvalidCase, TestCase, _identifier, validate
from testgen_agent.executor import execute
from testgen_agent.flows import Flow, execute_flow, validate_flow
from testgen_agent.github import PullRequest, links_issue
from testgen_agent.spec import Operation
from testgen_agent.ui import Browser, UICase, validate_ui

MAX_STORY_CHARS = 8000
CRITERION_ID = re.compile(r"^AC-\d{1,2}$")

ANALYST = """You are a QA analyst. Read the user story and list its acceptance criteria as a JSON array.
Each item: {"id": "AC-1", "text": "the rule in your words", "quote": "the exact words from the story it comes from",
 "testable": true or false, "question": "what you'd ask the product owner, only if testable is false"}
Rules:
- "quote" must be copied exactly from the story. Don't add rules the story doesn't state.
- A criterion is testable only if a test could pass or fail it with no judgment call.
  "Fast", "easy" or "nice" are not testable: set testable false and ask for a number.
- Return ONLY the JSON array."""

DESIGNER = """You are a test designer. For each testable acceptance criterion, design API test cases.
Return a JSON array. Each item is either an automated case:
{"criterion": "AC-1", "operation_id": "...", "name": "short_snake_case", "why": "what it checks",
 "query": {...}, "body": {...} or null, "expect_status": <int>, "expect_json": {"dot.path": value}}
or, when it takes several requests (sign in first, create then read back, the same email twice), a flow:
{"criterion": "AC-1", "name": "short_snake_case", "why": "...", "flow": [step, step, ...]}
where each step is an API case with "operation_id", plus "path_params" for {placeholders} in its path,
"save": {"name": "dot.path"} to keep a value from its response, and "auth": "{{saved.token}}" to send it as a
bearer token. Later steps use saved values as "{{saved.name}}". "{{unique_email}}" is the same in every step.
or, only when no requests could check it, a manual check:
{"criterion": "AC-1", "manual": "the steps a person would follow"}
Rules:
- Cover each criterion with a positive case and a negative one, and test boundaries exactly at the limit and one past.
- Only use operations and status codes the spec lists. Only assert what the story or spec states.
- For values that must be unique per run, use "{{unique_email}}" or "{{unique_name}}".
- Return ONLY the JSON array."""

DESIGNER_UI = """
You may also design browser cases, for rules a user sees on a page (error messages, what changes after a fix):
{"criterion": "AC-1", "name": "short_snake_case", "why": "what it checks", "ui": [steps]}
Steps, one verb each: {"goto": "/path"}, {"fill": {"label": "Field label", "value": "text"}},
{"click": {"button": "Button name"}}, {"expect_text": {"testid": "id", "contains": "text"}}, {"expect_empty": {"testid": "id"}}.
Start with goto, end with a check, and only use the labels, buttons and test ids listed for the pages below."""

REPAIR = """Some of the test cases you designed were rejected before running. Each comes with its reason.
Return a JSON array of corrected cases, in the same format as before, for the ones you can fix.
Leave out any you can't fix. Use only the operations, status codes and test data given. Return ONLY the JSON array."""

TEST_DATA = re.compile(r"^#{2,3}\s*test data\s*$(.*?)(?=^#{1,3}\s|\Z)", re.I | re.M | re.S)
MAX_TEST_DATA_CHARS = 1500

REVIEWER = """You are a QA lead reviewing a test design against its user story.
You get the criteria and the proposed cases as JSON. Return a JSON array of notes:
{"about": "AC-2" or a case name, "note": "what's missing or wrong"}
Look for: criteria with no negative case, missing boundaries, cases that test something the story never says,
and places where the story and the API spec disagree. Return [] if the design is sound. Return ONLY the JSON array."""


def split_test_data(story: str) -> tuple[str, str]:
    """The story without its "## Test data" section, and that section's text.

    Test data (accounts, records that already exist) is for the designer, who needs
    real values to sign in with. The analyst never sees it, so it can't become a criterion.
    """
    m = TEST_DATA.search(story)
    if not m:
        return story, ""
    return (story[: m.start()] + story[m.end() :]).strip() + "\n", m.group(1).strip()[:MAX_TEST_DATA_CHARS]


class Brain(Protocol):
    model: str

    def ask(self, role: str, system: str, user: str) -> str: ...


class OllamaBrain:
    """Every role on one local model, each with its own instructions."""

    def __init__(self, model: str, base_url: str = "http://localhost:11434"):
        self.model = model
        self.base_url = base_url.rstrip("/")

    def ask(self, role: str, system: str, user: str) -> str:
        resp = httpx.post(
            f"{self.base_url}/api/chat",
            json={
                "model": self.model,
                "stream": False,
                "options": {"temperature": 0.2},
                "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
            },
            timeout=300,
        )
        resp.raise_for_status()
        return str(resp.json()["message"]["content"])


@dataclass
class Criterion:
    id: str
    text: str
    quote: str
    testable: bool
    question: str = ""


@dataclass
class Manual:
    criterion: str
    steps: str


@dataclass
class UIFlagged:
    case: UICase
    problems: list[str]


@dataclass
class FlowFlagged:
    case: Flow
    problems: list[str]


@dataclass
class StoryResult:
    criteria: list[Criterion] = field(default_factory=list)
    invented: list[tuple[str, str]] = field(default_factory=list)  # (id, quote) not found in the story
    cases: dict[str, list[TestCase]] = field(default_factory=dict)  # criterion -> kept
    review: list[tuple[str, Flagged]] = field(default_factory=list)  # (criterion, failed every run)
    flaky: list[tuple[str, Flagged]] = field(default_factory=list)
    invalid: list[tuple[str, str]] = field(default_factory=list)  # (case name, reason)
    manual: list[Manual] = field(default_factory=list)
    notes: list[tuple[str, str]] = field(default_factory=list)  # reviewer: (about, note)
    errors: list[str] = field(default_factory=list)
    proposed: list[tuple[str, TestCase]] = field(default_factory=list)  # the plan, before proving
    proposed_ui: list[tuple[str, UICase]] = field(default_factory=list)
    ui_cases: dict[str, list[UICase]] = field(default_factory=dict)  # criterion -> kept
    ui_review: list[tuple[str, UIFlagged]] = field(default_factory=list)
    ui_flaky: list[tuple[str, UIFlagged]] = field(default_factory=list)
    proposed_flows: list[tuple[str, Flow]] = field(default_factory=list)
    flows: dict[str, list[Flow]] = field(default_factory=dict)  # criterion -> kept
    flow_review: list[tuple[str, FlowFlagged]] = field(default_factory=list)
    flow_flaky: list[tuple[str, FlowFlagged]] = field(default_factory=list)
    shots: dict[str, list[str]] = field(default_factory=dict)  # UI case name -> screenshots of a passing run
    pr_notes: list[str] = field(default_factory=list)  # code's checks of the PR against the story
    trimmed: list[tuple[str, str]] = field(default_factory=list)  # (case name, assertion) nothing stated
    stated: str = field(default="", repr=False)  # the story, spec and test data, lowercased

    @property
    def kept(self) -> list[TestCase]:
        return [c for cs in self.cases.values() for c in cs]

    @property
    def kept_ui(self) -> list[UICase]:
        return [c for cs in self.ui_cases.values() for c in cs]

    @property
    def kept_flows(self) -> list[Flow]:
        return [c for cs in self.flows.values() for c in cs]

    @property
    def questions(self) -> list[Criterion]:
        return [c for c in self.criteria if not c.testable]

    def coverage(self, criterion: Criterion) -> str:
        """covered, manual (only a human check), or gap. Decided by what was kept, not by the team."""
        if self.cases.get(criterion.id) or self.ui_cases.get(criterion.id) or self.flows.get(criterion.id):
            return "covered"
        if any(m.criterion == criterion.id for m in self.manual):
            return "manual"
        return "gap"

    @property
    def gaps(self) -> list[Criterion]:
        return [c for c in self.criteria if c.testable and self.coverage(c) == "gap"]


def _json_array(text: str) -> list:
    match = re.search(r"\[.*\]", text, re.S)
    if not match:
        raise InvalidCase("no JSON array in the reply")
    try:
        data = json.loads(match.group(0))
    except json.JSONDecodeError as exc:
        raise InvalidCase(f"invalid JSON: {exc}") from exc
    if not isinstance(data, list):
        raise InvalidCase("expected a JSON array")
    return [d for d in data if isinstance(d, dict)]


def _squash(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip().lower()


def read_criteria(raw: list[dict], story: str, res: StoryResult) -> None:
    """Keep the criteria whose quote really is in the story."""
    haystack = _squash(story)
    for item in raw:
        cid = str(item.get("id", "")).strip().upper()
        quote = str(item.get("quote", "")).strip()
        if not CRITERION_ID.match(cid) or any(c.id == cid for c in res.criteria):
            res.errors.append(f"analyst: bad or repeated criterion id {cid!r}")
            continue
        if len(quote) < 8 or _squash(quote) not in haystack:
            res.invented.append((cid, quote[:120]))
            continue
        testable = item.get("testable") is True
        res.criteria.append(
            Criterion(
                id=cid,
                text=str(item.get("text", ""))[:300],
                quote=quote[:300],
                testable=testable,
                question="" if testable else str(item.get("question") or "What exactly should this mean?")[:300],
            )
        )


_MODEL_ERRORS = (InvalidCase, httpx.HTTPError, KeyError)


def plan_team(
    story: str,
    ops: list[Operation],
    brain: Brain,
    pages: list[str] | None = None,
    pr: PullRequest | None = None,
    issue=None,
    log=lambda _: None,
) -> StoryResult:
    """The analyst, the designer and the reviewer in turn. Nothing runs against the app yet.

    pages: outlines of the app's pages (ui.page_outline); with them, the designer may
    propose browser cases. pr: the pull request, as context for the designer and reviewer.
    """
    res = StoryResult()
    story, data = split_test_data(story[:MAX_STORY_CHARS])
    if not _analyze(story, brain, res, log):
        return res
    testable = [c for c in res.criteria if c.testable]
    criteria_json = json.dumps([{"id": c.id, "text": c.text} for c in testable], indent=1)
    context = "\n\n".join(o.describe() for o in ops)
    if data:
        context += "\n\nTest data that already exists (use these exact values):\n" + data
    res.stated = (story + "\n" + context).lower()
    if pr is not None:
        context += "\n\nWhat the pull request changes:\n" + pr.describe()
        _check_pr(pr, issue, res, log)
    system = DESIGNER + (DESIGNER_UI + "\n\n" + "\n\n".join(pages) if pages else "")
    if not _design(system, criteria_json, context, {c.id for c in testable}, ops, bool(pages), brain, res, log):
        return res
    _review(criteria_json, context, brain, res)
    return res


def run_team(
    story: str,
    ops: list[Operation],
    brain: Brain,
    base_url: str,
    runs: int = 3,
    log=lambda _: None,
) -> StoryResult:
    """Plan and prove in one go, with API cases only."""
    res = plan_team(story, ops, brain, log=log)
    prove(res, base_url, runs=runs, log=log)
    return res


def _check_pr(pr: PullRequest, issue, res: StoryResult, log) -> None:
    """Code's own checks of the pull request. Whether it implements each criterion is the reviewer's call."""
    if issue is not None and not links_issue(pr, issue):
        res.pr_notes.append(f"The pull request never mentions {issue.ref}: is it the change for this story?")
    if not pr.files:
        res.pr_notes.append("The pull request changes no files.")
    for note in res.pr_notes:
        log(f"  ! pull request: {note}")


def _analyze(story: str, brain: Brain, res: StoryResult, log) -> bool:
    """1. The analyst: criteria, each quoted from the story. False when there's nothing to test."""
    try:
        read_criteria(_json_array(brain.ask("analyst", ANALYST, f"User story:\n{story}")), story, res)
    except _MODEL_ERRORS as exc:
        res.errors.append(f"analyst: {exc}")
        return False
    for cid, quote in res.invented:
        log(f"  ✗ invented  {cid}: not in the story: {quote!r}")
    testable = sum(c.testable for c in res.criteria)
    log(f"analyst: {testable} testable criteria, {len(res.questions)} questions for the product owner")
    return testable > 0


def _design(
    system: str,
    criteria_json: str,
    context: str,
    known: set[str],
    ops: list[Operation],
    ui: bool,
    brain: Brain,
    res: StoryResult,
    log,
) -> bool:
    """2. The designer: cases tied to a criterion, each validated against the spec or the step rules."""
    try:
        designs = _json_array(
            brain.ask("designer", system, f"Criteria:\n{criteria_json}\n\nAPI operations:\n{context}")
        )
    except _MODEL_ERRORS as exc:
        res.errors.append(f"designer: {exc}")
        return False
    by_id = {o.operation_id: o for o in ops}
    seen: set[str] = set()
    rejected = []  # (item, name, reason): sent back once for repair
    for item in designs:
        if not isinstance(item, dict):
            res.invalid.append(("?", "not a JSON object"))
            continue
        before, trims = len(res.invalid), len(res.trimmed)
        _route(item, known, by_id, ui, seen, res)
        new = res.invalid[before:]
        del res.invalid[before:]
        if new:  # not kept, so nothing was dropped from a test that runs
            del res.trimmed[trims:]
        for name, reason in new:
            if reason == "duplicate of another case":
                res.invalid.append((name, reason))  # nothing to fix
            else:
                rejected.append((item, name, reason))
    if rejected:
        _repair(system, criteria_json, context, known, by_id, ui, seen, rejected, brain, res, log)
    # Report each dropped assertion once, and only for cases that were kept: a case that was
    # rejected, or replaced by its repair, never ran with or without it.
    accepted = {c.name for _, c in res.proposed} | {f.name for _, f in res.proposed_flows}
    res.trimmed = [t for t in dict.fromkeys(res.trimmed) if _identifier(t[0]) in accepted]
    for name, assertion in res.trimmed:
        log(f"  - unstated  {name}: dropped {assertion}")
    log(
        f"designer: {len(res.proposed)} API cases, {len(res.proposed_flows)} flows, {len(res.proposed_ui)} browser cases, "
        f"{len(res.manual)} manual checks, {len(res.invalid)} rejected"
    )
    return True


def _route(
    item: dict, known: set[str], by_id: dict[str, Operation], ui: bool, seen: set[str], res: StoryResult
) -> None:
    """One designed item to its checker: a browser case, a flow, or a single API case."""
    if "ui" not in item:
        item = _only_stated(item, res)
    if "ui" in item:
        _accept_ui(item, known, ui, seen, res)
        return
    if "flow" not in item and item.get("path_params"):
        # One request to a path with {placeholders} is a one-step flow: flows fill them in.
        item = {
            "criterion": item.get("criterion"),
            "name": item.get("name"),
            "why": item.get("why", ""),
            "flow": [{k: v for k, v in item.items() if k not in {"criterion", "name", "why"}}],
        }
    if "flow" in item:
        _accept_flow(item, known, by_id, seen, res)
        return
    found = _accept(item, known, by_id, seen, res)
    if found is not None:
        res.proposed.append(found)


def _leaves(value) -> list[str]:
    if isinstance(value, str):
        return [value]
    if isinstance(value, dict):
        return [s for v in value.values() for s in _leaves(v)]
    if isinstance(value, list):
        return [s for v in value for s in _leaves(v)]
    return []


def _only_stated(item: dict, res: StoryResult) -> dict:
    """Drop assertions on text nobody stated. Returns a copy; the status check always stays.

    "Only assert what the story or spec states" is in the designer's instructions, and
    models still guess exact error messages ("Invalid email format"). A guessed message
    fails against a correct app and hides whether the rule itself holds. So an expected
    text must appear in the story, the spec, the test data, or the case's own request
    (a name sent, then read back), or a placeholder like {{unique_email}}. Numbers and
    true/false are left alone: nothing to look them up in.
    """
    if not res.stated:
        return item

    def keep(case: dict, name: str) -> dict:
        expect = case.get("expect_json")
        if not isinstance(expect, dict):
            return case
        sent = json.dumps([case.get("body"), case.get("query"), case.get("path_params")]).lower()
        kept = {}
        for path, value in expect.items():
            unstated = [v for v in _leaves(value) if "{{" not in v and v.strip().lower() not in res.stated + sent]
            if unstated:
                res.trimmed.append((name, f"{path} = {json.dumps(value)[:120]}"))
            else:
                kept[path] = value
        return {**case, "expect_json": kept}

    name = str(item.get("name") or "?")[:60]
    if isinstance(item.get("flow"), list):
        return {**item, "flow": [keep(s, name) if isinstance(s, dict) else s for s in item["flow"]]}
    return keep(item, name)


def _repair(
    system: str,
    criteria_json: str,
    context: str,
    known: set[str],
    by_id: dict[str, Operation],
    ui: bool,
    seen: set[str],
    rejected: list[tuple[dict, str, str]],
    brain: Brain,
    res: StoryResult,
    log,
) -> None:
    """One round: show the designer its rejected cases and why, and check what comes back the same way.

    A case it can't fix keeps its first reason. There is no second round: a model
    that can't follow the rules after being told why is a finding, not a loop.
    """
    shown = json.dumps([{"case": item, "rejected_because": reason} for item, _, reason in rejected], indent=1)
    try:
        fixed = _json_array(
            brain.ask(
                "repair",
                system + "\n\n" + REPAIR,
                f"Criteria:\n{criteria_json}\n\nAPI operations:\n{context}\n\nRejected cases:\n{shown}",
            )
        )
    except _MODEL_ERRORS as exc:
        res.errors.append(f"designer repair: {exc}")
        fixed = []
    accepted_before = len(res.proposed) + len(res.proposed_flows) + len(res.proposed_ui)
    returned = set()
    for item in fixed:
        if not isinstance(item, dict):
            continue
        returned.add(str(item.get("name") or item.get("manual") or "?")[:60])
        _route(item, known, by_id, ui, seen, res)
    repaired = len(res.proposed) + len(res.proposed_flows) + len(res.proposed_ui) - accepted_before
    accepted = (
        {c.name for _, c in res.proposed}
        | {f.name for _, f in res.proposed_flows}
        | {u.name for _, u in res.proposed_ui}
    )
    for _, name, reason in rejected:
        if name not in returned and name not in accepted:
            res.invalid.append((name, reason))
    log(f"designer: repaired {repaired} of {len(rejected)} rejected cases")


def _accept_flow(item: dict, known: set[str], by_id: dict[str, Operation], seen: set[str], res: StoryResult) -> None:
    cid = str(item.get("criterion", "")).strip().upper()
    name = str(item.get("name") or "?")[:60]
    if cid not in known:
        res.invalid.append((name, f"names criterion {cid or '(none)'}, which isn't a testable criterion"))
        return
    try:
        flow = validate_flow(item, by_id)
    except InvalidCase as exc:
        res.invalid.append((name, str(exc)))
        return
    if "flow:" + flow.key() in seen:
        res.invalid.append((flow.name, "duplicate of another case"))
        return
    seen.add("flow:" + flow.key())
    flow.why = f"{cid}: {flow.why}".rstrip()[:200]
    res.proposed_flows.append((cid, flow))


def _accept_ui(item: dict, known: set[str], ui: bool, seen: set[str], res: StoryResult) -> None:
    cid = str(item.get("criterion", "")).strip().upper()
    name = str(item.get("name") or "?")[:60]
    if not ui:
        res.invalid.append((name, "a browser case, but this run has no pages to test (--ui-page)"))
        return
    if cid not in known:
        res.invalid.append((name, f"names criterion {cid or '(none)'}, which isn't a testable criterion"))
        return
    try:
        case = validate_ui(item)
    except InvalidCase as exc:
        res.invalid.append((name, str(exc)))
        return
    if "ui:" + case.key() in seen:
        res.invalid.append((case.name, "duplicate of another case"))
        return
    seen.add("ui:" + case.key())
    case.why = f"{cid}: {case.why}".rstrip()[:200]
    res.proposed_ui.append((cid, case))


def _accept(
    item: dict, known: set[str], by_id: dict[str, Operation], seen: set[str], res: StoryResult
) -> tuple[str, TestCase] | None:
    """One design item: a case to run, or None (a manual check, or rejected with the reason kept)."""
    cid = str(item.get("criterion", "")).strip().upper()
    name = str(item.get("name") or item.get("manual") or "?")[:60]
    if cid not in known:
        res.invalid.append((name, f"names criterion {cid or '(none)'}, which isn't a testable criterion"))
        return None
    if "manual" in item:
        res.manual.append(Manual(cid, str(item["manual"])[:300]))
        return None
    op = by_id.get(str(item.get("operation_id", "")))
    if op is None:
        res.invalid.append((name, f"unknown operation {item.get('operation_id')!r}"))
        return None
    try:
        case = validate({k: v for k, v in item.items() if k not in {"criterion", "operation_id"}}, op)
    except InvalidCase as exc:
        res.invalid.append((name, str(exc)))
        return None
    if case.key() in seen:
        res.invalid.append((case.name, "duplicate of another case"))
        return None
    seen.add(case.key())
    case.why = f"{cid}: {case.why}".rstrip()[:200]
    return cid, case


def _review(criteria_json: str, context: str, brain: Brain, res: StoryResult) -> None:
    """3. The reviewer: advice for a human. Coverage doesn't depend on it."""
    design = [
        {"criterion": cid, "name": c.name, "expect_status": c.expect_status, "body": c.body} for cid, c in res.proposed
    ]
    design += [{"criterion": cid, "name": c.name, "browser_steps": c.steps} for cid, c in res.proposed_ui]
    design += [
        {
            "criterion": cid,
            "name": f.name,
            "flow": [f"{s.case.operation_id} -> {s.case.expect_status}" for s in f.steps],
        }
        for cid, f in res.proposed_flows
    ]
    prompt = f"Criteria:\n{criteria_json}\n\nCases:\n{json.dumps(design)}\n\nSpec and changes:\n{context}"
    try:
        for note in _json_array(brain.ask("reviewer", REVIEWER, prompt)):
            res.notes.append((str(note.get("about", ""))[:60], str(note.get("note", ""))[:300]))
    except _MODEL_ERRORS as exc:
        res.errors.append(f"reviewer: {exc}")


def prove(
    res: StoryResult,
    base_url: str,
    ui_url: str | None = None,
    runs: int = 3,
    shots_dir: str | Path | None = None,
    log=lambda _: None,
) -> None:
    """4. Run each planned case `runs` times against the live app: kept, flaky, or for review."""
    with httpx.Client(base_url=base_url, timeout=15) as client:
        for cid, case in res.proposed:
            outcomes = [execute(case, client) for _ in range(runs)]
            passes = sum(o.passed for o in outcomes)
            if passes == runs:
                res.cases.setdefault(cid, []).append(case)
                log(f"  ✓ kept      {cid} {case.name}")
            elif passes == 0:
                res.review.append((cid, Flagged(case, outcomes[0].problems)))
                log(f"  ? review    {cid} {case.name}: {'; '.join(outcomes[0].problems)}")
            else:
                res.flaky.append((cid, Flagged(case, [f"passed {passes}/{runs} runs"])))
                log(f"  ~ flaky     {cid} {case.name}")
        for cid, flow in res.proposed_flows:
            outcomes = [execute_flow(flow, client) for _ in range(runs)]
            passes = sum(o.passed for o in outcomes)
            if passes == runs:
                res.flows.setdefault(cid, []).append(flow)
                log(f"  ✓ kept      {cid} {flow.name} (flow of {len(flow.steps)})")
            elif passes == 0:
                res.flow_review.append((cid, FlowFlagged(flow, outcomes[0].problems)))
                log(f"  ? review    {cid} {flow.name} (flow): {'; '.join(outcomes[0].problems)}")
            else:
                res.flow_flaky.append((cid, FlowFlagged(flow, [f"passed {passes}/{runs} runs"])))
                log(f"  ~ flaky     {cid} {flow.name} (flow)")
    if res.proposed_ui:
        _prove_ui(res, ui_url or base_url, runs, Path(shots_dir or "screenshots"), log)


def _prove_ui(res: StoryResult, url: str, runs: int, shots: Path, log) -> None:
    """Browser cases: the screenshots kept are the last run's, so they show what passed or failed."""
    with Browser() as browser:
        for cid, case in res.proposed_ui:
            outcomes = [browser.run(url, case, shots / case.name if i == runs - 1 else None) for i in range(runs)]
            passes = sum(o.passed for o in outcomes)
            res.shots[case.name] = [str(p) for p in outcomes[-1].screenshots]
            if passes == runs:
                res.ui_cases.setdefault(cid, []).append(case)
                log(f"  ✓ kept      {cid} {case.name} (browser)")
            elif passes == 0:
                res.ui_review.append((cid, UIFlagged(case, outcomes[0].problems)))
                log(f"  ? review    {cid} {case.name} (browser): {'; '.join(outcomes[0].problems)}")
            else:
                res.ui_flaky.append((cid, UIFlagged(case, [f"passed {passes}/{runs} runs"])))
                log(f"  ~ flaky     {cid} {case.name} (browser)")


class FakeTeam:
    """Scripted replies for CI and the demo, for examples/stories/signup.md.

    Like real models, it makes mistakes on purpose: the analyst invents a rule
    the story never states, the designer cites a criterion that doesn't exist,
    calls an endpoint that isn't in the spec, and expects the wrong status for a
    blank name. The code between the roles has to catch each one.
    """

    model = "fake-team"

    def __init__(self) -> None:
        self.script = SIGNUP_SCRIPT

    def ask(self, role: str, system: str, user: str) -> str:
        if role == "analyst":  # the story decides which script plays
            self.script = ORDERS_SCRIPT if "Orders are private" in user else SIGNUP_SCRIPT
        reply = self.script[role]
        if self.script is ORDERS_SCRIPT:
            return json.dumps(reply)
        if role == "designer" and "browser cases" in system:
            reply = reply + SIGNUP_UI_SCRIPT  # only when the run has pages to test
        if role == "reviewer" and "What the pull request changes" in user:
            reply = [*PR_REVIEW_SCRIPT, *reply]  # only when the run has a pull request
        return json.dumps(reply)


_ADA = {"name": "Ada", "email": "{{unique_email}}", "password": "correcthorse", "confirm": "correcthorse", "age": 30}


def _signup(**changes: object) -> dict:
    return {**_ADA, **changes}


SIGNUP_SCRIPT: dict[str, list[dict]] = {
    "analyst": [
        {"id": "AC-1", "text": "A shopper with valid details gets an account", "quote": "sign up with my name, a valid email address, a password and my age", "testable": True},
        {"id": "AC-2", "text": "An invalid email is refused", "quote": "An email address that isn't valid is refused", "testable": True},
        {"id": "AC-3", "text": "Passwords shorter than 8 characters are refused", "quote": "The password must be at least 8 characters", "testable": True},
        {"id": "AC-4", "text": "Password and confirmation must match", "quote": "The password and its confirmation must match", "testable": True},
        {"id": "AC-5", "text": "Shoppers under 13 can't sign up", "quote": "Shoppers must be 13 or older", "testable": True},
        {"id": "AC-6", "text": "One account per email", "quote": "Only one account can use an email address", "testable": True},
        {"id": "AC-7", "text": "Signing up feels quick", "quote": "Signing up should feel quick", "testable": False, "question": "How quick? For example, 95% of sign-ups answered within 1 second."},
        {"id": "AC-8", "text": "Passwords need a number", "quote": "The password must contain a number", "testable": True},
    ],
    "designer": [
        {"criterion": "AC-1", "operation_id": "signup", "name": "valid signup creates the account", "why": "all fields valid", "body": _signup(), "expect_status": 201, "expect_json": {"name": "Ada"}},
        {"criterion": "AC-1", "operation_id": "signup", "name": "blank name accepted", "why": "designer assumed a name is optional", "body": _signup(name=""), "expect_status": 201},
        {"criterion": "AC-2", "operation_id": "signup", "name": "email without a dot in the domain refused", "body": _signup(email="ada@example"), "expect_status": 400},
        {"criterion": "AC-2", "operation_id": "signup", "name": "email without an at sign refused", "body": _signup(email="ada.example.com"), "expect_status": 400},
        {"criterion": "AC-3", "operation_id": "signup", "name": "password of exactly 8 accepted", "why": "boundary: at the limit", "body": _signup(password="abcdefgh", confirm="abcdefgh"), "expect_status": 201},
        {"criterion": "AC-3", "operation_id": "signup", "name": "password of 7 refused", "why": "boundary: one under", "body": _signup(password="abcdefg", confirm="abcdefg"), "expect_status": 400},
        {"criterion": "AC-4", "operation_id": "signup", "name": "mismatched confirmation refused", "body": _signup(confirm="correcthorsf"), "expect_status": 400},
        {"criterion": "AC-5", "operation_id": "signup", "name": "age 13 accepted", "why": "boundary: at the limit", "body": _signup(age=13), "expect_status": 201},
        {"criterion": "AC-5", "operation_id": "signup", "name": "age 12 refused", "why": "boundary: one under", "body": _signup(age=12), "expect_status": 400},
        {"criterion": "AC-6", "name": "second signup with the same email refused", "why": "two requests, one address", "flow": [
            {"operation_id": "signup", "body": _signup(), "expect_status": 201},
            {"operation_id": "signup", "body": _signup(name="Bea"), "expect_status": 409},
        ]},
        {"criterion": "AC-8", "operation_id": "signup", "name": "password without a number refused", "body": _signup(password="abcdefghij", confirm="abcdefghij"), "expect_status": 400},
        {"criterion": "AC-9", "operation_id": "signup", "name": "nickname is optional", "body": _signup(), "expect_status": 201},
        {"criterion": "AC-1", "operation_id": "createUser", "name": "admin creates account", "body": _signup(), "expect_status": 201},
    ],
    # The scripted designer fixes nothing it gets back, so its mistakes stay visible.
    "repair": [],
    "reviewer": [
        {"about": "AC-3", "note": "The browser case fixes a short password and submits again; also check that the other fields' errors clear."},
        {"about": "AC-5", "note": "The spec says age 13 to 120, but the story only gives a minimum. Ask whether 121 should be refused, then add a case."},
        {"about": "AC-4", "note": "Add a case where the confirmation differs only in letter case."},
        {"about": "AC-6", "note": "The flow signs up twice with one address. Also try the same address in different letter case."},
    ],
}  # fmt: skip


def _fill_form(**changes: str) -> list[dict]:
    values = {
        "Name": "Ada",
        "Email": "{{unique_email}}",
        "Password": "correcthorse",
        "Confirm password": "correcthorse",
        "Age": "30",
        **changes,
    }
    return [{"fill": {"label": k, "value": v}} for k, v in values.items()]


_SUBMIT = {"click": {"button": "Create account"}}

# Browser cases for signup.html, with two mistakes the step rules must catch.
SIGNUP_UI_SCRIPT: list[dict] = [
    {"criterion": "AC-1", "name": "signup page welcomes a new shopper", "why": "the whole form, as a user fills it", "ui": [{"goto": "/signup.html"}, *_fill_form(), _SUBMIT, {"expect_text": {"testid": "result", "contains": "Welcome, Ada"}}]},
    {"criterion": "AC-2", "name": "signup page explains a bad email", "why": "the user is told which field is wrong", "ui": [{"goto": "/signup.html"}, *_fill_form(Email="ada@example"), _SUBMIT, {"expect_text": {"testid": "email-error", "contains": "Enter a valid email address"}}]},
    {"criterion": "AC-3", "name": "fixing a short password clears its error", "why": "boundary at 8, and the error must go away once fixed", "ui": [{"goto": "/signup.html"}, *_fill_form(Password="abcdefg", **{"Confirm password": "abcdefg"}), _SUBMIT, {"expect_text": {"testid": "password-error", "contains": "at least 8"}}, {"fill": {"label": "Password", "value": "abcdefgh"}}, {"fill": {"label": "Confirm password", "value": "abcdefgh"}}, _SUBMIT, {"expect_empty": {"testid": "password-error"}}, {"expect_text": {"testid": "result", "contains": "Welcome"}}]},
    {"criterion": "AC-5", "name": "signup page refuses a 12 year old", "ui": [{"goto": "/signup.html"}, *_fill_form(Age="12"), _SUBMIT, {"expect_text": {"testid": "age-error", "contains": "13 to 120"}}]},
    {"criterion": "AC-1", "name": "signup on the live site", "why": "designer pointed the browser at another host", "ui": [{"goto": "https://bug-hunt-lab.example/signup.html"}, {"expect_text": {"testid": "result", "contains": "Welcome"}}]},
    {"criterion": "AC-4", "name": "read the session cookie", "ui": [{"goto": "/signup.html"}, {"evaluate": "document.cookie"}, {"expect_empty": {"testid": "confirm-error"}}]},
]  # fmt: skip

# What a reviewer who read examples/github/signup-pr.json should notice.
PR_REVIEW_SCRIPT: list[dict] = [
    {"about": "AC-4", "note": "The pull request's validateSignup never compares the password with its confirmation, yet the story requires it. Either it's missing from this change or it lives elsewhere; the mismatch case will tell."},
    {"about": "AC-6", "note": "Nothing in the pull request stops a second account with the same email."},
]  # fmt: skip


def _login(user: str, password: str, status: int = 200, save: bool = True) -> dict:
    step = {"operation_id": "login", "body": {"username": user, "password": password}, "expect_status": status}
    return {**step, "save": {"token": "token"}} if save else step


def _order(order_id: int, status: int, auth: bool = True, **expect: object) -> dict:
    step: dict = {"operation_id": "get_order", "path_params": {"order_id": order_id}, "expect_status": status}
    if auth:
        step["auth"] = "{{saved.token}}"
    return {**step, "expect_json": expect} if expect else step


# For examples/stories/private-orders.md against vuln-shop. Alice owns order 1, Bob order 2.
ORDERS_SCRIPT: dict[str, list[dict]] = {
    "analyst": [
        {"id": "AC-1", "text": "A shopper can sign in", "quote": "I can sign in with my username and password", "testable": True},
        {"id": "AC-2", "text": "A wrong password is refused", "quote": "A wrong password is refused", "testable": True},
        {"id": "AC-3", "text": "Shoppers see their own order and address", "quote": "I can see my own order, with its shipping address", "testable": True},
        {"id": "AC-4", "text": "Another shopper's order looks like it doesn't exist", "quote": "Another shopper can't see my order, or even tell that it exists", "testable": True},
        {"id": "AC-5", "text": "Orders need a signed-in user", "quote": "Without signing in, no one can see any order", "testable": True},
        {"id": "AC-6", "text": "Orders can be cancelled", "quote": "I can cancel an order before it ships", "testable": True},
    ],
    "designer": [
        {"criterion": "AC-1", "name": "alice signs in", "flow": [_login("alice", "alice123")]},
        {"criterion": "AC-2", "operation_id": "login", "name": "wrong password refused", "body": {"username": "alice", "password": "nope"}, "expect_status": 401},
        {"criterion": "AC-3", "name": "alice reads her own order", "why": "sign in, then read it back", "flow": [_login("alice", "alice123"), _order(1, 200, shipping_address="123 Alice Lane, Springfield")]},
        {"criterion": "AC-4", "name": "alice cannot read bob's order", "why": "the IDOR check: it must look missing", "flow": [_login("alice", "alice123"), _order(2, 404)]},
        {"criterion": "AC-4", "name": "a missing order looks the same", "why": "same answer as someone else's order", "flow": [_login("alice", "alice123"), _order(999999, 404)]},
        {"criterion": "AC-5", "name": "no token, no order", "flow": [_order(1, 401, auth=False)]},
        {"criterion": "AC-5", "name": "order before signing in", "why": "designer used the token before saving it", "flow": [_order(1, 401), _login("alice", "alice123")]},
        {"criterion": "AC-3", "name": "read an order", "why": "designer left out the order id", "flow": [_login("alice", "alice123"), {"operation_id": "get_order", "auth": "{{saved.token}}", "expect_status": 200}]},
        {"criterion": "AC-6", "manual": "Cancel an order before it ships and check it's gone."},
    ],
    # The scripted designer fixes nothing it gets back, so its mistakes stay visible.
    "repair": [],
    "reviewer": [
        {"about": "AC-4", "note": "Also check a signed-in user can't tell order 2 exists from timing or the error text."},
        {"about": "AC-5", "note": "Try an expired or tampered token too, not only a missing one."},
    ],
}  # fmt: skip
