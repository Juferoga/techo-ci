import hashlib
import io
import os
import re
import tokenize
from pathlib import Path

import pytest
import yaml

from conftest import ENVIRONMENT_TAGS, REPOSITORY_ROOT

IGNORED_PARTS = {".git", "__pycache__", ".coverage", ".env"}
REPOSITORY_FILES = sorted(
    path
    for path in REPOSITORY_ROOT.rglob("*")
    if path.is_file() and not IGNORED_PARTS & set(path.relative_to(REPOSITORY_ROOT).parts)
)
DOCUMENTS = [path for path in REPOSITORY_FILES if path.suffix == ".md"]
PRODUCT_FILES = [
    path
    for path in REPOSITORY_FILES
    if path.name != "LICENSE" and path.relative_to(REPOSITORY_ROOT).parts[0] != "tests"
]
UNEXPECTED_CHARACTERS = re.compile("[^\\n -~áéíóúüñÁÉÍÓÚÜÑ¿¡]")
ABSOLUTE_PATH_ROOT = re.compile(r"(?<=[\s\"'=(`])/([A-Za-z][\w.-]*)(?=/)")
CONTAINER_ROOTS = {"bibliography", "bin", "usr"}
URL_SCHEME = re.compile(r"\b([a-z][a-z+.-]*)://")
VERSION_TAG = re.compile(r"(?<![\w-])(?:[a-z]+-)?v(?:\*|X\.Y\.Z)")
WORK_BRANCH = re.compile(r"\b(?:feature|hotfix)/[^\s`),.]*")
BRANCH_SHAPE = re.compile(r"(?:feature|hotfix)/<desc>-TECHO-<n>")
LICENSE_DIGEST = "8177f97513213526df2cf6184d8ff986c675afb514d4e68a404010521b880643"
EXACT_IMAGE = re.compile(r"[a-z0-9./-]+:v?\d+\.\d+\.\d+[a-z0-9._-]*")


def relative(path):
    return str(path.relative_to(REPOSITORY_ROOT))


def yaml_comments(text):
    covered = []
    for token in yaml.scan(text):
        covered.append((token.start_mark.index, token.end_mark.index))
    gaps = []
    position = 0
    for start, end in sorted(covered):
        gaps.append(text[position:start])
        position = max(position, end)
    gaps.append(text[position:])
    return [gap.strip() for gap in gaps if "#" in gap]


def shell_comments(text):
    return [
        line
        for number, line in enumerate(text.splitlines())
        if re.search(r"(^|\s)#", line) and not (number == 0 and line.startswith("#!"))
    ]


def python_comments(text):
    tokens = tokenize.generate_tokens(io.StringIO(text).readline)
    return [
        token.string
        for token in tokens
        if token.type == tokenize.COMMENT
        and not (token.start[0] == 1 and token.string.startswith("#!"))
    ]


def run_blocks(node):
    if isinstance(node, dict):
        for key, value in node.items():
            if key == "run":
                yield value
            else:
                yield from run_blocks(value)
    elif isinstance(node, list):
        for item in node:
            yield from run_blocks(item)


def comments_in(path):
    text = path.read_text(encoding="utf-8")
    if path.suffix in {".yml", ".yaml"}:
        embedded = [
            comment
            for block in run_blocks(yaml.safe_load(text))
            for comment in shell_comments(block)
        ]
        return yaml_comments(text) + embedded
    if path.suffix == ".py":
        return python_comments(text)
    if path.suffix == ".md":
        return re.findall(r"<!--.*?-->", text, re.DOTALL)
    return shell_comments(text)


@pytest.mark.parametrize("path", REPOSITORY_FILES, ids=relative)
def test_files_have_no_comments(path):
    assert comments_in(path) == []


@pytest.mark.parametrize(
    ("detector", "sample"),
    [
        (yaml_comments, "# note\nkey: value\n"),
        (yaml_comments, "key: value # note\n"),
        (yaml_comments, "key:\n  - a\n  # note\n  - b\n"),
        (shell_comments, "FROM image\n# syntax=docker\n"),
        (shell_comments, "echo ok # note\n"),
        (python_comments, "value = 1  # note\n"),
    ],
)
def test_comment_detectors_find_comments(detector, sample):
    assert detector(sample)


