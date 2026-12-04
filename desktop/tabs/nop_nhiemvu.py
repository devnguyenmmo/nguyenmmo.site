# nop_nhiemvu.py
# Tab "UP Links (Queue)" gắn vào app.tab_control của FBToolApp qua hàm attach(app)
# TÍNH NĂNG:
# - Hệ: tf, qq (bỏ tf-team)
# - KHÔNG login lần 2 sau khi up
# - Sau khi update-status:
#     + tf: xóa file luôn (nếu xóa được)
#     + qq: gọi /api/v1/payment-mission-spam/paid bằng token login
#           → Nếu HTTP 200 hoặc 304 thì coi là OK và xóa file.
#           → Nếu mã khác → sleep 2s rồi thử lại, đến khi 200/304 mới thoát.
# - request_with_retry bắt thêm ProxyError (retry vài lần trước khi chịu chết)
# - Nút "Dừng sau cặp hiện tại"
# - Khi Tạo hàng: chỉ tạo row nếu file tồn tại
# - Số luồng chạy song song:
#     + Mặc định: 1
#     + Nếu từ 2 trở lên: mỗi luồng (từ luồng 2) bắt đầu lệch nhau ngẫu nhiên 15–20s (KHÔNG cộng dồn).
#
# - PROXY_KEYS đọc từ file proxy_kiot.txt (mỗi dòng 1 key)
# - KHÔNG còn tab Cookie|Token, mọi request dùng cookie|token mặc định "1|1"
# - Khi up link: các email giống nhau dùng chung 1 IP (reuse proxy theo email)
#
# - Sau khi nộp thành công 1 cái (qq):
#     → Gọi GET /api/v1/link?workerspam=<mid>&page=1&limit=10 với api_key=
#     → Nếu data.totalResults > 0 → log "Nộp thành công X link (totalResults)"

import tkinter as tk
from tkinter import ttk, messagebox
import requests
import openpyxl
import urllib.parse
import os
import json
import threading
import random
import string
import time
import re
from typing import Tuple, List, Optional, Dict

# ================== Cấu hình ==================
# Proxy ThueCloud (static IP với username/password)
PROXY_HOST = ""
PROXY_PORT = "8771"
PROXY_USER = ""
PROXY_PASS = ""

# API Key ThueCloud để đổi IP (từ link: https://api.thuecloud.com/getip/...)
THUECLOUD_API_KEY = ""

# API Key traffic90 (giữ nguyên)
TRAFFIC90_API_KEY = ""

# ====== Config proxy lưu trong file ======
PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
PROXY_CONFIG_FILE = os.path.join(PROJECT_ROOT, "config_all", "nop_nhiemvu_proxy_config.json")

