import re
import shutil
import subprocess

import pytest
import yaml

from conftest import (
    ACTIONS_DIRECTORY,
    ALL_WORKFLOWS,
    BUILD_SCRIPT,
    OWN_ACTION,
    REPOSITORY_ROOT,
    THIRD_PARTY_ACTIONS,
    WORKFLOWS_DIRECTORY,
    action_names,
    credential_uses,
    invalid_step_references,
    load_action,
    load_script,
    load_workflow,
    run_actionlint,
    steps,
)

build_image = load_script(BUILD_SCRIPT)

SCRIPTS = {
    "build-image": ("build_image.py", ' "$COMMAND"'),
    "validate-terraform": ("validate_directories.py", " source"),
}
DEFINITIONS = [WORKFLOWS_DIRECTORY / name for name in ALL_WORKFLOWS] + [
    ACTIONS_DIRECTORY / name / "action.yml" for name in SCRIPTS
]
BUILD = "$/.github/actions/build-image"
VALIDATE = "$/.github/actions/validate-terraform"
STACK_CALL = "./.github/workflows/application.yml"
MISSING_REF_NOTICE = (
    'specifying action "{reference}" in invalid format because ref is missing. '
    'available formats are "{{owner}}/{{repo}}@{{ref}}" or "{{owner}}/{{repo}}/{{path}}@{{ref}}"'
)
OWN_ACTION_STEPS = [
    (workflow, position, OWN_ACTION.fullmatch(step["uses"])[1])
    for workflow in ALL_WORKFLOWS
    for position, step in enumerate(steps(workflow))
    if OWN_ACTION.fullmatch(step.get("uses", ""))
]
ALTERED_REFERENCES = ["{reference}@referencia", "{reference}-extra", "{reference}/extra"]


def relative(path):
    return str(path.relative_to(REPOSITORY_ROOT))


def copy_definitions(destination):
    shutil.copytree(REPOSITORY_ROOT / ".github", destination / ".github")
    (destination / ".git").mkdir()


def test_the_action_set_is_the_expected_one():
    assert action_names() == sorted(SCRIPTS)


def test_every_own_action_is_used_by_a_workflow():
    assert {name for _, _, name in OWN_ACTION_STEPS} == set(SCRIPTS)


@pytest.mark.parametrize("path", DEFINITIONS, ids=relative)
def test_step_references_are_exact_or_point_to_this_repository(path):
    assert invalid_step_references(yaml.safe_load(path.read_text(encoding="utf-8"))) == []


@pytest.mark.parametrize(("workflow", "position", "name"), OWN_ACTION_STEPS)
def test_own_actions_use_the_self_repository_form(workflow, position, name):
    assert steps(workflow)[position]["uses"] == f"$/.github/actions/{name}"


@pytest.mark.parametrize("form", ALTERED_REFERENCES)
@pytest.mark.parametrize(("workflow", "position", "name"), OWN_ACTION_STEPS)
def test_an_altered_step_reference_is_detected(workflow, position, name, form):
    document = load_workflow(workflow)
    [job] = document["jobs"].values()
    altered = form.format(reference=f"$/.github/actions/{name}")
    job["steps"][position]["uses"] = altered
    assert invalid_step_references(document) == [altered]


@pytest.mark.parametrize("reference", sorted(THIRD_PARTY_ACTIONS))
def test_third_party_actions_have_an_exact_version(reference):
    assert re.fullmatch(r"[a-z-]+/[a-z-]+@v\d+\.\d+\.\d+", reference)


def test_every_allowed_third_party_action_is_used():
    used = {step["uses"] for workflow in ALL_WORKFLOWS for step in steps(workflow) if "uses" in step}
    assert {item for item in used if not OWN_ACTION.fullmatch(item)} == THIRD_PARTY_ACTIONS


@pytest.mark.parametrize("name", sorted(SCRIPTS))
def test_an_invalid_reference_inside_a_composite_action_is_detected(name):
    action = load_action(name)
    action["runs"]["steps"].append({"uses": "$/.github/actions/other"})
    assert invalid_step_references(action) == ["$/.github/actions/other"]


def lint(directory, *names):
    files = [f".github/workflows/{name}" for name in names]
    result = run_actionlint(directory, "-oneline", *files)
    return result.returncode, result.stdout.splitlines()


def change(directory, workflow, original, replacement):
    target = directory / ".github" / "workflows" / workflow
    content = target.read_text(encoding="utf-8")
    assert original in content
    target.write_text(content.replace(original, replacement, 1), encoding="utf-8")


def exceptions():
    path = REPOSITORY_ROOT / ".github" / "actionlint.yaml"
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def test_the_actionlint_exception_has_one_entry_per_own_action_and_file():
    used = {}
    for workflow, _, name in OWN_ACTION_STEPS:
        used.setdefault(f".github/workflows/{workflow}", set()).add(name)
    configuration = exceptions()
    assert list(configuration) == ["paths"]
    assert set(configuration["paths"]) == set(used)
    for path, settings in configuration["paths"].items():
        assert list(settings) == ["ignore"]
        assert len(settings["ignore"]) == len(used[path])
        for name in used[path]:
            notice = MISSING_REF_NOTICE.format(reference=f"$/.github/actions/{name}")
            [pattern] = [item for item in settings["ignore"] if re.search(item, notice)]
            assert pattern.startswith("^") and pattern.endswith("$")
            for other in (f"{name}-extra", f"{name}/extra", "other"):
                reference = f"$/.github/actions/{other}"
                assert not re.search(pattern, MISSING_REF_NOTICE.format(reference=reference))


