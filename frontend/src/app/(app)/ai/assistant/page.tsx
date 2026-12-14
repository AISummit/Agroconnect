"use client";

import { useState } from "react";
import { Bot, Check, Code2, MessageSquarePlus, Pause, Play, RotateCw, Send, ThumbsDown, ThumbsUp, X } from "lucide-react";
import { PageHeader } from "@/components/domain/page-header";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader } from "@/components/ui/card";
import { Badge, StatusBadge } from "@/components/ui/badge";
import { Input } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";
import { Select } from "@/components/ui/select";
import { Modal } from "@/components/ui/modal";
import { Skeleton } from "@/components/ui/skeleton";
import { EmptyState } from "@/components/ui/empty-state";
import { ErrorState } from "@/components/ui/error-state";
import { useToast } from "@/components/ui/toast";
import {
  useAddInstruction,
  useAiExecutions,
  useAiFeedback,
  useAiTask,
  useAiTasks,
  useAiTrace,
  useCreateAiTask,
  useDecideApproval,
  useTaskAction,
  useTaskApprovals,
} from "@/lib/hooks/ai";
import { itemsOf } from "@/lib/api/collection";
import { errorMessage } from "@/lib/api/client";
import { formatDateTime, formatNumber, relativeTime, titleCase } from "@/lib/utils";
import type { Approval } from "@/lib/api/types";

const INTENTS = [
  { value: "general", label: "General question" },
  { value: "match_supply", label: "Find supply (match)" },
  { value: "market_price", label: "Market price check" },
  { value: "logistics", label: "Plan logistics" },
  { value: "food_loss", label: "Rescue at-risk produce" },
  { value: "order_status", label: "Order status" },
];

