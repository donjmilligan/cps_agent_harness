"""``cps eval``: A/B evals for agent instructions (docs/evals.md).

v1 runs on Claude Code only. ``.agents/evals/<case>/`` holds the cases
(:mod:`.cases`); cps renders ``.agents/`` into a temporary Claude Code plugin
(:mod:`.plugin`), runs ``claude plugin eval --ablation with-without`` on it
(:mod:`.runner`) and turns the JSON result into per-case flips, k/n counts and
a summary table (:mod:`.report`).
"""
