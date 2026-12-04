# -*- coding: utf-8 -*-
import warnings
from urllib3.exceptions import InsecureRequestWarning
warnings.simplefilter('ignore', InsecureRequestWarning)

import tkinter as tk
from tkinter.scrolledtext import ScrolledText
import requests
import time
import threading
import re
import random
import string

# ===== Cấu hình hiển thị / hành vi =====
MIN_TEXT_WIDTH = 80
MAX_TEXT_WIDTH = 120
REGION = "random"  # bac | trung | nam | random

# qq có 2 api_key tách cho checkAuth, rút tiền và pendingPayment
SYSTEMS = {
    "qq": {
        "api": "https://api-qq88.traffic90.com",
        "origin": "https://qq88.traffic90.com",
        "referer": "https://qq88.traffic90.com",
        "api_key": "",            # checkAuth
        "api_key_withdraw": "",   # POST /payment-mission-spam
        "api_key_pending": "",    # GET  /payment-mission-spam/pendingPayment
    },
    "tf": {
        "api": "https://api.traffic90.com",
        "origin": "https://api.traffic90.com",
        "referer": "https://api.traffic90.com",
        "api_key": "",            # checkAuth
        # Team mode (/payment-mission-spam-team)
        "api_key_team_withdraw": "",
        # "api_key_team_pending": "...",
    }
}

CURRENT_SESSION = {
    'session': None, 'token': None, 'user_id': None,
    'email': None, 'password': None, 'system_key': None,
    'proxy_info': None, 'fp_used': None
}

def generate_fp(length=20):
    chars = string.ascii_letters + string.digits
    return ''.join(random.choice(chars) for _ in range(length))

# ======================= Proxy helpers =======================
def load_proxy_keys():
    try:
        with open('proxy.txt', encoding='utf-8') as f:
            keys = [line.strip() for line in f if line.strip() and not line.strip().startswith('#')]
        if not keys:
            raise Exception("proxy.txt không có key proxy nào!")
        return keys
    except Exception as e:
        print(f"Lỗi đọc proxy.txt: {e}")
        return []

def get_new_proxy(max_retry=10):
    PROXY_KEYS = load_proxy_keys()
    if not PROXY_KEYS:
        return None, None, ["Không tìm thấy key proxy trong proxy.txt!"]
    for attempt in range(max_retry):
        errors, min_wait = [], None
        for key in PROXY_KEYS:
            url = "https://api.kiotproxy.com/api/v1/proxies/new"
            params = {"key": key, "region": REGION}
            try:
                resp = requests.get(url, params=params, timeout=15)
                try:
                    data = resp.json()
                except Exception as exj:
                    errors.append(f"Key {key}: Không parse JSON - {exj}")
                    continue
                if data.get("success"):
                    return key, data["data"], errors
                else:
                    err_msg = data.get("message", "Unknown error")
                    errors.append(f"Key {key}: {err_msg}")
                    m = re.search(r'Gửi lại sau (\d+) giây', err_msg)
                    if m:
                        wait_sec = int(m.group(1))
                        if (min_wait is None) or (wait_sec < min_wait):
                            min_wait = wait_sec
            except Exception as ex:
                errors.append(f"Key {key}: {ex}")
        if min_wait:
            time.sleep(min_wait)
        else:
            break
    return None, None, errors

# ======================= Auth & API helpers =======================
def ensure_new_proxy_and_login(email, password, system_key):
    proxy_key, proxy_info, proxy_errors = get_new_proxy()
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
    auth_url = config["api"] + "/api/v1/auth/login"

    try:
        auth_resp = session.post(auth_url, json=auth_payload, timeout=20)
        auth_json = auth_resp.json()
    except Exception as e:
        return None, None, None, f"Lỗi đăng nhập: {e}"

    token = None
    try:
        data = auth_json.get("data") or {}
        token = (
            data.get("access_token")
            or data.get("accessToken")
            or data.get("token")
            or data.get("tokens")
        )
    except Exception:
        token = None

    if not token:
        return None, None, None, f"Đăng nhập thất bại, không tìm thấy token! Response: {auth_json}"

    CURRENT_SESSION['proxy_info'] = proxy_info
    CURRENT_SESSION['fp_used'] = fp_random
    return session, token, None, None

