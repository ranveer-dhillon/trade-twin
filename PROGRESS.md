# Progress

Repository: https://github.com/ranveer-dhillon/trade-twin, branch `main`. Commit and push after each big change.

For whoever picks this up next. Decisions are in `DECISIONS.md`, contracts in `docs/ARCHITECTURE.md`.

## Upgrade (started 2026-12-29)

| Phase | Task | Status |
|---|---|---|
| 1a | Audit, `AUDIT.md` | Done |
| 1b | Architecture: data models, API contracts, file ownership | In progress |
| 1c | Design tokens and core components | Not started |
| 2 | Data | Not started |
| 2 | Multi-ticker and charts | Not started |
| 2 | Scanner | Not started |
| 2 | Trading workflow | Not started |
| 2 | Research | Not started |
| 2 | Backtester and replay | Not started |
| 2 | Usability | Not started |
| 2 | Home network mode | Not started |
| 3 | QA: every flow, screenshots at 390 and 1440 px in both themes | Not started |
| 3 | Review: calculations, look-ahead, security, placeholders | Not started |
| 3 | Fixes and re-check | Not started |

## Earlier work
Milestones 1 (data and charts) and 2 (watchlist, fundamentals, screener) and a home page are built and tested.

## Queued after the upgrade: agent monitor
Requested 2026-12-29, in the user's words: "Once this is done, create a "Jarvis" from iron man type interface program where
I can see what each agent and sub agents are working on and any important details".
- Start only when Phase 3 above is finished.
- A separate program from Swingdesk, so Swingdesk's "calm, no glows" design rules do not apply to it.
- Show real agent activity only. Settle first where that activity can be read from: agents in a cloud session do not
  write anything to the user's PC.
