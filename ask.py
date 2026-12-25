#!/usr/bin/env python3
"""ask-sh: Ultra-lightweight local terminal AI command assistant (stdlib only)."""

from __future__ import annotations

import argparse
from datetime import datetime
import json
import os
from pathlib import Path
import platform
import re
import shutil
import subprocess
import sys
import urllib.error
import urllib.request

try:
    import readline  # noqa: F401
except ImportError:
    readline = None  # type: ignore[assignment]

MODEL_NAME = "gemini-2.5-flash"
API_URL = (
    f"https://generativelanguage.googleapis.com/v1beta/models/{MODEL_NAME}:generateContent"
)
REQUEST_TIMEOUT_SECONDS = 30
HISTORY_FILE = Path.home() / ".ask_sh_history.log"
SCRIPT_DIR = Path(__file__).resolve().parent

# High-risk command patterns checked before execution.
DANGEROUS_SUBSTRINGS: tuple[tuple[str, str], ...] = (
    ("rm -", "Recursive/forced file removal (rm -...)"),
    ("rm ", "File deletion (rm)"),
    ("mkfs", "Filesystem formatting (mkfs)"),
    ("dd ", "Low-level disk write (dd)"),
    ("> /dev/", "Direct write to device file (> /dev/)"),
    ("chmod 777", "Overly permissive file mode (chmod 777)"),
    (":(){", "Fork bomb pattern (:(){)"),
    ("wget | sh", "Piping remote script to shell (wget | sh)"),
    ("curl | sh", "Piping remote script to shell (curl | sh)"),
)

DANGEROUS_REGEXES: tuple[tuple[re.Pattern[str], str], ...] = (
    (
        re.compile(
            r"\b(?:wget|curl)\b[^|\n]*\|\s*(?:sudo\s+)?(?:sh|bash|zsh)\b",
            re.IGNORECASE,
        ),
        "Piping remote download directly into a shell",
    ),
    (
        re.compile(r">\s*/dev/(?:sd|nvme|hd|mmcblk|disk)\w*", re.IGNORECASE),
        "Direct write to a block device",
    ),
)

# ANSI color helpers (disabled automatically if NO_COLOR is set or not a TTY).
USE_COLOR = sys.stdout.isatty() and not os.environ.get("NO_COLOR")


def style(text: str, *codes: str) -> str:
    if not USE_COLOR or not codes:
        return text
    return f"\033[{';'.join(codes)}m{text}\033[0m"


def print_panel(
    title: str,
    body_lines: list[str],
    border_code: str = "32",
    title_code: str = "1;32",
) -> None:
    """Print a clean, lightweight Unicode box panel without external libraries."""
    term_width = shutil.get_terminal_size((78, 24)).columns
    inner_width = max(40, min(term_width - 4, 96))

    wrapped_lines: list[str] = []
    for raw_line in body_lines:
        if raw_line == "":
            wrapped_lines.append("")
            continue
        words = raw_line.split(" ")
        current = ""
        for word in words:
            if not current:
                current = word
            elif len(current) + 1 + len(word) <= inner_width:
                current += " " + word
            else:
                wrapped_lines.append(current)
                current = word
        if current:
            wrapped_lines.append(current)

    content_width = max(
        len(title) + 2,
        *(len(line) for line in wrapped_lines),
        36,
    )
    content_width = min(content_width, inner_width)

    top_fill = max(0, content_width + 2 - len(title) - 3)
    top_border = style("╭─ ", border_code) + style(title, title_code) + style(
        " " + "─" * top_fill + "╮", border_code
    )
    bottom_border = style("╰" + "─" * (content_width + 2) + "╯", border_code)

    print(top_border)
    for line in wrapped_lines:
        padding = " " * max(0, content_width - len(line))
        print(f"{style('│', border_code)} {line}{padding} {style('│', border_code)}")
    print(bottom_border)


