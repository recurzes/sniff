# Sniff

Sniff alerts agencies and freelancers when the n8n, Make, and Zapier automations they run for clients fail, slow down, or stop reporting.

[Download the demo](demo/sniff-demo.mp4) · [Demo script and runbook](demo/README.md) · [Case study](demo/case-study.md)

## Architecture

```mermaid
flowchart LR
    NR["n8n reporter"] -->|"Run report"| API["FastAPI"]
    MK["Make scenario"] -->|"Run report"| API
    ZP["Zapier action"] -->|"Success report"| API
    API <-->|"Events, workflows, incidents"| DB[("Supabase")]
    AP["Browser status page"] -->|"Read-only /status"| API
    OR["n8n scheduler and router"] -->|"Evaluate, read, acknowledge"| API
    API -->|"Incident alert"| OR
    OR -->|"Alerts and digest"| SL["Slack"]
    OR -->|"Backup digest"| EM["Email"]
```

FastAPI owns intake, the rules, and the incident lifecycle. n8n runs the evaluation schedule, routes alerts and acknowledgments, and sends the daily digest.

1. **One shared payload.** Reporters push completed runs to `POST /events`, so Sniff can monitor all three platforms through one contract. A workflow ID plus a run ID deduplicates retries.
2. **Silence counts as failure.** When a report is overdue beyond its grace period, the next evaluation creates a missed-run incident. This covers Zaps that halt before their final webhook.
3. **Delivery is confirmed.** The router returns HTTP 200 after Slack accepts a normal or critical alert, and Sniff then records delivery. Failed sends stay eligible for retry. Low-severity alerts appear on the status page and the router acknowledges them without posting to Slack.

## Run locally

