"""Compare what a probe run left behind with what the case file expects.

Pure functions: the plugin uses them inside a run, and `python -m
testpilot_core_check.judge <evidence dir>` uses them again afterwards without core.
"""
import json, pathlib, sys


def problems(expect, facts):
    bad = []
    for key, want in expect.items():
        got = facts.get(key)
        if key in ("output", "report"):
            bad += [f"{key} lacks {text!r}" for text in want if text not in facts[key]]
        elif key == "exit" and want == "nonzero":
            if got == 0: bad.append("exit 0, want non-zero")
        elif got != want:
            bad.append(f"{key}: got {got!r}, want {want!r}")
    if facts["serialwrap_calls"]: bad.append(f"core called serialwrap: {facts['serialwrap_calls']}")
    return bad


def main(argv):
    cases = pathlib.Path(__file__).with_name("cases")
    missing = {p.stem for p in cases.glob("*.yaml") if not p.stem.startswith(("_", "control"))} - {p.stem for p in pathlib.Path(argv[0]).glob("*.json")}
    for name in sorted(missing):
        print("WRONG", name, "no evidence")
    failed = len(missing)
    for path in sorted(pathlib.Path(argv[0]).glob("*.json")):
        saved = json.loads(path.read_text())
        bad = problems(saved["expect"], saved["facts"])
        wrong = bool(bad) is not saved.get("control", False)
        failed += wrong
        print("WRONG" if wrong else "ok   ", path.stem, *bad)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