export default function AiAssistantPage() {
  const [taskId, setTaskId] = useState<string | null>(null);
  const [message, setMessage] = useState("");
  const [intent, setIntent] = useState("general");
  const [instruction, setInstruction] = useState("");
  const [modifyFor, setModifyFor] = useState<Approval | null>(null);
  const [modificationNote, setModificationNote] = useState("");
  const { toast } = useToast();

  const tasks = useAiTasks({ per_page: 12 });
  const createTask = useCreateAiTask();
  const selected = useAiTask(taskId, true);
  const executions = useAiExecutions(taskId, true);
  const approvals = useTaskApprovals(taskId);
  const trace = useAiTrace(taskId, Boolean(taskId));
  const action = useTaskAction();
  const decide = useDecideApproval();
  const addInstruction = useAddInstruction();
  const feedback = useAiFeedback();

  const taskRows = itemsOf(tasks.data);
  const executionRows = itemsOf(executions.data);
  const approvalRows = itemsOf(approvals.data);
  const task = selected.data;
  const planSteps = task?.plan?.steps ?? [];
  const running = task ? ["pending", "running", "awaiting_approval"].includes(task.status) : false;

  async function ask() {
    if (!message.trim()) {
      toast({ title: "Write a message first", tone: "error" });
      return;
    }
    try {
      const created = await createTask.mutateAsync({ intent, message: message.trim(), channel: "web" });
      setTaskId(created.task_id);
      setMessage("");
      toast({ title: "Task started", description: `Task ${created.task_id}`, tone: "success" });
      void tasks.refetch();
    } catch (err) {
      toast({ title: "Could not start the task", description: errorMessage(err), tone: "error" });
    }
  }

  async function runAction(kind: "pause" | "resume" | "cancel" | "retry") {
    if (!taskId) return;
    try {
      await action.mutateAsync({ taskId, action: kind });
      toast({ title: `Task ${kind}d`, tone: "success" });
    } catch (err) {
      toast({ title: `Could not ${kind} the task`, description: errorMessage(err), tone: "error" });
    }
  }

  async function sendInstruction() {
    if (!taskId || !instruction.trim()) return;
    try {
      await addInstruction.mutateAsync({ taskId, instruction: instruction.trim() });
      setInstruction("");
      toast({ title: "Instruction added", description: "It is applied to the next execution step.", tone: "success" });
    } catch (err) {
      toast({ title: "Could not add the instruction", description: errorMessage(err), tone: "error" });
    }
  }

  async function decideApproval(id: string, decision: "approve" | "reject" | "modify" | "escalate" | "pause", note?: string, modifications?: Record<string, unknown>) {
    try {
      await decide.mutateAsync({ id, decision, note, modifications });
      setModifyFor(null);
      setModificationNote("");
      toast({ title: `Approval ${decision}d`, tone: "success" });
    } catch (err) {
      toast({ title: "Could not record the decision", description: errorMessage(err), tone: "error" });
    }
  }

  async function sendFeedback(rating: "correct" | "incorrect") {
    if (!taskId) return;
    try {
      await feedback.mutateAsync({ taskId, rating });
      toast({ title: "Feedback recorded", tone: "success" });
    } catch (err) {
      toast({ title: "Could not record feedback", description: errorMessage(err), tone: "error" });
    }
  }

  return (
    <>
      <PageHeader
        title="AI assistant"
        description="Ask the orchestration graph to match supply, check prices or plan logistics. Approvals are explicit, and every tool call is traceable."
        actions={
          <Badge tone={running ? "info" : "neutral"}>
            {task ? `Task ${task.status.replace(/_/g, " ")}` : "No task selected"}
          </Badge>
        }
      />

      <div className="grid gap-4 lg:grid-cols-[18rem_1fr]">
        <div className="space-y-4">
          <Card>
            <CardHeader title="New request" />
            <CardContent className="space-y-3">
              <Select label="Intent" value={intent} onChange={(e) => setIntent(e.target.value)} options={INTENTS} />
              <Textarea
                label="Message"
                value={message}
                onChange={(e) => setMessage(e.target.value)}
                placeholder="Example: I need 100 crates of grade B tomato near Ilorin before Friday."
                maxLength={800}
              />
              <Button onClick={ask} loading={createTask.isPending} fullWidth>
                <Send className="size-4" aria-hidden="true" /> Send to agents
              </Button>
            </CardContent>
          </Card>

          <Card>
            <CardHeader title="Recent tasks" description="Select a task to inspect it." />
            <CardContent>
              {tasks.isLoading ? (
                <Skeleton className="h-32 w-full" />
              ) : tasks.isError ? (
                <ErrorState error={tasks.error} onRetry={() => void tasks.refetch()} compact />
              ) : taskRows.length === 0 ? (
                <EmptyState title="No tasks yet" description="Send a request to create the first AI task." />
              ) : (
                <ul className="space-y-1.5">
                  {taskRows.map((row) => (
                    <li key={row.task_id}>
                      <button
                        type="button"
                        onClick={() => setTaskId(row.task_id)}
                        className={`w-full rounded-lg border px-3 py-2 text-left text-sm ${taskId === row.task_id ? "border-primary bg-forest-50" : "border-line hover:border-forest-300"}`}
                      >
                        <span className="flex items-center justify-between gap-2">
                          <span className="truncate font-semibold text-ink">{row.intent.replace(/_/g, " ")}</span>
                          <StatusBadge status={row.status} />
                        </span>
                        <span className="mt-0.5 block truncate text-xs text-muted">{row.request?.message ?? row.task_id}</span>
                        <span className="block text-xs text-muted">{relativeTime(row.created_at)}</span>
                      </button>
                    </li>
                  ))}
                </ul>
              )}
            </CardContent>
          </Card>
        </div>

        <div className="space-y-4">
          {!taskId ? (
            <Card>
              <CardContent>
                <EmptyState
                  title="No task selected"
                  description="Send a request or pick a recent task. The plan, agent steps, approvals and trace appear here."
                  icon={<Bot className="size-6" aria-hidden="true" />}
                />
              </CardContent>
            </Card>
          ) : selected.isLoading ? (
            <Skeleton className="h-48 w-full" />
          ) : selected.isError || !task ? (
            <ErrorState error={selected.error} onRetry={() => void selected.refetch()} title="Could not load the task" />
          ) : (
            <>
              <Card>
                <CardHeader
                  title={`Task ${task.task_id}`}
                  description={`${titleCase(task.intent)} · created ${formatDateTime(task.created_at)}`}
                  actions={<StatusBadge status={task.status} />}
                />
                <CardContent className="space-y-3">
                  <p className="rounded-lg bg-surface px-3 py-2 text-sm text-ink">{task.request?.message ?? "No message recorded."}</p>
                  <div className="flex flex-wrap items-center gap-2">
                    <Button size="sm" variant="outline" onClick={() => runAction("pause")} disabled={!running} loading={action.isPending}>
                      <Pause className="size-4" aria-hidden="true" /> Pause
                    </Button>
                    <Button size="sm" variant="outline" onClick={() => runAction("resume")} disabled={task.status !== "paused"} loading={action.isPending}>
                      <Play className="size-4" aria-hidden="true" /> Resume
                    </Button>
                    <Button size="sm" variant="outline" onClick={() => runAction("retry")} disabled={task.status !== "failed"} loading={action.isPending}>
                      <RotateCw className="size-4" aria-hidden="true" /> Retry
                    </Button>
                    <Button size="sm" variant="danger" onClick={() => runAction("cancel")} disabled={!running} loading={action.isPending}>
                      <X className="size-4" aria-hidden="true" /> Cancel
                    </Button>
                  </div>
                  <dl className="grid grid-cols-2 gap-2 text-sm sm:grid-cols-4">
                    <div><dt className="text-xs text-muted">Tokens in</dt><dd className="font-semibold">{formatNumber(task.tokens_in ?? 0)}</dd></div>
                    <div><dt className="text-xs text-muted">Tokens out</dt><dd className="font-semibold">{formatNumber(task.tokens_out ?? 0)}</dd></div>
                    <div><dt className="text-xs text-muted">Cost</dt><dd className="font-semibold">${(task.cost_usd ?? 0).toFixed(4)}</dd></div>
                    <div><dt className="text-xs text-muted">Duration</dt><dd className="font-semibold">{task.duration_ms ? `${formatNumber(task.duration_ms)} ms` : "—"}</dd></div>
                  </dl>
                  {task.error ? <p role="alert" className="rounded-lg border border-red-200 bg-danger-soft px-3 py-2 text-sm text-danger">{task.error}</p> : null}
                  <div className="flex flex-wrap items-end gap-2 border-t border-line pt-3">
                    <div className="min-w-56 flex-1">
                      <Input label="Add an instruction" value={instruction} onChange={(e) => setInstruction(e.target.value)} hint="Applied before the next step; the task keeps its plan." />
                    </div>
                    <Button onClick={sendInstruction} loading={addInstruction.isPending} disabled={!running}>
                      <MessageSquarePlus className="size-4" aria-hidden="true" /> Add
                    </Button>
                  </div>
                  <div className="flex flex-wrap gap-2">
                    <Button size="sm" variant="ghost" onClick={() => sendFeedback("correct")} loading={feedback.isPending}>
                      <ThumbsUp className="size-4" aria-hidden="true" /> Result correct
                    </Button>
                    <Button size="sm" variant="ghost" onClick={() => sendFeedback("incorrect")} loading={feedback.isPending}>
                      <ThumbsDown className="size-4" aria-hidden="true" /> Report incorrect
                    </Button>
                  </div>
                </CardContent>
              </Card>

              <div className="grid gap-4 xl:grid-cols-2">
                <Card>
                  <CardHeader title="Plan" description={task.plan?.summary ?? "Steps from the orchestration graph."} />
                  <CardContent>
                    {planSteps.length === 0 ? (
                      <EmptyState title="No plan steps" description="The task returned no plan yet. Plans appear when the orchestrator starts." />
                    ) : (
                      <ol className="space-y-2">
                        {planSteps.map((step, index) => (
                          <li key={`${step.agent ?? step.agent_name ?? index}`} className="rounded-lg border border-line px-3 py-2">
                            <div className="flex flex-wrap items-center justify-between gap-2">
                              <p className="text-sm font-semibold text-ink">
                                {(step.step ?? step.index ?? index + 1)}. {step.title ?? (step.agent ?? step.agent_name ?? "Agent").replace(/_/g, " ")}
                              </p>
                              <StatusBadge status={step.status ?? "pending"} />
                            </div>
                            {step.description ? <p className="mt-0.5 text-xs text-muted">{step.description}</p> : null}
                          </li>
                        ))}
                      </ol>
                    )}
                  </CardContent>
                </Card>

                <Card>
                  <CardHeader title="Agent executions" description="Each step with duration and tool calls." />
                  <CardContent>
                    {executions.isLoading ? (
                      <Skeleton className="h-32 w-full" />
                    ) : executions.isError ? (
                      <ErrorState error={executions.error} onRetry={() => void executions.refetch()} compact />
                    ) : executionRows.length === 0 ? (
                      <EmptyState title="No executions" description="Executions appear as the agents run." />
                    ) : (
                      <ol className="space-y-2">
                        {executionRows.map((execution) => (
                          <li key={execution.id} className="rounded-lg border border-line px-3 py-2">
                            <div className="flex flex-wrap items-center justify-between gap-2">
                              <p className="text-sm font-semibold text-ink">{execution.agent_name.replace(/_/g, " ")}</p>
                              <StatusBadge status={execution.status} />
                            </div>
                            <p className="text-xs text-muted">
                              Step {execution.step_index} · {execution.duration_ms ? `${formatNumber(execution.duration_ms)} ms` : "duration pending"} · {execution.tokens_in ?? 0} in / {execution.tokens_out ?? 0} out
                            </p>
                            {(execution.tool_calls ?? []).length > 0 ? (
                              <ul className="mt-1 space-y-0.5">
                                {(execution.tool_calls ?? []).map((call, i) => (
                                  <li key={`${call.tool ?? call.tool_name ?? i}`} className="text-xs text-muted">
                                    <Code2 className="mr-1 inline size-3" aria-hidden="true" />
                                    {(call.tool ?? call.tool_name ?? call.name ?? "tool").replace(/_/g, " ")}
                                    {call.status ? ` · ${call.status}` : ""}
                                    {call.duration_ms ? ` · ${call.duration_ms} ms` : ""}
                                  </li>
                                ))}
                              </ul>
                            ) : null}
                            {execution.error ? <p className="mt-1 text-xs text-danger">{execution.error}</p> : null}
                          </li>
                        ))}
                      </ol>
                    )}
                  </CardContent>
                </Card>
              </div>

              <Card>
                <CardHeader title="Approvals" description="Nothing irreversible happens without a decision." />
                <CardContent>
                  {approvals.isLoading ? (
                    <Skeleton className="h-24 w-full" />
                  ) : approvals.isError ? (
                    <ErrorState error={approvals.error} onRetry={() => void approvals.refetch()} compact />
                  ) : approvalRows.length === 0 ? (
                    <EmptyState title="No approvals" description="This task has not requested a human decision." icon={<Check className="size-6" aria-hidden="true" />} />
                  ) : (
                    <ul className="space-y-3">
                      {approvalRows.map((approval) => (
                        <li key={approval.id} className="rounded-xl border border-line p-3">
                          <div className="flex flex-wrap items-start justify-between gap-2">
                            <div>
                              <p className="text-sm font-semibold text-ink">{approval.title}</p>
                              <p className="text-xs text-muted">{titleCase(approval.kind)} · {approval.summary ?? "No summary"}</p>
                            </div>
                            <StatusBadge status={approval.status} />
                          </div>
                          {approval.proposed_action ? (
                            <pre className="mt-2 max-h-40 overflow-auto rounded-lg bg-surface p-2 text-xs text-muted">
                              {JSON.stringify(approval.proposed_action, null, 2)}
                            </pre>
                          ) : null}
                          {approval.status === "pending" ? (
                            <div className="mt-2 flex flex-wrap gap-2">
                              <Button size="sm" onClick={() => decideApproval(approval.id, "approve")} loading={decide.isPending}>Approve</Button>
                              <Button size="sm" variant="outline" onClick={() => decideApproval(approval.id, "reject")} loading={decide.isPending}>Reject</Button>
                              <Button size="sm" variant="outline" onClick={() => { setModifyFor(approval); setModificationNote(""); }}>Modify</Button>
                              <Button size="sm" variant="ghost" onClick={() => decideApproval(approval.id, "escalate")} loading={decide.isPending}>Escalate</Button>
                            </div>
                          ) : approval.decision_note ? (
                            <p className="mt-2 text-xs text-muted">Decision: {approval.decision_note}</p>
                          ) : null}
                        </li>
                      ))}
                    </ul>
                  )}
                </CardContent>
              </Card>

              <Card>
                <CardHeader title="Trace viewer" description="Raw orchestration trace for debugging." />
                <CardContent>
                  {trace.isLoading ? (
                    <Skeleton className="h-24 w-full" />
                  ) : trace.isError ? (
                    <ErrorState error={trace.error} onRetry={() => void trace.refetch()} compact title="Trace unavailable" />
                  ) : trace.data ? (
                    <pre className="max-h-80 overflow-auto rounded-lg bg-surface p-3 text-xs text-muted">
                      {JSON.stringify(trace.data, null, 2)}
                    </pre>
                  ) : (
                    <EmptyState title="No trace" description="The trace endpoint returned an empty payload." />
                  )}
                </CardContent>
              </Card>
            </>
          )}
        </div>
      </div>

      <Modal
        open={!!modifyFor}
        onClose={() => setModifyFor(null)}
        title="Modify the proposal"
        description={modifyFor?.title}
        footer={
          <>
            <Button variant="outline" onClick={() => setModifyFor(null)}>Cancel</Button>
            <Button
              onClick={() => modifyFor && decideApproval(modifyFor.id, "modify", modificationNote || undefined, { note: modificationNote })}
              loading={decide.isPending}
            >
              Submit modification
            </Button>
          </>
        }
      >
        <Textarea
          label="What should change?"
          value={modificationNote}
          onChange={(e) => setModificationNote(e.target.value)}
          maxLength={500}
          hint="The agent receives this as the modification payload and re-plans the affected step."
        />
      </Modal>
    </>
  );
}
