# Local Knowledge MCP

A fully local multi-format document retrieval and question-answering service.
Ollama creates both embeddings and answers, ChromaDB persists vectors on disk,
and an official Python MCP SDK server exposes search and Q&A over stdio.

## What is implemented

- Multi-format ingestion for PDF, Markdown, TXT, DOCX, HTML, PPTX, XLSX/XLSM,
  EML, VTT/SRT, common source code, and images via local Tesseract OCR.
- 800-character chunks with 100-character overlap and source-location metadata.
- PDF page and relative filename metadata; Markdown is marked as page `n/a`.
- Persistent ChromaDB storage, deterministic chunk IDs, upserts, and stale-chunk
  cleanup when files are removed from the documents directory.
- Local semantic search and citation-constrained Ollama answers with web search
  for chat questions.
- FastMCP tools: `search_documents`, `ask_documents`, and `list_sources`.
- A retrieval evaluation harness for hit-rate@5 and MRR, plus focused tests.
- JSON logs to stderr with request IDs and embed/retrieve/generate latency.

`data/docs/` contains sample documents for trying the app. Since no
project-specific documents were provided, `eval/gold_qa.json` is intentionally
`[]`: inventing document-based evaluation questions would produce misleading
scores. Add your own documents and then create a gold set using the schema
below.

## Step 1: Install prerequisites and Python dependencies

- macOS with Python 3.11+ and Ollama installed.
- Tesseract installed for OCR of image files (`brew install tesseract`).
- The configured chat model is `llama3.1:8b` (chosen for 16 GB RAM);
  embeddings use `nomic-embed-text`.
- About 5 GB of model storage for the chat model plus embedding model storage.

Run these commands from the project root. Skip installation commands for tools
that are already installed:

```bash
brew install python@3.11
brew install --cask ollama
brew install tesseract

python3.11 -m venv .venv
.venv/bin/python -m pip install --upgrade pip
.venv/bin/python -m pip install -r requirements.txt
```

If `.venv` already exists, reuse it and skip the virtual-environment creation
command.

The official `mcp` SDK is pinned to **1.30.0** because the requested
`mcp.server.fastmcp.FastMCP` API is part of its maintained v1 line; SDK v2
renamed that API to `MCPServer`. No LangChain wrappers or deprecated
`RetrievalQA`/`persist()` APIs are used.

Start Ollama, download both models once, and verify connectivity, model
availability, and a real embedding response:

```bash
open -a Ollama
ollama pull llama3.1:8b
ollama pull nomic-embed-text
.venv/bin/python check_environment.py
```

Expected: Python 3.11+, Ollama responding at `http://127.0.0.1:11434`, both
models installed, and a 768-dimensional embedding. If Ollama is unreachable,
open the Ollama app. If a model is missing, repeat its `ollama pull` command.

The default absolute paths are derived from this project directory:

- Documents: `<project>/data/docs`
- Persistent ChromaDB: `<project>/data/chroma`

`RAG_DOCS_DIR` and `RAG_CHROMA_DIR` can override these paths; values are
expanded and resolved to absolute paths. Model, Ollama host, chunk, collection,
and logging settings are centralized in `src/config.py` and may be overridden
with environment variables described in that file.

## Step 2: Add documents and build the index

Put supported files (including subdirectories) in `data/docs/`. Supported
formats include PDF, Markdown and text, DOCX, HTML, PPTX, XLSX/XLSM, EML,
VTT/SRT, common source-code extensions, and BMP/GIF/JPEG/PNG/TIFF/WebP images.
DOCX paragraphs and tables, PPTX slide text/tables, spreadsheet cells, visible
HTML, email headers and text bodies, transcript captions, and source code are
extracted to text. PPTX slide and spreadsheet sheet labels are retained as
source locations. Image OCR uses Tesseract; install it on macOS with
`brew install tesseract`. Scanned PDFs still need a separate OCR conversion.

Legacy `.doc`, `.ppt`, `.xls`, and Outlook `.msg` are not supported. EML
attachments are not recursively indexed, spreadsheet formulas are not
evaluated, and source code must be UTF-8.

```bash
.venv/bin/python -m src.ingest
.venv/bin/python -m src.retriever "What does the document say about backups?"
```

Re-running ingestion updates unchanged chunk IDs rather than duplicating them.
Chunks whose source files have been removed are deleted after all current
documents have been embedded successfully. An empty directory or a collection
of scanned PDFs fails explicitly instead of silently clearing the index.
Scanned PDFs need OCR conversion before ingestion; image OCR is included.

## Step 3: Run the browser UI

Start the local browser interface:

```bash
.venv/bin/python -m src.web_ui
```

