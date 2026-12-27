# Local Bot Studio v2.0.0 by Launch Tavern

**Skip the blank chat box.** Local Bot Studio is a free, MIT open-source AI studio that runs on your own computer. It opens with **3 pre-made specialist bots** ready to work, a **built-in Bot Store + Submit to Store**, a **custom bot builder**, and **real built-in tools** for live web and product search, files, and documents. Version 2.0.0 adds **Mobile Control PWA + QR Code Pairing**, a **1-Click Ollama Model Downloader with Live VRAM Fit Badges**, **Stop/Cancel mid-generation**, **Chat History Search + Markdown/JSON Export + Slash Commands**, and a **read-only, zero-telemetry update banner**, alongside **What Fits My GPU?**, **Side-by-Side Model Arena**, and **live GPU and CPU telemetry**. Your chats, files, and settings stay on your machine. No account and no subscription.

Runs on **Windows**, **macOS (Apple Silicon and Intel)**, and **Linux**.

[**Download the v2.0.0 ZIP**](https://launchtavern.com/downloads/local-bot-studio-v2.0.0.zip) (1,047.1 KB / 1,072,251 bytes) | [Official page](https://launchtavern.com/local-bot-studio/) | [Hugging Face Space](https://huggingface.co/spaces/launchtavern/local-bot-studio) | [SourceForge](https://sourceforge.net/projects/local-bot-studio/) | [Tip the Tavern](https://buy.stripe.com/6oU28sgsp12F6yUaFaasg0e)

**Feedback & Support:** [GitHub Issues](https://github.com/launchtavern/local-bot-studio/issues) | [support@launchtavern.com](mailto:support@launchtavern.com)

- **Version:** `2.0.0` (30 files)
- **Exact Size:** `1,072,251` bytes (`1,047.1 KB`)
- **SHA-256:** `c4240d84954df79cf562b671dae1b943adfb579e8e528d5c60fe9c3ab521380a`

## What is new in v2.0.0

- **Mobile Control PWA + QR Code Pairing (Opt-In, Secure by Default):** install Local Bot Studio as a phone web app on your home Wi-Fi or Tailscale network. OFF by default (localhost-only `127.0.0.1`). Pair with a pure-local SVG QR code or single-use 6-digit PIN, backed by HttpOnly cookie / Bearer token auth, brute-force lockout, individual device revoke, and 1-click **Revoke All Phones**. Includes a mobile-first sticky composer, 1-tap voice mic, compact GPU pill, and remote Approve/Deny tool cards.
- **1-Click Ollama Model Downloader + Live VRAM Fit Badges:** open the **Models** modal from the top bar, Settings, or "What Fits My GPU?" to see installed models, browse a curated catalog (Qwen, Llama, DeepSeek, Mistral, Gemma, Phi, Coding, Vision), or pull any custom tag. Live **Fits Great**, **Tight Fit**, and **Too Large** badges are computed from your detected GPU VRAM (or RAM in CPU mode), with streaming progress, Cancel, Delete, and 1-click **Use Now**.
- **Stop / Cancel Mid-Generation:** while a reply is streaming, Send becomes an enabled **Stop** button. Clicking Stop immediately aborts the upstream model request so your local GPU stops generating right away, unlocks the composer, keeps any partial reply on screen with a small "Stopped" note, and works on desktop and paired phones.
- **Live Product & Shopping Search:** live shopping searches across Amazon, eBay, Shopify, WooCommerce, and general online stores return individual product listings with titles, prices, and direct product links, plus smarter web routing for HTML, landing page, and SEO prompts.
- **Chat History Search, Markdown & JSON Export, and Slash Commands:** full-text SQLite search across chat titles and message bodies, direct `.md` and `.json` export, and composer slash commands (`/summarize`, `/code`, `/compare`, `/audit`, `/seo`).
- **Read-Only, Zero-Telemetry Update Banner:** on startup, makes one plain GET request to a static version file on Launch Tavern without sending any user or machine data. Dismissible and high-contrast across all 6 themes.
- **Security & Mobile Hardening:** Host-header DNS-rebinding protection, CSRF checks on state-changing requests, strict JSON Content-Type validation, Ollama redirect blocking, and 44x44px minimum mobile tap targets.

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

- **Web & shopping tools:** live web search, live product search (Amazon, eBay, Shopify, WooCommerce, and general stores), web page fetch, and a built-in browser for JavaScript pages with one-click browser setup.
- **File tools:** read local files and list folders, read and write workspace files, attach or drag and drop uploads up to 15 MB (CSV, TXT, PDF, DOCX, XLSX and more), summarize CSVs, and create CSV or ZIP exports.
- **Website builder:** builds pages with a clickable local preview and ZIP packaging.
- **Local Knowledge Base:** index hundreds of PDFs, TXT, Markdown, CSV, JSON, and HTML files, or a whole folder, then search them with exact file and page citations.
- **MCP tools:** a full MCP connector manager for local or remote MCP servers, including any connector added from the Store.
- **Safety first:** Approve/Deny cards appear before any file write or command runs, and deletes and dangerous system commands are hard-blocked.

## What Fits My GPU?, Model Arena, and live telemetry

- **"What Fits My GPU?" auto model recommender + live VRAM gauge:** detects your GPU VRAM and system RAM on launch and suggests the top 3 fast models for your rig, with one-click pulls in Ollama and copy-paste commands for LM Studio and llama.cpp.
- **Side-by-Side Model Arena + live GPU watts and power cost share card:** run one prompt against two models, local vs local or local vs cloud, and compare speed, time to first token, peak temperature, live GPU watts, and power cost vs cloud. Export the comparison as a PNG card.
- **Live GPU and CPU telemetry:** live GPU temperature, VRAM use, GPU load, CPU temperature, CPU load, and GPU power draw in watts, with custom temperature colors and overheat warnings.
- **Live tok/s, "$ Saved vs Cloud" ticker, and 1-Click "Benchmark My Rig" PNG share card:** benchmark Quick Chat, Reasoning, and Code prompts and export a Rig Score Card PNG.

## Daily-driver polish

- **Voice input & Read Aloud:** dictate prompts with the mic button in Chrome, Edge, Brave, and Safari, and turn on **Read Aloud** to hear replies.
- **6 color themes:** Dark, Light, Midnight, Forest, Amber, and High Contrast.
- **Thinking controls:** Medium, High, or Extra High reasoning depth.
- **Works with 8+ local engines:** **Ollama**, **LM Studio**, **llama.cpp**, **Magnitude**, **vLLM**, **KoboldCpp**, **LocalAI**, and any OpenAI-compatible local server (no API keys needed). Optional cloud models work with your own API key (OpenAI, Anthropic Claude, Google Gemini, xAI Grok, OpenRouter, DeepSeek).

## Install

Local Bot Studio needs **Python 3.10 or newer**. Download and unpack the ZIP, then follow the steps for your system.

**Important:** Use Extract All (or unzip) to unpack the ZIP into a regular folder first. Do not run `start.bat`, `install.bat`, or the other launchers from inside the ZIP preview window, because the app cannot start from there.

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

## Download v2.0.0

- **Direct ZIP:** [local-bot-studio-v2.0.0.zip](https://launchtavern.com/downloads/local-bot-studio-v2.0.0.zip) (MIT License)
- **Official page:** [launchtavern.com/local-bot-studio](https://launchtavern.com/local-bot-studio/)
- **Hugging Face Space:** [huggingface.co/spaces/launchtavern/local-bot-studio](https://huggingface.co/spaces/launchtavern/local-bot-studio)
- **SourceForge:** [sourceforge.net/projects/local-bot-studio](https://sourceforge.net/projects/local-bot-studio/)
- **Releases:** [github.com/launchtavern/local-bot-studio/releases](https://github.com/launchtavern/local-bot-studio/releases)

## Feedback & Support

Feedback and bug reports are welcome. Found a bug, have a feature idea, or need help getting started? Open a ticket on [GitHub Issues](https://github.com/launchtavern/local-bot-studio/issues) or email [support@launchtavern.com](mailto:support@launchtavern.com). Downloads and details are on the official [Launch Tavern Local Bot Studio page](https://launchtavern.com/local-bot-studio/).

## License

MIT License. Copyright (c) 2026 Launch Tavern. See [LICENSE](LICENSE).

## Support Local Bot Studio

Local Bot Studio is 100% free and open source. If it helps, an optional tip is welcome: [Tip the Tavern](https://buy.stripe.com/6oU28sgsp12F6yUaFaasg0e). Tips fund ongoing updates and local AI tools.

Built by [Launch Tavern](https://launchtavern.com/local-bot-studio/).
