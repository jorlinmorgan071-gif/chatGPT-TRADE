import type { ReactNode } from "react";
import { ApiError } from "@/api/client";

/**
 * Renders an ApiError honestly: friendly sentence, exact server message,
 * trace id for support. Never hides that something failed.
 */
export function ErrorBanner({
  error,
  onRetry,
}: {
  error: ApiError | null;
  onRetry?: () => void;
}) {
  if (!error) return null;
  return (
    <div className="banner banner-danger" role="alert">
      <div className="banner-body">
        <strong>{error.userMessage()}</strong>
        {error.message && error.message !== error.userMessage() ? (
          <div className="faint">{error.message}</div>
        ) : null}
        {error.traceId ? <span className="trace">trace {error.traceId}</span> : null}
        {error.retryAfter ? (
          <span className="trace">retry after {error.retryAfter}s</span>
        ) : null}
      </div>
      {onRetry ? (
        <button className="btn btn-sm" onClick={onRetry}>
          Retry
        </button>
      ) : null}
    </div>
  );
}

export function InfoBanner({ children }: { children: ReactNode }) {
  return (
    <div className="banner banner-info" role="note">
      <div className="banner-body">{children}</div>
    </div>
  );
}

export function UnavailableBanner({
  title,
  children,
}: {
  title: string;
  children?: ReactNode;
}) {
  return (
    <div className="banner banner-warn" role="note">
      <div className="banner-body">
        <strong>{title}</strong>
        {children ? <div>{children}</div> : null}
      </div>
    </div>
  );
}
