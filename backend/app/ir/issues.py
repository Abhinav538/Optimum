"""Structured validation issues, shared by the validator, the API and the UI."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel

Severity = Literal["error", "warning", "info"]


class Issue(BaseModel):
    severity: Severity
    code: str
    message: str
    path: str = ""  # JSON pointer into the IR, e.g. "/constraints/1/lhs"
    start: int | None = None  # character span inside the string at `path`
    end: int | None = None
    hint: str | None = None


def error(code: str, message: str, path: str = "", **kw: object) -> Issue:
    return Issue(severity="error", code=code, message=message, path=path, **kw)


def warning(code: str, message: str, path: str = "", **kw: object) -> Issue:
    return Issue(severity="warning", code=code, message=message, path=path, **kw)


def info(code: str, message: str, path: str = "", **kw: object) -> Issue:
    return Issue(severity="info", code=code, message=message, path=path, **kw)