def check_auth(session, token, system_key):
    config = SYSTEMS[system_key]
    url = f"{config['api']}/api/v1/auth/checkAuth"
    headers = {
        "accept": "application/json, text/plain, */*",
        "api_key": config["api_key"],
        "authorization": f"Bearer {token}",
        "origin": config["origin"],
        "referer": config["referer"],
    }
    try:
        resp = session.get(url, headers=headers, timeout=20)
        js = resp.json()
        ok = (resp.status_code == 200 and isinstance(js, dict) and js.get("message") == "Verified")
        user = js.get("user") if isinstance(js, dict) else None
        try:
            uid = user.get("_id") if isinstance(user, dict) else None
            if uid:
                CURRENT_SESSION['user_id'] = uid
        except Exception:
            pass
        return ok, (user if isinstance(user, dict) else None), js
    except Exception:
        return False, None, None

def _build_paths(system_key, team_mode=False):
    cfg = SYSTEMS[system_key]
    base = cfg["api"]
    if team_mode and system_key == "tf":
        return {
            "withdraw_url": f"{base}/api/v1/payment-mission-spam-team",
            "pending_url": f"{base}/api/v1/payment-mission-spam-team/pendingPayment",
            "paid_url":    f"{base}/api/v1/payment-mission-spam-team/paid",
            "api_key_withdraw": cfg.get("api_key_team_withdraw", cfg.get("api_key_withdraw", cfg["api_key"])) ,
            "api_key_pending":  cfg.get("api_key_team_pending",  cfg.get("api_key_team_withdraw", cfg.get("api_key_withdraw", cfg["api_key"])) ),
        }
    else:
        return {
            "withdraw_url": f"{base}/api/v1/payment-mission-spam",
            "pending_url": f"{base}/api/v1/payment-mission-spam/pendingPayment",
            "paid_url":    f"{base}/api/v1/payment-mission-spam/paid",
            "api_key_withdraw": cfg.get("api_key_withdraw", cfg["api_key"]),
            "api_key_pending":  cfg.get("api_key_pending",  cfg.get("api_key_withdraw", cfg["api_key"])),
        }

def get_withdrawable_amount(session, token, system_key, team_mode=False):
    cfg = SYSTEMS[system_key]

    def _try(url, api_key):
        headers = {
            "accept": "application/json, text/plain, */*",
            "api_key": api_key,
            "authorization": f"Bearer {token}",
            "origin": cfg["origin"],
            "referer": cfg["referer"],
        }
        r = session.get(url, headers=headers, timeout=20)
        j = r.json()
        total = (j or {}).get("data", {}).get("totalAmountCanWithdraw")
        if isinstance(total, (int, float)):
            return f"{int(total):,}".replace(",", ".")
        return None

    order = []
    paths_team = _build_paths(system_key, True)
    paths_norm = _build_paths(system_key, False)
    if team_mode and system_key == "tf":
        order.append((paths_team["paid_url"], paths_team["api_key_withdraw"]))
    order.append((paths_norm["paid_url"], paths_norm["api_key_withdraw"]))

    for url, key in order:
        try:
            val = _try(url, key)
            if val:
                return val
        except Exception:
            pass
    return "0"

