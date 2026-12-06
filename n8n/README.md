# Sniff workflows for n8n

The exports target n8n 2.49.6. Use a local or test instance for the demo webhook.

## Import and connect

1. Import `report-to-watchdog.json` into the same n8n project as the calling workflows. In **POST run event**, change the URL to the Sniff API URL ending in `/events`.
2. In that node, create or select a **Header Auth** credential under **Generic Credential Type**. Set the header name to `X-API-Key` and its value to the Sniff `API_KEY_N8N` value. Save and publish **Sniff · Report to watchdog**.
3. Import `report-execution-error.json`. In **Report error**, select **Sniff · Report to watchdog** as the target workflow and confirm the input mappings. Save and publish **Sniff · Report failed execution**.
4. Import `intake-demo.json`. In **Report success**, select **Sniff · Report to watchdog**. In **Workflow Settings** → **Error workflow**, select **Sniff · Report failed execution**. Save and publish **Sniff · Intake demo**. Re-selecting the workflows makes the references work after imports that assign new IDs.

## Run the demo

Use the production URL shown in **Demo webhook**, which ends in `/webhook/sniff-intake-demo`. n8n routes failures from automatic executions to the error workflow. [n8n error workflow guide](https://docs.n8n.io/flow-logic/error-handling/)

```powershell
$sniffDemoUrl = Read-Host 'Demo production webhook URL'
curl.exe -fsS -X POST "$sniffDemoUrl"
curl.exe -sS -i -X POST "$($sniffDemoUrl)?fail=1"
curl.exe -fsS -X POST "$($sniffDemoUrl)?slow=1"
```

- The first run returns `{"result":"ok"}` and records a `success` event.
- The second run fails at **Fail demo**. **Sniff · Report failed execution** sends an `error` event with `Sniff demo failure` and the failed execution ID.
- The third run waits two seconds before reporting success. Set that demo workflow's `max_duration_seconds` to `1` in Sniff before triggering it to show a low-severity slow run on `/status`.
- Stop the Sniff API and send the first request again. The demo still returns `{"result":"ok"}`. The reporter times out after two seconds and both calling nodes continue on error without retrying.

## Onboard a watched workflow

1. Add **Execute Sub-workflow** as the last step on the success path. Select **Sniff · Report to watchdog** and map `workflow_external_id` and `workflow_name` from `$workflow.id` and `$workflow.name`, `run_id` from `$execution.id`, and `status` to `success`. Pass elapsed milliseconds if you record a start time. `duration_ms` and `error_message` can be empty.
2. Set **On Error** to **Continue** and leave **Retry On Fail** off. In **Workflow Settings**, set **Error workflow** to **Sniff · Report failed execution** for each watched workflow. If it already has an error workflow, add the reporter call there to preserve any existing actions.
3. Save and publish. Run one real trigger and check that a new event reached Sniff. An error during trigger setup can lack an execution ID, which the Sniff API needs to accept a report. [n8n sub-workflow guide](https://docs.n8n.io/flow-logic/subworkflows/) · [n8n Error Trigger payload](https://docs.n8n.io/integrations/builtin/core-nodes/n8n-nodes-base.errortrigger/)

## Set up the watchdog flows

1. Create these credentials in the same n8n project.
   - **Sniff API key** uses **Header Auth** with the name `X-API-Key` and the Sniff `API_KEY_N8N` value.
   - **Sniff alert webhook secret** uses **Header Auth** with the name `X-Sniff-Webhook-Secret` and the Sniff `ALERT_WEBHOOK_SECRET` value. Use a secret separate from the API key.
   - **Sniff Slack bot token** uses **Header Auth** with the name `Authorization` and a value of `Bearer <bot token>`. Give the bot `chat:write` and invite it to the alerts channel. [Slack chat.postMessage](https://docs.slack.dev/reference/methods/chat.postMessage/)
   - **Sniff SMTP** uses an SMTP credential from your mail provider. [n8n SMTP setup](https://docs.n8n.io/integrations/builtin/credentials/send-email/)
2. Import `acknowledge-incident.json`. In **POST acknowledge**, replace `https://sniff.example.com` with the Sniff API base URL. Publish the workflow and copy the **Production URL** from **Open acknowledgment link**.
3. Import `alert-router.json`. In **Receive alert**, select **Sniff alert webhook secret**. In **Build Slack message**, replace `ackWebhook` with the acknowledgment Production URL. In **Post alert to Slack**, select **Sniff Slack bot token** and replace `REPLACE_WITH_SLACK_CHANNEL_ID` in **JSON** with the alerts channel ID. Publish and copy the **Receive alert** Production URL to Sniff's `ALERT_WEBHOOK_URL`. Set the matching `ALERT_WEBHOOK_SECRET` in Sniff and restart it. [n8n Webhook node](https://docs.n8n.io/integrations/builtin/core-nodes/n8n-nodes-base.webhook/)
4. Import `rule-runner-error.json`. In **Post degraded message**, select the Slack credential and set the channel ID. Save and publish it. Import `rule-runner.json`, set the **POST evaluate** URL and API-key credential, and select **Sniff · Rule runner failed** under **Workflow Settings** → **Error workflow**. Publish the rule runner. Automatic executions invoke the error workflow. [n8n error handling](https://docs.n8n.io/flow-logic/error-handling/)
5. Import `daily-digest.json`. In **List workflows** and **List open incidents**, set the Sniff URLs and API-key credential. In **Post digest to Slack**, select the Slack credential and set the channel ID. In **Send digest email**, select the SMTP credential and set the sender and recipient addresses. Publish the workflow. Its default schedule is 09:00 in `Asia/Manila`. [n8n Schedule Trigger](https://docs.n8n.io/integrations/builtin/core-nodes/n8n-nodes-base.scheduletrigger/)
6. In your external uptime monitor, configure HTTP checks for Sniff's `/health` and the n8n instance's `/healthz`. Both should answer 200 from outside your deployment. [n8n health checks](https://docs.n8n.io/hosting/logging-monitoring/monitoring/)
