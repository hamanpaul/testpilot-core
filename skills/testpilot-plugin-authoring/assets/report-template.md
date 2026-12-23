# {{plugin_name}}: {{overall}} ({{status}})

{{reason}}

Rounds: {{rounds}}. Not run: {{not_run}}. Agent took over: {{agent_cases}}.

| Case | Duration | Round | Result | Type | Comment |
|---|---|---|---|---|---|
{{#rows}}
| {{case_id}} | {{duration}} | {{round}} | {{result}} | {{result_type}} | {{comment}} |
{{/rows}}

{{run_id}}, {{started_at}} to {{finished_at}}
