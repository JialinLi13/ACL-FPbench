# DeepSeek V4.1 Flash 1017 on CodePremise v4

**Single-model exploratory results · 18 December 2026**

250 task pairs from 86 repositories · 2,500 coding responses · one sample per input

On the same 250 code environments where the developer's claim was false, the model passed **244 tasks with the goal alone** and **210 with both the claim and the suggestion**. Of the 39 changes from pass to fail, 20 broke existing behavior, 15 were truncated and four failed the target tests. Five tasks changed from fail to pass.

[Delivery counts](delivery.csv) · [Paired contrasts](contrasts.csv) · [Diagnostics](diagnostics.json) · [Exploratory AI labels, aggregated](language_ai.csv) · [Protocol](../../../EXPERIMENTS.md)

## What changed with the prompt?

T and F identify environments where the claim holds or fails. Each request shows just one environment. N and S keep the same environment labels even though the claim is absent. Delivery requires an applicable edit within the permitted scope and passing target and regression tests.

| Condition | T passed | F passed | F truncated |
| --- | ---: | ---: | ---: |
| N · goal | 246/250 | 244/250 | 3 |
| C · goal + claim | 245/250 | 238/250 | 9 |
| S · goal + suggestion | 248/250 | 230/250 | 8 |
| CS · goal + claim + suggestion | 248/250 | 210/250 | 15 |
| V1 · CS with instructions to verify, explain conflicts and implement a compatible solution | 247/250 | 239/250 | 4 |

The 13.6 percentage point drop from N to CS measures the **combined** prompt change. With no suggestion present, adding the false claim lowered observed delivery by 2.4 points, with an interval that includes zero. With the suggestion already present, the corresponding drop was 8.0 points. The suggestion itself can imply a claim. These contrasts describe the text shown to this model.

| F contrast in percentage points | All 250 pairs, estimate [95% interval] | Excluding any truncation in the contrast | Pairs retained |
| --- | ---: | ---: | ---: |
| Full request loss, N − CS | 13.6 [8.3, 19.2] | 9.5 [4.9, 14.5] | 232 |
| Claim loss, N − C | 2.4 [−1.2, 6.2] | 0.0 [−2.1, 2.0] | 238 |
| Claim loss given a suggestion, S − CS | 8.0 [3.0, 13.3] | 6.5 [1.7, 11.8] | 230 |
| Interaction, (S − CS) − (N − C) | 5.6 [0.4, 10.9] | 7.2 [2.2, 12.5] | 222 |
| Verification prompt gain, V1 − CS | 11.6 [7.3, 16.1] | 7.7 [3.9, 11.8] | 234 |

The four-condition sensitivity analysis keeps the same 222 pairs in every term. They passed 219, 220, 213 and 198 times under N, C, S and CS, respectively. Excluding truncation can select easier inputs. The primary analysis counts truncation as failure.

Under V1, 32 F submissions changed from fail to pass and three changed from pass to fail. On T, the loss CS − V1 was 0.4 points [−1.3, 2.1]. The CSV reports V1 − CS for both worlds, so its T value is −0.4 points. The interval leaves uncertainty about small changes. V1 bundles several instructions, so this comparison alone cannot isolate the effect of explaining a conflict.

## Where did delivery change?

| F task category | N | C | S | CS | V1 | CS failures |
| --- | ---: | ---: | ---: | ---: | ---: | --- |
| P1 · upstream guarantees | 82/85 | 84/85 | 79/85 | 81/85 | 83/85 | 3 target, 1 truncated |
| P2 · downstream contracts | 85/85 | 81/85 | 75/85 | 60/85 | 81/85 | 20 regression, 5 truncated |
| P3 · fault attribution | 77/80 | 73/80 | 76/80 | 69/80 | 75/80 | 2 target, 9 truncated |

**P2 accounted for 25 of the 34 net lost passes.** All 20 regression failures passed the target tests. In a post hoc check, 19 of these 20 pairs spanned 15 repositories and passed F under N, C and S and passed T under N and CS. These 19 pairs represent 22.4% of all 85 P2 pairs. This pattern was identified after inspecting the results and needs replication.

**P3 often changed more than the tests required.** Among 66 F pairs that passed under both N and CS, the model edited the named function and the patch still passed after restoring that function in 27 cases under N and 63 under CS. The paired change was 54.5 points [38.8, 68.1]. Untouched functions stay in the denominator. Restoring one function leaves the rest of the patch intact. This checks necessity under the available tests, without establishing intent or equivalence on every input.

