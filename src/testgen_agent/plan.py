"""A person approves the plan before it runs, and signs off the results after.

    story2tests ... --plan-out plan.json        the team plans; nothing runs against the app
    (read plan.md, edit plan.json if needed: drop a case, fix an expectation)
    story2tests approve plan.json --by "Kurtis"
    story2tests ... --plan plan.json            runs exactly the approved plan
    story2tests approve results.json --by "Kurtis"

An approval records who, when, and a SHA-256 of the file's content. Changing the
file afterwards breaks the hash, so `--plan` refuses a plan that was edited after it
was approved. Loading a plan validates every case again, the same way as when the
designer proposed it, so a hand edit can't slip in a case the rules would refuse.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path

from testgen_agent.cases import InvalidCase, TestCase, validate
from testgen_agent.flows import Flow, validate_flow
from testgen_agent.spec import Operation
from testgen_agent.story import Criterion, Manual, StoryResult
from testgen_agent.ui import UICase, validate_ui

VERSION = 1


class PlanError(Exception):
    pass


def digest(doc: dict) -> str:
    body = {k: v for k, v in doc.items() if k != "approval"}
    return hashlib.sha256(json.dumps(body, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def plan_doc(res: StoryResult, source: dict, model: str) -> dict:
    """The plan as data a person can read and edit."""
    return {
        "kind": "story2tests-plan",
        "version": VERSION,
        "model": model,
        "source": source,
        "criteria": [asdict(c) for c in res.criteria],
        "api_cases": [{"criterion": cid, "operation_id": c.operation_id, **_api_fields(c)} for cid, c in res.proposed],
        "flows": [{"criterion": cid, **flow_fields(f)} for cid, f in res.proposed_flows],
        "ui_cases": [{"criterion": cid, "name": c.name, "why": c.why, "ui": c.steps} for cid, c in res.proposed_ui],
        "manual": [asdict(m) for m in res.manual],
        "dropped": {"invented": res.invented, "invalid": res.invalid},
        "reviewer_notes": res.notes,
        "pull_request_notes": res.pr_notes,
        "errors": res.errors,
    }


def flow_fields(f: Flow) -> dict:
    steps = []
    for s in f.steps:
        step = {"operation_id": s.case.operation_id, **_api_fields(s.case)}
        step.pop("why")
        if s.path_params:
            step["path_params"] = s.path_params
        if s.auth:
            step["auth"] = s.auth
        if s.save:
            step["save"] = s.save
        steps.append(step)
    return {"name": f.name, "why": f.why, "flow": steps}


def _api_fields(c: TestCase) -> dict:
    d = asdict(c)
    for k in ("operation_id", "method", "path"):
        d.pop(k)
    return d


def approve(path: str | Path, by: str, note: str = "") -> dict:
    p = Path(path)
    doc = json.loads(p.read_text(encoding="utf-8"))
    if not isinstance(doc, dict) or doc.get("kind") not in ("story2tests-plan", "story2tests-results"):
        raise PlanError(f"{p} is not a story2tests plan or results file")
    if not by.strip():
        raise PlanError("say who approves: --by NAME")
    doc["approval"] = {
        "by": by.strip()[:80],
        "at": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "sha256": digest(doc),
        "note": note.strip()[:300],
    }
    p.write_text(json.dumps(doc, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    return doc["approval"]


def check_approval(doc: dict) -> dict:
    """The approval, if it still matches the content. Raises PlanError otherwise."""
    approval = doc.get("approval")
    if not isinstance(approval, dict) or not approval.get("by"):
        raise PlanError("this plan hasn't been approved: run `story2tests approve PLAN --by NAME` after reading it")
    if approval.get("sha256") != digest(doc):
        raise PlanError(f"the plan changed after {approval['by']} approved it; read it again and re-approve")
    return approval


def load_plan(path: str | Path, ops: list[Operation]) -> tuple[StoryResult, dict]:
    """An approved plan, validated again, ready for prove()."""
    doc = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(doc, dict) or doc.get("kind") != "story2tests-plan":
        raise PlanError(f"{path} is not a story2tests plan")
    check_approval(doc)
    res = StoryResult()
    for c in doc.get("criteria") or []:
        res.criteria.append(Criterion(**{k: c[k] for k in ("id", "text", "quote", "testable", "question") if k in c}))
    known = {c.id for c in res.criteria if c.testable}
    by_id = {o.operation_id: o for o in ops}
    for item in doc.get("api_cases") or []:
        cid, op = item.get("criterion"), by_id.get(item.get("operation_id"))
        if cid not in known or op is None:
            raise PlanError(f"case {item.get('name')!r}: unknown criterion or operation")
        try:
            case = validate({k: v for k, v in item.items() if k not in {"criterion", "operation_id"}}, op)
        except InvalidCase as exc:
            raise PlanError(f"case {item.get('name')!r}: {exc}") from exc
        case.why = str(item.get("why", ""))[:200]
        res.proposed.append((cid, case))
    for item in doc.get("flows") or []:
        cid = item.get("criterion")
        if cid not in known:
            raise PlanError(f"flow {item.get('name')!r}: unknown criterion")
        try:
            flow = validate_flow(item, by_id)
        except InvalidCase as exc:
            raise PlanError(f"flow {item.get('name')!r}: {exc}") from exc
        flow.why = str(item.get("why", ""))[:200]
        res.proposed_flows.append((cid, flow))
    for item in doc.get("ui_cases") or []:
        cid = item.get("criterion")
        if cid not in known:
            raise PlanError(f"browser case {item.get('name')!r}: unknown criterion")
        try:
            ui: UICase = validate_ui(item)
        except InvalidCase as exc:
            raise PlanError(f"browser case {item.get('name')!r}: {exc}") from exc
        ui.why = str(item.get("why", ""))[:200]
        res.proposed_ui.append((cid, ui))
    res.manual = [Manual(m["criterion"], m["steps"]) for m in doc.get("manual") or []]
    res.notes = [tuple(n) for n in doc.get("reviewer_notes") or []]  # type: ignore[misc]
    res.pr_notes = list(doc.get("pull_request_notes") or [])
    dropped = doc.get("dropped") or {}
    res.invented = [tuple(x) for x in dropped.get("invented") or []]  # type: ignore[misc]
    res.invalid = [tuple(x) for x in dropped.get("invalid") or []]  # type: ignore[misc]
    return res, doc


def results_doc(res: StoryResult, plan: dict | None, mutants: dict[str, list[str]], suite_ok: bool | None) -> dict:
    """What ran and what was kept, for a person to sign off."""
    testable = [c for c in res.criteria if c.testable]
    return {
        "kind": "story2tests-results",
        "version": VERSION,
        "plan_sha256": digest(plan) if plan else None,
        "plan_approved_by": (plan or {}).get("approval", {}).get("by"),
        "coverage": {c.id: res.coverage(c) for c in testable},
        "kept": {
            "api": [c.name for c in res.kept],
            "flows": [f.name for f in res.kept_flows],
            "browser": [c.name for c in res.kept_ui],
        },
        "review": [{"criterion": cid, "case": f.case.name, "problems": f.problems} for cid, f in res.review]
        + [{"criterion": cid, "case": f.case.name, "problems": f.problems} for cid, f in res.flow_review]
        + [{"criterion": cid, "case": f.case.name, "problems": f.problems} for cid, f in res.ui_review],
        "flaky": [f.case.name for _, f in res.flaky + res.flow_flaky + res.ui_flaky],
        "screenshots": res.shots,
        "suite_reran_green": suite_ok,
        "mutants": mutants,
    }
