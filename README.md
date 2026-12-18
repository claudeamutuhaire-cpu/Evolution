# HUNT-AI v4 JARVIS

HUNT-AI is a local-first personal assistant designed to run in Android Termux. Its small Python core, local web interface, and JSON memory work without internet access. Optional language models, web research, and Termux:API integrations are separate, explicitly enabled capabilities.

> **Honest capability note:** Without a configured local or online language model, chat is a lightweight rules-based assistant, not a general-purpose language model. It handles common intents, arithmetic, utilities, and saved memories, and explains when it cannot do something. A local llama.cpp-compatible server or an explicitly enabled provider can add natural-language generation. No model or large file is downloaded automatically.

## Architecture

- `core/`: assistant orchestration, intent routing, personality, and context.
- `brain/`: deterministic offline replies, optional local OpenAI-compatible model, and free-only Gemini, Groq, and OpenRouter adapters.
- `memory/`: user-approved facts and summaries in private, atomic JSON files under `~/.hunt-ai/` (or `HUNT_HOME`).
- `tools/`: central structured capability registry, validated workspace file operations, a fixed command allowlist, and optional Termux:API / voice wrappers.
- `web/`: replaceable DuckDuckGo HTML search and bounded source research.
- `webapp.py`, `templates/`, `static/`: loopback-only Flask API and mobile-first interface.
- `scripts/compatibility.py`: portable environment and feature smoke checks.

### Device compatibility and model reality

The app detects the Python runtime, architecture, Termux commands, and (where available) `/proc/meminfo` at runtime. Development tests on Linux/x86_64 are **not** tests on a Nokia 1.4.