@pytest.mark.parametrize(
    ("detector", "sample"),
    [
        (yaml_comments, 'key: "a # b"\nrun: |\n  echo "$#"\n'),
        (shell_comments, "#!/bin/sh\necho ok\n"),
        (python_comments, '#!/usr/bin/env python3\nvalue = "# text"\n'),
    ],
)
def test_comment_detectors_ignore_valid_text(detector, sample):
    assert detector(sample) == []


@pytest.mark.parametrize("path", REPOSITORY_FILES, ids=relative)
def test_files_only_use_plain_spanish_characters(path):
    assert UNEXPECTED_CHARACTERS.findall(path.read_text(encoding="utf-8")) == []


@pytest.mark.parametrize("path", PRODUCT_FILES, ids=relative)
def test_absolute_paths_stay_inside_the_container(path):
    roots = set(ABSOLUTE_PATH_ROOT.findall(path.read_text(encoding="utf-8")))
    assert roots <= CONTAINER_ROOTS


@pytest.mark.parametrize("path", PRODUCT_FILES, ids=relative)
def test_urls_use_https(path):
    assert set(URL_SCHEME.findall(path.read_text(encoding="utf-8"))) <= {"https"}


@pytest.mark.parametrize(
    ("pattern", "sample", "found"),
    [
        (ABSOLUTE_PATH_ROOT, "ruta=/opt/ejemplo/archivo", ["opt"]),
        (URL_SCHEME, "ftp://example.test", ["ftp"]),
        (UNEXPECTED_CHARACTERS, "uno\u2192dos", ["\u2192"]),
    ],
)
def test_text_detectors_find_what_is_outside_the_allowed_set(pattern, sample, found):
    assert pattern.findall(sample) == found


def environment_tags(suffix):
    return {f"{prefix}{suffix}" for prefix in ENVIRONMENT_TAGS.values()}


def test_the_readme_names_exactly_the_environment_tags():
    readme = (REPOSITORY_ROOT / "README.md").read_text(encoding="utf-8")
    assert set(VERSION_TAG.findall(readme)) == environment_tags("*") | environment_tags("X.Y.Z")
    for environment, prefix in ENVIRONMENT_TAGS.items():
        assert f"| `{environment}` | `{prefix}X.Y.Z` |" in readme


def test_work_branches_follow_the_trunk_shape():
    named = [
        branch
        for path in DOCUMENTS
        for branch in WORK_BRANCH.findall(path.read_text(encoding="utf-8"))
    ]
    assert named
    assert all(BRANCH_SHAPE.fullmatch(branch) for branch in named), named


@pytest.mark.parametrize(
    "name",
    ["README.md", "PATRONES.md", "LICENSE", ".gitignore", ".env.example", ".github/workflows/ci.yml"],
)
def test_required_files_exist(name):
    assert (REPOSITORY_ROOT / name).read_text(encoding="utf-8").strip()


CITATION = re.compile(r"\[([A-Z0-9]+(?:-[A-Z0-9]+)+)\]\((https://[^)\s]+)\)")
BARE_IDENTIFIER = re.compile(r"\[([A-Z0-9]+(?:-[A-Z0-9]+)+)\](?!\()")
MARKDOWN_LINK = re.compile(r"\[[^\]]*\]\([^)]*\)")
BIBLIOGRAPHY_ENTRY = re.compile(
    r"^- \*\*\[([A-Z0-9-]+)\]\*\* [^\n]*?<(https://[^>]+)>", re.MULTILINE
)
OWN_DECISION = "Decisión propia del proyecto"
CITATION_TABLES = [("PATRONES.md", "# Patrones"), ("README.md", "## Decisiones")]


def table_rows(text, heading):
    section = text.split(heading + "\n", 1)[1].split("\n## ")[0]
    rows = [line for line in section.splitlines() if line.startswith("|")]
    return rows[2:]


def is_valid_support(cell):
    support = cell.strip()
    links = MARKDOWN_LINK.findall(support)
    if not all(CITATION.fullmatch(link) for link in links):
        return False
    return bool(CITATION.match(support)) or support.startswith(OWN_DECISION)


def repository_citations():
    return [
        citation
        for path in DOCUMENTS
        for citation in CITATION.findall(path.read_text(encoding="utf-8"))
    ]


def mismatched_citations(citations, bibliography):
    entries = dict(BIBLIOGRAPHY_ENTRY.findall(bibliography))
    return sorted({(key, link) for key, link in citations if entries.get(key) != link})


