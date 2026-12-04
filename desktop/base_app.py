# -*- coding: utf-8 -*-
import os
import re
import json
import subprocess
import requests
import random
import threading
import time
import queue
from datetime import datetime, timedelta, timezone
from concurrent.futures import ThreadPoolExecutor, as_completed
from itertools import cycle
import tkinter as tk
from tkinter import ttk, messagebox
from tkinter.scrolledtext import ScrolledText
from typing import List, Tuple, Optional

# ================== CHẠY FILE NÀY ==================
# python getid_app.py
#
# Yêu cầu:
#   - pages_id.txt  (mỗi dòng 1 page_id)
# Output:
#   - postidfull.txt      (owner_postid)
#   - linkfull.txt        (permalink_url?...comment_id=)
#   - check.txt (hoặc file check bạn đặt)
#   - getid_config.json (lưu config + Token Quét tự lưu)

# ======== Tham số UI ========
UI_DRAIN_MS = 300
FILE_WATCH_MS = 1000
TOKEN_AUTOSAVE_DEBOUNCE_MS = 450

# ======== Cấu hình ========
CONFIG_FILE = "getid_config.json"
DEFAULT_CFG = {
    "target": 0,
    "cutoff_days": 3,
    "repeat_write": 1,
    "num_workers": 16,
    "check_file": "check.txt",
    "min_count": 2000,
    "max_count": 10000,
    "auto_maintain": True,

    # Chỉ cần tổng điểm (total / score)
    "min_score": 0,

    # Token quét lưu trong config (không dùng file cookie_token.txt)
    # mỗi dòng: cookie|access_token
    "cookie_tokens_text": ""
}


def load_cfg() -> dict:
    try:
        with open(CONFIG_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
        out = DEFAULT_CFG.copy()
        for k, v in DEFAULT_CFG.items():
            out[k] = data.get(k, v)
        return out
    except Exception:
        return DEFAULT_CFG.copy()


def save_cfg(cfg: dict):
    out = DEFAULT_CFG.copy()
    out.update(cfg or {})
    with open(CONFIG_FILE, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=2)


# =============== TIỆN ÍCH FILE ===============
def atomic_append(path: str, lines: List[str]):
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "a", encoding="utf-8") as f:
        for line in lines:
            f.write(line)
        f.flush()
        try:
            os.fsync(f.fileno())
        except Exception:
            pass


class FastLineCounter:
    """Đếm dòng an toàn khi file có thể bị khóa (Excel/Editor)."""
    def __init__(self, path: str):
        self.path = path
        self.count = 0
        self._last_size = 0
        self._last_mtime = 0

    def tick(self) -> int:
        try:
            st = os.stat(self.path)
        except FileNotFoundError:
            self.count = 0
            self._last_size = 0
            self._last_mtime = 0
            return self.count
        except PermissionError:
            return self.count

        changed = (st.st_mtime != self._last_mtime) or (st.st_size != self._last_size)
        if not changed:
            return self.count

        if st.st_size >= self._last_size:
            try:
                with open(self.path, "rb") as f:
                    f.seek(self._last_size)
                    data = f.read()
                self.count += data.count(b"\n")
                self._last_size = st.st_size
                self._last_mtime = st.st_mtime
            except PermissionError:
                return self.count
        else:
            try:
                with open(self.path, "rb") as f:
                    self.count = sum(1 for _ in f)
                self._last_size = st.st_size
                self._last_mtime = st.st_mtime
            except PermissionError:
                return self.count

        return self.count


def get_file_line_count(path: str) -> int:
    try:
        with open(path, "r", encoding="utf-8") as f:
            return sum(1 for _ in f)
    except Exception:
        return 0


# ================== COLLECTOR ==================
stop_flag = threading.Event()


