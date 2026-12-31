/**
 * CandleChart — interactive SVG candlestick chart over REAL market.candles
 * output. Features:
 * - zoom (wheel around cursor, +/- keys, two-finger pinch), pan (drag,
 *   arrow keys), Home/End, double-click reset
 * - crosshair with OHLCV readout for the hovered candle
 * - the still-forming candle (complete=false) is drawn hollow with a badge
 * - price + time axes, volume band, empty/loading/error states
 * - strategy levels (entry/stop/target) drawn only when supplied by a real
 *   strategy result, with provenance (kind, version, timeframe, mission id)
 * - LOCAL drawing tools (horizontal line, trendline): browser-tab drafts,
 *   clearly labelled as not saved/synced; hide/show/clear never mutates the
 *   server analysis
 * - keyboard operable and screen-reader labelled (focusable surface with
 *   key instructions)
 *
 * All data comes from props; nothing is fetched or synthesised inside.
 */
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import type { Candle } from "@/api/types";
import {
  candleX,
  clampWindow,
  formatPrice,
  formatTime,
  indexAtX,
  maxVolume,
  panWindow,
  pinchFactor,
  priceAtY,
  priceScale,
  priceY,
  timeTicks,
  zoomWindow,
  type ChartWindow,
  type PixelGeometry,
} from "./chart/scale";

export interface StrategyLevels {
  /** Provenance label, e.g. "trend_following v1.2.0 · 1h · msn_abc123". */
  label: string;
  entry: number | null;
  stop: number | null;
  target: number | null;
}

type Tool = "none" | "hline" | "trendline";

interface Drawing {
  id: string;
  kind: "hline" | "trendline";
  /** Horizontal line: the price. Trendline: anchor A's price. */
  price: number;
  /** Trendline anchor B's price. */
  priceB?: number;
  indexA?: number;
  indexB?: number;
}

const UP = "var(--ok)";
const DOWN = "var(--danger)";
const AXIS = "var(--ink-faint)";
const DRAW_COLOR = "var(--info)";

/** sessionStorage key for local drawing drafts (per instrument+timeframe). */
function drawingsKey(instrument: string, timeframe: string): string {
  return `moneypulator.drawings.${instrument}.${timeframe}`;
}

