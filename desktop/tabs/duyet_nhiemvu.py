import json
import time
import random
import string
import os
import re
import requests
import tkinter as tk
import tkinter.font as tkfont
from tkinter import ttk, scrolledtext, messagebox
from urllib3.util.retry import Retry
from requests.adapters import HTTPAdapter

# ================== HTTP / REQUESTS CONFIG ==================
HTTP_CONNECT_TIMEOUT = 5
HTTP_READ_TIMEOUT    = 10
HTTP_TOTAL_TIMEOUT   = (HTTP_CONNECT_TIMEOUT, HTTP_READ_TIMEOUT)
RETRY_TIMEOUT_DELAY_SEC = 1


def make_session():
    s = requests.Session()
    s.headers.update({"User-Agent": "Mozilla/5.0"})
    retry = Retry(
        total=2, connect=2, read=2,
        backoff_factor=0.6,
        status_forcelist=(429, 500, 502, 503, 504),
        allowed_methods=frozenset(["GET", "POST"]),
        raise_on_status=False,
    )
    adapter = HTTPAdapter(max_retries=retry, pool_connections=50, pool_maxsize=50)
    s.mount("https://", adapter)
    s.mount("http://", adapter)
    return s


SESSION = make_session()


def _request_timeout_retry(method, url, **kwargs):
    while True:
        try:
            return method(url, **kwargs)
        except (requests.exceptions.Timeout,
                requests.exceptions.ReadTimeout,
                requests.exceptions.ConnectTimeout,
                requests.exceptions.ConnectionError,
                requests.exceptions.ChunkedEncodingError):
            time.sleep(RETRY_TIMEOUT_DELAY_SEC)
            continue


# ================== CẤU HÌNH TÀI KHOẢN & API ==================
TF_EMAIL       = ""
TF_PASSWORD    = ""
TF_API_KEY     = ""

QQ_EMAIL       = ""
QQ_PASSWORD    = ""
QQ_API_KEY     = ""

TF_BASE = "https://api.traffic90.com"
QQ_BASE = "https://api-qq88.traffic90.com"

TF_LOGIN_URL   = f"{TF_BASE}/api/v1/auth/login"
QQ_LOGIN_URL   = f"{QQ_BASE}/api/v1/auth/login"

TF_CHECK_CT_URL  = f"{TF_BASE}/api/v1/link/check-token-cookies"
QQ_CHECK_CT_URL  = f"{QQ_BASE}/api/v1/link/check-token-cookies"

TF_LINK_URL      = f"{TF_BASE}/api/v1/worker-spam/check-link/{{link_id}}"
QQ_LINK_URL      = f"{QQ_BASE}/api/v1/worker-spam/check-link/{{link_id}}"

TF_RESULTS_URL   = f"{TF_BASE}/api/v1/link"
QQ_RESULTS_URL   = f"{QQ_BASE}/api/v1/link"


# ================== CONFIG LƯU VỀ config_all ==================
CONFIG_DIR = "config_all"
os.makedirs(CONFIG_DIR, exist_ok=True)

USED_FP_FILE = os.path.join(CONFIG_DIR, "used_fps.txt")
NO_INCREASE_LIMIT = 5  # <80%: số lần không tăng trước khi dừng
NO_INCREASE_LIMIT_80 = 5  # >=80%: ép đổi tối đa 5 lần
NO_INCREASE_LIMIT_90 = 3  # >=90%: ép đổi tối đa 3 lần
# >=95%: không đổi, không theo dõi nữa (dừng ngay)
NO_INCREASE_LIMIT_HIGH_RATIO = 2  # giữ compat cũ (không dùng)

HISTORY_FILE = os.path.join(CONFIG_DIR, "history_lines.txt")
HISTORY_CONSUMED_FILE = os.path.join(CONFIG_DIR, "history_consumed.txt")

# Lưu danh sách Cookie|Token để lần sau mở không phải nhập lại
COOKIE_LIST_FILE = os.path.join(CONFIG_DIR, "cookie_tokens.txt")


# ================== TIỆN ÍCH CHUNG ==================
def _read_lines_file(path):
    if not os.path.exists(path):
        return set()
    with open(path, "r", encoding="utf-8") as f:
        return set(line.strip() for line in f if line.strip())


def _write_lines_file(path, lines_set):
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(sorted(lines_set)))


def generate_fp(length=20):
    """
    Sinh verifyFp không trùng đã dùng.
    """
    chars = string.ascii_letters + string.digits
    used_fps = set()
    if os.path.exists(USED_FP_FILE):
        with open(USED_FP_FILE, "r", encoding="utf-8") as f:
            used_fps = set(line.strip() for line in f if line.strip())
    while True:
        fp = ''.join(random.choice(chars) for _ in range(length))
        if fp not in used_fps:
            with open(USED_FP_FILE, "a", encoding="utf-8") as f:
                f.write(fp + "\n")
            return fp


def parse_cookie_token_line(line: str):
    """
    Phân tích 1 dòng Cookie|Token rất linh hoạt:

    - Bạn có thể nhập 1 dòng chứa nhiều trường, ngăn cách bởi '|', ví dụ:
        uid=...; c_user=...; ... | EAA... | ghi chú | ...
      Hệ thống *không bắt định dạng cố định* mà sẽ:
        → TÌM đoạn con đầu tiên bắt đầu bằng 'EA' (viết hoa) → đó là TOKEN.

    - Nếu KHÔNG tìm thấy 'EA...' thì fallback:
        + dạng "cookie|token"
        + hoặc chỉ "token" (cookie mặc định = "1")

    Trả về: (cookies, token) hoặc (None, None) nếu không hợp lệ.
    """
    s = (line or "").strip()
    if not s:
        return None, None

    # Ưu tiên bắt đoạn bắt đầu bằng 'EA' (thường là token)
    m = re.search(r'(EA[A-Za-z0-9]+)', s)
    if m:
        token = m.group(1)
        cookies = s.replace(token, "").strip()
        cookies = cookies.strip("|").strip()
        if not cookies:
            cookies = "1"
        return cookies, token

    # Không thấy EA... → dùng logic cũ cookie|token / chỉ token
    if "|" in s:
        c, t = s.split("|", 1)
        c = c.strip()
        t = t.strip()
        if not t:
            return None, None
        return c or "1", t
    else:
        # chỉ token
        return "1", s


def dedupe_lines_keep_order(lines):
    """
    Loại trùng dựa trên TOKEN (EA..., hoặc phần sau '|'), giữ nguyên thứ tự.
    """
    seen_tokens = set()
    out = []
    for line in lines:
        s = (line or "").strip()
        if not s:
            continue
        _, token = parse_cookie_token_line(s)
        if not token:
            continue
        if token in seen_tokens:
            continue
        seen_tokens.add(token)
        out.append(s)
    return out


def prepend_log(txt_widget, msg, sep=True):
    """
    Ghi log lên đầu text, giới hạn ~2000 dòng.
    """
    try:
        txt_widget.config(state='normal')
        if not msg.endswith("\n"):
            msg += "\n"
        entry = msg
        if sep:
            entry += "----------------------------------------------\n"
        txt_widget.insert("1.0", entry)
        total_lines = int(txt_widget.index('end-1c').split('.')[0])
        if total_lines > 2000:
            txt_widget.delete("2000.0", "end-1c")
        txt_widget.see("1.0")
    finally:
        txt_widget.config(state='disabled')


# ================== AUTH & LOGIN ==================
TF_AUTH_CACHE = {"token": None, "time": 0, "ttl": 600}


def get_tf_bearer(email, password, api_key):
    fp = generate_fp()
    # GET để set cookie / csrf
    _request_timeout_retry(SESSION.get, "https://traffic90.com/auth/login",
                           timeout=HTTP_TOTAL_TIMEOUT)
    resp = _request_timeout_retry(
        SESSION.post, TF_LOGIN_URL,
        json={"email": email, "password": password, "fp": fp},
        headers={
            "Accept": "application/json, text/plain, */*",
            "Content-Type": "application/json",
            "api_key": api_key,
            "Origin": "https://traffic90.com",
            "Referer": "https://traffic90.com/",
        },
        timeout=HTTP_TOTAL_TIMEOUT
    )
    resp.raise_for_status()
    data = resp.json().get("data", {})
    token = data.get("tokens") or data.get("token") or data.get("access_token")
    if not token:
        raise RuntimeError(f"Không tìm thấy token TF trong phản hồi: {data}")
    return token


def get_qq_bearer(email, password):
    fp = generate_fp()
    _request_timeout_retry(SESSION.get, "https://qq88.traffic90.com/auth/login",
                           timeout=HTTP_TOTAL_TIMEOUT)
    resp = _request_timeout_retry(
        SESSION.post, QQ_LOGIN_URL,
        json={"email": email, "password": password, "fp": fp},
        headers={
            "Accept": "application/json, text/plain, */*",
            "Content-Type": "application/json",
            "api_key": QQ_API_KEY,
            "Origin": "https://qq88.traffic90.com",
            "Referer": "https://qq88.traffic90.com/",
        },
        timeout=HTTP_TOTAL_TIMEOUT
    )
    resp.raise_for_status()
    data = resp.json().get("data", {})
    token = data.get("token") or data.get("tokens")
    if not token:
        raise RuntimeError(f"Không tìm thấy token QQ trong phản hồi: {data}")
    return token


