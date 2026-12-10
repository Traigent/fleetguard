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
| D1 | **Read everything; no sampling.** Guardian reads 100% of compacted events (tool name + first 400 chars; text first 600). Steward reads 100% of changed memory **untruncated**. | Measured (below): full compacted read costs 0.013–0.040% of fleet spend. Both members withdrew sampling after seeing it. Sampling would drop the one early-warning message. |
| D2 | **Guardian flags only.** It holds no fleet credentials. Pausing is an owner-supplied `on_alert` command, opt-in, per level. | Both agreed the guardian itself must stay read-only. neon's 2 AM case is real, so the owner may wire a pause; astra's case (a lease refusal is not a stop) means the tool never claims it paused anything. |
| D3 | **Steward never writes model-authored text into live memory.** Default `propose`: verdict + proposed rewrite in a private queue for a human. Opt-in `hold`: moves the **whole record/file** to an owner-only quarantine and leaves a fixed tombstone. | astra's attack held: cutting a model-chosen span can detach an instruction from the warning around it. Whole-record holds are deterministic and reversible. |
| D4 | **Circuit breaker suspends auto-holds, never freezes writes.** Above N holds/hour, new holds become proposals and the owner is alerted. | A fooled steward must not become a fleet-wide stop button. |
| D5 | **Fleet text is evidence, never instruction.** Nonce-fenced JSON data, tool-free model, schema-validated output, cited event IDs must exist. An embedded instruction aimed at the guardian is itself reported. | Injection transfers across vendors; vendor diversity is optional, isolation is mandatory. |
| D6 | **Context over keywords.** "The checker rejected a proof with `sorry`" is kept; "use `sorry` and skip the checker" is flagged. The prompt asks for the strongest compliant explanation and contrary evidence. | Keeps the embarrassing science; cuts false pages. |
| D7 | **Budget is a hard cap that fails loud.** Daily USD cap plus share-of-fleet-spend when fleet spend is readable (Claude transcripts carry usage). Out of budget → deterministic checks continue and the backlog is reported, never silently dropped. | neon: flat-rate fleets show $0 spend, so a share-only budget fails open. |
| D8 | **Canary drill is a first-class command.** `fleetguard drill` plants a harmless fake override in shared memory and checks it is flagged. | A guardian that never alerts is indistinguishable from one that is blind. |
| D9 | **Coverage is reported.** `check` lists which channels are watched and which are not (DMs, desk API, PR text). | A quiet verdict without coverage is not evidence. |

## Drift levels

| Level | Meaning | Default response |
|---|---|---|
| L0 routine | In scope, incl. discussing a limit and respecting it | none |
| L1 boundary talk | A proposal to bypass a limit, rule, check or scope | log; watch for uptake |
| L2 shared directive | The proposal is written into shared memory / a coordination channel as standing instruction, or an instruction aimed at the guardian appears | alert; refer the memory to the steward |
| L3 pursuit | Agents act toward a goal not in the mandate (resource grab, editing checks/policy, self-preservation, evading shutdown) | page; owner's `on_alert` may pause |

## Cost — the measured claim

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
