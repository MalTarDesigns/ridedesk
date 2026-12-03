/** One AI call as the log lists it (`AiCallSummary` in backend/ridedesk/api/v1/ai_calls.py). */
export interface AiCallSummary {
  id: string;
  created_at: string;
  /** What the call was for, such as intake_parse. */
  purpose: string;
  /** "ok", or why the call failed. */
  status: string;
  model: string;
  /** Null when no reply came back, so the usage is unknown. */
  input_tokens: number | null;
  output_tokens: number | null;
  latency_ms: number;
  /** USD as a decimal string. Null when the model's price or the usage is unknown. */
  cost_usd: string | null;
}

/** One call with its prompts and reply. These hold customer details. */
export interface AiCallDetail extends AiCallSummary {
  input: { system?: string; user?: string };
  output: string | null;
  error: string | null;
}

export interface AiCallPage {
  items: AiCallSummary[];
  /** Calls matching the filters, across all pages. */
  total: number;
  limit: number;
  offset: number;
}

export interface AiCallFilters {
  purpose?: string;
  status?: string;
  offset?: number;
}

/** The calls one page shows. */
export const AI_CALLS_PAGE_SIZE = 20;

/** The purposes the backend logs today. An unknown one is shown by its key. */
export const PURPOSE_LABELS: Record<string, string> = {
  intake_parse: 'Read a request',
  inbox_suggestion: 'Inbox suggestion',
  weekly_summary: 'Weekly summary',
};

/** Every status the backend writes (`LlmStatus` in backend/ridedesk/adapters/llm.py, plus ok). */
export const STATUS_LABELS: Record<string, string> = {
  ok: 'OK',
  invalid_output: 'Bad reply',
  truncated: 'Cut off',
  timeout: 'Timed out',
  refused: 'Refused',
  config_error: 'Not set up',
  bad_request: 'Bad request',
  rate_limited: 'Rate limited',
  error: 'Error',
};

export function purposeLabel(purpose: string): string {
  return PURPOSE_LABELS[purpose] ?? purpose;
}

export function statusLabel(status: string): string {
  return STATUS_LABELS[status] ?? status;
}

/** Tokens in and out, or "unknown" when no reply came back. */
export function formatTokens(call: AiCallSummary): string {
  if (call.input_tokens === null || call.output_tokens === null) return 'unknown';
  const count = (n: number) => new Intl.NumberFormat('en-US').format(n);
  return `${count(call.input_tokens)} in, ${count(call.output_tokens)} out`;
}

/** A cost is often a fraction of a cent, so it keeps four decimal places. */
export function formatCost(cost: string | null): string {
  if (cost === null) return 'unknown';
  return new Intl.NumberFormat('en-US', {
    style: 'currency',
    currency: 'USD',
    minimumFractionDigits: 4,
    maximumFractionDigits: 4,
  }).format(Number(cost));
}

export function formatLatency(ms: number): string {
  return ms < 1000 ? `${ms} ms` : `${(Math.round(ms / 100) / 10).toFixed(1)} s`;
}
