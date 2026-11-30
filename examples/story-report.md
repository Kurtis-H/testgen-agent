## story2tests report

Team on `fake-team` · 7 criteria · 8 API and 4 browser tests kept · **5 of 6 testable criteria covered**

- Story: example/shop#12
- Pull request: example/shop#13
- Plan approved by **Example run (scripted team)** at 2026-11-30T23:01:27Z, before it ran
- Results: awaiting sign-off (`story2tests approve results.json --by NAME`)

### Traceability

| Criterion | From the story | Tests kept | Status |
|---|---|---|---|
| AC-1 | sign up with my name, a valid email address, a password and my age | `valid_signup_creates_the_account`, `ui: signup_page_welcomes_a_new_shopper` | covered |
| AC-2 | An email address that isn't valid is refused | `email_without_a_dot_in_the_domain_refused`, `email_without_an_at_sign_refused`, `ui: signup_page_explains_a_bad_email` | covered |
| AC-3 | The password must be at least 8 characters | `password_of_exactly_8_accepted`, `password_of_7_refused`, `ui: fixing_a_short_password_clears_its_error` | covered |
| AC-4 | The password and its confirmation must match | `mismatched_confirmation_refused` | covered |
| AC-5 | Shoppers must be 13 or older | `age_13_accepted`, `age_12_refused`, `ui: signup_page_refuses_a_12_year_old` | covered |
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

### Mutation score: 3 of 3 caught

| Mutant | Caught by |
|---|---|
| SIGNUP-1 | test_email_without_a_dot_in_the_domain_refused, test_ui_signup_page_explains_a_bad_email |
| SIGNUP-2 | test_password_of_exactly_8_accepted, test_ui_fixing_a_short_password_clears_its_error |
| SIGNUP-3 | test_ui_fixing_a_short_password_clears_its_error |

### Browser runs

A screenshot after every step of the last of the 3 runs. This saved example keeps the final one of each case; a run keeps them all.

| Criterion | Browser case | Steps | Result | Screenshots |
|---|---|---|---|---|
| AC-1 | `signup_page_welcomes_a_new_shopper` | open /signup.html; fill Name with 'Ada'; fill Email with '{{unique_email}}'; fill Password with 'correcthorse'; fill Confirm password with 'correcthorse'; fill Age with '30'; click Create account; result shows 'Welcome, Ada' | kept | [final step](screenshots/signup_page_welcomes_a_new_shopper.png) |
| AC-2 | `signup_page_explains_a_bad_email` | open /signup.html; fill Name with 'Ada'; fill Email with 'ada@example'; fill Password with 'correcthorse'; fill Confirm password with 'correcthorse'; fill Age with '30'; click Create account; email-error shows 'Enter a valid email address' | kept | [final step](screenshots/signup_page_explains_a_bad_email.png) |
| AC-3 | `fixing_a_short_password_clears_its_error` | open /signup.html; fill Name with 'Ada'; fill Email with '{{unique_email}}'; fill Password with 'abcdefg'; fill Confirm password with 'abcdefg'; fill Age with '30'; click Create account; password-error shows 'at least 8'; fill Password with 'abcdefgh'; fill Confirm password with 'abcdefgh'; click Create account; password-error is empty; result shows 'Welcome' | kept | [final step](screenshots/fixing_a_short_password_clears_its_error.png) |
| AC-5 | `signup_page_refuses_a_12_year_old` | open /signup.html; fill Name with 'Ada'; fill Email with '{{unique_email}}'; fill Password with 'correcthorse'; fill Confirm password with 'correcthorse'; fill Age with '12'; click Create account; age-error shows '13 to 120' | kept | [final step](screenshots/signup_page_refuses_a_12_year_old.png) |

### Reviewer notes

- **AC-4**: The pull request's validateSignup never compares the password with its confirmation, yet the story requires it. Either it's missing from this change or it lives elsewhere; the mismatch case will tell.
- **AC-6**: Nothing in the pull request stops a second account with the same email.
- **AC-3**: The browser case fixes a short password and submits again; also check that the other fields' errors clear.
- **AC-5**: The spec says age 13 to 120, but the story only gives a minimum. Ask whether 121 should be refused, then add a case.
- **AC-4**: Add a case where the confirmation differs only in letter case.
- **AC-6**: Needs two requests, so it can't be one generated case; keep the manual check.

### Dropped

- AC-8: invented, its quote isn't in the story: The password must contain a number
- `password without a number refused`: names criterion AC-8, which isn't a testable criterion
- `nickname is optional`: names criterion AC-9, which isn't a testable criterion
- `admin creates account`: unknown operation 'createUser'
- `signup on the live site`: goto must be a path on the app under test, got 'https://bug-hunt-lab.example/signup.html'
- `read the session cookie`: unknown step 'evaluate'; allowed: goto, fill, click, expect_text, expect_empty

