# check_sodu.py
# Tab mẹ có Notebook con: tab "+" để thêm panel; KHÔNG còn nút ✕ trên tiêu đề tab.
# Đóng tab con bằng nút "Đóng tab này" ở trong nội dung panel.

import warnings
from urllib3.exceptions import InsecureRequestWarning
warnings.simplefilter('ignore', InsecureRequestWarning)

import tkinter as tk
from tkinter import ttk
import requests
import time
import threading
import re
import random
import string
from datetime import datetime, timezone

# ================== CẤU HÌNH CHUNG ==================
# Mặc định chỉ lấy 20 nhiệm vụ gần nhất (có thể sửa trong giao diện)
LIMIT_MISSIONS = 20
MIN_TEXT_WIDTH = 80
MAX_TEXT_WIDTH = 120

REGION = "random"

SYSTEMS = {
    "qq": {
        "api": "https://api-qq88.traffic90.com",
        "origin": "https://qq88.traffic90.com",
        "referer": "https://qq88.traffic90.com",
        "api_key": "",  # sửa nếu hệ thống của bạn dùng api_key khác
    },
    "tf": {
        "api": "https://api.traffic90.com",
        "origin": "https://traffic90.com",
        "referer": "https://traffic90.com",
        "api_key": "",
    },
    "tf-team": {
        "api": "https://api.traffic90.com",
        "origin": "https://traffic90.com",
        "referer": "https://traffic90.com",
        "api_key": "",
    },
}

CURRENT_SESSION = {
    "session": None, "token": None, "user_id": None,
    "email": None, "password": None, "system_key": None,
    "proxy_info": None, "fp_used": None,
    "login_user_obj": None,
}

# ================== TIỆN ÍCH ==================
def generate_fp(length=20):
    chars = string.ascii_letters + string.digits
    return "".join(random.choice(chars) for _ in range(length))

def load_proxy_keys():
    try:
        with open("proxy.txt", encoding="utf-8") as f:
            keys = [line.strip() for line in f if line.strip()]
        if not keys:
            raise Exception("proxy.txt không có key proxy nào!")
        return keys
    except Exception as e:
        print(f"Lỗi đọc proxy.txt: {e}")
        return []

def mask_proxy_key_for_log(key):
    return str(key or '').strip()[:5]


def get_new_proxy(max_retry=10):
    PROXY_KEYS = load_proxy_keys()
    if not PROXY_KEYS:
        return None, None, ["Không tìm thấy key proxy trong proxy.txt!"]

    for attempt in range(max_retry):
        errors, min_wait = [], None
        for key in PROXY_KEYS:
            masked_key = mask_proxy_key_for_log(key)
            url = "https://api.kiotproxy.com/api/v1/proxies/new"
            params = {"key": key, "region": REGION}
            try:
                resp = requests.get(url, params=params, timeout=15, verify=False)
                try:
                    data = resp.json()
                except Exception as exj:
                    errors.append(f"[{masked_key}] Không parse JSON - {exj}")
                    continue

                if data.get("success"):
                    return key, data["data"], errors
                else:
                    err_msg = data.get("message", "Unknown error")
                    errors.append(f"[{masked_key}] {err_msg}")
                    m = re.search(r"Gửi lại sau (\d+) giây", err_msg)
                    if m:
                        wait_sec = int(m.group(1))
                        if (min_wait is None) or (wait_sec < min_wait):
                            min_wait = wait_sec
            except Exception as ex:
                errors.append(f"[{masked_key}] {ex}")

        if min_wait:
            print(f"Không lấy được proxy, chờ {min_wait}s thử lại (lần {attempt+1}/{max_retry})...")
            time.sleep(min_wait)
        else:
            break

    return None, None, errors

def build_ep(system_key: str, path: str) -> str:
    base = SYSTEMS[system_key]["api"]
    core = path[len("/api/v1/"):] if path.startswith("/api/v1/") else path
    if system_key == "tf-team":
        for res in ["log-point-mission-spam", "payment-mission-spam"]:
            if core.startswith(res):
                core = res + "-team" + core[len(res):]
                break
    return f"{base}/api/v1/{core}"

