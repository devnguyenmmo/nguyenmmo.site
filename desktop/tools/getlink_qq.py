import requests
from datetime import datetime, timezone, timedelta
import tkinter as tk
from tkinter import messagebox
import threading
import customtkinter as ctk
import json
from typing import List, Dict, Any, Tuple
from collections import Counter

# customtkinter setup
ctk.set_appearance_mode("System")  # "System", "Dark", "Light"
ctk.set_default_color_theme("blue")

# =============== CONFIG ===============
BASE_URL_LOG = "https://api-qq88.traffic90.com/api/v1/log-point-mission-spam"
BASE_URL_LINK = "https://api-qq88.traffic90.com/api/v1/link"
BASE_URL_AUTH = "https://api-qq88.traffic90.com/api/v1/auth/login"

USER_ID = ""  # user trong query ?user=...
API_KEY = ""

# Credentials used to authenticate and obtain a runtime token.
# Change these as needed.
EMAIL = ""
PASSWORD = ""
FP = ""

# Runtime token (populated at startup)
AUTH_TOKEN = None

DAYS = 7  # chỉ lấy log trong 7 ngày gần nhất

TARGET_REASON = "Tìm thấy domain trong comment trên Facebook."

# =============== HEADERS dùng chung ===============
HEADERS = {
    "accept": "application/json, text/plain, */*",
    "api_key": API_KEY,
    "referer": "https://qq88.traffic90.com/",
    "origin": "https://qq88.traffic90.com",
    "content-type": "application/json",
    "user-agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/143.0.0.0 Safari/537.36"
    ),
}

# Cache for users -> workers -> links to avoid refetching
USERS_CACHE = {}  # user_id -> {"user": user_obj, "workers": [{"id":..., "total":..., "links": [...]}, ...]}

# =============== ANALYTICS (search best minCountLink) ===============
ANALYTICS_URL = "https://api-qq88.traffic90.com/api/v1/analytics/top-5"
LIMIT_USER_FIXED = 200
MAX_SEARCH_ITERS = 20

def fetch_users_for_min_count(min_count_link: int) -> List[Dict[str, Any]]:
    params = {
        "limitUser": LIMIT_USER_FIXED,
        "minCountLink": min_count_link,
    }
    print(f"[*] Gọi API analytics với minCountLink = {min_count_link} ...")
    # Use AUTH_TOKEN if available
    headers = {**HEADERS}
    if AUTH_TOKEN:
        headers["Authorization"] = f"Bearer {AUTH_TOKEN}"

    try:
        resp = requests.get(ANALYTICS_URL, headers=headers, params=params, stream=True, timeout=60)
    except Exception as e:
        print(f"[!] Lỗi gọi analytics: {e}")
        return []

    if resp.status_code != 200:
        print(f"[!] HTTP {resp.status_code} - lỗi khi gọi analytics")
        try:
            print(resp.text)
        except Exception:
            pass
        return []

    users_data: List[Dict[str, Any]] = []
    for raw_line in resp.iter_lines(decode_unicode=True):
        if not raw_line:
            continue
        if raw_line.startswith(":"):
            continue
        try:
            obj = json.loads(raw_line)
        except json.JSONDecodeError:
            continue
        if obj.get("status") == 1 and obj.get("message") == "Success":
            data = obj.get("data")
            if isinstance(data, dict):
                users_data.append(data)

    print(f"    → Nhận được {len(users_data)} user.\n")
    return users_data

def normalize_active_counts(users: List[Dict[str, Any]]) -> None:
    if not users:
        return
    top_active = users[0].get("activeCount", 0)
    for u in users:
        active = u.get("activeCount", 0)
        u["activeCountNormalized"] = active - top_active

def search_best_min_count(start_min: int = 100, step_up: int = 20, step_down: int = 10,
                          max_iters: int = MAX_SEARCH_ITERS) -> Tuple[int, List[Dict[str, Any]], List[Tuple[int, int]]]:
    history: List[Tuple[int, int]] = []
    current_min = start_min
    current_users = fetch_users_for_min_count(current_min)
    current_count = len(current_users)
    history.append((current_min, current_count))
    best_min = current_min
    best_count = current_count
    best_users = current_users
    direction = "up"
    iters = 0
    while iters < max_iters:
        iters += 1
        if direction == "up":
            candidate_min = current_min + step_up
            if candidate_min < 1:
                candidate_min = 1
        else:
            candidate_min = current_min - step_down
            if candidate_min < 1:
                candidate_min = 1
        if candidate_min == current_min:
            break
        candidate_users = fetch_users_for_min_count(candidate_min)
        candidate_count = len(candidate_users)
        history.append((candidate_min, candidate_count))
        if candidate_count > best_count:
            best_count = candidate_count
            best_min = candidate_min
            best_users = candidate_users
        if direction == "up":
            if candidate_count > current_count:
                current_min = candidate_min
                current_count = candidate_count
                direction = "up"
            else:
                current_min = candidate_min
                current_count = candidate_count
                direction = "down"
        else:
            if candidate_count > current_count:
                current_min = candidate_min
                current_count = candidate_count
                direction = "down"
            else:
                break
    return best_min, best_users, history

