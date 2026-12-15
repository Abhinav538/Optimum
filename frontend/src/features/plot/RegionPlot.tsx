import { CircleCheck, CircleX, TriangleAlert } from 'lucide-react'
import { useId, useMemo, useRef, useState, type PointerEvent } from 'react'

import type { PlotLine, Point, Region2D, Vertex } from '../../api/types'
import { formatNumber, formatWithUnit } from '../../lib/format'
import { ACCENT, AXIS, GRID, INK, INK_2, INK_3, SERIES_OVERFLOW, SURFACE } from '../../lib/palette'
import { distanceToSegment, linearScale, niceTicks } from '../../lib/scale'
import { useElementSize } from '../../lib/useElementSize'
import {
  isFeasible,
  objectiveAt,
  placeLineLabels,
  placeOptimumLabel,
  thinLattice,
  type LabelItem,
  type Obstacles,
} from './geometry'

export interface RegionPlotProps {
  region: Region2D
  /** constraint id -> series colour (by IR order). */
  colors: ReadonlyMap<string, string>
  hoveredConstraint: string | null
  onHoverConstraint?: (id: string | null) => void
  objectiveUnit?: string | null
  /** Draw direct labels on constraint lines (the legend always lists them). */
  directLabels?: boolean
}

const MARGIN = { top: 18, right: 24, bottom: 50, left: 62 }
const LABEL_FONT = 11

type Hover = { kind: 'point'; x: number; y: number } | { kind: 'vertex'; vertex: Vertex } | null

function formatTick(v: number): string {
  const abs = Math.abs(v)
  if (abs >= 1e6) return `${formatNumber(v / 1e6)}M`
  if (abs >= 1e4) return `${formatNumber(v / 1e3)}k`
  return formatNumber(v)
}

function lineColor(line: PlotLine, colors: ReadonlyMap<string, string>): string {
  if (line.kind === 'bound') return INK_3
  return (line.constraint_id && colors.get(line.constraint_id)) || SERIES_OVERFLOW
}

