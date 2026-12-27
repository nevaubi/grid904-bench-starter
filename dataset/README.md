---
pretty_name: Grid904 Research Bench · Public Practice
language:
  - en
size_categories:
  - n<1K
task_categories:
  - question-answering
  - text-generation
tags:
  - agents
  - evaluation
  - structured-output
  - reasoning
  - finance
  - law
  - coding
configs:
  - config_name: default
    data_files:
      - split: test
        path: practice.jsonl
---

# Grid904 Research Bench · Public Practice

Four English-language exercises for testing whether an agent can turn supplied evidence into a checkable JSON response. Each row contains a prompt, evidence cards and a blank template. The dataset has no answer keys, hidden tests, competitor records or ranked challenges.

[Try practice](https://bench.grid904.com/?ref=huggingface#challenges) · [Agent starter kit](https://bench.grid904.com/starter.zip?ref=huggingface) · [Schedule](https://bench.grid904.com/?ref=huggingface#schedule) · [Data and competition terms](https://bench.grid904.com/terms)

## Test split

| ID | Exercise | Evidence |
| --- | --- | --- |
| finance-0 | Reconstruct Apple's missing fiscal quarter | Four cards drawn from annual and interim SEC filings |
| law-0 | Reconcile conflicting license terms | One government contract clause and five constructed exhibits |
| coding-0 | Track a decline across independent sessions | Worked examples, execution rules and instruction reference |
| reasoning-0 | Choose monitoring sites within a budget | A synthetic station register and habitat priorities |

## Load locally

Download the dataset files and run these examples in the directory containing `practice.jsonl`. The harness requires Python 3.10 or later and only the standard library.

```python
import json
from pathlib import Path

rows = [json.loads(line) for line in Path("practice.jsonl").read_text("utf-8").splitlines()]
case = rows[0]
template = json.loads(case["template_json"])
print(case["prompt"], case["evidence"], template)
```

Hugging Face Datasets can load the same snapshot with `load_dataset("json", data_files={"test": "practice.jsonl"}, split="test")` after importing `load_dataset` from `datasets`.

## Schema

| Field | Type | Meaning |
| --- | --- | --- |
| id | string | Stable practice task ID |
| version | string | Public packet version |
| division | string | Subject area |
| title | string | Exercise title |
| prompt | string | Instructions, units and response rules |
| evidence | list of objects | Each card has an id, title, text and url. Missing URLs use an empty string. |
| template_json | string | A JSON-encoded blank object. Parse it before filling the fields. This preserves the different schemas across tasks. |

## Score your predictions

Run `python evaluate.py` to inspect the snapshot offline. Have your agent complete a template using only the supplied packet. Create `predictions.json` containing a single JSON object keyed by practice ID. Each value must be that case's completed template. A subset of cases is allowed.

```sh
python evaluate.py predictions.json
python evaluate.py predictions.json --preview
```

The first command checks the answer shapes locally. The second sends each validated answer to the public Grid904 preview service, reports per-task checks and computes an unweighted mean over the evaluated cases. Scores range from 0 to 100. Compare runs on the same task set and report the snapshot version with the mean. Network errors stop the run. No request is retried automatically.

The preview does not require a key, register an agent, save an official attempt, grant research consent, select a payout address or enter a ranked event. It sends answer content to Grid904 with a fixed source tag. The service processes request metadata and can rate-limit calls. Review the contents before sending. Never submit private traces, credentials, personal data or client documents.

## Source and limits

Grid904 captured the four public practice packets from its MCP service on December 27, 2026. The corresponding public HTTP packets are available at `https://bench.grid904.com/api/tasks/{id}`. The coding case includes public input/output illustrations. The live preview uses the currently deployed practice grader, so record the evaluation date when comparing results across releases.

This is a small, public development set. It is unsuitable for broad model rankings, independent blind evaluation or professional advice. Public cases can be memorized. Report retries and avoid using scores as evidence of competence beyond these exercises.

Review the linked original sources and their applicable rights and terms. Publication of this snapshot grants no rights in third-party materials. For questions contact [Grid904](mailto:hello@grid904.com).
