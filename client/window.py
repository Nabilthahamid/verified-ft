"""A small window around client/cli.py: pick files, press Start. The only button during training is Cancel."""
import json, threading, tkinter as tk
from tkinter import filedialog, messagebox
from client.cli import start


def main():
    root = tk.Tk(); root.title("Verified fine-tuning: Start")
    v = {k: tk.StringVar() for k in ("server", "token", "dataset", "code_dir", "filter_file", "model_dir")}
    stop = threading.Event()
    def row(i, label, key, pick=None):
        tk.Label(root, text=label).grid(row=i, column=0, sticky="w")
        tk.Entry(root, textvariable=v[key], width=60, show="*" if key == "token" else "").grid(row=i, column=1)
        if pick: tk.Button(root, text="Browse", command=lambda: v[key].set(pick())).grid(row=i, column=2)
    row(0, "Server", "server"); row(1, "Token", "token")
    row(2, "Dataset file", "dataset", filedialog.askopenfilename)
    row(3, "Codebase folder", "code_dir", filedialog.askdirectory)
    row(4, "Data code file", "filter_file", filedialog.askopenfilename)
    row(5, "Model folder", "model_dir", filedialog.askdirectory)
    status = tk.Label(root, text="Ready", anchor="w"); status.grid(row=7, column=0, columnspan=3, sticky="we")
    def say(msg): root.after(0, lambda: status.config(text=msg))
    def confirm(files, skipped):                       # a thread must not open dialogs itself
        box, done = {}, threading.Event()
        def ask():
            text = f"{len(files)} files will be sent.\nSkipped: {len(skipped)}\n\nContinue?"
            box["ok"] = messagebox.askyesno("Send these files?", text); done.set()
        root.after(0, ask); done.wait(); return box["ok"]
    worker = []
    def go():
        go_btn.config(state="disabled"); stop.clear()
        t = threading.Thread(target=lambda: start(v["server"].get(), v["token"].get(), v["dataset"].get(), v["code_dir"].get(),
                                                  v["filter_file"].get(), v["model_dir"].get(), {}, confirm, say, stop.is_set),
                             daemon=True)
        worker[:] = [t]; t.start()
    def on_close():                                    # closing the window cancels the run: there is no way to pause it
        stop.set()
        def wait():
            root.destroy() if not (worker and worker[0].is_alive()) else root.after(500, wait)
        wait()
    root.protocol("WM_DELETE_WINDOW", on_close)
    go_btn = tk.Button(root, text="Start", command=go); go_btn.grid(row=6, column=1, sticky="w")
    tk.Button(root, text="Cancel", command=stop.set).grid(row=6, column=1, sticky="e")
    root.mainloop()


if __name__ == "__main__":
    main()
