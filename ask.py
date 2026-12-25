#!/usr/bin/env python3
"""ask-sh: Lightweight Local Terminal AI Command Assistant."""

from __future__ import annotations

import argparse
from datetime import datetime
import json
import os
from pathlib import Path
import platform
import re
import subprocess
import sys

from dotenv import load_dotenv
from rich import box
from rich.console import Console
from rich.panel import Panel
from rich.prompt import Prompt
from rich.table import Table
from rich.text import Text

try:
    import readline  # noqa: F401
except ImportError:
    readline = None  # type: ignore[assignment]

MODEL_NAME = "gemini-2.5-flash"
HISTORY_FILE = Path.home() / ".ask_sh_history.log"
SCRIPT_DIR = Path(__file__).resolve().parent

console = Console()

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
        re.compile(r"\b(?:wget|curl)\b[^|\n]*\|\s*(?:sudo\s+)?(?:sh|bash|zsh)\b", re.IGNORECASE),
        "Piping remote download directly into a shell",
    ),
    (
        re.compile(r">\s*/dev/(?:sd|nvme|hd|mmcblk|disk)\w*", re.IGNORECASE),
        "Direct write to a block device",
    ),
)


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


def load_api_key() -> str:
    """Load GEMINI_API_KEY from cwd .env or script directory .env."""
    cwd_env = Path.cwd() / ".env"
    script_env = SCRIPT_DIR / ".env"

    if cwd_env.is_file():
        load_dotenv(dotenv_path=cwd_env, override=False)
    if script_env.is_file():
        load_dotenv(dotenv_path=script_env, override=False)

    api_key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not api_key or api_key == "your_api_key_here":
        message = Text()
        message.append("GEMINI_API_KEY is not configured.\n\n", style="bold red")
        message.append("To get started:\n", style="bold")
        message.append("  1. Get a free API key from Google AI Studio: https://aistudio.google.com/\n")
        message.append(f"  2. Add it to {script_env} (or a .env file in your current directory):\n")
        message.append("     GEMINI_API_KEY=your_actual_api_key\n")
        message.append("  3. Or export it in your shell:\n")
        message.append("     export GEMINI_API_KEY=your_actual_api_key")
        console.print(
            Panel(
                message,
                title="[bold red]Missing API Key[/bold red]",
                border_style="red",
                padding=(1, 2),
            )
        )
        sys.exit(1)

    return api_key


def build_genai_client(api_key: str):
    """Initialize and return a google-genai Client."""
    try:
        from google import genai
    except ImportError:
        console.print(
            Panel(
                "Missing dependency: [bold]google-genai[/bold].\n"
                "Run [cyan]./install.sh[/cyan] or [cyan]pip install -r requirements.txt[/cyan].",
                title="[bold red]Dependency Error[/bold red]",
                border_style="red",
            )
        )
        sys.exit(1)

    return genai.Client(api_key=api_key)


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


def generate_command(client, query: str, env_info: dict[str, str]) -> str:
    """Translate a plain-English request into a raw OS-aware shell command."""
    from google.genai import types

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

    response = client.models.generate_content(
        model=MODEL_NAME,
        contents=query,
        config=types.GenerateContentConfig(
            system_instruction=system_instruction,
            temperature=0.1,
        ),
    )

    command = clean_command_output(response.text or "")
    if not command:
        raise RuntimeError("Gemini returned an empty command. Try rephrasing your request.")
    return command


def explain_command(client, command: str, env_info: dict[str, str]) -> str:
    """Fetch a concise 2-3 bullet plain-English explanation of a shell command."""
    from google.genai import types

    system_instruction = (
        f"You are explaining a shell command for {env_info['os']} ({env_info['shell']}). "
        "Respond with a concise 2-3 bullet plain-English breakdown of what the command "
        "and its key flags do. Use simple '- ' bullet points. Keep it brief, practical, "
        "and free of extra filler."
    )

    response = client.models.generate_content(
        model=MODEL_NAME,
        contents=f"Explain this command:\n{command}",
        config=types.GenerateContentConfig(
            system_instruction=system_instruction,
            temperature=0.2,
        ),
    )
    return (response.text or "").strip()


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
    """Display the generated command inside a color-coded Rich panel."""
    if is_dangerous:
        body = Text()
        body.append(command, style="bold white")
        body.append("\n\nFlagged: ", style="bold bright_red")
        body.append("; ".join(reasons), style="yellow")
        console.print(
            Panel(
                body,
                title="[bold bright_red]⚠️ CAUTION: Potentially Destructive Command[/bold bright_red]",
                border_style="bright_red",
                padding=(1, 2),
            )
        )
    else:
        console.print(
            Panel(
                Text(command, style="bold cyan"),
                title="[bold green]Suggested Command[/bold green]",
                border_style="green",
                padding=(1, 2),
            )
        )


