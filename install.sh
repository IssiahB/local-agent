#!/usr/bin/env bash
# Local Agent installer for Linux (Ubuntu, Linux Mint, Debian, Fedora, Arch, openSUSE).
#
#   ./install.sh                 install the core, then ask about each optional feature
#   ./install.sh --yes           don't ask: use the suggested answers
#   ./install.sh --all           set up every optional feature
#   ./install.sh --minimal       core only (add features later with: local-agent setup)
#   ./install.sh --model NAME    use a specific Ollama model (default: picked for your GPU)
set -euo pipefail

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${XDG_DATA_HOME:-$HOME/.local/share}/local-agent"
VENV="$DATA_DIR/venv"
BIN_DIR="$HOME/.local/bin"
MODEL="" ASSUME=""

while [[ $# -gt 0 ]]; do
  case "$1" in
    --yes|-y) ASSUME="--yes" ;;
    --all) ASSUME="--all" ;;
    --minimal) ASSUME="--none" ;;
    --model) MODEL="$2"; shift ;;
    -h|--help) sed -n '2,9p' "$0"; exit 0 ;;
    *) echo "Unknown option $1 (see --help)"; exit 1 ;;
  esac
  shift
done

say()  { printf '\n\033[1;34m==>\033[0m %s\n' "$*"; }
warn() { printf '\033[1;33m !\033[0m %s\n' "$*"; }
die()  { printf '\033[1;31m ✘\033[0m %s\n' "$*"; exit 1; }
ask()  { [[ -n "$ASSUME" ]] && return 0; read -rp "$1 [Y/n] " a; [[ -z "$a" || "${a,,}" == y* ]]; }

[[ $EUID -eq 0 ]] && die "Run this as your normal user (it asks for your password when it needs to)."

cat <<'INTRO'

  Local Agent: a personal AI agent that runs on this computer.

  This installs the core app (chat window, files, shell, web search, memory), Ollama
  (which runs the AI model) and one AI model. Afterwards it asks you about each optional
  feature (voice, browser, Gmail, screen control, images, video…) one at a time.
INTRO

# ---------------------------------------------------------------- disk space
free_gb=$(df -BG --output=avail "$HOME" | tail -1 | tr -dc '0-9')
say "Disk: ${free_gb} GB free. The core needs about 8 GB (mostly the AI model)."
(( free_gb < 10 )) && { warn "That's tight."; ask "Continue anyway?" || exit 1; }

# ---------------------------------------------------------------- system packages
# What's installed now, so `local-agent uninstall` later removes only what this installer added.
pkg_list() {
  if command -v dpkg-query >/dev/null; then dpkg-query -W -f='${Package}\n' 2>/dev/null
  elif command -v pacman >/dev/null; then pacman -Qq
  elif command -v rpm >/dev/null; then rpm -qa --qf '%{NAME}\n'
  fi | sed 's/:.*//' | sort -u
}
PKGS_BEFORE="$(pkg_list)"
OLLAMA_ADDED=""
say "Installing system packages (needs your password)…"
if command -v apt-get >/dev/null; then
  sudo apt-get update -qq
  sudo apt-get install -y -qq python3 python3-venv python3-pip curl git libnotify-bin libxcb-cursor0 \
    libegl1 libxkbcommon-x11-0 gnome-keyring >/dev/null
elif command -v dnf >/dev/null; then
  sudo dnf install -y -q python3 python3-pip curl git libnotify xcb-util-cursor gnome-keyring
elif command -v pacman >/dev/null; then
  sudo pacman -S --needed --noconfirm python python-pip curl git libnotify xcb-util-cursor gnome-keyring
elif command -v zypper >/dev/null; then
  sudo zypper install -y python3 python3-pip curl git libnotify-tools libxcb-cursor0 gnome-keyring
else
  warn "Unknown package manager. Make sure Python 3.11+, venv, curl and git are installed."
fi

PY=""
for candidate in python3.13 python3.12 python3.11 python3; do
  if command -v "$candidate" >/dev/null && "$candidate" -c 'import sys; sys.exit(sys.version_info < (3, 11))'; then
    PY="$candidate"; break
  fi
done
[[ -n "$PY" ]] || die "Python 3.11 or newer is needed (found $(python3 --version 2>&1)). On Ubuntu 22.04 / Mint 21: sudo apt install python3.11 python3.11-venv"

