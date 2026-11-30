"""Browser tests from the story team, as data: a fixed set of steps, run by Playwright.

The designer proposes a UI case as JSON steps, never as code:

    {"goto": "/signup.html"}
    {"fill": {"label": "Email", "value": "{{unique_email}}"}}
    {"click": {"button": "Create account"}}
    {"expect_text": {"testid": "result", "contains": "Welcome"}}
    {"expect_empty": {"testid": "password-error"}}

Code checks every step before anything runs: only these five verbs, elements found
the way a user finds them (a label, a button's name) or by test id, and `goto` only
to a path on the app under test, so a case can't send the browser somewhere else.
Each case then runs 3 times in a real browser with a screenshot after every step,
and is kept only if it passes all 3, like the API cases.
"""

from __future__ import annotations

import json
import os
import re
import uuid
from dataclasses import dataclass, field
from html.parser import HTMLParser
from pathlib import Path

import httpx

from testgen_agent.cases import InvalidCase, _identifier

MAX_STEPS = 20
MAX_VALUE = 200
VERBS = ("goto", "fill", "click", "expect_text", "expect_empty")
TESTID = re.compile(r"^[A-Za-z0-9_-]{1,60}$")
STEP_TIMEOUT_MS = 5000


@dataclass
class UICase:
    __test__ = False

    name: str
    steps: list[dict]
    why: str = ""

    def key(self) -> str:
        return json.dumps(self.steps, sort_keys=True)


@dataclass
class UIOutcome:
    passed: bool
    problems: list[str] = field(default_factory=list)
    screenshots: list[Path] = field(default_factory=list)


def _text(value: object, what: str) -> str:
    if not isinstance(value, str) or not value.strip() or len(value) > MAX_VALUE:
        raise InvalidCase(f"{what} must be text of 1 to {MAX_VALUE} characters")
    return value


def _check_step(step: object) -> dict:
    if not isinstance(step, dict) or len(step) != 1:
        raise InvalidCase("each step must be an object with exactly one verb")
    verb, arg = next(iter(step.items()))
    if verb not in VERBS:
        raise InvalidCase(f"unknown step {verb!r}; allowed: {', '.join(VERBS)}")
    if verb == "goto":
        path = _text(arg, "goto")
        # A path on the app under test only: no scheme, no host, no "//evil.example".
        if not path.startswith("/") or path.startswith("//") or "\\" in path or ":" in path.split("?")[0]:
            raise InvalidCase(f"goto must be a path on the app under test, got {path!r}")
        return {"goto": path}
    if not isinstance(arg, dict):
        raise InvalidCase(f"{verb} needs an object")
    if verb == "fill":
        if set(arg) != {"label", "value"} or not isinstance(arg.get("value"), str) or len(arg["value"]) > MAX_VALUE:
            raise InvalidCase("fill needs a label and a text value")
        return {"fill": {"label": _text(arg["label"], "label"), "value": arg["value"]}}
    if verb == "click":
        if set(arg) != {"button"}:
            raise InvalidCase("click needs the button's name")
        return {"click": {"button": _text(arg["button"], "button name")}}
    testid = arg.get("testid")
    if not isinstance(testid, str) or not TESTID.match(testid):
        raise InvalidCase(f"{verb} needs a test id of letters, digits, - or _")
    if verb == "expect_text":
        if set(arg) != {"testid", "contains"}:
            raise InvalidCase("expect_text needs a testid and the text it contains")
        return {"expect_text": {"testid": testid, "contains": _text(arg["contains"], "contains")}}
    if set(arg) != {"testid"}:
        raise InvalidCase("expect_empty needs only a testid")
    return {"expect_empty": {"testid": testid}}


