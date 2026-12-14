---
kind: research
area: agent-runtime
status: done
opened: 2026-12-13
---

# SP-cli: what the installed Claude Code offers the runtime adapter

Spike SP-cli of the build order. It checks, without a token and without starting a
session, that the installed Claude Code has the command-line flags and settings the lab's
runtime adapter (D-008) relies on. Version checked: 2.1.336 (`claude --version`), the
version on the login nodes on 2026-12-13.

## Method

1. Read `claude --help` for each flag.
2. For settings keys, which `--help` does not list, count occurrences of the key as a
   fixed string in the installed binary (`grep -c -a -F <key> <binary>`). A key's presence
   in the binary shows that this version knows the name. It does not show the behaviour;
   that is left to SP-agent (WP3b-2), which runs a real session.

## Results

| Needed for | Item | Found | Evidence |
| --- | --- | --- | --- |
| Role prompt (D-008) | `--append-system-prompt` | Yes | `--help` |
| Role prompt from a file | `--append-system-prompt-file` | Yes, but not listed as its own flag | Named in the help text of `--bare` ("`--append-system-prompt[-file]`"); 15 occurrences in the binary |
| Permission mode | `--permission-mode` with `auto` | Yes | `--help`: choices `acceptEdits`, `auto`, `bypassPermissions`, `manual`, `dontAsk`, `plan` |
| Model effort per role | `--effort` | Yes | `--help`: `low`, `medium`, `high`, `xhigh`, `max` |
| Resume after a restart (S8, S16) | `--session-id <uuid>`, `-r/--resume` | Yes | `--help` |
| Extra settings per agent | `--settings <file-or-json>`, `--setting-sources` | Yes | `--help` |
| Tool trimming | `--tools`, `--allowed-tools`, `--disallowed-tools`, `--strict-mcp-config`, `--mcp-config` | Yes | `--help` |
| Hooks only from the managed file (S4 stop gate, P18) | `allowManagedHooksOnly` | Name known | 39 occurrences in the binary |
| Refuse messages from other sessions (S19) | `crossSessionInbound` | Name known | 32 occurrences |
| Usage reading for the 95% pause (S13) | `statusLine`, `rate_limits` | Names known | 41 and 24 occurrences |
| Managed settings file | `managed-settings.json` and the drop-in folder `managed-settings.d`, under `/etc/claude-code` on Linux | Yes | Strings in the binary, including the help text "this machine's managed settings files (managed-settings.json, managed-settings.d)" |
| Token without a browser login (Q-SEC-1) | `claude setup-token` and the variable `CLAUDE_CODE_OAUTH_TOKEN` | Names known | 33 and 104 occurrences |

## What this means for the build

- Every flag and setting the runtime adapter plans to use exists by name in 2.1.336.
- The agent image (WP3b-1) mounts a managed settings file read-only at
  `/etc/claude-code/managed-settings.json` inside each agent container.
- The token reaches the container as `CLAUDE_CODE_OAUTH_TOKEN`, read from a mode-600 file
  (for example with `--env-file`), never as `-e NAME=value` on the command line (build
  order, WP3b-1).
- Pin the Claude Code version in the image. Settings names and flags change between
  versions, and the managed file's keys are silently ignored by a version that does not
  know them.

## Not shown here (left to SP-agent, which needs Q-SEC-1)

- That the managed file is honoured when it is mounted read-only in a container, and
  that `allowManagedHooksOnly` and `crossSessionInbound` behave as the plan assumes.
- That a status-line script receives `rate_limits` in a session the lab starts.
- That `--append-system-prompt-file` works with `--resume` as intended. The help text of
  `--system-prompt-snapshot` says the prompt is recorded on the first request and reused
  on resume "even when a later launch passes different text, until the conversation is
  compacted". A changed role prompt therefore does not reach a resumed session until it
  compacts, unless the adapter starts it with `--system-prompt-snapshot off`.

## Confidence

- Sure: the flags exist, from `--help`.
- Fairly sure: the settings names exist, from their presence in the binary. A name in the
  binary could in principle belong to a different feature, so behaviour is not claimed.
- The managed path `/etc/claude-code` is the documented Linux location (Anthropic, Claude
  Code settings documentation); I found the string in the binary but did not read the
  documentation page in this spike.
