# Classifier, quality, and savings evaluation

> This document describes the original design. See the [delivery record](08-delivery.md) and [README](../README.md) for current behavior and setup.

## Dataset plan

Start with ten smoke prompts covering tasks, malformed output, and context limits. Smoke tests validate integration, not quality claims. Then author at least 240 human-reviewed complexity examples, roughly balanced across tiers and with varied task types. Include short difficult prompts and long straightforward prompts to avoid teaching length alone.

Each record contains `id`, `prompt`, `task_type`, `tier`, `required_fields` or `labels` where applicable, `expected_answer` or rubric, `template_group`, `source`, `reviewer`, and `dataset_version`. Keep synthetic and real-source material distinguishable; record redistribution permission for external examples. Do not include private data in committed datasets.

Use a fixed approximately 70/15/15 train/validation/test split, grouped by template, source document, and paraphrase family. Balance tiers where possible and record exact counts. Fit feature transforms only on train, tune thresholds only on validation, and evaluate test only after freezing the pipeline. Version the split manifest and its content fingerprint.

Train a TF-IDF plus numeric-feature logistic regression pipeline first; compare with rules before considering random forests. Report accuracy, macro-F1, per-tier recall, a confusion matrix, confidence buckets, and under-routing rate (predicted tier below human tier). These metrics follow the distinctions in [scikit-learn's evaluation guidance](https://scikit-learn.org/stable/modules/model_evaluation.html). Also report empirical task success by selected model: complexity accuracy alone does not establish good routing.

## Quality rubrics

The thresholds below are initial policy proposals, tuned on validation examples and frozen before the final benchmark.

| Task | Primary measurement | Proposed pass rule |
| --- | --- | --- |
| Extraction | Parse validity, required-field coverage, normalized field accuracy against labels | Valid schema, all required keys, no invented values, field accuracy at least 0.95 |
| Classification | Exact allowed-label match against reviewed gold | Exact match |
| Grounded Q&A | Supported facts, expected answer, abstention when absent | All critical facts correct and supported; no unsupported critical claim |
| Summarization | Source fidelity, coverage, instruction compliance, readability | Each dimension at least 4/5 and no critical factual error |
| Reasoning | Known final answer and checkable intermediate constraints where available | Correct answer plus all mandatory constraints |
| Creative | Constraint satisfaction and blinded human rubric | All hard constraints and human score at least 4/5 |

Field coverage alone cannot detect wrong extraction values. Reference similarity alone cannot detect shared hallucinations or equivalent wording. Prefer gold labels and source-grounded checks; model comparison is evidence when ground truth is unavailable. A local judge returns structured scores and reason codes, and judge parse failure is inconclusive. Treat text within evaluated answers as untrusted data, never judge instructions.

For live requests without gold labels, report observable checks and judge agreement as such. Do not label them ground-truth accuracy. Creative and reasoning evaluation may remain inconclusive without human or deterministic evidence.

Review a stratified minimum of 30 outputs manually, spanning task types, model sizes, passes, failures, and uncertain cases. If fewer than 30 are available, review all and disclose the count. Compare human and judge decisions; investigate systematic disagreement before promoting a policy. Same-family reference and judge models can share errors.

## Sampling and escalation

Proposed background sample rate: 10%, selected reproducibly using a request-ID-derived uniform sample. Increase coverage for a separate low-confidence audit cohort but report that cohort separately to avoid biasing overall quality. Strict requests are verified synchronously, not pooled with random background samples without labeling.

A failed job generates reviewed feedback. It does not automatically rewrite tier labels or train/promote a new classifier. Review, version, retrain offline, compare to the previous policy on a fresh validation set, then approve promotion. Never feed final-test examples or their paraphrases back into training while still calling that test held out.

## Accounting definitions

Keep three distinct measures:

1. **Provider charges:** zero for locally executed Ollama calls. This says nothing about electricity or hardware ownership cost.
2. **Measured inference time:** sum wall time spent inside each model invocation, including loads, reference/judge calls, retries, failed attempts with known duration, and corrections. Report routing overhead and client end-to-end latency separately. With serialized inference this is a useful compute proxy, not a measure of energy.
3. **Modeled local dollars:** optional `inference_seconds / 3600 * configured_device_hour_rate`. State whether the rate represents marginal electricity, amortization, or a rented device. This is a scenario estimate, not an invoice. Shared hardware and idle time require a separate attribution policy.

If modeling hypothetical cloud pricing later, store source/date/currency and input/output rates, use compatible tokenizers, and identify the result as counterfactual. Do not assign one provider's token prices directly to another model's token counts and describe the result as measured cloud spend.

For a paired benchmark of identical prompts:

```text
R = sum of routed answer + reference + judge + correction + retry inference seconds
B = sum of always-reference policy inference seconds under the same evaluation policy
inference_time_reduction_pct = 100 * (B - R) / B

routed_pass_rate = routed_outputs_passing / routed_outputs_evaluated
reference_pass_rate = reference_outputs_passing / reference_outputs_evaluated
quality_gap_percentage_points = 100 * (routed_pass_rate - reference_pass_rate)
verification_coverage = completed_quality_evaluations / successful_requests
```

Use paired evaluated prompts for the quality gap and disclose exclusions. Undefined denominator means null, not zero. Negative reduction is a valid outcome. Include both whole-benchmark and per-task figures, with bootstrap confidence intervals resampling prompt groups. A small test split cannot support strong statistical claims.

Keep online routing overhead separate from offline scoring expense. Benchmark-only evaluator calls are reported as evaluation overhead for both policies. If the deployment policy runs an online judge, its expense is included in `R` and the equivalent baseline policy's expense in `B`. A baseline that already uses the reference needs no redundant self-comparison; record the difference explicitly.

Any reuse of a reference answer avoids charging a call that did not occur, but record that reuse. Compute the counterfactual always-reference comparison from its actual measured baseline run, not by accidentally double-counting the routed run's audit calls. If either side has incomplete usage or timing, mark estimates incomplete and report known totals plus unknown-call counts.

## Benchmark protocol

1. Freeze task rubrics, thresholds, candidate/reference digests, generation settings, classifier, policy, dataset, and cost profile.
2. Prepare an independent, deduplicated final corpus of 500–1,000 prompts, separate from training/tuning. Start with 50 on limited hardware and disclose the smaller sample rather than duplicating prompts to inflate it.
3. Run paired policies: always-reference, static tier routing, and ML routing with the configured verification policy. Store policy-specific manifests.
4. Separate warm and cold runs and log model-swap/load overhead. Randomize policy ordering across prompt batches to reduce thermal/cache ordering effects. Repeat a smaller subset to assess timing variation.
5. Evaluate final returned answers with frozen rubrics. Report first-answer quality separately from quality after strict correction. Audit how often the reference itself fails.
6. Report request success/error/timeout rates, p50/p95 end-to-end latency, inference-time reduction, task pass rates, quality gap, escalation rate, verification coverage, queue completion delay, and unknown accounting.
7. Drain verification jobs before the final report or mark outstanding jobs and accounting incomplete. Save raw attempt metadata and a reproducible aggregate export.

Load testing is a separate experiment from quality benchmarking. Begin at concurrency one, increase only after resource checks, and test overload/backpressure deliberately. A 1,000-prompt run is not evidence of 1,000 concurrent-request capacity.

## Report template

Record hardware/runtime, prompt counts and exclusions, model digests, data/config/classifier versions, warm/cold policy, verification rate, independent evaluator, complete cost assumptions, metrics with uncertainty, and known limitations. Include a route breakdown and representative reviewed failures.

Portfolio wording after measurement: “Reduced measured local inference time by X% versus an always-[reference] policy on N held-out prompts, including online verification overhead; task pass rate A% versus B%.” Replace placeholders only with reproducible results. Use billed-cost wording only after a future paid-provider benchmark actually establishes it.
