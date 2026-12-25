# Security Policy

## Supported Versions
| Version | Supported |
| --- | --- |
| `0.1.x` (`mvp-level-1`) | Yes |

## Reporting a Vulnerability
Please **do not** open a public GitHub issue for security vulnerabilities.

Instead, report suspected vulnerabilities privately via GitHub Security Advisories on `Amoghhosamane/InferenceOS` (or email the maintainer listed on the GitHub profile). Include:
- Affected version / branch and file path
- Steps to reproduce or minimal proof of concept
- Potential impact (secret exposure, auth bypass, free-tier guard bypass, etc.)

We aim to acknowledge reports within 72 hours and publish a fix or mitigation guidance promptly.

## Security Design Notes
- Default gateway binds to `127.0.0.1:8787` (never `0.0.0.0`).
- Cloud API keys are referenced by environment variable name only — never stored in `inferenceos.yaml`, SQLite traces, or frontend bundles.
- Optional `GATEWAY_API_KEY` enables constant-time Bearer token verification (`hmac.compare_digest`).
- `free_only: true` fails closed for paid and unknown-pricing backends.
