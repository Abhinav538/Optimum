"""Feasible-region geometry for two decision variables.

For a 2-variable model (or a 2-D *slice* of a larger one, with every other
variable fixed at its optimal value) each constraint is a half-plane
``a1*x + a2*y (<=|>=|==) b``. The feasible polygon is the intersection of those
half-planes with a viewport rectangle, computed with Sutherland-Hodgman
clipping. We also return the corner points, the objective iso-line through the
optimum and, for integer variables, the lattice points inside the region.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal

from pydantic import BaseModel

from app.ir.compiler import CompiledModel

Point = tuple[float, float]
_EPS = 1e-9
MAX_LATTICE_POINTS = 1600


class Axis(BaseModel):
    var_index: int
    label: str  # instance label, e.g. "x" or "ship[Seattle, Chicago]"
    title: str  # human label, e.g. "Product A"
    unit: str | None = None
    integer: bool = False


class Viewport(BaseModel):
    xmin: float
    xmax: float
    ymin: float
    ymax: float


class PlotLine(BaseModel):
    kind: Literal["constraint", "bound"]
    row_index: int | None = None
    constraint_id: str | None = None
    label: str
    a: tuple[float, float]
    b: float
    sense: str
    segment: list[Point] | None  # clipped to the viewport; None when the line is not visible
    binding: bool = False


class Vertex(BaseModel):
    x: float
    y: float
    objective: float
    lines: list[str]  # labels of the lines meeting here


class ObjectiveLine(BaseModel):
    coefficients: tuple[float, float]
    value: float | None
    segment: list[Point] | None


class Lattice(BaseModel):
    points: list[Point]
    step: int


class FixedValue(BaseModel):
    label: str
    title: str
    value: float


class Region2D(BaseModel):
    x: Axis
    y: Axis
    viewport: Viewport
    lines: list[PlotLine]
    polygon: list[Point]
    region: Literal["bounded", "unbounded", "empty"]
    vertices: list[Vertex]
    optimum: Point | None
    objective: ObjectiveLine
    lattice: Lattice | None
    fixed: list[FixedValue]


@dataclass
class _HalfPlane:
    a1: float
    a2: float
    b: float  # a1*x + a2*y <= b
    line: int | None  # index into lines (None for internal constraints)

    def slack(self, p: Point) -> float:
        return self.b - (self.a1 * p[0] + self.a2 * p[1])

    def tol(self) -> float:
        return _EPS * max(1.0, abs(self.b), abs(self.a1), abs(self.a2))


def _clip(poly: list[Point], hp: _HalfPlane) -> list[Point]:
    if not poly:
        return poly
    out: list[Point] = []
    tol = hp.tol()
    n = len(poly)
    for k in range(n):
        p, q = poly[k], poly[(k + 1) % n]
        fp, fq = -hp.slack(p), -hp.slack(q)
        p_in, q_in = fp <= tol, fq <= tol
        if p_in:
            out.append(p)
        if p_in != q_in:
            t = fp / (fp - fq)
            out.append((p[0] + t * (q[0] - p[0]), p[1] + t * (q[1] - p[1])))
    deduped: list[Point] = []
    for pt in out:
        if not deduped or math.dist(pt, deduped[-1]) > 1e-9 * (1 + abs(pt[0]) + abs(pt[1])):
            deduped.append(pt)
    if len(deduped) > 1 and math.dist(deduped[0], deduped[-1]) <= 1e-9 * (
        1 + abs(deduped[0][0]) + abs(deduped[0][1])
    ):
        deduped.pop()
    return deduped


def _segment(a1: float, a2: float, b: float, vp: Viewport) -> list[Point] | None:
    """Intersection of the line a1*x + a2*y = b with the viewport rectangle."""
    pts: list[Point] = []
    if abs(a2) > _EPS:
        for x in (vp.xmin, vp.xmax):
            y = (b - a1 * x) / a2
            if vp.ymin - 1e-9 <= y <= vp.ymax + 1e-9:
                pts.append((x, y))
    if abs(a1) > _EPS:
        for y in (vp.ymin, vp.ymax):
            x = (b - a2 * y) / a1
            if vp.xmin - 1e-9 <= x <= vp.xmax + 1e-9:
                pts.append((x, y))
    if len(pts) < 2:
        return None
    pts.sort()
    first, last = pts[0], pts[-1]
    if math.dist(first, last) < 1e-12:
        return None
    return [first, last]


def _intersection(h: _HalfPlane, g: _HalfPlane) -> Point | None:
    det = h.a1 * g.a2 - h.a2 * g.a1
    if abs(det) < 1e-12:
        return None
    return ((h.b * g.a2 - h.a2 * g.b) / det, (h.a1 * g.b - h.b * g.a1) / det)


def _nice_ceiling(value: float) -> float:
    if value <= 0:
        return 1.0
    exp = math.floor(math.log10(value))
    for m in (1, 1.2, 1.5, 2, 2.5, 3, 4, 5, 6, 8, 10):
        candidate = float(m * 10.0**exp)
        if candidate >= value - 1e-12:
            return candidate
    return float(10.0 ** (exp + 1))


def _tidy(v: float) -> float:
    """Strip float noise for display: -0.0 -> 0.0 and 59.9999999999 -> 60.0."""
    r = round(v)
    return float(r) if abs(v - r) < 1e-9 * max(1.0, abs(v)) else v + 0.0


def _tidy_points(points: Sequence[Point]) -> list[Point]:
    return [(_tidy(x), _tidy(y)) for x, y in points]


def _pinned_viewport(pin: Viewport, points: Sequence[Point]) -> Viewport | None:
    """The caller's viewport, grown just enough to keep ``points`` in view (None if unusable)."""
    bounds = (pin.xmin, pin.xmax, pin.ymin, pin.ymax)
    if not all(math.isfinite(v) and abs(v) < 1e12 for v in bounds):
        return None
    if pin.xmax - pin.xmin < 1e-9 or pin.ymax - pin.ymin < 1e-9:
        return None
    vp = pin.model_copy()
    xs = [p[0] for p in points if math.isfinite(p[0])]
    ys = [p[1] for p in points if math.isfinite(p[1])]
    if xs and max(xs) > vp.xmax:
        hi = max(xs) + 0.12 * (max(xs) - vp.xmin)
        vp.xmax = _nice_ceiling(hi) if hi > 0 else hi
    if xs and min(xs) < vp.xmin:
        vp.xmin = min(xs) - 0.08 * (vp.xmax - min(xs))
    if ys and max(ys) > vp.ymax:
        hi = max(ys) + 0.12 * (max(ys) - vp.ymin)
        vp.ymax = _nice_ceiling(hi) if hi > 0 else hi
    if ys and min(ys) < vp.ymin:
        vp.ymin = min(ys) - 0.08 * (vp.ymax - min(ys))
    return vp