# =============== WORKERSPAM FOR USER ===============
def fetch_workerspams_for_user(user_id: str, days: int = DAYS):
    now_utc = datetime.now(timezone.utc)
    cutoff = now_utc - timedelta(days=days)
    page = 1
    collected = []
    stop_all = False
    while not stop_all:
        params = {
            "user": user_id,
            "page": page,
            "limit": 100,
        }
        headers = {**HEADERS}
        if AUTH_TOKEN:
            headers["authorization"] = f"Bearer {AUTH_TOKEN}"
        resp = requests.get(BASE_URL_LOG, headers=headers, params=params, timeout=30)
        resp.raise_for_status()
        data = resp.json()
        results = data.get("results") or []
        total_pages = data.get("totalPages", page)
        if not results:
            break
        for item in results:
            time_str = item.get("createdAt")
            dt = parse_utc(time_str)
            if not dt:
                continue
            if dt < cutoff:
                stop_all = True
                break
            _id = item.get("_id")
            total_amount = item.get("totalAmount", 0)
            if _id:
                collected.append((_id, total_amount))
        if stop_all:
            break
        if page >= total_pages:
            break
        page += 1
    # unique
    seen = set()
    unique_items = []
    for _id, total_amount in collected:
        if _id not in seen:
            seen.add(_id)
            unique_items.append((_id, total_amount))
    return unique_items


def parse_utc(dt_str: str):
    """
    Parse chuỗi dạng '2026-01-25T05:28:52.679Z' về datetime UTC.
    """
    if not dt_str:
        return None
    if dt_str.endswith("Z"):
        dt_str = dt_str[:-1] + "+00:00"
    return datetime.fromisoformat(dt_str)


def fetch_recent_items(days: int = 7):
    """
    Trả về list (id, totalAmount) unique của các bản ghi
    có createdAt trong vòng `days` ngày gần nhất.
    Gặp bản ghi cũ hơn thì dừng luôn, không đọc tiếp.
    """
    now_utc = datetime.now(timezone.utc)
    cutoff = now_utc - timedelta(days=days)
    print("Now UTC   :", now_utc.isoformat())
    print("Cutoff UTC:", cutoff.isoformat())

    page = 1
    collected = []  # list tuple (id, totalAmount)
    stop_all = False

    while not stop_all:
        params = {
            "user": USER_ID,
            "page": page,
            "limit": 100,
        }
        # Use runtime token if available
        headers = {**HEADERS}
        if AUTH_TOKEN:
            headers["authorization"] = f"Bearer {AUTH_TOKEN}"
        resp = requests.get(BASE_URL_LOG, headers=headers, params=params, timeout=30)
        print(f"[PAGE {page}] HTTP {resp.status_code}")
        resp.raise_for_status()

        data = resp.json()
        results = data.get("results") or []
        total_pages = data.get("totalPages", page)

        if not results:
            print("Không còn results, dừng.")
            break

        for item in results:
            time_str = item.get("createdAt")
            dt = parse_utc(time_str)
            if not dt:
                continue

            if dt < cutoff:
                print(f"  Gặp bản ghi cũ hơn {days} ngày ({dt.isoformat()}) -> DỪNG.")
                stop_all = True
                break

            _id = item.get("_id")
            total_amount = item.get("totalAmount", 0)
            if _id:
                collected.append((_id, total_amount))

        print(f"  -> Tạm thời thu được {len(collected)} record (chưa uniq).")

        if stop_all:
            break

        if page >= total_pages:
            print("Đã tới trang cuối cùng, dừng.")
            break

        page += 1

    # Loại trùng theo _id, giữ record đầu tiên
    seen = set()
    unique_items = []
    for _id, total_amount in collected:
        if _id not in seen:
            seen.add(_id)
            unique_items.append((_id, total_amount))

    return unique_items


