"""Standing approvals for outbound writes: per-write by default, grantable per class.

The owner's ruling (docs/decisions/2026-11-27-bb76-approval-scope.md): "Per-write
default but we should allow us to set this either for the session or always."
``classes`` defines what can be granted; ``store`` reads and writes the grants;
``cps approve`` / ``cps approvals`` / ``cps revoke`` (cps_harness.commands.approve)
are the interface; ``.agents/hooks/outbound_guard.py`` enforces them.
"""