def region_2d(
    compiled: CompiledModel,
    jx: int,
    jy: int,
    values: Sequence[float] | None,
    viewport: Viewport | None = None,
) -> Region2D:
    """Plot data for variables ``jx``/``jy``; other variables are fixed at ``values``.

    ``viewport`` pins the visible window (the UI keeps it fixed while sliders move); it only
    grows when a corner of the region or the optimum would otherwise fall outside it.
    """
    vx, vy = compiled.variables[jx], compiled.variables[jy]
    others = [v for v in compiled.variables if v.index not in (jx, jy)]
    fixed_vals = {v.index: (values[v.index] if values else 0.0) for v in others}

    lines: list[PlotLine] = []
    planes: list[_HalfPlane] = []
    impossible = False
    for row in compiled.rows:
        a1 = row.coefs.get(jx, 0.0)
        a2 = row.coefs.get(jy, 0.0)
        b = row.rhs - sum(c * fixed_vals[j] for j, c in row.coefs.items() if j not in (jx, jy))
        if abs(a1) < _EPS and abs(a2) < _EPS:
            if (
                (row.sense == "<=" and b < -1e-7)
                or (row.sense == ">=" and b > 1e-7)
                or (row.sense == "==" and abs(b) > 1e-7)
            ):
                impossible = True
            continue
        idx = len(lines)
        lines.append(
            PlotLine(
                kind="constraint",
                row_index=row.index,
                constraint_id=row.constraint_id,
                label=row.title,
                a=(a1, a2),
                b=b,
                sense=row.sense,
                segment=None,
            )
        )
        if row.sense in ("<=", "=="):
            planes.append(_HalfPlane(a1, a2, b, idx))
        if row.sense in (">=", "=="):
            planes.append(_HalfPlane(-a1, -a2, -b, idx))

    for v, (a1, a2) in ((vx, (1.0, 0.0)), (vy, (0.0, 1.0))):
        for bound, sense in ((v.lower, ">="), (v.upper, "<=")):
            if bound is None:
                continue
            idx = len(lines)
            show = not (bound == 0 and sense == ">=")  # x >= 0 is just the axis
            if show:
                lines.append(
                    PlotLine(
                        kind="bound",
                        label=f"{v.title} {'≤' if sense == '<=' else '≥'} {bound:g}",
                        a=(a1, a2),
                        b=bound,
                        sense=sense,
                        segment=None,
                    )
                )
            line_ref = idx if show else None
            if sense == "<=":
                planes.append(_HalfPlane(a1, a2, bound, line_ref))
            else:
                planes.append(_HalfPlane(-a1, -a2, -bound, line_ref))

    # Corner points of the true region (intersections satisfying every half-plane).
    corners: list[tuple[Point, set[int]]] = []
    for i in range(len(planes)):
        for k in range(i + 1, len(planes)):
            p = _intersection(planes[i], planes[k])
            if p is None or not all(math.isfinite(c) for c in p):
                continue
            if all(h.slack(p) >= -h.tol() * 10 for h in planes):
                touching = {
                    h.line for h in planes if h.line is not None and abs(h.slack(p)) <= h.tol() * 10
                }
                existing = next(
                    (c for c in corners if math.dist(c[0], p) < 1e-7 * (1 + abs(p[0]) + abs(p[1]))),
                    None,
                )
                if existing:
                    existing[1].update(touching)
                else:
                    corners.append((p, touching))

    c1 = compiled.objective.get(jx, 0.0)
    c2 = compiled.objective.get(jy, 0.0)
    obj_const = compiled.objective_constant + sum(
        compiled.objective.get(j, 0.0) * fixed_vals[j] for j in fixed_vals
    )
    optimum: Point | None = (values[jx], values[jy]) if values is not None else None

    # Viewport: every corner, the optimum, the origin and each line's axis intercepts.
    xs: list[float] = [0.0]
    ys: list[float] = [0.0]
    for p, _ in corners:
        xs.append(p[0])
        ys.append(p[1])
    if optimum:
        xs.append(optimum[0])
        ys.append(optimum[1])
    if not corners and optimum is None:
        # Nothing is feasible: frame where the lines cross, so the conflict is visible.
        for p in _crossings(planes, lines):
            xs.append(p[0])
            ys.append(p[1])
    scale = max([abs(v) for v in xs + ys] + [1.0])
    for line in lines:
        a1, a2 = line.a
        if abs(a1) > _EPS and abs(line.b / a1) <= 10 * scale:
            xs.append(line.b / a1)
        if abs(a2) > _EPS and abs(line.b / a2) <= 10 * scale:
            ys.append(line.b / a2)
    xmin, xmax, ymin, ymax = min(xs), max(xs), min(ys), max(ys)
    x_span = max(xmax - xmin, 1e-6 if xmax or xmin else 1.0)
    y_span = max(ymax - ymin, 1e-6 if ymax or ymin else 1.0)
    # xs/ys always contain 0, so the origin stays in view unless the region is negative.
    vp = Viewport(
        xmin=xmin - 0.08 * x_span if xmin < 0 else 0.0,
        xmax=_nice_ceiling(xmax + 0.12 * x_span) if xmax > 0 else 0.0,
        ymin=ymin - 0.08 * y_span if ymin < 0 else 0.0,
        ymax=_nice_ceiling(ymax + 0.12 * y_span) if ymax > 0 else 0.0,
    )
    if vp.xmax - vp.xmin < 1e-9:
        vp.xmax = vp.xmin + 1.0
    if vp.ymax - vp.ymin < 1e-9:
        vp.ymax = vp.ymin + 1.0
    if viewport is not None:
        essential = [p for p, _ in corners] + ([optimum] if optimum else [])
        vp = _pinned_viewport(viewport, essential) or vp

    polygon: list[Point] = (
        []
        if impossible
        else [(vp.xmin, vp.ymin), (vp.xmax, vp.ymin), (vp.xmax, vp.ymax), (vp.xmin, vp.ymax)]
    )
    for h in planes:
        polygon = _clip(polygon, h)
    region: Literal["bounded", "unbounded", "empty"]
    if len(polygon) < 2 and corners and not impossible:
        # The region is a single point (or a sliver thinner than the clipping tolerance):
        # feasible, just without area.
        polygon = [corners[0][0]]
        region = "bounded"
    elif len(polygon) < 2:
        region = "empty"
        polygon = []
    else:
        touches_edge = any(
            (abs(p[0] - vp.xmax) < 1e-9 * (1 + abs(vp.xmax)) and vx.upper is None)
            or (abs(p[1] - vp.ymax) < 1e-9 * (1 + abs(vp.ymax)) and vy.upper is None)
            or (
                vp.xmin < 0 and abs(p[0] - vp.xmin) < 1e-9 * (1 + abs(vp.xmin)) and vx.lower is None
            )
            or (
                vp.ymin < 0 and abs(p[1] - vp.ymin) < 1e-9 * (1 + abs(vp.ymin)) and vy.lower is None
            )
            for p in polygon
        )
        region = "unbounded" if touches_edge else "bounded"

    binding_rows: set[int] = set()
    if optimum is not None:
        for line in lines:
            if line.kind == "constraint":
                act = line.a[0] * optimum[0] + line.a[1] * optimum[1]
                if abs(act - line.b) <= 1e-6 * max(1.0, abs(line.b)):
                    line.binding = True
                    if line.row_index is not None:
                        binding_rows.add(line.row_index)
    for line in lines:
        segment = _segment(line.a[0], line.a[1], line.b, vp)
        line.segment = _tidy_points(segment) if segment else None

    vertices = [
        Vertex(
            x=_tidy(p[0]),
            y=_tidy(p[1]),
            objective=_tidy(c1 * p[0] + c2 * p[1] + obj_const),
            lines=sorted(lines[i].label for i in touching if i is not None),
        )
        for p, touching in corners
        if vp.xmin - 1e-9 <= p[0] <= vp.xmax + 1e-9 and vp.ymin - 1e-9 <= p[1] <= vp.ymax + 1e-9
    ]

    obj_value = None
    obj_segment = None
    if optimum is not None and (abs(c1) > _EPS or abs(c2) > _EPS):
        obj_value = c1 * optimum[0] + c2 * optimum[1] + obj_const
        segment = _segment(c1, c2, c1 * optimum[0] + c2 * optimum[1], vp)
        obj_segment = _tidy_points(segment) if segment else None

    lattice = None
    if vx.is_integer and vy.is_integer and region != "empty":
        lattice = _lattice(planes, vp)

    return Region2D(
        x=Axis(var_index=jx, label=vx.label, title=vx.title, unit=vx.unit, integer=vx.is_integer),
        y=Axis(var_index=jy, label=vy.label, title=vy.title, unit=vy.unit, integer=vy.is_integer),
        viewport=vp,
        lines=lines,
        polygon=_tidy_points(polygon),
        region=region,
        vertices=vertices,
        optimum=(_tidy(optimum[0]), _tidy(optimum[1])) if optimum else None,
        objective=ObjectiveLine(coefficients=(c1, c2), value=obj_value, segment=obj_segment),
        lattice=lattice,
        fixed=[FixedValue(label=v.label, title=v.title, value=fixed_vals[v.index]) for v in others][
            :50
        ],
    )


