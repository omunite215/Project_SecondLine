# Kunal — macOS setup (MacBook Air, Apple M4, 16 GB)
Record the exact chip and unified memory in docs/team/KUNAL.md during SH-01.

## 1. Toolchain
- **Basics:** Homebrew, then `brew install git gh make ripgrep uv`, then Python 3.12 via `uv python install 3.12`.
- **Docker:** Docker Desktop for Apple Silicon. With ≤18 GB unified memory, OrbStack is a lighter drop-in (Testcontainers works with both).
- **Java:** not required — the Java services build inside their Docker images.
- **Node 22 + pnpm:** only if you touch the console. pyright doesn't need it (see below).

## 2. Repo and tools
1. Clone **outside iCloud Drive** (not `~/Desktop` or `~/Documents` when "Desktop & Documents Folders" sync is on; e.g. `mkdir -p ~/code && cd ~/code`), then `git clone https://github.com/omunite215/Project_SecondLine.git && cd Project_SecondLine`.
   iCloud marks files in `.venv` hidden, and Python 3.12+ skips hidden `.pth` files, so workspace imports fail at random (KG-01). Stuck in a synced folder: `export UV_PROJECT_ENVIRONMENT=~/.venvs/secondline`.
2. VS Code: start it from a terminal (`code .`) so Homebrew/uv paths reach it, and accept the recommended extensions.
3. Owner key: `git config sl.owner kg` (or `export SL_OWNER=kg`; used by `scripts/board.py`).
4. `gh auth login` — in your own terminal.
5. Python workspace (KG-01): `uv sync`, then `make test-py`, `make lint-py` and `make codegen-py` (must leave `git status` clean).

## 3. Local LLM (agent dev loop)
Install Ollama natively — it uses the Metal GPU, which Docker on macOS can't. Pick the model size by unified memory, at Q4:

| unified memory | dev model size |
|---|---|
| 16 GB | 7–8B |
| 18–24 GB | up to ~14B |
| 36 GB+ | ~30B class |

- Native code uses `OPENAI_BASE_URL=http://localhost:11434/v1`.
- Containers use `http://host.docker.internal:11434/v1`.

## 4. Pull requests
- Branch `kunal/<ID>-slug`, then open a PR.
- Om reviews, approves and merges.
- You never push to main. Branch protection enforces it.

## 5. Architecture + Explorer
- **Architecture:** you're arm64; CI and Om are amd64. Flag any single-arch image to Om instead of using emulation.
- **Explorer:** file the access request in SH-19 (docs/setup/EXPLORER-HPC.md). Until it's approved, Om runs `make hpc-*`.

## 6. Campaigns
When your machine is the latency reference host, put `system_profiler SPHardwareDataType` in the manifest, stay plugged in and run `caffeinate -dimsu`.
