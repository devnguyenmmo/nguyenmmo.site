import re
import time
import threading
import requests
import customtkinter as ctk
from tkinter import scrolledtext
import tkinter as tk
from concurrent.futures import ThreadPoolExecutor, as_completed

import os as _os_root, sys as _sys_root
_PROJECT_ROOT = _os_root.path.abspath(_os_root.path.join(_os_root.path.dirname(__file__), "..", ".."))
if _PROJECT_ROOT not in _sys_root.path:
    _sys_root.path.insert(0, _PROJECT_ROOT)
from core import unlock
from core.login_api import FacebookLogin, KiotProxy


# ── Helpers ───────────────────────────────────────────────────────────────────

def _extract_datr(cookie_str):
    match = re.search(r'datr=([^;]+)', cookie_str)
    return match.group(1).strip() if match else None


def parse_account_string(account_str):
    account_str = re.sub(r'\|{2,}', '||', account_str.strip())
    account_str = re.sub(r'\|{3,}', '||', account_str)
    parts = account_str.split('|')

    uid      = parts[0].strip() if len(parts) > 0 else ""
    password = parts[1].strip() if len(parts) > 1 else ""
    two2fa   = ""
    machine_id = None

    idx = 2
    if idx < len(parts):
        field = parts[idx].strip()

        if 'c_user=' in field:
            machine_id = _extract_datr(field)

        elif len(field) == 32 and field.isalnum():
            two2fa = field
            idx += 1
            if idx < len(parts) and 'c_user=' in parts[idx]:
                machine_id = _extract_datr(parts[idx])

        else:
            idx += 1
            if idx < len(parts) and 'c_user=' in parts[idx]:
                machine_id = _extract_datr(parts[idx])

    return uid, password, two2fa, machine_id


def check_account_live(uid):
    try:
        url = f"https://graph.facebook.com/{uid}/picture?redirect=false"
        resp = requests.get(url, timeout=15)
        data = resp.json().get("data", {})
        return "height" in data and "width" in data
    except Exception:
        return None


# ── GUI ───────────────────────────────────────────────────────────────────────

ctk.set_appearance_mode("dark")
ctk.set_default_color_theme("blue")


