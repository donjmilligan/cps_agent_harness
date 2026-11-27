"""Stale references/ and scripts/ links in skills; dated vendor model pins anywhere."""

from __future__ import annotations

import pytest

from cps_harness.lint import content
from cps_harness.lint.findings import ERROR

from ._helpers import of, run, skill

CUE = "Use when testing links."


def test_missing_references_file_is_an_error(tree):
    body = "Read [the guide](references/guide.md) first.\n"
    found = of(run(tree({"skills/s/SKILL.md": skill("s", CUE, body)})), "skill-link")
    assert [(f.path, f.severity) for f in found] == [(".agents/skills/s/SKILL.md", ERROR)]
    # Line numbers count the frontmatter: the body line is line 5 of the file.
    assert "line 5: references/guide.md does not exist" in found[0].message


def test_missing_scripts_file_in_a_supporting_doc_is_an_error(tree):
    root = tree(
        {
            "skills/s/SKILL.md": skill("s", CUE),
            "skills/s/notes.md": "Intro.\n\nRun `./scripts/check.py`.\n",
        }
    )
    found = of(run(root), "skill-link")
    assert [(f.path, "line 3: scripts/check.py" in f.message) for f in found] == [
        (".agents/skills/s/notes.md", True)
    ]


def test_existing_links_pass(tree):
    body = "See references/guide.md, then run scripts/check.py.\n"
    root = tree(
        {
            "skills/s/SKILL.md": skill("s", CUE, body),
            "skills/s/references/guide.md": "Guide.\n",
            "skills/s/scripts/check.py": "print('ok')\n",
        }
    )
    found = run(root)
    assert of(found, "skill-link") == []  # absence-ok: same text minus the files is red above
    assert found == [], found


def test_repo_root_script_is_a_valid_link_and_missing_one_is_not(tree):
    body = "Run scripts/revert.py on the branch.\n"
    agents = tree({"skills/s/SKILL.md": skill("s", CUE, body)})
    missing = of(run(agents), "skill-link")
    assert [f.path for f in missing] == [".agents/skills/s/SKILL.md"]  # control: red without it
    (agents.parent / "scripts").mkdir()
    (agents.parent / "scripts" / "revert.py").write_text("print('ok')\n", encoding="utf-8")
    assert of(run(agents), "skill-link") == []  # absence-ok: same tree was red just above


@pytest.mark.parametrize(
    "line",
    [
        "See https://example.invalid/repo/blob/main/scripts/run.py for upstream.",
        "The repo's ../scripts/run.py is not part of the skill.",
        "Write one file per item: scripts/<name>.py.",
        "Everything under scripts/ runs in CI.",
        "Match references/*.md when you list them.",
    ],
)
def test_urls_outside_paths_placeholders_and_bare_folders_are_not_links(tree, line):
    found = run(tree({"skills/s/SKILL.md": skill("s", CUE, line + "\n")}))
    assert of(found, "skill-link") == []  # absence-ok: control is the missing-file test
    assert found == [], found


@pytest.mark.parametrize(
    "pin",
    [
        "claude-3-5-sonnet-20241022",
        "anthropic.claude-3-5-sonnet-20241022-v2:0",
        "gpt-4o-2024-08-06",
        "o1-2024-12-17",
        "gemini-2.5-pro-preview-05-06",
        "gpt-4-0613",
        "mistral-large-2411",
        "deepseek-v3-0324",
    ],
)
def test_dated_model_pins_are_errors_in_any_file(tree, pin):
    found = of(run(tree({"recipes/r.yaml": f"settings:\n  model: {pin}\n"})), "model-pin")
    assert [(f.path, f.severity) for f in found] == [(".agents/recipes/r.yaml", ERROR)]
    assert found[0].message.startswith("line 2: dated vendor model ID")


@pytest.mark.parametrize(
    "text",
    [
        "claude-sonnet-4-5",
        "gpt-5",
        "gemini-1.5-pro-002",
        "released 2024-08-06",
        "claude-code",
        "llama-3.1-405b",
        "protocol-20241022",
    ],
)
def test_undated_ids_and_plain_dates_are_not_pins(text):
    assert not content.DATED_MODEL_PIN.search(text), text


def test_model_pins_in_config_and_the_manifest_are_not_read(tree):
    root = tree(
        {
            "config/fan-out.toml": 'model = "gpt-4o-2024-08-06"\n',
            ".cps-manifest.json": '{"note": "gpt-4o-2024-08-06"}\n',
            "hooks/notify.py": "MODEL = 'gpt-4o-2024-08-06'\n",
        }
    )
    found = of(run(root), "model-pin")
    assert [f.path for f in found] == [".agents/hooks/notify.py"]  # only the hook is read
