#!/usr/bin/env bash
set -euo pipefail

# Resolve absolute path of this repository
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
VENV_DIR="${SCRIPT_DIR}/.venv"
REQ_FILE="${SCRIPT_DIR}/requirements.txt"
ENV_EXAMPLE="${SCRIPT_DIR}/.env.example"
ENV_FILE="${SCRIPT_DIR}/.env"
ASK_PY="${SCRIPT_DIR}/ask.py"

# Detect environment
if [[ "${PREFIX:-}" == *"com.termux"* ]] || [[ -d "/data/data/com.termux" ]]; then
    ENV_NAME="Android Termux"
elif [[ "$(uname -s)" == "Darwin" ]]; then
    ENV_NAME="macOS"
else
    ENV_NAME="Linux"
fi

echo "==> Installing ask-sh for ${ENV_NAME}"
echo "    Directory: ${SCRIPT_DIR}"

# Verify Python 3 is installed
if ! command -v python3 >/dev/null 2>&1; then
    echo "Error: python3 is not installed."
    if [[ "${ENV_NAME}" == "Android Termux" ]]; then
        echo "Install it with: pkg install python"
    elif [[ "${ENV_NAME}" == "macOS" ]]; then
        echo "Install it with: brew install python"
    else
        echo "Install it with your package manager (e.g. sudo apt install python3 python3-venv)."
    fi
    exit 1
fi

# Create virtual environment inside ask-sh
if [[ ! -d "${VENV_DIR}" ]]; then
    echo "==> Creating virtual environment at ${VENV_DIR}"
    python3 -m venv "${VENV_DIR}"
else
    echo "==> Virtual environment already exists at ${VENV_DIR}"
fi

# Install dependencies inside venv (avoids PEP 668 / --break-system-packages issues)
echo "==> Upgrading pip and installing dependencies"
"${VENV_DIR}/bin/python" -m pip install --upgrade pip >/dev/null
"${VENV_DIR}/bin/pip" install -r "${REQ_FILE}"

# Ensure ask.py is executable
chmod +x "${ASK_PY}"

# Copy .env.example to .env if it doesn't already exist
if [[ ! -f "${ENV_FILE}" ]]; then
    cp "${ENV_EXAMPLE}" "${ENV_FILE}"
    echo "==> Created ${ENV_FILE} from .env.example"
else
    echo "==> Keeping existing ${ENV_FILE}"
fi

# Configure shell alias without duplicating
ALIAS_LINE="alias ask=\"${VENV_DIR}/bin/python ${ASK_PY}\""
MARKER="# ask-sh CLI alias"

add_alias_to_rc() {
    local rc_file="$1"
    if [[ -f "${rc_file}" ]] && grep -Fq "${ASK_PY}" "${rc_file}"; then
        echo "==> Alias already present in ${rc_file}"
        return 0
    fi
    {
        echo ""
        echo "${MARKER}"
        echo "${ALIAS_LINE}"
    } >> "${rc_file}"
    echo "==> Added 'ask' alias to ${rc_file}"
}

add_alias_to_rc "${HOME}/.bashrc"

if [[ -f "${HOME}/.zshrc" ]]; then
    add_alias_to_rc "${HOME}/.zshrc"
fi

echo ""
echo "Installation complete!"
echo ""
echo "Next steps:"
echo "  1. Add your Gemini API key to ${ENV_FILE}:"
echo "       GEMINI_API_KEY=your_actual_api_key"
echo "  2. Reload your shell configuration:"
echo "       source ~/.bashrc   # or: source ~/.zshrc"
echo "  3. Try it out:"
echo "       ask \"find all files over 50MB and sort them by size\""
