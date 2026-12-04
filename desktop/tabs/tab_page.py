# -*- coding: utf-8 -*-
# tab_page.py
import os
import re
import time
import random
import string
import threading
import json

import requests
from requests.exceptions import (
    RequestException,
    ConnectTimeout,
    ReadTimeout,
)

import tkinter as tk
from tkinter import ttk, messagebox, filedialog, scrolledtext, simpledialog

# Import login module for proxy and login
import sys as _sys_tp
_PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
if _PROJECT_ROOT not in _sys_tp.path:
    _sys_tp.path.insert(0, _PROJECT_ROOT)
from core import login

# Import unlock module for checkpoint unlock
from core import unlock

# ================== ĐƯỜNG DẪN CONFIG CHUNG ==================
BASE_DIR = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
CONFIG_DIR = os.path.join(BASE_DIR, "config_all")
os.makedirs(CONFIG_DIR, exist_ok=True)

# ====== FILE CONFIG MẶC ĐỊNH (BACKUP/FALLBACK) ======
CONFIG_FILE = os.path.join(CONFIG_DIR, "comment_tool_config.json")
COMMENT_CONFIG_FILE = os.path.join(CONFIG_DIR, "comment_config.json")

# ================== CONSTANTS ==================
API_VERSION = "v24.0"
BASE_URL = f"https://graph.facebook.com/{API_VERSION}"

# API kiểm tra UID có live không
def check_uid_live(uid, proxy_dict=None):
    """
    Kiểm tra UID có live không bằng cách gọi API picture.
    Returns: True nếu live, False nếu die
    """
    url = f"https://graph.facebook.com/{uid}/picture?redirect=false"
    headers = {
        'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/145.0.0.0 Safari/537.36',
        'Accept': '*/*',
    }
    try:
        resp = requests.get(url, headers=headers, proxies=proxy_dict, timeout=10)
        data = resp.json()
        if 'data' in data:
            # Live: có "width", Die: không có "width" (chỉ có is_silhouette + url)
            return 'width' in data['data']
    except:
        pass
    return None  # Không xác định được


# ================== CHECK TOKEN LIVE/DIE & OK RATIO ==================
TF_BASE = "https://api.traffic90.com"
QQ_BASE = "https://api-qq88.traffic90.com"

TF_CHECK_CT_URL = f"{TF_BASE}/api/v1/link/check-token-cookies"
QQ_CHECK_CT_URL = f"{QQ_BASE}/api/v1/link/check-token-cookies"

# Hệ thống duyệt
DUYET_SYSTEMS = {
    "tf": {
        "api": "https://api.traffic90.com",
        "origin": "https://traffic90.com",
        "referer": "https://traffic90.com",
    },
    "qq": {
        "api": "https://api-qq88.traffic90.com",
        "origin": "https://qq88.traffic90.com",
        "referer": "https://qq88.traffic90.com",
    }
}

def check_token_live(token, cookies="1", authorization="", system="tf"):
    """
    Check token còn sống không qua API check-token-cookies.
    Returns: (is_live: bool, message: str)
            - is_live = True nếu token còn sống
            - is_live = False nếu token die
            - message: chi tiết kết quả
    """
    if not token or not authorization:
        return False, "Thiếu token hoặc authorization"
    
    cfg = DUYET_SYSTEMS.get(system, DUYET_SYSTEMS["tf"])
    url = f"{cfg['api']}/api/v1/link/check-token-cookies"
    headers = {
        "Authorization": f"Bearer {authorization}",
        "Content-Type": "application/json",
        "Origin": cfg["origin"],
        "Referer": cfg["referer"]
    }
    
    # Sanitize token
    token = ''.join(c for c in token if c.isalnum() or c in 'ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789_-')
    cookies = ''.join(c for c in cookies if c.isalnum() or c in '=_;-')
    
    try:
        resp = requests.post(url, json={"token": token, "cookies": cookies}, headers=headers, timeout=30)
        result = resp.json()
        
        alive = (result.get("status") == 1 and "Thông tin người dùng" in result.get("message", ""))
        return alive, result.get("message", "Unknown")
    except Exception as e:
        return False, str(e)


def check_token_ok_ratio(token, worker_id, authorization, system="tf"):
    """
    Check tỉ lệ OK của token qua API results.
    Returns: (ok_ratio: float, total: int, success: int, failure: int, message: str)
            - ok_ratio: tỉ lệ % OK (0-100)
    """
    if not token or not authorization or not worker_id:
        return 0, 0, 0, 0, "Thiếu thông số"
    
    cfg = DUYET_SYSTEMS.get(system, DUYET_SYSTEMS["tf"])
    url = f"{cfg['api']}/api/v1/link"
    headers = {
        "Authorization": f"Bearer {authorization}",
        "Origin": cfg["origin"],
        "Referer": cfg["referer"]
    }
    params = {"workerspam": worker_id, "page": 1, "limit": 10000}
    
    try:
        resp = requests.get(url, headers=headers, params=params, timeout=30)
        result = resp.json()
        
        if result.get("status") == 1:
            data_result = result.get("data", {})
            success_count = data_result.get("success_count", 0)
            failure_count = data_result.get("failure_count", 0)
            total = success_count + failure_count
            
            if total > 0:
                ok_ratio = (success_count / total) * 100
            else:
                ok_ratio = 0
            
            return ok_ratio, total, success_count, failure_count, "OK"
        return 0, 0, 0, 0, result.get("message", "Lỗi không xác định")
    except Exception as e:
        return 0, 0, 0, 0, str(e)

DEFAULT_BASE_TEXT = ""
DEFAULT_SLEEP_MIN = 1
DEFAULT_SLEEP_MAX = 5
DEFAULT_IMAGE_FOLDER = r"E:\congviec\traffic 90\tool\cmt\trick"

# THƯ MỤC LINK MẶC ĐỊNH
DEFAULT_OUTPUT_DIR = os.environ.get("OUTPUT_DIR", os.path.join(BASE_DIR, "output"))
DEFAULT_OUTPUT_NAME = "link"  # người dùng chỉ cần gõ 'link', code tự thêm .txt

TEXT_FILE = "text.txt"
EMOJI_FILE = os.path.join(BASE_DIR, "resources", "emiji.txt") if os.path.exists(os.path.join(BASE_DIR, "resources", "emiji.txt")) else "emiji.txt"

MAX_TOKEN_ERROR = 5
MAX_LOGIN_RETRY = 6          # số lần POST /login cho 1 lần login_cred
MAX_PUBKEY_RETRY = 10        # lỗi public key/keyId tối đa 10 lần
MAX_RELOGIN = 6              # số lần gọi login_cred khi token lỗi / bị dừng
DEFAULT_THREADS_PER_ACC = 3
DEFAULT_MAX_ACC = 6  # Giới hạn số account chạy cùng lúc

ERR_PUBKEY = "Không tìm thấy public key hoặc keyId trong trang Facebook"
UID_ACTIVE_TIMEOUT = 60  # giây, dùng để detect "bị dừng"

# Stuck 30s counting - dùng để đếm số lần 30s liên tục không tăng
STUCK_30S_COUNT = 5       # Số lần 30s liên tục không tăng để trigger check token
STUCK_30S_THRESHOLD = 30  # Số giây để reset stuck count (mỗi 30s reset nếu có tăng)

# HEADER mobile (dùng cho unlock checkpoint)
MOBILE_HEADERS = {
    'User-Agent': 'Mozilla/5.0 (Linux; Android 15; RMX5020 Build/AP3A.240617.008) '
                  'AppleWebKit/537.36 (KHTML, like Gecko) Chrome/139.0.7258.143 Mobile Safari/537.36',
    'Accept': 'text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,'
              'image/apng,*/*;q=0.8,application/signed-exchange;v=b3;q=0.7',
    'Content-Type': 'application/x-www-form-urlencoded',
    'cache-control': 'max-age=0',
    'dpr': '2',
    'viewport-width': '980',
    'sec-ch-ua': '"Not;A=Brand";v="99", "Android WebView";v="139", "Chromium";v="139"',
    'sec-ch-ua-mobile': '?1',
    'sec-ch-ua-platform': '"Android"',
    'sec-ch-ua-platform-version': '""',
    'sec-ch-ua-model': '""',
    'sec-ch-prefers-color-scheme': 'dark',
    'origin': 'https://m.facebook.com',
    'upgrade-insecure-requests': '1',
    'x-requested-with': 'mark.via.gp',
    'sec-fetch-site': 'same-origin',
    'sec-fetch-mode': 'navigate',
    'sec-fetch-user': '?1',
    'sec-fetch-dest': 'document',
    'referer': 'https://m.facebook.com/checkpoint/601051028565049/'
               '?next=https%3A%2F%2Fm.facebook.com%2Flogin%2Fsave-device%2F&wtsid=rdr_0Kkk3vhld31Rq9xPs&_rdr',
    'accept-language': 'vi-VN,vi;q=0.9,en-US;q=0.8,en;q=0.7',
    'priority': 'u=0, i',
}

# ================== MULTI STYLE PER CHAR ==================

BASE = "abcdefghijklmnopqrstuvwxyz"


def build_map(styled_alphabet: str) -> dict:
    mapping = {}
    for normal, styled in zip(BASE, styled_alphabet):
        mapping[normal] = styled
    return mapping


MAP_DOUBLE_STRUCK = build_map("𝕒𝕓𝕔𝕕𝕖𝕗𝕘𝕙𝕚𝕛𝕜𝕝𝕞𝕟𝕠𝕡𝕢𝕣𝕤𝕥𝕦𝕧𝕨𝕩𝕪𝕫")
MAP_BLACKLETTER   = build_map("𝖆𝖇𝖈𝖉𝖊𝖋𝖌𝖍𝖎𝖏𝖐𝖑𝖒𝖓𝖔𝖕𝖖𝖗𝖘𝖙𝖚𝖛𝖜𝖝𝖞𝖟")
MAP_SCRIPT        = build_map("𝓪𝓫𝓬𝓭𝓮𝓯𝓰𝓱𝓲𝓳𝓴𝓵𝓶𝓷𝓸𝓹𝓺𝓻𝓼𝓽𝓾𝓿𝔀𝔁𝔂𝔃")
MAP_BOLD_SANS     = build_map("𝙖𝙗𝙘𝙙𝙚𝙛𝙜𝙝𝙞𝙟𝙠𝙡𝙢𝙣𝙤𝙥𝙦𝙧𝙨𝙩𝙪𝙫𝙬𝙭𝙮𝙯")
MAP_MONO          = build_map("𝚊𝚋𝚌𝚍𝚎𝚏𝚐𝚑𝚒𝚓𝚔𝚕𝚖𝚗𝚘𝚙𝚚𝚛𝚜𝚝𝚞𝚟𝚠𝚡𝚢𝚣")
MAP_SMALL_CAPS    = build_map("ᴀʙᴄᴅᴇꜰɢʜɪᴊᴋʟᴍɴᴏᴘǫʀsᴛᴜᴠᴡxʏᴢ")
MAP_NEG_SQUARE    = build_map("🅐🅑🅒🅓🅔🅕🅖🅗🅘🅙🅚🅛🅜🅝🅞🅟🅠🅡🅢🅣🅤🅥🅦🅧🅨🅩")
MAP_CIRCLED       = build_map("ⓐⓑⓒⓓⓔⓕⓖⓗⓘⓙⓚⓛⓜⓝⓞⓟⓠⓡⓢⓣⓤⓥⓦⓧⓨⓩ")
MAP_SUPERSCRIPT   = build_map("ᵃᵇᶜᵈᵉᶠᵍʰⁱʲᵏˡᵐⁿᵒᵖᵠʳˢᵗᵘᵛʷˣʸᶻ")

