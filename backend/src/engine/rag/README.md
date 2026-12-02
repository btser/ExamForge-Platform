# ExamForge RAG subsystem

This is a port of the existing digitizer hybrid retrieval implementation into
ExamForge's modular monolith. `source_provenance.json` records SHA-256 of the
source working-tree files read for this port, source Git HEAD and dirty status.
The source checkout was dirty; the recorded hashes bind the existing edits.
No corpus, weights, indexes, or source curriculum copies are included.

## Import contract

`rag.service.prepare_import(items, subject, grade)` is pure and validates stable
public IDs, complete parent references, and acyclic relationships. It accepts the
parser's `table_question`, `table_details.records`, `table_images` shape. It
returns draft ID, parent ID, query text, query hash, outcome and reason. Text and
math from document trees, MC/TF option statements and inherited parent context
are used; solutions, correctness flags and short-answer gold values are excluded.
Context parents and image-only drafts are not classified. Drafts with embedded
image references remain unresolved for visual-context review. There is no hard
draft-count limit. The classify endpoint accepts a full nonempty parent/child
snapshot with a separate 8 MiB UTF-8 payload limit; assembled queries retain their
50,000-character resource limit and 128-level parent-context depth guard.
These limits constrain query/tree complexity, not the number of drafts. Query hashes bind retrieval text, scope, parent
context and referenced image identity/fingerprints. Labels, gold answers,
solutions, complexity and presentation such as image widths are excluded.
The adapter does not read image file bytes.

`rag.service.classify_import(items, subject, grade, progress_callback=None)`
returns `{'suggestions': [...], 'cache_updates': {...}, 'counters': {...}}`.
Callback signature is `(completed, total)`. Optional keyword-only `cache` and
`run_token` support the upload session; callers without a cache retain standalone
classification behavior.
Results contain suggested curriculum path and canonical source evidence; they
never apply labels to the submitted items. Outcomes include suggested,
unresolved, unsupported_scope, context, skipped, disabled and error. Errors
expose exception type only. The service imports no ML dependencies until an
enabled, supported draft actually requires retrieval.

Supported scope: Toan, Vat Li, Hoa Hoc grades 10-12; Sinh Hoc grade 11. Visible
labels are read from the existing sibling `data.curriculum.DATA`. Biology grades
10/12 are excluded during index building, ingestion, lexical retrieval, vector
retrieval and service evidence validation.

## Configuration

Install the optional `requirements/rag.txt` separately from the base API group.
Configure the API's existing DB_NAME, DB_HOST, DB_PORT, DB_USER, DB_PASSWORD.
RAG_DATABASE_URL is optional; an explicit DSN must identify the same database,
host and port; a separately configured database role is allowed. Runtime validation never creates or migrates the database.

The API reuses a lazy connection pool per process (minimum 1, maximum 4).
`RAG_DB_POOL_MIN_SIZE`, `RAG_DB_POOL_MAX_SIZE`, `RAG_DB_POOL_TIMEOUT` (30 seconds)
and `RAG_DB_CONNECT_TIMEOUT` (10 seconds) configure its bounds and timeouts.
Shutdown closes the pool; standalone setup/indexing commands use direct connections.
An API restart interrupts active in-memory classification jobs; closing the browser
does not shut down the API.
For local Docker use `DB_HOST=127.0.0.1`; on cloud set the actual database host.

RAG_ENABLED defaults false. RAG_FORMULA_REWRITE, RAG_METHOD_REWRITE and RAG_RERANK
also default false; enabling these can invoke the preserved deployed Modal
helpers. RAG_MODEL defaults to `Qwen/Qwen3-Embedding-0.6B`; RAG_DEVICE defaults to
cpu. Query embeddings use a curriculum retrieval instruction; textbook embeddings
use plain text. Both use normalized 1024-dimensional vectors. Defaults limit
sequence length to 2048 tokens, query batch to 1 and document batch to 2 for CPU.
These are resource-conscious starting settings, not a measured quality optimum.
The API loads only cached files (`local_files_only=True`); downloading is explicit.
`RAG_MODEL_CACHE` defaults to `.runtime/rag/models`. Optional
`RAG_MODEL_REVISION` pins a Hugging Face commit for reproducible encoding.

RAG_CORPUS_DIR defaults to `.runtime/rag/corpus`; RAG_BM25_INDEX defaults to
`.runtime/rag/indexes/bm25s` under the ExamForge checkout. Runtime caches one
searcher lazily. A whole-batch lock protects shared model/filter/rewrite state;
each import resets subject, grade, book filters and prepared rewrites in finally.

## Provisioning

From the repository root, activate the project Python environment, then:

```powershell
python -m pip install -r requirements/rag.txt
$env:PYTHONPATH = (Resolve-Path backend/src).Path
python -m engine.rag.setup --download-model
```

Setup reads `api/.env`. Copy missing settings from `api/.env.example`; keep
`RAG_ENABLED=false` until the model, database and corpus/index are ready.
The download result includes the snapshot path whose final component is the
commit SHA; use that as `RAG_MODEL_REVISION` when pinning the model.

Use the existing ExamForge PostgreSQL database with pgvector installed on its
server. For a new local database only, the optional root `compose.yaml` provides
PostgreSQL 16 with pgvector:

```powershell
docker compose --env-file api/.env up -d db
```

This creates an empty database; the ordinary ExamForge schema/data still need
the project's normal initialization. It does not migrate an existing database
into Docker. If already using PostgreSQL, install pgvector there instead.
Once DB_* identifies the intended ExamForge database:

```powershell
python -m engine.rag.setup --migrate
python -m engine.rag.setup --check-db
```

