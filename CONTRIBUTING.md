# Contributing to fleetguard

Thank you for your interest in improving fleetguard, the guardian and memory steward for agent fleets. This repository contains the Python package, its prompts, the tests and the design notes. By taking part you agree to the [Code of Conduct](CODE_OF_CONDUCT.md).

## Before you start

- Questions and bug reports: see [SUPPORT.md](SUPPORT.md). Security issues go through [SECURITY.md](SECURITY.md), never a public issue.
- For anything larger than a fix, open an issue first so a maintainer can say whether it fits.
- How decisions are made: [GOVERNANCE.md](GOVERNANCE.md).

## Licence and sign-off

Contributions are accepted under the repository licence, MIT (`LICENSE`). There is no contributor license agreement. Instead, every commit must carry a `Signed-off-by: Your Name <you@example.com>` line, which certifies the [Developer Certificate of Origin](DCO). Add it with `git commit -s`.

Use your real name; anonymous sign-offs are not accepted. The email must match the commit author. If a sign-off is missing, fix the last commit with `git commit --amend -s`, or several commits with `git rebase --signoff origin/main`, then force-push your branch. A check on every pull request, except pull requests opened by bots such as Dependabot, lists any non-merge commit that lacks one.

## Development setup

You need Python 3.11 or newer. CI uses Python 3.12 and installs the package in editable mode with the `test` extra. From the repository root:

```bash
python -m venv .venv
source .venv/bin/activate
python -m pip install -e ".[test]"
```

The package has no runtime dependencies.

## Running the checks

Run what is relevant to your change before opening a pull request. CI runs the Python tests and CodeQL.

| Area | Command |
|------|---------|
| Python tests (CI) | `pytest -q tests` |

## Pull requests

- **One topic per pull request.** Keep the diff reviewable.
- **Tests for behaviour changes.** A bug fix includes a test that fails without the fix.
- **Changelog.** Add an entry under `[Unreleased]` in [CHANGELOG.md](CHANGELOG.md).
- **Documentation.** Update the README or DESIGN.md when behaviour changes.
- **Do not include secrets, credentials or customer data** in examples, tests or fixtures.
- Fill in the [pull request template](.github/PULL_REQUEST_TEMPLATE.md). A maintainer is requested for review automatically ([CODEOWNERS](.github/CODEOWNERS)).
- Open the pull request when the change is complete and the checks above pass locally.

### Commit messages

Follow the repository history: [Conventional Commits](https://www.conventionalcommits.org/), for example `feat: ...`, `fix: ...`, `docs: ...`, `refactor: ...`, `ci: ...`, with an optional scope such as `fix(steward): ...`. Write the subject in the imperative and say why in the body when it is not obvious.