STYLE_MAPS = [
    MAP_DOUBLE_STRUCK,
    MAP_BLACKLETTER,
    MAP_SCRIPT,
    MAP_BOLD_SANS,
    MAP_MONO,
    MAP_SMALL_CAPS,
    MAP_NEG_SQUARE,
    MAP_CIRCLED,
    MAP_SUPERSCRIPT,
]

# ====== CÂU POST PAGE (ĐĂNG BÀI) RIÊNG BIỆT ======
POST_MESSAGES = [
    "Xin chào mọi người",
    "Ngày mới vui vẻ nhé!",
    "Chúc mọi người một ngày tốt lành",
    "Chúc một ngày làm việc hiệu quả",
    "Chúc một ngày tràn đầy năng lượng",
    "Chào mừng bạn ghé thăm!",
]


def random_style_char(ch: str) -> str:
    """Đổi 1 ký tự sang 1 style ngẫu nhiên (nếu là a-z), ngược lại giữ nguyên."""
    lower = ch.lower()
    if lower in BASE:
        m = random.choice(STYLE_MAPS)
        return m[lower]
    return ch


def multi_style_per_char(text: str) -> str:
    """Mỗi ký tự chữ cái trong text dùng 1 style random khác nhau."""
    return ''.join(random_style_char(ch) for ch in text)


