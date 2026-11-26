# Bonus A · Check the AI

Gemini 3.1 Flash-Lite matched the reference topic, sentiment and safety flag on all 20 supplied comments. It caught all three reference safety cases and raised no flags on the 17 comments labelled negative for side effects.

| Measure | Result |
| --- | --- |
| Topic agreement | 20/20 |
| Sentiment agreement | 20/20 |
| Side-effect flag agreement | 20/20 |
| Safety recall | 3/3 |
| False negatives | 0 of 3 reference positives |
| False positives | 0 of 17 reference negatives |

## Method

I sent the comment texts from `data/reference/labelled_sample.csv` to Gemini in one request using the production prompt, structured schema, identifier redaction and response validation. Gemini received batch-local IDs and comment text. The reference labels stayed local until scoring. The run returned 20 valid predictions in one generation attempt. It saved predictions and metrics separately from the production database.

The earlier pilot used the current database text. Its strict comparison covered 19 of 20 rows because CM001235 had different wording and an added heart emoticon. Both versions express a complaint about greasiness and limited effect. Gemini assigned both the same labels. The benchmark used the reference version and scored all 20 rows.

## Error analysis

There were no observed mismatches in this sample. The hardest reference positive was CM001873, where the commenter praised the product, reported feeling sick afterward, and suggested pizza as the cause. Gemini flagged the possible side effect. The two other positives were intense burning after applying the cream and constipation after taking Gastrelle.

Three safety-positive examples provide limited evidence about recall. The next evaluation should use a larger, independently labelled sample with ambiguous symptom timing, negation, second-hand reports, symptoms returning as a product wears off, and edits that add a safety signal. I would report false negatives for each group and review disagreements with a human assessor.

## Reproduce

Run `python -m innohub.gemini_classifier benchmark` for a new inference run. If the predictions already exist, run `python -m innohub.gemini_classifier benchmark-report` to recalculate scores locally. The outputs are `output/gemini_benchmark.json` and `output/gemini_benchmark_evaluation.json`.