def try_withdraw(session, token, system_key, user_bank, team_mode=False):
    if not isinstance(user_bank, dict):
        return {"ok": False, "message": "Thiếu thông tin ngân hàng", "json": None}

    bankName = user_bank.get("bankName")
    bankAccountNumber = user_bank.get("bankAccountNumber")
    bankNameAccount = user_bank.get("bankNameAccount")
    if not (bankName and bankAccountNumber and bankNameAccount):
        return {"ok": False, "message": "Thiếu thông tin ngân hàng", "json": None}

    cfg = SYSTEMS[system_key]
    paths = _build_paths(system_key, team_mode)

    url = paths["withdraw_url"]
    api_key = paths["api_key_withdraw"]

    headers = {
        "accept": "application/json, text/plain, */*",
        "api_key": api_key,
        "authorization": f"Bearer {token}",
        "origin": cfg["origin"],
        "referer": cfg["referer"],
        "content-type": "application/json",
    }
    payload = {
        "infoPayment": {
            "bankName": bankName,
            "bankAccountNumber": bankAccountNumber,
            "bankNameAccount": bankNameAccount
        }
    }
    try:
        r = session.post(url, headers=headers, json=payload, timeout=20)
        try:
            j = r.json()
        except Exception:
            j = {"raw": r.text[:500]}
        status_ok = (r.status_code == 200) and (isinstance(j, dict) and j.get("status") in (1, True))
        msg = (j.get("message") if isinstance(j, dict) else "") or f"HTTP {r.status_code}"
        return {"ok": status_ok, "message": str(msg), "json": j}
    except Exception as e:
        return {"ok": False, "message": f"Lỗi rút: {e}", "json": None}

def get_pending_withdrawn_amount(session, token, system_key, team_mode=False):
    cfg = SYSTEMS[system_key]
    first = _build_paths(system_key, team_mode)
    second = _build_paths(system_key, False) if team_mode else None

    for paths in [first] + ([second] if second else []):
        try:
            url = paths["pending_url"]
            headers = {
                "accept": "application/json, text/plain, */*",
                "api_key": paths["api_key_pending"],
                "authorization": f"Bearer {token}",
                "origin": cfg["origin"],
                "referer": cfg["referer"],
            }
            r = session.get(url, headers=headers, timeout=20)
            j = r.json()
            if isinstance(j, dict) and j.get("status") in (1, True):
                data_val = j.get("data")
                if isinstance(data_val, (int, float)):
                    return int(data_val)
        except Exception:
            continue
    return None

# ======================= UI =======================
root = tk.Tk()
root.title("Rút tiền - Danh sách tài khoản")
root.grid_columnconfigure(1, weight=1)

# Danh sách tài khoản
tk.Label(root, text="Danh sách tài khoản (mỗi dòng: email|password):").grid(row=0, column=0, sticky="ne", padx=6, pady=4)
txt_accounts = ScrolledText(root, width=60, height=7, font=("Consolas", 11), undo=True, maxundo=200)
txt_accounts.grid(row=0, column=1, sticky="nsew", padx=6, pady=4)

# --- Chọn hệ thống: qq | tf | tf-team (mutually exclusive) ---
tk.Label(root, text="Chọn hệ thống:").grid(row=1, column=0, sticky="e", padx=6, pady=4)
system_var = tk.StringVar(value="qq")  # mặc định qq
frame_sys = tk.Frame(root)
frame_sys.grid(row=1, column=1, sticky="w", padx=6, pady=4)
tk.Radiobutton(frame_sys, text="qq",      variable=system_var, value="qq").pack(side="left", padx=(0,8))
tk.Radiobutton(frame_sys, text="tf",      variable=system_var, value="tf").pack(side="left", padx=(0,8))
tk.Radiobutton(frame_sys, text="tf-team", variable=system_var, value="tf_team").pack(side="left")

# Delay giữa 2 tài khoản (PHÚT)
tk.Label(root, text="Delay giữa 2 tài khoản (phút):").grid(row=2, column=0, sticky="e", padx=6, pady=4)
frame_delay = tk.Frame(root)
frame_delay.grid(row=2, column=1, sticky="w", padx=6, pady=4)
tk.Label(frame_delay, text="Từ").pack(side="left")
entry_delay_min = tk.Entry(frame_delay, width=6)
entry_delay_min.insert(0, "1")  # mặc định 1 phút
entry_delay_min.pack(side="left", padx=(4,10))
tk.Label(frame_delay, text="đến").pack(side="left")
entry_delay_max = tk.Entry(frame_delay, width=6)
entry_delay_max.insert(0, "3")  # mặc định 3 phút
entry_delay_max.pack(side="left", padx=(4,10))
tk.Label(frame_delay, text="(ngẫu nhiên cho mỗi khoảng)").pack(side="left")

