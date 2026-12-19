#!/usr/bin/env bash
# Local Agent installer for Linux Mint / Ubuntu (X11).
# Usage: ./install.sh [--no-vision] [--no-voice] [--no-hotkey] [--autostart] [--model qwen3:8b]
set -euo pipefail

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="$HOME/.local/share/local-agent"
VENV="$DATA_DIR/venv"
BIN_DIR="$HOME/.local/bin"
MODEL="qwen3:8b"
VISION_MODEL="qwen3-vl:8b"
WITH_VISION=1 WITH_VOICE=1 WITH_HOTKEY=1 AUTOSTART=0

while [[ $# -gt 0 ]]; do
  case "$1" in
    --no-vision) WITH_VISION=0 ;;
    --no-voice) WITH_VOICE=0 ;;
    --no-hotkey) WITH_HOTKEY=0 ;;
    --autostart) AUTOSTART=1 ;;
    --model) MODEL="$2"; shift ;;
    -h|--help) sed -n '2,3p' "$0"; exit 0 ;;
    *) echo "Unknown option $1"; exit 1 ;;
  esac
  shift
done

say()  { printf '\n\033[1;34m==>\033[0m %s\n' "$*"; }
warn() { printf '\033[1;33m!!\033[0m %s\n' "$*"; }

[[ $EUID -eq 0 ]] && { echo "Run as your normal user (it will ask for sudo when needed)."; exit 1; }

# ---------------------------------------------------------------- disk space
need_gb=$(( 6 + (WITH_VISION ? 7 : 0) + (WITH_VOICE ? 2 : 0) + 2 ))
free_gb=$(df -BG --output=avail "$HOME" | tail -1 | tr -dc '0-9')
say "Disk: ${free_gb} GB free, about ${need_gb} GB needed."
if (( free_gb < need_gb + 5 )); then
  warn "That's tight. Free some space first (e.g. ~/.cache, old Timeshift snapshots, 'sudo apt clean')."
  read -rp "Continue anyway? [y/N] " a; [[ "${a,,}" == y* ]] || exit 1
fi

# ---------------------------------------------------------------- system packages
say "Installing system packages (sudo)…"
sudo apt-get update -qq
sudo apt-get install -y -qq python3-venv python3-dev curl git xdotool wmctrl xclip libnotify-bin \
  libxcb-cursor0 alsa-utils libportaudio2 espeak-ng gnome-keyring >/dev/null

# ---------------------------------------------------------------- Ollama
if ! command -v ollama >/dev/null; then
  say "Installing Ollama (local model runner)…"
  curl -fsSL https://ollama.com/install.sh | sh
fi
say "Tuning Ollama for an 8 GB GPU (flash attention, 8-bit KV cache, one model in VRAM at a time)…"
sudo mkdir -p /etc/systemd/system/ollama.service.d
sudo tee /etc/systemd/system/ollama.service.d/local-agent.conf >/dev/null <<'CONF'
[Service]
Environment="OLLAMA_FLASH_ATTENTION=1"
Environment="OLLAMA_KV_CACHE_TYPE=q8_0"
Environment="OLLAMA_MAX_LOADED_MODELS=1"
Environment="OLLAMA_HOST=127.0.0.1:11434"
CONF
sudo systemctl daemon-reload
sudo systemctl enable --now ollama >/dev/null 2>&1 || true
sudo systemctl restart ollama
for _ in $(seq 1 30); do curl -sf http://127.0.0.1:11434/api/tags >/dev/null && break; sleep 1; done

say "Downloading the main model $MODEL (~5 GB)…"
ollama pull "$MODEL"
if (( WITH_VISION )); then
  say "Downloading the vision model $VISION_MODEL (~6 GB) for screen control…"
  ollama pull "$VISION_MODEL" || warn "Vision model download failed; screen control will be limited. Retry: ollama pull $VISION_MODEL"
fi

# ---------------------------------------------------------------- Python app
say "Installing the agent app into $VENV…"
mkdir -p "$DATA_DIR" "$BIN_DIR"
python3 -m venv "$VENV"
"$VENV/bin/pip" install -q --upgrade pip
extras="gui"; (( WITH_VOICE )) && extras="gui,voice"
"$VENV/bin/pip" install -q -e "$REPO_DIR[$extras]"
ln -sf "$VENV/bin/local-agent" "$BIN_DIR/local-agent"
"$VENV/bin/python" -c "from agent.config import ensure_user_files; ensure_user_files()"

if [[ -n "$MODEL" && "$MODEL" != "qwen3:8b" ]]; then
  sed -i "s|^model = \".*\"|model = \"$MODEL\"|" "$HOME/.config/local-agent/config.toml"
fi

if ! command -v google-chrome >/dev/null && ! command -v google-chrome-stable >/dev/null; then
  say "Google Chrome not found: downloading Chromium for the browser plugin (~170 MB)…"
  "$VENV/bin/playwright" install chromium || warn "Chromium download failed; install Google Chrome instead."
  sudo "$VENV/bin/playwright" install-deps chromium >/dev/null 2>&1 || true
else
  say "Browser plugin will use your Google Chrome (with its own separate profile)."
fi

