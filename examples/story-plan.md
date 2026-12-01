## story2tests plan: for approval

Team on `fake-team`. Nothing has run yet.

### Acceptance criteria

| Criterion | From the story | Testable |
|---|---|---|
| AC-1 | sign up with my name, a valid email address, a password and my age | yes |
| AC-2 | An email address that isn't valid is refused | yes |
| AC-3 | The password must be at least 8 characters | yes |
| AC-4 | The password and its confirmation must match | yes |
| AC-5 | Shoppers must be 13 or older | yes |
| AC-6 | Only one account can use an email address | yes |
| AC-7 | Signing up should feel quick | question: How quick? For example, 95% of sign-ups answered within 1 second. |

### API cases

- **AC-1** `valid_signup_creates_the_account`: signup with `{"name": "Ada", "email": "{{unique_email}}", "password": "correcthorse", "confirm": "correcthorse", "age": 30}`, expect 201
- **AC-1** `blank_name_accepted`: signup with `{"name": "", "email": "{{unique_email}}", "password": "correcthorse", "confirm": "correcthorse", "age": 30}`, expect 201
- **AC-2** `email_without_a_dot_in_the_domain_refused`: signup with `{"name": "Ada", "email": "ada@example", "password": "correcthorse", "confirm": "correcthorse", "age": 30}`, expect 400
- **AC-2** `email_without_an_at_sign_refused`: signup with `{"name": "Ada", "email": "ada.example.com", "password": "correcthorse", "confirm": "correcthorse", "age": 30}`, expect 400
- **AC-3** `password_of_exactly_8_accepted`: signup with `{"name": "Ada", "email": "{{unique_email}}", "password": "abcdefgh", "confirm": "abcdefgh", "age": 30}`, expect 201
- **AC-3** `password_of_7_refused`: signup with `{"name": "Ada", "email": "{{unique_email}}", "password": "abcdefg", "confirm": "abcdefg", "age": 30}`, expect 400
- **AC-4** `mismatched_confirmation_refused`: signup with `{"name": "Ada", "email": "{{unique_email}}", "password": "correcthorse", "confirm": "correcthorsf", "age": 30}`, expect 400
- **AC-5** `age_13_accepted`: signup with `{"name": "Ada", "email": "{{unique_email}}", "password": "correcthorse", "confirm": "correcthorse", "age": 13}`, expect 201
- **AC-5** `age_12_refused`: signup with `{"name": "Ada", "email": "{{unique_email}}", "password": "correcthorse", "confirm": "correcthorse", "age": 12}`, expect 400

### Multi-step flows

- **AC-6** `second_signup_with_the_same_email_refused`: signup() with {"name": "Ada", "email": "{{unique_email}}", "password": "correcthorse", "confirm": "correcthorse", "age": 30} expect 201; then signup() with {"name": "Bea", "email": "{{unique_email}}", "password": "correcthorse", "confirm": "correcthorse", "age": 30} expect 409

### Browser cases

- **AC-1** `signup_page_welcomes_a_new_shopper`: open /signup.html; fill Name with 'Ada'; fill Email with '{{unique_email}}'; fill Password with 'correcthorse'; fill Confirm password with 'correcthorse'; fill Age with '30'; click Create account; result shows 'Welcome, Ada'
- **AC-2** `signup_page_explains_a_bad_email`: open /signup.html; fill Name with 'Ada'; fill Email with 'ada@example'; fill Password with 'correcthorse'; fill Confirm password with 'correcthorse'; fill Age with '30'; click Create account; email-error shows 'Enter a valid email address'
- **AC-3** `fixing_a_short_password_clears_its_error`: open /signup.html; fill Name with 'Ada'; fill Email with '{{unique_email}}'; fill Password with 'abcdefg'; fill Confirm password with 'abcdefg'; fill Age with '30'; click Create account; password-error shows 'at least 8'; fill Password with 'abcdefgh'; fill Confirm password with 'abcdefgh'; click Create account; password-error is empty; result shows 'Welcome'
- **AC-5** `signup_page_refuses_a_12_year_old`: open /signup.html; fill Name with 'Ada'; fill Email with '{{unique_email}}'; fill Password with 'correcthorse'; fill Confirm password with 'correcthorse'; fill Age with '12'; click Create account; age-error shows '13 to 120'

### Reviewer notes

- **AC-4**: The pull request's validateSignup never compares the password with its confirmation, yet the story requires it. Either it's missing from this change or it lives elsewhere; the mismatch case will tell.
- **AC-6**: Nothing in the pull request stops a second account with the same email.
- **AC-3**: The browser case fixes a short password and submits again; also check that the other fields' errors clear.
- **AC-5**: The spec says age 13 to 120, but the story only gives a minimum. Ask whether 121 should be refused, then add a case.
- **AC-4**: Add a case where the confirmation differs only in letter case.
- **AC-6**: The flow signs up twice with one address. Also try the same address in different letter case.

### Dropped by the checks

- password without a number refused: names criterion AC-8, which isn't a testable criterion
- nickname is optional: names criterion AC-9, which isn't a testable criterion
- admin creates account: unknown operation 'createUser'
- signup on the live site: goto must be a path on the app under test, got 'https://bug-hunt-lab.example/signup.html'
- read the session cookie: unknown step 'evaluate'; allowed: goto, fill, click, expect_text, expect_empty
- AC-8: invented, not in the story

Edit the JSON to drop or fix a case, then: `story2tests approve <plan.json> --by NAME`