This project does not assume Ollama or ship a model/runtime. The upstream [llama.cpp Android guide](https://github.com/ggml-org/llama.cpp/blob/master/docs/android.md) documents a Termux source-build route, but its Android NDK example targets `arm64-v8a`; it does not establish a supported 32-bit ARMv7 build. The general [build guide](https://github.com/ggml-org/llama.cpp/blob/master/docs/build.md) is not proof that this Nokia's 32-bit userspace, compiler, CPU features, and libraries will work. I therefore found no verified, ready-to-install ARMv7 runtime/model combination for the target device and do not bundle or download one. A source build might be possible, but remains unproven here. Even a small quantized model requires meaningful storage and runtime memory, and useful speed on this device is unknown. Verify a specific ARMv7 build and model on the phone before relying on it; configure its loopback OpenAI-compatible server URL in `config/settings.json`. The optional adapter itself can be tested without downloading a model.

## Install in Termux

1. Install Termux and Termux:API from the same trusted distribution source (for example, F-Droid). Termux:API commands also require the companion Android app and Android permissions.
2. In Termux:

   ```sh
   pkg update
   pkg install python git
   # Optional Android integrations:
   pkg install termux-api
   git clone <your-HUNT-AI-repository-url> hunt-ai
   cd hunt-ai
   python -m pip install -r requirements.txt
   ```

   Python/Flask wheels and availability can vary by Termux release. No root access, systemd, or `termux-setup-storage` permission is required for the default private workspace.
3. Start the app:

   ```sh
   python main.py
   ```

4. Open `http://127.0.0.1:8765` in the phone's browser. The server binds to loopback only. Stop it with **Ctrl+C** in Termux; the process lock is released on shutdown.

## Android companion

The optional native Android companion project lives in [`android/`](android/).
It provides a launcher, user-initiated speech input, Android text sharing, and
a message-only bridge to the Termux core. The bridge uses authenticated HTTP
over device loopback (`127.0.0.1:8765`); the server binds to IPv4 loopback only.
On first pairing, start `python main.py` in Termux and enter the one-time code
printed in that Termux session in the Android app. The app creates a per-install
bearer token and encrypts it with Android Keystore; Termux stores only its hash
under the private `HUNT_HOME`. Revoke the credential in Android, then restart
Termux to issue a fresh pairing code. The API accepts only chat messages, not
shell commands, and disables online providers for bridge requests. See
[`android/README.md`](android/README.md).

Python 3.10 or newer is required by the source syntax and Flask dependency. Linux development uses the same commands (install a supported Python 3 and `pip` using your distribution's package manager first).

## Configuration and optional online use

- `config/settings.json` contains non-secret defaults. Copy/edit it to select provider models and enable configured providers.
- Set provider keys in the environment; never put them in source control. The provider order is Gemini, Groq, then OpenRouter, followed by the offline brain. Providers are disabled until individually enabled and a recent free-tier review is recorded. Example:

  ```sh
  read -rsp 'OpenRouter API key: ' OPENROUTER_API_KEY; export OPENROUTER_API_KEY; echo
  python main.py
  ```

- Only exact model IDs on the free-only allowlist are accepted. Currently the allowlist includes Gemini 4 Hydrogen (Free Tier; [pricing](https://aistudio.google.com/docs/models/gemini-4-hydrogen#pricing)) and OpenRouter `meta/muse-ember-1.1:free` ([model pricing and capabilities](https://openrouter.ai/api/v1/models?output_modalities=text)); Groq's current [model list](https://console.groq.com/docs/models) has no verified zero-cost model, so it remains unavailable. The OpenRouter `:free` route is required. Free pricing is re-reviewed after 30 days and then fails closed. Check provider pricing and account billing status before enabling anything; HUNT-AI never changes billing settings or falls back to a paid model. Availability and free tiers can change.
- Provider keys are read from `GEMINI_API_KEY`, `GROQ_API_KEY`, and `OPENROUTER_API_KEY`. Status shows whether a key is configured, never its value. Provider errors/timeouts fall through to the next eligible provider and then the offline assistant. No remaining quota is estimated.
- To enable a reviewed provider, set its `enabled` and `free_verified` fields to `true`, keep `free_only: true`, and set `free_verified_at` to the current timezone-aware ISO-8601 review time in `config/settings.json`. Restart after correcting a rejected credential; that provider is disabled for the lifetime of the process after an authentication rejection.
- Online use is **off by default**. The UI's Online toggle is an explicit per-process permission to send the current chat message and structured tool descriptions to configured providers. Any requested tool is shown with its arguments for confirmation; only then does HUNT-AI run it locally and share its bounded result with that provider. Conversation history and saved memories/files are never attached automatically. Research must also be explicitly requested.
- Local model support uses an OpenAI-compatible server, such as a llama.cpp server that the user has separately installed and started. It is off by default and is contacted only at the configured URL. No automatic runtime/model installation is attempted.
- `HUNT_HOME` changes the private data directory; `HUNT_WORKSPACE` changes the confined coding workspace. The default workspace is `~/hunt-ai-workspace`, not the whole phone.

## What the app can do

- Continue with offline rules-based chat; calculate basic arithmetic; report runtime/device diagnostics; retrieve, remember, summarize, and forget user-approved memories.
- Use optional local-model or cloud-provider generation. Responses report whether they came from rules, a local model, or a provider.
- Search and read a bounded number of public web sources when research is explicitly requested and online access is enabled. Results distinguish successfully read pages from search snippets and failures. The source cap is 20 (default 5); this is not a promise that 20 pages will be accessible.
- Read/list files only under the configured workspace. New writes, overwrites, deletes, and allowlisted test/check runs require an explicit confirmation. The workspace test/check tasks use fixed Python invocations; they do not accept shell text.
- Detect individual Termux:API commands before use. Voice failures and missing Android commands do not stop chat.
- The conversation transcript is kept in the current browser's local storage (up to 80 messages); it is not sent to providers as history. User-approved summaries are saved separately in local JSON memory.

The deterministic offline core does not invent code or claim general-purpose model ability. Use a configured local/online model for code generation; review any generated code before saving or running it. Supported online models may request one structured tool call; the user must approve before it runs, and the actual bounded result is returned to the model for one final response. Arbitrary model text is never interpreted as an instruction or shell command. Workspace writes, memory changes, speech, and all other tool actions require a separate confirmation.

## Tests and diagnostics

```sh
PYTHONDONTWRITEBYTECODE=1 python -m unittest discover -s tests -v
python scripts/compatibility.py
python -m compileall -q .
node --check static/app.js
```

The compatibility script identifies Termux versus Linux/Codespaces, prints `PASS`/`FAIL` for startup, chat, memory, offline mode, voice availability checks, security checks, and device diagnostics. On Linux it explicitly says phone hardware was **not** tested. Run it again on the Nokia itself for actual device observations.

## Backup and restore

Stop HUNT-AI, then back up the private data folder (including its `.bak` recovery files) and workspace using your preferred secure method:

```sh
cp -a "$HOME/.hunt-ai" "$HOME/hunt-ai-backup"
cp -a "$HOME/hunt-ai-workspace" "$HOME/hunt-ai-workspace-backup"
```

Restore while the app is stopped:

```sh
cp -a "$HOME/hunt-ai-backup/." "$HOME/.hunt-ai/"
cp -a "$HOME/hunt-ai-workspace-backup/." "$HOME/hunt-ai-workspace/"
```

If using custom `HUNT_HOME` or `HUNT_WORKSPACE`, substitute those exact paths. Keep backups private; they contain personal memories and project files. Do not commit them.

## Security and permissions

- The web server listens on `127.0.0.1`; it rejects non-local Host/Origin requests and applies restrictive browser security headers. Do not expose it through a tunnel or public network without adding authentication and reviewing the threat model.
- The Android bridge is separately authenticated with a one-time eight-digit Termux pairing code and a per-install random token. Pairing is rate-limited; API access requires the bearer token. Local HTTP is not encrypted, so this boundary relies on Android's loopback isolation and the code being entered only into the intended companion app.
- Bridge chat messages use the assistant with online providers disabled. The bridge exposes no memory, workspace, tools, or shell endpoints. It never includes saved private memory in provider requests.
- No shell string is accepted or passed to a shell. Only fixed diagnostic/test tasks can run, and the UI/API requires confirmation. Test tasks execute project tests, so inspect code before approving them.
- File paths are confined to the configured workspace; symlinks and path traversal are rejected. File writes and deletes need explicit confirmation.
- API keys come from environment variables, are never returned by status endpoints, and are not logged. Provider requests contain only the current user message and generic assistant instructions unless the user approves a tool call that shares a bounded tool result.
- Termux integrations are individual allowlisted commands. No root access, permission bypass, private-app-data access, or silent upload is implemented. Clipboard reading and speech recognition occur only after the user requests those actions.
- Memory stores only explicit user-approved facts/summaries, rejects likely credentials, uses atomic writes and a last-known-good backup, and lives outside the repository by default.

## Nokia 1.4 on-device checklist

The following remains to be verified on a physical Android 10 / ARMv7 Nokia 1.4; Codespaces results cannot establish it:

1. Install Termux and the matching Termux:API companion; run the installation commands above and `python scripts/compatibility.py`.
2. Confirm diagnostics identify Termux and report architecture and `/proc/meminfo` without assuming a particular Python version.
3. Start HUNT-AI, load the UI on `127.0.0.1`, send an offline message, restart, and confirm a saved test memory persists.
4. Try battery status and TTS; separately test speech recognition, notifications, and clipboard only if desired and permissioned. Confirm missing commands do not break chat.
5. Test file access and confirmed create/overwrite/delete inside the workspace. Confirm traversal and symlink attempts are rejected.
6. Measure startup time, memory use, battery/thermal behavior, and response latency on-device; no performance limits are claimed here.
7. If using a local model, independently validate a specific 32-bit ARMv7 runtime and small model for compatibility, memory, storage, and sustained performance before enabling it.

