# Local Bot Studio by Launch Tavern (v1.9.0)

**Local Bot Studio** is a free, private chat app for AI models that run on your own computer. Your chats, files, and settings stay on your computer. No account, no subscription, and no cloud required.

It works with any local server that speaks the OpenAI-compatible API, including **llama.cpp's `llama-server`** and **Magnitude** (for example running **Mistral 5 Nano 95B**).

---

## What's New in v1.9.0

- **"What Fits My GPU?" Auto Model Recommender + Live VRAM Gauge:** Auto-detects your GPU VRAM, live GPU power draw (Watts), and system RAM on launch (including NVIDIA, AMD, Apple Silicon unified memory, and CPU-only rigs). Pick any of 7 hardware tiers (`CPU-only / <=4 GB` through `32 GB+ VRAM`) to get the top 3 fast recommended models with 1-click copy-paste commands for **Ollama**, **LM Studio**, and **llama.cpp**.
- **Side-by-Side Model Arena + Live GPU Watts & Power Cost Share Card:** Run one prompt against two models side by side (Local vs Local or Local vs BYOK Cloud), compare `Speed (tok/s)`, TTFT, `Peak Temp (°C)`, `Live Draw (W)`, and `Power Cost vs Cloud`, and export a crisp 1200x675 shareable PNG card branded **Local Bot Studio by Launch Tavern**.
- **Works with 8+ local engines:** Ollama, LM Studio, llama.cpp, Magnitude, vLLM, KoboldCpp, LocalAI, and any OpenAI-compatible local server.

## Previously in v1.8.0

- **Built-in Store Tab:** Browse and install curated MCP connectors, one-click Starter Bots, and reusable Skill packs right inside the app, with category filters and live search. Built a useful MCP connector, starter bot, or skill? Use **Submit to Store** in the Store tab to open a community Store submission on GitHub for review.
- **Full MCP Connector Manager (stdio + HTTP/SSE):** Add any local stdio or remote Streamable HTTP/SSE MCP server, paste standard Cursor / Claude Desktop `mcpServers` JSON configs, click **Test & Discover Tools** to verify and cache tools, and let bots call MCP tools in live chat with automatic read-only approval or explicit Approve/Deny cards.
- **One-Click Browser Setup & Control:** Check Playwright Chromium / Chrome / Edge status, click **Install / Repair Browser** without touching a terminal, run a **1-Click Test Browser** check, toggle browser tools on/off, and pick Headless or Visible mode.
- **Paid Cloud Models (BYOK) Alongside Local Engines:** Quick-pick presets in **Settings -> + Add Model** for OpenAI, Anthropic Claude (native `/v1/messages` with streaming & tool calling), Google Gemini, xAI Grok, OpenRouter, DeepSeek, plus Ollama, LM Studio, llama.cpp, Magnitude, vLLM, KoboldCpp, and LocalAI. Every model shows a clear `[Local]` or `[Cloud]` badge.
- **Separated Local vs Cloud API Token Tracker:** The top-bar usage popover tracks free **Local tokens** (feeding `$ Saved vs Cloud`) separately from paid **Cloud API tokens** (session and all-time) so BYOK cloud turns never inflate local savings.
- **Local Knowledge Base (Zero-Docker PDF & Document Search):** Open **Knowledge -> Local Knowledge Base**, then drag and drop hundreds of PDFs, TXT, Markdown, CSV, JSON, and HTML files, or point **Index Local Folder** at a folder of documents to index them all in one click. Documents are chunked and indexed in SQLite FTS5 for instant BM25 full-text search with zero external services and zero Docker. PDFs are read with `pypdf`, which the installers add automatically. If `pypdf` is missing, a built-in reader handles simple PDFs, and a compressed PDF it cannot decode is rejected with a clear message instead of being indexed as unreadable text. An optional local embeddings boost can combine cosine similarity with BM25 when an embedding model is available on your local server. Search right in the tab to see highlighted passages with file and page citations, and any bot can call the read-only `search_knowledge_base` tool to answer questions across your documents with exact citations like [manual.pdf, p. 2].
- **App Color Themes and Temperature Readout Colors:** Open **Settings -> Appearance** to pick Dark, Light, Midnight, Forest, Amber, or High Contrast. Choose how GPU and CPU temperature readouts are colored: Auto, High Contrast, Cyan, Amber, or Matrix Green. Both choices are saved in your browser and restored on reload.

## Standout features

