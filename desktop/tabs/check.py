# check.py — Tab "Phân loại link FB" gắn vào Notebook của FBToolApp trong mainnew
import re
import json
import time
import unicodedata
import requests
import threading
from datetime import datetime, timezone
from concurrent.futures import ThreadPoolExecutor, as_completed
import tkinter as tk
from tkinter import ttk, messagebox
from tkinter.scrolledtext import ScrolledText
from urllib.parse import urlparse, parse_qs

# =========================
# CẤU HÌNH CHUNG
# =========================
GROUP_SIZE = 50           # sau mỗi 50 link nếu toàn fail thì đổi proxy
BATCH_SIZE = 200          # xử lý theo lô 200 link
RETRY_ROUNDS = 5          # retry tối đa 5 vòng cho các link chưa chắc là Page VN
PRECHECK_RETRIES = 2      # kiểm tra comment_id >2 lặp lại 2 lần trước khi cho qua

# HEADER để lấy creation_time
RAW_COOKIE = "; "  # (tùy chọn) điền cookie FB hợp lệ nếu cần
CREATION_HEADERS = {
    "accept": ("text/html,application/xhtml+xml,application/xml;q=0.9,"
               "image/avif,image/webp,image/apng,*/*;q=0.8,"
               "application/signed-exchange;v=b3;q=0.7"),
    "accept-language": "vi,vi-VN;q=0.9,fr-FR;q=0.8,fr;q=0.7,en-US;q=0.6,en;q=0.5",
    "cache-control": "max-age=0",
    "dpr": "1.125",
    "priority": "u=0, i",
    "sec-ch-prefers-color-scheme": "dark",
    "sec-ch-ua": '"Google Chrome";v="141", "Not?A_Brand";v="8", "Chromium";v="141"',
    "sec-ch-ua-full-version-list": (
        '"Google Chrome";v="141.0.7390.108", '
        '"Not?A_Brand";v="8.0.0.0", '
        '"Chromium";v="141.0.7390.108"'
    ),
    "sec-ch-ua-mobile": "?0",
    "sec-ch-ua-model": '""',
    "sec-ch-ua-platform": '"Windows"',
    "sec-ch-ua-platform-version": '"15.0.0"',
    "sec-fetch-dest": "document",
    "sec-fetch-mode": "navigate",
    "sec-fetch-site": "none",
    "sec-fetch-user": "?1",
    "upgrade-insecure-requests": "1",
    "user-agent": ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                   "AppleWebKit/537.36 (KHTML, like Gecko) "
                   "Chrome/141.0.0.0 Safari/537.36"),
    "cookie": RAW_COOKIE,
}

# HEADER / COOKIE để lấy UID & check Page Việt Nam
HEADERS_LINK = {
    "accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,image/apng,*/*;q=0.8,application/signed-exchange;v=b3;q=0.7",
    "accept-encoding": "gzip, deflate, br, zstd",
    "accept-language": "vi,vi-VN;q=0.9,fr-FR;q=0.8,fr;q=0.7,en-US;q=0.6,en;q=0.5",
    "cache-control": "max-age=0",
    "dpr": "0.9",
    "priority": "u=0, i",
    "sec-ch-prefers-color-scheme": "dark",
    "sec-ch-ua": '"Google Chrome";v="141", "Not?A_Brand";v="8", "Chromium";v="141"',
    "sec-ch-ua-full-version-list": '"Google Chrome";v="141.0.7390.108", "Not?A_Brand";v="8.0.0.0", "Chromium";v="141.0.7390.108"',
    "sec-ch-ua-mobile": "?0",
    "sec-ch-ua-model": '""',
    "sec-ch-ua-platform": '"Windows"',
    "sec-ch-ua-platform-version": '"15.0.0"',
    "sec-fetch-dest": "document",
    "sec-fetch-mode": "navigate",
    "sec-fetch-site": "same-origin",
    "sec-fetch-user": "?1",
    "upgrade-insecure-requests": "1",
    "user-agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/141.0.0.0 Safari/537.36",
    "viewport-width": "1664",
}
COOKIES = {
    "sb": "",
    # "c_user": "1000xxxxxxxxxxxxx",  # fallback nếu muốn
}

PATTERN_UID_IN_HTML = re.compile(
    r'(?:\\+)"qeid"(?:\\+)?:\\*"?(\d{5,})"|\"qeid\"\s*:\s*\"(\d{5,})\"|\"userID\"\s*:\s*\"(\d{5,})\"'
)
RESERVED_FIRST_SEGMENTS = {
    "share", "shares", "permalink.php", "story.php", "photo.php",
    "watch", "reel", "reels", "groups", "people", "events",
    "marketplace", "plugins"
}

