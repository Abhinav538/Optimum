"""``POST /api/export``: standalone Python scripts for the model on screen.

The browser sends the model and any slider overrides; the server validates them, applies the
overrides and writes the scripts. The scripts are text for the user to download and run on
their own machine: the server never executes them.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from app.api.routes import SettingsDep, limits_from
from app.export import ExportedScript, export_scripts
from app.ir.validate import ValidationReport
from app.pipeline import prepare

router = APIRouter(prefix="/api")


class ExportRequest(BaseModel):
    ir: dict[str, Any]
    overrides: dict[str, float] = Field(default_factory=dict, max_length=500)


class ExportResponse(BaseModel):
    scripts: list[ExportedScript]
    ignored_overrides: list[str] = Field(default_factory=list)


def not_exportable(report: ValidationReport) -> str:
    if report.needs_input and not report.blocking_errors:
        wanted = ", ".join(n.label for n in report.needs_input[:4])
        more = " and more" if len(report.needs_input) > 4 else ""
        return f"Enter the missing numbers first ({wanted}{more}): a script needs every value."
    first = report.blocking_errors[0].message if report.blocking_errors else "it is invalid"
    return f"Fix the model before exporting it: {first}"


@router.post("/export", response_model=ExportResponse)
def export(req: ExportRequest, settings: SettingsDep) -> ExportResponse:
    _, report, analyzed, _, ignored = prepare(
        req.ir, req.overrides or None, source_text=None, limits=limits_from(settings)
    )
    if analyzed is None:
        raise HTTPException(status_code=422, detail=not_exportable(report))
    return ExportResponse(scripts=export_scripts(analyzed), ignored_overrides=ignored)
