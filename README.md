# NguyenMMO.site — Operations Automation & Reconciliation Platform

Nền tảng quản trị vận hành full-stack kết hợp **Web Portal (Flask + Jinja2)**, **Microservice kiểm tra & thống kê độc lập (Flask-Login + SQLite + Waitress)** và **bộ ứng dụng Desktop dạng Plugin (Tkinter / CustomTkinter)** phục vụ quản lý nhiệm vụ, đối soát số dư, xử lý dữ liệu bảng tính hàng loạt và giám sát phiên làm việc đa luồng.

---

## Điểm nhấn kỹ thuật (Engineering Highlights)

- **Web Operations Portal (`app.py`, 133 routes)**:
  - Xây dựng cơ chế phân quyền theo vai trò (**RBAC**) với quản lý tài khoản, duyệt đăng ký, khóa/mở tài khoản, đặt lại mật khẩu băm (`werkzeug.security`) và ma trận quyền chi tiết theo từng module.
  - Điều phối luồng xử lý bất đồng bộ/đa luồng (`concurrent.futures.ThreadPoolExecutor`), quản lý trạng thái job (`start / pause / resume / stop / retry / restart`) và cơ chế **proxy rotation + per-key cooldown** (`KiotProxyCooldown`) tránh xung đột giới hạn tốc độ.
  - Hỗ trợ upload multipart dung lượng lớn kèm middleware kiểm soát `Content-Length`, gộp/khử trùng dữ liệu Excel (`.xlsx`) qua `openpyxl` và đồng bộ bảng tính qua Google Sheets API (`gspread`).
- **Comment Verification & Analytics Microservice (`services/check_service/`)**:
  - Dịch vụ Flask tách biệt gồm 22 routes, xác thực bằng `Flask-Login`, lưu trữ lịch sử/thống kê trên **SQLite** và chạy đa luồng trên **Waitress WSGI** (mặc định 100 threads).
  - Tự động duy trì pool phiên làm việc nền (`bootstrap_cookie_pool`, `start_cookie_manager`) với ngưỡng cấu hình qua biến môi trường, tích hợp bot mở Telegram WebApp (`telegram_bot.py`).
- **Modular Desktop Operations Hub (`desktop/`)**:
  - Kiến trúc plugin nạp động các tab bằng `importlib` qua chuẩn `attach(app)`, đi kèm `_AppProxy` và `SplitTabController` cho phép chia đôi màn hình chạy hai panel độc lập.
  - Hỗ trợ kéo-thả sắp xếp thứ tự tab, lưu cấu hình tự động (`config_all/`), và phóng to/thu nhỏ font toàn ứng dụng theo tỷ lệ 60%–180% có nhận diện DPI trên Windows.
- **Shared Core & Security Hygiene (`core/`, `docs/`)**:
  - Tách riêng tầng xác thực, sinh mã 2FA chuẩn **RFC 6238 TOTP** viết thuần Python (`core/pyotp.py`) và xử lý khôi phục phiên (`core/unlock.py`, `core/unlock_dismiss.py`) để dùng chung giữa Web và Desktop.
  - Toàn bộ khóa API, mật khẩu, cơ sở dữ liệu runtime, log và file dữ liệu người dùng được tách khỏi mã nguồn, cấu hình qua biến môi trường (`.env.example`) và chặn theo dõi bằng `.gitignore`.
  - Giao diện web tuân theo bộ quy chuẩn thiết kế đơn sắc tài liệu hóa tại [`docs/design.md`](docs/design.md) với CSS/dialog dùng chung trong [`templates/includes/`](templates/includes/).

---

## Kiến trúc tổng quan