def load_proxy_config() -> dict:
    """Load config proxy từ file JSON."""
    default_cfg = {
        "proxy_list": [],  # list of proxy strings: user:pass@host:port
        "api_key": THUECLOUD_API_KEY,
        "use_list": False  # True nếu dùng danh sách proxy, False nếu dùng proxy đơn
    }
    try:
        if os.path.exists(PROXY_CONFIG_FILE):
            with open(PROXY_CONFIG_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
                out = default_cfg.copy()
                for k, v in default_cfg.items():
                    out[k] = data.get(k, v)
                return out
    except Exception:
        pass
    return default_cfg

def save_proxy_config(cfg: dict):
    """Lưu config proxy vào file JSON."""
    try:
        with open(PROXY_CONFIG_FILE, "w", encoding="utf-8") as f:
            json.dump(cfg, f, ensure_ascii=False, indent=2)
    except Exception:
        pass

def change_ip_thuecloud(max_retries: int = 5) -> Tuple[bool, str]:
    """
    Gọi API ThueCloud để đổi IP. Tự động retry nếu server yêu cầu chờ.
    Trả về: (thành công, thông báo, httpProxy)
    """
    url = f"https://api.thuecloud.com/getip/{THUECLOUD_API_KEY}"
    http_proxy = None
    retries = 0

    while retries <= max_retries:
        try:
            resp = requests.get(url, timeout=60)
            data = resp.json()

            print(f"[ThueCloud] Full response: {data}")

            success = data.get("success")
            code = data.get("code")
            status = data.get("status")
            message = data.get("message") or data.get("error") or ""

            proxy_data = data.get("proxy", {})
            http_proxy = proxy_data.get("httpProxy")

            # Server yêu cầu chờ
            if "Vui lòng chờ sau" in message and http_proxy is None:
                import re
                m = re.search(r'sau (\d+) giây', message)
                wait = int(m.group(1)) + 3 if m else 10
                print(f"[ThueCloud] Server yêu cầu chờ {wait}s (thử lại {retries}/{max_retries})...")
                time.sleep(wait)
                retries += 1
                continue

            if success or status == "success" or code == 200 or "thành công" in message.lower():
                return True, f"Đổi IP thành công: {message}", http_proxy
            else:
                return False, f"Đổi IP thất bại: {message}", http_proxy
        except Exception as e:
            return False, f"Lỗi khi đổi IP: {e}", http_proxy
    return False, f"Đổi IP thất bại: quá số lần thử lại ({max_retries})", http_proxy


def _build_proxy_url(http_proxy: Optional[str]) -> Optional[str]:
    """
    Chuyển httpProxy từ ThueCloud (format: host:port:user:pass)
    sang format requests.
    - Nếu credentials có trong httpProxy → thử http://host:port (whitelist IP, không cần auth)
      Nếu vẫn lỗi → thử http://user:pass@host:port (URL credentials)
    """
    if not http_proxy:
        return None
    parts = http_proxy.split(":")
    if len(parts) >= 2:
        host, port = parts[0], parts[1]
        # Luôn dùng http://host:port trước (nhiều proxy hỗ trợ IP whitelist)
        return f"http://{host}:{port}"
    return None


def get_session_with_proxy(change_ip: bool = False) -> Tuple[requests.Session, Optional[str], Optional[str]]:
    """
    Tạo session với proxy ThueCloud.
    - Nếu change_ip=True → gọi API đổi IP trước khi tạo session
    - Proxy URL format: http://user:pass@host:port
    """
    proxy_str = None

    if change_ip:
        success, msg, http_proxy = change_ip_thuecloud()
        print(f"[ThueCloud] {msg}")
        if success and http_proxy:
            built = _build_proxy_url(http_proxy)
            if built:
                # credentials nằm trong http_proxy → extract và ghép lại
                parts = http_proxy.split(":")
                if len(parts) == 4:
                    host, port, user, pw = parts[0], parts[1], parts[2], parts[3]
                    proxy_str = f"http://{user}:{pw}@{host}:{port}"
                else:
                    proxy_str = built
            else:
                proxy_str = f"http://{PROXY_USER}:{PROXY_PASS}@{PROXY_HOST}:{PROXY_PORT}"
            print(f"[ThueCloud] Raw httpProxy: {http_proxy}")
            print(f"[ThueCloud] Proxy URL dùng: {proxy_str}")
        else:
            print(f"[ThueCloud] Không lấy được proxy hợp lệ — không tạo session.")
            return None, None, None

    if not proxy_str:
        proxy_str = f"http://{PROXY_USER}:{PROXY_PASS}@{PROXY_HOST}:{PROXY_PORT}"

    session = requests.Session()
    session.proxies = {
        "http": proxy_str,
        "https": proxy_str
    }

    return session, proxy_str, "thuecloud"

SYSTEMS = {
    "tf": {
        "api": "https://api.traffic90.com",
        "origin": "https://traffic90.com",
        "referer": "https://traffic90.com",
        "api_keys_add_update": [TRAFFIC90_API_KEY],     # key dùng cho add/update + login
        "add_path": "/api/v1/worker-spam/add-worker-mission-spam",
        "update_path": "/api/v1/worker-spam/update-status/{mid}",
    },
    "qq": {
        "api": "https://api-qq88.traffic90.com",
        "origin": "https://qq88.traffic90.com",
        "referer": "https://qq88.traffic90.com",
        "api_keys_add_update": [TRAFFIC90_API_KEY],     # login + add + update
        "api_key_paid": "",              # dùng cho /payment-mission-spam/paid
        "api_key_link": "",              # dùng cho GET /api/v1/link?workerspam=...
        "add_path": "/api/v1/worker-spam/add-worker-mission-spam",
        "update_path": "/api/v1/worker-spam/update-status/{mid}",
    }
}

# ================== Tiện ích chung ==================
def generate_fp(length=20):
    return ''.join(random.choice(string.ascii_letters + string.digits) for _ in range(length))


def request_with_retry(session: requests.Session, method: str, url: str, *, headers=None, params=None, json=None,
                       timeout=60, backoff_on_timeout=10, max_tries: Optional[int]=None) -> requests.Response:
    """
    - ReadTimeout: retry vô hạn, mỗi lần ngủ backoff_on_timeout giây.
    - ProxyError & ConnectionError & HTTP 502/503/504: retry có giới hạn (mặc định 5 lần).
    - Trả về response (không .json()).
    """
    tries = 0
    transient_http = {502, 503, 504}
    if max_tries is None:
        max_tries = 5
    while True:
        try:
            r = session.request(method=method, url=url, headers=headers, params=params, json=json, timeout=timeout)
            if r.status_code in transient_http:
                tries += 1
                if tries >= max_tries:
                    return r
                print(f"⚠️ {method.upper()} {url} → HTTP {r.status_code}. Chờ {backoff_on_timeout}s rồi thử lại...")
                time.sleep(backoff_on_timeout)
                continue
            return r
        except requests.exceptions.ReadTimeout:
            print(f"⏳ Timeout {method.upper()} {url} → chờ {backoff_on_timeout}s rồi thử lại...")
            time.sleep(backoff_on_timeout)
        except requests.exceptions.ProxyError as e:
            tries += 1
            if tries >= max_tries:
                raise
            print(f"⚠️ ProxyError {method.upper()} {url}: {e} → chờ {backoff_on_timeout}s rồi thử lại...")
            time.sleep(backoff_on_timeout)
        except requests.exceptions.ConnectionError as e:
            tries += 1
            if tries >= max_tries:
                raise
            print(f"⚠️ ConnectionError {method.upper()} {url}: {e} → chờ {backoff_on_timeout}s rồi thử lại...")
            time.sleep(backoff_on_timeout)


def read_json_safe(resp: requests.Response) -> Tuple[bool, Optional[dict], str]:
    status = resp.status_code
    preview = (resp.text or "")[:200].replace("\n", " ").replace("\r", " ")
    if status != 200:
        return False, None, f"HTTP {status} {resp.reason or ''} | body: {preview}"
    try:
        return True, resp.json(), ""
    except ValueError:
        return False, None, f"Không phải JSON hợp lệ | HTTP 200 | body: {preview or '<empty>'}"


def build_headers(api_key: str, bearer_token: Optional[str]=None, content_json: bool=False,
                  origin: Optional[str]=None, referer: Optional[str]=None) -> Dict[str, str]:
    h = {
        "accept": "application/json, text/plain, */*",
        "api_key": api_key,
        "origin": origin or "",
        "referer": referer or "",
        "user-agent": "Mozilla/5.0"
    }
    if bearer_token:
        h["authorization"] = f"Bearer {bearer_token}"
    if content_json:
        h["content-type"] = "application/json"
    return h


def login_and_get_token(email: str, password: str, session: requests.Session, system_key: str):
    """
    Trả về: token, uid, fp_random, err_code
    err_code:
      - None            : login OK
      - "wrong_password": email/mật khẩu không đúng
      - "http_error"    : lỗi HTTP khác
      - "exception"     : lỗi ngoại lệ khác
    Dùng backoff_on_timeout=3 → timeout thì chờ 3s rồi login lại (retry trong request_with_retry).
    """
    cfg = SYSTEMS[system_key]
    url = cfg["api"] + "/api/v1/auth/login"
    fp_random = generate_fp()
    api_key_for_login = cfg["api_keys_add_update"][0]
    headers = build_headers(api_key_for_login, content_json=True, origin=cfg["origin"], referer=cfg["referer"])
    payload = {"email": str(email), "password": str(password), "fp": fp_random}
    print(f"[LOGIN] payload: email={repr(email)}, password={repr(password)}, fp={fp_random}")
    print(f"[LOGIN] headers api_key={repr(headers.get('api_key'))}")
    try:
        r = request_with_retry(
            session,
            "post",
            url,
            headers=headers,
            json=payload,
            timeout=60,
            backoff_on_timeout=3
        )
        print(f"[LOGIN] Response status={r.status_code}, body={r.text[:300]}")

        if r.status_code == 400 and "Email hoặc mật khẩu không đúng" in r.text:
            print(f"[LOGIN] Sai email hoặc mật khẩu: {r.text[:300]}")
            return None, None, fp_random, "wrong_password"

        ok, j, detail = read_json_safe(r)
        if not ok:
            print(f"[LOGIN] Lỗi phản hồi: {detail}")
            return None, None, fp_random, "http_error"

        data = j.get("data", {}) if isinstance(j, dict) else {}
        token = data.get("token") or data.get("access_token") or data.get("tokens")
        if not token:
            print(f"[LOGIN] Không có token trong JSON. JSON: {str(j)[:200]}")
            return None, None, fp_random, "http_error"
        u = data.get("user")
        uid = u.get("_id") if isinstance(u, dict) else u
        return token, uid, fp_random, None
    except Exception as e:
        print(f"[LOGIN] Exception: {e}")
        return None, None, fp_random, "exception"


def precheck_no_timeout(session: requests.Session, cfg: dict, bearer_token: str) -> bool:
    url = cfg["api"] + "/api/v1/auth/profile"
    headers = build_headers(cfg["api_keys_add_update"][0], bearer_token, origin=cfg["origin"], referer=cfg["referer"])
    for attempt in range(3):
        try:
            request_with_retry(session, "get", url, headers=headers, timeout=30, backoff_on_timeout=10)
            return True
        except requests.exceptions.RequestException as e:
            print(f"[PRECHECK] SSL/lỗi kết nối (lần {attempt+1}/3): {e}")
            time.sleep(10)
    print("[PRECHECK] ⚠️ Không verify được profile sau 3 lần — bỏ qua, tiếp tục upload.")
    return True


def get_links_from_excel(fp: str) -> List[str]:
    """Đọc cột A (từ dòng 2) và lấy các ô bắt đầu bằng http."""
    try:
        wb = openpyxl.load_workbook(fp, read_only=True, data_only=True)
        ws = wb.active
        links: List[str] = []
        for row in ws.iter_rows(min_row=2, max_col=1, values_only=True):
            cell = row[0]
            if isinstance(cell, str):
                s = cell.strip()
                if s.lower().startswith("http"):
                    links.append(s)
        wb.close()
        return links
    except Exception:
        return []


def _fmt_num(x) -> str:
    try:
        xf = float(x)
        if xf.is_integer():
            return str(int(xf))
        return f"{xf:.2f}".rstrip("0").rstrip(".")
    except:
        return str(x)

# ====== Add / Update thử nhiều api_key (tf/qq) ======
def pick_random_mission_id(session: requests.Session, cfg: dict, token_login: str) -> Tuple[Optional[str], str]:
    """
    GET /api/v1/mission-spam/by-user, lọc giống get_nv.py, chọn ngẫu nhiên 1 mission.
    Trả về: (mission_id hoặc None, thông báo lỗi rỗng nếu OK).
    """
    url = cfg["api"] + "/api/v1/mission-spam/by-user"
    last_err = "unknown"
    for key in cfg["api_keys_add_update"]:
        headers = build_headers(key, token_login, False, cfg["origin"], cfg["referer"])
        r = request_with_retry(session, "get", url, headers=headers, timeout=60)
        ok, j, detail = read_json_safe(r)
        if not ok:
            last_err = detail
            continue
        data = j.get("data", []) if isinstance(j, dict) else []
        if not isinstance(data, list):
            last_err = "data không phải list"
            continue
        filtered: List[dict] = []
        for m in data:
            if not isinstance(m, dict):
                continue
            if m.get("status") != 1:
                continue
            if m.get("userHasCompleted") is not False:
                continue
            if not m.get("images"):
                continue
            mws = m.get("missionWorkerSpam")
            if isinstance(mws, dict) and mws.get("status") == 0:
                continue
            filtered.append(m)
        if not filtered:
            return None, "Không có nhiệm vụ khả dụng (đã lọc theo get_nv)."
        chosen = random.choice(filtered)
        mid = chosen.get("_id")
        if mid:
            return str(mid).strip(), ""
        return None, "Mission được chọn không có _id"
    return None, last_err or "Không lấy được danh sách mission"


def try_add_worker(session: requests.Session, cfg: dict, token_login: str, mission_id: str):
    url_add = cfg["api"] + cfg["add_path"]
    last_err = None
    for key in cfg["api_keys_add_update"]:
        headers = build_headers(key, token_login, True, cfg["origin"], cfg["referer"])
        r = request_with_retry(session, "post", url_add, headers=headers,
                               json={"missionId": mission_id.strip()}, timeout=60)
        ok, j, detail = read_json_safe(r)
        if not ok:
            last_err = detail
            continue
        data = j.get("data", {}) if isinstance(j, dict) else {}
        mid = data.get("_id")
        if mid:
            return mid, key, None
        last_err = "missing _id"
    return None, None, last_err or "unknown add error"


def try_update_status(session: requests.Session, cfg: dict, token_login: str, mid: str, payload: dict):
    url_up = (cfg["api"] + cfg["update_path"]).format(mid=mid)
    last_err = None
    for key in cfg["api_keys_add_update"]:
        headers = build_headers(key, token_login, True, cfg["origin"], cfg["referer"])
        r2 = request_with_retry(session, "post", url_up, headers=headers, json=payload, timeout=120)
        ok2, j2, detail2 = read_json_safe(r2)
        if not ok2:
            last_err = detail2
            continue
        post_total = j2.get("data", {}).get("totalResults", "?")
        return post_total, key, None
    return None, None, last_err or "unknown update error"


def check_paid_until_304(session: requests.Session, cfg: dict, bearer_token: str) -> str:
    """
    Gửi /api/v1/payment-mission-spam/paid
    Dùng token từ login.
    - Nếu HTTP 200 hoặc 304 → coi là OK, trả về message và thoát.
    - Nếu mã khác → sleep 2s rồi thử lại, đến khi 200/304 mới thoát.
    """
    if not bearer_token:
        return "Paid: thiếu token (không thể gửi)."

    url = cfg["api"] + "/api/v1/payment-mission-spam/paid"
    api_key = cfg.get("api_key_paid") or (cfg["api_keys_add_update"][0] if cfg["api_keys_add_update"] else "")
    headers = build_headers(api_key, bearer_token, origin=cfg["origin"], referer=cfg["referer"])

    while True:
        try:
            r = request_with_retry(
                session,
                "get",
                url,
                headers=headers,
                timeout=30,
                backoff_on_timeout=5
            )
            if r.status_code in (200, 304):
                return f"Paid: HTTP {r.status_code} → OK."
            preview = (r.text or "")[:200].replace("\n", " ").replace("\r", " ")
            print(f"[PAID] HTTP {r.status_code} (sẽ thử lại sau 2s). body: {preview}")
            time.sleep(2)
        except Exception as e:
            print(f"[PAID] Lỗi ngoại lệ {e}, sleep 2s rồi thử lại...")
            time.sleep(2)


def check_links_of_worker(session: requests.Session, cfg: dict, bearer_token: str, workerspam_id: str) -> Tuple[Optional[int], str]:
    """
    Gọi GET /api/v1/link?workerspam=<workerspam_id>&page=1&limit=10
    - Dùng api_key_link (QQ)
    - Nếu JSON hợp lệ, status=1 và có data.totalResults (int):
        + >0  → "✅ Nộp thành công X link (totalResults=...)"
        + =0  → "⚠️ totalResults=0 → Có thể chưa ghi nhận link?"
    Trả về: (totalResults hoặc None, message_log)
    """
    url = cfg["api"] + "/api/v1/link"
    api_key = cfg.get("api_key_link") or (cfg["api_keys_add_update"][0] if cfg["api_keys_add_update"] else "")
    params = {
        "workerspam": workerspam_id,
        "page": 1,
        "limit": 10
    }
    headers = build_headers(api_key, bearer_token, origin=cfg["origin"], referer=cfg["referer"])

    try:
        r = request_with_retry(
            session,
            "get",
            url,
            headers=headers,
            params=params,
            timeout=30,
            backoff_on_timeout=5
        )
        ok, j, detail = read_json_safe(r)
        if not ok:
            return None, f"[CHECK_LINK] Lỗi phản hồi /link: {detail}"

        if not isinstance(j, dict):
            return None, f"[CHECK_LINK] JSON không phải dict: {str(j)[:200]}"

        if j.get("status") != 1:
            return None, f"[CHECK_LINK] status != 1 hoặc khác format: {str(j)[:200]}"

        data = j.get("data") or {}
        total_res = data.get("totalResults")
        if not isinstance(total_res, int):
            return None, f"[CHECK_LINK] Không tìm thấy totalResults hợp lệ trong JSON."

        if total_res > 0:
            return total_res, f"✅ Nộp thành công {_fmt_num(total_res)} link (totalResults={_fmt_num(total_res)})."
        else:
            return 0, "⚠️ totalResults = 0 → Có thể chưa ghi nhận link?"

    except Exception as e:
        return None, f"[CHECK_LINK] Exception khi gọi /link: {e}"

# ================ Xử lý 1 cặp tài khoản =================
def upload_links_per_row(
    email: str,
    pwd: str,
    mission_id: str,
    fp_excel: str,
    system_key: str,
    cookie: str,
    token: str,
    prev_proxy: Optional[str]=None,
    cached_login: Optional[Tuple[str, str, str]]=None,
    login_cache_dict: Optional[Dict[str, Tuple[str, str, str]]]=None
):
    """
    Trả về:
      msg, mid, proxy, success_flag, err_type
    err_type:
      - None            : thành công (update-status OK, có links)
      - "wrong_password": sai email/mật khẩu (login lần 1)
      - "no_proxy"      : không lấy được proxy
      - "login_failed"  : login lần 1 lỗi khác
      - "add_failed"    : lỗi add mission
      - "no_links"      : file không có link
      - "update_failed" : lỗi update-status
    """
    num_links = 0

    # 1) Proxy + login
    #    Nếu có cached_login → dùng lại proxy đã cache, tạo session với proxy đó (không đổi IP, không login lại)
    #    Nếu prev_proxy được truyền vào → dùng lại IP đó (cùng email dùng chung IP)
    if cached_login:
        token_login, uid, cached_proxy = cached_login[:3]
        session = requests.Session()
        session.proxies = {
            "http": cached_proxy,
            "https": cached_proxy
        }
        proxy = cached_proxy
        proxy_location = "thuecloud"
        t_start = time.time()
        cfg = SYSTEMS[system_key]
        precheck_no_timeout(session, cfg, token_login)
    else:
        # Mỗi lần login mới: đổi IP trước
        session, proxy, proxy_location = get_session_with_proxy(change_ip=True)
        if not session or not proxy:
            msg = (
                "Proxy: <không lấy được>\n"
                "Số link up: 0\n"
                "Thời gian up: 0s\n"
                "Đã xoá file: NO"
            )
            return msg, None, None, False, "no_proxy"

        t_start = time.time()

        token_login, uid, fp_used, login_err = login_and_get_token(email, pwd, session, system_key)
        if not token_login:
            if login_err == "wrong_password":
                err_type = "wrong_password"
            else:
                err_type = "login_failed"
            msg = (
                f"Proxy: {proxy} ({proxy_location})\n"
                f"Số link up: 0\n"
                f"Thời gian up: {_fmt_num(time.time() - t_start)}s\n"
                f"Đã xoá file: NO"
            )
            return msg, None, proxy, False, err_type

        # Lưu login vào cache nếu được yêu cầu
        if login_cache_dict is not None:
            login_cache_dict[email] = (token_login, uid, proxy)

        cfg = SYSTEMS[system_key]

        # 1.5) Pre-check timeout
        precheck_no_timeout(session, cfg, token_login)

    # 2) Add mission (mission_id rỗng → lấy random từ /mission-spam/by-user)
    add_mission_template = (mission_id or "").strip()
    if not add_mission_template:
        add_mission_template, pick_err = pick_random_mission_id(session, cfg, token_login)
        if not add_mission_template:
            msg = (
                f"Proxy: {proxy} ({proxy_location})\n"
                f"Số link up: 0\n"
                f"Thời gian up: {_fmt_num(time.time() - t_start)}s\n"
                f"Đã xoá file: NO\n"
                f"[MISSION] {pick_err}"
            )
            return msg, None, proxy, False, "add_failed"

    mid, used_key_add, add_err = try_add_worker(session, cfg, token_login, add_mission_template)
    if not mid:
        msg = (
            f"Proxy: {proxy} ({proxy_location})\n"
            f"Số link up: 0\n"
            f"Thời gian up: {_fmt_num(time.time() - t_start)}s\n"
            f"Đã xoá file: NO"
        )
        return msg, None, proxy, False, "add_failed"

    # 3) Links
    links = get_links_from_excel(fp_excel)
    num_links = len(links)
    if not links:
        msg = (
            f"Proxy: {proxy} ({proxy_location})\n"
            f"Số link up: 0\n"
            f"Thời gian up: {_fmt_num(time.time() - t_start)}s\n"
            f"Đã xoá file: NO"
        )
        return msg, mid, proxy, False, "no_links"

    # 4) Update status
    payload = {
        "links": links,
        "status": 3,
        "fp": {"screen": "1024 x 768", "mobile": False, "lang": "en-US"},
        "token": token,
        "cookies": cookie
    }
    post_total, used_key_upd, up_err = try_update_status(session, cfg, token_login, mid, payload)
    elapsed = time.time() - t_start

    if up_err:
        msg = (
            f"Proxy: {proxy} ({proxy_location})\n"
            f"Số link up: {_fmt_num(num_links)}\n"
            f"Thời gian up: {_fmt_num(elapsed)}s\n"
            f"Đã xoá file: NO"
        )
        return msg, mid, proxy, False, "update_failed"

    # 5) Sau khi update-status thành công → CHECK /link (qq) + PAID + xoá file
    file_deleted = False
    extra_info_lines: List[str] = []

    total_results_links: Optional[int] = None

    if system_key == "qq":
        # 5.1) Check danh sách link của worker để lấy totalResults
        total_results_links, detail_links = check_links_of_worker(session, cfg, token_login, mid)
        if detail_links:
            extra_info_lines.append(detail_links)

        # 5.2) Gửi paid
        detail_paid = check_paid_until_304(session, cfg, token_login)
        if detail_paid:
            extra_info_lines.append(detail_paid)

        # 5.3) Xoá file excel
        try:
            os.remove(fp_excel)
            file_deleted = True
        except Exception as e:
            extra_info_lines.append(f"Lỗi xoá file: {e}")
    else:  # tf
        try:
            os.remove(fp_excel)
            file_deleted = True
        except Exception as e:
            extra_info_lines.append(f"Lỗi xoá file: {e}")

    # Build message chính
    msg = (
        f"Proxy: {proxy} ({proxy_location})\n"
        f"Số link up: {_fmt_num(num_links)}\n"
        f"Thời gian up: {_fmt_num(elapsed)}s\n"
        f"Đã xoá file: {'YES' if file_deleted else 'NO'}"
    )

    # Thêm dòng "Nộp thành công bao nhiêu link" dựa vào totalResults (nếu có)
    if system_key == "qq" and total_results_links is not None:
        msg += f"\nNộp thành công: {_fmt_num(total_results_links)} link (totalResults)."

    # Gộp thêm extra_info_lines (thông tin chi tiết /link, /paid, lỗi xoá file, ...)
    if extra_info_lines:
        msg += "\n" + "\n".join(extra_info_lines)

    return msg, mid, proxy, True, None

# ================== UI: Hàng đợi nhiều cặp ==================
class AccountRow:
    def __init__(self, parent, idx, on_remove):
        self.frame = tk.Frame(parent)
        self.idx = idx
        self.on_remove = on_remove
        self.email = tk.StringVar()
        self.pwd = tk.StringVar()
        self.filepath = tk.StringVar()
        self.mission = tk.StringVar()

        tk.Label(self.frame, text=f"{idx:02d}").grid(row=0, column=0, padx=3)
        tk.Entry(self.frame, textvariable=self.email,    width=30, state="readonly").grid(row=0, column=1, padx=3)
        tk.Entry(self.frame, textvariable=self.pwd,      width=22, state="readonly").grid(row=0, column=2, padx=3)
        tk.Entry(self.frame, textvariable=self.filepath, width=38, state="readonly").grid(row=0, column=3, padx=3)
        tk.Entry(self.frame, textvariable=self.mission,  width=24, state="readonly").grid(row=0, column=4, padx=3)
        tk.Button(self.frame, text="Xóa", command=self.remove).grid(row=0, column=5, padx=3)

    def remove(self):
        self.on_remove(self)
    def grid(self, **kwargs):
        self.frame.grid(**kwargs)
    def destroy(self):
        self.frame.destroy()

class UploadTab:
    def __init__(self, root: tk.Tk, parent: tk.Widget):
        self.root = root
        self.parent = parent
        self.frame = tk.Frame(parent)
        self.rows: List[AccountRow] = []
        self.stop_flag = False
        self.log_lock = threading.Lock()

        self.build()

    def build(self):
        r = 0
        # Chọn hệ thống
        tk.Label(self.frame, text="Chọn hệ thống:").grid(row=r, column=0, sticky="e")
        self.sys = tk.StringVar(value="tf")
        fr_sys = tk.Frame(self.frame); fr_sys.grid(row=r, column=1, columnspan=6, sticky="w")
        tk.Radiobutton(fr_sys, text="Traffic90 (tf)",    variable=self.sys, value="tf").pack(side="left")
        tk.Radiobutton(fr_sys, text="QQ88 (qq)",         variable=self.sys, value="qq").pack(side="left")
        r += 1

        # Delay RANDOM (phút)
        tk.Label(self.frame, text="Delay random (phút):").grid(row=r, column=0, sticky="e", padx=(0,6))
        fr_delay = tk.Frame(self.frame); fr_delay.grid(row=r, column=1, columnspan=6, sticky="w")
        self.delay_from_min = tk.StringVar(value="0")
        self.delay_to_min   = tk.StringVar(value="0")
        vcmd = (self.frame.register(self._val_delay), "%P")
        tk.Entry(fr_delay, textvariable=self.delay_from_min, width=6,
                 validate="key", validatecommand=vcmd).pack(side="left", padx=(0,4))
        tk.Label(fr_delay, text="→").pack(side="left")
        tk.Entry(fr_delay, textvariable=self.delay_to_min, width=6,
                 validate="key", validatecommand=vcmd).pack(side="left", padx=(4,8))
        tk.Label(fr_delay, text="phút (0 = không nghỉ sau khi đã login)").pack(side="left")
        r += 1

        # Số luồng song song
        tk.Label(self.frame, text="Số luồng song song:").grid(row=r, column=0, sticky="e", padx=(0,6))
        self.num_workers_var = tk.StringVar(value="1")  # mặc định 1
        tk.Entry(self.frame, textvariable=self.num_workers_var, width=6).grid(row=r, column=1, sticky="w")
        r += 1

        # ==== Cấu hình Proxy ====
        proxy_fr = tk.LabelFrame(self.frame, text="Cấu hình Proxy", padx=8, pady=6)
        proxy_fr.grid(row=r, column=0, columnspan=7, sticky="we", padx=5, pady=6)

        # Chỉ dùng ThueCloud mặc định - không cho chọn
        tk.Label(proxy_fr, text="Proxy: ThueCloud (mặc định)").pack(anchor="w")
        tk.Label(proxy_fr, text=f"IP: {PROXY_HOST}:{PROXY_PORT}", fg="blue").pack(anchor="w")
        tk.Label(proxy_fr, text="Đổi IP sau mỗi lần up").pack(anchor="w")

        # Nút đổi IP thủ công + countdown lớn
        proxy_btn_fr = tk.Frame(proxy_fr)
        proxy_btn_fr.pack(fill="x", pady=4)
        tk.Button(proxy_btn_fr, text="Đổi IP Ngay", command=self.change_ip_and_continue).pack(side="left", padx=4)
        self.lbl_proxy_status = tk.Label(proxy_btn_fr, text="", fg="blue")
        self.lbl_proxy_status.pack(side="left", padx=10)
        # Label đếm ngược to, nằm ngay trong khung proxy
        self.lbl_countdown = tk.Label(proxy_fr, text="", font=("Arial", 18, "bold"), fg="orange", anchor="w")
        self.lbl_countdown.pack(anchor="w", pady=(4, 0))

        r += 1

        # Bulk input
        tk.Label(self.frame, text="Dán danh sách (mỗi dòng: email|password|đường_dẫn_file.xlsx [|missionId tùy chọn])", font=("Arial",10,"bold"))\
            .grid(row=r, column=0, columnspan=7, sticky="w", padx=5, pady=(8,2))
        r += 1
        self.txt_bulk = tk.Text(self.frame, height=7, width=120)
        self.txt_bulk.grid(row=r, column=0, columnspan=7, padx=5, pady=(0,6), sticky="we")
        r += 1
        btn_bulk = tk.Frame(self.frame); btn_bulk.grid(row=r, column=0, columnspan=7, sticky="w", padx=5, pady=(0,8))
        tk.Button(btn_bulk, text="Tạo hàng từ danh sách", command=self.build_rows_from_bulk).pack(side="left")
        tk.Button(btn_bulk, text="Xóa tất cả hàng", command=self.clear_all_rows).pack(side="left", padx=6)
        self.bulk_status = tk.StringVar(value="Chưa tạo hàng.")
        tk.Label(btn_bulk, textvariable=self.bulk_status, fg="blue").pack(side="left", padx=10)
        r += 1

        # Header
        header = tk.Frame(self.frame); header.grid(row=r, column=0, columnspan=7, sticky="w", pady=(8,2))
        tk.Label(header, text="#", width=3).grid(row=0, column=0)
        tk.Label(header, text="Email", width=30).grid(row=0, column=1)
        tk.Label(header, text="Password", width=22).grid(row=0, column=2)
        tk.Label(header, text="File Excel", width=38).grid(row=0, column=3)
        tk.Label(header, text="Mission ID", width=24).grid(row=0, column=4)
        r += 1

        # Vùng cuộn
        container = tk.Frame(self.frame); container.grid(row=r, column=0, columnspan=7, sticky="nsew")
        self.frame.rowconfigure(r, weight=1)
        self.frame.columnconfigure(1, weight=1)
        self.canvas = tk.Canvas(container, height=260)
        self.scrollbar = ttk.Scrollbar(container, orient="vertical", command=self.canvas.yview)
        self.scrollable_frame = tk.Frame(self.canvas)
        self.scrollable_frame.bind("<Configure>", lambda e: self.canvas.configure(scrollregion=self.canvas.bbox("all")))
        self.canvas.create_window((0, 0), window=self.scrollable_frame, anchor="nw")
        self.canvas.configure(yscrollcommand=self.scrollbar.set)
        self.canvas.pack(side="left", fill="both", expand=True)
        self.scrollbar.pack(side="right", fill="y")
        r += 1

        # Nút chạy + log
        btn_fr = tk.Frame(self.frame); btn_fr.grid(row=r, column=0, columnspan=7, pady=8, sticky="w")
        self.btn_run = tk.Button(btn_fr, text="Chạy hàng đợi", command=self.start_queue)
        self.btn_run.pack(side="left", padx=4)
        self.btn_stop = tk.Button(btn_fr, text="Dừng sau cặp hiện tại", command=self.request_stop, state="disabled")
        self.btn_stop.pack(side="left", padx=4)
        tk.Button(btn_fr, text="Làm sạch log", command=self.clear_log).pack(side="left", padx=4)
        r += 1

        tk.Label(self.frame, text="Kết quả:", font=("Arial",10,"bold")).grid(row=r, column=0, columnspan=7, sticky="w", padx=5)
        r += 1
        self.txt_log = tk.Text(self.frame, height=14, width=120, state="disabled", wrap="word")
        self.txt_log.grid(row=r, column=0, columnspan=7, padx=5, pady=4)

        # Gắn frame vào parent
        self.frame.pack(fill="both", expand=True)

    def _val_delay(self, s: str):
        return (s == "") or (re.match(r"^\d*(\.\d*)?$", s) is not None)

    # ======= Change IP =======
    def change_ip_and_continue(self):
        """Đổi IP ngay (thủ công)."""
        # Kiểm tra nếu đang chạy thì không làm gì
        if self.btn_run["state"] == "disabled":
            messagebox.showwarning("Đang chạy", "Hàng đợi đang chạy, không thể đổi IP ngay bây giờ.")
            return

        # Gọi hàm đổi IP
        self.append_log("🔄 Bắt đầu đổi IP...")
        success, msg, _ = change_ip_thuecloud()
        self.append_log(f"[ThueCloud] {msg}")

        if success:
            self.append_log("✅ Đổi IP thành công! Bạn có thể tiếp tục chạy hàng đợi.")
        else:
            self.append_log("❌ Đổi IP thất bại. Vẫn có thể tiếp tục chạy với IP hiện tại.")

    # ======= Bulk helpers =======
    def parse_bulk_lines(self):
        raw = self.txt_bulk.get("1.0", tk.END).strip()
        lines = [ln.strip() for ln in raw.splitlines() if ln.strip()]
        parsed, bad = [], 0
        for ln in lines:
            parts = ln.split("|")
            if len(parts) < 3:
                bad += 1
                continue
            email = parts[0].strip()
            pwd   = str(parts[1].strip())   # đảm bảo luôn là string
            fpath = parts[2].strip()
            mission = parts[3].strip() if len(parts) >= 4 else ""
            if not (email and pwd and fpath):
                bad += 1
                continue
            parsed.append((email, pwd, fpath, mission))
        return parsed, bad

    def build_rows_from_bulk(self):
        parsed, bad = self.parse_bulk_lines()
        self.clear_all_rows(silent=True)

        # Lọc file tồn tại
        valid = []
        missing_files = 0
        for email, pwd, fpath, mission in parsed:
            if not os.path.exists(fpath):
                missing_files += 1
                self.append_log(f"⚠️ Bỏ qua: File không tồn tại → {fpath}")
                continue
            valid.append((email, pwd, fpath, mission))

        # Sắp xếp round-robin theo email ngay khi tạo
        sorted_accounts = self._round_robin_by_email(valid)

        for idx, (email, pwd, fpath, mission) in enumerate(sorted_accounts, start=1):
            row = AccountRow(self.scrollable_frame, idx, self.remove_row)
            row.email.set(email)
            row.pwd.set(pwd)
            row.filepath.set(fpath)
            row.mission.set(mission)
            row.grid(row=idx - 1, column=0, pady=2, sticky="w")
            self.rows.append(row)

        ok_rows = len(sorted_accounts)
        msg = f"Đã tạo {ok_rows} hàng (đã sắp xếp sole)."
        if bad:
            msg += f" Bỏ qua {bad} dòng sai định dạng."
        if missing_files:
            msg += f" Bỏ qua {missing_files} dòng file không tồn tại."
        self.bulk_status.set(msg)

    def clear_all_rows(self, silent=False):
        for r in self.rows:
            r.destroy()
        self.rows.clear()
        if not silent:
            self.bulk_status.set("Đã xóa tất cả hàng.")

    def remove_row(self, row_obj: AccountRow):
        row_obj.destroy()
        self.rows.remove(row_obj)
        for i, r in enumerate(self.rows, start=1):
            r.idx = i
            for w in r.frame.grid_slaves(row=0, column=0):
                if isinstance(w, tk.Label):
                    w.config(text=f"{i:02d}")

    # ======= Log helpers =======
    def clear_log(self):
        with self.log_lock:
            self.txt_log.config(state="normal")
            self.txt_log.delete("1.0", tk.END)
            self.txt_log.config(state="disabled")

    def append_log(self, text: str):
        with self.log_lock:
            self.txt_log.config(state="normal")
            self.txt_log.insert(tk.END, text + "\n")
            self.txt_log.see(tk.END)
            self.txt_log.config(state="disabled")
            try:
                self.root.update()
            except Exception:
                pass

    # ======= Stop flag =======
    def request_stop(self):
        self.stop_flag = True
        self.append_log("⏹ Đã nhận yêu cầu dừng. Sẽ dừng sau khi hoàn thành các cặp đang chạy.")
        self.lbl_countdown.config(text="")

    # ======= Countdown sleep =======
    def _countdown_sleep(self, seconds: float):
        """Sleep với cập nhật label đếm ngược tại chỗ: 10 → 9 → 8 → 7 ... mỗi giây."""
        remaining = int(seconds)
        while remaining > 0 and not self.stop_flag:
            self.lbl_countdown.config(text=f"⏳ {remaining}")
            time.sleep(1)
            remaining -= 1
        self.lbl_countdown.config(text="")

    # ======= Round-robin & Pre-login =======
    def _round_robin_by_email(self, accounts: List[Tuple[str, str, str, str]]) -> List[Tuple[str, str, str, str]]:
        """Sắp xếp accounts round-robin: không email nào liên tiếp, mỗi batch có thứ tự ngẫu nhiên."""
        buckets: Dict[str, List[Tuple[str, str, str, str]]] = {}
        for acc in accounts:
            buckets.setdefault(acc[0], []).append(acc)

        result: List[Tuple[str, str, str, str]] = []
        indices = {e: 0 for e in buckets}
        emails = list(buckets.keys())

        # Xáo trộn thứ tự email để mỗi batch có thứ tự ngẫu nhiên
        random.shuffle(emails)

        while len(result) < len(accounts):
            # Xáo trộn lại thứ tự email mỗi khi bắt đầu một batch mới
            # (khi tất cả các email đã được duyệt qua đủ số lần)
            if all(indices[e] >= len(buckets[e]) for e in emails):
                break
            # Kiểm tra nếu batch hiện tại đã duyệt hết tất cả email
            emails_in_batch = [e for e in emails if indices[e] < len(buckets[e])]
            if not emails_in_batch:
                break
            # Xáo trộn thứ tự email trong batch
            random.shuffle(emails_in_batch)
            for email in emails_in_batch:
                idx = indices[email]
                if idx < len(buckets[email]):
                    result.append(buckets[email][idx])
                    indices[email] += 1
        return result

    def _pre_login_all(self, accounts: List[Tuple[str, str, str, str]], system: str) -> Dict[str, dict]:
        """Login tất cả email duy nhất, lấy token + proxy + session. Trả về {email: {...}}."""
        # Lưu trữ riêng biệt: {email: {"email": ..., "pwd": ...}}
        email_creds: Dict[str, Dict[str, str]] = {}
        for acc_email, acc_pwd, _, _ in accounts:
            if acc_email not in email_creds:
                email_creds[acc_email] = {"email": acc_email, "pwd": acc_pwd}

        results: Dict[str, dict] = {}
        emails = list(email_creds.keys())
        for i, acc_email in enumerate(emails):
            cred = email_creds[acc_email]
            login_email = cred["email"]
            login_pwd   = cred["pwd"]
            self.append_log(f"🔐 Pre-login: {login_email} ...")
            session, proxy, proxy_location = get_session_with_proxy(change_ip=True)
            if not session or not proxy:
                self.append_log(f"  ❌ Không lấy được proxy.")
                results[login_email] = None
                continue

            token_login, uid, _, login_err = login_and_get_token(login_email, login_pwd, session, system)
            if not token_login:
                self.append_log(f"  ❌ Login thất bại ({login_err}).")
                results[login_email] = None
                continue

            cfg = SYSTEMS[system]
            precheck_no_timeout(session, cfg, token_login)

            results[login_email] = {
                "token": token_login,
                "uid": uid,
                "proxy": proxy,
                "proxy_location": proxy_location,
                "session": session,
                "cfg": cfg,
            }
            self.append_log(f"  ✅ OK | proxy={proxy}")

            # Sleep 18s giữa các lần login (không sleep sau login cuối)
            if i < len(emails) - 1:
                print(f"[PRE-LOGIN] Sleep 18s trước login tiếp theo...")
                time.sleep(18)

        return results

    # ======= Run queue =======
    def collect_rows(self):
        items = []
        for r in self.rows:
            email = r.email.get().strip()
            pwd = r.pwd.get().strip()
            fpx = r.filepath.get().strip()
            mid = r.mission.get().strip()
            if email and pwd and fpx:
                items.append((email, str(pwd), fpx, mid))
        return items

    def start_queue(self):
        system = self.sys.get()
        accounts = self.collect_rows()
        if not accounts:
            messagebox.showerror(
                "Thiếu thông tin",
                "Cần ít nhất 1 hàng đầy đủ: email|password|file (missionId để trống = tự chọn random sau khi login).",
            )
            return

        raw_from = self.delay_from_min.get().strip()
        raw_to   = self.delay_to_min.get().strip()

        def _to_float(s, default=0.0):
            if s == "" or s == ".":
                return default
            s2 = s
            if s2.startswith("."):
                s2 = "0" + s2
            try:
                return float(s2)
            except ValueError:
                return default

        delay_from_min = _to_float(raw_from, 0.0)
        delay_to_min   = _to_float(raw_to, 0.0)

        if delay_from_min > delay_to_min:
            delay_from_min, delay_to_min = delay_to_min, delay_from_min
            raw_from, raw_to = str(delay_from_min), str(delay_to_min)

        raw_workers = self.num_workers_var.get().strip()
        try:
            num_workers = int(raw_workers)
        except ValueError:
            num_workers = 1
        if num_workers < 1:
            num_workers = 1
        if num_workers > len(accounts):
            num_workers = len(accounts)

        self.stop_flag = False
        self.btn_run["state"] = "disabled"
        self.btn_stop["state"] = "normal"
        self.clear_log()
        threading.Thread(
            target=self.run_queue,
            args=(accounts, system, delay_from_min, delay_to_min, raw_from, raw_to, num_workers),
            daemon=True
        ).start()

    def run_queue(self, accounts, system, delay_from_min, delay_to_min, raw_from, raw_to, num_workers: int):
        # 1) Sắp xếp round-robin: không email nào chạy liên tiếp
        sorted_accounts = self._round_robin_by_email(accounts)
        jobs = list(enumerate(sorted_accounts, start=1))
        total = len(jobs)
        if total == 0:
            self.append_log("Không có hàng hợp lệ để chạy.")
            self.btn_run["state"] = "normal"
            self.btn_stop["state"] = "disabled"
            return

        # 2) Pre-login tất cả email duy nhất (1 IP / 1 email)
        self.append_log("━━━ PRE-LOGIN TẤT CẢ EMAIL ━━━")
        login_cache = self._pre_login_all(accounts, system)
        valid_count = sum(1 for v in login_cache.values() if v is not None)
        self.append_log(f"━━━ Pre-login: {valid_count}/{len(login_cache)} email OK ━━━\n")

        # Lọc bỏ jobs có email không login được
        valid_jobs = [(idx, acc) for idx, acc in jobs if login_cache.get(acc[0]) is not None]
        if not valid_jobs:
            self.append_log("Không có email nào login được. Dừng.")
            self.btn_run["state"] = "normal"
            self.btn_stop["state"] = "disabled"
            return

        job_lock = threading.Lock()
        idx_state = {"i": 0}

        def worker(worker_id: int, start_delay: float):
            if start_delay > 0:
                time.sleep(start_delay)

            while True:
                with job_lock:
                    if self.stop_flag:
                        return
                    if idx_state["i"] >= len(valid_jobs):
                        return
                    idx, (email, pwd, file_path, mission_id) = valid_jobs[idx_state["i"]]
                    idx_state["i"] += 1

                cached = login_cache[email]
                token_login = cached["token"]
                proxy = cached["proxy"]

                mission_log = mission_id if mission_id.strip() else "(tự động random)"
                self.append_log(f"=== [{idx}/{total}] {email} | mission={mission_log} | proxy={proxy} ===")

                if not os.path.exists(file_path):
                    self.append_log(f"⚠️ File không tồn tại: {file_path}. Bỏ qua.")
                    self.append_log(f"--- Hoàn tất [{idx}/{total}] ---")
                    continue

                cookie, token = "1", "1"

                try:
                    msg, mid, used_proxy, success_flag, err_type = upload_links_per_row(
                        email, pwd, mission_id, file_path, system, cookie, token,
                        prev_proxy=proxy,
                        cached_login=(token_login, cached["uid"], proxy),
                        login_cache_dict=None
                    )

                    self.append_log(msg)

                    if not success_flag:
                        if err_type == "wrong_password":
                            self.append_log("↩️ Không thành công do sai mật khẩu")
                        else:
                            self.append_log("↩️ Không thành công.")

                    self.append_log(f"--- Hoàn tất [{idx}/{total}] ---")

                    if (delay_from_min > 0 or delay_to_min > 0):
                        with job_lock:
                            has_more = (idx_state["i"] < len(valid_jobs))
                        if has_more and not self.stop_flag:
                            chosen_min = random.uniform(delay_from_min, delay_to_min)
                            chosen_sec = chosen_min * 60.0
                            self.append_log(
                                f"⏳ Nghỉ {_fmt_num(chosen_sec)}s (~{_fmt_num(chosen_min)} phút) "
                                f"trong khoảng [{_fmt_num(raw_from)} → {_fmt_num(raw_to)}] phút...\n"
                            )
                            self._countdown_sleep(chosen_sec)
                        elif self.stop_flag:
                            self.append_log("⏹ Đã yêu cầu dừng, bỏ qua thời gian nghỉ.")
                except Exception as e:
                    self.append_log("↩️ Lỗi không mong muốn.")
                    self.append_log(f"❌ Lỗi ở cặp {email}: {e}\n")

        offsets = []
        for i in range(num_workers):
            if i == 0:
                offsets.append(0.0)
            else:
                offsets.append(random.uniform(15.0, 20.0))

        threads = []
        for i in range(num_workers):
            t = threading.Thread(target=worker, args=(i + 1, offsets[i]), daemon=True)
            threads.append(t)
            t.start()

        for t in threads:
            t.join()

        if self.stop_flag and idx_state["i"] < len(valid_jobs):
            self.append_log("⏹ Hàng đợi đã dừng theo yêu cầu.")
        else:
            self.append_log("🎉 Hàng đợi đã xử lý xong.")

        self.btn_run["state"] = "normal"
        self.btn_stop["state"] = "disabled"

# ----------------- attach(app) -----------------
def attach(app, tab_title: str = "UP Links"):
    """
    Gắn tab vào app.tab_control (FBToolApp phải có .tab_control và .root).
    Chỉ 1 tab lớn, không tạo Notebook con.
    """
    outer = ttk.Frame(app.tab_control)
    app.tab_control.add(outer, text=tab_title)

    upload_tab = UploadTab(app.root, outer)

    return upload_tab