def detect_environment() -> dict[str, str]:
    """Detect OS, distribution/Termux environment, shell, and package manager."""
    prefix = os.environ.get("PREFIX", "")
    is_termux = "com.termux" in prefix or any(
        "com.termux" in str(value) for value in os.environ.values()
    )
    shell = os.path.basename(os.environ.get("SHELL", "sh")) or "sh"
    system = platform.system()

    if is_termux:
        return {
            "os": "Android Termux",
            "pkg_manager": "pkg",
            "shell": shell,
            "notes": (
                f"Termux environment on Android (PREFIX={prefix or '/data/data/com.termux/files/usr'}). "
                "Use Termux-compatible commands and `pkg` instead of `apt` or `sudo`."
            ),
        }

    if system == "Darwin":
        return {
            "os": "macOS",
            "pkg_manager": "brew",
            "shell": shell,
            "notes": (
                f"macOS ({platform.mac_ver()[0] or 'Darwin'}). "
                "Use BSD-compatible flags (e.g. macOS sed/stat/find) and `brew` for packages."
            ),
        }

    if system == "Linux":
        distro_name = "Linux"
        distro_id = ""
        os_release = Path("/etc/os-release")
        if os_release.exists():
            data: dict[str, str] = {}
            for line in os_release.read_text(encoding="utf-8", errors="ignore").splitlines():
                if "=" in line:
                    key, val = line.split("=", 1)
                    data[key.strip()] = val.strip().strip('"')
            distro_name = data.get("PRETTY_NAME") or data.get("NAME") or "Linux"
            distro_id = f"{data.get('ID', '')} {data.get('ID_LIKE', '')}".lower()

        if any(name in distro_id for name in ("debian", "ubuntu", "kali", "mint", "pop")):
            pkg_manager = "apt"
        elif any(name in distro_id for name in ("fedora", "rhel", "centos", "rocky", "alma")):
            pkg_manager = "dnf"
        elif any(name in distro_id for name in ("arch", "manjaro", "endeavouros")):
            pkg_manager = "pacman"
        elif "alpine" in distro_id:
            pkg_manager = "apk"
        elif "suse" in distro_id:
            pkg_manager = "zypper"
        else:
            pkg_manager = "apt"

        return {
            "os": distro_name,
            "pkg_manager": pkg_manager,
            "shell": shell,
            "notes": f"Standard Linux ({distro_name}). Use `{pkg_manager}` for package management.",
        }

    return {
        "os": system or "Unknown OS",
        "pkg_manager": "unknown",
        "shell": shell,
        "notes": "Use standard POSIX-compatible shell commands.",
    }


def _load_dotenv_file(path: Path) -> None:
    """Minimal stdlib .env parser (never overrides existing env vars)."""
    try:
        lines = path.read_text(encoding="utf-8", errors="ignore").splitlines()
    except OSError:
        return

    for raw in lines:
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        if line.startswith("export "):
            line = line[7:].strip()
        key, val = line.split("=", 1)
        key = key.strip()
        val = val.strip()
        if not key:
            continue
        if len(val) >= 2 and val[0] == val[-1] and val[0] in ("'", '"'):
            val = val[1:-1]
        os.environ.setdefault(key, val)


def load_api_key() -> str:
    """Load GEMINI_API_KEY from env, cwd .env, or script directory .env."""
    cwd_env = Path.cwd() / ".env"
    script_env = SCRIPT_DIR / ".env"

    if cwd_env.is_file():
        _load_dotenv_file(cwd_env)
    if script_env.is_file():
        _load_dotenv_file(script_env)

    api_key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not api_key or api_key == "your_api_key_here":
        print_panel(
            "Missing API Key",
            [
                "GEMINI_API_KEY is not configured.",
                "",
                "To get started:",
                "1. Get a free API key at https://aistudio.google.com/",
                f"2. Add it to {script_env} (or ./.env):",
                "   GEMINI_API_KEY=your_actual_api_key",
                "3. Or export it in your shell:",
                "   export GEMINI_API_KEY=your_actual_api_key",
            ],
            border_code="31",
            title_code="1;31",
        )
        sys.exit(1)

    return api_key


def call_gemini(
    api_key: str,
    prompt: str,
    system_instruction: str,
    temperature: float = 0.1,
) -> str:
    """Call Gemini REST API directly via urllib (zero external dependencies)."""
    payload = {
        "system_instruction": {"parts": [{"text": system_instruction}]},
        "contents": [{"role": "user", "parts": [{"text": prompt}]}],
        "generationConfig": {"temperature": temperature},
    }
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        API_URL,
        data=data,
        headers={
            "Content-Type": "application/json",
            "x-goog-api-key": api_key,
        },
        method="POST",
    )

    try:
        with urllib.request.urlopen(req, timeout=REQUEST_TIMEOUT_SECONDS) as resp:
            body = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        err_detail = exc.read().decode("utf-8", errors="ignore")
        try:
            err_json = json.loads(err_detail)
            message = err_json.get("error", {}).get("message", err_detail)
        except json.JSONDecodeError:
            message = err_detail or str(exc)
        raise RuntimeError(f"Gemini API HTTP {exc.code}: {message}") from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(f"Network error contacting Gemini API: {exc.reason}") from exc

    candidates = body.get("candidates") or []
    if not candidates:
        raise RuntimeError("Gemini returned no candidates. Try rephrasing your request.")

    parts = candidates[0].get("content", {}).get("parts") or []
    text = "".join(part.get("text", "") for part in parts).strip()
    if not text:
        raise RuntimeError("Gemini returned an empty response. Try rephrasing your request.")
    return text


