# Sniff case study

Agencies and freelancers maintain automations across several client accounts. A failed lead intake or order handoff can sit unnoticed until a client asks why it stopped. Sniff gives operators a status page and sends actionable Slack alerts when the system sees a failure or misses an expected report.

## Architecture

n8n, Make, and Zapier push the same run report to FastAPI. Supabase stores workflows, events, and incidents. FastAPI applies the rules and owns incident state. n8n schedules evaluations, routes alerts to Slack, forwards acknowledgments, and sends a daily digest. [Architecture diagram and setup](../README.md#architecture)

## Design decisions

- **Push one payload.** Each platform reports what it knows. A stable workflow ID and a run ID let Sniff deduplicate retries without polling three APIs.
- **Detect silence.** A Zap that halts may never reach its final reporting step. An interval and grace period give Sniff a deadline for the next report.
- **Confirm delivery.** Sniff records a normal or critical alert only after the n8n router confirms Slack accepted it. A failed delivery can be retried without losing the incident.

## Measured results

In a disposable local test using a Zapier reporter stand-in, a one-minute report interval, a one-minute grace period, the published n8n runner, and a Slack API stub, the missed-run alert arrived **3.767 seconds after grace ended**. Acknowledgment stopped the reminder after the shortened test cooldown, and the next success produced one resolution. These are observations from the November 27, 2026 Phase F test.
