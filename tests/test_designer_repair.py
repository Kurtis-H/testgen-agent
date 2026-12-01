"""How the team copes with a real model's slips: test data, operation names, path params, one repair round."""

import json
from pathlib import Path

from testgen_agent.cases import resolve_operation
from testgen_agent.spec import load_spec, operations
from testgen_agent.story import ORDERS_SCRIPT, plan_team, split_test_data

ROOT = Path(__file__).parent.parent
OPS = operations(load_spec(str(ROOT / "examples" / "vuln-shop.openapi.json")))
BY_ID = {o.operation_id: o for o in OPS}
STORY = (ROOT / "examples" / "stories" / "private-orders.md").read_text(encoding="utf-8")
LOGIN = {
    "criterion": "AC-1",
    "name": "alice_signs_in",
    "body": {"username": "alice", "password": "alice123"},
    "expect_status": 200,
}


class Team:
    """The orders analyst, then whatever designer and repair replies a test gives."""

    model = "scripted"

    def __init__(self, designer: list, repair: list | None = None):
        self.replies = {**ORDERS_SCRIPT, "designer": designer, "repair": repair or [], "reviewer": []}
        self.asked: list[tuple[str, str]] = []

    def ask(self, role, system, user):
        self.asked.append((role, user))
        return json.dumps(self.replies[role])


# --- test data --------------------------------------------------------------------------


def test_the_story_has_test_data_for_signing_in():
    _, data = split_test_data(STORY)
    assert "alice" in data and "alice123" in data and "bob123" in data


def test_test_data_goes_to_the_designer_and_not_the_analyst():
    team = Team(designer=[{**LOGIN, "operation_id": "login"}])
    plan_team(STORY, OPS, team)
    said = dict(team.asked)
    assert "alice123" not in said["analyst"]  # can't turn into a criterion
    assert "Test data that already exists" in said["designer"] and "alice123" in said["designer"]


def test_a_story_without_test_data_is_unchanged():
    story = "# A story\n\n## Acceptance criteria\n\n- One rule.\n"
    assert split_test_data(story) == (story, "")


# --- naming the operation ---------------------------------------------------------------


def test_an_operation_can_be_named_several_ways():
    login = BY_ID["login"]
    for item in (
        {"operation_id": "login"},
        {"operation_id": "Login"},
        {"operation_id": "POST /api/login"},
        {"method": "post", "path": "/api/login"},
        {"path": "/api/login"},  # one operation has this path
    ):
        assert resolve_operation(item, BY_ID) is login, item


def test_an_operation_is_never_guessed():
    for item in ({}, {"operation_id": None}, {"operation_id": "sign_in"}, {"method": "DELETE", "path": "/api/login"}):
        assert resolve_operation(item, BY_ID) is None, item


# --- path params on a single case -------------------------------------------------------


def test_a_single_request_with_path_params_becomes_a_one_step_flow():
    no_login = {
        "criterion": "AC-5",
        "name": "no_one_sees_an_order_signed_out",
        "operation_id": "get_order",
        "path_params": {"order_id": 1},
        "expect_status": 401,
    }
    res = plan_team(STORY, OPS, Team(designer=[no_login]))
    assert res.invalid == []
    [(cid, flow)] = res.proposed_flows
    assert cid == "AC-5" and len(flow.steps) == 1 and flow.steps[0].path_params == {"order_id": 1}


# --- one repair round -------------------------------------------------------------------


def test_a_rejected_case_goes_back_once_with_its_reason_and_can_be_fixed():
    broken = {**LOGIN, "operation_id": None}
    team = Team(designer=[broken], repair=[{**LOGIN, "operation_id": "login"}])
    res = plan_team(STORY, OPS, team)
    roles = [r for r, _ in team.asked]
    assert roles == ["analyst", "designer", "repair", "reviewer"]
    assert "unknown operation None" in dict(team.asked)["repair"]  # it's told why
    assert [c.name for _, c in res.proposed] == ["alice_signs_in"] and res.invalid == []


def test_a_case_the_repair_cant_fix_keeps_a_reason():
    team = Team(designer=[{**LOGIN, "operation_id": None}], repair=[{**LOGIN, "operation_id": "still_wrong"}])
    res = plan_team(STORY, OPS, team)
    assert res.proposed == [] and res.invalid == [("alice_signs_in", "unknown operation 'still_wrong'")]


def test_a_case_left_out_of_the_repair_keeps_its_first_reason():
    team = Team(designer=[{**LOGIN, "operation_id": None}], repair=[])
    res = plan_team(STORY, OPS, team)
    assert res.invalid == [("alice_signs_in", "unknown operation None")]


def test_nothing_rejected_means_no_repair_round():
    team = Team(designer=[{**LOGIN, "operation_id": "login"}])
    plan_team(STORY, OPS, team)
    assert [r for r, _ in team.asked] == ["analyst", "designer", "reviewer"]