# Check: Chờ ngẫu nhiên trước tài khoản đầu tiên
start_delay_var = tk.BooleanVar(value=False)
chk_start_delay = tk.Checkbutton(root, text="Chờ ngẫu nhiên trước tài khoản đầu tiên (A–B phút)", variable=start_delay_var)
chk_start_delay.grid(row=3, column=1, sticky="w", padx=6, pady=(0,6))

# Nút hành động
btn_all = tk.Button(root, text="Rút tiền danh sách (Login mới + proxy mới)", width=42)
btn_all.grid(row=4, column=0, columnspan=2, pady=8)

# Kết quả
result_text = tk.Text(root, width=MIN_TEXT_WIDTH, height=16, fg="blue",
                      font=("Consolas", 12), wrap="none", cursor="hand2")
result_text.grid(row=5, column=0, columnspan=2, padx=6, pady=6, sticky="nsew")
result_text.config(state=tk.DISABLED)
root.grid_rowconfigure(5, weight=1)

def adjust_text_width_for_content(text):
    try:
        max_len = max((len(line) for line in text.splitlines()), default=MIN_TEXT_WIDTH)
        width = max(MIN_TEXT_WIDTH, min(max_len + 2, MAX_TEXT_WIDTH))
        result_text.config(width=width)
    except Exception:
        pass

def set_result_text(text):
    result_text.config(state=tk.NORMAL)
    result_text.delete("1.0", tk.END)
    result_text.insert(tk.END, text)
    result_text.config(state=tk.DISABLED)
    adjust_text_width_for_content(text)

def append_result_text(text):
    result_text.config(state=tk.NORMAL)
    result_text.insert(tk.END, text)
    result_text.see(tk.END)
    result_text.config(state=tk.DISABLED)
    try:
        all_text = result_text.get("1.0", tk.END)
        adjust_text_width_for_content(all_text)
    except Exception:
        pass

def copy_line(event):
    index = result_text.index(f"@{event.x},{event.y}")
    line = index.split(".")[0]
    line_text = result_text.get(f"{line}.0", f"{line}.end").strip()
    if not line_text:
        return
    result_text.config(state=tk.NORMAL)
    result_text.tag_remove("highlight", "1.0", tk.END)
    root.clipboard_clear()
    root.clipboard_append(line_text)
    result_text.tag_add("highlight", f"{line}.0", f"{line}.end")
    result_text.tag_config("highlight", background="yellow")
    result_text.config(state=tk.DISABLED)
    root.after(1200, lambda: (result_text.config(state=tk.NORMAL),
                              result_text.tag_remove("highlight", "1.0", tk.END),
                              result_text.config(state=tk.DISABLED)))
result_text.bind("<Button-1>", copy_line)

def parse_delay_minutes():
    """Đọc A–B phút từ UI. Trả về (min_minutes, max_minutes) >= 0, đã hoán đổi nếu nhập ngược."""
    try:
        mn = float(entry_delay_min.get().strip() or 0)
    except Exception:
        mn = 0.0
    try:
        mx = float(entry_delay_max.get().strip() or 0)
    except Exception:
        mx = 0.0
    if mx < mn:
        mn, mx = mx, mn
    return max(0.0, mn), max(0.0, mx)

def safe_lines(text):
    out = []
    for ln in text.splitlines():
        s = ln.strip()
        if not s or s.startswith("#"):
            continue
        out.append(s)
    return out