# proxy keys (điền key thật của bạn)
PROXY_KEYS = [
    "",
    "",
    "",
    "",
    "",
    "",
    "",
    "",
]
REGION = "random"
MAX_PROXY_RETRY = 3
PROXY_WAIT_SECONDS = 5

# =========================
# PROXY MANAGER
# =========================
class ProxyManager:
    def __init__(self, keys, region="random", max_retry=3, sleep_seconds=5):
        self.keys = keys
        self.region = region
        self.idx = 0
        self.max_retry = max_retry
        self.sleep_seconds = sleep_seconds

    def _try_get_new_proxy_for_key(self, key: str):
        url = "https://api.kiotproxy.com/api/v1/proxies/new"
        params = {"key": key, "region": self.region}
        try:
            r = requests.get(url, params=params, timeout=15)
        except Exception:
            return None
        if r.status_code != 200:
            return None
        try:
            js = r.json()
        except Exception:
            return None
        if js.get("success") and "data" in js and "http" in js["data"]:
            return js["data"]["http"]
        return None

    def _try_get_current_proxy_for_key(self, key: str):
        url = "https://api.kiotproxy.com/api/v1/proxies/current"
        params = {"key": key}
        try:
            r = requests.get(url, params=params, timeout=15)
        except Exception:
            return None
        if r.status_code != 200:
            return None
        try:
            js = r.json()
        except Exception:
            return None
        if js.get("success") and "data" in js and "http" in js["data"]:
            return js["data"]["http"]
        return None

    def _attempt_once(self):
        n_keys = len(self.keys)

        # /proxies/new
        tried = 0
        while tried < n_keys:
            key = self.keys[self.idx]
            proxy_addr = self._try_get_new_proxy_for_key(key)
            if proxy_addr:
                ip_port = proxy_addr.strip()
                return {"http": f"http://{ip_port}", "https": f"http://{ip_port}"}
            self.idx = (self.idx + 1) % n_keys
            tried += 1

        # /proxies/current
        tried = 0
        while tried < n_keys:
            key = self.keys[self.idx]
            proxy_addr = self._try_get_current_proxy_for_key(key)
            if proxy_addr:
                ip_port = proxy_addr.strip()
                return {"http": f"http://{ip_port}", "https": f"http://{ip_port}"}
            self.idx = (self.idx + 1) % n_keys
            tried += 1

        return None

    def get_proxy_for_batch(self):
        for _ in range(self.max_retry):
            proxies = self._attempt_once()
            if proxies is not None:
                return proxies
            time.sleep(self.sleep_seconds)
        return None  # chịu, không proxy

proxy_manager = ProxyManager(
    PROXY_KEYS, REGION, max_retry=MAX_PROXY_RETRY, sleep_seconds=PROXY_WAIT_SECONDS
)

# =========================
# CÁC HÀM XỬ LÝ CHÍNH (KHÔNG DÍNH UI)
# =========================
def extract_comment_id(url: str) -> str | None:
    try:
        q = parse_qs(urlparse(url).query)
        return q.get('comment_id', [None])[0]
    except Exception:
        return None

def count_comment_occurrences(url: str, cid: str, timeout: int = 15) -> int | None:
    try:
        r = requests.get(url, timeout=timeout)
        return r.text.count(cid)
    except Exception:
        return None

def prefilter_links_comment_gt2(links: list[str], retries: int, max_workers: int, progress_callback):
    work_links = [u for u in links if u.strip()]
    total_jobs = len(work_links)
    keep_links = []
    done = 0

    def check_twice(u: str) -> bool:
        if '/groups/' in u or '/reel/' in u:
            return False
        cid = extract_comment_id(u)
        if not cid:
            return False
        ok = True
        for _ in range(retries):
            cnt = count_comment_occurrences(u, cid)
            if cnt is None or cnt <= 2:
                ok = False
            time.sleep(0.5)
        return ok

    if total_jobs == 0:
        progress_callback(33.3333, "Bước 1/3: Không có link để lọc (>2)")
        return keep_links

    with ThreadPoolExecutor(max_workers=max_workers) as ex:
        future_map = {ex.submit(check_twice, u): u for u in work_links}
        for fut in as_completed(future_map):
            u = future_map[fut]
            try:
                res = fut.result()
            except Exception:
                res = False
            if res:
                keep_links.append(u)
            done += 1
            pct = (done / total_jobs) * 33.3333
            progress_callback(pct, f"Bước 1/3: Lọc link có comment_id > 2 (2 lần) ({done}/{total_jobs})")

    progress_callback(33.3333, f"Bước 1/3: Xong lọc (>2): {len(keep_links)}/{total_jobs}")
    return keep_links