class Check:
    """Fallback HTML (chỉ dùng khi Graph API lỗi)"""
    def __init__(self):
        self.httpx = requests.Session()
        self.header_get = {
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,image/apng,*/*;q=0.8,application/signed-exchange;v=b3;q=0.7",
            "Accept-Encoding": "gzip, deflate, br, zstd",
            "Accept-Language": "vi",
            "Dpr": "1",
            "Priority": "u=0, i",
            "Sec-Ch-Prefers-Color-Scheme": "light",
            "Sec-Ch-Ua": '"Not;A=Brand";v="99", "Google Chrome";v="139", "Chromium";v="139"',
            "Sec-Ch-Ua-Full-Version-List": '"Not;A=Brand";v="99.0.0.0", "Google Chrome";v="139.0.7258.128","Chromium";v="139.0.7258.128"',
            "Sec-Ch-Ua-Mobile": "?0",
            "Sec-Ch-Ua-Platform": '"Windows"',
            "sec-ch-ua-platform-version": '"10.0.0"',
            "sec-fetch-dest": "document",
            "sec-fetch-mode": "navigate",
            "sec-fetch-site": "none",
            "sec-fetch-user": "?1",
            "upgrade-insecure-requests": "1",
            "user-agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit(537.36) Chrome/139.0.0.0 Safari/537.36",
        }

    def convert_number(self, s: str) -> int:
        s = s.strip().replace(",", ".")
        if s.endswith("K"):
            return int(float(s[:-1]) * 1000)
        if s.endswith("M"):
            return int(float(s[:-1]) * 1_000_000)
        if s.endswith("B"):
            return int(float(s[:-1]) * 1_000_000_000)
        return int(float(s))

    def checking(self, link: str) -> Tuple[int, int, int, int]:
        """
        Trả về (likes, comments, shares, score) bằng cách parse HTML (cũ).
        score = likes + comments*2 + shares*3
        (Giờ chỉ dùng fallback khi Graph API fail thật sự.)
        """
        try:
            res = self.httpx.get(link, headers=self.header_get, timeout=30).text
        except Exception:
            return 0, 0, 0, 0

        likes = comments = shares = 0

        # Like
        m = re.search(r'<span class="x135b78x">([\d,.KMB]+)</span>', res)
        if m:
            try:
                likes = self.convert_number(m.group(1))
            except Exception:
                likes = 0

        # Comment
        m = re.search(r'>([\d,.KMB]+)[^<]*(comments|bình luận)<', res, re.I)
        if m:
            try:
                comments = self.convert_number(m.group(1))
            except Exception:
                comments = 0

        # Share
        m = re.search(r'>([\d,.KMB]+)[^<]*(shares|lượt chia sẻ)<', res, re.I)
        if m:
            try:
                shares = self.convert_number(m.group(1))
            except Exception:
                shares = 0

        score = likes + comments * 2 + shares * 3
        return likes, comments, shares, score


def parse_cookie_tokens_text(text: str) -> List[Tuple[str, str]]:
    pairs: List[Tuple[str, str]] = []
    for ln in (text or "").splitlines():
        ln = ln.strip()
        if not ln:
            continue
        parts = ln.split("|")
        if len(parts) >= 2:
            cookie = parts[0].strip()
            token = parts[-1].strip()
            if cookie and token:
                pairs.append((cookie, token))
    return pairs


# token cache (lấy từ editor/config)
cookie_tokens: List[Tuple[str, str]] = []


def make_headers(c):
    return {"cookie": c, "user-agent": "Mozilla/5.0"}


def get_posts(user_id: str, cookies: str, token: str, cutoff_days: int) -> List[str]:
    """Lấy post id trong vòng cutoff_days ngày gần nhất. Trả về list 'ownerid_postid'."""
    url = f"https://graph.facebook.com/v23.0/{user_id}/posts"
    cutoff = datetime.now(timezone.utc) - timedelta(days=max(1, cutoff_days))
    params = {"fields": "id,message,created_time", "access_token": token}
    posts: List[str] = []

    while url and not stop_flag.is_set():
        try:
            res = requests.get(url, headers=make_headers(cookies), params=params, timeout=30).json()
        except Exception:
            break

        if "data" not in res:
            break

        stop = False
        for p in res["data"]:
            if stop_flag.is_set():
                break
            try:
                dt = datetime.strptime(p["created_time"], "%Y-%m-%dT%H:%M:%S%z")
            except Exception:
                continue
            if dt < cutoff:
                stop = True
                break
            pid = p.get("id", "")
            if pid:
                posts.append(pid)

        if stop or stop_flag.is_set():
            break

        url = res.get("paging", {}).get("next")
        params = None

    return posts


def get_post_info_graph(object_id: str, access_token: str) -> Tuple[int, int, int, int, Optional[str], bool]:
    """
    Lấy LIKE / COMMENT / SHARE + permalink_url bằng Graph API v19.0 trong 1 lần gọi.

    fields:
        - permalink_url
        - reactions.type(LIKE).summary(true).limit(0)
        - comments.summary(true).limit(0)
        - shares

    Trả về: (likes, comments, shares, score, permalink_url_or_None, success_flag)
    """
    url = f"https://graph.facebook.com/v19.0/{object_id}"
    params = {
        "fields": ",".join([
            "permalink_url",
            "reactions.type(LIKE).summary(true).limit(0)",
            "comments.summary(true).limit(0)",
            "shares",
        ]),
        "access_token": access_token,
    }

    try:
        resp = requests.get(url, params=params, timeout=15)
        data = resp.json()
    except Exception:
        return 0, 0, 0, 0, None, False

    if not isinstance(data, dict) or "error" in data:
        return 0, 0, 0, 0, None, False

    like_count = 0
    comment_count = 0
    share_count = 0
    permalink = data.get("permalink_url")

    # LIKE
    try:
        if "reactions" in data:
            like_count = data["reactions"].get("summary", {}).get("total_count", 0) or 0
    except Exception:
        like_count = 0

    # COMMENT
    try:
        if "comments" in data:
            comment_count = data["comments"].get("summary", {}).get("total_count", 0) or 0
    except Exception:
        comment_count = 0

    # SHARE
    try:
        if "shares" in data:
            share_count = data["shares"].get("count", 0) or 0
    except Exception:
        share_count = 0

    # Ép int
    try:
        like_count = int(like_count)
    except Exception:
        like_count = 0
    try:
        comment_count = int(comment_count)
    except Exception:
        comment_count = 0
    try:
        share_count = int(share_count)
    except Exception:
        share_count = 0

    score = like_count + comment_count * 2 + share_count * 3
    return like_count, comment_count, share_count, score, permalink, True


def worker(
    page_id: str,
    checker: Check,
    target_count: int,
    check_file: str,
    log_q: "queue.Queue[str]",
    cutoff_days: int,
    repeat_write: int,
    max_count: int,
    min_score: int,
):
    if stop_flag.is_set():
        return

    # Đếm số dòng hiện có chỉ 1 lần cho mỗi worker (tăng tốc)
    current_total = get_file_line_count("postidfull.txt")
    local_added = 0

    def total_now() -> int:
        return current_total + local_added

    # Nếu đã đạt max ngay từ đầu thì dừng luôn
    if max_count > 0 and total_now() >= max_count:
        stop_flag.set()
        return

    if not cookie_tokens:
        return

    cookies, token = random.choice(cookie_tokens)
    post_full_ids = get_posts(page_id, cookies, token, cutoff_days)

    try:
        with open(check_file, "r", encoding="utf-8") as f:
            checked_ids = set(l.strip() for l in f if l.strip())
    except Exception:
        checked_ids = set()

    for full in post_full_ids:
        if stop_flag.is_set():
            return

        # Kiểm tra max/target trên counter local
        if max_count > 0 and total_now() >= max_count:
            stop_flag.set()
            return
        if target_count > 0 and total_now() >= target_count:
            return

        parts = full.split("_")
        if len(parts) < 2:
            continue
        owner_id, short_id = parts[0], parts[-1]

        if short_id in checked_ids:
            continue

        # ===== LẤY LIKE / COMMENT / SHARE + PERMALINK BẰNG GRAPH API (NHANH) =====
        likes, comments, shares, total, permalink, ok = get_post_info_graph(full, token)

        # Nếu Graph API lỗi thật sự (ok=False) thì fallback HTML + tự build permalink
        if not ok:
            likes, comments, shares, total = checker.checking(f"https://www.facebook.com/{full}")
            permalink_with_comment = f"https://www.facebook.com/{owner_id}/posts/{short_id}?comment_id="
        else:
            # Permalink từ Graph
            if permalink:
                if "?" in permalink:
                    permalink_with_comment = permalink + "&comment_id="
                else:
                    permalink_with_comment = permalink + "?comment_id="
            else:
                # Không có permalink thì fallback dạng cũ
                permalink_with_comment = f"https://www.facebook.com/{owner_id}/posts/{short_id}?comment_id="

        # ========= ĐIỀU KIỆN: CHỈ CẦN TOTAL =========
        if total >= min_score:
            # postidfull.txt: owner_postid
            lines_to_add = max(1, repeat_write)

            atomic_append(
                "postidfull.txt",
                [f"{owner_id}_{short_id}\n" for _ in range(lines_to_add)],
            )

            # linkfull.txt: permalink_url?comment_id= hoặc &comment_id=
            atomic_append(
                "linkfull.txt",
                [f"{permalink_with_comment}\n" for _ in range(lines_to_add)],
            )

            # check
            atomic_append(check_file, [f"{short_id}\n"])
            checked_ids.add(short_id)

            # update counter local
            local_added += lines_to_add

            try:
                log_q.put_nowait(
                    f"✓ {owner_id}_{short_id} (like={likes}, cmt={comments}, share={shares}, score={total})"
                )
            except Exception:
                pass
        else:
            # muốn log SKIP thì mở block dưới
            # try:
            #     log_q.put_nowait(
            #         f"- SKIP {owner_id}_{short_id} (like={likes}, cmt={comments}, share={shares}, score={total} < {min_score})"
            #     )
            # except Exception:
            #     pass
            continue


def start_scraping(
    target_count: int,
    all_pages: List[str],
    check_file: str,
    log_q: "queue.Queue[str]",
    cutoff_days: int,
    repeat_write: int,
    num_workers: int,
    max_count: int,
    min_score: int,
):
    checker = Check()
    page_cycle = cycle(all_pages)
    threads = max(1, int(num_workers))

    while not stop_flag.is_set():
        # Kiểm tra max giới hạn tổng (dùng đếm full – chấp nhận hơi chậm 1 lần / batch)
        if max_count > 0 and get_file_line_count("postidfull.txt") >= max_count:
            stop_flag.set()
            break

        batch = list(set([next(page_cycle) for _ in range(20)]))
        with ThreadPoolExecutor(max_workers=threads) as ex:
            futures = [
                ex.submit(
                    worker,
                    pid,
                    checker,
                    target_count,
                    check_file,
                    log_q,
                    cutoff_days,
                    repeat_write,
                    max_count,
                    min_score,
                )
                for pid in batch
            ]
            for _ in as_completed(futures):
                if stop_flag.is_set():
                    return

        time.sleep(0.1)


# ================== ỨNG DỤNG CHÍNH ==================
class FBToolApp:
    def __init__(self, root: tk.Tk):
        self.root = root
        self._init_theme()
        root.title("Facebook Tool — Get ID (postidfull + linkfull, Min/Max + total)")

        self.tab_control = ttk.Notebook(root)
        self.tab_control.pack(fill="both", expand=True)

        self._tab_getid = ttk.Frame(self.tab_control)
        self.tab_control.add(self._tab_getid, text="Get ID")

        # trạng thái chạy
        self.collector_running = False
        self.collector_thread = None
        self.log_q: "queue.Queue[str]" = queue.Queue()

        # token autosave debounce
        self._ct_save_job = None

        # counters
        self.file_counters = {
            "postidfull.txt": FastLineCounter("postidfull.txt"),
            "linkfull.txt": FastLineCounter("linkfull.txt"),
        }

        self._build_tab_getid(self._tab_getid)

        self._schedule_file_watch()
        self._update_tab_progress()
        self._enforce_min_max_loop()
        self._drain_log_queue()

    def _init_theme(self):
        style = ttk.Style()
        try:
            style.theme_use("vista")
        except Exception:
            style.theme_use("clam")
        style.configure("Title.TLabel", font=("Segoe UI", 16, "bold"))
        style.configure("Info.TLabel", font=("Segoe UI", 10))
        style.configure("TButton", padding=6)
        style.configure("Accent.TButton", padding=6)
        style.configure("Card.TLabelframe", padding=12)
        style.configure("Card.TLabelframe.Label", font=("Segoe UI", 11, "bold"))

    def _build_tab_getid(self, container: ttk.Frame):
        cfg = load_cfg()

        outer = ttk.Panedwindow(container, orient="vertical")
        outer.pack(fill="both", expand=True)

        pane_top = ttk.Frame(outer, padding=10)
        pane_mid = ttk.Frame(outer, padding=(10, 0, 10, 0))
        pane_bottom = ttk.Frame(outer, padding=(10, 0, 10, 10))
        outer.add(pane_top, weight=0)
        outer.add(pane_mid, weight=1)
        outer.add(pane_bottom, weight=1)

        header = ttk.Frame(pane_top)
        header.pack(fill="x")
        ttk.Label(header, text="Get ID — ghi postidfull.txt + linkfull.txt", style="Title.TLabel").pack(side="left")

        self.status_var = tk.StringVar(value="Sẵn sàng")
        self.post_count_var = tk.StringVar(value="postidfull.txt: 0")
        self.link_count_var = tk.StringVar(value="linkfull.txt: 0")

        ttk.Label(header, textvariable=self.link_count_var, style="Info.TLabel").pack(side="right", padx=(0, 12))
        ttk.Label(header, textvariable=self.post_count_var, style="Info.TLabel").pack(side="right", padx=(0, 12))
        ttk.Label(header, textvariable=self.status_var, style="Info.TLabel").pack(side="right", padx=(0, 16))

        # Controls
        lf_ctrl = ttk.Labelframe(pane_top, text="Thu thập post_id", style="Card.TLabelframe")
        lf_ctrl.pack(fill="x", pady=(10, 0))

        row = 0
        ttk.Label(lf_ctrl, text="Target (0 = không giới hạn):").grid(row=row, column=0, sticky="w", padx=4, pady=4)
        self.entry_target = ttk.Entry(lf_ctrl, width=8)
        self.entry_target.grid(row=row, column=1, sticky="w", padx=4, pady=4)
        self.entry_target.insert(0, str(cfg["target"]))

        ttk.Label(lf_ctrl, text="Ngày gần nhất (cutoff):").grid(row=row, column=2, sticky="e", padx=4, pady=4)
        self.entry_cutoff_days = ttk.Entry(lf_ctrl, width=8)
        self.entry_cutoff_days.grid(row=row, column=3, sticky="w", padx=4, pady=4)
        self.entry_cutoff_days.insert(0, str(cfg["cutoff_days"]))

        ttk.Label(lf_ctrl, text="Ghi lặp mỗi ID:").grid(row=row, column=4, sticky="e", padx=4, pady=4)
        self.entry_repeat_write = ttk.Entry(lf_ctrl, width=8)
        self.entry_repeat_write.grid(row=row, column=5, sticky="w", padx=4, pady=4)
        self.entry_repeat_write.insert(0, str(cfg["repeat_write"]))

        ttk.Label(lf_ctrl, text="Luồng lấy:").grid(row=row, column=6, sticky="e", padx=4, pady=4)
        self.entry_num_workers = ttk.Entry(lf_ctrl, width=8)
        self.entry_num_workers.grid(row=row, column=7, sticky="w", padx=4, pady=4)
        self.entry_num_workers.insert(0, str(cfg["num_workers"]))

        ttk.Label(lf_ctrl, text="File check:").grid(row=row, column=8, sticky="e", padx=4, pady=4)
        self.entry_check_file = ttk.Entry(lf_ctrl, width=14)
        self.entry_check_file.grid(row=row, column=9, sticky="w", padx=4, pady=4)
        self.entry_check_file.insert(0, cfg["check_file"])

        self.btn_collector = ttk.Button(lf_ctrl, text="Bắt đầu", command=self.toggle_collector, style="Accent.TButton")
        self.btn_collector.grid(row=row, column=10, padx=8, pady=4)

        self.pb = ttk.Progressbar(lf_ctrl, mode="determinate", length=180)
        self.pb.grid(row=row, column=11, padx=6, pady=4, sticky="we")

        for c, w in enumerate([0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 1]):
            lf_ctrl.columnconfigure(c, weight=w)

        row += 1
        ttk.Label(lf_ctrl, text="Min:").grid(row=row, column=0, sticky="e", padx=4, pady=4)
        self.entry_min = ttk.Entry(lf_ctrl, width=10)
        self.entry_min.grid(row=row, column=1, sticky="w", padx=4, pady=4)
        self.entry_min.insert(0, str(cfg["min_count"]))

        ttk.Label(lf_ctrl, text="Max:").grid(row=row, column=2, sticky="e", padx=4, pady=4)
        self.entry_max = ttk.Entry(lf_ctrl, width=10)
        self.entry_max.grid(row=row, column=3, sticky="w", padx=4, pady=4)
        self.entry_max.insert(0, str(cfg["max_count"]))

        self.var_auto = tk.IntVar(value=1 if cfg["auto_maintain"] else 0)
        ttk.Checkbutton(
            lf_ctrl,
            text="Duy trì trong khoảng Min–Max (tự chạy/dừng)",
            variable=self.var_auto,
        ).grid(row=row, column=4, columnspan=4, sticky="w", padx=8, pady=4)

        ttk.Button(lf_ctrl, text="Lưu cấu hình", command=self.on_save_cfg).grid(
            row=row, column=10, padx=8, pady=4, sticky="we"
        )

        # ========== HÀNG ĐIỂM TỐI THIỂU (TOTAL) ==========
        row += 1
        ttk.Label(lf_ctrl, text="Điểm tối thiểu (total):").grid(row=row, column=0, sticky="e", padx=4, pady=4)
        self.entry_min_score = ttk.Entry(lf_ctrl, width=10)
        self.entry_min_score.grid(row=row, column=1, sticky="w", padx=4, pady=4)
        self.entry_min_score.insert(0, str(cfg.get("min_score", 0)))

        row += 1
        # nút mở file txt
        openbar = ttk.Frame(lf_ctrl)
        openbar.grid(row=row, column=0, columnspan=12, sticky="we", padx=4, pady=(6, 4))

        ttk.Button(openbar, text="Mở pages_id.txt", command=lambda: self._open_text_file("pages_id.txt")).pack(
            side="left"
        )
        ttk.Button(openbar, text="Mở postidfull.txt", command=lambda: self._open_text_file("postidfull.txt")).pack(
            side="left", padx=(8, 0)
        )
        ttk.Button(openbar, text="Mở linkfull.txt", command=lambda: self._open_text_file("linkfull.txt")).pack(
            side="left", padx=(8, 0)
        )
        ttk.Button(openbar, text="Mở file check", command=self._open_check_file).pack(side="left", padx=(8, 0))
        ttk.Button(openbar, text="Mở config", command=lambda: self._open_text_file(CONFIG_FILE)).pack(
            side="left", padx=(8, 0)
        )

        row += 1
        ttk.Label(
            lf_ctrl,
            text="Token Quét nhập bên dưới (tự lưu). Auto duy trì sẽ không popup thiếu token (chỉ bấm Bắt đầu mới popup).",
        ).grid(row=row, column=0, columnspan=12, sticky="w", padx=4, pady=(2, 6))

        # Log
        lf_log = ttk.Labelframe(pane_mid, text="Log Get ID", style="Card.TLabelframe")
        lf_log.pack(fill="both", expand=True)
        self.crawl_log = ScrolledText(lf_log, height=14, font=("Consolas", 10))
        self.crawl_log.pack(fill="both", expand=True)
        self.crawl_log.configure(state="disabled")

        self.lbl_count = ttk.Label(pane_mid, text="Số dòng hiện có (postidfull.txt): 0 | linkfull.txt: 0")
        self.lbl_count.pack(anchor="e", pady=(6, 8))

        # Token Quét (AUTO SAVE)
        lf_token = ttk.Labelframe(
            pane_bottom,
            text="Token Quét — mỗi dòng: cookie|access_token (TỰ LƯU, KHÔNG DÙNG FILE)",
            style="Card.TLabelframe",
        )
        lf_token.pack(fill="both", expand=True)

        topline = ttk.Frame(lf_token)
        topline.pack(fill="x")

        self.ct_line_var = tk.StringVar(value="Token Quét: 0 dòng")
        self.ct_saved_var = tk.StringVar(value="")

        ttk.Label(topline, textvariable=self.ct_line_var, style="Info.TLabel").pack(side="left")
        ttk.Label(topline, textvariable=self.ct_saved_var, style="Info.TLabel").pack(side="right")

        tools = ttk.Frame(lf_token)
        tools.pack(fill="x", pady=(6, 6))
        ttk.Button(tools, text="Xoá hết", command=self._ct_clear).pack(side="left")

        self.ct_editor = ScrolledText(lf_token, height=12, font=("Consolas", 10))
        self.ct_editor.pack(fill="both", expand=True)

        # nạp token từ config vào editor
        token_text = (cfg.get("cookie_tokens_text") or "").strip("\n")
        self.ct_editor.insert("1.0", token_text)

        # bind auto-save (gõ / paste / xoá)
        self.ct_editor.bind("<KeyRelease>", self._ct_on_change)
        self.ct_editor.bind("<<Paste>>", self._ct_on_change)
        self.ct_editor.bind("<<Cut>>", self._ct_on_change)
        self.ct_editor.bind("<FocusOut>", self._ct_force_save)

        # cập nhật cache token lần đầu
        self._ct_apply_to_runtime(save_now=False)

    # ---------- Open txt helpers ----------
    def _open_text_file(self, filename: str):
        try:
            if not os.path.exists(filename):
                # tạo file rỗng để mở được
                with open(filename, "w", encoding="utf-8") as f:
                    f.write("")
            if os.name == "nt":
                subprocess.Popen(["notepad.exe", filename])
            else:
                messagebox.showinfo("Thông báo", "Chức năng này hiện hỗ trợ Windows (Notepad).")
        except Exception as e:
            messagebox.showerror("Lỗi", str(e))

    def _open_check_file(self):
        fn = (self.entry_check_file.get() or "check.txt").strip() or "check.txt"
        self._open_text_file(fn)

    # ---------- TOKEN AUTOSAVE ----------
    def _ct_get_text(self) -> str:
        return (self.ct_editor.get("1.0", "end") or "").replace("\r\n", "\n")

    def _ct_update_line_count(self):
        try:
            lines = [ln for ln in self._ct_get_text().splitlines() if ln.strip()]
            self.ct_line_var.set(f"Token Quét: {len(lines)} dòng")
        except Exception:
            self.ct_line_var.set("Token Quét: ? dòng")

    def _ct_on_change(self, event=None):
        self._ct_update_line_count()
        if self._ct_save_job is not None:
            try:
                self.root.after_cancel(self._ct_save_job)
            except Exception:
                pass
        self._ct_save_job = self.root.after(TOKEN_AUTOSAVE_DEBOUNCE_MS, self._ct_autosave)

    def _ct_force_save(self, event=None):
        if self._ct_save_job is not None:
            try:
                self.root.after_cancel(self._ct_save_job)
            except Exception:
                pass
            self._ct_save_job = None
        self._ct_autosave()

    def _ct_autosave(self):
        self._ct_save_job = None
        self._ct_apply_to_runtime(save_now=True)

    def _ct_apply_to_runtime(self, save_now: bool):
        global cookie_tokens
        text = self._ct_get_text().strip("\n")
        cookie_tokens = parse_cookie_tokens_text(text)

        self._ct_update_line_count()

        if save_now:
            cfg = load_cfg()
            cfg["cookie_tokens_text"] = text
            save_cfg(cfg)

            self.ct_saved_var.set("Đã lưu tự động")
            self.root.after(900, lambda: self.ct_saved_var.set(""))

    def _ct_clear(self):
        self.ct_editor.delete("1.0", "end")
        self._ct_apply_to_runtime(save_now=True)

    # ---------- Thread-safe log drain ----------
    def _drain_log_queue(self):
        try:
            n = 0
            while n < 200:
                msg = self.log_q.get_nowait()
                self.crawl_log.configure(state="normal")
                self.crawl_log.insert("end", msg + "\n")
                self.crawl_log.see("end")
                self.crawl_log.configure(state="disabled")
                n += 1
        except queue.Empty:
            pass
        except Exception:
            pass
        self.root.after(UI_DRAIN_MS, self._drain_log_queue)

    # ---------- SAVE CONFIG ----------
    def on_save_cfg(self):
        try:
            cfg = load_cfg()
            cfg.update({
                "target": int(self.entry_target.get() or "0"),
                "cutoff_days": max(1, int(self.entry_cutoff_days.get() or "3")),
                "repeat_write": max(1, int(self.entry_repeat_write.get() or "1")),
                "num_workers": max(1, int(self.entry_num_workers.get() or "16")),
                "check_file": (self.entry_check_file.get().strip() or "check.txt"),
                "min_count": max(0, int(self.entry_min.get() or "2000")),
                "max_count": max(0, int(self.entry_max.get() or "10000")),
                "auto_maintain": bool(self.var_auto.get()),
                "min_score": max(0, int(self.entry_min_score.get() or "0")),
            })
            save_cfg(cfg)
            messagebox.showinfo("Đã lưu", "Đã lưu cấu hình (Token Quét tự lưu).")
        except Exception:
            messagebox.showerror("Lỗi", "Giá trị cấu hình không hợp lệ.")

    # ---------- PROGRESS ----------
    def _update_tab_progress(self):
        count_post = self.file_counters["postidfull.txt"].tick()
        count_link = self.file_counters["linkfull.txt"].tick()
        self.lbl_count.config(text=f"Số dòng hiện có (postidfull.txt): {count_post} | linkfull.txt: {count_link}")

        try:
            target = int(self.entry_target.get() or "0")
            if target > 0:
                self.pb.config(maximum=target)
                self.pb["value"] = min(count_post, target)
            else:
                self.pb["value"] = 0
        except Exception:
            self.pb["value"] = 0

        self.root.after(900, self._update_tab_progress)

    # ===== Toggle & Start/Stop Collector =====
    def toggle_collector(self):
        if self.collector_running:
            self.stop_collector()
        else:
            self.start_collector(manual=True)  # bấm nút mới là manual

    def start_collector(self, manual: bool = True):
        # không start chồng
        if self.collector_thread and self.collector_thread.is_alive():
            self.status_var.set("Collector: Đang chạy — không start chồng.")
            self.collector_running = True
            self.btn_collector.config(text="Dừng")
            return

        if stop_flag.is_set():
            stop_flag.clear()

        # cập nhật token từ editor (runtime)
        self._ct_apply_to_runtime(save_now=False)

        try:
            target = int(self.entry_target.get() or "0")
            cutoff_days = max(1, int(self.entry_cutoff_days.get() or "3"))
            repeat_write = max(1, int(self.entry_repeat_write.get() or "1"))
            num_workers = max(1, int(self.entry_num_workers.get() or "16"))
            check_file = self.entry_check_file.get().strip() or "check.txt"
            min_count = max(0, int(self.entry_min.get() or "2000"))
            max_count = max(0, int(self.entry_max.get() or "10000"))
            min_score = max(0, int(self.entry_min_score.get() or "0"))
        except Exception:
            if manual:
                messagebox.showerror(
                    "Lỗi",
                    "Vui lòng nhập số hợp lệ (Target/Ngày/Ghi lần/Luồng/Min/Max/Điểm tối thiểu).",
                )
            self.status_var.set("Collector: cấu hình không hợp lệ")
            self.collector_running = False
            self.btn_collector.config(text="Bắt đầu")
            return

        # pages_id.txt
        try:
            with open("pages_id.txt", "r", encoding="utf-8") as f:
                all_pages = [l.strip() for l in f if l.strip()]
        except Exception as e:
            if manual:
                messagebox.showerror("Lỗi", f"Không mở được pages_id.txt: {e}")
            self.status_var.set("Collector: thiếu / lỗi pages_id.txt")
            self.collector_running = False
            self.btn_collector.config(text="Bắt đầu")
            return

        # token thiếu -> chỉ popup khi manual
        if not cookie_tokens:
            if manual:
                messagebox.showerror(
                    "Thiếu token",
                    "Token Quét đang trống hoặc sai định dạng (mỗi dòng: cookie|access_token).",
                )
            self.status_var.set("Collector: thiếu token (auto không popup)")
            self.collector_running = False
            self.btn_collector.config(text="Bắt đầu")
            return

        # max
        if max_count > 0 and get_file_line_count("postidfull.txt") >= max_count:
            self.status_var.set(f"Đã đạt Max={max_count}, không khởi động.")
            self.collector_running = False
            self.btn_collector.config(text="Bắt đầu")
            return

        self.collector_running = True
        self.btn_collector.config(text="Dừng")
        self.status_var.set(
            f"Collector: chạy… (≤{cutoff_days} ngày, ghi {repeat_write} lần, {num_workers} luồng) | "
            f"Min={min_count} • Max={max_count} | total ≥ {min_score}"
        )

        t = threading.Thread(
            target=start_scraping,
            args=(
                target,
                all_pages,
                check_file,
                self.log_q,
                cutoff_days,
                repeat_write,
                num_workers,
                max_count,
                min_score,
            ),
            daemon=True,
        )
        t.start()
        self.collector_thread = t

    def stop_collector(self):
        stop_flag.set()
        self.status_var.set("Collector: Đã dừng (chờ thread kết thúc)")
        self.collector_running = False
        try:
            self.btn_collector.config(text="Bắt đầu")
        except Exception:
            pass

    # ---------- ENFORCE Min/Max tự động ----------
    def _enforce_min_max_loop(self):
        try:
            auto = bool(self.var_auto.get())
            min_c = max(0, int(self.entry_min.get() or "0"))
            max_c = max(0, int(self.entry_max.get() or "0"))
        except Exception:
            auto = False
            min_c = 0
            max_c = 0

        current = self.file_counters["postidfull.txt"].tick()
        thread_alive = bool(self.collector_thread and self.collector_thread.is_alive())
        self.collector_running = thread_alive

        if auto:
            if (min_c > 0) and (current < min_c) and (not thread_alive):
                self.start_collector(manual=False)  # auto: KHÔNG popup thiếu token
            if (max_c > 0) and (current >= max_c) and thread_alive:
                self.stop_collector()

        self.root.after(1200, self._enforce_min_max_loop)

    # ---------- WATCHERS ----------
    def _schedule_file_watch(self):
        pc = self.file_counters["postidfull.txt"].tick()
        lc = self.file_counters["linkfull.txt"].tick()
        self.post_count_var.set(f"postidfull.txt: {pc}")
        self.link_count_var.set(f"linkfull.txt: {lc}")
        self.root.after(FILE_WATCH_MS, self._schedule_file_watch)


if __name__ == "__main__":
    root = tk.Tk()
    app = FBToolApp(root)
    root.geometry("1200x820")
    root.minsize(980, 700)
    root.mainloop()
