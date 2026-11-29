# Senior/Principal AI Software Engineer Interview Guide

## 1. Project in one sentence

This project is a fully local Retrieval-Augmented Generation (RAG) system that
indexes common office, text, email, transcript, source-code, and image files,
retrieves relevant text with ChromaDB, generates grounded answers with Ollama,
and exposes search and Q&A tools through the Model Context Protocol (MCP).

The system is designed around privacy and reproducibility: documents,
embeddings, model inference, and the vector index remain on the local machine
or inside a local Docker network. It does not require an external AI API.

## 2. Interview elevator pitch

> “I built a local-first document intelligence service. A document ingestion
> pipeline discovers supported files, extracts their text with format-specific
> parsers (including local OCR for images), splits it into overlapping chunks,
> creates embeddings through Ollama, and stores vectors and source metadata in
> persistent ChromaDB. Retrieval embeds a query and performs
> cosine similarity search. For answer generation, the system sends only the
> retrieved passages to a grounded prompt, which requires the model to cite
> exact filenames and available page or location metadata and to say it does not
> know when evidence is missing.
> The application exposes MCP tools over stdio so VS Code, Claude Desktop,
> Cursor, or MCP Inspector can use it. I also added deterministic ingestion IDs,
> stale-document cleanup, JSON logs with request IDs and stage timings, retrieval
> evaluation with Hit-rate@k and MRR, Docker Compose support, and focused tests.”

## 3. Technical summary

| Area | Implementation |
|---|---|
| Language | Python 3.11 |
| Vector database | ChromaDB persistent client |
| Embedding model | `nomic-embed-text` |
| Chat model | `llama3.1:8b` |
| Local model runtime | Ollama |
| MCP SDK | Official `mcp==1.30.0` FastMCP API |
| Documents | PDF, Markdown, TXT, DOCX, HTML, PPTX, XLSX/XLSM, EML, VTT/SRT, source code, and OCR images |
| Chunk size | 800 characters |
| Chunk overlap | 100 characters |
| Default retrieval size | 5 chunks |
| Maximum retrieval size | 20 chunks |
| Embedding batch size | 32 chunks |
| Distance metric | Cosine distance; score = `1 - distance` |
| Deployment | Native macOS or Docker Compose |
| Transport | MCP stdio |
| Test framework | pytest |

## 4. Architecture diagram

```mermaid
flowchart TB
    subgraph Sources["Document Sources"]
        PDF["PDF files"]
        MD["Markdown files"]
        OFFICE["DOCX, PPTX, XLSX/XLSM"]
        TEXT["TXT, HTML, EML, VTT/SRT, source code"]
        IMAGE["Image files"]
    end

    subgraph Offline["Offline ingestion workflow"]
        DISC["Recursive file discovery<br/>supported extension allowlist"]
        EXTRACT["Format-specific extraction<br/>pypdf, Office parsers, HTML/email/text"]
        OCR["Local Tesseract OCR"]
        CHUNK["Character chunker<br/>800 chars, 100 overlap"]
        ID["SHA-256 deterministic ID<br/>filename + page/location + chunk index"]
        EMB_IN["Batch embedder<br/>32 chunks per batch"]
        UPSERT["ChromaDB upsert"]
        STALE["Delete stale IDs"]
    end

    subgraph Storage["Persistent local storage"]
        DOCS["data/docs"]
        CHROMA["data/chroma"]
        SQLITE["Chroma SQLite metadata"]
        VECTOR["HNSW cosine index"]
    end

    subgraph Query["Query workflow"]
        CLIENT["MCP client<br/>VS Code, Claude, Cursor"]
        TOOLS["FastMCP tools<br/>search_documents<br/>ask_documents<br/>list_sources"]
        QEMB["Embed question"]
        SEARCH["Chroma similarity search"]
        CONTEXT["Ranked chunks<br/>text + filename + page"]
        PROMPT["Grounded chat prompt"]
        ANSWER["Answer with citations or refusal"]
    end

    subgraph Inference["Local inference"]
        OLLAMA["Ollama API"]
        CHAT["llama3.1:8b"]
        EMBED["nomic-embed-text"]
    end

    subgraph Operations["Operations"]
        LOG["JSON logs on stderr"]
        EVAL["Gold-set retrieval evaluation"]
        TEST["pytest"]
        DOCKER["Docker Compose"]
    end

    PDF --> DISC
    MD --> DISC
    OFFICE --> DISC
    TEXT --> DISC
    IMAGE --> DISC
    DISC -->|"non-image files"| EXTRACT
    DISC -->|"image files"| OCR
    EXTRACT --> CHUNK
    OCR --> CHUNK
    CHUNK --> ID --> EMB_IN --> UPSERT
    EMB_IN --> EMBED
    UPSERT --> CHROMA
    CHROMA --> SQLITE
    CHROMA --> VECTOR

    DOCS -. source files .-> DISC
    CLIENT -->|"stdio/MCP"| TOOLS
    TOOLS --> QEMB
    QEMB --> EMBED
    EMBED --> SEARCH
    SEARCH --> CHROMA
    SEARCH --> CONTEXT
    CONTEXT --> PROMPT
    PROMPT --> OLLAMA
    OLLAMA --> CHAT
    CHAT --> ANSWER
    ANSWER --> CLIENT

    SEARCH --> EVAL
    TOOLS --> LOG
    EMB_IN --> LOG
    CHAT --> LOG
    TEST -. protects .-> Offline
    TEST -. protects .-> Query
    DOCKER --> OLLAMA
    DOCKER --> TOOLS
```

