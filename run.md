# Run Local Knowledge MCP

These instructions use the current macOS workspace:

```text
/Users/suryansh2511/Downloads/Projects/local-docs-rag-mcp
```

Run the shell commands from the project root unless a step says otherwise.

## 1. Start Ollama and verify the models

Install Ollama if needed, then start the app:

```bash
brew install --cask ollama
open -a Ollama
```

Pull the models once. The 8B chat model is selected for this Mac's 16 GB RAM:

```bash
ollama pull llama3.1:8b
ollama pull nomic-embed-text
```

Check Ollama, model availability, and embedding generation:

```bash
.venv/bin/python check_environment.py
```

Expected: Python 3.11+, Ollama responding at `http://127.0.0.1:11434`, both
models installed, and a 768-dimensional embedding. If Ollama is unreachable,
open the Ollama app. If a model is missing, repeat its `ollama pull` command.

## 2. Create the Python environment

If Python 3.11 is not installed yet:

```bash
brew install python@3.11
```

Create the virtual environment and install the pinned packages:

```bash
python3.11 -m venv .venv
.venv/bin/python -m pip install --upgrade pip
.venv/bin/python -m pip install -r requirements.txt
```

If `.venv` already exists, reuse it; do not recreate it. The MCP SDK is pinned
to `mcp==1.30.0` to use the requested `FastMCP` API. Image OCR uses the
Tesseract command-line engine. Install it on macOS with:

```bash
brew install tesseract
```

Docker images install Tesseract during the build.

## 3. Add documents and build the index

Copy supported files into:

```text
/Users/suryansh2511/Downloads/Projects/local-docs-rag-mcp/data/docs/
```

Subdirectories are supported. Supported formats are:

| Category | Extensions |
|---|---|
| PDF and text | `.pdf`, `.md`, `.markdown`, `.txt` |
| Word | `.docx` |
| HTML | `.html`, `.htm` |
| PowerPoint | `.pptx` |
| Excel | `.xlsx`, `.xlsm` |
| Email | `.eml` |
| Meeting transcripts | `.vtt`, `.srt` |
| Images (OCR) | `.bmp`, `.gif`, `.jpeg`, `.jpg`, `.png`, `.tif`, `.tiff`, `.webp` |
| Source code | `.c`, `.cc`, `.cpp`, `.cs`, `.css`, `.cxx`, `.go`, `.h`, `.hpp`, `.java`, `.js`, `.jsx`, `.kt`, `.kts`, `.php`, `.py`, `.pyi`, `.r`, `.rb`, `.rs`, `.scala`, `.scss`, `.sh`, `.sql`, `.swift`, `.ts`, `.tsx`, `.xml`, `.yaml`, `.yml` |

The parsers extract text from DOCX paragraphs/tables, PPTX slides, Excel
worksheets, HTML visible text, and plain-text EML email bodies. Spreadsheet
formula text is indexed; formulas are not evaluated. Image files use local
Tesseract OCR. VTT/SRT timestamps are retained with transcript cues. Source
code is indexed as UTF-8 text. Legacy `.doc`, `.ppt`, `.xls`, Outlook `.msg`,
image understanding beyond OCR, and scanned-PDF OCR are not supported.

Then ingest:

```bash
.venv/bin/python -m src.ingest
```

Expected: a summary with the number of indexed files and chunks. Re-running
ingestion updates existing chunks instead of duplicating them and removes
stale chunks for deleted files. Slide, worksheet, email, transcript, and OCR
locations are retained in chunk metadata. An empty directory is an error, not
a request to clear the index. Scanned PDFs require a separate OCR conversion
before ingestion.

The persistent ChromaDB path is:

```text
/Users/suryansh2511/Downloads/Projects/local-docs-rag-mcp/data/chroma/
```

The absolute paths can be overridden with `RAG_DOCS_DIR` and `RAG_CHROMA_DIR`.

## 4. Try retrieval from the terminal

