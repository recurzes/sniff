# Sniff demo runbook

[Download the 1:53 edited walkthrough](sniff-demo.mp4). It records the local setup with fake client names, simulated Make and Zapier reports, and Slack delivery captured by a local API stub. The MP4 includes synthetic narration and optional English captions.

## Prepare three demo workflows

1. Use a disposable Sniff database and the [n8n test workflows](../n8n/README.md). Publish the intake demo, shared reporter and its error workflow, rule runner, alert router, acknowledgment webhook, and daily digest. Use a private test Slack channel for a live recording.
2. Start with one successful run from each demo and assign client labels. Rename the n8n demo **Lead intake**. Use **Invoice sync** for the [Make demo](../make/README.md) and **Order handoff** for the [Zapier demo](../zapier/README.md).

   | Demo workflow | Client label |
   | --- | --- |
   | Lead intake | Alder Studio |
   | Invoice sync | Birch Goods |
   | Order handoff | Harbor Supply |

   To set a label, open the disposable database's **Table Editor** → **workflows**, find the row by its reported `workflow_id`, and update its `client` column.
3. Set the n8n demo workflow's `max_duration_seconds` to `1`. Set the Zap to a one-minute test interval and one minute of grace. Test the Slack acknowledgments and load `/status` in a browser before recording.
4. Record only the demo browser or window. Keep API keys, Slack link tokens, and other client data out of the recording. Trim the wait for the missed-run alert and label the time cut. For a Loom version, record the same sequence and add its share link to the README after checking playback and access.

## Recording script

| Target time | Show | Narration |
| --- | --- | --- |
| 0:00 | Status page with one healthy workflow per platform | Client automations can fail silently. Sniff gives agencies and freelancers one place to see which automations are reporting. |
| 0:17 | Call the n8n demo with `?fail=1` and show the Slack delivery. | I’ll break the lead intake workflow on purpose. The alert names the workflow and client and shows the short error. |
| 0:40 | Click **Acknowledge** and show the confirmation. Trigger the regular n8n demo and show the resolution message. | Acknowledge stops reminders. The next successful run closes the incident and sends one resolution alert. |
| 1:01 | Switch off the test Zap and cut to the `missed_run` alert after grace. | A Zap can stop before its final reporter ever runs. When the expected report misses its grace period, Sniff opens a missed-run incident. |
| 1:24 | Trigger the n8n demo with `?slow=1`. Show the low-severity incident on `/status`. | A slow success is visible on the status page. Low-severity incidents stay out of Slack. |
| 1:38 | Show the daily digest with the counts from the demo. | The daily digest gives us a count of healthy workflows and open incidents. If the digest stops arriving, that’s another signal to check the watchdog. |

The fixture names and any timings shown in the walkthrough are test data. See the [one-page case study](case-study.md) for the measured delay from the earlier silence drill.