def fetch_links_for_workerspam(workerspam_id: str):
    """
    Gọi API /api/v1/link?workerspam=...:
    - gọi 1 lần limit=1 để lấy totalResults
    - gọi lại với limit = totalResults để lấy full
    Trả về list dict: {"linkUrl": ..., "reason": ...}
    """
    # Lần 1: lấy totalResults
    params = {
        "workerspam": workerspam_id,
        "page": 1,
        "limit": 1,
    }
    headers = {**HEADERS}
    if AUTH_TOKEN:
        headers["authorization"] = f"Bearer {AUTH_TOKEN}"
    r1 = requests.get(BASE_URL_LINK, headers=headers, params=params, timeout=30)
    r1.raise_for_status()
    data1 = r1.json()
    data_obj = data1.get("data") or {}
    total_results = data_obj.get("totalResults", 0)

    if total_results <= 0:
        return []

    # Lần 2: lấy full với limit = totalResults
    params["limit"] = total_results
    r2 = requests.get(BASE_URL_LINK, headers=headers, params=params, timeout=60)
    r2.raise_for_status()
    data2 = r2.json()
    data_obj2 = data2.get("data") or {}
    results = data_obj2.get("results") or []

    links = []
    for item in results:
        links.append(
            {
                "_id": item.get("_id"),
                "linkUrl": item.get("linkUrl"),
                "reason": item.get("reason"),
                "uid": item.get("uid"),
                "comment_id": item.get("comment_id"),
                "post_id": item.get("post_id"),
                "createdAt": item.get("createdAt"),
                "updatedAt": item.get("updatedAt"),
            }
        )

    return links


def get_auth_token(email: str, password: str, fp: str):
    """
    Đăng nhập bằng API và trả về token (string) hoặc raise exception nếu lỗi.
    """
    payload = {"email": email, "password": password, "fp": fp}
    resp = requests.post(BASE_URL_AUTH, headers=HEADERS, json=payload, timeout=30)
    resp.raise_for_status()
    data = resp.json()
    tokens = None
    try:
        tokens = data.get("data", {}).get("tokens")
    except Exception:
        tokens = None

    if not tokens:
        raise RuntimeError(f"Không lấy được token từ response: {data}")

    return tokens


# =============== TKINTER ===============
def show_links_popup(workerspam_line: str):
    """
    workerspam_line dạng: "<_id>|<totalAmount>"
    Parse _id rồi gọi API lấy link và hiển thị popup.
    Có:
      - Chế độ: Tất cả / chỉ link đủ điều kiện (reason = TARGET_REASON)
      - Nút Copy all link (copy toàn bộ link đang hiển thị)
    """
    workerspam_id = workerspam_line.split("|", 1)[0].strip()
    if not workerspam_id:
        return

    try:
        # Use runtime AUTH_TOKEN (populated on startup)
        links_data = fetch_links_for_workerspam(workerspam_id)
    except Exception as e:
        messagebox.showerror("Lỗi", f"Lỗi khi lấy link cho WORKER_SPAM_ID:\n{workerspam_id}\n\n{e}")
        return

    # Tách 2 list:
    all_links = [x["linkUrl"] for x in links_data if x.get("linkUrl")]
    reason_links = [
        x["linkUrl"]
        for x in links_data
        if x.get("linkUrl") and x.get("reason") == TARGET_REASON
    ]

    top = tk.Toplevel()
    if all_links:
        top.title(f"LINK của WORKER_SPAM_ID: {workerspam_id} (Tổng: {len(all_links)})")
    else:
        top.title(f"Không có link cho WORKER_SPAM_ID: {workerspam_id}")

    top.geometry("900x600")
    # local count vars (not displayed) to keep update_view logic simple
    count_total_var = tk.StringVar(value=f"Tổng link: {len(all_links)}")
    count_reason_var = tk.StringVar(value=f"Link đủ điều kiện: {len(reason_links)}")
    uid_stats_var = tk.StringVar(value="UIDs: 0")

    # ----- Thanh trên cùng: Radio + Copy -----
    top_frame = tk.Frame(top)
    top_frame.pack(fill="x", padx=5, pady=(5, 0))

    mode_var = tk.StringVar(value="all")  # "all" hoặc "reason"

    def update_view():
        text.config(state="normal")
        text.delete("1.0", "end")
        # Cập nhật số lượng link (sẽ tồn tại sau khi các widget đếm tạo xong)
        try:
            count_total_var.set(f"Tổng link: {len(all_links)}")
            count_reason_var.set(f"Link đủ điều kiện: {len(reason_links)}")
        except Exception:
            pass
        if mode_var.get() == "reason":
            current = reason_links
            if not current:
                text.insert("end", "Không có link đủ điều kiện (reason phù hợp).\n")
            else:
                for link in current:
                    text.insert("end", link + "\n")
        else:
            current = all_links
            if not current:
                text.insert("end", "Không có link.\n")
            else:
                for link in current:
                    text.insert("end", link + "\n")
        text.config(state="disabled")

    def copy_all():
        if mode_var.get() == "reason":
            current = reason_links
        else:
            current = all_links

        if not current:
            messagebox.showinfo("Copy", "Không có link để copy.")
            return

        text_to_copy = "\n".join(current)
        top.clipboard_clear()
        top.clipboard_append(text_to_copy)
        messagebox.showinfo("Copy", f"Đã copy {len(current)} link vào clipboard.")

    rb_all = tk.Radiobutton(
        top_frame,
        text="Hiện TẤT CẢ link",
        variable=mode_var,
        value="all",
        command=update_view,
    )
    rb_reason = tk.Radiobutton(
        top_frame,
        text='Chỉ link đủ điều kiện (reason đúng)',
        variable=mode_var,
        value="reason",
        command=update_view,
    )

    rb_all.pack(side="left")
    rb_reason.pack(side="left", padx=(10, 0))
    btn_copy = tk.Button(top_frame, text="Copy tất cả link đang hiển thị", command=copy_all)
    btn_copy.pack(side="right")

    # ----- Khung Text + Scroll -----
    frame = tk.Frame(top)
    frame.pack(fill="both", expand=True, padx=5, pady=5)

    scrollbar = tk.Scrollbar(frame)
    scrollbar.pack(side="right", fill="y")

    text = tk.Text(frame, wrap="none", yscrollcommand=scrollbar.set, font=("Consolas", 12))
    text.pack(side="left", fill="both", expand=True)

    scrollbar.config(command=text.yview)

    # Lần đầu: hiển thị toàn bộ
    update_view()