def clean_command_output(raw_text: str) -> str:
    """Strip accidental markdown code fences or extra whitespace from model output."""
    text = raw_text.strip()
    if text.startswith("```"):
        lines = text.splitlines()
        if lines and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        text = "\n".join(lines).strip()
    if text.startswith("`") and text.endswith("`") and text.count("`") == 2:
        text = text[1:-1].strip()
    return text


def generate_command(api_key: str, query: str, env_info: dict[str, str]) -> str:
    """Translate a plain-English request into a raw OS-aware shell command."""
    system_instruction = (
        "You are an expert shell command generator. "
        f"Target OS: {env_info['os']}. "
        f"Preferred package manager: {env_info['pkg_manager']}. "
        f"Shell: {env_info['shell']}. "
        f"Environment notes: {env_info['notes']} "
        "CRITICAL RULES:\n"
        "- Return ONLY the raw, directly executable shell command.\n"
        "- Zero markdown formatting, zero backticks, zero code blocks.\n"
        "- Zero explanations, zero prefixes, zero conversational filler.\n"
        "- Prefer safe, accurate, idiomatic flags for the target OS."
    )
    raw = call_gemini(api_key, query, system_instruction, temperature=0.1)
    command = clean_command_output(raw)
    if not command:
        raise RuntimeError("Gemini returned an empty command. Try rephrasing your request.")
    return command


def explain_command(api_key: str, command: str, env_info: dict[str, str]) -> str:
    """Fetch a concise 2-3 bullet plain-English explanation of a shell command."""
    system_instruction = (
        f"You are explaining a shell command for {env_info['os']} ({env_info['shell']}). "
        "Respond with a concise 2-3 bullet plain-English breakdown of what the command "
        "and its key flags do. Use simple '- ' bullet points. Keep it brief, practical, "
        "and free of extra filler."
    )
    return call_gemini(api_key, f"Explain this command:\n{command}", system_instruction, temperature=0.2)


def check_dangerous(command: str) -> tuple[bool, list[str]]:
    """Scan a shell command for potentially destructive or high-risk patterns."""
    reasons: list[str] = []
    lower_cmd = command.lower()

    for pattern, reason in DANGEROUS_SUBSTRINGS:
        if pattern in lower_cmd and reason not in reasons:
            reasons.append(reason)

    for regex, reason in DANGEROUS_REGEXES:
        if regex.search(command) and reason not in reasons:
            reasons.append(reason)

    return bool(reasons), reasons


def render_command_panel(command: str, is_dangerous: bool, reasons: list[str]) -> None:
    """Display the generated command inside a color-coded terminal box."""
    lines = command.splitlines()
    if is_dangerous:
        lines.append("")
        lines.append(f"Flagged: {'; '.join(reasons)}")
        print_panel(
            "CAUTION: Potentially Destructive Command",
            lines,
            border_code="91",
            title_code="1;91",
        )
    else:
        print_panel(
            "Suggested Command",
            lines,
            border_code="32",
            title_code="1;32",
        )


def prompt_action(default_choice: str) -> str:
    """Prompt user for [run/explain/edit/cancel] with validation."""
    choices = ("run", "explain", "edit", "cancel")
    short_map = {"r": "run", "e": "edit", "x": "explain", "c": "cancel", "q": "cancel"}
    label = (
        f"{style('Action', '1')} [run/explain/edit/cancel] "
        f"({style(default_choice, '36')}): "
    )

    while True:
        raw = input(label).strip().lower()
        if not raw:
            return default_choice
        if raw in choices:
            return raw
        if raw in short_map:
            return short_map[raw]
        print(style("Please choose one of: run, explain, edit, cancel", "33"))


def prompt_edit_command(current_command: str) -> str:
    """Prompt the user to edit the command, pre-filled when readline is available."""
    if readline is not None:
        def prefill_hook() -> None:
            readline.insert_text(current_command)
            readline.redisplay()

        readline.set_startup_hook(prefill_hook)
        try:
            edited = input(f"{style('Edit command:', '1;33')} ").strip()
        finally:
            readline.set_startup_hook(None)
        return edited or current_command

    edited = input(f"{style('Edit command', '1;33')} [{current_command}]: ").strip()
    return edited or current_command


def log_history(query: str, command: str) -> None:
    """Append an executed command entry to ~/.ask_sh_history.log as JSONL."""
    entry = {
        "timestamp": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "query": query,
        "command": command,
    }
    try:
        HISTORY_FILE.parent.mkdir(parents=True, exist_ok=True)
        with HISTORY_FILE.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry) + "\n")
    except OSError as exc:
        print(style(f"Warning: could not write history log: {exc}", "33"))


