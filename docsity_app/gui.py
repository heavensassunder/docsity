"""Tkinter dashboard for the Docsity Bulk Uploader."""
import queue
import threading
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from .config import BASE_DIR, load_config, save_config
from .processor import Processor
from .uploader import DocsityUploader


class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("Docsity Bulk Uploader")
        self.geometry("800x700")
        self.minsize(700, 600)

        self.cfg = load_config()
        if not self.cfg["input_folder"]:
            self.cfg["input_folder"] = str(BASE_DIR / "to_upload")
        if not self.cfg["finished_folder"]:
            self.cfg["finished_folder"] = str(BASE_DIR / "finished")

        self.log_q = queue.Queue()
        self.processor = None
        self.paused = False
        self.login_uploader = DocsityUploader(
            BASE_DIR, self._log, pause_fn=self._queue_pause)
        self.login_thread = None
        self.login_stop = threading.Event()

        self._build_ui()
        self._load_fields()
        self.protocol("WM_DELETE_WINDOW", self._on_close)
        self.after(120, self._poll_queue)

    # ---------------- UI construction ----------------
    def _build_ui(self):
        pad = {"padx": 8, "pady": 4}

        # ---- folders ----
        folders = ttk.LabelFrame(self, text="Folders", padding=8)
        folders.pack(fill="x", **pad)
        self.input_var = tk.StringVar()
        self.finished_var = tk.StringVar()
        ttk.Label(folders, text="To upload:").grid(row=0, column=0, sticky="w")
        ttk.Entry(folders, textvariable=self.input_var).grid(
            row=0, column=1, sticky="ew", padx=4)
        ttk.Button(folders, text="Browse",
                   command=lambda: self._browse(self.input_var)).grid(row=0, column=2)
        ttk.Label(folders, text="Finished:").grid(row=1, column=0, sticky="w")
        ttk.Entry(folders, textvariable=self.finished_var).grid(
            row=1, column=1, sticky="ew", padx=4)
        ttk.Button(folders, text="Browse",
                   command=lambda: self._browse(self.finished_var)).grid(row=1, column=2)
        folders.columnconfigure(1, weight=1)

        # ---- AI settings ----
        ai = ttk.LabelFrame(self, text="AI settings (reads each PDF and fills the form)", padding=8)
        ai.pack(fill="x", **pad)
        self.provider_var = tk.StringVar()
        self.key_var = tk.StringVar()
        self.model_var = tk.StringVar()
        ttk.Label(ai, text="Provider:").grid(row=0, column=0, sticky="w")
        ttk.Combobox(ai, textvariable=self.provider_var,
                     values=["openai", "anthropic", "gemini"],
                     state="readonly", width=14).grid(row=0, column=1, sticky="w", padx=4)
        ttk.Label(ai, text="Model:").grid(row=0, column=2, sticky="w")
        ttk.Entry(ai, textvariable=self.model_var, width=22).grid(row=0, column=3, sticky="w", padx=4)
        ttk.Label(ai, text="API key:").grid(row=1, column=0, sticky="w")
        ttk.Entry(ai, textvariable=self.key_var, show="*", width=60).grid(
            row=1, column=1, columnspan=3, sticky="ew", padx=4)
        ai.columnconfigure(1, weight=1)

        # ---- upload settings ----
        up = ttk.LabelFrame(self, text="Upload settings", padding=8)
        up.pack(fill="x", **pad)
        self.price_var = tk.StringVar()
        self.year_var = tk.StringVar()
        self.delay_min_var = tk.StringVar()
        self.delay_max_var = tk.StringVar()
        self.target_var = tk.StringVar()
        self.compress_var = tk.BooleanVar()
        self.test_var = tk.BooleanVar()
        ttk.Label(up, text="Price (points):").grid(row=0, column=0, sticky="w")
        ttk.Entry(up, textvariable=self.price_var, width=8).grid(row=0, column=1, padx=4)
        ttk.Label(up, text="Academic year:").grid(row=0, column=2, sticky="w")
        ttk.Entry(up, textvariable=self.year_var, width=12).grid(row=0, column=3, padx=4)
        ttk.Label(up, text="Delay min (s):").grid(row=0, column=4, sticky="w")
        ttk.Entry(up, textvariable=self.delay_min_var, width=6).grid(row=0, column=5, padx=4)
        ttk.Label(up, text="Delay max (s):").grid(row=0, column=6, sticky="w")
        ttk.Entry(up, textvariable=self.delay_max_var, width=6).grid(row=0, column=7, padx=4)
        ttk.Checkbutton(up, text="Compress PDFs before upload",
                        variable=self.compress_var).grid(row=1, column=0, columnspan=3, sticky="w")
        ttk.Label(up, text="Target MB:").grid(row=1, column=3, sticky="w")
        ttk.Entry(up, textvariable=self.target_var, width=8).grid(row=1, column=4, padx=4)
        ttk.Checkbutton(up, text="TEST MODE (fill form, never upload)",
                        variable=self.test_var).grid(row=1, column=5, columnspan=3, sticky="w")

        # ---- controls ----
        controls = ttk.Frame(self, padding=8)
        controls.pack(fill="x", **pad)
        self.login_btn = ttk.Button(controls, text="1. Login to Docsity",
                                    command=self._on_login)
        self.login_btn.pack(side="left", padx=4)
        self.start_btn = ttk.Button(controls, text="2. Start", command=self._on_start)
        self.start_btn.pack(side="left", padx=4)
        self.pause_btn = ttk.Button(controls, text="Pause", command=self._on_pause,
                                    state="disabled")
        self.pause_btn.pack(side="left", padx=4)
        self.stop_btn = ttk.Button(controls, text="Stop", command=self._on_stop,
                                   state="disabled")
        self.stop_btn.pack(side="left", padx=4)

        # ---- progress ----
        prog = ttk.Frame(self, padding=8)
        prog.pack(fill="x", **pad)
        self.progress_bar = ttk.Progressbar(prog, mode="determinate")
        self.progress_bar.pack(fill="x")
        self.counts_label = ttk.Label(prog, text="Uploaded: 0   Failed: 0   Total: 0")
        self.counts_label.pack(anchor="w")
        self.status_label = ttk.Label(prog, text="Idle.")
        self.status_label.pack(anchor="w")

        # ---- log ----
        log_frame = ttk.LabelFrame(self, text="Log", padding=8)
        log_frame.pack(fill="both", expand=True, **pad)
        self.log_text = tk.Text(log_frame, height=12, wrap="word", state="disabled")
        scrollbar = ttk.Scrollbar(log_frame, command=self.log_text.yview)
        self.log_text.configure(yscrollcommand=scrollbar.set)
        self.log_text.pack(side="left", fill="both", expand=True)
        scrollbar.pack(side="right", fill="y")

    # ---------------- field <-> config ----------------
    def _load_fields(self):
        c = self.cfg
        self.input_var.set(c["input_folder"])
        self.finished_var.set(c["finished_folder"])
        self.provider_var.set(c["ai_provider"])
        self.key_var.set(c["ai_api_key"])
        self.model_var.set(c["ai_model"])
        self.price_var.set(str(c["default_price_points"]))
        self.year_var.set(c["academic_year"])
        self.delay_min_var.set(str(c["delay_min_seconds"]))
        self.delay_max_var.set(str(c["delay_max_seconds"]))
        self.target_var.set(str(c["compress_target_mb"]))
        self.compress_var.set(bool(c["compress_enabled"]))
        self.test_var.set(bool(c["test_mode"]))

    def _read_fields(self):
        c = self.cfg
        c["input_folder"] = self.input_var.get().strip()
        c["finished_folder"] = self.finished_var.get().strip()
        c["ai_provider"] = self.provider_var.get().strip() or "openai"
        c["ai_api_key"] = self.key_var.get().strip()
        c["ai_model"] = self.model_var.get().strip() or "gpt-4o-mini"
        try:
            c["default_price_points"] = int(self.price_var.get())
        except ValueError:
            c["default_price_points"] = 100
        c["academic_year"] = self.year_var.get().strip()
        try:
            c["delay_min_seconds"] = float(self.delay_min_var.get())
            c["delay_max_seconds"] = float(self.delay_max_var.get())
        except ValueError:
            c["delay_min_seconds"], c["delay_max_seconds"] = 15, 40
        try:
            c["compress_target_mb"] = float(self.target_var.get())
        except ValueError:
            c["compress_target_mb"] = 25
        c["compress_enabled"] = bool(self.compress_var.get())
        c["test_mode"] = bool(self.test_var.get())

    def _browse(self, var):
        path = filedialog.askdirectory()
        if path:
            var.set(path)

    # ---------------- logging / progress ----------------
    def _log(self, msg):
        self.log_q.put(("log", msg))

    def _queue_pause(self, message):
        self.log_q.put(("pause", message))

    def _progress(self, done, failed, total, current):
        self.log_q.put(("progress", (done, failed, total, current)))

    def _poll_queue(self):
        try:
            while True:
                kind, payload = self.log_q.get_nowait()
                if kind == "log":
                    self.log_text.configure(state="normal")
                    self.log_text.insert("end", payload + "\n")
                    self.log_text.see("end")
                    self.log_text.configure(state="disabled")
                elif kind == "progress":
                    done, failed, total, current = payload
                    self.progress_bar["maximum"] = max(total, 1)
                    self.progress_bar["value"] = done + failed
                    self.counts_label.config(
                        text=f"Uploaded: {done}   Failed: {failed}   Total: {total}")
                    self.status_label.config(text=f"Current: {current}")
                elif kind == "pause":
                    self._set_running(False)
                    self.status_label.config(text="Paused - manual action needed")
                    messagebox.showwarning("Manual action needed", payload)
                elif kind == "done":
                    self._set_running(False)
                    paused = bool(payload)
                    self.status_label.config(
                        text="Paused - manual action needed" if paused else "Finished.")
        except queue.Empty:
            pass
        self.after(120, self._poll_queue)

    # ---------------- actions ----------------
    def _stop_login_monitor(self):
        self.login_stop.set()
        if self.login_thread is not None and self.login_thread.is_alive():
            self.login_thread.join(timeout=2)
        if self.login_thread is not None and self.login_thread.is_alive():
            return False
        self.login_thread = None
        return True

    def _run_login(self, stop_event):
        try:
            self.login_uploader.open_login_browser(stop_event=stop_event)
        except Exception as error:
            self._log(f"Login browser error: {error}")

    def _close_worker_browser(self):
        """Release the saved Docsity profile before opening another browser."""
        if self.processor is not None:
            try:
                self.processor.uploader.close()
            except Exception:
                pass

    def _on_login(self):
        self._read_fields()
        save_config(self.cfg)
        self._close_worker_browser()
        if not self._stop_login_monitor():
            messagebox.showwarning(
                "Login browser still open",
                "Close the login browser window, then try again.")
            return
        self._log("Opening Docsity login browser...")
        self.login_stop = threading.Event()
        self.login_thread = threading.Thread(
            target=self._run_login, args=(self.login_stop,), daemon=True)
        self.login_thread.start()
        messagebox.showinfo(
            "Log in to Docsity",
            "A browser window has opened.\n\n"
            "1. Log in to Docsity.\n"
            "2. Close the browser window.\n"
            "3. Press Start.\n\n"
            "Your login is saved - you only need to do this once.")

    def _on_start(self):
        self._read_fields()
        if not self.cfg["input_folder"] or not self.cfg["finished_folder"]:
            messagebox.showwarning("Missing folders",
                                   "Choose a 'To upload' folder and a 'Finished' folder first.")
            return
        if not self.cfg["ai_api_key"]:
            messagebox.showwarning("Missing API key",
                                   "Enter your AI API key in the AI settings.")
            return
        save_config(self.cfg)
        # If a previous run paused for login/billing, the user has had a chance
        # to fill it in the still-open browser. Close it before reusing the profile.
        self._close_worker_browser()
        if not self._stop_login_monitor():
            messagebox.showwarning(
                "Login browser still open",
                "Close the login browser window, then press Start again.")
            return
        self.login_uploader.close()  # free the profile before the worker uses it
        self.processor = Processor(self.cfg, self._log, self._progress,
                                   pause_fn=self._queue_pause)
        self.paused = False
        threading.Thread(target=self._run_worker, daemon=True).start()
        self._set_running(True)
        self._log("Starting...")

    def _run_worker(self):
        try:
            self.processor.run()
        except Exception as e:
            self._log(f"Unexpected error: {e}")
        finally:
            self.log_q.put(("done", self.processor.keep_browser_open))

    def _on_pause(self):
        if self.processor is None:
            return
        self.paused = not self.paused
        self.processor.set_paused(self.paused)
        self.pause_btn.config(text="Resume" if self.paused else "Pause")
        self._log("Paused." if self.paused else "Resumed.")

    def _on_stop(self):
        if self.processor is not None:
            self.processor.request_stop()
            self._log("Stopping after the current file...")

    def _set_running(self, running: bool):
        self.start_btn.config(state="disabled" if running else "normal")
        self.login_btn.config(state="disabled" if running else "normal")
        self.pause_btn.config(state="normal" if running else "disabled")
        self.stop_btn.config(state="normal" if running else "disabled")
        if not running:
            self.pause_btn.config(text="Pause")

    def _on_close(self):
        if self.processor is not None:
            self.processor.request_stop()
            self._close_worker_browser()
        if self._stop_login_monitor():
            self.login_uploader.close()
        self._read_fields()
        save_config(self.cfg)
        self.destroy()


def main():
    App().mainloop()


if __name__ == "__main__":
    main()
