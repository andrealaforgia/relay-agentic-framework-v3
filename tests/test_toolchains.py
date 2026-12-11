"""The same flow in real toolchains: Relay knows none of them, and runs the project's own
commands. Each is skipped where its toolchain is not installed."""

from __future__ import annotations

import shutil

import pytest

from conftest import Project, builder, git, roadmap, verifier

LANGUAGES = {
    "rust": {
        "needs": "cargo",
        "init": [],  # proposed from Cargo.toml
        "project": {
            ".gitignore": "/target\n",
            "Cargo.toml": '[package]\nname = "calc"\nversion = "0.1.0"\nedition = "2021"\n',
            "src/lib.rs": "pub fn one() -> i32 { 1 }\n",
            "tests/one.rs": "#[test]\nfn one() { assert_eq!(calc::one(), 1); }\n",
        },
        "tests": {"tests/add.rs": "#[test]\nfn adds() { assert_eq!(calc::add(2, 3), 5); }\n"},
        "code": {
            "src/lib.rs": "pub fn one() -> i32 { 1 }\npub fn add(a: i32, b: i32) -> i32 { a + b }\n"
        },
    },
    "typescript": {
        "needs": "node",
        "init": ["--test", "node --test", "--setup", ""],
        "project": {
            "package.json": '{"name": "calc", "type": "module", "scripts": {"test": "node --test"}}\n',
            "one.test.ts": 'import test from "node:test";\nimport assert from "node:assert";\n'
            'test("one", () => assert.equal(1, 1));\n',
        },
        "tests": {
            "add.test.ts": 'import test from "node:test";\nimport assert from "node:assert";\n'
            'import { add } from "./add.ts";\n'
            'test("adds", () => assert.equal(add(2, 3), 5));\n'
        },
        "code": {"add.ts": "export function add(a: number, b: number): number { return a + b; }\n"},
    },
    "c++": {
        "needs": "c++",
        "init": [],  # proposed from the Makefile
        "project": {
            ".gitignore": "/build\n",
            "Makefile": "test:\n\t@mkdir -p build; set -e; for t in tests/*.cpp; do "
            "n=build/$$(basename $$t .cpp); c++ -std=c++17 -Isrc $$t -o $$n; ./$$n; done\n",
            "tests/one.cpp": "int main() { return 0; }\n",
        },
        "tests": {
            "tests/add.cpp": '#include "add.hpp"\nint main() { return add(2, 3) == 5 ? 0 : 1; }\n'
        },
        "code": {"src/add.hpp": "inline int add(int a, int b) { return a + b; }\n"},
    },
    "python": {
        "needs": "python3",
        "init": ["--test", "python3 -m unittest discover -s tests -t ."],
        "project": {
            "tests/__init__.py": "",
            "tests/test_one.py": "import unittest\n\nclass One(unittest.TestCase):\n"
            "    def test_one(self):\n        self.assertEqual(1, 1)\n",
        },
        "tests": {
            "tests/test_add.py": "import unittest\nfrom calc import add\n\n"
            "class Add(unittest.TestCase):\n    def test_adds(self):\n"
            "        self.assertEqual(add(2, 3), 5)\n"
        },
        "code": {"calc.py": "def add(a, b):\n    return a + b\n"},
    },
    "go": {
        "needs": "go",
        "init": [],  # proposed from go.mod
        "project": {
            "go.mod": "module calc\n\ngo 1.21\n",
            "one.go": "package calc\n\nfunc One() int { return 1 }\n",
        },
        "tests": {
            "add_test.go": 'package calc\n\nimport "testing"\n\n'
            'func TestAdd(t *testing.T) { if Add(2, 3) != 5 { t.Fatal("wrong") } }\n'
        },
        "code": {"add.go": "package calc\n\nfunc Add(a, b int) int { return a + b }\n"},
    },
}


@pytest.mark.parametrize("language", sorted(LANGUAGES))
def test_a_feature_is_delivered_in(language: str, project: Project) -> None:
    spec = LANGUAGES[language]
    if shutil.which(str(spec["needs"])) is None:
        pytest.skip(f"{spec['needs']} is not installed")
    if language == "typescript":
        version = int(__import__("subprocess").run(
            ["node", "-p", "process.versions.node.split('.')[0]"],
            capture_output=True, text=True,
        ).stdout.strip())  # fmt: skip
        if version < 23:
            pytest.skip("node runs TypeScript directly from version 23")
    project.commit(spec["project"], "start")  # type: ignore[arg-type]
    project.ok("init", *spec["init"])  # type: ignore[misc]
    git(project.root, "add", "relay.toml")
    git(project.root, "commit", "-q", "-m", "relay")

    project.script(roadmap("Add"), verifier(spec["tests"]), builder(spec["code"]))  # type: ignore[arg-type]
    project.ok("start", "add two numbers")
    out = project.ok("approve")
    assert project.status() == "tests_review", out
    assert project.state()["feature"]["iterations"][0]["red"]
    out = project.ok("approve")
    assert project.status() == "iteration_review", out
    project.ok("approve")
    assert project.status() == "done"
    for path in {**spec["tests"], **spec["code"]}:  # type: ignore[dict-item]
        assert (project.root / path).exists(), path