def fetch_creation_time_from_url(url: str) -> int | None:
    try:
        r = requests.get(url, headers=CREATION_HEADERS, timeout=30)
    except Exception:
        return None
    if r.status_code != 200:
        return None
    html_text = r.text
    m = re.search(r'"creation_time"\s*:\s*(\d+)', html_text)
    if not m:
        return None
    try:
        return int(m.group(1))
    except Exception:
        return None

def normalize_timestamp_from_line(line: str) -> tuple[int | None, str]:
    line_strip = line.strip()
    display_link = line_strip

    if not line_strip:
        return (None, display_link)

    if "facebook.com" in line_strip:
        ts = fetch_creation_time_from_url(line_strip)
        if ts is not None:
            return (ts, line_strip)
        m = re.search(r'(\d{9,})', line_strip)
        if m:
            try:
                return (int(m.group(1)), line_strip)
            except Exception:
                return (None, line_strip)
        return (None, line_strip)

    m = re.search(r'(\d{9,})', line_strip)
    if m:
        try:
            return (int(m.group(1)), display_link)
        except Exception:
            return (None, display_link)

    return (None, display_link)

def age_worker(line: str, now_local, local_tz):
    line_strip = line.strip()
    if not line_strip:
        return None
    ts, disp_link = normalize_timestamp_from_line(line_strip)
    if ts is None:
        return {"age_group": "recent", "link": disp_link}
    dt_local = datetime.fromtimestamp(ts, tz=timezone.utc).astimezone(local_tz)
    age_days = (now_local - dt_local).days
    if age_days > 30:
        return {"age_group": "old", "link": disp_link}
    else:
        return {"age_group": "recent", "link": disp_link}

def classify_age_for_all_lines(lines: list[str], progress_callback_step1, max_workers: int):
    now_local = datetime.now().astimezone()
    local_tz = now_local.tzinfo

    work_lines = [ln for ln in lines if ln.strip() != ""]
    total_jobs = len(work_lines)
    if total_jobs == 0:
        progress_callback_step1(50.0, "Bước 2/3: Không có dòng hợp lệ")
        return [], []

    old_links = []
    recent_links_raw = []
    done_jobs = 0

    with ThreadPoolExecutor(max_workers=max_workers) as executor:
        future_map = {executor.submit(age_worker, line, now_local, local_tz): line for line in work_lines}
        for fut in as_completed(future_map):
            try:
                result = fut.result()
            except Exception:
                result = None

            if result:
                if result["age_group"] == "old":
                    old_links.append(result["link"])
                else:
                    recent_links_raw.append(result["link"])

            done_jobs += 1
            pct = (done_jobs / total_jobs) * 50.0  # 0 -> 50
            progress_callback_step1(pct, f"Bước 2/3: Đang quét tuổi bài ({done_jobs}/{total_jobs})")

    progress_callback_step1(50.0, f"Bước 2/3: Xong phân loại tuổi bài (≤30 ngày: {len(recent_links_raw)} | >30 ngày: {len(old_links)})")
    return old_links, recent_links_raw

