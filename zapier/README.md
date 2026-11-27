# Report successful Zap runs to Sniff

The final **Webhooks by Zapier** action sends the [success payload](success-payload.json). Sniff catches failures or a disabled Zap when the expected report is missing. The demo uses an eligible paid Zapier plan. [Zapier webhook actions](https://help.zapier.com/hc/en-us/articles/8496326446989-Send-webhooks-in-Zaps)

## Build the demo Zap

1. In a new Zap, add **Webhooks by Zapier** → **Catch Hook**. Leave **Pick off a Child Key** blank. Send a dummy object with a string `run_id` to the hook and select it as the trigger sample.
2. Add **Webhooks by Zapier** → **POST** as the final action. For a watched Zap, put this action after the existing work. Set the URL to the deployed test Sniff `/events` URL, **Payload Type** to **JSON**, **Wrap Request in Array** to **No**, and header **X-API-Key** to the deployed `API_KEY_ZAPIER` value.

   | Data key | Value |
   | --- | --- |
   | `platform` | `zapier` |
   | `workflow_external_id` | A fixed ID unique to this Zap, such as `sniff-zapier-demo` |
   | `workflow_name` | `Sniff Zapier demo` |
   | `run_id` | The trigger's `run_id` field from the data picker |
   | `status` | `success` |

3. Test the action, publish, and trigger two runs with different string IDs. The same trigger ID can be used to retry a report without creating a duplicate event. For a different trigger, map an ID that stays the same for a replay and differs for each logical run. Avoid using the time the reporter sends the request because it changes on retry.
4. Use the returned `workflow_id` to set `expected_every_minutes` and `grace_minutes` in Sniff. The controlled drill sends trigger requests one minute apart and uses one minute of grace. For a production Zap, match its expected schedule and allow for trigger delays.

Keep failure handling for the final reporter separate from the watched work. Add a custom handler to that action with a local **Code by Zapier → Run Javascript** step containing `return { report_delivered: false };`. The handler records the failed report without another outbound call. Publishing a Zap with a custom error handler disables its Autoreplay. Leave failures in upstream work on the missed-run path. [Zapier custom error handling](https://help.zapier.com/hc/en-us/articles/22495436062605-Set-up-custom-error-handling)