def show_history(limit: int = 10) -> None:
    """Render the last N executed commands from ~/.ask_sh_history.log."""
    if not HISTORY_FILE.exists():
        print_panel(
            "Command History",
            [
                f"No history found yet at {HISTORY_FILE}.",
                'Run a command with ask "your request" to start logging.',
            ],
            border_code="34",
            title_code="1;34",
        )
        return

    entries: list[dict[str, str]] = []
    for line in HISTORY_FILE.read_text(encoding="utf-8", errors="ignore").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            parsed = json.loads(line)
            if isinstance(parsed, dict) and "command" in parsed:
                entries.append(
                    {
                        "timestamp": str(parsed.get("timestamp", "")),
                        "query": str(parsed.get("query", "")),
                        "command": str(parsed.get("command", "")),
                    }
                )
        except json.JSONDecodeError:
            entries.append({"timestamp": "-", "query": "-", "command": line})

    if not entries:
        print(style("History log is empty.", "2"))
        return

    recent = entries[-limit:]
    print(style(f"Last {len(recent)} Executed Commands", "1;36"))
    print(style("─" * 60, "2"))
    for idx, item in enumerate(recent, 1):
        print(
            f"{style(f'{idx:>2}.', '36')} {style(item['timestamp'], '2')}  "
            f"{item['query']}"
        )
        print(f"    {style('$', '32')} {style(item['command'], '1;32')}")


def parse_args() -> argparse.Namespace:
    """Parse CLI arguments."""
    parser = argparse.ArgumentParser(
        prog="ask",
        description="Translate plain-English requests into safe, OS-aware shell commands.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "Examples:\n"
            '  ask "find all files over 50MB and sort them by size"\n'
            '  ask -e "extract archive.tar.gz into ./output"\n'
            '  ask --explain "kill whatever is listening on port 8000"\n'
            "  ask --history\n"
        ),
    )
    parser.add_argument(
        "query",
        nargs="*",
        help="Plain-English description of the command you want to run.",
    )
    parser.add_argument(
        "-e",
        "--explain",
        action="store_true",
        help="Fetch and display a concise 2-3 bullet explanation before prompting.",
    )
    parser.add_argument(
        "-H",
        "--history",
        action="store_true",
        help="Display the last 10 executed commands from ~/.ask_sh_history.log.",
    )
    return parser.parse_args()


def main() -> None:
    args = parse_args()

    if args.history:
        show_history(limit=10)
        return

    query = " ".join(args.query).strip()
    if not query:
        print_panel(
            "ask-sh",
            [
                'Usage: ask "your plain-English request"',
                "Run `ask --help` for flags and examples.",
            ],
            border_code="34",
            title_code="1;34",
        )
        sys.exit(0)

    env_info = detect_environment()
    api_key = load_api_key()

    print(style(f"Thinking ({env_info['os']})...", "36"), end="\r", flush=True)
    try:
        command = generate_command(api_key, query, env_info)
    except Exception as exc:
        print(" " * 50, end="\r")
        print_panel(
            "Error",
            [f"Failed to generate command: {exc}"],
            border_code="31",
            title_code="1;31",
        )
        sys.exit(1)
    print(" " * 50, end="\r")

    auto_explain = args.explain

    try:
        while True:
            is_dangerous, reasons = check_dangerous(command)
            render_command_panel(command, is_dangerous, reasons)

            if auto_explain:
                auto_explain = False
                try:
                    print(style("Explaining command...", "34"), end="\r", flush=True)
                    explanation = explain_command(api_key, command, env_info)
                    print(" " * 40, end="\r")
                    print_panel(
                        "Command Breakdown",
                        explanation.splitlines(),
                        border_code="34",
                        title_code="1;34",
                    )
                except Exception as exc:
                    print(" " * 40, end="\r")
                    print(style(f"Could not fetch explanation: {exc}", "33"))

            default_choice = "cancel" if is_dangerous else "run"
            action = prompt_action(default_choice)

            if action == "cancel":
                print(style("Cancelled.", "2"))
                return

            if action == "explain":
                try:
                    print(style("Explaining command...", "34"), end="\r", flush=True)
                    explanation = explain_command(api_key, command, env_info)
                    print(" " * 40, end="\r")
                    print_panel(
                        "Command Breakdown",
                        explanation.splitlines(),
                        border_code="34",
                        title_code="1;34",
                    )
                except Exception as exc:
                    print(" " * 40, end="\r")
                    print(style(f"Could not fetch explanation: {exc}", "33"))
                continue

            if action == "edit":
                command = prompt_edit_command(command)
                continue

            if action == "run":
                print()
                result = subprocess.run(command, shell=True)
                log_history(query, command)
                sys.exit(result.returncode)
    except KeyboardInterrupt:
        print("\n" + style("Interrupted. Exiting.", "2"))
        sys.exit(130)


if __name__ == "__main__":
    main()
