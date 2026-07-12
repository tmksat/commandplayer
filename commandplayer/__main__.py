#!/usr/bin/env python3
"""CommandPlayer command-line entry point."""

import argparse
import fcntl
import subprocess
import json
import threading
import queue
import signal
import os
import pty
import select
import struct
import termios
import time

from commandplayer import __version__

tk = None
ttk = None
simpledialog = None
messagebox = None

_PTY_ROWS = 24
_PTY_COLUMNS = 120


def load_tkinter():
    """Load Tkinter only when the GUI is started."""
    global tk, ttk, simpledialog, messagebox

    import tkinter as tk
    from tkinter import ttk, simpledialog, messagebox


def _set_pty_window_size(fd: int) -> None:
    """Set a stable pseudo-terminal size for width-aware commands."""
    try:
        fcntl.ioctl(
            fd,
            termios.TIOCSWINSZ,
            struct.pack("HHHH", _PTY_ROWS, _PTY_COLUMNS, 0, 0),
        )
    except OSError:
        pass


class CommandPlayer:
    def __init__(self, master, commands_file="commands.json"):
        self.master = master
        self.master.title(f"commandplayer {__version__}")
        self.context_menu_visible = False
        self.commands_file = commands_file

        self.load_commands_from_file()
        self.command_argument_enabled = {
            i: bool(command.get('argument_enabled', False))
            for i, command in enumerate(self.commands)
        }
        self.command_arguments = {
            i: str(command.get('arguments') or "")
            for i, command in enumerate(self.commands)
        }
        self.argument_entries = {}

        self.create_widgets()
        self.configure_layout()

        self.processes = {}
        self.threads = {}
        self.queues = {}
        self.output_buffer = []  # Buffer command output before rendering.

    def create_widgets(self):
        self.button_frame = ttk.Frame(self.master)
        self.button_frame.grid(row=0, column=0, sticky="nsew", padx=5, pady=5)

        self.create_command_buttons()

        self.response_area = tk.Text(self.master, height=10, width=50)
        self.response_area.grid(row=0, column=1, sticky="nsew", padx=5, pady=5)

        self.scrollbar = ttk.Scrollbar(
            self.master, orient="vertical", command=self.response_area.yview)
        self.response_area['yscrollcommand'] = self.scrollbar.set
        self.scrollbar.grid(row=0, column=2, sticky='ns')

        self.control_frame = ttk.Frame(self.master)
        self.control_frame.grid(
            row=1, column=0, columnspan=3, sticky="ew", padx=5, pady=5)

        self.clear_btn = ttk.Button(
            self.control_frame, text="Clear Output", command=self.clear_output)
        self.clear_btn.pack(side=tk.LEFT, padx=5)

        self.add_btn = ttk.Button(
            self.control_frame, text="Add Button", command=self.add_button)
        self.add_btn.pack(side=tk.LEFT, padx=5)

        self.remove_btn = ttk.Button(
            self.control_frame, text="Remove Button", command=self.remove_button)
        self.remove_btn.pack(side=tk.LEFT, padx=5)

        self.exit_btn = ttk.Button(
            self.control_frame, text="Exit", command=self.on_exit)
        self.exit_btn.pack(side=tk.RIGHT, padx=5)

        # Context menu for copying selected output text.
        self.menu = tk.Menu(self.master, tearoff=0)
        self.menu.add_command(label="Copy", command=self.copy_selected_text)
        self.response_area.bind(
            "<Button-3>", self.show_context_menu_for_selected_text)
        self.master.bind_all("<ButtonPress>", self.hide_context_menu, add="+")

    def configure_layout(self):
        self.master.grid_columnconfigure(1, weight=1)
        self.master.grid_rowconfigure(0, weight=1)

    def create_command_buttons(self):
        for widget in self.button_frame.winfo_children():
            widget.destroy()
        self.argument_entries = {}

        for i, command in enumerate(self.commands):
            btn_frame = ttk.Frame(self.button_frame)
            btn_frame.grid(row=i, column=0, padx=5, pady=5, sticky="ew")

            btn = ttk.Button(
                btn_frame,
                text=command['name'],
                command=lambda x=i: self.execute_command(x),
            )
            btn.pack(side=tk.LEFT, padx=(0, 5))

            argument_enabled_var = tk.BooleanVar(
                value=self.command_argument_enabled.get(i, False))
            argument_entry_var = tk.StringVar(
                value=self.command_arguments.get(i, ""))
            argument_check = ttk.Checkbutton(
                btn_frame,
                text="Args",
                variable=argument_enabled_var,
                command=lambda x=i: self._update_argument_entry_state(x),
            )
            argument_check.pack(side=tk.LEFT, padx=(0, 5))

            argument_entry = ttk.Entry(
                btn_frame,
                textvariable=argument_entry_var,
                width=24,
            )
            argument_entry.pack(side=tk.LEFT, padx=(0, 5), fill=tk.X,
                                expand=True)
            self.argument_entries[i] = argument_entry

            argument_enabled_var.trace_add(
                "write",
                lambda *_, x=i, var=argument_enabled_var:
                    self._update_argument_enabled(x, var.get()),
            )
            argument_entry_var.trace_add(
                "write",
                lambda *_, x=i, var=argument_entry_var:
                    self._update_command_arguments(x, var.get()),
            )
            self.command_argument_enabled[i] = argument_enabled_var.get()
            self.command_arguments[i] = argument_entry_var.get()

            kill_btn = ttk.Button(btn_frame, text="Kill",
                                  command=lambda x=i: self.kill_command(x))
            kill_btn.pack(side=tk.LEFT)

            edit_btn = ttk.Button(btn_frame, text="Edit",
                                  command=lambda x=i: self.edit_command(x))
            edit_btn.pack(side=tk.LEFT, padx=(5, 0))

            self._update_argument_entry_state(i)

    def _update_argument_enabled(self, index, enabled):
        self.command_argument_enabled[index] = enabled
        self._save_command_argument_options(index)
        self._update_argument_entry_state(index)

    def _update_command_arguments(self, index, arguments):
        self.command_arguments[index] = arguments
        self._save_command_argument_options(index)

    def _save_command_argument_options(self, index):
        if index >= len(self.commands):
            return

        self.commands[index]['argument_enabled'] = (
            self.command_argument_enabled.get(index, False)
        )
        self.commands[index]['arguments'] = self.command_arguments.get(
            index, "")
        self.save_commands_to_file()

    def _update_argument_entry_state(self, index):
        argument_entry = self.argument_entries.get(index)
        if argument_entry is None:
            return

        enabled = self.command_argument_enabled.get(index, False)
        argument_entry.configure(state=tk.NORMAL if enabled else tk.DISABLED)

    def _build_command(self, index):
        command = self.commands[index]['command']
        if not self.command_argument_enabled.get(index, False):
            return command

        arguments = self.command_arguments.get(index, "").strip()
        if not arguments:
            return command

        return f"{command} {arguments}"

    def execute_command(self, index):
        if index in self.processes:
            if self.processes[index].poll() is None:
                self.output_buffer.append(
                    "\nTerminating the existing process...\n")
                self.kill_command(index)
            else:
                del self.processes[index]
                del self.queues[index]
                del self.threads[index]

        command = self._build_command(index)

        self.output_buffer.append(f"\nExecuting command: {command}\n")

        master_fd, slave_fd = pty.openpty()
        _set_pty_window_size(slave_fd)

        process = subprocess.Popen(
            command,
            shell=True,
            stdout=slave_fd,
            stderr=slave_fd,
            stdin=slave_fd,
            preexec_fn=os.setsid,
        )
        self.processes[index] = process

        os.close(slave_fd)

        q = queue.Queue()
        self.queues[index] = q

        thread = threading.Thread(
            target=self.read_output, args=(master_fd, q, index))
        thread.daemon = True
        thread.start()
        self.threads[index] = thread

        self.update_output(index)

    def read_output(self, fd, q, index):
        while True:
            try:
                rlist, _, _ = select.select([fd], [], [], 0.1)
                if rlist:
                    output = os.read(fd, 1024).decode(errors='replace')
                    output = output.replace("\r\n", "\n").replace("\r", "")
                    if output:
                        q.put(output)
                    else:
                        break
                if index not in self.processes:
                    break
            except (OSError, ValueError):
                break
        os.close(fd)
        q.put(None)  # Use None as the process-finished signal.

    def update_output(self, index):
        if index not in self.queues:
            return

        try:
            while True:
                data = self.queues[index].get_nowait()
                if data is None:  # The process has finished.
                    self.output_buffer.append("\nProcess finished\n")
                    break
                self.output_buffer.append(data)
        except queue.Empty:
            pass

        # Refresh the text area at a fixed interval.
        if self.output_buffer:
            self.response_area.insert(tk.END, ''.join(self.output_buffer))
            self.response_area.see(tk.END)
            self.output_buffer.clear()
        self.master.after(
            100, lambda: self.update_output(index))   # Schedule the next update.

    def kill_command(self, index):
        if index in self.processes:
            try:
                os.killpg(os.getpgid(
                    self.processes[index].pid), signal.SIGTERM)
            except ProcessLookupError:
                pass
            del self.processes[index]
            self.output_buffer.append("\nProcess terminated\n")

    def edit_command(self, index):
        edit_window = tk.Toplevel(self.master)
        edit_window.title(f"Edit Command {index+1}")

        name_label = ttk.Label(edit_window, text="Button Name:")
        name_label.grid(row=0, column=0, padx=5, pady=5)
        name_entry = ttk.Entry(edit_window, width=50)
        name_entry.insert(0, self.commands[index]['name'])
        name_entry.grid(row=0, column=1, padx=5, pady=5)

        command_label = ttk.Label(edit_window, text="Command:")
        command_label.grid(row=1, column=0, padx=5, pady=5)
        command_entry = ttk.Entry(edit_window, width=50)
        command_entry.insert(0, self.commands[index]['command'])
        command_entry.grid(row=1, column=1, padx=5, pady=5)

        save_btn = ttk.Button(edit_window, text="Save", command=lambda: self.save_command(
            index, name_entry.get(), command_entry.get(), edit_window))
        save_btn.grid(row=2, column=1, pady=5)

    def save_command(self, index, new_name, new_command, window):
        self.commands[index] = {
            'name': new_name,
            'command': new_command,
            'argument_enabled': self.command_argument_enabled.get(
                index, False),
            'arguments': self.command_arguments.get(index, ""),
        }
        self.save_commands_to_file()
        self.create_command_buttons()
        window.destroy()

    def save_commands_to_file(self):
        if hasattr(self, 'command_argument_enabled'):
            for index, command in enumerate(self.commands):
                command['argument_enabled'] = (
                    self.command_argument_enabled.get(index, False)
                )
                command['arguments'] = self.command_arguments.get(index, "")

        with open(self.commands_file, 'w', encoding='utf-8') as f:
            json.dump(self.commands, f, indent=4, ensure_ascii=False)
            f.write("\n")

    def load_commands_from_file(self):
        try:
            with open(self.commands_file, 'r', encoding='utf-8') as f:
                self.commands = json.load(f)
            if self._normalize_commands():
                self.save_commands_to_file()
        except FileNotFoundError:
            self.commands = [
                {
                    'name': f'Command {i+1}',
                    'command': cmd,
                    'argument_enabled': False,
                    'arguments': "",
                }
                for i, cmd in enumerate(
                    ["ls", "pwd", "date", "whoami", "uname -a"])
            ]
            self.save_commands_to_file()

    def _normalize_commands(self):
        changed = False
        for command in self.commands:
            if 'argument_enabled' not in command:
                command['argument_enabled'] = False
                changed = True
            if 'arguments' not in command:
                command['arguments'] = ""
                changed = True
        return changed

    def clear_output(self):
        self.response_area.delete(1.0, tk.END)

    def add_button(self):
        new_name = simpledialog.askstring("Add Button", "Enter button name:")
        if new_name:
            self.commands.append({
                'name': new_name,
                'command': '',
                'argument_enabled': False,
                'arguments': "",
            })
            self.save_commands_to_file()
            self.create_command_buttons()

    def remove_button(self):
        if len(self.commands) > 1:
            removed_index = len(self.commands) - 1
            self.commands.pop()
            self.command_argument_enabled.pop(removed_index, None)
            self.command_arguments.pop(removed_index, None)
            self.argument_entries.pop(removed_index, None)
            self.save_commands_to_file()
            self.create_command_buttons()
        else:
            messagebox.showwarning("Warning", "Cannot remove the last button.")

    def on_exit(self):
        for index in list(self.processes.keys()):
            self.kill_command(index)
        self.master.destroy()

    def focus_and_show_context_menu(self, event):
        self.response_area.focus_set()
        self.show_context_menu(event)

    def show_context_menu(self, event):
        try:
            self.context_menu_visible = True
            self.menu.tk_popup(event.x_root, event.y_root)
        finally:
            self.menu.grab_release()

    def hide_context_menu(self, event=None):
        if not self.context_menu_visible:
            return None
        if event is not None and event.widget == self.menu:
            return None

        self.menu.unpost()
        self.context_menu_visible = False
        return None

    def show_context_menu_for_selected_text(self, event):
        if not self.is_selected_text_at(event):
            return None

        self.response_area.focus_set()
        self.show_context_menu(event)
        return "break"

    def is_selected_text_at(self, event):
        try:
            click_index = self.response_area.index(f"@{event.x},{event.y}")
            return (
                self.response_area.compare(
                    click_index, ">=", tk.SEL_FIRST)
                and self.response_area.compare(click_index, "<=", tk.SEL_LAST)
            )
        except tk.TclError:
            return False

    def copy_selected_text(self):
        try:
            selected_text = self.response_area.get(tk.SEL_FIRST, tk.SEL_LAST)
            self.master.clipboard_clear()
            self.master.clipboard_append(selected_text)
            self.hide_context_menu()
        except tk.TclError:
            pass


def main():
    """Run the command-line entry point."""
    parser = argparse.ArgumentParser(
        prog="commandplayer",
        description="Run the CommandPlayer GUI.",
    )
    parser.add_argument(
        "-V",
        "--version",
        action="version",
        version=f"%(prog)s {__version__}",
    )
    parser.add_argument(
        "-c",
        "--commands-file",
        default="commands.json",
        help="Path to the commands JSON file.",
    )
    args = parser.parse_args()

    load_tkinter()
    root = tk.Tk()
    CommandPlayer(root, commands_file=args.commands_file)
    root.mainloop()


if __name__ == "__main__":
    main()
