import warnings
from urllib3.exceptions import InsecureRequestWarning
warnings.simplefilter('ignore', InsecureRequestWarning)

import tkinter as tk
import requests
import time
import threading
import re

# ===== Cấu hình hiển thị =====
MIN_TEXT_WIDTH = 80
MAX_TEXT_WIDTH = 120
REGION = "random"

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
        # Team mode (theo trace bạn gửi cho /payment-mission-spam-team)
        "api_key_team_withdraw": "",
        # Nếu TF có key riêng cho pending team, thêm:
        # "api_key_team_pending": "..."
    }
}

CURRENT_SESSION = {
    'session': None, 'token': None, 'user_id': None,
    'email': None, 'password': None, 'system_key': None,
    'proxy_info': None, 'fp_used': None
}

def generate_fp(length=20):
    import string, random
    chars = string.ascii_letters + string.digits
    return ''.join(random.choice(chars) for _ in range(length))

# ======================= Proxy helpers =======================
def load_proxy_keys():
    try:
        with open('proxy.txt', encoding='utf-8') as f:
            keys = [line.strip() for line in f if line.strip()]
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
    """
    Login để lấy token.
    Trả về: (session, token, user_id=None, error)
    """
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
    """
    GET /api/v1/auth/checkAuth -> kiểm tra token + lấy thông tin user/bank.
    Trả về: (ok_bool, user_dict|None, raw_json|None)
    """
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
    """
    Trả về dict endpoint cho withdraw/pending/paid + api_key phù hợp.
    team_mode chỉ áp dụng khi system_key == "tf".
    """
    cfg = SYSTEMS[system_key]
    base = cfg["api"]
    if team_mode and system_key == "tf":
        return {
            "withdraw_url": f"{base}/api/v1/payment-mission-spam-team",
            "pending_url": f"{base}/api/v1/payment-mission-spam-team/pendingPayment",
            "paid_url":    f"{base}/api/v1/payment-mission-spam-team/paid",
            "api_key_withdraw": cfg.get("api_key_team_withdraw", cfg.get("api_key_withdraw", cfg["api_key"])),
            "api_key_pending":  cfg.get("api_key_team_pending",  cfg.get("api_key_team_withdraw", cfg.get("api_key_withdraw", cfg["api_key"]))),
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
    """
    GET .../paid -> lấy totalAmountCanWithdraw (int/float).
    Nếu team_mode=True (tf-team) sẽ thử endpoint team trước, nếu fail fallback thường.
    Trả về chuỗi '1.500.000' (thất bại trả '0').
    """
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

    # Xây thứ tự thử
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
    """
    POST /payment-mission-spam (hoặc -team nếu team_mode=True & system=tf)
    Payload: {"infoPayment": {"bankName":..., "bankAccountNumber":..., "bankNameAccount":...}}
    Trả về: {"ok": bool, "message": str, "json": raw|None}
    """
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
    """
    GET .../pendingPayment -> tổng đã/đang rút
    Ưu tiên team (nếu team_mode & tf), nếu fail thì fallback thường.
    """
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
root.title("Rút tiền")
root.grid_columnconfigure(1, weight=1)

# Tài khoản
tk.Label(root, text="Tài khoản|Mật khẩu:").grid(row=0, column=0, sticky="e", padx=6, pady=4)
entry_account = tk.Entry(root, width=40)
entry_account.grid(row=0, column=1, sticky="w", padx=6, pady=4)

# --- Chọn hệ thống: qq | tf | tf-team (mutually exclusive) ---
tk.Label(root, text="Chọn hệ thống:").grid(row=1, column=0, sticky="e", padx=6, pady=4)
system_var = tk.StringVar(value="qq")  # mặc định qq
frame_sys = tk.Frame(root)
frame_sys.grid(row=1, column=1, sticky="w", padx=6, pady=4)
tk.Radiobutton(frame_sys, text="qq",      variable=system_var, value="qq").pack(side="left", padx=(0,8))
tk.Radiobutton(frame_sys, text="tf",      variable=system_var, value="tf").pack(side="left", padx=(0,8))
tk.Radiobutton(frame_sys, text="tf-team", variable=system_var, value="tf_team").pack(side="left")

# Nút hành động
btn_all = tk.Button(root, text="Rút tiền (Login mới + proxy mới)", width=40)
btn_all.grid(row=2, column=0, columnspan=2, pady=8)

# Kết quả
result_text = tk.Text(root, width=MIN_TEXT_WIDTH, height=10, fg="blue",
                      font=("Consolas", 12), wrap="none", cursor="hand2")
result_text.grid(row=3, column=0, columnspan=2, padx=6, pady=6, sticky="nsew")
result_text.config(state=tk.DISABLED)
root.grid_rowconfigure(3, weight=1)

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

def on_get_all():
    btn_all["state"] = "disabled"
    set_result_text("Đang rút tiền (proxy mới, login lại)...")

    def task():
        acc_line = entry_account.get().strip()
        if "|" not in acc_line:
            root.after(0, lambda: (set_result_text("Sai định dạng! Hãy nhập: email|password"),
                                   btn_all.config(state="normal")))
            return

        email, password = acc_line.split("|", 1)

        # Map lựa chọn UI -> system_key + team_mode
        sel = system_var.get()               # 'qq' | 'tf' | 'tf_team'
        team_mode = (sel == "tf_team")       # team mode chỉ khi chọn tf-team
        system_key = "tf" if sel in ("tf", "tf_team") else "qq"   # map về key base cho SYSTEMS

        # 1) Login
        session, token, user_id, err = ensure_new_proxy_and_login(email, password, system_key)
        if session is None:
            root.after(0, lambda: (set_result_text(err or "Không login được!"),
                                   btn_all.config(state="normal")))
            return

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
            # Không có thông tin ngân hàng => coi như không rút được, giữ logic cũ:
            withdraw_res = {"ok": False, "message": "Tối thiểu 150,000đ", "json": None}

        # 5) Hiển thị theo yêu cầu:
        # - Nếu rút thành công: chỉ in "tiền" và "bankName|stk|owner"
        # - Nếu thất bại và message có "Tối thiểu 150,000đ":
        #     * chỉ in dòng "Đã rút"
        #     * sau đó gọi pendingPayment và in thêm số "X" (định dạng 1.234.567)
        # - Nếu thất bại nhưng không phải do tối thiểu: vẫn in tiền+bank để biết thông tin
        lines = []

        if withdraw_res.get("ok"):
            if bank_line:
                lines = [money_line, bank_line]
            else:
                lines = [money_line]
        else:
            msg = (withdraw_res.get("message") or "").lower()
            if "150,000" in msg or "150000" in msg or "tối thiểu" in msg:
                out = ["Đã rút"]
                pending_val = get_pending_withdrawn_amount(session, token, system_key, team_mode=team_mode)
                if isinstance(pending_val, int):
                    out.append(f"{format(pending_val, ',').replace(',', '.')}")
                lines = out
            else:
                if bank_line:
                    lines = [money_line, bank_line]
                else:
                    lines = [money_line]

        final_text = "\n".join([l for l in lines if l])
        root.after(0, lambda: (set_result_text(final_text), btn_all.config(state="normal")))

    threading.Thread(target=task, daemon=True).start()

btn_all.config(command=on_get_all)

root.mainloop()
