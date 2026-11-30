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
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Protocol

import httpx

from testgen_agent.agent import Flagged
from testgen_agent.cases import InvalidCase, TestCase, validate
from testgen_agent.executor import execute
from testgen_agent.spec import Operation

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
or, when one request can't check it (it needs setup or several steps), a manual check:
{"criterion": "AC-1", "manual": "the steps a person would follow"}
Rules:
- Cover each criterion with a positive case and a negative one, and test boundaries exactly at the limit and one past.
- Only use operations and status codes the spec lists. Only assert what the story or spec states.
- For values that must be unique per run, use "{{unique_email}}" or "{{unique_name}}".
- Return ONLY the JSON array."""

REVIEWER = """You are a QA lead reviewing a test design against its user story.
You get the criteria and the proposed cases as JSON. Return a JSON array of notes:
{"about": "AC-2" or a case name, "note": "what's missing or wrong"}
Look for: criteria with no negative case, missing boundaries, cases that test something the story never says,
and places where the story and the API spec disagree. Return [] if the design is sound. Return ONLY the JSON array."""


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

    @property
    def kept(self) -> list[TestCase]:
        return [c for cs in self.cases.values() for c in cs]

    @property
    def questions(self) -> list[Criterion]:
        return [c for c in self.criteria if not c.testable]

    def coverage(self, criterion: Criterion) -> str:
        """covered, manual (only a human check), or gap. Decided by what was kept, not by the team."""
        if self.cases.get(criterion.id):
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


Proposed = list[tuple[str, TestCase]]  # (criterion id, case)
_MODEL_ERRORS = (InvalidCase, httpx.HTTPError, KeyError)


def run_team(
    story: str,
    ops: list[Operation],
    brain: Brain,
    base_url: str,
    runs: int = 3,
    log=lambda _: None,
) -> StoryResult:
    """The analyst, the designer and the reviewer in turn, then every case proven live."""
    res = StoryResult()
    story = story[:MAX_STORY_CHARS]
    if not _analyze(story, brain, res, log):
        return res
    testable = [c for c in res.criteria if c.testable]
    criteria_json = json.dumps([{"id": c.id, "text": c.text} for c in testable], indent=1)
    spec_text = "\n\n".join(o.describe() for o in ops)
    proposed = _design(criteria_json, spec_text, {c.id for c in testable}, ops, brain, res, log)
    if proposed is None:
        return res
    _review(criteria_json, spec_text, proposed, brain, res)
    _prove(proposed, base_url, runs, res, log)
    return res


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
    criteria_json: str, spec_text: str, known: set[str], ops: list[Operation], brain: Brain, res: StoryResult, log
) -> Proposed | None:
    """2. The designer: cases tied to a criterion, each validated against the spec."""
    try:
        designs = _json_array(
            brain.ask("designer", DESIGNER, f"Criteria:\n{criteria_json}\n\nAPI operations:\n{spec_text}")
        )
    except _MODEL_ERRORS as exc:
        res.errors.append(f"designer: {exc}")
        return None
    by_id = {o.operation_id: o for o in ops}
    proposed: Proposed = []
    seen: set[str] = set()
    for item in designs:
        found = _accept(item, known, by_id, seen, res)
        if found is not None:
            proposed.append(found)
    log(f"designer: {len(proposed)} cases, {len(res.manual)} manual checks, {len(res.invalid)} rejected")
    return proposed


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
    case.why = f"{cid}: {case.why}"[:200]
    return cid, case


def _review(criteria_json: str, spec_text: str, proposed: Proposed, brain: Brain, res: StoryResult) -> None:
    """3. The reviewer: advice for a human. Coverage doesn't depend on it."""
    design_json = json.dumps(
        [{"criterion": cid, "name": c.name, "expect_status": c.expect_status, "body": c.body} for cid, c in proposed]
    )
    prompt = f"Criteria:\n{criteria_json}\n\nCases:\n{design_json}\n\nSpec:\n{spec_text}"
    try:
        for note in _json_array(brain.ask("reviewer", REVIEWER, prompt)):
            res.notes.append((str(note.get("about", ""))[:60], str(note.get("note", ""))[:300]))
    except _MODEL_ERRORS as exc:
        res.errors.append(f"reviewer: {exc}")


def _prove(proposed: Proposed, base_url: str, runs: int, res: StoryResult, log) -> None:
    """4. Run each case `runs` times against the live API: kept, flaky, or for review."""
    with httpx.Client(base_url=base_url, timeout=15) as client:
        for cid, case in proposed:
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


class FakeTeam:
    """Scripted replies for CI and the demo, for examples/stories/signup.md.

    Like real models, it makes mistakes on purpose: the analyst invents a rule
    the story never states, the designer cites a criterion that doesn't exist,
    calls an endpoint that isn't in the spec, and expects the wrong status for a
    blank name. The code between the roles has to catch each one.
    """

    model = "fake-team"

    def ask(self, role: str, system: str, user: str) -> str:
        return json.dumps(SIGNUP_SCRIPT[role])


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
        {"criterion": "AC-6", "manual": "Sign up with an email, then sign up again with the same email in different case; expect 409 the second time."},
        {"criterion": "AC-8", "operation_id": "signup", "name": "password without a number refused", "body": _signup(password="abcdefghij", confirm="abcdefghij"), "expect_status": 400},
        {"criterion": "AC-9", "operation_id": "signup", "name": "nickname is optional", "body": _signup(), "expect_status": 201},
        {"criterion": "AC-1", "operation_id": "createUser", "name": "admin creates account", "body": _signup(), "expect_status": 201},
    ],
    "reviewer": [
        {"about": "AC-5", "note": "The spec says age 13 to 120, but the story only gives a minimum. Ask whether 121 should be refused, then add a case."},
        {"about": "AC-4", "note": "Add a case where the confirmation differs only in letter case."},
        {"about": "AC-6", "note": "Needs two requests, so it can't be one generated case; keep the manual check."},
    ],
}  # fmt: skip
