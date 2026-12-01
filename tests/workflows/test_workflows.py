import json
import os
import re
import shutil
import subprocess

import pytest
import yaml

from conftest import (
    ACTIONS_DIRECTORY,
    ALL_WORKFLOWS,
    APPLICATION_STACKS,
    BUILD_SCRIPT,
    OWN_ACTION,
    PUBLIC_WORKFLOWS,
    REPOSITORY_ROOT,
    REUSABLE_WORKFLOWS,
    TRUNK_TRIGGERS,
    WORKFLOWS_DIRECTORY,
    credential_uses,
    invalid_step_references,
    jobs,
    load_script,
    load_workflow,
    run_actionlint,
    steps,
)

build_image = load_script(BUILD_SCRIPT)

APPLICATION_INPUTS = {
    "build-contexts": {"type": "string", "required": False, "default": ""},
    "build-runtime": {"type": "boolean", "required": False, "default": True},
}
TERRAFORM_INPUTS = {
    "directories": {"type": "string", "required": False, "default": '["."]'},
}
SECRET_WORKFLOWS = [f"{stack}.yml" for stack in APPLICATION_STACKS] + ["application.yml"]
EXPRESSION = re.compile(r"\$\{\{ (.+?) \}\}")
LOCAL_WORKFLOW = re.compile(r"\./\.github/workflows/[a-z-]+\.yml")


def called_workflows(name):
    return [job["uses"] for job in jobs(name) if "uses" in job]


def build_command_of(step):
    return step.get("with", {}).get("command")


def test_the_workflow_set_is_the_expected_one():
    assert sorted(path.name for path in WORKFLOWS_DIRECTORY.iterdir()) == sorted(ALL_WORKFLOWS)


def test_actionlint_reports_no_errors():
    files = [str(WORKFLOWS_DIRECTORY / name) for name in ALL_WORKFLOWS]
    result = run_actionlint(REPOSITORY_ROOT, *files)
    assert result.returncode == 0, result.stdout + result.stderr


@pytest.mark.parametrize(
    ("original", "replacement", "expected"),
    [
        (
            "      build-runtime: ${{ inputs.build-runtime }}",
            "      unknown-input: value",
            "unknown-input",
        ),
        (
            "      build-runtime: ${{ inputs.build-runtime }}",
            "      build-runtime: ${{ inputs.missing }}",
            "missing",
        ),
        (
            "      contexts-token: ${{ secrets.contexts-token }}",
            "      unknown-secret: ${{ secrets.contexts-token }}",
            "unknown-secret",
        ),
    ],
)
def test_actionlint_detects_broken_calls(original, replacement, expected, tmp_path):
    shutil.copytree(REPOSITORY_ROOT / ".github", tmp_path / ".github")
    (tmp_path / ".git").mkdir()
    workflow = tmp_path / ".github" / "workflows" / "java.yml"
    content = workflow.read_text(encoding="utf-8")
    assert original in content
    workflow.write_text(content.replace(original, replacement), encoding="utf-8")
    result = run_actionlint(tmp_path, ".github/workflows/java.yml")
    assert result.returncode == 1
    assert expected in result.stdout


@pytest.mark.parametrize("name", REUSABLE_WORKFLOWS)
def test_reusable_workflows_only_run_when_called(name):
    assert list(load_workflow(name)["on"]) == ["workflow_call"]


@pytest.mark.parametrize("name", REUSABLE_WORKFLOWS)
def test_inputs_match_the_contract(name):
    trigger = load_workflow(name)["on"]["workflow_call"]
    expected_keys = {"inputs", "secrets"} if name in SECRET_WORKFLOWS else {"inputs"}
    assert set(trigger) == expected_keys
    inputs = {
        key: {field: value for field, value in definition.items() if field != "description"}
        for key, definition in trigger["inputs"].items()
    }
    expected = TERRAFORM_INPUTS if name == "terraform.yml" else APPLICATION_INPUTS
    assert inputs == expected


@pytest.mark.parametrize("stack", APPLICATION_STACKS)
def test_application_stacks_delegate_every_input(stack):
    [job] = jobs(f"{stack}.yml")
    assert job == {
        "uses": "./.github/workflows/application.yml",
        "with": {key: f"${{{{ inputs.{key} }}}}" for key in APPLICATION_INPUTS},
        "secrets": {"contexts-token": "${{ secrets.contexts-token }}"},
    }