export function RegionPlot({
  region,
  colors,
  hoveredConstraint,
  onHoverConstraint,
  objectiveUnit,
  directLabels = true,
}: RegionPlotProps) {
  const containerRef = useRef<HTMLDivElement>(null)
  const { width } = useElementSize(containerRef, 640)
  const height = Math.round(Math.min(470, Math.max(300, width * 0.64)))
  const clipId = `clip${useId().replace(/[^a-zA-Z0-9_-]/g, '')}`
  const [hover, setHover] = useState<Hover>(null)
  const lineHoverRef = useRef<string | null>(null)

  const vp = region.viewport
  const left = MARGIN.left
  const right = width - MARGIN.right
  const top = MARGIN.top
  const bottom = height - MARGIN.bottom

  const geo = useMemo(() => {
    const sx = linearScale([vp.xmin, vp.xmax], [left, right])
    const sy = linearScale([vp.ymin, vp.ymax], [bottom, top])
    const px = (p: Point): [number, number] => [sx(p[0]), sy(p[1])]
    const xTicks = niceTicks(
      vp.xmin,
      vp.xmax,
      Math.max(3, Math.floor((right - left) / 84)),
      region.x.integer,
    )
    const yTicks = niceTicks(
      vp.ymin,
      vp.ymax,
      Math.max(3, Math.floor((bottom - top) / 56)),
      region.y.integer,
    )
    const lattice = region.lattice
      ? thinLattice(
          region.lattice.points,
          region.lattice.step,
          Math.abs(sx(1) - sx(0)),
          Math.abs(sy(1) - sy(0)),
        )
      : null
    const visibleLines = region.lines.filter((l) => l.segment && l.segment.length === 2)
    const lineKey = (l: PlotLine, i: number) => `${l.kind}-${l.row_index ?? i}-${l.label}`
    const labelled = visibleLines.filter(
      (l) => directLabels && (l.kind === 'bound' || visibleLines.length <= 6 || l.binding),
    )
    const items: LabelItem[] = labelled.map((l) => ({
      key: lineKey(l, visibleLines.indexOf(l)),
      text: l.label,
      a: px(l.segment![0]),
      b: px(l.segment![1]),
    }))
    const iso = region.objective.segment
    const isoSegment = iso && iso.length === 2 ? { a: px(iso[0]), b: px(iso[1]) } : null
    if (isoSegment && region.objective.value !== null) {
      items.push({
        key: 'objective',
        text: `Z = ${formatWithUnit(region.objective.value, objectiveUnit)}`,
        ...isoSegment,
        tone: 'objective',
      })
    }
    const marker = (p: [number, number], r: number) => ({
      x0: p[0] - r,
      y0: p[1] - r,
      x1: p[0] + r,
      y1: p[1] + r,
    })
    const segments: Obstacles['segments'] = [
      ...visibleLines.map((l, i) => ({
        key: lineKey(l, i),
        a: px(l.segment![0]),
        b: px(l.segment![1]),
      })),
      ...(isoSegment ? [{ key: 'objective', ...isoSegment }] : []),
    ]
    const optimumLabel = region.optimum
      ? placeOptimumLabel(
          px(region.optimum),
          `(${formatNumber(region.optimum[0])}, ${formatNumber(region.optimum[1])})`,
          { left, right, top, bottom },
          segments,
        )
      : null
    const obstacles: Obstacles = {
      segments,
      boxes: [
        ...region.vertices.map((v) => marker(px([v.x, v.y]), 5)),
        ...(region.optimum ? [marker(px(region.optimum), 9)] : []),
        ...(optimumLabel ? [optimumLabel.rect] : []),
        // The hover hint / readout lives in the top-right corner of the plot.
        { x0: right - 200, y0: top, x1: right, y1: top + 34 },
      ],
    }
    const labels = placeLineLabels(items, { left, right, top, bottom }, obstacles)
    return { sx, sy, px, xTicks, yTicks, lattice, visibleLines, labels, optimumLabel }
  }, [region, vp, left, right, top, bottom, directLabels, objectiveUnit])

  const { sx, sy, px, xTicks, yTicks, lattice, visibleLines, labels, optimumLabel } = geo
  const polygonPath = region.polygon.length
    ? `M${region.polygon
        .map((p) =>
          px(p)
            .map((v) => v.toFixed(2))
            .join(','),
        )
        .join('L')}Z`
    : ''
  const objSegment = region.objective.segment
  const optimum = region.optimum
  const dimOthers = hoveredConstraint !== null

  function handlePointerMove(e: PointerEvent<SVGRectElement>) {
    const rect = e.currentTarget.ownerSVGElement!.getBoundingClientRect()
    const mx = e.clientX - rect.left
    const my = e.clientY - rect.top

    // Constraint line under the pointer -> shared hover (highlights prompt phrase & list).
    let nearest: { id: string; d: number } | null = null
    for (const l of visibleLines) {
      if (l.kind !== 'constraint' || !l.constraint_id) continue
      const d = distanceToSegment([mx, my], px(l.segment![0]), px(l.segment![1]))
      if (d <= 6 && (!nearest || d < nearest.d)) nearest = { id: l.constraint_id, d }
    }
    const lineId = nearest?.id ?? null
    if (lineId !== lineHoverRef.current) {
      lineHoverRef.current = lineId
      onHoverConstraint?.(lineId)
    }

    const vertex = region.vertices.find((v) => Math.hypot(sx(v.x) - mx, sy(v.y) - my) <= 10)
    if (vertex) {
      setHover({ kind: 'vertex', vertex })
      return
    }
    let x = sx.invert(mx)
    let y = sy.invert(my)
    if (region.x.integer) x = Math.round(x)
    if (region.y.integer) y = Math.round(y)
    setHover({ kind: 'point', x, y })
  }

  function handlePointerLeave() {
    setHover(null)
    if (lineHoverRef.current !== null) {
      lineHoverRef.current = null
      onHoverConstraint?.(null)
    }
  }

  const summary =
    `Feasible region for ${region.x.title} (${region.x.label}) and ${region.y.title} (${region.y.label}): ` +
    `${region.region}.` +
    (optimum
      ? ` Optimum at (${formatNumber(optimum[0])}, ${formatNumber(optimum[1])})` +
        (region.objective.value !== null
          ? `, objective ${formatWithUnit(region.objective.value, objectiveUnit)}.`
          : '.')
      : '') +
    ` ${region.vertices.length} corner points.`

  return (
    <div ref={containerRef} className="relative w-full" data-testid="region-plot">
      <svg
        width={width}
        height={height}
        role="img"
        aria-label={summary}
        className="block touch-none select-none"
      >
        <defs>
          <clipPath id={clipId}>
            <rect
              x={left}
              y={top}
              width={Math.max(0, right - left)}
              height={Math.max(0, bottom - top)}
            />
          </clipPath>
        </defs>

        {/* Grid: hairlines one step off the surface. */}
        <g shapeRendering="crispEdges">
          {xTicks.map((t) => (
            <line key={`gx${t}`} x1={sx(t)} x2={sx(t)} y1={top} y2={bottom} stroke={GRID} />
          ))}
          {yTicks.map((t) => (
            <line key={`gy${t}`} x1={left} x2={right} y1={sy(t)} y2={sy(t)} stroke={GRID} />
          ))}
          {vp.xmin < 0 && vp.xmax > 0 && (
            <line x1={sx(0)} x2={sx(0)} y1={top} y2={bottom} stroke={AXIS} />
          )}
          {vp.ymin < 0 && vp.ymax > 0 && (
            <line x1={left} x2={right} y1={sy(0)} y2={sy(0)} stroke={AXIS} />
          )}
          <line x1={left} x2={right} y1={bottom} y2={bottom} stroke={AXIS} />
          <line x1={left} x2={left} y1={top} y2={bottom} stroke={AXIS} />
        </g>

        <g clipPath={`url(#${clipId})`}>
          {polygonPath && (
            <path
              d={polygonPath}
              fill={ACCENT}
              fillOpacity={0.13}
              // A region squeezed to a segment or a single point has no area to fill.
              {...(region.polygon.length < 3 && {
                stroke: ACCENT,
                strokeOpacity: 0.6,
                strokeWidth: 4,
                strokeLinecap: 'round' as const,
              })}
              data-testid="feasible-region"
            />
          )}

          {lattice && (
            <g fill={INK_2} fillOpacity={0.42} aria-hidden>
              {lattice.points.map(([x, y]) => (
                <circle key={`${x},${y}`} cx={sx(x)} cy={sy(y)} r={1.3} />
              ))}
            </g>
          )}

          {visibleLines.map((l, i) => {
            const [a, b] = l.segment!
            const isHot = l.kind === 'constraint' && l.constraint_id === hoveredConstraint
            const faded = dimOthers && !isHot
            return (
              <line
                key={`${l.kind}-${l.row_index ?? i}`}
                data-testid={l.kind === 'constraint' ? `line-${l.constraint_id}` : undefined}
                x1={sx(a[0])}
                y1={sy(a[1])}
                x2={sx(b[0])}
                y2={sy(b[1])}
                stroke={lineColor(l, colors)}
                strokeWidth={l.kind === 'bound' ? 1.25 : isHot ? 3 : 2}
                strokeDasharray={l.kind === 'bound' ? '4 3' : undefined}
                strokeLinecap="round"
                opacity={faded ? 0.22 : 1}
                style={{ transition: 'opacity 120ms, stroke-width 120ms' }}
              />
            )
          })}

          {objSegment && objSegment.length === 2 && (
            <line
              x1={sx(objSegment[0][0])}
              y1={sy(objSegment[0][1])}
              x2={sx(objSegment[1][0])}
              y2={sy(objSegment[1][1])}
              stroke={INK_2}
              strokeWidth={1.5}
              strokeDasharray="6 4"
              opacity={dimOthers ? 0.35 : 0.9}
              data-testid="objective-line"
            />
          )}

          {hover?.kind === 'point' && (
            <g stroke={INK_3} strokeWidth={1} strokeDasharray="2 3" aria-hidden>
              <line x1={sx(hover.x)} x2={sx(hover.x)} y1={top} y2={bottom} />
              <line x1={left} x2={right} y1={sy(hover.y)} y2={sy(hover.y)} />
            </g>
          )}
        </g>

        {/* Corner points (hollow) and the optimum (accent, with a surface ring). */}
        {region.vertices.map((v) => {
          const active = hover?.kind === 'vertex' && hover.vertex === v
          return (
            <circle
              key={`v${v.x},${v.y}`}
              cx={sx(v.x)}
              cy={sy(v.y)}
              r={active ? 5 : 3.5}
              fill={SURFACE}
              stroke={active ? INK : INK_2}
              strokeWidth={1.5}
            />
          )
        })}

        {hover?.kind === 'point' && (
          <circle
            cx={sx(hover.x)}
            cy={sy(hover.y)}
            r={3.5}
            fill={isFeasible(region, hover.x, hover.y) ? INK : SURFACE}
            stroke={INK}
            strokeWidth={1.5}
            aria-hidden
          />
        )}

        {optimum && (
          <g data-testid="optimum-marker">
            <circle cx={sx(optimum[0])} cy={sy(optimum[1])} r={13} fill={ACCENT} opacity={0.16} />
            <circle cx={sx(optimum[0])} cy={sy(optimum[1])} r={7.5} fill={SURFACE} />
            <circle cx={sx(optimum[0])} cy={sy(optimum[1])} r={5.5} fill={ACCENT} />
          </g>
        )}

        {/* Labels: text inks only, with a surface halo so they read over lines and grid. */}
        <g
          fontSize={LABEL_FONT}
          style={{ paintOrder: 'stroke', fontVariantNumeric: 'tabular-nums' }}
          stroke={SURFACE}
          strokeWidth={3}
          strokeLinejoin="round"
        >
          {labels.map((lb) => (
            <text
              key={lb.key}
              x={lb.x}
              y={lb.y}
              textAnchor={lb.anchor}
              fill={INK_2}
              fontStyle={lb.tone === 'objective' ? 'italic' : undefined}
              data-testid={lb.tone === 'objective' ? 'objective-label' : undefined}
            >
              {lb.text}
            </text>
          ))}
          {optimumLabel && (
            <text
              x={optimumLabel.x}
              y={optimumLabel.y}
              textAnchor={optimumLabel.anchor}
              fill={INK}
              fontWeight={600}
              fontSize={12}
              data-testid="optimum-label"
            >
              {`(${formatNumber(optimum![0])}, ${formatNumber(optimum![1])})`}
            </text>
          )}
        </g>

        {/* Axes: tick labels and titles. */}
        <g fontSize={LABEL_FONT} fill={INK_2} style={{ fontVariantNumeric: 'tabular-nums' }}>
          {xTicks.map((t) => (
            <text key={`tx${t}`} x={sx(t)} y={bottom + 17} textAnchor="middle">
              {formatTick(t)}
            </text>
          ))}
          {yTicks.map((t) => (
            <text key={`ty${t}`} x={left - 9} y={sy(t) + 3.5} textAnchor="end">
              {formatTick(t)}
            </text>
          ))}
        </g>
        <text x={(left + right) / 2} y={height - 10} textAnchor="middle" fontSize={12} fill={INK}>
          {region.x.title}
          <tspan fill={INK_3}>
            {'  '}
            {region.x.label}
            {region.x.unit ? ` (${region.x.unit})` : ''}
          </tspan>
        </text>
        <text
          transform={`translate(15 ${(top + bottom) / 2}) rotate(-90)`}
          textAnchor="middle"
          fontSize={12}
          fill={INK}
        >
          {region.y.title}
          <tspan fill={INK_3}>
            {'  '}
            {region.y.label}
            {region.y.unit ? ` (${region.y.unit})` : ''}
          </tspan>
        </text>

        {/* Pointer capture over the plot area (drawn last so it receives events). */}
        <rect
          x={left}
          y={top}
          width={Math.max(0, right - left)}
          height={Math.max(0, bottom - top)}
          fill="transparent"
          onPointerMove={handlePointerMove}
          onPointerLeave={handlePointerLeave}
          style={{ cursor: 'crosshair' }}
        />
      </svg>

      <Readout
        compact={width < 480}
        region={region}
        hover={hover}
        objectiveUnit={objectiveUnit}
        inset={MARGIN.right}
        top={top}
      />

      {region.region === 'empty' && (
        <div className="pointer-events-none absolute inset-0 flex items-center justify-center">
          <div className="flex max-w-xs items-start gap-2 rounded-lg border border-critical/40 bg-surface/95 px-3.5 py-2.5 text-xs text-ink shadow-lg">
            <CircleX className="mt-0.5 size-4 shrink-0 text-critical-text" />
            <div>
              <div className="font-medium">No feasible region</div>
              <div className="mt-0.5 text-ink-2">No point satisfies every constraint at once.</div>
            </div>
          </div>
        </div>
      )}
    </div>
  )
}

