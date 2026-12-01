# Orders are private

As a shopper, I want my orders to be private, so that no one else can see my address.

## Acceptance criteria

- I can sign in with my username and password.
- A wrong password is refused.
- I can see my own order, with its shipping address.
- Another shopper can't see my order, or even tell that it exists.
- Without signing in, no one can see any order.

## Test data

- Shopper alice, password alice123, owns order 1 (shipping address 123 Alice Lane, Springfield).
- Shopper bob, password bob123, owns order 2 (shipping address 456 Bob Street, Shelbyville).
- Order 999 doesn't exist.