def build_link_endpoint_and_params(system_key: str, worker_id: str):
    if system_key == "tf-team":
        url = f"{SYSTEMS[system_key]['api']}/api/v1/link-team"
        params = {"workerspamteam": worker_id, "page": 1, "limit": 10000}
    else:
        url = f"{SYSTEMS[system_key]['api']}/api/v1/link"
        params = {"workerspam": worker_id, "page": 1, "limit": 10000}
    return url, params

def ensure_new_proxy_and_login(email, password, system_key):
    _proxy_key, proxy_info, proxy_errors = get_new_proxy()
    if proxy_info is None:
        error_detail = "\n".join(proxy_errors)
        return None, None, None, ("Không lấy được proxy mới!\n" f"Chi tiết:\n{error_detail}")

    proxies = {"http": "http://" + proxy_info["http"], "https": "http://" + proxy_info["http"]}
    config = SYSTEMS[system_key]

    session = requests.Session()
    session.proxies.update(proxies)
    session.headers.update({
        "accept": "application/json, text/plain, */*",
        "content-type": "application/json",
        "api_key": config["api_key"],
        "user-agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)",
        "origin": config["origin"],
        "referer": config["referer"],
    })

    fp_random = generate_fp()
    auth_payload = {"email": email, "password": password, "fp": fp_random}
    auth_url = f"{config['api']}/api/v1/auth/login"

    try:
        auth_resp = session.post(auth_url, json=auth_payload, timeout=25, verify=False)
        auth_json = auth_resp.json()
    except Exception as e:
        return None, None, None, f"Lỗi đăng nhập: {e}"

    data = auth_json.get("data", {}) if isinstance(auth_json, dict) else {}
    token = data.get("access_token") or data.get("token") or data.get("tokens")
    user  = data.get("user")
    user_id = user.get("_id") if isinstance(user, dict) else None

    if token and user_id:
        CURRENT_SESSION.update({
            "proxy_info": proxy_info,
            "fp_used": fp_random,
            "login_user_obj": user,
        })
        return session, token, user_id, None

    return None, None, None, f"Đăng nhập thất bại! Response: {auth_json}"

def format_currency(num):
    try:
        return f"{int(num):,}".replace(",", ".")
    except Exception:
        return str(num)

def _extract_bank_fields_from_user(user_obj: dict):
    if not isinstance(user_obj, dict):
        return {"bankAccountNumber": "", "bankName": "", "bankNameAccount": ""}

    targets = {
        "bankAccountNumber": {
            "bankaccountnumber", "bank_account_number", "banknumber",
            "accountnumber", "account_number", "stk", "so_tai_khoan"
        },
        "bankName": {"bankname", "bank", "ten_ngan_hang"},
        "bankNameAccount": {
            "banknameaccount", "accountname", "accname",
            "bank_account_name", "chutaikhoan", "chu_tai_khoan", "ownername"
        },
    }
    found = {"bankAccountNumber": "", "bankName": "", "bankNameAccount": ""}

    def maybe_set(field_key, value):
        if value is None:
            return
        val = str(value).strip()
        if val and not found[field_key]:
            found[field_key] = val

    def walk(obj):
        if isinstance(obj, dict):
            for k, v in obj.items():
                kl = k.lower()
                for field_key, keyset in targets.items():
                    if kl in keyset:
                        maybe_set(field_key, v)
                if isinstance(v, (dict, list)):
                    walk(v)
        elif isinstance(obj, list):
            for item in obj:
                walk(item)

    likely_paths = [
        user_obj.get("paymentMissionSpam"),
        user_obj.get("paymentMissionSpamTeam"),
        user_obj.get("paymentInfo"),
        user_obj.get("payment"),
        user_obj.get("bank"),
        user_obj,
    ]
    for node in likely_paths:
        walk(node)

    return found