def validate_ui(raw: dict) -> UICase:
    """A designer's UI case, checked step by step. Raises InvalidCase with the reason."""
    steps = raw.get("ui")
    if not isinstance(steps, list) or not 2 <= len(steps) <= MAX_STEPS:
        raise InvalidCase(f"ui must be a list of 2 to {MAX_STEPS} steps")
    checked = [_check_step(s) for s in steps]
    if "goto" not in checked[0]:
        raise InvalidCase("a UI case must start with goto")
    if not any(v in s for s in checked for v in ("expect_text", "expect_empty")):
        raise InvalidCase("a UI case must check something (expect_text or expect_empty)")
    return UICase(name=_identifier(str(raw.get("name") or "ui_case")), steps=checked, why=str(raw.get("why", ""))[:200])


def _fill(value: str) -> str:
    value = value.replace("{{unique_email}}", f"tg-{uuid.uuid4().hex[:10]}@example.com")
    return value.replace("{{unique_name}}", f"user-{uuid.uuid4().hex[:6]}")


def describe(step: dict) -> str:
    """One step as a short sentence, for reports and screenshot names."""
    verb, arg = next(iter(step.items()))
    if verb == "goto":
        return f"open {arg}"
    if verb == "fill":
        return f"fill {arg['label']} with {arg['value']!r}"
    if verb == "click":
        return f"click {arg['button']}"
    if verb == "expect_text":
        return f"{arg['testid']} shows {arg['contains']!r}"
    return f"{arg['testid']} is empty"


def run_steps(page, base_url: str, case: UICase, shots: Path | None) -> UIOutcome:
    """Run one case in an open Playwright page. A screenshot after every step, pass or fail."""
    from playwright.sync_api import Error, expect

    out = UIOutcome(passed=True)
    if shots is not None:
        shots.mkdir(parents=True, exist_ok=True)
    for i, step in enumerate(case.steps, 1):
        verb, arg = next(iter(step.items()))
        try:
            if verb == "goto":
                page.goto(base_url.rstrip("/") + arg)
            elif verb == "fill":
                page.get_by_label(arg["label"], exact=True).fill(_fill(arg["value"]))
            elif verb == "click":
                page.get_by_role("button", name=arg["button"], exact=True).click()
            elif verb == "expect_text":
                expect(page.get_by_test_id(arg["testid"])).to_contain_text(arg["contains"])
            else:
                expect(page.get_by_test_id(arg["testid"])).to_be_empty()
        except (Error, AssertionError) as exc:
            out.passed = False
            out.problems.append(f"step {i} ({describe(step)}): {str(exc).splitlines()[0][:200]}")
        if shots is not None:
            path = shots / f"{i:02d}-{verb}.png"
            page.screenshot(path=str(path))
            out.screenshots.append(path)
        if not out.passed:
            break
    return out


class Browser:
    """One headless Chromium for a whole run; each case gets a fresh, empty context."""

    def __enter__(self) -> Browser:
        from playwright.sync_api import sync_playwright

        self._pw = sync_playwright().start()
        # PW_CHANNEL=chrome uses an installed Chrome instead of Playwright's own Chromium.
        self._browser = self._pw.chromium.launch(channel=os.getenv("PW_CHANNEL") or None)
        return self

    def run(self, base_url: str, case: UICase, shots: Path | None) -> UIOutcome:
        context = self._browser.new_context(viewport={"width": 1000, "height": 760})
        context.set_default_timeout(STEP_TIMEOUT_MS)
        try:
            return run_steps(context.new_page(), base_url, case, shots)
        finally:
            context.close()

    def __exit__(self, *exc: object) -> None:
        self._browser.close()
        self._pw.stop()


UI_CONFTEST = """

# Browser tests. UI_URL defaults to API_URL: bug-hunt-lab serves both from one port.
@pytest.fixture(scope="session")
def browser():
    from playwright.sync_api import sync_playwright

    with sync_playwright() as pw:
        b = pw.chromium.launch(channel=os.environ.get("PW_CHANNEL") or None)
        yield b
        b.close()


@pytest.fixture
def page(browser, request):
    context = browser.new_context(viewport={"width": 1000, "height": 760})
    context.set_default_timeout(5000)
    p = context.new_page()
    p.shots = os.path.join(os.path.dirname(__file__), "screenshots", request.node.name)
    os.makedirs(p.shots, exist_ok=True)
    p.step = 0
    yield p
    context.close()


def ui_url(path):
    return os.environ.get("UI_URL", os.environ.get("API_URL", "http://127.0.0.1:3000")).rstrip("/") + path


def shot(page, verb):
    page.step += 1
    page.screenshot(path=os.path.join(page.shots, f"{page.step:02d}-{verb}.png"))
"""