1. **Live GPU and CPU monitor, right in the app.** The header shows GPU temperature, VRAM use, GPU load, CPU temperature, and CPU load, updated every few seconds. It is built for long local AI runs. NVIDIA cards are read with `nvidia-smi`, AMD cards through the AMD driver sensors (Linux) or `rocm-smi` when installed. If a sensor cannot be read on your machine, the pill simply shows **N/A** instead of breaking. A thermal warning banner appears if the GPU goes above 85 C or the CPU above 90 C.
2. **Thinking Mode switcher: Medium / High / Extra High.** Pick how much the local model reasons before it answers, from the dropdown in the top bar.
3. **Real local agent tools out of the box.**
   - Live web search and web page fetch
   - CSV and file uploads (CSV, TXT, PDF, DOCX, XLSX and more), plus CSV/ZIP exports
   - Website builder with a clickable local preview
   - Optional staging preview upload (Hostinger staging or a WordPress staging site), always opt-in and always paused for your Approve/Deny click
4. **Works with both `llama-server` (llama.cpp) and Magnitude.** 100% local, zero subscriptions.
5. **Live tok/s + "$ Saved vs Cloud" ticker (new in v1.8.0).** The header shows how fast your model is generating, on every reply (streaming and non-streaming), next to the hardware monitor. It also keeps a running estimate of the cloud API money you saved by running locally, compared with $3 per 1M input tokens and $15 per 1M output tokens, for example `42.8 tok/s · Saved $1.24`. Click the ticker to see session vs all-time tokens, average tok/s, and a Reset button. All-time totals are saved locally and survive restarts.
6. **1-Click "Benchmark My Rig" share card (new in v1.8.0).** Click **Benchmark Rig** in the top bar. It runs 3 real prompts against your active model (Quick Chat, Reasoning, and Code / Structured Output) and measures time to first token (TTFT), average and peak tok/s, total tokens, and peak GPU/CPU temperature and VRAM. You get a dark-mode **Rig Score Card** stamped `Local Bot Studio by Launch Tavern · launchtavern.com/local-bot-studio`, with **Download PNG** and **Copy Stats** buttons.

## More features

- Several starter assistants: **General Assistant**, **Web & Content Builder**, and **Data & CSV Analyst**. Create your own, each with its own instructions.
- Saved chats with search, rename, and archive.
- Team handoff: type `@Web` or `@Data` in a chat to pass work to another assistant.
- Knowledge and memory blocks that every assistant can use.
- Scheduled routines and a simple task list.
- Approve/Deny cards before any file write or command runs. Deletes and dangerous system commands are hard-blocked.
- Optional cloud models (your own API key) if you want them. Local models need no keys.
- Dark and light themes, voice dictation, and read-aloud in supported browsers.

Local Bot Studio runs in any default browser (Edge, Firefox, Brave, Safari, Chrome, and others). The built-in mic dictation button works in Chrome, Edge, Brave, and Safari; Firefox users can use Windows Voice Typing (Win + H) or macOS Dictation.

---

## Cross-platform: Windows, macOS (Apple Silicon & Intel), and Linux

Local Bot Studio runs on **Windows**, **macOS (Apple Silicon and Intel)**, and **Linux**. It needs only **Python 3.10 or newer**. The installers also install `pypdf` from `requirements.txt` so PDFs from Chrome, Word, and LibreOffice are read correctly.

### Windows