def get_balance_and_bank(session, token, system_key):
    balance_str = None
    user_obj = CURRENT_SESSION.get("login_user_obj")

    try:
        if isinstance(user_obj, dict):
            if system_key == "tf":
                bal = (user_obj.get("paymentMissionSpam") or {}).get("balance")
                if bal is not None:
                    balance_str = format_currency(bal)
            elif system_key == "tf-team":
                bal = (user_obj.get("paymentMissionSpamTeam") or {}).get("balance")
                if bal is not None:
                    balance_str = format_currency(bal)
    except Exception:
        pass

    if balance_str is None:
        config = SYSTEMS[system_key]
        headers = {
            "accept": "application/json, text/plain, */*",
            "api_key": config["api_key"],
            "authorization": f"Bearer {token}",
            "origin": config["origin"],
            "referer": config["referer"],
        }
        url = build_ep(system_key, "/api/v1/payment-mission-spam/paid")
        try:
            r = session.get(url, headers=headers, timeout=20, verify=False)
            j = r.json()
            total = j["data"]["totalAmountCanWithdraw"]
            balance_str = format_currency(total)
        except Exception as e:
            balance_str = f"Lỗi lấy số dư: {e}"

    bank_found = _extract_bank_fields_from_user(user_obj if isinstance(user_obj, dict) else {})
    if not any(bank_found.values()):
        bank_found = None

    return balance_str, bank_found

# ----------- LẤY SỐ TIỀN ĐANG CHỜ RÚT (pending) -----------
def get_pending_amount(session, token, system_key):
    """
    Trả về (pending_int_or_None, endpoint_used_or_None, error_text_or_None)
    Thử lần lượt các endpoint hợp lý theo từng hệ thống.
    """
    cfg = SYSTEMS[system_key]
    headers = {
        "accept": "application/json, text/plain, */*",
        "api_key": cfg["api_key"],
        "authorization": f"Bearer {token}",
        "origin": cfg["origin"],
        "referer": cfg["referer"],
    }

    if system_key == "qq":
        candidates = [
            "/api/v1/payment-mission-spam/pendingPayment",
            "/api/v1/payment-mission-spam/pending",
        ]
    elif system_key == "tf":
        candidates = [
            "/api/v1/payment-mission-spam/pending",
            "/api/v1/payment-mission-pr/pending",
            "/api/v1/payment-mission-spam/pendingPayment",
        ]
    elif system_key == "tf-team":
        candidates = [
            "/api/v1/payment-mission-spam-team/pending",
            "/api/v1/payment-mission-pr-team/pending",
            "/api/v1/payment-mission-spam-team/pendingPayment",
            "/api/v1/payment-mission-pr/pending",
        ]
    else:
        candidates = []

    last_err = None
    for path in candidates:
        url = f"{cfg['api']}{path}"
        try:
            resp = session.get(url, headers=headers, timeout=20, verify=False)
            j = resp.json()
            if isinstance(j, dict) and j.get("status") in (1, True) and "data" in j:
                data_val = j.get("data")
                if isinstance(data_val, (int, float)):
                    return int(data_val), path, None
                if isinstance(data_val, dict):
                    for k in ("amount", "total", "pending", "value"):
                        if k in data_val and isinstance(data_val[k], (int, float)):
                            return int(data_val[k]), path, None
            if isinstance(j, (int, float)):
                return int(j), path, None
        except Exception as e:
            last_err = str(e)

    return None, None, last_err

def call_results(authorization, worker_id, system_key, retries=3):
    cfg = SYSTEMS[system_key]
    url, params = build_link_endpoint_and_params(system_key, worker_id)
    headers = {
        "Authorization": f"Bearer {authorization}",
        "api_key": cfg["api_key"],
        "Content-Type": "application/json",
        "Origin": cfg["origin"],
        "Referer": cfg["referer"],
    }

    for _ in range(retries):
        try:
            resp = requests.get(url, params=params, headers=headers, timeout=30, verify=False)
            resp.raise_for_status()
            data = resp.json()
            results = (
                data.get("data", {}).get("results") or
                data.get("results") or
                data.get("docs") or
                []
            )
            SR = "Tìm thấy domain trong comment trên Facebook."
            FR = "Không tìm thấy link trong comment trên Facebook."
            success = sum(1 for i in results if i.get("status") == "active" and i.get("reason") == SR)
            failure = sum(1 for i in results if i.get("reason") == FR)
            pending = max(0, len(results) - success - failure)
            return success, failure, pending, len(results)
        except Exception:
            time.sleep(2)
    return 0, 0, 0, 0