Install Python 3.13, [uv](https://docs.astral.sh/uv/), Node.js 20 or newer, and Docker with Linux containers. In PowerShell at the repo root, start a local Supabase stack. A fresh stack applies the migrations in `supabase/migrations/`.

```powershell
uv sync --locked
npx --yes supabase@3.4.0 start `
  -x studio,imgproxy,mailpit,edge-runtime,logflare,vector,supavisor,realtime,storage-api,postgres-meta | Out-Null
$sniffLocal = npx --yes supabase@3.4.0 status --output-format json | ConvertFrom-Json
$env:SUPABASE_URL = $sniffLocal.API_URL
$env:SUPABASE_SECRET_KEY = $sniffLocal.SECRET_KEY
$env:API_KEY_N8N = 'local-n8n-example'
$env:API_KEY_MAKE = 'local-make-example'
$env:API_KEY_ZAPIER = 'local-zapier-example'
$env:STATUS_PAGE_KEY = 'local-status-example'
uv run --locked uvicorn app.main:app
```

In a second terminal, send one test report and verify the app. Open `http://127.0.0.1:8000/status` in a browser and sign in as `sniff` with password `local-status-example`.

```powershell
curl.exe -fsS http://127.0.0.1:8000/health
$demo = @{
  platform = 'n8n'
  workflow_external_id = 'readme-demo'
  workflow_name = 'Example lead sync'
  run_id = [guid]::NewGuid().ToString()
  status = 'success'
} | ConvertTo-Json -Compress
Invoke-RestMethod -Method Post -Uri 'http://127.0.0.1:8000/events' `
  -Headers @{ 'X-API-Key' = 'local-n8n-example' } -ContentType 'application/json' -Body $demo
```

## Runtime settings

Use [`.env.example`](.env.example) for the setting names. For a deployed instance, generate a separate value for each platform key, router secret, and status password. Run this once per value.

```powershell
uv run --locked python -c "import secrets; print(secrets.token_urlsafe(32))"
```

| Setting | Value |
| --- | --- |
| `SUPABASE_URL` | Supabase project API URL from **Connect**, or local `API_URL` |
| `SUPABASE_SECRET_KEY` | Server secret from **Settings** → **API Keys**, or local `SECRET_KEY` |
| `API_KEY_N8N`, `API_KEY_MAKE`, `API_KEY_ZAPIER` | Separate values sent in each platform's `X-API-Key` header |
| `ALERT_WEBHOOK_URL` | The n8n alert router's production webhook URL |
| `ALERT_WEBHOOK_SECRET` | Shared value used with the router's `X-Sniff-Webhook-Secret` credential |
| `ALERT_COOLDOWN_MINUTES` | Minutes between confirmed alerts on an unacknowledged incident. Defaults to 60 |
| `STATUS_PAGE_KEY` | Optional password to enable `/status` with HTTP Basic username `sniff` |

Keep secrets in the server environment and platform credentials. The status page shows workflow names, client labels, and open incidents, so use HTTPS and share its password only with intended readers.

## Deploy to Dokploy

1. Create a Supabase project and apply the migrations from the repo root. Confirm the target in the dry run before applying. [Supabase migration guide](https://supabase.com/docs/guides/deployment/database-migrations)

   ```powershell
   npx --yes supabase@3.4.0 login
   $sniffProjectRef = Read-Host 'Supabase project reference'
   npx --yes supabase@3.4.0 link --project-ref $sniffProjectRef
   npx --yes supabase@3.4.0 db push --remote --dry-run
   npx --yes supabase@3.4.0 db push --remote
   ```

2. In Dokploy, create an **Application** from this repository and select the deploy branch. Choose **Dockerfile** as the build type, `Dockerfile` as the path, and `.` as the build context. Enter the runtime settings under **Environment**. [Dokploy applications](https://docs.dokploy.com/docs/core/applications)
3. Add the public tunnel hostname under **Domains** and route it to container port `8000`. With a Dokploy Cloudflare Tunnel connector, route the hostname to `http://dokploy-traefik:80` and preserve the public host. Deploy and check that `/health` returns 200 over HTTPS. The Dockerfile also checks `/health` inside the container. [Dokploy tunnel setup](https://docs.dokploy.com/docs/core/guides/cloudflare-tunnels)
4. Import and configure the alert router, acknowledgment webhook, rule runner and its error workflow, and daily digest in the same n8n project. Follow the credential and publishing steps in the [n8n workflow guide](n8n/README.md#set-up-the-watchdog-flows). Set the router's production URL in Dokploy and redeploy Sniff. Monitor the public Sniff `/health` and n8n `/healthz` externally.

## Onboard a workflow

| Platform | Setup |
| --- | --- |
| n8n | Import the shared reporter and error workflow. Add the reporter at the end of the success path and select the error workflow in the watched workflow's **Settings** → **Error workflow**. [n8n reporter setup](n8n/README.md#onboard-a-watched-workflow) |
| Make | Import the demo blueprint or add a final HTTP success module and an HTTP module on the error route. Use the same scenario and execution IDs on both paths. [Make setup](make/README.md) |
| Zapier | Add the final **Webhooks by Zapier** POST action. Map a run ID that is unique for each execution and stable on retry. [Zapier setup](zapier/README.md) |

After the first report, use the response's `workflow_id` to set the expected interval and grace. Replace the ID and timing with those for the watched workflow.

```powershell
$sniffBase = (Read-Host 'Sniff base URL').TrimEnd('/')
$workflowId = [guid](Read-Host 'workflow_id from the run report')
$headers = @{ 'X-API-Key' = (Read-Host 'Sniff API key' -MaskInput) }
Invoke-RestMethod -Method Patch -Uri "$sniffBase/workflows/$workflowId" -Headers $headers `
  -ContentType 'application/json' -Body '{"expected_every_minutes":15,"grace_minutes":2}'
```

For a verified local Supabase stack, run `uv run --locked pytest -q` and `npx --yes supabase@3.4.0 test db`. The n8n and Make exports contain credential references or placeholders. Replace placeholders only in your own workspace.
