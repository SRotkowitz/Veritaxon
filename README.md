# Veritaxon

Open-source, locally operated AI-powered legal intelligence platform.

**License:** Veritaxon is free and open source under the [MIT License](LICENSE).

## Development Principles
- Local-first operation
- Evidence-grounded AI analysis
- Verifiable source citations
- Human review of findings
- Cross-platform architecture
- Confidentiality by design

## Desktop app (Electron)

Veritaxon runs as a **local desktop window**. Electron starts the Python UI on `127.0.0.1` only and never loads remote sites. Case files, SQLite, and Ollama stay on this machine.

### Prerequisites
1. Python 3.11+ virtualenv at `.venv` with project dependencies:
   ```bash
   python3 -m venv .venv
   source .venv/bin/activate
   pip install -r requirements.txt
   ```
2. [Ollama](https://ollama.com) installed locally (required for Analysis).
3. Node.js 18+ (for the Electron shell).

### One-time desktop install
```bash
npm run desktop:install
```

### Launch Veritaxon desktop
```bash
npm run desktop
```

Or:
```bash
cd desktop && npm start
```

The app window title is **Veritaxon**. Closing the window stops the local UI server. Nothing is served on the public network (`server.address = 127.0.0.1`).

Primary surfaces: **Cases** (files), **Analysis** (structured findings), **Evidence** (source review), and **Chat** (grounded questions about the case).

### Optional: UI only in a browser (developers)
```bash
PYTHONPATH=. .venv/bin/streamlit run app/main.py
```
Still binds to localhost only; prefer the Electron launcher for normal use.

## Initial Platforms
- macOS development
- Linux / Raspberry Pi 5 deployment target
- Android / Samsung S24+ future deployment