def run_for_one_account(email, password, sel_system):
    """Trả về chuỗi nhiều dòng để in ra cho 1 account."""
    team_mode = (sel_system == "tf_team")
    system_key = "tf" if sel_system in ("tf", "tf_team") else "qq"

    # 1) Login qua proxy
    session, token, user_id, err = ensure_new_proxy_and_login(email, password, system_key)
    if session is None:
        return f"[{email}] ❌ {err or 'Không login được!'}\n"

    CURRENT_SESSION.update({
        'session': session, 'token': token, 'user_id': user_id,
        'email': email, 'password': password, 'system_key': system_key
    })

    # 2) CheckAuth để lấy thông tin ngân hàng
    ok_auth, user_info, raw = check_auth(session, token, system_key)

    # 3) Lấy số dư có thể rút để hiển thị
    amount_str = get_withdrawable_amount(session, token, system_key, team_mode=team_mode)
    money_line = f"{amount_str}đ"

    # 4) Nếu có bank -> thử rút
    bank_line = ""
    withdraw_res = {"ok": False, "message": "", "json": None}
    if ok_auth and isinstance(user_info, dict):
        bankName = user_info.get("bankName", "")
        bankAccountNumber = user_info.get("bankAccountNumber", "")
        bankNameAccount = user_info.get("bankNameAccount", "")
        bank_line = f"{bankName} | {bankAccountNumber} | {bankNameAccount}".strip(" |")
        withdraw_res = try_withdraw(session, token, system_key, user_info, team_mode=team_mode)
    else:
        withdraw_res = {"ok": False, "message": "Tối thiểu 150,000đ", "json": None}

    lines = []
    header = f"[{email}] ({sel_system})"
    lines.append(header)

    if withdraw_res.get("ok"):
        if bank_line:
            lines.extend([money_line, bank_line])
        else:
            lines.append(money_line)
    else:
        msg = (withdraw_res.get("message") or "").lower()
        if "150,000" in msg or "150000" in msg or "tối thiểu" in msg:
            out = ["Đã rút"]
            pending_val = get_pending_withdrawn_amount(session, token, system_key, team_mode=team_mode)
            if isinstance(pending_val, int):
                out.append(f"{format(pending_val, ',').replace(',', '.')}")
            lines.extend(out)
        else:
            if bank_line:
                lines.extend([money_line, bank_line])
            else:
                lines.append(money_line)

    return "\n".join(filter(None, lines)) + "\n"

def on_get_all():
    btn_all["state"] = "disabled"
    set_result_text("Bắt đầu xử lý danh sách...\n")

    def task():
        try:
            accounts_raw = txt_accounts.get("1.0", tk.END)
            lines = safe_lines(accounts_raw)
            if not lines:
                root.after(0, lambda: (append_result_text("❌ Không có tài khoản nào.\n"), btn_all.config(state="normal")))
                return

            sel = system_var.get()  # 'qq' | 'tf' | 'tf_team'
            min_minute, max_minute = parse_delay_minutes()

            # Nếu tích “Chờ ngẫu nhiên trước tài khoản đầu tiên”
            if start_delay_var.get() and max_minute > 0:
                first_wait_min = random.uniform(min_minute, max_minute)
                root.after(0, lambda d=first_wait_min: append_result_text(f"⏳ Chờ {d:.2f} phút trước khi bắt đầu...\n"))
                time.sleep(first_wait_min * 60.0)

            total = len(lines)
            for idx, ln in enumerate(lines, start=1):
                if "|" not in ln:
                    root.after(0, lambda l=ln: append_result_text(f"⛔ Bỏ qua dòng không hợp lệ: {l}\n"))
                    continue
                email, password = ln.split("|", 1)
                root.after(0, lambda i=idx, t=total, e=email: append_result_text(f"→ [{i}/{t}] Đang xử lý {e} ...\n"))

                out_text = run_for_one_account(email.strip(), password.strip(), sel)
                root.after(0, lambda o=out_text: append_result_text(o + "\n"))

                # nếu chưa phải acc cuối -> chờ ngẫu nhiên (phút)
                if idx < total and (max_minute > 0):
                    gap_min = random.uniform(min_minute, max_minute)
                    root.after(0, lambda d=gap_min: append_result_text(f"⏳ Chờ {d:.2f} phút trước tài khoản kế tiếp...\n"))
                    time.sleep(gap_min * 60.0)

            root.after(0, lambda: append_result_text("✅ Hoàn tất danh sách.\n"))
        finally:
            root.after(0, lambda: btn_all.config(state="normal"))

    threading.Thread(target=task, daemon=True).start()

btn_all.config(command=on_get_all)

root.mainloop()
