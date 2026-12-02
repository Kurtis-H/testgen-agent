## story2tests report

Team on `qwen2.5-coder:14b` · 5 criteria · 2 API and 3 multi-step tests kept · **4 of 5 testable criteria covered**

### Traceability

| Criterion | From the story | Tests kept | Status |
|---|---|---|---|
| AC-1 | I can sign in with my username and password. | `sign_in_with_valid_credentials`, `sign_in_with_invalid_credentials` | covered |
| AC-2 | A wrong password is refused. | - | **gap** |
| AC-3 | I can see my own order, with its shipping address. | `flow: see_own_order` | covered |
| AC-4 | Another shopper can't see my order, or even tell that it exists. | `flow: another_shopper_cannot_see_order` | covered |
| AC-5 | Without signing in, no one can see any order. | `flow: unauthorized_user_cannot_see_order` | covered |

### Mutation score: 1 of 1 caught

| Mutant | Caught by |
|---|---|
| VULN-02 | test_flow_another_shopper_cannot_see_order |

### Assertions removed

Expected text that the story, spec and test data never state. The status check stays.

- `sign_in_with_valid_credentials`: token = ".*"

### Dropped

- `sign_in_with_wrong_password`: duplicate of another case

