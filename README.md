# testgen-agent

![CI](https://github.com/Kurtis-H/testgen-agent/actions/workflows/ci.yml/badge.svg)

**An AI agent that writes API tests from an OpenAPI spec, and has to prove every one before it's kept.**

Point it at a spec and a running API. A local model proposes tests, and the agent validates them, runs each one three times against the live API, and writes only the ones that hold up. Then it measures whether those tests would actually catch bugs.

```
GET /api/products
  ✓ kept      first_page
  ✓ kept      search_is_case_insensitive
  ✓ kept      page_zero_rejected
  ? review    ten_per_page: totalPages: got 3, expected 2
  = duplicate first_page_again
  ✗ invalid   sorted endpoint: GET /api/products/sorted is not this operation
...
mutant TABLE-2: caught by test_first_page, test_last_partial_page
mutant SIGNUP-2: SURVIVED
```

See [`examples/report.md`](examples/report.md) for a full report and [`examples/generated/`](examples/generated/) for the tests it wrote in that run (scripted planner, against bug-hunt-lab).

## The guardrails

AI-written tests fail in predictable ways: they invent endpoints, assert things nobody knows, pass by luck, or quietly encode bugs as "expected". Each guardrail targets one of those.

| Guardrail | Why |
|---|---|
| **The model writes data, not code.** It proposes JSON (method, path, inputs, expected result). A fixed template renders that into pytest, with every value written as a Python literal. | Nothing the model produces is ever executed. A test whose body contains `os.system(...)` becomes a harmless string. There's a test for this. |
| **Validated against the spec** before anything runs | Invented endpoints, undocumented status codes, unknown parameters and unexpected fields are rejected. |
| **Must pass 3 runs in a row** to be kept | A test that passes once by luck isn't a test. Mixed results go to "flaky" and are dropped. |
| **Failing tests are never "fixed" to pass** | A test that fails every run means either the model guessed wrong or **the API has a bug**. Rewriting the expectation to match would turn a bug into a passing test, so these go to a human-review list. |
| **Duplicates dropped** | Same request and checks under a different name doesn't add coverage. |
| **Weak tests flagged** | A test that only checks for `200` proves little, and the report says so. |
| **The written suite is re-run with pytest** | Proves the rendered file actually works, not just the agent's internal checks. |
| **Mutation score** | Runs the kept tests against copies of the API with one known bug each. A bug that "survives" is a gap in coverage, and the report names it. |

### Why "generate against a known-good build" matters

The agent verifies tests against whatever API you point it at. Run it against an API that has a bug, and a test with a **wrong** expectation can pass, which locks in the bug. This really happens: against bug-hunt-lab's TABLE-2 bug (wrong page count), the tests that hit the bug went to review as they should, but a proposal that guessed the page count wrong was **kept**, because the buggy API agreed with it. That's why the README says to generate against a build you trust, and why every kept test still gets a human read before it's committed.

## Quickstart

Uses [bug-hunt-lab](https://github.com/Kurtis-H/bug-hunt-lab) as the API under test, since its bugs can be switched on individually to act as mutants.

```bash
pip install -e .
ollama pull qwen2.5-coder:14b

# In bug-hunt-lab: the correct API, plus a few one-bug copies
BUGS=none     PORT=3000 node app/server.mjs &
BUGS=TABLE-2  PORT=3001 node app/server.mjs &
BUGS=SIGNUP-2 PORT=3002 node app/server.mjs &

testgen --spec examples/bug-hunt-lab.openapi.json --base-url http://127.0.0.1:3000 \
  --out generated --md report.md \
  --mutant TABLE-2=http://127.0.0.1:3001 --mutant SIGNUP-2=http://127.0.0.1:3002
```

Works with any OpenAPI 3 JSON spec, from a file or a URL (`--spec http://localhost:8001/openapi.json` for vuln-shop).

No GPU? `--provider fake` uses a scripted planner that makes realistic mistakes on purpose (an invented endpoint, a duplicate, a wrong guess, a missing boundary test), so every guardrail gets exercised. CI runs exactly this against bug-hunt-lab with five mutants, and requires at least 80% of the mutants to be caught.

## Results with the scripted planner

- 17 proposed → **12 kept**, 2 for review, 2 invalid, 1 duplicate
- Generated suite re-runs green
- **Mutation score 4/5.** The survivor is SIGNUP-2 (passwords of exactly 8 characters rejected), because no proposal tested the boundary. That's the gap to fill by hand, and the reason boundary-value analysis is still a person's job.

## From a user story: an agent team

`story2tests` starts one step earlier, from a user story instead of a spec: a markdown file, or a GitHub issue together with the pull request that implements it. Three agents each do one job, and code checks their work between steps:

| Role | Its job | What code checks after it |
|---|---|---|
| **Analyst** | Lists the story's acceptance criteria, each with the exact words it comes from. Marks vague ones ("should feel quick") as questions for the product owner. | Each quote must really be in the story. A criterion the analyst made up is dropped, and so is every test written for it. |
| **Test designer** | Designs positive, negative and boundary cases for each criterion, as JSON: API requests, multi-step flows (sign in and use the token, sign up twice with one email), and browser steps for what a user sees on a page. Only a check no request can make becomes a manual check. | API cases and every step of a flow pass the same spec validation as `testgen`; a flow can only use a saved value after a step saves it.  Browser cases may only use five steps (open a page, fill a field by its label, click a button by its name, check a test id's text, check it's empty), and may only open pages of the app under test. |
| **Reviewer** | Reads the design like a QA lead: missing negatives, boundaries, places where the story and the spec disagree, and, given a pull request, criteria its diff doesn't implement. | Nothing: its notes go to a human. Coverage is computed from the tests that were kept, so the reviewer can't mark a criterion covered. |

Then a person decides, twice:

```bash
# 1. The team plans. Nothing runs against the app yet.
story2tests --issue OWNER/REPO#12 --pr OWNER/REPO#13 --spec openapi.json \
  --base-url http://127.0.0.1:3000 --ui-page /signup.html --plan-out plan.json

# 2. Read plan.md, edit plan.json if needed (drop a case, fix an expectation), then approve it.
story2tests approve plan.json --by "Kurtis"

# 3. Exactly the approved plan runs: every case 3 times, browser cases with a screenshot per step.
story2tests --plan plan.json --spec openapi.json --base-url http://127.0.0.1:3000 \
  --out story_tests --md story-report.md --results results.json --require-coverage \
  --mutant SIGNUP-3=http://127.0.0.1:3003

# 4. Sign off the results.
story2tests approve results.json --by "Kurtis"
```

An approval records who, when, and a SHA-256 of the file. A plan edited after it was approved won't run until it's approved again, and loading a plan validates every case again, so an approved hand edit still can't open a page on another site.

The issue and pull request come from GitHub's REST API (read-only; `GITHUB_TOKEN` for private repos), or from JSON files saved from it, which is how CI runs. Code also checks that the pull request mentions the issue it claims to implement.

### What it caught

Against bug-hunt-lab, from [the signup issue](examples/github/signup-issue.json) and [its pull request](examples/github/signup-pr.json), the scripted team's [plan](examples/story-plan.md) was approved and run ([report](examples/story-report.md)):

- 8 API, 1 multi-step and 4 browser tests kept, covering all 6 testable criteria. One account per email takes two requests, so it's a two-step flow (sign up, then sign up again with the same address and expect 409), and "should feel quick" went to the product owner as a question.
- The code dropped a rule the analyst invented, three bad API cases, and two browser cases: one that opened another site, one that tried to run JavaScript. A wrong expectation (a blank name accepted) failed every run and went to review, unchanged.
- The reviewer, reading the pull request, noticed its `validateSignup` never compares the password with its confirmation.
- **All 3 signup bugs caught.** SIGNUP-3 is an error message that never clears once fixed. The API is correct, so only a browser can see it, and only the browser case that fixes a short password and submits again catches it:

![The SIGNUP-3 bug: an 8-character password, but the "at least 8 characters" error is still on screen](examples/screenshots/signup-3-caught.png)

### Multi-step flows and sign-in

Some rules take more than one request to check. A flow is a list of steps run in order: a step can `save` a value from its response, and later steps use it as `{{saved.name}}`, or send it as a bearer token with `"auth": "{{saved.token}}"`. `{{unique_email}}` is the same address in every step of one run. Code checks every step against the spec, refuses a step that uses a value nothing has saved yet, and puts path values in as one escaped segment, so `1/../2` can't walk to another order.

Against [vuln-shop](https://github.com/Kurtis-H/vuln-shop), from a five-line ["orders are private" story](examples/stories/private-orders.md) ([report](examples/flows-report.md)):

- 1 API test and 5 flows kept, covering all 5 criteria. The code dropped a criterion the analyst invented, a flow that used the token before signing in, and one that left out the order id.
- **The IDOR bug (VULN-02) caught.** In vulnerable mode any signed-in user can read any order. A single request can't show that; this flow can:

```python
def test_flow_alice_cannot_read_bob_s_order(client):
    run = Run()
    r = client.request("POST", "/api/login", json=run.fill({"username": "alice", "password": "alice123"}))
    assert r.status_code == 200, r.text
    run.saved["token"] = get_path(r.json(), "token")
    r = client.request(
        "GET", run.path("/api/orders/{order_id}", {"order_id": 2}), headers=run.bearer("{{saved.token}}")
    )
    assert r.status_code == 404, r.text
```

It passes against secure mode and fails against vulnerable mode. Getting there needed one fix in vuln-shop: its spec didn't list the 401 and 404 it returns, and a generator bound to the spec can only expect what the spec documents.

### When a real model slips

A local model makes slips the scripted team doesn't, so code gives it the same help a new tester would get, and no more:

- **Test data.** A story can end with a `## Test data` section: accounts and records that already exist, such as `alice / alice123 owns order 1`. Only the designer sees it, so it can sign in with real values. The analyst never does, so test data can't turn into a criterion.
- **Operation names.** A case can name its operation by its id in any letter case, as `POST /api/login`, or by its own method and path. A path alone counts only when one operation has it; code never guesses between two.
- **One request with path params,** such as reading order 1 without signing in, runs as a one-step flow, which knows how to fill in `{order_id}`.
- **Only stated text is asserted.** The instructions say so, and models still guess exact error messages. An expected text must appear in the story, the spec, the test data or the case's own request (a name sent and read back); otherwise that assertion is dropped, listed in the report under "Assertions removed", and the status check stays. A guessed message fails against a correct app and hides whether the rule itself holds.
- **One repair round.** Rejected cases go back to the designer once, each with the reason it was rejected, and the fixes are checked the same way as before. A case it can't fix keeps its reason in the report. There's no second round: a model that can't follow the rules after being told why is a finding, not a loop.

### On a real local model

Both stories, on `qwen2.5-coder:14b` on a desktop GPU, against the same apps. Run 1 is v0.3.0; run 2 added test data, forgiving operation names, path params on single requests and the repair round; run 3 added asserting only stated text; run 4 is the same code after fixing the crash run 3 found:

| Story | Run | Tests kept | Criteria covered | Bugs caught |
|---|---|---|---|---|
| Orders are private (vuln-shop) | [1](examples/real-model/run1-orders.md) | 2 | 1 of 5 | 0 of 1 |
| | [2](examples/real-model/run2-orders.md) | 4 | 4 of 5 | **1 of 1** |
| | 3 | crashed | - | - |
| | [4](examples/real-model/run4-orders.md) | 5 | 4 of 5 | **1 of 1** |
| Signup (bug-hunt-lab) | [1](examples/real-model/run1-signup.md) | 0 | 0 of 6 | 0 of 3 |
| | [2](examples/real-model/run2-signup.md) | 1 | 1 of 6 | 0 of 3 |
| | [3](examples/real-model/run3-signup.md) | 4 | 3 of 6 | 0 of 3 |
| | [4](examples/real-model/run4-signup.md) | 4 | 3 of 6 | 0 of 3 |

What moved the numbers, and what didn't:

- **Orders, run 1:** the story didn't name any accounts, so the model guessed, and every sign-in got a 401. Run 2's test data fixed that, and the model wrote the flow that catches VULN-02 (bob reads alice's order, expects 404) without help.
- **Signup, run 1:** every case left out its operation. Run 2 resolved some and the repair round fixed 5 of 10, but most of what was left asserted error messages the model made up ("Invalid email format" where the app says "Enter a valid email address"). Each failed against the correct app and went to review, so none could catch a bug. That's why only stated text is asserted now.
- **Signup, run 3:** with its made-up messages removed, 4 cases ran and passed, covering 3 criteria. Still no bug caught, and the reason is the model's test ideas, not the tooling: its invalid email was `invalid-email` (SIGNUP-1 lets through `a@b`, which has an `@`), it never tried a password of exactly 8 characters (SIGNUP-2), and it designed no browser case (SIGNUP-3 only shows on the page). The instructions ask for boundaries; this model didn't write them.
- **Orders, run 4:** the same coverage as run 2, and VULN-02 caught again. Its sign-in case expected the token to equal `.*`; that assertion was dropped as unstated, so the case ran and was kept instead of going to review.
- **Signup, run 4** matched run 3, so the ceiling looks like the model's. Two near misses went to review: it got the short-password message right but expected a list where the API returns an object, and it tested "email already used" with a single request, so the email was never used.
- **Orders, run 3** crashed: a flow compared a response to `{{saved.token}}` in the step that saves it. That's a bug in testgen-agent, now fixed: flow checks refuse a saved value in an expectation before a step saves it, the same as in a request.
- **Still the model's:** in run 2 it filed the wrong-password case under AC-1 rather than AC-2, so AC-2 shows as a gap, and its "sign in works" case expected the token to equal the regex `.*`. In run 1 a case named "wrong password" signed in as a made-up user, and the model's reviewer didn't notice. Code can't catch a test that's plausible but tests the wrong thing; that's what the human approval step is for.

CI runs this whole flow with the scripted team, including a check that an unapproved plan refuses to run, and requires all three bugs caught. `--provider ollama --model <model>` runs every role on one free local model. Browser cases need `pip install "testgen-agent[ui]"` and `playwright install chromium` (or `PW_CHANNEL=chrome` to use an installed Chrome).

## Design decisions

- **JSON proposals over generated code.** It costs some flexibility (no custom setup steps yet) and buys safety plus easy review: each test is one readable record.
- **Spec-bounded.** Tests can only use what the spec documents. A model that has spotted something the spec doesn't say is a reason to fix the spec, not to bypass it.
- **Mutation score as the quality metric,** not test count or coverage. A hundred passing tests that catch no bugs score zero.
- **Sign-in through flows, not a fixture.** A flow's first step signs in and saves the token, so a test can act as two different users. That's what an access-control check needs.

## Roadmap

- [x] Sign-in and multi-step flows (story2tests)
- [x] Test data and a repair round, for real models (story2tests)
- [x] Rerun on the real model with stated-text-only assertions
- [ ] The same stories on a second model
- [ ] Feed review-list items back to the model with the actual response, so it can explain whether it's a bug
- [ ] Run [flaky-hunter](https://github.com/Kurtis-H/flaky-hunter) over repeated runs of the generated suite

## License

MIT