```bash
.venv/bin/python -m src.retriever "What do the documents say about backups?"
```

Expected: JSON results with text, similarity score, filename, page, location,
and chunk ID. PDF page numbers start at 1; PPTX slide numbers and spreadsheet
worksheet names appear in `location`. Other non-paginated files have
`page: null`. If results are empty, confirm that ingestion succeeded and that
`data/docs` contains supported files.

## 5. Test the MCP server with Inspector

The MCP server uses stdio. The Inspector starts it as a child process; do not
start another copy for this test. Node.js is required by `npx`:

```bash
node --version
```

Then list the registered tools:

```bash
PYTHONPATH=/Users/suryansh2511/Downloads/Projects/local-docs-rag-mcp \
  npx -y @modelcontextprotocol/inspector --cli \
  /Users/suryansh2511/Downloads/Projects/local-docs-rag-mcp/.venv/bin/python \
  -m src.mcp_server --method tools/list
```

Expected tools: `search_documents`, `ask_documents`, and `list_sources`.
`npx` downloads the Inspector package on first use. If it cannot launch,
verify Node.js is installed and that the command is run from this project
directory.

List indexed sources:

```bash
PYTHONPATH=/Users/suryansh2511/Downloads/Projects/local-docs-rag-mcp \
  npx -y @modelcontextprotocol/inspector --cli \
  /Users/suryansh2511/Downloads/Projects/local-docs-rag-mcp/.venv/bin/python \
  -m src.mcp_server --method tools/call --tool-name list_sources
```

Search:

```bash
PYTHONPATH=/Users/suryansh2511/Downloads/Projects/local-docs-rag-mcp \
  npx -y @modelcontextprotocol/inspector --cli \
  /Users/suryansh2511/Downloads/Projects/local-docs-rag-mcp/.venv/bin/python \
  -m src.mcp_server --method tools/call --tool-name search_documents \
  --tool-arg 'query=What do the documents say about backups?' \
  --tool-arg top_k=5
```

Ask for a grounded answer:

```bash
PYTHONPATH=/Users/suryansh2511/Downloads/Projects/local-docs-rag-mcp \
  npx -y @modelcontextprotocol/inspector --cli \
  /Users/suryansh2511/Downloads/Projects/local-docs-rag-mcp/.venv/bin/python \
  -m src.mcp_server --method tools/call --tool-name ask_documents \
  --tool-arg 'question=What do the documents say about backups?'
```

Expected: an answer with citations and source metadata. With an empty index,
`ask_documents` should say it does not know based on the provided documents.
If the index contains documents but Ollama is unavailable, start Ollama and
retry; the server logs the failed stage and returns an error instead of
fabricating an answer.

## 6. Connect an MCP client

Use the following configuration for Claude Desktop or Cursor. Merge the
`local-knowledge-mcp` entry into the existing `mcpServers` object; preserve other
servers. For Claude Desktop, the config file is
`~/Library/Application Support/Claude/claude_desktop_config.json`. For Cursor,
it is typically `~/.cursor/mcp.json`.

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

For VS Code, create `.vscode/mcp.json` and use this shape instead (VS Code
uses the `servers` key and a `type`):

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

Restart or refresh the client after editing its configuration, then start the
server from the client's MCP controls and select one of the three tools.

For a manual process check, run:

```bash
.venv/bin/python -m src.mcp_server
```

It waits for MCP protocol input; it is not an interactive chat prompt. Stop it
with Ctrl+C. Protocol data uses stdout; structured logs use stderr.

## 7. Run tests and retrieval evaluation

Run the unit tests:

```bash
.venv/bin/python -m pytest -q
```

Expected: `6 passed`. These tests use a temporary ChromaDB and fake embeddings;
they do not require Ollama. The image OCR test uses a mock OCR result, so the
test suite does not require the Tesseract executable.

The evaluation file is currently empty because no project documents were
provided. After ingesting documents, add ten real questions and matching
relative filenames to `eval/gold_qa.json`, for example:

```json
[
  {
    "question": "What retention period does the policy specify?",
    "expected_sources": ["policies/retention.md"]
  }
]
```

Run the evaluation:

```bash
.venv/bin/python -m src.eval
```

Expected: `evaluated_questions`, `hit_rate@5`, and `mrr`. With the initial
empty gold file it intentionally exits with an instruction to add cases; do
not interpret that as a retrieval failure.

## 8. Optional Docker Compose run

Install and start Docker Desktop first. On macOS, the native Ollama app can use
Apple Metal; Ollama inside a Linux container generally cannot, so the native
setup above is preferable for inference speed.

Build the image, start Ollama, and download the models into its persistent
Docker volume:

```bash
docker compose build
docker compose up -d ollama
docker compose exec ollama ollama pull llama3.1:8b
docker compose exec ollama ollama pull nomic-embed-text
```

Ingest or retrieve using the containerized app:

```bash
docker compose run --rm -T app python -m src.ingest
docker compose run --rm -T app python -m src.retriever "What do the documents say?"
```

The Compose app service runs MCP over stdio. To launch that process from an
MCP client instead, use `docker` as the command and this argument list:

```json
[
  "compose",
  "-f",
  "/Users/suryansh2511/Downloads/Projects/local-docs-rag-mcp/docker-compose.yml",
  "run",
  "--rm",
  "-T",
  "app"
]
```

The documents and ChromaDB stay in the project `data` directory; Ollama models
stay in the named `ollama` volume. Use `docker compose stop` to stop the
services while preserving data.

## 9. Close everything

Follow these steps in order to stop the project without deleting documents,
the ChromaDB index, or downloaded Ollama models.

1. Stop the MCP server in the MCP client:

   - **VS Code:** open the MCP servers view, select `local-knowledge-mcp`, and
     choose **Stop**. Closing the workspace or VS Code also closes stdio
     servers started by it.
   - **Claude Desktop or Cursor:** disconnect or stop `local-knowledge-mcp` in
     that client's MCP controls, then quit or close the client.
   - **MCP Inspector:** close the Inspector browser tab or terminal process.
     The Inspector stops the MCP child process it starts.
   - **Manual terminal server:** press `Ctrl+C` in the terminal running
     `python -m src.mcp_server`.

2. If Ollama was started by opening the macOS app, quit **Ollama** from the
   menu bar or use **Ollama > Quit Ollama**. You can verify it is no longer
   serving requests with:

   ```bash
   curl --fail --silent http://127.0.0.1:11434/api/version
   ```

   A failed connection is expected after Ollama is closed.

3. If Docker Compose was used, stop and remove only the project containers:

   ```bash
   docker compose down
   ```

   This preserves the host `data/docs` and `data/chroma` directories plus the
   named `ollama` volume. Start Docker Desktop again when you need the
   Compose services.

4. If the Python virtual environment was activated manually, leave it:

   ```bash
   deactivate
   ```

The project index and downloaded dependencies/models remain on disk. To remove
the Ollama models, Docker volume, virtual environment, or indexed data, do that
separately and only when permanent removal is intended.

## Common problems

- **Ollama connection refused:** start it with `open -a Ollama`, then rerun the
  health check.
- **Model missing:** run `ollama pull llama3.1:8b` or
  `ollama pull nomic-embed-text`.
- **No documents indexed:** add a supported file and rerun ingestion.
- **Image OCR fails:** install Tesseract with `brew install tesseract`, then
  retry ingestion. For Docker, rebuild the image.
- **`No module named src`:** run commands from the project root or set
  `PYTHONPATH` to the absolute project directory as shown in the client
  configuration.
- **Evaluation says no cases:** add document-grounded entries to
  `eval/gold_qa.json`.
- **Docker command unavailable or daemon stopped:** install/start Docker
  Desktop, or use the native macOS setup.
