from __future__ import annotations

import os
import platform
import shlex
import subprocess
from pathlib import Path

import gradio as gr


ROOT = Path(__file__).resolve().parent
WORKDIR = ROOT
MAX_OUTPUT_CHARS = 12000
DEFAULT_TIMEOUT = 30


def _shell_command(command: str, timeout: int) -> tuple[str, str]:
    command = command.strip()
    if not command:
        return "", "Enter a command first."

    if os.name == "nt":
        shell_cmd = ["cmd.exe", "/c", command]
    else:
        shell_cmd = ["/bin/bash", "-lc", command]

    try:
        completed = subprocess.run(
            shell_cmd,
            cwd=WORKDIR,
            capture_output=True,
            text=True,
            timeout=max(1, min(timeout, 300)),
            env={
                **os.environ,
                "PYTHONUNBUFFERED": "1",
                "TERM": os.environ.get("TERM", "xterm-256color"),
            },
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        partial = (exc.stdout or "") + (exc.stderr or "")
        partial = partial.strip()
        if len(partial) > MAX_OUTPUT_CHARS:
            partial = partial[:MAX_OUTPUT_CHARS] + "\n[truncated]"
        return partial, f"Timed out after {timeout}s"

    output = "".join(part for part in [completed.stdout, completed.stderr] if part)
    if not output:
        output = "(no output)"
    if len(output) > MAX_OUTPUT_CHARS:
        output = output[:MAX_OUTPUT_CHARS] + "\n[truncated]"

    status = f"exit code {completed.returncode}"
    return output, status


def run_command(command: str, timeout: int) -> tuple[str, str]:
    return _shell_command(command, timeout)


def run_presets(choice: str) -> tuple[str, str]:
    presets = {
        "List files": "Get-ChildItem" if os.name == "nt" else "ls -la",
        "Python version": "python --version",
        "Working dir": "pwd" if os.name != "nt" else "Get-Location",
        "Git status": "git status --short",
        "Installed packages": "python -m pip list --format=columns",
    }
    command = presets.get(choice, "")
    return _shell_command(command, DEFAULT_TIMEOUT)


with gr.Blocks(
    title="Qwen3.8-27B Command Space",
    theme=gr.themes.Soft(primary_hue="gray", secondary_hue="slate"),
) as demo:
    gr.Markdown(
        f"""
# Qwen3.8-27B Command Space

Run shell commands inside the Space container and inspect the output directly in the browser.

Current runtime: `{platform.system()} {platform.release()}`
"""
    )

    with gr.Row():
        command = gr.Textbox(
            label="Command",
            placeholder="python --version",
            lines=3,
            scale=4,
        )
        timeout = gr.Slider(
            minimum=1,
            maximum=300,
            value=DEFAULT_TIMEOUT,
            step=1,
            label="Timeout (seconds)",
            scale=1,
        )

    with gr.Row():
        run_button = gr.Button("Run command", variant="primary")
        stop_note = gr.Markdown("Commands execute in the Space container, not your local machine.")

    with gr.Row():
        preset = gr.Dropdown(
            ["List files", "Python version", "Working dir", "Git status", "Installed packages"],
            value="List files",
            label="Quick command",
        )
        preset_button = gr.Button("Run preset")

    output = gr.Textbox(label="Standard output / error", lines=20, interactive=False)
    status = gr.Textbox(label="Status", interactive=False, value="Idle")

    run_button.click(run_command, inputs=[command, timeout], outputs=[output, status])
    command.submit(run_command, inputs=[command, timeout], outputs=[output, status])
    preset_button.click(run_presets, inputs=[preset], outputs=[output, status])


if __name__ == "__main__":
    demo.launch()
