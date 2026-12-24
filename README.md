<div align="center">

<img src="assets/delta-logo.png" alt="DELTA Logo" width="128" height="128" />

# DELTA

### Autonomous Desktop AI Assistant

**"Your Desktop. Your Intelligence. Your Control."**

A local-first, voice-enabled autonomous desktop AI assistant designed to understand natural-language instructions, see your screen, automate desktop and browser workflows, and generate real documents — powered by local LLMs on your own hardware.

<br />

[![License: Apache 2.0](https://img.shields.io/badge/License-Apache%202.0-7c3aed?style=flat-square)](LICENSE)
[![Python 3.11–3.13](https://img.shields.io/badge/Python-3.11%E2%80%933.13-5b21b6?style=flat-square&logo=python&logoColor=white)](#requirements)
[![React 19](https://img.shields.io/badge/React-19-6d28d9?style=flat-square&logo=react&logoColor=white)](#technology-stack)
[![TypeScript](https://img.shields.io/badge/TypeScript-7-7c3aed?style=flat-square&logo=typescript&logoColor=white)](#technology-stack)
[![Vite](https://img.shields.io/badge/Vite-8-8b5cf6?style=flat-square&logo=vite&logoColor=white)](#technology-stack)
[![FastAPI](https://img.shields.io/badge/FastAPI-Backend-5b21b6?style=flat-square&logo=fastapi&logoColor=white)](#technology-stack)
[![Ollama](https://img.shields.io/badge/Ollama-Local%20LLM-4c1d95?style=flat-square)](https://ollama.com)
[![Platform: Windows](https://img.shields.io/badge/Platform-Windows%2010%2F11-6d28d9?style=flat-square&logo=windows&logoColor=white)](#requirements)

<br />

[About](#about-delta) · [Features](#features) · [Screenshots](#screenshots) · [Architecture](#architecture) · [Installation](#installation) · [Usage](#usage) · [Configuration](#configuration) · [Roadmap](#roadmap) · [Security](#security-and-privacy)

<br />

[**GitHub Repository →**](https://github.com/jockinisrael-ROG/Delta)

</div>

---

## About DELTA

**DELTA** (Autonomous Desktop AI Assistant) brings conversational AI, hands-free voice interaction, computer-use automation, browser interaction, file operations, and document workflows into a single desktop environment centered around local inference.

Rather than relying exclusively on cloud chatbots that can only describe steps, DELTA is built to **observe**, **plan**, **act**, and **verify**:

- **Conversational AI** — Local-first reasoning with [Ollama](https://ollama.com) (`qwen3.5:2b` / `qwen3.5:4b`) and optional cloud routing through [OmniRoute](https://github.com/cheaper-inference/OmniRoute).
- **Voice Interaction** — Always-on offline wake word (`"Delta"`), local speech-to-text, local speaker verification, live transcription, and neural/offline text-to-speech.
- **Computer-Use Automation** — Real Windows window management, UI Automation clicking, keyboard control, and an authenticated loopback bridge to your interactive `WinSta0\Default` desktop session.
- **Browser Interaction** — Real Chrome and Microsoft Edge navigation/control via UI Automation (with optional CDP) alongside an isolated Playwright profile for sandboxed tasks.
- **File & Productivity Workflows** — Folder browsing, file organization, PDF inspection, and formatted Word (`.docx`), PowerPoint (`.pptx`), Excel (`.xlsx`), and PDF (`.pdf`) generation with rendered diagrams and charts.

> **Project Status:** DELTA is **actively developed**. Core local inference, voice, Split Workbench UI, 3D orb, desktop automation, and document generation are implemented and tested; some multi-step LMS workflows, cross-platform desktop support, and packaging items remain experimental or planned (see [Features](#features) and [Roadmap](#roadmap)).

---

## Features

Legend: ✅ Implemented · 🧪 Experimental / Partial · 🗺️ Planned

### Intelligence & Planning
| Status | Feature | Details |
|---|---|---|
| ✅ | **Local LLM Integration** | Runs locally via Ollama (`127.0.0.1:11434`), defaulting to `qwen3.5:2b` and tunable to `qwen3.5:4b` for 8 GB VRAM GPUs. |
| ✅ | **Optional Hybrid Cloud Routing** | Supports OpenAI-compatible routing via OmniRoute (`127.0.0.1:20128`) for free-tier providers with automatic fallback to local Ollama. |
| ✅ | **Natural-Language Intent & Fast Path** | Separates direct actions (open app, open URL, search, volume, brightness, lock) from multi-step planning and normal conversation. |
| ✅ | **Multi-Step Autonomous Planner** | `ultron_planner.py` coordinates an *Observe → Plan → Act → Verify → Recover* loop across desktop, browser, file, and document tools. |
| ✅ | **Conversation & Task Context** | `task_context.py` tracks the active window, browser URL, verified action state, and task lifecycle while preventing stale search queries from leaking into new commands. |
| ✅ | **Action Validation & Leak Guard** | Validates tool arguments before execution and redacts secrets, tokens, OTPs, and card numbers (`ultron_safety.py`). |

### Voice & Visual Experience
| Status | Feature | Details |
|---|---|---|
| ✅ | **Offline Wake-Word Detection** | Always-on `"Delta"` listener powered locally by `openWakeWord`, coordinated via a single-listener mutex with the HUD microphone. |
| ✅ | **Local Speech-to-Text** | Offline transcription via `faster-whisper` (audio never leaves the machine). |
| ✅ | **Local Speaker Verification** | `WeSpeaker ResNet34-LM` (`onnxruntime`) verifies voice embeddings against a locally enrolled 5-prompt profile (`KNOWN` / `UNCERTAIN` / `UNKNOWN` bands). No raw enrollment audio is retained. |
| ✅ | **Text-to-Speech Responses** | Edge neural TTS (`edge-tts`) with optional layered metallic DSP filters (`scipy`/`numpy`), automatic Hindi voice switching, and offline Windows `SAPI` fallback (*Private voice*). |
| ✅ | **Live Transcript Display** | Displays recognized user speech and assistant replies transparently above the floating Windows desktop orb and inside the main workspace stream. |
| ✅ | **3D Purple Intelligence Orb** | Custom WebGL2 particle & neural-filament core rendered in purple across all states (`idle`, `listening`, `transcribing`, `thinking`, `executing`, `speaking`, `error`). Permanently mounted inside the workspace. |
| ✅ | **Floating Desktop Companion** | Independent always-on-top, draggable, transparent purple orb with system tray menu (`pystray`) and single-instance dashboard activation. |
| ✅ | **Split Workbench Interface** | Matte dark desktop UI with collapsible left navigation (`Workspace`, `Tasks`, `Browser`, `Files`, `Documents`, `Memory`, `Activity`, `Settings`), central orb/conversation stage, and collapsible right inspector. |

### Desktop, Browser & Screen Understanding
| Status | Feature | Details |
|---|---|---|
| ✅ | **Desktop Control** | Windows UI Automation (`uiautomation`) locates real buttons, fields, and windows to click, type, scroll, and send keystrokes (`desktop_control.py`, `pc_control.py`). |
| ✅ | **Interactive Session Bridge** | `desktop_bridge.py` forwards UI/app/browser/vision calls over authenticated localhost into the user's visible `WinSta0\Default` session when the backend runs outside it. |
| ✅ | **Real Browser Automation** | `native_browser.py` drives the user's visible Chrome or Microsoft Edge window via UIA, shortcuts, and optional CDP (open site, search, tabs, scroll, pick results, media control). |
| ✅ | **Isolated Browser Profile** | `browser_control.py` provides a separate visible Playwright-driven Edge profile with dedicated safety checks and password-field refusal. |
| ✅ | **Local Screen Understanding & OCR** | `vision_control.py` combines window/monitor capture, Windows WinRT OCR (`Windows.Media.Ocr`), UI Automation accessibility trees, and local Ollama multimodal vision. |
| 🧪 | **LMS Upload & Submission Workflow** | `lms_submission.py` implements profiles for Google Classroom (with institutional account selection), Moodle, and Canvas/Blackboard. Uploads and final submissions require explicit user confirmation and depend on live portal DOM/UI layouts. |

### Files, Documents & Study Workflows
| Status | Feature | Details |
|---|---|---|
| ✅ | **File Management** | Search, list, create, move, organize, and open files/folders with confirmation gates for destructive actions and secret-file filtering. |
| ✅ | **PDF Reading** | Local text extraction (`pymupdf` / `pypdf` and optional `pdfplumber` extra) plus local diagram/image inspection when requested. |
| ✅ | **Document Generation** | Generates verified Word (`.docx`), PDF (`.pdf`), PowerPoint (`.pptx`), and Excel (`.xlsx`) deliverables (`study_tools.py`). |
| ✅ | **Rendered Diagrams & Charts** | `assignment_engine.py` parses structured questions and renders high-DPI Pillow diagrams, flowcharts, and charts instead of text placeholders, with completeness checks. |
| 🧪 | **Code Project Scaffolding** | `study_code_project` writes verified code files inside safe user directories (`.py`, `.js`, `.ts`, `.html`, `.css`, `.json`, `.csv`, `.md`, `.txt`). |
| 🗺️ | **macOS / Linux Desktop Orb** | Backend, CLI, and web UI are cross-platform, while the floating orb, WinRT OCR, and Windows UIA controls currently target Windows 10/11. |

---

## Screenshots

> Captures below are taken directly from the running DELTA application. Personal account emails, institutional labels, local filenames, and personal activity log entries have been redacted for privacy. See [`docs/screenshots/README.md`](docs/screenshots/README.md) for guidelines on contributing additional views.

### Split Workbench — Idle State (1920×1080)

<p align="center">
  <img src="docs/screenshots/workspace-idle.png" alt="DELTA Split Workbench in idle listening state with centered purple 3D neural orb" width="100%" />
</p>

### Active Conversation — Orb Permanently Mounted (1366×768)

<p align="center">
  <img src="docs/screenshots/workspace-responding.png" alt="DELTA responding with live transcript while the purple 3D orb remains visible in the center" width="100%" />
</p>

### 3D WebGL2 Intelligence Core States

<p align="center">
  <img src="docs/screenshots/orb-states.png" alt="DELTA purple WebGL2 neural orb across IDLE, LISTENING, THINKING, and SPEAKING states" width="100%" />
</p>

---

## Architecture

DELTA separates the user-facing desktop and web surfaces from a loopback-only FastAPI backend, an autonomous planning and safety layer, local/optional-cloud model inference, and an interactive-session desktop bridge.

```mermaid
flowchart TB
    User(["User (Voice or Text)"])

    subgraph Surfaces["Client Surfaces"]
        Orb["Floating Desktop Orb & Tray<br/>(ultron_desktop.py / pystray)"]
        HUD["Split Workbench HUD<br/>(React 19 + TypeScript + Vite + WebGL2 Orb)"]
    end

    subgraph Voice["Local Audio Pipeline"]
        Wake["Wake Word<br/>(openWakeWord · 'Delta')"]
        STT["Speech-to-Text<br/>(faster-whisper)"]
        VID["Speaker Verification<br/>(WeSpeaker ResNet34-LM · ONNX)"]
    end

    subgraph Server["FastAPI Backend (127.0.0.1:8000)"]
        API["HTTP & SSE Routes<br/>(/v1/ultron/* · Origin & Host Checks)"]
        Safety["Safety & Redaction<br/>(ultron_safety.py · Approval Gates)"]
        Brain["AI Brain & Planner<br/>(ultron_brain.py · ultron_planner.py)"]
        Ctx["Task & Conversation Context<br/>(task_context.py)"]
    end

    subgraph Models["Inference Layer"]
        Ollama["Ollama Local GPU<br/>(127.0.0.1:11434 · qwen3.5:2b / 4b)"]
        Omni["OmniRoute Gateway (Optional)<br/>(127.0.0.1:20128 · Cloud Fallback)"]
    end

    subgraph Tools["Execution & Perception Tools"]
        Desk["Desktop & PC Control<br/>(desktop_control.py · pc_control.py)"]
        Browser["Browser Automation<br/>(native_browser.py · browser_control.py)"]
        Vision["Screen Capture, WinRT OCR & Vision<br/>(vision_control.py)"]
        Docs["Files, PDF & Document Engine<br/>(assistant_tools.py · study_tools.py · assignment_engine.py)"]
        LMS["LMS Upload Workflow<br/>(lms_submission.py · Confirm-Gated)"]
    end

    Bridge["Desktop Bridge<br/>(desktop_bridge.py → WinSta0\\Default)"]
    TTS["Speech Output<br/>(Edge Neural TTS / Offline SAPI)"]

    User --> Orb
    User --> HUD
    User --> Wake
    Wake --> STT
    STT --> VID
    VID --> API
    HUD --> API
    Orb --> API

    API --> Safety
    Safety --> Brain
    Brain <--> Ctx
    Brain <--> Ollama
    Brain <-. optional .-> Omni

    Brain --> Desk
    Brain --> Browser
    Brain --> Vision
    Brain --> Docs
    Brain --> LMS

    Desk --> Bridge
    Browser --> Bridge
    Vision --> Bridge
    Bridge --> Brain

    Docs --> Brain
    LMS --> Brain

    Brain --> TTS
    Brain --> HUD
    TTS --> User
```

**Key design choices:**

- **Loopback-only networking:** FastAPI (`127.0.0.1:8000`), Ollama (`127.0.0.1:11434`), Vite HUD (`localhost:5173`), and optional OmniRoute (`127.0.0.1:20128`) bind locally.
- **Single-listener audio coordination:** While the HUD microphone is active, the floating desktop orb pauses wake-word capture so a single utterance is never answered twice.
- **Verified tool lifecycle:** Actions progress through `requested → planned → running → succeeded | failed | cancelled` in `task_context.py`, with UI/disk verification before reporting completion.
- **Interactive session safety:** `desktop_bridge.py` ensures GUI actions execute visibly inside the user's real Windows `WinSta0\Default` desktop session over an authenticated loopback token.

---

## Technology Stack

Only technologies actively present in the project configuration and source code are listed below.

| Layer | Technologies |
|---|---|
| **Backend & API** | Python `3.11–3.13`, `FastAPI`, `Uvicorn`, `Pydantic`, `httpx`, `WebSockets`, `psutil` |
| **Package & Env** | `uv` (PEP 735 dependency groups), `Hatchling` / `hatch-vcs` |
| **AI & Inference** | `Ollama` (`qwen3.5:2b` default, `qwen3.5:4b` tuned local option), optional `OmniRoute` (OpenAI-compatible router), `openai` client SDK |
| **Voice & Audio** | `openWakeWord` (wake word), `faster-whisper` + `PyAV` (local STT), `WeSpeaker ResNet34-LM` via `onnxruntime` (speaker ID), `edge-tts` (neural TTS), Windows `SAPI` (offline TTS), `sounddevice`, `soundfile`, `scipy`, `numpy` |
| **Desktop & Tray** | `pystray`, `Pillow`, Win32 API via `ctypes`, `uiautomation` (Windows UI Automation) |
| **Screen Understanding** | Windows WinRT OCR (`Windows.Media.Ocr`), UI Automation accessibility tree, local Ollama multimodal vision |
| **Browser Automation** | Native Chrome/Edge UI Automation + optional CDP (`native_browser.py`), `Playwright` (`browser_control.py`) |
| **Documents & Media** | `python-docx`, `python-pptx`, `openpyxl`, `reportlab`, `PyMuPDF`, `Pillow` (diagrams/charts), `pdfplumber` (optional `pdf` extra) |
| **Frontend** | `React 19`, `TypeScript 7`, `Vite 8`, `React Router 8`, `Zustand`, `Tailwind CSS 4`, `lucide-react`, `motion`, `recharts`, `react-markdown`, `KaTeX`, custom **WebGL2** shader renderer (`neuralOrb.ts`) |
| **Optional Native & Packaging** | Rust crates (`rust/crates/ultron-*`, PyO3 bridge via `maturin`), Tauri v2 (`frontend/src-tauri`, `desktop/src-tauri`) |
| **Testing & Tooling** | `pytest`, `pytest-asyncio`, `pytest-xdist`, `Vitest`, `Ruff`, `pre-commit` |

---

## Requirements

| Component | Requirement | Notes |
|---|---|---|
| **Operating System** | **Windows 10 / 11** | Full desktop orb, UI Automation, WinRT OCR, and session bridge require Windows. The API server, CLI, and web UI also run on macOS/Linux. |
| **Python** | **3.11 – 3.13** (`>=3.11,<3.14`) | Verified with `Python 3.12.10`. Python 3.14 is capped in `pyproject.toml` due to prebuilt wheel availability. |
| **Node.js / npm** | **Node.js `>=22.22`**, **npm `>=11.19 <12`** | Verified with `Node.js v24.22.3` for the Vite HUD and optional OmniRoute. |
| **Python Manager** | [`uv`](https://docs.astral.sh/uv/getting-started/installation/) | Used for reproducible environment and extra installation. |
| **Local LLM Runtime** | [`Ollama`](https://ollama.com/download) | Verified with `Ollama 0.40.0`. |
| **Local Model** | `qwen3.5:2b` *(default)* or `qwen3.5:4b` | `qwen3.5:2b` runs on ~4 GB VRAM or CPU; `qwen3.5:4b` is recommended on 8 GB VRAM GPUs for better tool selection and planning. |
| **Hardware (Recommended)** | 16 GB RAM, 4–8 GB NVIDIA GPU, microphone | STT runs on CPU; a GPU significantly reduces LLM time-to-first-token. |
| **Optional Tools** | Google Chrome or Edge, [Rust](https://rustup.rs) | Chrome/Edge for browser automation; Rust only for `--group desktop-native`. |

---

## Installation

> **Note:** All commands below run on **Windows** in PowerShell or Command Prompt. Use `npm.cmd` if PowerShell execution policy blocks `npm.ps1`.

### 1. Clone the repository

```powershell
git clone https://github.com/jockinisrael-ROG/Delta.git
cd Delta
```

### 2. Install Python dependencies

Create the virtual environment and install core, server, voice, desktop, and browser extras with `uv`:

```powershell
uv sync --extra desktop --extra voice --extra ultron-desktop --extra browser
```

If you have Rust installed and want the optional native extension (`openjarvis-rust`), add `--group desktop-native`:

```powershell
uv sync --extra desktop --extra voice --extra ultron-desktop --extra browser --group desktop-native
```

### 3. Install frontend dependencies

```powershell
cd frontend
npm install
cd ..
```

### 4. Install Ollama and pull a local model

Install [Ollama for Windows](https://ollama.com/download), ensure it is running, and pull your preferred model:

```powershell
# Default lightweight local model
ollama pull qwen3.5:2b

# Recommended on 8 GB VRAM GPUs for stronger planning/tool accuracy
ollama pull qwen3.5:4b
```

Verify the model responds:

```powershell
ollama run qwen3.5:2b "Say hello in five words."
```

### 5. Configure local settings (optional)

DELTA runs **100% locally** with Ollama without any API keys.

If you want optional cloud fallback or integrations (Telegram, Gmail draft/read, Google Calendar iCal), configure `~/.openjarvis/cloud-keys.env` as documented in [Configuration](#configuration).

### 6. Start DELTA

Choose one of the provided launchers:

| Method | Command | What it does |
|---|---|---|
| **Full Local GPU Stack (recommended)** | `Start-DELTA-Full.cmd` | Sets loopback-only low-latency Ollama defaults (`qwen3.5:4b`, `keep_alive=-1`, `num_ctx=4096`), starts/warms Ollama if needed, and launches the DELTA desktop app. |
| **Desktop App Launcher** | `Start DELTA.cmd` | Starts the background tray icon, floating purple orb, backend API, and opens the standalone DELTA window. |
| **Stop Services** | `Stop-Ultron.cmd` | Cleanly stops the desktop orb, Vite HUD, FastAPI backend, and OmniRoute (leaves Ollama running). |
| **Browser Mode (any OS)** | `uv run ultron gui` | Starts the server and HUD for browser access at `http://localhost:5173/ultron`. |

---

## Usage

### Opening the Interface

- Launch **`Start-DELTA-Full.cmd`** (or **`Start DELTA.cmd`**).
- Click the **small floating purple orb** on your desktop or right-click the system tray icon to open or bring forward the main Split Workbench window.
- Right-click the floating orb or tray icon to mute/unmute the microphone, switch to offline *Private voice*, or quit.

### Keyboard Shortcuts (HUD)

| Shortcut | Action |
|---|---|
| `Ctrl + K` | Open the command palette |
| `Ctrl + I` | Toggle the right inspector panel |

### Typed & Voice Commands

Say **`"Delta"`** to trigger the always-on wake-word listener, click the core inside the workspace, or type in the composer at the bottom.

| Category | Example Commands |
|---|---|
| **Conversation** | *"Give me one short sentence explaining what a servo motor is."* |
| **Apps & Windows** | *"Open Notepad."* · *"List open windows."* · *"Switch to Chrome."* |
| **Browser** | *"Open Google."* · *"Open YouTube."* · *"Search Google for Python tutorials."* · *"Go back."* · *"Open a new tab."* |
| **Screen Understanding** | *"What's on my screen?"* · *"Read the error shown in the active window."* |
| **Files & Folders** | *"List my Downloads folder."* · *"Find my latest PDF."* · *"Open Assignment_Answers.docx."* |
| **Documents & Study** | *"Read the latest PDF in Downloads and summarize it."* · *"Create a PowerPoint presentation about robotics."* · *"Create a Word document with diagrams explaining an automatic door system."* |
| **Voice Identity** | *"Learn my voice."* · *"Forget my voice."* (also available in **Settings → Voice & Wake**) |

> Actions with external or destructive side effects (deleting files, moving files, sending email, OS power actions, or submitting LMS assignments) are held until you explicitly confirm.

---

## Project Structure

High-level layout of the active DELTA codebase (excluding `.venv`, caches, generated `src/ultron/server/static/`, and secrets):

```text
.
├── assets/                          # Project logo and branding media
│   └── delta-logo.png               # Purple beveled DELTA icon
├── configs/                         # Presets and starter configurations
├── deploy/                          # Deployment scripts and Windows install helpers
├── desktop/                         # Tauri overlay assets
├── docs/
│   └── screenshots/                 # Verified UI captures and screenshot guidelines
├── examples/                        # Example agent and automation recipes
├── frontend/                        # React 19 + TypeScript + Vite 8 Split Workbench UI
│   ├── public/                      # Favicons, PWA icons, and static web assets
│   ├── src/
│   │   ├── components/
│   │   │   ├── delta/               # Shell, Sidebar, Inspector, CommandBar, Orb, Stream
│   │   │   ├── Chat/                # Chat components
│   │   │   └── ui/                  # Reusable UI primitives
│   │   ├── lib/
│   │   │   ├── neuralOrb.ts         # Custom WebGL2 purple energy-core shader engine
│   │   │   ├── orbStates.ts         # State parameters for orb animation
│   │   │   ├── orbTranscript.ts     # Live transcript synchronization
│   │   │   ├── deltaVoiceContext.tsx # Shared voice, mic, and backend state context
│   │   │   ├── api.ts               # Localhost API client
│   │   │   └── store.ts             # Zustand state store
│   │   ├── pages/                   # Workspace, Tasks, Browser, Files, Documents, Memory, Activity, Settings
│   │   └── styles/delta.css         # Split Workbench matte-dark design system
│   ├── src-tauri/                   # Tauri v2 desktop wrapper configuration and icons
│   ├── package.json
│   └── vite.config.ts
├── rust/crates/                     # Optional native Rust/PyO3 crates (security, core, etc.)
├── scripts/                         # Icon generator, install helpers, and maintenance utilities
│   └── make_delta_icons.py          # Generates multi-resolution purple .ico/.png/.icns icons
├── src/ultron/
│   ├── ultron_desktop.py            # Windows tray app, floating orb, wake word, launcher
│   ├── ultron_voice.py              # Edge neural TTS, DSP FX, Hindi switch, SAPI fallback
│   ├── voice_id.py                  # Local WeSpeaker ResNet34-LM speaker verification
│   └── server/
│       ├── ultron_brain.py          # Main FastAPI routes, orchestration, workspace APIs
│       ├── ultron_planner.py        # Autonomous Observe → Plan → Act → Verify → Recover loop
│       ├── task_context.py          # Active task, window, browser, and action lifecycle state
│       ├── ultron_safety.py         # Secret/OTP/card redaction and action audit log
│       ├── desktop_bridge.py        # Authenticated loopback bridge into WinSta0\Default
│       ├── desktop_control.py       # Windows UI Automation clicks, typing, keys
│       ├── pc_control.py            # App launch/close, system status, confirmation gates
│       ├── native_browser.py        # Real Chrome/Edge automation via UIA / optional CDP
│       ├── browser_control.py       # Isolated Playwright Edge profile
│       ├── vision_control.py        # Screen capture, WinRT OCR, UIA tree, local vision
│       ├── assistant_tools.py       # Files, reminders, calendar, clipboard, media, memory
│       ├── study_tools.py           # PDF reading, DOCX/PDF/PPTX/XLSX creation, code scaffolding
│       ├── assignment_engine.py     # Structured parser, Pillow diagram/chart renderer, QC
│       └── lms_submission.py        # Confirm-gated LMS upload & submission workflow
├── tests/                           # Backend, planner, voice, wake-word, security, and HUD tests
├── Start DELTA.cmd                  # Standard Windows desktop launcher
├── Start-DELTA-Full.cmd             # Full local GPU Ollama + DELTA launcher
├── Stop-Ultron.cmd                  # Clean shutdown script
├── pyproject.toml                   # Python package metadata, dependencies, extras, CLI entrypoints
├── SECURITY-ASSESSMENT.md           # Local security posture and audit summary
├── NOTICE                           # Third-party and upstream attribution notices
└── LICENSE                          # Apache License 2.0
```

> **Note on internal module naming:** Internal Python package paths (`ultron`) and API routes (`/v1/ultron/...`) are preserved intentionally for backwards compatibility with existing scripts, tests, and automation hooks. Both `delta` and `ultron` CLI entrypoints are registered in `pyproject.toml`.

---

## Configuration

DELTA keeps all personal configuration and secrets **outside the repository** in `~/.openjarvis/` (on Windows: `%USERPROFILE%\.openjarvis\`).

### Optional Keys & Environment (`~/.openjarvis/cloud-keys.env`)

Create this file only if you want optional cloud fallback or external integrations. Never commit real credentials.

```ini
# Optional: local display name (substituted locally, never sent to cloud models)
ULTRON_CREATOR=YourName

# Optional: free-tier cloud providers (only used if OmniRoute is configured)
NVIDIA_API_KEY=your-nvidia-api-key-here
OPENROUTER_API_KEY=your-openrouter-api-key-here

# Optional: Telegram bot integration
TELEGRAM_BOT_TOKEN=your-telegram-bot-token-here

# Optional: Gmail read/draft (use a Google App Password, never your account password)
GMAIL_ADDRESS=you@example.com
GMAIL_APP_PASSWORD=your-app-password-here

# Optional: Google Calendar private iCal feed
GOOGLE_CALENDAR_ICS=https://calendar.google.com/calendar/ical/example/basic.ics

# Optional local model & city tuning
ULTRON_HOME_CITY=YourCity
OMNIROUTE_LOCAL_FALLBACK=qwen3.5:2b
```

### Runtime Environment Variables (Local GPU Tuning)

The `Start-DELTA-Full.cmd` launcher configures these safe loopback defaults:

| Variable | Example / Default | Purpose |
|---|---|---|
| `OLLAMA_HOST` | `http://127.0.0.1:11434` | Local Ollama endpoint |
| `OMNIROUTE_SERVER_HOST` | `127.0.0.1` | Forces OmniRoute to bind loopback-only |
| `OMNIROUTE_LOCAL_FALLBACK` | `qwen3.5:4b` | Local fallback model name |
| `ULTRON_PLANNER_MODEL` | `qwen3.5:4b` | Model used for autonomous task planning |
| `ULTRON_VISION_MODEL` | `qwen3.5:4b` | Local multimodal model for screen understanding |
| `ULTRON_LOCAL_ONLY` | `1` | Keeps inference strictly local on Ollama |
| `ULTRON_NUM_CTX` | `4096` | Context window size for local inference |
| `ULTRON_NUM_PREDICT` | `220` | Default generation cap for concise replies |
| `ULTRON_VOICE_BACKEND` | `fast` | Voice response backend tuning |
| `OLLAMA_KEEP_ALIVE` | `-1` | Keeps the loaded model warm in VRAM |
| `OLLAMA_FLASH_ATTENTION` | `1` | Enables flash attention when supported |
| `ULTRON_VOICE_KNOWN_THRESHOLD` | `0.46` | Cosine threshold for `KNOWN_SPEAKER` |
| `ULTRON_VOICE_UNKNOWN_THRESHOLD` | `0.32` | Below this score classifies as `UNKNOWN_SPEAKER` |

### Core Model Config (`~/.openjarvis/config.toml`)

```toml
[intelligence]
default_model = "ultron-free"
```

### Key Local Backend Endpoints

All routes are served on `http://127.0.0.1:8000` with Origin/Host checks:

- `POST /v1/ultron/reply` and `POST /v1/ultron/reply/stream` — Command & streaming response pipeline
- `POST /v1/ultron/speak` — Text-to-speech audio synthesis
- `GET /v1/ultron/events` — Real-time event stream for orb, transcript, and tool activity
- `GET /v1/ultron/agent/state`, `POST /v1/ultron/agent/confirm`, `POST /v1/ultron/cancel` — Task state, confirmation gates, and cancellation
- `GET /v1/ultron/voice/status`, `POST /v1/ultron/voice/enroll`, `POST /v1/ultron/voice/verify` — Local speaker profile management
- `GET /v1/ultron/workspace/files`, `GET /v1/ultron/workspace/documents`, `POST /v1/ultron/workspace/open` — Workspace file & document browser APIs
- `GET /v1/ultron/browser/state` — Live browser context status
- `GET /v1/ultron/actions` — Redacted tool-execution audit log

---

## Testing and Troubleshooting

### Running Tests & Builds

```powershell
# Backend tests (desktop/planner/voice/workspace/security suites)
uv run pytest tests/server/ -q

# Full test suite (excluding live, cloud, and hub tests)
uv run pytest tests/ -n auto -q --tb=short -m "not live and not cloud and not hub"

# Lint & formatting check
uv run ruff check src/ tests/
uv run ruff format --check src/ tests/

# Frontend unit tests (Vitest)
cd frontend
npm test -- --run

# Frontend TypeScript check + production build
npm run build
cd ..
```

### Common Troubleshooting

| Issue | Likely Cause & Fix |
|---|---|
| **Ollama unreachable / slow first reply** | Confirm `ollama.exe serve` is listening on `127.0.0.1:11434` and the configured model (`qwen3.5:2b` or `qwen3.5:4b`) is pulled (`ollama list`). First load into VRAM takes a few seconds; `OLLAMA_KEEP_ALIVE=-1` prevents repeated reloads. |
| **Orb doesn't react to `"Delta"`** | When the HUD microphone is live, the floating orb intentionally pauses to prevent double responses. Close or mute the HUD mic and wait ~8 seconds, or inspect `~/.openjarvis/desktop.log` for microphone selection and wake-word lines. |
| **Dashboard fails to load from orb click** | Ensure the Vite server is running on `localhost:5173` / `127.0.0.1:5173` (or production static assets are built with `npm run build`). Restart cleanly with `Stop-Ultron.cmd` followed by `Start-DELTA-Full.cmd`. |
| **GUI/app commands run silently without opening visibly** | Ensure `ultron_desktop.py` is running in your interactive `WinSta0\Default` desktop session so `desktop_bridge.py` can forward UI actions visibly. |
| **`ModuleNotFoundError: No module named 'pdfplumber'`** | `pdfplumber` is in the optional `pdf` extra (`uv sync --extra pdf`). Standard PDF reading works via installed libraries; add the extra if you need table extraction with `pdfplumber`. |
| **OmniRoute keys stop working after restart** | Set a persistent `STORAGE_ENCRYPTION_KEY` in `~/.omniroute/.env` before adding provider keys. |
| **PowerShell blocks `npm`** | Use `npm.cmd` instead of `npm` on Windows PowerShell 5.1. |

Runtime logs are stored locally in `~/.openjarvis/desktop.log` and `~/.openjarvis/server.log`.

---

## Roadmap

### Implemented
- Local-first Ollama inference with optional OmniRoute fallback and low-latency GPU launch script
- Always-on `"Delta"` wake-word listener (`openWakeWord`) and local `faster-whisper` STT
- Local speaker verification (`WeSpeaker ResNet34-LM` via `onnxruntime`) with 5-prompt enrollment
- Edge neural TTS with offline Windows `SAPI` fallback and live transcript display
- Split Workbench desktop interface (`Workspace`, `Tasks`, `Browser`, `Files`, `Documents`, `Memory`, `Activity`, `Settings`)
- Permanently mounted 3D WebGL2 purple intelligence core and independent floating desktop companion orb
- Windows UI Automation desktop control, interactive `WinSta0\Default` session bridge, and real Chrome/Edge automation
- Local screen capture, WinRT OCR, accessibility tree inspection, and local multimodal vision
- Structured DOCX/PDF/PPTX/XLSX generation with Pillow-rendered diagrams and charts
- Secret redaction, localhost Origin/Host checks, and confirmation gates for side-effect actions

### In Progress
- More reliable multi-step autonomous computer use and recovery across complex desktop apps
- Hardening institutional Google Classroom and multi-LMS upload/submission workflows
- Tighter low-latency prompt/context management for small local models (`qwen3.5:2b` / `qwen3.5:4b`)
- Additional live UI screenshots across Browser, Documents, Tasks, and Settings pages

### Planned
- Richer long-term contextual memory with user-inspectable controls
- Custom wake-word configuration directly from Settings
- One-click signed Windows installer and streamlined Tauri desktop packaging
- Cross-platform floating companion orb support for macOS and Linux
- Expanded third-party app and productivity tool integrations

---

## Security and Privacy

DELTA is built around a **local-first, least-privilege** posture, though no desktop automation system can guarantee zero risk. See `SECURITY-ASSESSMENT.md` in the project source tree for the full security audit summary.

- **Local execution by default:** Wake-word detection, speech-to-text, speaker verification, OCR, screen vision, and local Ollama inference all run on your device. Telemetry, leaderboard uploads, and upstream update pings are disabled.
- **Credential handling:** Optional API keys and integrations live in `~/.openjarvis/cloud-keys.env` outside the repository. `ultron_safety.py` redacts API keys, tokens, OTPs, private keys, and card numbers from tool output before it reaches a model or audit log.
- **Network boundary:** Backend, HUD, Ollama, and optional OmniRoute services bind to loopback (`127.0.0.1` / `localhost`) with Origin and Host checks against CSRF and DNS-rebinding attacks.
- **Sensitive action confirmation:** Destructive or outbound actions (deleting/moving files, sending email, OS power actions, risky shortcuts, and LMS submissions) are held behind explicit user confirmation (`OWASP LLM06`).
- **Prompt-injection mitigation:** External web pages, emails, and documents are treated as untrusted data (`OWASP LLM01`). Automated typing explicitly refuses Windows-flagged password fields.
- **Voice ID limitations:** Local cosine-embedding speaker verification reduces accidental activation by others or background media, **but it is not a cryptographic authentication factor** and does not defend against dedicated replay attacks or voice synthesis. Voice identity never bypasses interactive confirmation for sensitive actions.
- **Automation caveats:** Automated mouse/keyboard actions can click unintended UI elements if a target window changes focus or layout unexpectedly. Keep important files backed up and review actions before confirming submissions or destructive operations.

---

## Attribution & License

DELTA is licensed under the **[Apache License 2.0](LICENSE)**.

### Upstream Attribution

DELTA builds upon **[OpenJarvis](https://github.com/open-jarvis/OpenJarvis)** (Apache License 2.0), created at Stanford's **Hazy Research** and **Scaling Intelligence Lab**, which provides the underlying framework primitives (engine adapters, agents, memory/storage backends, skills, MCP/channels, evals, and CLI). See [`NOTICE`](NOTICE) for full copyright and attribution details.

Additional third-party components used under their respective licenses:

- **[WeSpeaker ResNet34-LM](https://huggingface.co/Wespeaker/wespeaker-voxceleb-resnet34-LM)** — Speaker verification model trained on VoxCeleb, licensed under **CC BY 4.0**.
- **[three.js](https://threejs.org/) / upstream assets** — Referenced in `NOTICE` for optional upstream view components.

DELTA is an independent project and is not affiliated with or endorsed by the OpenJarvis authors, Stanford University, NVIDIA, OpenRouter, or OmniRoute.

---

<div align="center">

<sub><b>DELTA</b> — Autonomous Desktop AI Assistant · Apache 2.0</sub>

</div>
