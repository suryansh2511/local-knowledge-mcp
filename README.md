# Local Knowledge MCP

A local-first, multi-format document retrieval and question-answering service.
Ollama creates embeddings and answers, ChromaDB persists vectors on disk, and
the browser UI and MCP server expose search and Q&A. Browser and MCP Q&A also
use external web-search providers; search queries leave the machine, but
uploaded document contents are not sent to those providers.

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

Clone or download the project, then open a terminal in its root directory
(the folder containing `requirements.txt`, `src/`, and `data/`). All relative
commands below assume that directory.

The setup supports macOS, Linux, and Windows:

- Python 3.11 or newer.
- [Ollama](https://ollama.com/download), for local embeddings and answer
  generation.
- Tesseract OCR, only if you plan to index images. Scanned PDFs need a separate
  OCR conversion before ingestion.
- Docker Desktop or Docker Engine, only for the optional Docker setup.

Install Python, Ollama, and (optionally) Tesseract using the installer or
package manager for your operating system. Python installers are available
from [python.org](https://www.python.org/downloads/), Ollama from its
[download page](https://ollama.com/download), and Tesseract's platform-specific
instructions from its [installation guide](https://tesseract-ocr.github.io/tessdoc/Installation.html).
For example:

| Operating system | Python and optional Tesseract |
|---|---|
| macOS | `brew install python@3.11 tesseract` |
| Debian/Ubuntu Linux | `sudo apt install python3.11 python3.11-venv tesseract-ocr` |
| Windows | Install Python 3.11+ and Tesseract using their Windows installers |

Install Ollama from its [download page](https://ollama.com/download) on any
supported operating system. If its service does not start automatically, start
it using the operating system's app/service controls or run `ollama serve` in a
separate terminal.

From the project root, create and activate a virtual environment. Choose the
commands for your shell:

**macOS / Linux (bash or zsh):**

```bash
python3 -m venv .venv
source .venv/bin/activate
```

**Windows (PowerShell):**

```powershell
py -3 -m venv .venv
.\.venv\Scripts\Activate.ps1
```

Verify that the active interpreter is Python 3.11 or newer before installing
dependencies:

```text
python --version
```

If PowerShell prevents activation, skip it and use
`.venv\Scripts\python.exe` instead of `python` for the commands below.

With the virtual environment active, install the Python dependencies:

```text
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
```

Repeat the activation command whenever opening a new terminal. After
activation, the remaining `python` commands in this guide use the project's
virtual environment on all three operating systems. If multiple Python
versions are installed, choose a specific interpreter (for example,
`python3.11` or `py -3.11`) when creating the environment.

The official `mcp` SDK is pinned to **1.30.0** because the requested
`mcp.server.fastmcp.FastMCP` API is part of its maintained v1 line; SDK v2
renamed that API to `MCPServer`. No LangChain wrappers or deprecated
`RetrievalQA`/`persist()` APIs are used.

Download both models once and verify connectivity, model availability, and a
real embedding response:

```bash
ollama pull llama3.1:8b
ollama pull nomic-embed-text
python check_environment.py
```

Expected: Python 3.11+, Ollama responding at `http://127.0.0.1:11434`, both
models installed, and a 768-dimensional embedding. If Ollama is unreachable,
start its app/service (or run `ollama serve`). If a model is missing, repeat
its `ollama pull` command.

Default data paths are derived from the project directory, not from a
developer-specific home folder:

- Documents: `<project>/data/docs`
- Persistent ChromaDB: `<project>/data/chroma`

`RAG_DOCS_DIR` and `RAG_CHROMA_DIR` can override these defaults. Override
values may be absolute paths or paths relative to the process working
directory. Model, Ollama host, chunk, collection, and logging settings are
centralized in `src/config.py`.

## Step 2: Add documents and build the index

Put supported files (including subdirectories) in `data/docs/`. Supported
formats include PDF, Markdown and text, DOCX, HTML, PPTX, XLSX/XLSM, EML,
VTT/SRT, common source-code extensions, and BMP/GIF/JPEG/PNG/TIFF/WebP images.
DOCX paragraphs and tables, PPTX slide text/tables, spreadsheet cells, visible
HTML, email headers and text bodies, transcript captions, and source code are
extracted to text. PPTX slide and spreadsheet sheet labels are retained as
source locations. Image OCR uses Tesseract. Install it with your operating
system's package manager or installer as described in the
[Tesseract installation guide](https://tesseract-ocr.github.io/tessdoc/Installation.html).
Scanned PDFs still need a separate OCR conversion.

Legacy `.doc`, `.ppt`, `.xls`, and Outlook `.msg` are not supported. EML
attachments are not recursively indexed, spreadsheet formulas are not
evaluated, and source code must be UTF-8.

```bash
python -m src.ingest
python -m src.retriever "What does the document say about backups?"
```

Re-running ingestion updates unchanged chunk IDs rather than duplicating them.
Chunks whose source files have been removed are deleted after all current
documents have been embedded successfully. An empty directory or a collection
of scanned PDFs fails explicitly instead of silently clearing the index.
Scanned PDFs need OCR conversion before ingestion; image OCR is included.

## Step 3: Run the browser UI

Start the local browser interface:

```bash
python -m src.web_ui
```

Open [http://127.0.0.1:8000](http://127.0.0.1:8000) to upload up to ten
supported documents at a time (25 MB per file), index them, and ask questions
with source citations. Each chat question also uses Google web search through
DDGS and includes up to five web excerpts; web citations link to their result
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
python -m src.mcp_server
```

This command waits for MCP protocol input; it is not an interactive chat
prompt. Stop it with `Ctrl+C`.

Use **MCP Inspector** first to see the registered tools. The Inspector currently
requires Node.js 22.23.4+, 24.22.1+, or 26.12.1+. Install Node.js from
[nodejs.org](https://nodejs.org/) if `node` or `npx` is unavailable; `npx`
downloads the Inspector package on first use. With the virtual environment
activated, run these shell-independent commands from the project root:

```bash
npx -y @modelcontextprotocol/inspector --cli python -m src.mcp_server --method tools/list
```

Try listing indexed documents:

```bash
npx -y @modelcontextprotocol/inspector --cli python -m src.mcp_server --method tools/call --tool-name list_sources
```

Try local document search:

```bash
npx -y @modelcontextprotocol/inspector --cli python -m src.mcp_server --method tools/call --tool-name search_documents --tool-arg "query=What do the documents say about backups?" --tool-arg top_k=5
```

Try grounded Q&A with web fallback:

```bash
npx -y @modelcontextprotocol/inspector --cli python -m src.mcp_server --method tools/call --tool-name ask_documents --tool-arg "question=What do the documents say about backups?"
```

For a stdio client configuration, set `PYTHONPATH` to the project root so
Python can resolve `src` even when the client launches the server from another
working directory.

The `ask_documents` tool searches the local index and the web, prioritizing
matching document evidence and using web results when the documents do not
answer the question. The question may be sent to multiple external search
providers; uploaded documents remain local. `search_documents` is local-only.

### Claude Desktop or Cursor

Open the MCP configuration editor from the client settings. In Claude Desktop,
use **Settings > Developer > Edit Config**. In Cursor, use **Settings >
MCP** or a workspace `.cursor/mcp.json`. Preserve any existing server entries.

Before using the template, replace `<VENV_PYTHON>` with the absolute path to the
virtual environment's Python executable and `<PROJECT_ROOT>` with this
project's absolute path. Use forward slashes in Windows paths:

- macOS/Linux: `<PROJECT_ROOT>/.venv/bin/python`
- Windows: `<PROJECT_ROOT>/.venv/Scripts/python.exe`

```json
{
  "mcpServers": {
    "local-knowledge-mcp": {
      "command": "<VENV_PYTHON>",
      "args": ["-m", "src.mcp_server"],
      "env": {
        "PYTHONPATH": "<PROJECT_ROOT>"
      }
    }
  }
}
```

Restart the client after saving the configuration.

### VS Code

Create `.vscode/mcp.json` in this workspace. VS Code uses `servers` and
requires `"type": "stdio"`. Set `command` to the virtual environment's Python
path for your operating system: `${workspaceFolder}/.venv/bin/python` on
macOS/Linux or `${workspaceFolder}/.venv/Scripts/python.exe` on Windows.

```json
{
  "servers": {
    "local-knowledge-mcp": {
      "type": "stdio",
      "command": "${workspaceFolder}/.venv/bin/python",
      "args": ["-m", "src.mcp_server"],
      "env": {
        "PYTHONPATH": "${workspaceFolder}"
      }
    }
  }
}
```

For Windows, replace the `command` value with
`${workspaceFolder}/.venv/Scripts/python.exe`.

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
python -m src.eval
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
python -m pytest -q
```

Tests use a temporary ChromaDB and deterministic fake embeddings, so they do
not need Ollama running. Runtime logs are JSON on stderr. Each request gets an
ID; `embed`, `retrieve`, and `generate` events include latency in milliseconds.
If Ollama is down, the request fails with the local Ollama address and the
failed stage instead of returning a fabricated answer.

## Optional: Docker Compose

Docker Desktop (macOS/Windows) or Docker Engine with the Compose plugin (Linux)
is needed for this optional setup. It runs the app and Ollama with persistent
model/index volumes:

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

Containerized Ollama may not use host GPU acceleration unless the host and
container runtime are configured for it. Native Ollama may provide better
performance on some systems; Compose is useful for reproducible setup across
platforms.

## Troubleshooting

- **Ollama connection refused:** start the Ollama app/service, or run
  `ollama serve` in a separate terminal, then rerun
  `python check_environment.py` from the activated environment.
- **Model missing:** run `ollama pull llama3.1:8b` or
  `ollama pull nomic-embed-text`.
- **No documents indexed:** add a supported file to `data/docs/` and run
  `python -m src.ingest` from the activated environment.
- **Image OCR fails:** install Tesseract using your OS package manager or
  installer, then retry ingestion. For Docker, rebuild the image.
- **`No module named src`:** run commands from the project root or set
  `PYTHONPATH` to the project root as shown in the MCP client configuration.
- **Evaluation says there are no cases:** add document-grounded entries to
  `eval/gold_qa.json`; the empty initial file is intentional.
- **Docker command unavailable or daemon stopped:** install/start Docker
  Desktop/Engine, or use the native setup for your operating system.

## Stop services safely

1. Stop the MCP server from the client controls. For a manually started MCP
   server or browser UI, press `Ctrl+C` in its terminal.
2. Stop Ollama using your operating system's app/service controls. If you
   started it manually with `ollama serve`, stop that terminal process with
   `Ctrl+C`. You can verify the service status by opening
   `http://127.0.0.1:11434/api/version` in a browser.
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
