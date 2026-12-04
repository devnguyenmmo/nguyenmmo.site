# ren.py
# Tab RenLink: (1) Ren link (random AZ128 theo post_id, xuất Excel, NHỚ THƯ MỤC XUẤT)
#              (2) Show files (dir /s /b style) NGAY TRONG TAB (không tạo tab mới)

import os, re, sys, fnmatch, json, random, string, threading, queue
import requests
from urllib.parse import urlparse, parse_qs

import tkinter as tk
from tkinter import ttk, filedialog, messagebox
from tkinter.scrolledtext import ScrolledText

# ================== Cấu hình lưu vị trí xuất ==================
CONFIG_FILE = "renlink_config.json"

def _load_config():
    try:
        with open(CONFIG_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}

def _save_config(cfg: dict):
    try:
        with open(CONFIG_FILE, "w", encoding="utf-8") as f:
            json.dump(cfg, f, ensure_ascii=False, indent=2)
    except Exception:
        pass

# ================== Tiện ích chung (Ren link) ==================
def random_az128():
    chars = string.ascii_letters + string.digits + "-_"
    return "AZ" + ''.join(random.choices(chars, k=128))

def get_post_id(post_url: str) -> str | None:
    headers = {
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,image/apng,*/*;q=0.8,application/signed-exchange;v=b3;q=0.7",
        "Accept-Encoding": "gzip, deflate, br, zstd",
        "Accept-Language": "vi",
        "Dpr": "1",
        "Priority": "u=0, i",
        "Sec-Ch-Prefers-Color-Scheme": "light",
        "Sec-Ch-Ua": '"Not;A=Brand";v="99", "Google Chrome";v="139", "Chromium";v="139"',
        "Sec-Ch-Ua-Full-Version-List": '"Not;A=Brand";v="99.0.0.0", "Google Chrome";v="139.0.7258.128","Chromium";v="139.0.7258.128"',
        "Sec-Ch-Ua-Mobile": "?0",
        "Sec-Ch-Ua-Model": "",
        "Sec-Ch-Ua-Platform": '"Windows"',
        "sec-ch-ua-platform-version": '"10.0.0"',
        "sec-fetch-dest": "document",
        "sec-fetch-mode": "navigate",
        "sec-fetch-site": "none",
        "sec-fetch-user": "?1",
        "upgrade-insecure-requests": "1",
        "user-agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/139.0.0.0 Safari/537.36"
    }
    try:
        resp = requests.get(post_url, headers=headers, timeout=15)
        resp.raise_for_status()
    except Exception:
        return None
    html = resp.text
    m = re.search(r'"post_id":"(\d+)"', html)
    return m.group(1) if m else None

def get_next_filename(base_dir: str, ext: str, suffix: str):
    n = 1
    while True:
        filename = f"{n}_{suffix}{ext}" if suffix else f"{n}{ext}"
        full = os.path.join(base_dir, filename)
        if not os.path.exists(full):
            return full
        n += 1

# ================== Writer (Excel đơn cột) ==================
def write_xlsx(filepath: str, urls: list[str], original_links: list[str]):
    try:
        from openpyxl import Workbook
    except Exception as e:
        raise RuntimeError("Thiếu thư viện openpyxl. Hãy cài: pip install openpyxl") from e
    wb = Workbook()
    ws = wb.active
    ws['A1'] = 'Danh sách link'
    for i, url in enumerate(urls, start=2):
        ws[f'A{i}'] = url
    # Lưu link gốc xuống dưới (cách 2 dòng)
    start_row = len(urls) + 3
    for j, link in enumerate(original_links, start=start_row):
        ws[f'A{j}'] = link
    wb.save(filepath)

# ================== WALK MATCH (Show files) ==================
def walk_match(root, pattern, include_dirs=True, include_files=True, ignore_case=True, stop_event=None):
    root = os.path.abspath(root)
    pat = pattern.lower() if ignore_case else pattern
    for r, dirs, files in os.walk(root, topdown=True):
        if stop_event and stop_event.is_set():
            return
        names = []
        if include_dirs:
            names.extend(dirs)
        if include_files:
            names.extend(files)
        for name in names:
            ok = fnmatch.fnmatch(name.lower(), pat) if ignore_case else fnmatch.fnmatchcase(name, pat)
            if ok:
                yield os.path.join(r, name)

# ================== UI Class ==================
class RenLinkTab:
    def __init__(self, app, tab_title: str = "Ren Link"):
        self.app = app
        self.root = app.root
        self.frame = ttk.Frame(app.tab_control)
        app.tab_control.add(self.frame, text=tab_title)

        self.cfg = _load_config()
        # ---- Khối 1: Ren link ----
        self._build_renlink_ui()
        ttk.Separator(self.frame, orient="horizontal").grid(row=999, column=0, columnspan=10, sticky="ew", pady=8)
        # ---- Khối 2: Show files (ngay trong tab) ----
        self._build_showfiles_ui()

        # Queue / stop cho show files
        self._scan_worker = None
        self._scan_stop_event = threading.Event()
        self._scan_q = queue.Queue()
        self.frame.after(50, self._drain_scan_queue)

    # ---------------- Ren link UI ----------------
    def _build_renlink_ui(self):
        r = 0
        lab_title = ttk.Label(self.frame, text="Ren Links", font=("Arial", 11, "bold"))
        lab_title.grid(row=r, column=0, columnspan=10, sticky="w", padx=10, pady=(10, 6))
        r += 1

        # Nhập links
        ttk.Label(self.frame, text="Nhập danh sách links:")\
            .grid(row=r, column=0, columnspan=10, sticky="w", padx=10)
        r += 1
        self.txt_links = ScrolledText(self.frame, height=8, wrap="none", width=120)
        self.txt_links.grid(row=r, column=0, columnspan=10, sticky="ew", padx=10, pady=(0,6))
        r += 1

        # Số lượng random/link
        fr_rand = ttk.Frame(self.frame)
        fr_rand.grid(row=r, column=0, columnspan=10, sticky="w", padx=10)
        ttk.Label(fr_rand, text="Số lần nhân: Từ").pack(side="left")
        self.ent_num_from = ttk.Entry(fr_rand, width=6); self.ent_num_from.insert(0, "10"); self.ent_num_from.pack(side="left", padx=(4,2))
        ttk.Label(fr_rand, text="đến").pack(side="left")
        self.ent_num_to = ttk.Entry(fr_rand, width=6); self.ent_num_to.insert(0, "14"); self.ent_num_to.pack(side="left", padx=(4,10))
        ttk.Label(fr_rand, text="Link gốc: Từ").pack(side="left")
        self.ent_batch_min = ttk.Entry(fr_rand, width=6); self.ent_batch_min.insert(0, "25"); self.ent_batch_min.pack(side="left", padx=(4,2))
        ttk.Label(fr_rand, text="đến").pack(side="left")
        self.ent_batch_max = ttk.Entry(fr_rand, width=6); self.ent_batch_max.insert(0, "30"); self.ent_batch_max.pack(side="left", padx=(4,10))
        ttk.Label(fr_rand, text="Đuôi tên file (vd: fb):").pack(side="left")
        self.ent_suffix = ttk.Entry(fr_rand, width=10); self.ent_suffix.pack(side="left", padx=(4,0))
        r += 1

        # Chọn nơi xuất + NHỚ LẦN TRƯỚC
        fr_out = ttk.Frame(self.frame)
        fr_out.grid(row=r, column=0, columnspan=10, sticky="ew", padx=10, pady=(6,0))
        fr_out.columnconfigure(1, weight=1)
        ttk.Label(fr_out, text="Thư mục xuất:").grid(row=0, column=0, sticky="e", padx=(0,6))
        self.ent_export_dir = ttk.Entry(fr_out)
        last_dir = self.cfg.get("export_dir", os.path.abspath("."))
        self.ent_export_dir.insert(0, last_dir)
        self.ent_export_dir.grid(row=0, column=1, sticky="ew")
        ttk.Button(fr_out, text="Chọn…", command=self._choose_export_dir).grid(row=0, column=2, padx=6)
        r += 1

        # Nút chạy + trạng thái
        fr_run = ttk.Frame(self.frame)
        fr_run.grid(row=r, column=0, columnspan=10, sticky="w", padx=10, pady=(6,6))
        self.btn_run = ttk.Button(fr_run, text="Bắt đầu", command=self._start_ren)
        self.btn_run.pack(side="left")
        ttk.Button(fr_run, text="Xóa log", command=lambda:self._set_status("")).pack(side="left", padx=(6,0))
        self.var_status = tk.StringVar(value="Chưa chạy.")
        ttk.Label(self.frame, textvariable=self.var_status).grid(row=r, column=5, columnspan=5, sticky="e", padx=10)
        r += 1

        # Log
        ttk.Label(self.frame, text="Log:").grid(row=r, column=0, columnspan=10, sticky="w", padx=10)
        r += 1
        self.txt_log = ScrolledText(self.frame, height=8, wrap="word", width=120)
        self.txt_log.grid(row=r, column=0, columnspan=10, sticky="nsew", padx=10, pady=(0,10))
        self.frame.rowconfigure(r, weight=1)

    def _set_status(self, s):
        self.var_status.set(s)

    def _append_log(self, s):
        self.txt_log.insert("end", s + "\n")
        self.txt_log.see("end")

    def _choose_export_dir(self):
        d = filedialog.askdirectory(initialdir=self.ent_export_dir.get() or ".")
        if d:
            self.ent_export_dir.delete(0, "end")
            self.ent_export_dir.insert(0, d)
            # LƯU NGAY khi chọn
            self.cfg["export_dir"] = d
            _save_config(self.cfg)

    def _start_ren(self):
        # Đọc input
        raw = self.txt_links.get("1.0", "end").strip()
        links = [ln.strip() for ln in raw.splitlines() if ln.strip()]
        if not links:
            messagebox.showerror("Lỗi", "Cần ít nhất 1 link Facebook.")
            return
        try:
            num_from = int(self.ent_num_from.get())
            num_to   = int(self.ent_num_to.get())
            if num_from <= 0 or num_to <= 0 or num_from > num_to:
                raise ValueError
        except Exception:
            messagebox.showerror("Lỗi", "Số link random / link gốc không hợp lệ.")
            return
        try:
            bmin = int(self.ent_batch_min.get())
            bmax = int(self.ent_batch_max.get())
            if bmin <= 0 or bmax <= 0 or bmin > bmax:
                raise ValueError
        except Exception:
            messagebox.showerror("Lỗi", "Batch size không hợp lệ.")
            return
        export_dir = self.ent_export_dir.get().strip() or "."
        if not os.path.isdir(export_dir):
            messagebox.showerror("Lỗi", f"Thư mục xuất không hợp lệ:\n{export_dir}")
            return
        suffix = self.ent_suffix.get().strip()

        # === LƯU CẤU HÌNH THƯ MỤC XUẤT (kể cả khi GÕ TAY) ===
        self.cfg["export_dir"] = export_dir
        _save_config(self.cfg)

        self.btn_run.config(state="disabled")
        self._set_status("Đang xử lý...")
        threading.Thread(
            target=self._ren_worker,
            args=(links, num_from, num_to, bmin, bmax, export_dir, suffix),
            daemon=True
        ).start()

    def _ren_worker(self, input_links, num_from, num_to, bmin, bmax, export_dir, suffix):
        from concurrent.futures import ThreadPoolExecutor
        done_lock = threading.Lock()
        done_count = 0

        def process_link(link, out_set):
            nonlocal done_count
            try:
                post_id = get_post_id(link)
                if not post_id:
                    return False, f"❌ Không tìm thấy post_id: {link}"
                url_parts = urlparse(link)
                parts = url_parts.path.strip('/').split('/')
                page = parts[0] if parts else ""
                qs = parse_qs(url_parts.query)
                comment_id = qs.get("comment_id", [None])[0]
                count = random.randint(num_from, num_to)
                for _ in range(count):
                    rand_str = random_az128()
                    new_url = f"https://www.facebook.com/{page}/posts/{post_id}_{rand_str}"
                    if comment_id:
                        new_url += f"?comment_id={comment_id}&__tn__=R]-R"
                    out_set.add(new_url)
                with done_lock:
                    done_count += 1
                return True, None
            except Exception as e:
                return False, f"❌ Lỗi: {link} → {e}"

        total = len(input_links)
        start = 0
        batch_idx = 0

        while start < total:
            batch_idx += 1
            batch_size = random.randint(bmin, bmax)
            end = min(start + batch_size, total)
            batch_links = input_links[start:end]
            out_set = set()
            errors = []

            with ThreadPoolExecutor(max_workers=max(1, len(batch_links))) as ex:
                futs = [ex.submit(process_link, lk, out_set) for lk in batch_links]
                for fut in futs:
                    ok, err = fut.result()
                    if not ok and err:
                        errors.append(err)

            # Ghi file
            try:
                all_urls = list(out_set)
                random.shuffle(all_urls)
                out_path = get_next_filename(export_dir, ".xlsx", suffix)
                write_xlsx(out_path, all_urls, batch_links)
                self._after(lambda: self._append_log(f"[Batch {batch_idx}] ✅ Lưu: {out_path}"))
            except Exception as e:
                self._after(lambda: self._append_log(f"[Batch {batch_idx}] ❌ Lỗi ghi file: {e}"))

            # Log lỗi (giới hạn hiển thị)
            if errors:
                for e in errors[:10]:
                    self._after(lambda e=e: self._append_log(e))
                if len(errors) > 10:
                    self._after(lambda: self._append_log(f"... còn {len(errors)-10} lỗi khác."))

            self._after(lambda: self._set_status(f"Batch {batch_idx}: done={done_count}, còn={total - end}"))
            start = end

        self._after(lambda: (self._set_status("Hoàn tất."), self.btn_run.config(state="normal")))

    def _after(self, fn):
        self.frame.after(0, fn)

    # ---------------- Show files UI ----------------
    def _build_showfiles_ui(self):
        r = 2000  # đặt xa hàng cho dễ nhìn tách khối
        title = ttk.Label(self.frame, text="Show File", font=("Arial", 11, "bold"))
        title.grid(row=r, column=0, columnspan=10, sticky="w", padx=10, pady=(2, 6))
        r += 1

        frm = ttk.Frame(self.frame)
        frm.grid(row=r, column=0, columnspan=10, sticky="ew", padx=10)
        frm.columnconfigure(1, weight=1)

        ttk.Label(frm, text="Mẫu (glob):").grid(row=0, column=0, sticky="w")
        self.ent_pat = ttk.Entry(frm)
        self.ent_pat.insert(0, "*qq*")
        self.ent_pat.grid(row=0, column=1, sticky="ew", padx=(6, 0))

        ttk.Label(frm, text="Thư mục gốc:").grid(row=1, column=0, sticky="w", pady=(6,0))
        root_box = ttk.Frame(frm); root_box.grid(row=1, column=1, sticky="ew", pady=(6,0))
        root_box.columnconfigure(0, weight=1)
        self.ent_root = ttk.Entry(root_box)
        self.ent_root.insert(0, self.cfg.get("showfiles_root", os.path.abspath(".")))
        self.ent_root.grid(row=0, column=0, sticky="ew")
        ttk.Button(root_box, text="Chọn…", command=self._choose_scan_dir).grid(row=0, column=1, padx=6)

        opt = ttk.Frame(frm); opt.grid(row=2, column=0, columnspan=2, sticky="w", pady=8)
        self.var_dirs = tk.BooleanVar(value=True)
        self.var_files = tk.BooleanVar(value=True)
        self.var_icase = tk.BooleanVar(value=True)
        ttk.Checkbutton(opt, text="Bao gồm thư mục", variable=self.var_dirs).pack(side="left")
        ttk.Checkbutton(opt, text="Bao gồm file", variable=self.var_files).pack(side="left", padx=(10,0))
        ttk.Checkbutton(opt, text="Không phân biệt hoa/thường", variable=self.var_icase).pack(side="left", padx=(10,0))

        btns = ttk.Frame(frm); btns.grid(row=3, column=0, columnspan=2, sticky="w")
        self.btn_start_scan = ttk.Button(btns, text="Lấy", command=self._start_scan)
        self.btn_start_scan.pack(side="left")
        self.btn_stop_scan  = ttk.Button(btns, text="Dừng", command=self._stop_scan, state="disabled")
        self.btn_stop_scan.pack(side="left", padx=6)
        ttk.Button(btns, text="Copy tất cả", command=self._copy_all_scan).pack(side="left")
        ttk.Button(btns, text="Xóa kết quả", command=self._clear_scan_out).pack(side="left", padx=6)

        self.lbl_status_scan = ttk.Label(frm, text="Sẵn sàng.")
        self.lbl_status_scan.grid(row=4, column=0, columnspan=2, sticky="w", pady=(6,0))

        r += 1
        self.out_scan = ScrolledText(self.frame, height=14, wrap="none", width=120)
        self.out_scan.grid(row=r, column=0, columnspan=10, sticky="nsew", padx=10, pady=(0,10))
        self.frame.rowconfigure(r, weight=1)

    def _choose_scan_dir(self):
        d = filedialog.askdirectory(initialdir=self.ent_root.get() or ".")
        if d:
            self.ent_root.delete(0, "end")
            self.ent_root.insert(0, d)
            self.cfg["showfiles_root"] = d
            _save_config(self.cfg)

    def _start_scan(self):
        if self._scan_worker and self._scan_worker.is_alive():
            return
        pattern = self.ent_pat.get().strip() or "*"
        root = self.ent_root.get().strip() or "."
        if not os.path.isdir(root):
            messagebox.showerror("Lỗi", f"Thư mục không hợp lệ:\n{root}")
            return
        if not (self.var_dirs.get() or self.var_files.get()):
            messagebox.showwarning("Chú ý", "Bạn phải chọn ít nhất một trong: thư mục / file.")
            return

        self._clear_scan_out()
        self._scan_stop_event.clear()
        self.btn_start_scan.configure(state="disabled")
        self.btn_stop_scan.configure(state="normal")
        self.lbl_status_scan.configure(text="Đang quét…")
        self._scan_worker = threading.Thread(
            target=self._scan_worker_fn,
            args=(root, pattern, self.var_dirs.get(), self.var_files.get(), self.var_icase.get(), self._scan_stop_event),
            daemon=True
        )
        self._scan_worker.start()

    def _stop_scan(self):
        if self._scan_worker and self._scan_worker.is_alive():
            self._scan_stop_event.set()
            self.lbl_status_scan.configure(text="Đang dừng…")

    def _scan_worker_fn(self, root, pattern, inc_dirs, inc_files, icase, stop_event):
        count = 0
        try:
            for p in walk_match(root, pattern, inc_dirs, inc_files, icase, stop_event):
                if stop_event.is_set():
                    break
                self._scan_q.put(("line", p))
                count += 1
                if count % 200 == 0:
                    self._scan_q.put(("status", f"Đã tìm thấy {count} mục…"))
        except Exception as e:
            self._scan_q.put(("error", str(e)))
        finally:
            self._scan_q.put(("done", count))

    def _drain_scan_queue(self):
        try:
            while True:
                kind, payload = self._scan_q.get_nowait()
                if kind == "line":
                    self.out_scan.insert("end", payload + "\n")
                    # chỉ cuộn thỉnh thoảng cho mượt
                    if int(self.out_scan.index('end-1c').split('.')[0]) % 50 == 0:
                        self.out_scan.see("end")
                elif kind == "status":
                    self.lbl_status_scan.configure(text=payload)
                elif kind == "error":
                    messagebox.showerror("Lỗi", payload)
                elif kind == "done":
                    total = payload
                    if self._scan_stop_event.is_set():
                        self.lbl_status_scan.configure(text=f"Đã dừng. Có {total} mục.")
                    else:
                        self.lbl_status_scan.configure(text=f"Xong. Tìm thấy {total} mục.")
                    self.btn_start_scan.configure(state="normal")
                    self.btn_stop_scan.configure(state="disabled")
        except queue.Empty:
            pass
        finally:
            self.frame.after(50, self._drain_scan_queue)

    def _copy_all_scan(self):
        text = self.out_scan.get("1.0", "end-1c")
        if not text:
            return
        self.frame.clipboard_clear()
        self.frame.clipboard_append(text)
        self.lbl_status_scan.configure(text="Đã copy tất cả vào clipboard.")

    def _clear_scan_out(self):
        self.out_scan.delete("1.0", "end")

# ----------------- Entry cho all.py -----------------
def attach(app, tab_title: str = "Ren Link"):
    return RenLinkTab(app, tab_title)
