# Report Make scenario runs to Sniff

`sniff-demo.blueprint.json` defines one demo HTTP task, a final success reporter, and an error-handler route. Both reporters use the Make scenario ID and the current execution ID. The demo sends a fixed error summary without exposing the upstream response body.

## Install the demo

1. In a new Make scenario, select **More** → **Import blueprint** and upload [sniff-demo.blueprint.json](sniff-demo.blueprint.json). The blueprint uses the HTTP (legacy) module. [Make blueprints](https://help.make.com/blueprints) · [HTTP (legacy)](https://apps.make.com/http-legacy)
2. Set **Demo work** to GET your test Sniff `/health` URL. Keep **Evaluate all states as errors** enabled so a 404 triggers the error route.
3. Set **Report success** and **Report error** to POST the same test Sniff `/events` URL. Replace the header placeholder in both modules with the value of `API_KEY_MAKE` in the deployed environment. Keep the two-second timeout and redirects off. Leave **Store incomplete executions** off for the demo and give the reporters no **Retry** handler. Restore the header placeholders before exporting a configured copy.
4. In each reporter's JSON body, verify that `workflow_external_id` maps **Scenario ID** and `run_id` maps **Execution ID** under **Custom and system variables**. Both are quoted JSON strings. Keep the same `workflow_name` in both reporters. [Make system variables](https://help.make.com/system-variables)
5. Save the scenario. Run it once against `/health`. Change only **Demo work** to a test URL that returns 404, such as `/phase-f-demo-missing` on the test Sniff host, and run it again. The error route posts one failure and ends with **Rollback**. The normal success reporter only runs when the demo work succeeds. Restore the healthy URL. [Make Rollback handler](https://help.make.com/rollback-error-handler)
6. Use the `workflow_id` from either reporter's Sniff response to set the expected interval and grace with `PATCH /workflows/{id}`. Use the interval from the actual scenario schedule. Run one more success to resolve the test failure.

The success reporter's **Skip** handler absorbs failures in that reporter. The error reporter's **Rollback** branch preserves the failed work outcome if reporting also fails. The demo does its work once per execution. When adapting to a multi-bundle scenario, put the success reporter after aggregation and choose which failures represent the whole run. [Make Skip handler](https://help.make.com/skip-error-handler)

If the scenario cannot attach an error route to the watched module, use the success reporter and configure a missed-run schedule in Sniff.