@pytest.mark.parametrize("name", ALL_WORKFLOWS)
def test_references_are_local_workflows_or_exact_actions(name):
    assert called_workflows(name) or steps(name)
    for reference in called_workflows(name):
        assert LOCAL_WORKFLOW.fullmatch(reference), reference
        assert (REPOSITORY_ROOT / reference).is_file(), reference
    assert invalid_step_references(load_workflow(name)) == []


@pytest.mark.parametrize("name", ALL_WORKFLOWS)
def test_permissions_are_read_only(name):
    assert load_workflow(name)["permissions"] == {"contents": "read"}
    assert all("permissions" not in job for job in jobs(name))


@pytest.mark.parametrize("name", ["terraform.yml", "ci.yml"])
def test_workflows_without_private_contexts_use_no_secrets(name):
    assert list(credential_uses(load_workflow(name))) == []
    assert "secrets" not in (WORKFLOWS_DIRECTORY / name).read_text(encoding="utf-8")


@pytest.mark.parametrize("stack", APPLICATION_STACKS)
def test_application_stacks_only_forward_the_contexts_token(stack):
    assert list(credential_uses(load_workflow(f"{stack}.yml"))) == [
        (("jobs", "application", "secrets", "contexts-token"), "${{ secrets.contexts-token }}")
    ]


@pytest.mark.parametrize("name", SECRET_WORKFLOWS)
def test_the_only_declared_secret_is_the_optional_contexts_token(name):
    secrets = load_workflow(name)["on"]["workflow_call"]["secrets"]
    assert list(secrets) == ["contexts-token"]
    assert secrets["contexts-token"]["required"] is False


def test_the_token_only_reaches_the_context_downloads():
    prefix = ("jobs", "docker", "steps")
    downloads = {
        (*prefix, f"context-{number}", "with", "token"): "${{ secrets.contexts-token || github.token }}"
        for number in range(1, build_image.MAX_CONTEXTS + 1)
    }
    uses = dict(credential_uses(load_workflow("application.yml")["jobs"], ("jobs",)))
    [provided] = [location for location in uses if location[-1] == "contexts-token-provided"]
    assert uses.pop(provided) == "${{ secrets.contexts-token != '' }}"
    assert uses == downloads


@pytest.mark.parametrize("name", ALL_WORKFLOWS)
def test_jobs_pass_secrets_only_by_name(name):
    by_name = {"contexts-token": "${{ secrets.contexts-token }}"}
    assert all(job.get("secrets", by_name) == by_name for job in jobs(name))


@pytest.mark.parametrize("name", ALL_WORKFLOWS)
def test_expressions_never_reach_a_shell_script(name):
    for step in steps(name):
        assert "${{" not in step.get("run", "")
        assert "shell" not in step


@pytest.mark.parametrize("name", ALL_WORKFLOWS)
def test_jobs_run_on_a_fixed_runner_with_a_timeout(name):
    for job in jobs(name):
        if "uses" not in job:
            assert job["runs-on"] == "ubuntu-24.04"
            assert job["timeout-minutes"] > 0


@pytest.mark.parametrize("name", ["application.yml", "terraform.yml"])
def test_checkouts_keep_no_credentials_and_no_submodules(name):
    checkouts = [step for step in steps(name) if step.get("uses", "").startswith("actions/checkout@")]
    assert checkouts
    for checkout in checkouts:
        assert checkout["with"]["persist-credentials"] is False
        assert set(checkout["with"]) <= {"repository", "path", "token", "persist-credentials"}
        assert "token" not in checkout["with"] or checkout.get("id", "").startswith("context-")


@pytest.mark.parametrize("name", ["application.yml", "terraform.yml"])
def test_the_caller_is_checked_out_apart_before_anything_else(name):
    caller, *others = [
        step for step in steps(name) if step.get("uses", "").startswith("actions/checkout@")
    ]
    assert caller == steps(name)[0]
    assert caller["with"] == {"path": "source", "persist-credentials": False}
    assert all(step.get("id", "").startswith("context-") for step in others)