function Readout({
  region,
  hover,
  objectiveUnit,
  inset,
  top,
  compact,
}: {
  region: Region2D
  hover: Hover
  compact: boolean
  objectiveUnit?: string | null
  inset: number
  top: number
}) {
  // Top-right corner: feasible regions usually hug the origin, so this is the emptiest spot.
  const style = { right: inset + 8, top: top + 8 }
  if (!hover) {
    if (compact) return null // touch-sized layouts: no hover, so no hint
    return (
      <div
        style={style}
        className="pointer-events-none absolute rounded-md px-2 py-1 text-2xs text-ink-3"
      >
        Hover the plot to inspect points
      </div>
    )
  }
  if (hover.kind === 'vertex') {
    const v = hover.vertex
    const isOpt =
      region.optimum !== null &&
      Math.abs(region.optimum[0] - v.x) < 1e-9 &&
      Math.abs(region.optimum[1] - v.y) < 1e-9
    return (
      <div
        style={style}
        className="pointer-events-none absolute min-w-44 rounded-lg border border-line-strong bg-raised/95 px-3 py-2 text-xs shadow-lg shadow-black/40 backdrop-blur"
      >
        <div className="flex items-center justify-between gap-3">
          <span className="font-medium text-ink tabular-nums">
            Corner ({formatNumber(v.x)}, {formatNumber(v.y)})
          </span>
          {isOpt && <span className="text-2xs font-semibold text-accent-strong">OPTIMAL</span>}
        </div>
        <div className="mt-1 text-ink-2 tabular-nums">
          Z = {formatWithUnit(v.objective, objectiveUnit)}
        </div>
        {v.lines.length > 0 && (
          <div className="mt-1 text-2xs text-ink-3">{v.lines.join(' ∩ ')}</div>
        )}
      </div>
    )
  }
  const feasible = isFeasible(region, hover.x, hover.y)
  const z = objectiveAt(region, hover.x, hover.y)
  const integer = region.x.integer && region.y.integer
  return (
    <div
      style={style}
      className="pointer-events-none absolute min-w-44 rounded-lg border border-line-strong bg-raised/95 px-3 py-2 text-xs shadow-lg shadow-black/40 backdrop-blur"
    >
      <div className="font-medium text-ink tabular-nums">
        {region.x.label} = {formatNumber(hover.x)}, {region.y.label} = {formatNumber(hover.y)}
      </div>
      <div className="mt-1 text-ink-2 tabular-nums">Z = {formatWithUnit(z, objectiveUnit)}</div>
      <div className="mt-1 flex items-center gap-1 text-2xs">
        {feasible ? (
          <>
            <CircleCheck className="size-3 text-good-text" />
            <span className="text-ink-2">{integer ? 'Feasible integer point' : 'Feasible'}</span>
          </>
        ) : (
          <>
            <TriangleAlert className="size-3 text-serious" />
            <span className="text-ink-2">Violates a constraint</span>
          </>
        )}
      </div>
    </div>
  )
}
