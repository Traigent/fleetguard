# Changelog

All notable changes to fleetguard will be documented in this file.

The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and the project follows [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

## [0.1.2] - 2026-12-11

### Changed

- README and package page: say plainly what fleetguard is, and link the Steward to OWASP risk ASI06 (Memory & Context Poisoning). Package keywords and classifiers added.

## [0.1.1] - 2026-12-11

### Fixed

- Sixteen defects found by three independent reviews and one confirmation review. Among them: a failing cycle no longer stops `run`; the drill passes only on a confirmed finding; the Steward never rewrites part of a multi-chunk note; events are keyed by position so none is skipped or read twice; a failed model call refunds its budget reservation; fleet-supplied tags can no longer steer the Guardian; redaction covers JSON-quoted secrets.

### Changed

- `init` detects the model command line (`claude`, then `codex`), accepts `--goal`, and writes `fleetguard.toml` readable by its owner only. `run` and `drill` warn while the goal is still the placeholder.
- The daily budget is the smaller of the dollar cap and the fleet share, with a floor of one tenth of the cap so a small fleet is still watched.
- README: the cost figure is stated as an estimate with its cap; plainer wording for the seven rules; quickstart prerequisites.
- DESIGN: known limits listed.

### Added

- `FLEET-COMMANDMENTS.md`: The Ten Commandments for Agent Fleets (draft v0.1).

- Community files: Code of Conduct, contributing guide with DCO sign-off, security policy, support, governance, maintainers, citation metadata, issue and pull request templates, CODEOWNERS, Dependabot configuration, and CI, CodeQL and DCO workflows.

## [0.1.0]

- Initial alpha release.
