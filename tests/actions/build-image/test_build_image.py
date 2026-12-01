import os
import subprocess
import sys

import pytest

from conftest import BUILD_SCRIPT, load_script

build_image = load_script(BUILD_SCRIPT)

BOTH_CONTEXTS = "commons=Juferoga/techo-java-commons\nbrand=Juferoga/ud-manual-marca\n"

MALICIOUS_VALUES = [
    "brand=Juferoga/ud-manual-marca; touch canary",
    "brand=Juferoga/ud-manual-marca && touch canary",
    "brand=$(touch canary)/repo",
    "brand=Juferoga/`touch canary`",
    "brand=Juferoga/repo|touch canary",
    "$(touch canary)=Juferoga/repo",
    'brand=Juferoga/repo"; touch canary; "',
    "brand=Juferoga/repo --push",
    "brand=Juferoga/repo,push=true",
    "--output=Juferoga/repo",
    "-brand=Juferoga/repo",
    "brand=-Juferoga/repo",
    "brand=../repo",
    "brand=Juferoga/..",
    "brand=Juferoga/.",
    "brand=Juferoga/repo/../../etc",
    "brand=/etc/passwd",
    "../brand=Juferoga/repo",
    "brand/..=Juferoga/repo",
    "brand=docker-image://alpine",
    "brand=https://example.test/repo.git",
    "brand=Juferoga/repo@main",
    "brand=Juferoga/repo=extra",
    "brand = Juferoga/repo",
    "brand=Juferoga",
    "brand=",
    "=Juferoga/repo",
    "Juferoga/repo",
    "Brand=Juferoga/repo",
    "node:22=Juferoga/repo",
    "brand=Juferoga/repo\u2028touch canary",
    "brand=Juferoga/repo\x00",
    "brand=Juferoga/repo\rname-2=x",
    "brand=Juferoga/repo\vother=Juferoga/repo",
    "bránd=Juferoga/repo",
    "brand=Juferogá/repo",
    "a" * 33 + "=Juferoga/repo",
    "commons=Juferoga/techo-java-commons\nbrand=Juferoga/repo; touch canary",
]


def run_script(action, raw, tmp_path, fake_docker, status=0):
    environment = {
        **os.environ,
        **fake_docker.environment(status),
        "BUILD_CONTEXTS": raw,
        "GITHUB_OUTPUT": str(tmp_path / "output"),
    }
    return subprocess.run(
        [sys.executable, "-I", str(BUILD_SCRIPT), action],
        cwd=tmp_path,
        env=environment,
        capture_output=True,
        text=True,
        check=False,
    )


@pytest.mark.parametrize("raw", ["", "\n", "  \n\t\n"])
def test_empty_input_has_no_contexts(raw):
    assert build_image.parse_build_contexts(raw) == {}


@pytest.mark.parametrize(
    "raw",
    [
        BOTH_CONTEXTS,
        BOTH_CONTEXTS.replace("\n", "\r\n"),
        "\n  commons=Juferoga/techo-java-commons  \n\n\tbrand=Juferoga/ud-manual-marca",
    ],
)
def test_contract_contexts_are_accepted_in_order(raw):
    assert list(build_image.parse_build_contexts(raw).items()) == [
        ("commons", "Juferoga/techo-java-commons"),
        ("brand", "Juferoga/ud-manual-marca"),
    ]


@pytest.mark.parametrize("repository", ["owner/.github", "owner/a.b_c-d", "a-b/c"])
def test_unusual_but_valid_repositories_are_accepted(repository):
    assert build_image.parse_build_contexts(f"brand={repository}") == {"brand": repository}


@pytest.mark.parametrize("raw", MALICIOUS_VALUES)
@pytest.mark.parametrize("action", ["slots", "test", "runtime"])
def test_malicious_input_is_rejected_without_side_effects(action, raw, tmp_path, fake_docker):
    if "\x00" in raw:
        with pytest.raises(build_image.InvalidInput):
            build_image.parse_build_contexts(raw)
        return
    result = run_script(action, raw, tmp_path, fake_docker)
    assert result.returncode == 1
    assert result.stdout.startswith("::error::build-contexts")
    assert len(result.stdout.splitlines()) == 1
    assert "canary" not in result.stdout
    assert not (tmp_path / "canary").exists()
    assert not (tmp_path / "output").exists()
    assert fake_docker.calls == []


@pytest.mark.parametrize("name", sorted(build_image.RESERVED_NAMES))
def test_reserved_names_are_rejected(name):
    with pytest.raises(build_image.InvalidInput, match="reservado"):
        build_image.parse_build_contexts(f"{name}=Juferoga/repo")


def test_repeated_names_are_rejected():
    with pytest.raises(build_image.InvalidInput, match="repetido"):
        build_image.parse_build_contexts("brand=Juferoga/a\nbrand=Juferoga/b")


def test_context_limit_is_enforced():
    lines = [f"context-{n}=Juferoga/repo" for n in range(build_image.MAX_CONTEXTS + 1)]
    assert len(build_image.parse_build_contexts("\n".join(lines[:-1]))) == 4
    with pytest.raises(build_image.InvalidInput, match="máximo"):
        build_image.parse_build_contexts("\n".join(lines))


