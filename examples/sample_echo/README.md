# testpilot-sample-echo

The smallest useful TestPilot plugin. It needs no hardware.

| Plugin name | Shows |
|---|---|
| `sample_echo` | Four methods and one case file; core writes the report |
| `sample_echo_html` | The same plugin with its own report template (`report.html`) |

Production code imports only from `testpilot.api`.

## Try it

```bash
python3 -m venv .venv
.venv/bin/pip install testpilot_core-<version>-py3-none-any.whl ./examples/sample_echo

.venv/bin/testpilot list-cases sample_echo
.venv/bin/testpilot run sample_echo
.venv/bin/testpilot run sample_echo_html --repeat 3
.venv/bin/testpilot sample-echo-greet --name you
```

The last line of a run names the folder with `report.md` or `report.html`.

`core_check/` is a separate project. It checks testpilot-core itself.
