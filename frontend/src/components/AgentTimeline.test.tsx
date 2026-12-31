import { afterEach, describe, expect, it } from "vitest";
import { cleanup, render, screen } from "@testing-library/react";
import { AgentTimeline } from "./AgentTimeline";

afterEach(() => cleanup());

const tasks = [
  {
    task_key: "signal",
    capability: "strategy",
    status: "succeeded",
    assigned_agent: "analyst",
    attempts: 1,
    output: { tool: "strategy.evaluate" },
    error: null,
    duration_ms: 4,
  },
  {
    task_key: "signal-check",
    capability: "strategy",
    status: "succeeded",
    assigned_agent: "analyst",
    attempts: 1,
    output: { tool: "strategy.evaluate" },
    error: null,
    duration_ms: 3,
  },
  {
    task_key: "backtest",
    capability: "backtesting",
    status: "failed",
    assigned_agent: null,
    attempts: 2,
    output: null,
    error: { code: "validation_failed", message: "candles out of order" },
    duration_ms: 11,
  },
];

describe("AgentTimeline", () => {
  it("renders each task with its agent, tool, status and duration", () => {
    render(<AgentTimeline tasks={tasks} />);
    expect(screen.getAllByText("signal").length).toBeGreaterThanOrEqual(1);
    expect(screen.getByText("signal-check")).toBeInTheDocument();
    expect(screen.getByText("backtest")).toBeInTheDocument();
    expect(screen.getAllByText("analyst").length).toBe(2);
    expect(screen.getAllByText("strategy.evaluate").length).toBe(2);
    expect(screen.getByText("4 ms")).toBeInTheDocument();
    expect(screen.getByText("11 ms")).toBeInTheDocument();
  });

  it("shows unassigned for tasks without an agent — never a fabricated name", () => {
    render(<AgentTimeline tasks={tasks} />);
    expect(screen.getByText("unassigned")).toBeInTheDocument();
  });

  it("shows retry attempts and the real server error for failures", () => {
    render(<AgentTimeline tasks={tasks} />);
    expect(screen.getByText("×2")).toBeInTheDocument();
    expect(screen.getByText(/candles out of order/)).toBeInTheDocument();
    expect(screen.getByText(/validation_failed/)).toBeInTheDocument();
  });

  it("renders nothing for an empty task list", () => {
    const { container } = render(<AgentTimeline tasks={[]} />);
    expect(container.querySelector(".agent-timeline")).toBeNull();
  });

  it("hides error detail in compact mode but keeps the status", () => {
    render(<AgentTimeline tasks={tasks} compact />);
    expect(screen.queryByText(/candles out of order/)).not.toBeInTheDocument();
    expect(screen.getByText("failed")).toBeInTheDocument();
  });
});
