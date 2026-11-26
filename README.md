# Campaign Comment Insights

A Python and SQLite pipeline for the WEFRA LIFE Innovation Hub case. The fictional German and English comments came from the two CSV deliveries supplied in the case archive. The project imports those exports, enriches ingredients with openFDA reaction counts, and uses Gemini for new or changed comment text. The delivered dataset retains its previously verified Codex labels.

## Project layout

| Location | Contents |
| --- | --- |
| `main.py` | Entry point for processing one delivery. |
| `innohub/` | Python implementation for ingestion, classification, enrichment, reporting and the watcher. |
| `innohub/sql/`, `innohub/prompts/`, `innohub/templates/` | Database schemas, the classification prompt and the dashboard template. |
| `data/delivery_1/`, `data/delivery_2/` | Original CSV deliveries. |
| `data/reference/`, `data/checkpoints/` | Labelled evaluation sample, saved classifications and the openFDA snapshot. |
| `docs/` | [AI log](docs/AI_LOG.md) and [Bonus A evaluation](docs/BONUS_A.md). |
| `tests/` | Automated pipeline tests. |
| `docker/`, `compose.yaml` | Worker build files and the runnable Compose configuration. |
| `incoming/`, `storage/` | Local runtime folders for new deliveries and the SQLite database. |
| `output/`, `docker-output/` | Generated dashboards, CSVs and evaluation results. |

## Run it

