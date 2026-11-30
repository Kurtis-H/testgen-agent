"""Issues and pull requests as input, browser cases, and the approval step."""

import json
import os
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import httpx
import pytest

from testgen_agent import github
from testgen_agent.cases import InvalidCase
from testgen_agent.github import GitHubError, links_issue, load_issue, load_pr
from testgen_agent.plan import PlanError, approve, check_approval, digest, load_plan
from testgen_agent.spec import load_spec, operations
from testgen_agent.story import SIGNUP_UI_SCRIPT, FakeTeam, plan_team
from testgen_agent.story_cli import main, plan_markdown
from testgen_agent.ui import page_outline, render_ui, validate_ui, write_ui_tests

ROOT = Path(__file__).parent.parent
SPEC = ROOT / "examples" / "bug-hunt-lab.openapi.json"
ISSUE = ROOT / "examples" / "github" / "signup-issue.json"
PR = ROOT / "examples" / "github" / "signup-pr.json"
OPS = operations(load_spec(str(SPEC)))

# --- browser steps are data, checked before anything runs -------------------------------


def ui(*steps):
    return {"name": "case", "ui": list(steps)}


GOTO = {"goto": "/signup.html"}
CHECK = {"expect_empty": {"testid": "result"}}


@pytest.mark.parametrize(
    "steps, reason",
    [
        ([{"goto": "https://evil.example/"}, CHECK], "path on the app under test"),
        ([{"goto": "//evil.example/x"}, CHECK], "path on the app under test"),
        ([{"goto": "/a\\b"}, CHECK], "path on the app under test"),
        ([{"goto": "javascript:alert(1)"}, CHECK], "path on the app under test"),
        ([GOTO, {"evaluate": "document.cookie"}], "unknown step"),
        ([GOTO, {"click": {"selector": "#submit"}}], "button's name"),
        ([GOTO, {"expect_text": {"testid": "a b", "contains": "x"}}], "test id"),
        ([GOTO, {"fill": {"label": "Email"}}], "label and a text value"),
        ([CHECK, GOTO], "start with goto"),
        ([GOTO, {"click": {"button": "Go"}}], "must check something"),
        ([GOTO], "2 to 20 steps"),
        ([GOTO, {"goto": "/x", "click": {"button": "Go"}}], "exactly one verb"),
    ],
)
def test_bad_browser_steps_are_refused(steps, reason):
    with pytest.raises(InvalidCase, match=reason):
        validate_ui(ui(*steps))


def test_a_good_case_renders_as_data_not_code():
    case = validate_ui(ui(GOTO, {"fill": {"label": "Name", "value": "x'); import os; ('"}}, CHECK))
    src = render_ui(case)
    compile(src, "<test>", "exec")  # valid Python
    assert "import os" not in src.replace(repr("x'); import os; ('"), "")  # only inside a string literal


def test_the_scripted_designer_makes_two_mistakes_the_rules_catch():
    refused = []
    for item in SIGNUP_UI_SCRIPT:
        try:
            validate_ui(item)
        except InvalidCase:
            refused.append(item["name"])
    assert refused == ["signup on the live site", "read the session cookie"]


def test_ui_tests_join_the_api_conftest(tmp_path):
    (tmp_path / "conftest.py").write_text('"""api"""\n\nimport os\nimport uuid\n\nimport pytest\n', encoding="utf-8")
    write_ui_tests([validate_ui(ui(GOTO, CHECK))], tmp_path)
    conftest = (tmp_path / "conftest.py").read_text(encoding="utf-8")
    assert conftest.startswith('"""api"""') and "def ui_url(" in conftest
    compile(conftest, "conftest.py", "exec")
    compile((tmp_path / "test_ui.py").read_text(encoding="utf-8"), "test_ui.py", "exec")


# --- GitHub issues and pull requests --------------------------------------------------


def test_issue_and_pr_from_saved_files():
    issue, pr = load_issue(str(ISSUE)), load_pr(str(PR))
    assert issue.story.startswith("# Sign up for an account") and "13 or older" in issue.story
    assert [f["filename"] for f in pr.files] == ["public/lib/validation.js", "public/signup.html"]
    assert links_issue(pr, issue)


@pytest.mark.parametrize(
    "text, linked", [("Closes #12", True), ("Fixes example/shop#12", True), ("See #120", False), ("no link", False)]
)
def test_pr_must_mention_its_issue(text, linked):
    issue, pr = load_issue(str(ISSUE)), load_pr(str(PR))
    pr.title, pr.body = "x", text
    assert links_issue(pr, issue) is linked


