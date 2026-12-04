# fb_reactivate_gui.py
# -*- coding: utf-8 -*-

import requests
import re
import json
import threading
import customtkinter as ctk

PROXIES = {
    "http": "",
    "https": "",
}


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
            'Mozilla/5.0 (Windows NT 10.0; Win64; x64) '            'AppleWebKit/537.36 (KHTML, like Gecko) '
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

    resp = requests.get(url, headers=headers, proxies=PROXIES)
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


# ================== MUTATION REACTIVATE ==================
def reactivate_profile_mutation(cookie: str, tokens: dict, profile_id: str, log=None):
    """
    Gửi ReactivateProfileMutation để re-active profile_id truyền vào.
    Dùng doc_id=30461474920118000 (như HAR).
    """
    user_id = tokens["user_id"]
    fb_dtsg = tokens["fb_dtsg"]
    lsd = tokens["lsd"]
    jazoest = tokens["jazoest"]

    url = "https://www.facebook.com/api/graphql/"

    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/143.0.0.0 Safari/537.36"
        ),
        "Accept": "*/*",
        "Accept-Language": "en-US,en;q=0.9",
        "Content-Type": "application/x-www-form-urlencoded",
        "Origin": "https://www.facebook.com",
        "Referer": "https://www.facebook.com/settings/reactivation",
        "Sec-CH-Prefers-Color-Scheme": "dark",
        "Sec-CH-UA":
            '"Google Chrome";v="143", "Chromium";v="143", "Not A(Brand";v="24"',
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
        "X-FB-Friendly-Name": "ReactivateProfileMutation",
        "X-FB-LSD": lsd,
        "Cookie": cookie,
    }

    data = {
        "av": user_id,
        "__aaid": "0",
        "__user": user_id,
        "__a": "1",
        "__req": "1v",
        "__hs": "20467.HCSV2:comet_pkg.2.1...0",
        "dpr": "1",
        "__ccg": "EXCELLENT",
        "__rev": "1031952138",
        "__s": "kndu8o:agnmzz:6u0ft3",
        "__hsi": "7595019876120210838",
        "__dyn": (
            "7xeUjGU5a5Q1ryaxG4Vp41twWwIxu13wFwhUngS3q2ibwNw9G2Sawba1DwUx60GE3Qwb-q7oc81EEc87m221Fwgo9o"
            "O0n24oaEnxO0Bo7O2l2Utwqo31wiE4u9x-3m1mzXw8W58jwGzEaE5e3ym2SU4i5oe8cEW4-5pUfEe88o4Wm7-2K0-ob"
            "UG2-azqwt8eo5d08O321LyUaUbGxe6Uak0zU8oC1Hg6C13xecwBwWzUlwEKufxamEbbxG1fBG2-2K2G1Rwgo620XEa"
            "UcEK6Eqwby"
        ),
        "__csr": (
            "jgQwmRYjPiYRHsiJldNAYIl7PcZOGgYPQzrHikIX_lahT-BbOF4Ot4FEzqbeXipHqTlqnBmBdAuiULDF6HiGbGXjAF"
            "4l345ryFoB4yESJ3Tx2hoyVoWF4uFGAADGui2eU-i5toG9BxmV8ObDxe7VEyEgzoO7pUGVU9EhUy5odAbwAzuq1Nxa"
            "2i2O4XzA3J1G7EowPy8twHzrwLxu2i8wi8gwDx-2iUaQ2Wcw_zoS322O3ymu367UfK5oOq3O2im2G3WuEuzo5qbwsE"
            "KfBUpxG18we3wXDg983Qw2HU12U158uDg1TE5i3O2u0gy3G0x82KyEy2y0QE05ku014Yw0e4W0UU2cyo0L9w23U1h8"
            "C056E6Otx5w3nE2Gw2n8DwkUxm05gE09kU1Y80CsM0w1woU0bqqoeo0pcw23E0sRw0ytwzw6yw1We8wmHw4Eo3cw6Ew"
        ),
        "__hsdp": (
            "gN78Oa7agGbxEV6gN0EzAqJFSgx1WQQhd8AgCJCah9448pbqhgOzAE4UyCDn8iyA8yOEi88kG4EWowyctcGW8x9598w"
            "xll97MX7hUS95A16mGdOsgwhjn4awJJdegDRyFEmxyUKXxq5UQxFll9cxp3hWKDxiF8N58aGQYwaf63UzgKdO2omei"
            "Fx1JAI49ewijdF8lBpB6VT5EnSfzbazEzhoAoBaHB9hFQUS8hp98Cuu49pVucwxGnCxOuimm7o_gmyF6a50ICFG8g8"
            "ouG7UO7Gefxybizp8CcxZ7ABUcEKmdc4o9pVEXEEy2p0WwTyoSUymby-iyiomm7odl83ue82m3Z9A88x25obEG2Saw"
            "BDUlwxU4G685R1C5oaESVk3W4o24yoG7U7O19yE3Wg9UmG0ga085z5Wg7i1JwijofS0AE2hw_wk81bU5265K0hO0qe"
            "0HUowpE2cw9u0HE11oy1gwCw2140Q80CW0uq0ie0x80j-w2iU4i0fqwmawZwPw5cwaS0qyE1aU3twb-0ME2Dw1jK0A"
            "U35w8a0vm04A8"
        ),
        "__hblp": (
            "0oEeU3Bw42xq8wCCo2Fwc-5UCm7o3rwi814EnwjU2Bwdm1SzUoyUtUSm0HEgwlE5S0xEcU0IS5o3XxS9yE2XwRwe66"
            "8a8mG0ga0im0mHwywRxa1bwdC0Ao1M87e0hC0fUw6ZwjK2q6U35xe0QUee0Qo2Hwoo1o83Xwcm2i5o13ocFo4K1hw8"
            "C048E2NwHw5Jwh80O-0GE425Z0Zwwxa13w48waS0JE3NG7o9E46aGE2jwbO222O1vxC6828xa4EjHwaa1iw_w20U1b"
            "U5G2e0ga0xE2ayUbE22wae0kKm1cw7Gw2gElwl8"
        ),
        "__sjsp": (
            "gN78Oa7agGbxEV6gN14QyehGSDp247fjh4Qy9DiQuV4AggxAJF53aeiwjyaXlsxa8lqb-y9y6oGkOah2Cz7j8-y8inq"
            "8xkJqkAv7Oh4t7zoAmg4pqET9N215dsgG2SQ8D_maCwLzXwOxum-2WWK5aAz48yGKj81jxC0F8xK0x8dEK1Qw5kxWE2"
            "9glwei0l60-o06Ye0qy"
        ),
        "__comet_req": "15",
        "fb_dtsg": fb_dtsg,
        "jazoest": jazoest,
        "lsd": lsd,
        "__spin_r": "1031952138",
        "__spin_b": "trunk",
        "__spin_t": "1768353366",
        "__crn": "comet.fbweb.CometReactivateProfileRoute",
        "fb_api_caller_class": "RelayModern",
        "fb_api_req_friendly_name": "ReactivateProfileMutation",
        "server_timestamps": "true",
        "variables": json.dumps({
            "profile_id": profile_id,
            "delegate_page_id": None
        }),
        "doc_id": "30461474920118000",
    }

    resp = requests.post(url, headers=headers, data=data, proxies=PROXIES)

    if log:
        log(f"[MUTATION] Status code: {resp.status_code} cho profile_id {profile_id}")

    text = resp.text
    if log:
        log(text[:200])

    i_user = resp.cookies.get("i_user")
    if i_user and log:
        # In luôn cookie full cho acc đó
        cookie_for_profile = cookie.strip()
        if not cookie_for_profile.endswith(";"):
            cookie_for_profile += ";"
        cookie_for_profile += f" i_user={i_user};"
        log(f"[MUTATION] i_user nhận được: {i_user}")
        log(f"[COOKIE PROFILE] {cookie_for_profile}")


