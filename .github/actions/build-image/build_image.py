#!/usr/bin/env python3
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

MAX_CONTEXTS = 4
NAME_PATTERN = re.compile(r"[a-z][a-z0-9-]{0,31}")
REPOSITORY_PATTERN = re.compile(
    r"[A-Za-z0-9][A-Za-z0-9-]{0,38}/(?!\.{1,2}\Z)[A-Za-z0-9._-]{1,100}"
)
RESERVED_NAMES = frozenset({"context", "dockerfile", "runtime", "scratch", "test"})
TARGET_ARGUMENTS = {"test": ["--target", "test"], "runtime": []}
SOURCE_DIRECTORY = "source"
CONTEXTS_DIRECTORY = "contexts"
MISSING_TOKEN_ADVICE = (
    "Si el repo es privado, define el secreto contexts-token con un token de grano fino "
    "de solo lectura sobre ese repo. Si es público, revisa que el nombre exista."
)
REJECTED_TOKEN_ADVICE = (
    "Revisa que el repo exista y que el token de contexts-token siga vigente, "
    "incluya ese repo y tenga el permiso Contents de solo lectura."
)


class InvalidInput(ValueError):
    pass


def parse_build_contexts(raw):
    contexts = {}
    for number, line in enumerate(raw.split("\n"), start=1):
        entry = line.strip(" \t\r")
        if not entry:
            continue
        name, separator, repository = entry.partition("=")
        if not (
            separator
            and NAME_PATTERN.fullmatch(name)
            and REPOSITORY_PATTERN.fullmatch(repository)
        ):
            raise InvalidInput(
                f"build-contexts, línea {number}: usa la forma nombre=propietario/repo"
            )
        if name in RESERVED_NAMES:
            raise InvalidInput(f"build-contexts, línea {number}: el nombre está reservado")
        if name in contexts:
            raise InvalidInput(f"build-contexts, línea {number}: el nombre está repetido")
        contexts[name] = repository
    if len(contexts) > MAX_CONTEXTS:
        raise InvalidInput(f"build-contexts admite máximo {MAX_CONTEXTS} contextos")
    return contexts


def write_slots(contexts, output_file):
    with open(output_file, "a", encoding="utf-8") as output:
        for slot, (name, repository) in enumerate(contexts.items(), start=1):
            output.write(f"name-{slot}={name}\nrepository-{slot}={repository}\n")


def build_command(target, contexts):
    command = ["docker", "buildx", "build", *TARGET_ARGUMENTS[target]]
    for name in contexts:
        command += ["--build-context", f"{name}={CONTEXTS_DIRECTORY}/{name}"]
    return [*command, SOURCE_DIRECTORY]


def prepare_contexts(contexts):
    for name in contexts:
        folder = Path(CONTEXTS_DIRECTORY, name)
        if not folder.is_dir():
            raise InvalidInput(f"no se descargó el contexto {name}")
        remove_git_metadata(folder / ".git")


def remove_git_metadata(metadata):
    if metadata.is_dir() and not metadata.is_symlink():
        shutil.rmtree(metadata)
    else:
        metadata.unlink(missing_ok=True)


def explain_download_failure(contexts, outcomes, token_provided):
    advice = REJECTED_TOKEN_ADVICE if token_provided else MISSING_TOKEN_ADVICE
    for repository, outcome in zip(contexts.values(), outcomes):
        if outcome == "failure":
            print(f"::error::No se pudo descargar el contexto {repository}. {advice}", flush=True)


def main(arguments):
    actions = ["slots", "explain", *TARGET_ARGUMENTS]
    if len(arguments) != 1 or arguments[0] not in actions:
        print(f"Uso: build_image.py {'|'.join(actions)}", file=sys.stderr)
        return 2
    action = arguments[0]
    try:
        contexts = parse_build_contexts(os.environ.get("BUILD_CONTEXTS", ""))
        if action == "slots":
            write_slots(contexts, os.environ["GITHUB_OUTPUT"])
            return 0
        if action == "explain":
            explain_download_failure(
                contexts,
                os.environ.get("CONTEXT_OUTCOMES", "").split(),
                os.environ.get("CONTEXTS_TOKEN_PROVIDED") == "true",
            )
            return 0
        prepare_contexts(contexts)
    except InvalidInput as error:
        print(f"::error::{error}", flush=True)
        return 1
    return subprocess.run(build_command(action, contexts), check=False).returncode


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
