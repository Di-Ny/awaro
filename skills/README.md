# Skills for AI coding agents

`awaro/` is an [Agent Skill](https://agentskills.io): it teaches an AI agent that works
on your computer (Claude Code, Codex and other agents that read Agent Skills) how to
install, configure and troubleshoot an Awaro gateway with the `awaro` command-line
tool, with the same safety rules as the "Do it for me" prompt of
<https://awaro.fr/ia/>. Install it once, and the agent loads it by itself whenever you
talk about your Awaro box or a LoRaWAN sensor to add.

## Install

Copy the whole `awaro` folder (with its `references` folder) into your agent's skills
folder:

| Agent | For all your projects | For one project |
|---|---|---|
| Claude Code | `~/.claude/skills/awaro/` | `.claude/skills/awaro/` in the project |
| Codex | `~/.agents/skills/awaro/` | `.agents/skills/awaro/` in the project |

Other agents that support Agent Skills: see their documentation for the skills folder.
Claude Code and Codex pick up a new skill without a restart; if it does not show up,
restart the agent (Claude Code: `/reload-skills`).

Or ask the agent itself: "Install the Awaro skill from
https://github.com/Di-Ny/awaro/tree/main/skills/awaro into my skills folder."

The skill uses the `awaro` CLI, version 0.3.0 or later (`pip install -U awaro`, Python
3.9+); the agent asks before installing it.

## Maintenance

`awaro/references/ai.md` and `awaro/references/api-reference.md` are copies of
[`/ai.md`](../ai.md) and [`/docs/en/api-reference.md`](../docs/en/api-reference.md),
so that the skill works once copied on its own. After editing a source, run
`python tools/sync_ai.py`: it refreshes these copies and the `ai.md` of the awaro.fr
site, then fails if any copy still differs (`--check` compares without copying).

License: [CC BY-NC-SA 4.0](https://creativecommons.org/licenses/by-nc-sa/4.0/), like the
documentation.
