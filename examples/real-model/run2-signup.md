## story2tests report

Team on `qwen2.5-coder:14b` · 7 criteria · 1 API and 0 multi-step tests kept · **1 of 6 testable criteria covered**

### Traceability

| Criterion | From the story | Tests kept | Status |
|---|---|---|---|
| AC-1 | I can sign up with my name, a valid email address, a password and my age. | - | **gap** |
| AC-2 | An email address that isn't valid is refused. | - | **gap** |
| AC-3 | The password must be at least 8 characters. | - | **gap** |
| AC-4 | The password and its confirmation must match. | `signup_with_non_matching_passwords` | covered |
| AC-5 | Shoppers must be 13 or older. | - | **gap** |
| AC-6 | Only one account can use an email address. | - | **gap** |
| AC-7 | Signing up should feel quick. | - | **question** |

### Questions for the product owner

- **AC-7** (Signing up should feel quick.): What is the acceptable time frame for the signup process to feel quick?

### Needs human review

Failed every run: a bug in the API, or a wrong expectation.

| Criterion | Test | Problem |
|---|---|---|
| AC-1 | `signup_with_valid_credentials` | message: missing |
| AC-1 | `signup_with_invalid_email` | errors: got {'email': 'Enter a valid email address'}, expected {'email': 'Invalid email format'} |
| AC-3 | `signup_with_short_password` | status 201, expected 400; errors: missing |
| AC-5 | `signup_with_age_below_13` | errors: got {'age': 'Age must be a whole number from 13 to 120'}, expected {'age': 'Age must be at least 13'} |
| AC-6 | `flow: signup_with_existing_email` | step 1 (signup): message: got missing, expected 'Account created successfully' |

### Mutation score: 0 of 3 caught

| Mutant | Caught by |
|---|---|
| SIGNUP-1 | **survived** |
| SIGNUP-2 | **survived** |
| SIGNUP-3 | **survived** |

### Reviewer notes

- **AC-2**: No negative case for an invalid email address is provided.
- **AC-5**: No case for an age above 120 is provided.
- **signup_with_existing_email**: The flow should be ['signup -> 201', 'signup with same email -> 409'] to clearly indicate the second signup attempt.

### Dropped

- `signup_with_invalid_email_format`: duplicate of another case
- `signup_with_valid_email_format`: duplicate of another case
- `signup_with_valid_password_length`: duplicate of another case
- `signup_with_matching_passwords`: duplicate of another case
- `signup_with_age_13`: duplicate of another case