# ================== QUERY ROOT (LẤY DANH SÁCH PROFILE) ==================
def reactivate_profile_root(cookie: str, tokens: dict, log=None):
    """
    Gửi ReactivateProfileRootQuery để lấy danh sách profile:
    - deleted
    - deactivated
    Sau đó gọi ReactivateProfileMutation cho từng profile.id.
    """
    if log:
        log("[BƯỚC 2] Gửi ReactivateProfileRootQuery...")

    user_id = tokens["user_id"]
    fb_dtsg = tokens["fb_dtsg"]
    lsd = tokens["lsd"]
    jazoest = tokens["jazoest"]

    url = "https://www.facebook.com/api/graphql/"

    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/143.0.0.0 Safari/537.36"
        ),
        "Accept": "*/*",
        "Accept-Language": "en-US,en;q=0.9",
        "Content-Type": "application/x-www-form-urlencoded",
        "Origin": "https://www.facebook.com",
        "Referer": "https://www.facebook.com/settings/reactivation",
        "Sec-CH-Prefers-Color-Scheme": "dark",
        "Sec-CH-UA":
            '"Google Chrome";v="143", "Chromium";v="143", "Not A(Brand";v="24"',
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
        "Cookie": cookie,
    }

    data = {
        "av": user_id,
        "__aaid": "0",
        "__user": user_id,
        "__a": "1",
        "__req": "1",
        "__hs": "20467.HCSV2:comet_pkg.2.1...0",
        "dpr": "1",
        "__ccg": "EXCELLENT",
        "__rev": "1031952138",
        "__s": "i9edgm:agnmzz:6u0ft3",
        "__hsi": "7595019876120210838",
        "__dyn": (
            "7xe5WK1ixt0mUyEqxemh0no6u5U4e1Nxt3odE98K360O8G0IE6u3y4o2Gw6QCwjE1EEc87m0yE462mcw5Mx62G3i0"
            "Bo2ygao1aU2sx-3m1CK0zEkxe2GewGw9a2SU4i5oe8cEW4-5o4q3y261Qw4DwLyEbUGdwtU2ew8O321LwTwKG4Urw"
            "Fg2Xwr86C1nwro-5oabDzUiBG2OUqwjVqwLwHwea1wweW2K3a2q6E"
        ),
        "__csr": (
            "jgz4dh4r6tR-zqbbPmKRa-BdOOHbv4EBjOrZQBiA9GC--EWjFUGbtXFiXqhaiQtdBiLvKV4qVABmAVlBOpqwFACwF"
            "iz46oqByESJ17x2hoy9x6maxeuEd8bayECm5rAz8Ku1nzoO7pUW2W4u8wj432dy83mwCwZxG3u3e8xS3CUbUnwAwk"
            "ogwDx-2y1Ew8O2O3ymu367UfEnxe3O2im2G3WuEuws87abzVu6oqwi83wwZwJwfi0aLw4bw4PDg0ze3O0mK0jW360"
            "QE01uQU0hJo0w-0ki9w1hG1IDoho0pCyu1jy5o0l2w0SIc080o0bPqoeo0fAo08Mo1EE081Xw3E8"
        ),
        "__hsdp": (
            "l5SyhO9Fk7Q5EqehAcjlFSmQlzSgxdhbGih4DIwDCah9448iLiqgUglGy1O78xtpa8lqFqi4y6pkC8iryibyF8yC-a"
            "iiQDlVlFtqa89HWAm4BLGC7GybFfHAkxqET9N215KRqhXDXKV4V2rm4omxyUKXxq2qfx2axuWomGichm4Uc-x8oUO"
            "f89xoV8rAAs-IgyAAHbdftna9IlBpB6VT5EnK7baLq8Qm5RaEFUZedy4m4VVUgBDBUO268VEsDABBxSfQ5EGhyxgc"
            "Wqyo42EvwHDg-68twYDyK3a3q2mewwwoEdUCdK8ByULAEAwpU15Uy4828wJUeo6e1twMw8a4o2ewGwd60ie0eJw2J"
            "E0HS09jxy1Cw4AwaW0gm1pw2b83gw2rE1VE1G80tawh80gPG3S08Kw6Ew4Kw6tw5Gw1s-0ky06xE"
        ),
        "__hblp": (
            "02xU4-0nC5U0Cm1Dwam0Ro7qfxy2K0QU1eU0Nu0ie0_818U0Aa0mHwywRw1hC0fUw23E1781383jw2rE3Xwcm3G0k"
            "21hwko29w1di2K0mS14w3bU10WwZwtU1JE1G8886yaGE2jwbO1dwnUcE28wBxq0F85a05v82awbS0EU0nyw"
        ),
        "__sjsp": (
            "l5SyhO9Fk7Q5Eq9hegNd99-9hk49BAA4Cyo9XAiBeN9d9d1h5qEwswBngB2GBy4iaxCEgCzUyK4oyQmUJ2ry2q-8U"
            "im-GouG8KA-Khi29UEJc42KRqhXDXKUCvJohwLxe0xrG22cw4Uw2LWw3Qo06Ye0qy"
        ),
        "__comet_req": "15",
        "fb_dtsg": fb_dtsg,
        "jazoest": jazoest,
        "lsd": lsd,
        "__spin_r": "1031952138",
        "__spin_b": "trunk",
        "__spin_t": "1768353366",
        "__crn": "comet.fbweb.CometReactivateProfileRoute",
        "fb_api_caller_class": "RelayModern",
        "fb_api_req_friendly_name": "ReactivateProfileRootQuery",
        "server_timestamps": "true",
        "variables": "{}",
        "doc_id": "9878455382192938",
    }

    resp = requests.post(url, headers=headers, data=data, proxies=PROXIES)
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

    try:
        dp = json_data["data"]["viewer"]["deactivated_profiles"]
    except Exception as e:
        if log:
            log(f"Không tìm thấy 'deactivated_profiles': {e}")
            log(json.dumps(json_data, ensure_ascii=False, indent=2))
        return

    deleted = dp.get("deleted") or []
    deactivated = dp.get("deactivated") or []

    profiles = []  # (pid, name, kind)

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

    for pid, name, kind in profiles:
        if log:
            log(f"kind={kind}  profile.id={pid}    name={name}")
        # Gọi mutation cho từng profile id
        reactivate_profile_mutation(cookie, tokens, pid, log=log)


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

        self.cookie_label = ctk.CTkLabel(
            self.top_frame,
            text="COOKIE:",
            font=ctk.CTkFont(size=14, weight="bold")
        )
        self.cookie_label.grid(row=0, column=0, padx=10, pady=(10, 5), sticky="w")

        # Textbox cookie
        self.cookie_text = ctk.CTkTextbox(
            self.top_frame,
            height=100,
            corner_radius=10,
            border_width=1
        )
        self.cookie_text.grid(row=1, column=0, padx=10, pady=(0, 10), sticky="nsew")

        # Frame cho nút
        self.btn_frame = ctk.CTkFrame(self.top_frame, fg_color="transparent")
        self.btn_frame.grid(row=2, column=0, padx=10, pady=(0, 10), sticky="e")

        self.start_button = ctk.CTkButton(
            self.btn_frame,
            text="Bắt đầu",
            command=self.start_reactivate,
            width=80,
            height=36,
            corner_radius=10
        )
        self.start_button.grid(row=0, column=0, padx=(0, 10), pady=0)

        self.clear_log_button = ctk.CTkButton(
            self.btn_frame,
            text="Xóa log",
            command=self.clear_log,
            width=100,
            height=36,
            corner_radius=10,
            fg_color="#444444"
        )
        self.clear_log_button.grid(row=0, column=1, padx=0, pady=0)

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

    # ====== NÚT BẮT ĐẦU ======
    def start_reactivate(self):
        cookie = self.cookie_text.get("1.0", "end").strip()
        if not cookie:
            self.append_log("[LỖI] Vui lòng dán COOKIE trước.")
            return

        if "c_user=" not in cookie:
            self.append_log("[LỖI] COOKIE không chứa c_user=..., kiểm tra lại.")
            return

        self.append_log("=" * 60)
        self.append_log("[INFO] Bắt đầu xử lý...")

        logger = make_logger(self)

        def worker():
            try:
                tokens = get_tokens_from_cookie(cookie, log=logger)
                logger("\n[REQUEST REACTIVATE ROOT]")
                reactivate_profile_root(cookie, tokens, log=logger)
                logger("\n[HOÀN TẤT] Đã xử lý xong.")
            except Exception as e:
                logger(f"[LỖI] {e}")

        t = threading.Thread(target=worker, daemon=True)
        t.start()


if __name__ == "__main__":
    app = ReactivateApp()
    app.mainloop()