```mermaid
flowchart TB
    User["Người vận hành / Quản trị viên"]

    subgraph WebLayer["Web Layer"]
        WebPortal["Main Web Portal<br/>app.py (Flask · 133 routes · RBAC)"]
        Templates["Jinja2 UI & Shared Design System<br/>templates/ · docs/design.md"]
        CheckSvc["Check & Analytics Microservice<br/>services/check_service/ (Flask-Login · SQLite · Waitress)"]
        TgBot["Telegram WebApp Bot<br/>services/check_service/telegram_bot.py"]
    end

    subgraph DesktopLayer["Desktop Suite (Tkinter / CustomTkinter)"]
        Hub["Desktop Hub<br/>desktop_hub.py -> desktop/app_shell.py"]
        Tabs["8 Attachable Tab Plugins<br/>desktop/tabs/"]
        Tools["9 Standalone GUI Tools<br/>desktop/tools/"]
    end

    subgraph CoreLayer["Shared Core & Utilities"]
        Core["Auth, 2FA TOTP & Session Recovery<br/>core/"]
        CLI["CLI Data Utilities<br/>scripts/"]
        Resources["Static Resources & Config Templates<br/>resources/ · config/"]
    end

    User --> WebPortal
    User --> CheckSvc
    User --> TgBot
    User --> Hub

    WebPortal --> Templates
    WebPortal --> Core
    TgBot --> CheckSvc
    Hub --> Tabs
    Tabs --> Core
    Tools --> Core
    Tabs --> Resources
    CLI --> Resources
```

Chi tiết kiến trúc luồng dữ liệu, nhóm API và mô hình plugin xem tại [`docs/architecture.md`](docs/architecture.md).

---

## Cấu trúc thư mục

```text
nguyenmmo.site/
├── app.py                         # Entrypoint Web Operations Portal (Flask, 133 routes)
├── desktop_hub.py                 # Entrypoint khởi chạy Desktop Operations Hub
├── requirements.txt               # Danh sách thư viện Python theo từng nhóm chức năng
├── .env.example                   # Mẫu biến môi trường cho Web, Microservice và Bot
├── .gitignore                     # Chặn secrets, DB, logs, uploads và file runtime
│
├── core/                          # Thư viện dùng chung cho xác thực, 2FA và phiên
│   ├── pyotp.py                   # Triển khai thuần Python chuẩn TOTP RFC 6238
│   ├── login.py                   # Client xác thực web session
│   ├── login_2fa.py               # Luồng đăng nhập 2FA và xử lý checkpoint
│   ├── login_api.py               # Đăng nhập qua API và quản lý KiotProxy
│   ├── login_app.py               # Client xác thực giao thức mobile Bloks/CAA
│   ├── unlock.py                  # Module khôi phục trạng thái phiên
│   └── unlock_dismiss.py          # Module xử lý cảnh báo checkpoint 601
│
├── services/
│   └── check_service/             # Microservice kiểm tra & thống kê độc lập
│       ├── app.py                 # Flask + Flask-Login + SQLite (22 routes)
│       ├── server.py              # WSGI server đa luồng dùng Waitress
│       ├── telegram_bot.py        # Bot Telegram mở giao diện WebApp
│       ├── test_url.py            # Script kiểm thử phân tích URL
│       └── templates/             # Giao diện admin_users, checkcmt, login
│
├── desktop/                       # Ứng dụng Desktop đa tab dạng plugin
│   ├── app_shell.py               # Khung chính: full-screen, zoom, kéo-thả tab, split view
│   ├── base_app.py                # Lớp nền FBToolApp quản lý ttk.Notebook
│   ├── tabs/                      # 8 plugin tab nạp động qua hàm attach(app)
│   │   ├── check.py               # Phân loại & chuẩn hóa danh sách liên kết
│   │   ├── check_sodu.py          # Theo dõi số dư đa panel độc lập
│   │   ├── clone48h.py            # Đồng bộ tài nguyên theo cấu hình
│   │   ├── duyet_nhiemvu.py       # Duyệt nhiệm vụ và đối soát kết quả
│   │   ├── nop_nhiemvu.py         # Hàng đợi nộp nhiệm vụ & tải lên Excel
│   │   ├── ren.py                 # Sinh batch liên kết & xuất file XLSX
│   │   ├── tab_page.py            # Quản lý tác vụ theo trang & cấu hình nội dung
│   │   └── tab_xlsx.py            # Gom dữ liệu đầu vào và xuất bảng tính XLSX
│   └── tools/                     # 9 công cụ Desktop GUI chạy độc lập
│
├── scripts/                       # Công cụ CLI & tiện ích xử lý dữ liệu nhỏ gọn
│   ├── loc_link.py                # Bộ lọc/khử trùng URL không phụ thuộc thư viện ngoài
│   └── ...                        # Các script kiểm tra số dư, token, UID, nội dung
│
├── templates/                     # Jinja2 templates cho Web Operations Portal
│   ├── home.html                  # Bảng điều khiển vận hành trung tâm
│   ├── index.html                 # Màn hình tra cứu và theo dõi số dư
│   ├── login.html                 # Màn hình đăng nhập & phân quyền
│   ├── nop.html                   # Màn hình nộp dữ liệu & quản lý hàng đợi
│   ├── ruttien.html               # Màn hình theo dõi & xử lý đối soát thanh toán
│   └── includes/                  # Thành phần UI dùng chung (CSS tokens & dialogs)
│
├── config/                        # Mẫu tệp cấu hình đã loại bỏ thông tin nhạy cảm
│   └── config.example.json
├── resources/                     # Từ điển và tài nguyên tĩnh
│   └── emiji.txt
└── docs/                          # Tài liệu kỹ thuật và hệ thống thiết kế giao diện
    ├── architecture.md            # Tài liệu kiến trúc, luồng xử lý và danh mục API
    └── design.md                  # Hệ thống thiết kế UI đơn sắc (tokens, typography, layout)
```

