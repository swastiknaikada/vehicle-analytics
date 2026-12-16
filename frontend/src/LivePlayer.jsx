import { useEffect, useRef, useState } from "react";
import Hls from "hls.js";

const HLS_SRC =
  import.meta.env.VITE_HLS_URL || "/hls/annotated/index.m3u8";

export default function LivePlayer() {
  const videoRef = useRef(null);
  const [status, setStatus] = useState("connecting");

  useEffect(() => {
    const video = videoRef.current;
    if (!video) return;

    let hls = null;
    let retryTimer = null;
    let disposed = false;

    const start = () => {
      if (disposed) return;
      setStatus("connecting");

      if (Hls.isSupported()) {
        hls = new Hls({
          lowLatencyMode: true,
          liveSyncDurationCount: 3,
          liveMaxLatencyDurationCount: 8,
          maxLiveSyncPlaybackRate: 1.5,
          backBufferLength: 10,
          manifestLoadingMaxRetry: 6,
          manifestLoadingRetryDelay: 1500,
          levelLoadingMaxRetry: 6,
          fragLoadingMaxRetry: 8,
        });
        hls.loadSource(HLS_SRC);
        hls.attachMedia(video);

        hls.on(Hls.Events.MANIFEST_PARSED, () => {
          video.play().catch(() => {});
        });

        // the video element stays paused after a publisher restart, so resume it
        hls.on(Hls.Events.FRAG_BUFFERED, () => {
          if (video.paused) video.play().catch(() => {});
        });

        hls.on(Hls.Events.ERROR, (_event, data) => {
          if (!data.fatal) return;
          setStatus("reconnecting");
          try {
            hls.destroy();
          } catch {
            // already destroyed
          }
          hls = null;
          if (!disposed) retryTimer = setTimeout(start, 4000);
        });
      } else if (video.canPlayType("application/vnd.apple.mpegurl")) {
        // Safari plays HLS natively
        video.src = HLS_SRC;
        video.play().catch(() => {});
      } else {
        setStatus("unsupported");
      }
    };

    const onPlaying = () => setStatus("playing");
    const onWaiting = () =>
      setStatus((current) => (current === "playing" ? "buffering" : current));
    const onError = () => setStatus("reconnecting");

    video.addEventListener("playing", onPlaying);
    video.addEventListener("waiting", onWaiting);
    video.addEventListener("error", onError);

    start();

    return () => {
      disposed = true;
      clearTimeout(retryTimer);
      video.removeEventListener("playing", onPlaying);
      video.removeEventListener("waiting", onWaiting);
      video.removeEventListener("error", onError);
      if (hls) {
        try {
          hls.destroy();
        } catch {
          // ignore
        }
      }
      video.removeAttribute("src");
      try {
        video.load();
      } catch {
        // ignore
      }
    };
  }, []);

  // A short buffering stall just shows the last frame; keep the big
  // "Connecting..." overlay for when there is no video yet or it went offline.
  const showOverlay =
    status === "connecting" || status === "reconnecting" || status === "unsupported";

  return (
    <div className="player-shell">
      <video
        ref={videoRef}
        className="player-video"
        muted
        autoPlay
        playsInline
        controls
        aria-label="Annotated live traffic stream"
      />

      {showOverlay && (
        <div className="player-overlay">
          {status === "unsupported" ? (
            <>
              <div className="spinner spinner-static">!</div>
              <p>HLS is not supported in this browser.</p>
            </>
          ) : (
            <>
              <div className="spinner" />
              <p>
                {status === "reconnecting"
                  ? "Annotated stream is offline — retrying…"
                  : "Connecting to the annotated feed…"}
              </p>
              <span className="player-hint">
                Start MediaMTX + the inference runner to see bounding boxes.
              </span>
            </>
          )}
        </div>
      )}

    </div>
  );
}
