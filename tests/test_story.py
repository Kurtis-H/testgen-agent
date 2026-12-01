"""The story-to-tests team: what the code between the roles catches, and the whole run."""

import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

from testgen_agent.spec import load_spec, operations
from testgen_agent.story import SIGNUP_SCRIPT, FakeTeam, StoryResult, read_criteria, run_team
from testgen_agent.story_cli import main

ROOT = Path(__file__).parent.parent
SPEC = ROOT / "examples" / "bug-hunt-lab.openapi.json"
STORY = (ROOT / "examples" / "stories" / "signup.md").read_text(encoding="utf-8")


class Signup(BaseHTTPRequestHandler):
    """bug-hunt-lab's signup rules, enough for the example story."""

    bug: str = ""
    emails: set = set()

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])) or b"{}")
        email = str(body.get("email", ""))
        password = str(body.get("password", ""))
        ok_email = "@" in email and ("." in email.split("@")[-1] or self.bug == "loose-email")
        long_enough = len(password) > 8 if self.bug == "off-by-one" else len(password) >= 8
        ok = (
            str(body.get("name", "")).strip()
            and ok_email
            and long_enough
            and password == body.get("confirm")
            and isinstance(body.get("age"), int)
            and 13 <= body["age"] <= 120
        )
        taken = ok and email.lower() in self.emails
        if ok and not taken:
            self.emails.add(email.lower())
        data = json.dumps({"name": body.get("name")} if ok and not taken else {"errors": {}}).encode()
        self.send_response(409 if taken else 201 if ok else 400)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *a):
        pass


def serve(bug: str = "") -> tuple[HTTPServer, str]:
    handler = type("H", (Signup,), {"bug": bug, "emails": set()})
    server = HTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, f"http://127.0.0.1:{server.server_port}"


@pytest.fixture(scope="module")
def api():
    server, url = serve()
    yield url
    server.shutdown()


@pytest.fixture
def ops():
    return operations(load_spec(str(SPEC)))


class Scripted:
    model = "scripted"

    def __init__(self, **replies):
        self.replies = {**SIGNUP_SCRIPT, **replies}
        self.asked: list[str] = []

    def ask(self, role, system, user):
        self.asked.append(role)
        reply = self.replies[role]
        return reply if isinstance(reply, str) else json.dumps(reply)


# --- the analyst: criteria must come from the story ------------------------------------


def test_a_criterion_whose_quote_isnt_in_the_story_is_dropped():
    res = StoryResult()
    read_criteria(
        [
            {"id": "AC-1", "quote": "Shoppers must be 13 or older", "testable": True},
            {"id": "AC-2", "quote": "Shoppers must be 18 or older", "testable": True},
        ],
        STORY,
        res,
    )
    assert [c.id for c in res.criteria] == ["AC-1"]
    assert res.invented == [("AC-2", "Shoppers must be 18 or older")]


def test_quotes_match_whatever_the_spacing_and_case():
    res = StoryResult()
    read_criteria([{"id": "AC-1", "quote": "shoppers   MUST be\n13 or older", "testable": True}], STORY, res)
    assert len(res.criteria) == 1


def test_a_quote_too_short_to_mean_anything_is_dropped():
    res = StoryResult()
    read_criteria([{"id": "AC-1", "quote": "I", "testable": True}], STORY, res)
    assert res.criteria == [] and res.invented


def test_bad_and_repeated_ids_are_refused():
    res = StoryResult()
    quote = "Shoppers must be 13 or older"
    read_criteria(
        [{"id": "rule one", "quote": quote}, {"id": "AC-1", "quote": quote}, {"id": "AC-1", "quote": quote}], STORY, res
    )
    assert [c.id for c in res.criteria] == ["AC-1"]
    assert len(res.errors) == 2


def test_an_untestable_criterion_becomes_a_question_not_a_test(api, ops):
    res = run_team(STORY, ops, FakeTeam(), api)
    (vague,) = res.questions
    assert vague.quote == "Signing up should feel quick"
    assert "95%" in vague.question
    assert vague.id not in res.cases


def test_untestable_without_a_question_still_asks_one():
    res = StoryResult()
    read_criteria([{"id": "AC-1", "quote": "Signing up should feel quick", "testable": False}], STORY, res)
    assert res.criteria[0].question


# --- the designer: every case traces to a criterion and fits the spec -------------------


def test_cases_for_unknown_or_invented_criteria_are_dropped(api, ops):
    res = run_team(STORY, ops, FakeTeam(), api)
    reasons = dict(res.invalid)
    assert "AC-9" in reasons["nickname is optional"]
    assert "AC-8" in reasons["password without a number refused"]  # its criterion was invented
    assert "createUser" in reasons["admin creates account"]


def test_every_kept_test_names_its_criterion(api, ops):
    res = run_team(STORY, ops, FakeTeam(), api)
    for cid, cases in res.cases.items():
        assert all(c.why.startswith(f"{cid}:") for c in cases)


def test_a_wrong_expectation_goes_to_review_unchanged(api, ops):
    res = run_team(STORY, ops, FakeTeam(), api)
    (flagged,) = [f for _, f in res.review]
    assert flagged.case.name == "blank_name_accepted"
    assert flagged.case.expect_status == 201  # not "fixed" to match the API
    assert flagged.problems == ["status 400, expected 201"]


def test_two_requests_become_a_flow_and_cover_the_criterion(api, ops):
    res = run_team(STORY, ops, FakeTeam(), api)
    (flow,) = res.flows["AC-6"]
    assert [s.case.expect_status for s in flow.steps] == [201, 409]
    assert res.manual == []