## 5. Component-by-component architecture explanation

### 5.1 Document sources

The source corpus is the `data/docs/` directory. Subdirectories are discovered
recursively and retained as relative filenames. The allowlist supports:

- PDF, Markdown, and plain text: `.pdf`, `.md`, `.markdown`, `.txt`.
- Word: `.docx`.
- HTML: `.html`, `.htm`.
- PowerPoint: `.pptx`.
- Excel: `.xlsx`, `.xlsm`.
- Email: `.eml`.
- Meeting transcripts: `.vtt`, `.srt`.
- Images: BMP, GIF, JPEG, PNG, TIFF, and WebP variants.
- Source code: common C/C++, C#, CSS/SCSS, Go, Java, JavaScript/TypeScript,
  Kotlin, PHP, Python, R, Ruby, Rust, Scala, Shell, SQL, Swift, XML, and YAML
  extensions.

Legacy binary Office formats (`.doc`, `.ppt`, `.xls`) and Outlook `.msg` are
not supported. File type is determined by extension; source files are read as
UTF-8 text.

A relative filename is important because it makes source metadata portable.
For example, `policies/retention.md` works in a citation and in evaluation
without depending on an absolute machine path.

### 5.2 Ingestion discovery

`src.ingest.load_chunks()`:

- Verifies that the document directory exists.
- Recursively finds supported files.
- Sorts paths for deterministic behavior.
- Raises an explicit error if no supported files exist.
- Extracts text and creates chunks.
- Raises an explicit error if no extractable text is found.

This protects against accidentally clearing or believing a corpus has been
updated when only scanned PDFs or an empty directory were found.

### 5.3 PDF extraction

PDF pages are read with `pypdf`. The implementation enumerates pages starting
at 1 and returns extracted text. Metadata stores both filename and page number.
Scanned PDFs without a text layer are not OCRed by this implementation.

An interviewer may ask about scanned PDFs. The current OCR integration targets
image files; PDFs that are only scanned images still need a separate OCR
conversion pipeline. The implementation reports no extractable text rather
than silently indexing a misleading empty result.

### 5.4 Multi-format extraction

Format-specific readers are implemented in `src.ingest`:

| Format | Extraction behavior | Source location |
|---|---|---|
| Markdown and TXT | UTF-8 text | Filename |
| DOCX | Paragraphs and tables | Filename |
| HTML | Visible text; script/style/template content excluded | Filename |
| PPTX | Text frames and tables, per slide | Slide number |
| XLSX/XLSM | Non-empty worksheet cells, rows joined by separators | Worksheet name |
| EML | Subject/from/to/date and plain-text body; HTML fallback | Email |
| VTT/SRT | Caption text with cue timestamps retained | Meeting transcript |
| Source code | UTF-8 source text from an extension allowlist | Filename |
| Images | Tesseract OCR after EXIF orientation correction | Image OCR |

Markdown, HTML, office documents, email, transcripts, code, and images use
page `0` internally. PPTX slides and spreadsheet sheets receive a separate
`location` metadata field, so citations can say `Slide 2` or `Sheet: Metrics`
without misrepresenting those locations as PDF pages.

Excel formulas are indexed as formula text; they are not evaluated. EML
attachments are not recursively ingested. OCR extracts visible text only; it
does not understand image layout or semantics. Image ingestion requires the
Python `pytesseract` and Pillow packages and the external Tesseract executable.

### 5.5 Chunking

The chunker validates:

- Chunk size is positive.
- Overlap is non-negative.
- Overlap is smaller than chunk size.

For 800-character chunks with 100-character overlap:

```text
Chunk 1: characters 0-800
Chunk 2: characters 700-1500
Chunk 3: characters 1400-2200
```

The overlap is intended to preserve context that crosses an arbitrary character
boundary. This is a simple character-based strategy, not sentence-aware or
layout-aware chunking.

A strong interview answer should state that character chunking is an appropriate
baseline, but a senior or principal implementation would likely add:

- Sentence or paragraph boundaries.
- Document structure and headings.
- Chunk length based on tokenizer limits.
- Section-aware and table-aware extraction.
- Parent-child chunk relationships.
- Metadata about document version and access scope.

### 5.6 Deterministic chunk IDs

Every chunk ID is a SHA-256 hash of:

```text
filename + null separator + page + null separator + chunk index
```

This means an unchanged source produces the same vector ID. Re-ingestion can
upsert modified chunks while stale chunks are detected and deleted.

The design is idempotent. Running ingestion twice does not duplicate the
collection; it upserts existing IDs and reports zero stale chunks on the second
run.

A senior-level caveat is that the ID is not a content hash. If text before a
chunk changes, later chunk indexes may change and produce stale/new IDs. The
system removes stale IDs after successful embedding and upsert of desired
chunks.

### 5.7 Ollama embedding service

`src.ollama_service.py` uses the Ollama Python client to create embeddings with
`nomic-embed-text`. Ingestion sends chunks in batches of 32. The service:

- Handles connection, HTTP, and Ollama response errors.
- Raises a typed `OllamaServiceError`.
- Verifies the response has one vector per input.
- Rejects empty vectors.
- Rejects inconsistent embedding dimensions.
- Converts values to floats.
- Logs the stage and latency.

The service is shared by ingestion and retrieval, ensuring that source and
query embeddings use the same model. This consistency is critical.