def on_listbox_right_click(event, listbox: tk.Listbox):
    try:
        index = listbox.nearest(event.y)
        if index < 0:
            return
        listbox.selection_clear(0, "end")
        listbox.selection_set(index)
        line = listbox.get(index)
    except Exception:
        return

    menu = tk.Menu(listbox, tearoff=0)
    menu.add_command(
        label="Xem link",
        command=lambda: show_links_popup(line)
    )
    try:
        menu.tk_popup(event.x_root, event.y_root)
    finally:
        menu.grab_release()


def launch_gui(items):
    root = ctk.CTk()
    root.title(f"WORKER_SPAM_ID trong {DAYS} ngày gần nhất")
    root.geometry("1000x700")
    # Top bar: start search button + status
    top_bar = ctk.CTkFrame(root, fg_color="transparent")
    top_bar.pack(fill="x", padx=8, pady=(8, 0))
    status_var = tk.StringVar(value="Sẵn sàng")
    btn_start_search = ctk.CTkButton(top_bar, text="Bắt đầu dò users", width=160)
    lbl_status = ctk.CTkLabel(top_bar, textvariable=status_var, anchor="w")
    btn_start_search.pack(side="left", padx=(0, 8))
    lbl_status.pack(side="left")

    # Paned layout: users | workerspam | link viewer
    paned = tk.PanedWindow(root, orient=tk.HORIZONTAL)
    paned.pack(fill="both", expand=True, padx=8, pady=8)

    # ----- Left pane: USERS (search + scrollable list) -----
    users_frame = ctk.CTkFrame(paned, width=320)
    paned.add(users_frame)

    search_var = tk.StringVar(value="")
    search_entry = ctk.CTkEntry(users_frame, textvariable=search_var, placeholder_text="Tìm kiếm user (tên/email)")
    search_entry.pack(fill="x", padx=8, pady=(8, 6))

    users_scrollable = ctk.CTkScrollableFrame(users_frame, width=300, height=520)
    users_scrollable.pack(fill="both", expand=True, padx=8, pady=(0, 6))

    user_buttons = []

    # Middle pane: WORKER_SPAM list
    workers_frame = ctk.CTkFrame(paned, width=300)
    paned.add(workers_frame)
    workers_label = ctk.CTkLabel(workers_frame, text="WORKER_SPAM_ID", anchor="w")
    workers_label.pack(fill="x", padx=8, pady=(8, 6))
    workers_scrollable = ctk.CTkScrollableFrame(workers_frame, width=280, height=520)
    workers_scrollable.pack(fill="both", expand=True, padx=8, pady=(0, 6))
    worker_buttons = []

    def on_worker_clicked(worker_id):
        # visual selection
        for btn in worker_buttons:
            try:
                if getattr(btn, "_wid_id", None) == worker_id:
                    btn.configure(fg_color="#2b6cb0")
                else:
                    btn.configure(fg_color="transparent")
            except Exception:
                pass
        # fetch links async
        selected_label_var.set(f"Đang tải link cho {worker_id} ...")
        count_total_var.set("Tổng link: ...")
        count_reason_var.set("Link đủ điều kiện: ...")
        text.config(state="normal")
        text.delete("1.0", "end")
        text.insert("end", "Đang tải...\n")
        text.config(state="disabled")

        def worker_thread():
            try:
                links_data = fetch_links_for_workerspam(worker_id)
            except Exception as e:
                err_txt = str(e)
                def show_err(err=err_txt):
                    messagebox.showerror("Lỗi", f"Lỗi khi lấy link cho WORKER_SPAM_ID:\n{worker_id}\n\n{err}")
                    selected_label_var.set("Chưa chọn WORKER_SPAM_ID")
                    count_total_var.set("Tổng link: 0")
                    count_reason_var.set("Link đủ điều kiện: 0")
                    text.config(state="normal")
                    text.delete("1.0", "end")
                    text.config(state="disabled")
                root.after(0, show_err)
                return
            root.after(0, lambda: render_links(worker_id, links_data))

        threading.Thread(target=worker_thread, daemon=True).start()

    def populate_workers(workers):
        # clear existing
        for b in worker_buttons:
            try:
                b.destroy()
            except Exception:
                pass
        worker_buttons.clear()
        print(f"[DEBUG] populate_workers: received {len(workers)} workers")
        # show placeholder if empty
        if not workers:
            placeholder = ctk.CTkLabel(workers_scrollable, text="Không có WORKER_SPAM_ID cho user này.", anchor="w")
            placeholder.pack(fill="x", padx=4, pady=6)
            worker_buttons.append(placeholder)
            return
        for w in workers:
            # workers can be tuple (_id, total) or dict {'id','total','links'}
            if isinstance(w, dict):
                _id = w.get("id")
                total_amount = w.get("total")
                links = w.get("links", [])
            else:
                _id, total_amount = w
                links = None
            # Shorten worker id for display: first 4 + .... + last 4
            if isinstance(_id, str) and len(_id) > 8:
                short_id = f"{_id[:4]}....{_id[-4:]}"
            else:
                short_id = _id
            display = f"{short_id}|{total_amount}"
            btn = ctk.CTkButton(workers_scrollable, text=display, width=260, fg_color="transparent", anchor="w",
                                command=lambda wid=_id: on_worker_clicked(wid))
            btn._wid_id = _id
            btn._links = links
            btn.pack(fill="x", padx=4, pady=2)
            worker_buttons.append(btn)

    def on_user_clicked(user_obj):
        # visual selection
        for btn in user_buttons:
            try:
                if getattr(btn, "_user_id", None) == user_obj.get("_id"):
                    btn.configure(fg_color="#2b6cb0")
                else:
                    btn.configure(fg_color="transparent")
            except Exception:
                pass

        # show loading in middle
        workers_label.configure(text=f"WORKER_SPAM_ID của {user_obj.get('user', {}).get('fullName','')}")
        for b in worker_buttons:
            try:
                b.destroy()
            except Exception:
                pass
        worker_buttons.clear()

        uid = user_obj.get("user", {}).get("_id") or user_obj.get("userId") or ""
        # If cached, populate immediately using cached workers (which may include links)
        cached = USERS_CACHE.get(uid)
        if cached and cached.get("workers"):
            populate_workers(cached.get("workers"))
            return

        def worker_thread():
            try:
                workers = fetch_workerspams_for_user(uid)
                print(f"[DEBUG] fetched {len(workers)} workers for user {uid}")
            except Exception as e:
                err_txt = str(e)
                def show_err(err=err_txt):
                    messagebox.showerror("Lỗi", f"Lỗi khi lấy workerspam cho user:\n{err}")
                root.after(0, show_err)
                return
            # store basic workers in cache (links None for now)
            USERS_CACHE[uid] = {"user": user_obj, "workers": [{"id": wid, "total": total, "links": None} for (wid, total) in workers]}
            root.after(0, lambda: populate_workers(workers))

        threading.Thread(target=worker_thread, daemon=True).start()

    def populate_users(users_list):
        for b in user_buttons:
            try:
                b.destroy()
            except Exception:
                pass
        user_buttons.clear()
        for u in users_list:
            uid = u.get("user", {}).get("_id", "") or u.get("userId", "") or u.get("user", {}).get("userId", "") or ""
            # Show only email prefix (before @); do not show full name
            email = u.get("user", {}).get("email", "") or ""
            email_prefix = email.split("@", 1)[0] if "@" in email else email
            active = u.get("activeCount", 0)
            txt = f"{email_prefix} | {active}"
            btn = ctk.CTkButton(users_scrollable, text=txt, width=300, fg_color="transparent", anchor="w",
                                command=lambda obj=u: on_user_clicked(obj))
            btn._user_id = uid
            btn.pack(fill="x", padx=4, pady=2)
            user_buttons.append(btn)

    def filter_users(*_):
        q = search_var.get().strip().lower()
        for btn in user_buttons:
            txt = btn.cget("text").lower()
            if not q or q in txt:
                btn.pack_configure(fill="x", padx=4, pady=2)
            else:
                btn.pack_forget()

    search_var.trace_add("write", filter_users)

    # Start search callback (assigned to button below)
    def start_search():
        btn_start_search.configure(state="disabled")
        status_var.set("Đang dò minCountLink...")

        def bg():
            try:
                best_min, best_users, history = search_best_min_count(
                    start_min=100, step_up=20, step_down=10, max_iters=MAX_SEARCH_ITERS
                )
                normalize_active_counts(best_users)
            except Exception as e:
                err_txt = str(e)
                def show_err(err=err_txt):
                    messagebox.showerror("Lỗi", f"Lỗi khi dò users:\n{err}")
                    status_var.set("Lỗi")
                    btn_start_search.configure(state="normal")
                root.after(0, show_err)
                return

            def finish():
                populate_users(best_users)
                status_var.set(f"Hoàn thành: {len(best_users)} users (min={best_min})")
                btn_start_search.configure(state="normal")

            root.after(0, finish)

        threading.Thread(target=bg, daemon=True).start()

    btn_start_search.configure(command=start_search)

    # If launch_gui was called with pre-fetched users, populate them immediately
    try:
        if items:
            populate_users(items)
            status_var.set(f"Đã load sẵn: {len(items)} users")
    except Exception:
        pass
    # After populating users, optionally prefetch workers+links in background for faster UX
    def prefetch_all_for_users(users_list):
        total_users = len(users_list)
        for idx, u in enumerate(users_list, start=1):
            uid = u.get("user", {}).get("_id")
            try:
                root.after(0, lambda s=f"Prefetching {idx}/{total_users}: users {uid}": status_var.set(s))
                workers = fetch_workerspams_for_user(uid)
                workers_with_links = []
                for wid, total in workers:
                    try:
                        links = fetch_links_for_workerspam(wid)
                    except Exception:
                        links = []
                    workers_with_links.append({"id": wid, "total": total, "links": links})
                USERS_CACHE[uid] = {"user": u, "workers": workers_with_links}
            except Exception as e:
                # continue on error
                print(f"[DEBUG] prefetch error for user {uid}: {e}")
                continue
        root.after(0, lambda: status_var.set(f"Prefetch complete ({total_users} users)"))

    # start prefetch in background automatically after a short idle if there are users loaded
    def start_prefetch_if_needed():
        try:
            if items:
                threading.Thread(target=lambda: prefetch_all_for_users(items), daemon=True).start()
        except Exception:
            pass
    root.after(1000, start_prefetch_if_needed)

    # ----- Right pane: link viewer and UID column -----
    links_frame = ctk.CTkFrame(paned)
    paned.add(links_frame)
    uid_frame = ctk.CTkFrame(paned, width=220)
    paned.add(uid_frame)

    # Top controls in right pane: selected id label, radios, counts, copy button
    right_top = ctk.CTkFrame(links_frame)
    right_top.pack(fill="x", padx=4, pady=(4, 0))

    selected_label_var = tk.StringVar(value="Chưa chọn WORKER_SPAM_ID")
    lbl_selected = ctk.CTkLabel(right_top, textvariable=selected_label_var, anchor="w")
    lbl_selected.pack(fill="x", pady=(6, 0))
    # UID stats string (hidden label removed; keep var for logic and popup)
    uid_stats_var = tk.StringVar(value="UIDs: 0")

    controls_frame = ctk.CTkFrame(right_top, fg_color="transparent")
    controls_frame.pack(fill="x", pady=(4, 6))

    # Count variables (used both by small labels and the counts_frame)
    count_total_var = tk.StringVar(value="Tổng link: 0")
    count_reason_var = tk.StringVar(value="Link đủ điều kiện: 0")

    # Links header + Left: checkboxes (All link, Link ok) with small count labels
    links_header = ctk.CTkLabel(controls_frame, text="Links", anchor="w", font=("Consolas", 12, "bold"))
    links_header.pack(side="left", anchor="n", padx=(4, 8), pady=(4, 0))

    cb_all_var = tk.IntVar(value=1)
    cb_ok_var = tk.IntVar(value=0)

    # Create a single switch and a counts summary label
    counts_summary_var = tk.StringVar(value="All link (0)  |  Link ok (0)")
    switch_var = tk.IntVar(value=1)  # 1 = All, 0 = Link ok
    lbl_counts_summary = ctk.CTkLabel(controls_frame, textvariable=counts_summary_var, anchor="w", font=("Consolas", 11))
    lbl_counts_summary.pack(side="left", padx=(0, 12))
    switch = ctk.CTkSwitch(controls_frame, text="", variable=switch_var, command=lambda: None)
    switch.pack(side="left")

    # Right: copy button (grouped on the right)
    right_controls = ctk.CTkFrame(controls_frame, fg_color="transparent")
    right_controls.pack(side="right", anchor="e", padx=(0, 6))

    # Copy button (smaller, consistent size)
    btn_copy = ctk.CTkButton(right_controls, text="Copy tất cả", width=160, height=32)
    btn_copy.pack(side="right", padx=(8, 0), pady=2)

    # cache latest uid counts so popup can show full breakdown
    uid_counts_cache: Dict[str, int] = {}
    # map uid -> list of linkUrl for current worker view
    uid_to_links_cache: Dict[str, List[str]] = {}

    def show_uid_popup(event=None):
        # show detailed uid -> count in a popup, sorted by count desc
        if not uid_counts_cache:
            messagebox.showinfo("UIDs", "Không có UID để hiển thị.")
            return
        top = tk.Toplevel()
        top.title("UID thống kê")
        top.geometry("400x400")
        popup_frame = tk.Frame(top)
        popup_frame.pack(fill="both", expand=True, padx=8, pady=8)

        sb = tk.Scrollbar(popup_frame)
        sb.pack(side="right", fill="y")

        text_uid = tk.Text(popup_frame, wrap="none", yscrollcommand=sb.set, font=("Consolas", 11))
        text_uid.pack(side="left", fill="both", expand=True)
        sb.config(command=text_uid.yview)

        text_uid.insert("end", "UID\tCount\n")
        text_uid.insert("end", "-" * 30 + "\n")
        for uid, cnt in sorted(uid_counts_cache.items(), key=lambda kv: kv[1], reverse=True):
            text_uid.insert("end", f"{uid}\t{cnt}\n")
        text_uid.config(state="disabled")

        def copy_all_uids():
            items = [f"{uid},{cnt}" for uid, cnt in sorted(uid_counts_cache.items(), key=lambda kv: kv[1], reverse=True)]
            top.clipboard_clear()
            top.clipboard_append("\n".join(items))
            messagebox.showinfo("Copy", f"Đã copy {len(items)} UID vào clipboard.")

        btn_copy_uid = tk.Button(top, text="Copy CSV", command=copy_all_uids)
        btn_copy_uid.pack(pady=(6, 0))

    # (UID popup still available via right-click on UID list)
    # UID column (separate pane) - single Text widget for smooth resizing
    uid_text_frame = ctk.CTkFrame(uid_frame)
    uid_text_frame.pack(fill="both", expand=True, padx=8, pady=8)
    uid_text_scroll = tk.Scrollbar(uid_text_frame)
    uid_text_scroll.pack(side="right", fill="y")
    uid_text = tk.Text(uid_text_frame, wrap="none", yscrollcommand=uid_text_scroll.set, font=("Consolas", 11))
    uid_text.pack(side="left", fill="both", expand=True)
    uid_text_scroll.config(command=uid_text.yview)
    uid_text.config(state="disabled")

    def on_uid_right_click(event):
        try:
            index = uid_text.index(f"@{event.x},{event.y}")
            line_start = uid_text.index(f"{index} linestart")
            line_end = uid_text.index(f"{index} lineend")
            line = uid_text.get(line_start, line_end).strip()
            if not line:
                return
            # parse uid before ":" if present
            uid = line.split(":", 1)[0].strip()
            if not uid:
                return
            links = uid_to_links_cache.get(uid) or []
            menu = tk.Menu(uid_text, tearoff=0)
            menu.add_command(label=f"Copy all links of {uid}", command=lambda u=uid, ls=links: copy_uid_links(u, ls))
            menu.tk_popup(event.x_root, event.y_root)
        finally:
            try:
                menu.grab_release()
            except Exception:
                pass

    def copy_uid_links(uid: str, links: List[str]):
        if not links:
            messagebox.showinfo("Copy", f"No links for UID {uid}.")
            return
        text_to_copy = "\n".join(links)
        root.clipboard_clear()
        root.clipboard_append(text_to_copy)
        messagebox.showinfo("Copy", f"Đã copy {len(links)} link(s) for UID {uid} into clipboard.")

    uid_text.bind("<Button-3>", on_uid_right_click)

    def populate_uid_scroll(uid_counts_obj: Counter):
        # update single Text widget (faster than many labels)
        uid_text.config(state="normal")
        uid_text.delete("1.0", "end")
        if not uid_counts_obj:
            uid_text.insert("end", "No UIDs\n")
        else:
            for uid, cnt in uid_counts_obj.most_common():
                uid_text.insert("end", f"{uid}: {cnt}\n")
        uid_text.config(state="disabled")

    # Text area for links with scrollbar
    text_frame = ctk.CTkFrame(links_frame)
    text_frame.pack(fill="both", expand=True, padx=4, pady=4)
    text_scrollbar = tk.Scrollbar(text_frame)
    text_scrollbar.pack(side="right", fill="y")
    # keep tk.Text for full text features inside CTkFrame
    text = tk.Text(text_frame, wrap="none", yscrollcommand=text_scrollbar.set, font=("Consolas", 12))
    text.pack(side="left", fill="both", expand=True)
    text_scrollbar.config(command=text.yview)

    # Helper to render links into right pane
    def render_links(workerspam_id: str, links_data: list):
        all_links = [x["linkUrl"] for x in links_data if x.get("linkUrl")]
        reason_links = [
            x["linkUrl"]
            for x in links_data
            if x.get("linkUrl") and x.get("reason") == TARGET_REASON
        ]

        selected_label_var.set(f"WORKER_SPAM_ID: {workerspam_id} (Tổng: {len(all_links)})")
        count_total_var.set(f"Tổng link: {len(all_links)}")
        count_reason_var.set(f"Link đủ điều kiện: {len(reason_links)}")
        # update small labels text
        try:
            counts_summary_var.set(f"All link ({len(all_links)})  |  Link ok ({len(reason_links)})")
            # sync switch state visual from cb vars
            if cb_all_var.get():
                switch_var.set(1)
            elif cb_ok_var.get():
                switch_var.set(0)
        except Exception:
            pass
        # UID statistics: count occurrences of 'uid' field in links_data
        # build uid -> links mapping and counts
        uid_to_links_cache.clear()
        for x in links_data:
            u = x.get("uid")
            if u:
                uid_to_links_cache.setdefault(u, []).append(x.get("linkUrl") or "")
        uids = [x.get("uid") for x in links_data if x.get("uid")]
        uid_counts = Counter(uids)
        uid_counts_cache.clear()
        uid_counts_cache.update({k: int(v) for k, v in uid_counts.items()})
        if uid_counts:
            total_occ = sum(uid_counts.values())
            unique_uids = len(uid_counts)
            top = ", ".join(f"{u}:{c}" for u, c in uid_counts.most_common(3))
            uid_stats_var.set(f"UIDs: {unique_uids} unique, total {total_occ}. Top: {top}")
        else:
            uid_stats_var.set("UIDs: 0")
        # update visible uid scroll pane
        try:
            populate_uid_scroll(uid_counts)
        except Exception:
            pass

        def update_view_inner():
            text.config(state="normal")
            text.delete("1.0", "end")
            # Determine which lists to show based on checkboxes
            show_all = bool(cb_all_var.get())
            show_ok = bool(cb_ok_var.get())

            if show_all and show_ok:
                current = all_links
            elif show_ok:
                current = reason_links
            elif show_all:
                current = all_links
            else:
                current = []

            if not current:
                # If no selection or empty, show helpful message
                if not (show_all or show_ok):
                    text.insert("end", "Không có lựa chọn hiển thị. Vui lòng chọn All link hoặc Link ok.\n")
                else:
                    text.insert("end", "Không có link.\n")
            else:
                for link in current:
                    text.insert("end", link + "\n")
            text.config(state="disabled")

        # Configure switch to toggle mode and trigger update
        try:
            def toggle_switch():
                if switch_var.get():
                    cb_all_var.set(1)
                    cb_ok_var.set(0)
                else:
                    cb_all_var.set(0)
                    cb_ok_var.set(1)
                update_view_inner()

            switch.configure(command=toggle_switch)
        except Exception:
            pass
        update_view_inner()

        # Copy behavior
        def copy_all_inner():
            show_all = bool(cb_all_var.get())
            show_ok = bool(cb_ok_var.get())
            if show_ok and not show_all:
                current = reason_links
            else:
                current = all_links

            if not current:
                messagebox.showinfo("Copy", "Không có link để copy.")
                return

            text_to_copy = "\n".join(current)
            root.clipboard_clear()
            root.clipboard_append(text_to_copy)
            messagebox.showinfo("Copy", f"Đã copy {len(current)} link vào clipboard.")

        btn_copy.configure(command=copy_all_inner)

    # Thêm label tổng số dưới cùng của users pane
    lbl = ctk.CTkLabel(users_frame, text=f"Tổng: {len(items)} users (unique)")
    lbl.pack(fill="x", pady=(6, 0))

    root.mainloop()


if __name__ == "__main__":
    # Đăng nhập để lấy token runtime
    try:
        token = get_auth_token(EMAIL, PASSWORD, FP)
        AUTH_TOKEN = token
        print("Đăng nhập thành công, đã lấy token.")
    except Exception as e:
        print(f"Không thể đăng nhập tự động: {e}")
        AUTH_TOKEN = None

    # Mở GUI ngay, bắt buộc người dùng bấm "Bắt đầu dò users" để chạy dò
    launch_gui([])
