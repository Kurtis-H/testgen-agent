## story2tests report

Team on `qwen2.5-coder:14b` · 5 criteria · 1 API and 3 multi-step tests kept · **4 of 5 testable criteria covered**

### Traceability

| Criterion | From the story | Tests kept | Status |
|---|---|---|---|
| AC-1 | I can sign in with my username and password. | `sign_in_with_username_and_password_negative` | covered |
| AC-2 | A wrong password is refused. | - | **gap** |
| AC-3 | I can see my own order, with its shipping address. | `flow: see_own_order_with_shipping_address_positive` | covered |
| AC-4 | Another shopper can't see my order, or even tell that it exists. | `flow: another_shopper_cant_see_my_order` | covered |
| AC-5 | Without signing in, no one can see any order. | `flow: no_one_can_see_any_order_without_signing_in` | covered |

### Needs human review

Failed every run: a bug in the API, or a wrong expectation.

| Criterion | Test | Problem |
|---|---|---|
| AC-1 | `sign_in_with_username_and_password_positive` | token: got 'eyJhbGciOi...' (a real token, shortened here), expected '.*' |

### Mutation score: 1 of 1 caught

| Mutant | Caught by |
|---|---|
| VULN-02 | test_flow_another_shopper_cant_see_my_order |

### Dropped

- `wrong_password_refused`: duplicate of another case