# ---------------------------------------------------------------- Ollama
if ! command -v ollama >/dev/null; then
  say "Installing Ollama (runs the AI model locally)…"
  curl -fsSL https://ollama.com/install.sh | sh
  OLLAMA_ADDED=1
fi
if command -v systemctl >/dev/null && systemctl list-unit-files ollama.service >/dev/null 2>&1; then
  say "Tuning Ollama: flash attention, 8-bit context cache, one model in memory at a time…"
  sudo mkdir -p /etc/systemd/system/ollama.service.d
  sudo tee /etc/systemd/system/ollama.service.d/local-agent.conf >/dev/null <<'CONF'
[Service]
Environment="OLLAMA_FLASH_ATTENTION=1"
Environment="OLLAMA_KV_CACHE_TYPE=q8_0"
Environment="OLLAMA_MAX_LOADED_MODELS=1"
CONF
  sudo systemctl daemon-reload
  sudo systemctl enable --now ollama >/dev/null 2>&1 || true
  sudo systemctl restart ollama
fi
for _ in $(seq 1 30); do curl -sf http://127.0.0.1:11434/api/tags >/dev/null && break; sleep 1; done
curl -sf http://127.0.0.1:11434/api/tags >/dev/null || die "Ollama isn't responding. Check: systemctl status ollama"

# ---------------------------------------------------------------- the app
say "Installing the app into $VENV…"
mkdir -p "$DATA_DIR" "$BIN_DIR"
"$PY" -m venv "$VENV"
"$VENV/bin/pip" install -q --upgrade pip
"$VENV/bin/pip" install -q -e "$REPO_DIR[gui]"
ln -sf "$VENV/bin/local-agent" "$BIN_DIR/local-agent"
"$VENV/bin/python" -c "from agent.config import ensure_user_files; ensure_user_files()"
ADDED_PKGS="$(comm -13 <(printf '%s\n' "$PKGS_BEFORE") <(pkg_list) | tr '\n' ' ')"
[[ -n "${ADDED_PKGS// /}" ]] && "$VENV/bin/python" -m agent.uninstall --record system_packages $ADDED_PKGS
[[ -n "$OLLAMA_ADDED" ]] && "$VENV/bin/python" -m agent.uninstall --record ollama true
if ! grep -qs 'local-agent: add ~/.local/bin' "$HOME/.bashrc"; then
  printf '\n# local-agent: add ~/.local/bin to PATH\ncase ":$PATH:" in *":$HOME/.local/bin:"*) ;; *) export PATH="$HOME/.local/bin:$PATH" ;; esac\n' >> "$HOME/.bashrc"
fi
export PATH="$BIN_DIR:$PATH"

# ---------------------------------------------------------------- the AI model
if [[ -z "$MODEL" ]]; then
  MODEL=$("$VENV/bin/python" -c "from agent.models import recommend; print(recommend())")
  say "Suggested AI model for this computer: $MODEL"
  "$VENV/bin/python" -c "from agent.models import gpu_memory_gb as g; v=g(); print(f'    (graphics memory: {v} GB)' if v else '    (no NVIDIA GPU found: a small model runs best)')"
  if [[ -z "$ASSUME" ]]; then
    read -rp "Press Enter to use it, or type another Ollama model name: " other
    [[ -n "$other" ]] && MODEL="$other"
  fi
fi
local-agent model use "$MODEL" --yes || die "Couldn't download $MODEL. Retry later with: local-agent model use $MODEL"

# ---------------------------------------------------------------- optional features
local-agent setup menu --yes >/dev/null || warn "Couldn't add the app to the menu (run: local-agent setup menu)"
say "Optional features"
local-agent setup $ASSUME || true

say "Checking everything…"
local-agent doctor || true
cat <<'DONE'

  ✔ Done. Open "Local Agent" from your app menu, or run:  local-agent
    (open a new terminal first so the local-agent command is found)

    Add features later:     local-agent setup          (or: local-agent setup voice)
    Switch the AI model:    local-agent model          (or the 🤖 button in the app)
    Remove it all again:    local-agent uninstall      (or ☰ → Uninstall Local Agent… in the app)
DONE
