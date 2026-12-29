# Progress

Repository: https://github.com/ranveer-dhillon/trade-twin, branch `main`. Commit and push after each big change.

For whoever picks this up next. Decisions are in `DECISIONS.md`, contracts in `docs/ARCHITECTURE.md`.

## Upgrade (started 2026-12-29)

| Phase | Task | Status |
|---|---|---|
| 1a | Audit, `AUDIT.md` | Done |
| 1b | Architecture: data models, API contracts, file ownership | Done |
| 1c | Design tokens and core components | Done |
| 2 | Data | Done |
| 2 | Multi-ticker and charts | Done |
| 2 | Scanner | Done |
| 2 | Trading workflow | Done |
| 2 | Research | Done |
| 2 | Backtester and replay | Done |
| 2 | Usability | Done |
| 2 | Home network mode | Done |
| 3 | QA: every flow, screenshots at 390 and 1440 px in both themes | Done |
| 3 | Review: calculations, look-ahead, security, placeholders | Done |
| 3 | Fixes and re-check | In progress: security and calculation findings fixed, QA findings open |

## Earlier work
Milestones 1 (data and charts) and 2 (watchlist, fundamentals, screener) and a home page are built and tested.

## Findings to keep
- Backtests with more signals than slots depend heavily on which signals are picked. Checked 2026-12-29 by shuffling the
  order 30 times (2022-11 to 2026-12, default settings, total return): S&P pullback 168% by rule, 7% typical, range -29% to
  81%, buy and hold 120%. None of the four default runs beats buy and hold on its typical result. The setups are unproven.

## Queued after the upgrade: agent monitor
Requested 2026-12-29, in the user's words: "Once this is done, create a "Jarvis" from iron man type interface program where
I can see what each agent and sub agents are working on and any important details".
- Start only when Phase 3 above is finished.
- A separate program from Swingdesk, so Swingdesk's "calm, no glows" design rules do not apply to it.
- Show real agent activity only. Settle first where that activity can be read from: agents in a cloud session do not
  write anything to the user's PC.
