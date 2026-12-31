import { afterEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, render } from "@testing-library/react";
import { useDocumentVisible } from "./useDocumentVisible";

function Probe() {
  const visible = useDocumentVisible();
  return <span data-testid="visible">{String(visible)}</span>;
}

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

describe("useDocumentVisible", () => {
  it("reports the current visibility state", () => {
    vi.spyOn(document, "visibilityState", "get").mockReturnValue("visible");
    render(<Probe />);
    expect(document.body.textContent).toContain("true");
  });

  it("reacts to visibilitychange events (battery-aware polling signal)", () => {
    const listeners: Array<() => void> = [];
    vi.spyOn(document, "addEventListener").mockImplementation(
      (_type: string, cb: EventListenerOrEventListenerObject) => {
        listeners.push(cb as () => void);
      },
    );
    const visibilitySpy = vi
      .spyOn(document, "visibilityState", "get")
      .mockReturnValue("visible");
    const { unmount } = render(<Probe />);

    visibilitySpy.mockReturnValue("hidden");
    act(() => listeners.forEach((l) => l()));
    expect(document.body.textContent).toContain("false");

    visibilitySpy.mockReturnValue("visible");
    act(() => listeners.forEach((l) => l()));
    expect(document.body.textContent).toContain("true");
    unmount();
  });
});
