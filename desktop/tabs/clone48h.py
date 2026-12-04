# clone48h.py
# -*- coding: utf-8 -*-

import os
import json
import time
import threading
import queue
from datetime import datetime

import requests
import tkinter as tk
from tkinter import ttk, messagebox
from tkinter.scrolledtext import ScrolledText

# ================== CONFIG DIR ==================
BASE_DIR = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
CONFIG_DIR = os.path.join(BASE_DIR, "config_all")
os.makedirs(CONFIG_DIR, exist_ok=True)

API_URL = "https://clone48h.com/ajaxs/client/product.php"
CONFIG_FILE = os.path.join(CONFIG_DIR, "clone48h_config.json")

# API lấy thông tin profile (money)
PROFILE_URL = (
    ""
)


def safe_load_json(path: str):
    try:
        if not os.path.exists(path):
            return None
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return None


def safe_save_json(path: str, data: dict):
    try:
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        os.replace(tmp, path)
        return True
    except Exception:
        return False


def extract_price(v):
    """
    Cố gắng bóc số tiền từ nhiều định dạng khác nhau:
    - số int/float
    - chuỗi có kèm 'đ', dấu '.', ',' ...
    """
    if isinstance(v, (int, float)):
        return float(v)
    if isinstance(v, str):
        filtered = "".join(ch for ch in v if (ch.isdigit() or ch in ",."))
        if not filtered:
            return None
        filtered = filtered.replace(".", "").replace(",", "")
        try:
            return float(filtered)
        except Exception:
            return None
    return None