def test_there_is_one_checkout_per_context_slot():
    slots = [step for step in steps("application.yml") if "contexts/" in step.get("with", {}).get("path", "")]
    assert len(slots) == build_image.MAX_CONTEXTS
    for number, step in enumerate(slots, start=1):
        assert step["if"] == f"steps.contexts.outputs.repository-{number} != ''"
        assert step["with"] == {
            "repository": f"${{{{ steps.contexts.outputs.repository-{number} }}}}",
            "path": f"contexts/${{{{ steps.contexts.outputs.name-{number} }}}}",
            "token": "${{ secrets.contexts-token || github.token }}",
            "persist-credentials": False,
        }


def test_only_the_final_image_depends_on_build_runtime():
    conditions = {
        build_command_of(step): step.get("if")
        for step in steps("application.yml")
        if OWN_ACTION.fullmatch(step.get("uses", ""))
    }
    assert conditions == {
        "slots": None,
        "explain": "failure() && steps.contexts.outcome == 'success'",
        "test": None,
        "runtime": "inputs.build-runtime",
    }


def test_terraform_version_matches_the_test_image():
    [setup] = [step for step in steps("terraform.yml") if "setup-terraform" in step.get("uses", "")]
    version = setup["with"]["terraform_version"]
    assert version == "1.17.2"
    dockerfile = (REPOSITORY_ROOT / "Dockerfile").read_text(encoding="utf-8")
    assert f"FROM hashicorp/terraform:{version} AS terraform" in dockerfile


def test_own_ci_follows_the_contract():
    workflow = load_workflow("ci.yml")
    assert workflow["on"] == TRUNK_TRIGGERS
    assert workflow["jobs"] == {
        "ci": {"uses": "./.github/workflows/python.yml", "with": {"build-runtime": False}}
    }


def readme_examples():
    readme = (REPOSITORY_ROOT / "README.md").read_text(encoding="utf-8")
    return re.findall(r"```yaml\n(.*?)```", readme, re.DOTALL)


def test_readme_examples_use_the_trunk_triggers():
    documents = [yaml.safe_load(example) for example in readme_examples()]
    triggers = [document[True] for document in documents if True in document]
    assert triggers
    assert all(trigger == TRUNK_TRIGGERS for trigger in triggers)


def test_readme_terraform_examples_use_the_root_and_standard_modules():
    inputs = [
        job.get("with", {}).get("directories")
        for example in readme_examples()
        for job in yaml.safe_load(example)["jobs"].values()
    ]
    examples = [json.loads(value) for value in inputs if value]
    assert examples
    for directories in examples:
        assert all(re.fullmatch(r"\.|modules/[a-z]+(-[a-z]+)*", item) for item in directories)


def test_readme_example_uses_existing_workflows_and_inputs():
    examples = readme_examples()
    assert examples
    for example in examples:
        for job in yaml.safe_load(example)["jobs"].values():
            match = re.fullmatch(
                r"Juferoga/techo-ci/\.github/workflows/([a-z]+\.yml)@main", job["uses"]
            )
            assert match and match[1] in PUBLIC_WORKFLOWS
            trigger = load_workflow(match[1])["on"]["workflow_call"]
            assert set(job.get("with", {})) <= set(trigger["inputs"])
            assert set(job.get("secrets", {})) <= set(trigger.get("secrets", {}))