`--migrate` explicitly applies additive RAG SQL, including `CREATE EXTENSION
vector`; the DB role needs the necessary privileges. `--check` (also the default)
checks installed dependencies and cached config/weight files without network or
DB access. `--check-db` adds read-only connection/extension checks. These checks
do not prove inference, tokenizer completeness, schema readiness or retrieval
quality. Exit code 1 means a requirement is missing or an action failed.

After changing model, revision or embedding policy, export the same DB_* and
RAG_* settings for the indexing commands below and re-embed all selected books
with `python -m engine.rag.vectorize --mode overwrite`. Existing embeddings are
not compatible merely because their dimensions match. Build BM25 if no matching
index exists; enable RAG only after both indexes match the corpus. Qwen's
classification quality has not yet been benchmarked against the previous model.

## Administrative tools

Run with `backend/src` on PYTHONPATH (or `backend/src/engine` for legacy top-level
rag imports):

- `python -m engine.rag.build_bm25s --help`
- `python -m engine.rag.vectorize --help`
- `python -m engine.rag.search --help`
- `python -m engine.rag.batch_search --help`

Indexing and ingestion are explicit administrative operations. Vectorization
uses append by default; overwrite requires explicit `--mode overwrite`. The
migrations in `migrations/` install the `rag` schema, vector search function and
embedding profile metadata in the existing database. Apply them explicitly with
`python -m engine.rag.setup --migrate`; they never run at API startup or ingestion. It does not drop legacy
columns/functions. `PgVectorStore.initialize(admin=True)` is an explicit
administrative alternative; default initialize calls are blocked.

Syntax and disabled-service smoke checks were run locally. Live database
retrieval, corpus/index build, model inference, Modal execution and semantic
retrieval quality have not been validated by this port.

## Corpus readiness and publication

Both builders compute a shared `corpus_version` (section identity, SHA-256 of
text and canonical curriculum metadata) and curriculum checksum. BM25 stages a
new index before directory replacement; vector ingestion prepares embeddings
before publishing all selected books and `rag.book_manifest` in one transaction.
Append rejects an existing book with unregistered or different model metadata.
The migration includes this per-book model/dimension manifest table.

Before retrieval, a read-only readiness check compares the BM25 published
manifest, loaded lexical corpus, vector rows and per-book manifests. Stale or
mismatched corpus, curriculum or model identity blocks retrieval. Cached
searchers are invalidated when the corpus version changes. Image fingerprints
are included in query hashes when provided; the service does not read arbitrary
payload file paths. A post-job readiness check rejects suggestions if publication changed the
corpus during an active job, with `corpus_changed`. This rejects detected changes;
it does not pin queries to an immutable multi-version database snapshot.

Additional profiles: RAG_REWRITE_APP/MODEL/CLASS, RAG_RERANK_APP/MODEL/CLASS,
RAG_RERANK_QUERY_MODE, RAG_TOP_K, RAG_CANDIDATE_K, RAG_RRF_K, RAG_RERANK_K.
RAG_MODAL_WARMUP defaults false. Enabled rewrite batches prepare their query
views before retrieval and release the rewrite worker; remote worker release
is also attempted during final job cleanup.


BM25 builders acquire an exclusive `.writer.lock` next to the output directory
before reading existing append state and creating/publishing staging files.
Concurrent builds fail clearly rather than deleting each other's staging/backup.
A process crash can leave the lock file behind; inspect its recorded PID and
confirm no builder is active before removing that lock manually. Prefer building
a new version directory and switching configuration outside active imports.

Standalone indexing commands require DB_* to be exported into their process;
the API bootstrap and setup tool load api/.env. Set RAG_BM25_INDEX to the intended version
path for both the builder and API. Corpus consistency is checked before and after
an import run; results are rejected if publication changes the corpus during it.
This is change detection, not an immutable multi-version PostgreSQL snapshot.

## On-demand preview classification and incremental reuse

The upload preview has a primary `Phân loại` button below the common metadata.
It uses the currently selected subject/grade and edited draft contents, and fills
valid chapter/lesson dropdowns directly. No progress counters or suggestion
badges are displayed. Client revisions track question and scope edits; reused
results preserve manual labels, and late results cannot overwrite newer edits.
Difficulty is neither classified nor part of the incremental retrieval key.

Successful parsing leaves enabled RAG jobs `idle`; it never starts retrieval.
Only `POST /upload/job/{id}/classify` schedules the full edited preview and scope,
returning 202 and a fresh run token. Poll GET for the matching token. Parse state
and preview remain independent from retrieval, so manual editing/saving works
without completing RAG.

The backend computes query hashes from the complete parent/child snapshot and
combines each with a read-only pipeline fingerprint. This binds corpus and index
manifest, canonical curriculum, query/hash and label logic, embedding profile,
actual local cached model snapshot/blob identities, retrieval settings and
rewrite/rerank configurations. Unknown weight identity disables cache reuse.
Cache hits have `reused=true` and preserve `source_run_token`; current publication
also includes `run_token`. Only cache misses call embedding/retrieval or prepare
rewrite queries. All-hit runs perform version checks but load no searcher and
warm no model/remote worker. Errors and unresolved results are retried; context
parents/visual-only entries are filtered before model loading.

Successful suggestions become cache updates only after readiness and a matching
post-run fingerprint. The router publishes results and updates atomically only
while the run token is current. Superseded/deleted/confirmed sessions cannot
publish results or cache writes. A new run clears the published suggestion list,
not the prior cache. The per-job RAM cache is bounded by 8 MiB serialized UTF-8
bytes with oldest-entry eviction; eviction affects reuse only, never preview
questions or labels. Cache and preview are removed together on save, cancel or
expiry, and do not survive restart. Counters are internal response/test data;
they are not classification confidence or semantic quality measurements.
