# AI log

I used OpenAI Codex to inspect the exports, implement the Python pipeline, and write and run the verification checks. The application uses the OpenAI API for classification when configured. The repository tests use a model test double.

| What needed correction | How it was noticed and corrected |
| --- | --- |
| Codex first tried to read the brief with the system Python's `pypdf`. | The import raised `ModuleNotFoundError`. The bundled workspace Python had the dependency and could extract the brief. |
| A simple ID de-duplication rule would have discarded a real edit within a single delivery. | Comparing rows with repeated IDs found two different versions of CM000276 in delivery 2. The importer now resolves that pair by edit timestamp and the integration test checks that the newer text survives a replay. |
| A missing post could have been treated as an invalid comment under a mandatory foreign key. | The comments referenced source post IDs absent from either export. The database now retains the original ID with a nullable foreign key, and the test verifies that an orphan's audit trail survives classification and reporting. |