if (( WITH_VOICE )); then
  say "Downloading voice models (Whisper base.en for listening, Piper 'lessac' for speaking)…"
  "$VENV/bin/python" -c "from faster_whisper import WhisperModel; WhisperModel('base.en', device='cpu', compute_type='int8')" \
    || warn "Whisper download failed; it will retry the first time you use the mic."
  mkdir -p "$DATA_DIR/voices"
  base="https://huggingface.co/rhasspy/piper-voices/resolve/main/en/en_US/lessac/medium"
  for f in en_US-lessac-medium.onnx en_US-lessac-medium.onnx.json; do
    [[ -f "$DATA_DIR/voices/$f" ]] || curl -fL --progress-bar -o "$DATA_DIR/voices/$f" "$base/$f" \
      || warn "Couldn't download $f; voice output will fall back to espeak."
  done
  ln -sf "$VENV/bin/piper" "$BIN_DIR/piper" 2>/dev/null || true
fi

# ---------------------------------------------------------------- desktop integration
say "Adding the app to your menu…"
ICON="$DATA_DIR/icon.svg"
cp "$REPO_DIR/agent/ui/icon.svg" "$ICON"
mkdir -p "$HOME/.local/share/applications"
cat > "$HOME/.local/share/applications/local-agent.desktop" <<DESK
[Desktop Entry]
Type=Application
Name=Local Agent
Comment=Your personal local AI agent
Exec=$BIN_DIR/local-agent gui
Icon=$ICON
Terminal=false
Categories=Utility;
DESK
if (( AUTOSTART )); then
  mkdir -p "$HOME/.config/autostart"
  sed 's|local-agent gui|local-agent gui --hidden|' "$HOME/.local/share/applications/local-agent.desktop" \
    > "$HOME/.config/autostart/local-agent.desktop"
fi

if (( WITH_HOTKEY )) && command -v gsettings >/dev/null && gsettings list-schemas | grep -q org.cinnamon.desktop.keybindings; then
  say "Binding Ctrl+Alt+Space to the quick-ask popup…"
  python3 - "$BIN_DIR/local-agent popup" <<'PY'
import ast, subprocess, sys
cmd = sys.argv[1]
base = "/org/cinnamon/desktop/keybindings/custom-keybindings"
raw = subprocess.run(["gsettings", "get", "org.cinnamon.desktop.keybindings", "custom-list"],
                     capture_output=True, text=True).stdout.strip().removeprefix("@as ")
items = ast.literal_eval(raw) if raw else []
def read(k, key):
    return subprocess.run(["dconf", "read", f"{base}/{k}/{key}"], capture_output=True, text=True).stdout.strip()
slot = next((k for k in items if "local-agent popup" in read(k, "command")), None)
if slot is None:
    n = 0
    while f"custom{n}" in items or read(f"custom{n}", "command"):
        n += 1
    slot = f"custom{n}"
    items.append(slot)
for key, val in (("name", "'Local Agent quick ask'"), ("command", repr(cmd)), ("binding", "['<Primary><Alt>space']")):
    subprocess.run(["dconf", "write", f"{base}/{slot}/{key}", val], check=True)
subprocess.run(["gsettings", "set", "org.cinnamon.desktop.keybindings", "custom-list", str(items)], check=True)
print(f"  hotkey saved as {slot}")
PY
fi

# ---------------------------------------------------------------- Image generation (optional)
if ! "$VENV/bin/python" -c "import diffusers, torch" 2>/dev/null; then
  echo
  echo "Optional: free local image generation (PyTorch + diffusers + SDXL-Turbo, about 12 GB download)."
  read -rp "Install image generation now? [y/N] " a
  if [[ "${a,,}" == y* ]]; then
    "$VENV/bin/local-agent" setup-images --yes || warn "Image setup failed; retry later with: local-agent setup-images"
  fi
fi

if ! "$VENV/bin/python" -c "import diffusers, imageio" 2>/dev/null; then
  echo
  echo "Optional: free local video clips (AnimateDiff-Lightning, about 4 GB more)."
  read -rp "Install video generation now? [y/N] " a
  if [[ "${a,,}" == y* ]]; then
    "$VENV/bin/local-agent" setup-video --yes || warn "Video setup failed; retry later with: local-agent setup-video"
  fi
fi

# ---------------------------------------------------------------- Claude Code (optional)
if ! command -v claude >/dev/null; then
  echo
  echo "Optional: the 'Ask Claude' switch uses the Claude Code CLI with your own Claude login."
  read -rp "Install Claude Code now? [y/N] " a
  if [[ "${a,,}" == y* ]]; then
    curl -fsSL https://claude.ai/install.sh | bash
    echo "Run 'claude' once in a terminal to log in, then turn on 'Ask Claude' in the app."
  fi
fi

if ! grep -qs 'local-agent: add ~/.local/bin' "$HOME/.bashrc"; then
  say "Adding $BIN_DIR to your PATH in ~/.bashrc…"
  printf '\n# local-agent: add ~/.local/bin to PATH\ncase ":$PATH:" in *":$HOME/.local/bin:"*) ;; *) export PATH="$HOME/.local/bin:$PATH" ;; esac\n' >> "$HOME/.bashrc"
fi
export PATH="$BIN_DIR:$PATH"

say "Checking the installation…"
"$BIN_DIR/local-agent" doctor || true

cat <<DONE

All set. Open a NEW terminal (or run: source ~/.bashrc) so the 'local-agent' command is found.
Start it from the menu ("Local Agent"), with 'local-agent', or press Ctrl+Alt+Space.
Next steps:
  • Tell it about yourself: edit $DATA_DIR/INTRODUCTION.md ("About your owner")
  • Connect Gmail (read + drafts):  local-agent setup-gmail
  • Settings: ~/.config/local-agent/config.toml
DONE
