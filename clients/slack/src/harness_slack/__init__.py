"""harness_slack: one Slack Web API client, two front ends.

* ``cli`` -- the ``slack`` CLI. Acts as the owner via a user token; its one
  write (``send``) is bound to the approved text by a sha256.
* ``server`` -- the ``harness-slack-mcp`` stdio MCP server for agents. Acts as
  a bot; posting is refused outside ``HARNESS_SLACK_ALLOWED_CHANNELS``; reads
  channels, threads and open ``_CLAIM`` messages (``ops``, ``claims``).

For the CLI, two layers are kept apart on purpose:

* ``extract/`` talks to the network and writes raw responses verbatim to disk.
* ``normalize/`` reads a raw directory and produces contract ``Message`` objects,
  with no network access (enforced by ``tests/test_normalize_boundary.py``).
"""

__version__ = "0.1.0"
