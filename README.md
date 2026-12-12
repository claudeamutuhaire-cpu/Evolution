# HUNT-AI v3 GO

HUNT-AI is a local-first personal assistant designed to run in Android Termux. Its small Python core, local web interface, and JSON memory work without internet access. Optional language models, web research, and Termux:API integrations are separate, explicitly enabled capabilities.

> **Honest capability note:** Without a configured local or online language model, chat is a lightweight rules-based assistant, not a general-purpose language model. It handles common intents, arithmetic, utilities, and saved memories, and explains when it cannot do something. A local llama.cpp-compatible server or an explicitly enabled provider can add natural-language generation. No model or large file is downloaded automatically.

## Architecture

- `core/`: assistant orchestration, intent routing, personality, and context.
- `brain/`: deterministic offline replies, optional local OpenAI-compatible model, and provider-neutral cloud clients.
- `memory/`: user-approved facts and summaries in private, atomic JSON files under `~/.hunt-ai/` (or `HUNT_HOME`).
- `tools/`: central capability registry, validated workspace file operations, a fixed command allowlist, and optional Termux:API / voice wrappers.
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

Python 3.10 or newer is required by the source syntax and Flask dependency. Linux development uses the same commands (install a supported Python 3 and `pip` using your distribution's package manager first).

## Configuration and optional online use

- `config/settings.json` contains non-secret defaults. Copy/edit it to select provider models and enable configured providers.
- Set provider keys in the environment; never put them in source control. Example interactive prompt (the key is not part of the command history):

  ```sh
  read -rsp 'Provider API key: ' OPENAI_API_KEY; export OPENAI_API_KEY; echo
  python main.py
  ```

- OpenAI-compatible endpoints include OpenAI and OpenRouter; Anthropic uses its Messages API. Other compatible services can be added by editing provider entries. Provider errors/timeouts fall through to the next configured provider and then the offline assistant.
- Online use is **off by default**. The UI's Online toggle is an explicit per-process permission to send the current chat text to configured providers. Research must also be explicitly requested. Conversation history, saved memories, and phone files are not included in provider requests.
- Local model support uses an OpenAI-compatible server, such as a llama.cpp server that the user has separately installed and started. It is off by default and is contacted only at the configured URL. No automatic runtime/model installation is attempted.
- `HUNT_HOME` changes the private data directory; `HUNT_WORKSPACE` changes the confined coding workspace. The default workspace is `~/hunt-ai-workspace`, not the whole phone.

## What the app can do

- Continue with offline rules-based chat; calculate basic arithmetic; report runtime/device diagnostics; retrieve, remember, summarize, and forget user-approved memories.
- Use optional local-model or cloud-provider generation. Responses report whether they came from rules, a local model, or a provider.
- Search and read a bounded number of public web sources when research is explicitly requested and online access is enabled. Results distinguish successfully read pages from search snippets and failures. The source cap is 20 (default 5); this is not a promise that 20 pages will be accessible.
- Read/list files only under the configured workspace. New writes, overwrites, deletes, and allowlisted test/check runs require an explicit confirmation. The workspace test/check tasks use fixed Python invocations; they do not accept shell text.
- Detect individual Termux:API commands before use. Voice failures and missing Android commands do not stop chat.
- The conversation transcript is kept in the current browser's local storage (up to 80 messages); it is not sent to providers as history. User-approved summaries are saved separately in local JSON memory.

The deterministic offline core does not invent code or claim Codex-like general coding ability. Use a configured local/online model for code generation; review any generated code before saving or running it. The app deliberately has no arbitrary shell-command tool and no model-driven tool execution.

## Tests and diagnostics

```sh
python -m unittest discover -s tests -v
python scripts/compatibility.py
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
- No shell string is accepted or passed to a shell. Only fixed diagnostic/test tasks can run, and the UI/API requires confirmation. Test tasks execute project tests, so inspect code before approving them.
- File paths are confined to the configured workspace; symlinks and path traversal are rejected. File writes and deletes need explicit confirmation.
- API keys come from environment variables, are never returned by status endpoints, and are not logged. Provider requests contain only the current user message and a generic assistant instruction, not personal memory or files.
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

