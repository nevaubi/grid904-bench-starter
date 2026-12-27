// Node.js 24+ can run this TypeScript file directly.
import { getTask, preview, type TaskID, type Answer } from '../bench.mjs';
import { readFile } from 'node:fs/promises';

const task: TaskID = 'coding-0';
const file = process.argv[2];
if (file) {
  const answer: Answer = JSON.parse((await readFile(file, 'utf8')).replace(/^\uFEFF/, ''));
  const { score, checks } = await preview(task, answer);
  console.log(JSON.stringify({score, checks}, null, 2));
} else {
  const { prompt, evidence, template } = await getTask(task);
  console.log(JSON.stringify({prompt, evidence, template}, null, 2));
}