@pytest.mark.parametrize("ref", ["Kurtis-H/repo", "a/b#x", "https://github.com/a/b/issues/1", "../../etc#1"])
def test_bad_refs_are_refused_before_any_request(ref):
    with pytest.raises(GitHubError, match="OWNER/REPO#NUMBER"):
        load_issue(ref)


def _fake_github(monkeypatch, routes: dict[str, object], seen: list[str]):
    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(f"{request.url.host} {request.url.path} {request.headers.get('authorization', '')}")
        body = routes.get(request.url.path)
        return httpx.Response(404 if body is None else 200, json=body)

    real = httpx.Client
    monkeypatch.setattr(github, "_client", lambda: real(base_url=github.API, transport=httpx.MockTransport(handler)))


def test_live_issue_and_pr_are_read_from_the_rest_api(monkeypatch):
    seen: list[str] = []
    _fake_github(
        monkeypatch,
        {
            "/repos/o/r/issues/12": {"title": "Sign up", "body": "Must be 13 or older.", "html_url": "u"},
            "/repos/o/r/pulls/13": {"title": "Signup", "body": "Closes #12", "html_url": "p"},
            "/repos/o/r/pulls/13/files": [{"filename": "a.js", "additions": 1, "deletions": 0, "patch": "+x"}],
        },
        seen,
    )
    issue, pr = load_issue("o/r#12"), load_pr("o/r#13")
    assert issue.story == "# Sign up\n\nMust be 13 or older." and pr.files[0]["filename"] == "a.js"
    assert all(s.startswith("api.github.com ") for s in seen)
    assert links_issue(pr, issue)


def test_a_pull_request_is_not_a_story(monkeypatch):
    _fake_github(monkeypatch, {"/repos/o/r/issues/13": {"title": "x", "pull_request": {}}}, [])
    with pytest.raises(GitHubError, match="--pr"):
        load_issue("o/r#13")


def test_missing_issue_says_why(monkeypatch):
    _fake_github(monkeypatch, {}, [])
    with pytest.raises(GitHubError, match="GITHUB_TOKEN"):
        load_issue("o/r#1")


# --- the plan, and approving it -------------------------------------------------------


def _plan(tmp_path, **kw) -> Path:
    issue, pr = load_issue(str(ISSUE)), load_pr(str(PR))
    res = plan_team(issue.story, OPS, FakeTeam(), pr=pr, issue=issue, **kw)
    from testgen_agent.plan import plan_doc

    path = tmp_path / "plan.json"
    path.write_text(json.dumps(plan_doc(res, {"issue": {"ref": issue.ref}}, "fake-team")), encoding="utf-8")
    return path


def test_planning_runs_nothing_and_uses_the_pull_request(tmp_path):
    doc = json.loads(_plan(tmp_path).read_text(encoding="utf-8"))
    assert len(doc["api_cases"]) == 9 and doc["ui_cases"] == []  # no pages given: no browser cases
    assert ["AC-4", "AC-6"] == [a for a, _ in doc["reviewer_notes"][:2]]  # the reviewer read the PR's diff
    assert "### Reviewer notes" in plan_markdown(doc)


def test_a_browser_case_without_pages_is_refused():
    class Team(FakeTeam):
        def ask(self, role, system, user):
            if role == "designer":
                return json.dumps([{**ui(GOTO, CHECK), "criterion": "AC-1", "name": "ui guess"}])
            return super().ask(role, system, user)

    res = plan_team(load_issue(str(ISSUE)).story, OPS, Team())
    assert res.invalid == [("ui guess", "a browser case, but this run has no pages to test (--ui-page)")]


def test_pages_let_the_designer_add_browser_cases(tmp_path):
    doc = json.loads(_plan(tmp_path, pages=["Page /signup.html\n- buttons: Create account"]).read_text())
    assert [c["name"] for c in doc["ui_cases"]] == [
        "signup_page_welcomes_a_new_shopper",
        "signup_page_explains_a_bad_email",
        "fixing_a_short_password_clears_its_error",
        "signup_page_refuses_a_12_year_old",
    ]


def test_an_unapproved_plan_does_not_run(tmp_path):
    with pytest.raises(PlanError, match="hasn't been approved"):
        load_plan(_plan(tmp_path), OPS)


def test_approval_records_who_and_pins_the_content(tmp_path):
    path = _plan(tmp_path)
    a = approve(path, "Kurtis", "looks right")
    doc = json.loads(path.read_text(encoding="utf-8"))
    assert a["by"] == "Kurtis" and a["sha256"] == digest(doc) and check_approval(doc)
    res, _ = load_plan(path, OPS)
    assert len(res.proposed) == 9


