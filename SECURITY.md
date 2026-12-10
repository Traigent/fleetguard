# Security Policy

## Scope

This policy covers everything in this repository:

- the `fleetguard` Python package and command-line tool (`fleetguard/`);
- the guardian and steward prompts (`fleetguard/prompts/`);
- the documentation and the CI configuration.

Examples of issues in scope: unsafe file access or path handling in a source reader, a redaction gap that lets a secret reach a model call or a log, a quarantine or approval step that can be bypassed, or a crash or hang on crafted input.

## Reporting a vulnerability

**Do not report security vulnerabilities through public GitHub issues.**

1. **Preferred:** use GitHub private vulnerability reporting: <https://github.com/Traigent/fleetguard/security/advisories/new>.
2. **Alternatively:** email [security@traigent.ai](mailto:security@traigent.ai).

Please include:

- a description of the vulnerability and where it is (file, command, or page);
- steps to reproduce, ideally a minimal input or command;
- the potential impact;
- the version or commit you tested;
- a suggested fix, if you have one.

Do not include real secrets or customer data in a report or in example files.

We will acknowledge receipt within 48 hours and provide a detailed response within 7 days.

## Supported versions

| Version | Status |
|---------|--------|
| 0.1.x | Supported |
| Below 0.1 | Not supported |

## Disclosure

We follow coordinated disclosure. We will work with you on a fix and a timeline, publish an advisory when a fix is available, and credit you in the advisory if you want to be credited. Please give us a reasonable chance to fix the issue before you disclose it publicly.
