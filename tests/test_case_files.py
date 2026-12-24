"""What a case file must hold, what a broken one does to its folder, and which cases a run selects."""
from __future__ import annotations

import pytest

from testpilot.api import (
    CaseValidationError,
    load_case,
    load_cases_dir,
    require_bool,
    require_mapping,
    require_non_empty_string,
    require_string_mapping,
    validate_case,
    validate_string_list,
)
from testpilot.core.results import CaseSelectionError, PluginContractError
from tests.demo import case, make_plugin, run

GOOD = "id: a\nname: a\nsteps: [{id: s, command: x}]\npass_criteria: [x]\n"
STEP = {"id": "s", "command": "x"}


def test_one_broken_file_rejects_the_whole_folder_and_is_named(tmp_path):
    (tmp_path / "good.yaml").write_text(GOOD)
    assert [found["id"] for found in load_cases_dir(tmp_path)] == ["a"]
    (tmp_path / "short.yaml").write_text("id: b\n")
    (tmp_path / "syntax.yml").write_text("id: [b\n")
    (tmp_path / "list.yaml").write_text("- id: b\n")
    (tmp_path / "latin.yaml").write_bytes(b"id: caf\xe9\n")
    (tmp_path / "_template.yaml").write_text("not a case")
    with pytest.raises(CaseValidationError) as raised:
        load_cases_dir(tmp_path)
    text = str(raised.value)
    assert text.startswith("4 invalid case file(s):\n")
    assert all(str(tmp_path / name) in text for name in ("short.yaml", "syntax.yml", "list.yaml", "latin.yaml"))
    assert "good.yaml" not in text and "_template" not in text


def test_a_plugin_can_bring_its_own_validator(tmp_path):
    def refuse(_case, source):
        raise CaseValidationError(f"{source}: not mine")

    (tmp_path / "good.yaml").write_text(GOOD)
    with pytest.raises(CaseValidationError, match="1 invalid case file.*\n.*good.yaml: not mine"):
        load_cases_dir(tmp_path, validator=refuse)


def test_a_plugin_without_a_cases_folder_has_no_cases(tmp_path):
    assert load_cases_dir(tmp_path / "cases") == []
    with pytest.raises(FileNotFoundError):
        load_case(tmp_path / "gone.yaml")


@pytest.mark.parametrize("change, message", [
    ({"topology": ["ap"]}, "topology must be a mapping"),
    ({"topology": {"links": []}}, "topology missing keys: {'devices'}"),
    ({"steps": []}, "steps must be a non-empty list"),
    ({"steps": ["x"]}, r"step\[0\] must be a mapping"),
    ({"steps": [{"command": "x"}]}, r"step\[0\] missing keys: {'id'}"),
    ({"steps": [STEP, {"id": "t"}]}, r"step\[1\] needs a command or an action"),
    ({"steps": [{"id": "s", "command": 5}]}, r"step\[0\] command must be a string or non-empty list"),
    ({"pass_criteria": []}, "pass_criteria must be a non-empty list"),
])
def test_a_case_says_what_is_wrong_and_where(change, message):
    good = {"id": "a", "name": "a", "steps": [STEP], "pass_criteria": ["x"]}
    validate_case(good)
    with pytest.raises(CaseValidationError, match=f"a.yaml: {message}"):
        validate_case({**good, **change}, "a.yaml")


@pytest.mark.parametrize("key", ["id", "name", "steps", "pass_criteria"])
def test_a_case_without_a_required_key_is_refused(key):
    case = {"id": "a", "name": "a", "steps": [STEP], "pass_criteria": ["x"]}
    del case[key]
    with pytest.raises(CaseValidationError, match=f"^a.yaml: missing required keys: {{'{key}'}}$"):
        validate_case(case, "a.yaml")


@pytest.mark.parametrize("check, value, clean", [
    (require_non_empty_string, " x ", "x"),
    (validate_string_list, [" x ", "y"], ["x", "y"]),
    (require_mapping, {}, {}),
    (require_string_mapping, {" a ": " x "}, {"a": "x"}),
    (require_bool, False, False),
])
def test_a_helper_returns_the_clean_value(check, value, clean):
    assert check(value, source="a.yaml", field="f") == clean


@pytest.mark.parametrize("check, value, message", [
    (require_non_empty_string, 5, "f must be a non-empty string"),
    (require_non_empty_string, "  ", "f must be a non-empty string"),
    (validate_string_list, "x", "f must be a list of non-empty strings"),
    (validate_string_list, [], "f must be a non-empty list of strings"),
    (validate_string_list, ["x", " "], r"f\[1\] must be a non-empty string"),
    (require_mapping, [], "f must be a mapping"),
    (require_string_mapping, {5: "x"}, "f keys must be non-empty strings"),
    (require_string_mapping, {"a": 5}, "f.a must be a non-empty string"),
    (require_bool, "false", "f must be a boolean"),
])
def test_a_helper_names_the_file_and_the_field(check, value, message):
    with pytest.raises(CaseValidationError, match=f"^a.yaml: {message}$"):
        check(value, source="a.yaml", field="f")


def test_a_plugin_decides_whether_empty_is_allowed():
    assert validate_string_list([], source="a.yaml", field="f", allow_empty=True) == []
    with pytest.raises(CaseValidationError, match="^a.yaml: f must be a non-empty mapping$"):
        require_mapping({}, source="a.yaml", field="f", allow_empty=False)


def test_a_run_selects_by_id_or_alias_and_nothing_else(tmp_path):
    plugin = make_plugin(tmp_path, [case("A"), case("B", aliases=["old-b"]), case("C")])
    assert [row["case_id"] for row in run(plugin, tmp_path, [" old-b ", "C"])["results"]] == ["B", "C"]


def test_an_unknown_case_id_stops_the_run_before_any_case(tmp_path):
    plugin = make_plugin(tmp_path)
    with pytest.raises(CaseSelectionError, match="no such case: nope, no; see 'testpilot list-cases demo'"):
        run(plugin, tmp_path, ["A", "nope", "no"])
    assert plugin.calls == []


@pytest.mark.parametrize("ids, message", [
    (["A", " "], "a selected case has no id"),
    (["a b", "a_b"], "case ids 'a b' and 'a_b' give the same file name"),
])
def test_cases_that_cannot_have_their_own_files_are_refused(tmp_path, ids, message):
    plugin = make_plugin(tmp_path, [case(case_id) for case_id in ids])
    with pytest.raises(PluginContractError, match=message):
        run(plugin, tmp_path)
    assert plugin.calls == []
