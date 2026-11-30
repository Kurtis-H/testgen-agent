## story2tests report

Team on `fake-team` · 7 criteria · 8 tests kept · **5 of 6 testable criteria covered**

### Traceability

| Criterion | From the story | Tests kept | Status |
|---|---|---|---|
| AC-1 | sign up with my name, a valid email address, a password and my age | `valid_signup_creates_the_account` | covered |
| AC-2 | An email address that isn't valid is refused | `email_without_a_dot_in_the_domain_refused`, `email_without_an_at_sign_refused` | covered |
| AC-3 | The password must be at least 8 characters | `password_of_exactly_8_accepted`, `password_of_7_refused` | covered |
| AC-4 | The password and its confirmation must match | `mismatched_confirmation_refused` | covered |
| AC-5 | Shoppers must be 13 or older | `age_13_accepted`, `age_12_refused` | covered |
| AC-6 | Only one account can use an email address | - | manual check |
| AC-7 | Signing up should feel quick | - | **question** |

### Questions for the product owner

- **AC-7** (Signing up should feel quick): How quick? For example, 95% of sign-ups answered within 1 second.

### Needs human review

Failed every run: a bug in the API, or a wrong expectation.

| Criterion | Test | Problem |
|---|---|---|
| AC-1 | `blank_name_accepted` | status 400, expected 201 |

### Manual checks

- **AC-6**: Sign up with an email, then sign up again with the same email in different case; expect 409 the second time.

### Mutation score: 2 of 2 caught

| Mutant | Caught by |
|---|---|
| SIGNUP-1 | test_email_without_a_dot_in_the_domain_refused |
| SIGNUP-2 | test_password_of_exactly_8_accepted |

### Reviewer notes

- **AC-5**: The spec says age 13 to 120, but the story only gives a minimum. Ask whether 121 should be refused, then add a case.
- **AC-4**: Add a case where the confirmation differs only in letter case.
- **AC-6**: Needs two requests, so it can't be one generated case; keep the manual check.

### Dropped

- AC-8: invented, its quote isn't in the story: The password must contain a number
- `password without a number refused`: names criterion AC-8, which isn't a testable criterion
- `nickname is optional`: names criterion AC-9, which isn't a testable criterion
- `admin creates account`: unknown operation 'createUser'

