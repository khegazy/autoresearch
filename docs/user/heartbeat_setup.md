---
title: "Heartbeat: an outside alert when the lab stops"
---

This page is optional. It sets up a dead-man's switch: an outside service that expects a short "I am alive" request from your lab
every minute and alerts you when the requests stop. Every other check of the lab runs inside the lab manager (`serve`), so none of them can
tell you that `serve` has died, hung, or lost its login node. The heartbeat can.

The lab supports any service that takes an HTTPS GET as a ping. These steps use Healthchecks.io, whose own pages the steps below were
read from on 24 Dec 2026. Healthchecks.io may change its screens, so if a button below is missing, follow
[its documentation](https://healthchecks.io/docs/) and keep the settings the steps ask for.

Without the file `secrets/heartbeat_url`, the lab sends nothing.

## Steps

1. **Make a free account.**
   - The free plan is called "Hobbyist". It costs "$0 / month" and lets you "Monitor 20 jobs" with "100 log entries per job"
     (<https://healthchecks.io/pricing/>). One lab needs one check.
   - Press "Sign Up". You sign in with a "magic log in link" that is emailed to you, or with your email address and a
     password (<https://healthchecks.io/faq/>).

2. **Add a check.**
   - Open the "Add Check" dialog (<https://healthchecks.io/docs/monitoring_cron_jobs/>). Give the check a "Name" such as
     the lab's name.
   - Choose the schedule type "Simple" (the other types are "Cron" and "OnCalendar").
   - Set "Period" to 1 minute. The Period is "the expected time between pings". The lab sends one request a minute.
   - Set "Grace Time" to 10 minutes. The Grace Time is "the additional time to wait before sending an alert when a check is
     late" (<https://healthchecks.io/docs/configuring_checks/>). With these two values you are told about 11 minutes after the
     requests stop.
   - If the service does not offer 1 minute for the Period, use the smallest Period it offers and keep the Grace Time at 10 minutes.
     The documentation does not list the allowed units or minimum values, so this was not checked.

3. **Choose how you are told.**
   - Integrations belong to a project. "You can set up multiple email addresses to receive notifications in the Integrations
     page" (<https://healthchecks.io/docs/configuring_notifications/>).
   - For Slack, open the Integrations page, press "Add Integration" next to the Slack icon and then "Add to Slack", choose the team and the
     channel, and you return to the Integrations page (<https://healthchecks.io/integrations/add_slack/>). This page was read through
     a summarising fetch and the steps were not tried.
   - Open the check's details page and make sure each integration you want is switched "ON". The same page switches it "OFF"
     (<https://healthchecks.io/docs/configuring_notifications/>).
   - The documentation suggests two different channels, for example email and Slack, so that one can fail without leaving you unwarned (<https://healthchecks.io/docs/configuring_notifications/>).

4. **Copy the ping URL.**
   - The check shows its ping URL ("copy the generated ping URL", <https://healthchecks.io/docs/monitoring_cron_jobs/>).
   - Use the form `https://hc-ping.com/<uuid>`. A GET request to it counts as a ping
     (<https://healthchecks.io/docs/http_api/>). Do not use the form with the project's ping key and a slug, because a slug can be
     ambiguous.
   - Treat the address as a password. The Healthchecks page on slug URLs says "Each UUID is a secret"
     (<https://healthchecks.io/docs/slug_urls/>). Our advice, not theirs: anyone who has the address can make your check look
     alive, so it goes only into the file of step 5 and never into a message or a chat.

5. **Give the address to the lab.**
   - Save it, replacing `<lab>` with your lab's name.
     ```bash
     (umask 077; cat > ~/projects/autoresearch/private/<lab>/secrets/heartbeat_url)
     ```
   - Paste the address, press Enter, then press Ctrl-D.
   - Check that the file has mode 600. The command must print `600`.
     ```bash
     stat -c %a ~/projects/autoresearch/private/<lab>/secrets/heartbeat_url
     ```
   - The lab looks at the file once a minute, so you do not need to restart it. It sends one GET request a minute from the same
     loop that does the lab's work, so a hung loop stops the requests too. The service may rate-limit more than 5 pings a minute
     (<https://healthchecks.io/docs/http_api/>); the lab sends at most one. The file must hold one `https://` address
     and be a regular file of yours with mode 600. If it does not, or if a request fails, the lab logs the kind of error once an hour and goes on.
     The address itself is never logged or printed.

6. **Test it.**
   - The documentation describes no button that sends a test alert. Test it by running the lab, as follows.
   - A check that has not yet received a ping is in the "New" state ("A newly created check that has not received any pings yet").
     The documentation does not say outright that a new check never alerts; we expect it to stay quiet until its first ping, which is an inference.
   - Start the lab and wait a minute or two. The check should turn up (green).
   - Stop the lab ([run, step 8](run.qmd#stop)). Wait for the Period plus the Grace Time. The alert should arrive.
     You can also pause the check on its details page to stop alerts while you work on the lab
     (<https://healthchecks.io/docs/configuring_checks/>).
   - Start the lab again ([run, step 1](run.qmd#start)). The check should turn up again (this was not read in the documentation).

## Notes

- The heartbeat says only that the lab manager's loop runs. It does not say that the agents make progress. For that the lab raises
  `lab.idle` and `lab.stalled` and, in the end, pauses itself (see [Run a lab](run.qmd)).
- To turn it off, remove `secrets/heartbeat_url`, and delete or pause the check so that it does not alert.