def get_tf_auth_cached(force=False):
    now = time.time()
    if (not force and TF_AUTH_CACHE["token"] and
        now - TF_AUTH_CACHE["time"] < TF_AUTH_CACHE["ttl"]):
        return TF_AUTH_CACHE["token"]
    token = get_tf_bearer(TF_EMAIL, TF_PASSWORD, TF_API_KEY)
    TF_AUTH_CACHE.update({"token": token, "time": now})
    return token


# ================== API HELPERS ==================
def call_check_cookie(token, cookies, authorization, system='qq'):
    """
    Check cookie|token bằng TF/QQ.
    Ở đây ưu tiên TF, nhưng thực tế vòng lặp thử cả hai.
    """
    urls = {'tf': TF_CHECK_CT_URL, 'qq': QQ_CHECK_CT_URL}
    origins = {'tf': "https://traffic90.com", 'qq': "https://qq88.traffic90.com"}
    referers = {'tf': "https://traffic90.com/", 'qq': "https://qq88.traffic90.com/"}
    systems_to_try = ['tf', 'qq']  # ưu tiên TF

    last_exception = None
    for sys_try in systems_to_try:
        url = urls[sys_try]
        headers = {
            "Authorization": f"Bearer {authorization}",
            "Content-Type": "application/json",
            "Origin": origins[sys_try],
            "Referer": referers[sys_try],
        }
        try:
            resp = _request_timeout_retry(
                SESSION.post, url,
                headers=headers,
                json={"token": token, "cookies": cookies},
                timeout=HTTP_TOTAL_TIMEOUT
            )
            resp.raise_for_status()
            data = resp.json()
            alive = (data.get("status") == 1 and "Thông tin người dùng" in data.get("message", ""))
            return alive, data
        except requests.exceptions.HTTPError as e:
            if resp.status_code == 401:
                last_exception = e
                continue
            else:
                raise
        except Exception:
            raise
    if last_exception:
        raise last_exception
    return False, {}


def _build_link_endpoint_and_params(system: str, worker_id: str, page: int = 1, limit: int = 10000):
    """
    system: 'tt' → Traffic90, 'qq' → QQ88
    """
    if system == "tt":
        url = TF_RESULTS_URL
        params = {"workerspam": worker_id, "page": page, "limit": limit}
        origin, referer = "https://traffic90.com", "https://traffic90.com"
    else:  # 'qq'
        url = QQ_RESULTS_URL
        params = {"workerspam": worker_id, "page": page, "limit": limit}
        origin, referer = "https://qq88.traffic90.com", "https://qq88.traffic90.com"
    return url, params, origin, referer


def call_results(system, authorization, worker_id):
    """
    Lấy kết quả: thành công / thất bại / pending / tổng.
    """
    url, params, origin, referer = _build_link_endpoint_and_params(system, worker_id, page=1, limit=10000)
    headers = {
        "Authorization": f"Bearer {authorization}",
        "Content-Type": "application/json",
        "Origin": origin,
        "Referer": referer
    }
    resp = _request_timeout_retry(
        SESSION.get, url,
        params=params, headers=headers,
        timeout=HTTP_TOTAL_TIMEOUT
    )
    resp.raise_for_status()
    data = resp.json()

    results = (
        data.get("data", {}).get("results")
        or data.get("results")
        or data.get("docs")
        or []
    )
    total = len(results)

    SR = "Tìm thấy domain trong comment trên Facebook."
    FR = "Không tìm thấy link trong comment trên Facebook."

    success = sum(1 for i in results if i.get("status") == "active" and i.get("reason") == SR)
    failure = sum(1 for i in results if i.get("reason") == FR)
    pending = total - success - failure
    return success, failure, pending, total


def call_check_link(system, token, cookies, link_id, authorization):
    """
    Gửi "duyệt" (check-link) cho 1 link_id với token/cookies.
    """
    if system == "tt":
        url     = TF_LINK_URL.format(link_id=link_id)
        origin  = "https://traffic90.com"
        referer = "https://traffic90.com/"
    else:  # qq
        url     = QQ_LINK_URL.format(link_id=link_id)
        origin  = "https://qq88.traffic90.com"
        referer = "https://qq88.traffic90.com/"

    headers = {
        "Authorization": f"Bearer {authorization}",
        "Content-Type": "application/json",
        "Origin": origin,
        "Referer": referer,
    }
    resp = _request_timeout_retry(
        SESSION.post, url,
        headers=headers,
        json={"token": token, "cookies": cookies},
        timeout=HTTP_TOTAL_TIMEOUT
    )
    resp.raise_for_status()
    try:
        return resp.status_code, resp.json()
    except ValueError:
        return resp.status_code, resp.text


# ================== WRAPPING TAB BAR (multi-select + underline TF) ==================
class WrappingTabBar(tk.Frame):
    """
    Thanh tab tự wrap + hỗ trợ:
      - multi-select bằng Ctrl + click / Ctrl + kéo chuột
      - style tab: thường, selected, error, multi, multi-selected
      - gạch chân tab nếu auth_type == "tf"
    """
    def __init__(self, master, notebook, *args, **kwargs):
        super().__init__(master, *args, **kwargs)
        self.nb = notebook
        self.items = []          # {"frame":..., "title":..., "btn":..., "error":bool, "auth_type":...}
        self.multi_selected = set()   # set(frame)
        self.drag_selecting = False   # đang Ctrl + kéo
        self.did_drag = False
        self._press_info = None       # {"frame":..., "was_selected":bool, "is_worker":bool}
        self.padx = 6; self.pady = 6; self.hgap = 6; self.vgap = 6

        s = ttk.Style(self)
        font_name = s.lookup("Tab.TButton", "font") or "TkDefaultFont"
        self.font = tkfont.nametofont(font_name)

        self.bind("<Configure>", lambda e: self._layout())
        self.nb.bind("<<NotebookTabChanged>>", lambda e: self.highlight_selected())

    def add(self, frame, title):
        btn = ttk.Button(self, text=title, style="Tab.TButton")
        # Tab số (1,2,3,...) mới cho phép multi-select
        try:
            is_worker = int(title) > 0
        except Exception:
            is_worker = False

        def on_btn_press(event, f=frame, is_worker=is_worker):
            ctrl = (event.state & 0x0004) != 0
            if ctrl and is_worker:
                # Bắt đầu Ctrl + kéo / hoặc Ctrl + click
                self.drag_selecting = True
                self.did_drag = False
                self._press_info = {
                    "frame": f,
                    "was_selected": f in self.multi_selected,
                    "is_worker": True,
                }
            else:
                # Click thường hoặc Ctrl trên tab ko phải số → clear multi
                self.drag_selecting = False
                self.did_drag = False
                self._press_info = None
                self.multi_selected.clear()
            self.nb.select(f)
            self.highlight_selected()
            return "break"

        def on_motion(event, f=frame, is_worker=is_worker):
            if not self.drag_selecting or not is_worker:
                return
            self.did_drag = True
            # thêm tab bắt đầu
            if self._press_info and self._press_info.get("is_worker"):
                start_fr = self._press_info["frame"]
                if start_fr not in self.multi_selected:
                    self.multi_selected.add(start_fr)
            # thêm tab đang quét qua
            if f not in self.multi_selected:
                self.multi_selected.add(f)
            self.highlight_selected()

        def on_enter(event, f=frame, is_worker=is_worker):
            if not self.drag_selecting or not is_worker:
                return
            self.did_drag = True
            if self._press_info and self._press_info.get("is_worker"):
                start_fr = self._press_info["frame"]
                if start_fr not in self.multi_selected:
                    self.multi_selected.add(start_fr)
            if f not in self.multi_selected:
                self.multi_selected.add(f)
            self.highlight_selected()

        def on_btn_release(event, f=frame, is_worker=is_worker):
            # Kết thúc Ctrl + click / Ctrl + kéo
            if self.drag_selecting and is_worker:
                # Nếu chỉ Ctrl + click (không kéo) → toggle 1 tab
                if (not self.did_drag and
                    self._press_info and
                    self._press_info.get("frame") is f and
                    self._press_info.get("is_worker")):
                    was = self._press_info["was_selected"]
                    if was:
                        if f in self.multi_selected:
                            self.multi_selected.remove(f)
                    else:
                        self.multi_selected.add(f)
            self.drag_selecting = False
            self.did_drag = False
            self._press_info = None
            self.highlight_selected()
            return "break"

        btn.bind("<Button-1>", on_btn_press)
        btn.bind("<ButtonRelease-1>", on_btn_release)
        btn.bind("<B1-Motion>", on_motion)
        btn.bind("<Enter>", on_enter)

        btn.place(x=0, y=0)
        self.items.append({
            "frame": frame,
            "title": title,
            "btn": btn,
            "error": False,
            "auth_type": None,
        })
        self._layout()
        self.highlight_selected()

    def remove_by_frame(self, frame):
        for i, it in enumerate(self.items):
            if it["frame"] is frame:
                it["btn"].destroy()
                self.items.pop(i)
                break
        if frame in self.multi_selected:
            self.multi_selected.discard(frame)
        self._layout()
        self.highlight_selected()

    def set_title(self, frame, title):
        for it in self.items:
            if it["frame"] is frame:
                it["title"] = title
                it["btn"].configure(text=title)
                break
        self._layout()

    def mark_error(self, frame, is_error: bool):
        for it in self.items:
            if it["frame"] is frame:
                it["error"] = bool(is_error)
        self.highlight_selected()

    def set_auth_type(self, frame, auth_type: str | None):
        """
        auth_type:
          - "tf"  → gạch chân tên tab
          - "qq"  hoặc None → không gạch chân
        """
        for it in self.items:
            if it["frame"] is frame:
                it["auth_type"] = auth_type
                break
        self.highlight_selected()

    def get_multi_selected(self):
        return set(self.multi_selected)

    def highlight_selected(self):
        cur = self.nb.select()
        for it in self.items:
            frame = it["frame"]
            selected = (str(frame) == str(cur))
            is_error = it.get("error", False)
            is_multi = frame in self.multi_selected
            auth_type = it.get("auth_type")

            if is_error:
                style_name = "TabErrorSelected.TButton" if selected else "TabError.TButton"
            else:
                if is_multi:
                    style_name = "TabMultiSelected.TButton" if selected else "TabMulti.TButton"
                else:
                    style_name = "TabSelected.TButton" if selected else "Tab.TButton"

            # Gạch chân nếu auth_type == "tf"
            underline_idx = 0 if auth_type == "tf" else -1
            it["btn"].configure(style=style_name, underline=underline_idx)

    def _tab_req_width(self, title: str) -> int:
        text_w = self.font.measure(title)
        return max(text_w + 18, 28)

    def _layout(self):
        self.update_idletasks()
        W = max(self.winfo_width(), 50)
        x = self.padx; y = self.pady; row_h = 0
        for it in self.items:
            btn = it["btn"]
            w = self._tab_req_width(it["title"])
            btn.update_idletasks()
            h = btn.winfo_reqheight()
            if x + w + self.padx > W:
                x = self.padx
                y += row_h + self.vgap
                row_h = 0
            btn.place(x=x, y=y, width=w, height=h)
            x += w + self.hgap
            row_h = max(row_h, h)
        total_h = y + row_h + self.pady
        self.config(height=total_h)
        self.update_idletasks()