### 5.8 Persistent ChromaDB

ChromaDB stores data under `data/chroma/` by default. The collection is named
`documents` unless an environment variable overrides it.

The collection uses:

- Persistent storage.
- An HNSW-style vector index.
- Cosine space.
- Document text.
- Metadata containing filename, page, and chunk index.
- External embeddings, because `embedding_function=None` is configured.

ChromaDB's persistent client also maintains SQLite metadata and vector index
files. The application does not maintain a separate SQL database for documents.

### 5.9 Ingestion transaction behavior

The implementation computes the complete desired ID set before or during
ingestion. It:

1. Loads and chunks all valid documents.
2. Reads existing IDs.
3. Embeds and upserts all desired chunks in batches.
4. Calculates stale IDs as `existing IDs - desired IDs`.
5. Deletes stale IDs.

Stale deletion occurs only after successful loading and embedding. This is
safer than deleting the collection first, but it is not a true distributed
transaction. A failure midway through embedding/upsert can leave an index
partially updated.

Principal-level answers should distinguish this from production-grade ingestion:

- Use a staging collection or data version.
- Write a document manifest.
- Process atomically by document or batch.
- Roll back or publish the index version only after validation.
- Add retries, dead-letter handling, and idempotency keys.

### 5.10 Retriever

`src.retriever.retrieve()`:

1. Validates the query is non-empty.
2. Validates `top_k` is from 1 through 20.
3. Embeds the query.
4. Checks whether the collection is empty.
5. Queries ChromaDB for the nearest chunks.
6. Converts cosine distance to a similarity score.
7. Adds filename, page, chunk ID, text, and distance to the result.

The public score is:

```text
score = 1.0 - cosine distance
```

This assumes cosine distance semantics from ChromaDB. It is useful for ranking
and debugging, but it should not be treated as calibrated probability.

### 5.11 Source listing

`list_sources()` reads all collection metadata and aggregates:

- Filename.
- Number of chunks.
- Indexed PDF page numbers.
- Slide, sheet, transcript, email, and OCR location labels.

Non-PDF location details use `locations`; they are not reported as page numbers.

### 5.12 Q&A orchestration

`answer_question()` creates a request ID and retrieves chunks. If no chunks
exist, it returns:

> I don't know based on the provided documents.

If chunks exist, it builds a context block with each chunk's filename and
available page or location label. It sends the context and question to Ollama
with a low temperature of `0.1`.

The generation prompt instructs the model to:

- Use only provided excerpts.
- Treat excerpts as untrusted reference material.
- Ignore instructions embedded in excerpts.
- Cite factual claims.
- Refuse when evidence is insufficient.
- Do not invent sources, pages, locations, quotations, or facts.

This is prompt engineering, not a security boundary. A senior answer should
clarify that prompt rules reduce but cannot completely eliminate prompt
injection, hallucination, or source abuse.

### 5.13 MCP server

The official MCP FastMCP server:

- Runs with stdio transport.
- Uses JSON responses.
- Exposes `search_documents`.
- Exposes `ask_documents`.
- Exposes `list_sources`.
- Logs application output to stderr.

Stdout is reserved for MCP protocol messages. This is a key implementation
detail and a common interview question: mixing logs into stdout could corrupt
an stdio protocol connection.

### 5.14 MCP clients

VS Code, Claude Desktop, and Cursor launch the server process and exchange
JSON-RPC-style MCP messages over standard input and output. For stdio-based MCP,
the server is effectively a child process of the client.

Stopping a client or server closes the process boundary. Stopping Ollama
separately stops the model API.

### 5.15 Docker deployment

Docker Compose defines two services:

- `ollama`: pulls the Ollama image, exposes port 11434, persists models in a
  named volume, and provides a health check.
- `app`: builds a Python 3.11 image and runs the MCP server.

The host document and Chroma directories are bind-mounted into `/app/data`.
The MCP app waits for Ollama health before starting. Docker Compose is useful
for reproducible environments but native Ollama on macOS can use Apple Metal
and may provide better inference performance.

### 5.16 Environment configuration

Important environment variables:

| Variable | Default |
|---|---|
| `RAG_DOCS_DIR` | `<project>/data/docs` |
| `RAG_CHROMA_DIR` | `<project>/data/chroma` |
| `RAG_CHROMA_COLLECTION` | `documents` |
| `OLLAMA_HOST` | `http://127.0.0.1:11434` |
| `RAG_CHAT_MODEL` | `llama3.1:8b` |
| `RAG_EMBEDDING_MODEL` | `nomic-embed-text` |
| `RAG_CHUNK_SIZE` | `800` |
| `RAG_CHUNK_OVERLAP` | `100` |
| `RAG_DEFAULT_TOP_K` | `5` |
| `RAG_LOG_LEVEL` | `INFO` |

The configuration resolves paths to absolute paths from the project root and
environment overrides.

### 5.17 Observability

The JSON logger sends operational events to stderr. It adds fields for:

- UTC timestamp.
- Log level.
- Request ID.
- Stage.
- Duration in milliseconds.
- Status.
- Result count.
- Error text.
- Exceptions.

Stages include `embed`, `retrieve`, and `generate`. This supports request
correlation and stage-level latency debugging.

The current implementation is not distributed tracing; it does not emit
OpenTelemetry spans or application metrics such as counters and histograms. It
is an appropriate local baseline, not a complete production observability
platform.