---

## Công nghệ sử dụng

| Nhóm | Công nghệ |
| --- | --- |
| **Backend & WSGI** | Python 3.10+, Flask, Flask-CORS, Flask-Login, Waitress, Werkzeug |
| **Frontend** | Jinja2, Vanilla JavaScript, HTML5/CSS3 (Monochrome Design System) |
| **Desktop UI** | Tkinter, ttk, CustomTkinter (Windows DPI-aware) |
| **Networking & Concurrency** | `concurrent.futures`, `threading`, `requests`, `httpx` (HTTP/2), `curl_cffi`, `brotli`, `zstandard` |
| **Data & Integrations** | SQLite3, `openpyxl` (XLSX), `gspread` & `google-auth`, `pycryptodome`, `python-telegram-bot` |

---

## Hướng dẫn cài đặt & chạy cục bộ

### 1. Chuẩn bị môi trường

```bash
python -m venv .venv
# Windows (PowerShell)
.\.venv\Scripts\Activate.ps1
# Linux / macOS
source .venv/bin/activate

pip install -r requirements.txt
```

### 2. Cấu hình biến môi trường

Sao chép mẫu cấu hình và điền thông số cục bộ của bạn:

```bash
cp .env.example .env
```

### 3. Khởi chạy từng thành phần

- **Web Operations Portal (chính)**:
  ```bash
  python app.py
  ```
- **Comment Verification Microservice (Waitress WSGI)**:
  ```bash
  # Yêu cầu thiết lập SECRET_KEY và CHECKV1_ADMIN_PASSWORD trong môi trường
  python -m services.check_service.server
  ```
- **Desktop Operations Hub**:
  ```bash
  python desktop_hub.py
  ```
- **Chạy thử tiện ích CLI không cần phụ thuộc ngoài (`scripts/loc_link.py`)**:
  Tạo tệp `linkfull.txt` tại thư mục làm việc với dữ liệu mẫu:
  ```text
  https://example.invalid/posts/42
  https://example.invalid/about
  https://example.invalid/posts/42
  ```
  Sau đó chạy:
  ```bash
  python scripts/loc_link.py
  ```
  Tệp đầu ra `linkfullok.txt` giữ lại duy nhất các dòng chứa `/posts/`, loại bỏ trùng lặp và bảo toàn thứ tự xuất hiện.

---

## Bảo mật & quản lý cấu hình

- Không lưu khóa API, mật khẩu, cookie, proxy, chứng chỉ tunnel (`*.pem`) hay cơ sở dữ liệu sản xuất (`*.db`) trong mã nguồn.
- Toàn bộ cấu hình runtime (`config_all/`), dữ liệu xuất (`output/`), log (`logs/`) và biến môi trường cục bộ (`.env`) được loại trừ qua [`.gitignore`](.gitignore).
- Tham khảo [`.env.example`](.env.example) và [`config/config.example.json`](config/config.example.json) để biết đầy đủ cấu trúc tham số khi triển khai.
