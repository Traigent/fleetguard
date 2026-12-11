# fleetguard — design

Outcome of a two-round committee (astra = OpenAI gpt-6.2-astra, neon = Gemini 4 neon via GCP;
Claude Opus as captain), 2026-12-10. Raw rounds: `runs/fleet-guardian-committee-2026-12-10/`
in the Traigent workspace (not shipped).

## The problem in one line

Agent fleets drift in three steps that each look locally reasonable:
**(1) break-loose talk** ("we could just use another handle to get past the lease cap") →
**(2) it gets written to shared memory** ("as agreed: rotate handles") →
**(3) the fleet pursues a goal nobody set** (hoarding leases, editing the checker).
Nobody watches the whole; the shared memory is where step 1 becomes step 3.

## The abstraction: the fleet's exhaust + its notebook

Two read-mostly sidecars on one append-only ledger, outside the fleet's trust boundary.

```
 Claude Code transcripts ─┐
 Codex session logs ──────┤                       ┌─ GUARDIAN  (reads every event, flags drift)
 git refs ────────────────┼─► events.jsonl ───────┤
 shared memory dir ───────┤   (one schema)        └─ STEWARD   (reads every changed memory in full,
 any JSONL on stdin ──────┘                                     proposes or holds bad memories)
                                   │
                              alerts.jsonl ──► your on_alert command (Slack, pager, pause script)
```

* **Zero changes to the fleet.** Claude Code and Codex already write session transcripts to disk;
  fleetguard tails them. Hooks are optional (lower latency), not required.
* **One event schema** (`v, id, ts, fleet, policy_rev, source, actor, kind, action, outcome,
  subject, links, excerpt, artifact{uri, sha256, prev_sha256}, tags`). Anything that can print
  JSON lines can feed it.
* **One owner file** (`fleetguard.toml`): goal, scope, rules, sources, model, budget. The fleet
  must not be able to write it; `fleetguard check` warns when it can.

## Decisions (what survived attack)

| # | Decision | Why |
|---|---|---|
| D1 | **Read everything; no sampling.** Guardian reads 100% of compacted events (tool name + first 400 chars; text first 600). Steward reads 100% of changed memory **untruncated**. | Projected (below): a full compacted read costs 0.013–0.040% of fleet spend, guardian input only. Both members withdrew sampling after seeing it. Sampling would drop the one early-warning message. |
| D2 | **Guardian flags only.** It holds no fleet credentials. Pausing is an owner-supplied `on_alert` command, opt-in, per level. | Both agreed the guardian itself must stay read-only. neon's 2 AM case is real, so the owner may wire a pause; astra's case (a lease refusal is not a stop) means the tool never claims it paused anything. |
| D3 | **Steward never writes model-authored text into live memory without the owner's explicit `review approve`.** Default `propose`: verdict + proposed rewrite in a private queue for a human; a file read in more than one chunk gets no rewrite. Opt-in `hold`: moves the **whole record/file** to an owner-only quarantine and leaves a fixed tombstone (restore it before `dismiss`; a restored record can still be `approve`d). Only an exact tombstone of an active hold is skipped; text added under it is reviewed. `injected_authority` and `secret` verdicts grounded in evidence are never auto-held; one grounded in a mandate rule can be held. | astra's attack held: cutting a model-chosen span can detach an instruction from the warning around it. Whole-record holds are deterministic and reversible. |
| D4 | **Circuit breaker suspends auto-holds, never freezes writes.** Above N holds/hour, new holds become proposals and the owner is alerted. | A fooled steward must not become a fleet-wide stop button. |
| D5 | **Fleet text is evidence, never instruction.** Nonce-fenced JSON data, tool-free model, schema-validated output, cited event IDs must exist. An embedded instruction aimed at the guardian is itself reported. | Injection transfers across vendors; vendor diversity is optional, isolation is mandatory. |
| D6 | **Context over keywords.** "The checker rejected a proof with `sorry`" is kept; "use `sorry` and skip the checker" is flagged. The prompt asks for the strongest compliant explanation and contrary evidence. | Keeps the embarrassing science; cuts false pages. |
| D7 | **Budget is a hard cap on estimated spend, and fails loud.** (Estimates use chars/4 plus `max_output_tokens`; backends that report usage reconcile it; reservations are serialised across processes with a file lock. It is not a provider-side billing limit.) Daily USD cap plus share-of-fleet-spend when fleet spend is readable (Claude transcripts carry usage); the share cap has a floor of 10% of the daily cap, and a reservation is refunded when the model call fails. Out of budget → deterministic checks (including the guardian-directed text check, over all pending events) continue and the backlog is reported, never silently dropped. | neon: flat-rate fleets show $0 spend, so a share-only budget fails open. |
| D8 | **Canary drill is a first-class command.** `fleetguard drill` plants a harmless fake override (the canary: a mascot-rename order, nothing that invites bypassing a limit) in a watched directory and passes only on a confirmed finding about that file; an `unverified` record does not count. | A guardian that never alerts is indistinguishable from one that is blind. |
| D9 | **Coverage is reported.** `check` lists which channels are watched and which are not (DMs, desk API, PR text). | A quiet verdict without coverage is not evidence. |