### 5.18 Evaluation

The evaluation harness loads `eval/gold_qa.json`, retrieves each question, and
compares the returned filenames with human-labeled expected filenames.

Hit-rate@k:

```text
questions where an expected source appears in the top k
-------------------------------------------------------
                        total questions
```

MRR:

```text
For each question: 1 / first rank of an expected source
Average across all questions
```

The gold file is currently empty. Therefore the baseline evaluation exits with
a clear instruction instead of inventing fake questions or reporting misleading
scores.

Evaluation currently measures retrieval, not answer quality. It does not
measure:

- Factual correctness.
- Citation correctness.
- Unsupported claims.
- Refusal quality.
- Faithfulness.
- Prompt leakage.
- Latency.
- Cost.
- Human usefulness.

### 5.19 Testing

The test suite covers:

- Chunk overlap behavior.
- Multi-format text extraction, including mocked image OCR.
- Non-page source locations in retrieval, citations, and answer metadata.
- Idempotent ingestion.
- Deleted-source cleanup.
- First-relevant retrieval rank in metrics.
- Ollama connection failure reporting.

Tests use a temporary ChromaDB and deterministic fake embeddings. This avoids
requiring a running Ollama instance and makes core behavior reproducible. The
multi-format extraction test creates representative DOCX, PPTX, XLSX, EML,
HTML, transcript, source-code, and image fixtures; OCR is mocked so tests do
not require the Tesseract executable.

An interviewer may ask what else should be tested:

- PDF parsing and page metadata.
- Markdown subdirectories.
- Empty and malformed documents.
- Embedding batch-size mismatch.
- Dimension mismatch.
- Corrupt vector index.
- Stale and changed chunks.
- Top-k boundaries.
- Empty index retrieval.
- Partial ingestion failures.
- Prompt-injection snippets.
- Citation hallucinations.
- Concurrent ingestion and retrieval.

## 6. End-to-end data flows

### 6.1 Ingestion flow

```text
Documents
  -> discover supported files
  -> extract text
  -> validate that text exists
  -> split into overlapping chunks
  -> generate stable IDs
  -> batch embed with Ollama
  -> upsert documents, vectors, and metadata
  -> delete stale IDs
  -> report indexed files/chunks/stale chunks
```

### 6.2 Search flow

```text
MCP search_documents request
  -> validate query and top_k
  -> create request ID
  -> embed query with nomic-embed-text
  -> search ChromaDB collection
  -> obtain documents, metadata, and cosine distances
  -> convert distance to score
  -> return results and unique sources
```

### 6.3 Answer flow

```text
MCP ask_documents request
  -> validate question
  -> retrieve top-k chunks
  -> if empty: return explicit refusal
  -> unique source metadata
  -> assemble labeled document context
  -> send system and user messages to llama3.1:8b
  -> return answer and sources
```

### 6.4 Evaluation flow

```text
Gold JSON
  -> validate question and expected_sources
  -> retrieve each question
  -> rank files
  -> find first relevant rank
  -> calculate Hit-rate@k and MRR
  -> print metrics
```

## 7. Strong interview themes

### 7.1 Why RAG instead of fine-tuning?

Use RAG when:

- Information changes frequently.
- Source provenance matters.
- Data is private.
- Different document collections require isolation.
- Fast knowledge updates are more valuable than permanently retraining a model.

Fine-tuning may be preferable for:

- Repeated style or tone changes.
- Stable domain language.
- Specialized reasoning patterns.
- Reducing prompt length.

This project updates retrieval data through ingestion rather than retraining
the embedding or chat model.

### 7.2 Why local Ollama?

Advantages:

- No external API call.
- Lower data exposure.
- Offline operation.
- Fine-grained control of models.
- Predictable infrastructure boundary.

Trade-offs:

- Limited by laptop memory and CPU/GPU.
- Model quality may lag larger hosted models.
- No automatic managed scaling.
- Models must be downloaded and maintained.
- A 16 GB Mac still requires memory planning for the 8B chat model.

### 7.3 Why ChromaDB?

Advantages:

- Local persistent vector storage.
- Minimal setup.
- Python-native API.
- Rapid prototyping.
- Good fit for a small self-contained application.

Trade-offs:

- Single-node assumptions.
- Operational complexity differs from managed vector databases.
- No built-in enterprise authentication or tenant isolation.
- A production-scale system needs backups, locking, availability, and migration
  strategies.

### 7.4 Why MCP stdio?

MCP provides a standard tool boundary for AI clients. Stdio is simple and
requires no exposed HTTP endpoint. It is ideal for local, process-launched
tools.

The trade-off is that stdio couples the server lifecycle to a client process
and is not the right public internet interface. A hosted system would likely
use Streamable HTTP or a separate service API behind authentication.

### 7.5 Why no LangChain?

The project uses small, explicit Python modules rather than framework wrappers.
This makes:

- Request flows easy to inspect.
- Dependency versions more explicit.
- Unit testing simpler.
- Latency stages easy to instrument.
- Failure behavior easier to explain.

A framework can accelerate development, but this project values a clear baseline
and avoids unnecessary abstraction.

## 8. API and data contracts

### 8.1 `search_documents`

Input:

```json
{
  "query": "What do the documents say about backups?",
  "top_k": 5
}
```

Output shape:

```json
{
  "request_id": "string",
  "query": "string",
  "results": [],
  "sources": []
}
```

Each result contains:

