# API Reference Vault

Store uploaded or collected exchange API reference material here.

Allowed:

- public API documentation
- endpoint contract notes
- rate-limit notes
- non-secret example payloads
- sanitized smoke-test notes

Not allowed:

- API keys
- secrets
- tokens
- account identifiers
- private balances
- real order payloads
- raw authenticated responses

Before implementation depends on an API behavior, promote the relevant contract
into `docs/`, `config/`, code, or tests. Files in this directory are reference
material, not executable authority by themselves.
