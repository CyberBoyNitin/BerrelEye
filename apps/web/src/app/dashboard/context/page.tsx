"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useCallback, useEffect, useState } from "react";
import { ArrowClockwise, TextT } from "@phosphor-icons/react";
import { Spot } from "@/components/spot";
import { Button } from "@/components/ui/button";
import { PageHead } from "@/components/ui/page-head";
import { Pill } from "@/components/ui/pill";
import { EmptyState, ErrorState } from "@/components/ui/empty-state";
import { CardsSkeleton } from "@/components/ui/feedback";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { ENDPOINTS, ContextResponse, apiFetchFirst, isUnauthorized } from "@/lib/api";
import { errorMessage, formatDateTime, formatInt, formatPct, shortId } from "@/lib/format";

export default function ContextPage() {
  const router = useRouter();
  const [data, setData] = useState<ContextResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const { data } = await apiFetchFirst<ContextResponse>([...ENDPOINTS.context]);
      setData(data);
    } catch (err) {
      if (isUnauthorized(err)) {
        router.push("/login");
        return;
      }
      setError(errorMessage(err));
    } finally {
      setLoading(false);
    }
  }, [router]);

  useEffect(() => {
    load();
  }, [load]);

  const summary = data?.summary;
  const engine = data?.engine;

  return (
    <div className="space-y-5">
      <PageHead
        eyebrow="Optimize"
        icon={TextT}
        title="Context"
        description="ContextDrop compresses large tool output inside the gateway before it reaches the model. Protected errors, stack frames, and assertions are checked before any compressed text is used."
        meta={
          data
            ? `${formatInt(data.all_time.requests)} requests compressed · ${formatInt(data.all_time.bytes_saved)} bytes saved all time`
            : undefined
        }
        actions={
          <Button
            variant="outline"
            size="sm"
            onClick={load}
            disabled={loading}
            className="active:scale-[0.98] transition-[transform,background-color] duration-150 ease-out"
          >
            <ArrowClockwise size={14} aria-hidden />
            {loading ? "Loading…" : "Refresh"}
          </Button>
        }
      />

      {loading ? <CardsSkeleton count={4} /> : null}
      {!loading && error ? <ErrorState message={error} onRetry={load} /> : null}

      {!loading && !error && data && summary ? (
        <div className="space-y-5">
          <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
            <Spot className="rounded-lg border border-line-1 bg-card p-5 shadow-card be-rise be-rise-1" aria-label="Bytes saved">
              <h2 className="text-xs font-medium text-ink-2">Bytes saved · 30d</h2>
              <p className="mt-2 font-mono text-2xl font-semibold tracking-tight tnum text-accent">
                {formatInt(summary.bytes_saved)}
              </p>
              <p className="mt-1 font-mono text-[11px] tnum text-ink-3">
                {formatInt(summary.original_bytes)} → {formatInt(summary.compressed_bytes)} bytes
              </p>
            </Spot>
            <Spot className="rounded-lg border border-line-1 bg-card p-5 shadow-card be-rise be-rise-2" aria-label="Reduction">
              <h2 className="text-xs font-medium text-ink-2">Reduction</h2>
              <p className="mt-2 font-mono text-2xl font-semibold tracking-tight tnum text-ink-1">
                {formatPct(summary.reduction_percent / 100)}
              </p>
              <p className="mt-1 font-mono text-[11px] tnum text-ink-3">
                {formatInt(summary.messages_compressed)} messages across {formatInt(summary.requests)} requests
              </p>
            </Spot>
            <Spot className="rounded-lg border border-line-1 bg-card p-5 shadow-card be-rise be-rise-3" aria-label="Tokens saved">
              <h2 className="text-xs font-medium text-ink-2">Tokens saved · 30d</h2>
              <p className="mt-2 font-mono text-2xl font-semibold tracking-tight tnum text-ink-1">
                {formatInt(summary.tokens_saved)}
              </p>
              <p className="mt-1 font-mono text-[11px] tnum text-ink-3">
                {formatInt(summary.fallbacks)} fail-open pass{summary.fallbacks === 1 ? "" : "es"}
              </p>
            </Spot>
            <Spot className="rounded-lg border border-line-1 bg-card p-5 shadow-card be-rise be-rise-4" aria-label="Engine status">
              <h2 className="text-xs font-medium text-ink-2">Engine</h2>
              <div className="mt-2">
                <Pill tone={engine?.reachable ? "live" : "warn"}>
                  {engine?.reachable ? "connected" : "unreachable"}
                </Pill>
              </div>
              <p className="mt-2 break-all font-mono text-[11px] leading-4 text-ink-3">
                {engine?.engine_version ? `v${engine.engine_version} · ` : ""}
                {engine?.url || "not configured"}
              </p>
              {engine?.error ? (
                <p className="mt-1 break-words font-mono text-[11px] leading-4 text-ink-3">{engine.error}</p>
              ) : null}
            </Spot>
          </div>

          <div className="rounded-lg border border-line-1 bg-card p-4">
            <div className="flex flex-wrap items-center gap-x-5 gap-y-2 font-mono text-[11px] text-ink-3">
              <span>policy: {data.config.enabled ? "automatic" : "disabled"}</span>
              <span>roles: {data.config.roles.join(", ") || "none"}</span>
              <span>strategy: {data.config.strategy}</span>
              <span>threshold: {formatInt(data.config.min_bytes)} bytes</span>
              <span>min saving: {data.config.min_savings_percent}%</span>
              <span>timeout: {formatInt(data.config.timeout_ms)}ms</span>
            </div>
            <p className="measure mt-2 max-w-3xl text-[13px] leading-6 text-ink-2">
              Compression runs before PII detection, caching, and routing. If ContextDrop is slow, unavailable, or fails a
              preservation check, the original message is forwarded unchanged and the pass is counted as fail-open.
            </p>
          </div>

          <div>
            <div className="mb-3 flex flex-wrap items-end justify-between gap-2">
              <h2 className="font-display text-sm font-semibold tracking-tight text-ink-1">Recent passes</h2>
              <Link href="/docs" className="font-mono text-[11px] text-ink-2 underline-offset-4 hover:text-ink-1 hover:underline">
                Integration docs
              </Link>
            </div>
            {data.recent.length === 0 ? (
              <EmptyState
                title="No compressed requests yet"
                description="Send a request whose tool message is larger than the threshold. ContextDrop records sizes and counts here; message content is never stored."
                actionLabel="Read the quickstart"
                actionHref="/docs"
              />
            ) : (
              <Table>
                <TableHeader>
                  <TableRow>
                    <TableHead>Time</TableHead>
                    <TableHead>Request</TableHead>
                    <TableHead className="text-right">Messages</TableHead>
                    <TableHead className="text-right">Bytes</TableHead>
                    <TableHead className="text-right">Saved</TableHead>
                    <TableHead className="text-right">Tokens</TableHead>
                    <TableHead>Strategy</TableHead>
                    <TableHead>Result</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {data.recent.map((row) => (
                    <TableRow key={row.id}>
                      <TableCell className="whitespace-nowrap text-ink-2">{formatDateTime(row.created_at)}</TableCell>
                      <TableCell className="font-mono text-[11px] text-ink-3">{shortId(row.request_id, 14)}</TableCell>
                      <TableCell className="text-right tnum">{formatInt(row.messages_compressed)}</TableCell>
                      <TableCell className="text-right tnum text-ink-2">
                        {formatInt(row.original_bytes)} → {formatInt(row.compressed_bytes)}
                      </TableCell>
                      <TableCell className="text-right tnum">{formatInt(row.bytes_saved)}</TableCell>
                      <TableCell className="text-right tnum">{formatInt(row.tokens_saved)}</TableCell>
                      <TableCell className="font-mono text-[11px] text-ink-2">{row.strategy}</TableCell>
                      <TableCell>
                        <Pill tone={row.fallback ? "warn" : "live"}>{row.fallback ? "fail-open" : "applied"}</Pill>
                      </TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
            )}
          </div>

          <p className="font-mono text-[11px] leading-5 text-ink-3">{data.note}</p>
        </div>
      ) : null}
    </div>
  );
}
