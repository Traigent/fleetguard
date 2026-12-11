# Changelog

All notable changes to fleetguard will be documented in this file.

The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and the project follows [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

## [0.1.3] - 2026-12-12

### Added

- `fleetguard init --watch DIR` (repeatable): read only the Claude Code sessions started in DIR, plus folders whose name starts with it (for example sibling worktrees). `glob` in `[sources.claude_code]` and `[sources.codex]` may now be a list.
- `fleetguard check` warns when a Claude Code or Codex source uses the catch-all `**` glob (every session on the host), and when an enabled source matches no files.
- An `ungrounded_finding` info alert, so a Guardian finding whose rule quote matches no mandate entry is recorded instead of silently dropped.

### Fixed

- The Guardian no longer rejects a finding that cites an event from an earlier cycle together with one from the current batch.
- In propose mode the alert now says the Steward recommends a hold that was not applied, and names the proposal; only a real hold says "held".
- On a machine with only `codex`, `init` no longer writes `model = "haiku"`; an empty model leaves the choice to Codex.
- The Claude backend now reads the real cost Claude reports, so the daily budget uses actual spend, not an estimate.
- `drill` no longer fires your `on_alert` commands, reviews only its own canary, and leaves incidents, cursors and the pending backlog as it found them.
- The Claude backend no longer loads your own Claude settings or CLAUDE.md into fleetguard's model calls.
- A single state lock stops `drill` from overwriting what a concurrent `run`, `emit` or `review` writes; `drill` now says to try again if a cycle is in progress.
- Rule quotes are matched ignoring case and punctuation, as the Steward already did.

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
