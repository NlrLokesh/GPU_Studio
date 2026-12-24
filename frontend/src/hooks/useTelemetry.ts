import { useCallback, useEffect, useRef, useState } from "react";
import type { AlertSeverity, TelemetryEvent } from "../types/api";

export type WsStatus = "CONNECTED" | "RECONNECTING" | "DISCONNECTED";

export interface ToastItem {
  id: string;
  eventType: TelemetryEvent["event_type"];
  severity: AlertSeverity;
  title: string;
  message: string;
  providerId?: string | null;
  timestamp: string;
}

interface UseTelemetryOptions {
  onRefresh?: () => void;
}

const REFRESH_EVENT_TYPES = new Set<TelemetryEvent["event_type"]>([
  "ALERT_FIRED",
  "FAILOVER_TRIGGERED",
  "KILL_SWITCH_CHANGED",
  "PROVIDER_STATE_CHANGED",
  "QUOTA_UPDATED",
  "JOB_UPDATE",
  "MCP_STATUS_CHANGED",
]);

function buildToastFromEvent(event: TelemetryEvent): ToastItem | null {
  const payload = event.payload ?? {};
  const id = `${event.event_type}-${event.timestamp}-${Math.random().toString(36).slice(2, 8)}`;

  if (event.event_type === "ALERT_FIRED") {
    const rawSeverity = String(payload.severity ?? "WARNING").toUpperCase();
    const severity: AlertSeverity =
      rawSeverity === "EMERGENCY" ||
      rawSeverity === "CRITICAL" ||
      rawSeverity === "WARNING" ||
      rawSeverity === "INFO"
        ? rawSeverity
        : "WARNING";
    return {
      id,
      eventType: event.event_type,
      severity,
      title: String(payload.title ?? "Studio Watchdog Alert"),
      message: String(payload.message ?? "Telemetry alert received."),
      providerId: event.provider_id,
      timestamp: event.timestamp,
    };
  }

  if (event.event_type === "FAILOVER_TRIGGERED") {
    const fromProvider = String(payload.from_provider ?? event.provider_id ?? "unknown");
    const toProvider = String(payload.to_provider ?? payload.next_provider ?? "fallback");
    const reason = String(payload.reason_code ?? payload.reason ?? "Provider fault");
    return {
      id,
      eventType: event.event_type,
      severity: "WARNING",
      title: `Failover: ${fromProvider} -> ${toProvider}`,
      message: `${reason}${event.job_id ? ` (Job ${event.job_id})` : ""}`,
      providerId: event.provider_id,
      timestamp: event.timestamp,
    };
  }

  if (event.event_type === "KILL_SWITCH_CHANGED") {
    const engaged = Boolean(payload.global_kill_switch);
    return {
      id,
      eventType: event.event_type,
      severity: engaged ? "EMERGENCY" : "INFO",
      title: engaged ? "EMERGENCY CLOUD FREEZE ENGAGED" : "Cloud Freeze Released",
      message: String(
        payload.reason ??
          (engaged
            ? "All remote cloud GPU routing halted immediately."
            : "Remote cloud routing unlocked.")
      ),
      providerId: null,
      timestamp: event.timestamp,
    };
  }

  if (event.event_type === "MCP_STATUS_CHANGED") {
    const installed = payload.installed_in_antigravity;
    const paused = payload.bridge_paused;
    let title = "Antigravity Bridge Updated";
    let message = "Connection status synced.";
    if (installed === false) {
      title = "Antigravity Disconnected";
      message = "Removed virtual-gpu-studio from Antigravity config.";
    } else if (installed === true && paused === false) {
      title = "Antigravity Connected";
      message = "Your 6 GPU tools are connected and ready.";
    } else if (paused === true) {
      title = "Antigravity Bridge Paused";
      message = "MCP tool calls are paused immediately without restarting Antigravity.";
    } else if (paused === false) {
      title = "Antigravity Bridge Resumed";
      message = "MCP tool calls are active again.";
    }
    return {
      id,
      eventType: event.event_type,
      severity: "INFO",
      title,
      message,
      providerId: null,
      timestamp: event.timestamp,
    };
  }

  return null;
}

