import { useCallback, useEffect, useRef, useState } from "react";

// Fetches the initial snapshot over REST, then listens for new detections on
// SSE. A 5s stats poll stays as a fallback in case the stream drops.
export function useAnalytics() {
  const [stats, setStats] = useState(null);
  const [detections, setDetections] = useState([]);
  const [connected, setConnected] = useState(false);
  const [error, setError] = useState("");

  const runRef = useRef(null);
  const statsTimer = useRef(null);

  const loadStats = useCallback(async () => {
    try {
      const res = await fetch("/api/stats?runId=latest", { cache: "no-store" });
      if (!res.ok) throw new Error(`stats request failed (${res.status})`);
      const data = await res.json();
      setStats(data);
      if (data.run?.runId) runRef.current = data.run.runId;
      setError("");
      return data;
    } catch (err) {
      setError(err.message || "Cannot reach the API");
      return null;
    }
  }, []);

  const loadDetections = useCallback(async () => {
    try {
      const res = await fetch("/api/detections?runId=latest&limit=40", { cache: "no-store" });
      if (!res.ok) throw new Error(`detections request failed (${res.status})`);
      const data = await res.json();
      setDetections(data.detections || []);
    } catch {
      // the error banner is handled by loadStats
    }
  }, []);

  const refresh = useCallback(async () => {
    await Promise.all([loadStats(), loadDetections()]);
  }, [loadStats, loadDetections]);

  useEffect(() => {
    refresh();
    const id = setInterval(() => loadStats(), 5000);
    return () => clearInterval(id);
  }, [refresh, loadStats]);

  useEffect(() => {
    const es = new EventSource("/api/stream?runId=latest");

    es.onopen = () => setConnected(true);
    es.onerror = () => setConnected(false);

    const onDetection = (event) => {
      let row;
      try {
        row = JSON.parse(event.data);
      } catch {
        return;
      }

      // new run_id means the inference process was restarted
      if (runRef.current && row.run_id !== runRef.current) {
        refresh();
        return;
      }
      runRef.current = row.run_id;

      setDetections((prev) => {
        if (prev.some((d) => d.id === row.id)) return prev;
        return [row, ...prev].slice(0, 40);
      });

      if (statsTimer.current) clearTimeout(statsTimer.current);
      statsTimer.current = setTimeout(() => loadStats(), 200);
    };

    es.addEventListener("detection", onDetection);
    return () => {
      es.removeEventListener("detection", onDetection);
      es.close();
      if (statsTimer.current) clearTimeout(statsTimer.current);
    };
  }, [refresh, loadStats]);

  return { stats, detections, connected, error, refresh };
}