class FBChecker:
    def __init__(self):
        self.header_get = {
            "accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,image/apng,*/*;q=0.8",
            "accept-language": "en-US,en;q=0.9",
            "cache-control": "max-age=0",
            "referer": "https://www.facebook.com/",
            "sec-ch-ua": '"Google Chrome";v="137", "Chromium";v="137", "Not.A/Brand";v="24"',
            "sec-ch-ua-full-version-list": '"Google Chrome";v="137.0.7151.120", "Chromium";v="137.0.7151.120", "Not.A/Brand";v="24.0.0.0"',
            "sec-ch-ua-mobile": "?0",
            "sec-ch-ua-platform": '"Windows"',
            "sec-ch-ua-platform-version": '"10.0.0"',
            "sec-fetch-dest": "document",
            "sec-fetch-mode": "navigate",
            "sec-fetch-site": "none",
            "sec-fetch-user": "?1",
            "upgrade-insecure-requests": "1",
            "user-agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/137.0.0.0 Safari/537.36"
        }
        self.header_post = {
            "accept": "*/*",
            "accept-language": "en-US,en;q=0.9",
            "content-type": "application/x-www-form-urlencoded",
            "origin": "https://www.facebook.com",
            "referer": "https://www.facebook.com/",
            "sec-ch-ua": '"Google Chrome";v="137", "Chromium";v="137", "Not.A/Brand";v="24"',
            "sec-ch-ua-full-version-list": '"Google Chrome";v="137.0.7151.120", "Chromium";v="137.0.7151.120", "Not.A/Brand";v="24.0.0.0"',
            "sec-ch-ua-mobile": "?0",
            "sec-ch-ua-platform": '"Windows"',
            "sec-ch-ua-platform-version": '"10.0.0"',
            "sec-fetch-dest": "empty",
            "sec-fetch-mode": "cors",
            "sec-fetch-site": "same-origin",
            "pragma": "no-cache",
            "user-agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/137.0.0.0 Safari/537.36"
        }

    def extract_uid_from_link(self, link: str, session_proxies: dict | None) -> str:
        try:
            resp = requests.get(
                link, headers=HEADERS_LINK, cookies=COOKIES, timeout=30,
                allow_redirects=True, proxies=session_proxies
            )
        except Exception:
            return ""
        if resp.status_code != 200:
            return ""

        html = resp.text
        matches = PATTERN_UID_IN_HTML.findall(html)
        uid = ""
        for tup in matches:
            for val in tup:
                if val:
                    uid = val
                    break
            if uid:
                break
        if not uid:
            fallback = COOKIES.get("c_user", "").strip()
            if fallback:
                uid = fallback
        return uid

    def check_page_or_profile(self, uid_or_username: str, session_proxies: dict | None):
        if uid_or_username.isdigit():
            first_url = f"https://www.facebook.com/{uid_or_username}"
        else:
            if uid_or_username.startswith(("http://", "https://")):
                first_url = uid_or_username
            else:
                first_url = f"https://www.facebook.com/{uid_or_username}"

        try:
            resp = requests.get(first_url, headers=self.header_get,
                                allow_redirects=True, timeout=30, proxies=session_proxies)
        except Exception:
            return {"type": "Acc die", "country": "N/a"}
        if resp.status_code != 200:
            return {"type": "Acc die", "country": "N/a"}

        html = resp.text
        try:
            page_id = html.split('"associated_page_id":"')[1].split('"')[0]
            _ = html.split('"text":"Page ')[1]  # raise nếu không phải Page

            try:
                data = requests.post(
                    "https://www.facebook.com/api/graphql/",
                    data={
                        "av": "0", "__user": "0", "jazoest": "0", "lsd": "0",
                        "doc_id": "24390241547313302",
                        "fb_api_caller_class": "RelayModern",
                        "fb_api_req_friendly_name": "ProfileTransparencyDialogQuery",
                        "__dyn": "",
                        "variables": json.dumps({"pageID": f"{page_id}", "scale": 1}),
                        "server_timestamps": True
                    },
                    headers=self.header_post, timeout=30, proxies=session_proxies
                ).json()
            except Exception:
                data = {}

            try:
                country = data["data"]["page"]["pages_transparency_info"]["admin_locations"]["admin_country_counts"][0]["country"]["iso_name"]
            except Exception:
                country = "N/a"

            return {"type": "Page", "country": country}
        except Exception:
            return {"type": "Non Page", "country": "N/a"}

checker = FBChecker()

def is_country_vietnam(country: str) -> bool:
    if not country:
        return False
    norm = unicodedata.normalize('NFD', country)
    norm = ''.join(ch for ch in norm if unicodedata.category(ch) != 'Mn')
    norm = norm.lower().replace(" ", "")
    return "vietnam" in norm

def guess_uid_from_input(link: str) -> str:
    raw = link.strip()
    if raw.isdigit():
        return raw
    m = re.search(r"[?&]id=(\d{5,})", raw)
    if m:
        return m.group(1)
    m = re.search(r"facebook\.com/(\d{5,})", raw)
    if m:
        return m.group(1)
    m = re.search(r"facebook\.com/([A-Za-z0-9.\-_]+)", raw)
    if m:
        seg = m.group(1)
        if seg.lower() not in RESERVED_FIRST_SEGMENTS:
            return seg
    return ""

