#!/usr/bin/env python3
import json
import os
import re
import subprocess
import sys
from pathlib import Path

SEGMENT_PATTERN = re.compile(r"[A-Za-z0-9._-]+")
CONFIGURATION_PATTERNS = ("*.tf", "*.tf.json")
TERRAFORM_STEPS = (
    ("fmt", "-check", "-diff", "-recursive"),
    ("init", "-backend=false", "-input=false"),
    ("validate",),
)


class InvalidInput(ValueError):
    pass


def is_safe_relative_path(path):
    if path == ".":
        return True
    return not path.startswith("-") and all(
        SEGMENT_PATTERN.fullmatch(segment) and segment not in {".", ".."}
        for segment in path.split("/")
    )


def parse_directories(raw):
    try:
        directories = json.loads(raw)
    except (ValueError, RecursionError):
        raise InvalidInput("directories no es JSON válido") from None
    if not isinstance(directories, list) or not directories:
        raise InvalidInput("directories debe ser un arreglo JSON con al menos una carpeta")
    for position, directory in enumerate(directories, start=1):
        if not isinstance(directory, str) or not is_safe_relative_path(directory):
            raise InvalidInput(
                f"directories, posición {position}: usa una ruta relativa dentro del repo"
            )
    return directories


def ensure_configurations(root, directories):
    resolved_root = root.resolve()
    for directory in directories:
        resolved = (resolved_root / directory).resolve()
        if not resolved.is_relative_to(resolved_root):
            raise InvalidInput(f"la carpeta {directory} sale del repo")
        if not any(any(resolved.glob(pattern)) for pattern in CONFIGURATION_PATTERNS):
            raise InvalidInput(f"la carpeta {directory} no tiene configuración de Terraform")


def run_terraform(root, directories):
    for directory in directories:
        for step in TERRAFORM_STEPS:
            print(f"terraform {step[0]} en {directory}", flush=True)
            command = ["terraform", f"-chdir={directory}", *step]
            status = subprocess.run(command, cwd=root, check=False).returncode
            if status != 0:
                print(f"::error::falló terraform {step[0]} en {directory}", flush=True)
                return status
    return 0


def main(arguments):
    if len(arguments) != 1:
        print("Uso: validate_directories.py <carpeta-del-repo>", file=sys.stderr)
        return 2
    root = Path(arguments[0])
    try:
        directories = parse_directories(os.environ.get("DIRECTORIES", ""))
        ensure_configurations(root, directories)
    except InvalidInput as error:
        print(f"::error::{error}", flush=True)
        return 1
    return run_terraform(root, directories)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
