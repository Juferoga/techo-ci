import importlib.util
import json
import os
import re
import stat
import subprocess
from pathlib import Path

import pytest
import yaml

REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
WORKFLOWS_DIRECTORY = REPOSITORY_ROOT / ".github" / "workflows"
ACTIONS_DIRECTORY = REPOSITORY_ROOT / ".github" / "actions"
BUILD_SCRIPT = ACTIONS_DIRECTORY / "build-image" / "build_image.py"
TERRAFORM_SCRIPT = ACTIONS_DIRECTORY / "validate-terraform" / "validate_directories.py"
OWN_ACTION = re.compile(r"\$/\.github/actions/([a-z-]+)")
THIRD_PARTY_ACTIONS = {
    "actions/checkout@v7.0.1",
    "docker/setup-buildx-action@v4.4.1",
    "hashicorp/setup-terraform@v4.0.1",
}
ENVIRONMENT_TAGS = {"dev": "dev-v", "staging": "staging-v", "prod": "v"}
TRUNK_TRIGGERS = {
    "push": {"branches": ["main"], "tags": [f"{prefix}*" for prefix in ENVIRONMENT_TAGS.values()]},
    "pull_request": None,
}

APPLICATION_STACKS = ["java", "node", "angular", "python"]
PUBLIC_WORKFLOWS = [f"{stack}.yml" for stack in APPLICATION_STACKS] + ["terraform.yml"]
REUSABLE_WORKFLOWS = [*PUBLIC_WORKFLOWS, "application.yml"]
ALL_WORKFLOWS = [*REUSABLE_WORKFLOWS, "ci.yml"]

FAKE_COMMAND = """#!/usr/bin/env -S python3 -I
import json
import os
import sys

with open(os.environ["CALLS_FILE"], "a", encoding="utf-8") as calls:
    calls.write(json.dumps(sys.argv[1:]) + "\\n")
with open(os.environ["CALLS_FILE"] + ".environment", "a", encoding="utf-8") as environments:
    environments.write(json.dumps(dict(os.environ)) + "\\n")
sys.exit(int(os.environ.get("FAKE_STATUS", "0")))
"""


def load_script(path):
    specification = importlib.util.spec_from_file_location(path.stem, path)
    module = importlib.util.module_from_spec(specification)
    specification.loader.exec_module(module)
    return module


def load_workflow(name):
    document = yaml.safe_load((WORKFLOWS_DIRECTORY / name).read_text(encoding="utf-8"))
    document["on"] = document.pop(True)
    return document


def load_action(name):
    return yaml.safe_load((ACTIONS_DIRECTORY / name / "action.yml").read_text(encoding="utf-8"))


def action_names():
    return sorted(path.name for path in ACTIONS_DIRECTORY.iterdir())


def jobs(name):
    return load_workflow(name)["jobs"].values()


def steps(name):
    return [step for job in jobs(name) for step in job.get("steps", [])]


def step_references(document):
    nested = [step for job in document.get("jobs", {}).values() for step in job.get("steps", [])]
    nested += document.get("runs", {}).get("steps", [])
    return [step["uses"] for step in nested if "uses" in step]


def is_allowed_reference(reference):
    own = OWN_ACTION.fullmatch(reference)
    if own:
        return (ACTIONS_DIRECTORY / own[1] / "action.yml").is_file()
    return reference in THIRD_PARTY_ACTIONS


def invalid_step_references(document):
    return [item for item in step_references(document) if not is_allowed_reference(item)]


def credential_uses(node, location=()):
    if isinstance(node, dict):
        for key, value in node.items():
            yield from credential_uses(value, (*location, str(key)))
    elif isinstance(node, list):
        for position, item in enumerate(node):
            label = item.get("id", position) if isinstance(item, dict) else position
            yield from credential_uses(item, (*location, str(label)))
    elif isinstance(node, str) and re.search(r"secrets|github\.token", node):
        yield location, node


def run_actionlint(directory, *files):
    return subprocess.run(
        ["actionlint", "-shellcheck=shellcheck", "-pyflakes=", "-no-color", *files],
        cwd=directory,
        capture_output=True,
        text=True,
        check=False,
    )


class FakeCommand:
    def __init__(self, directory, name):
        self.directory = directory / "bin"
        self.directory.mkdir(exist_ok=True)
        self.calls_file = directory / f"{name}-calls.jsonl"
        executable = self.directory / name
        executable.write_text(FAKE_COMMAND, encoding="utf-8")
        executable.chmod(executable.stat().st_mode | stat.S_IXUSR)

    def environment(self, status=0):
        return {
            "PATH": f"{self.directory}{os.pathsep}{os.environ['PATH']}",
            "CALLS_FILE": str(self.calls_file),
            "FAKE_STATUS": str(status),
        }

    @property
    def calls(self):
        return read_json_lines(self.calls_file)

    @property
    def environments(self):
        return read_json_lines(Path(f"{self.calls_file}.environment"))


def read_json_lines(path):
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


@pytest.fixture
def fake_docker(tmp_path):
    return FakeCommand(tmp_path, "docker")


@pytest.fixture
def fake_terraform(tmp_path):
    return FakeCommand(tmp_path, "terraform")
