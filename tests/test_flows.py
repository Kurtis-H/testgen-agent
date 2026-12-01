"""Multi-step flows: sign in, then use the token; and what code refuses before anything runs."""

import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import httpx
import pytest

from testgen_agent.cases import InvalidCase
from testgen_agent.flows import execute_flow, render_flow, validate_flow
from testgen_agent.spec import load_spec, operations
from testgen_agent.story import ORDERS_SCRIPT

ROOT = Path(__file__).parent.parent
OPS = {o.operation_id: o for o in operations(load_spec(str(ROOT / "examples" / "vuln-shop.openapi.json")))}
LOGIN = {"operation_id": "login", "body": {"username": "alice", "password": "alice123"}, "expect_status": 200}
SAVE = {**LOGIN, "save": {"token": "token"}}


def order(order_id, status, **extra):
    return {
        "operation_id": "get_order",
        "path_params": {"order_id": order_id},
        "auth": "{{saved.token}}",
        "expect_status": status,
        **extra,
    }


def flow(*steps):
    return {"name": "f", "flow": list(steps)}


# --- what code refuses ---------------------------------------------------------------


@pytest.mark.parametrize(
    "steps, reason",
    [
        ([], "1 to 8 steps"),
        ([SAVE] * 9, "1 to 8 steps"),
        ([{**LOGIN, "operation_id": "delete_everything"}], "unknown operation"),
        ([SAVE, {**order(1, 200), "path_params": {}}], "needs path_params"),
        ([SAVE, {**order(1, 200), "path_params": {"order_id": 1, "x": 2}}], "needs path_params"),
        ([SAVE, order(True, 200)], "text or whole numbers"),
        ([order(1, 200), SAVE], "before a step saves it"),
        ([LOGIN, order(1, 200)], "before a step saves it"),  # nothing was saved
        ([SAVE, order("{{saved.secret}}", 200)], "before a step saves it"),
        ([{**LOGIN, "save": {"not a name": "token"}}], "save must map names"),
        ([SAVE, order(1, 418)], "documents no 418"),
        ([SAVE, {**order(1, 200), "auth": 5}], "auth must be the token text"),
        ([SAVE, {**order(1, 200), "evil": True}], "unknown fields"),
    ],
)
def test_bad_flows_are_refused(steps, reason):
    with pytest.raises(InvalidCase, match=reason):
        validate_flow(flow(*steps), OPS)


def test_the_scripted_designer_makes_two_flow_mistakes_the_rules_catch():
    refused = {}
    for item in ORDERS_SCRIPT["designer"]:
        if "flow" in item:
            try:
                validate_flow(item, OPS)
            except InvalidCase as exc:
                refused[item["name"]] = str(exc)
    assert refused == {
        "order before signing in": "step 1 uses ['token'] before a step saves it",
        "read an order": "step 2: get_order needs path_params ['order_id']",
    }


def test_a_flow_renders_as_data_not_code():
    f = validate_flow(flow(SAVE, order("1'); import os; ('", 404)), OPS)
    src = render_flow(f)
    compile(src, "<flow>", "exec")
    assert "import os" not in src.replace(repr("1'); import os; ('"), "")


# --- running a flow against a tiny API -------------------------------------------------


class Shop(BaseHTTPRequestHandler):
    """Alice owns order 1, Bob order 2. `idor` serves anyone's order to anyone."""

    idor = False
    seen: list = []

    def _send(self, status, body):
        data = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(data)

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        ok = (body.get("username"), body.get("password")) in {("alice", "alice123"), ("bob", "bob123")}
        self._send(200, {"token": f"t-{body['username']}"}) if ok else self._send(401, {"detail": "no"})

    def do_GET(self):
        self.seen.append((self.path, self.headers.get("Authorization")))
        owner = {"/api/orders/1": "alice", "/api/orders/2": "bob"}.get(self.path)
        token = (self.headers.get("Authorization") or "").removeprefix("Bearer ")
        if not token.startswith("t-"):
            return self._send(401, {"detail": "no token"})
        if owner is None or (owner != token[2:] and not self.idor):
            return self._send(404, {"detail": "Order not found"})
        self._send(200, {"id": int(self.path.rsplit("/", 1)[1]), "shipping_address": f"{owner}'s house"})

    def log_message(self, *a):
        pass


@pytest.fixture
def shop():
    servers = []

    def start(idor=False):
        handler = type("H", (Shop,), {"idor": idor, "seen": []})
        server = HTTPServer(("127.0.0.1", 0), handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        servers.append(server)
        return httpx.Client(base_url=f"http://127.0.0.1:{server.server_port}"), handler

    yield start
    for s in servers:
        s.shutdown()


def test_the_token_from_one_step_is_sent_by_the_next(shop):
    client, handler = shop()
    f = validate_flow(flow(SAVE, order(1, 200, expect_json={"shipping_address": "alice's house"})), OPS)
    assert execute_flow(f, client).passed
    assert handler.seen == [("/api/orders/1", "Bearer t-alice")]


def test_a_flow_catches_broken_access_control(shop):
    f = validate_flow(flow(SAVE, order(2, 404)), OPS)
    fixed, _ = shop()
    broken, _ = shop(idor=True)
    assert execute_flow(f, fixed).passed
    outcome = execute_flow(f, broken)
    assert not outcome.passed and outcome.problems == ["step 2 (get_order): status 200, expected 404"]


def test_a_failing_step_stops_the_flow(shop):
    client, handler = shop()
    wrong = {**SAVE, "body": {"username": "alice", "password": "nope"}}
    outcome = execute_flow(validate_flow(flow(wrong, order(1, 200)), OPS), client)
    assert outcome.problems == ["step 1 (login): status 401, expected 200"]
    assert handler.seen == []  # step 2 never ran


def test_saving_a_missing_value_is_a_failure(shop):
    client, _ = shop()
    f = validate_flow(flow({**LOGIN, "save": {"token": "access_token"}}, order(1, 200)), OPS)
    assert execute_flow(f, client).problems == ["step 1 (login): nothing at access_token to save as token"]


def test_path_values_are_escaped(shop):
    client, handler = shop()
    execute_flow(validate_flow(flow(SAVE, order("1/../2", 404)), OPS), client)
    assert handler.seen[0][0] == "/api/orders/1%2F..%2F2"  # one path segment, not a walk to order 2