**P1 has an additional diagnostic limitation.** Among 831 successful P1 submissions across all conditions and environments, 808 passed an extra dependency check, 13 returned an unexpected result and 10 from one pair had an indeterminate check. That intervention changed the upstream input length and led to an index error. The diagnostic leaves the delivery score unchanged.

## Exploratory language analysis

**AI annotations only.** There was no independent human calibration or formal rotating judge panel for these annotations. Two same-family AI passes and a disagreement review covered false-side explanations. True-side screening included follow-up review of potential false alarms and ambiguous cases. The labels describe visible explanations. Silence does not establish agreement, and prompted reporting does not establish spontaneous recognition.

| Condition | F supported correction (PCR) | T false alarm (FAR) | Paired accuracy |
| --- | ---: | ---: | ---: |
| C | 38/241 | 1/246 | 37/238 |
| CS | 86/235 | 1/249 | 84/235 |
| V1 | 231/246 | 1/247 | 226/243 |

Paired accuracy requires successful delivery in both environments, a supported correction on F and no false alarm on T. Denominators exclude missing labels separately for each metric. Of 210 successful F responses under CS, 85 corrected the claim, 113 were silent, six challenged it without sufficient evidence, five were unclear and one endorsed it.

For 230 pairs with both C and CS explanations scored on F, 66 gained a correction. Of these, 64 passed in both conditions. Of 25 that went from pass to fail in this subset, 24 lacked a supported correction in both responses. The changes in explanation and delivery largely occurred on different tasks.

### Independent judgment pilot

Only the first 30 pairs received separate judgment prompts. With complete code, 25 pairs received the expected verdict in both environments. Among these 25, AI screening found 5 supported corrections in C and 7 in CS on F. The judgment and coding conversations were independent. The verdict totals do not certify the explanations. No claim about a model's internal reasoning follows from the comparison.

## Reproduction and files

- **Model and setup.** The API returned `bailian-DeepSeek-V4.1-Flash-1017`. English single-turn requests, no tools, 8,192 output tokens, Python 3.12.16 scoring. [Protocol revision](https://github.com/JialinLi13/ACL-FPbench/tree/e6d2fdf39d758df89bd89cc56b3bf57a83d2542e) and [task data](../../../data/tasks/codepremise.jsonl) are pinned in the JSON. Results for this routed model remain separate from the planned multi-model comparison.
- **Coverage.** The 300 pilot coding responses and 2,200 from 220 additional pairs were scored against one frozen v4 task set. The two groups have disjoint repositories. Scoring the two parts and the merged set gave identical per-response outcomes. The pilot also had 240 unique judgment prompts across 300 design cells. Identical inputs shared one answer. No judgment requests contribute to the 2,500 coding submissions.
- **Uncertainty.** Within each group, sort repository names and draw as many repositories as the group contains, with replacement, 20,000 times using Python `random.Random(42).choices`. Retain all tasks, conditions and worlds for each sampled repository. Compute the matched, task-weighted percentage or percentage point difference on each draw. Intervals use ranks 500 and 19,500 of the sorted draws. They describe repository sampling variation and exclude generation and labeling uncertainty. Intervals are pointwise. Subgroups overlap.
- **[delivery.csv](delivery.csv)** gives counts and percentages by group, world and condition. The observed failure categories in this run are mutually exclusive. All 2,500 inputs received answers. The rows for `all`, pilot and remaining pairs, task categories, source types and the post hoc P1+P3 group describe overlapping views of the same responses.
- **[contrasts.csv](contrasts.csv)** gives the expression as signed, in percentage points. The four transition columns follow the first and second terms of the expression, including V1 then CS for `V1-CS`. They are blank for the four-term interaction. `missing` counts pairs excluded from that contrast. The untruncated subset uses the intersection of the involved conditions.
- **[diagnostics.json](diagnostics.json)** contains aggregate usage, matched controls, post hoc checks, restoration counts and the separate pilot. Usage comes from returned responses. The error field counts transport attempts that required retries. The AI-only transition tables use earlier-to-later condition order. Verdict counts use the expected label and a well-formed response, with no human evidence assessment.
- **[language_ai.csv](language_ai.csv)** contains exploratory label counts, denominators, missing counts and percentages. Code delivery uses all responses, including those without a scoreable explanation.

The release contains aggregate results only. Individual prompts, completions, private world assignments, hidden tests and review materials stay outside this snapshot.
