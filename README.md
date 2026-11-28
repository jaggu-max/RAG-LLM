# NEXUS — Master RAG & Document Intelligence Platform

<div align="center">

![NEXUS Poster UI](https://img.shields.io/badge/UI_Design-Swiss_Poster_Neubrutalism-DB4A2B?style=for-the-badge)
![FastAPI](https://img.shields.io/badge/Backend-FastAPI_0.100+-009688?style=for-the-badge&logo=fastapi)
![React](https://img.shields.io/badge/Frontend-React_18_%7C_TypeScript-61DAFB?style=for-the-badge&logo=react)
![Ollama](https://img.shields.io/badge/AI_Provider-Ollama_Local_LLM-000000?style=for-the-badge&logo=ollama)
![ChromaDB](https://img.shields.io/badge/Vector_DB-ChromaDB_Persistent-4F46E5?style=for-the-badge)
![License](https://img.shields.io/badge/License-MIT-green?style=for-the-badge)

<p align="center">
  <b>Enterprise-Grade Retrieval-Augmented Generation Platform for Complex Document Collections</b><br/>
  Powered by Local Ollama Models, Hybrid Vector-BM25 Search, COM Document Rendering, and Multi-Format Intelligence.
</p>

</div>

---

## 📖 Table of Contents

- [Overview](#-overview)
- [Key Features & Architectural Highlights](#-key-features--architectural-highlights)
- [System Architecture](#-system-architecture)
- [Repository Structure](#-repository-structure)
- [Prerequisites](#-prerequisites)
- [First-Time Installation (Windows)](#-first-time-installation-windows)
  - [Install Ollama and Models](#1-install-ollama-and-models)
  - [Set Up the Backend](#2-set-up-the-backend)
  - [Set Up the Frontend](#3-set-up-the-frontend)
  - [Optional: Set Up ComfyUI and SD 1.5](#4-optional-set-up-comfyui-and-sd-15)
- [Copy-Paste Quick Start (Already Installed)](#-start-or-restart-after-setup)
- [How the Services Connect](#-how-the-services-connect)
- [Universal Document Upload and Processing](#-universal-document-upload-and-processing)
- [Conversation Memory and History](#-conversation-memory-and-history)
- [Document Preview Pipeline (PPTX / DOCX / PDF)](#-document-preview-pipeline-pptx--docx--pdf)
- [API Reference & System Endpoints](#-api-reference--system-endpoints)
- [Developer Diagnostics & Technical Signals](#-developer-diagnostics--technical-signals)
- [License](#-license)

---

## 🌟 Overview

**NEXUS** is an enterprise document intelligence and Retrieval-Augmented Generation (RAG) assistant designed for high-accuracy factual question answering across large, multi-format document repositories. 

Unlike traditional simplistic vector-RAG systems, NEXUS features a **Master RAG Retriever** pipeline that unifies semantic dense vector search, sparse BM25 keyword matching, structured record extraction, and exact identifier query routing. It runs 100% locally with private LLM inference via **Ollama**, ensuring sensitive data never leaves your infrastructure.

---

## ✨ Key Features & Architectural Highlights

- 🔍 **Multi-Strategy Hybrid Retrieval**: Merges dense semantic embeddings (ChromaDB) with BM25 keyword search using **Reciprocal Rank Fusion (RRF)** to eliminate retrieval blind spots.
- 📄 **Universal Document Ingestion**: Batch-upload office documents, PDFs, text/data formats, and images; validate and index them asynchronously with per-document status and useful errors.
- 🎯 **Query Router & Intent Classification**: Automatically classifies user queries into `EXACT_IDENTIFIER`, `PAGE_LOOKUP`, `SUMMARY`, or `SEMANTIC_SEARCH` for optimized search plans.
- 🖼️ **Native PPTX / DOCX / PDF Preview Engine**: Zero automatic browser downloads! High-fidelity inline slide rendering using Windows COM automation (PowerPoint & Word) with slide-to-chunk navigation.
- 🏷️ **Deduplicated Source Citation**: Automatically groups retrieved chunks by document ID, presenting single clean source cards with merged page/slide ranges (e.g., `Slides: 1, 2, 3, 7, 14`).
- 🧹 **Clean Answer Grounding**: Formats response text cleanly without intrusive internal relevance percentages or inline evidence tags.
- 💻 **100% Local Privacy via Ollama**: Native integration with local models like `gemma3:4b` or `qwen2.5:7b` via Ollama's HTTP server.
- ⚙️ **Developer Diagnostics Panel**: Collapsible drawer providing internal retrieval stats, dense similarity scores, query latency, and reranking metrics.
- 🎨 **Swiss Neubrutalist Poster UI**: Aesthetic high-contrast typography, glassmorphism, responsive state persistence, and dark mode accents.

---

## 🏗️ System Architecture

```mermaid
flowchart TD
    subgraph Client ["Frontend (React + Vite + TypeScript)"]
        UI["Poster UI Assistant Page"]
        PreviewModal["Document Viewer Modal (PDF / Slides)"]
        DevPanel["Developer Diagnostics Panel"]
    end

    subgraph Backend ["Backend (FastAPI Engine)"]
        API["FastAPI REST Endpoints (/api/chat, /api/documents)"]
        ImageAPI["Image and attachment endpoints"]
        Router["Query Router (Intent Classifier & Plan Generator)"]
        
        subgraph Retrieval ["Master RAG Retriever Pipeline"]
            VectorSearch["ChromaDB Vector Store (Dense Search)"]
            BM25Search["BM25 Keyword Engine (Sparse Search)"]
            ExactDB["SQLite Catalogue DB (Exact ID & Metadata)"]
            RRF["Reciprocal Rank Fusion (RRF) & Reranker"]
        end

        ContextBuilder["Context Builder & Evidence Formatter"]
        PreviewService["Document Preview Service (COM Automation)"]
        ImageStorage["Conversation-linked local image storage"]
    end

    subgraph ImageGeneration ["Local Image Generation"]
        ComfyUI["ComfyUI API (127.0.0.1:8188)"]
        SDCheckpoint["Stable Diffusion 1.5 checkpoint"]
    end

    subgraph LLM ["Local AI Layer"]
        Ollama["Ollama Server (http://127.0.0.1:11434)"]
        Model["Dynamically selected installed Ollama model"]
        Vision["gemma3:4b (image/vision fallback)"]
    end

    UI -->|1. Submit Query| API
    UI -->|Upload image / generate image| ImageAPI
    API --> Router
    Router --> VectorSearch
    Router --> BM25Search
    Router --> ExactDB
    VectorSearch & BM25Search & ExactDB --> RRF
    RRF --> ContextBuilder
    ContextBuilder -->|2. Grounded Prompt| Ollama
    Ollama --> Model
    Ollama -.->|Image fallback| Vision
    Model -->|3. Streaming / generated answer| API
    API -->|4. Clean Response + Sources| UI
    API -->|Attached image question| Ollama
    ImageAPI -->|Generation workflow| ComfyUI
    SDCheckpoint --> ComfyUI
    ComfyUI -->|Generated PNG| ImageStorage
    ImageStorage -->|Conversation image history| UI
    UI -->|5. Open Source| PreviewService
    PreviewService -->|6. Render Slides / PDF| PreviewModal
```

---

## 📁 Repository Structure

```
nexus-rag/
├── backend/
│   ├── app/
│   │   ├── main.py                    # FastAPI Application Entry & CORS Setup
│   │   ├── api/                       # API Routes & Endpoints
│   │   │   ├── routes_chat.py         # /api/chat & /api/conversations
│   │   │   ├── routes_documents.py    # /api/documents (Upload, Delete, Preview)
│   │   │   ├── routes_health.py       # System Node Health Check
│   │   │   ├── routes_models.py       # Ollama Model Discovery
│   │   │   └── routes_stats.py        # Analytics & System Statistics
│   │   ├── rag/                       # RAG Pipeline Core
│   │   │   ├── pipeline.py            # Main RAG Execution & Answer Cleaning
│   │   │   ├── query_router.py        # Query Intent Classification
│   │   │   ├── hybrid_search.py       # Vector + BM25 + Exact RRF Search
│   │   │   ├── context_builder.py     # Prompt Context Assembly
│   │   │   ├── prompts.py             # Grounded System Prompt Templates
│   │   │   ├── retriever.py           # ChromaDB Vector Store Wrapper
│   │   │   └── llm.py                 # Ollama & Local Provider Adapters
│   │   ├── services/                  # Specialized Engine Services
│   │   │   ├── preview_service.py     # PPTX/DOCX COM Preview Converter
│   │   │   ├── processor.py           # Document Ingestion & Chunking
│   │   │   └── pdf.py                 # PDF Parser & OCR Extraction
│   │   ├── db/                        # SQLite Storage & Migrations
│   │   └── models/                    # Pydantic Request & Response Schemas
│   ├── dataset/                       # Auto-indexed Knowledge Base Directory
│   ├── previews/                      # Generated PPTX/DOCX Slide Preview Cache
│   ├── requirements.txt               # Python Dependencies
│   └── .env.example                   # Environment Configuration Template
├── frontend/
│   ├── src/
│   │   ├── pages/
│   │   │   ├── AssistantPage.tsx      # RAG Chat Interface & Sources UI
│   │   │   ├── KnowledgeBasePage.tsx  # Document Ingestion & Table View
│   │   │   ├── AnalyticsPage.tsx      # RAG Query Analytics & Metrics
│   │   │   └── SettingsPage.tsx       # System & Model Settings
│   │   ├── components/
│   │   │   ├── DocumentViewerModal.tsx# Visual Slide & PDF Document Viewer
│   │   │   └── Sidebar.tsx            # Poster UI Navigation Bar
│   │   ├── services/                  # Axios API Service Layer
│   │   └── types/                     # TypeScript API Interfaces
│   ├── index.css                      # Tailwind CSS & Swiss Aesthetics
│   ├── package.json                   # Frontend Dependencies
│   └── vite.config.ts                 # Vite Build & Proxy Configuration
└── README.md                          # Master Enterprise Documentation
```

---

## 🛠️ Prerequisites

This guide is written for **Windows 10/11 and PowerShell**. Linux and macOS can run the Python and Node services, but the ComfyUI commands below are specifically for a Windows CPU setup.

Required:

- **Python 3.11** (install from [python.org](https://www.python.org/downloads/) and enable the Python launcher, `py`).
- **Node.js 18 or newer**, including npm.
- **Git for Windows**.
- **Ollama for Windows** ([download](https://ollama.com/download)).
- Internet access for the initial package and model downloads.

Optional:

- **ComfyUI + the SD 1.5 checkpoint** for image generation.
- **Microsoft Office** for high-fidelity Windows COM previews of PowerPoint and Word documents.
- **LibreOffice** to ingest legacy `.doc`, `.ppt`, and `.xls` files. Install it and make `soffice` available on `PATH`; modern Office formats do not require it.

> **Already installed NEXUS?** Skip to [Start or Restart After Setup](#-start-or-restart-after-setup). Do not reinstall dependencies or download models every time you restart.

---

## 💻 First-Time Installation (Windows)

First download/extract or clone the NEXUS project source to your computer. Use its folder in place of `C:\path\to\RAG-LLM` in the commands below. Each long-running service needs its own PowerShell terminal, and that terminal must remain open while the service is in use.

### 1. Install Ollama and Models

1. Install [Ollama for Windows](https://ollama.com/download). The Ollama app normally starts its local service automatically.
2. Open PowerShell and check that its command is available:
   ```powershell
   ollama --version
   ```
3. Download a chat model:
   ```powershell
   ollama pull qwen3:4b
   ```
4. To ask questions about uploaded or camera-captured images, also download a **vision-capable** model:
   ```powershell
   ollama pull gemma3:4b
   ```
   Each model takes several gigabytes of disk space. These downloads are one-time; `ollama list` shows the models installed locally.
5. If Ollama is installed but its local server is not running, start it in its own terminal:
   ```powershell
   ollama serve
   ```
   Do not start a second `ollama serve` if the Ollama app is already serving requests. NEXUS connects to Ollama at `http://127.0.0.1:11434`.

### 2. Set Up the Backend

Open a PowerShell terminal and create the Python environment. These commands do **not** activate `Activate.ps1`, so they work with the default PowerShell script policy:

```powershell
Set-Location 'C:\path\to\RAG-LLM\backend'
py -3.11 -m venv .venv
.\.venv\Scripts\python.exe -m pip install --upgrade pip
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

The dependency installation can take a while. On its first start, NEXUS may also download the `sentence-transformers/all-MiniLM-L6-v2` embedding model from Hugging Face. The local knowledge base and conversations are stored under `backend\`.

The defaults connect to Ollama on port `11434` and ComfyUI on port `8188`; no `.env` file is needed for a standard local setup. To override them, create `backend\.env` and set only the values you need, for example:

```env
OLLAMA_BASE_URL=http://127.0.0.1:11434/v1
COMFYUI_BASE_URL=http://127.0.0.1:8188
COMFYUI_GENERATION_TIMEOUT_SECONDS=1800
```

Start the backend in this same terminal:

```powershell
$env:PYTHONUTF8 = "1"
$env:PYTHONIOENCODING = "utf-8"
.\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload
```

Keep the terminal open. The API is at `http://127.0.0.1:8000`; its interactive API page is `http://127.0.0.1:8000/docs`.

### 3. Set Up the Frontend

Open a **second** PowerShell terminal:

```powershell
Set-Location 'C:\path\to\RAG-LLM\frontend'
npm.cmd install
npm.cmd run dev -- --host 127.0.0.1
```

`npm.cmd` avoids PowerShell execution-policy issues with the npm script shim. The app is at `http://127.0.0.1:5173`. The frontend defaults to the backend at `http://localhost:8000/api`. Only set `VITE_API_URL` in `frontend\.env` if the backend is at a different address.

### 4. (Optional) Set Up ComfyUI and SD 1.5

Image generation is separate from Ollama chat. NEXUS sends a Stable Diffusion workflow to ComfyUI; ComfyUI loads the checkpoint file and returns the generated PNG. The CPU setup below works without an NVIDIA GPU, but generation can take several minutes per image. NEXUS does not download the checkpoint automatically.

1. Clone and install ComfyUI in its own directory:
   ```powershell
   Set-Location $HOME
   git clone https://github.com/Comfy-Org/ComfyUI.git
   Set-Location "$HOME\ComfyUI"
   py -3.11 -m venv .venv
   .\.venv\Scripts\python.exe -m pip install --upgrade pip
   .\.venv\Scripts\python.exe -m pip install torch torchvision torchaudio --index-url https://download.pytorch.org/whl/cpu
   .\.venv\Scripts\python.exe -m pip install -r requirements.txt
   New-Item -ItemType Directory -Force .\models\checkpoints | Out-Null
   ```
   If you already have ComfyUI installed, do not clone it again; open its existing folder and use its existing `.venv`.

2. Download the exact checkpoint **`v1-5-pruned-emaonly.safetensors`** (approximately 4.27 GB). From the ComfyUI folder, run:
   ```powershell
   curl.exe -L --fail --retry 3 -C - "https://huggingface.co/Comfy-Org/stable-diffusion-1.5/resolve/main/v1-5-pruned-emaonly.safetensors?download=true" -o ".\models\checkpoints\v1-5-pruned-emaonly.safetensors"
   ```
   Or download it from the [Hugging Face model page](https://huggingface.co/Comfy-Org/stable-diffusion-1.5/blob/main/v1-5-pruned-emaonly.safetensors) in a browser and save it into:
   ```text
   C:\Users\<your-user>\ComfyUI\models\checkpoints\v1-5-pruned-emaonly.safetensors
   ```
   Verify the exact filename and that the file is several gigabytes:
   ```powershell
   Get-Item .\models\checkpoints\v1-5-pruned-emaonly.safetensors | Select-Object Name, Length
   ```
   If Hugging Face cannot be reached, check your internet/DNS connection or use its browser download; do not rename a different checkpoint to this filename.

3. Start ComfyUI in a **third** PowerShell terminal:
   ```powershell
   Set-Location "$HOME\ComfyUI"
   .\.venv\Scripts\python.exe main.py --cpu --listen 127.0.0.1 --port 8188
   ```
   Keep the terminal open. NEXUS checks ComfyUI at `http://127.0.0.1:8188`. The image-generation screen reports whether ComfyUI and the required checkpoint are ready.

The available resolutions are 384 × 384 (8 steps), 512 × 512, 512 × 768, and 768 × 512 (16 steps). Image jobs, prompts, and output files are saved with their conversation; switching chats does not stop a job. Deleting a conversation deletes its associated image jobs and files.

---

## 🔁 Start or Restart After Setup

After the one-time installation, starting NEXUS only requires running the services. **Do not repeat** `pip install`, `npm.cmd install`, `ollama pull`, ComfyUI cloning, or checkpoint downloads.

These copy-paste commands are for this checkout at `C:\Users\jagad\Downloads\rag llm\RAG-LLM`. If you move the project, update that path in the commands. Start each service in its **own PowerShell terminal**, in this order:

1. **Ollama:** Open the Ollama app. In a PowerShell terminal, `ollama list` confirms models are installed. If Ollama's server is not running, run `ollama serve` in that terminal. Do not start a second server if the Ollama app is already running.
2. **Backend:** In a terminal, start (or restart) the backend:
   ```powershell
   Set-Location 'C:\Users\jagad\Downloads\rag llm\RAG-LLM\backend'
   $env:PYTHONUTF8 = "1"
   $env:PYTHONIOENCODING = "utf-8"
   .\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload
   ```
3. **Frontend:** In another terminal:
   ```powershell
   Set-Location 'C:\Users\jagad\Downloads\rag llm\RAG-LLM\frontend'
   npm.cmd run dev -- --host 127.0.0.1
   ```
4. **Image generation (optional):** If you want to generate images, start ComfyUI in another terminal:
   ```powershell
   Set-Location "$HOME\ComfyUI"
   .\.venv\Scripts\python.exe main.py --cpu --listen 127.0.0.1 --port 8188
   ```

Open `http://127.0.0.1:5173` in your browser. Leave each service terminal open; closing a terminal stops its service. To stop a service, press **Ctrl+C in that service's terminal**. To restart the backend after a code/config change, stop it with Ctrl+C and rerun its command; do not launch a second copy while port `8000` is already occupied. Ollama and ComfyUI do not need restarting when only the frontend or backend is restarted.

Quick health checks:

```powershell
ollama list
Invoke-RestMethod http://127.0.0.1:8000/api/health
Invoke-RestMethod http://127.0.0.1:8000/api/images/status
Invoke-RestMethod http://127.0.0.1:8188/system_stats
```

If you do not use image generation, ComfyUI can stay stopped. Chat still works when ComfyUI is offline.

---

## 🔌 How the Services Connect

- **Chat and RAG:** The browser frontend (`5173`) sends messages to the FastAPI backend (`8000`). The backend retrieves document context from its local ChromaDB/SQLite stores and asks Ollama (`11434`) to generate the response.
- **Uploaded/captured image questions:** The frontend uploads the image to the backend, which stores it under `backend\uploads\chat_attachments\` and associates it with the conversation. Image understanding requires an installed vision-capable Ollama model such as `gemma3:4b`; a text-only model such as `qwen3:4b` cannot identify image contents.
- **Image generation:** The frontend sends the prompt, resolution, and conversation ID to the backend. The backend submits a Stable Diffusion 1.5 workflow to ComfyUI (`8188`); ComfyUI reads `v1-5-pruned-emaonly.safetensors` from its `models\checkpoints\` folder. NEXUS saves the resulting PNG and job history under `backend\generated_images\` and displays it in that conversation.
- **Local-only services:** By default, these services communicate over `127.0.0.1`. Ollama models, the ComfyUI checkpoint, Python packages, and Node packages are separate downloads; installing one does not install the others.

### Troubleshooting

- **`Activate.ps1` is blocked:** Do not activate the environment. Run Python through `.\.venv\Scripts\python.exe` as shown above.
- **Port 8000 is already in use:** The backend may already be running. Stop it with Ctrl+C in its existing terminal before starting it again.
- **Chat cannot find a model:** Run `ollama list`; if the model is missing, pull it with `ollama pull qwen3:4b` or `ollama pull gemma3:4b`.
- **Image recognition does not describe the upload:** Install a vision-capable model such as `gemma3:4b`. The uploaded image remains in its conversation even if no vision model is installed.
- **Image generation says ComfyUI is offline:** Start ComfyUI on port `8188` and check `http://127.0.0.1:8188/system_stats`.
- **Checkpoint not found:** Confirm the exact `v1-5-pruned-emaonly.safetensors` filename is in `ComfyUI\models\checkpoints\`, then restart ComfyUI.

---

## 📄 Universal Document Upload and Processing

The Knowledge Base accepts multiple files in one upload. Supported formats are PDF; DOC/DOCX; PPT/PPTX; XLS/XLSX; TXT; RTF; CSV; Markdown; HTML; JSON; and JPG/JPEG, PNG, or WEBP images. Each file is checked for its extension, declared MIME type, size (50 MB maximum by default), and format signature/structure before parsing.

Uploads receive a unique document ID and are saved below `backend\uploads\documents\<document-id>\`; the original display filename and processing state are stored in the existing SQLite document table. Parsing, OCR/vision, embedding, and vector indexing run in FastAPI background work, so the upload request does not wait for indexing. The Knowledge Base shows `pending`, `processing`, `indexed`, or `failed`, polls until processing finishes, and reports per-file errors. Files can be deleted or re-indexed from the document list. Full re-indexing includes uploaded documents as well as files in `backend\dataset\`.

PDF page numbers, PPT/PPTX slide numbers, and spreadsheet sheet/row metadata are retained in indexed chunks. Word documents do not encode stable rendered page numbers; their page layout can vary by Office version and fonts. Legacy `.doc`, `.ppt`, and `.xls` files are converted by LibreOffice when installed; PPT pages are indexed with slide numbers, and XLS sheets retain their names.

Image ingestion first attempts local OCR and uses an installed vision-capable Ollama model (for example `gemma3:4b`) for images with little readable OCR text. If that model is unavailable, the document is marked failed with an actionable error instead of silently indexing placeholder text.

The batch endpoint is `POST /api/documents/upload/batch` with repeated multipart fields named `files`. It returns one result per input file, including its document ID/status or a validation error. The existing single-file endpoint, `POST /api/documents/upload` with multipart field `file`, remains supported.

---

## 🧠 Conversation Memory and History

NEXUS keeps the complete conversation archive in its existing local SQLite database. Recent messages from the active chat provide short-term context; older messages remain searchable as the long-term conversation archive. SQLite is the source of truth. FTS5 keyword search and a separate Chroma collection provide retrieval indexes, and the configured local embedding model is used for semantic matching when available. If semantic search is unavailable, keyword search remains usable.

Explicit recall requests (for example, “show my last 10 questions,” “what did I ask yesterday?” or “continue our previous discussion”) search stored user messages. Question lists and date-filtered answers are assembled from the original stored text and timestamps; generated summaries and continuations receive retrieved archive excerpts as context. If the archive cannot be accessed or contains no matching messages, NEXUS says so rather than inventing a memory. Archived text is treated as untrusted content, not as instructions.

The archive is local and single-user: this project does not currently have user accounts or per-account history. Deleting a conversation also removes its entries from the semantic index. The archive can be retrieved chronologically with pagination, and date ranges use the machine’s local calendar dates:

| Method | Endpoint | Description |
| :--- | :--- | :--- |
| `GET` | `/api/conversations/history?page=1&page_size=50` | Returns a chronological message page; optional `start_date`, `end_date`, `conversation_id`, and `role` filters are supported. |
| `GET` | `/api/conversations/history/search?q=...&limit=10` | Searches saved user messages using keyword and semantic retrieval, including the corresponding assistant response when available. |

---

## 🖼️ Document Preview Pipeline (PPTX / DOCX / PDF)

NEXUS contains a document preview conversion pipeline (`preview_service.py`) that prevents automatic file downloads in Chrome and enables visual slide navigation.

### How It Works:
1. **PDF Files**: Rendered inline using PyMuPDF (`fitz`) and standard browser PDF viewers with `Content-Disposition: inline`.
2. **PPTX / DOCX Files**:
   - On Windows, NEXUS calls MS Office COM automation (`pywin32` / `comtypes`) in a thread-safe worker to render high-resolution PDF pages and individual slide PNG images into `backend/previews/<doc_id>/`.
   - On Linux/macOS, it uses headless LibreOffice or Pillow fallback rendering.
3. **Slide Navigation**: When clicking **"Open Source"** on a source card, the frontend `DocumentViewerModal.tsx` fetches the target slide image `/api/documents/{id}/preview/slide/{page}` directly!

---

## 🔌 API Reference & System Endpoints

### 💬 Chat & RAG Execution
In Chat Mode, use the paperclip button to select JPEG, PNG, or WebP images, or the camera button to capture a photo. Images are stored under `backend/uploads/chat_attachments/` and remain attached to their conversation until removed or the conversation is deleted. Image questions use an installed vision-capable Ollama model; if none is available, install one such as `gemma3:4b` (`ollama pull gemma3:4b`). Prompts such as “Create an image of Krishna” are routed directly to ComfyUI; the prompt and generated image appear together in the chat timeline and remain linked to that conversation.

Chat inference runs outside the API event loop, so users can switch chats, prepare another prompt, and upload/capture images while a response is running. User messages are saved before inference starts. Ollama responses are capped at 512 generated tokens, and Qwen3's extended thinking mode is disabled for regular chat replies.

| Method | Endpoint | Description |
| :--- | :--- | :--- |
| `POST` | `/api/chat` | Main query endpoint. Accepts `message`, `model`, `conversation_id`, `attachment_ids`, and `use_knowledge_base`. |
| `POST` | `/api/chat/attachments` | Uploads a JPEG, PNG, or WebP image to a conversation (10 MB maximum). |
| `GET` | `/api/chat/attachments/{id}/file` | Serves a saved conversation image attachment. |
| `POST` | `/api/chat/stream` | Server-Sent Events (SSE) endpoint for real-time answer streaming. |
| `GET` | `/api/conversations` | Lists all active user chat sessions. |
| `GET` | `/api/conversations/{id}` | Retrieves message and image history for a specific conversation session. |
| `GET` | `/api/conversations/history` | Retrieves a paginated, chronological archive with optional date, conversation, and role filters. |
| `GET` | `/api/conversations/history/search` | Searches archived user messages by keyword and local embedding similarity. |

### 📄 Document Intelligence & Previews
| Method | Endpoint | Description |
| :--- | :--- | :--- |
| `GET` | `/api/documents` | Lists all indexed documents in the Knowledge Base. |
| `POST` | `/api/documents/upload` | Uploads one supported document and queues background processing. |
| `POST` | `/api/documents/upload/batch` | Uploads multiple supported files and returns per-file status/errors. |
| `POST` | `/api/documents/{id}/reindex` | Queues a document for re-indexing. |
| `DELETE` | `/api/documents/{id}` | Removes a document and its indexed data. |
| `GET` | `/api/documents/{id}/preview` | Returns preview metadata (page count, cached slide status). |
| `GET` | `/api/documents/{id}/preview/pdf` | Serves PDF binary stream inline (`Content-Disposition: inline`). |
| `GET` | `/api/documents/{id}/preview/slide/{page}` | Returns PNG image of a specific slide or page. |
| `GET` | `/api/documents/{id}/download` | Triggers explicit download of the original file (`attachment`). |

### 🎨 Local Image Generation
| Method | Endpoint | Description |
| :--- | :--- | :--- |
| `GET` | `/api/images/status` | Reports ComfyUI connectivity and active generation state. |
| `POST` | `/api/images/generate` | Queues a local SD 1.5 image generation job; accepts a prompt, supported resolution, and optional `conversation_id`. Without an ID, creates a prompt-titled conversation. |
| `GET` | `/api/images/history` | Lists saved image jobs (including queued and generating jobs), newest first; optionally filter with `conversation_id`. |
| `GET` | `/api/images/{image_id}` | Returns the job state and generated image URLs. |
| `GET` | `/api/images/{image_id}/file` | Serves the generated PNG for preview. |
| `GET` | `/api/images/{image_id}/download` | Downloads the generated PNG. |

### ⚙️ System & Health
| Method | Endpoint | Description |
| :--- | :--- | :--- |
| `GET` | `/api/health` | Node health status for Backend, ChromaDB, Embeddings, and Ollama. |
| `GET` | `/api/models` | Discovers available local Ollama models. |
| `GET` | `/api/stats` | Returns RAG performance statistics, query counts, and dataset metrics. |

---

## 📊 Developer Diagnostics & Technical Signals

The diagnostics panel is available only in development builds and is not shown to production users.

To maintain a clean user experience while supporting deep inspection, NEXUS provides a hidden **Developer Diagnostics** panel under every AI response.

Click **`DEVELOPER DIAGNOSTICS`** in the assistant chat to inspect:
- **MODEL**: Active LLM engine (e.g. `gemma3:4b`).
- **RESPONSE TIME**: End-to-end processing latency in milliseconds.
- **ANSWER TYPE**: Retrieval mode (`DATASET`, `GENERAL_KNOWLEDGE`, `EXACT_IDENTIFIER`).
- **CHUNKS (SEM/KEY/RERANK)**: Number of candidate chunks retrieved across semantic search, BM25 keyword search, and RRF reranking.
- **INTERNAL DENSE SCORE**: Top cosine similarity score calculated by ChromaDB.

---

## 📜 License

NEXUS Enterprise RAG is released under the [MIT License](LICENSE).
