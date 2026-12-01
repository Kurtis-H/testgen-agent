## story2tests report

Team on `qwen2.5-coder:14b` · 5 criteria · 2 API and 0 multi-step tests kept · **1 of 5 testable criteria covered**

### Traceability

| Criterion | From the story | Tests kept | Status |
|---|---|---|---|
| AC-1 | I can sign in with my username and password. | `sign_in_with_wrong_username`, `sign_in_with_wrong_password` | covered |
| AC-2 | A wrong password is refused. | - | **gap** |
| AC-3 | I can see my own order, with its shipping address. | - | **gap** |
| AC-4 | Another shopper can't see my order, or even tell that it exists. | - | **gap** |
| AC-5 | Without signing in, no one can see any order. | - | **gap** |

### Needs human review

Failed every run: a bug in the API, or a wrong expectation.

| Criterion | Test | Problem |
|---|---|---|
| AC-1 | `sign_in_with_username_and_password` | status 401, expected 200; token: missing |
| AC-3 | `flow: see_own_order` | step 1 (login): status 401, expected 200 |
| AC-4 | `flow: another_shopper_cant_see_order` | step 1 (login): status 401, expected 200 |

### Mutation score: 0 of 1 caught

| Mutant | Caught by |
|---|---|
| VULN-02 | **survived** |

### Reviewer notes

- **AC-2**: There is no negative case for a wrong password in the criteria.
- **sign_in_with_username_and_password**: The case does not test the scenario where the username is correct but the password is wrong.
- **sign_in_with_wrong_username**: The case does not test the scenario where the username is correct but the password is wrong.
- **sign_in_with_wrong_password**: The case does not test the scenario where the username is correct but the password is wrong.
- **see_own_order**: The case does not test the scenario where the user is not logged in.
- **another_shopper_cant_see_order**: The case does not test the scenario where the user is not logged in.

### Dropped

- `wrong_password_refused`: duplicate of another case
- `no_one_can_see_order_without_signing_in`: unknown fields ['path_params']

