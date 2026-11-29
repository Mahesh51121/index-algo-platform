import { useEffect, useRef, useState } from "react";
import { useSession } from "../store/session";
import type { Envelope } from "../types/api";

export type StreamState = "connecting" | "open" | "reconnecting" | "closed" | "unauthorised";

export interface StreamOptions {
  onMessage: (msg: Envelope) => void;
  /** Called when a sequence number arrives out of order (it is dropped). */
  onOutOfOrder?: (msg: Envelope) => void;
  enabled?: boolean;
  socketFactory?: (url: string) => WebSocket;
}

export function wsUrl(path: string, after: number): string {
  const loc = window.location;
  const proto = loc.protocol === "https:" ? "wss:" : "ws:";
  return `${proto}//${loc.host}${path}?after=${after}`;
}

/** Authenticated stream with resume-from-sequence and capped exponential backoff.
 * The token is sent as the first message, never in the URL. */
export function useStream(path: string, opts: StreamOptions): StreamState {
  const token = useSession((s) => s.token);
  const [state, setState] = useState<StreamState>("connecting");
  const last = useRef(0);
  const cb = useRef(opts);
  cb.current = opts;

  useEffect(() => {
    if (!token || opts.enabled === false) return;
    let socket: WebSocket | null = null;
    let attempt = 0;
    let timer: ReturnType<typeof setTimeout> | undefined;
    let stopped = false;

    const connect = () => {
      const make = cb.current.socketFactory ?? ((u: string) => new WebSocket(u));
      socket = make(wsUrl(path, last.current));
      socket.onopen = () => socket?.send(JSON.stringify({ type: "auth", token }));
      socket.onmessage = (ev) => {
        const msg = JSON.parse(ev.data) as Envelope;
        if (msg.event_type === "AUTHENTICATED") {
          attempt = 0;
          setState("open");
          return;
        }
        if (msg.sequence <= last.current) {
          cb.current.onOutOfOrder?.(msg);
          return;
        }
        last.current = msg.sequence;
        cb.current.onMessage(msg);
      };
      socket.onclose = (ev) => {
        if (stopped) return;
        if (ev.code === 4401) {
          setState("unauthorised");
          return;
        }
        setState("reconnecting");
        const delay = Math.min(30_000, 1000 * 2 ** attempt++);
        timer = setTimeout(connect, delay);
      };
    };
    setState("connecting");
    connect();
    return () => {
      stopped = true;
      clearTimeout(timer);
      socket?.close();
      setState("closed");
    };
  }, [path, token, opts.enabled]);

  return state;
}
