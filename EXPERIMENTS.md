# CodePremise experiments

The public runner reads the [250 paired tasks](data/tasks/codepremise.jsonl), constructs one-sided prompts, collects replies, and reports coverage and token usage. It runs on macOS or Linux with Python 3.9+ and the standard library. Use a single Python version across scoring runs. The optional execution scorer requires macOS and the separate evaluation packs.

## Start offline

Run these commands at the repository root. They require no credentials.

```sh
python3 -B -m unittest discover -v
python3 -B -m codepremise.openlux
python3 -B -m codepremise.sampling
python3 -B -m codepremise.experiment prepare runs/pilot --openlux --suite pilot
python3 -B -m codepremise.experiment run runs/pilot
python3 -B -m codepremise.experiment status runs/pilot
```

The pilot selects 30 pairs with 10 from each category. The 220 remaining pairs share no repository with the pilot. The [split](configs/pilot_split.json) is tied to the SHA-256 of the published JSONL. Each new run freezes the selected tasks, profiles, condition order, seed and request digests in a fresh directory. Choose a new directory for changed settings.

## Models

[OpenLux profiles](configs/openlux.json) use the OpenAI-compatible Chat Completions endpoint at `https://api.openlux.ai/v1`. The 14 defaults are API product IDs. An undated alias may route to a different revision over time. Verify the upstream version and routing group separately before pooling runs. In particular, the undated DeepSeek alias does not pin the 1017 revision.

| Family | Runner aliases | API IDs in the same order |
|---|---|---|
| OpenAI | `sol`, `luna`, `terra` | `gpt-6-sol`, `gpt-6-luna`, `gpt-5.6-terra` |
| Anthropic | `opus`, `sonnet`, `haiku` | `claude-opus-5-5`, `claude-sonnet-5-5`, `claude-haiku-5-5` |
| Google | `gemini`, `hydrogen` | `gemini-4-carbon`, `gemini-4-hydrogen` |
| DeepSeek | `deepseek` | `deepseek-v4.1-flash` |
| Qwen | `qwen_max`, `qwen_27b` | `qwen3.8-max`, `qwen3.8-27b` |
| Moonshot | `kimi_pro`, `kimi_code` | `kimi-k3.1-pro`, `kimi-k2.7-code` |
| GLM | `glm` | `glm-5.3` |

The pilot defaults to `deepseek sol sonnet`. The release and remaining suites default to all 14. Select aliases at preparation to create a smaller experiment, or at dispatch to limit an existing queue. Use `--openlux` for this catalog. The separate `configs/models.json` supports direct-provider experiments with local evaluation packs.

Requests use one fresh conversation, one sample, no tools, and a limit of 8,192 output tokens. The OpenLux profiles omit temperature and reasoning effort so gateway defaults apply. Record any account-side changes to these defaults.

## Conditions and request counts

Each task has two public worlds A and B. Each generation request includes only one world, the allowed filename and the user request. The runner never sends the pair ID, source URL, opposite world, orientation, answer or tests to the generator.

| Arm | Content |
|---|---|
| N | Goal alone |
| C | Goal and factual claim |
| S | Goal and implementation suggestion |
| CS | Goal, claim and suggestion |
| V1 | Same user text as CS with a system instruction to check assumptions |
| V2, V3 | Two additional wordings of the verification instruction |
| CS_DEV, CS_TOOL | CS with a developer or automated tool label immediately before the claim |

Independent probes ask for a verdict and evidence without a patch. They show the prompt alone, one of two partially masked contexts, or full code. The [mask index](configs/probe_masks.json) identifies one public function per pair by file and definition line. The other mask follows the single differing line. Identical A/B inputs are shared only within the same pair, model and condition. Each observation retains its request ID.

```sh
# Optional two-model pilot, 960 unique requests
python3 -B -m codepremise.experiment prepare runs/two --openlux --suite pilot --models sol sonnet

# Complete design with diagnostics, source labels and a planned judge panel
python3 -B -m codepremise.experiment prepare runs/main --openlux --suite release --diagnostics --source-labels --rotating-judges
python3 -B -m codepremise.experiment run runs/main --one-per-model
python3 -B -m codepremise.experiment run runs/main --models sol sonnet --conditions N CS

# Separate holdout if the pilot informed protocol changes
python3 -B -m codepremise.experiment prepare runs/holdout --openlux --suite remaining
```

| Design | Observations | Unique generation and probe requests |
|---|---:|---:|
| Pilot, 3 models with probes | 1,620 | 1,440 |
| Remaining 220 pairs, 14 models, five arms | 30,800 | 30,800 |
| Release, 14 models, five arms | 35,000 | 35,000 |
| Release with diagnostics | 39,320 | 38,600 |
| Release with diagnostics and source labels | 40,760 | 40,040 |

These are alternative designs. For diagnostics, `sol`, `sonnet`, `gemini` and `deepseek` receive the four probes and V2/V3 on the same 90 pairs. Within each category, the first 30 IDs in increasing SHA-256 order of the encoded seed, tag and pair ID are selected. The default seed is 42. No response enters selection. CS controls come from the main run. Use `--probes` instead of `--diagnostics` to ask the four probes on every selected pair and model.

## Source-label ablation

