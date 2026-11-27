"""Pluggable cps subcommands.

Each module here exports ``register(sub, common)``, where ``sub`` is the
argparse subparsers object and ``common`` is the parent parser holding the
shared flags. ``register`` adds one or more subcommands and sets
``func=<handler>`` on each; the handler takes the parsed args and returns an
exit code. Modules are loaded in name order, so new subcommands never need an
edit to ``cli.py``.
"""