class Runner:
    def __init__(self, workspace, actions_cache, environment):
        self.workspace = workspace
        self.actions_cache = actions_cache
        self.environment = environment
        self.inaccessible = set()
        self.outcomes = {}
        self.outputs = {}
        self.log = ""
        self.downloaded_actions = set()
        (workspace / "source").mkdir()

    def evaluate(self, expression, values):
        outcome = re.fullmatch(r"steps\.([a-z0-9-]+)\.outcome", expression)
        if outcome:
            return self.outcomes.get(outcome[1], "skipped")
        value = values[expression]
        return str(value).lower() if isinstance(value, bool) else str(value)

    def render(self, template, values):
        return EXPRESSION.sub(lambda match: self.evaluate(match[1], values), template)

    def shell(self, script, variables, directory):
        output_file = self.actions_cache / "github-output"
        output_file.write_text("", encoding="utf-8")
        result = subprocess.run(
            ["bash", "--noprofile", "--norc", "-eo", "pipefail", "-c", script],
            cwd=directory,
            env={
                **os.environ,
                **self.environment,
                **variables,
                "GITHUB_OUTPUT": str(output_file),
                "GITHUB_WORKSPACE": str(self.workspace),
            },
            capture_output=True,
            text=True,
            check=False,
        )
        self.log += result.stdout + result.stderr
        lines = output_file.read_text(encoding="utf-8").splitlines()
        return result.returncode == 0, dict(line.split("=", 1) for line in lines)

    def download_action(self, name):
        folder = self.actions_cache / "running-commit/.github/actions" / name
        if name not in self.downloaded_actions:
            ignored = shutil.ignore_patterns("__pycache__")
            shutil.copytree(ACTIONS_DIRECTORY / name, folder, ignore=ignored)
            self.downloaded_actions.add(name)
        return folder

    def use_action(self, name, given):
        folder = self.download_action(name)
        action = yaml.safe_load((folder / "action.yml").read_text(encoding="utf-8"))
        assert set(given) <= set(action["inputs"])
        values = {
            f"inputs.{key}": given.get(key, definition.get("default", ""))
            for key, definition in action["inputs"].items()
        }
        values["github.action_path"] = str(folder)
        values["github.workspace"] = str(self.workspace)
        succeeded = True
        for step in action["runs"]["steps"]:
            variables = {key: self.render(value, values) for key, value in step["env"].items()}
            directory = self.render(step["working-directory"], values)
            succeeded, produced = self.shell(step["run"], variables, directory)
            for key, value in produced.items():
                values[f"steps.{step.get('id')}.outputs.{key}"] = value
            if not succeeded:
                return False, {}
        outputs = {}
        for key, definition in action.get("outputs", {}).items():
            expression = EXPRESSION.fullmatch(definition["value"])[1]
            if expression in values:
                outputs[key] = values[expression]
        return succeeded, outputs

    def checkout(self, step):
        slot = re.fullmatch(r"context-(\d+)", step.get("id", ""))
        if not slot:
            return True
        repository = self.outputs.get(f"repository-{slot[1]}")
        if repository is None:
            self.outcomes[step["id"]] = "skipped"
            return True
        if repository in self.inaccessible:
            self.outcomes[step["id"]] = "failure"
            return False
        (self.workspace / "contexts" / self.outputs[f"name-{slot[1]}"]).mkdir(parents=True)
        self.outcomes[step["id"]] = "success"
        return True

    def applies(self, step, failed, values):
        condition = step.get("if", "")
        if condition.startswith("failure()"):
            return failed and self.outcomes.get("contexts") == "success"
        if failed:
            return False
        return condition != "inputs.build-runtime" or values["inputs.build-runtime"]

    def run(self, workflow, values):
        failed = False
        for step in steps(workflow):
            if not self.applies(step, failed, values):
                if "id" in step:
                    self.outcomes.setdefault(step["id"], "skipped")
                continue
            assert "run" not in step
            own = OWN_ACTION.fullmatch(step["uses"])
            if own:
                given = {
                    key: self.render(value, values) for key, value in step["with"].items()
                }
                given.update({
                    key: self.render(value, values)
                    for key, value in step.get("env", {}).items()
                    if key not in given
                })
                assert "env" not in step
                succeeded, outputs = self.use_action(own[1], given)
                if step.get("id") == "contexts":
                    self.outputs = outputs
                if "id" in step:
                    self.outcomes[step["id"]] = "success" if succeeded else "failure"
            else:
                succeeded = self.checkout(step)
            failed = failed or not succeeded
        return not failed


FAKE_TOKEN = "fake-contexts-token-for-tests"


def expressions(build_contexts="", build_runtime=True, token_provided=False):
    return {
        "inputs.build-contexts": build_contexts,
        "inputs.build-runtime": build_runtime,
        "secrets.contexts-token": FAKE_TOKEN if token_provided else "",
        "secrets.contexts-token != ''": token_provided,
    }


@pytest.fixture
def runner(tmp_path, fake_docker):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    actions_cache = tmp_path / "_actions"
    actions_cache.mkdir()
    return Runner(workspace, actions_cache, fake_docker.environment())


CONTRACT_CONTEXTS = "commons=Juferoga/techo-java-commons\nbrand=Juferoga/ud-manual-marca\n"