def test_editing_after_approval_needs_a_new_approval(tmp_path):
    path = _plan(tmp_path)
    approve(path, "Kurtis")
    doc = json.loads(path.read_text(encoding="utf-8"))
    doc["api_cases"][0]["expect_status"] = 400
    path.write_text(json.dumps(doc), encoding="utf-8")
    with pytest.raises(PlanError, match="changed after Kurtis approved it"):
        load_plan(path, OPS)


def test_an_approved_hand_edit_still_has_to_pass_the_rules(tmp_path):
    """Approval vouches for intent, not validity: a case the designer couldn't propose is still refused."""
    path = _plan(tmp_path, pages=["Page /signup.html"])
    doc = json.loads(path.read_text(encoding="utf-8"))
    doc["ui_cases"][0]["ui"][0] = {"goto": "https://evil.example/"}
    path.write_text(json.dumps(doc), encoding="utf-8")
    approve(path, "Kurtis")
    with pytest.raises(PlanError, match="path on the app under test"):
        load_plan(path, OPS)


def test_dropping_a_case_is_a_normal_edit(tmp_path):
    path = _plan(tmp_path)
    doc = json.loads(path.read_text(encoding="utf-8"))
    doc["api_cases"] = [c for c in doc["api_cases"] if c["name"] != "blank_name_accepted"]
    path.write_text(json.dumps(doc), encoding="utf-8")
    approve(path, "Kurtis", "dropped blank_name_accepted: the story requires a name")
    res, _ = load_plan(path, OPS)
    assert "blank_name_accepted" not in [c.name for _, c in res.proposed]


def test_approve_needs_a_name_and_a_story2tests_file(tmp_path):
    other = tmp_path / "x.json"
    other.write_text("{}", encoding="utf-8")
    assert main(["approve", str(other), "--by", "Kurtis"]) == 2
    with pytest.raises(PlanError, match="--by"):
        approve(_plan(tmp_path), "  ")


def test_plan_out_through_the_cli(tmp_path, capsys):
    out = tmp_path / "plan.json"
    code = main(
        ["--issue", str(ISSUE), "--pr", str(PR), "--spec", str(SPEC), "--base-url", "http://127.0.0.1:9"]
        + ["--provider", "fake", "--plan-out", str(out)]
    )
    assert code == 0 and out.exists() and out.with_suffix(".md").exists()
    assert main(["--plan", str(out), "--spec", str(SPEC), "--base-url", "http://127.0.0.1:9"]) == 1
    assert "hasn't been approved" in capsys.readouterr().err


# --- a real browser on a tiny page ----------------------------------------------------

PAGE = b"""<!doctype html><title>t</title>
<label for=n>Name</label><input id=n>
<button onclick="document.getElementById('out').textContent='Hi, '+document.getElementById('n').value">Greet</button>
<p data-testid=out id=out></p><p data-testid=empty></p>"""


class Page(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.send_header("Content-Type", "text/html")
        self.end_headers()
        self.wfile.write(PAGE)

    def log_message(self, *a):
        pass


@pytest.fixture(scope="module")
def site():
    server = HTTPServer(("127.0.0.1", 0), Page)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}"
    server.shutdown()


def test_page_outline_lists_what_a_user_can_refer_to(site):
    outline = page_outline(site, "/")
    assert "fields (by label): Name" in outline and "buttons: Greet" in outline and "out, empty" in outline


@pytest.fixture(scope="module")
def browser():
    pytest.importorskip("playwright")
    from testgen_agent.ui import Browser

    try:
        with Browser() as b:
            yield b
    except Exception as exc:  # noqa: BLE001 - no browser installed here
        if os.getenv("CI"):
            raise
        pytest.skip(f"no browser: {exc}")


def test_a_browser_case_passes_with_a_screenshot_per_step(site, browser, tmp_path):
    case = validate_ui(
        ui(
            {"goto": "/"},
            {"fill": {"label": "Name", "value": "Ada"}},
            {"click": {"button": "Greet"}},
            {"expect_text": {"testid": "out", "contains": "Hi, Ada"}},
            {"expect_empty": {"testid": "empty"}},
        )
    )
    out = browser.run(site, case, tmp_path)
    assert out.passed, out.problems
    assert [p.name for p in out.screenshots] == [
        "01-goto.png",
        "02-fill.png",
        "03-click.png",
        "04-expect_text.png",
        "05-expect_empty.png",
    ]
    assert all(p.read_bytes()[:4] == b"\x89PNG" for p in out.screenshots)


def test_a_failing_step_stops_the_case_and_says_which(site, browser, tmp_path):
    case = validate_ui(ui({"goto": "/"}, {"expect_text": {"testid": "out", "contains": "Hi"}}, CHECK))
    out = browser.run(site, case, tmp_path)
    assert not out.passed and out.problems[0].startswith("step 2 (out shows 'Hi')")
    assert len(out.screenshots) == 2  # the failure is on screen too