export function CandleChart({
  candles,
  width = 920,
  height = 420,
  forming,
  levels,
  ariaLabel = "Candlestick chart",
  instrument = "",
  timeframe = "",
}: {
  candles: Candle[];
  width?: number;
  height?: number;
  forming?: boolean;
  levels?: StrategyLevels | null;
  ariaLabel?: string;
  instrument?: string;
  timeframe?: string;
}) {
  const geometry: PixelGeometry = useMemo(
    () => ({ width, height, paddingLeft: 64, paddingBottom: 46 }),
    [width, height],
  );
  const [window_, setWindow] = useState<ChartWindow | null>(null);
  const dragRef = useRef<{ x: number; y: number; window: ChartWindow; moved: boolean } | null>(null);
  const [hoverIndex, setHoverIndex] = useState<number | null>(null);
  const svgRef = useRef<SVGSVGElement>(null);

  // ---- local drawing drafts (tab-session only; never synced) ---------- //
  const [tool, setTool] = useState<Tool>("none");
  const [pendingTrend, setPendingTrend] = useState<{ index: number; price: number } | null>(null);
  const [showDrawings, setShowDrawings] = useState(true);
  const [drawings, setDrawings] = useState<Drawing[]>([]);
  const storageKey = instrument && timeframe ? drawingsKey(instrument, timeframe) : null;

  // Restore drafts for this instrument+timeframe (tab session only).
  useEffect(() => {
    if (!storageKey) return;
    try {
      const raw = sessionStorage.getItem(storageKey);
      setDrawings(raw ? (JSON.parse(raw) as Drawing[]) : []);
    } catch {
      setDrawings([]);
    }
    setPendingTrend(null);
    setTool("none");
  }, [storageKey]);

  // Persist drafts locally (sessionStorage: dies with the tab — by design).
  useEffect(() => {
    if (!storageKey) return;
    try {
      sessionStorage.setItem(storageKey, JSON.stringify(drawings));
    } catch {
      /* storage unavailable — drafts stay in memory only */
    }
  }, [drawings, storageKey]);

  const total = candles.length;
  const effectiveWindow = useMemo(
    () =>
      window_
        ? clampWindow(window_, total)
        : clampWindow({ start: Math.max(0, total - 120), end: total }, total),
    [window_, total],
  );

  const visible = useMemo(
    () => candles.slice(effectiveWindow.start, effectiveWindow.end),
    [candles, effectiveWindow],
  );

  const scale = useMemo(() => {
    const base = priceScale(visible);
    if (!base) return null;
    if (!levels) return base;
    const pts = [levels.entry, levels.stop, levels.target].filter(
      (v): v is number => v != null,
    );
    if (pts.length === 0) return base;
    const min = Math.min(base.min, ...pts);
    const max = Math.max(base.max, ...pts);
    const span = max - min || 1;
    return { min: min - span * 0.04, max: max + span * 0.04, pad: base.pad };
  }, [visible, levels]);

  // ---- pointer interaction -------------------------------------------- //

  const pointers = useRef(new Map<number, { x: number; y: number }>());
  const pinchRef = useRef<number | null>(null);

  const plotCoords = useCallback(
    (clientX: number, clientY: number): { x: number; y: number } | null => {
      const svg = svgRef.current;
      if (!svg) return null;
      const rect = svg.getBoundingClientRect();
      if (rect.width === 0 || rect.height === 0) return null;
      return {
        x: ((clientX - rect.left) / rect.width) * width,
        y: ((clientY - rect.top) / rect.height) * height,
      };
    },
    [width, height],
  );

  const onPointerDown = useCallback(
    (e: React.PointerEvent<SVGSVGElement>) => {
      pointers.current.set(e.pointerId, { x: e.clientX, y: e.clientY });
      if (pointers.current.size === 2) {
        const [a, b] = [...pointers.current.values()];
        pinchRef.current = Math.hypot(a.x - b.x, a.y - b.y);
        dragRef.current = null; // pinch supersedes pan
        return;
      }
      if (pointers.current.size === 1) {
        dragRef.current = { x: e.clientX, y: e.clientY, window: effectiveWindow, moved: false };
        (e.target as Element).setPointerCapture?.(e.pointerId);
      }
    },
    [effectiveWindow],
  );

  const onPointerMove = useCallback(
    (e: React.PointerEvent<SVGSVGElement>) => {
      if (pointers.current.has(e.pointerId)) {
        pointers.current.set(e.pointerId, { x: e.clientX, y: e.clientY });
      }
      // Two-finger pinch zoom around the midpoint.
      if (pointers.current.size === 2 && total > 0) {
        const [a, b] = [...pointers.current.values()];
        const distance = Math.hypot(a.x - b.x, a.y - b.y);
        if (pinchRef.current != null && distance > 0) {
          const factor = 1 / pinchFactor(pinchRef.current, distance);
          const mid = plotCoords((a.x + b.x) / 2, (a.y + b.y) / 2);
          if (mid) {
            const idx = indexAtX(mid.x, effectiveWindow, geometry);
            setWindow(
              zoomWindow(effectiveWindow, total, factor, idx ?? effectiveWindow.end - 1),
            );
          }
        }
        pinchRef.current = distance;
        return;
      }

      const pos = plotCoords(e.clientX, e.clientY);
      if (pos) {
        const idx = indexAtX(pos.x, effectiveWindow, geometry);
        setHoverIndex(idx);
      }
      const drag = dragRef.current;
      if (!drag || !pos) return;
      const dx = e.clientX - drag.x;
      if (Math.abs(dx) > 4) drag.moved = true;
      const plotW = width - geometry.paddingLeft;
      const count = Math.max(effectiveWindow.end - effectiveWindow.start, 1);
      const deltaCandles = Math.round((-dx / plotW) * count);
      if (deltaCandles !== 0) {
        const next = panWindow(drag.window, total, deltaCandles);
        setWindow(next);
        dragRef.current = { x: e.clientX, y: e.clientY, window: next, moved: drag.moved };
      }
    },
    [effectiveWindow, geometry, plotCoords, total, width],
  );

  const onPointerUp = useCallback(
    (e: React.PointerEvent<SVGSVGElement>) => {
      pointers.current.delete(e.pointerId);
      if (pointers.current.size < 2) pinchRef.current = null;

      const drag = dragRef.current;
      dragRef.current = null;
      // A click (no drag) with a drawing tool active places a drawing.
      if (!drag || drag.moved || tool === "none" || !scale) return;
      const pos = plotCoords(e.clientX, e.clientY);
      if (!pos) return;
      const index = indexAtX(pos.x, effectiveWindow, geometry);
      const price = priceAtY(pos.y, scale, geometry);
      if (index == null || !Number.isFinite(price)) return;

      if (tool === "hline") {
        setDrawings((d) => [...d, { id: `dw_${Date.now()}`, kind: "hline", price }]);
        setTool("none");
      } else if (tool === "trendline") {
        if (pendingTrend == null) {
          setPendingTrend({ index, price });
        } else {
          setDrawings((d) => [
            ...d,
            {
              id: `dw_${Date.now()}`,
              kind: "trendline",
              price: pendingTrend.price,
              priceB: price,
              indexA: pendingTrend.index,
              indexB: index,
            },
          ]);
          setPendingTrend(null);
          setTool("none");
        }
      }
    },
    [effectiveWindow, geometry, pendingTrend, plotCoords, scale, tool],
  );

  // ---- keyboard interaction ------------------------------------------- //

  const onKeyDown = useCallback(
    (e: React.KeyboardEvent<SVGSVGElement>) => {
      if (total === 0) return;
      const count = effectiveWindow.end - effectiveWindow.start;
      const step = Math.max(1, Math.round(count * 0.1));
      let handled = true;
      switch (e.key) {
        case "ArrowLeft":
          setWindow(panWindow(effectiveWindow, total, -step));
          break;
        case "ArrowRight":
          setWindow(panWindow(effectiveWindow, total, step));
          break;
        case "ArrowUp":
        case "+":
        case "=":
          setWindow(zoomWindow(effectiveWindow, total, 0.8, effectiveWindow.end - 1));
          break;
        case "ArrowDown":
        case "-":
          setWindow(zoomWindow(effectiveWindow, total, 1.25, effectiveWindow.end - 1));
          break;
        case "Home":
          setWindow(clampWindow({ start: 0, end: count }, total));
          break;
        case "End":
          setWindow(clampWindow({ start: total - count, end: total }, total));
          break;
        case "Escape":
          setPendingTrend(null);
          setTool("none");
          break;
        default:
          handled = false;
      }
      if (handled) {
        e.preventDefault();
        e.stopPropagation();
      }
    },
    [effectiveWindow, total],
  );

  const hovered = hoverIndex != null ? candles[hoverIndex] ?? null : null;
  const maxVol = useMemo(() => maxVolume(visible), [visible]);
  const plotH = height - geometry.paddingBottom;
  const candleW = Math.max(
    1.5,
    ((width - geometry.paddingLeft) / Math.max(visible.length, 1)) * 0.62,
  );

  const crosshairX =
    hoverIndex != null ? candleX(hoverIndex, effectiveWindow, geometry) : null;

  return (
    <div className="chart-wrap" style={{ position: "relative" }}>
      {/* Drawing toolbar — local drafts, never server state */}
      <div className="chart-toolbar" role="toolbar" aria-label="Chart tools">
        <button
          className={`btn btn-sm ${tool === "hline" ? "btn-primary" : ""}`}
          aria-pressed={tool === "hline"}
          onClick={() => {
            setPendingTrend(null);
            setTool((t) => (t === "hline" ? "none" : "hline"));
          }}
        >
          ─ Level
        </button>
        <button
          className={`btn btn-sm ${tool === "trendline" ? "btn-primary" : ""}`}
          aria-pressed={tool === "trendline"}
          onClick={() => {
            setPendingTrend(null);
            setTool((t) => (t === "trendline" ? "none" : "trendline"));
          }}
        >
          ╱ Trendline
        </button>
        <label style={{ display: "flex", gap: 6, alignItems: "center", fontSize: "var(--text-xs)" }}>
          <input
            type="checkbox"
            checked={showDrawings}
            onChange={(e) => setShowDrawings(e.target.checked)}
          />
          Show drawings
        </label>
        <button
          className="btn btn-sm"
          disabled={drawings.length === 0}
          onClick={() => setDrawings([])}
          title="Remove your local drawings only — never the server analysis."
        >
          Clear drawings
        </button>
        <span className="faint" style={{ marginLeft: "auto", fontSize: "var(--text-xs)" }}>
          {drawings.length > 0
            ? `${drawings.length} local draft${drawings.length === 1 ? "" : "s"} — this browser tab only, not synced`
            : "Drawings are local drafts (this tab only, not synced)"}
          {tool !== "none"
            ? ` · click the chart to place${tool === "trendline" && pendingTrend == null ? " the start point" : ""}${tool === "trendline" && pendingTrend != null ? " the end point" : ""} (Esc cancels)`
            : ""}
        </span>
      </div>

      <svg
        ref={svgRef}
        role="img"
        aria-label={ariaLabel}
        aria-keyshortcuts="ArrowLeft ArrowRight pan; ArrowUp ArrowDown plus minus zoom; Home End jump; Escape cancel drawing"
        tabIndex={0}
        width="100%"
        viewBox={`0 0 ${width} ${height}`}
        style={{ display: "block", touchAction: "none", cursor: tool === "none" ? "crosshair" : "copy" }}
        onWheel={(e) => {
          e.preventDefault();
          if (total === 0) return;
          const pos = plotCoords(e.clientX, e.clientY);
          const idx = pos ? indexAtX(pos.x, effectiveWindow, geometry) : null;
          const focus = idx ?? effectiveWindow.end - 1;
          const factor = e.deltaY > 0 ? 1.15 : 0.87;
          setWindow(zoomWindow(effectiveWindow, total, factor, focus));
        }}
        onPointerDown={onPointerDown}
        onPointerMove={onPointerMove}
        onPointerUp={onPointerUp}
        onPointerCancel={onPointerUp}
        onPointerLeave={() => {
          setHoverIndex(null);
          dragRef.current = null;
        }}
        onDoubleClick={() => setWindow(null)}
        onKeyDown={onKeyDown}
      >
        {/* price axis gridlines */}
        {scale &&
          [0, 0.25, 0.5, 0.75, 1].map((t) => {
            const price = scale.min + (scale.max - scale.min) * (1 - t);
            const y = priceY(price, scale, geometry);
            return (
              <g key={t}>
                <line
                  x1={geometry.paddingLeft}
                  x2={width}
                  y1={y}
                  y2={y}
                  stroke="var(--line)"
                  strokeWidth={1}
                />
                <text x={4} y={y + 4} fontSize={11} fill={AXIS} className="tnum">
                  {formatPrice(price)}
                </text>
              </g>
            );
          })}

        {/* time axis */}
        {timeTicks(effectiveWindow).map((i) => {
          const x = candleX(i, effectiveWindow, geometry);
          return (
            <g key={i}>
              <line
                x1={x}
                x2={x}
                y1={0}
                y2={plotH}
                stroke="var(--line)"
                strokeWidth={0.5}
              />
              <text
                x={x}
                y={height - 26}
                fontSize={11}
                fill={AXIS}
                textAnchor="middle"
              >
                {candles[i] ? formatTime(candles[i].opened_at) : ""}
              </text>
            </g>
          );
        })}

        {/* candles + volume */}
        {scale &&
          visible.map((c, vi) => {
            const i = effectiveWindow.start + vi;
            const x = candleX(i, effectiveWindow, geometry);
            const isUp = c.close >= c.open;
            const color = isUp ? UP : DOWN;
            const yHigh = priceY(c.high, scale, geometry);
            const yLow = priceY(c.low, scale, geometry);
            const yOpen = priceY(c.open, scale, geometry);
            const yClose = priceY(c.close, scale, geometry);
            const bodyTop = Math.min(yOpen, yClose);
            const bodyH = Math.max(1, Math.abs(yClose - yOpen));
            const formingCandle = !c.complete;
            const volH =
              maxVol > 0 ? (c.volume / maxVol) * 34 : 0;
            return (
              <g key={c.opened_at}>
                {/* volume band */}
                <rect
                  x={x - candleW / 2}
                  y={plotH - volH}
                  width={candleW}
                  height={volH}
                  fill={color}
                  opacity={0.28}
                />
                {/* wick */}
                <line
                  x1={x}
                  x2={x}
                  y1={yHigh}
                  y2={yLow}
                  stroke={color}
                  strokeWidth={1}
                />
                {/* body: hollow while the candle is still forming */}
                <rect
                  x={x - candleW / 2}
                  y={bodyTop}
                  width={candleW}
                  height={bodyH}
                  fill={formingCandle ? "transparent" : color}
                  stroke={formingCandle ? color : "none"}
                  strokeWidth={formingCandle ? 1.4 : 0}
                  strokeDasharray={formingCandle ? "2,2" : undefined}
                />
              </g>
            );
          })}

        {/* strategy levels — only from real results (provenance labelled) */}
        {scale && levels
          ? (
              [
                ["entry", levels.entry, "var(--accent)"],
                ["stop", levels.stop, DOWN],
                ["target", levels.target, UP],
              ] as const
            ).map(([name, value, color]) =>
              value == null ? null : (
                <g key={name}>
                  <line
                    x1={geometry.paddingLeft}
                    x2={width}
                    y1={priceY(value, scale, geometry)}
                    y2={priceY(value, scale, geometry)}
                    stroke={color}
                    strokeWidth={1}
                    strokeDasharray="6,4"
                    opacity={0.85}
                  />
                  <text
                    x={width - 6}
                    y={priceY(value, scale, geometry) - 4}
                    fontSize={10}
                    fill={color}
                    textAnchor="end"
                  >
                    {name} {formatPrice(value)}
                  </text>
                </g>
              ),
            )
          : null}

        {/* USER drawings — local drafts, visually distinct from AI levels */}
        {scale && showDrawings
          ? drawings.map((d) => {
              if (d.kind === "hline") {
                const y = priceY(d.price, scale, geometry);
                return (
                  <g key={d.id}>
                    <line
                      x1={geometry.paddingLeft}
                      x2={width}
                      y1={y}
                      y2={y}
                      stroke={DRAW_COLOR}
                      strokeWidth={1.2}
                      opacity={0.9}
                    />
                    <text x={geometry.paddingLeft + 4} y={y - 4} fontSize={10} fill={DRAW_COLOR}>
                      your level {formatPrice(d.price)}
                    </text>
                  </g>
                );
              }
              if (d.indexA == null || d.indexB == null || d.priceB == null) return null;
              const x1 = candleX(d.indexA, effectiveWindow, geometry);
              const y1 = priceY(d.price, scale, geometry);
              const x2 = candleX(d.indexB, effectiveWindow, geometry);
              const y2 = priceY(d.priceB, scale, geometry);
              return (
                <g key={d.id}>
                  <line
                    x1={x1}
                    y1={y1}
                    x2={x2}
                    y2={y2}
                    stroke={DRAW_COLOR}
                    strokeWidth={1.4}
                    opacity={0.9}
                  />
                  <circle cx={x1} cy={y1} r={2.5} fill={DRAW_COLOR} />
                  <circle cx={x2} cy={y2} r={2.5} fill={DRAW_COLOR} />
                </g>
              );
            })
          : null}

        {/* pending trendline start marker */}
        {scale && pendingTrend != null ? (
          <circle
            cx={candleX(pendingTrend.index, effectiveWindow, geometry)}
            cy={priceY(pendingTrend.price, scale, geometry)}
            r={4}
            fill="none"
            stroke={DRAW_COLOR}
            strokeWidth={1.5}
          />
        ) : null}

        {/* crosshair + readout */}
        {scale && hovered && crosshairX != null ? (
          <g>
            <line
              x1={crosshairX}
              x2={crosshairX}
              y1={0}
              y2={plotH}
              stroke="var(--line-strong)"
              strokeWidth={1}
            />
            <line
              x1={geometry.paddingLeft}
              x2={width}
              y1={priceY(hovered.close, scale, geometry)}
              y2={priceY(hovered.close, scale, geometry)}
              stroke="var(--line-strong)"
              strokeWidth={1}
              strokeDasharray="3,3"
            />
          </g>
        ) : null}

        {/* forming-candle marker */}
        {forming && total > 0 ? (
          <text
            x={width - 8}
            y={14}
            fontSize={11}
            fill="var(--warn)"
            textAnchor="end"
          >
            ◌ last candle forming
          </text>
        ) : null}
      </svg>

      {/* OHLCV readout */}
      <div className="chart-readout tnum" aria-live="polite">
        {hovered ? (
          <>
            <span>O {formatPrice(hovered.open)}</span>
            <span>H {formatPrice(hovered.high)}</span>
            <span>L {formatPrice(hovered.low)}</span>
            <span>C {formatPrice(hovered.close)}</span>
            <span>V {hovered.volume.toLocaleString()}</span>
            <span className="faint">{formatTime(hovered.opened_at)}</span>
            {hovered.complete ? null : (
              <span className="chip chip-warn" style={{ marginLeft: 6 }}>forming</span>
            )}
          </>
        ) : (
          <span className="faint">
            hover or focus for OHLCV · scroll/pinch/+/- to zoom · drag or arrow keys to pan ·
            double-click to reset
          </span>
        )}
      </div>

      {levels ? (
        <div className="faint" style={{ marginTop: 6 }}>
          Levels from <strong>{levels.label}</strong> — drawn from the strategy
          result, never computed here. Your drawings are separate local drafts.
        </div>
      ) : null}
    </div>
  );
}