def test_the_exception_only_hides_the_notices_about_own_actions(tmp_path):
    copy_definitions(tmp_path)
    (tmp_path / ".github" / "actionlint.yaml").unlink()
    status, lines = lint(tmp_path, *ALL_WORKFLOWS)
    assert status == 1
    expected = [
        (workflow, MISSING_REF_NOTICE.format(reference=f"$/.github/actions/{name}"))
        for workflow, _, name in OWN_ACTION_STEPS
    ]
    reported = []
    for line in lines:
        location, message = line.split(": ", 1)
        workflow = location.split(":")[0].rsplit("/", 1)[1]
        reported.append((workflow, message.removesuffix(" [action]")))
    assert sorted(reported) == sorted(expected)


@pytest.mark.parametrize(
    ("workflow", "original", "replacement"),
    [
        ("application.yml", BUILD, "$/.github/actions/other"),
        ("application.yml", BUILD, f"{BUILD}-extra"),
        ("application.yml", BUILD, f"{BUILD}/extra"),
        ("application.yml", BUILD, VALIDATE),
        ("terraform.yml", VALIDATE, BUILD),
        ("application.yml", "actions/checkout@v7.0.1", "actions/checkout"),
        ("java.yml", STACK_CALL, "$/.github/workflows/application.yml"),
        ("java.yml", STACK_CALL, "./.github/workflows/missing.yml"),
    ],
)
def test_other_invalid_references_still_fail(workflow, original, replacement, tmp_path):
    copy_definitions(tmp_path)
    change(tmp_path, workflow, original, replacement)
    status, lines = lint(tmp_path, workflow)
    assert status == 1
    [line] = lines
    assert replacement in line


@pytest.mark.parametrize("reference", [BUILD, VALIDATE])
def test_the_exception_does_not_reach_other_files(reference, tmp_path):
    copy_definitions(tmp_path)
    (tmp_path / ".github" / "workflows" / "other.yml").write_text(
        "on: push\njobs:\n  other:\n    runs-on: ubuntu-24.04\n"
        f"    steps:\n      - uses: {reference}\n",
        encoding="utf-8",
    )
    status, lines = lint(tmp_path, "other.yml")
    assert status == 1
    [line] = lines
    assert MISSING_REF_NOTICE.format(reference=reference) in line


def test_other_errors_in_an_excepted_file_still_fail(tmp_path):
    copy_definitions(tmp_path)
    change(tmp_path, "application.yml", "inputs.build-contexts }}", "inputs.missing }}")
    status, lines = lint(tmp_path, "application.yml")
    assert status == 1
    [line] = lines
    assert "missing" in line


@pytest.mark.parametrize("name", sorted(SCRIPTS))
def test_each_action_only_runs_the_script_in_its_own_folder(name):
    script, arguments = SCRIPTS[name]
    action = load_action(name)
    assert action["runs"]["using"] == "composite"
    [step] = action["runs"]["steps"]
    assert set(step) <= {"name", "id", "shell", "working-directory", "env", "run"}
    assert step["shell"] == "bash"
    assert step["working-directory"] == "${{ github.workspace }}"
    assert step["env"]["ACTION_PATH"] == "${{ github.action_path }}"
    assert step["run"] == f'python3 -I "$ACTION_PATH/{script}"{arguments}'
    files = {path.name for path in (ACTIONS_DIRECTORY / name).iterdir()}
    assert files - {"__pycache__"} == {"action.yml", script}
    assert ".." not in (ACTIONS_DIRECTORY / name / "action.yml").read_text(encoding="utf-8")


@pytest.mark.parametrize("name", sorted(SCRIPTS))
def test_expressions_only_reach_action_scripts_through_variables(name, tmp_path):
    for step in load_action(name)["runs"]["steps"]:
        assert "${{" not in step["run"]
        script = tmp_path / "step.sh"
        script.write_text("#!/usr/bin/env bash\n" + step["run"] + "\n", encoding="utf-8")
        result = subprocess.run(
            ["shellcheck", str(script)],
            capture_output=True,
            text=True,
            check=False,
        )
        assert result.returncode == 0, result.stdout


@pytest.mark.parametrize("name", sorted(SCRIPTS))
def test_actions_never_receive_a_credential(name):
    action = load_action(name)
    assert list(credential_uses(action["runs"])) == []
    assert "token" not in action["inputs"]
    assert "contexts-token" not in action["inputs"]


@pytest.mark.parametrize("name", sorted(SCRIPTS))
def test_every_declared_input_reaches_the_script(name):
    action = load_action(name)
    [step] = action["runs"]["steps"]
    forwarded = set(step["env"].values()) - {"${{ github.action_path }}"}
    assert forwarded == {f"${{{{ inputs.{key} }}}}" for key in action["inputs"]}


@pytest.mark.parametrize(("workflow", "position", "name"), OWN_ACTION_STEPS)
def test_workflows_pass_only_declared_inputs(workflow, position, name):
    given = set(steps(workflow)[position]["with"])
    declared = load_action(name)["inputs"]
    required = {key for key, definition in declared.items() if definition["required"]}
    assert required <= given <= set(declared)


def test_workflows_read_only_declared_outputs():
    text = (WORKFLOWS_DIRECTORY / "application.yml").read_text(encoding="utf-8")
    consumed = set(re.findall(r"steps\.contexts\.outputs\.([a-z0-9-]+)", text))
    assert consumed == set(load_action("build-image")["outputs"])


def test_the_build_action_exposes_every_slot():
    outputs = load_action("build-image")["outputs"]
    expected = {
        f"{kind}-{slot}"
        for kind in ("name", "repository")
        for slot in range(1, build_image.MAX_CONTEXTS + 1)
    }
    assert set(outputs) == expected
    for key, definition in outputs.items():
        assert definition["value"] == f"${{{{ steps.build-image.outputs.{key} }}}}"
