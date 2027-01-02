# Cuddybots v2.1.4 by Launch Tavern

**Cuddybots: your local AI bot studio.** Formerly Local Bot Studio, Cuddybots is a free, MIT open-source desktop app for Windows, macOS, and Linux that runs specialized AI bots on your own hardware and lets you control them from your phone.

[**Download the v2.1.4 ZIP**](https://cuddybots.com/) | [Official site](https://cuddybots.com/) | [Hugging Face Space](https://huggingface.co/spaces/launchtavern/local-bot-studio) | [SourceForge](https://sourceforge.net/projects/local-bot-studio/) | [Tip the Tavern](https://buy.stripe.com/6oU28sgsp12F6yUaFaasg0e)

For the exact current ZIP size and SHA-256 checksum, see the [latest GitHub release](https://github.com/launchtavern/cuddybots/releases/latest).

Get one free email every week from Launch Tavern: [Launch Tavern newsletter](https://launchtavern.com/newsletter/)

## What is new in v2.1.4

- **Bots keep working through long multi-step tasks:** Multi-step research, lead hunts, and site audits run to completion automatically without stalling mid-task.
- **Bigger research budget, adjustable in Settings:** Tool step budgets are now higher by default (25 steps, adjustable from 5 to 60 in Settings) with smooth "keep going" continuation.
- **Local-first voice dictation with mic picker and live level meter:** The Speak button records and transcribes locally on your computer with faster-whisper (no cloud speech service required), shows a live input level meter, and lets you switch microphones on the fly.
- **Clearer first-run guidance:** Helpful next steps when no models are running yet, when a cloud key needs attention, or when a saved model is unavailable.

## What is new in v2.1.1

- **Smarter model picker:** Cuddybots now detects the models installed on your computer and lists only those, plus cloud models you've added a key for.
- **Clear model names:** Each model appears once, with a plain name.
- **Smooth upgrade:** Existing bots, chats, settings, and Mobile Control pairings carry over, and every chat keeps its model.

## What is new in v2.1.0

- **New name, same studio:** Local Bot Studio is now **Cuddybots** at [cuddybots.com](https://cuddybots.com/).
- **Seamless upgrade for existing users:** All existing bots, chats, settings, memory, Knowledge Base files, routines, and Mobile Control pairings carry over when the existing data folder is kept (see Upgrading below).
- **Polished brand and share cards:** Updated app titles, PWA manifest, macOS launcher (`Cuddybots.command`), and shareable Benchmark Rig and Arena score cards.

## Standout features

- **Pre-made bots + custom bot builder:** Start immediately with built-in specialists (research, writing, SEO, coding, store operations) or create custom bots with their own instructions, models, and tool permissions.
- **Built-in Bot Store + Submit to Store:** Install starter bots, skills, and MCP connectors in one click, or submit your own via GitHub.
- **Tools with approval controls:** Web search and fetch, CSV and PDF analysis (23 upload formats), WooCommerce and Shopify catalog exports (up to 10,000 products), SEO URL audits, local browser automation, and email drafting with human approval.
- **Eight local engines supported:** Works with eight local engines: Ollama (plus 1-click model downloads with VRAM fit badges), LM Studio, llama.cpp, Strata, Magnitude, vLLM, KoboldCpp and LocalAI, plus any OpenAI-compatible server and optional cloud API keys.
- **Live GPU/CPU telemetry + Benchmark My Rig:** Watch real-time GPU/CPU temperature, VRAM, power draw, and tokens per second, and run a 3-prompt benchmark to generate a shareable Rig Score Card.
- **Voice + 6 themes:** Built-in voice input and Read Aloud, plus 6 switchable themes including dark and light modes.
- **Mobile Control PWA + QR Code Pairing:** Opt-in phone control over your local network or Tailscale with QR pairing and Add to Home Screen support.

## Quick start

Cuddybots needs **Python 3.10 or newer**. Download and unpack the ZIP, then follow the steps for your system.

### Windows
1. Unpack `cuddybots-v2.1.4.zip` to a folder on your PC.
2. Double-click `install.bat` (first run only).
3. Double-click `start.bat`. Cuddybots starts and opens in your browser.

### macOS
1. Unpack `cuddybots-v2.1.4.zip`.
2. Double-click `Cuddybots.command` in Finder. The first run installs dependencies, then starts the app and opens your browser.

### Linux
1. Unpack `cuddybots-v2.1.4.zip`.
2. On Debian/Ubuntu, make sure `python3-venv` is installed (`sudo apt install python3-venv`).
3. In the Cuddybots folder, run `chmod +x install.sh start.sh`.
4. Run `./install.sh` once, then `./start.sh`. To use a custom port instead of the default `8765`, run `BOT_STUDIO_PORT=8800 ./start.sh`.

### Getting your first local AI model

Cuddybots runs local AI models on your computer (no paid API key required). If you don't have a local model yet, pick one of these two quick options:

1. **Easiest (Ollama):** Download and install [Ollama](https://ollama.com/download), open a terminal (or Command Prompt on Windows), and run:
   ```bash
   ollama pull qwen2.5:3b
   ```
   Cuddybots detects it automatically. You can also pull more models anytime from the **Models** tab inside Cuddybots.
2. **GGUF model file:** Download any `.gguf` model file and place it in the `models/` folder inside your Cuddybots folder (or set `LOCAL_MODELS_DIR` to your GGUF folder). Cuddybots will list it in the model dropdown and start it on demand when you pick it.

Prefer cloud models instead? Open **Settings** in Cuddybots and add an OpenAI, Anthropic, or Gemini API key.

## Upgrading from Local Bot Studio v2.0.x

Unpack v2.1.4 and copy your existing `data/` folder into the new folder (or point `BOT_STUDIO_DATA_DIR` at your existing data folder). All bots, chats, settings, memory, Knowledge Base documents, routines, and Mobile Control sessions load automatically.

## Uninstalling

Close Cuddybots, then delete the unpacked Cuddybots folder. Everything stays inside that folder (no registry keys or background services). If you want to keep your chats, bots, Knowledge Base, and settings for later, copy the `data/` subfolder somewhere safe first.

## License

MIT License. Copyright (c) 2026 Launch Tavern. See LICENSE.

## Support Cuddybots

Cuddybots is 100% free and MIT open source. If it saves you time or cloud API bills, an optional tip is welcome: [Tip the Tavern](https://buy.stripe.com/6oU28sgsp12F6yUaFaasg0e). Tips fund ongoing updates and new local AI tools.

Built by [Launch Tavern](https://cuddybots.com/).
