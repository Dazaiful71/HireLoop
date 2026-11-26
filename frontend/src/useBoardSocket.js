import { useEffect, useRef, useState } from "react";
import { boardSocketUrl } from "./api";

/**
 * Subscribes to live board events for a job. Reconnects with backoff if the
 * connection drops (server restart, laptop sleep), and pings to keep proxies from
 * closing an idle socket.
 */
export function useBoardSocket(jobId, onEvent) {
  const [status, setStatus] = useState("connecting");
  const [viewers, setViewers] = useState(1);
  const handler = useRef(onEvent);
  handler.current = onEvent;

  useEffect(() => {
    let ws;
    let retry = 0;
    let closedByUs = false;
    let pingTimer;
    let retryTimer;

    const connect = () => {
      setStatus("connecting");
      ws = new WebSocket(boardSocketUrl(jobId));
      ws.onopen = () => {
        retry = 0;
        setStatus("live");
        pingTimer = setInterval(() => ws.readyState === 1 && ws.send("ping"), 25000);
      };
      ws.onmessage = (msg) => {
        const event = JSON.parse(msg.data);
        if (event.type === "presence") setViewers(event.viewers);
        else handler.current(event);
      };
      ws.onclose = () => {
        clearInterval(pingTimer);
        if (closedByUs) return;
        setStatus("reconnecting");
        retry += 1;
        retryTimer = setTimeout(connect, Math.min(1000 * 2 ** retry, 15000));
      };
    };

    connect();
    return () => {
      closedByUs = true;
      clearInterval(pingTimer);
      clearTimeout(retryTimer);
      ws?.close();
    };
  }, [jobId]);

  return { status, viewers };
}