@pytest.mark.parametrize(("name", "heading"), CITATION_TABLES)
def test_every_pattern_and_decision_names_its_support(name, heading):
    rows = table_rows((REPOSITORY_ROOT / name).read_text(encoding="utf-8"), heading)
    assert rows
    for row in rows:
        assert is_valid_support(row.rstrip("|").rsplit("|", 1)[1]), row


@pytest.mark.parametrize(
    "cell",
    [
        "[EJEMPLO-UNO](https://example.test/uno): lo que dice. Matiz: lo que limita",
        "Decisión propia del proyecto",
        "Decisión propia del proyecto. Apoyo parcial: [EJEMPLO-UNO](https://example.test/uno)",
    ],
)
def test_well_formed_support_is_accepted(cell):
    assert is_valid_support(cell)


@pytest.mark.parametrize(
    "cell",
    [
        "",
        "Costumbre del equipo",
        "[EJEMPLO-UNO]",
        "[una guía](https://example.test/uno)",
        "[EJEMPLO-UNO](ruta/local.md)",
        "Decisión propia del proyecto, con [una guía](https://example.test/uno)",
        "Ver [EJEMPLO-UNO](https://example.test/uno)",
    ],
)
def test_malformed_support_is_rejected(cell):
    assert not is_valid_support(cell)


@pytest.mark.parametrize("path", DOCUMENTS, ids=relative)
def test_identifiers_always_come_with_their_link(path):
    assert BARE_IDENTIFIER.findall(path.read_text(encoding="utf-8")) == []


def test_each_identifier_has_a_single_link():
    citations = set(repository_citations())
    assert citations
    assert len(citations) == len({key for key, _ in citations})


def test_the_bibliography_comparison_detects_differences():
    bibliography = (
        '- **[EJEMPLO-UNO]** "Título". Autoría. <https://example.test/uno>\n'
        "  - Respalda: algo.\n"
    )
    matching = ("EJEMPLO-UNO", "https://example.test/uno")
    moved = ("EJEMPLO-UNO", "https://example.test/otro")
    unknown = ("EJEMPLO-DOS", "https://example.test/dos")
    assert mismatched_citations([matching], bibliography) == []
    assert mismatched_citations([matching, moved, unknown], bibliography) == [unknown, moved]


def test_citations_match_the_bibliography_when_it_is_available():
    directory = os.environ.get("BIBLIOGRAPHY_DIRECTORY", "")
    if not directory or not any(Path(directory).glob("*")):
        pytest.skip("la bibliografía no se pasó como contexto")
    bibliography = (Path(directory) / "referencias.md").read_text(encoding="utf-8")
    assert mismatched_citations(repository_citations(), bibliography) == []


def test_the_license_is_the_complete_gpl_version_2():
    content = (REPOSITORY_ROOT / "LICENSE").read_bytes()
    assert hashlib.sha256(content).hexdigest() == LICENSE_DIGEST
    readme = (REPOSITORY_ROOT / "README.md").read_text(encoding="utf-8")
    section = readme.split("\n## Licencia\n")[1]
    assert "`GPL-2.0-only`" in section
    assert "proyecto académico" in section


def test_the_docker_context_is_an_allow_list():
    first, *rest = (REPOSITORY_ROOT / ".dockerignore").read_text(encoding="utf-8").splitlines()
    assert first == "*"
    assert rest
    assert all(line.startswith("!") for line in rest)


def test_git_only_ignores_what_the_project_and_the_system_produce():
    ignored = (REPOSITORY_ROOT / ".gitignore").read_text(encoding="utf-8").splitlines()
    assert ignored == [".env", ".coverage", "__pycache__/", ".DS_Store"]


def test_images_have_exact_versions_and_the_test_stage_runs_everything():
    dockerfile = (REPOSITORY_ROOT / "Dockerfile").read_text(encoding="utf-8")
    images = re.findall(r"^FROM (\S+) AS \S+$", dockerfile, re.MULTILINE)
    assert len(images) == len(re.findall(r"^FROM ", dockerfile, re.MULTILINE))
    for image in images:
        assert image == "scratch" or EXACT_IMAGE.fullmatch(image), image
    test_stage = dockerfile.split(" AS test\n")[1]
    assert "RUN actionlint" in test_stage
    assert "RUN python -m pytest" in test_stage