**Step 1. Install Python 3.10 or newer** from [python.org](https://www.python.org/downloads/) if you do not have it. On the first installer screen, tick **Add python.exe to PATH**.

**Step 2. Double-click `install.bat`.** It checks Python, creates a private `.venv` folder, and installs the small optional extras.

**Step 3. Double-click `start.bat`.** It starts Local Bot Studio and opens [http://127.0.0.1:8765](http://127.0.0.1:8765) in your browser.

### macOS (Apple Silicon & Intel)

**Step 1. Install Python 3.10 or newer** from [python.org](https://www.python.org/downloads/) if you do not have it (or run `brew install python`).

**Step 2. Double-click `Local-Bot-Studio.command` in Finder.** On the first run it installs everything, then starts the app and opens your browser. If macOS says the file cannot be opened, right-click it, choose **Open**, then **Open** again. Or use Terminal:

```bash
chmod +x install.sh start.sh Local-Bot-Studio.command
./install.sh
./start.sh
```

### Linux

**Step 1. Make sure Python 3.10 or newer is installed** (`python3 --version`). On Debian/Ubuntu, install venv support if needed: `sudo apt install python3-venv`.

**Step 2. Install and start** from a terminal in the Local Bot Studio folder:

```bash
chmod +x install.sh start.sh
./install.sh
./start.sh
```

`start.sh` opens [http://127.0.0.1:8765](http://127.0.0.1:8765) in your browser. If it does not, open that address yourself. Press `Ctrl+C` in the terminal to stop the app.

---

## Connect a local model

### Option A: llama-server (llama.cpp)

1. Install [llama.cpp](https://github.com/ggml-org/llama.cpp) and download a GGUF model.
2. Start the server on port 8080:

   ```bash
   llama-server -m your-model.gguf --port 8080 -ngl 99
   ```

3. In Local Bot Studio, choose **Local llama-server (http://127.0.0.1:8080/v1)** in the Model dropdown.

Optional: if you want the **Start / Stop** button in the top bar to launch llama-server for you, set these environment variables before starting the app:

| Variable | What it is |
| --- | --- |
| `LOCAL_LLAMA_EXE` | Full path to `llama-server.exe` |
| `LOCAL_MODELS_DIR` | Folder that holds your `.gguf` files |
| `LOCAL_MODEL_FILE` | Full path to the default `.gguf` file |
| `LOCAL_LLAMA_PORT` | Port for llama-server (default `8080`) |

### Option B: Magnitude (for example Mistral 5 Nano 95B)

1. Install and open Magnitude, then load your model (for example Mistral 5 Nano 95B).
2. Magnitude serves an OpenAI-compatible endpoint at `http://127.0.0.1:10100/inference/v1`.
3. In Local Bot Studio, choose **Magnitude Local Server (http://127.0.0.1:10100/inference/v1)** in the Model dropdown.

If your Magnitude setup uses a different model name, open **Settings**, edit the Magnitude model profile, and set the model name to the one Magnitude shows.

---

## Thinking Mode: Medium / High / Extra High

Use the **Thinking** dropdown in the top bar:

- **Medium**: balanced speed and reasoning. Good default for everyday questions.
- **High**: more reasoning for harder questions, slower.
- **Extra High**: the most reasoning, for tricky planning, code, or analysis. Slowest.

Thinking controls are sent to local models. How much they change the answer depends on the model and server you use.

---

## Hardware monitor

The pill in the top bar looks like:

```
RTX 4070 62°C · 7.4/12.0 GB · 48%  |  CPU 55°C · 21%
```

- Yellow means warm (GPU 75 C or more, CPU 80 C or more).
- Red means hot (GPU 85 C or more, CPU 90 C or more), and a warning banner appears.
- **N/A** means that sensor is not readable on this computer. Everything else keeps working.
- Hover the pill to see full details, including RAM use.

The same data is available as JSON at `/api/hardware`.

---

## Optional staging preview

The website builder saves pages in the local `staging/` folder and gives you a preview link such as `http://localhost:8765/preview/my-site/`.

Uploading to a Hostinger staging site is optional and off until you configure it. Nothing is pre-filled. To enable it, set:

| Variable | What it is |
| --- | --- |
| `HOSTINGER_MCP_WRAPPER` | Path to your Hostinger staging MCP wrapper script (Node.js) |
| `HOSTINGER_API_TOKEN` | Your Hostinger API token (or set `HOSTINGER_TOKEN_ENV_FILE` to a `.env` file that holds it) |
| `HOSTINGER_ALLOWLIST_FILE` | Optional JSON allowlist of staging domains |

Uploads only go to staging domains, never to live sites, and always wait for your Approve/Deny click. Deletes are hard-blocked.

You can also add a WordPress staging site under **Settings & Integrations**.

---

## Where your data lives

Chats, settings, uploads, and built pages are stored next to the app in `data/`, `workspace/`, and `staging/`. They are never uploaded anywhere unless you approve a staging upload yourself. Set `BOT_STUDIO_DATA_DIR` to store app data somewhere else, and `BOT_STUDIO_PORT` to use a port other than 8765.

## Troubleshooting

- **"Offline · Local model server"**: start llama-server or Magnitude first, then wait a few seconds.
- **Port 8765 already in use**: set `BOT_STUDIO_PORT` to another port, for example 8766.
- **Python not found**: reinstall Python and tick **Add python.exe to PATH**, then run the installer again.

## License

MIT License. Copyright (c) 2026 Launch Tavern. See [LICENSE](LICENSE).

---

Built by [Launch Tavern](https://launchtavern.com/local-bot-studio).

## Support Local Bot Studio

Local Bot Studio is free and MIT open source. If it saved you money on cloud AI, an optional tip helps Launch Tavern fund ongoing updates and local AI tools.

- [Tip the Tavern](https://buy.stripe.com/6oU28sgsp12F6yUaFaasg0e)
