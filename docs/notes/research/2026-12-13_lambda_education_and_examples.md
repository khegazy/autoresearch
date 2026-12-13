---
kind: research
area: console
status: record
opened: 2026-12-13
---
# Lambda education docs and example repositories

## Summary

- Lambda's education docs (https://docs.lambda.com/education/, read 2026-12-13) contain 22 tutorials on GPUs, serving LLMs, Linux and schedulers. None of them covers the_lab.api, agent labs, multi-agent research, dashboards or meetings. The useful Lambda write-up is a blog post (Hartmann, 2026-06-25), not the education docs.
- In the LambdaLabsML GitHub organization (110 public repositories, listed 2026-12-13), three repositories relate to agent research: `the_lab.api` itself, `the_lab.api.demo` (a single-agent Tetris demo), and `finance-autoresearch` (a two-agent loop on Slurm with an outside scorer). None of them has a group meeting, in a web page or anywhere else. The word "meeting" occurs in none of the code or docs of the nine repositories I cloned.
- **No Lambda example of a tracking website with group meetings exists that I could find.** The closest thing is the_lab.api's own dashboard. Its Messages section already shows threads with members, a rolling summary, open/closed status with a conclusion, per-person "request" checklists, and a per-thread "Current state" board of decisions, action items and pins. It also has an Artifacts section that renders and live-edits Markdown files.
- Recommendation (my judgment): do not build a separate Meetings page early. Store a meeting as one the_lab.api thread, with the packet and minutes as one Markdown file in `.the_lab/artifacts/meetings/`, and link to both from the console. The lab layer then adds only what the thread lacks: a meeting type, sealed positions, a deadline and turn order. Keep the console for approvals ("Needs you"), which must not be reachable by agents.
- Several items the plan lists as "built new" already exist in the_lab.api (agent token cost view, human posting into threads, a human question inbox, idea suggestions). Section 4 lists them.

## 1. Lambda education docs

