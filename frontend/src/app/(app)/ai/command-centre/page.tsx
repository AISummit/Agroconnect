"use client";

import Link from "next/link";
import { Activity, Bot, CircleDot, Clock, Coins, RefreshCw, Wifi, WifiOff } from "lucide-react";
import { PageHeader } from "@/components/domain/page-header";
import { StatCard } from "@/components/ui/stat-card";
import { Card, CardContent, CardHeader } from "@/components/ui/card";
import { Badge, StatusBadge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Skeleton, SkeletonCards } from "@/components/ui/skeleton";
import { EmptyState } from "@/components/ui/empty-state";
import { ErrorState } from "@/components/ui/error-state";
import { useToast } from "@/components/ui/toast";
import { useAgentStream, useAgents, useAiHealth, useCommandCentre, useDecideApproval } from "@/lib/hooks/ai";
import { itemsOf } from "@/lib/api/collection";
import { errorMessage } from "@/lib/api/client";
import { formatDateTime, formatNumber, relativeTime, titleCase } from "@/lib/utils";

export default function CommandCentrePage() {
  const { toast } = useToast();
  const command = useCommandCentre();
  const agents = useAgents();
  const health = useAiHealth();
  const stream = useAgentStream(["agents"]);
  const decide = useDecideApproval();

  const data = command.data;
  const agentRows = data?.agents?.length ? data.agents : itemsOf(agents.data);
  const running = data?.running_tasks ?? [];
  const recent = data?.recent_tasks ?? [];
  const approvals = data?.pending_approvals ?? [];
  const failures = data?.failures ?? [];
  const toolCalls = data?.recent_tool_calls ?? [];
  const totals = data?.totals;

  async function decideApproval(id: string, decision: "approve" | "reject") {
    try {
      await decide.mutateAsync({ id, decision });
      toast({ title: `Approval ${decision}d`, tone: "success" });
    } catch (err) {
      toast({ title: "Could not record the decision", description: errorMessage(err), tone: "error" });
    }
  }

  return (
    <>
      <PageHeader
        title="AI command centre"
        description="Live agent activity, durations, token spend and pending approvals. The snapshot refreshes every 10 seconds; the stream pushes execution events."
        actions={
          <>
            <Badge tone={stream.connected ? "success" : "warning"} icon={stream.connected ? <Wifi className="size-3" aria-hidden="true" /> : <WifiOff className="size-3" aria-hidden="true" />}>
              {stream.connected ? "Live stream connected" : "Live stream reconnecting"}
            </Badge>
            <Button variant="outline" onClick={() => void command.refetch()} loading={command.isFetching}>
              <RefreshCw className="size-4" aria-hidden="true" /> Refresh
            </Button>
          </>
        }
      />

      {stream.error ? <p className="mb-3 rounded-lg border border-amber-200 bg-warning-soft px-3 py-2 text-sm text-warning" role="status">{stream.error}</p> : null}
      {command.isError ? <ErrorState error={command.error} onRetry={() => void command.refetch()} className="mb-3" title="Command centre unavailable" compact /> : null}

      <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
        <StatCard label="Running tasks" value={command.isLoading ? "—" : formatNumber(totals?.running ?? running.length)} hint="Active orchestration graphs" icon={<Activity className="size-5" />} loading={command.isLoading} tone="primary" />
        <StatCard label="Tokens" value={command.isLoading ? "—" : formatNumber(totals?.tokens ?? 0)} hint="Across recorded agent executions" icon={<CircleDot className="size-5" />} loading={command.isLoading} />
        <StatCard label="Spend" value={command.isLoading ? "—" : `$${(totals?.cost_usd ?? 0).toFixed(2)}`} hint="Provider cost as reported by the API" icon={<Coins className="size-5" />} loading={command.isLoading} />
        <StatCard label="Pending approvals" value={command.isLoading ? "—" : formatNumber(totals?.pending_approvals ?? approvals.length)} hint="Waiting for a human decision" icon={<Clock className="size-5" />} loading={command.isLoading} tone={approvals.length > 0 ? "warning" : "default"} />
      </div>

      <div className="mt-4 grid gap-4 lg:grid-cols-3">
        <Card className="lg:col-span-2">
          <CardHeader title="Agent status grid" description="Registry status and last-run results." actions={<Link href="/ai/assistant" className="text-sm font-semibold text-primary underline">Open assistant</Link>} />
          <CardContent>
            {agents.isLoading && command.isLoading ? (
              <SkeletonCards count={3} />
            ) : agentRows.length === 0 ? (
              <EmptyState title="No agents registered" description="The agent registry returned no rows." icon={<Bot className="size-6" aria-hidden="true" />} />
            ) : (
              <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-3">
                {agentRows.map((agent, index) => {
                  const status = agent.last_run_status ?? agent.status;
                  return (
                    <div key={agent.name ?? agent.agent_name ?? index} className="rounded-xl border border-line p-3">
                      <div className="flex items-start justify-between gap-2">
                        <p className="text-sm font-semibold text-ink">{(agent.name ?? agent.agent_name ?? "Agent").replace(/_/g, " ")}</p>
                        <StatusBadge status={status} />
                      </div>
                      <p className="mt-1 text-xs text-muted">
                        {agent.runs !== undefined ? `${formatNumber(agent.runs)} runs` : "Run count not reported"}
                        {agent.avg_duration_ms ? ` · avg ${formatNumber(agent.avg_duration_ms)} ms` : ""}
                      </p>
                      <p className="text-xs text-muted">
                        {agent.last_run_at ? `Last run ${relativeTime(agent.last_run_at)}` : "No completed run recorded"}
                      </p>
                      <div className="mt-1 flex flex-wrap gap-1">
                        {agent.failures ? <Badge tone="danger">{agent.failures} failure{agent.failures === 1 ? "" : "s"}</Badge> : null}
                        {agent.tokens ? <Badge tone="outline">{formatNumber(agent.tokens)} tokens</Badge> : null}
                      </div>
                      {agent.responsibilities?.length ? (
                        <p className="mt-1 line-clamp-2 text-xs text-muted">{agent.responsibilities.join(" · ")}</p>
                      ) : null}
                    </div>
                  );
                })}
              </div>
            )}
          </CardContent>
        </Card>

        <div className="space-y-4">
          <Card>
            <CardHeader title="Health" description="Provider and orchestrator modes." />
            <CardContent>
              {health.isLoading ? (
                <Skeleton className="h-24 w-full" />
              ) : health.isError ? (
                <ErrorState error={health.error} onRetry={() => void health.refetch()} compact />
              ) : health.data ? (
                <dl className="space-y-1 text-sm">
                  {Object.entries(health.data)
                    .filter(([, value]) => ["string", "number", "boolean"].includes(typeof value))
                    .slice(0, 8)
                    .map(([key, value]) => (
                      <div key={key} className="flex justify-between gap-2 border-b border-line py-1 last:border-0">
                        <dt className="text-muted">{titleCase(key)}</dt>
                        <dd className="font-medium text-ink">{String(value)}</dd>
                      </div>
                    ))}
                </dl>
              ) : (
                <EmptyState title="No health payload" description="The AI health endpoint returned an empty body." />
              )}
            </CardContent>
          </Card>

          <Card>
            <CardHeader title="Live events" description="WebSocket topic agents." />
            <CardContent>
              {!stream.connected && stream.events.length === 0 ? (
                <p className="text-sm text-muted">Waiting for the first event. The snapshot below is still authoritative.</p>
              ) : stream.events.length === 0 ? (
                <p className="text-sm text-muted">Connected. No agent events have been pushed yet.</p>
              ) : (
                <ul className="max-h-56 space-y-2 overflow-y-auto" aria-live="polite">
                  {stream.events.slice(0, 12).map((event, index) => (
                    <li key={index} className="rounded-lg border border-line px-3 py-2 text-xs">
                      <p className="font-semibold text-ink">{event.event ?? event.type ?? "event"} {event.agent_name ? `· ${event.agent_name.replace(/_/g, " ")}` : ""}</p>
                      <p className="text-muted">{[event.status, event.task_id].filter(Boolean).join(" · ") || "No status in payload"}</p>
                    </li>
                  ))}
                </ul>
              )}
              {stream.events.length > 0 ? (
                <Button size="sm" variant="ghost" className="mt-2" onClick={stream.clear}>Clear events</Button>
              ) : null}
            </CardContent>
          </Card>
        </div>
      </div>

      <div className="mt-4 grid gap-4 lg:grid-cols-2">
        <Card>
          <CardHeader title="Running tasks" description="Durations update on each snapshot." />
          <CardContent>
            {command.isLoading ? (
              <Skeleton className="h-24 w-full" />
            ) : running.length === 0 ? (
              <EmptyState title="No running tasks" description="Nothing is executing right now." />
            ) : (
              <ul className="space-y-2">
                {running.map((task) => (
                  <li key={task.task_id} className="rounded-lg border border-line px-3 py-2">
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <p className="text-sm font-semibold text-ink">{task.intent.replace(/_/g, " ")}</p>
                      <StatusBadge status={task.status} />
                    </div>
                    <p className="text-xs text-muted">{task.task_id} · started {relativeTime(task.started_at ?? task.created_at)}</p>
                  </li>
                ))}
              </ul>
            )}
          </CardContent>
        </Card>

        <Card>
          <CardHeader title="Pending approvals" description="Approve or reject without leaving this page." />
          <CardContent>
            {approvals.length === 0 ? (
              <EmptyState title="No pending approvals" description="The agents are not waiting on a human decision." />
            ) : (
              <ul className="space-y-2">
                {approvals.map((approval) => (
                  <li key={approval.id} className="rounded-lg border border-line px-3 py-2">
                    <p className="text-sm font-semibold text-ink">{approval.title}</p>
                    <p className="text-xs text-muted">{titleCase(approval.kind)} · {relativeTime(approval.created_at)}</p>
                    {approval.summary ? <p className="mt-1 text-xs text-muted">{approval.summary}</p> : null}
                    <div className="mt-2 flex gap-2">
                      <Button size="sm" onClick={() => decideApproval(approval.id, "approve")} loading={decide.isPending}>Approve</Button>
                      <Button size="sm" variant="outline" onClick={() => decideApproval(approval.id, "reject")} loading={decide.isPending}>Reject</Button>
                    </div>
                  </li>
                ))}
              </ul>
            )}
          </CardContent>
        </Card>
      </div>

      <div className="mt-4 grid gap-4 lg:grid-cols-2">
        <Card>
          <CardHeader title="Recent tool calls" description="What the agents actually invoked." />
          <CardContent>
            {command.isLoading ? (
              <Skeleton className="h-24 w-full" />
            ) : toolCalls.length === 0 ? (
              <EmptyState title="No tool calls" description="No tool invocations are in the recent window." />
            ) : (
              <ul className="space-y-1.5">
                {toolCalls.slice(0, 12).map((call, index) => (
                  <li key={index} className="flex flex-wrap items-center justify-between gap-2 border-b border-line py-1 text-sm last:border-0">
                    <span className="font-medium text-ink">{(call.tool ?? call.tool_name ?? call.name ?? "tool").replace(/_/g, " ")}</span>
                    <span className="text-xs text-muted">
                      {call.status ?? "unknown"}
                      {call.duration_ms ? ` · ${formatNumber(call.duration_ms)} ms` : ""}
                      {call.at ? ` · ${relativeTime(call.at)}` : ""}
                    </span>
                  </li>
                ))}
              </ul>
            )}
          </CardContent>
        </Card>

        <Card>
          <CardHeader title="Failures" description="Reported agent and task failures." />
          <CardContent>
            {failures.length === 0 ? (
              <EmptyState title="No failures" description="No failures in the recent window." />
            ) : (
              <ul className="space-y-2">
                {failures.map((failure, index) => (
                  <li key={index} className="rounded-lg border border-red-200 bg-danger-soft/60 px-3 py-2">
                    <p className="text-sm font-semibold text-ink">{failure.agent_name?.replace(/_/g, " ") ?? failure.task_id ?? "Failure"}</p>
                    <p className="text-xs text-danger">{failure.error ?? "No error text returned"}</p>
                    <p className="text-xs text-muted">{failure.at ? relativeTime(failure.at) : ""}</p>
                  </li>
                ))}
              </ul>
            )}
          </CardContent>
        </Card>
      </div>

      {recent.length > 0 ? (
        <Card className="mt-4">
          <CardHeader title="Recent tasks" description="Latest completed and failed tasks." />
          <CardContent>
            <ul className="space-y-1.5">
              {recent.slice(0, 10).map((task) => (
                <li key={task.task_id} className="flex flex-wrap items-center justify-between gap-2 border-b border-line py-1.5 last:border-0">
                  <div>
                    <p className="text-sm font-semibold text-ink">{task.intent.replace(/_/g, " ")}</p>
                    <p className="text-xs text-muted">{task.task_id} · {formatDateTime(task.created_at)}</p>
                  </div>
                  <div className="flex items-center gap-2">
                    <span className="text-xs text-muted">{formatNumber(task.tokens_in ?? 0)} in / {formatNumber(task.tokens_out ?? 0)} out</span>
                    <StatusBadge status={task.status} />
                  </div>
                </li>
              ))}
            </ul>
          </CardContent>
        </Card>
      ) : null}
    </>
  );
}