export function useTelemetry(options: UseTelemetryOptions = {}) {
  const [wsStatus, setWsStatus] = useState<WsStatus>("DISCONNECTED");
  const [events, setEvents] = useState<TelemetryEvent[]>([]);
  const [toasts, setToasts] = useState<ToastItem[]>([]);

  const onRefreshRef = useRef(options.onRefresh);
  onRefreshRef.current = options.onRefresh;

  const refreshTimerRef = useRef<number | null>(null);
  const reconnectTimerRef = useRef<number | null>(null);
  const toastTimersRef = useRef<Set<number>>(new Set());
  const backoffMsRef = useRef<number>(1000);
  const unmountedRef = useRef<boolean>(false);

  const dismissToast = useCallback((id: string) => {
    setToasts((prev) => prev.filter((item) => item.id !== id));
  }, []);

  const scheduleRefresh = useCallback(() => {
    if (refreshTimerRef.current !== null) {
      window.clearTimeout(refreshTimerRef.current);
    }
    refreshTimerRef.current = window.setTimeout(() => {
      refreshTimerRef.current = null;
      onRefreshRef.current?.();
    }, 150);
  }, []);

  useEffect(() => {
    unmountedRef.current = false;
    let activeSocket: WebSocket | null = null;

    const connect = () => {
      if (unmountedRef.current || typeof window === "undefined" || typeof WebSocket === "undefined") {
        return;
      }

      const protocol = window.location.protocol === "https:" ? "wss:" : "ws:";
      const wsUrl = `${protocol}//${window.location.host}/ws/telemetry`;

      try {
        activeSocket = new WebSocket(wsUrl);
      } catch {
        setWsStatus("RECONNECTING");
        const delay = backoffMsRef.current;
        backoffMsRef.current = Math.min(delay * 2, 8000);
        reconnectTimerRef.current = window.setTimeout(connect, delay);
        return;
      }

      activeSocket.onopen = () => {
        if (unmountedRef.current) return;
        backoffMsRef.current = 1000;
        setWsStatus("CONNECTED");
      };

      activeSocket.onmessage = (msg: MessageEvent<string>) => {
        if (unmountedRef.current) return;
        try {
          const parsed = JSON.parse(msg.data) as TelemetryEvent;
          if (!parsed || typeof parsed.event_type !== "string") return;

          setEvents((prev) => [parsed, ...prev].slice(0, 100));

          const toast = buildToastFromEvent(parsed);
          if (toast) {
            setToasts((prev) => [toast, ...prev].slice(0, 6));
            const timerId = window.setTimeout(() => {
              toastTimersRef.current.delete(timerId);
              if (!unmountedRef.current) {
                setToasts((prev) => prev.filter((t) => t.id !== toast.id));
              }
            }, 9000);
            toastTimersRef.current.add(timerId);
          }

          if (REFRESH_EVENT_TYPES.has(parsed.event_type)) {
            scheduleRefresh();
          }
        } catch {
          // Ignore malformed WS payloads
        }
      };

      activeSocket.onerror = () => {
        if (unmountedRef.current) return;
        setWsStatus("RECONNECTING");
      };

      activeSocket.onclose = () => {
        if (unmountedRef.current) return;
        setWsStatus("RECONNECTING");
        const delay = backoffMsRef.current;
        backoffMsRef.current = Math.min(delay * 2, 8000);
        reconnectTimerRef.current = window.setTimeout(connect, delay);
      };
    };

    connect();

    return () => {
      unmountedRef.current = true;
      if (refreshTimerRef.current !== null) {
        window.clearTimeout(refreshTimerRef.current);
      }
      if (reconnectTimerRef.current !== null) {
        window.clearTimeout(reconnectTimerRef.current);
      }
      for (const timerId of toastTimersRef.current) {
        window.clearTimeout(timerId);
      }
      toastTimersRef.current.clear();
      if (activeSocket && activeSocket.readyState <= WebSocket.OPEN) {
        activeSocket.close();
      }
      setWsStatus("DISCONNECTED");
    };
  }, [scheduleRefresh]);

  return {
    wsStatus,
    events,
    toasts,
    dismissToast,
  };
}
