"""Compare what a probe run left behind with what the case file expects.

The plugin uses :func:`problems` inside a run. ``python -m testpilot_core_check.judge <dir>``
repeats it on the kept evidence without testpilot, so a core that turns every
result into Pass is still caught.
"""

import json
from pathlib import Path
import sys

import yaml

CASES = Path(__file__).with_name("cases")


def problems(expect, facts):
    """Return one line per difference; an empty list means the case holds."""
    bad = []
    for key, want in expect.items():
        got = facts[key]
        if key in ("output", "report"):
            bad += [f"{key} lacks {text!r}" for text in want if text not in got]
        elif got != want:
            bad.append(f"{key}: got {got!r}, want {want!r}")
    if facts["serialwrap_calls"]:
        bad.append(f"core called serialwrap: {facts['serialwrap_calls']}")
    return bad


def main(argv):
    """Judge every case file. A case without evidence is wrong; a control case must have problems."""
    wrong = 0
    for case in sorted(CASES.glob("*.yaml")):
        evidence = Path(argv[0], f"{case.stem}.json")
        if evidence.is_file():
            bad = problems(yaml.safe_load(case.read_text(encoding="utf-8"))["expect"], json.loads(evidence.read_text()))
            ok = bool(bad) is case.stem.startswith("control")
        else:
            ok, bad = False, ["no evidence"]
        wrong += not ok
        print("ok   " if ok else "WRONG", case.stem, *bad)
    return 1 if wrong else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
