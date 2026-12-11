import queue
import threading
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk
from urllib.error import HTTPError

from flickr_album import Stopped, album_address, check, choose, resolve, save, scan


SAMPLE = "https://www.flickr.com/photos/96214039@N04/albums/72177720337055526/"


class Window:
    def __init__(self, root):
        self.root = root
        root.title("Flickr 相簿下載器")
        root.geometry("920x610")
        root.minsize(690, 470)
        self.url = tk.StringVar(value=SAMPLE)
        self.folder = tk.StringVar(value=str(Path.home() / "Downloads" / "Flickr"))
        self.fallback = tk.BooleanVar()
        self.status = tk.StringVar(value="貼上相簿網址後，按「讀取相簿」。")
        self.caption = tk.StringVar(value="照片清單")
        self.photos = {}
        self.address = None
        self.busy = self.closing = False
        self.events = queue.Queue()
        self.stop = threading.Event()
        body = ttk.Frame(root, padding=16)
        body.pack(fill="both", expand=True)
        body.columnconfigure(1, weight=1)
        body.rowconfigure(4, weight=1)

        def row(label, var, button, command, index):
            ttk.Label(body, text=label).grid(row=index, column=0, sticky="w", padx=(0, 10))
            entry = ttk.Entry(body, textvariable=var)
            entry.grid(row=index, column=1, sticky="ew", pady=4)
            action = ttk.Button(body, text=button, command=command)
            action.grid(row=index, column=2, sticky="ew", padx=(8, 0))
            return entry, action

        self.url_entry, self.load = row("相簿網址", self.url, "讀取相簿", self.start_scan, 0)
        self.dir_entry, self.browse = row("儲存位置", self.folder, "選擇資料夾", self.pick_folder, 1)
        self.option = ttk.Checkbutton(body, variable=self.fallback, text="沒有 Original 時，下載可用的最大尺寸",
                                      command=self.refresh_sizes)
        self.option.grid(row=2, column=1, sticky="w", pady=4)
        ttk.Label(body, textvariable=self.caption, font=("Microsoft JhengHei UI", 12, "bold")).grid(
            row=3, column=0, columnspan=3, sticky="w", pady=(12, 6))
        frame = ttk.Frame(body)
        frame.grid(row=4, column=0, columnspan=3, sticky="nsew")
        self.table = ttk.Treeview(frame, columns=("name", "size", "result"), show="headings", selectmode="extended")
        for key, name, width in (("name", "照片", 260), ("size", "檔案版本與尺寸", 210), ("result", "狀態", 260)):
            self.table.heading(key, text=name)
            self.table.column(key, width=width, minwidth=110)
        bar = ttk.Scrollbar(frame, orient="vertical", command=self.table.yview)
        self.table.configure(yscrollcommand=bar.set)
        bar.pack(side="right", fill="y")
        self.table.pack(fill="both", expand=True)
        self.progress = ttk.Progressbar(body)
        self.progress.grid(row=5, column=0, columnspan=3, sticky="ew", pady=(12, 4))
        ttk.Label(body, textvariable=self.status, wraplength=650).grid(row=6, column=0, columnspan=3, sticky="w")
        actions = ttk.Frame(body)
        actions.grid(row=7, column=0, columnspan=3, sticky="ew", pady=(10, 0))
        self.all = ttk.Button(actions, text="下載全部", command=lambda: self.start_download(list(self.photos)))
        self.some = ttk.Button(actions, text="下載選取", command=lambda: self.start_download(self.table.selection()))
        self.cancel = ttk.Button(actions, text="停止", command=self.stop.set)
        for btn in (self.all, self.some, self.cancel):
            btn.pack(side="left", padx=(0, 6))
        self.controls()
        root.protocol("WM_DELETE_WINDOW", self.close)
        root.after(80, self.poll)

    def controls(self):
        for widget in (self.url_entry, self.dir_entry, self.load, self.browse, self.option):
            widget.state(["disabled" if self.busy else "!disabled"])
        for widget in (self.all, self.some):
            widget.state(["!disabled" if self.photos and not self.busy else "disabled"])
        self.cancel.state(["!disabled" if self.busy else "disabled"])

    def pick_folder(self):
        chosen = filedialog.askdirectory(title="選擇儲存位置")
        if chosen:
            self.folder.set(chosen)

    def launch(self, work):
        self.busy = True
        self.stop.clear()
        self.controls()

        def run():
            try:
                work()
            except Stopped:
                self.emit("status", "已停止。已下載完成的檔案會保留。")
            except Exception as e:
                self.emit("status", f"作業失敗：{e}")
            finally:
                self.emit("done")
        threading.Thread(target=run, daemon=True).start()

    def emit(self, event, *values):
        self.events.put((event, values))

    def start_scan(self):
        try:
            address = album_address(self.url.get())
        except ValueError as e:
            return messagebox.showwarning("相簿網址", str(e))
        self.address = address
        self.photos.clear()
        self.table.delete(*self.table.get_children())
        self.caption.set("照片清單")
        self.progress.configure(mode="indeterminate")
        self.progress.start()
        self.status.set("正在連線至 Flickr…")

        def work():
            title, total, photos = scan(address[0], self.stop, lambda s: self.emit("status", s))
            self.emit("album", title, total, photos)
        self.launch(work)

    def size_label(self, photo):
        if photo.sizes is None:
            return "下載時確認"
        choice = choose(photo, self.fallback.get())
        if not choice:
            return "無符合條件的版本"
        key, (w, h, _) = choice
        return f"{'Original' if key == 'o' else key} · {w} × {h}"

    def refresh_sizes(self):
        for photo in self.photos.values():
            self.table.set(photo.id, "size", self.size_label(photo))

    def start_download(self, ids):
        if not ids:
            return messagebox.showinfo("下載選取", "請在清單中選取照片，可使用 Ctrl 或 Shift 多選。")
        try:
            if album_address(self.url.get()) != self.address:
                raise ValueError("相簿網址已變更，請先按「讀取相簿」。")
            if not self.folder.get().strip():
                raise ValueError("請選擇儲存位置。")
        except ValueError as e:
            return messagebox.showwarning("下載", str(e))
        _, owner, album = self.address
        folder = Path(self.folder.get().strip()).expanduser() / album
        fallback = self.fallback.get()
        selected = [self.photos[pid] for pid in ids]
        self.progress.configure(mode="determinate", maximum=len(selected), value=0)
        self.status.set("準備下載…")

        def work():
            folder.mkdir(parents=True, exist_ok=True)
            counts = dict.fromkeys(["已下載", "已存在", "略過", "失敗"], 0)
            for index, photo in enumerate(selected, 1):
                check(self.stop)
                self.emit("status", f"處理 {index} / {len(selected)}　{photo.title}")
                try:
                    resolve(owner, photo, self.stop)
                    choice = choose(photo, fallback)
                    status = save(folder, owner, photo, choice, self.stop) if choice else "略過"
                    detail = status if status != "略過" else "略過，未提供此版本下載"
                except Stopped:
                    raise
                except HTTPError as e:
                    if e.code == 429:
                        self.emit("row", index - 1, photo, "待重試，Flickr 限流")
                        self.emit("status", "Flickr 暫時限制流量，已停止。稍後再按下載，已完成的檔案會跳過。")
                        return
                    status, detail = "失敗", f"失敗：HTTP {e.code}"
                except Exception as e:
                    status, detail = "失敗", f"失敗：{e}"
                counts[status] += 1
                self.emit("row", index, photo, detail)
                self.stop.wait(.2)
            summary = "，".join(f"{name} {n}" for name, n in counts.items())
            self.emit("status", f"{summary}。儲存於 {folder}")
        self.launch(work)

    def poll(self):
        while not self.events.empty():
            event, args = self.events.get_nowait()
            if event == "status":
                self.status.set(args[0])
            elif event == "album":
                title, total, photos = args
                self.photos = {p.id: p for p in photos}
                self.caption.set(f"{title}　·　{len(photos)} / {total} 張")
                for p in photos:
                    self.table.insert("", "end", iid=p.id, values=(p.title, self.size_label(p), "待下載"))
                self.status.set("相簿已就緒。" if len(photos) == total else
                                f"清單數量不符：相簿標示 {total} 張，目前列出 {len(photos)} 張。可重讀相簿。")
            elif event == "row":
                index, photo, detail = args
                self.progress["value"] = index
                self.table.item(photo.id, values=(photo.title, self.size_label(photo), detail))
                self.table.see(photo.id)
            elif event == "done":
                if str(self.progress["mode"]) == "indeterminate":
                    self.progress.stop()
                    self.progress.configure(mode="determinate", value=0)
                self.busy = False
                if self.closing:
                    self.root.destroy()
                    return
                self.controls()
        self.root.after(80, self.poll)

    def close(self):
        if self.busy:
            self.stop.set()
            self.closing = True
            self.status.set("正在停止作業並關閉…")
        else:
            self.root.destroy()


if __name__ == "__main__":
    root = tk.Tk()
    Window(root)
    root.mainloop()
