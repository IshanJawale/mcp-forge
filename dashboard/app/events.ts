export type RunEvent = {
  seq: number;
  type: string;
  phase: string | null;
  agent_id: string;
  payload: Record<string, unknown>;
};

export function appendEvent(events: RunEvent[], event: RunEvent): RunEvent[] {
  if (event.seq <= (events.at(-1)?.seq ?? 0)) return events;
  return [...events, event];
}

export function summarizeEvents(events: RunEvent[]) {
  const agents = new Map<string, string>();
  const documents = new Set<string>();
  const tools = [];
  let phase = "";
  let verdict: Record<string, unknown> | null = null;
  let terminal = false;
  for (const event of events) {
    if (event.phase && event.agent_id === "lead") phase = event.phase;
    if (event.type === "subagent.spawned") agents.set(event.agent_id, "Working");
    if (event.type === "subagent.completed") agents.set(event.agent_id, event.payload.partial ? "Partial" : "Completed");
    if (event.type === "docs.retrieved" && Array.isArray(event.payload.chunk_ids)) {
      for (const chunk of event.payload.chunk_ids) if (typeof chunk === "string") documents.add(chunk);
    }
    if (event.type.startsWith("tool.")) tools.push(event);
    if (event.type === "run.submitted" || event.type === "run.gave_up") terminal = true;
    if (terminal && event.type === "verifier.result") verdict = event.payload;
  }
  return { agents: [...agents], documents: [...documents], tools, phase, verdict };
}