def test_a_check_no_request_can_make_is_listed_for_a_human(api, ops):
    design = [d for d in SIGNUP_SCRIPT["designer"] if d.get("criterion") != "AC-6"]
    design.append({"criterion": "AC-6", "manual": "Ask support to merge two accounts."})
    res = run_team(STORY, ops, Scripted(designer=design), api)
    assert [m.criterion for m in res.manual] == ["AC-6"]
    assert (
        next(c for c in res.criteria if c.id == "AC-6")
        and res.coverage(next(c for c in res.criteria if c.id == "AC-6")) == "manual"
    )


def test_duplicate_cases_are_dropped(api, ops):
    case = SIGNUP_SCRIPT["designer"][0]
    res = run_team(STORY, ops, Scripted(designer=[case, {**case, "name": "same again"}]), api)
    assert len(res.kept) == 1
    assert ("same_again", "duplicate of another case") in res.invalid


# --- coverage comes from what was kept, not from what the team says ---------------------


def test_a_criterion_whose_only_test_failed_is_a_gap(api, ops):
    design = [d for d in SIGNUP_SCRIPT["designer"] if d.get("criterion") != "AC-4"]
    design.append(
        {"criterion": "AC-4", "operation_id": "signup", "name": "wrong", "body": {"name": "x"}, "expect_status": 201}
    )
    res = run_team(STORY, ops, Scripted(designer=design, reviewer=[]), api)
    assert [c.id for c in res.gaps] == ["AC-4"]


def test_the_reviewer_cant_change_coverage(api, ops):
    says_all_good = Scripted(reviewer=[{"about": "AC-5", "note": "fully covered"}])
    res = run_team(STORY, ops, says_all_good, api)
    baseline = run_team(STORY, ops, FakeTeam(), api)
    assert {c.id: res.coverage(c) for c in res.criteria} == {c.id: baseline.coverage(c) for c in baseline.criteria}


def test_each_role_is_asked_once_in_order(api, ops):
    brain = Scripted()
    run_team(STORY, ops, brain, api)
    assert brain.asked == ["analyst", "designer", "repair", "reviewer"]  # repair: some cases were rejected


def test_no_testable_criteria_stops_before_the_designer(api, ops):
    brain = Scripted(analyst=[{"id": "AC-1", "quote": "Signing up should feel quick", "testable": False}])
    res = run_team(STORY, ops, brain, api)
    assert brain.asked == ["analyst"]
    assert res.questions and not res.kept


@pytest.mark.parametrize("role", ["analyst", "designer", "reviewer"])
def test_a_role_that_returns_no_json_is_reported(api, ops, role):
    res = run_team(STORY, ops, Scripted(**{role: "Sure! Here are some ideas..."}), api)
    assert any(e.startswith(f"{role}:") for e in res.errors)


def test_model_output_never_runs_as_code(api, ops, tmp_path):
    evil = {"criterion": "AC-1", "operation_id": "signup", "name": "x'); import os; os.system('echo pwned') #",
            "body": {"name": "__import__('os').system('echo pwned')", "email": "{{unique_email}}",
                     "password": "correcthorse", "confirm": "correcthorse", "age": 30},
            "expect_status": 201}  # fmt: skip
    res = run_team(STORY, ops, Scripted(designer=[evil], reviewer=[]), api)
    from testgen_agent.render import write_tests

    (path,) = [p for p in write_tests(res.kept, tmp_path) if p.name != "conftest.py"]
    source = path.read_text()
    compile(source, str(path), "exec")
    assert "def test_x_import_os_os_system_echo_pwned(client):" in source
    assert "\"__import__('os').system('echo pwned')\"" in source


# --- the command ------------------------------------------------------------------------


def test_the_command_writes_a_traceability_report_and_scores_mutants(api, tmp_path):
    loose, loose_url = serve("loose-email")
    short, short_url = serve("off-by-one")
    try:
        md = tmp_path / "report.md"
        code = main(
            [
                "--story", str(ROOT / "examples" / "stories" / "signup.md"), "--spec", str(SPEC),
                "--base-url", api, "--provider", "fake", "--out", str(tmp_path / "out"), "--md", str(md),
                "--mutant", f"SIGNUP-1={loose_url}", "--mutant", f"SIGNUP-2={short_url}",
            ]
        )  # fmt: skip
    finally:
        loose.shutdown()
        short.shutdown()
    text = md.read_text()
    assert code == 0
    assert "**6 of 6 testable criteria covered**" in text  # AC-6 by a two-request flow
    assert "| AC-7 | Signing up should feel quick | - | **question** |" in text
    assert "Mutation score: 2 of 2 caught" in text
    assert "AC-8: invented" in text
    assert (tmp_path / "out" / "test_signup.py").exists()
    assert "def test_flow_second_signup_with_the_same_email_refused" in (tmp_path / "out" / "test_flows.py").read_text()


def test_require_coverage_fails_on_a_gap(api, tmp_path, monkeypatch):
    design = [d for d in SIGNUP_SCRIPT["designer"] if d.get("criterion") != "AC-6"]
    monkeypatch.setitem(SIGNUP_SCRIPT, "designer", design)
    args = ["--story", str(ROOT / "examples" / "stories" / "signup.md"), "--spec", str(SPEC), "--base-url", api,
            "--provider", "fake", "--out", str(tmp_path / "out"), "--md", str(tmp_path / "r.md")]  # fmt: skip
    assert main(args) == 0
    assert main([*args, "--require-coverage"]) == 1


@pytest.mark.parametrize(
    "args",
    [
        ["--story", "nope.md", "--spec", str(SPEC), "--base-url", "http://x"],
        ["--story", str(SPEC), "--spec", str(SPEC), "--base-url", "http://x", "--mutant", "no-equals"],
    ],
)
def test_bad_input_is_a_usage_error(args):
    assert main(args) == 2
