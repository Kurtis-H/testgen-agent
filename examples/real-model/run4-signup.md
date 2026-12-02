## story2tests report

Team on `qwen2.5-coder:14b` · 7 criteria · 4 API tests kept · **3 of 6 testable criteria covered**

### Traceability

| Criterion | From the story | Tests kept | Status |
|---|---|---|---|
| AC-1 | I can sign up with my name, a valid email address, a password and my age. | `signup_with_valid_credentials`, `signup_with_invalid_email` | covered |
| AC-2 | An email address that isn't valid is refused. | - | **gap** |
| AC-3 | The password must be at least 8 characters. | - | **gap** |
| AC-4 | The password and its confirmation must match. | `signup_with_non_matching_passwords` | covered |
| AC-5 | Shoppers must be 13 or older. | `signup_with_underage` | covered |
| AC-6 | Only one account can use an email address. | - | **gap** |
| AC-7 | Signing up should feel quick. | - | **question** |

### Questions for the product owner

- **AC-7** (Signing up should feel quick.): How long should the signup process take to feel quick?

### Needs human review

Failed every run: a bug in the API, or a wrong expectation.

| Criterion | Test | Problem |
|---|---|---|
| AC-3 | `signup_with_short_password` | errors: got {'password': 'Password must be at least 8 characters'}, expected ['Password must be at least 8 characters'] |
| AC-6 | `signup_with_existing_email` | status 201, expected 409; message: missing |

### Mutation score: 0 of 3 caught

| Mutant | Caught by |
|---|---|
| SIGNUP-1 | **survived** |
| SIGNUP-2 | **survived** |
| SIGNUP-3 | **survived** |

### Reviewer notes

- **AC-2**: No negative case for an invalid email address is provided.
- **signup_with_valid_credentials**: The case tests the minimum age (13), but the story does not specify the maximum age. The API spec specifies a maximum age of 120, which should be tested.
- **signup_with_existing_email**: The case tests the uniqueness of the email address, but the story does not specify the behavior if the email is already registered. The API spec specifies a 409 response, which is correct.

### Assertions removed

Expected text that the story, spec and test data never state. The status check stays.

- `signup_with_valid_credentials`: message = "Account created successfully"
- `signup_with_invalid_email`: errors = ["Invalid email format"]
- `signup_with_non_matching_passwords`: errors = ["Passwords do not match"]
- `signup_with_underage`: errors = ["You must be at least 13 years old"]

### Dropped

- `signup_with_invalid_email_format`: duplicate of another case
- `signup_with_valid_email`: duplicate of another case
- `signup_with_valid_password`: duplicate of another case
- `signup_with_matching_passwords`: duplicate of another case
- `signup_with_valid_age`: duplicate of another case
- `signup_with_unique_email`: duplicate of another case

