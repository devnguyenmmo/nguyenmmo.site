# fb_reactivate_gui.py
# -*- coding: utf-8 -*-

import os
import requests
import re
import json
import time
import threading
import customtkinter as ctk
import os as _os_root, sys as _sys_root
_PROJECT_ROOT = _os_root.path.abspath(_os_root.path.join(_os_root.path.dirname(__file__), "..", ".."))
if _PROJECT_ROOT not in _sys_root.path:
    _sys_root.path.insert(0, _PROJECT_ROOT)
from app import execute_login

CONFIG_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "config.json")
SESSION_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "session.json")

DEFAULT_CONFIG = {
    "uid": "",
    "password": "",
    "two_fa_secret": "",
    "machine_id": ""
}


def load_config():
    if os.path.exists(CONFIG_FILE):
        try:
            with open(CONFIG_FILE, "r", encoding="utf-8") as f:
                return json.load(f)
        except:
            pass
    save_config(DEFAULT_CONFIG)
    return DEFAULT_CONFIG.copy()


def save_config(cfg):
    with open(CONFIG_FILE, "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False, indent=2)


def load_session():
    if os.path.exists(SESSION_FILE):
        try:
            with open(SESSION_FILE, "r", encoding="utf-8") as f:
                return json.load(f)
        except:
            pass
    return None


def check_session_alive(cookie):
    """Check cookie con song bang cach goi Facebook API thuc te."""
    try:
        resp = requests.get(
            "https://www.facebook.com/me",
            headers={
                "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                              "AppleWebKit/537.36 (KHTML, like Gecko) "
                              "Chrome/143.0.0.0 Safari/537.36",
                "Cookie": cookie,
            },
            allow_redirects=False,
            timeout=10
        )
        # 302 redirect to /login = cookie die
        # 302 redirect to profile = cookie song
        location = resp.headers.get("Location", "")
        if resp.status_code == 302 and "login" in location:
            return False
        if resp.status_code == 200 or (resp.status_code == 302 and "login" not in location):
            return True
        return False
    except:
        return False


def save_session(cookie, tokens, access_token):
    data = {
        "cookie": cookie,
        "tokens": tokens,
        "access_token": access_token,
    }
    with open(SESSION_FILE, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


def clear_session():
    if os.path.exists(SESSION_FILE):
        os.remove(SESSION_FILE)


# ================== HÀM LOG DẠNG CALLBACK ==================
def make_logger(app):
    def log(msg: str):
        app.append_log(msg)
    return log


# ================== HÀM LẤY TOKEN TỪ COOKIE ==================
def get_tokens_from_cookie(cookie: str, log=None):
    """
    Lấy user_id, fb_dtsg, lsd, jazoest từ cookie Facebook
    bằng cách vào trang /groups/create/.
    """
    if log:
        log("[BƯỚC 1] Đang lấy token từ cookie...")

    user_match = re.search(r'c_user=(\d+)', cookie)
    if not user_match:
        raise ValueError("Không tìm thấy c_user trong cookie")

    user_id = user_match.group(1)

    url = "https://www.facebook.com/groups/create/"

    headers = {
        'User-Agent': (
            'Mozilla/5.0 (Windows NT 10.0; Win64; x64) '
            'AppleWebKit/537.36 (KHTML, like Gecko) '
            'Chrome/143.0.0.0 Safari/537.36'
        ),
        'Content-Type': 'application/x-www-form-urlencoded',
        'sec-ch-ua-full-version-list':
            '"Google Chrome";v="143.0.7499.193", '
            '"Chromium";v="143.0.7499.193", '
            '"Not A(Brand";v="24.0.0.0"',
        'sec-ch-ua-platform': '"Windows"',
        'sec-ch-ua':
            '"Google Chrome";v="143", "Chromium";v="143", "Not A(Brand";v="24"',
        'x-fb-friendly-name': 'useGroupsCometCreateMutation',
        'sec-ch-ua-mobile': '?0',
        'sec-ch-ua-model': '""',
        'x-asbd-id': '359341',
        'x-fb-lsd': 'dummy',
        'sec-ch-prefers-color-scheme': 'dark',
        'sec-ch-ua-platform-version': '"15.0.0"',
        'origin': 'https://www.facebook.com',
        'sec-fetch-site': 'same-origin',
        'sec-fetch-mode': 'cors',
        'sec-fetch-dest': 'empty',
        'referer': 'https://www.facebook.com/groups/create/',
        'accept-language': 'vi,en;q=0.9',
        'priority': 'u=1, i',
        'Cookie': cookie,
    }

    resp = requests.get(url, headers=headers)
    html = resp.text

    fb_dtsg_match = re.search(
        r'"DTSGInitialData",\[\],\{"token":"(.*?)"\}', html
    )
    lsd_match = re.search(r'"LSD",\[\],\{"token":"(.*?)"\}', html)
    jazoest_match = re.search(r"jazoest=(\d+)", html)

    if not (fb_dtsg_match and lsd_match and jazoest_match):
        raise RuntimeError(
            "Không lấy được fb_dtsg / lsd / jazoest. "
            "Có thể cookie die hoặc HTML đổi."
        )

    tokens = {
        "user_id": user_id,
        "fb_dtsg": fb_dtsg_match.group(1),
        "lsd": lsd_match.group(1),
        "jazoest": jazoest_match.group(1),
    }

    if log:
        log("[TOKENS]")
        log(json.dumps(tokens, ensure_ascii=False, indent=2))

    return tokens


# ================== EXTRACT DYNAMIC PARAMS TỪ HTML ==================
def extract_dynamic_params(html: str):
    """
    Extract __rev, __hsi, __s, __hs, __dyn, __csr, __spin_r, __spin_b, __spin_t
    từ HTML trang /settings/reactivation.
    """
    params = {}

    m = re.search(r'"server_revision":(\d+)', html)
    if m:
        params["__rev"] = m.group(1)
        params["__spin_r"] = m.group(1)

    m = re.search(r'"hsi":"(\d+)"', html)
    if m:
        params["__hsi"] = m.group(1)

    m = re.search(r'"haste_session":"([^"]+)"', html)
    if m:
        params["__hs"] = m.group(1)

    m = re.search(r'"__spin_b":"([^"]+)"', html)
    if m:
        params["__spin_b"] = m.group(1)
    else:
        params["__spin_b"] = "trunk"

    m = re.search(r'"__spin_t":(\d+)', html)
    if m:
        params["__spin_t"] = m.group(1)
    else:
        params["__spin_t"] = str(int(time.time()))

    return params


# ================== REACTIVATE FLOW DÙNG SESSION LIÊN TỤC ==================
def run_reactivate_flow(cookie: str, tokens: dict, log=None):
    """
    Flow chính:
    1. Dùng requests.Session() với cookie
    2. GET /settings/reactivation để thiết lập server context + extract dynamic params
    3. POST GraphQL ReactivateProfileRootQuery trên cùng session
    4. POST GraphQL ReactivateProfileMutation cho từng profile
    """
    user_id = tokens["user_id"]
    fb_dtsg = tokens["fb_dtsg"]
    lsd = tokens["lsd"]
    jazoest = tokens["jazoest"]

    # Tạo session liên tục
    session = requests.Session()
    session.headers.update({
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/143.0.0.0 Safari/537.36"
        ),
        "Accept-Language": "en-US,en;q=0.9",
        "Cookie": cookie,
    })

    # ====== BƯỚC 2a: Visit trang /settings/reactivation để thiết lập context ======
    if log:
        log("[BƯỚC 2] Đang truy cập /settings/reactivation...")

    try:
        page_resp = session.get(
            "https://www.facebook.com/settings/reactivation",
            headers={
                "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
                "Sec-Fetch-Dest": "document",
                "Sec-Fetch-Mode": "navigate",
                "Sec-Fetch-Site": "none",
                "Sec-Fetch-User": "?1",
                "Upgrade-Insecure-Requests": "1",
            },
            timeout=30,
            allow_redirects=True,
        )
    except Exception as e:
        if log:
            log(f"[LỖI] Không truy cập được /settings/reactivation: {e}")
        return

    page_html = page_resp.text
    if log:
        log(f"[PAGE] HTTP {page_resp.status_code}, HTML len={len(page_html)}")

    if 'id="login_form"' in page_html:
        if log:
            log("[LỖI] Cookie hết hạn hoặc bị đá login!")
        return

    # Extract dynamic params từ HTML live
    dyn = extract_dynamic_params(page_html)
    if log:
        log(f"[DYNAMIC] {json.dumps(dyn, indent=2)}")

    # Cũng re-extract fb_dtsg/lsd từ trang này (fresh hơn)
    fb_dtsg_match2 = re.search(r'"DTSGInitialData",\[\],\{"token":"(.*?)"\}', page_html)
    lsd_match2 = re.search(r'"LSD",\[\],\{"token":"(.*?)"\}', page_html)
    if fb_dtsg_match2:
        fb_dtsg = fb_dtsg_match2.group(1)
        if log:
            log(f"[FRESH] fb_dtsg lấy từ /settings/reactivation")
    if lsd_match2:
        lsd = lsd_match2.group(1)

    # ====== BƯỚC 2b: Gửi ReactivateProfileRootQuery trên cùng session ======
    if log:
        log("[BƯỚC 3] Gửi ReactivateProfileRootQuery...")

    graphql_url = "https://www.facebook.com/api/graphql/"

    root_headers = {
        "Accept": "*/*",
        "Content-Type": "application/x-www-form-urlencoded",
        "Origin": "https://www.facebook.com",
        "Referer": "https://www.facebook.com/settings/reactivation",
        "Sec-CH-Prefers-Color-Scheme": "dark",
        "Sec-CH-UA": '"Google Chrome";v="143", "Chromium";v="143", "Not A(Brand";v="24"',
        "Sec-CH-UA-Full-Version-List":
            '"Google Chrome";v="143.0.7499.193", '
            '"Chromium";v="143.0.7499.193", '
            '"Not A(Brand";v="24.0.0.0"',
        "Sec-CH-UA-Mobile": "?0",
        "Sec-CH-UA-Model": '""',
        "Sec-CH-UA-Platform": '"Windows"',
        "Sec-CH-UA-Platform-Version": '"19.0.0"',
        "Sec-Fetch-Dest": "empty",
        "Sec-Fetch-Mode": "cors",
        "Sec-Fetch-Site": "same-origin",
        "X-ASBD-ID": "359341",
        "X-FB-Friendly-Name": "ReactivateProfileRootQuery",
        "X-FB-LSD": lsd,
    }

    root_data = {
        "av": user_id,
        "__aaid": "0",
        "__user": user_id,
        "__a": "1",
        "__req": "1",
        "dpr": "1",
        "__ccg": "EXCELLENT",
        "__comet_req": "15",
        "fb_dtsg": fb_dtsg,
        "jazoest": jazoest,
        "lsd": lsd,
        "__spin_b": dyn.get("__spin_b", "trunk"),
        "__spin_t": dyn.get("__spin_t", str(int(time.time()))),
        "__crn": "comet.fbweb.CometReactivateProfileRoute",
        "fb_api_caller_class": "RelayModern",
        "fb_api_req_friendly_name": "ReactivateProfileRootQuery",
        "server_timestamps": "true",
        "variables": "{}",
        "doc_id": "9878455382192938",
    }
    # Thêm dynamic params nếu extract được
    if "__rev" in dyn:
        root_data["__rev"] = dyn["__rev"]
        root_data["__spin_r"] = dyn["__rev"]
    if "__hsi" in dyn:
        root_data["__hsi"] = dyn["__hsi"]
    if "__hs" in dyn:
        root_data["__hs"] = dyn["__hs"]

    resp = session.post(graphql_url, headers=root_headers, data=root_data, timeout=30)
    if log:
        log(f"[Reactivate ROOT] Status code: {resp.status_code}")

    text = resp.text
    if text.startswith("for (;;);"):
        raw_json = text[len("for (;;);"):]
    else:
        raw_json = text

    try:
        json_data = json.loads(raw_json)
    except Exception as e:
        if log:
            log(f"Không parse JSON được: {e}")
            log("Raw response (500 chars): " + text[:500])
        return

    # Check error
    if "error" in json_data and "data" not in json_data:
        if log:
            log(f"[LỖI] Error {json_data.get('error')}: {json_data.get('errorSummary', '')}")
            log(json.dumps(json_data, ensure_ascii=False, indent=2))
        return

    try:
        dp = json_data["data"]["viewer"]["deactivated_profiles"]
    except Exception as e:
        if log:
            log(f"Không tìm thấy 'deactivated_profiles': {e}")
            log(json.dumps(json_data, ensure_ascii=False, indent=2))
        return

    deleted = dp.get("deleted") or []
    deactivated = dp.get("deactivated") or []

    profiles = []
    for item in deleted:
        prof = item.get("profile") or item
        pid = prof.get("id")
        name = prof.get("name")
        if pid:
            profiles.append((pid, name, "deleted"))
    for item in deactivated:
        prof = item.get("profile") or item
        pid = prof.get("id")
        name = prof.get("name")
        if pid:
            profiles.append((pid, name, "deactivated"))

    if not profiles:
        if log:
            log("Không có profile nào trong deleted/deactivated.")
        return

    if log:
        log("\n[PROFILE CÓ THỂ REACTIVATE]")

    # ====== BƯỚC 3: Gọi mutation cho từng profile trên cùng session ======
    for pid, name, kind in profiles:
        if log:
            log(f"kind={kind}  profile.id={pid}    name={name}")

        mut_headers = dict(root_headers)
        mut_headers["X-FB-Friendly-Name"] = "ReactivateProfileMutation"

        mut_data = {
            "av": user_id,
            "__aaid": "0",
            "__user": user_id,
            "__a": "1",
            "__req": "2",
            "dpr": "1",
            "__ccg": "EXCELLENT",
            "__comet_req": "15",
            "fb_dtsg": fb_dtsg,
            "jazoest": jazoest,
            "lsd": lsd,
            "__spin_b": dyn.get("__spin_b", "trunk"),
            "__spin_t": dyn.get("__spin_t", str(int(time.time()))),
            "__crn": "comet.fbweb.CometReactivateProfileRoute",
            "fb_api_caller_class": "RelayModern",
            "fb_api_req_friendly_name": "ReactivateProfileMutation",
            "server_timestamps": "true",
            "variables": json.dumps({
                "profile_id": pid,
                "delegate_page_id": None
            }),
            "doc_id": "30461474920118000",
        }
        if "__rev" in dyn:
            mut_data["__rev"] = dyn["__rev"]
            mut_data["__spin_r"] = dyn["__rev"]
        if "__hsi" in dyn:
            mut_data["__hsi"] = dyn["__hsi"]
        if "__hs" in dyn:
            mut_data["__hs"] = dyn["__hs"]

        mut_resp = session.post(graphql_url, headers=mut_headers, data=mut_data, timeout=30)

        if log:
            log(f"[MUTATION] Status code: {mut_resp.status_code} cho profile_id {pid}")
            log(mut_resp.text[:200])

        i_user = mut_resp.cookies.get("i_user")
        if i_user and log:
            cookie_for_profile = cookie.strip()
            if not cookie_for_profile.endswith(";"):
                cookie_for_profile += ";"
            cookie_for_profile += f" i_user={i_user};"
            log(f"[MUTATION] i_user nhận được: {i_user}")
            log(f"[COOKIE PROFILE] {cookie_for_profile}")


# ================== GUI VỚI CUSTOMTKINTER ==================
class ReactivateApp(ctk.CTk):
    def __init__(self):
        super().__init__()

        ctk.set_appearance_mode("dark")       # "dark" / "light" / "system"
        ctk.set_default_color_theme("blue")   # "blue", "green", "dark-blue"

        self.title("Active Page")
        self.geometry("900x600")
        self.minsize(800, 550)

        # ====== LAYOUT CHÍNH ======
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(1, weight=1)

        # Title
        self.title_label = ctk.CTkLabel(
            self,
            text="Active Page",
            font=ctk.CTkFont(size=22, weight="bold")
        )
        self.title_label.grid(row=0, column=0, padx=20, pady=(10, 5), sticky="w")

        # Frame chứa cookie + button
        self.top_frame = ctk.CTkFrame(self, corner_radius=12)
        self.top_frame.grid(row=1, column=0, padx=20, pady=(5, 10), sticky="nsew")
        self.top_frame.grid_columnconfigure(0, weight=1)
        self.top_frame.grid_rowconfigure(1, weight=1)

        # Frame cho nút
        self.btn_frame = ctk.CTkFrame(self.top_frame, fg_color="transparent")
        self.btn_frame.grid(row=0, column=0, padx=10, pady=10, sticky="e")

        self.start_button = ctk.CTkButton(
            self.btn_frame,
            text="Bắt đầu",
            command=self.start_reactivate,
            width=80,
            height=36,
            corner_radius=10
        )
        self.start_button.grid(row=0, column=0, padx=(0, 10), pady=0)

        self.settings_button = ctk.CTkButton(
            self.btn_frame,
            text="Cai dat",
            command=self.open_settings,
            width=100,
            height=36,
            corner_radius=10,
            fg_color="#2e7d32"
        )
        self.settings_button.grid(row=0, column=1, padx=(10, 0), pady=0)

        # Frame log
        self.log_frame = ctk.CTkFrame(self, corner_radius=12)
        self.log_frame.grid(row=2, column=0, padx=20, pady=(0, 20), sticky="nsew")
        self.log_frame.grid_columnconfigure(0, weight=1)
        self.log_frame.grid_rowconfigure(0, weight=1)

        self.log_label = ctk.CTkLabel(
            self.log_frame,
            text="Log:",
            font=ctk.CTkFont(size=14, weight="bold")
        )
        self.log_label.grid(row=0, column=0, padx=10, pady=(10, 0), sticky="w")

        self.log_text = ctk.CTkTextbox(
            self.log_frame,
            height=250,
            corner_radius=10,
            border_width=1
        )
        self.log_text.grid(row=1, column=0, padx=10, pady=(5, 10), sticky="nsew")
        self.log_text.configure(state="disabled")

    # ====== HÀM LOG TRONG GUI ======
    def append_log(self, msg: str):
        # Đảm bảo chạy trên main thread
        def _append():
            self.log_text.configure(state="normal")
            self.log_text.insert("end", msg + "\n")
            self.log_text.see("end")
            self.log_text.configure(state="disabled")
        self.log_text.after(0, _append)

    def clear_log(self):
        self.log_text.configure(state="normal")
        self.log_text.delete("1.0", "end")
        self.log_text.configure(state="disabled")

    # ====== NÚT CÀI ĐẶT ======
    def open_settings(self):
        cfg = load_config()

        win = ctk.CTkToplevel(self)
        win.title("Cai dat tai khoan")
        win.geometry("450x300")
        win.resizable(False, False)
        win.grab_set()

        ctk.CTkLabel(win, text="UID:", font=ctk.CTkFont(size=13, weight="bold")).grid(
            row=0, column=0, padx=15, pady=(15, 5), sticky="w")
        uid_entry = ctk.CTkEntry(win, width=300, corner_radius=8)
        uid_entry.grid(row=0, column=1, padx=15, pady=(15, 5), sticky="ew")
        uid_entry.insert(0, cfg.get("uid", ""))

        ctk.CTkLabel(win, text="Password:", font=ctk.CTkFont(size=13, weight="bold")).grid(
            row=1, column=0, padx=15, pady=5, sticky="w")
        pass_entry = ctk.CTkEntry(win, width=300, corner_radius=8)
        pass_entry.grid(row=1, column=1, padx=15, pady=5, sticky="ew")
        pass_entry.insert(0, cfg.get("password", ""))

        ctk.CTkLabel(win, text="2FA Secret:", font=ctk.CTkFont(size=13, weight="bold")).grid(
            row=2, column=0, padx=15, pady=5, sticky="w")
        twofa_entry = ctk.CTkEntry(win, width=300, corner_radius=8)
        twofa_entry.grid(row=2, column=1, padx=15, pady=5, sticky="ew")
        twofa_entry.insert(0, cfg.get("two_fa_secret", ""))

        ctk.CTkLabel(win, text="Machine ID:", font=ctk.CTkFont(size=13, weight="bold")).grid(
            row=3, column=0, padx=15, pady=5, sticky="w")
        machine_entry = ctk.CTkEntry(win, width=300, corner_radius=8)
        machine_entry.grid(row=3, column=1, padx=15, pady=5, sticky="ew")
        machine_entry.insert(0, cfg.get("machine_id", ""))

        win.grid_columnconfigure(1, weight=1)

        def do_save():
            new_cfg = {
                "uid": uid_entry.get().strip(),
                "password": pass_entry.get().strip(),
                "two_fa_secret": twofa_entry.get().strip(),
                "machine_id": machine_entry.get().strip()
            }
            save_config(new_cfg)
            self.append_log("[CONFIG] Da luu cai dat tai khoan.")
            win.destroy()

        ctk.CTkButton(
            win, text="Luu", command=do_save, width=120, height=36,
            corner_radius=10
        ).grid(row=4, column=0, columnspan=2, pady=20)

    # ====== NÚT BẮT ĐẦU ======
    def start_reactivate(self):
        self.clear_log()
        cfg = load_config()
        uid = cfg.get("uid", "")
        password = cfg.get("password", "")
        two_fa_secret = cfg.get("two_fa_secret", "")
        machine_id = cfg.get("machine_id", "")

        self.append_log("=" * 60)

        logger = make_logger(self)

        def worker():
            try:
                session = load_session()
                need_login = True

                if session:
                    cookie = session["cookie"]
                    tokens = session["tokens"]
                    logger("[CHECK] Dang kiem tra session cu...")
                    if check_session_alive(cookie):
                        logger("[OK] Session con song, bo qua login.")
                        need_login = False
                    else:
                        logger("[EXPIRED] Session da het han, login lai...")
                        clear_session()

                if need_login:
                    logger("[LOGIN] Dang login...")
                    result = execute_login(uid, password, two_fa_secret, machine_id)
                    if not result[0]:
                        logger(f"[LOI] Login that bai: {result[1]}")
                        return

                    access_token = result[1]
                    cookie = result[2]
                    logger("[OK] Login thanh cong!")
                    logger(f"[TOKEN] {access_token}")

                    tokens = get_tokens_from_cookie(cookie, log=logger)
                    save_session(cookie, tokens, access_token)
                    logger("[CACHE] Da luu session.")

                logger("\n[REQUEST REACTIVATE ROOT]")
                run_reactivate_flow(cookie, tokens, log=logger)
                logger("\n[HOAN TAT] Da xu ly xong.")
            except Exception as e:
                logger(f"[LOI] {e}")
                clear_session()

        t = threading.Thread(target=worker, daemon=True)
        t.start()


if __name__ == "__main__":
    app = ReactivateApp()
    app.mainloop()