class App(ctk.CTk):
    def __init__(self):
        super().__init__()
        self.title("Facebook Login Tool")
        self.geometry("1440x720")
        self.resizable(True, True)

        self._stop_event = threading.Event()
        self._running = False
        # lưu kết quả thô: (uid, password, two2fa, cookies, token)
        self._results: list = []
        self._results_lock = threading.Lock()

        self._build_ui()

    # ── Layout ────────────────────────────────────────────────────────────────

    def _build_ui(self):
        self.grid_columnconfigure(0, weight=1)
        self.grid_columnconfigure(1, weight=1)
        self.grid_columnconfigure(2, weight=1)
        self.grid_rowconfigure(1, weight=1)

        # ── Header ────────────────────────────────────────────────────────────
        ctk.CTkLabel(
            self, text="Facebook Login Tool",
            font=ctk.CTkFont(size=20, weight="bold")
        ).grid(row=0, column=0, columnspan=3, pady=(16, 8))

        # ── Col 0: account input ──────────────────────────────────────────────
        left = ctk.CTkFrame(self)
        left.grid(row=1, column=0, padx=(12, 4), pady=6, sticky="nsew")
        left.grid_rowconfigure(1, weight=1)
        left.grid_columnconfigure(0, weight=1)

        acc_hdr = ctk.CTkFrame(left, fg_color="transparent")
        acc_hdr.grid(row=0, column=0, padx=10, pady=(10, 4), sticky="ew")
        acc_hdr.grid_columnconfigure(0, weight=1)
        ctk.CTkLabel(acc_hdr, text="Danh sách tài khoản (mỗi dòng 1 TK)",
                     anchor="w").grid(row=0, column=0, sticky="w")
        self.acc_count_label = ctk.CTkLabel(acc_hdr, text="0 tài khoản",
                                            anchor="e", text_color="gray70")
        self.acc_count_label.grid(row=0, column=1, sticky="e")

        self.account_text = ctk.CTkTextbox(left, font=ctk.CTkFont(size=13))
        self.account_text.grid(row=1, column=0, padx=10, pady=(0, 10), sticky="nsew")
        pass
        self.account_text._textbox.bind("<<Modified>>", self._on_account_changed)

        # ── Col 1: log ────────────────────────────────────────────────────────
        mid = ctk.CTkFrame(self)
        mid.grid(row=1, column=1, padx=4, pady=6, sticky="nsew")
        mid.grid_rowconfigure(1, weight=1)
        mid.grid_columnconfigure(0, weight=1)

        ctk.CTkLabel(mid, text="Log", anchor="w").grid(
            row=0, column=0, padx=10, pady=(10, 4), sticky="w")

        self.log_text = ctk.CTkTextbox(mid, font=ctk.CTkFont(size=12), state="disabled")
        self.log_text.grid(row=1, column=0, padx=10, pady=(0, 10), sticky="nsew")

        # ── Col 2: results ────────────────────────────────────────────────────
        right = ctk.CTkFrame(self)
        right.grid(row=1, column=2, padx=(4, 12), pady=6, sticky="nsew")
        right.grid_rowconfigure(2, weight=1)
        right.grid_columnconfigure(0, weight=1)

        # header: label + count + clear button
        res_hdr = ctk.CTkFrame(right, fg_color="transparent")
        res_hdr.grid(row=0, column=0, padx=10, pady=(10, 0), sticky="ew")
        res_hdr.grid_columnconfigure(0, weight=1)

        self.result_label = ctk.CTkLabel(res_hdr, text="Kết quả  (0)", anchor="w")
        self.result_label.grid(row=0, column=0, sticky="w")

        ctk.CTkButton(res_hdr, text="Xoá KQ", width=80,
                      fg_color="gray40", hover_color="gray30",
                      command=self._clear_results).grid(row=0, column=1, padx=(6, 0))

        # format selector
        self.fmt_var = ctk.StringVar(value="Full")
        ctk.CTkSegmentedButton(
            right,
            values=["Full", "Cookie|Token", "Cookie", "Token"],
            variable=self.fmt_var,
            command=self._on_fmt_change
        ).grid(row=1, column=0, padx=10, pady=(6, 4), sticky="ew")

        self.result_text = ctk.CTkTextbox(right, font=ctk.CTkFont(size=12), state="disabled")
        self.result_text.grid(row=2, column=0, padx=10, pady=(0, 10), sticky="nsew")

        # ── Bottom bar ────────────────────────────────────────────────────────
        bottom = ctk.CTkFrame(self)
        bottom.grid(row=2, column=0, columnspan=3, padx=12, pady=(0, 12), sticky="ew")
        bottom.grid_columnconfigure(6, weight=1)

        ctk.CTkLabel(bottom, text="Proxy Key(s):", anchor="nw").grid(
            row=0, column=0, padx=(10, 4), pady=(10, 10), sticky="n")
        self.proxy_key_text = ctk.CTkTextbox(bottom, width=420, height=72,
                                             font=ctk.CTkFont(size=12))
        self.proxy_key_text.insert("1.0", "")
        self.proxy_key_text.grid(row=0, column=1, padx=(0, 12), pady=(8, 8))

        ctk.CTkLabel(bottom, text="Luồng:").grid(row=0, column=2, padx=(0, 4))
        self.threads_var = ctk.StringVar(value="10")
        ctk.CTkEntry(bottom, textvariable=self.threads_var, width=50).grid(
            row=0, column=3, padx=(0, 20))

        self.btn_start = ctk.CTkButton(bottom, text="▶  Bắt đầu", width=120,
                                       command=self._start)
        self.btn_start.grid(row=0, column=4, padx=(0, 8))

        self.btn_stop = ctk.CTkButton(bottom, text="⏹  Dừng", width=100,
                                      fg_color="#c0392b", hover_color="#962d22",
                                      command=self._stop, state="disabled")
        self.btn_stop.grid(row=0, column=5, padx=(0, 8))

        ctk.CTkButton(bottom, text="Xoá log", width=90,
                      fg_color="gray40", hover_color="gray30",
                      command=self._clear_log).grid(row=0, column=6, padx=(0, 10), sticky="e")

    # ── Log helpers ───────────────────────────────────────────────────────────

    def _log(self, msg: str):
        self.after(0, self._log_main, msg)

    def _log_main(self, msg: str):
        self.log_text.configure(state="normal")
        self.log_text.insert("end", msg + "\n")
        self.log_text.see("end")
        self.log_text.configure(state="disabled")

    def _clear_log(self):
        self.log_text.configure(state="normal")
        self.log_text.delete("1.0", "end")
        self.log_text.configure(state="disabled")

    def _on_account_changed(self, _event=None):
        self.account_text._textbox.edit_modified(False)
        raw = self.account_text.get("1.0", "end")
        count = sum(
            1 for l in raw.splitlines()
            if l.strip() and not l.strip().startswith("#")
        )
        self.acc_count_label.configure(text=f"{count} tài khoản")

    # ── Result helpers ────────────────────────────────────────────────────────

    def _fmt_line(self, uid, password, two2fa, cookies, token) -> str:
        fmt = self.fmt_var.get()
        if fmt == "Full":
            if two2fa:
                return f"{uid}|{password}|{two2fa}|{cookies}|{token}"
            return f"{uid}|{password}|{cookies}|{token}"
        if fmt == "Cookie|Token":
            return f"{cookies}|{token}"
        if fmt == "Cookie":
            return cookies
        if fmt == "Token":
            return token
        return ""

    def _add_result(self, uid, password, two2fa, cookies, token):
        with self._results_lock:
            self._results.append((uid, password, two2fa, cookies, token))
        self.after(0, self._append_result_line, uid, password, two2fa, cookies, token)

    def _append_result_line(self, uid, password, two2fa, cookies, token):
        line = self._fmt_line(uid, password, two2fa, cookies, token)
        self.result_text.configure(state="normal")
        self.result_text.insert("end", line + "\n")
        self.result_text.see("end")
        self.result_text.configure(state="disabled")
        count = len(self._results)
        self.result_label.configure(text=f"Kết quả  ({count})")

    def _on_fmt_change(self, _value=None):
        """Re-render toàn bộ kết quả khi đổi format."""
        with self._results_lock:
            snapshot = list(self._results)
        self.result_text.configure(state="normal")
        self.result_text.delete("1.0", "end")
        for row in snapshot:
            self.result_text.insert("end", self._fmt_line(*row) + "\n")
        self.result_text.configure(state="disabled")

    def _clear_results(self):
        with self._results_lock:
            self._results.clear()
        self.result_text.configure(state="normal")
        self.result_text.delete("1.0", "end")
        self.result_text.configure(state="disabled")
        self.result_label.configure(text="Kết quả  (0)")

    # ── Start / Stop ──────────────────────────────────────────────────────────

    def _start(self):
        raw = self.account_text.get("1.0", "end").strip()
        lines = [l.strip() for l in raw.splitlines()
                 if l.strip() and not l.strip().startswith("#")]
        if not lines:
            self._log("[!] Không có tài khoản nào để xử lý.")
            return

        try:
            num_threads = max(1, int(self.threads_var.get().strip()))
        except ValueError:
            num_threads = 5

        self._stop_event.clear()
        self._running = True
        self.btn_start.configure(state="disabled")
        self.btn_stop.configure(state="normal")

        t = threading.Thread(target=self._process_all, args=(lines, num_threads), daemon=True)
        t.start()

    def _stop(self):
        self._stop_event.set()
        self._log("[!] Đang dừng sau tài khoản hiện tại…")

    def _on_done(self):
        self._running = False
        self.btn_start.configure(state="normal")
        self.btn_stop.configure(state="disabled")

    # ── Processing ────────────────────────────────────────────────────────────

    def _fetch_shared_proxy(self, proxy_keys_str, proxy_type="http", proxy_region="random"):
        """Thử từng key trong danh sách.
        Nếu tất cả đều bị "chưa đến hạn đổi", chọn key có thời gian chờ nhỏ nhất,
        sleep đúng số giây đó rồi retry key đó.
        """
        keys = [k.strip() for k in re.split(r'[\s,]+', proxy_keys_str) if k.strip()]
        if not keys:
            return None

        if len(keys) == 1:
            self._log("[PROXY] Đang lấy proxy dùng chung…")
        else:
            self._log(f"[PROXY] Thử {len(keys)} key(s)…")

        best_key = None
        best_wait = None

        for key in keys:
            kiot = KiotProxy(key, proxy_region)
            self._log(f"[PROXY] Thử key …{key[-8:]}")
            try:
                proxy_data, wait_time = kiot.try_get_proxy_with_wait_time()
                if proxy_data is not None:
                    proxy_dict = kiot.get_proxy_dict(proxy_type)
                    self._log(
                        f"[PROXY] ✔ Dùng chung: {proxy_data.get('host')}:{proxy_data.get(proxy_type + 'Port')}"
                        f" ({proxy_data.get('location')})"
                    )
                    return proxy_dict
                else:
                    self._log(
                        f"[PROXY] ✖ Lỗi lần 1: Lỗi lấy proxy: "
                        f"Proxy của bạn chưa đến hạn đổi. Gửi lại sau {wait_time} giây"
                    )
                    if best_wait is None or wait_time < best_wait:
                        best_wait = wait_time
                        best_key = key
            except Exception as e:
                self._log(f"[PROXY] ❌ Key …{key[-8:]}: {e}")

        if best_key is None:
            self._log("[PROXY] ❌ Không có key nào hợp lệ.")
            return None

        self._log(
            f"[PROXY] ⏳ Key tốt nhất (chờ ít nhất): …{best_key[-8:]} — sleep {best_wait}s"
        )
        for remaining in range(best_wait, 0, -1):
            self._log(f"[PROXY] ⏳ Thử lại sau {remaining}s…")
            time.sleep(1)

        kiot = KiotProxy(best_key, proxy_region)
        try:
            proxy_data = kiot.wait_for_proxy(max_retries=5, status_cb=self._log)
            proxy_dict = kiot.get_proxy_dict(proxy_type)
            self._log(
                f"[PROXY] ✔ Dùng chung: {proxy_data.get('host')}:{proxy_data.get(proxy_type + 'Port')}"
                f" ({proxy_data.get('location')})"
            )
            return proxy_dict
        except Exception as e:
            self._log(f"[PROXY] ❌ Không lấy được proxy: {e}")
            return None

    def _process_all(self, lines, num_threads):
        proxy_key  = self.proxy_key_text.get("1.0", "end").strip()
        proxy_type = "http"

        total = len(lines)
        self._log(f"[*] Bắt đầu {total} tài khoản với {num_threads} luồng (region=random, type=http)")

        shared_proxy = None
        if proxy_key:
            shared_proxy = self._fetch_shared_proxy(proxy_key, proxy_type, "random")
            if shared_proxy is None:
                self._log("[!] Bỏ qua proxy, tiếp tục không có proxy.")

        counter = {"done": 0}
        lock = threading.Lock()

        def worker(idx, line):
            if self._stop_event.is_set():
                return
            with lock:
                counter["done"] += 1
                n = counter["done"]
            self._log(f"\n[{n}/{total}] ─────────────────────────")
            self._process_one(line, proxy_type, shared_proxy)

        with ThreadPoolExecutor(max_workers=num_threads) as executor:
            futures = {executor.submit(worker, i, line): line
                       for i, line in enumerate(lines, 1)}
            for future in as_completed(futures):
                try:
                    future.result()
                except Exception as e:
                    self._log(f"❌ Thread lỗi: {e}")

        self._log("\n✅ Hoàn tất.")
        self.after(0, self._on_done)

    def _process_one(self, account_str, proxy_type, shared_proxy):
        uid, password, two2fa, machine_id = parse_account_string(account_str)
        self._log(f"UID: {uid}")

        # ── Check live ────────────────────────────────────────────────────────
        live = check_account_live(uid)
        if live is False:
            self._log(f"❌ ACCOUNT_DIE: {uid}")
            return
        elif live is None:
            self._log("⚠️  Không kiểm tra được trạng thái, thử login…")
        else:
            self._log("✔️  Account LIVE, tiến hành login…")

        # ── Login ─────────────────────────────────────────────────────────────
        try:
            fb_login = FacebookLogin(
                uid=uid,
                password=password,
                two2fa=two2fa,
                machine_id=machine_id,
                convert_all_tokens=True,
                proxy_key=None,
                proxy_type=proxy_type,
                proxy_dict=shared_proxy,
                log_callback=self._log
            )
            result = fb_login.login()
        except Exception as e:
            self._log(f"❌ Lỗi khởi tạo: {e}")
            return

        if result['success']:
            cookies = result['cookies']['string']
            token   = result['original_token']['access_token']

            self._log(f"✅ LOGIN_OK: {uid}")
            self._add_result(uid, password, two2fa, cookies, token)

            # ── Unlock ────────────────────────────────────────────────────────
            try:
                self._log("🔓 Đang unlock…")
                unlock.run_with_cookie(cookies)
                self._log("✅ Unlock xong.")
            except Exception as e:
                self._log(f"⚠️  Unlock lỗi: {e}")
        else:
            self._log(f"❌ LOGIN_FAILED: {result.get('error')} | {result.get('error_user_msg', '')}")


# ── Entry point ───────────────────────────────────────────────────────────────

if __name__ == "__main__":
    app = App()
    app.mainloop()