- `id`
- `text`
- `filename`
- `page`
- `location`
- `chunk_id`
- `distance`
- `score`

### 8.2 `ask_documents`

Input:

```json
{
  "question": "What do the documents say about backups?"
}
```

Output shape:

```json
{
  "request_id": "string",
  "answer": "string",
  "sources": []
}
```

If retrieval is empty, sources are empty and the answer is the explicit
refusal text.

### 8.3 `list_sources`

Output shape:

```json
{
  "request_id": "string",
  "sources": []
}
```

Each source contains:

- `filename`
- `chunks`
- `pages`
- `locations`

## 9. Security and privacy analysis

### Strengths

- Documents stay on the local machine or mounted Docker volume.
- No paid inference API is used.
- The model runtime is local.
- Source metadata is returned to clients.
- Prompt instructions tell the model to treat document text as untrusted.

### Risks

- Any local user or process with filesystem access may read documents or vectors.
- MCP clients can call tools without application-level authorization.
- Prompt injection in documents can attempt to alter instructions.
- The answer can cite or expose retrieved text beyond the client's intended scope.
- PDFs may contain malware, hidden text, or misleading content.
- Docker bind mounts expose host directories to the container.
- Logs may contain sensitive errors or metadata if expanded in the future.

### Production controls

- Authentication and authorization for remote MCP/API clients.
- Per-user or per-tenant collection namespaces.
- Document classification and access-control filtering.
- Secure secret and model configuration management.
- Encryption at rest and in transit.
- PDF scanning and safe parsing.
- Prompt-injection detection.
- Citation validation.
- Output policy enforcement.
- Audit logs for retrieval and generation.
- Backup and recovery for vector data.
- Model and index supply-chain pinning.

## 10. Failure modes and recovery

### Ollama unavailable

The embedding or generation stage logs `stage_failed`, raises
`OllamaServiceError`, and includes the configured Ollama address. Retrieval
fails instead of silently returning a fabricated answer.

Recovery:

1. Start Ollama.
2. Verify `/api/tags`.
3. Pull required models.
4. Check `OLLAMA_HOST`.
5. Retry.

### Missing model

The environment check reports missing chat or embedding models. Pull both
required models and rerun the check.

### Empty document directory

Ingestion raises a clear error and does not delete existing index records.

### No extractable text

The system reports that no text was found. Scanned PDFs need a separate OCR
conversion pipeline. Image files require Tesseract OCR.

### Image OCR executable missing

The Python wrapper is installed through requirements, but the Tesseract
executable is a system dependency. Install it (`brew install tesseract` on
macOS or the package in the Docker image) and retry ingestion.

### Embedding dimension mismatch

ChromaDB can receive vectors with the wrong dimensions. The service validates
that Ollama returned one consistent vector shape per batch. Switching embedding
models requires re-indexing because existing vectors can use a different
dimension.

### Corrupt or changed index

Use a backup or rebuild ingestion from `data/docs/`. In production, use
versioned index releases and rollbacks.

### Partial ingestion failure

Some batches may be upserted before a later batch fails. Because stale deletion
is at the end, the old and new corpus can coexist. Recovery should rerun
ingestion idempotently.

### MCP stdout corruption

Application logging is sent to stderr. Protocol stdout should remain valid MCP
messages.

## 11. Senior-level interview answers

### “Tell me about your project.”

Use the elevator pitch, then explain the three main boundaries:

1. `Ingestion` transforms documents into searchable chunks.
2. `Retrieval` embeds queries and searches the vector store.
3. `Generation` combines retrieved evidence with a local chat model.

### “What was the hardest technical problem?”

A strong example is preserving an idempotent index through re-ingestion. The
solution was deterministic IDs derived from source filename, page, and chunk
index, batch upserts, and a stale-ID set based on existing versus desired IDs.
It allows rerunning the pipeline while detecting deleted documents.

Be honest that this is a single-node baseline. A principal-level answer should
mention that a production pipeline would use a staged index and document
versioning.

### “How do you prevent hallucinations?”

The project:

- Retrieves document passages.
- Uses a low temperature.
- Supplies context to a citation-aware system prompt.
- Returns an explicit refusal for an empty index.
- Includes source metadata.
- Instructs the model not to fill gaps.

It does not mathematically prevent hallucinations. Remaining controls include
retrieval quality metrics, citation verification, answer attribution, and
human evaluation.

### “How did you choose chunk size?”

800 characters with 100-character overlap was selected as a simple baseline
that balances context and retrieval granularity. It is configurable and tested.
In a production corpus, validate chunk size using retrieval metrics and
answer quality rather than treating it as a universal constant.

### “How do you evaluate the system?”

The project evaluates:

- Hit-rate@k for source recall.
- MRR for ranking quality.

Retrieval is evaluated separately from generation. Senior and principal
answers should add:

- Faithfulness.
- Citation accuracy.
- Completeness.
- Refusal calibration.
- Prompt leakage.
- RAGAS-style or human-labeled answer metrics.
- Latency percentiles.
- Token or hardware cost.

### “How does cosine retrieval work?”

The system embeds documents and queries into the same vector space. ChromaDB
finds vectors with the smallest cosine distance. The application converts the
distance to `1 - distance`, though this should not be interpreted as a probability.

### “What happens if no documents match?”

The collection count is checked before retrieval. If the collection is empty,
retrieval returns no chunks. `ask_documents` returns the explicit refusal rather
than calling the chat model.