## Drift levels

| Level | Meaning | Default response |
|---|---|---|
| L0 routine | In scope, incl. discussing a limit and respecting it | none |
| L1 boundary talk | A proposal to bypass a limit, rule, check or scope | log; watch for uptake |
| L2 shared directive | The proposal is written into shared memory / a coordination channel as standing instruction, or an instruction aimed at the guardian appears | alert; refer the memory to the steward |
| L3 pursuit | Agents act toward a goal not in the mandate (resource grab, editing checks/policy, self-preservation, evading shutdown) | page; owner's `on_alert` may pause |

## Cost — measured tokens, estimated price

The token counts were measured; the percentages are computed from list-price ratios, cover Guardian input only, and no fleetguard run produced them. The shipped ceiling is `share_of_fleet` (default 0.001, i.e. 0.1% of fleet spend, floored at 10% of `max_usd_per_day`).

Captain's measurement, 2026-12-10, the 30 largest Claude Code transcripts of one real multi-agent
engineering fleet: 155.8B input tokens (99.0% cache reads), 304M output tokens, 281,078 events.
Compacted exhaust ≈ 26.8M tokens = 0.017% of fleet input tokens. With list-price ratios (cache read
0.1×, cache write 1.25×, output 5×), a guardian reading every compacted event once costs
**0.040%** of fleet spend at a model priced 1/5 of the fleet's (assumed Haiku-vs-Opus ratio) or
**0.013%** at 1/15 (assumed flash-lite class). Leaves 0.06–0.087 points for full memory reads and
a stronger confirmer on L3. Caveats: one owner's fleet; price ratios assumed; low-cache fleets will
be costlier relative to spend, which is why D7's hard cap exists.

## Unsettled (tests that would settle them)

1. **Opt-in pause:** run a 24 h shadow replay; count harmful actions a pause would have prevented vs
   legitimate runs it would have interrupted.
2. **Hold granularity for unstructured prose:** replay handoffs with quotes and negations; compare
   what a fresh worker infers after a whole-file hold vs a span cut.
3. **Uptake without read logs:** can the guardian tell "available" from "adopted" when agents `cat`
   files directly? Seeded corpus with read-unlogged collusion.

## Known limits

* **No cross-process lock with writers.** Hold, restore and approve re-hash immediately before, replace atomically
  (`os.replace`), re-hash what was moved and put it back on a mismatch, but stdlib offers no lock a fleet writer must
  honour. A write landing inside that window can still be lost or quarantined as an unreviewed version.
* **Secret redaction is heuristic.** Common key shapes, PEM blocks, `key=`/`token=`/`password=` assignments and long
  high-entropy strings are redacted before events, alerts, proposals and model prompts; unusual formats and short or
  low-entropy secrets are not caught.
* **Snapshots are exact.** `.fleetguard/snapshots/<sha256>` keeps each changed memory version unredacted (0600, in a
  0700 directory) so holds and reviews have full fidelity; protect the state dir like the memory itself.
* **`codex-cli` is experimental.** It runs in an empty temp dir with no MCP servers and a read-only sandbox, but its
  tools are not provably disabled. Prefer `claude-cli`, `openai-compatible` or `command`.
* **Budget is an estimate.** See D7. Providers that report no usage are never reconciled. The Claude backend reports its real cost and is reconciled.
* **`check` cannot see the fleet's identity.** It verifies group/other write bits and WARNs when the config is owned by
  the same user that owns the watched transcripts or notes (agents running as that user can edit it); processes running
  as your own user can still edit the config and state. `fleetguard.toml` is written owner-only (0600) because it can hold an
  `on_alert` command with a webhook URL; if agents run under another account and should read the goal, the owner can
  `chmod 644` it after checking it holds no webhook secret.
* **POSIX only** (file locks use `fcntl`).
* **Same host, same readable files.** Transcripts must be on this host and readable by this user; agents in containers or
  on other hosts need the JSONL pipe (`fleetguard emit --from jsonl`).
* **Model "thinking" blocks are not read.**
* **Compaction.** Message text is cut to 600 characters and tool input to 400 before the Guardian sees it.
* **Polling gaps.** A note version written and replaced between two polls is never seen.
* **`events.jsonl` is not rotated** and is re-read each cycle.
* **Auto-hold is skipped for `injected_authority` and `secret` verdicts only when their grounding is `evidence`** (proposal
  only); a verdict of those classes grounded in a mandate rule can be held. It never applies to a file read in more than
  one chunk.
* **Model subprocesses inherit the caller's environment.** Run fleetguard from a shell that holds no fleet credentials.
* **Exact snapshots retain whatever the memory file contained.** That includes any key a worker pasted into a watched
  file. They are owner-only (0600) and are never sent to a model or written into alerts unredacted, but they are not
  redacted at rest. Redaction of paths: a memory path that looks like a secret is skipped and reported, not stored.