Open [http://127.0.0.1:8000](http://127.0.0.1:8000) to upload up to ten
supported documents at a time (25 MB per file), index them, and ask questions
with source citations. Each chat question also uses DDGS multi-engine web
search and includes up to five web excerpts; web citations link to their result
pages and are shown separately from local document citations. The query may be
sent to multiple external search providers; uploaded documents remain local.
The source list and retrieval reconcile the index with files on disk, so deleting
a document removes its indexed chunks when the UI refreshes or the next question
is asked.
The browser chat keeps its latest four successful turns to resolve follow-up
questions; contextualized follow-up queries may include earlier user questions
when sent to those providers.
For person or employment questions, results from non-official profile listings
are treated as unverified rather than stated as confirmed facts.
Web search requires internet access and questions cannot be answered if the
search providers are unavailable. The UI binds to localhost; uploaded files
are stored in `data/docs/` and indexed in the existing local ChromaDB. If an
uploaded file has the same name as an existing one, it gets a numbered
filename so the existing document is not overwritten. Ollama must be running
with the configured models.

## Step 4: Use the MCP server and clients

The server uses stdio, so MCP protocol messages are written to stdout and
structured application logs go to stderr. Start it manually with:

```bash
.venv/bin/python -m src.mcp_server
```

This command waits for MCP protocol input; it is not an interactive chat
prompt. Stop it with `Ctrl+C`.

Use **MCP Inspector** first to see the registered tools. The Inspector currently
requires Node.js 22.23.4+, 24.22.1+, or 26.12.1+; `npx` downloads the Inspector
package on first use. Run these commands from the project root:

```bash
PYTHONPATH="$PWD" npx -y @modelcontextprotocol/inspector --cli \
  "$PWD/.venv/bin/python" -m src.mcp_server --method tools/list
```

Try listing indexed documents:

```bash
PYTHONPATH="$PWD" npx -y @modelcontextprotocol/inspector --cli \
  "$PWD/.venv/bin/python" -m src.mcp_server \
  --method tools/call --tool-name list_sources
```

Try local document search:

```bash
PYTHONPATH="$PWD" npx -y @modelcontextprotocol/inspector --cli \
  "$PWD/.venv/bin/python" -m src.mcp_server \
  --method tools/call --tool-name search_documents \
  --tool-arg 'query=What do the documents say about backups?' \
  --tool-arg top_k=5
```

Try grounded Q&A with web fallback:

```bash
PYTHONPATH="$PWD" npx -y @modelcontextprotocol/inspector --cli \
  "$PWD/.venv/bin/python" -m src.mcp_server \
  --method tools/call --tool-name ask_documents \
  --tool-arg 'question=What do the documents say about backups?'
```

For a stdio client configuration, set `PYTHONPATH` to the project root so
Python can resolve `src` even when the client launches the server from another
working directory.

The `ask_documents` tool searches the local index and the web, prioritizing
matching document evidence and using web results when the documents do not
answer the question. The question may be sent to multiple external search
providers; uploaded documents remain local. `search_documents` is local-only.

### Claude Desktop or Cursor

Replace `/absolute/path/to/local-knowledge-mcp` below with the project root
(the output of `pwd`). Add this entry to `mcpServers` in Claude Desktop's
`~/Library/Application Support/Claude/claude_desktop_config.json` or Cursor's
`~/.cursor/mcp.json`. Preserve any existing servers:

```json
{
  "mcpServers": {
    "local-knowledge-mcp": {
      "command": "/absolute/path/to/local-knowledge-mcp/.venv/bin/python",
      "args": ["-m", "src.mcp_server"],
      "env": {
        "PYTHONPATH": "/absolute/path/to/local-knowledge-mcp",
        "OLLAMA_HOST": "http://127.0.0.1:11434",
        "RAG_DOCS_DIR": "/absolute/path/to/local-knowledge-mcp/data/docs",
        "RAG_CHROMA_DIR": "/absolute/path/to/local-knowledge-mcp/data/chroma"
      }
    }
  }
}
```

Restart the client after saving the configuration.

### VS Code

Create `.vscode/mcp.json` in this workspace. VS Code uses `servers` and
requires `"type": "stdio"`:

```json
{
  "servers": {
    "local-knowledge-mcp": {
      "type": "stdio",
      "command": "${workspaceFolder}/.venv/bin/python",
      "args": ["-m", "src.mcp_server"],
      "env": {
        "PYTHONPATH": "${workspaceFolder}",
        "OLLAMA_HOST": "http://127.0.0.1:11434",
        "RAG_DOCS_DIR": "${workspaceFolder}/data/docs",
        "RAG_CHROMA_DIR": "${workspaceFolder}/data/chroma"
      }
    }
  }
}
```

Use the MCP server controls in VS Code to start the server and list its tools.

## Step 5: Evaluate retrieval and run tests

Add cases to `eval/gold_qa.json`. `expected_sources` must contain one or more
filenames relative to `data/docs/`, matching the paths returned by search:

```json
[
  {
    "question": "What retention period does the policy specify?",
    "expected_sources": ["policies/retention.md"]
  }
]
```

Use ten questions spanning your real documents for a useful initial check.
Then run:

```bash
.venv/bin/python -m src.eval
```

- **Hit-rate@5** is the fraction of questions where at least one expected
  source appears in the five highest-ranked results. Higher is better.
- **MRR** (mean reciprocal rank) rewards finding an expected source near the
  top: rank 1 contributes 1.0, rank 2 contributes 0.5, and a miss contributes
  0.0. Higher is better.

These are retrieval metrics, not answer-quality metrics. A low score can mean
missing documents, incorrect `expected_sources`, chunking that splits useful
context, or poor semantic retrieval. Review individual searches before changing
the model or chunk settings.

### Tests and observability

```bash
.venv/bin/python -m pytest -q
```

Tests use a temporary ChromaDB and deterministic fake embeddings, so they do
not need Ollama running. Runtime logs are JSON on stderr. Each request gets an
ID; `embed`, `retrieve`, and `generate` events include latency in milliseconds.
If Ollama is down, the request fails with the local Ollama address and the
failed stage instead of returning a fabricated answer.

## Optional: Docker Compose

Docker Desktop is needed for this optional setup. It runs the app and Ollama
with persistent model/index volumes:

```bash
docker compose build
docker compose up -d ollama
docker compose exec ollama ollama pull llama3.1:8b
docker compose exec ollama ollama pull nomic-embed-text
docker compose run --rm -T app python -m src.ingest
docker compose run --rm -T app python -m src.retriever "Summarize the documents"
```

`data/docs` and `data/chroma` are mounted from the host; Ollama model files are
kept in a named volume. To launch the stdio MCP server in a container, run
`docker compose run --rm -T app` and configure the MCP client to launch that
Docker Compose command instead of the host virtualenv Python.

On macOS, native Ollama can use Apple Metal, while Ollama inside a Linux
container generally runs without Metal acceleration. Use the native app for
the best local Mac inference performance. The Compose version is useful for
reproducibility and as a starting point for Linux hosts.

## Troubleshooting

- **Ollama connection refused:** start it with `open -a Ollama`, then rerun
  `.venv/bin/python check_environment.py`.
- **Model missing:** run `ollama pull llama3.1:8b` or
  `ollama pull nomic-embed-text`.
- **No documents indexed:** add a supported file to `data/docs/` and run
  `.venv/bin/python -m src.ingest`.
- **Image OCR fails:** install Tesseract with `brew install tesseract`, then
  retry ingestion. For Docker, rebuild the image.
- **`No module named src`:** run commands from the project root or set
  `PYTHONPATH` to the project root as shown in the MCP client configuration.
- **Evaluation says there are no cases:** add document-grounded entries to
  `eval/gold_qa.json`; the empty initial file is intentional.
- **Docker command unavailable or daemon stopped:** install/start Docker
  Desktop, or use the native macOS setup.

## Stop services safely

1. Stop the MCP server from the client controls. For a manually started MCP
   server or browser UI, press `Ctrl+C` in its terminal.
2. If you started Ollama from the macOS app and no longer need it, quit Ollama
   from its menu. Check whether it is still serving requests with:

   ```bash
   curl --fail --silent http://127.0.0.1:11434/api/version
   ```

   A failed connection is expected after Ollama is closed.
3. If you used Docker Compose, stop the project containers while preserving
   documents, the index, and downloaded models:

   ```bash
   docker compose down
   ```
4. If you activated the virtual environment manually, leave it with
   `deactivate`.

## How this maps to AWS or Azure

The local boundaries already identify deployable components: ingestion/index
building, the persistent vector database, the Ollama inference runtime, and
the MCP interface. In a cloud design, put documents in S3 or Azure Blob Storage,
run ingestion as a job, use managed or network-attached vector storage, and
host model inference on appropriately sized GPU instances. Keep model and
storage endpoints in configuration, secure them with private networking and
identity, and do not expose this development stdio server directly as a public
service. A remote MCP transport, authentication, backups, monitoring, and
deployment automation would need to be designed for that environment.

## Next improvements (ranked)

1. **Hybrid BM25 + vector retrieval** for exact names, IDs, and rare terms.
2. **Reranking** to improve precision when the corpus grows.
3. **OCR and document-layout parsing** for scanned PDFs and tables.
4. **Incremental file watcher** to re-index changed documents automatically.
5. **Prompt-injection and citation evaluation tests**, then answer-quality
   evaluation beyond retrieval hit-rate and MRR.

## Interview summary

- **Local-first RAG:** Ollama provides both generation and embeddings; no paid
  inference API is used.
- **Chunked retrieval:** PDFs retain page numbers and Markdown retains relative
  filenames; deterministic IDs make ingestion repeatable.
- **Persistent vector index:** ChromaDB uses a local absolute path and cosine
  distance; one embedding model is shared by ingestion and querying.
- **MCP boundary:** FastMCP exposes search, grounded Q&A, and source listing
  over stdio; logs go to stderr so they cannot corrupt protocol messages.
- **Trade-offs:** local inference protects document privacy but is hardware
  limited; a baseline vector search is simpler than a hybrid/reranked system,
  and evaluation needs a human-curated gold set from the actual corpus.
