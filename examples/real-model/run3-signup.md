## story2tests report

Team on `qwen2.5-coder:14b` · 7 criteria · 4 API and 0 multi-step tests kept · **3 of 6 testable criteria covered**

### Traceability

| Criterion | From the story | Tests kept | Status |
|---|---|---|---|
| AC-1 | I can sign up with my name, a valid email address, a password and my age. | `signup_with_valid_credentials`, `signup_with_invalid_email` | covered |
| AC-2 | An email address that isn't valid is refused. | - | **gap** |
| AC-3 | The password must be at least 8 characters. | - | **gap** |
| AC-4 | The password and its confirmation must match. | `signup_with_non_matching_passwords` | covered |
| AC-5 | Shoppers must be 13 or older. | `signup_with_age_below_13` | covered |
| AC-6 | Only one account can use an email address. | - | **gap** |
| AC-7 | Signing up should feel quick. | - | **question** |

### Questions for the product owner

- **AC-7** (Signing up should feel quick.): What is the maximum acceptable time for signing up?

### Needs human review

Failed every run: a bug in the API, or a wrong expectation.

| Criterion | Test | Problem |
|---|---|---|
| AC-3 | `signup_with_short_password` | status 201, expected 400; errors: missing |
| AC-6 | `flow: signup_with_existing_email` | step 2 (signup): message: got missing, expected 'Email already registered' |

### Mutation score: 0 of 3 caught

| Mutant | Caught by |
|---|---|
| SIGNUP-1 | **survived** |
| SIGNUP-2 | **survived** |
| SIGNUP-3 | **survived** |

### Assertions removed

Expected text that the story, spec and test data never state. The status check stays.

- `signup_with_valid_credentials`: message = "Account created successfully"
- `signup_with_invalid_email`: errors = {"email": "Invalid email format"}
- `signup_with_invalid_email_format`: errors = {"email": "Invalid email format"}
- `signup_with_valid_email`: message = "Account created successfully"
- `signup_with_valid_password`: message = "Account created successfully"
- `signup_with_non_matching_passwords`: errors = {"confirm": "Passwords do not match"}
- `signup_with_matching_passwords`: message = "Account created successfully"
- `signup_with_age_below_13`: errors = {"age": "Age must be between 13 and 120"}
- `signup_with_age_13`: message = "Account created successfully"
- `signup_with_existing_email`: message = "Account created successfully"
- `signup_with_valid_credentials`: message = "Account created successfully"
- `signup_with_invalid_email`: errors = {"email": "Invalid email format"}
- `signup_with_invalid_email_format`: errors = {"email": "Invalid email format"}
- `signup_with_valid_email`: message = "Account created successfully"
- `signup_with_valid_password`: message = "Account created successfully"
- `signup_with_non_matching_passwords`: errors = {"confirm": "Passwords do not match"}
- `signup_with_matching_passwords`: message = "Account created successfully"
- `signup_with_age_below_13`: errors = {"age": "Age must be between 13 and 120"}
- `signup_with_age_13`: message = "Account created successfully"

### Dropped

- `signup_with_invalid_email_format`: duplicate of another case
- `signup_with_valid_email`: duplicate of another case
- `signup_with_valid_password`: duplicate of another case
- `signup_with_matching_passwords`: duplicate of another case
- `signup_with_age_13`: duplicate of another case