class Clone48Tab:
    def __init__(self, app, tab_title="Clone48h"):
        self.app = app
        self.root: tk.Tk = app.root
        self.nb: ttk.Notebook = app.tab_control

        # state
        self._stop_event = threading.Event()
        self._worker_thread = None
        self._q: "queue.Queue[dict]" = queue.Queue()

        # bound variables
        self.var_id = tk.StringVar(value="1601,542")
        self.var_amount = tk.StringVar(value="1")
        self.var_target = tk.StringVar(value="10")
        self.var_interval = tk.StringVar(value="0.3")
        self.var_max_price = tk.StringVar(value="400")
        self.var_coupon = tk.StringVar(value="")
        self.var_token = tk.StringVar(value="")
        self.var_show_token = tk.BooleanVar(value=False)

        self.var_ok = tk.IntVar(value=0)
        self.var_fail = tk.IntVar(value=0)
        self.var_last_msg = tk.StringVar(value="")
        self.var_money = tk.StringVar(value="--")

        # Định dạng DATA: "uid|pass|cookie|token" hoặc "cookie|token"
        self.var_format = tk.StringVar(value="uid|pass|cookie|token")

        # Lưu toàn bộ DATA raw để switch định dạng bất cứ lúc nào
        self._data_raw_lines: list[str] = []

        # widgets
        self.ent_amount = None
        self._token_entry = None
        self.btn_start = None
        self.btn_stop = None
        self.btn_switch_fmt = None
        self.tree = None
        self.txt = None

        # tạo tab
        frame = ttk.Frame(self.nb)
        self.nb.add(frame, text=tab_title)

        self._build_ui(frame)
        self._load_config_into_ui()   # nạp config nếu có

        # Session riêng cho profile + bắt đầu vòng lấy số dư sau 5s
        self._profile_session = requests.Session()
        self.root.after(5000, self._schedule_money_fetch)

        # bắt đầu drain queue log
        self.root.after(80, self._drain_queue)

    # ================= UI =================
    def _build_ui(self, parent):
        frm = ttk.Frame(parent, padding=10)
        frm.pack(fill="both", expand=True)

        top = ttk.LabelFrame(frm, text="Cấu hình", padding=10)
        top.pack(fill="x")

        ttk.Label(top, text="Product ID (nhiều ID):").grid(row=0, column=0, sticky="w")
        ttk.Entry(top, textvariable=self.var_id, width=30).grid(row=0, column=1, sticky="w", padx=6)

        ttk.Label(top, text="Amount:").grid(row=0, column=2, sticky="w")
        # Amount luôn = 1, không cho sửa
        self.ent_amount = ttk.Entry(
            top,
            textvariable=self.var_amount,
            width=8,
            state="readonly"
        )
        self.ent_amount.grid(row=0, column=3, sticky="w", padx=6)

        ttk.Label(top, text="Target success:").grid(row=0, column=4, sticky="w")
        ttk.Entry(top, textvariable=self.var_target, width=8).grid(row=0, column=5, sticky="w", padx=6)

        ttk.Label(top, text="Interval (s):").grid(row=0, column=6, sticky="w")
        ttk.Entry(top, textvariable=self.var_interval, width=8).grid(row=0, column=7, sticky="w", padx=6)

        ttk.Label(top, text="Max price/acc (đ):").grid(row=1, column=0, sticky="w", pady=(8, 0))
        ttk.Entry(top, textvariable=self.var_max_price, width=10).grid(
            row=1, column=1, sticky="w", padx=6, pady=(8, 0)
        )

        ttk.Label(top, text="Coupon:").grid(row=1, column=2, sticky="w", pady=(8, 0))
        ttk.Entry(top, textvariable=self.var_coupon, width=20).grid(
            row=1, column=3, sticky="w", padx=6, pady=(8, 0)
        )

        ttk.Label(top, text="Token:").grid(row=2, column=0, sticky="w", pady=(8, 0))
        self._token_entry = ttk.Entry(top, textvariable=self.var_token, width=80, show="•")
        self._token_entry.grid(row=2, column=1, columnspan=7, sticky="w", padx=6, pady=(8, 0))

        def toggle_show():
            self._token_entry.configure(show="" if self.var_show_token.get() else "•")

        ttk.Checkbutton(
            top,
            text="Hiện token",
            variable=self.var_show_token,
            command=toggle_show
        ).grid(row=3, column=1, sticky="w", pady=(6, 0))

        btns = ttk.Frame(top)
        btns.grid(row=0, column=8, rowspan=4, padx=(12, 0), sticky="ns")

        self.btn_start = ttk.Button(btns, text="Start", command=self.start)
        self.btn_start.pack(fill="x")

        self.btn_stop = ttk.Button(btns, text="Stop", command=self.stop, state="disabled")
        self.btn_stop.pack(fill="x", pady=6)

        ttk.Button(btns, text="Save config", command=self.save_config_now).pack(fill="x")
        ttk.Button(btns, text="Load config", command=self._load_config_into_ui).pack(fill="x", pady=(6, 0))

        # ===== Stats
        stat = ttk.LabelFrame(frm, text="Trạng thái", padding=10)
        stat.pack(fill="x", pady=(10, 0))

        ttk.Label(stat, text="Success (acc):").grid(row=0, column=0, sticky="w")
        ttk.Label(stat, textvariable=self.var_ok).grid(row=0, column=1, padx=6, sticky="w")

        ttk.Label(stat, text="Fail/Skip (req):").grid(row=0, column=2, padx=(20, 0), sticky="w")
        ttk.Label(stat, textvariable=self.var_fail).grid(row=0, column=3, padx=6, sticky="w")

        ttk.Label(stat, text="Last msg:").grid(row=0, column=4, padx=(20, 0), sticky="w")
        ttk.Label(stat, textvariable=self.var_last_msg).grid(row=0, column=5, sticky="w")

        ttk.Label(stat, text="Số dư (money):").grid(row=1, column=0, pady=(6, 0), sticky="w")
        ttk.Label(stat, textvariable=self.var_money).grid(row=1, column=1, pady=(6, 0), sticky="w")

        # ===== Middle: table + data
        mid = ttk.PanedWindow(frm, orient="horizontal")
        mid.pack(fill="both", expand=True, pady=(10, 0))

        left = ttk.LabelFrame(mid, text="Log (không lưu file)", padding=8)
        right = ttk.LabelFrame(mid, text="DATA trả về (không lưu file)", padding=8)
        mid.add(left, weight=1)
        mid.add(right, weight=1)

        # thêm cột extra để show giá mỗi acc
        self.tree = ttk.Treeview(
            left,
            columns=("time", "pid", "status", "extra", "msg"),
            show="headings",
            height=18,
        )
        for c, w in zip(("time", "pid", "status", "extra", "msg"), (80, 60, 100, 140, 520)):
            self.tree.heading(c, text=c)
            self.tree.column(c, width=w, anchor="w")

        ysb = ttk.Scrollbar(left, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=ysb.set)
        self.tree.pack(side="left", fill="both", expand=True)
        ysb.pack(side="right", fill="y")

        self.txt = ScrolledText(right, font=("Consolas", 10), wrap="word")
        self.txt.pack(fill="both", expand=True)

        btm = ttk.Frame(right)
        btm.pack(fill="x", pady=(6, 0))

        # Nút switch định dạng
        self.btn_switch_fmt = ttk.Button(
            btm,
            text="Định dạng: uid|pass|cookie|token",
            command=self._toggle_format,
        )
        self.btn_switch_fmt.pack(side="left")

        # Các nút copy
        btn_frame = ttk.Frame(btm)
        btn_frame.pack(side="left", padx=(16, 0))

        ttk.Button(btn_frame, text="Copy ALL DATA", command=self.copy_all_data).pack(side="left")
        ttk.Button(btn_frame, text="Copy selected", command=self.copy_selected_text).pack(side="left", padx=8)

        ttk.Button(btm, text="Clear log + data", command=self.clear_all).pack(side="right")

    # ================= CONFIG SAVE/LOAD =================
    def _collect_config(self) -> dict:
        # chỉ lưu thông số; KHÔNG lưu log/data
        return {
            "product_ids": self.var_id.get().strip(),
            "amount": self.var_amount.get().strip(),  # luôn là "1"
            "target_success": self.var_target.get().strip(),
            "interval": self.var_interval.get().strip(),
            "max_price": self.var_max_price.get().strip(),
            "coupon": self.var_coupon.get().strip(),
            "token": self.var_token.get().strip(),
            "show_token": bool(self.var_show_token.get()),
            "data_format": self.var_format.get(),
        }

    def save_config_now(self):
        cfg = self._collect_config()
        ok = safe_save_json(CONFIG_FILE, cfg)
        if not ok:
            messagebox.showerror("Lỗi", f"Không lưu được {CONFIG_FILE}")
        else:
            messagebox.showinfo("OK", f"Đã lưu config vào {CONFIG_FILE}")

    def _load_config_into_ui(self):
        cfg = safe_load_json(CONFIG_FILE)
        if not cfg:
            return
        self.var_id.set(cfg.get("product_ids", self.var_id.get()))
        # Amount luôn = 1, bỏ qua config cũ
        self.var_amount.set("1")
        self.var_target.set(cfg.get("target_success", self.var_target.get()))
        self.var_interval.set(cfg.get("interval", self.var_interval.get()))
        self.var_max_price.set(cfg.get("max_price", self.var_max_price.get()))
        self.var_coupon.set(cfg.get("coupon", self.var_coupon.get()))
        self.var_token.set(cfg.get("token", self.var_token.get()))
        self.var_show_token.set(bool(cfg.get("show_token", False)))
        self.var_format.set(cfg.get("data_format", self.var_format.get()))
        if self._token_entry is not None:
            self._token_entry.configure(show="" if self.var_show_token.get() else "•")
        if self.btn_switch_fmt is not None:
            self._update_format_button_text()

    # ================= HELPERS =================
    def copy_all_data(self):
        s = self.txt.get("1.0", "end-1c")
        self.root.clipboard_clear()
        self.root.clipboard_append(s)

    def copy_selected_text(self):
        try:
            s = self.txt.get("sel.first", "sel.last")
        except tk.TclError:
            return
        self.root.clipboard_clear()
        self.root.clipboard_append(s)

    def clear_all(self):
        # clear log + data + counters
        for item in self.tree.get_children():
            self.tree.delete(item)
        self.txt.delete("1.0", "end")
        self.var_ok.set(0)
        self.var_fail.set(0)
        self.var_last_msg.set("")
        # clear luôn list raw
        self._data_raw_lines.clear()

    # ================= DATA FORMAT HELPERS =================
    def _parse_data_line(self, line: str):
        """
        Bóc uid | pass | cookie (chứa c_user=...) | token (bắt đầu EA...)
        từ 1 dòng DATA trả về của clone48h.
        Nếu không đủ dữ liệu sẽ trả về (None, None, None, None).
        """
        raw = line.strip()
        if not raw:
            return None, None, None, None

        parts = [p.strip() for p in raw.split("|") if p.strip()]
        if not parts:
            return None, None, None, None

        uid = parts[0] if len(parts) >= 1 else None
        pwd = parts[1] if len(parts) >= 2 else None

        # Tìm cookie theo c_user=
        cookie = None
        for p in parts:
            if "c_user=" in p:
                cookie = p.strip()
                break
        # fallback: nếu không thấy c_user= thì lấy phần thứ 3
        if cookie is None and len(parts) >= 3:
            cookie = parts[2].strip()

        # Tìm token bắt đầu bằng EA...
        token = None
        for p in parts:
            ps = p.strip()
            if ps.startswith("EA"):
                token = ps
                break

        return uid, pwd, cookie, token

    def _format_data_line(self, line: str) -> str:
        """
        Format lại 1 dòng DATA theo switch:
        - "uid|pass|cookie|token"
        - "cookie|token"
        Nếu không parse được thì trả nguyên dòng.
        """
        fmt = self.var_format.get()
        uid, pwd, cookie, token = self._parse_data_line(line)

        if fmt == "uid|pass|cookie|token":
            if uid and pwd and cookie and token:
                return f"{uid}|{pwd}|{cookie}|{token}"
            return line
        elif fmt == "cookie|token":
            if cookie and token:
                return f"{cookie}|{token}"
            return line
        else:
            return line

    def _rebuild_data_text(self):
        """Xóa ô DATA và build lại toàn bộ từ raw lines theo định dạng hiện tại."""
        self.txt.delete("1.0", "end")
        for l in self._data_raw_lines:
            self.txt.insert("end", self._format_data_line(l) + "\n")
        self.txt.see("end")

    def _toggle_format(self):
        """Nút switch: bấm 1 cái đổi qua lại giữa 2 định dạng và build lại toàn bộ DATA."""
        cur = self.var_format.get()
        if cur == "uid|pass|cookie|token":
            self.var_format.set("cookie|token")
        else:
            self.var_format.set("uid|pass|cookie|token")
        self._update_format_button_text()
        self._rebuild_data_text()

    def _update_format_button_text(self):
        if self.btn_switch_fmt is None:
            return
        self.btn_switch_fmt.config(text=f"Định dạng: {self.var_format.get()}")

    # ================= UI QUEUE =================
    def _drain_queue(self):
        try:
            while True:
                it = self._q.get_nowait()
                kind = it.get("kind")
                if kind == "row":
                    self.tree.insert("", "end", values=it["values"])
                    self.tree.yview_moveto(1)
                    self.var_last_msg.set(it["values"][-1])

                    # đếm thống kê
                    if not it.get("dont_count", False):
                        success_units = int(it.get("success_units", 0) or 0)
                        if success_units > 0:
                            # cộng theo số ACC thực
                            self.var_ok.set(self.var_ok.get() + success_units)
                        else:
                            # "done" đã loại bằng dont_count, còn lại tính fail/skip mỗi request
                            self.var_fail.set(self.var_fail.get() + 1)

                elif kind == "data":
                    # Lưu raw, hiển thị theo định dạng hiện tại
                    for l in it["lines"]:
                        self._data_raw_lines.append(l)
                        self.txt.insert("end", self._format_data_line(l) + "\n")
                    self.txt.see("end")

                elif kind == "done":
                    # worker báo đã dừng (đủ target hoặc stop)
                    self.btn_start.config(state="normal")
                    self.btn_stop.config(state="disabled")
                self._q.task_done()
        except queue.Empty:
            pass

        self.root.after(80, self._drain_queue)

    # ================= PROFILE MONEY =================
    def _schedule_money_fetch(self):
        """
        Mỗi 5 giây gọi 1 lần (nếu app chưa stop) để lấy số dư 'money'
        """
        if self._stop_event.is_set():
            return
        # chạy HTTP trong thread để không block UI
        threading.Thread(target=self._fetch_money_once, daemon=True).start()
        # hẹn lần tiếp theo sau 5 giây
        self.root.after(5000, self._schedule_money_fetch)

    def _fetch_money_once(self):
        try:
            r = self._profile_session.get(PROFILE_URL, timeout=10)
            j = r.json()
            if j.get("status") == "success":
                money = (j.get("data") or {}).get("money")
                if money is not None:
                    # cập nhật UI trong thread chính
                    self.root.after(0, lambda: self.var_money.set(str(money)))
        except Exception:
            # Nếu lỗi thì bỏ qua, lần sau gọi lại
            pass

    # ================= WORKER =================
    def _worker_loop(self, ids, amt, target, interval, coupon, token):
        sess = requests.Session()
        headers = {
            "User-Agent": "Mozilla/5.0",
            "Accept": "application/json, text/javascript, */*; q=0.01",
            "Content-Type": "application/x-www-form-urlencoded; charset=UTF-8",
            "X-Requested-With": "XMLHttpRequest",
            "Origin": "https://clone48h.com",
            "Referer": "https://clone48h.com/",
        }

        try:
            max_price = float(self.var_max_price.get().strip())
        except Exception:
            max_price = 400.0  # fallback

        ok = 0     # TỔNG SỐ ACC mua được
        idx = 0    # dùng PID hiện tại; chỉ đổi khi out-of-stock / skip / giá cao

        OUT_OF_STOCK_KEYS = [
            "không đủ",
            "không đủ số lượng",
            "số lượng còn lại trong hệ thống không đủ",
            "out of stock",
            "not enough",
        ]

        while not self._stop_event.is_set() and ok < target:
            pid = ids[idx]
            now = datetime.now().strftime("%H:%M:%S")

            # 1) GỌI total_payment ĐỂ CHECK GIÁ
            total_price = None
            tp_msg = ""
            try:
                tp_payload = {
                    "action": "total_payment",
                    "id": str(pid),
                    "amount": str(amt),
                    "coupon": coupon,
                    "token": token,
                }
                r_tp = sess.post(API_URL, data=tp_payload, headers=headers, timeout=20)
                j_tp = r_tp.json()
                tp_msg = j_tp.get("msg", "") or ""

                # thử bắt giá từ các key hay gặp
                for key in ("total_payment", "total", "payment", "amount_price", "price"):
                    if key in j_tp:
                        total_price = extract_price(j_tp.get(key))
                        if total_price is not None:
                            break

                # nếu vẫn chưa có, thử bóc số từ msg
                if total_price is None and tp_msg:
                    total_price = extract_price(tp_msg)
            except Exception as e:
                tp_msg = f"TP Exception: {type(e).__name__}: {e}"

            # nếu KHÔNG lấy được giá -> skip id này, chuyển sang id khác
            if total_price is None:
                self._q.put(
                    {
                        "kind": "row",
                        "values": (now, pid, "skip", "-", "Không lấy được total_payment: " + tp_msg),
                        "success_units": 0,
                    }
                )
                # chuyển sang ID tiếp theo để thử
                idx = (idx + 1) % len(ids)
                t_end = time.perf_counter() + float(interval)
                while not self._stop_event.is_set() and time.perf_counter() < t_end:
                    time.sleep(0.03)
                continue

            price_per_acc = total_price / float(amt)

            # nếu giá > max_price -> KHÔNG MUA, chuyển id khác
            if price_per_acc > max_price:
                msg = f"Skip PID {pid}: giá ~{price_per_acc:.0f}đ > max {max_price:.0f}đ"
                if tp_msg:
                    msg += f" | server: {tp_msg}"
                self._q.put(
                    {
                        "kind": "row",
                        "values": (now, pid, "skip", f"{price_per_acc:.0f}đ", msg),
                        "success_units": 0,
                    }
                )
                # thử ID tiếp theo
                idx = (idx + 1) % len(ids)
                t_end = time.perf_counter() + float(interval)
                while not self._stop_event.is_set() and time.perf_counter() < t_end:
                    time.sleep(0.03)
                continue

            # 2) GIÁ OK -> GỌI buyProduct
            payload = {
                "action": "buyProduct",
                "id": str(pid),
                "amount": str(amt),
                "coupon": coupon,
                "token": token,
            }

            status_label = "fail"
            msg = ""
            data_lines = []
            acc_count = 0

            try:
                r = sess.post(API_URL, data=payload, headers=headers, timeout=20)
                j = r.json()

                raw_status = j.get("status", "fail")
                msg = j.get("msg", "") or ""

                # chuẩn hoá data: list/string
                raw_data = j.get("data")
                if isinstance(raw_data, list):
                    data_lines = [str(x) for x in raw_data]
                elif isinstance(raw_data, str):
                    data_lines = [raw_data]
                else:
                    data_lines = []
                acc_count = len(data_lines)

                low_status = str(raw_status).strip().lower()
                low_msg = msg.lower()

                is_success = False
                if low_status in ("success", "1", "true", "ok"):
                    is_success = True
                # nhiều API ghi kết quả trong msg
                if "thành công" in low_msg or "success" in low_msg:
                    is_success = True

                if is_success and acc_count > 0:
                    ok += acc_count
                    status_label = f"success x{acc_count}" if acc_count > 1 else "success"
                    if data_lines:
                        # DATA thô, sẽ được _drain_queue format lại theo switch
                        self._q.put({"kind": "data", "lines": data_lines})
                    # không đổi idx -> sẽ tiếp tục mua lại đúng PID này liên tục
                else:
                    status_label = "fail"
                    # nếu thiếu hàng => chuyển pid
                    if any(k in low_msg for k in OUT_OF_STOCK_KEYS):
                        idx = (idx + 1) % len(ids)

            except Exception as e:
                msg = f"Exception: {type(e).__name__}: {e}"
                status_label = "fail"
                acc_count = 0

            self._q.put(
                {
                    "kind": "row",
                    "values": (now, pid, status_label, f"{price_per_acc:.0f}đ", msg),
                    "success_units": acc_count if status_label.startswith("success") else 0,
                }
            )

            # pacing + cho phép stop nhanh
            t_end = time.perf_counter() + float(interval)
            while not self._stop_event.is_set() and time.perf_counter() < t_end:
                time.sleep(0.03)

        # kết thúc vòng
        if ok >= target:
            reason = f"Đủ target {target} acc, auto dừng."
        else:
            reason = "STOPPED"

        self._q.put(
            {
                "kind": "row",
                "values": ("--", "-", "done", "", reason),
                "success_units": 0,
                "dont_count": True,
            }
        )
        self._q.put({"kind": "done"})
        self._stop_event.set()

    # ================= START/STOP =================
    def start(self):
        # auto save config khi bấm start
        safe_save_json(CONFIG_FILE, self._collect_config())

        raw = self.var_id.get().replace(",", " ")
        ids = [x.strip() for x in raw.split() if x.strip()]
        if not ids:
            messagebox.showerror("Lỗi", "Chưa nhập Product ID")
            return

        try:
            ids = [int(x) for x in ids]
            target = int(self.var_target.get().strip())
            interval = float(self.var_interval.get().strip())
        except Exception:
            messagebox.showerror("Lỗi", "Sai định dạng số (ID/Target/Interval).")
            return

        # Amount luôn = 1
        amt = 1
        self.var_amount.set("1")

        token = self.var_token.get().strip()
        if not token:
            messagebox.showerror("Lỗi", "Thiếu token")
            return

        if amt <= 0 or target <= 0 or interval <= 0:
            messagebox.showerror("Lỗi", "Amount/Target/Interval phải > 0")
            return

        if self._worker_thread and self._worker_thread.is_alive():
            return

        self._stop_event.clear()
        self.btn_start.config(state="disabled")
        self.btn_stop.config(state="normal")

        self._worker_thread = threading.Thread(
            target=self._worker_loop,
            args=(ids, amt, target, interval, self.var_coupon.get().strip(), token),
            daemon=True,
        )
        self._worker_thread.start()

    def stop(self):
        self._stop_event.set()
        # phần reset nút sẽ do _drain_queue nhận 'done' xử lý


def attach(app):
    """Hàm attach để all.py tự gắn tab Clone48h."""
    Clone48Tab(app)


if __name__ == "__main__":
    # chạy độc lập để test
    root = tk.Tk()
    root.title("Clone48h - Auto Buy (test standalone)")
    nb = ttk.Notebook(root)
    nb.pack(fill="both", expand=True)

    class DummyApp:
        def __init__(self, root, nb):
            self.root = root
            self.tab_control = nb

    app = DummyApp(root, nb)
    Clone48Tab(app)
    root.mainloop()
