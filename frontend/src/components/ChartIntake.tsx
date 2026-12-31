/**
 * Chart screenshot intake — local validation and preview only. The platform
 * has no chart-image analysis service; this panel states that honestly and
 * uploads nothing.
 */
import { useEffect, useState } from "react";
import { ApiError } from "@/api/client";
import { ErrorBanner, UnavailableBanner } from "./ErrorBanner";

export function ChartIntakePanel() {
  const [file, setFile] = useState<{ name: string; size: number; url: string } | null>(null);
  const [validation, setValidation] = useState<string | null>(null);
  const [dragOver, setDragOver] = useState(false);

  useEffect(() => {
    return () => {
      if (file) URL.revokeObjectURL(file.url);
    };
  }, [file]);

  function accept(f: File | null | undefined) {
    setValidation(null);
    if (!f) return;
    if (!IMAGE_TYPES.includes(f.type)) {
      setValidation(`Unsupported format “${f.type || "unknown"}”. Use PNG, JPEG or WebP.`);
      return;
    }
    if (f.size > IMAGE_MAX_BYTES) {
      setValidation(`File is ${(f.size / 1048576).toFixed(1)} MB — the limit is 5 MB.`);
      return;
    }
    if (file) URL.revokeObjectURL(file.url);
    setFile({ name: f.name, size: f.size, url: URL.createObjectURL(f) });
  }

  return (
    <section className="panel panel-pad" aria-label="Chart screenshot intake">
      <h3>Chart screenshot</h3>
      <p className="faint" style={{ marginBottom: "var(--space-4)" }}>
        Select a chart screenshot to prepare it for analysis. Validation and
        preview happen in your browser.
      </p>

      {validation ? (
        <div style={{ marginBottom: "var(--space-3)" }}>
          <ErrorBanner error={new ApiError({ status: 422, code: "validation_failed", message: validation })} />
        </div>
      ) : null}

      {!file ? (
        <label
          className={`dropzone${dragOver ? " dragover" : ""}`}
          style={{ display: "block", cursor: "pointer" }}
          onDragOver={(e) => {
            e.preventDefault();
            setDragOver(true);
          }}
          onDragLeave={() => setDragOver(false)}
          onDrop={(e) => {
            e.preventDefault();
            setDragOver(false);
            accept(e.dataTransfer.files?.[0]);
          }}
        >
          <input
            type="file"
            accept="image/png,image/jpeg,image/webp"
            style={{ display: "none" }}
            onChange={(e) => accept(e.target.files?.[0])}
          />
          <strong>Drop a chart screenshot or click to choose</strong>
          <div className="faint">PNG, JPEG or WebP · up to 5 MB</div>
        </label>
      ) : (
        <div>
          <img className="chart-preview" src={file.url} alt={`Chart screenshot ${file.name}`} />
          <p className="faint" style={{ marginTop: "var(--space-2)" }}>
            {file.name} · {(file.size / 1024).toFixed(0)} KB — validated, ready for analysis.
          </p>
          <button className="btn btn-sm" onClick={() => {
            URL.revokeObjectURL(file.url);
            setFile(null);
          }}>
            Remove
          </button>
        </div>
      )}

      <div style={{ marginTop: "var(--space-4)", display: "flex", flexDirection: "column", gap: "var(--space-3)" }}>
        <UnavailableBanner title="Chart analysis not connected">
          The platform has no chart-image analysis service — there is no
          upload or vision endpoint in the API. Your file stays in this
          browser; it is not uploaded, and no values are extracted or
          invented. Prerequisite: a real backend contract (image upload +
          analysis with instrument/timeframe/levels as <em>unconfirmed
          candidates</em> until verified against market data).
        </UnavailableBanner>

        <details className="quality-guide">
          <summary className="faint" style={{ cursor: "pointer" }}>
            How to prepare a screenshot for analysis (for when the service
            ships)
          </summary>
          <ul className="faint" style={{ margin: "var(--space-3) 0 0", paddingLeft: "1.1rem" }}>
            <li>capture the full chart area — <strong>cropped axes cannot be read</strong></li>
            <li>keep the <strong>symbol and timeframe visible</strong> in the frame</li>
            <li>use a sharp, high-resolution capture — <strong>blurry or low-resolution images hide labels</strong></li>
            <li>make sure the <strong>price scale is not hidden or clipped</strong></li>
            <li>avoid dense indicator panels overlapping price — <strong>overlays obscure the candles</strong></li>
            <li>include <strong>enough candles</strong> for structure (a handful of bars is not analysable)</li>
          </ul>
          <p className="faint" style={{ marginTop: "var(--space-2)" }}>
            These are exactly the warnings a real analysis service would
            return (blurry, low resolution, cropped axes, hidden timeframe,
            unreadable labels, overlays, too few candles). They are listed
            as preparation guidance only — no analysis is performed here,
            and any instrument/timeframe/levels would remain unconfirmed
            candidates until verified against real market data.
          </p>
        </details>
      </div>
    </section>
  );
}

// Chart intake limits — client-side validation only, enforced before preview.
const IMAGE_TYPES = ["image/png", "image/jpeg", "image/webp"];
const IMAGE_MAX_BYTES = 5 * 1024 * 1024;