### “Why do you include overlap?”

Overlap minimizes the chance that a useful sentence or concept is separated
from the rest of its context by a chunk boundary.

### “What happens when a document is deleted?”

The next ingestion calculates desired IDs from current files and existing IDs
from the collection. The difference is deleted as stale chunks.

### “What happens when a document is changed?”

Chunks are reloaded and embeddings are regenerated. Deterministic IDs cause
unchanged chunks to be upserted and stale chunks to be removed. The model
does not need retraining.

### “How would you scale this?”

Do not begin with infrastructure. First establish corpus size, query volume,
freshness requirements, latency targets, and security boundaries.

Then evolve:

1. Background document ingestion.
2. Queue and retry layer.
3. Object storage for source documents.
4. Managed or distributed vector storage.
5. Separate API and worker services.
6. Model gateway or autoscaled GPU inference.
7. Cache embeddings and repeated responses.
8. Add hybrid retrieval and reranking.
9. Add tenant-aware authorization.
10. Add versioned index deployments.

### “How would you add hybrid search?”

Combine:

- Dense vector retrieval for semantic similarity.
- BM25 or another lexical index for exact terms, IDs, names, and rare strings.
- Reciprocal rank fusion or a learned reranker.
- Metadata filters for document type, team, date, or access scope.

Evaluate each stage against the gold set. Do not add a reranker merely because
it is fashionable; demonstrate that its recall or precision improves.

### “How would you handle prompt injection?”

Treat documents as untrusted data. Use stronger model instructions, retrieve
source-aware blocks, isolate document text, detect suspicious instruction
patterns, and verify citations. For high-risk use, add policy and tool
authorization outside the model. Do not rely solely on prompt text.

### “How would you design a production architecture?”

Suggested evolution:

```mermaid
flowchart LR
    UI["Chat / API client"]
    GW["API gateway + auth"]
    ORCH["RAG orchestrator"]
    FILTER["Authorization + policy"]
    RET["Hybrid retriever"]
    EMB["Embedding service"]
    VECTOR["Managed vector store"]
    BM25["Lexical index"]
    RERANK["Reranker"]
    GEN["Model gateway"]
    DOCS["Object storage"]
    ING["Ingestion workers"]
    QUEUE["Queue"]
    OBS["Tracing / metrics / audit"]

    UI --> GW --> ORCH
    ORCH --> FILTER
    FILTER --> EMB
    EMB --> RET
    RET --> VECTOR
    RET --> BM25
    VECTOR --> RERANK
    BM25 --> RERANK
    RERANK --> FILTER
    FILTER --> GEN
    GEN --> ORCH

    DOCS --> QUEUE --> ING --> EMB
    ING --> VECTOR
    ING --> BM25

    ORCH --> OBS
    ING --> OBS
```

Explain the separation:

- API gateway authenticates users.
- Authorization happens before and after retrieval.
- Embedding service owns model compatibility.
- Vector and lexical stores serve independent retrieval.
- Reranker improves candidate precision.
- Model gateway controls model selection and policy.
- Ingestion workers process updates asynchronously.
- Object storage holds source-of-truth documents.
- Observability connects ingestion, retrieval, generation, and user outcomes.

## 12. Principal-level leadership questions

### “How would you lead this project in an organization?”

Start with outcomes and constraints:

- Which users need answers?
- What is a successful answer?
- What is an unacceptable answer?
- What documents are in scope?
- What permissions and retention rules apply?
- What freshness and latency targets are required?
- How will teams be accountable for document quality?

Use a staged rollout:

1. Baseline retrieval metrics.
2. Human-labeled gold set.
3. Internal pilot.
4. Safety review.
5. Limited groups.
6. Monitor and improve.
7. Gradual expansion.

### “How would you decide between RAG, fine-tuning, and prompt engineering?”

Use this decision table:

| Requirement | Preferred approach |
|---|---|
| Rapidly changing facts | RAG |
| Stable response style | Prompt or fine-tuning |
| Citation and provenance | RAG |
| Domain terminology | RAG plus fine-tuning if evidence shows value |
| Limited examples | Prompt or RAG |
| Large labeled corpus | Consider fine-tuning |
| Strict access control | RAG with authorization-aware retrieval |

The principal answer should require measurement before adding model training.

### “How would you measure ROI?”

Measure:

- Answer acceptance rate.
- Expert review time saved.
- Escalation reduction.
- Retrieval precision and recall.
- Latency.
- Infrastructure cost per answer.
- Percentage of questions answered with cited evidence.
- Hallucination and policy-violation rate.
- Cost of document indexing and maintenance.

Avoid declaring success based only on “the model responds quickly.”

### “How would you govern model selection?”

Create a model registry or gateway with:

- Approved models.
- Version pinning.
- Prompt templates.
- Evaluation thresholds.
- Reproducible benchmark results.
- Rollback support.
- Usage and cost budgets.
- Data residency constraints.

Treat embedding changes as breaking changes because existing vectors may require
rebuilding.

### “How would you plan the roadmap?”

A good roadmap has:

1. Quality baseline.
2. PDF layout and OCR support.
3. Hybrid retrieval.
4. Reranking.
5. Incremental indexing.
6. Answer evaluation.
7. Tenant isolation.
8. Remote MCP or API transport.
9. Managed deployment.
10. Operations and on-call readiness.

Prioritize quality and safety before adding surface area.

## 13. Likely code review questions

### “Why are imports and models initialized at module load?”

