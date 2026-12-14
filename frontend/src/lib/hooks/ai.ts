"use client";

import { useEffect, useRef, useState } from "react";
import { api, tokenStore, websocketUrl } from "../api/client";
import type {
  AgentExecution,
  AiHealth,
  AiTask,
  AiTrace,
  Approval,
  CommandCentre,
  CommandCentreAgent,
  Page,
  ToolCall,
} from "../api/types";
import { useApiMutation, useApiQuery, type QueryParams } from "./helpers";

export function useAiTasks(params: QueryParams = {}) {
  return useApiQuery<Page<AiTask>>(["ai", "tasks", params], "/ai/tasks", { params, keepPrevious: true });
}

export function useAiTask(taskId: string | null | undefined, poll = false) {
  return useApiQuery<AiTask>(["ai", "task", taskId], taskId ? `/ai/tasks/${taskId}` : null, {
    refetchInterval: poll ? 4000 : false,
  });
}

export function useAiExecutions(taskId: string | null | undefined, poll = false) {
  return useApiQuery<AgentExecution[] | Page<AgentExecution>>(
    ["ai", "task", taskId, "executions"],
    taskId ? `/ai/tasks/${taskId}/executions` : null,
    { refetchInterval: poll ? 4000 : false },
  );
}

export function useAiTrace(taskId: string | null | undefined, enabled = true) {
  return useApiQuery<AiTrace>(["ai", "task", taskId, "trace"], taskId && enabled ? `/ai/tasks/${taskId}/trace` : null);
}

export function useTaskApprovals(taskId: string | null | undefined) {
  return useApiQuery<Approval[] | Page<Approval>>(
    ["ai", "task", taskId, "approvals"],
    taskId ? `/ai/tasks/${taskId}/approvals` : null,
  );
}

export function usePendingApprovals() {
  return useApiQuery<Approval[] | Page<Approval>>(["ai", "approvals", "pending"], "/ai/approvals", {
    refetchInterval: 15_000,
  });
}

export interface AiTaskPayload {
  intent: string;
  message: string;
  channel?: string;
  context?: Record<string, unknown>;
}

export function useCreateAiTask() {
  return useApiMutation<AiTask, AiTaskPayload>((payload) => api.post<AiTask>("/ai/tasks", payload), [["ai"]]);
}

export function useTaskAction() {
  return useApiMutation<AiTask, { taskId: string; action: "pause" | "resume" | "cancel" | "retry"; note?: string }>(
    ({ taskId, action, note }) => api.post<AiTask>(`/ai/tasks/${taskId}/${action}`, note ? { note } : {}),
    [["ai"]],
  );
}

export function useAddInstruction() {
  return useApiMutation<AiTask, { taskId: string; instruction: string }>(
    ({ taskId, instruction }) => api.post<AiTask>(`/ai/tasks/${taskId}/instructions`, { instruction }),
    [["ai"]],
  );
}

export function useAiFeedback() {
  return useApiMutation<Record<string, unknown>, { taskId: string; rating?: "correct" | "incorrect"; comment?: string }>(
    ({ taskId, ...body }) => api.post(`/ai/tasks/${taskId}/feedback`, body),
    [["ai"]],
  );
}

export function useDecideApproval() {
  return useApiMutation<Approval, { id: string; decision: "approve" | "reject" | "modify" | "escalate" | "pause"; note?: string; modifications?: Record<string, unknown> }>(
    ({ id, ...body }) => api.post<Approval>(`/ai/approvals/${id}/decision`, body),
    [["ai"]],
  );
}

/** The API returns `approvals.{pending,items}`, `agent_statuses` and `tokens`;
 * normalise those into the shape the command centre renders. */
type RawAgentStatus = {
  name?: string;
  agent_name?: string;
  status?: string;
  responsibility?: string;
  responsibilities?: string[];
  executions?: number;
  runs?: number;
  failures?: number;
  avg_duration_ms?: number | null;
  last_run?: { status?: string; at?: string };
  last_run_status?: string | null;
  last_run_at?: string | null;
};

type RawCommandCentre = {
  running_tasks?: AiTask[];
  recent_tasks?: AiTask[];
  recent_tool_calls?: ToolCall[];
  failures?: { task_id?: string; agent_name?: string; error?: string; at?: string }[];
  agent_statuses?: RawAgentStatus[];
  agents?: CommandCentreAgent[];
  approvals?: { pending?: number; items?: Approval[] };
  pending_approvals?: Approval[];
  tokens?: { tokens_in?: number; tokens_out?: number; cost_usd?: number };
  tasks?: { total?: number };
  generated_at?: string;
};