def render_ui(case: UICase) -> str:
    """A kept UI case as a plain Playwright test. Values go in with repr(): data, never code."""
    lines = [f"def test_ui_{case.name}(page):"]
    if case.why:
        lines.append(f"    # {case.why.replace(chr(10), ' ')}")
    for step in case.steps:
        verb, arg = next(iter(step.items()))
        if verb == "goto":
            lines.append(f"    page.goto(ui_url({arg!r}))")
        elif verb == "fill":
            lines.append(f"    page.get_by_label({arg['label']!r}, exact=True).fill(fill({arg['value']!r}))")
        elif verb == "click":
            lines.append(f"    page.get_by_role('button', name={arg['button']!r}, exact=True).click()")
        elif verb == "expect_text":
            lines.append(f"    expect(page.get_by_test_id({arg['testid']!r})).to_contain_text({arg['contains']!r})")
        else:
            lines.append(f"    expect(page.get_by_test_id({arg['testid']!r})).to_be_empty()")
        lines.append(f"    shot(page, {verb!r})")
    return "\n".join(lines)


def write_ui_tests(cases: list[UICase], out_dir: str | Path) -> Path | None:
    """Add the browser fixtures to conftest.py and write test_ui.py. None when there are no UI cases."""
    if not cases:
        return None
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    conftest = out / "conftest.py"
    existing = (
        conftest.read_text(encoding="utf-8")
        if conftest.exists()
        else '"""Generated tests."""\n\nimport os\nimport uuid\n\nimport pytest\n'
    )
    if "def ui_url(" not in existing:
        conftest.write_text(existing + UI_CONFTEST, encoding="utf-8")
    names: dict[str, int] = {}
    bodies = []
    for c in cases:
        names[c.name] = names.get(c.name, 0) + 1
        if names[c.name] > 1:
            c.name = f"{c.name}_{names[c.name]}"
        bodies.append(render_ui(c))
    header = (
        '"""Browser tests generated by story2tests.\n\n'
        "Each ran in Chromium and passed 3 times in a row before being written. Every step\n"
        'saves a screenshot under screenshots/<test name>/."""\n\n'
        "from conftest import fill, shot, ui_url  # noqa: F401\n"
        "from playwright.sync_api import expect\n\n\n"
    )
    path = out / "test_ui.py"
    path.write_text(header + "\n\n\n".join(bodies) + "\n", encoding="utf-8")
    return path


class _Outline(HTMLParser):
    """Collects what a user (and the designer) can refer to: labels, buttons, test ids."""

    def __init__(self) -> None:
        super().__init__()
        self.labels: list[str] = []
        self.buttons: list[str] = []
        self.testids: list[str] = []
        self._in: str | None = None
        self._text = ""

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        a = dict(attrs)
        if a.get("data-testid"):
            self.testids.append(str(a["data-testid"]))
        if tag in ("label", "button"):
            self._in, self._text = tag, ""

    def handle_data(self, data: str) -> None:
        if self._in:
            self._text += data

    def handle_endtag(self, tag: str) -> None:
        if tag == self._in:
            text = " ".join(self._text.split())
            if text:
                (self.labels if tag == "label" else self.buttons).append(text)
            self._in = None


def page_outline(base_url: str, path: str) -> str:
    """A short description of one page of the app, for the designer's prompt."""
    _check_step({"goto": path})
    html = httpx.get(base_url.rstrip("/") + path, timeout=15).text
    o = _Outline()
    o.feed(html[:200_000])
    return (
        f"Page {path}\n"
        f"- fields (by label): {', '.join(o.labels) or 'none'}\n"
        f"- buttons: {', '.join(o.buttons) or 'none'}\n"
        f"- test ids: {', '.join(o.testids) or 'none'}"
    )
