# Jarvis

Shows what each Claude Code agent and subagent on this computer is doing. Free, needs only Python 3.9 or newer, and
nothing to install. It is separate from Swingdesk and either works without the other.

Start it from this folder, then leave the window open:

    python jarvis.py

It opens your browser at a private link, which is also printed in the window and changes at each start. If you open the
address yourself, use the whole link. Press Ctrl+C to stop.

## What it shows
- Your last request, and every agent with its status, what it is doing now and how long it has worked.
- The selected agent's report, latest steps, files changed and instructions.
- Important events: agents starting, reports, git commits and pushes, failed steps, and questions waiting for you.
- **Voice** reads out when an agent starts, finishes or needs you. It uses only voices installed on this computer.

## Statuses
- **Working**: something was recorded in the last two minutes.
- **Needs you**: Claude asked a question and is waiting for the answer.
- **Waiting**: the lead is waiting for its agents.
- **Quiet**: nothing recorded for two minutes. The agent may be on a long step, waiting for permission, or stopped.
  The files do not say which, so Jarvis does not guess.
- **Stopped**: you interrupted it, or an error such as a usage limit ended it. The reason is shown.
- **Finished**: the agent handed back its work, or the lead ended its turn.

## Limits
- It sees Claude Code sessions that run **on this computer**. Sessions in the cloud write their activity on the cloud
  machine, so they do not appear here. A cloud session can run `python jarvis.py --snapshot jarvis.html` to save its
  own state as one web page.
- The activity files are Claude Code's own and undocumented. An update to Claude Code can change them.
- Files changed by shell commands are not counted, only those changed with the editing tools.
- Common key and password formats are hidden, but not every secret can be recognised.

It only reads files, only answers this computer, and sends nothing anywhere.

Options: `--port 8791`, `--folder PATH`, `--no-browser`, `--snapshot FILE`, `--session ID`. Tests: `python -m unittest`.
