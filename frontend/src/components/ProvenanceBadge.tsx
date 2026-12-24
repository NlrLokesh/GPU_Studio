import { CheckCircle2, Radio, Scale } from "lucide-react";
import type { ProvenanceBadge as ProvenanceBadgeType, UiMode } from "../types/api";
import { formatTimestamp } from "../utils/format";

interface ProvenanceBadgeProps {
  badge: ProvenanceBadgeType;
  verifiedAt?: string | null;
  liveUpdatedAt?: string | null;
  compact?: boolean;
  uiMode?: UiMode;
}

export function ProvenanceBadge({
  badge,
  verifiedAt,
  liveUpdatedAt,
  compact = false,
  uiMode = "engineer",
}: ProvenanceBadgeProps) {
  const isSimple = uiMode === "simple";

  if (badge === "OPERATOR_VERIFIED") {
    const formatted = verifiedAt ? formatTimestamp(verifiedAt) : null;
    return (
      <span
        data-testid="provenance-badge"
        title={
          formatted
            ? `Operator verified against official provider billing portal at ${formatted}`
            : "Operator verified against official provider billing portal"
        }
        className="inline-flex items-center gap-1 rounded-full border border-emerald-500/40 bg-emerald-500/15 px-2 py-0.5 text-[10px] font-semibold tracking-wide text-emerald-200 tabular-mono"
      >
        <CheckCircle2 className="h-3 w-3 shrink-0 text-emerald-400" />
        <span>{isSimple ? "Verified by You" : "[OPERATOR VERIFIED]"}</span>
        {formatted && (
          <span
            className={`font-normal text-emerald-300/80 ${compact ? "text-[9px]" : ""}`}
          >
            · {formatted}
          </span>
        )}
      </span>
    );
  }

  if (badge === "LIVE_PROVIDER_API") {
    const formatted = liveUpdatedAt ? formatTimestamp(liveUpdatedAt) : null;
    return (
      <span
        data-testid="provenance-badge"
        title={
          formatted
            ? `Read directly from live provider rate-limit headers at ${formatted}`
            : "Read directly from live provider API rate-limit headers"
        }
        className="inline-flex items-center gap-1 rounded-full border border-teal-400/45 bg-teal-500/15 px-2 py-0.5 text-[10px] font-semibold tracking-wide text-teal-200 tabular-mono"
      >
        <Radio className="h-3 w-3 shrink-0 animate-pulse text-teal-300" />
        <span>{isSimple ? "Live From Provider" : "[LIVE PROVIDER API]"}</span>
      </span>
    );
  }

  return (
    <span
      data-testid="provenance-badge"
      title="Local client-side usage ledger estimate (not fetched from provider billing API)"
      className="inline-flex items-center gap-1 rounded-full border border-sky-400/30 bg-slate-800/80 px-2 py-0.5 text-[10px] font-semibold tracking-wide text-sky-200/90 tabular-mono"
    >
      <Scale className="h-3 w-3 shrink-0 text-sky-400" />
      <span>{isSimple ? "Local Estimate" : "[LOCAL ESTIMATE]"}</span>
    </span>
  );
}
