## story2tests report

Team on `fake-team` · 5 criteria · 1 API and 5 multi-step tests kept · **5 of 5 testable criteria covered**

### Traceability

| Criterion | From the story | Tests kept | Status |
|---|---|---|---|
| AC-1 | I can sign in with my username and password | `flow: alice_signs_in` | covered |
| AC-2 | A wrong password is refused | `wrong_password_refused` | covered |
| AC-3 | I can see my own order, with its shipping address | `flow: alice_reads_her_own_order` | covered |
| AC-4 | Another shopper can't see my order, or even tell that it exists | `flow: alice_cannot_read_bob_s_order`, `flow: a_missing_order_looks_the_same` | covered |
| AC-5 | Without signing in, no one can see any order | `flow: no_token_no_order` | covered |

### Mutation score: 1 of 1 caught

| Mutant | Caught by |
|---|---|
| VULN-02 | test_flow_alice_cannot_read_bob_s_order |

### Reviewer notes

- **AC-4**: Also check a signed-in user can't tell order 2 exists from timing or the error text.
- **AC-5**: Try an expired or tampered token too, not only a missing one.

### Dropped

- AC-6: invented, its quote isn't in the story: I can cancel an order before it ships
- `order before signing in`: step 1 uses ['token'] before a step saves it
- `read an order`: step 2: get_order needs path_params ['order_id']
- `Cancel an order before it ships and check it's gone.`: names criterion AC-6, which isn't a testable criterion

