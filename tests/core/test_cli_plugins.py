"""Subcommands in cps_harness.commands are found without editing cli.py."""

from __future__ import annotations

import sys
import types

import pytest

from cps_harness import cli, commands


@pytest.fixture
def hello_plugin(monkeypatch, tmp_path):
    pkg_dir = tmp_path / "plugins"
    pkg_dir.mkdir()
    (pkg_dir / "hello.py").write_text(
        "def _run(args):\n"
        "    print(f'hello {args.who}')\n"
        "    return 7\n"
        "\n"
        "def register(sub, common):\n"
        "    p = sub.add_parser('hello', parents=[common], help='say hello')\n"
        "    p.add_argument('who')\n"
        "    p.set_defaults(func=_run)\n"
    )
    (pkg_dir / "_private.py").write_text("raise RuntimeError('private modules are skipped')\n")
    monkeypatch.setattr(commands, "__path__", [str(pkg_dir)])
    yield
    for name in ("cps_harness.commands.hello", "cps_harness.commands._private"):
        sys.modules.pop(name, None)


def test_plugin_subcommand_is_registered_and_dispatched(hello_plugin, capsys):
    assert cli.main(["hello", "world"]) == 7
    assert capsys.readouterr().out == "hello world\n"


def test_builtin_subcommands_still_present(hello_plugin):
    parser = cli.build_parser()
    sub = next(a for a in parser._actions if a.dest == "command")
    assert {"init", "sync", "doctor", "install", "uninstall", "adapters", "hello"} <= set(
        sub.choices
    )


def test_commands_package_is_a_real_package():
    assert isinstance(commands, types.ModuleType)
    assert list(commands.__path__)
