# all.py
"""
TÍNH NĂNG:
1) Cửa sổ tự mở FULL màn hình (maximized), vẫn có thể thu nhỏ / kéo lại nếu muốn.
2) Nút +/- ở góc phải trên để ZOOM toàn app (thay đổi font như web), có label báo Zoom XX%.
   - Zoom tối thiểu 60%, tối đa 180%, lưu vào config_all/zoom.json.
3) Kéo-thả đổi vị trí tab + tự lưu thứ tự (config_all/tab_order.json).
4) Tab "Chia đôi": 2 panel độc lập (không đồng bộ):
   - Trái: attach từ check_sodu.py (tiêu đề "Số dư")
   - Phải: attach từ duyet_nhiemvu.py (tiêu đề "Duyệt nhiệm vụ")
5) Gắn thêm các tab nếu có file tương ứng (autocmt, check, nop_nhiemvu, check_sodu, duyet_nhiemvu, getpost, tab_xlsx, tab_page, ...).
"""

import os, sys, json, importlib, traceback
import tkinter as tk
from tkinter import ttk, messagebox
import tkinter.font as tkfont

# ====== CẤU HÌNH KÍCH THƯỚC ======
W_PERCENT_OF_SCREEN = 1.0
W_MAX, W_MIN = 1800, 1200

PACKAGE_DIR = os.path.dirname(os.path.abspath(__file__))
TABS_DIR = os.path.join(PACKAGE_DIR, "tabs")
BASE_DIR = os.path.dirname(PACKAGE_DIR)
if BASE_DIR not in sys.path:
    sys.path.insert(0, BASE_DIR)

# ====== THƯ MỤC LƯU CONFIG CHUNG ======
CONFIG_DIR = os.path.join(BASE_DIR, "config_all")
os.makedirs(CONFIG_DIR, exist_ok=True)

TAB_ORDER_FILE = os.path.join(CONFIG_DIR, "tab_order.json")

# ====== CẤU HÌNH ZOOM ======
ZOOM_FILE = os.path.join(CONFIG_DIR, "zoom.json")
ZOOM_MIN = 0.6
ZOOM_MAX = 1.8
ZOOM_STEP = 0.05  # mỗi lần bấm +/- sẽ tăng/giảm ~5%
BASE_FONT_NAMES = [
    "TkDefaultFont",
    "TkTextFont",
    "TkFixedFont",
    "TkMenuFont",
    "TkHeadingFont",
    "TkTooltipFont",
]

# DPI awareness (Windows)
try:
    if sys.platform.startswith("win"):
        import ctypes
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
except Exception:
    pass

# ====== ỨNG DỤNG CHÍNH ======
try:
    # FBToolApp: lớp app gốc có .root (Tk) và .tab_control (ttk.Notebook)
    from desktop.base_app import FBToolApp
except Exception:
    traceback.print_exc()
    raise SystemExit("❌ Không import được FBToolApp từ desktop/base_app.py")

# Các module tab có thể gắn thêm (nếu tồn tại)
OPTIONAL_TAB_MODULES = (
    "check",
    "nop_nhiemvu",
    "check_sodu",
    "duyet_nhiemvu",
    "getpost",          # 🔥 Tab GetPost
    "tab_xlsx",
    "tab_page",         # Tab Comment Page
    "ren",              # Tab tạo link & xuất Excel
    "share_page",       # Tab mời/nhận admin (tùy chọn)
    "clone48h",         # Tab đồng bộ tài nguyên clone48h
    "an_hien_page",     # Tab Ẩn/Hiện Page (tùy chọn)
)


# Module mục tiêu cho tab "Chia đôi"
SPLIT_LEFT_MODULE  = "desktop.tabs.check_sodu"       # "Số dư"
SPLIT_RIGHT_MODULE = "desktop.tabs.duyet_nhiemvu"    # "Duyệt nhiệm vụ"

# Tiêu đề tab gốc (phải khớp text= khi add trong mỗi module)
LEFT_TAB_TITLE  = "Số dư"
RIGHT_TAB_TITLE = "Duyệt nhiệm vụ"
SPLIT_TAB_TITLE = "Chia đôi"


# ---------- ZOOM / FONT SCALING ----------
def _save_zoom(scale: float):
    try:
        with open(ZOOM_FILE, "w", encoding="utf-8") as f:
            json.dump({"scale": float(scale)}, f, ensure_ascii=False, indent=2)
    except Exception:
        traceback.print_exc()