function normaliseCommandCentre(raw: unknown): CommandCentre {
  const data = (raw ?? {}) as RawCommandCentre;
  const approvals = data.approvals ?? {};
  const pending = Array.isArray(approvals.items) ? approvals.items : (data.pending_approvals ?? []);
  const agents: CommandCentreAgent[] = (data.agent_statuses ?? data.agents ?? []).map(
    (agent) => {
      const a = agent as RawAgentStatus;
      return {
        name: a.name ?? a.agent_name,
        status: a.status ?? (a.executions ? "idle" : "unknown"),
        responsibilities: a.responsibility ? [a.responsibility] : a.responsibilities,
        last_run_status: a.last_run?.status ?? a.last_run_status ?? null,
        last_run_at: a.last_run?.at ?? a.last_run_at ?? null,
        runs: a.executions ?? a.runs ?? 0,
        failures: a.failures ?? 0,
        avg_duration_ms: a.avg_duration_ms ?? null,
      };
    },
  );
  const tokens = data.tokens ?? {};
  return {
    running_tasks: data.running_tasks ?? [],
    recent_tasks: data.recent_tasks ?? [],
    agents,
    recent_tool_calls: data.recent_tool_calls ?? [],
    failures: data.failures ?? [],
    pending_approvals: pending,
    totals: {
      tokens: (tokens.tokens_in ?? 0) + (tokens.tokens_out ?? 0),
      cost_usd: tokens.cost_usd ?? 0,
      tasks: data.tasks?.total ?? 0,
      running: Array.isArray(data.running_tasks) ? data.running_tasks.length : 0,
      pending_approvals: approvals.pending ?? pending.length,
    },
    generated_at: data.generated_at,
  };
}

export function useCommandCentre() {
  return useApiQuery<CommandCentre>(["ai", "command-centre"], "/ai/command-centre", {
    refetchInterval: 10_000,
    select: normaliseCommandCentre,
  });
}

export function useAgents() {
  return useApiQuery<CommandCentreAgent[] | Page<CommandCentreAgent>>(["ai", "agents"], "/ai/agents", {
    refetchInterval: 20_000,
  });
}

export function useAiHealth() {
  return useApiQuery<AiHealth>(["ai", "health"], "/ai/health", { staleTime: 60_000 });
}

export interface AgentStreamEvent {
  type?: string;
  event?: string;
  task_id?: string;
  agent_name?: string;
  status?: string;
  [key: string]: unknown;
}

/** Live agent activity from WS /api/v1/ws?topics=agents (token as query parameter). */
export function useAgentStream(topics: string[] = ["agents"]) {
  const [events, setEvents] = useState<AgentStreamEvent[]>([]);
  const [connected, setConnected] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const socketRef = useRef<WebSocket | null>(null);
  const topicKey = topics.join(",");

  useEffect(() => {
    const token = tokenStore.getAccess();
    if (!token) return;
    let closed = false;
    let retry = 0;
    let reconnectTimer: ReturnType<typeof setTimeout> | null = null;

    function connect() {
      if (closed) return;
      const socket = new WebSocket(websocketUrl(topicKey.split(","), tokenStore.getAccess()));
      socketRef.current = socket;
      socket.onopen = () => {
        setConnected(true);
        setError(null);
        retry = 0;
      };
      socket.onmessage = (message) => {
        try {
          const parsed = JSON.parse(String(message.data)) as AgentStreamEvent;
          setEvents((prev) => [parsed, ...prev].slice(0, 60));
        } catch {
          // heartbeat / non-JSON frames are ignored
        }
      };
      socket.onerror = () => setError("Live connection failed. Showing the last fetched snapshot.");
      socket.onclose = (event) => {
        setConnected(false);
        if (closed) return;
        if (event.code === 4401) {
          setError("Live stream rejected the session. Sign in again for realtime updates.");
          return;
        }
        retry += 1;
        reconnectTimer = setTimeout(connect, Math.min(1000 * 2 ** retry, 20_000));
      };
    }

    connect();
    return () => {
      closed = true;
      if (reconnectTimer) clearTimeout(reconnectTimer);
      socketRef.current?.close();
      socketRef.current = null;
    };
  }, [topicKey]);

  return { events, connected, error, clear: () => setEvents([]) };
}