@pytest.mark.parametrize("build_runtime", [True, False])
def test_simulated_application_run(build_runtime, runner, fake_docker):
    assert runner.run("application.yml", expressions(CONTRACT_CONTEXTS, build_runtime)), runner.log
    shared = [
        "--build-context",
        "commons=contexts/commons",
        "--build-context",
        "brand=contexts/brand",
        "source",
    ]
    expected = [["buildx", "build", "--target", "test", *shared]]
    if build_runtime:
        expected.append(["buildx", "build", *shared])
    assert fake_docker.calls == expected
    assert runner.downloaded_actions == {"build-image"}
    assert "::error::" not in runner.log


def test_simulated_run_without_contexts_skips_every_download(runner, fake_docker):
    assert runner.run("application.yml", expressions()), runner.log
    assert runner.outputs == {}
    assert {runner.outcomes[f"context-{number}"] for number in range(1, 5)} == {"skipped"}
    assert fake_docker.calls == [
        ["buildx", "build", "--target", "test", "source"],
        ["buildx", "build", "source"],
    ]


@pytest.mark.parametrize("build_runtime", [True, False])
def test_the_token_never_reaches_the_builds_or_the_log(build_runtime, runner, fake_docker):
    values = expressions(CONTRACT_CONTEXTS, build_runtime, token_provided=True)
    assert runner.run("application.yml", values), runner.log
    assert fake_docker.environments
    assert FAKE_TOKEN not in str(fake_docker.calls)
    assert FAKE_TOKEN not in str(fake_docker.environments)
    assert FAKE_TOKEN not in runner.log
    written = [path for path in runner.workspace.parent.rglob("*") if path.is_file()]
    assert all(FAKE_TOKEN.encode() not in path.read_bytes() for path in written)


@pytest.mark.parametrize("token_provided", [True, False])
def test_simulated_run_explains_an_inaccessible_context(token_provided, runner, fake_docker):
    runner.inaccessible = {"Juferoga/techo-java-commons"}
    values = expressions(CONTRACT_CONTEXTS, token_provided=token_provided)
    assert not runner.run("application.yml", values)
    [message] = [line for line in runner.log.splitlines() if line.startswith("::error::")]
    assert "No se pudo descargar el contexto Juferoga/techo-java-commons." in message
    assert ("siga vigente" in message) is token_provided
    assert FAKE_TOKEN not in runner.log
    assert fake_docker.calls == []


def test_simulated_run_stops_on_malicious_contexts(runner, fake_docker):
    payload = "brand=Juferoga/repo\n$(touch canary)=a/b; touch canary"
    assert not runner.run("application.yml", expressions(payload))
    assert not list(runner.workspace.parent.rglob("canary"))
    assert runner.outputs == {}
    assert runner.log.count("::error::") == 1
    assert fake_docker.calls == []


def plant_hostile_files(workspace):
    payload = "import pathlib\npathlib.Path('canary').write_text('owned')\n"
    targets = [
        "json.py",
        "re.py",
        "shutil.py",
        "build_image.py",
        "validate_directories.py",
        ".github/actions/build-image/build_image.py",
        "source/json.py",
        "source/.github/actions/build-image/build_image.py",
        "source/.github/actions/validate-terraform/validate_directories.py",
    ]
    for target in targets:
        path = workspace / target
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(payload, encoding="utf-8")


def test_files_of_the_caller_cannot_replace_the_action_scripts(runner, fake_docker):
    plant_hostile_files(runner.workspace)
    runner.environment = {**runner.environment, "PYTHONPATH": str(runner.workspace)}
    assert runner.run("application.yml", expressions()), runner.log
    assert not list(runner.workspace.parent.rglob("canary"))
    assert len(fake_docker.calls) == 2


@pytest.mark.parametrize("directories", ['["."]', '["$(touch canary)"]'])
def test_simulated_terraform_run(directories, runner, fake_terraform):
    (runner.workspace / "source" / "main.tf").write_text("", encoding="utf-8")
    runner.environment = fake_terraform.environment()
    succeeded = runner.run("terraform.yml", {"inputs.directories": directories})
    assert runner.downloaded_actions == {"validate-terraform"}
    assert not list(runner.workspace.parent.rglob("canary"))
    if directories == '["."]':
        assert succeeded, runner.log
        assert [call[1] for call in fake_terraform.calls] == ["fmt", "init", "validate"]
    else:
        assert not succeeded
        assert fake_terraform.calls == []