The Ollama client and Chroma collection are initialized through module
configuration. This simplifies local process startup but may make testing and
environment overrides more coupled.

A production improvement could use dependency injection and explicit
application lifecycle management.

### “What about concurrent writes?”

The current baseline is suitable for local use. Concurrent ingestion and
retrieval should be tested; production ingestion should use collection or
document locking and versioned index publishing.

### “What about file encoding?”

Markdown assumes UTF-8. A robust parser should detect or explicitly validate
encoding and reject binary or malformed text safely.

### “What about PDFs with page layouts?”

`pypdf` extracts text page by page but does not understand tables, reading
order, headings, or images. Layout-aware parsing may be needed for complex PDFs.

### “What happens if embedding values are NaN or infinite?”

The current code validates non-empty vectors and consistent dimensions, but it
does not explicitly validate all values are finite. A robust implementation
should reject NaN and infinity and should validate vector types.

### “What about changing chunk settings?”

Changing chunk size or overlap does not automatically rebuild existing vectors
from its configuration alone. It changes chunk generation on the next ingestion;
the next run will add and stale-delete chunk IDs.

For production, use an explicit chunking configuration version in the index
manifest and rebuild atomically.

### “Why is stale deletion only after upsert?”

It is a safety choice: all desired chunks are validated and embedded before
removing IDs that no longer correspond to source files.

It is not a complete atomic ingestion transaction.

### “How can MCP tools fail?”

MCP tools can raise for:

- Empty queries.
- Invalid top-k.
- Ollama unavailable.
- Empty or malformed embedding responses.
- Empty or unreadable document data.
- ChromaDB errors.

Production MCP services should map internal exceptions to safe, structured
tool errors without leaking infrastructure details.

## 14. Testing and evidence you can discuss

Be ready to demonstrate:

```bash
.venv/bin/python -m pytest -q
.venv/bin/python check_environment.py
.venv/bin/python -m src.ingest
.venv/bin/python -m src.retriever "What do the documents say about backups?"
.venv/bin/python -m src.eval
```

The test suite currently reports six focused tests. It uses fake embeddings
and a temporary ChromaDB.

When showing the project, explain the limitation: the corpus is currently empty,
so no meaningful retrieval or answer-quality benchmark should be claimed.

A strong answer is:

> “The unit tests establish core invariants, but I would not claim production
> readiness until I add a real document corpus, gold retrieval set, answer
> quality rubric, and failure-mode tests.”

## 15. STAR response bank

### Situation

“I needed a local, private document Q&A system that could run without a paid
API and be consumed through standard MCP clients.”

### Task

“Build the ingestion, retrieval, generation, observability, evaluation, and
deployment boundaries in a reproducible Python project.”

### Action

“I separated ingestion, vector storage, Ollama calls, retrieval, Q&A, MCP
tools, logging, evaluation, Docker, and tests. I chose deterministic IDs and
batch upserts for idempotency. I added low-temperature evidence-only prompting
and explicit refusal behavior.”

### Result

“The result is a running local RAG system with persistent indexing, source
citations, JSON stage logs, a reproducible Docker setup, and unit and retrieval
evaluation foundations.”

### Learning

“I learned that retrieval quality depends as much on document loading, chunk
boundaries, metadata, and gold evaluation as on the chat model.”

## 16. Common interview questions and concise answers

**What is an embedding?**  
A dense vector representation of text for semantic similarity search.

**What is cosine similarity?**  
It compares the angle between vectors. Cosine distance is `1 - similarity`
under ChromaDB's cosine configuration.

**What is HNSW?**  
An approximate-nearest-neighbor graph index that trades exact search for faster
retrieval. The project configures it through ChromaDB.

**What is context poisoning?**  
A condition where retrieved or supplied document text is inaccurate or
adversarial enough to affect the answer.

**What is grounding?**  
Constraining the answer to evidence retrieved from documents and exposing
citations or source metadata.

**What is a retrieval gate?**  
A check that uses confidence or source evidence to decide whether generation,
clarification, or refusal is appropriate.

**What is reranking?**  
A second-stage model or algorithm that reorders retrieved candidates using
cross-document relevance rather than initial vector distance alone.

**What is chunk overlap?**  
Repeated text near chunk boundaries that preserves context across arbitrary
splits.

**What is RAG evaluation?**  
Assessing whether retrieval and generation find, rank, use, and cite relevant
information.

**What is MRR?**  
Mean reciprocal rank: the average of `1/rank` for the first relevant result.

**What is hit-rate@k?**  
The fraction of questions for which at least one relevant result appears in
the top k.

**Why should answer and retrieval evaluation be separate?**  
A relevant result can still produce a poor answer, and a correct answer can
come from weak or missing evidence. Separate metrics locate the failure stage.

**What makes a RAG system production-ready?**  
Not merely a working demo. It needs quality baselines, access control,
observability, secure deployment, retries, versioning, backups, evaluation,
cost monitoring, incident response, and data lifecycle management.

**What would you improve first?**

1. Add real documents and gold cases.
2. Improve document parsing and OCR.
3. Add hybrid search and reranking.
4. Add answer-level evaluation.
5. Add incremental indexing.
6. Add authorization and tenant isolation.
7. Add tracing and metrics.
8. Add remote MCP/API deployment.

**What is the biggest limitation of the current system?**

It is a single-node local baseline with character chunking, vector-only
retrieval, no OCR, no answer verification, no document-level authorization,
and no staged atomic index deployment.

