"""Standalone Python scripts generated from a validated model.

Two targets: Pyomo + HiGHS (the app's own stack) and OR-Tools' linear solver wrapper. Both are
written from the IR's expressions, so the script reads like the formulation, and both print the
same JSON (``--json``) so a test can check that they reproduce the app's results.

These are generated as text for the user to download and run. The server never executes them.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel

from app.export import ortools_script, pyomo_script
from app.ir.validate import AnalyzedModel

ExportTarget = Literal["pyomo", "ortools"]


class ExportedScript(BaseModel):
    target: ExportTarget
    title: str  # "Pyomo + HiGHS"
    filename: str  # "factory_product_mix_pyomo.py"
    requires: str  # pip packages
    code: str


def export_scripts(analyzed: AnalyzedModel) -> list[ExportedScript]:
    return [
        ExportedScript(
            target="pyomo",
            title=pyomo_script.TITLE,
            filename=pyomo_script.filename(analyzed),
            requires="pyomo highspy",
            code=pyomo_script.pyomo_script(analyzed),
        ),
        ExportedScript(
            target="ortools",
            title=ortools_script.TITLE,
            filename=ortools_script.filename(analyzed),
            requires="ortools",
            code=ortools_script.ortools_script(analyzed),
        ),
    ]
