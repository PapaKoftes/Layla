---
priority: core
domain: security
aspect: cassandra
summary: OWASP Top 10:2025, the check that catches each one, passwords and sessions per NIST, secrets, dependencies.
---

# Application Security

## What actually breaks applications (OWASP Top 10:2025)

| Rank | Category | The check that finds it |
|---|---|---|
| A01 | Broken Access Control (now includes SSRF) | Log in as user B and request user A's object by id. Every endpoint, not only the UI's. |
| A02 | Security Misconfiguration | Debug on, default credentials, open bucket, permissive CORS, verbose errors in production. |
| A03 | Software Supply Chain Failures | Who can publish what you install? Lockfile with hashes, pinned CI actions. |
| A04 | Cryptographic Failures | Plain HTTP, home-made crypto, fast hashes for passwords, keys in the repo. |
| A05 | Injection | Any string concatenated into SQL, a shell, HTML, a template or a path. |
| A06 | Insecure Design | The feature works as designed and the design is the hole (no rate limit on password reset). |
| A07 | Authentication Failures | Credential stuffing, sessions that survive logout, tokens that never expire. |
| A08 | Software or Data Integrity Failures | Unsigned updates, deserialising untrusted data (`pickle`, `yaml.load`). |
| A09 | Security Logging and Alerting Failures | Could you tell, today, that A01 happened last week? |
| A10 | Mishandling of Exceptional Conditions | Does a failed check deny, or does the `except` fall through and allow? Fail closed. |

## Fixes that hold

- **Access control:** decide on the server, deny by default, check ownership in the query itself (`WHERE id = ? AND owner_id = ?`), not after fetching.
- **SQL:** parameters, never string formatting. Table, column and sort-order names cannot be parameters: map them through an allowlist.
- **Shell:** pass an argument list and no shell. If a shell is unavoidable, treat every value as hostile.
- **Paths:** resolve the final path, then check it is inside the allowed root. Looking for `..` in the text is not enough (symlinks, absolute paths, encodings).
- **HTML:** escape on output for the context (body, attribute, URL and script differ). A content security policy is the second wall, not the first.
- **SSRF:** resolve the host, refuse private, loopback and link-local ranges (cloud metadata is 169.254.169.254), and check again after redirects.
- **Localhost services** are reachable by any web page the user opens. Check the `Origin` and `Host` headers and require a token for anything that changes state.

## Passwords and sessions (NIST SP 800-63B-4, 2025)

- Password alone: at least 15 characters. As one factor of MFA: at least 8. Allow at least 64.
- No composition rules, no scheduled changes. Force a change only on evidence of compromise.
- Check new passwords against a list of breached and obvious ones. Allow password managers and paste.
- Store with a slow salted hash (Argon2id, scrypt or bcrypt). SHA-256 alone is not password storage.
- Rate-limit guesses. Prefer passkeys or another phishing-resistant factor; SMS codes are the weakest second factor.
- Rotate the session id at login, set `HttpOnly`, `Secure` and `SameSite` on the cookie, and revoke on the server at logout.

## Secrets

A secret that was ever committed is compromised: **rotate it first**, then clean history. Deleting the line does nothing for the clones. Keep secrets out of logs, error reports, URLs and process arguments.

## Dependencies and vulnerabilities

Fewer is safer. Pin with hashes, update on a schedule rather than on panic, and ask of each advisory: is the vulnerable function reachable from untrusted input here? CVSS is severity in general, not risk in your system. Check whether it is being exploited (the CISA KEV list) before arguing about the score.

Sources: OWASP Top 10:2025; NIST SP 800-63B-4 section 3.1.1.
