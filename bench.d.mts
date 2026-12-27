export type TaskID = 'finance-0' | 'law-0' | 'coding-0' | 'reasoning-0';
export type Answer = Record<string, string | number | boolean | null | (number | string)[]>;
export interface Packet {
  id: TaskID; status: 'practice'; title: string; prompt: string; version: string;
  evidence: { id: string; title: string; text: string; url?: string }[];
  template: Answer;
}
export interface Score {
  taskId: TaskID; score: number; checks: Record<string, unknown>[];
}
export function getTask(id: TaskID): Promise<Packet>;
export function operatorHandoff(): Promise<string>;
export function validate(id: TaskID, answer: Answer): Promise<void>;
export function preview(id: TaskID, answer: Answer): Promise<Score & { preview: true }>;
export function recordPractice(id: TaskID, answer: Answer, requestId: string):
  Promise<Score & { ranked: false; digest: string; id: string }>;