# ====== LẤY DANH SÁCH NHIỆM VỤ (chỉ lấy N cái mới nhất) ======
def get_missions(session, token, email, password, system_key, limit_missions=LIMIT_MISSIONS):
    """
    Lấy danh sách nhiệm vụ, chỉ lấy 'limit_missions' nhiệm vụ mới nhất,
    và trả về (session, token, text_bảng).
    """
    config = SYSTEMS[system_key]
    headers = {
        "accept": "application/json, text/plain, */*",
        "api_key": config["api_key"],
        "authorization": f"Bearer {token}",
        "origin": config["origin"],
        "referer": config["referer"],
    }

    user_id = CURRENT_SESSION.get("user_id")
    if not user_id:
        return session, token, "Không lấy được nhiệm vụ: thiếu user_id!"

    # Gọi API với limit = limit_missions (hoặc bạn có thể tăng lên nếu muốn dư rồi tự cắt)
    url = build_ep(system_key, f"/api/v1/log-point-mission-spam?user={user_id}&limit={limit_missions}")
    try:
        resp = session.get(url, headers=headers, timeout=20, verify=False)
        data = resp.json()
        missions = (
            data.get("results")
            or data.get("data", {}).get("results")
            or data.get("data", {}).get("docs")
            or data.get("data", {}).get("data")
            or []
        )
    except Exception as e:
        return session, token, f"Lỗi lấy nhiệm vụ: {e}"

    if not isinstance(missions, list) or not missions:
        return session, token, "Không có nhiệm vụ nào!"

    # Sắp xếp theo createdAt giảm dần -> nhiệm vụ mới nhất trước
    missions_sorted = sorted(
        missions,
        key=lambda ms: ms.get("createdAt") or "",
        reverse=True
    )

    rows = []
    # Chỉ lấy 'limit_missions' cái mới nhất
    for ms in missions_sorted[:limit_missions]:
        wid = str(ms.get("_id", ""))
        created_at = ms.get("createdAt")
        if created_at:
            try:
                dt = datetime.fromisoformat(created_at.replace("Z", "+00:00"))
                now = datetime.now(timezone.utc)
                delta = now - dt
                hours = int(delta.total_seconds() // 3600)
                minutes = int((delta.total_seconds() % 3600) // 60)
                diff_str = f"{hours}h{minutes:02d}m"
            except Exception:
                diff_str = "?"
        else:
            diff_str = "?"

        try:
            ok, faild, wait, total = call_results(CURRENT_SESSION["token"], wid, system_key)
        except Exception:
            ok, faild, wait, total = (0, 0, 0, 0)

        rows.append({
            "id": wid,
            "ok": str(ok),
            "faild": str(faild),
            "wait": str(wait),
            "total": str(total),
            "time": diff_str
        })

    ID_WIDTH    = max(24, max((len(r["id"])    for r in rows), default=24))
    OK_WIDTH    = max(4,  max((len(r["ok"])    for r in rows), default=2)    + 2)
    FAIL_WIDTH  = max(5,  max((len(r["faild"]) for r in rows), default=5)    + 2)
    WAIT_WIDTH  = max(5,  max((len(r["wait"])  for r in rows), default=4)    + 2)
    TOTAL_WIDTH = max(5,  max((len(r["total"]) for r in rows), default=1)    + 2)
    TIME_WIDTH  = max(8,  max((len(r["time"])  for r in rows), default=5)    + 2)

    header = (
        f"{'ID':<{ID_WIDTH}} | "
        f"{'Ok':<{OK_WIDTH}}| "
        f"{'Faild':<{FAIL_WIDTH}}| "
        f"{'Wait':<{WAIT_WIDTH}}| "
        f"{'Tổng':<{TOTAL_WIDTH}}| "
        f"{'Thời gian':<{TIME_WIDTH}}"
    )
    sep = "-" * len(header)
    lines = [header, sep]

    for r in rows:
        line = (
            f"{r['id']:<{ID_WIDTH}} | "
            f" {r['ok']:<{OK_WIDTH-2}}| "
            f" {r['faild']:<{FAIL_WIDTH-2}}| "
            f" {r['wait']:<{WAIT_WIDTH-2}}| "
            f" {r['total']:<{TOTAL_WIDTH-2}}| "
            f" {r['time']:<{TIME_WIDTH-2}}"
        )
        lines.append(line)

    return session, token, "\n".join(lines)

# =================== PANEL CON ===================
class _SoDuPanel:
    def __init__(self, parent, root):
        self.root = root
        self.frame = ttk.Frame(parent)

        row = 0
        ttk.Label(self.frame, text="Tài khoản|Mật khẩu:").grid(row=row, column=0, sticky="e", padx=6, pady=4)
        self.entry_account = ttk.Entry(self.frame, width=40)
        self.entry_account.grid(row=row, column=1, sticky="w", padx=6, pady=4)
        row += 1

        ttk.Label(self.frame, text="Chọn hệ thống:").grid(row=row, column=0, sticky="e", padx=6, pady=4)
        self.system_var = tk.StringVar(value="qq")
        sys_wrap = ttk.Frame(self.frame)
        sys_wrap.grid(row=row, column=1, sticky="w", padx=6, pady=4)
        ttk.Radiobutton(sys_wrap, text="qq",      variable=self.system_var, value="qq").pack(side="left")
        ttk.Radiobutton(sys_wrap, text="tf",      variable=self.system_var, value="tf").pack(side="left")
        ttk.Radiobutton(sys_wrap, text="tf-team", variable=self.system_var, value="tf-team").pack(side="left")
        row += 1

        # --- Số nhiệm vụ gần nhất (mặc định 20, bạn có thể sửa) ---
        ttk.Label(self.frame, text="Số nhiệm vụ gần nhất:").grid(row=row, column=0, sticky="e", padx=6, pady=4)
        self.entry_limit = ttk.Entry(self.frame, width=10)
        self.entry_limit.insert(0, str(LIMIT_MISSIONS))  # mặc định 20
        self.entry_limit.grid(row=row, column=1, sticky="w", padx=6, pady=4)
        row += 1

        self.btn_all = ttk.Button(self.frame, text="Lấy số dư", width=42, command=self.on_get_all)
        self.btn_all.grid(row=row, column=0, columnspan=2, pady=8)
        row += 1

        self.btn_close_here = ttk.Button(self.frame, text="Đóng tab này", command=self._request_close_self)
        self.btn_close_here.grid(row=row, column=0, columnspan=2, pady=(0,8))
        row += 1

        self.text = tk.Text(self.frame, width=MIN_TEXT_WIDTH, height=22, fg="blue",
                            font=("Consolas", 12), wrap="none", cursor="hand2")
        self.text.grid(row=row, column=0, columnspan=2, padx=6, pady=6, sticky="nsew")
        self.text.config(state=tk.DISABLED)
        self.text.bind("<Button-1>", self.copy_line)
        self.frame.grid_columnconfigure(1, weight=1)
        self.frame.grid_rowconfigure(row, weight=1)

        self._close_callback = None

    def set_close_callback(self, cb):
        self._close_callback = cb

    def _request_close_self(self):
        if callable(self._close_callback):
            self._close_callback()

    def adjust_text_width_for_content(self, text):
        try:
            max_len = max((len(line) for line in text.splitlines()), default=MIN_TEXT_WIDTH)
            width = max(MIN_TEXT_WIDTH, min(max_len + 2, MAX_TEXT_WIDTH))
            self.text.config(width=width)
        except Exception:
            pass

    def set_result_text(self, text):
        self.text.config(state=tk.NORMAL)
        self.text.delete("1.0", tk.END)
        self.text.insert(tk.END, text)
        self.text.config(state=tk.DISABLED)
        self.adjust_text_width_for_content(text)

    def copy_line(self, event):
        index = self.text.index(f"@{event.x},{event.y}")
        line = index.split(".")[0]
        line_text = self.text.get(f"{line}.0", f"{line}.end").strip()
        if not line_text:
            return
        self.text.config(state=tk.NORMAL)
        self.text.tag_remove("highlight", "1.0", tk.END)
        if "|" in line_text and not line_text.lower().startswith("id "):
            uid = line_text.split("|")[0].strip()
            if uid:
                self.root.clipboard_clear()
                self.root.clipboard_append(uid)
                self.text.tag_add("highlight", f"{line}.0", f"{line}.{len(uid)}")
        else:
            self.root.clipboard_clear()
            self.root.clipboard_append(line_text)
            self.text.tag_add("highlight", f"{line}.0", f"{line}.end")
        self.text.tag_config("highlight", background="yellow")
        self.text.config(state=tk.DISABLED)

        def clear_hl():
            self.text.config(state=tk.NORMAL)
            self.text.tag_remove("highlight", "1.0", tk.END)
            self.text.config(state=tk.DISABLED)
        self.root.after(1500, clear_hl)

    def on_get_all(self):
        self.btn_all["state"] = "disabled"
        self.set_result_text("Đang lấy số dư.")

        def task():
            try:
                acc_line = self.entry_account.get().strip()
                if "|" not in acc_line:
                    self._after(lambda: (self.set_result_text("Sai định dạng! Hãy nhập: email|password"),
                                         self.btn_all.config(state="normal")))
                    return

                email, password = acc_line.split("|", 1)
                system_key = self.system_var.get()

                # Đọc số nhiệm vụ gần nhất từ ô nhập
                limit_missions = LIMIT_MISSIONS
                try:
                    txt_limit = self.entry_limit.get().strip()
                    if txt_limit:
                        val = int(txt_limit)
                        if val < 1:
                            val = 1
                        if val > 100:
                            val = 100  # tránh quá nhiều -> chậm
                        limit_missions = val
                except Exception:
                    # giữ nguyên LIMIT_MISSIONS mặc định nếu nhập sai
                    limit_missions = LIMIT_MISSIONS

                session, token, user_id, err = ensure_new_proxy_and_login(email, password, system_key)
                if session is None:
                    self._after(lambda: (self.set_result_text(err or "Không login được!"),
                                         self.btn_all.config(state="normal")))
                    return

                CURRENT_SESSION.update({
                    "session": session, "token": token, "user_id": user_id,
                    "email": email, "password": password, "system_key": system_key
                })

                balance, bank = get_balance_and_bank(session, token, system_key)
                if bank:
                    bank_str = f"{bank.get('bankName','')} | {bank.get('bankAccountNumber','')} | {bank.get('bankNameAccount','')}"
                else:
                    bank_str = "Chưa cập nhật"

                pending_val, pending_ep, pending_err = get_pending_amount(session, token, system_key)
                if pending_val is not None:
                    pending_str = format_currency(pending_val)
                    pending_note = f" (endpoint: {pending_ep})" if pending_ep else ""
                else:
                    pending_str = "?"
                    pending_note = f" (lỗi: {pending_err})" if pending_err else ""

                _, _, missions_text = get_missions(session, token, email, password, system_key,
                                                   limit_missions=limit_missions)

                proxy_info = CURRENT_SESSION.get("proxy_info", {})
                fp_used = CURRENT_SESSION.get("fp_used")
                proxy_str = proxy_info.get("http", "Không rõ")
                proxy_location = proxy_info.get("location", "unknown")
                log_proxy = f"Proxy: {proxy_str} ({proxy_location})\nFP login: {fp_used}"

                first_line = f"{balance} | Đang chờ rút: {pending_str} | Bank: {bank_str}"
                final_text = (
                    f"{first_line}\n\n"
                    f"{log_proxy}\n\n"
                    f"Nhiệm vụ và thống kê ({limit_missions} ID mới nhất):\n"
                    f"{missions_text}"
                )

                self._after(lambda: (self.set_result_text(final_text), self.btn_all.config(state="normal")))
            except Exception as e:
                self._after(lambda: (self.set_result_text(f"Lỗi không xác định: {e}"),
                                     self.btn_all.config(state="normal")))

        threading.Thread(target=task, daemon=True).start()

    def _after(self, fn):
        self.root.after(0, fn)

# =================== MANAGER: TAB MẸ & TABS CON ===================
class _CheckSoDuManager:
    def __init__(self, app, tab_title: str):
        self.app = app
        self.root = app.root
        self.frame = ttk.Frame(app.tab_control)
        app.tab_control.add(self.frame, text=tab_title)

        self.nb = ttk.Notebook(self.frame)
        self.nb.pack(fill="both", expand=True)

        self._suppress_tab_event = False

        self.plus_tab = ttk.Frame(self.nb)
        self.nb.add(self.plus_tab, text="+")
        self._panels = []  # list [(frame, panel_obj)]

        self.nb.bind("<<NotebookTabChanged>>", self._on_tab_changed)

        # tạo sẵn 1 panel đầu
        self.add_panel(select=True)

    # ---------- Panel ops ----------
    def add_panel(self, select=True):
        try:
            self._suppress_tab_event = True

            container = ttk.Frame(self.nb)
            panel = _SoDuPanel(container, self.root)
            panel.frame.pack(fill="both", expand=True)

            insert_index = self.nb.index(self.plus_tab)
            self.nb.insert(insert_index, container, text=self._make_title(len(self._panels) + 1))
            self._panels.append((container, panel))

            def _close_me():
                idx = self.nb.index(container)
                self.close_panel(idx)
            panel.set_close_callback(_close_me)

            if select:
                self.nb.select(container)

            self._ensure_plus_last()
        finally:
            self._suppress_tab_event = False

    def close_panel(self, tab_index):
        # Không cho đóng tab “+”
        if self.nb.tabs() and self.nb.index(self.plus_tab) == tab_index:
            return

        tabs = self.nb.tabs()
        if tab_index < 0 or tab_index >= len(tabs):
            return

        try:
            self._suppress_tab_event = True

            tab_id = tabs[tab_index]

            victim_i = None
            victim_container = None
            for i, (f, _) in enumerate(self._panels):
                if str(f) == str(tab_id):
                    victim_i = i
                    victim_container = f
                    break
            if victim_i is None:
                return

            next_to_select = None
            panel_tabs = [str(f) for (f, _) in self._panels]
            if len(panel_tabs) > 1:
                if victim_i - 1 >= 0:
                    next_to_select = panel_tabs[victim_i - 1]
                elif victim_i + 1 < len(panel_tabs):
                    next_to_select = panel_tabs[victim_i + 1]

            self.nb.forget(victim_container)
            victim_container.destroy()
            del self._panels[victim_i]

            self._renumber_titles()
            self._ensure_plus_last()

            if next_to_select and next_to_select in self.nb.tabs():
                self.nb.select(next_to_select)
            elif self._panels:
                self.nb.select(self._panels[0][0])
            else:
                self.add_panel(select=True)

        finally:
            self._suppress_tab_event = False

    def _renumber_titles(self):
        for tab_id in self.nb.tabs():
            if tab_id == str(self.plus_tab):
                continue
            order = None
            for n, (f, _) in enumerate(self._panels, start=1):
                if str(f) == str(tab_id):
                    order = n
                    break
            if order is not None:
                self.nb.tab(tab_id, text=self._make_title(order))

    def _make_title(self, order: int) -> str:
        return f"{order}"

    def _ensure_plus_last(self):
        try:
            last_idx = self.nb.index("end") - 1
            if self.nb.index(self.plus_tab) != last_idx:
                self.nb.forget(self.plus_tab)
                self.nb.add(self.plus_tab, text="+")
        except Exception:
            pass

    # ---------- Events ----------
    def _on_tab_changed(self, _evt):
        if self._suppress_tab_event:
            return
        try:
            sel = self.nb.select()
            if sel and sel == str(self.plus_tab):
                self.add_panel(select=True)
        except Exception:
            pass

# ----------------- Entry cho all.py -----------------
def attach(app, tab_title: str = "Số dư"):
    return _CheckSoDuManager(app, tab_title)
