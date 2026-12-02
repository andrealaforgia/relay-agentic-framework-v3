"""What a file is, as far as its path and its first bytes say (I-1.5). Deterministic, with
a version: the same file is classified the same way by the same version, and a run
records which version classified it. It will be wrong sometimes, and says how it decided."""

from __future__ import annotations

from dataclasses import dataclass

VERSION = "1"
# How much of a file is read to classify it.
READ = 64 * 1024

_LANGUAGES = {
    ".py": "python", ".js": "javascript", ".mjs": "javascript", ".cjs": "javascript",
    ".ts": "typescript", ".tsx": "typescript", ".jsx": "javascript", ".java": "java",
    ".kt": "kotlin", ".go": "go", ".rs": "rust", ".rb": "ruby", ".php": "php", ".cs": "csharp",
    ".c": "c", ".h": "c", ".cpp": "cpp", ".cc": "cpp", ".hpp": "cpp", ".swift": "swift",
    ".scala": "scala", ".sh": "shell", ".bash": "shell", ".sql": "sql", ".ex": "elixir",
    ".exs": "elixir", ".clj": "clojure", ".hs": "haskell", ".lua": "lua", ".r": "r",
    ".m": "objective-c", ".dart": "dart", ".vue": "vue", ".svelte": "svelte",
}  # fmt: skip
_MANIFESTS = frozenset(
    {
        "pyproject.toml", "setup.py", "setup.cfg", "requirements.txt", "Pipfile", "package.json",
        "pom.xml", "build.gradle", "build.gradle.kts", "settings.gradle", "go.mod", "Cargo.toml",
        "Gemfile", "composer.json", "mix.exs", "Package.swift", "pubspec.yaml",
    }
)  # fmt: skip
_LOCKS = frozenset(
    {
        "uv.lock", "poetry.lock", "Pipfile.lock", "package-lock.json", "yarn.lock",
        "pnpm-lock.yaml", "go.sum", "Cargo.lock", "Gemfile.lock", "composer.lock", "mix.lock",
    }
)  # fmt: skip
_BUILD = frozenset(
    {"Makefile", "makefile", "Dockerfile", "Justfile", "Taskfile.yml", "CMakeLists.txt"}
)
_DOCUMENTS = frozenset({".md", ".rst", ".txt", ".adoc"})
_CONFIGURATION = frozenset(
    {".yml", ".yaml", ".toml", ".ini", ".cfg", ".json", ".xml", ".properties", ".conf"}
)
_TEST_DIRECTORIES = frozenset({"test", "tests", "spec", "specs", "__tests__", "e2e", "integration"})


@dataclass(frozen=True)
class Classified:
    # source, test, manifest, lockfile, build, ci, configuration, documentation,
    # binary, symlink, submodule, other.
    kind: str
    language: str | None
    # How it was decided: by its name, its place, or its first bytes.
    by: str


def of_path(path: str) -> Classified:
    """What a path says a file is, with no byte of it read."""
    parts = path.split("/")
    name = parts[-1]
    suffix = ("." + name.rsplit(".", 1)[1].lower()) if "." in name[1:] else ""
    language = _LANGUAGES.get(suffix)
    if name in _LOCKS:
        return Classified("lockfile", None, "its name")
    if name in _MANIFESTS:
        return Classified("manifest", None, "its name")
    if parts[0] == ".github" and "workflows" in parts or name in (".gitlab-ci.yml", "Jenkinsfile"):
        return Classified("ci", None, "its place")
    if parts[0] == ".circleci" or name == "azure-pipelines.yml":
        return Classified("ci", None, "its place")
    if name in _BUILD or name.startswith(("Dockerfile.", "docker-compose")):
        return Classified("build", None, "its name")
    if language is not None:
        stem = name.rsplit(".", 1)[0].lower()
        tested = (
            any(each in _TEST_DIRECTORIES for each in parts[:-1])
            or stem.startswith("test_")
            or stem.endswith(("_test", ".test", ".spec", "_spec"))
            or stem.endswith("test")
            and suffix in (".java", ".kt", ".cs")
        )
        return Classified("test" if tested else "source", language, "its name and place")
    if suffix in _DOCUMENTS or name in ("README", "LICENSE", "CHANGELOG", "NOTICE"):
        return Classified("documentation", None, "its name")
    if suffix in _CONFIGURATION or name.startswith("."):
        return Classified("configuration", None, "its name")
    return Classified("other", None, "nothing of its name")


def with_content(found: Classified, first: bytes) -> Classified:
    """The same, corrected by a file's first bytes: a NUL says it is binary, and a
    script's first line says its language where its name does not."""
    if b"\0" in first:
        return Classified("binary", None, "its first bytes")
    if found.kind == "other" and first.startswith(b"#!"):
        line = first.split(b"\n", 1)[0].decode("utf-8", "replace")
        for word, language in (("python", "python"), ("node", "javascript"), ("ruby", "ruby"),
                               ("bash", "shell"), ("/sh", "shell"), ("zsh", "shell")):  # fmt: skip
            if word in line:
                return Classified("source", language, "its first line")
    return found
