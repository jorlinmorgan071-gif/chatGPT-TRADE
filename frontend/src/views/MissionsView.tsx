/**
 * Missions — history and detail of orchestrator runs, straight from
 * GET /missions and GET /missions/{id}.
 */
import { useCallback, useEffect, useState } from "react";
import { missions as missionsApi } from "@/api/endpoints";
import type { Mission } from "@/api/types";
import { MissionResultCard } from "@/components/MissionCard";
import { ErrorBanner } from "@/components/ErrorBanner";
import { EmptyState, Loading, StatusChip, formatTime } from "@/components/ui";
import { useApiError, useSession } from "@/state/session";

export function MissionsView() {
  const { stage } = useSession();
  const { error, capture, clear } = useApiError();
  const [list, setList] = useState<Mission[] | null>(null);
  const [detail, setDetail] = useState<Mission | null>(null);
  const [detailLoading, setDetailLoading] = useState(false);

  const active = stage === "active";

  const load = useCallback(async () => {
    try {
      const result = await missionsApi.list(100);
      setList(result.items);
      clear();
    } catch (err) {
      capture(err);
    }
  }, [capture, clear]);

  useEffect(() => {
    if (active) void load();
  }, [active, load]);

  async function open(id: string) {
    setDetailLoading(true);
    try {
      const m = await missionsApi.get(id);
      setDetail(m);
    } catch (err) {
      capture(err);
    } finally {
      setDetailLoading(false);
    }
  }

  return (
    <div className="content-inner">
      <div className="page-head">
        <div>
          <h1>Missions</h1>
          <p>Orchestrated research runs — every task, status and duration as recorded by the platform.</p>
        </div>
      </div>

      {error ? (
        <div style={{ marginBottom: "var(--space-4)" }}>
          <ErrorBanner error={error} onRetry={() => void load()} />
        </div>
      ) : null}

      {list === null ? (
        <Loading>Loading missions…</Loading>
      ) : list.length === 0 ? (
        <EmptyState
          title="No missions yet"
          hint="Run one from the Conversation view in Research mode."
        />
      ) : (
        <div className="panel" style={{ overflowX: "auto" }}>
          <table className="table">
            <thead>
              <tr>
                <th>Mission</th>
                <th>Workflow</th>
                <th>Status</th>
                <th>Errors</th>
                <th>Finished</th>
                <th />
              </tr>
            </thead>
            <tbody>
              {list.map((m) => (
                <tr key={m.mission_id}>
                  <td className="mono">{m.mission_id}</td>
                  <td className="mono">{m.workflow}</td>
                  <td><StatusChip status={m.status} /></td>
                  <td className="tnum">{m.error_count}</td>
                  <td>{formatTime(m.finished_at ?? m.created_at)}</td>
                  <td>
                    <button className="btn btn-sm" onClick={() => void open(m.mission_id)}>
                      Inspect
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}

      {detailLoading ? (
        <div style={{ marginTop: "var(--space-5)" }}>
          <Loading>Loading mission detail…</Loading>
        </div>
      ) : null}

      {detail ? (
        <div style={{ marginTop: "var(--space-5)" }}>
          <div className="page-head" style={{ marginBottom: "var(--space-3)" }}>
            <h2>{detail.mission_id}</h2>
            <button className="btn btn-sm" onClick={() => setDetail(null)}>
              Close
            </button>
          </div>
          <MissionResultCard mission={detail} />
        </div>
      ) : null}
    </div>
  );
}
