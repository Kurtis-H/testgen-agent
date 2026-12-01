"""Multi-step tests: sign in, then use the token; create something, then read it back.

A flow is a list of requests run in order (one step is fine too: a flow is also how
a request with path parameters, such as /orders/{id}, is written). A step can save values from its response
and later steps can use them, which is how a test signs in and then calls an API as
that user, or proves one user can't read another's data:

    {"name": "alice cannot read bob's order", "flow": [
      {"operation_id": "login", "body": {"username": "alice", "password": "alice123"},
       "expect_status": 200, "save": {"token": "token"}},
      {"operation_id": "get_order", "path_params": {"order_id": 2}, "auth": "{{saved.token}}",
       "expect_status": 404}
    ]}

Like single cases, a flow is data: every step is validated against the spec with the
same rules, `{{saved.x}}` must name a value an earlier step saved, and "auth" can
only ever become an `Authorization: Bearer ...` header. `{{unique_email}}` is the
same address in every step of one run, so "sign up twice with one email" works.
"""

from __future__ import annotations

import re
import uuid
from dataclasses import dataclass, field
from urllib.parse import quote

import httpx

from testgen_agent.cases import InvalidCase, TestCase, _identifier, resolve_operation, validate
from testgen_agent.executor import _MISSING, Outcome, get_path
from testgen_agent.spec import Operation

MAX_STEPS = 8
SAVED = re.compile(r"\{\{saved\.([A-Za-z_][A-Za-z0-9_]{0,30})\}\}")
NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,30}$")
PATH_PARAM = re.compile(r"\{([^}/]+)\}")
STEP_KEYS = {"operation_id", "path_params", "auth", "save"}


@dataclass
class Step:
    case: TestCase  # path is the template, e.g. /api/orders/{order_id}
    path_params: dict = field(default_factory=dict)
    auth: str | None = None
    save: dict[str, str] = field(default_factory=dict)  # name -> dot path in the response


@dataclass
class Flow:
    __test__ = False

    name: str
    steps: list[Step]
    why: str = ""

    def key(self) -> str:
        return repr([(s.case.key(), sorted(s.path_params.items()), s.auth, sorted(s.save.items())) for s in self.steps])


def _strings(value) -> list[str]:
    if isinstance(value, str):
        return [value]
    if isinstance(value, dict):
        return [s for v in value.values() for s in _strings(v)]
    if isinstance(value, list):
        return [s for v in value for s in _strings(v)]
    return []


def validate_flow(raw: dict, ops: dict[str, Operation]) -> Flow:
    """A designer's flow, checked step by step. Raises InvalidCase with the reason."""
    steps_raw = raw.get("flow")
    if not isinstance(steps_raw, list) or not 1 <= len(steps_raw) <= MAX_STEPS:
        raise InvalidCase(f"flow must be a list of 1 to {MAX_STEPS} steps")
    saved: set[str] = set()
    steps = []
    for i, item in enumerate(steps_raw, 1):
        if not isinstance(item, dict):
            raise InvalidCase(f"step {i} is not an object")
        op = resolve_operation(item, ops)
        if op is None:
            raise InvalidCase(f"step {i}: unknown operation {item.get('operation_id')!r}")
        params = item.get("path_params") or {}
        wanted = set(PATH_PARAM.findall(op.path))
        if not isinstance(params, dict) or set(params) != wanted:
            raise InvalidCase(f"step {i}: {op.operation_id} needs path_params {sorted(wanted) or 'none'}")
        if not all(isinstance(v, str | int) and not isinstance(v, bool) for v in params.values()):
            raise InvalidCase(f"step {i}: path_params must be text or whole numbers")
        auth = item.get("auth")
        if auth is not None and (not isinstance(auth, str) or not 1 <= len(auth) <= 500):
            raise InvalidCase(f"step {i}: auth must be the token text, such as {{{{saved.token}}}}")
        save = item.get("save") or {}
        if not isinstance(save, dict) or not all(NAME.match(k) and isinstance(v, str) for k, v in save.items()):
            raise InvalidCase(f"step {i}: save must map names to dot paths in the response")
        used = [params, auth, item.get("body"), item.get("query"), item.get("expect_json")]
        refs = {m for s in _strings(used) for m in SAVED.findall(s)}
        if refs - saved:
            raise InvalidCase(f"step {i} uses {sorted(refs - saved)} before a step saves it")
        case_raw = {k: v for k, v in item.items() if k not in STEP_KEYS}
        case_raw.setdefault("name", f"step {i}")
        try:
            case = validate(case_raw, op)
        except InvalidCase as exc:
            raise InvalidCase(f"step {i}: {exc}") from exc
        steps.append(Step(case, dict(params), auth, dict(save)))
        saved |= set(save)
    return Flow(name=_identifier(str(raw.get("name") or "flow")), steps=steps, why=str(raw.get("why", ""))[:200])


class _Run:
    """One run of a flow: its saved values, and one unique email and name for every step."""

    def __init__(self) -> None:
        self.saved: dict[str, object] = {}
        self.email = f"tg-{uuid.uuid4().hex[:10]}@example.com"
        self.name = f"user-{uuid.uuid4().hex[:6]}"

    def fill(self, value):
        if isinstance(value, str):
            whole = SAVED.fullmatch(value)
            if whole:  # keep the saved value's type: an id stays a number
                return self.saved[whole.group(1)]
            value = SAVED.sub(lambda m: str(self.saved[m.group(1)]), value)
            return value.replace("{{unique_email}}", self.email).replace("{{unique_name}}", self.name)
        if isinstance(value, dict):
            return {k: self.fill(v) for k, v in value.items()}
        if isinstance(value, list):
            return [self.fill(v) for v in value]
        return value

    def path(self, template: str, params: dict) -> str:
        return PATH_PARAM.sub(lambda m: quote(str(self.fill(params[m.group(1)])), safe=""), template)