Use Python 3.10 or later. Install the [Google Gen AI SDK](https://googleapis.github.io/python-genai/) with `python -m pip install -r requirements.txt`. Set `GEMINI_API_KEY` in the ignored project-local `.env`. Optionally set `GEMINI_MODEL` there. The default is `gemini-3.1-flash-lite`. Use a project with free-tier access and billing disabled. The pipeline does not modify billing.

To rebuild the delivered results from their saved label checkpoint, run the following.

For a fresh run, process the deliveries in order.

```powershell
python main.py data/delivery_1 --ingest-only
python main.py data/delivery_2 --ingest-only
python -m innohub.direct_labels save data/checkpoints/direct_labels.json
python -m innohub.research
```

Open `output/index.html` for the review queue and openFDA comparison, or `output/research_results.html` for charts and evaluation. The local SQLite database is `storage/campaigns.sqlite3`. The five-field case export is `output/classified_comments.csv`. The enriched export `output/classified_comments_full.csv` adds original and normalized comment text, source and linked post IDs, campaign and product IDs and names, platform, author, timestamps and likes. Original text is resolved from the source CSVs under `data/`. The concise report is `output/research_report.md`.

Pass a future delivery folder to `main.py`. A later folder may omit parent tables already loaded. Use `--skip-fda` for cached results or `--refresh-fda` to fetch updated results. A standard run fetches missing openFDA results and caches successful queries. A failed request preserves existing data. The earlier API-based implementation is saved on the local `backup/openai-api` branch.

Run `python -m innohub.gemini_classifier check` for a model lookup and `python -m innohub.gemini_classifier pilot` for a separate 20-comment run. The pilot writes its labels and reference comparison to `output/` without replacing the database labels. Use [AI Studio rate limits](https://aistudio.google.com/rate-limit) to check your project's quota and current usage. The model lookup checks access and does not expose the project's quota balance.

The verified run used one model lookup and two generation attempts to return 20 valid pilot labels. The pilot matched all three labels for 19 comparable reference comments and flagged all three reference safety cases. The other sample comment had been edited after reference labelling. Delivery 1 and both delivery 2 replays made zero generation calls because all 3,417 usable comments had valid saved labels. Use `python -m innohub.gemini_classifier pilot-report` to regenerate pilot metrics from the saved responses without an API call.

On a normal delivery run the classifier sends up to 20 pending comments per generation request, pacing requests at five per minute by default. Adjust with `--gemini-rpm` to match the project's limits. Temporary errors get bounded exponential retries with quota delays respected. Daily quota errors stop the run, and each validated batch is committed before the next request. Rerun the same delivery after quota resets to resume. The printed summary counts generation attempts, saved labels, comments in a failed batch, and pending comments. Existing labels are reused on unchanged text.

The case brief describes these exports as fictional and specifically lists Gemini's free tier as an acceptable option. The integration sends batch-local identifiers and text with handles, URLs, emails and international phone patterns redacted. It omits database IDs, author metadata and campaign metadata. Review future datasets for additional identifying details and confirm their cloud-processing permissions separately. [Gemini API terms](https://ai.google.dev/gemini-api/terms)

## Database

```mermaid
erDiagram
    PRODUCTS ||--o{ CAMPAIGNS : runs
    CAMPAIGNS ||--o{ POSTS : includes
    POSTS o|--o{ COMMENTS : receives
    COMMENTS ||--o| CLASSIFICATIONS : has
    FDA_QUERIES ||--o{ FDA_REACTIONS : returns
```

Each campaign, post and comment has its source ID as the primary key. SQLite enforces the parent relationships. Reports associate products with cached FDA queries by the normalized ingredient name. Multiple products can reuse one ingredient query.

## Cleaning decisions

| Finding | Handling |
| --- | --- |
| Delivery 1 has 75 redundant comment rows, one duplicate campaign and one duplicate post. Delivery 2 has 11 repeated comment IDs, including one original-and-edit pair. | Collapse identical normalized rows and prefer the newest edit. Reject conflicting versions with equal priority within one file. An older snapshot cannot overwrite a stored edit. |
| Campaign C07 points to `P1`. | Normalize one-digit product IDs to the supplied two-digit form, so it links to `P01`. |
| Dates include ISO, German and US formats, plus Unix seconds. | Parse explicitly and store ISO strings. Preserve the wall-clock value of timestamps without a zone. Convert explicit offsets and Unix timestamps to UTC before storing. The export gives no zone for naive times. |
| Platform names differ by case and aliases such as `IG`, `FB` and `YT`. | Normalize known names. Preserve unknown platform labels. |
| Some budgets and impressions use dots as thousands separators. Some impressions are blank. | Parse grouped numbers as integers. Preserve missing numeric values as SQL NULL. |
| Text contains HTML entities, mixed whitespace and placeholders. | Decode entities, normalize Unicode and whitespace, and treat empty text, `NULL` and `n/a` as missing. Preserve emojis, accents, hashtags and substantive wording. |

**What happened to comments with missing posts?** The database preserves the original post ID and uses NULL for the foreign key. The model can still classify their text. The review queue shows the source post ID even when campaign and product are unknown. These comments stay outside attributed campaign and product counts. Each import automatically links them if the source post arrives later.

After both deliveries, the database contains 3 products, 10 campaigns, 86 posts and 3,464 comments. Of these comments, 29 lack a matching post and 47 lack usable text. The 434 new IDs and 30 edits in delivery 2 are merged by primary key. The integration test records 459 model-eligible new or changed comments for delivery 2 after the first is classified.

## Classification and review

- Codex in this conversation read and judged the existing comments directly. A more specific model identity was unavailable. Gemini uses the same criteria in `innohub/prompts/classification.txt` and must return exactly one valid structured label per batch-local input ID. Both workflows prioritize possible harm even if the comment praises the product, suggests another cause or avoids naming a symptom directly.
- `python -m innohub.direct_labels batch output/batch.csv --limit 75` retrieves pending texts. Read each full text and record a JSON array of rows in the shape `[comment_id, exact_text, topic, sentiment, side_effect_flag, reason]` using JSON Booleans. Save each reviewed batch with `python -m innohub.direct_labels save output/batch-labels.json`, then retrieve the next batch. Identical normalized text shares a label. The review also used compact displays for highly repetitive variants, showing individual discourse prefixes and endings alongside the shared wording. All symptom details and substantive edits remained visible. Some grouped checkpoints covered more than 100 linked IDs. Codex chose the labels and reasons. Python verified source text, labels and Booleans, then wrote each batch transactionally.
- A changed normalized text invalidates its previous model label inside the import transaction. Updates only to metadata preserve the label. The case checkpoint in `data/checkpoints/direct_labels.json` represents the supplied final versions. For new deliveries, use the pending-text workflow above.
- Pending and missing-text comments enter the review queue without contributing to the count of model-flagged side effects. The CSV excludes pending rows and explicitly describes the missing-text rows using `other`, `neutral` and `false` as placeholders. The report shows classification coverage and flags an incomplete run.
- OpenFDA aggregates `patient.reaction.reactionmeddrapt.exact` for reports matching `patient.drug.openfda.substance_name.exact`. Strip the strengths and search both diphenhydramine and diphenhydramine hydrochloride for the HCl label. The report shows the top ten terms, their counts and the FDA dataset date. Reports may list multiple drugs and reactions and cannot establish causation or incidence. [openFDA documentation](https://open.fda.gov/apis/drug/event/)

## Bonus B · Watch for new deliveries

Run `python -m innohub.watcher incoming` from the project folder and leave it running. It uses the same database and outputs as `main.py`. On a fresh checkout, add `--bootstrap-case` to restore both supplied deliveries, the saved labels and the cached openFDA counts before watching.

Copy each complete delivery to a staging folder, then move the folder into `incoming/` on the same filesystem. The watcher scans every five seconds and waits until two consecutive scans see the same CSV contents. It records a successful folder and content fingerprint in the database. A restart skips completed folders and resumes any interrupted ones. If processing fails, the watcher retries after five minutes. Successful Gemini batches are already checkpointed. Use one watcher per database.

```powershell
python -m innohub.watcher incoming --bootstrap-case
```

I chose a polling watcher so the same command works on Windows and against a Docker bind mount without a separate automation service.

## Bonus C · Docker Compose with PostgreSQL

From the project folder, run `docker compose up` with Docker Engine and the Compose plugin available. Open [the local dashboard](http://127.0.0.1:8000). The worker bootstraps PostgreSQL 18 with the case data, saved classifications and openFDA snapshot. It then watches `incoming/` and publishes the dashboard and five-column CSV to `docker-output/`. The PostgreSQL named volume stores records and watcher receipts between restarts. The database is reachable only on the Compose network. Use `docker compose down` to stop the stack and keep its records.

Compose reads `GEMINI_API_KEY` and optional `GEMINI_MODEL` from the project `.env` for future unclassified text. The included case can start from its saved data without Gemini calls. You can set `POSTGRES_PASSWORD` before first startup to override the local demo password.

The worker, PostgreSQL schema, dataset bootstrap, watcher and report generation were tested against PostgreSQL 18. The Docker Compose stack was also verified on Windows after Docker Desktop was installed. All three services started, the dashboard returned HTTP 200, and the PostgreSQL container held 3,464 comments, 3,417 classifications and 30 openFDA reaction records.

## Verification and bonus evaluation

[Bonus A report](docs/BONUS_A.md) records the separate Gemini benchmark on all 20 reference texts, with agreement by field, safety errors and sample limitations.

Run `python -m unittest -v` to verify direct-label import, stale-text rejection, delivery replay, Gemini response validation and checkpointing. Run `python -m innohub.research` to validate completeness, reason length, allowed labels, Boolean flags, text digests and SQLite integrity, and reconcile all report counts. The full CSV and research statistics cover 3,417 usable comments.

Run `python -m innohub.evaluate` to compare with the supplied reference sample. It prints agreement, side-effect recall and reasons for any disagreements. One of the 20 sample comments was edited in delivery 2 and is excluded from the comparison. The labelled file was present in the workspace, so the comparison is descriptive. Direct labels may vary on another run, especially for ambiguous sarcasm or missing context.

With more time I would have a human reviewer label a larger sample enriched for ambiguous safety signals, add a separate recall-focused pass over model negatives, track adjudication decisions, and retain full version and model provenance. The brief prioritizes recall. Measuring it on more cases and reviewing borderline negatives would help quantify and reduce misses.