class App:
    def __init__(
        self,
        root: tk.Tk,
        parent: tk.Widget,
        tab_title: str = "Comment Page",
        config_file: str = None,
        comment_config_file: str = None,
    ):
        """
        root: Tk chính của toàn app (từ all.py / FBToolApp)
        parent: Frame/tab container do all.py tạo để nhúng UI vào.
        tab_title: tên sub-tab (Tab 1, Tab 2, ...)
        """
        self.root = root
        self.parent = parent
        self.tab_title = tab_title

        # Thư mục output mặc định
        self.output_dir = DEFAULT_OUTPUT_DIR

        # File config riêng cho từng tab theo tên tab
        if config_file is None or comment_config_file is None:
            safe_title = re.sub(r"[^A-Za-z0-9_-]+", "_", tab_title).strip("_") or "Comment_Page"
            self.config_file = os.path.join(CONFIG_DIR, f"comment_tool_config_{safe_title}.json")
            self.comment_config_file = os.path.join(CONFIG_DIR, f"comment_config_{safe_title}.json")
        else:
            self.config_file = config_file
            self.comment_config_file = comment_config_file

        # Delay 0.5s khi khoi tao de tranh bi delay khi khoi dong
        time.sleep(0.5)

        # ======= STATE =======
        self.running = False
        self.preparing = False
        self.total_done = 0
        self.active_workers = 0
        self.total_input_accounts = 0

        self.uid_counts = {}   # uid -> số comment
        self.uid_tokens = {}   # uid -> token full
        self.uid_last = {}     # uid -> last comment time
        self.uid_status = {}   # uid -> "Chưa chạy" / "Đang chạy" / "Đã dừng"
        self.uid_login_count = {}   # uid -> số lần login
        self.uid_ip = {}       # uid -> IP từ proxy

        self.link_count = 0
        self.fixed_post_id = None
        self.login_failed = []

        # Duyệt token/cookies config
        self.duyet_auth = ""  # Authorization token
        self.duyet_system = "tf"  # Hệ thống duyệt (tf hoặc qq)

        self.text_lines = []
        self.emojis = []

        self.lock_total = threading.Lock()
        self.lock_uid = threading.Lock()
        self.lock_file = threading.Lock()

        # Semaphore để giới hạn số worker đang login cùng lúc
        # Sẽ được khởi tạo sau khi biết số proxy keys
        self.login_semaphore = None

        # Semaphore để giới hạn số account chạy cùng lúc
        self._acc_semaphore = None
        self._acc_semaphore_lock = threading.Lock()  # Lock để tránh race condition
        self._acc_acquired = set()  # Set các UID đã acquire semaphore
        
        # Proxy chung dùng cho tất cả worker (1 worker lấy, tất cả dùng)
        self._shared_proxy_dict = None
        self._shared_proxy_info = None
        self._proxy_lock = threading.Lock()

        self.build_ui(parent)
        self.load_config()
        self.load_text_emoji()
        self.recalc_link_count()
        self.update_labels()

    # ================== XỬ LÝ ĐƯỜNG DẪN OUTPUT ==================
    def build_output_path(self, name: str) -> str:
        """
        name: người dùng nhập trong ô "Tên file comment_id (.txt)"
        - Nếu chỉ nhập 'link' => file sẽ nằm ở DEFAULT_OUTPUT_DIR/link/link.txt
        - Nếu nhập 'abc.txt' => DEFAULT_OUTPUT_DIR/abc.txt
        - Nếu nhập full path => dùng nguyên
        """
        name = (name or DEFAULT_OUTPUT_NAME).strip()
        if not name:
            name = DEFAULT_OUTPUT_NAME

        # Nếu user nhập full path: có ':' hoặc slash => tôn trọng
        if os.path.isabs(name) or ":" in name or "\\" in name or "/" in name:
            path = name
        else:
            # Chỉ tên file -> ghép với self.output_dir
            base_dir = self.output_dir or DEFAULT_OUTPUT_DIR
            root, ext = os.path.splitext(name)
            if not ext:
                name = name + ".txt"
            path = os.path.join(base_dir, name)

        return path

    # ================== UI ==================
    def build_ui(self, container):
        main = ttk.Frame(container)
        main.pack(fill="both", expand=True, padx=5, pady=5)

        left = ttk.Frame(main)
        right = ttk.Frame(main)
        left.grid(row=0, column=0, sticky="nsew", padx=(0, 5))
        right.grid(row=0, column=1, sticky="nsew", padx=(5, 0))
        main.columnconfigure(0, weight=1)
        main.columnconfigure(1, weight=1)
        main.rowconfigure(0, weight=1)

        # ===== RIGHT: accounts =====
        frame_tokens = ttk.LabelFrame(
            right,
            text="Token hoặc uid|pass|2FA|cookie|tokenEA (mỗi dòng 1)"
        )
        frame_tokens.pack(fill="both", expand=True, pady=5)

        self.txt_accounts = scrolledtext.ScrolledText(
            frame_tokens, height=10, undo=True, maxundo=-1
        )
        self.txt_accounts.pack(fill="both", expand=True, padx=5, pady=5)
        self.lbl_acc_in = ttk.Label(frame_tokens, text="Số dòng: 0")
        self.lbl_acc_in.pack(anchor="w", padx=5, pady=(0, 5))
        self.txt_accounts.bind("<<Modified>>", self.on_accounts_change)

        # ===== LEFT: config =====
        cfg = ttk.LabelFrame(left, text="Cấu hình")
        cfg.pack(fill="x", pady=5)

        row = 0
        ttk.Label(cfg, text="BASE_TEXT:").grid(row=row, column=0, sticky="w", padx=5, pady=2)
        self.entry_base = ttk.Entry(cfg)
        self.entry_base.grid(row=row, column=1, columnspan=4, sticky="we", padx=5, pady=2)

        row += 1
        ttk.Label(cfg, text="Page ID (UID / Access ID):").grid(
            row=row, column=0, sticky="w", padx=5, pady=2
        )
        self.entry_page = ttk.Entry(cfg)
        self.entry_page.grid(row=row, column=1, columnspan=4, sticky="we", padx=5, pady=2)

        row += 1
        ttk.Label(cfg, text="Thư mục ảnh random:").grid(
            row=row, column=0, sticky="w", padx=5, pady=2
        )
        self.entry_img = ttk.Entry(cfg)
        self.entry_img.grid(row=row, column=1, columnspan=2, sticky="we", padx=5, pady=2)
        btn_img = ttk.Button(cfg, text="Chọn...", command=self.choose_img_folder)
        btn_img.grid(row=row, column=3, sticky="w", padx=5, pady=2)

        row += 1
        ttk.Label(cfg, text="Tên file comment_id (.txt):").grid(
            row=row, column=0, sticky="w", padx=5, pady=2
        )
        self.entry_out = ttk.Entry(cfg)
        self.entry_out.grid(row=row, column=1, sticky="we", padx=5, pady=2)
        btn_out_folder = ttk.Button(cfg, text="Chọn thư mục", command=self.choose_out_folder)
        btn_out_folder.grid(row=row, column=2, sticky="w", padx=5, pady=2)
        btn_open = ttk.Button(cfg, text="Mở file", command=self.open_output_file)
        btn_open.grid(row=row, column=3, sticky="w", padx=5, pady=2)
        btn_del = ttk.Button(cfg, text="Xóa file", command=self.delete_output_file)
        btn_del.grid(row=row, column=4, sticky="w", padx=5, pady=2)

        row += 1
        self.lbl_link = ttk.Label(cfg, text="Số link trong file: 0")
        self.lbl_link.grid(row=row, column=0, columnspan=5, sticky="w", padx=5, pady=(2, 6))

        row += 1
        ttk.Label(cfg, text="Sleep mỗi comment (min-max, giây):").grid(
            row=row, column=0, sticky="w", padx=5, pady=2
        )
        self.entry_sleep_min = ttk.Entry(cfg, width=6)
        self.entry_sleep_min.grid(row=row, column=1, sticky="w", padx=5, pady=2)
        self.entry_sleep_max = ttk.Entry(cfg, width=6)
        self.entry_sleep_max.grid(row=row, column=2, sticky="w", padx=5, pady=2)

        row += 1
        ttk.Label(cfg, text="Số luồng mỗi account:").grid(
            row=row, column=0, sticky="w", padx=5, pady=2
        )
        self.entry_threads = ttk.Entry(cfg, width=6)
        self.entry_threads.grid(row=row, column=1, sticky="w", padx=5, pady=2)
        
        # Giới hạn số account chạy cùng lúc
        ttk.Label(cfg, text="Số acc cùng lúc:").grid(
            row=row, column=2, sticky="w", padx=5, pady=2
        )
        self.entry_max_acc = ttk.Entry(cfg, width=6)
        self.entry_max_acc.grid(row=row, column=3, sticky="w", padx=5, pady=2)
        
        row += 1
        # Proxy Key (danh sách, mỗi key một dòng)
        ttk.Label(cfg, text="Proxy Key:").grid(
            row=row, column=0, sticky="nw", padx=5, pady=2
        )
        proxy_text_frame = ttk.Frame(cfg)
        proxy_text_frame.grid(row=row, column=1, columnspan=2, sticky="ew", padx=5, pady=2)
        self.proxy_keys_text = scrolledtext.ScrolledText(proxy_text_frame, height=3, width=50)
        self.proxy_keys_text.pack(side="left", fill="both", expand=True)
        
        # Region
        ttk.Label(cfg, text="Region:").grid(
            row=row, column=3, sticky="w", padx=5, pady=2
        )
        self.region_var = tk.StringVar(value="random")
        region_combo = ttk.Combobox(cfg, textvariable=self.region_var, 
                                    values=["random", "bac", "trung", "nam"], 
                                    state="readonly", width=10)
        region_combo.grid(row=row, column=4, sticky="w", padx=5, pady=2)

        row += 1
        # Duyệt token config (Authorization + System)
        ttk.Label(cfg, text="Duyệt Auth Token:").grid(
            row=row, column=0, sticky="w", padx=5, pady=2
        )
        self.duyet_auth_var = tk.StringVar(value="")
        duyet_auth_entry = ttk.Entry(cfg, textvariable=self.duyet_auth_var, width=30)
        duyet_auth_entry.grid(row=row, column=1, columnspan=2, sticky="w", padx=5, pady=2)
        
        ttk.Label(cfg, text="System:").grid(
            row=row, column=3, sticky="w", padx=5, pady=2
        )
        self.duyet_system_var = tk.StringVar(value="tf")
        duyet_system_combo = ttk.Combobox(cfg, textvariable=self.duyet_system_var,
                                           values=["tf", "qq"],
                                           state="readonly", width=8)
        duyet_system_combo.grid(row=row, column=4, sticky="w", padx=5, pady=2)

        row += 1
        self.lbl_total = ttk.Label(cfg, text="Tổng comment OK: 0")
        self.lbl_total.grid(row=row, column=0, columnspan=5, sticky="w", padx=5, pady=(6, 2))

        row += 1
        self.lbl_status = ttk.Label(
            cfg,
            text="Acc chưa chạy: 0 | Acc đang chạy: 0 | Acc đã dừng: 0 | Login lỗi: 0 (Tổng: 0)",
        )
        self.lbl_status.grid(row=row, column=0, columnspan=5, sticky="w", padx=5, pady=(2, 2))

        cfg.columnconfigure(1, weight=1)

        # ===== Bảng UID =====
        frame_uid = ttk.LabelFrame(left, text="UID / Token / Số comment / Trạng thái")
        frame_uid.pack(fill="both", expand=True, pady=5)
        frame_uid.rowconfigure(0, weight=1)
        frame_uid.columnconfigure(0, weight=1)

        cols = ("uid", "token", "count", "login_count", "ip", "status")
        self.tree = ttk.Treeview(
            frame_uid, columns=cols, show="headings", selectmode="extended"
        )
        self.tree.heading("uid", text="UID")
        self.tree.heading("token", text="Token (25 ký tự đầu)")
        self.tree.heading("count", text="Số comment")
        self.tree.heading("login_count", text="Số lần login")
        self.tree.heading("ip", text="IP")
        self.tree.heading("status", text="Trạng thái")

        self.tree.column("uid", width=120, anchor="center")
        self.tree.column("token", width=180, anchor="center")
        self.tree.column("count", width=70, anchor="center")
        self.tree.column("login_count", width=80, anchor="center")
        self.tree.column("ip", width=110, anchor="center")
        self.tree.column("status", width=120, anchor="center")

        vsb = ttk.Scrollbar(frame_uid, orient="vertical", command=self.tree.yview)
        hsb = ttk.Scrollbar(frame_uid, orient="horizontal", command=self.tree.xview)
        self.tree.configure(yscrollcommand=vsb.set, xscrollcommand=hsb.set)

        self.tree.grid(row=0, column=0, sticky="nsew")
        vsb.grid(row=0, column=1, sticky="ns")
        hsb.grid(row=1, column=0, sticky="ew")

        # menu chuột phải trên bảng UID
        self.menu = tk.Menu(self.tree, tearoff=0)
        self.menu.add_command(label="Sao chép UID đã chọn", command=self.copy_selected_uids)
        self.menu.add_command(label="Sao chép Token đã chọn", command=self.copy_selected_tokens)
        self.menu.add_separator()
        self.menu.add_command(label="Sao chép tất cả UID", command=self.copy_all_uids)
        self.menu.add_command(label="Sao chép UID comment = 0", command=self.copy_zero_uids)
        self.tree.bind("<Button-3>", self.show_menu)

        # START/STOP
        self.btn_start = ttk.Button(container, text="START", command=self.start_stop)
        self.btn_start.pack(pady=5)

        # auto save config khi gõ
        for entry in [
            self.entry_base,
            self.entry_page,
            self.entry_img,
            self.entry_out,
            self.entry_sleep_min,
            self.entry_sleep_max,
            self.entry_threads,
            self.entry_max_acc,
        ]:
            entry.bind("<KeyRelease>", self.on_cfg_change)

    # ================== CONFIG ==================
    def _load_json_first_found(self, *paths):
        """
        Thử đọc JSON theo thứ tự paths, gặp file tồn tại là dùng.
        """
        for path in paths:
            if os.path.exists(path):
                try:
                    with open(path, "r", encoding="utf-8") as f:
                        return json.load(f) or {}
                except Exception as e:
                    self.log(f"load_config error from {path}:", e)
        return {}

    def load_config(self):
        # Ưu tiên file config theo tab, rồi fallback config chung
        cfg = self._load_json_first_found(
            self.config_file,
            self.comment_config_file,
            CONFIG_FILE,
            COMMENT_CONFIG_FILE,
        )

        if not cfg:
            # Không có file nào -> set default
            self.entry_base.insert(0, DEFAULT_BASE_TEXT)
            self.entry_img.insert(0, DEFAULT_IMAGE_FOLDER)
            # ô tên file: chỉ điền name, không kèm .txt
            self.entry_out.insert(0, DEFAULT_OUTPUT_NAME)
            self.entry_sleep_min.insert(0, str(DEFAULT_SLEEP_MIN))
            self.entry_sleep_max.insert(0, str(DEFAULT_SLEEP_MAX))
            self.entry_threads.insert(0, str(DEFAULT_THREADS_PER_ACC))
            self.entry_max_acc.insert(0, str(DEFAULT_MAX_ACC))
            self.output_dir = DEFAULT_OUTPUT_DIR
            return

        def set_entry(entry, key, default=""):
            val = cfg.get(key, default)
            entry.delete(0, tk.END)
            entry.insert(0, val)

        set_entry(self.entry_base, "base_text", DEFAULT_BASE_TEXT)
        set_entry(self.entry_page, "page_id", "")
        set_entry(self.entry_img, "image_folder", DEFAULT_IMAGE_FOLDER)
        set_entry(self.entry_sleep_min, "sleep_min", str(DEFAULT_SLEEP_MIN))
        set_entry(self.entry_sleep_max, "sleep_max", str(DEFAULT_SLEEP_MAX))
        set_entry(self.entry_threads, "threads_per_acc", str(DEFAULT_THREADS_PER_ACC))
        set_entry(self.entry_max_acc, "max_acc", str(DEFAULT_MAX_ACC))
        
        # Load proxy keys vào scrolledtext
        proxy_keys_val = cfg.get("proxy_key", "")
        self.proxy_keys_text.delete("1.0", tk.END)
        self.proxy_keys_text.insert("1.0", proxy_keys_val)
        
        # Load region
        region = cfg.get("region", "random")
        self.region_var.set(region)

        # Load duyet auth và system
        duyet_auth = cfg.get("duyet_auth", "")
        self.duyet_auth_var.set(duyet_auth)
        duyet_system = cfg.get("duyet_system", "tf")
        self.duyet_system_var.set(duyet_system)

        # lấy output_dir + output_name từ config
        self.output_dir = cfg.get("output_dir", DEFAULT_OUTPUT_DIR)
        output_name = cfg.get("output_name")
        if not output_name:
            # support config cũ dùng output_file full path
            legacy_file = cfg.get("output_file", "")
            if legacy_file:
                output_name = os.path.splitext(os.path.basename(legacy_file))[0] or DEFAULT_OUTPUT_NAME
                d = os.path.dirname(legacy_file)
                if d:
                    self.output_dir = d
            else:
                output_name = DEFAULT_OUTPUT_NAME

        self.entry_out.delete(0, tk.END)
        self.entry_out.insert(0, output_name)

    def save_config(self):
        output_name = self.entry_out.get().strip() or DEFAULT_OUTPUT_NAME
        output_dir = self.output_dir or DEFAULT_OUTPUT_DIR
        output_file = self.build_output_path(output_name)

        cfg = {
            "base_text": self.entry_base.get().strip(),
            "page_id": self.entry_page.get().strip(),
            "image_folder": self.entry_img.get().strip(),
            "output_name": output_name,
            "output_dir": output_dir,
            "output_file": output_file,  # giữ để compatible config cũ
            "sleep_min": self.entry_sleep_min.get().strip(),
            "sleep_max": self.entry_sleep_max.get().strip(),
            "threads_per_acc": self.entry_threads.get().strip(),
            "max_acc": self.entry_max_acc.get().strip(),
            "proxy_key": self.proxy_keys_text.get("1.0", "end").strip(),
            "region": self.region_var.get(),
            "duyet_auth": self.duyet_auth_var.get().strip(),
            "duyet_system": self.duyet_system_var.get().strip(),
        }
        # Ghi ra cả 2 file config riêng cho tab
        for path in (self.config_file, self.comment_config_file):
            try:
                with open(path, "w", encoding="utf-8") as f:
                    json.dump(cfg, f, ensure_ascii=False, indent=2)
            except Exception as e:
                self.log(f"save_config error to {path}:", e)

    def on_cfg_change(self, event=None):
        # Nếu sửa tên file -> tính lại số link
        if event is not None and event.widget is self.entry_out:
            self.recalc_link_count()
            self.update_labels()
        self.save_config()

    # ================== UTILS ==================
    def log(self, *a):
        print(f"[Page-{self.tab_title}]", *a)

    def on_accounts_change(self, *_):
        txt = self.txt_accounts.get("1.0", "end-1c")
        lines = [l for l in txt.splitlines() if l.strip()]
        self.lbl_acc_in.config(text=f"Số dòng: {len(lines)}")
        self.txt_accounts.edit_modified(False)

    def choose_img_folder(self):
        f = filedialog.askdirectory(parent=self.root)
        if not f:
            return
        self.entry_img.delete(0, tk.END)
        self.entry_img.insert(0, f)
        self.save_config()

    def choose_out_folder(self):
        """
        Chọn thư mục gốc để lưu file .txt.
        Field 'Tên file comment_id (.txt)' chỉ giữ tên file.
        """
        f = filedialog.askdirectory(parent=self.root)
        if not f:
            return
        self.output_dir = f
        self.recalc_link_count()
        self.update_labels()
        self.save_config()

    def open_output_file(self):
        name = self.entry_out.get().strip()
        path = self.build_output_path(name)
        if not path:
            messagebox.showerror("Lỗi", "Chưa nhập tên file.", parent=self.root)
            return
        if not os.path.exists(path):
            messagebox.showerror("Lỗi", f"File '{path}' không tồn tại.", parent=self.root)
            return
        try:
            if os.name == "nt":
                os.startfile(path)
            else:
                import subprocess
                import sys as _sys
                opener = "open" if _sys.platform == "darwin" else "xdg-open"
                subprocess.Popen([opener, path])
        except Exception as e:
            messagebox.showerror("Lỗi", str(e), parent=self.root)

    def delete_output_file(self):
        name = self.entry_out.get().strip()
        path = self.build_output_path(name)
        if not path:
            return
        if not os.path.exists(path):
            self.link_count = 0
            self.update_labels()
            return
        if not messagebox.askyesno("Xác nhận", f"Xóa file '{path}' ?", parent=self.root):
            return
        try:
            os.remove(path)
            self.link_count = 0
            self.update_labels()
        except Exception as e:
            messagebox.showerror("Lỗi", str(e), parent=self.root)

    def recalc_link_count(self):
        name = self.entry_out.get().strip()
        path = self.build_output_path(name)
        n = 0
        if os.path.isfile(path):
            with open(path, "r", encoding="utf-8", errors="ignore") as f:
                for line in f:
                    if line.strip():
                        n += 1
        self.link_count = n

    def load_text_emoji(self):
        self.text_lines, self.emojis = [], []
        if os.path.isfile(TEXT_FILE):
            with open(TEXT_FILE, "r", encoding="utf-8", errors="ignore") as f:
                self.text_lines = [l.strip() for l in f if l.strip()]
        if os.path.isfile(EMOJI_FILE):
            with open(EMOJI_FILE, "r", encoding="utf-8", errors="ignore") as f:
                self.emojis = [l.strip() for l in f if l.strip()]
        self.log(f"Load text: {len(self.text_lines)}, emoji: {len(self.emojis)}")

    def random_msg(self):
        # BASE_TEXT từ UI
        base = self.entry_base.get().strip()

        # Lấy 1 dòng từ text.txt rồi style từng ký tự
        if self.text_lines:
            raw_text = random.choice(self.text_lines)
            styled_text = multi_style_per_char(raw_text)
        else:
            styled_text = ""

        # Emoji
        em = (
            " ".join(random.sample(self.emojis, min(3, len(self.emojis))))
            if self.emojis
            else ""
        )

        # Ghép BASE_TEXT + text đã style + emoji
        parts = [x for x in [base, styled_text, em] if x]
        if not parts:
            chars = string.ascii_letters + string.digits
            return "".join(random.choice(chars) for _ in range(20))
        return " ".join(parts)

    def random_image(self):
        folder = self.entry_img.get().strip() or DEFAULT_IMAGE_FOLDER
        try:
            files = [
                f
                for f in os.listdir(folder)
                if f.lower().endswith((".jpg", ".jpeg", ".png"))
            ]
        except FileNotFoundError:
            return None
        if not files:
            return None
        return os.path.join(folder, random.choice(files))

    # ====== UPDATE UI ======
    def update_labels(self):
        def _ui():
            self.lbl_link.config(text=f"Số link trong file: {self.link_count}")
            self.lbl_total.config(text=f"Tổng comment OK: {self.total_done}")
            with self.lock_uid:
                total = len(self.uid_counts)
                login_err = len(self.login_failed)

                # đảm bảo uid_status có đủ key
                for uid in self.uid_counts.keys():
                    self.uid_status.setdefault(uid, "Chưa chạy")

                running = sum(1 for st in self.uid_status.values() if st == "Đang chạy")
                stopped = sum(1 for st in self.uid_status.values() if st == "Đã dừng")
                notrun = total - running - stopped

            self.lbl_status.config(
                text=(
                    f"Acc chưa chạy: {notrun} | Acc đang chạy: {running} | "
                    f"Acc đã dừng: {stopped} | Login lỗi: {login_err} (Tổng: {total})"
                )
            )
            self.refresh_tree()

        self.root.after(0, _ui)

    def refresh_tree(self):
        with self.lock_uid:
            uid_items = list(self.uid_counts.items())
            tokens = dict(self.uid_tokens)
            statuses = dict(self.uid_status)
            ips = dict(self.uid_ip)
            login_counts = dict(self.uid_login_count)

        existing = {}
        for iid in self.tree.get_children():
            vals = self.tree.item(iid, "values")
            if vals:
                existing[str(vals[0])] = iid

        for uid, cnt in uid_items:
            token = tokens.get(uid, "")
            token_disp = token[:25] + "..." if len(token) > 25 else token
            status = statuses.get(uid, "Chưa chạy")
            ip = ips.get(uid, "")
            login_count = login_counts.get(uid, 0)
            new_vals = (uid, token_disp, str(cnt), str(login_count), ip, status)

            if uid in existing:
                iid = existing.pop(uid)
                cur_vals = tuple(self.tree.item(iid, "values"))
                if cur_vals != new_vals:
                    self.tree.item(iid, values=new_vals)
            else:
                self.tree.insert("", "end", values=new_vals)

        for iid in existing.values():
            self.tree.delete(iid)

    # ====== context menu bảng UID ======
    def show_menu(self, event):
        row = self.tree.identify_row(event.y)
        if row and row not in self.tree.selection():
            self.tree.selection_add(row)
        try:
            self.menu.tk_popup(event.x_root, event.y_root)
        finally:
            self.menu.grab_release()

    def copy_selected_uids(self):
        uids = []
        for item in self.tree.selection():
            vals = self.tree.item(item, "values")
            if vals:
                uids.append(str(vals[0]))
        if not uids:
            return
        self.root.clipboard_clear()
        self.root.clipboard_append("\n".join(uids))

    def copy_selected_tokens(self):
        tokens = []
        with self.lock_uid:
            for item in self.tree.selection():
                vals = self.tree.item(item, "values")
                if not vals:
                    continue
                uid = str(vals[0])
                t = self.uid_tokens.get(uid, "")
                if t:
                    tokens.append(t)
        if not tokens:
            return
        self.root.clipboard_clear()
        self.root.clipboard_append("\n".join(tokens))

    def copy_all_uids(self):
        with self.lock_uid:
            uids = list(self.uid_counts.keys())
        self.root.clipboard_clear()
        self.root.clipboard_append("\n".join(uids))

    def copy_zero_uids(self):
        with self.lock_uid:
            uids = [u for u, c in self.uid_counts.items() if c == 0]
        self.root.clipboard_clear()
        self.root.clipboard_append("\n".join(uids))

    # ================== FACEBOOK HELPERS ==================
    def unlock_cookies_parallel(self, cookie_list):
        """
        Unlock nhiều cookie cùng lúc bằng threading.
        cookie_list: list of (uid, cookie) tuples
        Returns: dict of uid -> success status
        """
        if not cookie_list:
            return {}

        results = {}
        lock = threading.Lock()

        def _unlock_one(uid, cookie):
            try:
                self.log(f"[UNLOCK] UID {uid} - Đang unlock...")
                unlock.run_with_cookie(cookie)
                with lock:
                    results[uid] = True
                self.log(f"[UNLOCK] UID {uid} - Unlock thành công!")
            except Exception as e:
                with lock:
                    results[uid] = False
                self.log(f"[UNLOCK] UID {uid} - Lỗi unlock: {e}")

        threads = []
        for uid, cookie in cookie_list:
            t = threading.Thread(target=_unlock_one, args=(uid, cookie))
            threads.append(t)
            t.start()

        for t in threads:
            t.join()

        return results

    def login_cred(self, uid, pwd, fa="", proxy_key=None):
        """
        Login bằng uid|password|2FA để lấy token mới khi cookie die.
        Bắt buộc phải có proxy.
        Trả về: (token, is_rate_limit_error)
        
        Logic: 1 worker lấy proxy → tất cả dùng chung (proxy chung).
        Các key khác chỉ để dự phòng khi key chính không lấy được.
        """
        # Giới hạn số worker đang login cùng lúc = 1 (vì dùng proxy chung)
        if self.login_semaphore:
            # Chờ nếu đã đạt giới hạn
            self.login_semaphore.acquire()
            try:
                return self._do_login_cred(uid, pwd, fa, proxy_key)
            finally:
                self.login_semaphore.release()
        else:
            # Nếu chưa có semaphore (chưa khởi tạo), login trực tiếp
            return self._do_login_cred(uid, pwd, fa, proxy_key)

    def _do_login_cred(self, uid, pwd, fa="", proxy_key=None):
        """
        Thực hiện login thực tế (được gọi qua semaphore).
        Dùng proxy chung cho tất cả worker.
        Trả về: (token, is_rate_limit_error)
        """
        # Ưu tiên dùng proxy_key truyền vào, nếu không có thì dùng self.proxy_key
        use_key = proxy_key if proxy_key else self.proxy_key
        if not use_key:
            self.log("Không có proxy! Cần nhập proxy key để login lại.")
            return None, False
        
        # Dùng proxy chung (1 worker lấy, tất cả dùng - không phân biệt key)
        with self._proxy_lock:
            # Kiểm tra xem đã có proxy chưa
            if self._shared_proxy_dict:
                self.log(f"Dùng lại proxy chung: {self._shared_proxy_info}")
                proxy_dict = self._shared_proxy_dict
            else:
                # Lấy proxy mới (chỉ 1 worker gọi API, các worker khác đợi)
                proxy_dict = None
                try:
                    kiot = login.KiotProxy(use_key, self.region if self.region else 'random')
                    # 1. Thử lấy proxy hiện tại
                    proxy_data = kiot.get_current_proxy()
                    if not proxy_data:
                        # 2. Nếu không được, thử lấy proxy mới
                        proxy_data = kiot.get_new_proxy()
                    if not proxy_data:
                        # 3. Đợi 3s rồi thử lại proxy hiện tại
                        self.log("Đợi 3s rồi thử lại proxy hiện tại...")
                        time.sleep(3)
                        proxy_data = kiot.get_current_proxy()
                    
                    if proxy_data:
                        proxy_dict = kiot.get_proxy_dict('http')
                        proxy_info = kiot.get_proxy_info()
                        # Lưu proxy chung (dùng bất kể key nào)
                        self._shared_proxy_dict = proxy_dict
                        self._shared_proxy_info = proxy_info['http']
                        self.log(f"Lấy proxy mới cho pool chung: {proxy_info['http']}")
                    else:
                        self.log("Không thể lấy proxy! Vui lòng kiểm tra key proxy.")
                        return None, False
                except Exception as e:
                    self.log(f"Lỗi lấy proxy: {e}")
                    return None, False
        
        # Tạo session string
        session_str = f"{uid}|{pwd}"
        if fa:
            session_str += f"|{fa}"
        
        self.log(f"Đang login lại UID {uid}...")
        
        # Dùng proxy đã lấy (proxy chung) để login
        # login.login_parallel sẽ dùng proxy này thay vì gọi API riêng
        results = login.login_parallel(
            session_strings=[session_str],
            proxy_keys=[use_key],  # Chỉ dùng 1 key vì đã có proxy rồi
            region=self.region if self.region else 'random',
            max_workers=1,
            delay=0,
            check_die=False,
            pre_proxy=proxy_dict  # Truyền proxy đã lấy vào
        )
        
        # Lấy token từ kết quả
        for idx, result in results.items():
            if result:
                parts_result = result.split("|")
                if len(parts_result) >= 4:
                    new_token = parts_result[-1]
                    # Lấy cookie từ kết quả login (parts_result[2] là cookie)
                    cookie = parts_result[2] if len(parts_result) > 2 else ""
                    
                    if new_token.startswith("EA"):
                        self.log(f"Login lại thành công! Token: {new_token[:20]}...")
                        
                        # Chạy unlock trong thread riêng để không block việc trả token
                        if cookie:
                            def _do_unlock():
                                try:
                                    self.log(f"Đang unlock cookie cho UID {uid} (background)...")
                                    unlock.run_with_cookie(cookie)
                                    self.log(f"Unlock hoàn tất cho UID {uid}")
                                except Exception as e:
                                    self.log(f"Lỗi unlock: {e}")
                            threading.Thread(target=_do_unlock, daemon=True).start()
                        
                        return new_token, False  # Không phải lỗi rate limit
        
        self.log(f"Login lại thất bại!")
        return None, True  # Coi như lỗi rate limit để đếm

    def get_uid(self, token):
        try:
            r = requests.get(f"{BASE_URL}/me", params={"access_token": token}, timeout=15)
            j = r.json()
            if "error" in j:
                self.log("/me error:", j["error"])
                return None
            return j.get("id")
        except Exception as e:
            self.log("/me exception:", e)
            return None

    def resolve_page(self, token, required_id):
        try:
            r = requests.get(
                f"{BASE_URL}/me/accounts",
                params={"access_token": token, "limit": 200},
                timeout=20,
            )
            j = r.json()
            if "error" in j:
                self.log("me/accounts error:", j["error"])
                return None, None
            pages = j.get("data", [])
            if not pages:
                return None, None

            raw = str(required_id).strip()
            m = re.search(r"(\d{5,})", raw)
            req = m.group(1) if m else raw

            for p in pages:
                if str(p.get("id", "")).strip() == req:
                    return p["id"], p["access_token"]

            for p in pages:
                base_id = str(p.get("id", "")).strip()
                try:
                    resp = requests.get(
                        f"https://facebook.com/{base_id}",
                        allow_redirects=True,
                        timeout=15,
                    )
                    url_final = resp.url
                    mm = re.search(r"/(\d+)(?:[/?#]|$)", url_final)
                    if mm and mm.group(1) == req:
                        return p["id"], p["access_token"]
                except Exception:
                    continue
            return None, None
        except Exception as e:
            self.log("resolve_page exception:", e)
            return None, None

    def get_latest_post(self, page_id, page_token):
        try:
            r = requests.get(
                f"{BASE_URL}/{page_id}/posts",
                params={"access_token": page_token, "limit": 1, "fields": "id,created_time"},
                timeout=20,
            )
            j = r.json()
            if "error" in j:
                self.log("get_latest_post error:", j["error"])
                return None
            posts = j.get("data", [])
            if not posts:
                self.log(f"Page {page_id} chưa có bài.")
                return None
            latest = posts[0]
            pid = latest.get("id")
            created = latest.get("created_time")
            self.log(f"Latest post: {pid} (created_time={created})")
            return pid
        except Exception as e:
            self.log("get_latest_post exception:", e)
            return None

    def create_new_post(self, page_id, page_token):
        # Dùng câu post riêng, KHÔNG dùng BASE_TEXT / random_msg
        if POST_MESSAGES:
            msg = random.choice(POST_MESSAGES)
        else:
            msg = "Xin chào mọi người"

        try:
            r = requests.post(
                f"{BASE_URL}/{page_id}/feed",
                data={"message": msg, "access_token": page_token},
                timeout=20,
            )
            j = r.json()
            if "error" in j:
                self.log("create_new_post error:", j["error"])
                return None
            pid = j.get("id")
            self.log(f"Created new post: {pid} với nội dung: {msg!r}")
            return pid
        except Exception as e:
            self.log("create_new_post exception:", e)
            return None

    def init_global_post_id_for_page(self, accounts):
        """
        Tìm bài mới nhất của Page (self.page_required).
        Nếu không có thì tạo 1 bài mới (chỉ 1 lần),
        lưu vào self.fixed_post_id để TẤT CẢ luồng comment vào đó.
        """
        self.log("=== INIT GLOBAL POST ID (latest or new) ===")
        for acc in accounts:
            token = acc.get("token")
            if not token:
                continue
            page_id, page_token = self.resolve_page(token, self.page_required)
            if not page_id or not page_token:
                continue

            # 1) Thử lấy bài mới nhất
            post_id = self.get_latest_post(page_id, page_token)
            if post_id:
                self.fixed_post_id = post_id
                self.log(f"Dùng bài mới nhất: {post_id}")
                return True

            # 2) Không có bài -> tạo 1 bài
            self.log(f"Page {page_id} chưa có bài -> tạo bài mới...")
            post_id = self.create_new_post(page_id, page_token)
            if post_id:
                self.fixed_post_id = post_id
                self.log(f"Tạo bài mới cho Page {page_id}: {post_id}")
                return True

        self.log("Không tìm được Page/post hợp lệ để dùng làm POST chung.")
        return False

    def send_comment(self, post_id, page_token, proxy_dict=None):
        msg = self.random_msg()
        img_path = self.random_image()
        files = None
        if img_path:
            try:
                files = {"source": open(img_path, "rb")}
            except Exception:
                files = None
        try:
            r = requests.post(
                f"{BASE_URL}/{post_id}/comments",
                data={"message": msg, "access_token": page_token},
                files=files,
                proxies=proxy_dict,
                timeout=30,
            )
            try:
                j = r.json()
            except Exception:
                j = {"raw": r.text}
            if "error" in j:
                e = j["error"]
                code = e.get("code")
                if code in (102, 190):
                    return None, "token_error"
                if code == 368:
                    return None, "block_368"
                return None, "fb_error"
            return j.get("id"), "ok"
        except (ConnectTimeout, ReadTimeout, RequestException):
            return None, "network_error"
        finally:
            if files and files.get("source"):
                files["source"].close()

    # ================== WORKER ==================
    def worker(self, wid, account):
        self.log(f"[W{wid}] start {account['kind']}")
        
        # Lấy UID để xác định account
        uid_for_sem = account.get("uid") or account.get("uid_cred")
        
        # Chỉ acquire semaphore một lần cho mỗi UID
        should_acquire = False
        if self._acc_semaphore and uid_for_sem:
            with self._acc_semaphore_lock:
                if uid_for_sem not in self._acc_acquired:
                    self._acc_acquired.add(uid_for_sem)
                    should_acquire = True
        
        if should_acquire:
            self._acc_semaphore.acquire()
            try:
                self._worker_inner(wid, account)
            finally:
                self._acc_semaphore.release()
                # Release xong thì bỏ khỏi set
                with self._acc_semaphore_lock:
                    self._acc_acquired.discard(uid_for_sem)
        else:
            # Worker thứ 2+ của cùng UID không cần acquire
            self._worker_inner(wid, account)

    def _worker_inner(self, wid, account):
        """Inner worker logic - được gọi sau khi có slot."""
        self.log(f"[W{wid}] running {account['kind']}")
        token_error = 0
        relogin_count = 0
        last_uid_comment_seen = 0
        stuck_relogin_count = 0  # dùng cho login lại khi bị dừng lâu
        stop_reason = ""  # Lý do dừng
        rate_limit_count = 0  # Đếm số lần lỗi rate limit

        # Stuck 30s counting - đếm số lần 30s liên tục không tăng
        stuck_30s_count = 0
        stuck_30s_last_time = 0

        # Lấy system từ config (mặc định là tf)
        duyet_system = getattr(self, 'duyet_system', 'tf')

        # đánh dấu trạng thái "Đang chạy" cho UID này (ưu tiên uid, nếu None thì dùng uid_cred)
        uid_for_state = account.get("uid") or account.get("uid_cred")
        if uid_for_state:
            with self.lock_uid:
                self.uid_status.setdefault(uid_for_state, "Chưa chạy")
                self.uid_status[uid_for_state] = "Đang chạy"
            self.update_labels()

        try:
            while True:
                with self.lock_total:
                    if not self.running:
                        break

                # đảm bảo token
                if not account.get("token"):
                    # Chỉ login lại khi có credentials (uid|pass)
                    # Token thuần (EA...) không có uid|pass nên không login lại được
                    has_cred = account.get("uid_cred") and account.get("pass")
                    if (account["kind"] == "cred" or (account["kind"] == "token" and has_cred)) and relogin_count < MAX_RELOGIN:
                        relogin_count += 1
                        
                        # Xoay proxy key khi relogin - thử key khác
                        proxy_key_for_relogin = None
                        if hasattr(self, 'proxy_keys_for_workers') and self.proxy_keys_for_workers:
                            # Xoay qua các keys
                            key_index = (wid - 1 + relogin_count) % len(self.proxy_keys_for_workers)
                            proxy_key_for_relogin = self.proxy_keys_for_workers[key_index]
                            self.log(
                                f"[W{wid}] relogin {account['uid_cred']} ({relogin_count}/{MAX_RELOGIN}) - Proxy: {proxy_key_for_relogin[:15]}..."
                            )
                        else:
                            self.log(
                                f"[W{wid}] relogin {account['uid_cred']} ({relogin_count}/{MAX_RELOGIN})"
                            )
                        
                        # Kiểm tra UID có live không trước khi login
                        uid_to_check = account.get("uid_cred")
                        if uid_to_check:
                            self.log(f"[W{wid}] Kiểm tra UID {uid_to_check} có live không...")
                            # Dùng proxy chung nếu có
                            proxy_for_check = self._shared_proxy_dict if hasattr(self, '_shared_proxy_dict') else None
                            is_live = check_uid_live(uid_to_check, proxy_for_check)
                            if is_live is False:
                                self.log(f"[W{wid}] UID {uid_to_check} ĐÃ DIE! Xóa khỏi danh sách, không login.")
                                stop_reason = "UID die (không live)"
                                account["_stop_reason"] = stop_reason
                                break
                            elif is_live is None:
                                self.log(f"[W{wid}] Không kiểm tra được UID {uid_to_check}, vẫn tiếp tục login.")
                        
                        t, is_rate_limit = self.login_cred(account["uid_cred"], account["pass"], account["fa"], proxy_key_for_relogin)
                        if not t:
                            # Nếu là lỗi rate limit, tăng đếm
                            if is_rate_limit:
                                rate_limit_count += 1
                                self.log(f"[W{wid}] Rate limit lần {rate_limit_count}/2 cho UID {account['uid_cred']}")
                                if rate_limit_count >= 2:
                                    self.log(f"[W{wid}] Dừng vì quá 2 lần rate limit!")
                                    stop_reason = "Rate limit quá 2 lần"
                                    account["_stop_reason"] = stop_reason
                                    break
                            time.sleep(2)
                            continue
                        account["token"] = t
                        # Tăng số lần login
                        uid_cred = account.get("uid_cred")
                        if uid_cred:
                            with self.lock_uid:
                                self.uid_login_count[uid_cred] = self.uid_login_count.get(uid_cred, 0) + 1
                    else:
                        stop_reason = "Không có token sau nhiều lần relogin"
                        account["_stop_reason"] = stop_reason
                        break

                token = account["token"]

                # uid - dùng uid_cred làm key chính
                uid_cred = account.get("uid_cred")
                if not account.get("uid"):
                    uid = self.get_uid(token) or f"unknown_{wid}"
                    account["uid"] = uid
                    uid_for_state = uid_cred or uid
                    with self.lock_uid:
                        # Cập nhật tất cả dict với uid_cred làm key
                        key = uid_cred or uid
                        self.uid_counts.setdefault(key, 0)
                        self.uid_tokens.setdefault(key, token)
                        self.uid_last.setdefault(key, 0)
                        self.uid_status.setdefault(key, "Đang chạy")
                    self.update_labels()

                uid = account.get("uid")

                # phát hiện "không tăng comment" (stuck)
                with self.lock_uid:
                    cur_cnt = self.uid_counts.get(uid, 0)
                    last_time = self.uid_last.get(uid, 0)

                if cur_cnt > last_uid_comment_seen:
                    # có tăng comment -> reset đếm stuck
                    last_uid_comment_seen = cur_cnt
                    stuck_relogin_count = 0
                    stuck_30s_count = 0
                    stuck_30s_last_time = 0
                else:
                    # Không tăng comment - kiểm tra thời gian
                    if last_time > 0:
                        time_since_last = time.time() - last_time
                        
                        # Đếm stuck 30s: mỗi khi đạt >= 30 giây mà không tăng
                        if time_since_last >= STUCK_30S_THRESHOLD:
                            # Reset timer để đếm lần tiếp theo
                            stuck_30s_last_time = time.time()
                            stuck_30s_count += 1
                            
                            self.log(f"[W{wid}] Stuck 30s lần {stuck_30s_count}/{STUCK_30S_COUNT} (tổng {int(time_since_last)}s không tăng)")
                            
                            # Sau 5 lần 30s liên tục không tăng -> check token
                            if stuck_30s_count >= STUCK_30S_COUNT:
                                self.log(f"[W{wid}] Đạt {STUCK_30S_COUNT} lần 30s không tăng -> Check token...")
                                
                                # Lấy authorization từ config
                                duyet_auth = getattr(self, 'duyet_auth', '')
                                worker_id = account.get("uid")  # Dùng uid làm worker_id
                                token_to_check = account.get("token", "")
                                
                                if not duyet_auth or not worker_id:
                                    self.log(f"[W{wid}] Thiếu auth/worker_id, dừng.")
                                    stop_reason = "Thiếu auth/worker_id để check token"
                                    account["_stop_reason"] = stop_reason
                                    break
                                
                                # Check token live/die
                                is_token_live, token_msg = check_token_live(
                                    token_to_check, 
                                    cookies="1", 
                                    authorization=duyet_auth, 
                                    system=duyet_system
                                )
                                self.log(f"[W{wid}] Check token: {token_msg} (live={is_token_live})")
                                
                                if not is_token_live:
                                    # Token die -> Check OK ratio
                                    self.log(f"[W{wid}] Token die -> Check tỉ lệ OK...")
                                    ok_ratio, total, success, failure, ratio_msg = check_token_ok_ratio(
                                        token_to_check,
                                        worker_id,
                                        duyet_auth,
                                        duyet_system
                                    )
                                    self.log(f"[W{wid}] OK ratio: {ok_ratio:.1f}% ({success}/{total}) - {ratio_msg}")
                                    
                                    if ok_ratio >= 90:
                                        # OK >= 90% -> Dừng hẳn
                                        self.log(f"[W{wid}] OK ratio {ok_ratio:.1f}% >= 90% -> Dừng hẳn!")
                                        stop_reason = f"Token die, OK ratio {ok_ratio:.1f}% >= 90%"
                                        account["_stop_reason"] = stop_reason
                                        break
                                    else:
                                        # OK < 90% (bao gồm 0%) -> Đổi token và duyệt
                                        self.log(f"[W{wid}] OK ratio {ok_ratio:.1f}% < 90% -> Đổi token và duyệt...")
                                        stuck_30s_count = 0  # Reset đếm
                                        
                                        # Login lại để đổi token
                                        has_cred = account.get("uid_cred") and account.get("pass")
                                        if account["kind"] == "cred" or (account["kind"] == "token" and has_cred):
                                            # Xoay proxy key khi relogin
                                            proxy_key_for_relogin = None
                                            if hasattr(self, 'proxy_keys_for_workers') and self.proxy_keys_for_workers:
                                                key_index = (wid - 1 + relogin_count) % len(self.proxy_keys_for_workers)
                                                proxy_key_for_relogin = self.proxy_keys_for_workers[key_index]
                                            
                                            t, is_rate_limit = self.login_cred(
                                                account["uid_cred"], account["pass"], account["fa"], proxy_key_for_relogin
                                            )
                                            if t:
                                                account["token"] = t
                                                account["page_id"] = None
                                                account["page_token"] = None
                                                key = account.get("uid_cred") or uid
                                                with self.lock_uid:
                                                    self.uid_tokens[key] = t
                                                self.log(f"[W{wid}] Đổi token thành công, tiếp tục...")
                                                continue
                                            else:
                                                self.log(f"[W{wid}] Đổi token thất bại, dừng.")
                                                stop_reason = "Đổi token thất bại"
                                                account["_stop_reason"] = stop_reason
                                                break
                                        else:
                                            # Không có credentials để đổi token -> Dừng
                                            self.log(f"[W{wid}] Không có credentials để đổi token, dừng.")
                                            stop_reason = "OK < 90% nhưng không có credentials để đổi token"
                                            account["_stop_reason"] = stop_reason
                                            break
                                else:
                                    # Token live -> Check OK ratio
                                    self.log(f"[W{wid}] Token live -> Check tỉ lệ OK...")
                                    ok_ratio, total, success, failure, ratio_msg = check_token_ok_ratio(
                                        token_to_check,
                                        worker_id,
                                        duyet_auth,
                                        duyet_system
                                    )
                                    self.log(f"[W{wid}] OK ratio: {ok_ratio:.1f}% ({success}/{total}) - {ratio_msg}")
                                    
                                    if ok_ratio >= 90:
                                        # OK >= 90% -> Dừng hẳn
                                        self.log(f"[W{wid}] Token live, OK ratio {ok_ratio:.1f}% >= 90% -> Dừng hẳn!")
                                        stop_reason = f"Token live, OK ratio {ok_ratio:.1f}% >= 90%"
                                        account["_stop_reason"] = stop_reason
                                        break
                                    else:
                                        # OK < 90% -> Tiếp tục chạy (reset stuck count)
                                        self.log(f"[W{wid}] Token live, OK ratio {ok_ratio:.1f}% < 90% -> Tiếp tục...")
                                        stuck_30s_count = 0
                                        stuck_30s_last_time = time.time()
                                        continue
                    
                    # Logic cũ: đã unlock liên tục mà vẫn không tăng -> xử lý dừng / login lại
                    if last_time > 0 and time.time() - last_time > UID_ACTIVE_TIMEOUT:
                        # đã unlock liên tục mà vẫn không tăng -> xử lý dừng / login lại
                        # Chỉ login lại khi có credentials (uid|pass)
                        has_cred = account.get("uid_cred") and account.get("pass")
                        if account["kind"] == "cred" or (account["kind"] == "token" and has_cred):
                            if stuck_relogin_count >= MAX_RELOGIN:
                                self.log(
                                    f"[W{wid}] UID {uid} không tăng comment sau nhiều lần login lại, dừng."
                                )
                                stop_reason = "Không tăng comment sau nhiều lần login lại"
                                account["_stop_reason"] = stop_reason
                                break
                            stuck_relogin_count += 1
                            self.log(
                                f"[W{wid}] UID {uid} dừng lâu -> login lại "
                                f"({stuck_relogin_count}/{MAX_RELOGIN})."
                            )
                            
                            # Kiểm tra UID có live không trước khi login
                            uid_to_check = account.get("uid_cred")
                            if uid_to_check:
                                self.log(f"[W{wid}] Kiểm tra UID {uid_to_check} có live không...")
                                proxy_for_check = self._shared_proxy_dict if hasattr(self, '_shared_proxy_dict') else None
                                is_live = check_uid_live(uid_to_check, proxy_for_check)
                                if is_live is False:
                                    self.log(f"[W{wid}] UID {uid_to_check} ĐÃ DIE! Xóa khỏi danh sách, không login.")
                                    stop_reason = "UID die (không live)"
                                    account["_stop_reason"] = stop_reason
                                    break
                                elif is_live is None:
                                    self.log(f"[W{wid}] Không kiểm tra được UID {uid_to_check}, vẫn tiếp tục login.")
                            
                            t, is_rate_limit = self.login_cred(
                                account["uid_cred"], account["pass"], account["fa"]
                            )
                            if not t:
                                # Nếu là lỗi rate limit, tăng đếm
                                if is_rate_limit:
                                    rate_limit_count += 1
                                    self.log(f"[W{wid}] Rate limit lần {rate_limit_count}/2 cho UID {account.get('uid_cred', uid)}")
                                    if rate_limit_count >= 2:
                                        self.log(f"[W{wid}] Dừng vì quá 2 lần rate limit!")
                                        stop_reason = "Rate limit quá 2 lần"
                                        account["_stop_reason"] = stop_reason
                                        break
                                time.sleep(3)
                                continue
                            account["token"] = t
                            account["page_id"] = None
                            account["page_token"] = None
                            # Dùng uid_cred làm key
                            key = account.get("uid_cred") or uid
                            with self.lock_uid:
                                self.uid_tokens[key] = t
                            continue
                        else:
                            # token raw: unlock đã chạy mỗi 10s mà vẫn không tăng -> dừng hẳn
                            self.log(
                                f"[W{wid}] UID {uid} (token raw) không tăng comment, dừng."
                            )
                            stop_reason = "Token raw không tăng comment"
                            account["_stop_reason"] = stop_reason
                            break

                # page
                if not account.get("page_id") or not account.get("page_token"):
                    pid, ptok = self.resolve_page(token, self.page_required)
                    if not pid or not ptok:
                        token_error += 1
                        if token_error > MAX_TOKEN_ERROR:
                            stop_reason = "Lỗi token quá nhiều lần"
                            account["_stop_reason"] = stop_reason
                            break
                        account["token"] = None
                        continue
                    account["page_id"], account["page_token"] = pid, ptok

                page_id, page_token = account["page_id"], account["page_token"]

                # dùng POST ID chung đã được tạo từ trước
                post_id = self.fixed_post_id
                if not post_id:
                    self.log(f"[W{wid}] Không có POST ID global, dừng.")
                    stop_reason = "Không có POST ID global"
                    account["_stop_reason"] = stop_reason
                    break

                # Lấy proxy cho worker này (mỗi worker có proxy riêng)
                proxy_dict = account.get("proxy_dict")
                
                # Lưu IP từ proxy
                if proxy_dict:
                    proxy_url = proxy_dict.get('http', proxy_dict.get('https', ''))
                    if proxy_url:
                        ip = proxy_url.replace('http://', '').replace('https://', '').split(':')[0]
                        with self.lock_uid:
                            self.uid_ip[uid] = ip
                
                # Gửi comment (có dùng proxy)
                with self.lock_total:
                    idx = self.total_done + 1
                self.log(f"[W{wid}] comment #{idx} -> {post_id}")
                cid, status = self.send_comment(post_id, page_token, proxy_dict)

                if status == "ok" and cid:
                    with self.lock_file:
                        path = self.output_file
                        # đảm bảo thư mục tồn tại
                        os.makedirs(os.path.dirname(path), exist_ok=True)
                        with open(path, "a", encoding="utf-8") as f:
                            f.write(cid + "\n")
                        self.link_count += 1

                    with self.lock_total:
                        self.total_done += 1
                        cur = self.total_done
                    with self.lock_uid:
                        self.uid_counts[uid] = self.uid_counts.get(uid, 0) + 1
                        self.uid_last[uid] = time.time()
                    self.log(f"[W{wid}] OK #{cur}")
                    self.update_labels()

                elif status == "token_error":
                    token_error += 1
                    # Kiểm tra có credentials để login lại không
                    has_cred = account.get("uid_cred") and account.get("pass")
                    can_relogin = (account["kind"] == "cred" or (account["kind"] == "token" and has_cred))
                    
                    if token_error > MAX_TOKEN_ERROR:
                        stop_reason = "Lỗi token quá nhiều lần"
                        account["_stop_reason"] = stop_reason
                        break
                    if not can_relogin:
                        # Token thuần không có credentials, dừng ngay
                        stop_reason = "Token die, không có credentials để login lại"
                        account["_stop_reason"] = stop_reason
                        self.log(f"[W{wid}] Token die, không thể login lại (không có uid|pass)")
                        break
                    account["token"] = None
                    continue

                elif status == "block_368":
                    self.log(f"[W{wid}] block 368, stop")
                    # Đánh dấu account là blocked
                    account["status"] = "BLOCKED_368"
                    account["_stop"] = True
                    stop_reason = "Block 368"
                    account["_stop_reason"] = stop_reason
                    break

                elif status == "network_error":
                    self.log(f"[W{wid}] network error, retry...")
                    time.sleep(2)

                # sleep
                with self.lock_total:
                    if not self.running:
                        stop_reason = "Đã dừng (running=False)"
                        account["_stop_reason"] = stop_reason
                        break
                try:
                    smin = int(self.sleep_min)
                    smax = int(self.sleep_max)
                except ValueError:
                    smin, smax = 1, 5
                delay = random.randint(smin, smax)
                for _ in range(delay):
                    with self.lock_total:
                        if not self.running:
                            stop_reason = "Đã dừng (running=False)"
                            account["_stop_reason"] = stop_reason
                            return
                    time.sleep(1)

        except Exception as e:
            self.log(f"[W{wid}] Exception: {e}")
            stop_reason = f"Lỗi Exception: {str(e)[:50]}"
            account["_stop_reason"] = stop_reason

        finally:
            uid_for_state = account.get("uid") or account.get("uid_cred")
            with self.lock_total:
                self.active_workers -= 1
                if self.active_workers <= 0:
                    self.running = False

            # giảm số worker còn lại cho account này, nếu 0 -> UID đã dừng
            if uid_for_state:
                with self.lock_uid:
                    cur = account.get("_workers", 1) - 1
                    account["_workers"] = cur
                    if cur <= 0:
                        # Hiển thị trạng thái với lý do cụ thể
                        status_text = f"Đã dừng - {stop_reason}" if stop_reason else "Đã dừng"
                        self.uid_status[uid_for_state] = status_text

            self.update_labels()
            reason_msg = f" - {stop_reason}" if stop_reason else ""
            self.log(f"[W{wid}] stop{reason_msg}")

    # ================== CHUẨN BỊ ACCOUNTS ==================
    def prepare_and_run(self, lines):
        accounts = []
        self.login_failed.clear()
        
        # Danh sách các cookie cần unlock (sẽ unlock đa luồng sau khi xử lý xong)
        cookies_to_unlock = []
        
        # Lấy proxy keys từ config (danh sách, mỗi key một dòng)
        proxy_keys_input = self.proxy_keys_text.get("1.0", "end").strip()
        proxy_keys = [key.strip() for key in proxy_keys_input.split("\n") if key.strip()]
        proxy_key = proxy_keys[0] if proxy_keys else ""
        region = self.region_var.get()
        
        # Lấy duyet auth và system từ UI
        self.duyet_auth = self.duyet_auth_var.get().strip()
        self.duyet_system = self.duyet_system_var.get().strip() or "tf"
        self.log(f"Config duyet: auth={self.duyet_auth[:20] if self.duyet_auth else 'None'}..., system={self.duyet_system}")
        
        # Proxy cho việc login (nếu có)
        proxy_dict = None
        if proxy_key:
            try:
                kiot = login.KiotProxy(proxy_key, region)
                # Thử lấy proxy: current trước, nếu lỗi thì new, nếu lỗi nữa thì thử lại current (delay 3s)
                proxy_dict = kiot.get_current_proxy()
                if not proxy_dict:
                    self.log("Lấy proxy current thất bại, thử get_new_proxy...")
                    proxy_dict = kiot.get_new_proxy()
                if not proxy_dict:
                    self.log("Lấy proxy new thất bại, đợi 3s rồi thử lại get_current_proxy...")
                    time.sleep(3)
                    proxy_dict = kiot.get_current_proxy()
                
                if proxy_dict:
                    self.log(f"Đã lấy proxy: {proxy_dict.get('http', proxy_dict.get('https', ''))[:60]}...")
                else:
                    self.log("Lỗi: Không thể lấy proxy - Bắt buộc phải có proxy để login!")
                    self.preparing = False
                    self.root.after(0, lambda: self.btn_start.config(text="START", state="normal"))
                    messagebox.showerror("Lỗi Proxy", "Không thể lấy proxy. Vui lòng kiểm tra proxy key.", parent=self.root)
                    return
            except Exception as e:
                self.log(f"Lỗi lấy proxy: {e}")
                self.preparing = False
                self.root.after(0, lambda: self.btn_start.config(text="START", state="normal"))
                messagebox.showerror("Lỗi Proxy", f"Không thể lấy proxy: {e}", parent=self.root)
                return

        # Bước 1: Phân loại accounts
        # - Token trực tiếp (EA...) → chạy luôn
        # - Session có cookie+token valid → dùng luôn  
        # - Session cần login → thu thập vào list để batch login
        sessions_to_login = []  # (uid, pwd, fa, cookie_raw, line) tuples
        
        for line in lines:
            line = line.strip()
            if not line:
                continue
                
            # Nếu bắt đầu bằng EA -> là token, chạy luôn
            if line.upper().startswith("EA"):
                acc = {
                    "kind": "token",
                    "uid_cred": None,
                    "pass": None,
                    "fa": None,
                    "token": line,
                    "uid": None,
                    "page_id": None,
                    "page_token": None,
                    "cookie": "",
                    "proxy_dict": proxy_dict,
                }
                accounts.append(acc)
                continue
                
            # Nếu có dấu | -> parse session
            if "|" in line:
                parts = line.split("|")
                if len(parts) < 2:
                    self.login_failed.append(line)
                    continue

                uid = parts[0].strip()
                pwd = parts[1].strip()

                if not uid.isdigit():
                    self.log(f"UID không hợp lệ: {uid}")
                    self.login_failed.append(line)
                    continue

                fa = ""
                cookie_raw = ""

                if len(parts) >= 3:
                    p3 = parts[2].strip()
                    if p3:
                        if "c_user=" in p3 and "datr=" in p3:
                            cookie_raw = p3
                        elif len(p3) == 32 and p3.isupper():
                            fa = p3
                
                if not cookie_raw:
                    for i in range(3, len(parts)):
                        v = parts[i].strip()
                        if "c_user=" in v and "datr=" in v:
                            cookie_raw = v
                            break

                # Kiểm tra có cookie+token valid không
                has_valid_cookie = bool(cookie_raw)
                has_valid_token = False
                for i in range(3, len(parts)):
                    v = parts[i].strip()
                    if v.upper().startswith("EA"):
                        has_valid_token = True
                        break
                
                # Nếu có cookie+token valid -> dùng luôn
                if has_valid_cookie and has_valid_token:
                    existing_token = parts[-1].strip()
                    self.log(f"[LOGIN] UID {uid} - Sử dụng token có sẵn...")
                    
                    # Thu thập cookie để unlock đa luồng sau
                    if cookie_raw:
                        cookies_to_unlock.append((uid, cookie_raw))
                    
                    acc = {
                        "kind": "token",
                        "uid_cred": uid,
                        "pass": pwd,
                        "fa": fa,
                        "token": existing_token,
                        "uid": None,
                        "page_id": None,
                        "page_token": None,
                        "cookie": cookie_raw,
                        "proxy_dict": proxy_dict,
                    }
                    accounts.append(acc)
                    continue
                
                # Cần login -> thu thập vào list
                sessions_to_login.append((uid, pwd, fa, cookie_raw, line))

        # Bước 2: Batch login tất cả sessions cần login
        if sessions_to_login:
            self.log(f"[BATCH LOGIN] Đăng nhập {len(sessions_to_login)} accounts...")
            
            # Tạo session strings
            session_strings = []
            for uid, pwd, fa, cookie_raw, line in sessions_to_login:
                session_str = f"{uid}|{pwd}"
                if fa:
                    session_str += f"|{fa}"
                if cookie_raw:
                    session_str += f"|{cookie_raw}"
                session_strings.append(session_str)
            
            # Gọi login_parallel 1 lần với tất cả sessions
            max_workers_login = min(len(proxy_keys), len(sessions_to_login)) if proxy_keys else 1
            results = login.login_parallel(
                session_strings=session_strings,
                proxy_keys=proxy_keys if proxy_keys else [],
                region=region,
                max_workers=max_workers_login,
                delay=1,  # 1s delay giữa các login
                check_die=False
            )
            
            # Process kết quả
            for idx, (uid, pwd, fa, cookie_raw, line) in enumerate(sessions_to_login):
                result = results.get(idx)
                if result:
                    parts_result = result.split("|")
                    if len(parts_result) >= 4:
                        new_token = parts_result[-1]
                        new_cookie = parts_result[2] if len(parts_result) > 2 else cookie_raw
                        if new_token.startswith("EA"):
                            self.log(f"[LOGIN] UID {uid} - Lấy token thành công!")
                            
                            # Thu thập cookie để unlock đa luồng sau
                            if new_cookie:
                                cookies_to_unlock.append((uid, new_cookie))
                            
                            if not hasattr(self, '_initial_login_uids'):
                                self._initial_login_uids = []
                            self._initial_login_uids.append(uid)
                            acc = {
                                "kind": "token",
                                "uid_cred": uid,
                                "pass": pwd,
                                "fa": fa,
                                "token": new_token,
                                "uid": None,
                                "page_id": None,
                                "page_token": None,
                                "cookie": new_cookie,
                                "proxy_dict": proxy_dict,
                            }
                            accounts.append(acc)
                        else:
                            self.log(f"[LOGIN] UID {uid} - Token không hợp lệ!")
                            self.login_failed.append(line)
                    else:
                        self.log(f"[LOGIN] UID {uid} - Kết quả không đúng định dạng!")
                        self.login_failed.append(line)
                else:
                    self.log(f"[LOGIN] UID {uid} - Không lấy được token!")
                    self.login_failed.append(line)

        # Unlock tất cả cookie đã thu thập bằng đa luồng
        if cookies_to_unlock:
            self.log(f"[UNLOCK] Đang unlock {len(cookies_to_unlock)} cookies bằng đa luồng...")
            self.unlock_cookies_parallel(cookies_to_unlock)
            self.log(f"[UNLOCK] Hoàn tất việc unlock đa luồng!")

        self.log("accounts ok:", len(accounts), "login_failed:", len(self.login_failed))
        if not accounts:
            def _no_acc():
                self.btn_start.config(text="START", state="normal")
                messagebox.showerror(
                    "Lỗi", "Không có account/token hợp lệ.", parent=self.root
                )
            self.preparing = False
            self.root.after(0, _no_acc)
            return

        # lấy uid chính
        for i, acc in enumerate(accounts):
            if acc["token"]:
                uid = self.get_uid(acc["token"]) or f"unknown_{i+1}"
                acc["uid"] = uid

        with self.lock_uid:
            # Dùng uid_cred làm key chính vì uid có thể None ban đầu
            self.uid_counts = {acc.get("uid_cred") or acc["uid"]: 0 for acc in accounts}
            self.uid_tokens = {acc.get("uid_cred") or acc["uid"]: (acc["token"] or "") for acc in accounts}
            self.uid_last = {acc.get("uid_cred") or acc["uid"]: 0 for acc in accounts}
            # trạng thái ban đầu: CHƯA CHẠY
            self.uid_status = {acc.get("uid_cred") or acc["uid"]: "Chưa chạy" for acc in accounts}
            self.uid_ip = {acc.get("uid_cred") or acc["uid"]: "" for acc in accounts}
            # Dùng uid_cred làm key vì uid ban đầu là None
            self.uid_login_count = {acc.get("uid_cred") or acc["uid"]: 0 for acc in accounts}
        
        # Cập nhật số lần login ban đầu (từ lần login trong prepare_and_run)
        if hasattr(self, '_initial_login_uids'):
            for uid in self._initial_login_uids:
                if uid in self.uid_login_count:
                    self.uid_login_count[uid] += 1
            del self._initial_login_uids

        self.root.after(0, lambda a=accounts, pk=proxy_key, r=region: self.after_prepare(a, pk, r))

    def after_prepare(self, accounts, proxy_key="", region="random"):
        self.preparing = False

        # Lấy danh sách proxy keys từ text widget
        proxy_keys_input = self.proxy_keys_text.get("1.0", "end").strip()
        proxy_keys = [key.strip() for key in proxy_keys_input.split("\n") if key.strip()]

        page_id = self.entry_page.get().strip()
        if not page_id:
            self.btn_start.config(text="START", state="normal")
            messagebox.showerror("Lỗi", "Chưa nhập Page ID.", parent=self.root)
            return
        self.page_required = page_id

        # Lưu proxy_key để sử dụng khi refresh proxy
        self.proxy_key = proxy_key
        self.proxy_keys = proxy_keys  # Lưu danh sách proxy keys
        self.region = region

        # Khởi tạo semaphore để giới hạn số worker login cùng lúc
        # Chỉ cần 1 slot vì 1 worker lấy proxy, tất cả dùng chung
        self.login_semaphore = threading.Semaphore(1)
        self.log("Khởi tạo semaphore: 1 slot (dùng chung proxy)")

        # Khởi tạo semaphore giới hạn số account chạy cùng lúc
        try:
            max_acc = int(self.entry_max_acc.get().strip())
        except ValueError:
            max_acc = DEFAULT_MAX_ACC
        if max_acc <= 0:
            max_acc = DEFAULT_MAX_ACC
        self._acc_semaphore = threading.Semaphore(max_acc)
        self.log(f"Khởi tạo semaphore: {max_acc} slot (giới hạn acc)")

        # build output_file thực tế
        self.output_file = self.build_output_path(self.entry_out.get().strip())
        self.sleep_min = self.entry_sleep_min.get().strip() or str(DEFAULT_SLEEP_MIN)
        self.sleep_max = self.entry_sleep_max.get().strip() or str(DEFAULT_SLEEP_MAX)

        try:
            threads_per_acc = int(self.entry_threads.get().strip())
        except ValueError:
            threads_per_acc = DEFAULT_THREADS_PER_ACC
        if threads_per_acc <= 0:
            threads_per_acc = 1

        # khởi tạo số worker cho từng account (dùng để biết khi nào "Đã dừng")
        for acc in accounts:
            acc["_workers"] = threads_per_acc

        # init POST chung: tìm bài mới nhất hoặc tạo 1 bài duy nhất
        self.fixed_post_id = None
        ok_post = self.init_global_post_id_for_page(accounts)
        if not ok_post:
            self.btn_start.config(text="START", state="normal")
            messagebox.showerror(
                "Lỗi",
                "Không tìm được bài viết để comment (không có page hoặc create post lỗi).",
                parent=self.root,
            )
            return

        self.recalc_link_count()

        n_threads = len(accounts) * threads_per_acc
        with self.lock_total:
            self.total_done = 0
            self.active_workers = n_threads
            self.running = True

        self.update_labels()
        self.btn_start.config(text="STOP", state="normal")

        # Lưu proxy keys để dùng cho relogin (xoay proxy)
        self.proxy_keys_for_workers = self.proxy_keys if self.proxy_keys else []

        wid = 0
        for acc in accounts:
            for _ in range(threads_per_acc):
                wid += 1
                threading.Thread(target=self.worker, args=(wid, acc), daemon=True).start()

        threading.Thread(target=self.monitor, daemon=True).start()

    def monitor(self):
        while True:
            time.sleep(1)
            with self.lock_total:
                if not self.running or self.active_workers <= 0:
                    self.running = False
                    break
        self.root.after(0, lambda: self.btn_start.config(text="START", state="normal"))
        self.log("ALL DONE")

    # ================== START/STOP ==================
    def start_real(self):
        with self.lock_total:
            if self.running or self.preparing:
                return

        # Check thư mục ảnh trước khi chạy
        image_folder = self.entry_img.get().strip() or DEFAULT_IMAGE_FOLDER
        try:
            img_files = [
                f
                for f in os.listdir(image_folder)
                if f.lower().endswith((".jpg", ".jpeg", ".png"))
            ]
        except FileNotFoundError:
            messagebox.showerror(
                "Lỗi",
                f"Thư mục ảnh không tồn tại:\n{image_folder}",
                parent=self.root,
            )
            return

        if not img_files:
            messagebox.showerror(
                "Lỗi",
                f"Thư mục ảnh '{image_folder}' không có file .jpg/.jpeg/.png.\n"
                f"Vui lòng chọn thư mục khác trước khi chạy.",
                parent=self.root,
            )
            return

        txt = self.txt_accounts.get("1.0", "end-1c")
        lines = [l.strip() for l in txt.splitlines() if l.strip()]
        
        # Xử lý: thay thế || thành | (xóa double pipe)
        cleaned_lines = []
        for l in lines:
            # Thay thế || bằng |
            l = l.replace("||", "|")
            cleaned_lines.append(l)
        
        # Cập nhật lại textbox nếu có thay đổi
        if cleaned_lines != lines:
            self.txt_accounts.delete("1.0", "end")
            self.txt_accounts.insert("1.0", "\n".join(cleaned_lines))
            lines = cleaned_lines
        
        if not lines:
            messagebox.showerror("Lỗi", "Chưa nhập token hoặc uid|pass|2FA.", parent=self.root)
            return

        with self.lock_total:
            self.preparing = True
            self.total_input_accounts = len(lines)

        self.btn_start.config(text="ĐANG CHUẨN BỊ...", state="disabled")
        threading.Thread(target=self.prepare_and_run, args=(lines,), daemon=True).start()

    def start_stop(self):
        with self.lock_total:
            r, p = self.running, self.preparing
        if p:
            return
        if r:
            with self.lock_total:
                self.running = False
            self.btn_start.config(text="START", state="normal")
        else:
            self.start_real()

    def on_close(self):
        # Hàm này dùng khi đóng sub-tab
        with self.lock_total:
            self.running = False
            self.preparing = False
        self.save_config()