def _update_zoom_label(root: tk.Tk):
    """Cập nhật label Zoom: XX% nếu đã tạo control."""
    scale = getattr(root, "_zoom_scale", 1.0)
    percent = int(round(scale * 100))
    lbl = getattr(root, "_zoom_label", None)
    if lbl is not None:
        lbl.config(text=f"Zoom: {percent}%")


def _ensure_base_font_sizes(root: tk.Tk):
    """Lưu size gốc của các font Tk* để scale theo."""
    if hasattr(root, "_zoom_font_base_sizes"):
        return
    base_sizes = {}
    for name in BASE_FONT_NAMES:
        try:
            f = tkfont.nametofont(name)
            base_sizes[name] = f.cget("size")
        except tk.TclError:
            pass
    root._zoom_font_base_sizes = base_sizes


def _apply_zoom(root: tk.Tk, scale: float):
    """Scale font toàn app dựa trên các font Tk*."""
    try:
        scale = float(scale)
    except Exception:
        scale = 1.0

    scale = max(ZOOM_MIN, min(ZOOM_MAX, scale))
    _ensure_base_font_sizes(root)
    base_sizes = getattr(root, "_zoom_font_base_sizes", {})

    for name, base_size in base_sizes.items():
        try:
            f = tkfont.nametofont(name)
        except tk.TclError:
            continue
        try:
            new_size = int(round(base_size * scale))
        except Exception:
            new_size = base_size
        if new_size == 0:
            new_size = 1 if base_size > 0 else -1
        try:
            f.configure(size=new_size)
        except Exception:
            pass

    root._zoom_scale = scale
    _save_zoom(scale)
    _update_zoom_label(root)


def _zoom_delta(root: tk.Tk, steps: int):
    """Tăng/giảm zoom theo số nấc steps."""
    cur = getattr(root, "_zoom_scale", 1.0)
    new_scale = cur + steps * ZOOM_STEP
    _apply_zoom(root, new_scale)


