# tab_xlsx.py
# -*- coding: utf-8 -*-
import os
import json
import random
import re
import tkinter as tk
from tkinter import ttk, filedialog, messagebox
from tkinter.scrolledtext import ScrolledText
from openpyxl import Workbook

# ============= ĐƯỜNG DẪN CONFIG =============
BASE_DIR = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
CONFIG_DIR = os.path.join(BASE_DIR, "config_all")
os.makedirs(CONFIG_DIR, exist_ok=True)

# file config XLSX (mới) + file cũ để migrate
XLSX_CONFIG_FILE = os.path.join(CONFIG_DIR, "xlsx_config.json")
XLSX_CONFIG_OLD = os.path.join(BASE_DIR, "xlsx_config.json")

# file bộ nhớ ghép link (mới) + file cũ để migrate
DATA_FILE = os.path.join(CONFIG_DIR, "link_memory.json")
DATA_FILE_OLD = os.path.join(BASE_DIR, "link_memory.json")


class XLSXTab:
    """
    Tab kết hợp 2 phần riêng:

    PHẦN 1: GHÉP LINK
      - Cột A1: list link /posts/...
      - Cột B1: list dòng chứa ID cuối (comment_id...)
      - Có ký hiệu (symbol), bộ nhớ used_posts / used_b, log.

      Sau khi bấm 'Ghép Link':
        => KẾT QUẢ được đẩy xuống Cột A2 của PHẦN 2 (Xuất XLSX).

    PHẦN 2: XUẤT XLSX
      - Cột A2: list link đã ghép (copy từ phần 1)
      - Cột B2: list phụ (bạn tự nhập)
      - Chia random A+B thành nhiều file xlsx như code cũ.

    Tất cả config & bộ nhớ đều lưu trong config_all/.
    """

    def __init__(self, notebook, title="Xuất XLSX"):
        self.notebook = notebook
        self.root = notebook.winfo_toplevel()

        # ====== bộ nhớ ghép link ======
        self.session_post_used = {}   # {symbol: set(post_key)}
        self.session_b_used = {}      # {symbol: set(last_id)}
        self.global_b_used = set()    # set(last_id) cho chế độ KHÔNG ký hiệu
        self.last_A_links = []        # lưu cột A1 lần cuối (phần GHÉP LINK)

        # ====== config XLSX ======
        self.cfg = self._load_cfg()
        self.save_dir = tk.StringVar(value=self.cfg.get("save_dir", ""))

        # ====== widget GHÉP LINK ======
        self.label_merge_A_title = None
        self.label_merge_B_title = None
        self.text_merge_A = None  # Cột A1 (ghép link)
        self.text_merge_B = None  # Cột B1 (ghép link)
        self.symbol_entry = None
        self.lbl_symbol_info = None  # Label hiển thị thông tin ký hiệu
        self.log_box = None

        # ====== widget XLSX ======
        self.label_xlsx_A_title = None
        self.label_xlsx_B_title = None
        self.text_xlsx_A = None   # Cột A2 (xuất xlsx)
        self.text_xlsx_B = None   # Cột B2 (xuất xlsx)

        self.spin_file_count = None
        self.entry_suffix = None
        self.lbl_folder = None
        self.entry_search = None
        self.list_files = None

        # ====== tạo tab ======
        self.tab = ttk.Frame(self.notebook)
        self.notebook.add(self.tab, text=title)

        # build UI trước rồi mới load memory để có widget mà đổ dữ liệu
        self._build_ui()
        self._load_memory()

        # nếu có last_A thì đổ vào Cột A1 (ghép link)
        if self.last_A_links and self.text_merge_A is not None:
            self.text_merge_A.insert("1.0", "\n".join(self.last_A_links))

        self._update_counts_merge()
        self._update_counts_xlsx()
        self._on_symbol_changed()  # Cập nhật hiển thị thông tin ký hiệu ban đầu

    # =========================================================
    #               CONFIG XLSX (save_dir)
    # =========================================================
    def _load_cfg(self):
        """Đọc cấu hình (thư mục lưu) từ config_all/xlsx_config.json (hoặc file cũ)."""
        path = XLSX_CONFIG_FILE
        if not os.path.exists(path) and os.path.exists(XLSX_CONFIG_OLD):
            path = XLSX_CONFIG_OLD

        try:
            return json.load(open(path, "r", encoding="utf-8"))
        except Exception:
            return {"save_dir": ""}

    def _save_cfg(self):
        """Ghi cấu hình (thư mục lưu) ra config_all/xlsx_config.json."""
        try:
            json.dump(
                self.cfg,
                open(XLSX_CONFIG_FILE, "w", encoding="utf-8"),
                indent=2,
                ensure_ascii=False,
            )
        except Exception:
            pass

    # =========================================================
    #                     BỘ NHỚ GHÉP LINK
    # =========================================================
    def _load_memory(self):
        """
        Đọc bộ nhớ từ file JSON (nếu có), hỗ trợ nhiều kiểu file cũ.
        Ưu tiên đọc trong config_all/link_memory.json, nếu không có thì thử file cũ.
        """
        self.session_post_used = {}
        self.session_b_used = {}
        self.global_b_used = set()
        self.last_A_links = []

        path = DATA_FILE
        if not os.path.exists(path) and os.path.exists(DATA_FILE_OLD):
            path = DATA_FILE_OLD

        if not os.path.exists(path):
            return

        try:
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)

            # Kiểu rất cũ: {"s1":[...], "s2":[...]} (chỉ used posts)
            if (
                isinstance(data, dict)
                and all(isinstance(v, list) for v in data.values())
                and "used" not in data
                and "used_posts" not in data
            ):
                self.session_post_used = {sym: set(posts) for sym, posts in data.items()}
                return

            if not isinstance(data, dict):
                return

            # Kiểu cũ: {"used": {...}, "last_A":[...]}
            if "used" in data and "used_posts" not in data:
                used_posts = data.get("used", {})
                self.session_post_used = {sym: set(posts) for sym, posts in used_posts.items()}
                self.last_A_links = data.get("last_A", [])
                return

            # Kiểu mới: used_posts + used_b + used_b_global + last_A
            used_posts = data.get("used_posts", {})
            used_b = data.get("used_b", {})
            used_b_global = data.get("used_b_global", [])
            self.last_A_links = data.get("last_A", [])

            self.session_post_used = {sym: set(posts) for sym, posts in used_posts.items()}
            self.session_b_used = {sym: set(ids_) for sym, ids_ in used_b.items()}
            self.global_b_used = set(used_b_global) if isinstance(used_b_global, list) else set()

        except Exception as e:
            print("Lỗi đọc bộ nhớ:", e)
            self.session_post_used = {}
            self.session_b_used = {}
            self.global_b_used = set()
            self.last_A_links = []

    def _save_memory(self, current_A=None):
        """Ghi bộ nhớ ra file JSON (kèm cột A1 gần nhất) vào config_all/link_memory.json."""
        try:
            if current_A is not None:
                self.last_A_links = list(current_A)

            data = {
                "used_posts": {
                    sym: sorted(list(posts)) for sym, posts in self.session_post_used.items()
                },
                "used_b": {
                    sym: sorted(list(ids_)) for sym, ids_ in self.session_b_used.items()
                },
                "used_b_global": sorted(list(self.global_b_used)),
                "last_A": self.last_A_links,
            }
            with open(DATA_FILE, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=2)
        except Exception as e:
            print("Lỗi ghi bộ nhớ:", e)

    def _clear_memory(self):
        """
        Xóa bộ nhớ:
        - Nếu có nhập ký hiệu: chỉ xóa bộ nhớ của ký hiệu đó
        - Nếu không nhập ký hiệu: xóa toàn bộ bộ nhớ
        """
        symbol = self.symbol_entry.get().strip()

        if symbol:
            # Xóa bộ nhớ theo ký hiệu cụ thể
            used_count = len(self.session_post_used.get(symbol, set()))
            b_count = len(self.session_b_used.get(symbol, set()))

            ok = messagebox.askyesno(
                f"Xóa bộ nhớ ký hiệu '{symbol}'",
                f"Bạn có chắc muốn XÓA bộ nhớ của ký hiệu '{symbol}' không?\n"
                f"- Xóa {used_count} post đã dùng\n"
                f"- Xóa {b_count} ID B đã dùng\n"
                f"- KHÔNG xóa danh sách cột A\n"
                f"- KHÔNG ảnh hưởng ký hiệu khác",
                parent=self.root,
            )
            if not ok:
                return

            # Xóa bộ nhớ của ký hiệu này
            if symbol in self.session_post_used:
                del self.session_post_used[symbol]
            if symbol in self.session_b_used:
                del self.session_b_used[symbol]

            # Lưu lại file (giữ lại ký hiệu khác + global)
            self._save_memory()

            self.log_box.insert(
                tk.END,
                f"✅ Đã xóa bộ nhớ ký hiệu '{symbol}' (posts + B ids).\n",
            )
        else:
            # Xóa toàn bộ bộ nhớ
            ok = messagebox.askyesno(
                "Xóa bộ nhớ",
                "Bạn có chắc muốn XÓA TOÀN BỘ bộ nhớ đã lưu không?\n"
                "- Xóa post đã dùng theo ký hiệu\n"
                "- Xóa ID cuối của B đã dùng (kể cả global)\n"
                "- Xóa danh sách cột A (phần GHÉP LINK) lưu vĩnh viễn\n"
                "- Xóa file link_memory.json (trong config_all)",
                parent=self.root,
            )
            if not ok:
                return

            self.session_post_used = {}
            self.session_b_used = {}
            self.global_b_used = set()
            self.last_A_links = []

            try:
                if os.path.exists(DATA_FILE):
                    os.remove(DATA_FILE)
            except Exception as e:
                self.log_box.insert(tk.END, f"[Lỗi] Không xóa được file {DATA_FILE}: {e}\n")

            self.log_box.insert(
                tk.END,
                "✅ Đã xóa toàn bộ bộ nhớ (posts + B ids + last_A) và reset file.\n",
            )

        self._update_counts_merge()
        self._on_symbol_changed()  # Cập nhật hiển thị thông tin ký hiệu

    # =========================================================
    #                     HÀM XỬ LÝ GHÉP LINK
    # =========================================================
    @staticmethod
    def _extract_last_id(text: str):
        """
        Lấy dãy số CUỐI CÙNG của dòng B.
        Ví dụ: 975..._122..._721... -> 721...
        """
        s = (text or "").strip()
        m = re.search(r"(\d+)\s*$", s)
        if m:
            return m.group(1)
        nums = re.findall(r"\d+", s)
        return nums[-1] if nums else None

    @staticmethod
    def _replace_comment_id(link_a: str, new_id: str):
        """
        Thay comment_id trong link A bằng ID mới,
        kể cả trường hợp comment_id= bị trống.
        Nếu chưa có comment_id thì tự ghép thêm.
        """
        new_id = str(new_id).strip()

        # tách fragment (#...) để không append sai vị trí
        if "#" in link_a:
            base, frag = link_a.split("#", 1)
            frag = "#" + frag
        else:
            base, frag = link_a, ""

        # đã có comment_id= (dù trống) -> replace value
        if re.search(r"([?&]comment_id=)", base):
            base = re.sub(r"([?&]comment_id=)[^&#]*", r"\g<1>" + new_id, base)
            return base + frag

        # chưa có comment_id -> append
        if "?" not in base:
            join_char = "?"
        else:
            join_char = "" if base.endswith("?") or base.endswith("&") else "&"

        return f"{base}{join_char}comment_id={new_id}{frag}"

    @staticmethod
    def _extract_post_key(link: str):
        """Lấy post id để so sánh trùng (ưu tiên /posts/<id>)."""
        m = re.search(r"/posts/([^/?&#]+)", link)
        if m:
            return m.group(1)
        base = link.split("?", 1)[0].split("#", 1)[0]
        return base.strip() if base.strip() else None

    def _get_list_AB_merge(self):
        """Lấy list A1 và B1 (strip, bỏ dòng trống) cho PHẦN GHÉP LINK."""
        list_A = [
            line.strip()
            for line in self.text_merge_A.get("1.0", tk.END).strip().splitlines()
            if line.strip()
        ]
        list_B = [
            line.strip()
            for line in self.text_merge_B.get("1.0", tk.END).strip().splitlines()
            if line.strip()
        ]
        return list_A, list_B

    def _get_list_AB_xlsx(self):
        """Lấy list A2 và B2 (strip, bỏ dòng trống) cho PHẦN XUẤT XLSX."""
        list_A = [
            line.strip()
            for line in self.text_xlsx_A.get("1.0", tk.END).splitlines()
            if line.strip()
        ]
        list_B = [
            line.strip()
            for line in self.text_xlsx_B.get("1.0", tk.END).splitlines()
            if line.strip()
        ]
        return list_A, list_B

    def _update_counts_merge(self, *_):
        """Cập nhật số dòng A1/B1 vào label (phần GHÉP LINK)."""
        if self.label_merge_A_title is None or self.label_merge_B_title is None:
            return
        list_A, list_B = self._get_list_AB_merge()
        self.label_merge_A_title.config(
            text=f"Cột A (GHÉP LINK) - {len(list_A)} dòng (link /posts/...)"
        )
        self.label_merge_B_title.config(
            text=f"Cột B (GHÉP LINK) - {len(list_B)} dòng (lấy số cuối dòng)"
        )

    def _update_counts_xlsx(self, *_):
        """Cập nhật số dòng A2/B2 vào label (phần XUẤT XLSX)."""
        if self.label_xlsx_A_title is None or self.label_xlsx_B_title is None:
            return
        list_A, list_B = self._get_list_AB_xlsx()
        self.label_xlsx_A_title.config(
            text=f"Cột A (XUẤT XLSX) - {len(list_A)} dòng"
        )
        self.label_xlsx_B_title.config(
            text=f"Cột B (XUẤT XLSX) - {len(list_B)} dòng"
        )

    def _on_text_modified_merge(self, event):
        """Callback khi text_merge_A/B thay đổi để cập nhật đếm dòng."""
        widget = event.widget
        widget.edit_modified(False)
        self._update_counts_merge()

    def _on_text_modified_xlsx(self, event):
        """Callback khi text_xlsx_A/B thay đổi để cập nhật đếm dòng."""
        widget = event.widget
        widget.edit_modified(False)
        self._update_counts_xlsx()

    def _on_symbol_changed(self, event=None):
        """
        Callback khi nhập/thay đổi ký hiệu.
        Hiển thị số lượng link A theo ký hiệu này.
        """
        if self.lbl_symbol_info is None:
            return

        symbol = self.symbol_entry.get().strip()
        list_A, _ = self._get_list_AB_merge()

        if not symbol:
            # Không có ký hiệu -> hiển thị tổng số link A hiện có
            self.lbl_symbol_info.config(text=f"Tổng link A hiện có: {len(list_A)}")
        else:
            # Có ký hiệu -> hiển thị đã dùng / còn lại (tổng + duy nhất)
            used_posts = self.session_post_used.get(symbol, set())
            total_A = len(list_A)

            # Đếm số link DUY NHẤT (loại bỏ trùng lặp)
            unique_keys = set()
            for link in list_A:
                post_key = self._extract_post_key(link)
                if post_key:
                    unique_keys.add(post_key)

            unique_A = len(unique_keys)
            used_count = len(used_posts)
            remaining = unique_A - used_count
            if remaining < 0:
                remaining = 0

            self.lbl_symbol_info.config(
                text=f"Ký hiệu '{symbol}': Đã dùng {used_count} link | Còn {remaining} link A mới (Tổng: {total_A}, Duy nhất: {unique_A})"
            )

    def _update_A_only(self):
        """Nút: lọc và chỉ giữ các dòng /posts/pfb trong CỘT A1 (GHÉP LINK), lưu vĩnh viễn."""
        list_A, _ = self._get_list_AB_merge()

        # Lọc chỉ giữ các dòng có dạng /posts/pfb
        filtered_A = [line for line in list_A if "/posts/pfb" in line]

        removed_count = len(list_A) - len(filtered_A)

        # Cập nhật lại text_merge_A với các dòng đã lọc
        self.text_merge_A.delete("1.0", tk.END)
        if filtered_A:
            self.text_merge_A.insert("1.0", "\n".join(filtered_A))

        # Lưu vào bộ nhớ
        self._save_memory(filtered_A)

        self.log_box.insert(
            tk.END,
            f"Đã lọc cột A: {len(filtered_A)} dòng giữ lại, {removed_count} dòng xóa (chỉ giữ /posts/pfb).\n",
        )
        self._update_counts_merge()

    def _process(self):
        """
        GHÉP LINK (PHẦN 1):

        - Dùng Cột A1 & B1 + ký hiệu.
        - Kết quả: ĐẨY xuống CỘT A2 (phần XUẤT XLSX).
        - Cột B2 bạn tự nhập rồi bấm 'TẠO XLSX'.

        Lưu ý: Nếu thiếu link A (số lượng A < số lượng B),
        sẽ báo lỗi và KHÔNG thực hiện ghép.
        """
        self.log_box.delete("1.0", tk.END)

        list_A, list_B = self._get_list_AB_merge()
        symbol = self.symbol_entry.get().strip()

        # luôn lưu A1 để mở lại tự có
        self._save_memory(list_A)
        self._update_counts_merge()

        # kết quả sẽ đưa vào đây, xong sẽ đẩy vào Cột A2
        new_links = []

        # ======= BỘ NHỚ B IDS (ĐÃ GHÉP TRƯỚC ĐÓ) =======
        if symbol:
            persist_B = self.session_b_used.get(symbol, set())
        else:
            persist_B = self.global_b_used

        # ================== CHẾ ĐỘ KHÔNG KÝ HIỆU ==================
        if not symbol:
            need = len(list_B)
            count_A = len(list_A)

            # KIỂM TRA: A >= B mới cho phép ghép
            if count_A < need:
                self.log_box.insert(
                    tk.END,
                    f"❌ LỖI: Số lượng link A ({count_A}) ít hơn số lượng cần ghép ({need}).\n\n"
                    f"Vui lòng bổ sung link A để có đủ {need} link.\n",
                )
                return

            available_A = list_A.copy()
            ok = 0
            skip_dup = 0
            skip_err = 0
            skip_oldB = 0

            for i in range(need):
                link_a = available_A[i]
                raw_b = list_B[i]

                post_key = self._extract_post_key(link_a) or link_a.strip()
                last_id = self._extract_last_id(raw_b)

                if not last_id:
                    self.log_box.insert(
                        tk.END,
                        f"[Lỗi] B dòng {i+1}: không lấy được số cuối.\n",
                    )
                    skip_err += 1
                    continue

                # bỏ qua nếu ID cuối của B đã ghép ở lần trước (global)
                if last_id in persist_B:
                    self.log_box.insert(
                        tk.END,
                        f"[Bỏ qua] B dòng {i+1}: ID cuối đã ghép trước đó ({last_id}).\n",
                    )
                    skip_oldB += 1
                    continue

                new_link = self._replace_comment_id(link_a, last_id)
                new_links.append(new_link)

                # chỉ khi ghép thành công mới lưu B id vào bộ nhớ vĩnh viễn
                persist_B.add(last_id)
                ok += 1

            # persist_B đang là self.global_b_used (tham chiếu), add() là đủ.
            self._save_memory(list_A)

            self.log_box.insert(tk.END, "Chế độ không ký hiệu:\n")
            self.log_box.insert(tk.END, f"- Đã ghép: {ok}\n")
            if skip_oldB > 0:
                self.log_box.insert(
                    tk.END,
                    f"- Bỏ qua do B đã ghép trước đó: {skip_oldB}\n",
                )
            if skip_err > 0:
                self.log_box.insert(
                    tk.END,
                    f"- Bỏ qua do lỗi: {skip_err}\n",
                )

        # ================== CHẾ ĐỘ CÓ KÝ HIỆU ==================
        else:
            need = len(list_B)
            if need == 0:
                self.log_box.insert(tk.END, "Không có dòng nào ở cột B (GHÉP LINK) để ghép.\n")
                return

            used_posts = self.session_post_used.get(symbol, set())

            # chọn tối đa 'need' link A1 chưa dùng (theo post_key) cho ký hiệu này
            chosen = []  # [(link_a, post_key), ...]

            for link_a in list_A:
                if len(chosen) >= need:
                    break

                post_key = self._extract_post_key(link_a)
                if not post_key:
                    continue

                if post_key in used_posts:
                    continue

                chosen.append((link_a, post_key))

            available_A_count = len(chosen)

            # KIỂM TRA: A mới >= B mới mới cho phép ghép
            if available_A_count < need:
                # Đếm tổng số link A (có thể có trùng lặp)
                total_A_with_dups = len(list_A)

                # Đếm số link DUY NHẤT (loại bỏ trùng lặp)
                unique_keys = set()
                for link in list_A:
                    post_key = self._extract_post_key(link)
                    if post_key:
                        unique_keys.add(post_key)
                unique_A = len(unique_keys)

                self.log_box.insert(
                    tk.END,
                    f"❌ LỖI: Thiếu link A mới cho ký hiệu '{symbol}'.\n"
                    f"- Link A khả dụng (duy nhất): {available_A_count}\n"
                    f"- Cần ghép: {need}\n"
                    f"- Còn thiếu: {need - available_A_count} link A\n\n"
                    f"Chi tiết:\n"
                    f"- Tổng dòng A: {total_A_with_dups}\n"
                    f"- Link DUY NHẤT: {unique_A} (loại bỏ trùng lặp)\n"
                    f"- Đã dùng trước đó: {len(used_posts)}\n"
                    f"- Link A MỚI còn lại: {available_A_count}\n\n"
                    f"Vui lòng thêm link A (DUY NHẤT) để có đủ {need} link.\n",
                )
                return

            ok = 0
            skip_dup = 0
            skip_err = 0
            skip_oldB = 0

            for i in range(need):
                link_a, post_key = chosen[i]
                raw_b = list_B[i]
                last_id = self._extract_last_id(raw_b)

                if not last_id:
                    self.log_box.insert(
                        tk.END,
                        f"[Lỗi] B dòng {i+1}: không lấy được số cuối từ B.\n",
                    )
                    skip_err += 1
                    continue

                # bộ nhớ B theo ký hiệu
                if last_id in persist_B:
                    self.log_box.insert(
                        tk.END,
                        f"[Bỏ qua] B dòng {i+1}: ID cuối đã ghép trước đó ({last_id}).\n",
                    )
                    skip_oldB += 1
                    continue

                new_link = self._replace_comment_id(link_a, last_id)
                new_links.append(new_link)

                used_posts.add(post_key)
                persist_B.add(last_id)
                ok += 1

            # lưu bộ nhớ vĩnh viễn
            self.session_post_used[symbol] = used_posts
            self.session_b_used[symbol] = persist_B
            self._save_memory(list_A)

            self.log_box.insert(tk.END, f"== Ký hiệu: {symbol} ==\n")
            self.log_box.insert(tk.END, f"- Đã ghép: {ok}\n")
            if skip_oldB > 0:
                self.log_box.insert(
                    tk.END,
                    f"- Bỏ qua do B đã ghép trước đó: {skip_oldB}\n",
                )
            if skip_err > 0:
                self.log_box.insert(
                    tk.END,
                    f"- Bỏ qua do lỗi: {skip_err}\n",
                )
            self.log_box.insert(
                tk.END,
                f"- Tổng post đã dùng cho {symbol}: {len(used_posts)} (kể cả lần trước).\n",
            )
            self.log_box.insert(
                tk.END,
                f"- Tổng ID B đã dùng cho {symbol}: {len(persist_B)} (kể cả lần trước).\n",
            )

        # ===== ĐẨY KẾT QUẢ GHÉP XUỐNG CỘT A2 (XUẤT XLSX) =====
        if new_links:
            self.text_xlsx_A.delete("1.0", tk.END)
            self.text_xlsx_A.insert("1.0", "\n".join(new_links))
            self._update_counts_xlsx()
            self.log_box.insert(
                tk.END,
                f"\n✅ Đã ghép {len(new_links)} link, đẩy xuống CỘT A (phần XUẤT XLSX).\n"
            )
            self.log_box.insert(
                tk.END,
                f"📊 Đã ghép đủ {len(new_links)} link theo số lượng cột B.\n"
            )
        else:
            self.log_box.insert(
                tk.END,
                "\n[Chú ý] Không có link nào được ghép để đẩy xuống Cột A (XUẤT XLSX).\n",
            )

    # =========================================================
    #                XLSX: THƯ MỤC LƯU + LIST FILE
    # =========================================================
    def _choose_folder(self):
        folder = filedialog.askdirectory(
            title="Chọn thư mục lưu XLSX", parent=self.root
        )
        if folder:
            self.save_dir.set(folder)
            self.lbl_folder.config(text=folder)
            self.cfg["save_dir"] = folder
            self._save_cfg()
            self._update_list()

    def _copy_all_paths(self):
        """Sao chép toàn bộ đường dẫn trong Listbox vào clipboard."""
        count = self.list_files.size()
        if count == 0:
            messagebox.showinfo(
                "Thông báo",
                "Không có đường dẫn nào để sao chép.",
                parent=self.root,
            )
            return

        paths = [self.list_files.get(i) for i in range(count)]
        text = "\n".join(paths)

        try:
            self.root.clipboard_clear()
            self.root.clipboard_append(text)
            self.root.update()
            messagebox.showinfo(
                "Đã sao chép",
                f"Đã sao chép {count} đường dẫn vào clipboard.",
                parent=self.root,
            )
        except Exception as e:
            messagebox.showerror(
                "Lỗi clipboard", f"Không sao chép được.\n{e}", parent=self.root
            )

    def _update_list(self, event=None):
        """
        Liệt kê file .xlsx trong thư mục đã chọn, lọc theo text nhập,
        sắp xếp theo số thứ tự đầu tên (1_, 2_ 10_...) và hiển thị FULL PATH.
        """
        folder = self.save_dir.get()
        self.list_files.delete(0, tk.END)

        if not folder or not os.path.isdir(folder):
            return

        text = self.entry_search.get().lower().strip()

        try:
            files = os.listdir(folder)
        except Exception:
            return

        items = []
        for fn in files:
            if ".xlsx" in fn.lower() and text in fn.lower():
                full_path = os.path.join(folder, fn)

                # lấy số ở đầu tên file nếu có (1_a.xlsx -> 1)
                m = re.match(r"^(\d+)", fn)
                if m:
                    num = int(m.group(1))
                else:
                    # nếu không có số, cho về cuối
                    num = 10 ** 9

                items.append(((num, fn.lower()), full_path))

        # sắp xếp theo (số đầu, tên thường)
        items.sort(key=lambda x: x[0])

        for _, full_path in items:
            self.list_files.insert(tk.END, full_path)

    # =========================================================
    #                     TẠO FILE XLSX
    # =========================================================
    def _make_xlsx(self):
        """
        TẠO XLSX (PHẦN 2):

        - Dùng Cột A2 & Cột B2 hiện tại.
        - Sau khi bạn đã GHÉP LINK, A2 đã là link hoàn chỉnh; B2 là list mới bạn nhập.
        """
        folder = self.save_dir.get()
        if not folder:
            messagebox.showerror(
                "Lỗi", "Chưa chọn thư mục lưu.", parent=self.root
            )
            return

        # Số file
        try:
            file_count = int(self.spin_file_count.get())
            if file_count <= 0:
                raise ValueError
        except Exception:
            messagebox.showerror(
                "Lỗi", "Số file phải là số nguyên dương.", parent=self.root
            )
            return

        suffix = self.entry_suffix.get().strip()

        # Đọc dữ liệu A2 / B2
        lines_a, lines_b = self._get_list_AB_xlsx()

        # Cho phép B2 trống, nhưng A2 bắt buộc phải có dữ liệu
        if not lines_a and not lines_b:
            messagebox.showerror(
                "Lỗi", "Cả cột A và cột B (phần XUẤT XLSX) đều đang trống.", parent=self.root
            )
            return

        if not lines_a:
            messagebox.showerror(
                "Lỗi", "Cột A (XUẤT XLSX) không có dòng nào.", parent=self.root
            )
            return
        # Cột B có thể trống, không bắt buộc

        len_a = len(lines_a)
        len_b = len(lines_b)
        total_lines = len_a + len_b

        # Mỗi file phải có ít nhất 1 dòng
        if total_lines < file_count:
            messagebox.showerror(
                "Lỗi",
                f"Tổng số dòng (A+B) = {total_lines} ít hơn số file ({file_count}).",
                parent=self.root,
            )
            return

        # ====== RANDOM SỐ DÒNG MỖI FILE (50%–150% so với trung bình) ======
        base = total_lines / file_count
        low = max(1, int(round(base * 0.3)))      # ≈ 50% (theo code cũ)
        high = max(low, int(round(base * 1.8)))   # ≈ 150%

        # Sinh size ngẫu nhiên trong [low, high]
        sizes = [random.randint(low, high) for _ in range(file_count)]
        s = sum(sizes)

        # Chỉnh lại để tổng đúng = total_lines
        if s > total_lines:
            diff = s - total_lines
            while diff > 0:
                changed = False
                for i in range(file_count):
                    if diff == 0:
                        break
                    if sizes[i] > low:
                        sizes[i] -= 1
                        diff -= 1
                        changed = True
                if not changed:
                    break
        elif s < total_lines:
            diff = total_lines - s
            while diff > 0:
                changed = False
                for i in range(file_count):
                    if diff == 0:
                        break
                    if sizes[i] < high:
                        sizes[i] += 1
                        diff -= 1
                        changed = True
                if not changed:
                    break

        # Xáo trộn A2 để random thứ tự
        shuffled_a = list(lines_a)
        random.shuffle(shuffled_a)

        a_idx = 0
        b_idx = 0
        created_files = []

        # ================== TẠO CÁC FILE ==================
        for i in range(file_count):
            cap = sizes[i]          # tổng số dòng cần cho file này
            remaining = cap

            part_a = []
            part_b = []

            # Lấy A trước
            if a_idx < len(shuffled_a):
                take_a = min(remaining, len(shuffled_a) - a_idx)
                part_a = shuffled_a[a_idx:a_idx + take_a]
                a_idx += take_a
                remaining -= take_a

            # Nếu còn chỗ thì lấy B
            if remaining > 0 and b_idx < len(lines_b):
                take_b = min(remaining, len(lines_b) - b_idx)
                part_b = lines_b[b_idx:b_idx + take_b]
                b_idx += take_b
                remaining -= take_b

            all_lines = part_a + part_b

            if not all_lines:
                continue

            # Tên file: 1_a.xlsx, 2_a.xlsx,... hoặc 1.xlsx nếu không suffix
            if suffix:
                file_name = f"{i + 1}_{suffix}.xlsx"
            else:
                file_name = f"{i + 1}.xlsx"

            full_path = os.path.join(folder, file_name)

            # Tạo workbook
            wb = Workbook()
            ws = wb.active
            ws["A1"] = "Danh sách link"

            r = 2
            for line in all_lines:
                ws[f"A{r}"] = line
                r += 1

            try:
                wb.save(full_path)
                created_files.append((full_path, len(part_a), len(part_b)))
            except Exception as e:
                messagebox.showerror(
                    "Lỗi ghi file", f"{full_path}\n{e}", parent=self.root
                )
                return

        if not created_files:
            messagebox.showwarning(
                "Cảnh báo",
                "Không tạo được file nào (có thể tổng dòng không đủ).",
                parent=self.root,
            )
            return

        # Thông báo tổng kết
        msg_lines = ["Đã tạo các file (random 50%–150% so với trung bình):"]
        for path, ca, cb in created_files:
            msg_lines.append(
                f"- {os.path.basename(path)} (A={ca}, B={cb}, tổng={ca + cb})"
            )
        messagebox.showinfo("Thành công", "\n".join(msg_lines), parent=self.root)

        # Cập nhật list file
        self._update_list()

    # =========================================================
    #                       BUILD UI
    # =========================================================
    def _build_ui(self):
        # ---------- PHẦN 1: GHÉP LINK ----------
        frame_merge = ttk.LabelFrame(self.tab, text="PHẦN 1: Ghép Link")
        frame_merge.pack(fill="both", expand=True, padx=10, pady=10)

        left_m = ttk.Frame(frame_merge)
        left_m.pack(side="left", fill="both", expand=True, padx=(5, 2), pady=5)

        right_m = ttk.Frame(frame_merge)
        right_m.pack(side="left", fill="both", expand=True, padx=(2, 5), pady=5)

        # Cột A1
        self.label_merge_A_title = ttk.Label(
            left_m, text="Cột A (GHÉP LINK) - 0 dòng"
        )
        self.label_merge_A_title.pack(anchor="w")
        self.text_merge_A = ScrolledText(left_m, height=10, wrap="none")
        self.text_merge_A.pack(fill="both", expand=True, pady=(2, 2))

        # Cột B1
        self.label_merge_B_title = ttk.Label(
            right_m, text="Cột B (GHÉP LINK) - 0 dòng"
        )
        self.label_merge_B_title.pack(anchor="w")
        self.text_merge_B = ScrolledText(right_m, height=10, wrap="none")
        self.text_merge_B.pack(fill="both", expand=True, pady=(2, 2))

        # Binding đếm dòng
        self.text_merge_A.bind("<<Modified>>", self._on_text_modified_merge)
        self.text_merge_B.bind("<<Modified>>", self._on_text_modified_merge)
        self.text_merge_A.edit_modified(False)
        self.text_merge_B.edit_modified(False)

        # Ký hiệu + nút
        frame_symbol = ttk.Frame(self.tab)
        frame_symbol.pack(fill="x", padx=10, pady=(0, 5))

        ttk.Label(frame_symbol, text="Ký hiệu:").pack(side="left", padx=5)
        self.symbol_entry = ttk.Entry(frame_symbol, width=15)
        self.symbol_entry.pack(side="left", padx=5)
        self.symbol_entry.bind("<KeyRelease>", self._on_symbol_changed)

        # Label hiển thị số lượng link A theo ký hiệu
        self.lbl_symbol_info = ttk.Label(frame_symbol, text="", foreground="blue")
        self.lbl_symbol_info.pack(side="left", padx=10)

        btn_update_A = ttk.Button(
            frame_symbol, text="Cập nhật cột A (GHÉP LINK)", command=self._update_A_only
        )
        btn_update_A.pack(side="left", padx=10)

        btn_process = ttk.Button(
            frame_symbol,
            text="Ghép Link",
            command=self._process,
        )
        btn_process.pack(side="left", padx=10)

        btn_clear_mem = ttk.Button(
            frame_symbol,
            text="Xóa bộ nhớ",
            command=self._clear_memory,
        )
        btn_clear_mem.pack(side="left", padx=10)

        # Log
        frame_log = ttk.LabelFrame(self.tab, text="Log ghép link")
        frame_log.pack(fill="both", expand=True, padx=10, pady=(0, 5))
        self.log_box = ScrolledText(frame_log, height=8, fg="darkred")
        self.log_box.pack(fill="both", expand=True, padx=5, pady=5)

        # ---------- PHẦN 2: XUẤT XLSX ----------
        frame_xlsx = ttk.LabelFrame(self.tab, text="PHẦN 2: Xuất XLSX")
        frame_xlsx.pack(fill="both", expand=True, padx=10, pady=10)

        left_x = ttk.Frame(frame_xlsx)
        left_x.pack(side="left", fill="both", expand=True, padx=(5, 2), pady=5)

        right_x = ttk.Frame(frame_xlsx)
        right_x.pack(side="left", fill="both", expand=True, padx=(2, 5), pady=5)

        # Cột A2
        self.label_xlsx_A_title = ttk.Label(
            left_x, text="Cột A (XUẤT XLSX) - 0 dòng"
        )
        self.label_xlsx_A_title.pack(anchor="w")
        self.text_xlsx_A = ScrolledText(left_x, height=10, wrap="none")
        self.text_xlsx_A.pack(fill="both", expand=True, pady=(2, 2))

        # Cột B2
        self.label_xlsx_B_title = ttk.Label(
            right_x, text="Cột B (XUẤT XLSX) - 0 dòng"
        )
        self.label_xlsx_B_title.pack(anchor="w")
        self.text_xlsx_B = ScrolledText(right_x, height=10, wrap="none")
        self.text_xlsx_B.pack(fill="both", expand=True, pady=(2, 2))

        # Binding đếm dòng phần XLSX
        self.text_xlsx_A.bind("<<Modified>>", self._on_text_modified_xlsx)
        self.text_xlsx_B.bind("<<Modified>>", self._on_text_modified_xlsx)
        self.text_xlsx_A.edit_modified(False)
        self.text_xlsx_B.edit_modified(False)

        # ---------- THƯ MỤC LƯU ----------
        frame_folder = ttk.Frame(self.tab)
        frame_folder.pack(fill="x", padx=10, pady=(0, 5))

        ttk.Label(frame_folder, text="Thư mục lưu:").pack(side="left")
        self.lbl_folder = ttk.Label(
            frame_folder, text=self.save_dir.get(), foreground="blue"
        )
        self.lbl_folder.pack(side="left", padx=10)

        ttk.Button(
            frame_folder, text="Chọn thư mục...", command=self._choose_folder
        ).pack(side="left")

        # ---------- SỐ FILE + HẬU TỐ + TẠO ----------
        frame_bottom = ttk.Frame(self.tab)
        frame_bottom.pack(fill="x", pady=10, padx=10)

        ttk.Label(frame_bottom, text="Số file:").pack(side="left")
        self.spin_file_count = ttk.Spinbox(frame_bottom, from_=1, to=9999, width=7)
        self.spin_file_count.pack(side="left", padx=5)
        self.spin_file_count.delete(0, tk.END)
        self.spin_file_count.insert(0, "6")  # mặc định 10 file

        ttk.Label(frame_bottom, text="Hậu tố tên file (đuôi):").pack(
            side="left", padx=(10, 0)
        )
        self.entry_suffix = ttk.Entry(frame_bottom, width=10)
        self.entry_suffix.pack(side="left", padx=5)
        self.entry_suffix.insert(0, "qq")  # 1_a.xlsx, 2_a.xlsx,...

        ttk.Button(
            frame_bottom, text="TẠO XLSX", command=self._make_xlsx
        ).pack(side="left", padx=10)

        # ---------- TÌM FILE XLSX ----------
        frame_search = ttk.LabelFrame(
            self.tab, text="Tìm file XLSX trong thư mục đã chọn"
        )
        frame_search.pack(fill="both", expand=True, padx=10, pady=5)

        top_search = ttk.Frame(frame_search)
        top_search.pack(fill="x", padx=5, pady=(5, 0))

        self.entry_search = ttk.Entry(top_search)
        self.entry_search.pack(side="left", fill="x", expand=True)
        self.entry_search.insert(0, "xlsx")

        ttk.Button(top_search, text="Tìm", command=self._update_list).pack(
            side="left", padx=5
        )

        self.list_files = tk.Listbox(frame_search, height=8)
        self.list_files.pack(fill="both", expand=True, padx=5, pady=5)

        btn_copy = ttk.Button(
            frame_search,
            text="Sao chép toàn bộ đường dẫn",
            command=self._copy_all_paths,
        )
        btn_copy.pack(side="bottom", padx=5, pady=(0, 5))

        # load list file lần đầu
        self._update_list()

    # =========================================================
    #              HÀM ATTACH CHO all.py
    # =========================================================


def attach(app, tab_title="Xuất XLSX"):
    """
    Hàm để all.py gọi: gắn tab 'Xuất XLSX' (Ghép Link + XLSX) vào app chính.
    """
    nb = getattr(app, "tab_control", None)
    if not isinstance(nb, ttk.Notebook):
        raise RuntimeError("Không tìm thấy Notebook chính")
    XLSXTab(nb, title=tab_title)


# Test độc lập
if __name__ == "__main__":
    root = tk.Tk()
    root.title("Test - Ghép Link + Xuất XLSX")
    nb = ttk.Notebook(root)
    nb.pack(fill="both", expand=True)
    XLSXTab(nb)
    root.geometry("1200x900")
    root.mainloop()
