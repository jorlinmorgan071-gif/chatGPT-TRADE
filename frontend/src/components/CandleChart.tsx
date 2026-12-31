/**
 * CandleChart — interactive SVG candlestick chart over REAL market.candles
 * output. Features:
 * - zoom (wheel, around cursor), pan (drag), double-click reset
 * - crosshair with OHLCV readout for the hovered candle
 * - the still-forming candle (complete=false) is drawn hollow with a badge
 * - price + time axes, volume band, empty/loading/error states
 * - optional strategy levels (entry/stop/target) drawn only when supplied
 *   by a real strategy result — never invented here
 *
 * All data comes from props; nothing is fetched or synthesised inside.
 */
import { useCallback, useMemo, useRef, useState } from "react";
import type { Candle } from "@/api/types";
import {
  candleX,
  clampWindow,
  formatPrice,
  formatTime,
  indexAtX,
  maxVolume,
  panWindow,
  priceScale,
  priceY,
  timeTicks,
  zoomWindow,
  type ChartWindow,
  type PixelGeometry,
} from "./chart/scale";

export interface StrategyLevels {
  /** Provenance label, e.g. "trend_following v1.2.0 · 1h". */
  label: string;
  entry: number | null;
  stop: number | null;
  target: number | null;
}

const UP = "var(--ok)";
const DOWN = "var(--danger)";
const AXIS = "var(--ink-faint)";

export function CandleChart({
  candles,
  width = 920,
  height = 420,
  forming,
  levels,
  ariaLabel = "Candlestick chart",
}: {
  candles: Candle[];
  width?: number;
  height?: number;
  forming?: boolean;
  levels?: StrategyLevels | null;
  ariaLabel?: string;
}) {
  const geometry: PixelGeometry = useMemo(
    () => ({ width, height, paddingLeft: 64, paddingBottom: 46 }),
    [width, height],
  );
  const [window_, setWindow] = useState<ChartWindow | null>(null);
  const dragRef = useRef<{ x: number; window: ChartWindow } | null>(null);
  const [hoverIndex, setHoverIndex] = useState<number | null>(null);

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

  // Price scale includes strategy levels when present so they never clip.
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

  const onWheel = useCallback(
    (e: React.WheelEvent<SVGSVGElement>) => {
      e.preventDefault();
      if (total === 0) return;
      const rect = e.currentTarget.getBoundingClientRect();
      const x = ((e.clientX - rect.left) / rect.width) * width;
      const idx = indexAtX(x, effectiveWindow, geometry);
      const focus = idx ?? effectiveWindow.end - 1;
      const factor = e.deltaY > 0 ? 1.15 : 0.87;
      setWindow(zoomWindow(effectiveWindow, total, factor, focus));
    },
    [effectiveWindow, total, geometry, width],
  );

  const onPointerDown = useCallback(
    (e: React.PointerEvent<SVGSVGElement>) => {
      dragRef.current = { x: e.clientX, window: effectiveWindow };
      (e.target as Element).setPointerCapture?.(e.pointerId);
    },
    [effectiveWindow],
  );

  const onPointerMove = useCallback(
    (e: React.PointerEvent<SVGSVGElement>) => {
      const rect = e.currentTarget.getBoundingClientRect();
      const x = ((e.clientX - rect.left) / rect.width) * width;
      const idx = indexAtX(x, effectiveWindow, geometry);
      setHoverIndex(idx);
      const drag = dragRef.current;
      if (!drag) return;
      const plotW = width - geometry.paddingLeft;
      const count = Math.max(effectiveWindow.end - effectiveWindow.start, 1);
      const dx = e.clientX - drag.x;
      const deltaCandles = Math.round((-dx / plotW) * count);
      if (deltaCandles !== 0) {
        setWindow(panWindow(drag.window, total, deltaCandles));
        dragRef.current = { x: e.clientX, window: panWindow(drag.window, total, deltaCandles) };
      }
    },
    [effectiveWindow, geometry, total, width],
  );

  const onPointerUp = useCallback(() => {
    dragRef.current = null;
  }, []);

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
      <svg
        role="img"
        aria-label={ariaLabel}
        width="100%"
        viewBox={`0 0 ${width} ${height}`}
        style={{ display: "block", touchAction: "none", cursor: "crosshair" }}
        onWheel={onWheel}
        onPointerDown={onPointerDown}
        onPointerMove={onPointerMove}
        onPointerUp={onPointerUp}
        onPointerLeave={() => {
          setHoverIndex(null);
          dragRef.current = null;
        }}
        onDoubleClick={() => setWindow(null)}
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
            hover for OHLCV · scroll to zoom · drag to pan · double-click to reset
          </span>
        )}
      </div>

      {levels ? (
        <div className="faint" style={{ marginTop: 6 }}>
          Levels from <strong>{levels.label}</strong> — drawn from the strategy
          result, never computed here.
        </div>
      ) : null}
    </div>
  );
}
