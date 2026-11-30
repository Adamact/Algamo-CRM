from check_workflows import WORKFLOWS, workflow_problems

SHA = "3d3c42e5aac5ba805825da76410c181273ba90b1"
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
      - uses: docker://alpine:3.20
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


def test_the_repositorys_own_workflows_pass() -> None:
    files = sorted(WORKFLOWS.glob("*.yml"))
    assert files
    for path in files:
        assert workflow_problems(path.name, path.read_text(encoding="utf-8")) == []
