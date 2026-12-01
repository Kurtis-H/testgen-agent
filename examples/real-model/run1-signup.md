## story2tests report

Team on `qwen2.5-coder:14b` · 7 criteria · 0 API tests kept · **0 of 6 testable criteria covered**

### Traceability

| Criterion | From the story | Tests kept | Status |
|---|---|---|---|
| AC-1 | I can sign up with my name, a valid email address, a password and my age. | - | **gap** |
| AC-2 | An email address that isn't valid is refused. | - | **gap** |
| AC-3 | The password must be at least 8 characters. | - | **gap** |
| AC-4 | The password and its confirmation must match. | - | **gap** |
| AC-5 | Shoppers must be 13 or older. | - | **gap** |
| AC-6 | Only one account can use an email address. | - | **gap** |
| AC-7 | Signing up should feel quick. | - | **question** |

### Questions for the product owner

- **AC-7** (Signing up should feel quick.): What is the acceptable time frame for signing up to feel quick?

### Reviewer notes

- **AC-2**: No negative case for invalid email address is provided.
- **AC-3**: No negative case for password less than 8 characters is provided.
- **AC-4**: No negative case for mismatched passwords is provided.
- **AC-5**: No negative case for age less than 13 is provided.
- **AC-6**: No negative case for duplicate email address is provided.
- **signup**: The API spec allows age up to 120, but the story specifies shoppers must be 13 or older. This is a discrepancy.
- **Cases**: No test cases are provided.

### Dropped

- `signup_with_valid_credentials`: unknown operation None
- `signup_with_invalid_email`: unknown operation None
- `signup_with_invalid_email_format`: unknown operation None
- `signup_with_valid_email`: unknown operation None
- `signup_with_short_password`: unknown operation None
- `signup_with_valid_password`: unknown operation None
- `signup_with_non_matching_passwords`: unknown operation None
- `signup_with_matching_passwords`: unknown operation None
- `signup_with_age_below_13`: unknown operation None
- `signup_with_age_13`: unknown operation None
- `signup_with_existing_email`: unknown operation None
- `signup_with_unique_email`: unknown operation None