def _init_zoom(root: tk.Tk):
    """Đọc zoom.json (nếu có), nếu không thì mặc định 100%."""
    scale = 1.0
    try:
        if os.path.exists(ZOOM_FILE):
            with open(ZOOM_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
                scale = float(data.get("scale", 1.0))
    except Exception:
        traceback.print_exc()
        scale = 1.0

    _apply_zoom(root, scale)


def _create_zoom_controls(root: tk.Tk):
    """
    Tạo cụm control zoom (Zoom: XX% [-] [+]) ở góc phải trên.
    """
    frm = ttk.Frame(root)
    lbl = ttk.Label(frm, text="Zoom: 100%")
    btn_minus = ttk.Button(
        frm, text="-", width=3, command=lambda: _zoom_delta(root, -1)
    )
    btn_plus = ttk.Button(
        frm, text=  "+", width=3, command=lambda: _zoom_delta(root, +1)
    )

    lbl.pack(side="left", padx=(0, 4))
    btn_minus.pack(side="left")
    btn_plus.pack(side="left", padx=(2, 0))

    # lưu để dùng lại
    root._zoom_label = lbl
    root._zoom_frame = frm

    # đặt góc trên bên phải, lệch vào 10px
    frm.place(relx=1.0, x=-10, y=5, anchor="ne")

    # cập nhật text đúng theo scale hiện tại
    _update_zoom_label(root)


# ---------- tiện ích chung ----------
def _get_tab_title(nb: ttk.Notebook, tab_id: str) -> str:
    try:
        return nb.tab(tab_id, "text") or str(tab_id)
    except Exception:
        return str(tab_id)


def _save_tab_order(nb: ttk.Notebook):
    try:
        order = [_get_tab_title(nb, t) for t in nb.tabs()]
        with open(TAB_ORDER_FILE, "w", encoding="utf-8") as f:
            json.dump({"order": order}, f, ensure_ascii=False, indent=2)
    except Exception:
        traceback.print_exc()


def _apply_saved_tab_order(nb: ttk.Notebook):
    """Đưa thứ tự tab về như đã lưu (nếu có)."""
    try:
        if not os.path.exists(TAB_ORDER_FILE):
            return
        saved = json.load(open(TAB_ORDER_FILE, "r", encoding="utf-8")).get("order", [])
        if not saved:
            return
        cur_ids = list(nb.tabs())
        title2ids = {}
        for tid in cur_ids:
            title2ids.setdefault(_get_tab_title(nb, tid), []).append(tid)

        ordered, used = [], set()
        for name in saved:
            arr = title2ids.get(name, [])
            for tid in arr:
                if tid not in used:
                    ordered.append(tid)
                    used.add(tid)
                    break
        for tid in cur_ids:
            if tid not in used:
                ordered.append(tid)
        for i, tid in enumerate(ordered):
            try:
                nb.insert(i, tid)
            except Exception:
                pass
    except Exception:
        traceback.print_exc()


def _enable_tab_drag_reorder(nb: ttk.Notebook):
    """Cho phép kéo-thả tab để đổi vị trí; tự lưu thứ tự."""
    st = {"drag": False, "tab": None, "moved": False}

    def idx(e):
        try:
            return nb.index(f"@{e.x},{e.y}")
        except Exception:
            return None

    def on_press(e):
        i = idx(e)
        if i is None:
            return
        st["drag"] = True
        st["tab"] = nb.tabs()[i]
        st["moved"] = False

    def on_motion(e):
        if not st["drag"]:
            return
        t = idx(e)
        if t is None:
            return
        try:
            cur = nb.index(st["tab"])
        except Exception:
            return
        if t != cur:
            try:
                nb.insert(t, st["tab"])
                st["moved"] = True
            except Exception:
                pass

    def on_release(e):
        if st["drag"] and st["moved"]:
            _save_tab_order(nb)
        st.update({"drag": False, "tab": None, "moved": False})

    nb.bind("<ButtonPress-1>", on_press, add="+")
    nb.bind("<B1-Motion>", on_motion, add="+")
    nb.bind("<ButtonRelease-1>", on_release, add="+")


# ---------- Split tab (KHÔNG ĐỒNG BỘ) ----------
class _AppProxy:
    """Proxy mỏng để module attach vào Notebook con."""
    def __init__(self, real_app, root, tab_control):
        self.root = root
        self.tab_control = tab_control
        self._real = real_app

    def __getattr__(self, k):
        return getattr(self._real, k)


class SplitTabController:
    """
    Tạo tab 'Chia đôi' chứa 2 Notebook con độc lập (không đồng bộ).
    Bên trái: attach từ module check_sodu (tiêu đề 'Số dư')
    Bên phải: attach từ module duyet_nhiemvu (tiêu đề 'Duyệt nhiệm vụ')
    """
    def __init__(self, app):
        self.app = app
        self.root: tk.Tk = app.root
        self.nb: ttk.Notebook = app.tab_control
        self.split_tab: ttk.Frame | None = None
        self.paned: ttk.Panedwindow | None = None
        self.left_nb: ttk.Notebook | None = None
        self.right_nb: ttk.Notebook | None = None

    def _attach_into(self, nb: ttk.Notebook, module_name: str, title_fb: str):
        """Nhúng UI từ module vào Notebook con. Nếu lỗi -> hiển thị thông báo."""
        try:
            mod = importlib.import_module(module_name)
            fn = getattr(mod, "attach", None)
            if callable(fn):
                proxy = _AppProxy(self.app, self.root, nb)
                fn(proxy)
                # nếu module không add tab nào, vẫn có 1 frame trống
                if not nb.tabs():
                    fr = ttk.Frame(nb)
                    nb.add(fr, text=title_fb)
            else:
                fr = ttk.Frame(nb)
                ttk.Label(fr, text=f"Module '{module_name}' không có attach(app)").pack(
                    padx=12, pady=12
                )
                nb.add(fr, text=title_fb)
        except Exception as e:
            fr = ttk.Frame(nb)
            ttk.Label(fr, text=f"Lỗi nạp {module_name}: {e}").pack(padx=12, pady=12)
            nb.add(fr, text=title_fb)
            traceback.print_exc()

    def install(self):
        if self.split_tab is not None and str(self.split_tab) in self.nb.tabs():
            return
        # Tạo tab "Chia đôi"
        self.split_tab = ttk.Frame(self.nb)
        self.nb.add(self.split_tab, text=SPLIT_TAB_TITLE)

        # Hai panel ngang
        self.paned = ttk.Panedwindow(self.split_tab, orient="horizontal")
        lf = ttk.Frame(self.paned)
        rf = ttk.Frame(self.paned)
        self.paned.add(lf, weight=1)
        self.paned.add(rf, weight=1)
        self.paned.pack(fill="both", expand=True)

        # Mỗi bên là Notebook con
        self.left_nb = ttk.Notebook(lf)
        self.left_nb.pack(fill="both", expand=True)
        self.right_nb = ttk.Notebook(rf)
        self.right_nb.pack(fill="both", expand=True)

        # Gắn UI vào mỗi bên
        self._attach_into(self.left_nb, SPLIT_LEFT_MODULE, LEFT_TAB_TITLE)
        self._attach_into(self.right_nb, SPLIT_RIGHT_MODULE, RIGHT_TAB_TITLE)


# ---------- Gắn các tab mở rộng (nếu có) ----------
def _attach_extra_tabs(app):
    for name in OPTIONAL_TAB_MODULES:
        # Nếu file module không tồn tại trong desktop/tabs thì bỏ qua luôn, không import
        module_path = os.path.join(TABS_DIR, f"{name}.py")
        if not os.path.isfile(module_path):
            continue

        try:
            mod = importlib.import_module(f"desktop.tabs.{name}")
        except Exception:
            print(f"⚠️ Lỗi import module {name}:")
            traceback.print_exc()
            continue

        try:
            fn = getattr(mod, "attach", None)
            if callable(fn):
                fn(app)
                print(f"✅ Đã gắn tab từ {name}.py")
            else:
                print(f"⚠️ {name}.py không có attach(app) — bỏ qua.")
        except Exception:
            print(f"⚠️ Lỗi khi attach tab từ {name}.py:")
            traceback.print_exc()


# ---------- Kích thước / full màn ----------
def _widen_only_x(root: tk.Tk):
    """Thiết lập kích thước ban đầu (phòng khi không zoomed được)."""
    try:
        root.update_idletasks()

        sw = root.winfo_screenwidth()
        cur_w = max(root.winfo_width(), W_MIN)
        tw = min(max(cur_w, int(sw * W_PERCENT_OF_SCREEN)), W_MAX)

        ch = root.winfo_height()
        if ch <= 1:
            ch = 720

        root.geometry(f"{tw}x{ch}+0+0")
        root.resizable(True, True)
        root.minsize(W_MIN, 1)
    except Exception:
        pass


def _maximize_window(root: tk.Tk):
    """Cố gắng mở full màn hình (maximized) cho đỡ phải bấm tay."""
    try:
        if sys.platform.startswith("win"):
            root.state("zoomed")
        else:
            try:
                root.attributes("-zoomed", True)
            except Exception:
                sw = root.winfo_screenwidth()
                sh = root.winfo_screenheight()
                root.geometry(f"{int(sw*0.98)}x{int(sh*0.96)}+0+0")
    except Exception:
        traceback.print_exc()
        _widen_only_x(root)


# ---------- main ----------
def main():
    root = tk.Tk()

    # Khởi tạo zoom trước khi tạo app (để widget sinh ra dùng font đã scale)
    _init_zoom(root)

    try:
        app = FBToolApp(root)
    except Exception:
        traceback.print_exc()
        messagebox.showerror(
            "Lỗi khởi tạo", "Không thể khởi tạo FBToolApp từ desktop/base_app.py"
        )
        return

    # Tạo cụm zoom controls sau khi app đã dựng xong layout
    _create_zoom_controls(root)

    # Mở full màn hình ngay từ đầu
    _maximize_window(root)

    # Gắn các tab mở rộng (nếu có file tương ứng)
    _attach_extra_tabs(app)

    # Tạo tab "Chia đôi" (độc lập, không đồng bộ)
    split = SplitTabController(app)
    split.install()

    # Kích hoạt kéo-thả đổi vị trí & áp thứ tự đã lưu
    try:
        nb = getattr(app, "tab_control", None)
        if nb is not None:
            _enable_tab_drag_reorder(nb)
            _apply_saved_tab_order(nb)
    except Exception:
        traceback.print_exc()

    def _on_close():
        try:
            nb = getattr(app, "tab_control", None)
            if nb is not None:
                _save_tab_order(nb)
        except Exception:
            pass
        root.destroy()

    root.protocol("WM_DELETE_WINDOW", _on_close)
    root.mainloop()


if __name__ == "__main__":
    main()