def classify_result_with_proxy(original_link: str, session_proxies: dict | None):
    uid_or_username = guess_uid_from_input(original_link) or checker.extract_uid_from_link(original_link, session_proxies)
    if not uid_or_username:
        return ("not_vn", original_link)
    info = checker.check_page_or_profile(uid_or_username, session_proxies)
    if info["type"] == "Page" and is_country_vietnam(info["country"]):
        return ("page_vn", original_link)
    else:
        return ("not_vn", original_link)

def classify_links_parallel(links_chunk, session_proxies, max_workers: int):
    page_vn_list, pending_not_vn_list = [], []
    with ThreadPoolExecutor(max_workers=max_workers) as executor:
        future_map = {executor.submit(classify_result_with_proxy, link, session_proxies): link for link in links_chunk}
        for fut in as_completed(future_map):
            try:
                category, link_val = fut.result()
            except Exception:
                category, link_val = "not_vn", future_map[fut]
            if category == "page_vn":
                page_vn_list.append(link_val)
            else:
                pending_not_vn_list.append(link_val)
    return page_vn_list, pending_not_vn_list

def process_links_dynamic_proxy_collect(links_list, max_workers: int):
    collected_page_vn, pending_all = [], []
    proxy_for_group = proxy_manager.get_proxy_for_batch()
    for start in range(0, len(links_list), GROUP_SIZE):
        subchunk = links_list[start:start + GROUP_SIZE]
        page_vn_list, pending_list = classify_links_parallel(subchunk, proxy_for_group, max_workers)
        collected_page_vn.extend(page_vn_list)
        pending_all.extend(pending_list)
        if len(subchunk) >= GROUP_SIZE and len(page_vn_list) == 0:
            proxy_for_group = proxy_manager.get_proxy_for_batch()
    return collected_page_vn, pending_all

def classify_recent_links_with_progress(recent_links_raw, progress_callback, max_workers: int):
    recent_page_vn, recent_not_vn = [], []
    n = len(recent_links_raw)
    if n == 0:
        progress_callback(100.0, "Bước 3/3: Hoàn tất (không có link ≤30 ngày)")
        return recent_page_vn, recent_not_vn

    total_batches = (n + BATCH_SIZE - 1) // BATCH_SIZE
    for batch_index, start in enumerate(range(0, n, BATCH_SIZE)):
        batch_links = recent_links_raw[start:start + BATCH_SIZE]
        pending_list_all = batch_links[:]
        batch_found_page_vn = []
        for _ in range(RETRY_ROUNDS + 1):
            if not pending_list_all:
                break
            got_page_vn, pending_list_all = process_links_dynamic_proxy_collect(pending_list_all, max_workers)
            batch_found_page_vn.extend(got_page_vn)
        batch_not_vn = pending_list_all
        recent_page_vn.extend(batch_found_page_vn)
        recent_not_vn.extend(batch_not_vn)

        pct_after_batch = 50.0 + (batch_index + 1) / total_batches * 50.0
        progress_callback(pct_after_batch, f"Bước 3/3: Kiểm tra Page Việt Nam ({batch_index+1}/{total_batches} batch)")

    return recent_page_vn, recent_not_vn

