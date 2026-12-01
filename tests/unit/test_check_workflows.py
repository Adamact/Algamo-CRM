import pytest

from check_workflows import WORKFLOWS, workflow_problems

SHA = "3d3c42e5aac5ba805825da76410c181273ba90b1"
DIGEST = "ce81150802644ddfac1db4da9e63be6f2a3818aa6ee98a7a28838aeea65dc37a"
GOOD = f"""
name: CI
on:
  pull_request:
permissions:
  contents: read
jobs:
  test:
    steps:
      - uses: actions/checkout@{SHA} # v7.0.1
      - uses: github/codeql-action/init@{SHA}
      - uses: ./.github/actions/local
      - uses: docker://alpine:3.20@sha256:{DIGEST}
    services:
      postgres:
        image: postgres:16@sha256:{DIGEST}
      # never pull_request_target (a comment is fine)
"""


def test_a_hardened_workflow_passes() -> None:
    assert workflow_problems("ci.yml", GOOD) == []


def test_tag_and_branch_references_fail() -> None:
    text = GOOD + "      - uses: actions/checkout@v4\n      - uses: actions/setup-node@main\n"
    problems = workflow_problems("ci.yml", text)
    assert len(problems) == 2
    assert "actions/checkout@v4" in problems[0] and "not pinned" in problems[0]


def test_missing_permissions_fails() -> None:
    text = GOOD.replace("permissions:\n  contents: read\n", "")
    assert workflow_problems("ci.yml", text) == [
        "ci.yml: no top-level `permissions:` (set `contents: read`)"
    ]


def test_job_level_permissions_alone_do_not_count() -> None:
    text = GOOD.replace("permissions:\n  contents: read\n", "") + "    permissions:\n      x: y\n"
    assert any("top-level" in p for p in workflow_problems("ci.yml", text))


def test_pull_request_target_fails() -> None:
    text = GOOD.replace("  pull_request:\n", "  pull_request_target:\n")
    assert any("pull_request_target" in p for p in workflow_problems("ci.yml", text))


@pytest.mark.parametrize(
    "line",
    [
        "        image: postgres:16",
        "        image: postgres",
        "        image: 'ghcr.io/exempel/tool:1.2'",
        "    container: node:22",
        "      - uses: docker://alpine:3.20",
        "        image: postgres:16@sha256:abc123",
    ],
)
def test_images_without_a_digest_fail(line: str) -> None:
    problems = workflow_problems("ci.yml", GOOD + line + "\n")
    assert len(problems) == 1 and "not pinned by digest" in problems[0]


def test_a_container_mapping_is_judged_by_its_image() -> None:
    text = GOOD + f"    container:\n      image: node:22@sha256:{DIGEST}\n"
    assert workflow_problems("ci.yml", text) == []


@pytest.mark.parametrize(
    "permissions",
    ["permissions: write-all", "    permissions: write-all", 'permissions: "write-all"'],
)
def test_write_all_fails(permissions: str) -> None:
    problems = workflow_problems("ci.yml", GOOD + permissions + "\n")
    assert any("write-all" in p for p in problems)


def test_write_scopes_fail_unless_listed() -> None:
    job = "    permissions:\n      contents: write\n      pull-requests: write\n"
    problems = workflow_problems("ci.yml", GOOD + job)
    assert len(problems) == 2 and all("write scope" in p for p in problems)

    top_level = GOOD.replace("  contents: read\n", "  contents: write\n")
    assert any("write scope `contents`" in p for p in workflow_problems("ci.yml", top_level))

    scanning = "    permissions:\n      contents: read\n      security-events: write\n"
    assert workflow_problems("codeql.yml", GOOD + scanning) == []
    assert len(workflow_problems("ci.yml", GOOD + scanning)) == 1


def test_the_repositorys_own_workflows_pass() -> None:
    files = sorted(WORKFLOWS.glob("*.yml"))
    assert files
    for path in files:
        assert workflow_problems(path.name, path.read_text(encoding="utf-8")) == []