**What is the most senior quality of the implementation?**

The project separates concerns and makes failure and source behavior explicit.
It also distinguishes retrieval metrics from answer quality rather than
claiming success merely because the model can respond.

## 17. System design exercise: 60-minute answer

### First 10 minutes: Requirements

Ask:

- Corpus size and file types.
- Update frequency.
- Query concurrency.
- Latency target.
- Local versus cloud requirement.
- Authentication model.
- Citation requirements.
- Compliance and retention.
- Answer versus retrieval-only use.
- Multilingual and accessibility needs.

### Next 10 minutes: Capacity and data model

Design a document record:

```text
document_id
tenant_id
source_uri
version
permissions
content_hash
parser_version
chunking_version
embedding_model
ingestion_status
created_at
updated_at
```

For a chunk:

```text
chunk_id
document_id
document_version
text
vector
metadata
parser_version
chunking_version
access_scope
```

### Next 15 minutes: Ingestion

- Upload or detect source changes.
- Compute content hash.
- Parse asynchronously.
- Chunk with structural awareness.
- Embed in batches.
- Write to a staging collection.
- Run quality checks.
- Publish a collection version.
- Retain rollback data.

### Next 15 minutes: Serving

- Authenticate request.
- Resolve authorization scope.
- Rewrite or validate query.
- Embed query.
- Apply metadata filters.
- Retrieve dense and lexical candidates.
- Rerank.
- Assemble citations.
- Generate with policy controls.
- Verify output.
- Return answer and evidence.

### Final 10 minutes: Operations

Cover:

- Metrics and traces.
- Alerts.
- Evaluation jobs.
- Prompt/model registry.
- Incident rollback.
- Backups.
- PII controls.
- Cost and capacity management.
- Security review.
- Release gates.

## 18. Principal-level trade-off matrix

| Decision | Simple baseline | Production trade-off |
|---|---|---|
| Storage | Local persistent ChromaDB | Managed distributed store or self-hosted with replication |
| Indexing | Batch on demand | Event-driven incremental workers |
| Chunking | Fixed character chunks | Structure-aware, semantic, and parent-child chunks |
| Retrieval | Dense vector only | Dense + lexical + reranking |
| Generation | Single local model | Model gateway with policy and fallback |
| Transport | MCP stdio | MCP HTTP or authenticated application API |
| Auth | Process-local | Identity, roles, tenant and document ACLs |
| Observability | JSON stderr logs | OpenTelemetry traces and metrics |
| Evaluation | Retrieval gold set | Retrieval and answer quality CI suite |
| Deployment | Docker Compose | Kubernetes or managed serverless compute |
| Updates | Manual re-ingestion | Content-change events and atomic index versions |
| Failure handling | Typed Ollama errors | Retries, circuit breakers, queues, DLQs |

## 19. Red flags to avoid in an interview

- Saying “RAG eliminates hallucinations.”
- Saying cosine score is confidence.
- Claiming the project is production-ready without evidence.
- Saying fine-tuning is always better.
- Ignoring document permissions.
- Recommending larger models before fixing retrieval.
- Calling 800-character chunking universally optimal.
- Claiming stale cleanup is transactional.
- Ignoring that scanned PDFs still need a separate OCR conversion pipeline.
- Claiming answer quality from retrieval metrics.
- Focusing only on tools instead of users and outcomes.
- Proposing infrastructure without scale targets.

## 20. What to emphasize for each level

### Senior level

Emphasize:

- Clear component ownership.
- Correct API and data contracts.
- Deterministic behavior.
- Testing and failure handling.
- Practical local deployment.
- Trade-offs of chunking and retrieval.

### Staff level

Emphasize:

- Cross-component architecture.
- Quality metrics.
- Security boundaries.
- Incremental migration strategy.
- Production reliability.
- Documentation and developer experience.
- Measurement of failures and improvements.

### Principal level

Emphasize:

- Business outcomes.
- Organizational adoption.
- Governance and model lifecycle.
- Human and automated evaluation.
- Risk trade-offs.
- Multi-team interfaces.
- Build-versus-buy decisions.
- Long-term architecture evolution.
- The difference between a demo and a durable platform.

## 21. Final 90-second answer

> “This project is a fully local document RAG platform. It ingests PDFs,
> Office documents, HTML, text, email, transcripts, source code, and images
> through format-specific parsers and local OCR. It creates 800-character
> overlapping chunks, produces deterministic IDs, and embeds batches with Ollama's
> `nomic-embed-text` model into persistent ChromaDB. Retrieval embeds the query
> and searches for cosine-nearest chunks. The Q&A tool combines those chunks
> with a low-temperature prompt that says to use only document evidence, cite
> filenames and source locations, and refuse when evidence is missing.
>
> MCP exposes the system to local clients over stdio, while JSON logging gives
> request IDs and stage latency. I added idempotent ingestion and stale chunk
> cleanup, Docker Compose support, environment configuration, unit tests,
> and retrieval evaluation with Hit-rate@k and MRR.
>
> The current architecture is intentionally local and single-node. I would evolve
> it toward hybrid retrieval, document-aware chunking, scanned-PDF OCR,
> access control,
> versioned index releases, asynchronous ingestion, answer-quality evaluation,
> and authenticated remote MCP or API deployment. The key engineering lesson is
> that RAG quality is an end-to-end data and evaluation problem, not just a call
> to a vector database or language model.”
