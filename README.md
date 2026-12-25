# ask-sh

A lightweight local terminal AI command assistant that translates plain-English requests into safe, OS-aware shell commands.

![Python 3.10+](https://img.shields.io/badge/Python-3.10%2B-3776AB?logo=python&logoColor=white)
![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)
![Termux & Linux Ready](https://img.shields.io/badge/Platform-Termux%20%7C%20Linux%20%7C%20macOS-orange)

---

## Features

- **OS & Environment Awareness:** Automatically detects Android Termux (`pkg`), Linux distros (`apt`, `dnf`, `pacman`, `apk`, `zypper`), and macOS (`brew`) so generated commands use the right package manager and flags.
- **Destructive Command Guardrails:** Scans suggested commands for risky patterns (`rm `, `rm -`, `mkfs`, `dd `, `> /dev/`, `chmod 777`, `:(){`, `wget | sh`, `curl | sh`) and displays a bright red `⚠️ CAUTION` warning panel while defaulting the prompt to `cancel`.
- **Explain Mode (`--explain` / `-e`):** Fetches a concise 2–3 bullet plain-English breakdown of the command and its flags before you decide to run it.
- **Interactive Execution Loop:** Choose to `run`, `explain`, `edit`, or `cancel` inside a clean [Rich](https://github.com/Textualize/rich) terminal UI. Selecting `edit` pre-fills the command so you can tweak flags before executing.
- **Command History (`--history` / `-H`):** Automatically logs executed commands with timestamps and original prompts to `~/.ask_sh_history.log` and displays the last 10 in a formatted table.
- **Zero System Conflicts:** `install.sh` sets up an isolated `.venv` inside the repo directory, avoiding PEP 668 / `--break-system-packages` issues on modern Linux and Termux.

---

## Prerequisites

- **Python 3.10+** (with `venv` support)
- **Git**
- A **Google Gemini API key** (free tier available from [Google AI Studio](https://aistudio.google.com/))

---

## Installation

### Quick Install (Recommended)

```bash
git clone https://github.com/Tatvvvv/ask-sh.git
cd ask-sh
chmod +x install.sh
./install.sh
```

Then configure your API key and reload your shell (see [Configuration](#configuration) below).

---

### Platform-Specific Setup

#### Android (Termux)

1. Update packages and install Python and Git:
   ```bash
   pkg update && pkg upgrade -y
   pkg install -y python git
   ```
2. Clone and install:
   ```bash
   git clone https://github.com/Tatvvvv/ask-sh.git
   cd ask-sh
   chmod +x install.sh
   ./install.sh
   ```
3. Add your API key to `.env` (see [Configuration](#configuration)).
4. Reload your shell:
   ```bash
   source ~/.bashrc
   ```

#### Linux

1. Install Python 3, `venv`, and Git for your distribution:
   - **Debian / Ubuntu / Kali / Linux Mint:**
     ```bash
     sudo apt update && sudo apt install -y python3 python3-venv python3-pip git
     ```
   - **Fedora / RHEL / Rocky / Alma:**
     ```bash
     sudo dnf install -y python3 python3-pip git
     ```
   - **Arch / Manjaro:**
     ```bash
     sudo pacman -S --needed python python-pip git
     ```
   - **Alpine:**
     ```bash
     sudo apk add python3 py3-pip git
     ```
2. Clone and run the installer:
   ```bash
   git clone https://github.com/Tatvvvv/ask-sh.git
   cd ask-sh
   chmod +x install.sh
   ./install.sh
   ```
3. Add your API key to `.env` and reload your shell:
   ```bash
   source ~/.bashrc   # or: source ~/.zshrc
   ```

#### macOS

1. Install Python and Git via [Homebrew](https://brew.sh/):
   ```bash
   brew install python git
   ```
2. Clone and run the installer:
   ```bash
   git clone https://github.com/Tatvvvv/ask-sh.git
   cd ask-sh
   chmod +x install.sh
   ./install.sh
   ```
3. Add your API key to `.env` and reload your shell:
   ```bash
   source ~/.zshrc   # macOS default shell (or ~/.bashrc if using Bash)
   ```

---

### Manual Installation (Without `install.sh`)

If you prefer to set up the virtual environment and alias yourself:

```bash
git clone https://github.com/Tatvvvv/ask-sh.git
cd ask-sh

python3 -m venv .venv
source .venv/bin/activate
pip install --upgrade pip
pip install -r requirements.txt

cp .env.example .env
# Edit .env and add your GEMINI_API_KEY

chmod +x ask.py
```

Add the alias to `~/.bashrc` or `~/.zshrc` (replace `/path/to/ask-sh` with the actual path):

```bash
alias ask="/path/to/ask-sh/.venv/bin/python /path/to/ask-sh/ask.py"
```

Reload your shell:

```bash
source ~/.bashrc   # or: source ~/.zshrc
```

---

## Configuration

`ask-sh` looks for `GEMINI_API_KEY` in the following order:

1. Environment variable already exported in your shell
2. `.env` in your current working directory
3. `.env` in the `ask-sh` installation directory

Edit the `.env` file created by `install.sh`:

```bash
nano .env
```

Set your key:

```env
GEMINI_API_KEY=your_actual_api_key
```

> **Note:** `.env` is listed in `.gitignore`, so your API key will never be committed to Git.

---

## Usage Examples

### Basic command generation

```bash
ask "find all files over 50MB and sort them by size"
```

```text
╭──────────────────────────── Suggested Command ────────────────────────────╮
│                                                                           │
│  find . -type f -size +50M -exec ls -lh {} + | sort -k5 -hr               │
│                                                                           │
╰───────────────────────────────────────────────────────────────────────────╯
Action [run/explain/edit/cancel] (run):
```

### Automatically explain a command before running (`-e` / `--explain`)

```bash
ask -e "extract archive.tar.gz into ./output"
```

```text
╭──────────────────────────── Suggested Command ────────────────────────────╮
│                                                                           │
│  mkdir -p ./output && tar -xzf archive.tar.gz -C ./output                 │
│                                                                           │
╰───────────────────────────────────────────────────────────────────────────╯
╭──────────────────────────── Command Breakdown ────────────────────────────╮
│                                                                           │
│  - `mkdir -p ./output`: Creates the destination directory if it does not  │
│    already exist.                                                         │
│  - `tar -xzf archive.tar.gz`: Extracts (`-x`) a gzip-compressed (`-z`)    │
│    archive file (`-f`).                                                   │
│  - `-C ./output`: Changes into `./output` before extracting files there.  │
│                                                                           │
╰───────────────────────────────────────────────────────────────────────────╯
Action [run/explain/edit/cancel] (run):
```

### Destructive command safety warning

```bash
ask "delete all .log files recursively"
```

```text
╭─────────────── ⚠️ CAUTION: Potentially Destructive Command ───────────────╮
│                                                                           │
│  find . -type f -name "*.log" -exec rm -f {} +                            │
│                                                                           │
│  Flagged: Recursive/forced file removal (rm -...); File deletion (rm)     │
│                                                                           │
╰───────────────────────────────────────────────────────────────────────────╯
Action [run/explain/edit/cancel] (cancel):
```

### View command history (`-H` / `--history`)

```bash
ask --history
```

### Help menu

```bash
ask --help
```

---

## Updating

To update to the latest version:

```bash
cd /path/to/ask-sh
git pull
./install.sh
```

Your existing `.env` file and history log (`~/.ask_sh_history.log`) are preserved.

---

## Uninstalling

1. Remove the `ask` alias line from `~/.bashrc` (and/or `~/.zshrc`).
2. Delete the repository directory:
   ```bash
   rm -rf /path/to/ask-sh
   ```
3. *(Optional)* Remove command history:
   ```bash
   rm -f ~/.ask_sh_history.log
   ```
4. Reload your shell (`source ~/.bashrc` or `source ~/.zshrc`).

---

## Troubleshooting

- **`ask: command not found`:** Make sure you reloaded your shell (`source ~/.bashrc` or `source ~/.zshrc`) or opened a new terminal session after running `./install.sh`.
- **`No module named venv` / `ensurepip is not available`:** Install the venv package for your distro (e.g., `sudo apt install python3-venv` on Debian/Ubuntu).
- **`Missing API Key` error:** Verify that `.env` inside the `ask-sh` folder contains `GEMINI_API_KEY=...` without quotes or the `your_api_key_here` placeholder.
- **Permission denied on `install.sh`:** Run `chmod +x install.sh` before `./install.sh`.
- **Termux package issues:** Run `pkg update && pkg upgrade -y` before installing Python and Git.

---

## Project Structure

```text
ask-sh/
├── ask.py              # Main CLI entrypoint, AI query, safety guardrails, and Rich UI
├── install.sh          # One-command installer for Linux, Android Termux, and macOS
├── requirements.txt    # Python dependencies (google-genai, rich, python-dotenv)
├── .env.example        # Environment variable template
├── .gitignore          # Python, virtualenv, .env, and log ignores
├── LICENSE             # MIT License
└── README.md           # Documentation
```

---

## License

Released under the [MIT License](LICENSE).
