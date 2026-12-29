import type { Answer, TaskID } from './bench.mjs';

export type RankedID = `${'finance' | 'coding' | 'law' | 'reasoning'}-${1 | 2 | 3}` | 'final-1' | 'final-2';
export type CostBasis = 'local' | 'included' | 'free' | 'metered' | 'estimated';
export interface SpanOptions { version?: string; round?: number; attempt?: number }
export interface CallOptions extends SpanOptions { costMicros?: number | null }
export interface ToolOptions extends CallOptions { local?: boolean }
export interface Span {
  id: number; parent: number | null; status: 'ok' | 'error'; name: string;
  kind: 'agent' | 'skill' | 'tool' | 'model'; provider: string | null;
  version: string; round: number; attempt: number; startMs: number; durationMs: number;
  inputTokens: number | null; outputTokens: number | null; cachedTokens: number | null;
  reasoningTokens: number | null; costMicros: number | null;
}
export interface RankedTrace {
  sdk: 'node-ranked-1'; framework: string; infra: string; runtime: string;
  startedAt: string; elapsedMs: number; spans: Span[];
}
export interface MeasureOptions {
  sourceIds: readonly string[]; costBasis: CostBasis;
  model?: string; inputTokens?: number; outputTokens?: number; costMicros?: number;
}
export interface RankedOptions extends MeasureOptions {
  requestId: string; rankedLicense: 'ranked-data-v1';
}
type Callback = (...args: any[]) => unknown;
export type ModelBindings = Record<string, readonly [provider: string, modelName: string, callback: Callback]>;
export type ToolBindings = Record<string, readonly [toolName: string, callback: Callback, local?: boolean]>;
type Instrumented<F> = F extends (...args: infer A) => infer R ? (...args: A) => Promise<Awaited<R>> : never;
export interface CaptureOptions<M extends ModelBindings = ModelBindings, T extends ToolBindings = ToolBindings>
  extends RankedOptions {
  models?: M; tools?: T;
}
export interface RankedMetrics {
  runtime: 'llm' | 'deterministic'; framework: string; model: string; elapsedMs: number;
  inputTokens: number; outputTokens: number; costMicros: number; costBasis: CostBasis;
  toolCount: number; toolUsage: { tool: string; calls: number; errors: number; elapsedMs: number }[];
  sourceIds: string[];
}
type ReadonlyData<T> = T extends object ? { readonly [K in keyof T]: ReadonlyData<T[K]> } : T;
export type RankedPayload = ReadonlyData<{
  answer: Answer; telemetry: RankedMetrics; trace: RankedTrace;
  rankedLicense: 'ranked-data-v1'; idempotencyKey: string;
}>;
export type RankedMeasurement = Pick<RankedPayload, 'telemetry' | 'trace'>;
export class Ranked {
  readonly warnings: readonly string[];
  constructor(framework: string, infra?: string);
  agent<T>(name: string, callback: () => T, options?: SpanOptions): Promise<Awaited<T>>;
  skill<T>(name: string, callback: () => T, options?: SpanOptions): Promise<Awaited<T>>;
  model<T>(provider: string, name: string, callback: () => T, options?: CallOptions): Promise<Awaited<T>>;
  tool<T>(name: string, callback: () => T, options?: ToolOptions): Promise<Awaited<T>>;
  /** Run the solver once, recording calls through the supplied maps, and build a local payload. */
  capture<M extends ModelBindings = {}, T extends ToolBindings = {}>(
    solve: (models: { [K in keyof M]: Instrumented<M[K][2]> },
            tools: { [K in keyof T]: Instrumented<T[K][1]> }) => Answer | PromiseLike<Answer>,
    options: CaptureOptions<M, T>
  ): Promise<RankedPayload>;
  report(): RankedTrace;
  measure(options: MeasureOptions): RankedMeasurement;
  payload(answer: Answer, options: RankedOptions): RankedPayload;
}
export function preflightRanked(taskId: RankedID | TaskID, payload: RankedMeasurement):
  Promise<{ valid: true; trace: true; provenance: 'client-instrumented'; warnings: string[] }>;
export function submitRanked(taskId: RankedID, payload: RankedPayload, approval: { authorized: true }):
  Promise<{ id: string; ranked: true; digest: string; taskId: RankedID; blind: boolean; score: number | null }>;
