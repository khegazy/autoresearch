---
kind: decision
area: console
status: decided
opened: 2026-12-15
---

# The console runs no JavaScript; scripts on read-only pages are a later option

Decided by the owner on 15 December 2026, on the lead agent's recommendation. This note records
the reasons and the conditions, so that the choice can be changed later without repeating the
discussion. The log entry is D-068 in `log.md`.

## The decision

1. The first version of the new console pages (`plans/experiment_pages.md`: research dashboard,
   student, experiment, trial, meeting and timeline pages) is built with **no JavaScript**. Curves
   are drawn by the server as fixed inline SVG images.
2. The pages that can change something (approvals, report marks, answers, agent controls, the
   message box, the settings form) stay **script-free permanently**.
3. If fixed images prove too limiting (no zoom, no hover values, no overlaying of runs), scripts
   may be added to the curve and experiment pages **only**, as a separate reviewed change, under
   the five conditions below.

## Why the console has no scripts

The console shows text written by agents (approach notes, reports, questions, messages, and soon
summaries and logs), and it holds the professor's powers: approving budget requests, marking
reports, answering as the professor, pausing and replacing agents, and, on the owner's console,
showing hidden evaluation results. An agent that wants to cheat has a reason to attack the page
the professor reads. A script that ran in the professor's browser on a console page would act as
the professor (this attack is called cross-site scripting).

The rule gives four things:

1. **A second layer behind escaping.** Agent text is shown as inert text by one function
   (`autoresearch/show.py`). One missed spot would be enough for an attack. The console also sends
   a Content-Security-Policy, a browser instruction, that lets no script run (`CONSOLE_CSP` in
   `autoresearch/console.py`; spec Section 7). Text that slipped through unescaped still cannot
   execute.
2. **Nothing is loaded from outside.** No third-party code that could be compromised, and no
   request that tells an outside server what the professor is looking at.
3. **Less to audit.** Server-rendered pages with plain forms have a small, fixed set of actions,
   each checked on the server.
4. Separately from scripts, the console checks the origin of each request and requires a
   per-session token, so another web page cannot submit a form in the professor's name.

What the rule costs: no live updates (the page is reloaded), no interactive charts, and no
sorting or filtering without a round trip to the server.

## Why "read-only page" is not a boundary by itself

All console pages share one address and one login cookie. A browser treats them as one site, so a
script on any page can request the other pages and submit their forms: a script on a harmless
curves page could load the "Needs you" page, read its form token and approve a request. The page
a script runs on does not limit what it can reach; the site does. (Reasoning from the browser's
same-origin rule; not tried against the console.)

## The five conditions for scripts on read-only pages

1. **Only script files served by the console itself**, never a script written inside a page
   (`script-src 'self'`). Agent text that slips through unescaped stays blocked.
2. **On those pages the policy also forbids requests, form submissions and frames**
   (`connect-src 'none'`, `form-action 'none'`, `frame-src 'none'`), so a misbehaving script
   cannot reach the action pages. The policy is set per page.
3. **No hidden evaluation value on any scripted page.** A script can still send data out by
   redirecting the page to another address, and no browser policy closes that reliably. Anything
   secret stays on script-free pages.
4. **Our script never inserts agent text as page markup.** With injected scripts blocked, an
   attack needs a mistake in our own code. Chart data is numbers only, checked on the server.
5. **No chart library fetched from the internet.** Either a small plotting script written here,
   or a library copied into the repository at a pinned version and reviewed.

Tests the change would need: the policy of each scripted page (the three channels closed); that
action pages still carry the strict policy; that chart data is numeric; that no hidden id or
value is on a scripted page, for the owner's console and the stand-in's.

## The alternative that was not chosen

Serve the scripted pages from a separate address with its own cookie that carries no right to
approve anything. This is a true boundary. It needs a second socket, a second login and a second
SSH tunnel for the owner, which was judged more trouble than the benefit.

## What would reverse the decision

- The owner finds fixed images limiting in use: add scripts to the curve and experiment pages
  under the five conditions (item 3 of the decision).
- A need for live updates on the dashboard: a periodic page reload by a `Refresh` response header
  needs no script and should be tried first.
- Nothing here argues for scripts on the action pages; that would need a new discussion.

## Confidence

- **Sure:** the console sends a policy that blocks scripts and external assets, checks the origin
  and a token on every form, and shows agent text through one function
  (`docs/design/console.qmd`; `tests/test_console.py::test_agent_text_is_inert_on_every_page` and
  the policy test beside it).
- **Reasoning, not tested:** the attack scenarios; that the three restrictions of condition 2 are
  enough against a script on a curves page.
- **Unsure:** how well each browser stops a script from redirecting to an outside address, which
  is why condition 3 keeps secrets off scripted pages instead of relying on the policy.
- **Not done:** the console has not yet been opened in a real browser at all.
