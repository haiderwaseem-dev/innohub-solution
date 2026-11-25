# Campaign Comment Insights

A Python and SQLite pipeline for the WEFRA LIFE Innovation Hub case. It imports successive social-media exports, enriches products with openFDA reaction counts, classifies German and English comments with OpenAI, and publishes a local HTML report and CSV.

## Run it

Use Python 3.10 or later. Everything runs on the standard library. From this project directory, set `OPENAI_API_KEY` in your environment or create a local `.env` file containing `OPENAI_API_KEY=your-key`. The repository ignores that file. The default model is `gpt-4o-mini-2024-07-18`. Set `OPENAI_MODEL` to a compatible model if needed.

For a fresh run, process the deliveries in order.

```powershell
python main.py data/delivery_1
python main.py data/delivery_2
```

Open `output/index.html` in a browser. The report links to `output/classified_comments.csv`, which has the five fields requested in the brief. The database is `campaigns.sqlite3`. When importing a future delivery, pass its folder as the only positional argument. The first import requires the parent CSVs. A later folder may omit parent tables that are already loaded.

Use `--ingest-only` to build a preview without a model call. Use `--skip-fda` to use cached results without network access or `--refresh-fda` to fetch updated data. A standard run fetches missing openFDA results and caches successful queries. If a request fails, the pipeline reports the error and preserves existing data. Rerun the same command to resume labelling after an interruption. Successful model batches are already saved.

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

- The model receives only the comment ID and normalized text. The prompt is in `prompt.txt`. It prioritizes possible harm even if the comment praises the product, suggests another cause or avoids naming a symptom directly.
- The classifier validates IDs, allowed labels and data types. If either safety field signals a possible adverse effect, both the topic and flag are set accordingly. A changed normalized text invalidates its previous model label inside the import transaction. Updates only to metadata preserve the label.
- Pending and missing-text comments enter the review queue without contributing to the count of model-flagged side effects. The CSV excludes pending rows and explicitly describes the missing-text rows using `other`, `neutral` and `false` as placeholders. The report shows classification coverage and flags an incomplete run.
- OpenFDA aggregates `patient.reaction.reactionmeddrapt.exact` for reports matching `patient.drug.openfda.substance_name.exact`. Strip the strengths and search both diphenhydramine and diphenhydramine hydrochloride for the HCl label. The report shows the top ten terms, their counts and the FDA dataset date. Reports may list multiple drugs and reactions and cannot establish causation or incidence. [openFDA documentation](https://open.fda.gov/apis/drug/event/)

## Verification and bonus evaluation

Run `python -m unittest -v` to exercise both deliveries with a test double for OpenAI. The test verifies that edits invalidate old labels, replay makes zero further model requests, orphan comments survive, foreign keys hold and the CSV has the requested columns.

Run `python evaluate.py` after live classification to compare results against the supplied reference sample. It prints topic, sentiment and flag agreement, side-effect recall and the reason for each disagreement. It reports any edited or unavailable sample rows separately so they cannot distort the score.

With more time I would have a human reviewer label a larger sample enriched for ambiguous safety signals, add a separate recall-focused pass over model negatives, track adjudication decisions, and retain full version and model provenance. The brief prioritizes recall. Measuring it on more cases and reviewing borderline negatives would help quantify and reduce misses.