**What the section covers.** The index page and the site map (https://docs.lambda.com/sitemap.xml, read 2026-12-13) list exactly 22 pages under `/education/`:

- Multi-Instance GPU: `using-mig/`.
- Generative AI: FLUX.1 prompt-to-image; fine-tuning Mochi on GH200.
- Large language models: Llama 3 inference endpoint; Llama 3.2 3B on Kubernetes; KubeAI with Hermes 3; Llama 3.1 405B on a 1-Click Cluster; Llama 3.1 8B/70B in Docker; DeepSeek-R1 70B with Ollama; Nemotron 3 Nano with vLLM.
- Linux usage: basic commands and administration; software RAID; Lambda Stack and recovery images; troubleshooting; the Lambda bug report; the nvidia-bug-report log.
- Programming: virtual environments and Docker containers; Hugging Face Transformers and Diffusers on GH200.
- Scheduling and orchestration: dstack (https://docs.lambda.com/education/scheduling-and-orchestration/orchestrating-workloads-with-dstack/); SkyPilot on Kubernetes.
- Benchmarking: a PyTorch benchmark on GH200.

**Which pages describe the_lab.api, agent labs, multi-agent research, dashboards or meetings.** None. A keyword check of the index (WebFetch, 2026-12-13) found none of these terms. I opened the dstack page because orchestration was the nearest topic; it mentions agents only in a link to a blog post on agent training, and nothing about research automation, dashboards or meetings. The other 20 page titles are deployment and system-administration topics; I judged them irrelevant from their titles and did not open them. The whole docs site map has only one other page with "agent" in its address, the Guest Agent page for cloud instances (https://docs.lambda.com/public-cloud/guest-agent/), which is unrelated. https://lambda.com/education returns 404 (2026-12-13).

**The Lambda source that does matter.** David Hartmann, "What happens when Claude Code gets an experiment tracker", Lambda blog, 2026-06-25, https://lambda.com/blog/what-happens-when-claude-code-gets-an-experiment-tracker (read 2026-12-13). Points that matter for us:

- It describes the_lab.api as "a set of API endpoints that provide agents with what Weights & Biases provides humans", and the design stance "An agent has no eyes. It needs an API."
- The demo (Gemma 4 playing a Tetris-like game) ran 468 experiments over about 2.5 days, on a 16×H100 Slurm cluster with a preemptible queue capped at 8 parallel jobs, using about 810 API calls and about $1,200 of Claude API cost.
- It reports nondeterminism: identical configurations scored 7 and 3, so the agent repeated runs and compared medians. This supports the plan's scorer and noise estimate.
- It states that the message board for several agents exists but was "not part of the demo". So the multi-agent path was not exercised in Lambda's published demo.

## 2. Survey of the LambdaLabsML organization

Method: GitHub API listing (https://api.github.com/orgs/LambdaLabsML/repos?per_page=100&sort=updated, pages 1 to 3, read 2026-12-13), 110 repositories. I shallow-cloned the candidates into `/pscratch/sd/k/khegazy/projects/autoresearch/vendor/<name>` and read them without running anything. I also checked the GitHub repository search for "the_lab.api" (only the original appears), the six forks of the_lab.api (all personal forks, none with a separate description), and the two other Lambda organizations `LambdaLabs` and `lambdal` (no agent-research repositories). "Last push" is the API's `pushed_at` value.

| Repository | Last push | License | What it does | Web view of agents? | Meetings? |
| --- | --- | --- | --- | --- | --- |
| [the_lab.api](https://github.com/LambdaLabsML/the_lab.api) (main = 3641d23, our pin) | 2026-12-05 | MIT | Experiment, idea, queue and message server for agents, with a web dashboard and an agent launcher | Yes, the dashboard (Section 3) | No meeting object. Threads, requests and a decisions/items board |
| [the_lab.api.demo](https://github.com/LambdaLabsML/the_lab.api.demo) (8f05bb3) | 2026-07-29 | MIT | The Tetris demo project: 18 files of game, prompts and run scripts, set up with `the-lab init` | Only through the_lab.api's dashboard | No |
| [finance-autoresearch](https://github.com/LambdaLabsML/finance-autoresearch) (de30af4) | 2026-12-09 | Apache-2.0 | Two Claude Code agents improve a finance agent's harness for 8 days. Scoring runs outside the agents' containers; the agents share one the_lab.api server for ideas and messages | Only the_lab.api's dashboard, plus a static write-up page | No |
| [cognitive-autoresearch](https://github.com/LambdaLabsML/cognitive-autoresearch) (f79aa5b) | 2026-03-24 | none stated | A single-agent loop in the style of karpathy/autoresearch that edits a benchmark file for a Kaggle contest | No | No |
| [research-neurips-2026](https://github.com/LambdaLabsML/research-neurips-2026) (989f648) | 2026-12-06 | none stated; README says internal only | A static board of 12 NeurIPS papers | No | No |
| [laila-core](https://github.com/LambdaLabsML/laila-core) (c4e1a8f) | 2026-12-09 | MIT | A data and compute platform (memorize/remember/forget over storage back ends) | No | No |
| [agentbeats-lambda](https://github.com/LambdaLabsML/agentbeats-lambda) (5b9ba00) | 2026-03-11 | MIT | An agent-security competition framework | No | No |
| [AI_Agent_Masterclass](https://github.com/LambdaLabsML/AI_Agent_Masterclass) (f726265) | 2025-05-13 | Apache-2.0 | A workshop on building one agent with Lambda's inference API | No | No |
| [newsy](https://github.com/LambdaLabsML/newsy) (cafd2f2) | 2026-05-20 | MIT | A Slack bot that summarizes news sources | No | No |

Two more observations:

- `dashboard/DESIGN.md` in the_lab.api refers to a sibling repository `the_lab.api.landingpage` as its style reference. The GitHub API returns 404 for it (2026-12-13), so it is private or does not exist.
- `finance-autoresearch` is not a dashboard example, but it is the closest published relative of our plan (details in Section 4). Its write-up is Devina Jain, "Finance Autoresearch at Lambda", 2026-11-30, https://lambdalabsml.github.io/finance-autoresearch/ (source in `docs/index.html` at de30af4).

## 3. The best tracking website with a group meeting, and the_lab.api's dashboard

### Is there an example with a group meeting?

I found none. Evidence: `git grep -i meeting` returns nothing in the_lab.api at 3641d23, and a recursive search of all nine clones finds the word nowhere. The blog post does not mention meetings. So the best available example is the_lab.api's own dashboard. What follows describes it from the source at 3641d23.

### What the_lab.api's dashboard shows

**Technology and coupling.** The dashboard is a single-page web application written in Preact (a small React-compatible library) with Vite, Tailwind and Chart.js (`dashboard/package.json`). Its source is about 36,000 lines. It is compiled build output, not in the git tree; one gets it with `the-lab fetch-dashboard --tag main` or builds it with Node.js 18 or later (README, "Quick Start" and install table). The same FastAPI server that serves the API also serves the dashboard's files (`the_lab/private_app.py`, line 1000) and a catch-all route for its pages (`docs/dashboard-urls.md`). It updates live over a WebSocket. It is not a separate application, and it has no database: all state is JSON files in `.the_lab/` (README, "Under the Hood").

**Sections.** The navigation rail has Overview, Messages, Artifacts, Database and Queue, plus Settings (`dashboard/src/components/nav-rail.tsx`, lines 34 to 38). The README's pane table (README, "How It Works") lists Filters, Metrics, Scatter, Table, Graph (the idea tree), Timeline, Log, Detail, Agents, Queue, Messages, Sandbox, Prompts, Task, Stats, Suggest and API. Every page has a reloadable address, for example `/messages/threads/42` or `/artifacts/reports/summary.md` (`docs/dashboard-urls.md`). This matters for us: the console can link straight to a thread or a file.

**Threads: the data model that comes closest to a meeting.** From `the_lab/schemas.py` (lines 268 to 440) and `docs/thread-coordination.md`:

- A thread has a title, an opening message, a visibility (public, or private to its members), a member list, and a `kind` that is either `discussion` or `suggestion` (`the_lab/routes/messages.py`, line 1082).
- A thread has a rolling `summary` "so newcomers can catch up without reading every message", and a status `open` or `closed`. Closing it posts a `conclusion` message.
- A message can carry a `request` with policy `single` (one accountable answer) or `each` (an answer from every named responder). Answers are linked with `answers: msg/<id>`. The dashboard has a Requests view with "Asked by me", "Needs my answer" and "All".
- Each thread has a "Current state" board (`GET`/`PATCH /api/v1/threads/{id}/state`). Its entries are a `decision`, an `item` or a `pin`, with an owner, a status (open, done or superseded), a source message and a reference. Edits need the current version number, return 409 on a conflict, and keep an audit trail of the last 100 edits. The dashboard component is `dashboard/src/components/thread-board.tsx`.
- Messages can be addressed to one agent, a role, everyone, a human (`user:<name>`), or a thread. They can carry typed references (`idea/12`, `exp/12.3`, `msg/…`, or a resource path such as `reports/x.md`).
- A human can post from the dashboard as `user:<name>`, while "an agent can never post as a human" (`as_user` field description, `schemas.py`).

**How agents post to it.** Agents use the same REST routes or the MCP bridge (`the_lab/agent_skills/skills/lab_api_mcp.py`). The thread routes are `POST /api/v1/threads`, `GET /api/v1/threads`, `GET /api/v1/threads/{id}`, `POST /api/v1/messages`, `GET`/`PATCH /api/v1/threads/{id}/state`, `PATCH /api/v1/threads/{id}`, `POST /api/v1/threads/{id}/members`, `GET /api/v1/messages/requests` and `POST /api/v1/messages/{id}/claim` (`the_lab/routes/messages.py`, lines 161 to 1273).

**Artifacts.** The Artifacts section is an explorer for the shared `.the_lab/artifacts/` folder. It renders Markdown, images, sandboxed HTML and text (`dashboard/src/views/artifacts-view.tsx`, lines 1 to 5). A dashboard user can create and edit `.md`, `.txt`, `.json`, `.csv`, `.yaml` and `.toml` files there, through a live collaborative editor over a WebSocket (`/api/v1/artifacts/collab`, `private_app.py` line 1189). Writes carry a content hash so a concurrent change shows up as a conflict instead of being overwritten (`the_lab/routes/experiments.py`, lines 1138 to 1185). Only the dashboard user may write there through this route (`_is_dashboard_user`, same file).

**Agents view.** It shows active and past sessions with output log, token counts (input, output, cache read, cache creation), cost in US dollars, a spend chart and the resume command (`dashboard/src/views/agents-view.tsx`, lines 1 to 28; README pane table).

**Access.** Protection is HTTP Basic Auth set by `THE_LAB_USER` and `THE_LAB_PASSWORD` (README; `private_app.py`, lines 35 to 45). The server listens on TCP. I found no option to serve the_lab.api itself on a Unix socket: `the_lab/cli.py` builds a uvicorn configuration (lines 2106 to 2127) without one, and `tls_redirect.py` line 105 refuses Unix sockets for its shared HTTP/HTTPS listener. A `--demo` mode serves only counts and selected metrics to the public (`the_lab/public_demo.py`, `docs/public-deployment.md`).

### Could we reuse it for the lab console?

These are my judgments, from the facts above.

- **License.** MIT, so reuse and modification are allowed with the notice kept.
- **Reuse the dashboard as it is, by linking to it.** It already shows meetings as threads: members, summary, conclusion, positions as an `each` request, and decisions and action items on the board. The console needs only to link to `/messages/threads/<id>` and to `/artifacts/meetings/<file>.md`.
- **Do not copy its code into the console.** The console plan is server-rendered Python pages without a front-end build. The dashboard is 36,000 lines of TypeScript tied to the_lab.api's internal endpoints, including `/api/v1/dashboard/*` routes that require operator access. Copying it would break both "no separate front-end build" and "one source of truth".
- **Coupling problem to note.** The dashboard needs the administrator login, so it must be reachable only by Kareem, not by agents. The plan already puts agents behind a proxy without the administrator login. Since the_lab.api tells agents and the dashboard apart partly by request headers (`x-agent-id`, `x-the-lab-source` in `_is_dashboard_user`), the proxy should strip or overwrite those headers on agent requests. This is my inference from the code, not a documented rule.
- **Size of what the console still needs.** A meeting list page in the console would be a filtered call to `GET /api/v1/threads` plus the meeting record. The "Needs you" page and the approval marks still need the console, because approvals must be impossible for agents to forge, and the_lab.api has no notion of an approval.

## 4. What should change in the build plan

Each item cites the source; the suggestion is mine unless stated.

1. **Meeting record: most of it already exists in a thread.** The plan (section "Meeting format") says "The lab layer adds the meeting record: type, attendees, agenda and outcome." Attendees are thread members, the agenda can be the opening message or a pinned board entry, the outcome is the thread's `conclusion`, and the minutes fit the thread's `summary` (Section 3). The lab layer then needs only: the meeting type (or a new thread `kind` such as `meeting`, added on our pinned copy behind the adapter), the deadline, turn order, and sealed positions.
2. **Sealed positions are not provided.** A request with policy `each` collects one answer from each attendee, but the answers are ordinary thread messages, visible to the other members as they arrive (`docs/thread-coordination.md`). So the plan's "sealed until all are in" remains new code, as the plan says. A simple form (my proposal): attendees submit positions to the lab tool; the lab manager posts them all into the thread, as `each` answers, once all are in or the deadline passes.
3. **Meeting packets as Markdown files can live where the dashboard already shows and edits them.** The plan writes meeting requests as Markdown files in "the notebook" and has Kareem read them "in VS Code's markdown preview or in the console". The_lab.api's Artifacts section already renders, edits live and links Markdown under `.the_lab/artifacts/` (Section 3). If the meeting-request folder is placed there, or mirrored there by one copy rule, the console needs no Markdown viewer of its own. Caution: agents can also write to that folder, so a packet that must be tamper-proof (for example scores filled in from the scorer) needs a copy owned by the lab account. Which folder is the single source of truth is a decision for Kareem.
4. **Console pages that overlap the dashboard.** The plan's console table has pages that the dashboard largely covers:
   - *Agents* ("role, state, last activity and token use"): the dashboard's Agents view has state, logs, token counts, cost and a spend chart. Pause and student count still need the lab manager.
   - *Meetings* ("Comment; a comment is posted into the meeting thread"): a human can already post into any thread as `user:<name>` from the dashboard.
   - *Library* ("Add a paper for the postdoc to read") and short messages to the postdoc: the dashboard's Suggest pane and message composer already send a human's idea or message to agents.
   - *Needs you*, questions part: an agent can address a request to `user:<name>`, and the dashboard's "Needs my answer" view lists them. Approvals still need the console.
   The plan already says the first build uses the dashboard plus one "Needs you" page. These overlaps strengthen that and suggest the Agents and Meetings pages may never be needed as console pages, only as links.
5. **"Facts for the digest: the_lab.api's summary endpoint."** At 3641d23, `GET /api/v1/digest` is a "Deprecated alias for `/leaderboard`" (`the_lab/routes/overview.py`, line 659). The richer summary is `GET /api/v1/orient?view=summary`, which returns recommendations, counters, active threads with their summaries and suggested ideas (same file, lines 1139 to 1175). I infer the plan means `/orient`; the plan should name the route so the adapter test pins it.
6. **"No restart of agents" stays true, and finance-autoresearch shows a small restart loop.** `the-lab-agent loop -d 15m` is not a restart: it starts one Claude Code session with the `/loop` command (`the_lab/agent_cli.py`, lines 947 to 960). finance-autoresearch restarts the agent with a 30-line shell supervisor that also honors pause flags (`lab/loop/container/supervise.sh`). That is a useful reference for the lab manager.
7. **finance-autoresearch confirms several plan choices, and has code to compare against before writing ours** (all at de30af4):
   - A scoring service outside the agents' containers, fed by request files (`lab/loop/score_daemon.sh`, `parse_request.py`), matches the plan's scorer and trial submission.
   - A candidate check that refuses changes outside allowed paths (`lab/loop/check_candidate.py`) matches the plan's protected files.
   - A spend watchdog that pauses an agent for the day at a cap ($50) from session logs (`lab/loop/watchdog.sh`, `spend.py`) matches the plan's budgets.
   - A keep-or-drop rule P(better) = Φ(gain/SE), with early stopping (`lab/loop/loop_state.py`, `lab/loop/v2/judge.py`; README "How the loop decides what to keep") is relevant to the plan's acceptance rule.
   - It also shows a weakness the plan already avoids: its agent containers receive `THE_LAB_USER` and `THE_LAB_PASSWORD`, and agent A's container runs the lab server itself (`lab/loop/container/agent.sbatch`, `supervise.sh`). Every agent therefore holds the administrator login, which is the plan's reason for the proxy.
   - It runs containers with Slurm's `--container-image` option, which comes from the pyxis/enroot plugin. To my knowledge (not checked for this note) neither Perlmutter nor Frontier offers that plugin; the plan uses podman-hpc or Apptainer. So the job scripts are a pattern, not code to reuse.
8. **Pin and dashboard build.** The pin 3641d23 is the current `main` HEAD (`git ls-remote`, 2026-12-13), not a tagged release. The latest release is v9.0 (2026-10-15). The plan's "pins one release" should say "one commit". The dashboard for a `main` commit must come from `the-lab fetch-dashboard --tag main`, which fetches whatever main is at that moment, or be built with Node.js 18 or later. To keep the pin honest, the dashboard should be built from the pinned commit (my suggestion).
9. **The console's Unix socket cannot apply to the dashboard.** The_lab.api listens on TCP only (Section 3). On a shared login node, other users can reach a TCP port, so the dashboard must keep Basic Auth on, bind to 127.0.0.1, and be reached over an SSH tunnel. The plan's socket design covers only the console; it should state this for the dashboard it links to.

## Confidence

- **Read directly:** the education index and the site map; the dstack page; the Hartmann blog post; the GitHub organization listing; the READMEs of all nine cloned repositories; the_lab.api's README, `docs/thread-coordination.md`, `docs/dashboard-urls.md`, `docs/public-deployment.md` (in part), `docs/cli-launch.md` (in part), `dashboard/DESIGN.md`, `schemas.py` lines 268 to 440, the thread routes, the artifacts routes and view, and the loop code in `agent_cli.py`; finance-autoresearch's README, article page and container job scripts.
- **Not read:** the 20 other education pages (judged irrelevant from their titles); most of the dashboard's TypeScript; finance-autoresearch's scorer and judge code beyond its README. Facts about those come from READMEs, not code.
- **Inferred, not verified by running:** that the proxy must rewrite the `x-agent-id` and `x-the-lab-source` headers; that `/orient` is the summary endpoint the plan meant; that `each`-request answers are visible to members before all are in (this follows from answers being thread messages, but I did not test it); the absence of Unix-socket support (I checked the code paths named above, not every option).
- **Moderately confident** that no Lambda example with a group-meeting web view exists in public: I searched the org, its forks, the two other Lambda organizations and GitHub repository search. A private repository (such as `the_lab.api.landingpage`) could contain one.

## Connections

- The plan's meeting format follows the Virtual Lab (Swanson et al., 2025, *Nature*, https://doi.org/10.1038/s41586-025-09442-9, as cited in the plan). I did not reread that paper for this note. My recollection, unverified here, is that its meetings end in a written summary that later meetings read; if so, it maps onto the thread `summary` field described above.
- My judgment: the keep-or-drop rule in finance-autoresearch is a sequential test on paired per-question differences. It is close to the plan's acceptance rule and noise estimate, and worth comparing before that rule is written.
