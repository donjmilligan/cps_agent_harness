"""scripts/check_harness_refs.py against synthetic doc trees (presence AND absence)."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
SCRIPT = REPO / "scripts" / "check_harness_refs.py"


def run(root: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(SCRIPT), "--root", str(root)],
        capture_output=True,
        text=True,
        check=False,
    )


def tree(root: Path, files: dict[str, str]) -> Path:
    for rel, content in files.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content)
    return root


def test_all_present_passes_and_counts_refs(tmp_path):
    root = tree(
        tmp_path,
        {
            ".agents/AGENTS.md": "See `docs/a.md` and `bin/tool`.\nAlso `.agents/rules/r.md`.\n",
            "docs/a.md": "",
            "bin/tool": "",
            ".agents/rules/r.md": "Back to `.agents/AGENTS.md`.\n",
        },
    )
    result = run(root)
    assert result.returncode == 0, result.stdout
    assert "4 reference(s) to 4 path(s) in 3 doc(s); 0 missing" in result.stdout


def test_missing_paths_fail_with_file_and_line(tmp_path):
    root = tree(
        tmp_path,
        {
            ".agents/AGENTS.md": "ok `docs/a.md`\n\nbad `docs/missing.md`\n",
            "docs/a.md": "",
            ".agents/agents/README.md": "x\nlists `.agents/agents/ghost.md` here\n",
            "README.md": "dir `tools/messaging/`\n",
        },
    )
    result = run(root)
    assert result.returncode == 1
    assert "MISSING .agents/AGENTS.md:3: docs/missing.md" in result.stdout
    assert "MISSING .agents/agents/README.md:2: .agents/agents/ghost.md" in result.stdout
    assert "MISSING README.md:1: tools/messaging/" in result.stdout
    assert "docs/a.md" not in result.stdout.split("harness refs:")[0]


def test_non_paths_are_ignored(tmp_path):
    spans = [
        "/abs/path.md",
        "~/notes.md",
        "../sibling/x.md",
        "https://example.com/x.md",
        "feature/<slug>",
        "clients/**",
        "$HOME/x.md",
        "{a,b}.md",
        "origin/main",
        "bin/slack inbox --json",
        "tool_input.command",
        "--text-file",
        "permissionDecision",
        ".md",
        ".py",
    ]
    body = "\n".join(f"- `{s}`" for s in spans) + "\n- `docs/real.md`\n"
    root = tree(tmp_path, {".agents/AGENTS.md": body, "docs/real.md": ""})
    result = run(root)
    assert result.returncode == 0, result.stdout
    assert "1 reference(s)" in result.stdout


def test_line_suffix_and_anchor_are_stripped(tmp_path):
    root = tree(
        tmp_path,
        {
            ".agents/AGENTS.md": "`docs/a.md:12` `docs/a.md#intro` `docs/b.md:3-9`\n",
            "docs/a.md": "",
        },
    )
    result = run(root)
    assert result.returncode == 1
    assert "MISSING .agents/AGENTS.md:1: docs/b.md" in result.stdout
    assert "3 reference(s) to 2 path(s)" in result.stdout


def test_fenced_code_blocks_are_skipped(tmp_path):
    body = "```bash\ncat `docs/inside-fence.md`\n```\nafter `docs/outside.md`\n"
    root = tree(tmp_path, {".agents/AGENTS.md": body})
    result = run(root)
    assert result.returncode == 1
    assert "docs/outside.md" in result.stdout
    assert "inside-fence" not in result.stdout


def test_gitignored_paths_are_skipped_only_in_a_git_repo(tmp_path):
    files = {
        ".agents/AGENTS.md": "never commit `.env` or `.cache/`\n",
        ".gitignore": ".env\n.cache/\n",
    }
    root = tree(tmp_path, files)
    without_git = run(root)
    assert without_git.returncode == 1
    assert "MISSING .agents/AGENTS.md:1: .env" in without_git.stdout
    subprocess.run(["git", "init", "-q", str(root)], check=True)
    with_git = run(root)
    assert with_git.returncode == 0, with_git.stdout
    assert "2 reference(s)" in with_git.stdout


def test_no_docs_is_a_failure(tmp_path):
    result = run(tmp_path)
    assert result.returncode == 1
    assert "no harness docs found" in result.stdout


def test_bare_sibling_names_resolve_beside_the_citing_doc(tmp_path):
    root = tree(
        tmp_path,
        {
            ".agents/hooks/README.md": "`guard.py` and `ghost.py`\n",
            ".agents/hooks/guard.py": "",
            ".agents/AGENTS.md": "`guard.py` from the root\n",
        },
    )
    result = run(root)
    assert result.returncode == 1
    assert "MISSING .agents/hooks/README.md:1: ghost.py" in result.stdout
    assert "MISSING .agents/AGENTS.md:1: guard.py" in result.stdout
    assert ".agents/hooks/README.md:1: guard.py" not in result.stdout


def test_docs_tree_is_scanned_but_import_maps_are_not(tmp_path):
    root = tree(
        tmp_path,
        {
            "docs/guide.md": "see `docs/gone.md`\n",
            "docs/import-map/x.md": "from `imports/old/thing.py`\n",
        },
    )
    result = run(root)
    assert result.returncode == 1
    assert "MISSING docs/guide.md:1: docs/gone.md" in result.stdout
    assert "imports/old/thing.py" not in result.stdout


def test_legacy_claude_tree_is_not_scanned(tmp_path):
    root = tree(
        tmp_path,
        {"README.md": "ok\n", ".claude/rules/r.md": "`.claude/missing.md`\n"},
    )
    result = run(root)
    assert result.returncode == 0, result.stdout


def test_paths_under_adapter_targets_and_also_reads_may_be_absent(tmp_path):
    root = tree(
        tmp_path,
        {
            "adapters/x.toml": (
                'also_reads = [".other/rules", "~/.home-only"]\n'
                '[[project]]\nkind = "render"\nsource = ".agents/rules"\ntarget = ".x/rules"\n'
                '[[project]]\nkind = "render"\nsource = ".agents/agents"\ntarget = "."\n'
            ),
            ".agents/AGENTS.md": (
                "`.x/rules/a.md` `.other/rules/b.md` `.home-only/c.md` `.y/rules/d.md`\n"
            ),
        },
    )
    result = run(root)
    assert result.returncode == 1
    missing = result.stdout.split("harness refs:")[0]
    assert "MISSING .agents/AGENTS.md:1: .home-only/c.md" in missing
    assert "MISSING .agents/AGENTS.md:1: .y/rules/d.md" in missing
    assert ".x/rules/a.md" not in missing
    assert ".other/rules/b.md" not in missing
    assert "4 missing" not in result.stdout and "2 missing" in result.stdout


def test_allow_file_patterns_pass_target_project_paths(tmp_path):
    root = tree(
        tmp_path,
        {
            "scripts/harness_refs_allow.txt": "# target project\ndocs/prd.md\n.agents/config/*\n",
            ".agents/AGENTS.md": "`docs/prd.md` `.agents/config/fan-out.toml` `docs/nope.md`\n",
        },
    )
    result = run(root)
    assert result.returncode == 1
    assert "MISSING .agents/AGENTS.md:1: docs/nope.md" in result.stdout
    assert "1 missing" in result.stdout


def test_docs_citing_other_repos_are_not_scanned(tmp_path):
    root = tree(
        tmp_path,
        {
            "docs/FINDINGS.md": "`.claude/settings.md`\n",
            "docs/decisions/2026-01-01-x.md": "`harness/install.sh`\n",
            "docs/guide.md": "`docs/gone.md`\n",
        },
    )
    result = run(root)
    assert result.returncode == 1
    assert "MISSING docs/guide.md:1: docs/gone.md" in result.stdout
    assert "settings.md" not in result.stdout
    assert "install.sh" not in result.stdout


def test_a_path_beyond_a_symlink_does_not_hide_gitignored_paths(tmp_path):
    """git check-ignore aborts the whole batch on such a path; it must be left out."""
    root = tree(
        tmp_path,
        {
            ".agents/AGENTS.md": "never commit `.env`; see `linked/ghost.md`\n",
            ".gitignore": ".env\n",
            "real/x.md": "",
        },
    )
    (root / "linked").symlink_to("real")
    subprocess.run(["git", "init", "-q", str(root)], check=True)
    result = run(root)
    assert result.returncode == 1
    assert "MISSING .agents/AGENTS.md:1: linked/ghost.md" in result.stdout
    assert ".env" not in result.stdout.split("harness refs:")[0]
