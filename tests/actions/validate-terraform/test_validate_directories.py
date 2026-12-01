import json
import os
import subprocess
import sys

import pytest

from conftest import TERRAFORM_SCRIPT, load_script

validate_directories = load_script(TERRAFORM_SCRIPT)

VALID_CONFIGURATION = 'resource "terraform_data" "example" {\n  input = "value"\n}\n'
UNFORMATTED_CONFIGURATION = 'resource "terraform_data" "example" {\ninput="value"\n}\n'
UNDECLARED_REFERENCE = 'resource "terraform_data" "example" {\n  input = var.missing\n}\n'

MALICIOUS_VALUES = [
    "",
    ".",
    '"."',
    "[]",
    "{}",
    "null",
    "[1]",
    "[null]",
    '[["."]]',
    '[""]',
    '[".."]',
    '["../outside"]',
    '["a/../../outside"]',
    '["/etc"]',
    '["./a"]',
    '["a/"]',
    '["a//b"]',
    '["~"]',
    '["-chdir"]',
    '["a b"]',
    '["a;touch canary"]',
    '["$(touch canary)"]',
    '["`touch canary`"]',
    '["a\\ntouch canary"]',
    '["a\\u0000"]',
    '[".", "$(touch canary)"]',
    '["."]; touch canary',
    "[" * 100000,
]


def create_configuration(root, directory, content=VALID_CONFIGURATION):
    folder = root / directory
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "main.tf").write_text(content, encoding="utf-8")


def run_script(raw, repository, extra_environment=None):
    environment = {
        **os.environ,
        "CHECKPOINT_DISABLE": "1",
        **(extra_environment or {}),
        "DIRECTORIES": raw,
    }
    return subprocess.run(
        [sys.executable, "-I", str(TERRAFORM_SCRIPT), str(repository)],
        cwd=repository.parent,
        env=environment,
        capture_output=True,
        text=True,
        check=False,
    )


@pytest.fixture
def repository(tmp_path):
    root = tmp_path / "source"
    root.mkdir()
    return root


@pytest.mark.parametrize(
    "directories",
    [["."], [".", "modules/red", "modules/servicio-ecs"], [".hidden/a_b-c.d"]],
)
def test_relative_directories_are_accepted(directories):
    assert validate_directories.parse_directories(json.dumps(directories)) == directories


@pytest.mark.parametrize("raw", MALICIOUS_VALUES)
def test_invalid_input_is_rejected(raw):
    with pytest.raises(validate_directories.InvalidInput):
        validate_directories.parse_directories(raw)


@pytest.mark.parametrize("raw", [value for value in MALICIOUS_VALUES if len(value) < 1000])
def test_invalid_input_never_reaches_terraform(raw, repository, fake_terraform):
    create_configuration(repository, ".")
    result = run_script(raw, repository, fake_terraform.environment())
    assert result.returncode == 1
    assert result.stdout.startswith("::error::directories")
    assert not list(repository.parent.rglob("canary"))
    assert fake_terraform.calls == []


def test_every_directory_runs_the_three_steps_in_order(repository, fake_terraform):
    directories = ["modules/servicio-ecs", "modules/red"]
    for directory in directories:
        create_configuration(repository, directory)
    result = run_script(json.dumps(directories), repository, fake_terraform.environment())
    assert result.returncode == 0, result.stdout + result.stderr
    assert fake_terraform.calls == [
        [f"-chdir={directory}", *step]
        for directory in directories
        for step in (
            ["fmt", "-check", "-diff", "-recursive"],
            ["init", "-backend=false", "-input=false"],
            ["validate"],
        )
    ]


def test_first_failure_stops_and_keeps_the_status(repository, fake_terraform):
    create_configuration(repository, ".")
    result = run_script('["."]', repository, fake_terraform.environment(status=3))
    assert result.returncode == 3
    assert len(fake_terraform.calls) == 1


@pytest.mark.parametrize("directory", ["missing", "empty"])
def test_directory_without_configuration_is_rejected(directory, repository, fake_terraform):
    (repository / "empty").mkdir()
    result = run_script(json.dumps([directory]), repository, fake_terraform.environment())
    assert result.returncode == 1
    assert "no tiene configuración" in result.stdout
    assert fake_terraform.calls == []


def test_symlink_that_leaves_the_repository_is_rejected(repository, fake_terraform):
    create_configuration(repository.parent, "outside")
    (repository / "link").symlink_to(repository.parent / "outside")
    result = run_script('["link"]', repository, fake_terraform.environment())
    assert result.returncode == 1
    assert "sale del repo" in result.stdout
    assert fake_terraform.calls == []


def test_real_terraform_accepts_a_valid_configuration(repository):
    create_configuration(repository, "a")
    create_configuration(repository, "b")
    result = run_script('["a", "b"]', repository)
    assert result.returncode == 0, result.stdout + result.stderr


@pytest.mark.parametrize(
    ("content", "failed_step"),
    [(UNFORMATTED_CONFIGURATION, "fmt"), (UNDECLARED_REFERENCE, "validate")],
)
def test_real_terraform_rejects_a_broken_configuration(content, failed_step, repository):
    create_configuration(repository, ".", content)
    result = run_script('["."]', repository)
    assert result.returncode != 0
    assert f"falló terraform {failed_step}" in result.stdout


def test_real_terraform_does_not_configure_the_backend(repository):
    backend = 'terraform {\n  backend "s3" {}\n}\n'
    create_configuration(repository, ".", backend)
    result = run_script('["."]', repository)
    assert result.returncode == 0, result.stdout + result.stderr


def test_main_validates_in_process(repository, monkeypatch, fake_terraform):
    create_configuration(repository, ".")
    for key, value in fake_terraform.environment().items():
        monkeypatch.setenv(key, value)
    monkeypatch.setenv("DIRECTORIES", '["."]')
    assert validate_directories.main([str(repository)]) == 0
    monkeypatch.setenv("DIRECTORIES", '["../x"]')
    assert validate_directories.main([str(repository)]) == 1
    monkeypatch.setenv("DIRECTORIES", '["missing"]')
    assert validate_directories.main([str(repository)]) == 1
    monkeypatch.setenv("DIRECTORIES", '["."]')
    monkeypatch.setenv("FAKE_STATUS", "5")
    assert validate_directories.main([str(repository)]) == 5


def test_missing_repository_argument_is_rejected(capsys):
    assert validate_directories.main([]) == 2
    assert "Uso" in capsys.readouterr().err