# ================== QUẢN LÝ NHIỀU SUB-TAB TRONG 1 COMMENT PAGE ==================
class CommentTabManager:
    """
    Bên trong 1 tab chính "Comment Page" ở all.py:
    - Một ttk.Notebook nội bộ
    - Nhiều sub-tab (Tab 1, Tab 2, ...) mỗi sub-tab là 1 App riêng
    - Tab đặc biệt "+" để thêm tab
    - Chuột phải lên TAB ĐANG CHUỘT PHẢI để Đổi tên / Đóng đúng tab đó
    """
    def __init__(self, root: tk.Tk, container: tk.Widget):
        self.root = root
        self.container = container

        self.nb = ttk.Notebook(container)
        self.nb.pack(fill="both", expand=True)

        self.app_by_frame = {}
        # lưu id tab cuối cùng được right-click
        self._rclick_tab_id = None

        # tab "+"
        self.plus_tab = ttk.Frame(self.nb)
        self.nb.add(self.plus_tab, text="+")

        # menu chuột phải trên thanh tab
        self.menu = tk.Menu(self.nb, tearoff=0)
        self.menu.add_command(label="Đổi tên tab", command=self.rename_current_tab)
        self.menu.add_command(label="Đóng tab", command=self.close_current_tab)

        self.nb.bind("<<NotebookTabChanged>>", self.on_tab_changed)
        self.nb.bind("<Button-3>", self.on_tab_right_click)

        first_frame = self.add_new_tab()
        self.nb.select(first_frame)

    def _generate_default_tab_name(self) -> str:
        existing_titles = [
            self.nb.tab(tab_id, "text")
            for tab_id in self.nb.tabs()
            if tab_id != str(self.plus_tab)
        ]
        n = 1
        while True:
            name = f"Tab {n}"
            if name not in existing_titles:
                return name
            n += 1

    def add_new_tab(self, title: str = None):
        if title is None:
            title = self._generate_default_tab_name()

        frame = ttk.Frame(self.nb)
        plus_index = self.nb.index(self.plus_tab)
        self.nb.insert(plus_index, frame, text=title)

        app = App(self.root, frame, tab_title=title)
        self.app_by_frame[frame] = app

        return frame

    def on_tab_changed(self, event=None):
        sel = self.nb.select()
        if sel == str(self.plus_tab):
            new_frame = self.add_new_tab()
            self.nb.select(new_frame)

    def on_tab_right_click(self, event):
        """
        Chuột phải: XÁC ĐỊNH TAB DƯỚI CON TRỎ, lưu vào self._rclick_tab_id
        Menu sẽ tác động đúng tab này, không phụ thuộc tab đang select.
        """
        try:
            # lấy index tab tại vị trí chuột
            tab_index = self.nb.index(f"@{event.x},{event.y}")
        except tk.TclError:
            return  # click ra ngoài vùng tab

        tab_ids = self.nb.tabs()
        if tab_index < 0 or tab_index >= len(tab_ids):
            return

        tab_id = tab_ids[tab_index]
        self._rclick_tab_id = tab_id  # lưu lại để rename/close dùng

        frame = self.nb.nametowidget(tab_id)

        # Nếu là tab "+" thì disable menu
        if frame is self.plus_tab:
            self.menu.entryconfig("Đổi tên tab", state="disabled")
            self.menu.entryconfig("Đóng tab", state="disabled")
        else:
            self.menu.entryconfig("Đổi tên tab", state="normal")
            self.menu.entryconfig("Đóng tab", state="normal")

        try:
            self.menu.tk_popup(event.x_root, event.y_root)
        finally:
            self.menu.grab_release()

    def _get_menu_target_frame(self):
        """
        Lấy frame tab mục tiêu cho menu chuột phải:
        - Ưu tiên tab vừa được chuột phải (_rclick_tab_id)
        - Fallback: tab đang select (phòng hờ)
        """
        tab_id = self._rclick_tab_id or self.nb.select()
        if not tab_id:
            return None
        try:
            frame = self.nb.nametowidget(tab_id)
        except Exception:
            return None
        return frame

    def rename_current_tab(self):
        frame = self._get_menu_target_frame()
        if not frame or frame is self.plus_tab:
            self._rclick_tab_id = None
            return

        current_text = self.nb.tab(frame, "text")
        new_name = simpledialog.askstring(
            "Đổi tên tab",
            "Nhập tên mới:",
            initialvalue=current_text,
            parent=self.root,
        )
        if not new_name:
            self._rclick_tab_id = None
            return

        self.nb.tab(frame, text=new_name)
        app = self.app_by_frame.get(frame)
        if app:
            app.tab_title = new_name  # log dùng tên mới, config path giữ nguyên (muốn rename file config thì làm thêm)

        # reset target sau khi dùng xong
        self._rclick_tab_id = None

    def close_current_tab(self):
        frame = self._get_menu_target_frame()
        if not frame or frame is self.plus_tab:
            self._rclick_tab_id = None
            return

        app = self.app_by_frame.pop(frame, None)
        if app:
            app.on_close()

        self.nb.forget(frame)

        # reset target
        self._rclick_tab_id = None

        # nếu không còn tab nào (ngoài '+') thì tạo mới
        tabs = [t for t in self.nb.tabs() if t != str(self.plus_tab)]
        if not tabs:
            new_frame = self.add_new_tab()
            self.nb.select(new_frame)


# ================== Plugin attach(app) ==================
def attach(app, tab_title: str = "Comment Page"):
    """
    Gắn 1 "Comment Page" vào app.tab_control (FBToolApp trong all.py),
    bên trong có Notebook con để quản lý nhiều sub-tab chạy độc lập.
    """
    frame = ttk.Frame(app.tab_control)
    app.tab_control.add(frame, text=tab_title)
    # Tạo CommentTabManager dùng root chính của app
    CommentTabManager(app.root, frame)