def execute_flow(flow: Flow, client: httpx.Client) -> Outcome:
    run = _Run()
    for i, step in enumerate(flow.steps, 1):
        c = step.case
        where = f"step {i} ({c.operation_id})"
        headers = {"Authorization": f"Bearer {run.fill(step.auth)}"} if step.auth else None
        try:
            resp = client.request(
                c.method,
                run.path(c.path, step.path_params),
                params=run.fill(c.query) or None,
                json=run.fill(c.body),
                headers=headers,
            )
        except httpx.HTTPError as exc:
            return Outcome(False, 0, [f"{where}: request failed: {exc}"])
        if resp.status_code != c.expect_status:  # nothing after this step can be trusted
            return Outcome(False, resp.status_code, [f"{where}: status {resp.status_code}, expected {c.expect_status}"])
        problems = []
        body = None
        if c.expect_json or step.save:
            try:
                body = resp.json()
            except ValueError:
                problems.append(f"{where}: response is not JSON")
        if body is not None:
            for path, expected in c.expect_json.items():
                actual = get_path(body, path)
                try:
                    wanted = run.fill(expected)
                except KeyError as exc:  # validate_flow refuses this; a hand-edited plan might not
                    problems.append(f"{where}: {path}: expects {{{{saved.{exc.args[0]}}}}}, which nothing saved")
                    continue
                if actual is _MISSING or actual != wanted:
                    shown = "missing" if actual is _MISSING else repr(actual)
                    problems.append(f"{where}: {path}: got {shown}, expected {expected!r}")
            for name, path in step.save.items():
                value = get_path(body, path)
                if value is _MISSING:
                    problems.append(f"{where}: nothing at {path} to save as {name}")
                else:
                    run.saved[name] = value
        if problems:
            return Outcome(False, resp.status_code, problems)
    return Outcome(True, 200, [])


FLOW_CONFTEST = """

# Multi-step tests. One Run per test: saved values and one unique email for every step.
class Run:
    SAVED = __import__("re").compile(r"\\{\\{saved\\.([A-Za-z_][A-Za-z0-9_]*)\\}\\}")

    def __init__(self):
        self.saved = {}
        self.email = f"tg-{uuid.uuid4().hex[:10]}@example.com"
        self.name = f"user-{uuid.uuid4().hex[:6]}"

    def fill(self, value):
        if isinstance(value, str):
            whole = self.SAVED.fullmatch(value)
            if whole:
                return self.saved[whole.group(1)]
            value = self.SAVED.sub(lambda m: str(self.saved[m.group(1)]), value)
            return value.replace("{{unique_email}}", self.email).replace("{{unique_name}}", self.name)
        if isinstance(value, dict):
            return {k: self.fill(v) for k, v in value.items()}
        if isinstance(value, list):
            return [self.fill(v) for v in value]
        return value

    def path(self, template, params):
        from urllib.parse import quote

        return __import__("re").sub(
            r"\\{([^}/]+)\\}", lambda m: quote(str(self.fill(params[m.group(1)])), safe=""), template
        )

    def bearer(self, auth):
        return {"Authorization": f"Bearer {self.fill(auth)}"}
"""


def render_flow(flow: Flow) -> str:
    """A kept flow as a plain pytest function. Values go in with repr(): data, never code."""
    lines = [f"def test_flow_{flow.name}(client):"]
    if flow.why:
        lines.append(f"    # {flow.why.replace(chr(10), ' ')}")
    lines.append("    run = Run()")
    for i, step in enumerate(flow.steps, 1):
        c = step.case
        lines.append(f"    # step {i}: {c.operation_id}")
        path = f"run.path({c.path!r}, {step.path_params!r})" if step.path_params else repr(c.path)
        args = [repr(c.method), path]
        if c.query:
            args.append(f"params=run.fill({c.query!r})")
        if c.body is not None:
            args.append(f"json=run.fill({c.body!r})")
        if step.auth:
            args.append(f"headers=run.bearer({step.auth!r})")
        lines.append(f"    r = client.request({', '.join(args)})")
        lines.append(f"    assert r.status_code == {c.expect_status!r}, r.text")
        for path_, value in c.expect_json.items():
            lines.append(f"    assert get_path(r.json(), {path_!r}) == run.fill({value!r})")
        for name, path_ in step.save.items():
            lines.append(f"    run.saved[{name!r}] = get_path(r.json(), {path_!r})")
    return "\n".join(lines)


def write_flow_tests(flows: list[Flow], out_dir) -> None:
    """Add the Run helper to conftest.py and write test_flows.py."""
    if not flows:
        return
    from pathlib import Path

    out = Path(out_dir)
    conftest = out / "conftest.py"
    text = conftest.read_text(encoding="utf-8")
    if "class Run:" not in text:
        conftest.write_text(text + FLOW_CONFTEST, encoding="utf-8")
    seen: dict[str, int] = {}
    bodies = []
    for f in flows:
        seen[f.name] = seen.get(f.name, 0) + 1
        if seen[f.name] > 1:
            f.name = f"{f.name}_{seen[f.name]}"
        bodies.append(render_flow(f))
    header = (
        '"""Multi-step tests generated by story2tests.\n\n'
        "Each flow ran against the live API and passed 3 times in a row before being written.\n"
        'Steps share one Run: values saved from a response, and one unique email."""\n\n'
        "from conftest import Run, get_path  # noqa: F401\n\n\n"
    )
    (out / "test_flows.py").write_text(header + "\n\n\n".join(bodies) + "\n", encoding="utf-8")
