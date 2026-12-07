import { useCallback, useState } from "react";
import { ApiError, api } from "./api";
import { usePolling } from "./usePolling";
import Banner from "./components/Banner";
import ControlPanel from "./components/ControlPanel";
import HistoryTable from "./components/HistoryTable";
import IntersectionView from "./components/IntersectionView";
import JunctionBar from "./components/JunctionBar";

const NO_FILTERS = { event_type: "", direction: "", mode: "" };

export default function App() {
  const [junctions, setJunctions] = useState([]);
  const [selectedId, setSelectedId] = useState(null);
  const [snap, setSnap] = useState(null);
  const [history, setHistory] = useState({ rows: [], loading: true });
  const [filters, setFilters] = useState(NO_FILTERS);
  const [banner, setBanner] = useState(null); // { kind: "offline" | "error" | "info", message }
  const [busy, setBusy] = useState(null); // label of the in-flight action, or null

  const markOffline = useCallback((err) => {
    if (err instanceof ApiError && err.offline) {
      setBanner({ kind: "offline", message: err.message });
      return true;
    }
    return false;
  }, []);

  const clearOffline = () => setBanner((b) => (b?.kind === "offline" ? null : b));

  const refreshJunctions = useCallback(async () => {
    try {
      const list = await api.listJunctions();
      setJunctions(list);
      setSelectedId((cur) => cur ?? list[0]?.junction_id ?? null);
      clearOffline();
    } catch (e) {
      if (!markOffline(e)) setBanner({ kind: "error", message: e.message });
    }
  }, [markOffline]);

  const refreshSnapshot = useCallback(async () => {
    if (!selectedId) return;
    try {
      setSnap(await api.getJunction(selectedId));
      clearOffline();
    } catch (e) {
      if (!markOffline(e)) setBanner({ kind: "error", message: e.message });
    }
  }, [selectedId, markOffline]);

  const refreshHistory = useCallback(async () => {
    if (!selectedId) return;
    try {
      setHistory({ rows: await api.history(selectedId, { ...filters, limit: 150 }), loading: false });
    } catch (e) {
      markOffline(e);
    }
  }, [selectedId, filters, markOffline]);

  usePolling(refreshJunctions, 3000);
  usePolling(refreshSnapshot, 700, [selectedId]);
  usePolling(refreshHistory, 1500, [selectedId, filters]);

  /** Wraps every user action: disables controls while in flight, turns failures into banners. */
  const run = useCallback(
    async (label, fn) => {
      setBusy(label);
      try {
        await fn();
        setBanner((b) => (b?.kind === "error" ? null : b));
        await Promise.all([refreshSnapshot(), refreshHistory()]);
        return true;
      } catch (e) {
        if (!markOffline(e)) setBanner({ kind: "error", message: `Command rejected: ${e.message}` });
        return false;
      } finally {
        setBusy(null);
      }
    },
    [refreshSnapshot, refreshHistory, markOffline]
  );

  const createJunction = (payload) =>
    run("create", async () => {
      const created = await api.createJunction(payload);
      await refreshJunctions();
      setSelectedId(created.junction_id);
      setFilters(NO_FILTERS);
      setHistory({ rows: [], loading: true });
    });

  const select = (id) => {
    setSnap(null);
    setHistory({ rows: [], loading: true });
    setSelectedId(id);
  };

  return (
    <div className="app">
      <header className="topbar">
        <h1>Bay interlock</h1>
        <p>Factory floor traffic control</p>
      </header>
      <Banner banner={banner} onDismiss={() => setBanner(null)} />
      <JunctionBar junctions={junctions} selectedId={selectedId} onSelect={select} onCreate={createJunction} busy={busy !== null} />

      {!snap ? (
        <div className="panel loading">{banner?.kind === "offline" ? "Waiting for the backend…" : "Loading junction…"}</div>
      ) : (
        <main className="layout">
          <div className="panel stage-panel">
            <IntersectionView snap={snap} />
            {!snap.in_sync && <p className="sync-note">Desired and actual signals differ. The controller has not confirmed the last command.</p>}
          </div>
          <ControlPanel key={snap.junction_id} snap={snap} junctionId={snap.junction_id} run={run} busy={busy} setBanner={setBanner} />
          <HistoryTable rows={history.rows} loading={history.loading} filters={filters} onFilters={setFilters} />
        </main>
      )}
    </div>
  );
}