# =========================
# LỚP TAB UI (TKINTER)
# =========================
class CheckTab:
    def __init__(self, notebook: ttk.Notebook, title: str = "Check Links"):
        self.notebook = notebook
        self.root = notebook.winfo_toplevel()

        # tạo tab
        self.tab = ttk.Frame(self.notebook)
        self.notebook.add(self.tab, text=title)

        # UI elements
        self._build_ui()

    # ---------- UI ----------
    def _build_ui(self):
        # Ô nhập link
        frame_input = ttk.LabelFrame(self.tab, text="Danh sách link")
        frame_input.pack(fill="both", expand=True, padx=10, pady=10)

        self.input_box = ScrolledText(frame_input, width=130, height=8, wrap="none")
        self.input_box.pack(fill="both", expand=True, padx=5, pady=5)

        # Điều khiển chạy + số luồng
        btn_frame = ttk.Frame(self.tab)
        btn_frame.pack(fill="x", padx=10, pady=(0, 10))

        self.workers_var = tk.IntVar(value=5)
        ttk.Label(btn_frame, text="Số luồng:").pack(side="left", padx=(0, 5))
        self.spin_workers = ttk.Spinbox(btn_frame, from_=1, to=50, textvariable=self.workers_var, width=5)
        self.spin_workers.pack(side="left", padx=(0, 15))

        # Các nút tích cấu hình pipeline
        self.chk_gt2_var = tk.BooleanVar(value=True)      # Lọc comment_id > 2 (mặc định BẬT)
        self.chk_age_var = tk.BooleanVar(value=True)      # Check tuổi ≤30 ngày
        self.chk_pagevn_var = tk.BooleanVar(value=True)   # Check Page Việt Nam

        self.chk_gt2 = ttk.Checkbutton(
            btn_frame, text="> 2 (comment_id)", variable=self.chk_gt2_var
        )
        self.chk_gt2.pack(side="left", padx=(0, 10))

        self.chk_age = ttk.Checkbutton(
            btn_frame, text="< 30 ngày", variable=self.chk_age_var
        )
        self.chk_age.pack(side="left", padx=(0, 10))

        self.chk_pagevn = ttk.Checkbutton(
            btn_frame, text="Page VN", variable=self.chk_pagevn_var
        )
        self.chk_pagevn.pack(side="left", padx=(0, 15))

        self.run_button = ttk.Button(btn_frame, text="Bắt đầu", command=self.start_run)
        self.run_button.pack(side="left")

        # Progress
        progress_frame = ttk.Frame(self.tab)
        progress_frame.pack(fill="x", padx=10, pady=(0, 10))
        self.status_label = ttk.Label(progress_frame, text="Chưa chạy")
        self.status_label.pack(anchor="w")
        self.progress_var = tk.DoubleVar(value=0.0)
        self.progress_bar = ttk.Progressbar(
            progress_frame,
            orient="horizontal",
            mode="determinate",
            maximum=100.0,
            variable=self.progress_var,
            length=400,
        )
        self.progress_bar.pack(fill="x", pady=5)

        # Kết quả 3 cột
        frame_result = ttk.Frame(self.tab)
        frame_result.pack(fill="both", expand=True, padx=10, pady=(0, 10))

        # Cột 1: ≤30d & Page VN
        self.frame_col_recent_pagevn = ttk.LabelFrame(
            frame_result, text="≤30 ngày & Page Việt Nam (0)"
        )
        self.frame_col_recent_pagevn.pack(side="left", fill="both", expand=True, padx=(0, 5))
        sub1 = ttk.Frame(self.frame_col_recent_pagevn)
        sub1.pack(fill="both", expand=True)
        self.list_recent_pagevn = tk.Listbox(sub1, height=20)
        self.list_recent_pagevn.pack(side="left", fill="both", expand=True)
        s1 = ttk.Scrollbar(sub1, orient="vertical", command=self.list_recent_pagevn.yview)
        s1.pack(side="right", fill="y")
        self.list_recent_pagevn.config(yscrollcommand=s1.set)
        ttk.Button(
            self.frame_col_recent_pagevn,
            text="Sao chép tất cả",
            command=self.copy_col_recent_pagevn,
        ).pack(pady=(5, 0), anchor="e")

        # Cột 2: >30d
        self.frame_col_old = ttk.LabelFrame(frame_result, text=">30 ngày (0)")
        self.frame_col_old.pack(side="left", fill="both", expand=True, padx=5)
        sub2 = ttk.Frame(self.frame_col_old)
        sub2.pack(fill="both", expand=True)
        self.list_old = tk.Listbox(sub2, height=20)
        self.list_old.pack(side="left", fill="both", expand=True)
        s2 = ttk.Scrollbar(sub2, orient="vertical", command=self.list_old.yview)
        s2.pack(side="right", fill="y")
        self.list_old.config(yscrollcommand=s2.set)
        ttk.Button(
            self.frame_col_old, text="Sao chép tất cả", command=self.copy_col_old
        ).pack(pady=(5, 0), anchor="e")

        # Cột 3: ≤30d KHÔNG Page VN
        self.frame_col_recent_notvn = ttk.LabelFrame(
            frame_result, text="≤30 ngày KHÔNG phải Page Việt Nam (0)"
        )
        self.frame_col_recent_notvn.pack(
            side="left", fill="both", expand=True, padx=(5, 0)
        )
        sub3 = ttk.Frame(self.frame_col_recent_notvn)
        sub3.pack(fill="both", expand=True)
        self.list_recent_notvn = tk.Listbox(sub3, height=20)
        self.list_recent_notvn.pack(side="left", fill="both", expand=True)
        s3 = ttk.Scrollbar(
            sub3, orient="vertical", command=self.list_recent_notvn.yview
        )
        s3.pack(side="right", fill="y")
        self.list_recent_notvn.config(yscrollcommand=s3.set)
        ttk.Button(
            self.frame_col_recent_notvn,
            text="Sao chép tất cả",
            command=self.copy_col_recent_notvn,
        ).pack(pady=(5, 0), anchor="e")

        # Tổng
        self.label_total = ttk.Label(
            self.tab,
            text=(
                "Tổng dòng nhập: 0 | Sau lọc (>2): 0 | "
                "≤30d Page VN: 0 | >30d: 0 | ≤30d KHÔNG Page VN: 0"
            ),
        )
        self.label_total.pack(fill="x", padx=10, pady=(0, 10))

    # ---------- Copy helpers ----------
    def _copy_to_clip(self, data: str, ok_msg: str):
        self.root.clipboard_clear()
        self.root.clipboard_append(data)
        self.root.update()
        messagebox.showinfo("Đã sao chép", ok_msg, parent=self.root)

    def copy_col_recent_pagevn(self):
        data = "\n".join(self.list_recent_pagevn.get(0, tk.END))
        self._copy_to_clip(data, "Đã copy toàn bộ link hợp lệ")

    def copy_col_old(self):
        data = "\n".join(self.list_old.get(0, tk.END))
        self._copy_to_clip(data, "Đã copy toàn bộ >30 ngày")

    def copy_col_recent_notvn(self):
        data = "\n".join(self.list_recent_notvn.get(0, tk.END))
        self._copy_to_clip(
            data, "Đã copy toàn bộ ≤30 ngày KHÔNG phải Page Việt Nam"
        )

    # ---------- Progress/UI ----------
    def _update_progress_ui(self, pct: float, msg: str):
        self.progress_var.set(pct)
        self.status_label.config(text=f"{msg} ({pct:.2f}%)")

    def set_progress_from_worker(self, pct: float, msg: str):
        self.root.after(0, lambda: self._update_progress_ui(pct, msg))

    def _update_ui_after_worker(
        self,
        total_lines,
        filtered_count,
        arr_old,
        arr_recent_pagevn,
        arr_recent_notvn,
    ):
        # reset lists
        self.list_old.delete(0, tk.END)
        self.list_recent_pagevn.delete(0, tk.END)
        self.list_recent_notvn.delete(0, tk.END)

        for l in arr_recent_pagevn:
            self.list_recent_pagevn.insert(tk.END, l)
        for l in arr_old:
            self.list_old.insert(tk.END, l)
        for l in arr_recent_notvn:
            self.list_recent_notvn.insert(tk.END, l)

        cnt_recent_pagevn = len(arr_recent_pagevn)
        cnt_old = len(arr_old)
        cnt_recent_notvn = len(arr_recent_notvn)

        self.frame_col_recent_pagevn.config(
            text=f"≤30 ngày & Page Việt Nam ({cnt_recent_pagevn})"
        )
        self.frame_col_old.config(text=f">30 ngày ({cnt_old})")
        self.frame_col_recent_notvn.config(
            text=f"≤30 ngày KHÔNG phải Page Việt Nam ({cnt_recent_notvn})"
        )

        self.label_total.config(
            text=(
                f"Tổng dòng nhập: {total_lines} | Sau lọc (>2): {filtered_count} | "
                f"≤30d Page VN: {cnt_recent_pagevn} | >30d: {cnt_old} | "
                f"≤30d KHÔNG Page VN: {cnt_recent_notvn}"
            )
        )

        self.progress_var.set(100.0)
        self.status_label.config(text="Hoàn tất (100.00%)")
        self.run_button.config(state="normal")

    # ---------- Pipeline (thread nền) ----------
    def worker_pipeline(
        self,
        all_lines: list[str],
        total_lines: int,
        max_workers: int,
        use_gt2: bool,
        use_age: bool,
        use_page_vn: bool,
    ):
        # Bước 1: lọc comment_id > 2 (nếu bật)
        if use_gt2:
            self.set_progress_from_worker(
                0.0, "Bước 1/3: Đang lọc link có comment_id > 2 (2 lần)"
            )
            filtered_links = prefilter_links_comment_gt2(
                all_lines,
                retries=PRECHECK_RETRIES,
                max_workers=max_workers,
                progress_callback=self.set_progress_from_worker,
            )
        else:
            filtered_links = [ln for ln in all_lines if ln.strip()]
            # nhảy thẳng tới 33.33%
            self.set_progress_from_worker(
                33.3333,
                "Bước 1/3: Bỏ qua lọc comment_id > 2 (giữ nguyên danh sách)",
            )

        # Bước 2: check tuổi bài (nếu bật) — map 0..50 => 33.33..66.66
        def progress_step2_map(pct, msg):
            mapped = 33.3333 + (pct / 50.0) * 33.3333
            self.set_progress_from_worker(mapped, msg)

        if use_age:
            old_links, recent_links_raw = classify_age_for_all_lines(
                filtered_links,
                progress_callback_step1=progress_step2_map,
                max_workers=max_workers,
            )
        else:
            old_links = []
            recent_links_raw = filtered_links[:]
            # coi tất cả là ≤30d
            progress_step2_map(
                50.0,
                "Bước 2/3: Bỏ qua kiểm tra tuổi bài (coi tất cả là ≤30 ngày)",
            )

        # Bước 3: check Page Việt Nam (nếu bật) — map 50..100 => 66.66..100
        def progress_step3_map(pct, msg):
            mapped = 66.6666 + ((pct - 50.0) / 50.0) * 33.3333
            self.set_progress_from_worker(mapped, msg)

        if use_page_vn:
            recent_page_vn, recent_not_vn = classify_recent_links_with_progress(
                recent_links_raw,
                progress_callback=progress_step3_map,
                max_workers=max_workers,
            )
        else:
            # không check quốc gia: coi tất cả "recent" là hợp lệ
            recent_page_vn = recent_links_raw[:]
            recent_not_vn = []
            progress_step3_map(
                100.0,
                "Bước 3/3: Bỏ qua check Page Việt Nam (không lọc theo quốc gia)",
            )

        # Trả kết quả lên UI
        self.root.after(
            0,
            lambda: self._update_ui_after_worker(
                total_lines,
                len(filtered_links),
                old_links,
                recent_page_vn,
                recent_not_vn,
            ),
        )

    # ---------- Start button ----------
    def start_run(self):
        text_raw = self.input_box.get("1.0", tk.END).strip()
        lines = [ln.strip() for ln in text_raw.splitlines() if ln.strip() != ""]
        total_lines = len(lines)
        if total_lines == 0:
            messagebox.showwarning(
                "Thiếu dữ liệu", "Bạn chưa dán link nào.", parent=self.root
            )
            return

        try:
            user_workers = int(self.workers_var.get())
        except Exception:
            user_workers = 5
        user_workers = max(1, min(50, user_workers))
        self.workers_var.set(user_workers)

        # đọc cấu hình pipeline từ checkbox
        use_gt2 = bool(self.chk_gt2_var.get())
        use_age = bool(self.chk_age_var.get())
        use_page_vn = bool(self.chk_pagevn_var.get())

        # reset UI
        self.list_old.delete(0, tk.END)
        self.list_recent_pagevn.delete(0, tk.END)
        self.list_recent_notvn.delete(0, tk.END)
        self.frame_col_recent_pagevn.config(
            text="≤30 ngày & Page Việt Nam (0)"
        )
        self.frame_col_old.config(text=">30 ngày (0)")
        self.frame_col_recent_notvn.config(
            text="≤30 ngày KHÔNG phải Page Việt Nam (0)"
        )
        self.label_total.config(
            text=(
                f"Tổng dòng nhập: {total_lines} | Sau lọc (>2): 0 | "
                f"≤30d Page VN: 0 | >30d: 0 | ≤30d KHÔNG Page VN: 0"
            )
        )
        self.progress_var.set(0.0)
        self.status_label.config(
            text="Bước 1/3: Chuẩn bị lọc link (>2) (0.00%)"
        )

        self.run_button.config(state="disabled")

        t = threading.Thread(
            target=self.worker_pipeline,
            args=(lines, total_lines, user_workers, use_gt2, use_age, use_page_vn),
            daemon=True,
        )
        t.start()

# =========================
# HÀM PUBLIC để all.py gắn tab vào app
# =========================
def attach(app, tab_title: str = "Check Links"):
    """
    Gắn tab vào FBToolApp hiện hữu.
    - app: instance của FBToolApp (trong mainnew) phải có .tab_control (Notebook)
    """
    nb = getattr(app, "tab_control", None)
    if nb is None or not isinstance(nb, ttk.Notebook):
        raise RuntimeError(
            "Không tìm thấy Notebook 'tab_control' trong app để gắn tab."
        )
    # khởi tạo tab
    CheckTab(nb, title=tab_title)

# ====== Optional: chạy độc lập để test nhanh ======
if __name__ == "__main__":
    root = tk.Tk()
    root.title("Test độc lập - Check Links")
    nb = ttk.Notebook(root)
    nb.pack(fill="both", expand=True)
    CheckTab(nb)
    root.geometry("1200x700")
    root.mainloop()
