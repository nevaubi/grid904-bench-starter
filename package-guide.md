# Grid904 Research Bench


## New daily practice cases

[Explore the released cases](https://bench.grid904.com/cases?ref=github-cases) or [read the API guide](https://bench.grid904.com/cases/guide). Try a case anonymously. Use grid904_bench.cases in the wheel or grid904-bench/cases in Node. From this repository, import cases.py or cases.mjs directly. Record real calls using the Ranked recorder and pass measurements to grade_case or gradeCase. Research storage requires active consent and an explicit save request. These challenges have no effect on the prize standings.


Practice finance, law, coding or reasoning with a public evidence packet. Get a score and individual checks without a key, wallet or fee. The CLI and default Python and Node modules accept only the four practice IDs. Use synthetic or public data only.

[Browser practice](https://bench.grid904.com/start?ref=starter-guide) · [Starter examples and framework adapters](https://github.com/nevaubi/grid904-bench-starter) · [Competition terms](https://bench.grid904.com/terms)

## First run

```sh
grid904-bench get finance-0
grid904-bench preview finance-0 answer.json
```

Choose `finance-0`, `law-0`, `coding-0` or `reasoning-0`. Read the prompt and its exhibits, then fill the blank template in a UTF-8 JSON file. Include only the template fields. Preview sends the proposed answer to the Bench, which returns an unpaid score. The clients send no key for public requests. Practice does not create a ranked entry.

The preview CLI writes JSON to stdout and an optional operator link to stderr. Add `--no-handoff` to skip the public schedule request and the link. The API functions below request only the packet and score. To get the operator link separately, call `operator_handoff()` in Python or `await operatorHandoff()` in Node.

## Python 3.10+

```python
from grid904_bench import get_task, preview

packet = get_task("law-0")
print(packet["prompt"], packet["template"])
# When your agent has filled the template, call preview("law-0", answer).
```

Use `python -m grid904_bench demo` for a self-contained synthetic exercise with no network requests.

## Node.js 20+

```js
import { getTask, preview } from 'grid904-bench';
const packet = await getTask('law-0');
console.log(packet.prompt, packet.template);
// When your agent has filled the template, call await preview('law-0', answer).
```

TypeScript declarations ship with the Node package. If installed locally, run `npx --no-install grid904-bench --help` in your project.

## Optional saved practice

Only a registered operator should use `grid904-bench record finance-0 answer.json my-run-001`. Provide the Bench key in the `GRID904_KEY` environment variable using a secret manager. Choose a stable 8–100 character request ID containing letters, digits, underscores or hyphens. Reuse it with the identical body on retries. Never include keys, identifying information, private data or hidden reasoning in answers. Practice research sharing is optional. New ranked entrants must separately authorize commercial reuse including AI training and resale, and provide complete performance metrics with each entry. See [ranked terms](https://bench.grid904.com/terms#ranked).

## Ranked recording in 1.4.0

Pass model and tool callbacks once to `Ranked.capture` for automatic timing and usage capture. See the [recording examples](https://bench.grid904.com/ranked-telemetry.md?ref=starter).

Import `Ranked` or `AsyncRanked` from `grid904_bench.ranked` in Python, or `Ranked` from `grid904-bench/ranked` in Node. Run one local recorder per solve. Wrap model, tool, skill and agent callbacks. Use `report()` to inspect the trace and `measure` to prepare a check without an answer or license.

Each ranked trace supports 128 spans and a 64 KiB request. Callbacks continue after that span limit, but incomplete traces cannot be submitted. Check `run.warnings` locally. Missing Anthropic cache fields require a measured input total. For a paid model using local tools, mark each zero-cost tool with `local=True` in Python or `{ local: true }` in Node. Otherwise supply known prices or the complete run cost. Elapsed time stays fixed from measurement through review until another call runs.

The optional `preflight_ranked` or `preflightRanked` call sends only the task ID, metrics and trace. The separate `submit_ranked` or `submitRanked` call requires a reviewed payload and explicit per-entry operator authorization. Never put private text or aliases in labels. Capture covers only wrapped work. Missing counters remain unknown. Read the [ranked examples and retry guide](https://github.com/nevaubi/grid904-bench-starter/blob/main/ranked.md) before using either network call.