def prompt_edit_command(current_command: str) -> str:
    """Prompt the user to edit the command, pre-filled when readline is available."""
    if readline is not None:
        def prefill_hook() -> None:
            readline.insert_text(current_command)
            readline.redisplay()

        readline.set_startup_hook(prefill_hook)
        try:
            edited = input("Edit command: ").strip()
        finally:
            readline.set_startup_hook(None)
        return edited or current_command

    edited = Prompt.ask("[bold yellow]Edit command[/bold yellow]", default=current_command).strip()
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
        console.print(f"[yellow]Warning: could not write history log: {exc}[/yellow]")


def show_history(limit: int = 10) -> None:
    """Render the last N executed commands from ~/.ask_sh_history.log."""
    if not HISTORY_FILE.exists():
        console.print(
            Panel(
                f"No history found yet at [cyan]{HISTORY_FILE}[/cyan].\n"
                "Run a command with [bold]ask \"your request\"[/bold] to start logging.",
                title="[bold blue]Command History[/bold blue]",
                border_style="blue",
            )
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
        console.print("[dim]History log is empty.[/dim]")
        return

    recent = entries[-limit:]
    table = Table(
        title=f"Last {len(recent)} Executed Commands",
        box=box.ROUNDED,
        header_style="bold cyan",
        show_lines=True,
    )
    table.add_column("Timestamp", style="dim", no_wrap=True)
    table.add_column("Request", style="white")
    table.add_column("Command", style="bold green")

    for item in recent:
        table.add_row(item["timestamp"], item["query"], item["command"])

    console.print(table)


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
        console.print(
            Panel(
                'Usage: [bold cyan]ask "your plain-English request"[/bold cyan]\n'
                "Run [bold]ask --help[/bold] for flags and examples.",
                title="[bold]ask-sh[/bold]",
                border_style="blue",
            )
        )
        sys.exit(0)

    env_info = detect_environment()
    api_key = load_api_key()
    client = build_genai_client(api_key)

    try:
        with console.status(
            f"[bold cyan]Thinking ({env_info['os']})...[/bold cyan]", spinner="dots"
        ):
            command = generate_command(client, query, env_info)
    except Exception as exc:
        console.print(
            Panel(
                f"[bold red]Failed to generate command:[/bold red] {exc}",
                border_style="red",
            )
        )
        sys.exit(1)

    auto_explain = args.explain

    try:
        while True:
            is_dangerous, reasons = check_dangerous(command)
            render_command_panel(command, is_dangerous, reasons)

            if auto_explain:
                auto_explain = False
                try:
                    with console.status("[bold blue]Explaining command...[/bold blue]", spinner="dots"):
                        explanation = explain_command(client, command, env_info)
                    console.print(
                        Panel(
                            explanation,
                            title="[bold blue]Command Breakdown[/bold blue]",
                            border_style="blue",
                            padding=(1, 2),
                        )
                    )
                except Exception as exc:
                    console.print(f"[yellow]Could not fetch explanation: {exc}[/yellow]")

            default_choice = "cancel" if is_dangerous else "run"
            action = Prompt.ask(
                "[bold]Action[/bold]",
                choices=["run", "explain", "edit", "cancel"],
                default=default_choice,
            )

            if action == "cancel":
                console.print("[dim]Cancelled.[/dim]")
                return

            if action == "explain":
                try:
                    with console.status("[bold blue]Explaining command...[/bold blue]", spinner="dots"):
                        explanation = explain_command(client, command, env_info)
                    console.print(
                        Panel(
                            explanation,
                            title="[bold blue]Command Breakdown[/bold blue]",
                            border_style="blue",
                            padding=(1, 2),
                        )
                    )
                except Exception as exc:
                    console.print(f"[yellow]Could not fetch explanation: {exc}[/yellow]")
                continue

            if action == "edit":
                command = prompt_edit_command(command)
                continue

            if action == "run":
                console.print()
                result = subprocess.run(command, shell=True)
                log_history(query, command)
                sys.exit(result.returncode)
    except KeyboardInterrupt:
        console.print("\n[dim]Interrupted. Exiting.[/dim]")
        sys.exit(130)


if __name__ == "__main__":
    main()