def _crossings(planes: list[_HalfPlane], lines: list[PlotLine]) -> list[Point]:
    """Where the drawn lines meet each other and the axes, ignoring feasibility."""
    intercepts = [
        abs(line.b / a)
        for line in lines
        for a in line.a
        if abs(a) > _EPS and math.isfinite(line.b / a) and line.b != 0
    ]
    limit = 100 * max([*intercepts, 1.0])  # nearly parallel lines meet absurdly far away
    axes = [_HalfPlane(1.0, 0.0, 0.0, None), _HalfPlane(0.0, 1.0, 0.0, None)]
    drawn = [h for h in planes if h.line is not None] + axes
    points: list[Point] = []
    for i in range(len(drawn)):
        for k in range(i + 1, len(drawn)):
            p = _intersection(drawn[i], drawn[k])
            if p is not None and all(math.isfinite(c) and abs(c) <= limit for c in p):
                points.append(p)
    return points


def _lattice(planes: list[_HalfPlane], vp: Viewport) -> Lattice:
    x0, x1 = math.ceil(vp.xmin), math.floor(vp.xmax)
    y0, y1 = math.ceil(vp.ymin), math.floor(vp.ymax)
    count = max(0, x1 - x0 + 1) * max(0, y1 - y0 + 1)
    step = 1
    while count / (step * step) > MAX_LATTICE_POINTS * 4:
        step += 1
    points: list[Point] = []
    start_x = x0 + (-x0) % step
    start_y = y0 + (-y0) % step
    for x in range(start_x, x1 + 1, step):
        for y in range(start_y, y1 + 1, step):
            p = (float(x), float(y))
            if all(h.slack(p) >= -1e-7 * max(1.0, abs(h.b)) for h in planes):
                points.append(p)
    while len(points) > MAX_LATTICE_POINTS:
        step *= 2
        points = [p for p in points if int(p[0]) % step == 0 and int(p[1]) % step == 0]
    return Lattice(points=points, step=step)
