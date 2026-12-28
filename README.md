# Local Bot Studio v2.0.3 by Launch Tavern

**Skip the blank chat box and control your local AI studio from your desk or your phone.** Local Bot Studio is a free, MIT open-source AI studio that runs on your own computer. It opens with **3 pre-made specialist bots** ready to work, a **built-in Bot Store**, a **custom bot builder**, **Mobile Control PWA with local QR code pairing**, a **1-click Ollama Model Downloader with live VRAM fit badges**, **real tools** for web search, files, and documents, **What Fits My GPU?** model picks, a **Side-by-Side Model Arena**, and **live GPU and CPU stats**. Your chats, files, and settings stay on your machine. No account, no cloud relay, and no subscription.

Runs on **Windows**, **macOS (Apple Silicon and Intel)**, and **Linux**.

[**Download the v2.0.3 ZIP**](https://launchtavern.com/downloads/local-bot-studio-v2.0.3.zip) | [Official page](https://launchtavern.com/local-bot-studio/) | [Hugging Face Space](https://huggingface.co/spaces/launchtavern/local-bot-studio) | [SourceForge](https://sourceforge.net/projects/local-bot-studio/) | [Tip the Tavern](https://buy.stripe.com/6oU28sgsp12F6yUaFaasg0e)

For the exact current ZIP size and SHA-256 checksum, see the [latest GitHub release](https://github.com/launchtavern/local-bot-studio/releases/latest) or [launchtavern.com/local-bot-studio](https://launchtavern.com/local-bot-studio/).

## What is new in v2.0.3

- **New `csv_query` tool for large CSVs:** filter, sort (numeric-aware for prices and numbers), and inspect top-N rows with summary stats (including exact `$0.00` vs blank/missing price counts) on multi-thousand-row workspace CSVs, with automatic available-CSV hints if a filename is omitted.
- **4096-context overflow tool-call fix:** fixed streamed tool-call argument assembly in context-overflow recovery so chunks join cleanly by call index, plus automatic compact tool schemas and tighter token budgeting for 4096-context local servers.
- **100% native tool schema parity & richer `audit_url`:** registered `audit_url`, `csv_query`, and every built-in tool in the native OpenAI tool schema with zero prompt/schema drift, added redirect-chain, OpenGraph, JSON-LD error, and bot-challenge interstitial detection to `audit_url` and `browser_open`.
- **Heavy multi-bot concurrency hardening:** SQLite WAL + 15s busy timeout + atomic chat JSON saves, a bounded local-model inference queue so 25+ simultaneous bot runs queue gracefully while UI/API routes stay instant, active-endpoint `/api/health` detection, clean pre-first-token Stop/Cancel handling, and quiet client-disconnect handling.

### Included from v2.0.2

- **Full-catalog store export (`export_store_catalog`):** pull and export an entire WooCommerce or Shopify store (hundreds or thousands of products, up to 10,000 items) straight into a downloadable UTF-8 CSV in your workspace with title, SKU, price, regular price, sale price, currency, stock status, categories, vendor, URL, and image URL. Pagination runs automatically page by page, bypasses local model context limits, and returns a clean summary plus sample rows ready for `csv_query` and `csv_summary`.
- **Cleaner in-app update banner:** up-to-date users now keep a clean top bar even when an active update notice is published for older versions; the update banner appears only when a newer release is actually available.

### Included from v2.0.1

- **Full multi-product store searches:** raised store and search tool result budgets up to 14,000 chars so WooCommerce, Shopify, Amazon, and eBay searches return complete 30+ item priced product lists instead of cutting off after the first few items.
- **Smarter local-model tool calling & stall recovery:** added normalized `site:` domain parsing (handles quoted domains like `site:"example.com"`), native Harmony/Glimmer `to=<tool><|message|>{...}` tool-call execution with automatic control-token stripping, automatic recovery of collected priced results if a model stalls on a retry note, and strict per-chat `Enable Tools & MCP` enforcement.
- **Built-in `Strata (Local)` preset:** preconfigured at `http://127.0.0.1:8090/v1` (OpenAI-compatible). Note: Strata does not auto-start on reboot, so start Strata before chatting.

### Included from v2.0.0

- **Mobile Control PWA + QR Code Pairing (Opt-In, Secure by Default):** install Local Bot Studio right onto your iPhone or Android home screen with zero app store fees or cloud relays. Mobile Access is OFF by default (localhost-only). Turn it on in **Settings -> Mobile Control**, scan the locally generated SVG QR code (or enter the 6-digit pairing PIN) over Home Wi-Fi (LAN) or Tailscale, and chat, use voice input, watch live GPU temps, or tap Approve/Deny on remote tool actions from your phone. Includes brute-force lockout protection, HttpOnly session cookies, individual device revoke, and 1-click **Revoke All Phones**.
- **1-Click Ollama Model Downloader + Live VRAM Fit Badges:** open **Models** from the top bar, Settings, or "What Fits My GPU?" to see your installed Ollama models, browse a curated catalog of popular local models (Qwen, Llama, DeepSeek, Mistral, Gemma, Phi, Coding, and Vision), or pull any custom Ollama tag. Live **Fits Great**, **Tight Fit**, and **Too Large** badges compute automatically from your GPU VRAM (or system RAM in CPU mode), with streaming download progress, Cancel, Delete, and 1-click **Use Now**.
- **Chat History Search, Markdown & JSON Export, and Slash Commands:** search across conversation titles and message text directly from the sidebar, export any chat as clean Markdown (`.md`) or structured JSON (`.json`), and type `/` in the composer for instant starter prompts (`/summarize`, `/code`, `/compare`, `/audit`, `/seo`).

## 3 pre-made specialist bots, ready out of the box

Three specialists are set up the moment the app opens:

- **General Assistant** (Everyday Help and Planning): everyday questions, planning, writing, and research, using web search, web fetch, files, and CSV when they help.
- **Web & Content Builder** (Websites, Pages and Articles): builds clean, responsive pages with a clickable local preview, and writes articles, landing pages, and product copy.
- **Data & CSV Analyst** (Spreadsheets, CSVs and Research): reads uploaded files, summarizes columns, row counts, missing values, and key numbers, and builds CSV or ZIP exports.

Type `@Web` or `@Data` in a chat to hand work to another bot on the team.

## Built-in Bot Store + Submit to Store

Open the **Store** tab to browse and install more helpers in one click, with category filters and live search:

- **6 Starter Bots:** Web Researcher, Code Assistant, Content & SEO Writer, Data & CSV Analyst, Browser Automator, and Daily Digest & Monitor.
- **12 curated MCP connectors:** Filesystem, Playwright Browser, GitHub, Fetch / Web Reader, SQLite, Memory / Knowledge Graph, Brave Search, Notion, Slack, PostgreSQL, Sequential Thinking, and Custom MCP Server.
- **5 Skill packs:** Web Fact-Check, CSV Cleaner, Page SEO Audit, Code Review Checklist, and Meeting Notes Summary.

Built a useful connector, starter bot, or skill? Click **Submit to Store** to open a community Store submission on GitHub for review.

## Custom bot builder

Click **+ Bot** to create a specialist of your own. Give it a name, a role, an emoji and color for its avatar, a default engine and model, and its own system prompt. Turn tools on or off for each chat, and edit or delete any bot later.

## Real built-in tools

Bots can do real work, not just chat:

- **Web tools:** live web search, store search across Shopify, WooCommerce, Amazon, and eBay, full-catalog store CSV export (`export_store_catalog`) for pulling 800 to 10,000+ products from WooCommerce or Shopify stores, and web page fetch, plus a built-in browser for pages that need JavaScript. One-click browser setup installs or repairs the browser engine without a terminal.
- **File tools:** read local files and list folders, read and write workspace files, attach or drag and drop uploads (CSV, TXT, PDF, DOCX, XLSX and more), summarize CSVs, and create CSV or ZIP exports.
- **Website builder:** builds pages with a clickable local preview and ZIP packaging.
- **Local Knowledge Base:** index hundreds of PDFs, TXT, Markdown, CSV, JSON, and HTML files, or a whole folder, then search them with exact file and page citations.
- **MCP tools:** a full MCP connector manager for local or remote MCP servers, including any connector added from the Store.
- **Safety first:** Approve/Deny cards appear before any file write, mutating MCP tool, or command runs (including from your paired phone), untrusted web data is fenced, secrets are redacted, and dangerous system commands are hard-blocked.

## What Fits My GPU? and Side-by-Side Model Arena

- **"What Fits My GPU?" auto model recommender + live VRAM gauge:** detects your GPU VRAM and system RAM on launch and suggests the top 3 fast models for your rig, with one-click copy-paste commands for Ollama, LM Studio, and llama.cpp, plus a direct jump into the 1-Click Ollama Downloader.
- **Side-by-Side Model Arena + live GPU watts and power cost share card:** run one prompt against two models, local vs local or local vs cloud, and compare speed, time to first token, peak temperature, live GPU watts, and power cost vs cloud. Export the comparison as a PNG card.

## Live hardware telemetry, speed, and benchmarks

- **Live GPU and CPU telemetry:** the top bar shows GPU temperature, VRAM use, GPU load, CPU temperature, and CPU load every few seconds, with GPU power draw in watts and RAM in the details. A warning banner appears if the GPU passes 85 C or the CPU passes 90 C.
- **Custom temperature colors:** pick how the temperature readouts are colored: Auto, High Contrast, Cyan, Amber, or Matrix Green.
- **Live tok/s and "$ Saved vs Cloud" ticker:** see how fast your model writes on every reply, next to a running estimate of the cloud API money saved by running locally. Click the ticker for session and all-time totals.
- **1-Click "Benchmark My Rig" PNG share card:** runs 3 real prompts (Quick Chat, Reasoning, and Code / Structured Output), measures speed, time to first token, and peak temperatures, and builds a Rig Score Card to download as a PNG or copy as stats.

## Daily-driver polish

- **Voice input:** dictate prompts with the mic button in Chrome, Edge, Brave, and Safari. On Firefox, use Windows Voice Typing (Win + H) or macOS Dictation. Turn on **Read Aloud** to hear replies.
- **6 color themes:** Dark, Light, Midnight, Forest, Amber, and High Contrast.
- **Thinking controls:** Medium (default), High, or Extra High, to choose how much the local model reasons before it answers.
- **Cross-platform:** Windows, macOS (Apple Silicon and Intel), and Linux, with Python 3.10 or newer.

## Works with 9+ local engines

**Ollama**, **LM Studio**, **llama.cpp**, **Strata** (`http://127.0.0.1:8090/v1`, note: Strata does not auto-start on reboot), **Magnitude**, **vLLM**, **KoboldCpp**, **LocalAI**, and any OpenAI-compatible local server. Local models need no API keys.

Optional paid cloud models work with your own API key: OpenAI, Anthropic Claude, Google Gemini, xAI Grok, OpenRouter, and DeepSeek. Local and cloud tokens are tracked separately.

## More built in

- Saved chats with full-text search, rename, archive, Markdown (`.md`) and JSON (`.json`) export, and slash commands.
- Knowledge and memory blocks that every bot can use.
- Scheduled routines and a team task list.

## Install

Local Bot Studio needs **Python 3.10 or newer**. Download and unpack the ZIP, then follow the steps for your system.

**Important:** Use **Extract All** (or unzip) to unpack the ZIP into a regular folder first. Do not run `start.bat`, `install.bat`, or the other launchers from inside the ZIP preview window, because the app cannot start from there.

### Windows

1. Install Python 3.10 or newer from [python.org](https://www.python.org/downloads/) if needed. On the first installer screen, tick **Add python.exe to PATH**.
2. Double-click `install.bat`.
3. Double-click `start.bat`. Local Bot Studio starts and opens in your browser.

### macOS (Apple Silicon and Intel)

1. Install Python 3.10 or newer if needed (or run `brew install python`).
2. Double-click `Local-Bot-Studio.command` in Finder. The first run installs everything, then starts the app and opens your browser. If macOS says the file cannot be opened, right-click it, choose **Open**, then **Open** again.

### Linux

1. Check that Python 3.10 or newer is installed (`python3 --version`). On Debian/Ubuntu, install venv support if needed: `sudo apt install python3-venv`.
2. In the Local Bot Studio folder, run `chmod +x install.sh start.sh`.
3. Run `./install.sh`, then `./start.sh`. The app opens in your browser. Press `Ctrl+C` in the terminal to stop it.

## Download v2.0.3

- **Direct ZIP:** [local-bot-studio-v2.0.3.zip](https://launchtavern.com/downloads/local-bot-studio-v2.0.3.zip) (MIT License)
- **Official page:** [launchtavern.com/local-bot-studio](https://launchtavern.com/local-bot-studio/)
- **Hugging Face Space:** [huggingface.co/spaces/launchtavern/local-bot-studio](https://huggingface.co/spaces/launchtavern/local-bot-studio)
- **SourceForge:** [sourceforge.net/projects/local-bot-studio](https://sourceforge.net/projects/local-bot-studio/)
- **Releases:** [github.com/launchtavern/local-bot-studio/releases](https://github.com/launchtavern/local-bot-studio/releases)

## License

MIT License. Copyright (c) 2026 Launch Tavern. See [LICENSE](LICENSE).

## Support Local Bot Studio

Local Bot Studio is 100% free and open source. If it helps, an optional tip is welcome: [Tip the Tavern](https://buy.stripe.com/6oU28sgsp12F6yUaFaasg0e). Tips fund ongoing updates and new local AI tools.

Built by [Launch Tavern](https://launchtavern.com/local-bot-studio/).