def test_slots_writes_one_pair_per_context(tmp_path, fake_docker):
    result = run_script("slots", BOTH_CONTEXTS, tmp_path, fake_docker)
    assert result.returncode == 0, result.stdout + result.stderr
    assert (tmp_path / "output").read_text(encoding="utf-8").splitlines() == [
        "name-1=commons",
        "repository-1=Juferoga/techo-java-commons",
        "name-2=brand",
        "repository-2=Juferoga/ud-manual-marca",
    ]
    assert fake_docker.calls == []


@pytest.mark.parametrize(
    ("action", "target"), [("test", ["--target", "test"]), ("runtime", [])]
)
def test_build_passes_each_downloaded_context(action, target, tmp_path, fake_docker):
    for name in ("commons", "brand"):
        (tmp_path / "contexts" / name).mkdir(parents=True)
    result = run_script(action, BOTH_CONTEXTS, tmp_path, fake_docker)
    assert result.returncode == 0, result.stdout + result.stderr
    assert fake_docker.calls == [
        [
            "buildx",
            "build",
            *target,
            "--build-context",
            "commons=contexts/commons",
            "--build-context",
            "brand=contexts/brand",
            "source",
        ]
    ]


def test_build_without_contexts_only_uses_the_source(tmp_path, fake_docker):
    result = run_script("runtime", "", tmp_path, fake_docker)
    assert result.returncode == 0
    assert fake_docker.calls == [["buildx", "build", "source"]]


def test_build_fails_when_a_context_was_not_downloaded(tmp_path, fake_docker):
    result = run_script("test", BOTH_CONTEXTS, tmp_path, fake_docker)
    assert result.returncode == 1
    assert "no se descargó el contexto commons" in result.stdout
    assert fake_docker.calls == []


def test_build_propagates_the_docker_status(tmp_path, fake_docker):
    assert run_script("test", "", tmp_path, fake_docker, status=17).returncode == 17


@pytest.mark.parametrize(
    ("token_provided", "advice"),
    [("false", "define el secreto contexts-token"), ("true", "siga vigente")],
)
def test_explain_names_only_the_repository_that_failed(
    token_provided, advice, tmp_path, monkeypatch, capsys
):
    monkeypatch.setenv("BUILD_CONTEXTS", BOTH_CONTEXTS)
    monkeypatch.setenv("CONTEXT_OUTCOMES", "failure skipped  ")
    monkeypatch.setenv("CONTEXTS_TOKEN_PROVIDED", token_provided)
    monkeypatch.chdir(tmp_path)
    assert build_image.main(["explain"]) == 0
    [message] = capsys.readouterr().out.splitlines()
    assert message.startswith("::error::No se pudo descargar el contexto ")
    assert "Juferoga/techo-java-commons" in message
    assert "ud-manual-marca" not in message
    assert advice in message


@pytest.mark.parametrize("outcomes", ["", "success success", "success skipped skipped skipped"])
def test_explain_is_silent_when_no_download_failed(outcomes, monkeypatch, capsys):
    monkeypatch.setenv("BUILD_CONTEXTS", BOTH_CONTEXTS)
    monkeypatch.setenv("CONTEXT_OUTCOMES", outcomes)
    assert build_image.main(["explain"]) == 0
    assert capsys.readouterr().out == ""


@pytest.mark.parametrize("kind", ["directory", "file", "symlink"])
def test_git_metadata_of_contexts_never_reaches_the_build(kind, tmp_path, fake_docker):
    context = tmp_path / "contexts" / "brand"
    context.mkdir(parents=True)
    (context / "logo.svg").write_text("logo", encoding="utf-8")
    metadata = context / ".git"
    if kind == "directory":
        metadata.mkdir()
        (metadata / "config").write_text("extraheader = fake-token", encoding="utf-8")
    elif kind == "file":
        metadata.write_text("gitdir: elsewhere", encoding="utf-8")
    else:
        (tmp_path / "elsewhere").mkdir()
        (tmp_path / "elsewhere" / "keep").write_text("keep", encoding="utf-8")
        metadata.symlink_to(tmp_path / "elsewhere")
    result = run_script("test", "brand=Juferoga/ud-manual-marca", tmp_path, fake_docker)
    assert result.returncode == 0, result.stdout + result.stderr
    assert not metadata.exists() and not metadata.is_symlink()
    assert (context / "logo.svg").exists()
    assert kind != "symlink" or (tmp_path / "elsewhere" / "keep").exists()
    assert len(fake_docker.calls) == 1


@pytest.mark.parametrize("arguments", [[], ["push"], ["test", "runtime"]])
def test_unknown_usage_is_rejected(arguments, capsys):
    assert build_image.main(arguments) == 2
    assert "Uso" in capsys.readouterr().err


def test_main_writes_slots_in_process(tmp_path, monkeypatch):
    monkeypatch.setenv("BUILD_CONTEXTS", "brand=Juferoga/ud-manual-marca")
    monkeypatch.setenv("GITHUB_OUTPUT", str(tmp_path / "output"))
    assert build_image.main(["slots"]) == 0
    assert "name-1=brand" in (tmp_path / "output").read_text(encoding="utf-8")


def test_main_runs_docker_in_process(tmp_path, monkeypatch, fake_docker):
    for key, value in fake_docker.environment().items():
        monkeypatch.setenv(key, value)
    monkeypatch.setenv("BUILD_CONTEXTS", "brand=Juferoga/ud-manual-marca")
    monkeypatch.chdir(tmp_path)
    assert build_image.main(["test"]) == 1
    (tmp_path / "contexts" / "brand").mkdir(parents=True)
    assert build_image.main(["test"]) == 0
    assert len(fake_docker.calls) == 1
