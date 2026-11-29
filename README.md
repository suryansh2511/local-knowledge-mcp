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
  cleanup on re-ingestion.
- Local semantic search and a citation-constrained Ollama answer prompt.
- FastMCP tools: `search_documents`, `ask_documents`, and `list_sources`.
- A retrieval evaluation harness for hit-rate@5 and MRR, plus focused tests.
- JSON logs to stderr with request IDs and embed/retrieve/generate latency.

The workspace starts with an empty `data/docs/`. Since no private documents
were provided, `eval/gold_qa.json` is intentionally `[]`: inventing ten
document-based questions would produce misleading evaluation scores. Add your
documents and then create a ten-question gold set using the schema below.

## Requirements and local setup

- macOS with Python 3.11+ and Ollama installed.
- Tesseract installed for OCR of image files (`brew install tesseract`).
- The configured chat model is `llama3.1:8b` (chosen for 16 GB RAM);
  embeddings use `nomic-embed-text`.
- About 5 GB of model storage for the chat model plus embedding model storage.

```bash
brew install python@3.11
brew install --cask ollama
brew install tesseract
open -a Ollama

ollama pull llama3.1:8b
ollama pull nomic-embed-text

python3.11 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
```

The official `mcp` SDK is pinned to **1.30.0** because the requested
`mcp.server.fastmcp.FastMCP` API is part of its maintained v1 line; SDK v2
renamed that API to `MCPServer`. No LangChain wrappers or deprecated
`RetrievalQA`/`persist()` APIs are used.

Check Ollama connectivity, both models, and a real embedding response:

```bash
.venv/bin/python check_environment.py
```

The default absolute paths are derived from this project directory:

- Documents: `<project>/data/docs`
- Persistent ChromaDB: `<project>/data/chroma`

`RAG_DOCS_DIR` and `RAG_CHROMA_DIR` can override these paths; values are
expanded and resolved to absolute paths. Model, Ollama host, chunk, collection,
and logging settings are centralized in `src/config.py` and may be overridden
with environment variables described in that file.

## Ingest and retrieve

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

## MCP server and clients

The server uses stdio, so MCP protocol messages are written to stdout and
structured application logs go to stderr. Start it manually with:

```bash
.venv/bin/python -m src.mcp_server
```

Use **MCP Inspector** first to see the registered tools. The Inspector currently
requires Node.js 22.23.4+, 24.22.1+, or 26.12.1+; `npx` downloads the Inspector
package on first use:

```bash
PYTHONPATH=/Users/suryansh2511/Downloads/Projects/local-docs-rag-mcp \
  npx -y @modelcontextprotocol/inspector --cli \
  /Users/suryansh2511/Downloads/Projects/local-docs-rag-mcp/.venv/bin/python \
  -m src.mcp_server --method tools/list
```

To try a tool call:

```bash
PYTHONPATH=/Users/suryansh2511/Downloads/Projects/local-docs-rag-mcp \
  npx -y @modelcontextprotocol/inspector --cli \
  /Users/suryansh2511/Downloads/Projects/local-docs-rag-mcp/.venv/bin/python \
  -m src.mcp_server --method tools/call --tool-name list_sources
```

For a stdio client configuration, set `PYTHONPATH` to the project root so
Python can resolve `src` even when the client launches the server from another
working directory.

### Claude Desktop

On macOS, edit
`~/Library/Application Support/Claude/claude_desktop_config.json` and add the
server entry inside `mcpServers`:

```json
{
  "mcpServers": {
    "local-knowledge-mcp": {
      "command": "/Users/suryansh2511/Downloads/Projects/local-docs-rag-mcp/.venv/bin/python",
      "args": ["-m", "src.mcp_server"],
      "env": {
        "PYTHONPATH": "/Users/suryansh2511/Downloads/Projects/local-docs-rag-mcp",
        "OLLAMA_HOST": "http://127.0.0.1:11434",
        "RAG_DOCS_DIR": "/Users/suryansh2511/Downloads/Projects/local-docs-rag-mcp/data/docs",
        "RAG_CHROMA_DIR": "/Users/suryansh2511/Downloads/Projects/local-docs-rag-mcp/data/chroma"
      }
    }
  }
}
```

Restart Claude Desktop after saving the file.

### VS Code

Create `.vscode/mcp.json` in this workspace:

```json
{
  "servers": {
    "local-knowledge-mcp": {
      "type": "stdio",
      "command": "/Users/suryansh2511/Downloads/Projects/local-docs-rag-mcp/.venv/bin/python",
      "args": ["-m", "src.mcp_server"],
      "env": {
        "PYTHONPATH": "/Users/suryansh2511/Downloads/Projects/local-docs-rag-mcp",
        "OLLAMA_HOST": "http://127.0.0.1:11434",
        "RAG_DOCS_DIR": "/Users/suryansh2511/Downloads/Projects/local-docs-rag-mcp/data/docs",
        "RAG_CHROMA_DIR": "/Users/suryansh2511/Downloads/Projects/local-docs-rag-mcp/data/chroma"
      }
    }
  }
}
```

Use the MCP server controls in VS Code to start the server and list its tools.

### Cursor

Add the same server under `mcpServers` in Cursor's MCP configuration
(`~/.cursor/mcp.json`):

```json
{
  "mcpServers": {
    "local-knowledge-mcp": {
      "command": "/Users/suryansh2511/Downloads/Projects/local-docs-rag-mcp/.venv/bin/python",
      "args": ["-m", "src.mcp_server"],
      "env": {
        "PYTHONPATH": "/Users/suryansh2511/Downloads/Projects/local-docs-rag-mcp",
        "OLLAMA_HOST": "http://127.0.0.1:11434",
        "RAG_DOCS_DIR": "/Users/suryansh2511/Downloads/Projects/local-docs-rag-mcp/data/docs",
        "RAG_CHROMA_DIR": "/Users/suryansh2511/Downloads/Projects/local-docs-rag-mcp/data/chroma"
      }
    }
  }
}
```

## Evaluation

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

## Tests and observability

```bash
.venv/bin/python -m pytest -q
```

Tests use a temporary ChromaDB and deterministic fake embeddings, so they do
not need Ollama running. Runtime logs are JSON on stderr. Each request gets an
ID; `embed`, `retrieve`, and `generate` events include latency in milliseconds.
If Ollama is down, the request fails with the local Ollama address and the
failed stage instead of returning a fabricated answer.

## Docker Compose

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

### How this maps to AWS or Azure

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