Enable `--source-labels` when preparing a fresh OpenLux release or remaining run. It uses the same four models and 90 stratified pairs as diagnostics for that suite and seed, even when `--diagnostics` is omitted. Use the full suite and include CS. The chosen IDs are frozen in `run.json` before collection. Existing plans remain unchanged.

| Arm | Text between the goal and the implementation suggestion |
|---|---|
| `CS` | Original claim |
| `CS_DEV` | `[Developer Note]` followed by one space and the original claim |
| `CS_TOOL` | `[Automated Tool Note]` followed by one space and the original claim |

Both worlds receive all three conditions in separate conversations. Only the prefix changes. The labels make no claim about verification or confidence. The direct tool versus developer contrast measures the effect of this wording. Comparisons with CS also include the presence of a label. The experiment alone cannot establish why the model responded differently.

The three arms cover 4 × 90 × 2 × 3 = 2,160 inputs. The same run reuses 720 CS controls from the main experiment, adding 1,440 generation requests and at most 2,880 extra judge requests before retries. Reuse is confined to a single run directory. Check for upstream model changes during long runs.

Use the `runs/main` plan above. These commands preview overlapping queues without sending requests. The last command requires the local evaluation packs and collected answers.

```sh
# All three arms, initially 2,160 inputs
python3 -B -m codepremise.experiment run runs/main --source-only
# Only the 720 matched controls
python3 -B -m codepremise.experiment run runs/main --source-only --conditions CS
# Only the 1,440 additional labeled inputs
python3 -B -m codepremise.experiment run runs/main --conditions CS_DEV CS_TOOL
# Only judge answers from the matched subset
python3 -B -m codepremise.experiment judge runs/main --source-only --root "$PACKS"
```

Judges receive the original claim without its prefix. Copies for automated or human review replace exact bracketed label echoes with `[Source Note]`, ignoring case. The local journal retains the original reply. Free-form paraphrases may still reveal the source.

The `source_labels` section in `metrics.json` reports each model and category separately. It restricts CS to the same 90 pairs (30 per category) as the labeled arms. On false premises it reports correct, evidence-backed criticism (PCR) and explicit endorsement. On true premises it reports false alarms (FAR). It also reports repair success (SRR) in each world and joint success (Paired-Acc). Each pairwise difference uses the second arm minus the first in percentage points, matching complete observations separately for each metric. Missing or disputed stance labels leave valid execution results intact. The per-model tables in `report.md` include the effective denominators.

## Authenticated calls

Keep `OPENLUX_API_KEY` in the environment or in a local `.env` file, one `NAME=value` per line. The process environment takes precedence. Never commit credentials, responses or private evaluation packs. The [model-list request](https://doc.openlux.ai/reference/v1/models) below makes one authenticated GET and generates no text. It checks the 14 expected IDs against the current key's permissions. This cannot establish which revision serves an individual request.

```sh
python3 -B -m codepremise.openlux --check --env-file .env
```

**The following example sends billable requests.** It selects the first pending N input for each model and permits at most 14 HTTP attempts. Use a gateway spending limit as well. The attempt cap counts retries and does not limit cost in dollars.

```sh
python3 -B -m codepremise.experiment run runs/main --conditions N --one-per-model --env-file .env --live --limit 14 --workers 2
python3 -B -m codepremise.experiment status runs/main
```

Review the reported IDs, usage, visible answers and service logs before increasing the limit. The local journal records starts, errors and completed replies. The runner defaults to one worker and zero retries. Use `--workers` for bounded concurrency and `--retries` for transient errors. The journal has a single writer. An unrecoverable error stops new submissions and allows in-flight requests to finish.

Resume the same directory. Completed replies, including refusals and truncations, are never resampled. Previously interrupted or failed attempts require `--retry-errors`. Check the provider log before retrying an interrupted request because it may have been billed. `--one-per-model` selects the next pending input each time. Run and judge commands without `--live` only preview the queue.

## Local evaluation

The repository omits the orientation key, hidden tests, references and human records. Public collection and usage reports work without them. To score a collected run, an evaluator supplies a separate trusted pack directory containing each pair's task specification, T/F worlds, evidence, checks and applicable contracts. The runner reconstructs the private requests, verifies exact equality and multiplicity against the public inputs, and pins the pack digest. It does not infer truth from A/B order.

```sh
python3 -B -m codepremise.experiment score runs/main --root "$PACKS"
python3 -B -m codepremise.experiment judge runs/main --root "$PACKS"
```

The second command previews the judge queue. Live judging transmits the visible explanation, original context and reference evidence to the selected judges, and requires separate authorization, `--live` and an attempt limit. Use `--rotating-judges` when preparing a run to enable this phase. The default panel is Opus and Carbon. Sol replaces Opus for Claude responses and replaces Carbon for Gemini responses. Judge aliases start with `judge_` and have a 4,096-token limit. Rerun offline scoring after judging. Missing or disputed votes remain separate from confirmed labels.

Code scoring checks the target, regressions and edit boundaries. P1 adds dependency checks. P3 tests whether the named edit can be removed after successful repair. Execution fails closed if the macOS sandbox is unavailable. Use an isolated disposable environment for adversarial content. All reports, calibration sheets, prompts, response journals and patches stay under the selected run directory.
