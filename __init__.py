"""Hindsight Hygiene — 0-tool / 0-hook community plugin.

The plugin deliberately registers no tools, hooks, middleware, or prompt
sections: installing it adds zero prompt tokens to everyday agent turns. The
only registration is the bundled ``hindsight-hygiene`` skill (the operational
playbook); all operational work runs through ``scripts/hindsight_hygiene.py``,
a stdlib-only CLI the agent (or a cron job) invokes on demand.
"""
from pathlib import Path

SKILL_MD = Path(__file__).resolve().parent / "skills" / "hindsight-hygiene" / "SKILL.md"


def register(ctx):
    ctx.register_skill(
        "hindsight-hygiene",
        SKILL_MD,
        "Use when auditing or aligning Hindsight 2.0 memory banks. "
        "Curate world/experience only; never delete documents.",
        {"name": "hindsight-hygiene",
         "description": "Use when auditing or aligning Hindsight 2.0 memory banks. "
                        "Curate world/experience only; never delete documents."},
    )
