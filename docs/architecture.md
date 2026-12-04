# Kiến trúc hệ thống — NguyenMMO.site

Tài liệu này mô tả cấu trúc module, ranh giới trách nhiệm, nhóm API chính và mô hình triển khai của dự án.

---

## 1. Phân tách tầng (Layered Architecture)

| Tầng | Đường dẫn | Trách nhiệm |
| --- | --- | --- |
| **Web Operations Portal** | `app.py`, `templates/` | Cổng vận hành trung tâm: RBAC, điều phối job nền, kiểm tra số dư, upload/đối soát Excel, quản lý proxy và cấu hình hệ thống. |
| **Check Microservice** | `services/check_service/` | Dịch vụ Flask + SQLite tách biệt cho tác vụ kiểm tra liên kết theo lô, lưu lịch sử phiên và thống kê quản trị, chạy đa luồng qua Waitress. |
| **Desktop Plugin Suite** | `desktop_hub.py`, `desktop/` | Giao diện desktop phục vụ thao tác hàng loạt tốc độ cao, nạp động 8 tab plugin theo chuẩn `attach(app)` và cung cấp 9 công cụ GUI độc lập. |
| **Shared Core** | `core/` | Thư viện xác thực, sinh mã TOTP RFC 6238 (`core/pyotp.py`) và khôi phục phiên dùng chung giữa Web và Desktop. |
| **CLI & Resources** | `scripts/`, `resources/`, `config/` | Các tiện ích dòng lệnh độc lập, tài nguyên tĩnh và mẫu cấu hình tham chiếu. |

---

## 2. Danh mục nhóm API chính

### 2.1 Main Web Portal (`app.py` — 133 routes)

| Nhóm chức năng | Endpoint tiêu biểu | Cơ chế nổi bật |
| --- | --- | --- |
| **Xác thực & RBAC** | `/login`, `/logout`, `/api/register`, `/api/admin-users/*`, `/api/admin-users/<username>/permissions` | Session cookie HttpOnly, mật khẩu băm `werkzeug.security`, phê duyệt/khóa tài khoản và phân quyền chi tiết từng tính năng. |
| **Quản lý Proxy** | `/api/user/proxy/*`, `/api/settings/proxy`, `/api/settings/socknode`, `/api/test-proxy` | Hỗ trợ xoay vòng nhiều nguồn proxy, kiểm tra key trực tiếp và khóa cooldown theo từng key (`KiotProxyCooldown`). |
| **Số dư & Đối soát** | `/sodu`, `/ruttien`, `/api/check-balance`, `/api/withdraw`, `/api/withdraw_all`, `/api/withdraw-history` | Kiểm tra song song theo hệ thống, chuẩn hóa tên ngân hàng (`BANK_NAME_MAP`) và đồng bộ báo cáo Google Sheets (`gspread`). |
| **Upload & Job hàng loạt** | `/nop`, `/api/nop-prepare-merge`, `/api/nop-upload`, `/api/nop-status/<job_id>`, `/api/nop-pause`, `/api/nop-resume`, `/api/nop-retry-failed/<job_id>` | Middleware giới hạn body multipart (1 GB), kiểm tra/lọc trùng theo tệp `.xlsx`, vòng đời job đầy đủ (`pause/resume/stop/retry/restart`). |
| **Duyệt nhiệm vụ & Thống kê** | `/api/duyet-missions`, `/api/duyet-job-start`, `/api/duyet-job-status`, `/api/admin/stats/*`, `/api/history/*` | Chạy tác vụ nền có truy vấn trạng thái và thống kê tổng hợp theo phiên cho quản trị viên. |
| **Tiện ích phiên & Trang** | `/page`, `/api/page-*`, `/api/anhienpage/*`, `/api/fb-login*`, `/api/unlock`, `/api/health` | Gọi trực tiếp module tầng `core/` để xác thực 2FA, quản lý trạng thái trang và khôi phục phiên. |

### 2.2 Check Microservice (`services/check_service/app.py` — 22 routes)

- **Xác thực**: `Flask-Login` kết hợp SQLite (`users.db` khởi tạo tự động khi chạy, mật khẩu quản trị đầu tiên nạp từ `CHECKV1_ADMIN_PASSWORD`).
- **Xử lý song song**: `ThreadPoolExecutor` cho `/check` và `/check-batch`; chạy trên `waitress.serve(..., threads=100, channel_timeout=300)` qua `services/check_service/server.py`.
- **Quản lý phiên nền**: `bootstrap_cookie_pool()` và `start_cookie_manager()` duy trì số lượng phiên tối thiểu theo các biến môi trường `COOKIE_BOOTSTRAP_TARGET`, `COOKIE_TARGET`, `COOKIE_MIN_THRESHOLD`, `COOKIE_FETCH_WORKERS`.
- **Tích hợp Telegram**: `services/check_service/telegram_bot.py` cung cấp nút mở nhanh WebApp trên Telegram (`BOT_TOKEN`, `WEB_APP_URL`).

---

## 3. Kiến trúc Plugin của Desktop Suite (`desktop/`)

1. **Khởi động (`desktop_hub.py` -> `desktop/app_shell.py`)**:
   - Thiết lập Windows DPI awareness (`SetProcessDpiAwareness`), nạp mức zoom font đã lưu từ `config_all/zoom.json` (60%–180%).
   - Khởi tạo khung gốc `FBToolApp` từ `desktop/base_app.py`.
2. **Nạp plugin động (`_attach_extra_tabs`)**:
   - Quét danh sách `OPTIONAL_TAB_MODULES` trong `desktop/tabs/`.
   - Với mỗi module tồn tại, thực hiện `importlib.import_module(f"desktop.tabs.{name}")` và gọi `attach(app)` để gắn giao diện vào `ttk.Notebook`.
3. **Chế độ chia đôi độc lập (`SplitTabController`)**:
   - Dùng `ttk.Panedwindow` chứa 2 `ttk.Notebook` con.
   - Bọc đối tượng ứng dụng bằng `_AppProxy` để tái sử dụng nguyên vẹn các tab `desktop.tabs.check_sodu` và `desktop.tabs.duyet_nhiemvu` mà không đồng bộ chéo trạng thái.
4. **Lưu trạng thái người dùng**:
   - Kéo-thả sắp xếp thứ tự tab (`_enable_tab_drag_reorder`) tự động lưu vào `config_all/tab_order.json` và khôi phục ở phiên kế tiếp.

---

## 4. Nguyên tắc bảo mật & vận hành

- **Tách biệt secrets**: Khóa phiên (`SECRET_KEY`), hash quản trị (`ADMIN_DEFAULT_PASSWORD_HASH`), mật khẩu khởi tạo (`CHECKV1_ADMIN_PASSWORD`) và token bot (`BOT_TOKEN`) chỉ nhận qua biến môi trường.
- **Tách biệt dữ liệu runtime**: Mọi tệp trạng thái, log, cơ sở dữ liệu SQLite, chứng chỉ tunnel và tệp `.xlsx` sinh ra trong quá trình chạy nằm ngoài phạm vi quản lý của Git (xem `.gitignore`).
- **Thiết kế giao diện thống nhất**: Các trang web chia sẻ cùng hệ thống CSS token và modal chuẩn hóa tại `templates/includes/ui_shared_css.html`, `templates/includes/ui_dialogs.html` và tài liệu [`docs/design.md`](design.md).