# ================== THREAD EXECUTOR CHUNG ==================
from concurrent.futures import ThreadPoolExecutor

EXEC = ThreadPoolExecutor(max_workers=6)


def _spawn(fn):
    EXEC.submit(fn)


# ================== HÀM ATTACH VÀO APP CHÍNH ==================
def attach(app):
    root = app.root
    nb_main = app.tab_control

    # Style
    style = ttk.Style(root)
    try:
        style.theme_use("clam")
    except Exception:
        pass

    style.layout("Hidden.TNotebook.Tab", [])  # ẩn tab bar của Notebook con

    style.configure("Tab.TButton", padding=(6, 4), relief="flat", background="#ECECEC",
                    foreground="#222", borderwidth=1)
    style.map("Tab.TButton", background=[("active", "#E2E2E2")])

    style.configure("TabSelected.TButton", padding=(6,4), relief="flat", background="#FF6B00",
                    foreground="white", borderwidth=1)
    style.map("TabSelected.TButton", background=[("active", "#E55F00")])

    style.configure("TabError.TButton", padding=(6,4), relief="flat", background="#E53935",
                    foreground="white", borderwidth=1)
    style.map("TabError.TButton", background=[("active", "#D32F2F")])

    style.configure("TabErrorSelected.TButton", padding=(6,4), relief="flat", background="#B71C1C",
                    foreground="white", borderwidth=1)
    style.map("TabErrorSelected.TButton", background=[("active", "#B71C1C")])

    # Style cho tab multi-select
    style.configure("TabMulti.TButton", padding=(6,4), relief="flat", background="#1976D2",
                    foreground="white", borderwidth=1)
    style.map("TabMulti.TButton", background=[("active", "#1565C0")])

    style.configure("TabMultiSelected.TButton", padding=(6,4), relief="flat", background="#0D47A1",
                    foreground="white", borderwidth=1)
    style.map("TabMultiSelected.TButton", background=[("active", "#0D47A1")])

    # ---- Tạo tab chính "Duyệt nhiệm vụ" ----
    outer = ttk.Frame(nb_main)
    nb_main.add(outer, text="Duyệt nhiệm vụ")

    sub_nb = ttk.Notebook(outer, style="Hidden.TNotebook")
    sub_nb.pack(fill="both", expand=True, side="bottom")

    APP_BG = style.lookup("TFrame", "background") or root.cget("bg") or "#F0F0F0"
    tabbar = WrappingTabBar(outer, sub_nb, bg=APP_BG)
    tabbar.pack(fill="x", side="top")

    toolbar = ttk.Frame(outer)
    toolbar.pack(fill="x", side="top", padx=6, pady=(4, 0))

    # Map worker_id -> tab
    root.worker_id_to_tab = getattr(root, "worker_id_to_tab", {})

    # map frame -> giá trị cookie đang dùng (để exclude)
    selected_cookies = {}

    # Lịch sử cookie|token đã dùng
    root.history_current_set = set()
    root.history_consumed_set = _read_lines_file(HISTORY_CONSUMED_FILE)
    root.history_loading = False

    # Chu kỳ monitor (tính bằng giây, dùng chung)
    root.monitor_interval_var = getattr(root, "monitor_interval_var", tk.StringVar(value="120"))

    def get_monitor_interval_ms() -> int:
        try:
            v = int(root.monitor_interval_var.get())
            return (v if v > 0 else 120) * 1000
        except Exception:
            return 120_000

    # Helper: set kiểu auth -> underline tab
    def set_tab_auth_type_for_frame(fr, auth_type: str | None):
        try:
            fr._auth_type = auth_type
        except Exception:
            pass
        tabbar.set_auth_type(fr, auth_type)

    # ================== TAB CỐ ĐỊNH: Danh sách Cookie|Token ==================
    def create_fixed_tab():
        frame = ttk.Frame(sub_nb)

        ttk.Label(
            frame,
            text="Kiểm tra danh sách Cookie|Token bằng TF (mặc định):",
            font=("Arial", 11, "bold"),
        ).pack(anchor="w", padx=10, pady=(10, 2))

        top_line = ttk.Frame(frame)
        top_line.pack(anchor="w", padx=10, pady=(4, 2))
        ttk.Label(top_line, text="Chu kỳ theo dõi (giây):").pack(side="left")
        ttk.Entry(top_line, textvariable=root.monitor_interval_var, width=6).pack(
            side="left", padx=(6, 12)
        )
        ttk.Label(
            top_line,
            text="(Áp dụng cho mọi tab; lần kế tiếp sẽ dùng chu kỳ mới)",
        ).pack(side="left")

        pw = ttk.Panedwindow(frame, orient="horizontal")
        pw.pack(fill="both", expand=True, padx=10, pady=(8, 6))
        left = ttk.Frame(pw)
        right = ttk.Frame(pw)
        pw.add(left, weight=1)
        pw.add(right, weight=1)

        ttk.Label(
            left,
            text=(
                "Danh sách Cookie|Token (mỗi dòng 1 chuỗi, "
                "hệ thống sẽ tự tìm token bắt đầu bằng EA):"
            ),
            font=("Arial", 12, "bold"),
        ).pack(anchor="w", pady=(0, 4))
        txt_area = scrolledtext.ScrolledText(
            left, width=60, height=15, font=("Consolas", 11)
        )
        txt_area.pack(fill="both", expand=True)

        ttk.Label(
            right,
            text="Lịch sử Cookie|Token bị thay thế (chuỗi gốc bạn đã dùng trước đó):",
            font=("Arial", 12, "bold"),
        ).pack(anchor="w", pady=(0, 4))
        txt_replaced = scrolledtext.ScrolledText(
            right, width=60, height=15, font=("Consolas", 11)
        )
        txt_replaced.pack(fill="both", expand=True)

        lb_count = ttk.Label(
            frame,
            text="Số dòng hợp lệ: 0",
            foreground="blue",
            font=("Arial", 11, "bold"),
        )
        lb_count.pack(anchor="w", padx=12)
        lb_status = ttk.Label(
            frame, text="", foreground="green", font=("Arial", 10, "italic")
        )
        lb_status.pack(anchor="w", padx=12)

        frame._dedupe_after_id = None

        # ----- LỊCH SỬ COOKIE/TOKEN BỊ THAY THẾ -----
        def history_load_from_disk():
            root.history_loading = True
            root.history_current_set = _read_lines_file(HISTORY_FILE)
            txt_replaced.delete("1.0", tk.END)
            if root.history_current_set:
                txt_replaced.insert(
                    "1.0", "\n".join(sorted(root.history_current_set)) + "\n"
                )
            try:
                txt_replaced.edit_modified(False)
            except Exception:
                pass
            root.history_loading = False

        def history_sync_from_widget():
            if root.history_loading:
                return
            old_visible = set(root.history_current_set)
            new_visible = set(
                line.strip()
                for line in txt_replaced.get("1.0", tk.END).splitlines()
                if line.strip()
            )
            removed = old_visible - new_visible
            if removed:
                root.history_consumed_set.update(removed)
                _write_lines_file(
                    HISTORY_CONSUMED_FILE, root.history_consumed_set
                )
            root.history_current_set = new_visible
            _write_lines_file(HISTORY_FILE, root.history_current_set)
            lb_status.config(
                text=(
                    f"Tự lưu lịch sử. Còn {len(root.history_current_set)} dòng. "
                    f"Đã dùng: {len(root.history_consumed_set)}"
                )
            )

        def on_history_modified(event=None):
            try:
                if txt_replaced.edit_modified():
                    history_sync_from_widget()
                    txt_replaced.edit_modified(False)
            except Exception:
                root.after(200, history_sync_from_widget)

        txt_replaced.bind("<<Modified>>", on_history_modified)

        # ----- LƯU DANH SÁCH COOKIE/TOKEN RA FILE -----
        def save_cookie_list():
            raw = txt_area.get("1.0", tk.END).splitlines()
            raw_clean = [line.strip() for line in raw if line.strip()]
            with open(COOKIE_LIST_FILE, "w", encoding="utf-8") as f:
                f.write("\n".join(raw_clean))

        def on_cookie_modified(event=None):
            try:
                if txt_area.edit_modified():
                    save_cookie_list()
                    txt_area.edit_modified(False)
            except Exception:
                # fallback vẫn lưu
                save_cookie_list()

        txt_area.bind("<<Modified>>", on_cookie_modified)

        # ----- TRUY XUẤT / LỌC / DEDUPE DANH SÁCH -----
        def get_cookie_list_raw():
            raw = txt_area.get("1.0", tk.END).splitlines()
            return dedupe_lines_keep_order(raw)

        def replace_textarea_with_unique():
            raw = txt_area.get("1.0", tk.END).splitlines()
            raw_clean = [line.strip() for line in raw if line.strip()]
            unique = dedupe_lines_keep_order(raw_clean)
            if unique != raw_clean:
                txt_area.delete("1.0", tk.END)
                txt_area.insert(
                    "1.0", "\n".join(unique) + ("\n" if unique else "")
                )
                removed = max(0, len(raw_clean) - len(unique))
                lb_status.config(
                    text=f"Đã xoá {removed} dòng trùng/không hợp lệ."
                )
            lb_count.config(text=f"Số dòng hợp lệ: {len(unique)}")
            save_cookie_list()
            try:
                txt_area.edit_modified(False)
            except Exception:
                pass

        def schedule_dedupe():
            if frame._dedupe_after_id:
                try:
                    frame.after_cancel(frame._dedupe_after_id)
                except Exception:
                    pass
            frame._dedupe_after_id = frame.after(
                600, replace_textarea_with_unique
            )

        def get_cookie_list_filtered():
            cookies_all = get_cookie_list_raw()
            cookies_filtered = [
                c for c in cookies_all if c not in selected_cookies.values()
            ]
            return cookies_filtered

        def update_display():
            cookies_filtered = dedupe_lines_keep_order(get_cookie_list_filtered())
            txt_area.delete("1.0", tk.END)
            txt_area.insert(
                tk.END,
                "\n".join(cookies_filtered)
                + ("\n" if cookies_filtered else ""),
            )
            lb_count.config(text=f"Số dòng hợp lệ: {len(cookies_filtered)}")
            save_cookie_list()
            try:
                txt_area.edit_modified(False)
            except Exception:
                pass

        def update_count(event=None):
            lb_count.config(
                text=f"Số dòng hợp lệ: {len(get_cookie_list_filtered())}"
            )
            schedule_dedupe()

        def append_replaced_if_dead(old_ct):
            """
            Khi token die / hoặc đóng tab trả lại, thêm chuỗi gốc vào lịch sử.
            """
            old_ct = (old_ct or "").strip()
            if (
                not old_ct
                or old_ct in root.history_consumed_set
                or old_ct in root.history_current_set
            ):
                return
            root.history_current_set.add(old_ct)
            txt_replaced.insert("end", old_ct + "\n")
            txt_replaced.see("end")
            _write_lines_file(HISTORY_FILE, root.history_current_set)
            try:
                txt_replaced.edit_modified(False)
            except Exception:
                pass
            lb_status.config(
                text=(
                    f"Tự lưu lịch sử. Còn {len(root.history_current_set)} dòng. "
                    f"Đã dùng: {len(root.history_consumed_set)}"
                )
            )

        # Gắn các hàm ra frame để tab khác dùng
        frame.get_cookie_list_raw = get_cookie_list_raw
        frame.update_display = update_display
        frame.append_replaced_if_dead = append_replaced_if_dead

        # ----- NÚT CHECK ALL TF -----
        from concurrent.futures import ThreadPoolExecutor, as_completed

        NET_EXECUTOR = getattr(root, "_duyet_executor", None)
        if NET_EXECUTOR is None:
            NET_EXECUTOR = ThreadPoolExecutor(max_workers=6)
            root._duyet_executor = NET_EXECUTOR

        def check_all_tf():
            def _auth_task():
                try:
                    root.after(0, replace_textarea_with_unique)
                    auth = get_tf_auth_cached()
                except Exception as e:
                    root.after(
                        0,
                        lambda e=e: messagebox.showerror(
                            "Lỗi lấy auth", f"TF: {e}"
                        ),
                    )
                    return

                items = get_cookie_list_raw()
                if not items:
                    root.after(
                        0,
                        lambda: messagebox.showwarning(
                            "Cảnh báo", "Không có dòng hợp lệ nào!"
                        ),
                    )
                    return

                def _run_all():
                    btn_checkall.config(state="disabled")
                    lb_status.config(
                        text=f"Đang kiểm tra với TF... (0/{len(items)})"
                    )

                root.after(0, _run_all)

                results_alive = [False] * len(items)
                futures = []

                def _check_one(idx, line):
                    cookies, token = parse_cookie_token_line(line)
                    alive, _ = call_check_cookie(
                        token, cookies, auth, system="tf"
                    )
                    return idx, alive

                for i, line in enumerate(items):
                    futures.append(
                        NET_EXECUTOR.submit(_check_one, i, line)
                    )

                def _collect_and_finalize():
                    done_cnt = 0
                    for fut in as_completed(futures):
                        try:
                            i, alive = fut.result()
                            results_alive[i] = alive
                        except Exception:
                            pass
                        finally:
                            done_cnt += 1
                            root.after(
                                0,
                                lambda dc=done_cnt: lb_status.config(
                                    text=(
                                        f"Đang kiểm tra với TF... "
                                        f"({dc}/{len(items)})"
                                    )
                                ),
                            )
                    kept = [
                        items[i]
                        for i, a in enumerate(results_alive)
                        if a
                    ]

                    def _ui_finalize():
                        txt_area.delete("1.0", tk.END)
                        txt_area.insert(
                            tk.END,
                            "\n".join(kept) + ("\n" if kept else ""),
                        )
                        lb_status.config(
                            text=(
                                f"Xong! Còn lại {len(kept)}/{len(items)} "
                                f"token sống (TF)."
                            )
                        )
                        try:
                            update_count()
                        except Exception:
                            pass
                        btn_checkall.config(state="normal")
                        save_cookie_list()
                        try:
                            txt_area.edit_modified(False)
                        except Exception:
                            pass

                    root.after(0, _ui_finalize)

                NET_EXECUTOR.submit(_collect_and_finalize)

            NET_EXECUTOR.submit(_auth_task)

        txt_area.bind("<KeyRelease>", update_count)
        btn_checkall = ttk.Button(
            frame,
            text="Check Tất cả bằng TF (tự lấy Authorization)",
            command=check_all_tf,
        )
        btn_checkall.pack(anchor="w", padx=12, pady=(6, 12))

        # Thêm tab
        sub_nb.add(frame, text="Danh sách Cookie|Token")
        tabbar.add(frame, "Danh sách Cookie|Token")
        sub_nb.select(frame)
        tabbar.highlight_selected()

        # Lần đầu load cookie_list + history
        def _first_load():
            # load cookie list
            if os.path.exists(COOKIE_LIST_FILE):
                try:
                    with open(COOKIE_LIST_FILE, "r", encoding="utf-8") as f:
                        content = f.read()
                    if content:
                        txt_area.insert("1.0", content)
                except Exception:
                    pass
            try:
                txt_area.edit_modified(False)
            except Exception:
                pass
            history_load_from_disk()
            replace_textarea_with_unique()

        root.after(0, _first_load)

        root._duyet_fixed_tab = frame
        return frame

    # ================== TAB DUYỆT NHIỆM VỤ (1,2,3,...) ==================
    def create_worker_tab(name: str):
        frame = ttk.Frame(sub_nb)
        frame._alive = True
        frame._auth_type = None   # "tf" / "qq"
        frame._last_ratio = 0.0   # lưu tỉ lệ success/total lần gần nhất

        def _on_destroy(event):
            frame._alive = False

        frame.bind("<Destroy>", _on_destroy)

        frame.monitor_running = False
        frame.last_success = None
        frame.countdown_after = None
        frame.countdown_left = 0
        frame.monitor_system = None        # "tt" / "qq"
        frame.used_cookie_tokens = set()
        frame.no_increase_count = 0
        frame.scheduled_retry = False
        frame._registered_worker_id = None

        # ---- indicator + countdown ----
        left_head = ttk.Frame(frame)
        left_head.grid(row=0, column=0, sticky="w", padx=(0, 6))
        ind_canvas = tk.Canvas(
            left_head, width=16, height=16, highlightthickness=0, bg=APP_BG
        )
        ind_canvas.pack(side="left", padx=(0, 6))
        frame.ind_canvas = ind_canvas
        frame.lbl_countdown = ttk.Label(left_head, text="--s")
        frame.lbl_countdown.pack(side="left")

        def set_indicator(color):
            if not getattr(frame, "_alive", True):
                return
            ind_canvas.delete("all")
            ind_canvas.create_oval(1, 1, 15, 15, fill=color, outline=color)

        def stop_countdown():
            if frame.countdown_after is not None:
                try:
                    frame.after_cancel(frame.countdown_after)
                except Exception:
                    pass
                frame.countdown_after = None
            if getattr(frame, "_alive", True):
                frame.lbl_countdown.config(text="--s")

        def start_countdown(seconds):
            stop_countdown()
            frame.countdown_left = max(0, int(seconds))

            def _tick():
                if not getattr(frame, "_alive", True):
                    return
                if not frame.monitor_running:
                    stop_countdown()
                    return
                if frame.countdown_left <= 0:
                    frame.lbl_countdown.config(text="0s")
                    return
                frame.lbl_countdown.config(text=f"{frame.countdown_left}s")
                frame.countdown_left -= 1
                frame.countdown_after = frame.after(1000, _tick)

            _tick()

        # ---- cookie/token ----
        ttk.Label(frame, text="Cookie|Token:").grid(row=0, column=1, sticky="w")
        combo_var = tk.StringVar()
        combo_cookietoken = ttk.Combobox(
            frame, textvariable=combo_var, width=62, state="readonly"
        )
        combo_cookietoken.grid(row=0, column=2, sticky="we", padx=(0, 2))
        ent_combo = ttk.Entry(frame, width=55)
        ent_combo.grid(row=0, column=3, sticky="we")
        ttk.Button(
            frame, text="Lấy DS", command=lambda: update_combo_list()
        ).grid(row=0, column=4, sticky="we", padx=2)

        # ---- Authorization ----
        ttk.Label(frame, text="Authorization:").grid(row=1, column=1, sticky="w")
        ent_auth = ttk.Entry(frame, width=40)
        ent_auth.grid(row=1, column=2, sticky="we", pady=2)

        btn_fr2 = ttk.Frame(frame)
        btn_fr2.grid(row=1, column=3, columnspan=2, padx=5, sticky="w")
        ttk.Button(
            btn_fr2, text="Get TF auth", command=lambda: fetch_tf_auth(ent_auth)
        ).pack(side="left", padx=2)
        ttk.Button(
            btn_fr2, text="Get QQ auth", command=lambda: fetch_qq_auth(ent_auth)
        ).pack(side="left", padx=2)

        # ---- Button line ----
        btn_frame = ttk.Frame(frame)
        btn_frame.grid(row=2, column=0, columnspan=5, pady=(6, 4), sticky="w")

        # ---- Link ID ----
        ttk.Label(frame, text="Link ID (worker_id):").grid(
            row=3, column=1, sticky="w"
        )
        ent_link = ttk.Entry(frame, width=40)
        ent_link.grid(row=3, column=2, sticky="we", pady=2)

        lbl_id_status = ttk.Label(frame, text="", foreground="#D32F2F")
        lbl_id_status.grid(row=3, column=3, columnspan=2, sticky="w", padx=6)

        # ---- Số lần (nếu cần) ----
        ttk.Label(frame, text="Số lần:").grid(row=4, column=1, sticky="w")
        ent_times = ttk.Entry(frame, width=10)
        ent_times.grid(row=4, column=2, sticky="w", pady=2)

        # ---- Console ----
        txt_out = scrolledtext.ScrolledText(
            frame, width=100, height=20, state="disabled", font=("Consolas", 10)
        )
        txt_out.grid(row=5, column=0, columnspan=5, sticky="nsew", padx=5, pady=5)
        frame.rowconfigure(5, weight=1)
        frame.columnconfigure(3, weight=1)

        # lưu tham chiếu tiện
        frame.ent_auth = ent_auth
        frame.txt_out = txt_out
        frame.ent_link = ent_link
        frame.ent_combo = ent_combo

        def warn(msg):
            prepend_log(txt_out, msg)

        # ---- parse combo (entry) ----
        def parse_combo():
            txt_line = ent_combo.get().strip()
            cookies, token = parse_cookie_token_line(txt_line)
            if not token:
                warn("Dòng phải có token (hoặc cookie|token, hoặc chứa EA...)!")
                return None, None
            return cookies, token

        # ---- Lấy danh sách cookie từ tab cố định ----
        def update_combo_list():
            fixed = getattr(root, "_duyet_fixed_tab", None)
            if fixed is None:
                messagebox.showerror(
                    "Lỗi", "Không tìm thấy tab danh sách cookie"
                )
                return
            raw = fixed.get_cookie_list_raw()
            raw = dedupe_lines_keep_order(raw)
            items_all = [x.strip() for x in raw if x.strip()]

            cookies_selected_elsewhere = set(
                v for k, v in selected_cookies.items() if k is not frame
            )
            filtered_items = [
                item for item in items_all if item not in cookies_selected_elsewhere
            ]
            combo_cookietoken["values"] = filtered_items
            if filtered_items:
                combo_cookietoken.current(0)
                ent_combo.delete(0, tk.END)
                ent_combo.insert(0, filtered_items[0])
                selected_cookies[frame] = filtered_items[0]
                fixed.update_display()
            else:
                ent_combo.delete(0, tk.END)
                if frame in selected_cookies:
                    del selected_cookies[frame]
                fixed.update_display()

        def on_combo_select(event):
            val = combo_var.get()
            old_val = selected_cookies.get(frame)
            if old_val != val:
                selected_cookies[frame] = val
                fixed = getattr(root, "_duyet_fixed_tab", None)
                if fixed:
                    fixed.update_display()

        combo_cookietoken.bind("<<ComboboxSelected>>", on_combo_select)

        # ---- Lấy auth TF/QQ cho tab hiện tại ----
        def fetch_tf_auth(entry):
            def task():
                try:
                    raw_auth = get_tf_auth_cached(force=True)
                    def ui():
                        entry.delete(0, tk.END)
                        entry.insert(0, raw_auth)
                        warn("Lấy auth TF thành công (random fp)")
                        set_tab_auth_type_for_frame(frame, "tf")
                    root.after(0, ui)
                except Exception as e:
                    root.after(
                        0,
                        lambda e=e: messagebox.showerror("TF Auth lỗi", str(e)),
                    )
            _spawn(task)

        def fetch_qq_auth(entry):
            def task():
                try:
                    raw_auth = get_qq_bearer(QQ_EMAIL, QQ_PASSWORD)
                    def ui():
                        entry.delete(0, tk.END)
                        entry.insert(0, raw_auth)
                        warn("Lấy auth QQ thành công (random fp)")
                        set_tab_auth_type_for_frame(frame, "qq")
                    root.after(0, ui)
                except Exception as e:
                    root.after(
                        0,
                        lambda e=e: messagebox.showerror("QQ Auth lỗi", str(e)),
                    )
            _spawn(task)

        # ---- Check trùng ID (link_id / worker_id) ----
        def on_worker_id_changed(event=None):
            new_wid = ent_link.get().strip()
            old_wid = getattr(frame, "_registered_worker_id", None)

            # nếu ID cũ khác ID mới thì bỏ mapping cũ
            if old_wid and old_wid != new_wid:
                if root.worker_id_to_tab.get(old_wid) is frame:
                    del root.worker_id_to_tab[old_wid]

            if not new_wid:
                frame._registered_worker_id = None
                lbl_id_status.config(text="")
                return

            if (
                new_wid in root.worker_id_to_tab
                and root.worker_id_to_tab[new_wid] is not frame
            ):
                other = root.worker_id_to_tab[new_wid]
                tabname = sub_nb.tab(other, "text")
                lbl_id_status.config(
                    text=f"⚠ ID đã tồn tại ở tab {tabname}"
                )
                warn(f"ID '{new_wid}' trùng với tab {tabname}.")
            else:
                root.worker_id_to_tab[new_wid] = frame
                lbl_id_status.config(text="")

            frame._registered_worker_id = new_wid

        ent_link.bind("<KeyRelease>", on_worker_id_changed)

        # ---- STOP MONITOR ----
        def stop_monitor(mark_error=False):
            frame.monitor_running = False
            set_indicator("#CCCCCC" if not mark_error else "#E53935")
            tabbar.mark_error(frame, bool(mark_error))
            stop_countdown()

        # ---- Lên lịch lần gọi call_results tiếp theo (khi mọi thứ OK) ----
        def schedule_next_check(system):
            if not frame.monitor_running or not getattr(frame, "_alive", True):
                return
            delay_ms = get_monitor_interval_ms()
            start_countdown(delay_ms // 1000)
            root.after(delay_ms, lambda: run_results_thread(system))

        # ---- Lên lịch "ấn check lại" sau delay (dùng khi auto-retry) ----
        def schedule_delayed_check(system):
            if not frame.monitor_running or not getattr(frame, "_alive", True):
                return
            if frame.scheduled_retry:
                return
            frame.scheduled_retry = True
            delay_ms = get_monitor_interval_ms()
            start_countdown(delay_ms // 1000)

            def _do():
                frame.scheduled_retry = False
                if frame.monitor_running and getattr(frame, "_alive", True):
                    on_check(system, preserve_counters=True)

            root.after(delay_ms, _do)

        # ---- Xác định hệ (tt / qq) dựa vào _auth_type ----
        def infer_system():
            atype = getattr(frame, "_auth_type", None)
            if atype == "tf":
                return "tt"
            elif atype == "qq":
                return "qq"
            # fallback: ưu tiên QQ
            return "qq"

        # ---- Bắt đầu monitor (sau khi đã gửi check-link) ----
        def start_monitor(system, reset_counters=True):
            wid = ent_link.get().strip()
            if (
                wid
                and wid in root.worker_id_to_tab
                and root.worker_id_to_tab[wid] is not frame
            ):
                other = root.worker_id_to_tab[wid]
                tabname = sub_nb.tab(other, "text")
                warn(f"⚠ Cảnh báo: ID '{wid}' đang tồn tại ở tab {tabname}.")

            if reset_counters:
                stop_monitor(mark_error=False)
                frame.last_success = None
                frame.no_increase_count = 0

            frame.monitor_running = True
            frame.monitor_system = system

            cur_ct = ent_combo.get().strip()
            if cur_ct:
                frame.used_cookie_tokens.add(cur_ct)

            warn(
                "Monitor: bắt đầu ({}), kiểm tra ngay rồi theo chu kỳ đã nhập.".format(
                    "Traffic90" if system == "tt" else "QQ88"
                )
            )
            set_indicator("#FFB300")
            tabbar.mark_error(frame, False)
            stop_countdown()
            run_results_thread(system)

        # ---- Auto check token sống / chết & thay cookie (monitor) ----
        def auto_replace_or_resubmit(force_replace=False):
            """
            Được gọi khi kết quả không tăng (monitor).
            Logic:
              - Mặc định: check token sống/chết để quyết định retry.
              - force_replace=True: luôn đổi cookie|token và check lại ngay.
            """
            cur_val = ent_combo.get().strip()
            if not cur_val:
                warn("Auto: không có cookie|token hiện tại.")
                stop_monitor(mark_error=True)
                return

            cookies, token = parse_cookie_token_line(cur_val)
            if not token:
                warn("Auto: dòng hiện tại không hợp lệ (không có token).")
                stop_monitor(mark_error=True)
                return

            def worker():
                try:
                    tf_auth = get_tf_auth_cached()
                    alive, _data = call_check_cookie(
                        token, cookies, tf_auth, system="tf"
                    )
                except Exception:
                    alive = False

                def _ui_after_check():
                    if not getattr(frame, "_alive", True):
                        return
                    ratio = getattr(frame, "_last_ratio", 0.0)
                    sys_for_log = (
                        "Traffic90" if frame.monitor_system == "tt" else "QQ88"
                    )

                    if alive and not force_replace:
                        if ratio >= 0.95:
                            warn(
                                f"[Auto] Token sống nhưng tỉ lệ đã đạt {ratio*100:.2f}% >= 95% — "
                                f"không đổi token, dừng theo dõi ({sys_for_log})."
                            )
                            stop_monitor(mark_error=False)
                        else:
                            warn(
                                "[Auto] Cookie|token hiện tại vẫn *SỐNG* → "
                                "sẽ ấn duyệt lại sau chu kỳ."
                            )
                            if frame.monitor_system:
                                schedule_delayed_check(frame.monitor_system)
                            else:
                                stop_monitor(mark_error=False)
                        return

                    # token chết hoặc bị ép đổi
                    frame.used_cookie_tokens.add(cur_val)
                    fixed = getattr(root, "_duyet_fixed_tab", None)
                    pool = fixed.get_cookie_list_raw() if fixed else []
                    others = set(
                        v for k, v in selected_cookies.items() if k is not frame
                    )
                    candidates = [
                        x
                        for x in pool
                        if x not in others and x not in frame.used_cookie_tokens
                    ]
                    if not candidates:
                        warn("Auto-replace: hết cookie|token để thay. Dừng.")
                        stop_monitor(mark_error=True)
                        return

                    import random as _rand

                    new_val = _rand.choice(candidates)
                    selected_cookies[frame] = new_val
                    ent_combo.delete(0, tk.END)
                    ent_combo.insert(0, new_val)
                    frame.used_cookie_tokens.add(new_val)
                    if fixed:
                        fixed.update_display()
                        if not alive:
                            fixed.append_replaced_if_dead(cur_val)

                    reason = "*ÉP ĐỔI*" if force_replace else "*CHẾT*"
                    warn(
                        f"Auto-replace: cookie|token cũ {reason} → đã đổi và sẽ duyệt lại ngay "
                        f"({sys_for_log})."
                    )
                    if frame.monitor_system:
                        # duyệt lại NGAY, giữ counters
                        on_check(frame.monitor_system, preserve_counters=True)
                    else:
                        warn(
                            "Chưa xác định hệ để check lại (monitor_system=None). Dừng."
                        )
                        stop_monitor(mark_error=True)

                root.after(0, _ui_after_check)

            _spawn(worker)

        # ---- RUN RESULTS (monitor) ----
        def run_results_thread(system):
            if not frame.monitor_running or not getattr(frame, "_alive", True):
                return

            auth = ent_auth.get().strip()
            worker_id = ent_link.get().strip()
            if not (auth and worker_id):
                warn("Monitor: thiếu Authorization hoặc Link ID.")
                stop_monitor(mark_error=True)
                return

            def task():
                try:
                    success, failure, pending, total = call_results(
                        system, auth, worker_id
                    )

                    def _update_ui():
                        if not getattr(frame, "_alive", True):
                            return
                        prev = frame.last_success
                        ratio = (success / total) if total > 0 else 0.0
                        frame._last_ratio = ratio
                        sys_name = "Traffic90" if system == "tt" else "QQ88"

                        # Nếu đạt 100% thì dừng luôn
                        if total > 0 and success == total:
                            frame.last_success = success
                            warn(
                                f"Monitor: {sys_name} đã đạt 100% ({success}/{total}). Dừng hẳn."
                            )
                            stop_monitor(mark_error=False)
                            return

                        if prev is None:
                            frame.last_success = success
                            frame.no_increase_count = 0
                            warn(
                                f"Monitor: {sys_name} success={success}/{total} (khởi tạo)."
                            )
                            set_indicator("#4CAF50")
                            tabbar.mark_error(frame, False)
                            schedule_next_check(system)
                            return

                        if success > prev:
                            frame.last_success = success
                            frame.no_increase_count = 0
                            warn(
                                f"Monitor: {sys_name} tăng {prev} -> {success}/{total} ✅. Tiếp tục."
                            )
                            set_indicator("#4CAF50")
                            tabbar.mark_error(frame, False)
                            schedule_next_check(system)
                            return

                        # Không tăng — phân tier theo tỉ lệ, nếu vẫn tăng (nhánh trên) đã return nên không đổi token
                        frame.no_increase_count += 1
                        if total > 0 and ratio >= 0.95:
                            warn(
                                f"Monitor: {sys_name} đạt {ratio*100:.2f}% >=95% nhưng không tăng — "
                                f"không đổi token, dừng theo dõi."
                            )
                            stop_monitor(mark_error=False)
                            return
                        if total > 0 and ratio >= 0.90:
                            if frame.no_increase_count > NO_INCREASE_LIMIT_90:
                                warn(
                                    f"Monitor: {sys_name} >=90% nhưng không tăng quá "
                                    f"{NO_INCREASE_LIMIT_90} lần. Dừng hẳn."
                                )
                                stop_monitor(mark_error=True)
                                return
                            warn(
                                f"Monitor: {sys_name} không tăng ({success}/{total}, {ratio*100:.2f}%) "
                                f"→ ép đổi token và duyệt lại ngay "
                                f"[{frame.no_increase_count}/{NO_INCREASE_LIMIT_90}]."
                            )
                            auto_replace_or_resubmit(force_replace=True)
                            return
                        if total > 0 and ratio >= 0.80:
                            if frame.no_increase_count > NO_INCREASE_LIMIT_80:
                                warn(
                                    f"Monitor: {sys_name} >=80% nhưng không tăng quá "
                                    f"{NO_INCREASE_LIMIT_80} lần. Dừng hẳn."
                                )
                                stop_monitor(mark_error=True)
                                return
                            warn(
                                f"Monitor: {sys_name} không tăng ({success}/{total}, {ratio*100:.2f}%) "
                                f"→ ép đổi token và duyệt lại ngay "
                                f"[{frame.no_increase_count}/{NO_INCREASE_LIMIT_80}]."
                            )
                            auto_replace_or_resubmit(force_replace=True)
                            return

                        if frame.no_increase_count > NO_INCREASE_LIMIT:
                            warn(
                                f"Monitor: {sys_name} không tăng quá {NO_INCREASE_LIMIT} lần liên tiếp. Dừng hẳn."
                            )
                            stop_monitor(mark_error=True)
                            return

                        warn(
                            f"Monitor: {sys_name} không tăng ({success}/{total}) — "
                            f"sẽ kiểm tra sống/chết và thay/nạp lại [{frame.no_increase_count}/{NO_INCREASE_LIMIT}]."
                        )
                        auto_replace_or_resubmit()

                    root.after(0, _update_ui)
                except Exception as ex:
                    root.after(
                        0,
                        lambda ex=ex: (
                            warn(f"Monitor: lỗi {ex}. Dừng."),
                            stop_monitor(mark_error=True),
                        ),
                    )

            _spawn(task)

        # ---- ẤN CHECK (gửi duyệt) ----
        def on_check(system, preserve_counters=False):
            """
            Khi ấn Check:
              - Nếu chưa có cookie|token → tự lấy từ DS.
              - Nếu có → check cookie:
                  + sống → gửi duyệt luôn.
                  + chết → tự đổi cookie|token, gửi duyệt với cái mới.
            """
            # Nếu chưa có cookie trong ô, tự lấy
            if not ent_combo.get().strip():
                update_combo_list()
            cur_line = ent_combo.get().strip()
            if not cur_line:
                warn(
                    "Không có Cookie|Token để dùng. Kiểm tra lại tab danh sách."
                )
                return

            cookies, token = parse_cookie_token_line(cur_line)
            auth = ent_auth.get().strip()
            linkid = ent_link.get().strip()
            if not all([cookies, token, auth, linkid]):
                warn(
                    "Nhập đủ cookie|token (hoặc token chứa EA...), Authorization và Link ID."
                )
                return

            # cảnh báo nếu ID đã ở tab khác
            if (
                linkid
                and linkid in root.worker_id_to_tab
                and root.worker_id_to_tab[linkid] is not frame
            ):
                other = root.worker_id_to_tab[linkid]
                tabname = sub_nb.tab(other, "text")
                warn(f"⚠ ID '{linkid}' đã tồn tại ở tab {tabname}.")

            def task():
                try:
                    # check token sống/chết bằng TF auth
                    tf_auth = get_tf_auth_cached()
                    alive, _ct_data = call_check_cookie(
                        token, cookies, tf_auth, system="tf"
                    )

                    use_cookies, use_token, old_val = cookies, token, None
                    if not alive:
                        # token chết → auto đổi trước khi gửi
                        old_val = cur_line
                        fixed = getattr(root, "_duyet_fixed_tab", None)
                        pool = fixed.get_cookie_list_raw() if fixed else []
                        frame.used_cookie_tokens.add(old_val)
                        others = set(
                            v
                            for k, v in selected_cookies.items()
                            if k is not frame
                        )
                        candidates = [
                            x
                            for x in pool
                            if x not in others
                            and x not in frame.used_cookie_tokens
                        ]
                        if not candidates:
                            def _ui_no_candidates():
                                warn(
                                    "Check: token *CHẾT*, nhưng hết cookie|token để thay."
                                )
                            root.after(0, _ui_no_candidates)
                            return

                        import random as _rand

                        new_val = _rand.choice(candidates)
                        use_cookies, use_token = parse_cookie_token_line(new_val)

                        def _ui_change_cookie():
                            selected_cookies[frame] = new_val
                            ent_combo.delete(0, tk.END)
                            ent_combo.insert(0, new_val)
                            frame.used_cookie_tokens.add(new_val)
                            if fixed:
                                fixed.update_display()
                                fixed.append_replaced_if_dead(old_val)
                            warn(
                                "Check: cookie|token cũ *CHẾT* → đã tự động đổi và gửi duyệt."
                            )

                        root.after(0, _ui_change_cookie)
                    else:
                        def _ui_alive():
                            warn("Check: cookie|token đang *SỐNG*, gửi duyệt luôn.")
                        root.after(0, _ui_alive)

                    status, data = call_check_link(
                        system, use_token, use_cookies, linkid, auth
                    )

                    def _ui_after():
                        if not getattr(frame, "_alive", True):
                            return
                        sysname = "Traffic90" if system == "tt" else "QQ88"
                        pretty = (
                            json.dumps(data, ensure_ascii=False, indent=2)
                            if not isinstance(data, str)
                            else data
                        )
                        prepend_log(
                            txt_out,
                            f"Check {sysname}: status={status}\n{pretty}",
                        )
                        if preserve_counters:
                            # Giữ counters, chỉ chạy monitor tiếp
                            frame.monitor_running = True
                            frame.monitor_system = system
                            run_results_thread(system)
                        else:
                            # Lần đầu check -> start monitor, reset counters
                            start_monitor(system, reset_counters=True)

                    root.after(0, _ui_after)
                except Exception as ex:
                    root.after(
                        0,
                        lambda ex=ex: (
                            warn(f"Gửi duyệt lại lỗi {ex}. Dừng."),
                            stop_monitor(mark_error=True),
                        ),
                    )

            _spawn(task)

        # ---- CHECK COOKIE (chỉ test, không gửi link) ----
        def on_check_cookie():
            cookies, token = parse_combo()
            if not all([cookies, token]):
                return

            def task():
                tf_auth = get_tf_auth_cached()
                alive, data = call_check_cookie(
                    token, cookies, tf_auth, system="tf"
                )

                def ui():
                    status = (
                        "[TF] Token sống!\n" if alive else "[TF] Token chết hoặc lỗi!\n"
                    )
                    prepend_log(
                        txt_out,
                        status + json.dumps(data, ensure_ascii=False, indent=2),
                    )

                root.after(0, ui)

            _spawn(task)

        # ---- LẤY KẾT QUẢ (khi ấn nút Kết quả) ----
        def on_results(system):
            auth = ent_auth.get().strip()
            worker_id = ent_link.get().strip()
            if not auth:
                warn("Nhập Authorization trước khi check kết quả!")
                return
            if not worker_id:
                warn("Nhập Link ID để lấy kết quả!")
                return

            def task():
                s, f_val, p, total = call_results(system, auth, worker_id)

                def _ui():
                    if not getattr(frame, "_alive", True):
                        return
                    name_disp = "Traffic90" if system == "tt" else "QQ88"
                    prepend_log(
                        txt_out,
                        f"{name_disp} Kết quả (page=1, limit=10000):\n"
                        f"Thành công: {s}/{total}\n"
                        f"Thất bại:   {f_val}/{total}\n"
                        f"Đang chờ:   {p}/{total}\n",
                    )

                root.after(0, _ui)

            _spawn(task)

        # ---- CLEAR CONSOLE ----
        def clear_console():
            txt_out.config(state="normal")
            txt_out.delete("1.0", tk.END)
            txt_out.config(state="disabled")

        # ---- Check / Kết quả AUTO CHỌN HỆ ----
        def on_check_auto():
            system = infer_system()
            on_check(system)

        def on_results_auto():
            system = infer_system()
            on_results(system)

        # ---- Tạo các nút theo thứ tự yêu cầu ----
        ttk.Button(btn_frame, text="Check", command=on_check_auto).pack(
            side="left", padx=5
        )
        ttk.Button(
            btn_frame, text="Kết quả", command=on_results_auto
        ).pack(side="left", padx=5)
        ttk.Button(
            btn_frame, text="Check Cookie", command=on_check_cookie
        ).pack(side="left", padx=5)
        ttk.Button(
            btn_frame,
            text="Stop Monitor",
            command=lambda: stop_monitor(mark_error=False),
        ).pack(side="left", padx=5)
        ttk.Button(
            btn_frame, text="Clear Console", command=clear_console
        ).pack(side="left", padx=5)

        # ---- Thêm tab ----
        sub_nb.add(frame, text=name)
        tabbar.add(frame, name)
        sub_nb.select(frame)
        tabbar.highlight_selected()
        return frame

    # ================== PHÂN BIỆT TAB DUYỆT / TAB DANH SÁCH ==================
    def is_worker_tab(widget) -> bool:
        try:
            text = sub_nb.tab(widget, "text")
        except tk.TclError:
            return False
        try:
            n = int(text)
            return n > 0
        except Exception:
            return False

    def iter_worker_frames():
        for child in sub_nb.winfo_children():
            if is_worker_tab(child):
                yield child

    # ---- Tạo tab cố định + tab 1 ----
    create_fixed_tab()
    create_worker_tab("1")

    # ================== SINH TÊN TAB MỚI (1,2,3...) ==================
    def alloc_new_tab_name() -> str:
        existing_nums = set()
        for child in sub_nb.winfo_children():
            try:
                text = sub_nb.tab(child, "text")
            except tk.TclError:
                continue
            try:
                n = int(text)
                if n > 0:
                    existing_nums.add(n)
            except ValueError:
                continue
        n = 1
        while n in existing_nums:
            n += 1
        return str(n)

    def add_tab():
        name = alloc_new_tab_name()
        create_worker_tab(name)

    # ================== THÊM NHIỀU TAB + TỰ LẤY AUTH TF/QQ ==================
    def add_many_tabs():
        dlg = tk.Toplevel(root)
        dlg.title("Thêm nhiều tab duyệt")
        dlg.resizable(False, False)

        ttk.Label(dlg, text="Số tab cần thêm:").grid(
            row=0, column=0, padx=10, pady=(10, 5), sticky="w"
        )
        var_count = tk.IntVar(value=2)
        spn = ttk.Spinbox(
            dlg, from_=1, to=50, textvariable=var_count, width=8
        )
        spn.grid(row=0, column=1, padx=10, pady=(10, 5), sticky="w")

        ttk.Label(
            dlg,
            text="Chọn hệ để lấy Authorization (áp cho TẤT CẢ tab mới):",
        ).grid(row=1, column=0, columnspan=2, padx=10, pady=(5, 5), sticky="w")
        var_sys = tk.StringVar(value="qq")
        fr_sys = ttk.Frame(dlg)
        fr_sys.grid(
            row=2, column=0, columnspan=2, padx=10, pady=(0, 10), sticky="w"
        )
        ttk.Radiobutton(
            fr_sys, text="QQ", variable=var_sys, value="qq"
        ).pack(side="left", padx=(0, 10))
        ttk.Radiobutton(
            fr_sys, text="TF", variable=var_sys, value="tf"
        ).pack(side="left")

        lbl_status = ttk.Label(dlg, text="", foreground="#444")
        lbl_status.grid(
            row=3, column=0, columnspan=2, padx=10, pady=(0, 8), sticky="w"
        )

        btn_fr = ttk.Frame(dlg)
        btn_fr.grid(row=4, column=0, columnspan=2, pady=(0, 10))
        btn_ok = ttk.Button(btn_fr, text="OK")
        btn_cancel = ttk.Button(btn_fr, text="Hủy", command=dlg.destroy)
        btn_ok.pack(side="left", padx=8)
        btn_cancel.pack(side="left", padx=8)

        def set_ui_busy(busy: bool):
            state = "disabled" if busy else "normal"
            spn.configure(state=state)
            for child in fr_sys.winfo_children():
                child.configure(state=state)
            btn_ok.configure(state=state)
            btn_cancel.configure(state="disabled" if busy else "normal")

        def create_tabs_with_token(token, cnt, sys_choice):
            new_frames = []
            for _ in range(cnt):
                name = alloc_new_tab_name()
                fr = create_worker_tab(name)
                new_frames.append(fr)
            for fr in new_frames:
                fr.ent_auth.delete(0, tk.END)
                fr.ent_auth.insert(0, token)
                prepend_log(
                    fr.txt_out,
                    f"Đã tự động set Authorization cho tab {sub_nb.tab(fr, 'text')}",
                )
                set_tab_auth_type_for_frame(fr, sys_choice)
            dlg.destroy()

        def on_ok():
            try:
                cnt = max(1, int(var_count.get()))
            except Exception:
                messagebox.showerror("Lỗi", "Số tab không hợp lệ.")
                return
            sys_choice = var_sys.get()
            set_ui_busy(True)
            lbl_status.config(text="Đang lấy Authorization...")

            def worker():
                try:
                    if sys_choice == "tf":
                        token = get_tf_auth_cached(force=True)
                    else:
                        token = get_qq_bearer(QQ_EMAIL, QQ_PASSWORD)
                except Exception as e:
                    root.after(
                        0,
                        lambda e=e: (
                            set_ui_busy(False),
                            lbl_status.config(
                                text=f"Lỗi lấy auth {sys_choice.upper()}: {e}"
                            ),
                        ),
                    )
                    return

                root.after(
                    0, lambda: create_tabs_with_token(token, cnt, sys_choice)
                )

            _spawn(worker)

        btn_ok.configure(command=on_ok)

        dlg.transient(root)
        dlg.grab_set()
        root.wait_window(dlg)

    # ================== ĐÓNG TAB (một tab / nhiều tab chọn) ==================
    def close_one_tab_widget(cur_widget):
        # Không cho đóng tab danh sách
        if not is_worker_tab(cur_widget):
            return

        # trả cookie|token về lịch sử
        fixed = getattr(root, "_duyet_fixed_tab", None)
        if fixed is not None:
            try:
                val = cur_widget.ent_combo.get().strip()
            except Exception:
                val = ""
            if val:
                fixed.append_replaced_if_dead(val)

        # xoá khỏi selected_cookies
        if cur_widget in selected_cookies:
            try:
                del selected_cookies[cur_widget]
            except Exception:
                pass

        # xoá mapping worker_id -> tab
        try:
            wid = getattr(cur_widget, "_registered_worker_id", None)
            if wid and root.worker_id_to_tab.get(wid) is cur_widget:
                del root.worker_id_to_tab[wid]
        except Exception:
            pass

        tabbar.remove_by_frame(cur_widget)
        sub_nb.forget(cur_widget)

        # cập nhật lại danh sách cookie hiển thị
        fixed = getattr(root, "_duyet_fixed_tab", None)
        if fixed:
            fixed.update_display()

    def close_tab():
        cur = sub_nb.select()
        if not cur:
            return
        cur_widget = sub_nb.nametowidget(cur)
        if not is_worker_tab(cur_widget):
            messagebox.showwarning(
                "Không được", "Không thể đóng tab 'Danh sách Cookie|Token'!"
            )
            return
        close_one_tab_widget(cur_widget)

    def close_selected_tabs():
        # đóng tất cả tab đang được multi-select (Ctrl + click)
        targets = [fr for fr in tabbar.get_multi_selected() if is_worker_tab(fr)]
        if not targets:
            messagebox.showinfo(
                "Thông báo",
                "Không có tab nào được chọn (Ctrl + click) để đóng.",
            )
            return
        for fr in list(targets):
            close_one_tab_widget(fr)

    # ================== GET ALL AUTH (TF / QQ) CHO NHIỀU TAB ==================
    def get_all_auth(sys_choice: str):
        """
        Nếu có multi-select → chỉ áp cho các tab đó.
        Nếu không → áp cho tất cả tab duyệt (1,2,3,...).
        """
        multi_frames = [
            fr for fr in tabbar.get_multi_selected() if is_worker_tab(fr)
        ]
        if multi_frames:
            targets = multi_frames
        else:
            targets = list(iter_worker_frames())

        if not targets:
            messagebox.showwarning(
                "Không có tab duyệt",
                "Không tìm thấy tab duyệt nào để cập nhật Authorization.",
            )
            return

        def worker():
            try:
                if sys_choice == "tf":
                    token = get_tf_auth_cached(force=True)
                else:
                    token = get_qq_bearer(QQ_EMAIL, QQ_PASSWORD)
            except Exception as e:
                root.after(
                    0, lambda e=e: messagebox.showerror("Lỗi lấy auth", str(e))
                )
                return

            def ui_apply():
                for fr in targets:
                    if not getattr(fr, "_alive", True):
                        continue
                    try:
                        fr.ent_auth.delete(0, tk.END)
                        fr.ent_auth.insert(0, token)
                        prepend_log(
                            fr.txt_out,
                            f"Get All Auth ({sys_choice.upper()}): đã cập nhật Authorization cho tab này.",
                        )
                        set_tab_auth_type_for_frame(fr, sys_choice)
                    except Exception:
                        pass

            root.after(0, ui_apply)

        _spawn(worker)

    def get_all_tf_auth():
        get_all_auth("tf")

    def get_all_qq_auth():
        get_all_auth("qq")

    # ================== TOOLBAR ==================
    ttk.Button(toolbar, text="Thêm Tab", command=add_tab).pack(
        side="left", padx=4
    )
    ttk.Button(toolbar, text="Thêm nhiều Tab…", command=add_many_tabs).pack(
        side="left", padx=4
    )
    ttk.Button(toolbar, text="Đóng Tab", command=close_tab).pack(
        side="left", padx=4
    )
    ttk.Button(
        toolbar, text="Đóng Tab chọn", command=close_selected_tabs
    ).pack(side="left", padx=4)

    ttk.Separator(toolbar, orient="vertical").pack(
        side="left", fill="y", padx=6
    )

    ttk.Button(toolbar, text="Get All TF Auth", command=get_all_tf_auth).pack(
        side="left", padx=4
    )
    ttk.Button(toolbar, text="Get All QQ Auth", command=get_all_qq_auth).pack(
        side="left", padx=4
    )

    # ================== SYNC HIGHLIGHT KHI ĐỔI TAB ==================
    def on_nb_changed(event=None):
        tabbar.highlight_selected()

    sub_nb.bind("<<NotebookTabChanged>>", on_nb_changed)
