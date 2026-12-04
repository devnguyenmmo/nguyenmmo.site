# app.py
# Flask backend cho ứng dụng web kiểm tra số dư

import atexit
import concurrent.futures
from datetime import datetime, timedelta, timezone
import functools
import html
from io import BytesIO
import json
import json as json_lib
import os
import os as _os_module
import random
import random
import subprocess
import re
import re
import re as _re_module
import string
import sys
import threading
import threading
import time
import time
import tempfile
import unicodedata
import hashlib
import urllib.error
import urllib.parse
import urllib.request
import uuid
import warnings


class KiotProxyCooldown(Exception):
    def __init__(self, wait_seconds, message):
        super().__init__(message)
        self.wait_seconds = wait_seconds

# Key-level cooldown tracking (key → expiry timestamp in seconds)
_kiot_key_cooldown = {}  # {key: expire_unixtime}
_kiot_proxy_lock = threading.Lock()



from flask import (
    Flask,
    Response,
    jsonify,
    make_response,
    redirect,
    render_template,
    request,
    send_file,
    session as flask_session,
    stream_with_context,
    url_for,
)
from flask_cors import CORS
import openpyxl
import requests
from curl_cffi.requests import Session as CurlSession
from urllib3.exceptions import InsecureRequestWarning
from urllib3.util.retry import Retry
from werkzeug.security import check_password_hash, generate_password_hash
warnings.simplefilter('ignore', InsecureRequestWarning)



# Map short bank names to full names
BANK_NAME_MAP = {
    "MB": "MBBank",
    "MBB": "MBBank",
    "VCB": "Vietcombank",
    "TCB": "Techcombank",
    "BIDV": "BIDV",
    "AGB": "Agribank",
    "VTB": "Vietinbank",
    "ACB": "ACB",
    "SHB": "SHB",
    "SACOMBANK": "Sacombank",
    "TPB": "TPBank",
    "VPB": "VPBank",
    "HDB": "HDBank",
    "MSB": "Maritime Bank",
    "OCB": "OCB",
    "BAOVIET": "BaoViet Bank",
    "NAMABANK": "NamABank",
    "NCB": "NCB",
    "PVCOMBANK": "PVCombank",
    "STO": "SaigonThuongTin",
    "SCB": "Sacombank",
    "PGB": "PGBank",
    "VIETBANK": "VietBank",
    "EXIMBANK": "Eximbank",
    "UOB": "UOB",
    "SHINHAN": "Shinhan Bank",
    "ANZ": "ANZ",
    "HSBC": "HSBC",
    "CITIBANK": "Citibank",
    "STANDARDCHARTERED": "Standard Chartered",
}

def get_full_bank_name(short_name):
    """Convert short bank name to full name"""
    if not short_name:
        return ""
    return BANK_NAME_MAP.get(short_name.upper(), short_name)


app = Flask(__name__, template_folder=os.path.join(os.path.dirname(os.path.abspath(__file__)), 'templates'))
CORS(app)
# Cho phép upload multipart tối đa 1 GB (Cloudflare giới hạn body 100 MB)
app.config['MAX_CONTENT_LENGTH'] = 1 * 1024 * 1024 * 1024


# Middleware đọc Content-Length và chặn request quá lớn (multipart lớn)
# trước khi Werkzeug đọc toàn bộ body rồi mới trả 413 — tránh trường hợp
# request lớn bị reset/timeout giữa chừng.
_original_nop_wsgi_app = app.wsgi_app


def nop_content_length_guard(environ, start_response):
    try:
        content_length = int(environ.get('CONTENT_LENGTH') or 0)
    except (TypeError, ValueError):
        content_length = 0
    max_length = app.config.get('MAX_CONTENT_LENGTH') or 0
    if max_length and content_length and content_length > max_length:
        try:
            print(f"[nop-upload] Request bị chặn: Content-Length {content_length} > MAX_CONTENT_LENGTH {max_length}", flush=True)
        except Exception:
            pass
        body = json.dumps({
            "success": False,
            "error": f"File upload quá lớn ({content_length // (1024 * 1024)} MB). Giới hạn: {max_length // (1024 * 1024)} MB.",
        }).encode('utf-8')
        start_response('413 PAYLOAD TOO LARGE', [
            ('Content-Type', 'application/json'),
            ('Content-Length', str(len(body))),
        ])
        return [body]
    return _original_nop_wsgi_app(environ, start_response)


app.wsgi_app = nop_content_length_guard


@app.errorhandler(413)
def nop_handle_payload_too_large(e):
    return jsonify({
        "success": False,
        "error": "File upload quá lớn. Hãy giảm số lượng/kích thước file.",
    }), 413

# ================== CẤU HÌNH CHUNG ==================
LIMIT_MISSIONS = 100
REGION = "random"

CACHE_CHECK_AUTH_API_KEY = ""

SOCKNODE_PROXY_URL_DEFAULT = ""
SOCKNODE_IP_CHECK_URL_DEFAULT = "https://api.ipify.org"
SOCKNODE_VERIFY_TIMEOUT = 4
SOCKNODE_VERIFY_RETRIES = 1
SOCKNODE_SETTINGS_FILE = os.path.join("config_all", "socknode_settings.json")


def _load_socknode_settings():
    try:
        with open(SOCKNODE_SETTINGS_FILE, encoding="utf-8") as f:
            raw = json.load(f)
        if isinstance(raw, dict):
            return raw
    except Exception:
        pass
    return {}


def get_socknode_proxy_url():
    url = str(_load_socknode_settings().get("proxy_url", "") or "").strip()
    return url or SOCKNODE_PROXY_URL_DEFAULT


def get_socknode_ip_check_url():
    url = str(_load_socknode_settings().get("ip_check_url", "") or "").strip()
    return url or SOCKNODE_IP_CHECK_URL_DEFAULT


_SOCKNODE_SESSION_RE = re.compile(r"-session-[A-Za-z0-9]+", re.I)
_SOCKNODE_SALT_BY_KEY = {}
_SOCKNODE_SALT_LOCK = threading.Lock()


def rotate_socknode_session_key(session_key=""):
    key = str(session_key or "").strip().lower()
    new_salt = uuid.uuid4().hex[:10]
    if key:
        with _SOCKNODE_SALT_LOCK:
            _SOCKNODE_SALT_BY_KEY[key] = new_salt
    return new_salt


def _socknode_session_id(session_key="", salt=""):
    raw = str(session_key or "").strip().lower()
    extra = str(salt or "").strip()
    if extra:
        raw = f"{raw}|{extra}|{uuid.uuid4().hex}"
    elif raw:
        with _SOCKNODE_SALT_LOCK:
            saved_salt = _SOCKNODE_SALT_BY_KEY.get(raw, "")
        if saved_salt:
            raw = f"{raw}|{saved_salt}"
    else:
        raw = uuid.uuid4().hex
    return hashlib.md5(raw.encode("utf-8")).hexdigest()[:12]


def build_socknode_proxies(session_key="", session_id=""):
    url = get_socknode_proxy_url()
    sid = str(session_id or "").strip() or _socknode_session_id(session_key)
    parsed = urllib.parse.urlparse(url)
    user = urllib.parse.unquote(parsed.username or "")
    password = urllib.parse.unquote(parsed.password or "")
    if not user:
        return {"http": url, "https": url}
    user_base = _SOCKNODE_SESSION_RE.sub("", user).rstrip("-")
    new_user = f"{user_base}-session-{sid}"
    host = parsed.hostname or "global.socksnode.com"
    port = parsed.port or 9000
    scheme = parsed.scheme or "http"
    user_q = urllib.parse.quote(new_user, safe="")
    pass_q = urllib.parse.quote(password, safe="")
    new_url = f"{scheme}://{user_q}:{pass_q}@{host}:{port}"
    return {"http": new_url, "https": new_url}


# Session keep-alive riêng cho IP direct (không proxy) để không handshake TLS lại mỗi lần.
_direct_ip_session = requests.Session()
_direct_ip_session.trust_env = False


def get_public_ip_via_proxies(proxies=None, timeout=4):
    if proxies:
        session = requests.Session()
        session.trust_env = False
        session.proxies.update(proxies)
    else:
        session = _direct_ip_session

    urls = [
        get_socknode_ip_check_url(),
        "https://api.ipify.org?format=json",
        "https://ifconfig.me/ip",
    ]
    last_error = None
    for url in dict.fromkeys(urls):
        try:
            response = session.get(url, timeout=timeout)
            response.raise_for_status()
            text = response.text.strip()
            try:
                payload = response.json()
            except Exception:
                payload = {}
            ip = str(payload.get("ip") or "").strip() if isinstance(payload, dict) else text
            if re.match(r"^\d{1,3}(?:\.\d{1,3}){3}$", ip):
                return ip
            last_error = f"{url} không trả IP hợp lệ"
        except Exception as e:
            last_error = f"{url}: {e}"
    raise RuntimeError(last_error or "Không lấy được exit IP")


DIRECT_IP_TTL_SEC = 120
_direct_ip_cache = {"ip": "", "checked_at": 0.0}


def get_direct_ip_cached():
    """Cache IP direct trong thời gian ngắn để không gọi ipify 2 lần cho mỗi session Socknode."""
    now = time.time()
    if _direct_ip_cache["ip"] and now - _direct_ip_cache["checked_at"] < DIRECT_IP_TTL_SEC:
        return _direct_ip_cache["ip"]
    try:
        ip = get_public_ip_via_proxies(timeout=3)
    except Exception:
        return _direct_ip_cache["ip"]
    if ip:
        _direct_ip_cache["ip"] = ip
        _direct_ip_cache["checked_at"] = now
    return ip


def create_socknode_session(verify_ip=True, session_key="", reserved_ips=None):
    """Tạo session Socknode; mỗi session_key (email) gắn sticky IP riêng, tự xoay nếu node chết."""
    reserved_ips = set(reserved_ips or [])
    retries = max(SOCKNODE_VERIFY_RETRIES, 3 if (verify_ip or reserved_ips) else 1)

    def _new_session(salt=""):
        session = requests.Session()
        session.trust_env = False
        session.proxies.update(build_socknode_proxies(session_key=session_key, session_id=_socknode_session_id(session_key, salt)))
        return session

    if not verify_ip:
        session = _new_session()
        return session, ""

    direct_ip = get_direct_ip_cached()
    last_error = None
    fallback_session = None
    for attempt in range(1, retries + 1):
        if attempt > 1:
            rotate_socknode_session_key(session_key)
        session = _new_session()
        fallback_session = session
        try:
            proxy_ip = get_public_ip_via_proxies(session.proxies, timeout=SOCKNODE_VERIFY_TIMEOUT)
        except Exception as e:
            last_error = f"Khong do duoc exit IP (lan {attempt}/{retries}): {e}"
            continue
        if not proxy_ip or proxy_ip.lower() == "unknown":
            last_error = f"Socknode khong tra ve exit IP hop le (lan {attempt}/{retries})"
            continue
        if direct_ip and direct_ip.lower() != "unknown" and proxy_ip == direct_ip:
            last_error = f"Socknode khong doi IP (van la {direct_ip})"
            continue
        if proxy_ip in reserved_ips:
            last_error = f"Socknode IP bi trung {proxy_ip}"
            continue
        return session, proxy_ip

    # Dịch vụ đo IP có thể chặn/timeout riêng hoặc node cuối vẫn chết -> xoay thêm 1 session mới cho fallback.
    if fallback_session is not None:
        rotate_socknode_session_key(session_key)
        fallback_session = _new_session()
        print(f"[Socknode] {last_error}; xoay session moi va tiep tuc request TF", flush=True)
        return fallback_session, "Khong xac dinh"
    raise RuntimeError(last_error or "Socknode khong tao duoc session")


SYSTEMS = {
    "tf": {
        "api": "https://api.traffic90.com",
        "origin": "https://traffic90.com",
        "referer": "https://traffic90.com",
        "api_key": "",
        "api_key_withdraw": "",
        "api_key_pending": "",
    },
}

# Session cache
SESSIONS = {}

# Cache cho authorization tokens dùng chung toàn bộ Flask app (email + system -> token)
# Format: {(email, system): {"token": token, "login_count": int, "timestamp": time}}
AUTH_CACHE = {}

# Cache timeout (30 phút)
AUTH_CACHE_TIMEOUT = 1800

AUTH_BACKUP_FILE = os.path.join("config_all", "auth_backup.jsonl")
AUTH_TXT_FILE = "auth.txt"
_AUTH_BACKUP_LOCK = threading.Lock()


def _auth_jwt_payload_id(token):
    """Lấy id người dùng từ payload JWT (field 'id') để ghi vào ô đầu tiên của auth.txt."""
    try:
        import base64
        payload_part = str(token or "").split('.')[1]
        payload_part += '=' * (-len(payload_part) % 4)
        payload = json.loads(base64.urlsafe_b64decode(payload_part.encode('ascii')).decode('utf-8'))
        return str(payload.get('id') or payload.get('_id') or '').strip()
    except Exception:
        return ""


def _split_auth_txt_line(line):
    """Tách 1 dòng auth.txt thành dict field.
    Định dạng mới: user_id|email|password|bankName|stk|chuTaiKhoan|token (7 field)
    Định dạng cũ:   email|password|bankName|stk|chuTaiKhoan|token       (6 field)
    """
    parts = str(line or "").rstrip("\r\n").split('|')
    if not parts or not parts[-1].strip():
        return None
    if len(parts) >= 7:
        return {
            "user_id": parts[0].strip(),
            "email": parts[1].strip(),
            "password": parts[2].strip(),
            "bankName": parts[3].strip(),
            "bankAccountNumber": parts[4].strip(),
            "bankNameAccount": parts[5].strip(),
            "token": parts[-1].strip(),
        }
    return {
        "user_id": "",
        "email": parts[0].strip(),
        "password": parts[1].strip() if len(parts) > 1 else "",
        "bankName": parts[2].strip() if len(parts) > 2 else "",
        "bankAccountNumber": parts[3].strip() if len(parts) > 3 else "",
        "bankNameAccount": parts[4].strip() if len(parts) > 4 else "",
        "token": parts[-1].strip(),
    }


def _auth_txt_identity(fields):
    """Khóa khử trùng dòng auth.txt: ưu tiên user_id, không có thì dùng email."""
    if not fields:
        return None
    user_id = str(fields.get("user_id") or "").strip()
    if user_id:
        return f"uid:{user_id.lower()}"
    email = str(fields.get("email") or "").strip().lower()
    return f"email:{email}" if email else None


def _append_auth_backup(email, system_key, token, password=None, **extra):
    try:
        os.makedirs(os.path.dirname(AUTH_BACKUP_FILE), exist_ok=True)
        rec = {
            "ts": time.time(),
            "iso": datetime.now().isoformat(timespec="seconds"),
            "email": str(email or "").strip(),
            "system": str(system_key or "").strip(),
            "token": str(token or "").strip(),
        }
        if password is not None:
            rec["password"] = str(password or "")
        for k, v in (extra or {}).items():
            if v is not None and k not in rec:
                rec[k] = v
        with _AUTH_BACKUP_LOCK:
            with open(AUTH_BACKUP_FILE, "a", encoding="utf-8") as f:
                f.write(json.dumps(rec, ensure_ascii=False) + "\n")
            # Ghi them ra auth.txt: user_id|email|password|bankName|stk|chuTaiKhoan|token
            try:
                ck = (str(email or "").strip().lower(), str(system_key or "").strip())
                c = AUTH_CACHE.get(ck) or {}
                pw = str(password or rec.get("password") or c.get("password") or "").strip()
                bank_name = str(rec.get("bankName") or extra.get("bankName") or c.get("bankName") or "").strip()
                stk = str(rec.get("bankAccountNumber") or extra.get("bankAccountNumber") or c.get("bankAccountNumber") or "").strip()
                chu = str(rec.get("bankNameAccount") or extra.get("bankNameAccount") or c.get("bankNameAccount") or "").strip()
                user_id = str(rec.get("user_id") or extra.get("user_id") or c.get("user_id") or _auth_jwt_payload_id(rec.get("token")) or "").strip()
                rec["user_id"] = user_id
                line = f"{user_id}|{rec['email']}|{pw}|{bank_name}|{stk}|{chu}|{rec['token']}\n"
                existing = set()
                if os.path.exists(AUTH_TXT_FILE):
                    try:
                        with open(AUTH_TXT_FILE, "r", encoding="utf-8") as rf:
                            for ln in rf:
                                existing.add(ln.rstrip("\n"))
                    except Exception:
                        pass
                if line.rstrip("\n") not in existing:
                    with open(AUTH_TXT_FILE, "a", encoding="utf-8") as af:
                        af.write(line)
            except Exception:
                pass
    except Exception:
        pass


def get_auth_cache_key(email, system_key):
    return (str(email or "").strip().lower(), str(system_key or "").strip())


def get_cached_auth(email, system_key, ignore_timeout=False):
    cache_key = get_auth_cache_key(email, system_key)
    cached = AUTH_CACHE.get(cache_key)
    if not cached:
        return None, cache_key

    if not ignore_timeout and time.time() - cached.get("timestamp", 0) >= AUTH_CACHE_TIMEOUT:
        AUTH_CACHE.pop(cache_key, None)
        return None, cache_key

    token = cached.get("token")
    if not token:
        AUTH_CACHE.pop(cache_key, None)
        return None, cache_key

    remaining = get_jwt_remaining_seconds(token)
    if remaining is not None and remaining <= 600:
        AUTH_CACHE.pop(cache_key, None)
        return None, cache_key

    return cached, cache_key


def get_jwt_remaining_seconds(token):
    """Đọc exp của JWT mà không xác minh chữ ký, chỉ dùng để quyết định lúc đăng nhập lại."""
    try:
        import base64
        payload_part = str(token or "").split('.')[1]
        payload_part += '=' * (-len(payload_part) % 4)
        payload = json.loads(base64.urlsafe_b64decode(payload_part.encode('ascii')).decode('utf-8'))
        exp = float(payload.get('exp'))
        return exp - time.time()
    except Exception:
        return None


def get_jwt_exp_timestamp(token):
    """Lấy exp (unix timestamp) từ JWT, không xác minh chữ ký."""
    try:
        import base64
        payload_part = str(token or "").split('.')[1]
        payload_part += '=' * (-len(payload_part) % 4)
        payload = json.loads(base64.urlsafe_b64decode(payload_part.encode('ascii')).decode('utf-8'))
        return float(payload.get('exp'))
    except Exception:
        return None


def format_auth_expiry(token):
    """Trả về (hạn dd/mm/yyyy HH:MM, còn lại dạng đọc được) theo giờ VN."""
    exp_ts = get_jwt_exp_timestamp(token)
    if not exp_ts:
        return "-", "-"

    vn_tz = timezone(timedelta(hours=7))
    exp_str = datetime.fromtimestamp(exp_ts, tz=timezone.utc).astimezone(vn_tz).strftime("%d/%m/%Y %H:%M:%S")
    remaining = exp_ts - time.time()
    if remaining <= 0:
        return exp_str, "Hết hạn"

    total_seconds = int(remaining)
    days, rest = divmod(total_seconds, 24 * 3600)
    hours, rest = divmod(rest, 3600)
    minutes, seconds = divmod(rest, 60)
    if days:
        left = f"Còn {days} ngày {hours} giờ {minutes} phút"
    elif hours:
        left = f"Còn {hours} giờ {minutes} phút {seconds} giây"
    elif minutes:
        left = f"Còn {minutes} phút {seconds} giây"
    else:
        left = f"Còn {seconds} giây"
    return exp_str, left


def load_valid_auth_txt_sources():
    """Đọc auth.txt, loại dòng JWT hết hạn và trùng: mỗi identity chỉ giữ token còn hạn lâu nhất.
    Định dạng mới: user_id|email|password|bankName|stk|chuTaiKhoan|token
    Định dạng cũ (tương thích ngược): email|password|bankName|stk|chuTaiKhoan|token
    """
    if not os.path.exists(AUTH_TXT_FILE):
        return [], 0

    with _AUTH_BACKUP_LOCK:
        try:
            with open(AUTH_TXT_FILE, "r", encoding="utf-8") as f:
                original_lines = f.readlines()
        except Exception:
            return [], 0

        expired_count = 0
        # best_per_identity[identity] = {"remaining": float, "line": str, "source": dict}
        best_per_identity = {}
        # identity -> thứ tự xuất hiện đầu tiên (để giữ nguyên thứ tự file)
        order = []
        # email_lower -> identity đầu tiên của email đó (để gom trùng email/user_id)
        email_to_identity = {}

        for raw_line in original_lines:
            fields = _split_auth_txt_line(raw_line)
            if not fields:
                continue
            token = fields["token"]
            remaining = get_jwt_remaining_seconds(token) if token else None
            if remaining is not None and remaining <= 0:
                expired_count += 1
                continue

            email_key = fields["email"].lower()
            if len(raw_line.split('|')) < 2 or not token or not email_key:
                continue

            source = {
                "token": token,
                "email": fields["email"],
                "userId": (fields["user_id"] or "").strip(),
                "password": fields["password"],
                "bankName": fields["bankName"],
                "bankAccountNumber": fields["bankAccountNumber"],
                "bankNameAccount": fields["bankNameAccount"],
                "cache_key": "auth.txt",
            }
            sort_remaining = remaining if remaining is not None else float("inf")
            identity = _auth_txt_identity(fields)
            # Nếu đã có identity theo user_id cho email này, gom luôn dòng cũ (không có user_id)
            # vào cùng identity đó — tránh để lại 2 dòng cho cùng 1 Gmail.
            if fields.get("user_id"):
                email_to_identity[email_key] = identity
            elif email_key in email_to_identity:
                identity = email_to_identity[email_key]
            best = best_per_identity.get(identity)
            if best is None:
                if identity not in order:
                    order.append(identity)
                best_per_identity[identity] = {"remaining": sort_remaining, "line": raw_line, "source": source}
            elif sort_remaining > best["remaining"]:
                # token mới còn hạn lâu hơn -> thay, ưu tiên dòng có đủ thông tin bank
                best["remaining"] = sort_remaining
                best["line"] = raw_line
                best["source"] = source

        # Dựng lại nội dung đã khử trùng + bỏ hết hạn; đồng thời chuẩn hóa các dòng
        # cũ (thiếu user_id) thành định dạng mới bằng cách suy user_id từ JWT.
        kept_lines = []
        sources = []
        for identity in order:
            best = best_per_identity.get(identity)
            if not best:
                continue
            source = best["source"]
            if not source.get("userId"):
                inferred = _auth_jwt_payload_id(source.get("token"))
                if inferred:
                    source["userId"] = inferred
            pw = source.get("password", "")
            bank_name = source.get("bankName", "")
            stk = source.get("bankAccountNumber", "")
            chu = source.get("bankNameAccount", "")
            normalized = f"{source.get('userId','')}|{source.get('email','')}|{pw}|{bank_name}|{stk}|{chu}|{source.get('token','')}\n"
            kept_lines.append(normalized)
            sources.append(source)

        rewrote = False
        if len(kept_lines) != len(original_lines):
            try:
                with open(AUTH_TXT_FILE, "w", encoding="utf-8") as f:
                    f.writelines(kept_lines)
                rewrote = True
            except Exception:
                pass
        else:
            # Dù số dòng bằng nhau nhưng có thể đã chuẩn hóa dòng cũ thiếu user_id
            try:
                normalized_set = set(ln.rstrip("\n") for ln in kept_lines)
                original_set = set(ln.rstrip("\n") for ln in original_lines)
                if normalized_set != original_set:
                    with open(AUTH_TXT_FILE, "w", encoding="utf-8") as f:
                        f.writelines(kept_lines)
                    rewrote = True
            except Exception:
                pass

    return sources, expired_count


def get_auth_txt_source_for_email(email, system_key):
    """Lấy Bearer token còn hạn từ auth.txt cho đúng email, đồng thời nạp vào AUTH_CACHE."""
    email_key = str(email or "").strip().lower()
    if not email_key:
        return None
    sources, _ = load_valid_auth_txt_sources()
    for source in sources:
        if str(source.get("email") or "").strip().lower() != email_key:
            continue
        token = str(source.get("token") or "").strip()
        if not token:
            continue
        remaining = get_jwt_remaining_seconds(token)
        if remaining is not None and remaining <= 600:
            continue
        record, _ = save_auth_cache(
            source.get("email") or email,
            system_key,
            token,
            login_count=0,
            user_id=source.get("userId") or None,
            password=source.get("password") or "",
            bankName=source.get("bankName") or "",
            bankAccountNumber=source.get("bankAccountNumber") or "",
            bankNameAccount=source.get("bankNameAccount") or "",
        )
        return record
    return None


def _norm_bank_val(v):
    return str(v or "").strip()


def save_auth_cache(email, system_key, token, login_count=None, ip=None, user_id=None, timestamp=None, proxy=None, proxy_mode=None, password=None, bankName=None, bankAccountNumber=None, bankNameAccount=None, bank=None, createdAt=None):
    cache_key = get_auth_cache_key(email, system_key)
    cached = AUTH_CACHE.get(cache_key) or {}
    if login_count is None:
        login_count = int(cached.get("login_count", 1) or 1)

    # Cho phép truyền bank dạng dict hoặc 3 trường rời
    if isinstance(bank, dict):
        if bankName is None:
            bankName = bank.get("bankName", bank.get("bank_name", ""))
        if bankAccountNumber is None:
            bankAccountNumber = bank.get("bankAccountNumber", bank.get("bank_account_number", bank.get("stk", "")))
        if bankNameAccount is None:
            bankNameAccount = bank.get("bankNameAccount", bank.get("bank_name_account", bank.get("chu_tai_khoan", "")))

    def _resolve_bank_field(new_val, cached_key):
        v = _norm_bank_val(new_val)
        if v:
            return v
        return _norm_bank_val(cached.get(cached_key, ""))

    resolved_password = str(password or "").strip() or str(cached.get("password") or "").strip()
    record = {
        "token": token,
        "login_count": int(login_count),
        "ip": str(ip if ip is not None else cached.get("ip", "")).strip(),
        "proxy": str(proxy if proxy is not None else cached.get("proxy", "")).strip(),
        "proxy_mode": str(proxy_mode if proxy_mode is not None else cached.get("proxy_mode", "")).strip(),
        "timestamp": timestamp if timestamp is not None else time.time(),
        "password": resolved_password,
        "bankName": _resolve_bank_field(bankName, "bankName"),
        "bankAccountNumber": _resolve_bank_field(bankAccountNumber, "bankAccountNumber"),
        "bankNameAccount": _resolve_bank_field(bankNameAccount, "bankNameAccount"),
        "createdAt": str(createdAt or cached.get("createdAt", "")).strip(),
    }
    if user_id:
        record["user_id"] = user_id
    elif cached.get("user_id"):
        record["user_id"] = cached.get("user_id")
    else:
        inferred_uid = _auth_jwt_payload_id(token)
        if inferred_uid:
            record["user_id"] = inferred_uid

    prev_persisted = (
        str(cached.get("token") or "").strip(),
        str(cached.get("password") or "").strip(),
        str(cached.get("user_id") or "").strip(),
        str(cached.get("bankName") or "").strip(),
        str(cached.get("bankAccountNumber") or "").strip(),
        str(cached.get("bankNameAccount") or "").strip(),
    )
    new_persisted = (
        str(record.get("token") or "").strip(),
        str(record.get("password") or "").strip(),
        str(record.get("user_id") or "").strip(),
        str(record.get("bankName") or "").strip(),
        str(record.get("bankAccountNumber") or "").strip(),
        str(record.get("bankNameAccount") or "").strip(),
    )

    AUTH_CACHE[cache_key] = record
    if new_persisted != prev_persisted:
        try:
            _append_auth_backup(
                email, system_key, token,
                password=record.get("password"),
                ip=record.get("ip"),
                user_id=record.get("user_id"),
                bankName=record.get("bankName"),
                bankAccountNumber=record.get("bankAccountNumber"),
                bankNameAccount=record.get("bankNameAccount"),
            )
        except Exception:
            pass
    return record, cache_key


def save_new_login_auth_cache(email, system_key, token, ip="", user_id=None, proxy=None, proxy_mode=None, password=None, bankName=None, bankAccountNumber=None, bankNameAccount=None, bank=None):
    cached, _ = get_cached_auth(email, system_key)
    prev_login_count = int((cached or {}).get("login_count", 0) or 0)
    return save_auth_cache(
        email,
        system_key,
        token,
        login_count=prev_login_count + 1,
        ip=ip,
        user_id=user_id,
        proxy=proxy,
        proxy_mode=proxy_mode,
        password=password,
        bankName=bankName,
        bankAccountNumber=bankAccountNumber,
        bankNameAccount=bankNameAccount,
        bank=bank,
    )

# ================== ADMIN LOGIN ==================
ADMIN_DEFAULT_USERNAME = "nguyenmmo"
ADMIN_DEFAULT_PASSWORD_HASH = os.environ.get("ADMIN_DEFAULT_PASSWORD_HASH", "")
ADMIN_USER_FILE = os.path.join("config_all", "admin_users.json")
ADMIN_SESSION_FILE = os.path.join("config_all", "admin_sessions.json")
ADMIN_SESSION_COOKIE_NAME = "admin_session"
ADMIN_SESSION_TIMEOUT = 12 * 3600
ADMIN_REMEMBER_TIMEOUT = 30 * 24 * 3600
ADMIN_USER_LOCK = threading.Lock()
ADMIN_SESSION_LOCK = threading.Lock()
ADMIN_DEFAULT_PERMS_FILE = os.path.join("config_all", "admin_default_permissions.json")
ADMIN_REGISTER_SETTINGS_FILE = os.path.join("config_all", "admin_register_settings.json")
NOP_URL_SETTINGS_FILE = os.path.join("config_all", "nop_url_settings.json")

# Lưu trữ session đăng nhập: {session_token: {"username": str, "login_time": float, "expires_at": float}}
ADMIN_SESSIONS = {}


def _load_default_permissions():
    os.makedirs(os.path.dirname(ADMIN_DEFAULT_PERMS_FILE), exist_ok=True)
    if os.path.exists(ADMIN_DEFAULT_PERMS_FILE):
        try:
            with open(ADMIN_DEFAULT_PERMS_FILE, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            pass
    return {}


def _save_default_permissions(perms):
    os.makedirs(os.path.dirname(ADMIN_DEFAULT_PERMS_FILE), exist_ok=True)
    with open(ADMIN_DEFAULT_PERMS_FILE, "w", encoding="utf-8") as f:
        json.dump(perms, f, ensure_ascii=False, indent=2)


def _load_register_settings():
    os.makedirs(os.path.dirname(ADMIN_REGISTER_SETTINGS_FILE), exist_ok=True)
    if os.path.exists(ADMIN_REGISTER_SETTINGS_FILE):
        try:
            with open(ADMIN_REGISTER_SETTINGS_FILE, "r", encoding="utf-8") as f:
                raw = json.load(f)
                if isinstance(raw, dict):
                    return {"autoApproveRegister": bool(raw.get("autoApproveRegister", False))}
        except Exception:
            pass
    return {"autoApproveRegister": False}


def _save_register_settings(settings):
    os.makedirs(os.path.dirname(ADMIN_REGISTER_SETTINGS_FILE), exist_ok=True)
    payload = {"autoApproveRegister": bool((settings or {}).get("autoApproveRegister", False))}
    with open(ADMIN_REGISTER_SETTINGS_FILE, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)


def _load_proxy_settings():
    proxy_file = os.path.join("config_all", "proxy_settings.json")
    os.makedirs(os.path.dirname(proxy_file), exist_ok=True)
    if os.path.exists(proxy_file):
        try:
            with open(proxy_file, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            pass
    return {}


def _load_nop_url_settings():
    os.makedirs(os.path.dirname(NOP_URL_SETTINGS_FILE), exist_ok=True)
    if os.path.exists(NOP_URL_SETTINGS_FILE):
        try:
            with open(NOP_URL_SETTINGS_FILE, "r", encoding="utf-8") as f:
                raw = json.load(f)
                if isinstance(raw, dict):
                    return {
                        "email": str(raw.get("email", "") or "").strip(),
                        "password": str(raw.get("password", "") or "").strip(),
                    }
        except Exception:
            pass
    return {"email": "", "password": ""}


def _save_nop_url_settings(settings):
    os.makedirs(os.path.dirname(NOP_URL_SETTINGS_FILE), exist_ok=True)
    payload = {
        "email": str((settings or {}).get("email", "") or "").strip(),
        "password": str((settings or {}).get("password", "") or "").strip(),
    }
    with open(NOP_URL_SETTINGS_FILE, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)


def _merge_user_proxy(global_proxy, user_proxy):
    merged = dict(global_proxy)
    for key in ("proxy_raw", "change_ip_url", "kiot_keys"):
        user_val = user_proxy.get(key, "")
        if user_val and user_val.strip():
            merged[key] = user_val
        elif merged.get(key):
            pass
    return merged


def _admin_now_iso():
    return datetime.now().isoformat(timespec="seconds")


def _normalize_admin_username(username):
    return str(username or "").strip().lower()


def _public_admin_user(user, login_time=None):
    if not user:
        return None
    data = {
        "username": user.get("username", ""),
        "role": str(user.get("role", "USER") or "USER").upper(),
        "status": user.get("status", "active"),
        "createdAt": user.get("createdAt", ""),
        "createdBy": user.get("createdBy", ""),
        "permissions": user.get("permissions", {}) if isinstance(user.get("permissions"), dict) else {},
        "registerSource": user.get("registerSource", ""),
        "approvedBy": user.get("approvedBy"),
        "approvedAt": user.get("approvedAt"),
    }
    if login_time is not None:
        data["loginTime"] = login_time
    return data


def _seed_default_admin(users):
    if not ADMIN_DEFAULT_PASSWORD_HASH:
        return users
    username_key = _normalize_admin_username(ADMIN_DEFAULT_USERNAME)
    if username_key in users:
        admin = users[username_key]
        admin["role"] = "ADMIN"
        admin.setdefault("passwordHash", ADMIN_DEFAULT_PASSWORD_HASH)
        admin.setdefault("status", "active")
        admin.setdefault("createdBy", "system")
        admin.setdefault("createdAt", _admin_now_iso())
        return users

    users[username_key] = {
        "username": ADMIN_DEFAULT_USERNAME,
        "passwordHash": ADMIN_DEFAULT_PASSWORD_HASH,
        "role": "ADMIN",
        "status": "active",
        "createdAt": _admin_now_iso(),
        "createdBy": "system",
    }
    return users


def _load_admin_users_unlocked():
    os.makedirs(os.path.dirname(ADMIN_USER_FILE), exist_ok=True)
    users = {}
    if os.path.exists(ADMIN_USER_FILE):
        try:
            with open(ADMIN_USER_FILE, "r", encoding="utf-8") as f:
                raw = json.load(f)
            if isinstance(raw, list):
                for user in raw:
                    key = _normalize_admin_username(user.get("username"))
                    if key:
                        users[key] = user
            elif isinstance(raw, dict):
                for key, user in raw.items():
                    if isinstance(user, dict):
                        norm_key = _normalize_admin_username(user.get("username") or key)
                        user.setdefault("username", key)
                        users[norm_key] = user
        except Exception:
            users = {}

    before = json.dumps(users, sort_keys=True, ensure_ascii=False)
    _seed_default_admin(users)
    after = json.dumps(users, sort_keys=True, ensure_ascii=False)
    if before != after or not os.path.exists(ADMIN_USER_FILE):
        _save_admin_users_unlocked(users)
    return users


def _save_admin_users_unlocked(users):
    os.makedirs(os.path.dirname(ADMIN_USER_FILE), exist_ok=True)
    with open(ADMIN_USER_FILE, "w", encoding="utf-8") as f:
        json.dump(list(users.values()), f, ensure_ascii=False, indent=2)


def load_admin_users():
    with ADMIN_USER_LOCK:
        return _load_admin_users_unlocked()


def save_admin_users(users):
    with ADMIN_USER_LOCK:
        _save_admin_users_unlocked(users)


def _load_admin_sessions_unlocked():
    if not os.path.exists(ADMIN_SESSION_FILE):
        return {}
    try:
        with open(ADMIN_SESSION_FILE, "r", encoding="utf-8") as f:
            raw = json.load(f)
        return raw if isinstance(raw, dict) else {}
    except Exception:
        return {}


def _save_admin_sessions_unlocked(sessions):
    os.makedirs(os.path.dirname(ADMIN_SESSION_FILE), exist_ok=True)
    with open(ADMIN_SESSION_FILE, "w", encoding="utf-8") as f:
        json.dump(sessions, f, ensure_ascii=False, indent=2)


def _set_admin_session(token, session_data):
    with ADMIN_SESSION_LOCK:
        sessions = _load_admin_sessions_unlocked()
        sessions[token] = session_data
        ADMIN_SESSIONS.clear()
        ADMIN_SESSIONS.update(sessions)
        _save_admin_sessions_unlocked(sessions)


def _remove_admin_session(token):
    with ADMIN_SESSION_LOCK:
        sessions = _load_admin_sessions_unlocked()
        sessions.pop(token, None)
        ADMIN_SESSIONS.pop(token, None)
        _save_admin_sessions_unlocked(sessions)


def get_admin_user(username):
    users = load_admin_users()
    return users.get(_normalize_admin_username(username))


def get_default_user_permissions():
    perms = _load_default_permissions()
    return perms if isinstance(perms, dict) else {}


def _clean_expired_sessions():
    now = time.time()
    with ADMIN_SESSION_LOCK:
        sessions = _load_admin_sessions_unlocked()
        sessions.update(ADMIN_SESSIONS)
        expired = [tok for tok, data in sessions.items() if now >= float(data.get("expires_at", 0) or 0)]
        for tok in expired:
            sessions.pop(tok, None)
        ADMIN_SESSIONS.clear()
        ADMIN_SESSIONS.update(sessions)
        if expired or sessions != _load_admin_sessions_unlocked():
            _save_admin_sessions_unlocked(sessions)


def _get_current_admin(req):
    _clean_expired_sessions()
    token = req.cookies.get(ADMIN_SESSION_COOKIE_NAME)
    if not token:
        return None

    with ADMIN_SESSION_LOCK:
        session_data = ADMIN_SESSIONS.get(token)
    if not session_data:
        return None

    user = get_admin_user(session_data.get("username"))
    if not user or user.get("status") != "active":
        _remove_admin_session(token)
        return None

    return _public_admin_user(user, login_time=session_data.get("login_time"))


def _auth_error_response(message="Vui lòng đăng nhập", status=401):
    if request.path.startswith('/api/'):
        return jsonify({"success": False, "error": message}), status
    return redirect(url_for('admin_login', next=request.full_path if request.query_string else request.path))


def admin_required(f):
    @functools.wraps(f)
    def decorated_function(*args, **kwargs):
        if not _get_current_admin(request):
            return _auth_error_response()
        return f(*args, **kwargs)
    return decorated_function


def admin_role_required(f):
    @functools.wraps(f)
    def decorated_function(*args, **kwargs):
        current_user = _get_current_admin(request)
        if not current_user:
            return _auth_error_response()
        if current_user.get("role") != "ADMIN":
            return _auth_error_response("Không có quyền ADMIN", 403)
        return f(*args, **kwargs)
    return decorated_function

# ================== TIỆN ÍCH ==================
def generate_fp(length=20):
    chars = string.ascii_letters + string.digits
    return "".join(random.choice(chars) for _ in range(length))

REQUEST_TIMEOUT = 25
PER_CALL_MAX_ATTEMPTS = 6
CHECK_BALANCE_STEP_TIMEOUT = 6

CI_BANK_OPTIONS = [
    "VietinBank", "Vietcombank", "BIDV", "Agribank", "OCB", "MBBank", "Techcombank", "ACB",
    "VPBank", "TPBank", "Sacombank", "HDBank", "SCB", "VietCapitalBank", "VIB", "SHB",
    "Eximbank", "MSB", "CAKE", "Ubank", "Timo", "SaigonBank", "BacABank", "PVcomBank",
    "Oceanbank", "NCB", "ShinhanBank", "ABBANK", "VietABank", "NamABank", "BaoVietBank",
    "SeABank", "COOPBANK", "LienVietPostBank", "KienLongBank", "KBank", "UnitedOverseas"
]
CI_LAST_NAMES = ["NGUYEN", "TRAN", "LE", "PHAM", "HOANG", "VU", "DANG", "BUI", "DO", "NGO", "DUONG", "LY", "TRUONG", "DINH", "HA", "PHAN", "VO", "TRINH", "MAI", "HUYNH"]
CI_MIDDLE_NAMES = ["VAN", "THI", "HUU", "NGOC", "MINH", "QUANG", "THANH", "XUAN", "HOANG", "TUAN", "KHANH", "ANH", "GIA", "BAO", "DUC", "PHUONG", "THUY", "TRONG", "CHI", "THAO"]
CI_FIRST_NAMES = ["AN", "ANH", "BINH", "CHAU", "DAT", "GIANG", "HIEU", "HUONG", "KHANH", "LAN", "LONG", "NGOC", "PHUC", "QUYNH", "SON", "TRANG", "THU", "TAM", "TIN", "VY"]


def ci_remove_accents_upper(text):
    if not text:
        return text
    nf = unicodedata.normalize('NFD', text)
    no_accents = ''.join(ch for ch in nf if unicodedata.category(ch) != 'Mn')
    no_accents = no_accents.replace('đ', 'd').replace('Đ', 'D')
    return no_accents.upper()


def ci_remove_accents(text):
    if not text:
        return text
    nf = unicodedata.normalize('NFD', text)
    no_accents = ''.join(ch for ch in nf if unicodedata.category(ch) != 'Mn')
    return no_accents.replace('đ', 'd').replace('Đ', 'D')


def ci_gen_random_bank_number():
    length = random.choice([10, 12, 13, 14, 16])
    return ''.join(random.choices(string.digits, k=length))


def ci_gen_random_full_name():
    return f"{random.choice(CI_LAST_NAMES)} {random.choice(CI_MIDDLE_NAMES)} {random.choice(CI_FIRST_NAMES)}"


def ci_gen_random_bank():
    return {
        "bankName": random.choice(CI_BANK_OPTIONS),
        "bankAccountNumber": ci_gen_random_bank_number(),
        "bankNameAccount": ci_gen_random_full_name(),
    }


def ci_build_static_proxy(proxy_raw):
    """
    Parse proxy từ nhiều định dạng:
    - host:port:user:pass  (Thuecloud format)
    - host:port            (IP:Port không auth)
    - http://user:pass@host:port  (đã có prefix)
    - http://host:port          (đã có prefix không auth)
    - user:pass@host:port  (Thuecloud đã strip http://)
    Returns: {"http": url, "https": url}
    """
    raw = str(proxy_raw or '').strip()
    if not raw:
        raise ValueError('Proxy rỗng')

    # Nếu đã có prefix http:// hoặc https://
    if raw.startswith('http://') or raw.startswith('https://'):
        return {"http": raw, "https": raw}

    # Nếu có user:pass@host:port (đã strip http://)
    if '@' in raw:
        at_parts = raw.rsplit('@', 1)
        if len(at_parts) == 2:
            user_pass = at_parts[0]
            host_port = at_parts[1]
            if ':' in user_pass and ':' in host_port:
                # format: user:pass@host:port
                proxy_url = f"http://{user_pass}@{host_port}"
                return {"http": proxy_url, "https": proxy_url}

    parts = raw.split(':')
    if len(parts) == 4:
        # host:port:user:pass (Thuecloud)
        host, port, user, pwd = parts
        proxy_url = f"http://{user}:{pwd}@{host}:{port}"
        return {"http": proxy_url, "https": proxy_url}
    elif len(parts) == 2:
        # host:port
        host, port = parts
        proxy_url = f"http://{host}:{port}"
        return {"http": proxy_url, "https": proxy_url}
    else:
        raise ValueError(f'Proxy sai định dạng: {raw!r}. Dùng host:port:user:pass')


def ci_get_proxies(proxy_mode, proxy_raw, logs=None):
    mode = str(proxy_mode or 'thuecloud').strip().lower()
    if mode == 'kiot':
        _, dynamic_proxy, proxy_errors = get_new_proxy()
        if not dynamic_proxy:
            if logs is not None and proxy_errors:
                logs.extend(proxy_errors)
            raise ValueError('Không lấy được proxy từ Kiot')

        dyn_proxy_raw = str(dynamic_proxy.get('http', '')).strip()
        if not dyn_proxy_raw:
            raise ValueError('Proxy Kiot rỗng')

        dyn_proxy_raw = dyn_proxy_raw.replace('http://', '').replace('https://', '')
        proxy_url = 'http://' + dyn_proxy_raw
        if logs is not None:
            logs.append(f"[Proxy] Dùng Kiot: {dyn_proxy_raw}")
        return {'http': proxy_url, 'https': proxy_url}

    return ci_build_static_proxy(proxy_raw)


def ci_make_session(api_key, origin_host, vidt='', proxies=None):
    s = requests.Session()
    s.headers.update({
        "accept": "application/json, text/plain, */*",
        "accept-language": "vi,vi-VN;q=0.9,en-US;q=0.6,en;q=0.5",
        "origin": origin_host,
        "referer": origin_host + "/",
        "user-agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/147.0.0.0 Safari/537.36",
        "api_key": api_key,
        "content-type": "application/json",
    })
    if vidt:
        domain = origin_host.replace('https://', '').replace('http://', '')
        s.cookies.set('_vid_t', vidt, domain=domain)
    if proxies:
        s.proxies = proxies
    return s


def ci_change_ip(change_ip_url, max_retries=3, wait_on_cooldown=True):
    logs = []
    if not change_ip_url:
        logs.append('[Change IP] Bỏ qua vì chưa nhập URL')
        return True, logs

    http = requests.Session()
    attempt = 0
    while True:
        try:
            r = http.get(change_ip_url, timeout=REQUEST_TIMEOUT, verify=False)
            text = r.text[:500]
            logs.append("[Change IP] Đổi IP thành công.")

            if r.status_code == 200:
                return True, logs

            if r.status_code == 400:
                if not wait_on_cooldown:
                    logs.append("[Change IP] Đang cooldown, dùng IP hiện tại.")
                    return True, logs
                wait_sec = None
                try:
                    data = r.json()
                    msg = str(data.get('error') or data.get('message') or '')
                except Exception:
                    msg = r.text
                m = re.search(r"(\d+)\s*giây", msg, re.IGNORECASE)
                if m:
                    wait_sec = int(m.group(1)) + 2
                if wait_sec is not None:
                    logs.append(f"[Change IP] Chờ {wait_sec}s rồi thử lại...")
                    time.sleep(wait_sec)
                    continue
            return False, logs
        except requests.RequestException as e:
            attempt += 1
            msg = str(e)
            # lỗi kết nối tạm thời (ConnectionResetError 10054) thì retry thay vì fail cả job
            is_transient = any(k in msg for k in ("Connection aborted", "10054", "ConnectionResetError", "Remote host", "timeout", "timed out"))
            if is_transient and attempt <= max_retries:
                logs.append(f"[Change IP] ERROR tạm thời ({msg}) -> thử lại {attempt}/{max_retries} sau 2s...")
                time.sleep(2)
                continue
            logs.append(f"[Change IP] ERROR: {e}")
            return False, logs


def traffic_build_proxy_dict(proxy_mode, proxy_info):
    if str(proxy_mode or "").strip().lower() == "socknode":
        session_key = ""
        if isinstance(proxy_info, dict):
            session_key = str(proxy_info.get("session_key") or proxy_info.get("email") or "").strip()
        return build_socknode_proxies(session_key=session_key)
    if not proxy_info:
        return {}

    proxy_http = str(proxy_info.get("http", "") or "").strip()
    if not proxy_http:
        return {}

    if str(proxy_mode or "").strip().lower() == "thuecloud":
        return ci_build_static_proxy(proxy_http)

    proxy_http = proxy_http.replace("http://", "").replace("https://", "")
    proxy_url = "http://" + proxy_http
    return {"http": proxy_url, "https": proxy_url}


def traffic_apply_proxy(session, proxy_mode, proxy_info):
    session.trust_env = False
    session.proxies.clear()
    proxies = traffic_build_proxy_dict(proxy_mode, proxy_info)
    if proxies:
        session.proxies.update(proxies)
    return proxies


def traffic_is_proxy_connect_error(exc):
    msg = str(exc).lower()
    transient_words = (
        "proxyerror",
        "unable to connect to proxy",
        "connecttimeouterror",
        "connection to",
        "connect timeout",
        "read timed out",
        "remote end closed connection",
        "ssl eof",
        "connection aborted",
        "10054",
        "max retries exceeded",
    )
    return isinstance(exc, (
        requests.exceptions.ProxyError,
        requests.exceptions.ConnectTimeout,
        requests.exceptions.ReadTimeout,
        requests.exceptions.SSLError,
        requests.exceptions.ConnectionError,
        requests.exceptions.Timeout,
    )) or any(word in msg for word in transient_words)


def traffic_login_with_proxy_retry(session, config, email, password, fp_random, proxy_mode="", proxy_info=None, change_ip_url="", kiot_keys=None, max_attempts=3, timeout=15):
    auth_payload = {"email": email, "password": password, "fp": fp_random}
    auth_url = f"{config['api']}/api/v1/auth/login"
    mode = str(proxy_mode or "").strip().lower()
    session.trust_env = False
    last_err = None
    last_proxy_key = None
    if mode == "thuecloud" and not str(change_ip_url or "").strip():
        try:
            change_ip_url = str(load_global_proxy_settings().get("change_ip_url", "") or "").strip()
        except Exception:
            change_ip_url = ""

    if mode == "thuecloud" and change_ip_url:
        ci_change_ip(change_ip_url, wait_on_cooldown=False)

    for attempt in range(1, max_attempts + 1):
        try:
            auth_resp = session.post(auth_url, json=auth_payload, timeout=timeout, verify=False)
            try:
                return auth_resp, auth_resp.json(), proxy_info, last_proxy_key
            except Exception as json_err:
                preview = (auth_resp.text or "")[:220]
                last_err = RuntimeError(f"HTTP {auth_resp.status_code} khong phai JSON: {preview}")
                if auth_resp.status_code not in (502, 503, 504):
                    raise last_err
        except Exception as exc:
            last_err = exc
            if not traffic_is_proxy_connect_error(exc) and attempt >= max_attempts:
                raise
            if not traffic_is_proxy_connect_error(exc) and mode:
                raise

        if attempt >= max_attempts:
            break

        if mode == "kiot":
            last_proxy_key, new_proxy_info, proxy_errors = get_new_proxy(user_kiot_keys=kiot_keys or None)
            if new_proxy_info:
                proxy_info = new_proxy_info
                traffic_apply_proxy(session, mode, proxy_info)
            elif proxy_errors:
                last_err = RuntimeError("; ".join(str(x) for x in proxy_errors))
        elif mode == "thuecloud" and change_ip_url:
            ci_change_ip(change_ip_url, wait_on_cooldown=False)
        elif mode == "socknode":
            sock_key = str((proxy_info or {}).get("session_key") or email or "").strip()
            rotate_socknode_session_key(sock_key)
            try:
                session.close()
            except Exception:
                pass
            traffic_apply_proxy(session, mode, proxy_info or {"session_key": sock_key, "http": "Socknode"})

        time.sleep(min(1.0 * attempt, 3))

    if mode and traffic_is_proxy_connect_error(last_err):
        proxy_name = ""
        if mode == "socknode":
            proxy_name = "Socknode"
        else:
            try:
                proxy_name = sanitize_proxy_display((proxy_info or {}).get("http", ""))
            except Exception:
                proxy_name = str((proxy_info or {}).get("http", "") or "").split("@")[-1]
        action_hint = (
            "Da xoay session Socknode sang IP moi nhung van timeout."
            if mode == "socknode"
            else "Da goi change IP nhung proxy van timeout."
        )
        raise RuntimeError(
            f"Proxy {proxy_name or mode} khong ket noi duoc toi {config['api']} sau {max_attempts} lan. "
            f"{action_hint} Loi goc: {last_err}"
        )

    raise RuntimeError(str(last_err or "khong xac dinh"))


def ci_request_with_retry(session, method, url, json_body=None, form_data=None, max_attempts=PER_CALL_MAX_ATTEMPTS, timeout_retry_sec=5):
    logs = []
    attempts = 0
    while True:
        attempts += 1
        try:
            resp = session.request(method.upper(), url, json=json_body, data=form_data, timeout=REQUEST_TIMEOUT, verify=False)
            return resp, logs
        except (requests.ReadTimeout, requests.Timeout):
            logs.append(f"[{method}] TIMEOUT -> thử lại sau {timeout_retry_sec}s")
            if max_attempts is not None and attempts >= max_attempts:
                raise
            time.sleep(timeout_retry_sec)
            continue
        except requests.RequestException as e:
            logs.append(f"[{method}] ERROR: {e}")
            if max_attempts is not None and attempts >= max_attempts:
                raise


def ci_login(session, base_url, email, password):
    payload = {"email": email, "password": password, "fp": generate_fp(20)}
    url = f"{base_url}/api/v1/auth/login"
    resp, logs = ci_request_with_retry(session, 'POST', url, json_body=payload)
    token, user_id, user_obj = None, None, {}
    try:
        data = resp.json()
        token = data.get('data', {}).get('tokens') or data.get('data', {}).get('token') or data.get('tokens')
        if isinstance(token, dict):
            token = token.get('access', {}).get('token') or token.get('accessToken') or token.get('token')
        user_obj = data.get('data', {}).get('user', {}) or data.get('user', {}) or {}
        user_id = user_obj.get('_id')
    except Exception:
        data = {}
    return token, user_id, user_obj, resp, data, logs


def ci_get_user(session, base_url, bearer_token, user_id=None):
    session.headers['authorization'] = f"Bearer {bearer_token}"

    # Ưu tiên checkAuth vì /user/{id} có thể không tồn tại ở một số hệ
    url_check = f"{base_url}/api/v1/auth/checkAuth"
    resp, logs = ci_request_with_retry(session, 'GET', url_check)
    try:
        data = resp.json()
    except Exception:
        data = {}

    user = {}
    if isinstance(data, dict):
        user = data.get('user') or data.get('data', {}).get('user') or data.get('data') or {}

    if isinstance(user, dict) and user:
        return user, resp, data, logs

    # Fallback cũ: /user/{id}
    if user_id:
        url_user = f"{base_url}/api/v1/user/{user_id}"
        resp2, logs2 = ci_request_with_retry(session, 'GET', url_user)
        logs.extend(logs2)
        try:
            data2 = resp2.json()
        except Exception:
            data2 = {}
        user2 = data2.get('data') if isinstance(data2, dict) else {}
        if not isinstance(user2, dict):
            user2 = data2 if isinstance(data2, dict) else {}
        return user2, resp2, data2, logs

    return user, resp, data, logs


def ci_update_user(session, base_url, bearer_token, user_id, fields, api_key_update=''):
    if api_key_update:
        session.headers['api_key'] = api_key_update
    session.headers['authorization'] = f"Bearer {bearer_token}"
    url = f"{base_url}/api/v1/user/{user_id}"
    resp, logs = ci_request_with_retry(session, 'PUT', url, json_body=fields)
    try:
        data = resp.json()
    except Exception:
        data = {}
    return resp, data, logs


def load_global_proxy_settings():
    try:
        with open("config_all/proxy_settings.json", encoding="utf-8") as f:
            cfg = json.load(f)
        return cfg if isinstance(cfg, dict) else {}
    except Exception:
        return {}


def load_proxy_keys():
    # Ưu tiên đọc từ config mới
    try:
        cfg = load_global_proxy_settings()
        keys_text = str(cfg.get("kiot_keys", "") or "")
        keys = [line.strip() for line in keys_text.splitlines() if line.strip()]
        if keys:
            print(f"Đã đọc {len(keys)} key proxy từ config_all/proxy_settings.json")
            return keys
    except Exception:
        pass

    # Ưu tiên đọc proxy_kiot.txt trước
    for filename in ["proxy_kiot.txt", "proxy.txt"]:
        try:
            with open(filename, encoding="utf-8") as f:
                keys = [line.strip() for line in f if line.strip()]
            if keys:
                print(f"Đã đọc {len(keys)} key proxy từ {filename}")
                return keys
        except FileNotFoundError:
            continue
        except Exception as e:
            print(f"Lỗi đọc {filename}: {e}")

    # Thử đọc từ config cũ
    try:
        with open("proxy_config.json", encoding="utf-8") as f:
            config = json.load(f)
            if "keys" in config and config["keys"]:
                print(f"Đã đọc {len(config['keys'])} key proxy từ proxy_config.json")
                return config["keys"]
    except Exception:
        pass

    print("Không tìm thấy file proxy nào!")
    return []


def mask_proxy_key_for_log(key):
    return str(key or '').strip()[:5]


def is_kiot_key_expired(data):
    if not isinstance(data, dict):
        return False
    error_code = str(data.get("error") or "").strip().upper()
    code = str(data.get("code") or "").strip()
    message = str(data.get("message") or "").strip().lower()
    return error_code == "KEY_EXPIRED" or code == "40001031" or "hết hạn" in message



def format_kiot_error(masked_key, data):
    if not isinstance(data, dict):
        return f"[{masked_key}] Lỗi KiotProxy không xác định"
    if is_kiot_key_expired(data):
        return f"[{masked_key}] Key proxy đã hết hạn"
    message = str(data.get("message") or data.get("error") or "Unknown error").strip()
    return f"[{masked_key}] {message}"



def get_new_proxy(max_retry=3, user_kiot_keys=None):
    with _kiot_proxy_lock:
        if user_kiot_keys:
            keys_to_try = user_kiot_keys if isinstance(user_kiot_keys, list) else [k for k in str(user_kiot_keys).strip().split('\n') if k.strip()]
        else:
            keys_to_try = load_proxy_keys()
        if not keys_to_try:
            return None, None, ["Không tìm thấy key proxy!"]

        cooldown_keys = {}  # key → wait_seconds còn lại
        all_errors = []
        now_ts = time.time()

        for attempt in range(max_retry):
            real_errors_this_round = []
            for key in keys_to_try:
                if key in cooldown_keys:
                    if cooldown_keys[key] > 0:
                        continue
                    del cooldown_keys[key]

                if key in _kiot_key_cooldown:
                    if _kiot_key_cooldown[key] > now_ts:
                        continue
                    del _kiot_key_cooldown[key]

                masked_key = mask_proxy_key_for_log(key)
                url = "https://api.kiotproxy.com/api/v1/proxies/new"
                params = {"key": key, "region": REGION}
                try:
                    resp = requests.get(url, params=params, timeout=10, verify=False)
                    try:
                        data = resp.json()
                    except Exception as exj:
                        parse_err = f"[{masked_key}] Không parse JSON - {exj}"
                        real_errors_this_round.append(parse_err)
                        all_errors.append(parse_err)
                        continue

                    if data.get("success"):
                        new_proxy_data = data.get("data")
                        if isinstance(new_proxy_data, dict) and new_proxy_data.get("http"):
                            return key, new_proxy_data, all_errors
                        current_resp = requests.get(
                            "https://api.kiotproxy.com/api/v1/proxies/current",
                            params={"key": key},
                            timeout=8,
                            verify=False
                        )
                        current_data = current_resp.json()
                        if current_data.get("success"):
                            return key, current_data["data"], all_errors
                        return key, new_proxy_data, all_errors

                    if is_kiot_key_expired(data):
                        expired_msg = format_kiot_error(masked_key, data)
                        print(f"[KiotProxy] {expired_msg}")
                        real_errors_this_round.append(expired_msg)
                        all_errors.append(expired_msg)
                        continue

                    err_msg = str(data.get("message") or "Unknown error")
                    m = re.search(r"Gửi lại sau (\d+) giây", err_msg)
                    if m:
                        wait_sec = int(m.group(1)) + 2
                        try:
                            current_resp = requests.get(
                                "https://api.kiotproxy.com/api/v1/proxies/current",
                                params={"key": key},
                                timeout=10,
                                verify=False
                            )
                            current_data = current_resp.json()
                            if current_data.get("success"):
                                _kiot_key_cooldown[key] = now_ts + wait_sec
                                return key, current_data["data"], all_errors
                            if is_kiot_key_expired(current_data):
                                expired_msg = format_kiot_error(masked_key, current_data)
                                print(f"[KiotProxy] {expired_msg}")
                                real_errors_this_round.append(expired_msg)
                                all_errors.append(expired_msg)
                                continue
                        except Exception:
                            pass
                        cooldown_keys[key] = wait_sec
                        _kiot_key_cooldown[key] = now_ts + wait_sec
                    else:
                        formatted_err = format_kiot_error(masked_key, data)
                        real_errors_this_round.append(formatted_err)
                        all_errors.append(formatted_err)
                except Exception as ex:
                    request_err = f"[{masked_key}] {ex}"
                    real_errors_this_round.append(request_err)
                    all_errors.append(request_err)

            if cooldown_keys:
                for k in list(cooldown_keys.keys()):
                    cooldown_keys[k] = max(0, cooldown_keys[k] - 1)

            now_ts_iter = time.time()
            remaining_keys = [
                k for k in keys_to_try
                if (k not in cooldown_keys or cooldown_keys[k] <= 0)
                and _kiot_key_cooldown.get(k, 0) <= now_ts_iter
            ]

            if not remaining_keys:
                all_wait = []
                for k in keys_to_try:
                    local_wait = cooldown_keys.get(k, 0)
                    global_expire = _kiot_key_cooldown.get(k, 0)
                    global_wait = max(0, int(global_expire - now_ts_iter)) if global_expire > now_ts_iter else 0
                    wait = max(local_wait, global_wait)
                    if wait > 0:
                        all_wait.append(wait)
                min_wait = min(all_wait) if all_wait else 10
                raise KiotProxyCooldown(
                    min_wait,
                    f"[KiotProxy] Tất cả keys đang cooldown. Chờ {min_wait}s rồi thử lại."
                )

            if not real_errors_this_round or not remaining_keys:
                break

        return None, None, all_errors

def get_proxy_from_global_settings(mode='kiot'):
    cfg = load_global_proxy_settings()
    mode = str(mode or 'kiot').strip().lower()

    if mode == "thuecloud":
        proxy_raw = str(cfg.get("proxy_raw", "")).strip()
        if not proxy_raw:
            return None, None, ["Thiếu proxy Thuecloud trong Setting Proxy"]
        try:
            static_proxies = ci_build_static_proxy(proxy_raw)
            proxy_http = static_proxies.get("http", "").replace("http://", "")
            return None, {"http": proxy_http, "location": "Thuecloud"}, []
        except Exception as e:
            return None, None, [str(e)]

    return get_new_proxy()


def build_ep(system_key: str, path: str) -> str:
    base = SYSTEMS[system_key]["api"]
    core = path[len("/api/v1/"):] if path.startswith("/api/v1/") else path
    if system_key == "tf-team":
        for res in ["log-point-mission-spam", "payment-mission-spam"]:
            if core.startswith(res):
                core = res + "-team" + core[len(res):]
                break
    return f"{base}/api/v1/{core}"

def build_link_endpoint_and_params(system_key: str, worker_id: str):
    if system_key == "tf-team":
        url = f"{SYSTEMS[system_key]['api']}/api/v1/link-team"
        params = {"workerspamteam": worker_id, "page": 1, "limit": 10000}
    else:
        url = f"{SYSTEMS[system_key]['api']}/api/v1/link"
        params = {"workerspam": worker_id, "page": 1, "limit": 10000}
    return url, params

def format_currency(num):
    try:
        return f"{int(num):,}".replace(",", ".")
    except Exception:
        return str(num)


SHEET_BALANCE_ID = ""
SHEET_BALANCE_GID = 2122035471
SHEET_SERVICE_EMAIL = ""
_sheet_balance_client = None
_sheet_balance_ws = None
_sheet_balance_lock = threading.Lock()
_sheet_email_row_cache = {}  # {email_norm: row_idx}
_sheet_col_d_loaded_at = 0.0
_SHEET_COL_D_TTL_SEC = 180.0
_sheet_last_balance_cache = {}  # {email_norm: formatted_balance}
_sheet_bg_executor = concurrent.futures.ThreadPoolExecutor(max_workers=2)


def _parse_balance_int(value):
    raw = str(value if value is not None else "0").strip()
    raw = raw.replace("đ", "").replace("Đ", "").replace("d", "").replace("D", "")
    raw = raw.replace(" ", "").replace(",", "")
    digits = re.sub(r"[^\d]", "", raw)
    if not digits:
        return 0
    try:
        return int(digits)
    except Exception:
        return 0


def _get_effective_sheet_balance(balance_value, pending_value):
    bal_int = _parse_balance_int(balance_value)
    if bal_int != 0:
        return balance_value
    try:
        pending_int = int(pending_value) if pending_value is not None else 0
    except Exception:
        pending_int = _parse_balance_int(pending_value)
    if pending_int != 0:
        return pending_value
    return balance_value


def _format_balance_for_sheet(balance_value):
    raw = str(balance_value or "0").strip()
    raw = raw.replace("đ", "").replace("Đ", "").replace("d", "").replace("D", "")
    raw = raw.replace(" ", "").replace(",", "")
    digits = re.sub(r"[^\d]", "", raw)
    if not digits:
        return "0"
    try:
        return f"{int(digits):,}".replace(",", ".")
    except Exception:
        return digits


def _get_sheet_balance_worksheet(force_reload=False):
    global _sheet_balance_client, _sheet_balance_ws
    if _sheet_balance_ws is not None and not force_reload:
        return _sheet_balance_ws
    import gspread
    key_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "key.json")
    if _sheet_balance_client is None or force_reload:
        _sheet_balance_client = gspread.service_account(filename=key_path)
    spreadsheet = _sheet_balance_client.open_by_key(SHEET_BALANCE_ID)
    for ws in spreadsheet.worksheets():
        if int(ws.id) == SHEET_BALANCE_GID:
            _sheet_balance_ws = ws
            return ws
    _sheet_balance_ws = spreadsheet.sheet1
    return _sheet_balance_ws


def _extract_gmail_from_cell(cell_value):
    raw = str(cell_value or "").strip()
    if not raw:
        return ""
    # Cột D dạng "gmail|password" — chỉ lấy phần trước dấu |
    part = raw.split("|", 1)[0].strip().lower()
    # loại bỏ khoảng trắng thừa quanh email
    return part


def _find_sheet_row_for_email_unlocked(ws, email_norm):
    global _sheet_col_d_loaded_at
    now = time.time()
    if (
        email_norm in _sheet_email_row_cache
        and (now - _sheet_col_d_loaded_at) < _SHEET_COL_D_TTL_SEC
    ):
        return _sheet_email_row_cache[email_norm]

    col_d = ws.col_values(4)
    _sheet_email_row_cache.clear()
    for idx, cell in enumerate(col_d, start=1):
        em = _extract_gmail_from_cell(cell)
        if em and em not in _sheet_email_row_cache:
            _sheet_email_row_cache[em] = idx
    _sheet_col_d_loaded_at = now
    return _sheet_email_row_cache.get(email_norm)


def update_blocked_account_balance_to_google_sheet(email, error_message):
    """Đặt số dư về 0 khi Traffic90 xác nhận tài khoản bị khóa do vi phạm."""
    message = str(error_message or "").strip().lower()
    if "tài khoản của bạn đã bị khóa" not in message or "vi phạm điều khoản dịch vụ" not in message:
        return False, "Không phải trạng thái khóa do vi phạm"
    return update_balance_to_google_sheet_async(email, "0")


def update_balance_to_google_sheet(email, balance_value):
    global _sheet_balance_ws
    email_norm = str(email or "").strip().lower()
    if not email_norm:
        return False, "Thiếu email"
    formatted = _format_balance_for_sheet(balance_value)
    if _sheet_last_balance_cache.get(email_norm) == formatted:
        return True, formatted
    try:
        with _sheet_balance_lock:
            if _sheet_last_balance_cache.get(email_norm) == formatted:
                return True, formatted
            ws = _get_sheet_balance_worksheet()
            target_row = _find_sheet_row_for_email_unlocked(ws, email_norm)
            if not target_row:
                return False, f"Không tìm thấy Gmail {email_norm} ở cột D"
            ws.update_cell(target_row, 6, formatted)
            _sheet_last_balance_cache[email_norm] = formatted
        print(f"[Sheet] Cap nhat so du {formatted} cho {email_norm} (hang {target_row})", flush=True)
        return True, formatted
    except Exception as e:
        _sheet_balance_ws = None
        _cause = getattr(e, "__cause__", None)
        _msg = str(e).strip() or (str(_cause).strip() if _cause else "") or repr(e) or e.__class__.__name__
        if isinstance(e, PermissionError) or "403" in _msg or "does not have permission" in _msg.lower():
            _msg = (
                f"403 khong co quyen. Share Google Sheet cho {SHEET_SERVICE_EMAIL} "
                f"voi quyen Editor."
            )
        try:
            print(f"[Sheet] Loi cap nhat so du cho {email_norm}: {_msg}", flush=True)
        except Exception:
            print("[Sheet] Loi cap nhat so du: " + _msg.encode("ascii", "replace").decode("ascii"), flush=True)
        return False, _msg


def update_balance_to_google_sheet_async(email, balance_value):
    """Đẩy việc cập nhật Google Sheet sang background thread để không chặn API lấy số dư."""
    email_norm = str(email or "").strip().lower()
    if not email_norm:
        return False, "Thiếu email"
    formatted = _format_balance_for_sheet(balance_value)
    if _sheet_last_balance_cache.get(email_norm) == formatted:
        return True, formatted
    try:
        _sheet_bg_executor.submit(update_balance_to_google_sheet, email_norm, balance_value)
        return True, formatted
    except Exception as e:
        return False, str(e)


def add_uploaded_links_to_google_sheet(email, link_count):
    """Cộng dồn số link up thành công vào cột E của Gmail tìm ở cột D."""
    global _sheet_balance_ws
    email_norm = str(email or "").strip().lower()
    if not email_norm:
        return False, "Thiếu email"
    try:
        add_count = int(link_count)
    except (TypeError, ValueError):
        add_count = _parse_balance_int(link_count)
    if add_count <= 0:
        return False, "Số link cần cộng không hợp lệ"
    try:
        with _sheet_balance_lock:
            ws = _get_sheet_balance_worksheet()
            target_row = _find_sheet_row_for_email_unlocked(ws, email_norm)
            if not target_row:
                return False, f"Không tìm thấy Gmail {email_norm} ở cột D"
            current_raw = ws.cell(target_row, 5).value
            current_count = _parse_balance_int(current_raw)
            new_total = current_count + add_count
            formatted = _format_balance_for_sheet(new_total)
            ws.update_cell(target_row, 5, formatted)
        print(
            f"[Sheet] Cong {add_count} link vao cot E cho {email_norm}: {current_count} -> {formatted} (hang {target_row})",
            flush=True,
        )
        return True, formatted
    except Exception as e:
        _sheet_balance_ws = None
        _cause = getattr(e, "__cause__", None)
        _msg = str(e).strip() or (str(_cause).strip() if _cause else "") or repr(e) or e.__class__.__name__
        if isinstance(e, PermissionError) or "403" in _msg or "does not have permission" in _msg.lower():
            _msg = (
                f"403 khong co quyen. Share Google Sheet cho {SHEET_SERVICE_EMAIL} "
                f"voi quyen Editor."
            )
        try:
            print(f"[Sheet] Loi cap nhat cot E cho {email_norm}: {_msg}", flush=True)
        except Exception:
            print("[Sheet] Loi cap nhat cot E: " + _msg.encode("ascii", "replace").decode("ascii"), flush=True)
        return False, _msg


def update_unapproved_total_to_google_sheet(email, total_value):
    """Ghi đè tổng link của các nhiệm vụ chưa duyệt (Thành công = 0) trong 3 ngày gần nhất vào cột E."""
    global _sheet_balance_ws
    email_norm = str(email or "").strip().lower()
    if not email_norm:
        return False, "Thiếu email"
    formatted = _format_balance_for_sheet(total_value)
    try:
        with _sheet_balance_lock:
            ws = _get_sheet_balance_worksheet()
            target_row = _find_sheet_row_for_email_unlocked(ws, email_norm)
            if not target_row:
                return False, f"Không tìm thấy Gmail {email_norm} ở cột D"
            ws.update_cell(target_row, 5, formatted)
        print(
            f"[Sheet] Cap nhat cot E (tong link chua duyet 3 ngay) = {formatted} cho {email_norm} (hang {target_row})",
            flush=True,
        )
        return True, formatted
    except Exception as e:
        _sheet_balance_ws = None
        _cause = getattr(e, "__cause__", None)
        _msg = str(e).strip() or (str(_cause).strip() if _cause else "") or repr(e) or e.__class__.__name__
        if isinstance(e, PermissionError) or "403" in _msg or "does not have permission" in _msg.lower():
            _msg = (
                f"403 khong co quyen. Share Google Sheet cho {SHEET_SERVICE_EMAIL} "
                f"voi quyen Editor."
            )
        try:
            print(f"[Sheet] Loi cap nhat cot E cho {email_norm}: {_msg}", flush=True)
        except Exception:
            print("[Sheet] Loi cap nhat cot E: " + _msg.encode("ascii", "replace").decode("ascii"), flush=True)
        return False, _msg


def update_unapproved_total_to_google_sheet_async(email, total_value):
    """Đẩy việc ghi đè cột E Google Sheet sang background thread."""
    email_norm = str(email or "").strip().lower()
    if not email_norm:
        return False, "Thiếu email"
    formatted = _format_balance_for_sheet(total_value)
    try:
        _sheet_bg_executor.submit(update_unapproved_total_to_google_sheet, email_norm, total_value)
        return True, formatted
    except Exception as e:
        return False, str(e)


def _summarize_unapproved_missions_3d(missions_rows):
    """Đếm số nhiệm vụ chưa duyệt (Thành công < 25% Tổng) và cộng cột Tổng của chúng trong 3 ngày gần nhất (<= 72h)."""
    unapproved_count = 0
    unapproved_total = 0
    for row in missions_rows or []:
        if not isinstance(row, dict):
            continue
        age_hours = row.get("age_hours")
        if age_hours is None:
            time_str = str(row.get("time") or "").strip().lower()
            m_match = re.match(r"^(\d+)h(\d+)m$", time_str)
            if m_match:
                age_hours = int(m_match.group(1)) + (int(m_match.group(2)) / 60.0)
        if age_hours is None or float(age_hours) > 72.0:
            continue
        try:
            ok_val = int(row.get("ok") or 0)
        except (TypeError, ValueError):
            ok_val = 0
        try:
            total_val = int(row.get("total") or 0)
        except (TypeError, ValueError):
            total_val = 0
        if ok_val == 0 or (total_val > 0 and ok_val < (total_val * 0.25)):
            unapproved_count += 1
            unapproved_total += max(0, total_val)
    return unapproved_count, unapproved_total


def format_date_vn(iso_str):
    """Chuyển ISO date string thành dd/mm/yyyy"""
    if not iso_str:
        return ""
    try:
        from datetime import datetime, timezone
        dt = datetime.fromisoformat(iso_str.replace("Z", "+00:00"))
        return dt.strftime("%d/%m/%Y")
    except Exception:
        return str(iso_str)

def extract_bank_fields_from_user(user_obj: dict):
    if not isinstance(user_obj, dict):
        return {"bankAccountNumber": "", "bankName": "", "bankNameAccount": ""}

    targets = {
        "bankAccountNumber": {
            "bankaccountnumber", "bank_account_number", "banknumber",
            "accountnumber", "account_number", "stk", "so_tai_khoan",
            "bankaccount", "numberbank", "accountno", "account_no",
        },
        "bankName": {
            "bankname", "bank", "ten_ngan_hang", "namebank",
            "bankcode", "bank_code", "shortname", "bankshortname",
        },
        "bankNameAccount": {
            "banknameaccount", "accountname", "accname",
            "bank_account_name", "chutaikhoan", "chu_tai_khoan", "ownername",
            "accountholder", "holdername", "nameaccount", "owner",
        },
    }
    found = {"bankAccountNumber": "", "bankName": "", "bankNameAccount": ""}

    def maybe_set(field_key, value):
        if value is None:
            return
        val = str(value).strip()
        if val and not found[field_key]:
            found[field_key] = val

    def walk(obj):
        if isinstance(obj, dict):
            for k, v in obj.items():
                kl = k.lower()
                for field_key, keyset in targets.items():
                    if kl in keyset:
                        maybe_set(field_key, v)
                if isinstance(v, (dict, list)):
                    walk(v)
        elif isinstance(obj, list):
            for item in obj:
                walk(item)

    likely_paths = [
        user_obj.get("paymentMissionSpam"),
        user_obj.get("paymentMissionSpamTeam"),
        user_obj.get("paymentInfo"),
        user_obj.get("payment"),
        user_obj.get("bank"),
        user_obj,
    ]
    for node in likely_paths:
        walk(node)

    return found


def _bank_from_cache(cached):
    if not isinstance(cached, dict):
        return {"bankAccountNumber": "", "bankName": "", "bankNameAccount": ""}
    nested = cached.get("bank") if isinstance(cached.get("bank"), dict) else {}
    return {
        "bankName": str(cached.get("bankName") or nested.get("bankName") or "").strip(),
        "bankAccountNumber": str(cached.get("bankAccountNumber") or nested.get("bankAccountNumber") or "").strip(),
        "bankNameAccount": str(cached.get("bankNameAccount") or nested.get("bankNameAccount") or "").strip(),
    }


def _merge_bank(primary, fallback):
    out = {
        "bankName": "",
        "bankAccountNumber": "",
        "bankNameAccount": "",
    }
    for src in (primary, fallback):
        if not isinstance(src, dict):
            continue
        for k in out:
            if not out[k]:
                out[k] = str(src.get(k) or "").strip()
    return out


def _format_bank_str(bank):
    if not isinstance(bank, dict):
        return "Chưa liên kết"
    name = get_full_bank_name(str(bank.get("bankName") or "").strip())
    stk = str(bank.get("bankAccountNumber") or "").strip()
    owner = str(bank.get("bankNameAccount") or "").strip()
    if not (name or stk or owner):
        return "Chưa liên kết"
    return " | ".join(p for p in (name, stk, owner) if p)

def _duyet_user_has_refresh_info(user_obj):
    if not isinstance(user_obj, dict) or not user_obj:
        return False
    if any(extract_bank_fields_from_user(user_obj).values()):
        return True
    for payment_key in ("paymentMissionSpam", "paymentMissionSpamTeam"):
        payment = user_obj.get(payment_key)
        if isinstance(payment, dict) and payment.get("balance") is not None:
            return True
    return False


def get_auth_user_with_retry(session, token, system_key, step_timeout=CHECK_BALANCE_STEP_TIMEOUT, attempts=2, delay=0.4):
    config = SYSTEMS[system_key]
    headers = {
        "accept": "application/json, text/plain, */*",
        "api_key": config["api_key"],
        "authorization": f"Bearer {token}",
        "origin": config["origin"],
        "referer": config["referer"],
    }
    auth_check_url = build_ep(system_key, "/api/v1/auth/checkAuth")
    last_err = None
    best_user = {}
    max_attempts = max(1, int(attempts or 1))
    for attempt in range(max_attempts):
        try:
            resp = session.get(auth_check_url, headers=headers, timeout=step_timeout, verify=False)
            if resp.status_code in (401, 403):
                return {}, "AUTH_EXPIRED"
            auth_check_json = resp.json()
            auth_check_data = auth_check_json.get("data", auth_check_json) if isinstance(auth_check_json, dict) else {}
            fresh_user = None
            if isinstance(auth_check_data, dict) and isinstance(auth_check_data.get("user"), dict):
                fresh_user = auth_check_data.get("user")
            elif isinstance(auth_check_json, dict) and isinstance(auth_check_json.get("user"), dict):
                fresh_user = auth_check_json.get("user")
            if isinstance(fresh_user, dict) and fresh_user:
                best_user = fresh_user
                if fresh_user.get("_id") or fresh_user.get("email") or _duyet_user_has_refresh_info(fresh_user):
                    return fresh_user, None
                last_err = "API checkAuth trả user thiếu thông tin"
            else:
                last_err = "API checkAuth chưa trả user"
        except Exception as e:
            last_err = str(e)
        if attempt < max_attempts - 1:
            time.sleep(delay * (attempt + 1))
    return best_user, last_err


def get_balance_and_bank(session, token, system_key, user_obj, step_timeout=CHECK_BALANCE_STEP_TIMEOUT, default_balance="0", attempts=1):
    balance_str = None

    # Try to get balance from user object first
    try:
        if isinstance(user_obj, dict):
            if system_key == "tf":
                bal = (user_obj.get("paymentMissionSpam") or {}).get("balance")
                if bal is not None:
                    balance_str = format_currency(bal)
            elif system_key == "tf-team":
                bal = (user_obj.get("paymentMissionSpamTeam") or {}).get("balance")
                if bal is not None:
                    balance_str = format_currency(bal)
    except Exception:
        pass

    # If balance not found in user object, try API endpoints
    if balance_str is None:
        config = SYSTEMS[system_key]
        base_headers = {
            "accept": "application/json, text/plain, */*",
            "authorization": f"Bearer {token}",
            "origin": config["origin"],
            "referer": config["referer"],
        }
        api_keys_balance = list(dict.fromkeys([
            "",
            config.get("api_key"),
        ]))
        api_keys_balance = [k for k in api_keys_balance if k]

        balance_candidates = [
            "/api/v1/payment-mission-spam/paid",
        ]
        if system_key == "tf-team":
            balance_candidates = [
                "/api/v1/payment-mission-spam-team/paid",
                "/api/v1/payment-mission-spam/paid",
            ]

        max_attempts = max(1, int(attempts or 1))
        for attempt in range(max_attempts):
            found = False
            for path in balance_candidates:
                url = build_ep(system_key, path)
                for api_key in api_keys_balance:
                    headers = dict(base_headers)
                    headers["api_key"] = api_key
                    try:
                        r = session.get(url, headers=headers, timeout=step_timeout, verify=False)
                        if r.status_code in (401, 403, 404):
                            continue
                        j = r.json()

                        if isinstance(j, dict):
                            status_ok = j.get("status") in (1, True)
                            data = j.get("data", j)
                            if isinstance(data, dict):
                                for key in ["totalAmountCanWithdraw", "balance", "available", "amount", "wallet"]:
                                    if key in data:
                                        if isinstance(data[key], (int, float)):
                                            balance_str = format_currency(data[key])
                                            found = True
                                            break
                                        elif data[key] is None and status_ok:
                                            balance_str = "0"
                                            found = True
                                            break
                                if not found and status_ok and not data:
                                    balance_str = "0"
                                    found = True
                                if found:
                                    break
                            elif isinstance(data, (int, float)):
                                balance_str = format_currency(data)
                                found = True
                                break
                            elif data is None and status_ok:
                                balance_str = "0"
                                found = True
                                break

                        if balance_str is not None:
                            found = True
                            break
                    except Exception:
                        continue
                if found:
                    break
            if balance_str is not None:
                break
            if attempt < max_attempts - 1:
                time.sleep(0.35 * (attempt + 1))

        if balance_str is None:
            balance_str = default_balance

    bank_found = extract_bank_fields_from_user(user_obj if isinstance(user_obj, dict) else {})

    return balance_str, bank_found

def get_pending_amount(session, token, system_key, step_timeout=CHECK_BALANCE_STEP_TIMEOUT):
    cfg = SYSTEMS[system_key]
    base_headers = {
        "accept": "application/json, text/plain, */*",
        "authorization": f"Bearer {token}",
        "origin": cfg["origin"],
        "referer": cfg["referer"],
    }

    if system_key == "tf":
        attempts_list = [
            ("/api/v1/payment-mission-spam/pending", ""),
            ("/api/v1/payment-mission-spam/pending", cfg.get("api_key")),
            ("/api/v1/payment-mission-spam/pendingPayment", cfg.get("api_key_pending") or ""),
            ("/api/v1/payment-mission-pr/pending", cfg.get("api_key_pending") or ""),
        ]
    elif system_key == "tf-team":
        attempts_list = [
            ("/api/v1/payment-mission-spam-team/pending", ""),
            ("/api/v1/payment-mission-spam-team/pending", cfg.get("api_key")),
            ("/api/v1/payment-mission-spam-team/pendingPayment", cfg.get("api_key_pending") or ""),
            ("/api/v1/payment-mission-spam/pending", ""),
        ]
    else:
        attempts_list = []

    seen_pairs = set()
    last_err = None
    for path, api_key in attempts_list:
        if not api_key or (path, api_key) in seen_pairs:
            continue
        seen_pairs.add((path, api_key))
        headers = dict(base_headers)
        headers["api_key"] = api_key
        url = f"{cfg['api']}{path}"
        try:
            resp = session.get(url, headers=headers, timeout=step_timeout, verify=False)
            if resp.status_code in (401, 403, 404):
                last_err = f"HTTP {resp.status_code} với api_key {api_key[:6]}..."
                continue
            j = resp.json()
            if isinstance(j, dict) and j.get("status") in (1, True) and "data" in j:
                data_val = j.get("data")
                if isinstance(data_val, (int, float)):
                    return int(data_val), path, None
                if isinstance(data_val, dict):
                    for k in ("amount", "total", "pending", "value", "pendingAmount", "totalAmount", "totalAmountCanWithdraw"):
                        if k in data_val:
                            if isinstance(data_val[k], (int, float)):
                                return int(data_val[k]), path, None
                            if data_val[k] is None:
                                return 0, path, None
                    if not data_val:
                        return 0, path, None
                if data_val in (0, None):
                    return 0, path, None
            if isinstance(j, (int, float)):
                return int(j), path, None
            # Một số API trả {data: 0} với status !=1
            if isinstance(j, dict) and "data" in j and isinstance(j.get("data"), (int, float)):
                return int(j.get("data")), path, None
        except Exception as e:
            last_err = str(e)

    return None, None, last_err


def get_withdraw_history_datetime(item):
    if not isinstance(item, dict):
        return None

    for key in ("createdAt", "created_at", "created", "updatedAt", "approvedAt"):
        value = item.get(key)
        if not value:
            continue
        try:
            dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            return dt
        except Exception:
            pass

    oid = str(item.get("_id", ""))
    if len(oid) >= 8:
        try:
            return datetime.fromtimestamp(int(oid[:8], 16), tz=timezone.utc)
        except Exception:
            return None
    return None


def format_withdraw_history_date(item):
    dt = get_withdraw_history_datetime(item)
    if not dt:
        return "-"
    vn_time = dt.astimezone(timezone(timedelta(hours=7)))
    return vn_time.strftime("%H:%M %d-%m-%Y")


def format_withdraw_history_amount(value):
    try:
        return f"{int(float(value)):,}".replace(",", ".")
    except Exception:
        return str(value or "0")


def format_withdraw_history_status(value):
    raw = value
    if isinstance(raw, bool):
        raw = 1 if raw else 0
    else:
        try:
            raw = int(str(raw).strip())
        except Exception:
            raw = str(raw or "").strip().lower()

    if raw in (0, "pending", "waiting", "wait", "new"):
        return "Chờ duyệt", "text-yellow-500"
    if raw in (1, "approved", "success", "paid", "done"):
        return "Đã duyệt", "text-green-500"
    if raw in (2, "rejected", "reject", "failed", "fail", "cancelled", "canceled"):
        return "Từ chối", "text-red-500"
    return str(value if value is not None else "Đang cập nhật"), "text-slate-500"


def get_withdraw_history(session, token, system_key, limit=10, step_timeout=CHECK_BALANCE_STEP_TIMEOUT):
    if not token or system_key not in SYSTEMS:
        return [], "Thiếu token hoặc hệ thống không hợp lệ"

    cfg = SYSTEMS[system_key]
    headers = {
        "accept": "application/json, text/plain, */*",
        "api_key": cfg.get("api_key_history") or cfg.get("api_key_pending") or cfg.get("api_key_withdraw") or cfg["api_key"],
        "authorization": f"Bearer {token}",
        "origin": cfg["origin"],
        "referer": cfg["referer"],
        "user-agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/147.0.0.0 Safari/537.36",
    }
    url = build_ep(system_key, "/api/v1/payment-mission-spam/history")

    def pick_results(payload):
        if isinstance(payload, list):
            return payload
        if not isinstance(payload, dict):
            return []

        for key in ("results", "docs", "items", "history", "rows", "records", "data"):
            value = payload.get(key)
            if isinstance(value, list):
                return value
            if isinstance(value, dict):
                nested = pick_results(value)
                if nested:
                    return nested

        for value in payload.values():
            if isinstance(value, list) and value and isinstance(value[0], dict):
                return value
            if isinstance(value, dict):
                nested = pick_results(value)
                if nested:
                    return nested
        return []

    try:
        resp = session.get(url, headers=headers, timeout=step_timeout, verify=False)
        try:
            data_json = resp.json()
        except Exception:
            return [], f"Lịch sử rút không phải JSON: HTTP {resp.status_code}"

        if resp.status_code in (401, 403):
            return [], "AUTH_EXPIRED"
        if resp.status_code != 200:
            msg = data_json.get("message") if isinstance(data_json, dict) else ""
            return [], msg or f"HTTP {resp.status_code}"

        results = pick_results(data_json)
        if not isinstance(results, list):
            return [], "Dữ liệu lịch sử rút không hợp lệ"

        sorted_results = sorted(
            [item for item in results if isinstance(item, dict)],
            key=lambda item: (get_withdraw_history_datetime(item) or datetime.fromtimestamp(0, tz=timezone.utc)).timestamp(),
            reverse=True,
        )[:limit]

        rows = []
        for item in sorted_results:
            status_text, status_class = format_withdraw_history_status(
                item.get("status") if item.get("status") is not None else item.get("statusApproved")
            )
            rows.append({
                "id": str(item.get("_id", "")),
                "amount": format_withdraw_history_amount(item.get("amount") or item.get("totalAmount") or item.get("actualAmount") or 0),
                "date": format_withdraw_history_date(item),
                "status": status_text,
                "status_class": status_class,
                "action": "Đang cập nhật",
            })

        if rows:
            return rows, None

        message = data_json.get("message") if isinstance(data_json, dict) else None
        return [], message or "Không có lịch sử rút tiền"
    except Exception as e:
        return [], str(e)


def call_results(authorization, worker_id, system_key, session=None, retries=1, timeout=8, return_loaded=False, expect_non_empty=False):
    cfg = SYSTEMS[system_key]
    url, params = build_link_endpoint_and_params(system_key, worker_id)
    headers = {
        "Authorization": f"Bearer {authorization}",
        "api_key": cfg["api_key"],
        "Accept": "application/json, text/plain, */*",
        "Origin": cfg["origin"],
        "Referer": cfg["referer"],
    }

    http_client = session if session is not None else requests
    max_tries = max(1, int(retries or 1))

    for attempt in range(max_tries):
        try:
            resp = http_client.get(url, params=params, headers=headers, timeout=timeout, verify=False)
            resp.raise_for_status()
            data = resp.json()
            if not isinstance(data, dict) or data.get("status") in (0, False):
                raise ValueError("Upstream returned unsuccessful status")
            data_obj = data.get("data") if isinstance(data.get("data"), dict) else {}
            results = (
                data_obj.get("results")
                if isinstance(data_obj.get("results"), list)
                else data.get("results")
                if isinstance(data.get("results"), list)
                else data_obj.get("docs")
                if isinstance(data_obj.get("docs"), list)
                else data.get("docs")
                if isinstance(data.get("docs"), list)
                else None
            )
            if results is None:
                raise ValueError("Missing results list in response")
            reported_total = int(data_obj.get("totalResults") or data_obj.get("total") or 0)
            if len(results) == 0 and (expect_non_empty or reported_total > 0):
                raise ValueError("Empty results list despite non-empty mission")
            success = 0
            failure = 0
            pending = 0
            for i in results:
                if not isinstance(i, dict):
                    continue
                result_text = str(
                    i.get("reason") or i.get("title") or i.get("message") or i.get("error") or i.get("status") or ""
                ).lower()
                if "tìm thấy domain trong comment trên facebook" in result_text:
                    success += 1
                elif "không tìm thấy link trong comment trên facebook" in result_text or "không tìm thấy link" in result_text:
                    failure += 1
                else:
                    pending += 1
            total = len(results)
            if return_loaded:
                return success, failure, pending, total, True
            return success, failure, pending, total
        except Exception:
            if attempt < max_tries - 1:
                time.sleep(0.25)
    if return_loaded:
        return 0, 0, 0, 0, False
    return 0, 0, 0, 0

_MISSION_URL_CACHE = {}
_MISSION_URL_CACHE_LOCK = threading.Lock()
_BY_USER_CACHE = {}
_BY_USER_CACHE_LOCK = threading.Lock()
_BY_USER_CACHE_TTL = 15.0


def get_mission_url(mission):
    """Lấy URL nhiệm vụ từ log worker hoặc mission gốc mà API trả về."""
    if not isinstance(mission, dict):
        return ""
    sources = [mission]
    for key in ("missionspam", "missionspamDetail", "missionSpam", "mission_spam", "mission", "missionId", "mission_id", "missionWorkerSpam", "workerSpam"):
        nested = mission.get(key)
        if isinstance(nested, dict):
            sources.append(nested)
    for source in sources:
        for key in ("url", "link", "linkUrl", "link_url", "domain", "website", "targetUrl", "target"):
            value = source.get(key)
            if isinstance(value, dict):
                value = value.get("url") or value.get("link") or value.get("domain") or ""
            value = str(value or "").strip()
            if not value:
                continue
            if value.startswith(("http://", "https://")):
                return value
            if "." in value and " " not in value:
                return "https://" + value.lstrip("/")
    return ""


def get_mission_ref_id(mission):
    if not isinstance(mission, dict):
        return ""
    for key in ("missionId", "mission_id", "missionspam", "missionspamDetail", "missionSpam", "mission"):
        value = mission.get(key)
        if isinstance(value, dict):
            value = value.get("_id") or value.get("id")
        value = str(value or "").strip()
        if value and value not in ("None", "null"):
            return value
    return ""


def _missions_list_from_payload(payload):
    if isinstance(payload, list):
        return payload
    if not isinstance(payload, dict):
        return []
    data = payload.get("data")
    if isinstance(data, list):
        return data
    if isinstance(data, dict):
        for key in ("results", "docs", "data", "missions"):
            if isinstance(data.get(key), list):
                return data[key]
    for key in ("results", "docs", "missions"):
        if isinstance(payload.get(key), list):
            return payload[key]
    return []


def _index_mission_urls(missions, urls):
    new_cached = {}
    for mission in missions:
        if not isinstance(mission, dict):
            continue
        url = get_mission_url(mission)
        if not url:
            continue
        worker = mission.get("missionWorkerSpam") or mission.get("workerSpam")
        ids = [
            str(mission.get("_id") or "").strip(),
            str(mission.get("id") or "").strip(),
            get_mission_ref_id(mission),
        ]
        if isinstance(worker, dict):
            ids.append(str(worker.get("_id") or "").strip())
            ids.append(str(worker.get("id") or "").strip())
            ids.append(get_mission_ref_id(worker))
        for key in ids:
            if key:
                urls[key] = url
                new_cached[key] = url
    if new_cached:
        with _MISSION_URL_CACHE_LOCK:
            if len(_MISSION_URL_CACHE) > 5000:
                _MISSION_URL_CACHE.clear()
            _MISSION_URL_CACHE.update(new_cached)


def _fetch_by_user_cached(session, token, system_key, timeout=6):
    cache_key = (system_key, str(token or "")[-32:])
    now = time.time()
    with _BY_USER_CACHE_LOCK:
        entry = _BY_USER_CACHE.get(cache_key)
        if entry and (now - entry[0]) < _BY_USER_CACHE_TTL:
            return entry[1], entry[2]

    config = SYSTEMS[system_key]
    headers = {
        "accept": "application/json, text/plain, */*",
        "api_key": config["api_key"],
        "authorization": f"Bearer {token}",
        "origin": config["origin"],
        "referer": config["referer"],
    }
    resp = session.get(
        build_ep(system_key, "/api/v1/mission-spam/by-user"),
        headers=headers,
        timeout=timeout,
        verify=False,
    )
    if resp.status_code in (401, 403):
        return None, "AUTH_EXPIRED"
    data = resp.json()
    temp_urls = {}
    _index_mission_urls(_missions_list_from_payload(data), temp_urls)
    with _BY_USER_CACHE_LOCK:
        if len(_BY_USER_CACHE) > 500:
            _BY_USER_CACHE.clear()
        _BY_USER_CACHE[cache_key] = (now, data, None)
    return data, None


def get_mission_urls_by_worker(session, token, system_key, needed_ids=None):
    """Map worker/mission ID sang URL từ cache, by-user và danh sách mission-spam."""
    urls = {}
    with _MISSION_URL_CACHE_LOCK:
        if _MISSION_URL_CACHE:
            urls.update(_MISSION_URL_CACHE)

    if needed_ids and all(nid in urls for nid in needed_ids if nid):
        return urls

    try:
        data, _ = _fetch_by_user_cached(session, token, system_key, timeout=6)
        if data is not None:
            _index_mission_urls(_missions_list_from_payload(data), urls)
    except Exception:
        pass

    if needed_ids and all(nid in urls for nid in needed_ids if nid):
        return urls

    config = SYSTEMS[system_key]
    headers = {
        "accept": "application/json, text/plain, */*",
        "api_key": config["api_key"],
        "authorization": f"Bearer {token}",
        "origin": config["origin"],
        "referer": config["referer"],
    }
    try:
        response = session.get(
            build_ep(system_key, "/api/v1/mission-spam?limit=500"),
            headers=headers,
            timeout=6,
            verify=False,
        )
        _index_mission_urls(_missions_list_from_payload(response.json()), urls)
    except Exception:
        pass
    return urls


def fetch_mission_urls_by_ids(session, token, system_key, mission_ids):
    """GET từng mission-spam/{id} cho các worker cũ không còn trong by-user."""
    urls = {}
    ids = []
    seen = set()
    with _MISSION_URL_CACHE_LOCK:
        for mid in mission_ids:
            value = str(mid or "").strip()
            if not value or value in seen:
                continue
            seen.add(value)
            if value in _MISSION_URL_CACHE:
                urls[value] = _MISSION_URL_CACHE[value]
            else:
                ids.append(value)
    if not ids:
        return urls

    config = SYSTEMS[system_key]
    headers = {
        "accept": "application/json, text/plain, */*",
        "api_key": config["api_key"],
        "authorization": f"Bearer {token}",
        "origin": config["origin"],
        "referer": config["referer"],
    }
    target_ids = ids[:8]

    def _fetch_one_id(mid):
        for path in (
            f"/api/v1/mission-spam/{mid}",
            f"/api/v1/worker-spam/{mid}",
        ):
            try:
                response = session.get(
                    build_ep(system_key, path),
                    headers=headers,
                    timeout=5,
                    verify=False,
                )
                if response.status_code in (401, 403, 404):
                    continue
                payload = response.json()
                obj = payload.get("data") if isinstance(payload, dict) else payload
                if isinstance(obj, dict):
                    url = get_mission_url(obj)
                    if url:
                        return mid, url
                for item in _missions_list_from_payload(payload):
                    url = get_mission_url(item)
                    if url:
                        return mid, url
            except Exception:
                continue
        return mid, ""

    new_cached = {}
    with concurrent.futures.ThreadPoolExecutor(max_workers=min(4, len(target_ids))) as ex:
        for mid, found_url in ex.map(_fetch_one_id, target_ids):
            if found_url:
                urls[mid] = found_url
                new_cached[mid] = found_url
    if new_cached:
        with _MISSION_URL_CACHE_LOCK:
            _MISSION_URL_CACHE.update(new_cached)
    return urls


def get_missions(
    session,
    token,
    user_id,
    system_key,
    limit_missions=LIMIT_MISSIONS,
    step_timeout=CHECK_BALANCE_STEP_TIMEOUT,
    stats_budget_sec=20,
    max_age_days=None,
    skip_url_lookup=False,
):
    if not limit_missions or int(limit_missions) <= 0:
        return [], None
    config = SYSTEMS[system_key]
    headers = {
        "accept": "application/json, text/plain, */*",
        "api_key": config["api_key"],
        "authorization": f"Bearer {token}",
        "origin": config["origin"],
        "referer": config["referer"],
    }
    auth_expired = False

    mission_candidates = [
        f"/api/v1/log-point-mission-spam?user={user_id}&limit={limit_missions}",
        f"/api/v1/mission-spam?user={user_id}&limit={limit_missions}",
    ]

    if system_key == "tf-team":
        mission_candidates = [
            f"/api/v1/log-point-mission-spam-team?user={user_id}&limit={limit_missions}",
            f"/api/v1/log-point-mission-spam?user={user_id}&limit={limit_missions}",
            f"/api/v1/mission-spam-team?user={user_id}&limit={limit_missions}",
        ]

    missions = None
    last_err = None
    got_valid_response = False
    has_data = False
    list_timeout = max(int(step_timeout or 6), 12)
    for path in mission_candidates:
        url = build_ep(system_key, path)
        for attempt in range(2):
            try:
                resp = session.get(url, headers=headers, timeout=list_timeout, verify=False)
                if resp.status_code in (401, 403):
                    auth_expired = True
                if resp.status_code == 404:
                    break
                body = (resp.text or "").strip()
                if not body:
                    last_err = f"HTTP {resp.status_code} body rỗng"
                    if attempt == 0:
                        time.sleep(0.3)
                        continue
                    break
                try:
                    data = resp.json()
                except Exception as je:
                    last_err = str(je) or "JSON parse error"
                    if attempt == 0:
                        time.sleep(0.3)
                        continue
                    break
                if isinstance(data, dict):
                    err_code = str((data.get("error") or {}).get("code", ""))
                    err_msg = str((data.get("error") or {}).get("message", "")).lower()
                    top_msg = str(data.get("message", "")).lower()
                    if err_code in ("401", "403", "102", "190") or "token" in err_msg or "token" in top_msg:
                        auth_expired = True
                # Extract list strictly — không dùng `or []` để phân biệt rỗng vs thiếu field
                candidate = None
                if isinstance(data.get("results"), list):
                    candidate = data.get("results")
                elif isinstance(data.get("data"), list):
                    candidate = data.get("data")
                elif isinstance(data.get("data"), dict):
                    nested = data.get("data")
                    if isinstance(nested.get("results"), list):
                        candidate = nested.get("results")
                    elif isinstance(nested.get("docs"), list):
                        candidate = nested.get("docs")
                    elif isinstance(nested.get("data"), list):
                        candidate = nested.get("data")
                if candidate is None:
                    # JSON hợp lệ nhưng không có field list -> thử endpoint khác
                    got_valid_response = True
                    if missions is None:
                        missions = []
                    break
                got_valid_response = True
                missions = candidate
                if missions:
                    has_data = True
                    break
                break
            except Exception as e:
                last_err = str(e)
                if attempt == 0:
                    if traffic_is_proxy_connect_error(e):
                        try:
                            session.close()
                        except Exception:
                            pass
                        cur_http_proxy = str((session.proxies or {}).get("http") or "").lower()
                        if "socksnode" in cur_http_proxy:
                            session.proxies.update(
                                build_socknode_proxies(session_id=_socknode_session_id(str(user_id or ""), salt="retry"))
                            )
                    time.sleep(0.3)
                    continue
                break
        if has_data or (got_valid_response and missions is not None):
            break

    if auth_expired and not has_data:
        return [], "AUTH_EXPIRED"
    if not got_valid_response:
        return [], f"Không có nhiệm vụ nào! ({last_err})"
    if missions is None:
        missions = []
    if not missions:
        # API trả JSON hợp lệ nhưng danh sách rỗng -> tài khoản thực sự không có nhiệm vụ
        return [], None

    missions_sorted = sorted(
        missions,
        key=lambda ms: ms.get("createdAt") or "",
        reverse=True
    )

    rows = []
    sliced = missions_sorted[:limit_missions]
    if max_age_days is not None:
        max_age_sec = float(max_age_days) * 86400.0
        now_utc = datetime.now(timezone.utc)
        filtered_sliced = []
        for ms in sliced:
            created_at = ms.get("createdAt")
            if not created_at:
                continue
            try:
                dt = datetime.fromisoformat(str(created_at).replace("Z", "+00:00"))
                if (now_utc - dt).total_seconds() <= max_age_sec:
                    filtered_sliced.append(ms)
            except Exception:
                continue
        sliced = filtered_sliced
        if not sliced:
            return [], None

    _index_mission_urls(sliced, {})
    worker_urls = {}
    needed_ids = []
    if not skip_url_lookup:
        for ms in sliced:
            if not get_mission_url(ms):
                wid = str(ms.get("_id", "")).strip()
                mref = get_mission_ref_id(ms)
                if wid:
                    needed_ids.append(wid)
                if mref:
                    needed_ids.append(mref)

    if needed_ids and not skip_url_lookup:
        worker_urls = get_mission_urls_by_worker(session, token, system_key, needed_ids=needed_ids)
        missing_ids = []
        for ms in sliced:
            wid = str(ms.get("_id", ""))
            mission_ref = get_mission_ref_id(ms)
            if get_mission_url(ms) or worker_urls.get(wid) or worker_urls.get(mission_ref):
                continue
            if mission_ref:
                missing_ids.append(mission_ref)
            elif wid:
                missing_ids.append(wid)
        if missing_ids:
            worker_urls.update(fetch_mission_urls_by_ids(session, token, system_key, missing_ids))

    stats_deadline = time.time() + max(6, int(stats_budget_sec or 0))
    result_timeout = min(8, max(5, int(step_timeout or 8)))

    from requests.adapters import HTTPAdapter
    stats_session = requests.Session()
    stats_session.trust_env = False
    adapter = HTTPAdapter(pool_connections=32, pool_maxsize=32)
    stats_session.mount("https://", adapter)
    stats_session.mount("http://", adapter)

    def build_row(ms):
        wid = str(ms.get("_id", ""))
        mission_ref = get_mission_ref_id(ms)
        created_at = ms.get("createdAt")
        age_hours = None
        if created_at:
            try:
                dt = datetime.fromisoformat(created_at.replace("Z", "+00:00"))
                delta = datetime.now(timezone.utc) - dt
                age_hours = round(max(0.0, delta.total_seconds()) / 3600.0, 2)
                diff_str = f"{int(delta.total_seconds() // 3600)}h{int((delta.total_seconds() % 3600) // 60):02d}m"
            except Exception:
                diff_str = "?"
        else:
            diff_str = "?"
        if time.time() >= stats_deadline:
            ok, failed, wait, total, stats_loaded = (0, 0, 0, 0, False)
        else:
            try:
                ok, failed, wait, total, stats_loaded = call_results(
                    token, wid, system_key, session=stats_session, retries=2 if skip_url_lookup else 1, timeout=result_timeout,
                    return_loaded=True, expect_non_empty=False
                )
            except Exception:
                ok, failed, wait, total, stats_loaded = (0, 0, 0, 0, False)
        return {
            "id": wid,
            "url": get_mission_url(ms) or worker_urls.get(wid, "") or worker_urls.get(mission_ref, ""),
            "ok": str(ok), "fail": str(failed), "failed": str(failed), "wait": str(wait),
            "total": str(total), "stats_loaded": bool(stats_loaded), "time": diff_str,
            "age_hours": age_hours,
        }

    try:
        with concurrent.futures.ThreadPoolExecutor(max_workers=min(20, max(1, len(sliced)))) as executor:
            rows = list(executor.map(build_row, sliced))
    finally:
        try:
            stats_session.close()
        except Exception:
            pass
    return rows, None


def get_mission_count(session, token, system_key, step_timeout=5):
    """Lấy tổng số nhiệm vụ. Ưu tiên cache by-user và api_key chính để phản hồi tức thì."""
    config = SYSTEMS[system_key]

    def _pick_count(obj):
        if isinstance(obj, list):
            return len(obj), True
        if not isinstance(obj, dict):
            return None, False
        for k in ("totalResults", "total", "count", "totalCount", "totalDocs"):
            v = obj.get(k)
            if isinstance(v, (int, float)):
                return int(v), True
        for k in ("results", "docs", "data", "items", "missions"):
            v = obj.get(k)
            if isinstance(v, list):
                total_v = None
                if isinstance(obj.get("totalResults"), (int, float)):
                    total_v = int(obj.get("totalResults"))
                elif isinstance(obj.get("total"), (int, float)):
                    total_v = int(obj.get("total"))
                if total_v is not None:
                    return total_v, True
                return len(v), True
            if isinstance(v, dict):
                c, ok = _pick_count(v)
                if ok:
                    return c, True
        for v in obj.values():
            if isinstance(v, list):
                return len(v), True
            if isinstance(v, dict):
                c, ok = _pick_count(v)
                if ok:
                    return c, True
        return None, False

    try:
        by_user_data, by_user_err = _fetch_by_user_cached(session, token, system_key, timeout=step_timeout)
        if by_user_err == "AUTH_EXPIRED":
            return None, "AUTH_EXPIRED"
        if by_user_data is not None:
            cnt, ok = _pick_count(by_user_data)
            if ok:
                return cnt, None
    except Exception:
        pass

    base_headers = {
        "accept": "application/json, text/plain, */*",
        "authorization": f"Bearer {token}",
        "origin": config["origin"],
        "referer": config["referer"],
    }
    api_keys_to_try = list(dict.fromkeys([
        config.get("api_key"),
        "",
    ]))
    api_keys_to_try = [k for k in api_keys_to_try if k]
    paths = [
        "/api/v1/log-point-mission-spam?limit=1",
        "/api/v1/mission-spam?limit=1",
    ]
    last_err = None
    for api_key in api_keys_to_try:
        headers = dict(base_headers)
        headers["api_key"] = api_key
        for path in paths:
            url = build_ep(system_key, path)
            try:
                resp = session.get(url, headers=headers, timeout=step_timeout, verify=False)
                if resp.status_code in (401, 403):
                    last_err = "AUTH_EXPIRED"
                    continue
                try:
                    data = resp.json()
                except Exception as je:
                    last_err = str(je)
                    continue
                cnt, ok = _pick_count(data)
                if ok:
                    return cnt, None
                last_err = f"không nhận diện cấu trúc {path}: {str(data)[:180]}"
            except Exception as e:
                last_err = str(e)
    if last_err == "AUTH_EXPIRED":
        return None, "AUTH_EXPIRED"
    if last_err:
        # không ép 0 để frontend biết mà giữ lại giá trị cũ thay vì chốt 0 sai
        return None, last_err
    return 0, None

# ================== ADMIN LOGIN ROUTES ==================

@app.route('/')
def root():
    if _get_current_admin(request):
        return redirect(url_for('page'))
    return redirect(url_for('admin_login'))

@app.route('/login', methods=['GET', 'POST'])
def admin_login():
    if request.method == 'GET':
        if _get_current_admin(request):
            return redirect(url_for('page'))
        return render_template('login.html', error='')

    username = str(request.form.get('username', '')).strip()
    password = str(request.form.get('password', '') or '')
    remember = bool(request.form.get('remember'))
    user = get_admin_user(username)

    if not user or not check_password_hash(user.get('passwordHash', ''), password):
        return render_template('login.html', error='Sai tài khoản hoặc mật khẩu')

    status = str(user.get('status') or 'active').strip().lower()
    if status == 'pending':
        return render_template('login.html', error='Tài khoản của bạn đang chờ admin duyệt.')
    if status == 'locked':
        return render_template('login.html', error='Tài khoản đã bị khóa.')
    if status != 'active':
        return render_template('login.html', error='Tài khoản không hợp lệ.')

    token = uuid.uuid4().hex
    now = time.time()
    timeout = ADMIN_REMEMBER_TIMEOUT if remember else ADMIN_SESSION_TIMEOUT
    _set_admin_session(token, {
        "username": user.get('username'),
        "login_time": now,
        "expires_at": now + timeout,
    })

    resp = redirect(request.args.get('next') or url_for('page'))
    resp.set_cookie(
        ADMIN_SESSION_COOKIE_NAME,
        token,
        max_age=timeout if remember else None,
        httponly=True,
        samesite='Lax',
    )
    return resp

@app.route('/logout')
def admin_logout():
    token = request.cookies.get(ADMIN_SESSION_COOKIE_NAME)
    if token:
        _remove_admin_session(token)
    resp = redirect(url_for('admin_login'))
    resp.delete_cookie(ADMIN_SESSION_COOKIE_NAME)
    return resp

@app.route('/api/admin-check', methods=['GET'])
def admin_check():
    user = _get_current_admin(request)
    return jsonify({"logged_in": bool(user), "user": user})

@app.route('/api/admin-users', methods=['GET'])
@admin_role_required
def admin_users_list():
    users = load_admin_users()
    rows = [_public_admin_user(user) for user in users.values()]
    rows.sort(key=lambda item: (item.get('createdAt') or '', item.get('username') or ''))
    return jsonify({"success": True, "users": rows})

@app.route('/api/admin-users', methods=['POST'])
@admin_role_required
def admin_users_create():
    current_user = _get_current_admin(request)
    data = request.json or {}
    username = str(data.get('username', '')).strip()
    password = str(data.get('password', '') or '')
    role = str(data.get('role', 'USER') or 'USER').strip().upper()
    status = str(data.get('status', 'active') or 'active').strip().lower()
    permissions = data.get('permissions')

    if not username:
        return jsonify({"success": False, "error": "Username không được trống"}), 400
    if len(password) < 3:
        return jsonify({"success": False, "error": "Password tối thiểu 3 ký tự"}), 400
    if role not in ('ADMIN', 'USER'):
        return jsonify({"success": False, "error": "Role không hợp lệ"}), 400
    if status not in ('active', 'locked', 'pending'):
        return jsonify({"success": False, "error": "Trạng thái không hợp lệ"}), 400

    with ADMIN_USER_LOCK:
        users = _load_admin_users_unlocked()
        key = _normalize_admin_username(username)
        if key in users:
            return jsonify({"success": False, "error": "Username đã tồn tại"}), 400
        new_user = {
            "username": username,
            "passwordHash": generate_password_hash(password),
            "role": role,
            "status": status,
            "createdAt": _admin_now_iso(),
            "createdBy": current_user.get('username', 'system'),
        }
        if permissions and isinstance(permissions, dict):
            new_user["permissions"] = permissions
        elif role == 'USER':
            new_user["permissions"] = get_default_user_permissions()
        users[key] = new_user
        _save_admin_users_unlocked(users)

    return jsonify({"success": True, "message": "Đã tạo tài khoản"})

@app.route('/api/admin-users/<username>/reset-password', methods=['POST'])
@admin_role_required
def admin_users_reset_password(username):
    data = request.json or {}
    password = str(data.get('password', '') or '')
    if len(password) < 3:
        return jsonify({"success": False, "error": "Password tối thiểu 3 ký tự"}), 400

    with ADMIN_USER_LOCK:
        users = _load_admin_users_unlocked()
        key = _normalize_admin_username(username)
        if key not in users:
            return jsonify({"success": False, "error": "Không tìm thấy tài khoản"}), 404
        users[key]['passwordHash'] = generate_password_hash(password)
        _save_admin_users_unlocked(users)

    return jsonify({"success": True, "message": "Đã đặt lại mật khẩu"})

@app.route('/api/admin-users/<username>/toggle-lock', methods=['POST'])
@admin_role_required
def admin_users_toggle_lock(username):
    current_user = _get_current_admin(request)
    key = _normalize_admin_username(username)
    current_key = _normalize_admin_username(current_user.get('username'))
    default_key = _normalize_admin_username(ADMIN_DEFAULT_USERNAME)

    if key == current_key:
        return jsonify({"success": False, "error": "Không được tự khóa chính mình"}), 400
    if key == default_key:
        return jsonify({"success": False, "error": "Không được khóa admin mặc định"}), 400

    with ADMIN_USER_LOCK:
        users = _load_admin_users_unlocked()
        if key not in users:
            return jsonify({"success": False, "error": "Không tìm thấy tài khoản"}), 404
        current_status = str(users[key].get('status') or 'active').lower()
        users[key]['status'] = 'locked' if current_status == 'active' else 'active'
        _save_admin_users_unlocked(users)
        status = users[key]['status']

    return jsonify({"success": True, "message": "Đã cập nhật trạng thái", "status": status})

@app.route('/api/admin-users/<username>', methods=['DELETE'])
@admin_role_required
def admin_users_delete(username):
    current_user = _get_current_admin(request)
    key = _normalize_admin_username(username)
    current_key = _normalize_admin_username(current_user.get('username'))
    default_key = _normalize_admin_username(ADMIN_DEFAULT_USERNAME)

    if key == default_key:
        return jsonify({"success": False, "error": "Không được xóa admin mặc định"}), 400
    if key == current_key:
        return jsonify({"success": False, "error": "Không được xóa chính mình"}), 400

    with ADMIN_USER_LOCK:
        users = _load_admin_users_unlocked()
        if key not in users:
            return jsonify({"success": False, "error": "Không tìm thấy tài khoản"}), 404
        users.pop(key, None)
        _save_admin_users_unlocked(users)

    return jsonify({"success": True, "message": "Đã xóa tài khoản"})

@app.route('/api/admin-users/<username>/permissions', methods=['GET'])
@admin_role_required
def admin_users_get_permissions(username):
    key = _normalize_admin_username(username)
    users = load_admin_users()
    if key not in users:
        return jsonify({"success": False, "error": "Không tìm thấy tài khoản"}), 404
    user = users[key]
    return jsonify({"success": True, "permissions": user.get("permissions", {})})

@app.route('/api/admin-users/<username>/permissions', methods=['PUT'])
@admin_role_required
def admin_users_update_permissions(username):
    current_user = _get_current_admin(request)
    data = request.json or {}
    permissions = data.get("permissions")

    key = _normalize_admin_username(username)
    default_key = _normalize_admin_username(ADMIN_DEFAULT_USERNAME)

    if key == default_key and _normalize_admin_username(current_user.get('username')) != default_key:
        return jsonify({"success": False, "error": "Không có quyền sửa quyền admin mặc định"}), 403

    if not isinstance(permissions, dict):
        return jsonify({"success": False, "error": "Permissions phải là object"}), 400

    with ADMIN_USER_LOCK:
        users = _load_admin_users_unlocked()
        if key not in users:
            return jsonify({"success": False, "error": "Không tìm thấy tài khoản"}), 404
        users[key]["permissions"] = permissions
        _save_admin_users_unlocked(users)

    return jsonify({"success": True, "message": "Đã cập nhật quyền"})


@app.route('/api/admin-users/default-permissions', methods=['GET'])
@admin_role_required
def admin_users_get_default_permissions():
    perms = _load_default_permissions()
    return jsonify({"success": True, "permissions": perms})


@app.route('/api/admin-users/default-permissions', methods=['PUT'])
@admin_role_required
def admin_users_set_default_permissions():
    data = request.json or {}
    permissions = data.get('permissions')
    if not isinstance(permissions, dict):
        return jsonify({"success": False, "error": "Permissions phải là object"}), 400
    _save_default_permissions(permissions)
    return jsonify({"success": True, "message": "Đã lưu quyền mặc định"})


@app.route('/api/admin/register-settings', methods=['GET'])
@admin_role_required
def admin_get_register_settings():
    return jsonify({"success": True, "settings": _load_register_settings()})


@app.route('/api/admin/register-settings', methods=['PUT'])
@admin_role_required
def admin_set_register_settings():
    data = request.get_json(silent=True) or {}
    settings = {"autoApproveRegister": bool(data.get('autoApproveRegister', False))}
    _save_register_settings(settings)
    return jsonify({"success": True, "settings": settings, "message": "Đã lưu cài đặt đăng ký"})


@app.route('/api/register', methods=['POST'])
def public_register_account():
    data = request.get_json(silent=True) or {}
    username = str(data.get('username', '') or '').strip()
    password = str(data.get('password', '') or '')
    confirm_password = str(data.get('confirmPassword', '') or '')

    if not username or len(username) < 3:
        return jsonify({"success": False, "error": "Tên tài khoản phải có ít nhất 3 ký tự."}), 400
    if not password or len(password) < 3:
        return jsonify({"success": False, "error": "Mật khẩu phải có ít nhất 3 ký tự."}), 400
    if password != confirm_password:
        return jsonify({"success": False, "error": "Mật khẩu nhập lại không khớp."}), 400

    username_key = _normalize_admin_username(username)
    default_admin_key = _normalize_admin_username(ADMIN_DEFAULT_USERNAME)
    settings = _load_register_settings()
    now = _admin_now_iso()
    status = 'active' if settings.get('autoApproveRegister') else 'pending'

    with ADMIN_USER_LOCK:
        users = _load_admin_users_unlocked()
        if username_key in users:
            return jsonify({"success": False, "error": "Tên tài khoản đã tồn tại."}), 400
        if username_key == default_admin_key:
            return jsonify({"success": False, "error": "Tên tài khoản đã tồn tại."}), 400

        users[username_key] = {
            "username": username,
            "passwordHash": generate_password_hash(password),
            "role": "USER",
            "status": status,
            "createdAt": now,
            "createdBy": "self-register",
            "permissions": get_default_user_permissions(),
            "registerSource": "login",
            "approvedBy": "auto" if status == 'active' else None,
            "approvedAt": now if status == 'active' else None,
        }
        _save_admin_users_unlocked(users)

    return jsonify({
        "success": True,
        "status": status,
        "message": "Đăng ký thành công. Bạn có thể đăng nhập ngay." if status == 'active' else "Đăng ký thành công. Tài khoản đang chờ admin duyệt."
    })


@app.route('/api/admin-users/<username>/approve', methods=['POST'])
@admin_role_required
def admin_users_approve(username):
    current_user = _get_current_admin(request)
    key = _normalize_admin_username(username)
    default_key = _normalize_admin_username(ADMIN_DEFAULT_USERNAME)

    if key == default_key:
        return jsonify({"success": False, "error": "Không cần duyệt admin mặc định"}), 400

    with ADMIN_USER_LOCK:
        users = _load_admin_users_unlocked()
        if key not in users:
            return jsonify({"success": False, "error": "Không tìm thấy tài khoản"}), 404
        user = users[key]
        if str(user.get('status') or '').lower() != 'pending':
            return jsonify({"success": False, "error": "Tài khoản này không ở trạng thái chờ duyệt"}), 400
        user['status'] = 'active'
        user['approvedBy'] = current_user.get('username', 'admin')
        user['approvedAt'] = _admin_now_iso()
        user.setdefault('permissions', get_default_user_permissions())
        _save_admin_users_unlocked(users)

    return jsonify({"success": True, "message": "Đã duyệt tài khoản"})


@app.route('/api/user/proxy', methods=['GET'])
@admin_required
def user_proxy_get():
    user = _get_current_admin(request)
    if not user:
        return jsonify({"success": False, "error": "Chưa đăng nhập"}), 401
    username = user.get("username", "")
    key = _normalize_admin_username(username)
    with ADMIN_USER_LOCK:
        users = _load_admin_users_unlocked()
        if key not in users:
            return jsonify({"success": False, "error": "Không tìm thấy tài khoản"}), 404
        user_data = users[key]
    proxy = user_data.get("user_proxy", {})
    return jsonify({"success": True, "proxy": proxy})


@app.route('/api/user/proxy/check-keys', methods=['GET'])
@admin_required
def user_proxy_check_keys():
    keys_raw = request.args.get('keys', '').strip()
    all_keys = [k.strip() for k in keys_raw.splitlines() if k.strip()]

    def generate():
        for idx, k in enumerate(all_keys):
            time.sleep(2)
            result = {"valid": False, "key": k}
            try:
                resp = requests.get(
                    "https://api.kiotproxy.com/api/v1/proxies/current",
                    params={"key": k},
                    timeout=10,
                    verify=False
                )
                d = resp.json()
                if d.get("success"):
                    result["valid"] = True
                elif d.get("error") == "PROXY_NOT_FOUND_BY_KEY":
                    resp2 = requests.get(
                        "https://api.kiotproxy.com/api/v1/proxies/new",
                        params={"key": k, "region": REGION},
                        timeout=10,
                        verify=False
                    )
                    d2 = resp2.json()
                    if d2.get("success"):
                        resp3 = requests.get(
                            "https://api.kiotproxy.com/api/v1/proxies/current",
                            params={"key": k},
                            timeout=10,
                            verify=False
                        )
                        d3 = resp3.json()
                        result["valid"] = d3.get("success", False)
            except Exception:
                pass
            yield f"data: {json.dumps({'type': 'progress', 'idx': idx, 'total': len(all_keys), 'message': f'Đang kiểm tra key {idx+1}/{len(all_keys)}...', 'result': result})}\n\n"
        yield f"data: {json.dumps({'type': 'done', 'total': len(all_keys)})}\n\n"

    return Response(generate(), mimetype='text/event-stream')


@app.route('/api/user/proxy', methods=['PUT'])
@admin_required
def user_proxy_save():
    user = _get_current_admin(request)
    if not user:
        return jsonify({"success": False, "error": "Chưa đăng nhập"}), 401
    data = request.json or {}
    username = user.get("username", "")
    key = _normalize_admin_username(username)
    proxy_raw = str(data.get("proxy_raw", "")).strip()
    change_ip_url = str(data.get("change_ip_url", "")).strip()
    kiot_keys = str(data.get("kiot_keys", "")).strip()

    with ADMIN_USER_LOCK:
        users = _load_admin_users_unlocked()
        if key not in users:
            return jsonify({"success": False, "error": "Không tìm thấy tài khoản"}), 404
        users[key]["user_proxy"] = {
            "proxy_raw": proxy_raw,
            "change_ip_url": change_ip_url,
            "kiot_keys": kiot_keys
        }
        _save_admin_users_unlocked(users)
    return jsonify({"success": True, "message": "Đã lưu cấu hình proxy"})


@app.route('/api/user/proxy/merged', methods=['GET'])
@admin_required
def user_proxy_merged():
    user = _get_current_admin(request)
    if not user:
        return jsonify({"success": False, "error": "Chưa đăng nhập"}), 401
    username = user.get("username", "")
    role = str(user.get("role", "USER") or "USER").upper()
    key = _normalize_admin_username(username)
    with ADMIN_USER_LOCK:
        users = _load_admin_users_unlocked()
        if key not in users:
            return jsonify({"success": False, "error": "Không tìm thấy tài khoản"}), 404
        user_proxy = users[key].get("user_proxy", {})
        global_proxy = _load_proxy_settings()
    # USER cannot use global proxy — must have their own proxy configured
    if role == "USER":
        merged = dict(user_proxy)
        merged["kiot_keys"] = user_proxy.get("kiot_keys", "") or ""
        merged["proxy_raw"] = user_proxy.get("proxy_raw", "") or ""
        merged["change_ip_url"] = user_proxy.get("change_ip_url", "") or ""
    else:
        merged = _merge_user_proxy(global_proxy, user_proxy)
    return jsonify({"success": True, "proxy": merged})


# ================== API ROUTES ==================

@app.route('/sodu')
@admin_required
def index():
    return render_template('index.html')

@app.route('/home')
@admin_required
def home():
    return render_template('home.html', current_user=_get_current_admin(request))

@app.route('/nop')
@admin_required
def nop_page():
    return render_template('nop.html')

@app.route('/page')
@admin_required
def page():
    return render_template('home.html', current_user=_get_current_admin(request))


# ================== CHECK LINK (Facebook Comment Check) ==================
# Copy đầy đủ từ checkv1/app.py, đổi tên prefix cl_ để tránh xung đột
import queue
from urllib.parse import urlparse as _cl_urlparse, parse_qs as _cl_parse_qs
from concurrent.futures import ThreadPoolExecutor as _cl_ThreadPoolExecutor, as_completed as _cl_as_completed

# Proxy configuration (giống checkv1)
cl_PROXY_HOST = ""
cl_PROXY_PORT = "8771"
cl_PROXY_USER = ""
cl_PROXY_PASS = ""
cl_PROXY_URL = f"http://{cl_PROXY_USER}:{cl_PROXY_PASS}@{cl_PROXY_HOST}:{cl_PROXY_PORT}"
cl_PROXIES = None

cl_COOKIE_TARGET = int(os.getenv("COOKIE_TARGET", "300"))
cl_COOKIE_BOOTSTRAP_TARGET = int(os.getenv("COOKIE_BOOTSTRAP_TARGET", "50"))
cl_COOKIE_FETCH_WORKERS = int(os.getenv("COOKIE_FETCH_WORKERS", "60"))
cl_COOKIE_MIN_THRESHOLD = int(os.getenv("COOKIE_MIN_THRESHOLD", "20"))
cl_MAX_THREADS = 100
cl_FETCH_TIMEOUT = 5
cl_FETCH_RETRIES = 1
cl_MAX_RESPONSE_BYTES = 2 * 1024 * 1024
cl_MAX_RETRY_ATTEMPTS = 5

cl_USER_AGENTS = [
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/119.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:121.0) Gecko/20100101 Firefox/121.0",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
]
cl_UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/147.0.0.0 Safari/537.36"
cl_ACCEPT_LANGS = ["en-US,en;q=0.9", "en-US,en;q=0.8", "vi-VN,vi;q=0.9,en;q=0.8", "en-GB,en;q=0.9", "fr-FR,fr;q=0.9,en;q=0.8"]
cl_PLATFORMS = ['"Windows"', '"macOS"', '"Linux"']

cl_BEST_COOKIE = {"value": ""}
cl_BEST_COOKIE_LOCK = threading.Lock()
cl_COOKIE_POOL = []
cl_COOKIE_POOL_LOCK = threading.Lock()
cl_COOKIE_MANAGER_RUNNING = False
cl_COOKIE_MANAGER_THREAD = None
cl_COOKIE_REFILL_EVENT = threading.Event()


def cl_get_best_cookie():
    with cl_BEST_COOKIE_LOCK:
        return cl_BEST_COOKIE.get("value", "")


def cl_set_best_cookie(cookie_str):
    if not cookie_str:
        return
    with cl_BEST_COOKIE_LOCK:
        cl_BEST_COOKIE["value"] = cookie_str


def cl_create_session():
    s = requests.Session()
    s.trust_env = False
    return s


def cl_get_facebook_cookies(session=None):
    s = session or cl_create_session()
    headers = {
        "User-Agent": random.choice(cl_USER_AGENTS),
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
        "Accept-Language": random.choice(cl_ACCEPT_LANGS),
        "Upgrade-Insecure-Requests": "1",
        "Connection": "keep-alive",
        "Sec-Fetch-Dest": "document",
        "Sec-Fetch-Mode": "navigate",
        "Sec-Fetch-Site": "none",
        "Sec-Fetch-User": "?1",
    }
    s.get("https://www.facebook.com/", headers=headers, timeout=20, allow_redirects=True, proxies=cl_PROXIES)
    return "; ".join([f"{c.name}={c.value}" for c in s.cookies])


def cl_set_cookie_pool(cookies):
    clean = [c for c in cookies if c]
    with cl_COOKIE_POOL_LOCK:
        cl_COOKIE_POOL.clear()
        now = time.time()
        for ck in clean[:cl_COOKIE_TARGET]:
            cl_COOKIE_POOL.append({"cookie": ck, "created_at": now})


def cl_get_cookie_pool_snapshot():
    with cl_COOKIE_POOL_LOCK:
        return [item.get("cookie") for item in cl_COOKIE_POOL if item.get("cookie")]


def cl_cookie_fetch_worker(worker_id, result_queue):
    try:
        session = cl_create_session()
        cookie_str = cl_get_facebook_cookies(session)
        result_queue.put((worker_id, cookie_str))
    except Exception:
        result_queue.put((worker_id, ""))


def cl_refresh_cookie_pool_direct(target=cl_COOKIE_TARGET):
    target = max(1, int(target or 1))
    result_queue = queue.Queue()
    threads = []
    workers = max(1, min(cl_COOKIE_FETCH_WORKERS, target))
    for i in range(workers):
        t = threading.Thread(target=cl_cookie_fetch_worker, args=(i, result_queue), daemon=True)
        threads.append(t)
        t.start()
    for t in threads:
        t.join(timeout=25)
    raw_cookies = []
    seen = set()
    while not result_queue.empty():
        _, raw = result_queue.get()
        if raw and raw not in seen:
            seen.add(raw)
            raw_cookies.append(raw)
    if not raw_cookies:
        return False
    while len(raw_cookies) < target:
        raw_cookies.append(raw_cookies[len(raw_cookies) % len(seen)])
    cl_set_cookie_pool(raw_cookies[:target])
    cl_set_best_cookie(raw_cookies[0])
    return True


def cl_get_cookie_for_worker(worker_index=0):
    snapshot = cl_get_cookie_pool_snapshot()
    if not snapshot:
        return ""
    idx = max(0, worker_index) % len(snapshot)
    return snapshot[idx]


def cl_bootstrap_cookie_pool():
    if not cl_get_cookie_pool_snapshot():
        cl_refresh_cookie_pool_direct(cl_COOKIE_BOOTSTRAP_TARGET)


def cl_add_cookies_to_pool(new_cookies):
    if not new_cookies:
        return
    with cl_COOKIE_POOL_LOCK:
        now = time.time()
        existing = set(item.get("cookie") for item in cl_COOKIE_POOL)
        for ck in new_cookies:
            if ck and ck not in existing:
                cl_COOKIE_POOL.append({"cookie": ck, "created_at": now})
                existing.add(ck)


def cl_fetch_cookies_batch(count):
    result_queue = queue.Queue()
    threads = []
    workers = min(cl_COOKIE_FETCH_WORKERS, count)
    for i in range(workers):
        t = threading.Thread(target=cl_cookie_fetch_worker, args=(i, result_queue), daemon=True)
        threads.append(t)
        t.start()
    for t in threads:
        t.join(timeout=25)
    cookies = []
    seen = set()
    while not result_queue.empty():
        _, raw = result_queue.get()
        if raw and raw not in seen:
            seen.add(raw)
            cookies.append(raw)
    return cookies


def cl_cookie_manager_loop():
    global cl_COOKIE_MANAGER_RUNNING
    while cl_COOKIE_MANAGER_RUNNING:
        try:
            current_count = len(cl_get_cookie_pool_snapshot())
            if current_count < cl_COOKIE_MIN_THRESHOLD:
                needed = cl_COOKIE_TARGET - current_count
                new_cookies = cl_fetch_cookies_batch(min(needed, cl_COOKIE_FETCH_WORKERS))
                if new_cookies:
                    cl_add_cookies_to_pool(new_cookies)
                    if not cl_get_best_cookie():
                        cl_set_best_cookie(new_cookies[0])
            cl_COOKIE_REFILL_EVENT.wait(timeout=5)
            cl_COOKIE_REFILL_EVENT.clear()
        except Exception:
            time.sleep(5)


def cl_start_cookie_manager():
    global cl_COOKIE_MANAGER_RUNNING, cl_COOKIE_MANAGER_THREAD
    if cl_COOKIE_MANAGER_RUNNING:
        return
    cl_COOKIE_MANAGER_RUNNING = True
    cl_COOKIE_MANAGER_THREAD = threading.Thread(target=cl_cookie_manager_loop, daemon=True)
    cl_COOKIE_MANAGER_THREAD.start()


def cl_request_cookie_refill():
    cl_COOKIE_REFILL_EVENT.set()



def cl_get_headers(path, query, cookie_str):
    return {
        "authority": "www.facebook.com",
        "method": "GET",
        "path": f"{path}?{query}",
        "scheme": "https",
        "accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,image/apng,*/*;q=0.8,application/signed-exchange;v=b3;q=0.7",
        "accept-encoding": "gzip, deflate, br",
        "accept-language": "en-US,en;q=0.9",
        "cache-control": "no-cache",
        "cookie": cookie_str,
        "dpr": "1.75",
        "priority": "u=0, i",
        "sec-ch-prefers-color-scheme": "dark",
        "sec-ch-ua": '"Google Chrome";v="147", "Not.A/Brand";v="8", "Chromium";v="147"',
        "sec-ch-ua-full-version-list": '"Google Chrome";v="147.0.7727.56", "Not.A/Brand";v="8.0.0.0", "Chromium";v="147.0.7727.56"',
        "sec-ch-ua-mobile": "?0",
        "sec-ch-ua-model": '""',
        "sec-ch-ua-platform": '"Windows"',
        "sec-ch-ua-platform-version": '"19.0.0"',
        "sec-fetch-dest": "document",
        "sec-fetch-mode": "navigate",
        "sec-fetch-site": "same-origin",
        "sec-fetch-user": "?1",
        "upgrade-insecure-requests": "1",
        "user-agent": cl_UA,
        "viewport-width": "866",
    }


def cl_decode_response_bytes(raw_bytes, content_encoding, response):
    enc = (content_encoding or "").lower()
    if "zstd" in enc:
        dctx = zstd.ZstdDecompressor()
        try:
            decompressed = dctx.decompress(raw_bytes)
        except zstd.ZstdError:
            decompressed = bytearray()
            buffer = io.BytesIO(raw_bytes)
            with dctx.stream_reader(buffer) as reader:
                while True:
                    chunk = reader.read(8192)
                    if not chunk:
                        break
                    decompressed.extend(chunk)
        return bytes(decompressed).decode("utf-8", errors="replace")
    try:
        return raw_bytes.decode("utf-8", errors="replace")
    except Exception:
        return response.text or ""


def cl_fetch_text(session, url, headers, max_retries=cl_FETCH_RETRIES):
    last_exc = None
    for attempt in range(max_retries):
        try:
            response = session.get(url, headers=headers, timeout=cl_FETCH_TIMEOUT, stream=True, proxies=cl_PROXIES)
            raw_chunks = []
            total_bytes = 0
            for chunk in response.iter_content(chunk_size=8192):
                if not chunk:
                    continue
                raw_chunks.append(chunk)
                total_bytes += len(chunk)
                if total_bytes >= cl_MAX_RESPONSE_BYTES:
                    break
            raw_bytes = b"".join(raw_chunks)
            text = cl_decode_response_bytes(raw_bytes, response.headers.get("Content-Encoding", ""), response)
            return response, text
        except requests.exceptions.RequestException as exc:
            last_exc = exc
            if attempt == max_retries - 1:
                raise
            time.sleep(0.25 * (attempt + 1))
    raise last_exc


def cl_extract_comment_data(text_unescaped, comment_id):
    count = text_unescaped.count(comment_id)

    href_pattern = rf'href=["\']([^"\']*(?:\?|&|&amp;)comment_id={re.escape(comment_id)}[^"\']*)["\']'
    href_matches = re.findall(href_pattern, text_unescaped)
    href_result = None
    if href_matches:
        seen = set()
        for href in href_matches:
            if href not in seen:
                seen.add(href)
                href_result = href
                break

    # Ưu tiên build canonical link dạng /<vanity>/posts/<post_id>?comment_id=
    # từ JSON embedded: "post_id":"1621453302881638" + actors[].url "https://www.facebook.com/face.xam"
    # VD: story.php?story_fbid=pfbid...&id=10005... -> face.xam/posts/1621453302881638?comment_id=1245...
    try:
        # lấy vanity từ actors[0].url
        vanity = None
        m_actor = re.search(r'"actors"\s*:\s*\[.*?\"url\"\s*:\s*\"https:\\/\\/www\.facebook\.com\\/([^\"\\/]+)\"', text_unescaped, re.DOTALL)
        if not m_actor:
            m_actor = re.search(r'"url"\s*:\s*\"https:\\/\\/www\.facebook\.com\\/([^\"\\/\\?]+)\"', text_unescaped)
        if m_actor:
            vanity = m_actor.group(1).strip()
            # loại bỏ các path không phải vanity
            if vanity.lower() in ('story.php', 'permalink.php', 'photo.php'):
                vanity = None
        # lấy numeric post_id (10-20 số, không phải pfbid)
        numeric_post_id = None
        # ưu tiên post_id nằm gần actors/story block
        for m in re.finditer(r'"post_id"\s*:\s*"(\\d{8,20})"', text_unescaped):
            # bỏ qua dạng 10005..._pfbid nếu có
            pid = m.group(1)
            if pid != comment_id:
                numeric_post_id = pid
                break
        if not numeric_post_id:
            for m in re.finditer(r'"post_id"\s*:\s*"(\d{12,20})"', text_unescaped):
                numeric_post_id = m.group(1)
                break
        if vanity and numeric_post_id:
            canonical = f"https://www.facebook.com/{vanity}/posts/{numeric_post_id}?comment_id={comment_id}"
            # ghi đè nếu href chưa có hoặc href vẫn là story.php/permalink.php
            if not href_result or 'story.php' in href_result or 'permalink.php' in href_result:
                href_result = canonical
    except Exception:
        pass

    creation_time = None
    block_pattern = rf'creation_time["\']?\s*:\s*(\d{{10}}).*?{re.escape(comment_id)}|{re.escape(comment_id)}.*?creation_time["\']?\s*:\s*(\d{{10}})'
    block_match = re.search(block_pattern, text_unescaped, re.DOTALL)
    creation_ts = None
    if block_match:
        creation_ts = block_match.group(1) or block_match.group(2)
    if not creation_ts:
        all_times = re.findall(r'creation_time["\']?\s*:\s*(\d{10})', text_unescaped)
        if all_times:
            creation_ts = all_times[0]
    if creation_ts:
        try:
            creation_time = datetime.fromtimestamp(int(creation_ts)).strftime("%d/%m/%Y %H:%M:%S")
        except Exception:
            creation_time = None

    comment_created_time = None
    comment_match = re.search(
        rf'{re.escape(comment_id)}[\s\S]{{0,2200}}?"created_time"\s*:\s*(\d{{10}})|"created_time"\s*:\s*(\d{{10}})[\s\S]{{0,2200}}?{re.escape(comment_id)}',
        text_unescaped
    )
    if comment_match:
        comment_ts = comment_match.group(1) or comment_match.group(2)
        if comment_ts:
            try:
                comment_created_time = datetime.fromtimestamp(int(comment_ts)).strftime("%d/%m/%Y %H:%M:%S")
            except Exception:
                comment_created_time = None

    def _clean_text_fragment(raw_line):
        if not raw_line:
            return ""
        line = re.sub(r"<br\s*/?>", "\n", raw_line, flags=re.IGNORECASE)
        line = re.sub(r"</p\s*>", "\n", line, flags=re.IGNORECASE)
        line = re.sub(r"<[^>]+>", "", line)
        line = html.unescape(line)

        if '\\u' in line:
            try:
                def decode_surrogate(m):
                    try:
                        high = int(m.group(1), 16)
                        low = int(m.group(2), 16)
                        return chr(0x10000 + ((high - 0xD800) << 10) + (low - 0xDC00))
                    except Exception:
                        return m.group(0)
                line = re.sub(r'\\u([Dd][89AaBb][0-9A-Fa-f]{2})\\u([Dd][CcDdEeFf][0-9A-Fa-f]{2})', decode_surrogate, line)

                def decode_single(m):
                    try:
                        return chr(int(m.group(1), 16))
                    except Exception:
                        return m.group(0)
                line = re.sub(r'\\u([0-9A-Fa-f]{4})', decode_single, line)
            except Exception:
                pass

        line = line.replace("\\n", "\n").replace("\\t", " ").replace("\\/", "/")
        line = re.sub(r"\s+", " ", line).strip()
        return line

    comment_content = None

    def find_object_boundaries(text, id_pos):
        brace_count = 0
        start = id_pos
        for i in range(id_pos, -1, -1):
            if text[i] == '}':
                brace_count += 1
            elif text[i] == '{':
                if brace_count == 0:
                    start = i
                    break
                brace_count -= 1
        brace_count = 1
        end = id_pos
        for i in range(start + 1, len(text)):
            if text[i] == '{':
                brace_count += 1
            elif text[i] == '}':
                brace_count -= 1
                if brace_count == 0:
                    end = i + 1
                    break
        return start, end

    for id_match in re.finditer(rf'"id"\s*:\s*"{re.escape(comment_id)}"', text_unescaped):
        obj_start, obj_end = find_object_boundaries(text_unescaped, id_match.start())
        obj_text = text_unescaped[obj_start:obj_end]
        body_match = re.search(r'"body"\s*:\s*\{\s*"text"\s*:\s*"([^"]*(?:\\.[^"]*)*)"', obj_text)
        if body_match:
            line = _clean_text_fragment(body_match.group(1))
            if line and line.lower() not in ("không có", "none", "null"):
                comment_content = line
                break

    if not comment_content:
        for id_match in re.finditer(rf'"legacy_fbid"\s*:\s*"{re.escape(comment_id)}"', text_unescaped):
            obj_start, obj_end = find_object_boundaries(text_unescaped, id_match.start())
            obj_text = text_unescaped[obj_start:obj_end]
            body_match = re.search(r'"body"\s*:\s*\{\s*"text"\s*:\s*"([^"]*(?:\\.[^"]*)*)"', obj_text)
            if body_match:
                line = _clean_text_fragment(body_match.group(1))
                if line and line.lower() not in ("không có", "none", "null"):
                    comment_content = line
                    break

    if not comment_content:
        extended_patterns = [
            rf'"id"\s*:\s*"{re.escape(comment_id)}"[\s\S]{{0,3000}}?"body"\s*:\s*\{{\s*"text"\s*:\s*"([^"\\]*(?:\\.[^"\\]*)*)"',
            rf'"body"\s*:\s*\{{\s*"text"\s*:\s*"([^"\\]*(?:\\.[^"\\]*)*)"\s*\}}[\s\S]{{0,3000}}?"{re.escape(comment_id)}"',
            rf'{re.escape(comment_id)}[\s\S]{{0,2000}}?"translatable_body"\s*:\s*\{{\s*"text"\s*:\s*"([^"\\]*(?:\\.[^"\\]*)*)"',
            rf'"translatable_body"\s*:\s*\{{\s*"text"\s*:\s*"([^"\\]*(?:\\.[^"\\]*)*)"\s*\}}[\s\S]{{0,2000}}?{re.escape(comment_id)}',
        ]
        for p in extended_patterns:
            m = re.search(p, text_unescaped)
            if m:
                line = _clean_text_fragment(m.group(1))
                if line and len(line) > 3 and line.lower() not in ("không có", "none", "null", "comment"):
                    comment_content = line
                    break

    if not comment_content:
        html_patterns = [
            rf'{re.escape(comment_id)}[\s\S]{{0,5000}}?<span[^>]*>([^<]{{10,500}})</span>',
            rf'<span[^>]*>([^<]{{10,500}})</span>[\s\S]{{0,5000}}?{re.escape(comment_id)}',
            rf'{re.escape(comment_id)}[\s\S]{{0,3000}}?"text"\s*:\s*"([^"\\]{{5,}}(?:\\.[^"\\]*)*)"',
            rf'"text"\s*:\s*"([^"\\]{{5,}}(?:\\.[^"\\]*)*)"\s*[\s\S]{{0,3000}}?{re.escape(comment_id)}',
        ]
        for p in html_patterns:
            m = re.search(p, text_unescaped)
            if m:
                line = _clean_text_fragment(m.group(1))
                skip_words = ["không có", "none", "null", "comment", "reply", "like", "share", "facebook", "www.", "http"]
                if line and len(line) > 5 and not any(sw in line.lower() for sw in skip_words):
                    comment_content = line
                    break

    if not comment_content:
        attachment_patterns = [
            rf'{re.escape(comment_id)}[\s\S]{{0,2000}}?"sticker"',
            rf'{re.escape(comment_id)}[\s\S]{{0,2000}}?"attachment_type"\s*:\s*"(photo|video|sticker|animated_image)"',
            rf'"attachment_type"\s*:\s*"(photo|video|sticker|animated_image)"[\s\S]{{0,2000}}?{re.escape(comment_id)}',
            rf'{re.escape(comment_id)}[\s\S]{{0,2000}}?"media"',
        ]
        for p in attachment_patterns:
            if re.search(p, text_unescaped):
                comment_content = "[Sticker/Hình ảnh/Video]"
                break

    def _parse_count(raw):
        if not raw:
            return 0
        raw = raw.replace(",", "").strip()
        raw_lower = raw.lower()
        multiplier = 1
        if raw_lower.endswith("k"):
            multiplier = 1000
            raw = raw[:-1]
        elif raw_lower.endswith("m"):
            multiplier = 1000000
            raw = raw[:-1]
        elif raw_lower.endswith("b"):
            multiplier = 1000000000
            raw = raw[:-1]
        try:
            return int(float(raw) * multiplier)
        except (ValueError, TypeError):
            return 0

    def _first_int(patterns, source):
        for p in patterns:
            m = re.search(p, source, re.DOTALL)
            if m:
                return _parse_count(m.group(1))
        return 0

    like_count = _first_int([
        r'"i18n_reaction_count"\s*:\s*"([^"]+)"',
        r'"reaction_count"\s*:\s*\{[^\}]*"count"\s*:\s*(\d+)'
    ], text_unescaped)

    share_count = _first_int([
        r'"i18n_share_count"\s*:\s*"([^"]+)"',
        r'"share_count"\s*:\s*\{[^\}]*"count"\s*:\s*(\d+)'
    ], text_unescaped)

    cmt_count = _first_int([
        r'"comment_rendering_instance"\s*:\s*\{[\s\S]*?"comments"\s*:\s*\{[\s\S]*?"total_count"\s*:\s*(\d+)',
        r'"comments_count_summary_renderer"\s*:\s*\{[\s\S]*?"total_count"\s*:\s*(\d+)',
        r'"total_count"\s*:\s*(\d+)'
    ], text_unescaped)

    total_score = like_count + (cmt_count * 2) + (share_count * 3)

    source_dialect = "foreign"

    title_match = re.search(r"<title>([^<]+)</title>", text_unescaped)
    if title_match:
        title_text = title_match.group(1)
        vi_chars = r"[àáảãạăằắẳẵặâầấẩẫậèéẻẽẹêềếểễệìíỉĩịòóỏõọôồốổỗộơờớởỡợùúủũụưừứửữựỳýỷỹỵđÀÁẢÃẠĂẰẮẲẴẶÂẦẤẨẪẬÈÉẺẼẸÊỀẾỂỄỆÌÍỈĨỊÒÓỎÕỌÔỒỐỔỖỘƠỜỚỞỠỢÙÚỦŨỤƯỪỨỬỮỰỲÝỶỸỴĐ]"
        if re.search(vi_chars, title_text):
            source_dialect = "vi_VN"

    if source_dialect == "foreign":
        if re.search(r'"source_dialect_name"\s*:\s*"[^"]*Ti\\u1ebfng Anh[^"]*"', text_unescaped) or \
           re.search(r'"source_dialect_name"\s*:\s*"[^"]*Tiếng Anh[^"]*"', text_unescaped):
            source_dialect = "foreign"
        else:
            all_dialects = re.findall(r'"translatability_for_viewer"\s*:\s*\{\s*"source_dialect"\s*:\s*"([^"]+)"', text_unescaped)
            vi_count = 0
            other_count = 0
            for d in all_dialects:
                if d == "vi_VN":
                    vi_count += 1
                else:
                    other_count += 1
            if vi_count > other_count:
                source_dialect = "vi_VN"

    return {
        "count": count,
        "href": href_result,
        "creation_time": creation_time,
        "comment_created_time": comment_created_time,
        "comment_content": comment_content,
        "like_count": like_count,
        "share_count": share_count,
        "cmt_count": cmt_count,
        "total_score": total_score,
        "source_dialect": source_dialect,
    }


def cl_prepare_facebook_url(url):
    raw = str(url or '').strip()
    if raw.startswith('//'):
        return 'https:' + raw
    if raw and not re.match(r'^[a-zA-Z][a-zA-Z0-9+.-]*://', raw):
        return 'https://' + raw
    return raw


def cl_normalize_facebook_url(url):
    url = cl_prepare_facebook_url(url)
    parsed = _cl_urlparse(url)
    query_dict = _cl_parse_qs(parsed.query)
    comment_id = query_dict.get("comment_id", [None])[0]
    if not comment_id:
        return url, None
    if "/story.php" in parsed.path:
        story_fbid = query_dict.get("story_fbid", [None])[0]
        user_id = query_dict.get("id", [None])[0]
        if story_fbid and user_id:
            new_url = f"https://www.facebook.com/permalink.php?story_fbid={story_fbid}&id={user_id}&comment_id={comment_id}"
            return new_url, comment_id
    return url, comment_id


def cl_is_empty_result(d):
    return (
        not d.get("href")
        and not d.get("comment_content")
        and not d.get("creation_time")
        and not d.get("comment_created_time")
        and d.get("like_count", 0) == 0
        and d.get("share_count", 0) == 0
        and d.get("cmt_count", 0) == 0
    )


def cl_check_comment(url, fixed_cookie=None, worker_index=0):
    url, comment_id = cl_normalize_facebook_url(url)
    if not comment_id:
        return {"error": "Không tìm thấy comment_id trong URL"}
    parsed = _cl_urlparse(url)
    path = parsed.path
    query = parsed.query
    if fixed_cookie:
        session = requests.Session()
        session.trust_env = False
        cookie_str = fixed_cookie
    else:
        cookie_str = cl_get_cookie_for_worker(worker_index) or cl_get_best_cookie()
        session = requests.Session()
        session.trust_env = False
    headers = cl_get_headers(path, query, cookie_str)
    response, text = cl_fetch_text(session, url, headers)
    text_unescaped = html.unescape(text)
    data = cl_extract_comment_data(text_unescaped, comment_id)
    if not cl_is_empty_result(data):
        cl_set_best_cookie(cookie_str)
    return {
        "comment_id": comment_id,
        "count": data.get("count", 0),
        "href": data.get("href"),
        "creation_time": data.get("creation_time"),
        "comment_created_time": data.get("comment_created_time"),
        "comment_content": data.get("comment_content"),
        "like_count": data.get("like_count", 0),
        "share_count": data.get("share_count", 0),
        "cmt_count": data.get("cmt_count", 0),
        "total_score": data.get("total_score", 0),
        "source_dialect": data.get("source_dialect"),
    }


def cl_set_status(result):
    cmt_time = str(result.get("comment_created_time") or "").strip().lower()
    result["trang_thai"] = "Hiện" if cmt_time and cmt_time not in ("không có", "none", "null") else "Ẩn"
    return result


def cl_fallback_result(url, message="Lỗi kết nối"):
    return {
        "url": url,
        "href": None,
        "comment_created_time": None,
        "count": 0,
        "error": message,
        "creation_time": None,
        "comment_content": None,
        "like_count": 0,
        "share_count": 0,
        "cmt_count": 0,
        "total_score": 0,
        "source_dialect": None,
    }


def cl_check_one(url, worker_index=0):
    original_url = cl_prepare_facebook_url(url)
    for attempt in range(cl_MAX_RETRY_ATTEMPTS):
        try:
            cookie = cl_get_cookie_for_worker(worker_index + attempt) or cl_get_best_cookie()
            if attempt > 0:
                cl_request_cookie_refill()
            result = cl_check_comment(original_url, fixed_cookie=cookie, worker_index=worker_index)
            result["url"] = original_url
            if not cl_is_empty_result(result):
                return result
            if attempt == cl_MAX_RETRY_ATTEMPTS - 1:
                return result
        except Exception:
            if attempt == cl_MAX_RETRY_ATTEMPTS - 1:
                return cl_fallback_result(original_url)
    return cl_fallback_result(original_url)


CHECKLINK_HISTORY_FILE = os.path.join("config_all", "checklink_history.json")
CHECKLINK_SETTINGS_FILE = os.path.join("config_all", "checklink_settings.json")
CHECKLINK_DEFAULT_PRICE = 0.04
CHECKLINK_HISTORY_LOCK = threading.Lock()
CHECKLINK_SETTINGS_LOCK = threading.Lock()


def _checklink_load_history_unlocked():
    os.makedirs(os.path.dirname(CHECKLINK_HISTORY_FILE), exist_ok=True)
    try:
        data = _durable_read_json(CHECKLINK_HISTORY_FILE, [])
        return data if isinstance(data, list) else []
    except Exception:
        return []


def _checklink_save_history_unlocked(rows):
    os.makedirs(os.path.dirname(CHECKLINK_HISTORY_FILE), exist_ok=True)
    _durable_write_json(CHECKLINK_HISTORY_FILE, rows)


def _checklink_load_history():
    with CHECKLINK_HISTORY_LOCK:
        return _checklink_load_history_unlocked()


def _checklink_save_history(rows):
    with CHECKLINK_HISTORY_LOCK:
        _checklink_save_history_unlocked(rows)


def _checklink_load_settings_unlocked():
    os.makedirs(os.path.dirname(CHECKLINK_SETTINGS_FILE), exist_ok=True)
    if not os.path.exists(CHECKLINK_SETTINGS_FILE):
        return {}
    try:
        with open(CHECKLINK_SETTINGS_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _checklink_save_settings_unlocked(data):
    os.makedirs(os.path.dirname(CHECKLINK_SETTINGS_FILE), exist_ok=True)
    with open(CHECKLINK_SETTINGS_FILE, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


def get_checklink_price_per_hien():
    with CHECKLINK_SETTINGS_LOCK:
        settings = _checklink_load_settings_unlocked()
    try:
        return float(settings.get("price_per_hien", CHECKLINK_DEFAULT_PRICE))
    except (TypeError, ValueError):
        return CHECKLINK_DEFAULT_PRICE


def set_checklink_price_per_hien(price):
    with CHECKLINK_SETTINGS_LOCK:
        settings = _checklink_load_settings_unlocked()
        settings["price_per_hien"] = float(price)
        _checklink_save_settings_unlocked(settings)


def _checklink_append_history(session_id, results, current_user):
    username = str((current_user or {}).get("username") or "").strip()
    role = str((current_user or {}).get("role") or "USER").strip().upper()
    checked_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    if not username or not session_id or not results:
        return

    rows_to_add = []
    for r in results:
        rows_to_add.append({
            "session_id": session_id,
            "url": r.get("url", ""),
            "result": r.get("noi_dung") or r.get("comment_content") or "",
            "status": r.get("trang_thai", ""),
            "checked_at": checked_at,
            "comment_time": r.get("comment_created_time", "") or "",
            "username": username,
            "role": role,
        })

    with CHECKLINK_HISTORY_LOCK:
        rows = _checklink_load_history_unlocked()
        rows.extend(rows_to_add)
        _checklink_save_history_unlocked(rows)


def _checklink_group_sessions(rows):
    grouped = {}
    for row in rows:
        session_id = str(row.get("session_id") or "").strip()
        if not session_id:
            continue
        item = grouped.setdefault(session_id, {
            "session_id": session_id,
            "username": row.get("username", ""),
            "checked_at": row.get("checked_at", ""),
            "total": 0,
            "hien_count": 0,
            "an_count": 0,
        })
        item["total"] += 1
        if row.get("status") == "Hiện":
            item["hien_count"] += 1
        else:
            item["an_count"] += 1
        checked_at = str(row.get("checked_at") or "")
        if checked_at and (not item["checked_at"] or checked_at < item["checked_at"]):
            item["checked_at"] = checked_at
        if not item.get("username"):
            item["username"] = row.get("username", "")
    sessions = list(grouped.values())
    sessions.sort(key=lambda item: item.get("checked_at") or "", reverse=True)
    return sessions


def _checklink_filter_rows_for_current_user(rows, current_user):
    username = str((current_user or {}).get("username") or "").strip()
    role = str((current_user or {}).get("role") or "USER").strip().upper()
    if role == "ADMIN":
        return rows
    return [row for row in rows if str(row.get("username") or "").strip() == username]


@app.route('/api/check-link', methods=['POST'])
@admin_required
def api_check_link():
    data = request.get_json(silent=True) or {}
    # Giống checkv1/app.py: chỉ nhận key "url" là string, split theo \n
    urls_raw = (data.get('url') or '')
    if isinstance(urls_raw, list):
        # Fallback: nếu client gửi list thì join lại thành string
        urls_raw = '\n'.join(str(x) for x in urls_raw)
    urls_raw = urls_raw.strip() if isinstance(urls_raw, str) else ''
    if not urls_raw:
        return jsonify({"error": "Vui lòng nhập link"})

    url_list = [u.strip() for u in urls_raw.split("\n") if u.strip()]
    if not url_list:
        return jsonify({"error": "Vui lòng nhập link"})

    # Bootstrap cookie pool nếu trống (dùng chung pool của app chính)
    if not cl_get_cookie_pool_snapshot():
        threading.Thread(target=bootstrap_cookie_pool, daemon=True).start()

    results = []
    if len(url_list) == 1:
        try:
            r = cl_check_one(url_list[0], 0)
        except Exception:
            r = cl_fallback_result(url_list[0])
        r = cl_set_status(r)
        r["noi_dung"] = r.get("comment_content") or ""
        return jsonify({"results": [r], "stats": {"hien": 1 if r["trang_thai"] == "Hiện" else 0, "an": 1 if r["trang_thai"] == "Ẩn" else 0, "tong": 1}})

    with _cl_ThreadPoolExecutor(max_workers=cl_MAX_THREADS) as ex:
        futs = {ex.submit(cl_check_one, u, i): i for i, u in enumerate(url_list)}
        for f in _cl_as_completed(futs):
            try:
                r = f.result()
            except Exception:
                idx = futs[f]
                r = cl_fallback_result(url_list[idx])
            r = cl_set_status(r)
            r["noi_dung"] = r.get("comment_content") or ""
            results.append(r)

    # Sắp xếp theo thứ tự input
    def _key(r):
        try:
            return url_list.index(r.get("url", ""))
        except ValueError:
            return 9999
    results.sort(key=_key)
    hien = sum(1 for r in results if r.get("trang_thai") == "Hiện")
    return jsonify({"results": results, "stats": {"hien": hien, "an": len(results) - hien, "tong": len(results)}})


@app.route('/sentlink', methods=['POST'])
@admin_required
def sentlink():
    data = request.get_json(silent=True) or {}
    urls_raw = str(data.get('url') or '').strip()
    if not urls_raw:
        return jsonify({"error": "Vui lòng nhập link"})

    url_list = [u.strip() for u in urls_raw.split("\n") if u.strip()]
    if not url_list:
        return jsonify({"error": "Vui lòng nhập link"})

    if not cl_get_cookie_pool_snapshot():
        cl_bootstrap_cookie_pool()

    session_id = str(data.get('session_id') or uuid.uuid4().hex[:8]).strip()
    results = []
    so_hien = 0
    so_an = 0

    with _cl_ThreadPoolExecutor(max_workers=cl_MAX_THREADS) as ex:
        futs = {ex.submit(cl_check_one, u, i): i for i, u in enumerate(url_list)}
        for f in _cl_as_completed(futs):
            try:
                r = f.result()
            except Exception:
                idx = futs[f]
                r = cl_fallback_result(url_list[idx])
            r = cl_set_status(r)
            r["noi_dung"] = r.get("comment_content") or ""
            results.append(r)

    def _key(r):
        try:
            return url_list.index(r.get("url", ""))
        except ValueError:
            return 9999
    results.sort(key=_key)

    for r in results:
        if r.get("trang_thai") == "Hiện":
            so_hien += 1
        else:
            so_an += 1

    _checklink_append_history(session_id, results, _get_current_admin(request))

    return jsonify({
        "results": results,
        "stats": {
            "hien": so_hien,
            "an": so_an,
            "tong": len(results),
        },
    })


@app.route('/api/history', methods=['GET'])
@admin_required
def api_history():
    current_user = _get_current_admin(request)
    from_date = str(request.args.get('from_date', '') or '').strip()
    to_date = str(request.args.get('to_date', '') or '').strip()

    rows = _checklink_filter_rows_for_current_user(_checklink_load_history(), current_user)
    if from_date:
        rows = [row for row in rows if str(row.get('checked_at') or '') >= from_date + ' 00:00:00']
    if to_date:
        rows = [row for row in rows if str(row.get('checked_at') or '') <= to_date + ' 23:59:59']

    sessions = _checklink_group_sessions(rows)[:100]
    return jsonify({"sessions": sessions, "price": get_checklink_price_per_hien()})


@app.route('/api/history/details/<session_id>', methods=['GET'])
@admin_required
def api_history_details(session_id):
    current_user = _get_current_admin(request)
    rows = _checklink_filter_rows_for_current_user(_checklink_load_history(), current_user)
    details = [
        {
            "url": row.get("url", ""),
            "comment_time": row.get("comment_time", ""),
            "status": row.get("status", ""),
            "checked_at": row.get("checked_at", ""),
        }
        for row in rows
        if str(row.get("session_id") or "") == session_id
    ]
    return jsonify({"details": details})


@app.route('/api/admin/stats', methods=['GET'])
@admin_role_required
def api_admin_stats():
    from_date = str(request.args.get('from_date', '') or '').strip()
    to_date = str(request.args.get('to_date', '') or '').strip()
    user_id = str(request.args.get('user_id', '') or '').strip()

    rows = _checklink_load_history()
    if user_id:
        rows = [row for row in rows if str(row.get('username') or '').strip() == user_id]
    if from_date:
        rows = [row for row in rows if str(row.get('checked_at') or '') >= from_date + ' 00:00:00']
    if to_date:
        rows = [row for row in rows if str(row.get('checked_at') or '') <= to_date + ' 23:59:59']

    sessions = _checklink_group_sessions(rows)[:200]
    return jsonify({"sessions": sessions, "price": get_checklink_price_per_hien()})


@app.route('/api/admin/stats/summary', methods=['GET'])
@admin_role_required
def api_admin_stats_summary():
    from_date = str(request.args.get('from_date', '') or '').strip()
    to_date = str(request.args.get('to_date', '') or '').strip()
    user_id = str(request.args.get('user_id', '') or '').strip()
    price = get_checklink_price_per_hien()

    rows = _checklink_load_history()
    if user_id:
        rows = [row for row in rows if str(row.get('username') or '').strip() == user_id]
    if from_date:
        rows = [row for row in rows if str(row.get('checked_at') or '') >= from_date + ' 00:00:00']
    if to_date:
        rows = [row for row in rows if str(row.get('checked_at') or '') <= to_date + ' 23:59:59']

    totals = {}
    for row in rows:
        username = str(row.get('username') or '').strip()
        if not username:
            continue
        item = totals.setdefault(username, {"username": username, "total_hien": 0})
        if row.get('status') == 'Hiện':
            item['total_hien'] += 1

    users_summary = []
    grand_total = 0
    for username, item in totals.items():
        money = int((item.get('total_hien') or 0) * price)
        grand_total += money
        users_summary.append({
            "id": username,
            "username": username,
            "total_hien": item.get('total_hien') or 0,
            "money": money,
        })

    users_summary.sort(key=lambda x: (x.get('total_hien') or 0, x.get('username') or ''), reverse=True)
    return jsonify({
        "users": users_summary,
        "grand_total": int(grand_total),
        "price": price,
    })


@app.route('/api/admin/history/details/<session_id>', methods=['GET'])
@admin_role_required
def api_admin_history_details(session_id):
    details = [
        {
            "url": row.get("url", ""),
            "comment_time": row.get("comment_time", ""),
            "status": row.get("status", ""),
            "checked_at": row.get("checked_at", ""),
            "username": row.get("username", ""),
        }
        for row in _checklink_load_history()
        if str(row.get("session_id") or "") == session_id
    ]
    return jsonify({"details": details})


@app.route('/api/admin/history/delete/<session_id>', methods=['DELETE'])
@admin_role_required
def api_admin_delete_session(session_id):
    with CHECKLINK_HISTORY_LOCK:
        rows = _checklink_load_history_unlocked()
        new_rows = [row for row in rows if str(row.get('session_id') or '') != session_id]
        _checklink_save_history_unlocked(new_rows)
    return jsonify({"success": True})


@app.route('/api/admin/history/delete-bulk', methods=['DELETE'])
@admin_role_required
def api_admin_delete_bulk():
    data = request.get_json(silent=True) or {}
    session_ids = [str(x).strip() for x in (data.get('session_ids') or []) if str(x).strip()]
    if not session_ids:
        return jsonify({"success": False, "error": "Không có session_id"}), 400

    session_id_set = set(session_ids)
    with CHECKLINK_HISTORY_LOCK:
        rows = _checklink_load_history_unlocked()
        new_rows = [row for row in rows if str(row.get('session_id') or '') not in session_id_set]
        _checklink_save_history_unlocked(new_rows)
    return jsonify({"success": True})


@app.route('/api/admin/history/delete-all', methods=['DELETE'])
@admin_role_required
def api_admin_delete_all_history():
    with CHECKLINK_HISTORY_LOCK:
        _checklink_save_history_unlocked([])
    return jsonify({"success": True})


@app.route('/api/admin/settings/price', methods=['GET'])
@admin_role_required
def api_get_checklink_price():
    return jsonify({"price": get_checklink_price_per_hien()})


@app.route('/api/admin/settings/price', methods=['POST'])
@admin_role_required
def api_set_checklink_price():
    data = request.get_json(silent=True) or {}
    price = data.get('price')
    try:
        price = float(price)
        if price < 0:
            return jsonify({"success": False, "error": "Giá không được âm"}), 400
    except (TypeError, ValueError):
        return jsonify({"success": False, "error": "Giá không hợp lệ"}), 400

    set_checklink_price_per_hien(price)
    return jsonify({"success": True, "price": price})


def extract_login_ip(payload, raw_text=""):
    if isinstance(payload, dict):
        ip_val = payload.get("ip")
        if isinstance(ip_val, str) and ip_val.strip():
            return ip_val.strip()
        for value in payload.values():
            found = extract_login_ip(value)
            if found:
                return found
    elif isinstance(payload, list):
        for item in payload:
            found = extract_login_ip(item)
            if found:
                return found

    if raw_text:
        ip_match = re.search(r'"ip"\s*:\s*"([^"]+)"', raw_text)
        if ip_match and ip_match.group(1).strip():
            return ip_match.group(1).strip()
    return ""


def sanitize_proxy_display(proxy_value):
    raw = str(proxy_value or "").strip()
    if not raw:
        return "Không dùng"
    if raw.lower().startswith("socknode:") or raw.lower() == "socknode":
        return "Socknode"
    if "@" in raw:
        raw = raw.rsplit("@", 1)[-1]
    parts = raw.split(":")
    if len(parts) >= 2:
        return f"{parts[0]}:{parts[1]}"
    return raw


@app.route('/api/cache-check-auth', methods=['POST'])
@admin_required
def cache_check_auth_api():
    data = request.json or {}
    raw_auths = data.get('auths')
    if not isinstance(raw_auths, list):
        raw_auths = [data.get('auth') or data.get('authorization') or data.get('token') or '']

    auths = []
    for item in raw_auths:
        auth = str(item or '').strip()
        if not auth:
            continue
        if auth.lower().startswith('bearer '):
            auth = auth[7:].strip()
        if auth:
            auths.append(auth)

    proxy_mode = str(data.get('proxy_mode', 'direct') or 'direct').strip().lower()
    if proxy_mode not in ('direct', 'socknode'):
        return jsonify({"success": False, "error": "Nguồn proxy Cache không hợp lệ"}), 400

    expired_auths_removed = 0
    auth_sources = []
    if auths:
        auth_sources = [{"token": auth, "email": "", "cache_key": ""} for auth in auths]
    else:
        auth_sources, expired_auths_removed = load_valid_auth_txt_sources()

    if not auth_sources:
        return jsonify({
            "success": False,
            "error": "Không có bearer auth hợp lệ trong auth.txt",
            "expired_auths_removed": expired_auths_removed,
        }), 400

    rows = []
    errors = []
    cache_system_key = "tf"
    cache_config = SYSTEMS[cache_system_key]
    url = f"{cache_config['api']}/api/v1/auth/checkAuth"
    headers_base = {
        "accept": "application/json, text/plain, */*",
        "api_key": CACHE_CHECK_AUTH_API_KEY,
        "origin": cache_config["origin"],
        "referer": cache_config["referer"],
        "user-agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/148.0.0.0 Safari/537.36",
    }

    # Socknode: mỗi acc (email/token) dùng 1 sticky session-id riêng,
    # không tạo 1 proxy config dùng chung cho cả batch.
    if proxy_mode == 'socknode':
        def _sock_key(src):
            if isinstance(src, dict):
                return str(src.get('email') or src.get('token') or src.get('cache_key') or "").strip()
            return ""

    def _check_one(args):
        idx, source = args
        auth = source.get('token', '')
        headers = dict(headers_base)
        headers["authorization"] = f"Bearer {auth}"
        try:
            def _make_sess():
                s = requests.Session()
                s.trust_env = False
                if proxy_mode == 'socknode':
                    s.proxies.update(build_socknode_proxies(session_key=_sock_key(source)))
                return s

            session = _make_sess()
            try:
                exit_ip = get_public_ip_via_proxies(session.proxies, timeout=4) or ''
            except Exception:
                exit_ip = ''
            resp = session.get(url, headers=headers, timeout=10, verify=False)
            try:
                result = resp.json()
            except Exception:
                return None, {"index": idx, "error": f"Không parse JSON: {resp.text[:200]}"}

            if resp.status_code >= 400 or result.get("status") not in (1, True):
                return None, {"index": idx, "error": result.get("message") or result.get("error") or f"HTTP {resp.status_code}"}

            data_obj = result.get("data") if isinstance(result.get("data"), dict) else {}
            user = result.get("user") if isinstance(result.get("user"), dict) else (data_obj.get("user") if isinstance(data_obj.get("user"), dict) else {})
            email = str(user.get("email", "") or source.get('email') or "").strip()
            source_token = str(source.get('token') or auth or '').strip()

            with concurrent.futures.ThreadPoolExecutor(max_workers=3) as sub_pool:
                bal_fut = sub_pool.submit(get_balance_and_bank, _make_sess(), source_token, cache_system_key, user, 5)
                pend_fut = sub_pool.submit(get_pending_amount, _make_sess(), source_token, cache_system_key, 5)
                mc_fut = sub_pool.submit(get_mission_count, _make_sess(), source_token, cache_system_key, 5)
                balance_str, bank = bal_fut.result()
                pending_val, _, _ = pend_fut.result()
                mission_count, mission_count_err = mc_fut.result()

            bank_name_raw = str((bank or {}).get("bankName", "") or "").strip()
            bank_name_full = get_full_bank_name(bank_name_raw)
            bank_info = "|".join([
                bank_name_full,
                str((bank or {}).get("bankAccountNumber", "") or "").strip(),
                str((bank or {}).get("bankNameAccount", "") or "").strip(),
            ]).strip("|")
            proxy_display = str(user.get("ip", "") or source.get("ip") or "").strip()
            if not proxy_display:
                proxy_display = sanitize_proxy_display(source.get("proxy") or "")
            if not proxy_display:
                proxy_display = "Không dùng"
            created_at = user.get("createdAt") or user.get("created_at") or ""
            auth_expiry, auth_expiry_left = format_auth_expiry(source_token)
            auth_expiry_ts = get_jwt_exp_timestamp(source_token)

            row = {
                "email": email,
                "fullName": str(user.get("fullName", "") or ""),
                "userId": str(user.get("_id", "") or ""),
                "auth": source_token,
                "authExpiry": auth_expiry,
                "authExpiryLeft": auth_expiry_left,
                "authExpiryTs": int(auth_expiry_ts) if auth_expiry_ts else 0,
                "bankInfo": bank_info,
                "ip": exit_ip or str(user.get("ip", "") or ""),
                "source": source.get('cache_key') or 'manual',
                "balance": balance_str or "0",
                "pending": format_currency(pending_val) if pending_val is not None else "0",
                "bank": bank_info or "Chưa liên kết",
                "proxy": f"Socknode · {exit_ip}" if (proxy_mode == 'socknode' and exit_ip) else ("Socknode" if proxy_mode == 'socknode' else proxy_display),
                "proxy_status": "Socknode request" if proxy_mode == 'socknode' else ("Direct request" if not source.get('proxy') else "Cache proxy"),
                "proxy_mode": proxy_mode,
                "proxy_ip": exit_ip,
                "login_count": int(source.get('login_count', 0) or 0),
                "createdAt": format_date_vn(created_at) if created_at else "-",
                "mission_count": mission_count if mission_count is not None else 0,
                "mission_count_error": mission_count_err or "",
            }
            return row, None
        except Exception as e:
            return None, {"index": idx, "error": str(e)}

    # Chay song song de tranh Cloudflare 524 (origin timeout ~100s).
    max_workers = min(16, max(1, len(auth_sources)))
    with concurrent.futures.ThreadPoolExecutor(max_workers=max_workers) as pool:
        futures = {pool.submit(_check_one, (idx, src)): idx for idx, src in enumerate(auth_sources, start=1)}
        for fut in concurrent.futures.as_completed(futures):
            row, err = fut.result()
            if row is not None:
                rows.append(row)
            if err is not None:
                errors.append(err)

    # Giu thu tu theo index de frontend hien thi on dinh
    rows.sort(key=lambda r: auth_sources.index(next((s for s in auth_sources if s.get('token') == r.get('auth')), auth_sources[0])) if rows else 0)
    errors.sort(key=lambda e: e.get('index', 0))

    return jsonify({
        "success": bool(rows),
        "rows": rows,
        "errors": errors,
        "from_cache": not bool(auths),
        "total_auths": len(auth_sources),
        "expired_auths_removed": expired_auths_removed,
    })


@app.route('/api/check-balance', methods=['POST'])
@admin_required
def check_balance():
    data = request.json or {}
    email_input = data.get('email', '').strip()
    password_input = data.get('password', '').strip()
    system_key = data.get('system', 'tf')
    has_explicit_limit = 'limit' in data
    limit_missions = data.get('limit', LIMIT_MISSIONS)
    include_withdraw_history = bool(data.get('include_withdraw_history', False))

    # Parse email/password trước khi dùng biến
    if '|' in email_input:
        try:
            parts = email_input.split('|')
            email = parts[0].strip()
            password = parts[1].strip()
        except:
            return jsonify({"error": "Sai định dạng! Hãy nhập: email|password"}), 400
    else:
        if not email_input or not password_input:
            return jsonify({"error": "Thiếu email hoặc mật khẩu!"}), 400
        email = email_input
        password = password_input

    proxy_mode = str(data.get('proxy_mode', '')).strip().lower()
    proxy_raw = str(data.get('proxy_raw', '')).strip()
    change_ip_url = str(data.get('change_ip_url', '')).strip()
    kiot_keys = str(data.get('kiot_keys', '')).strip()
    proxy_display_mode = str(data.get('proxy_display_mode', '')).strip().lower()
    require_proxy = bool(data.get('require_proxy', False))
    refresh_auth_if_under_seconds = max(0, int(data.get('refresh_auth_if_under_seconds', 0) or 0))

    proxy_key = None
    proxy_info = None

    # Cache dùng chung toàn bộ web theo email + hệ thống
    cached_auth, cache_key = get_cached_auth(
        email,
        system_key,
        ignore_timeout=refresh_auth_if_under_seconds > 0,
    )
    if not cached_auth and refresh_auth_if_under_seconds <= 0:
        txt_source = get_auth_txt_source_for_email(email, system_key)
        if isinstance(txt_source, dict) and txt_source.get("token"):
            cached_auth = {
                "token": txt_source.get("token"),
                "user_id": txt_source.get("user_id") or _auth_jwt_payload_id(txt_source.get("token")),
                "ip": txt_source.get("ip") or "",
                "login_count": int(txt_source.get("login_count", 1) or 1),
                "timestamp": time.time(),
                "bankName": txt_source.get("bankName", ""),
                "bankAccountNumber": txt_source.get("bankAccountNumber", ""),
                "bankNameAccount": txt_source.get("bankNameAccount", ""),
                "createdAt": txt_source.get("createdAt", ""),
            }
            AUTH_CACHE[cache_key] = cached_auth

    use_cache = False

    # Kiểm tra cache trước để tái sử dụng token giữa các tab
    token = None
    user_id = None
    user = None
    login_user = None
    user_created_at = None
    fp_random = generate_fp()
    skip_proxy = False
    login_count = 0
    proxy_display = "Không dùng"

    if cached_auth:
        token = cached_auth.get("token")
        user_id = str(cached_auth.get("user_id") or _auth_jwt_payload_id(token) or "").strip() or None
        if refresh_auth_if_under_seconds > 0 and token:
            _rem = get_jwt_remaining_seconds(token)
            if _rem is not None and _rem < refresh_auth_if_under_seconds:
                AUTH_CACHE.pop(cache_key, None)
                cached_auth = None
                token = None
                use_cache = False
            else:
                use_cache = True
                login_count = int(cached_auth.get("login_count", 1))
                cached_ip = str(cached_auth.get("ip", "")).strip()
                if cached_ip:
                    proxy_display = cached_ip
                print(f"Sử dụng cache token dùng chung cho {email} ({system_key})")
        elif token:
            use_cache = True
            login_count = int(cached_auth.get("login_count", 1))
            cached_ip = str(cached_auth.get("ip", "")).strip()
            if cached_ip:
                proxy_display = cached_ip
            print(f"Sử dụng cache token dùng chung cho {email} ({system_key})")
        else:
            token = None
            use_cache = False

    need_relogin_for_ip = bool(
        token and use_cache and proxy_display_mode == 'login_ip_only' and not str((cached_auth or {}).get("ip", "")).strip()
    )

    # Nếu đã có token cache và không cần login lại (hoặc đã có IP cache), bỏ qua khởi tạo proxy cho bước đọc dữ liệu
    has_valid_cached_ip = proxy_display not in ("Không dùng", "-", "Socknode", "Khong xac dinh", "")
    if use_cache and not need_relogin_for_ip and (not require_proxy or has_valid_cached_ip):
        skip_proxy = True
    elif proxy_mode == 'thuecloud':
        try:
            static_proxies = ci_build_static_proxy(proxy_raw)
            proxy_http = static_proxies.get('http', '').replace('http://', '')
            proxy_info = {'http': proxy_http, 'location': 'Thuecloud'}
        except Exception as e:
            return jsonify({"error": str(e)}), 400
    elif proxy_mode == 'socknode':
        proxy_info = {'http': f'socknode:{email}', 'location': 'Socknode', 'session_key': email}
    elif proxy_mode == 'kiot':
        try:
            proxy_key, proxy_info, proxy_errors = get_new_proxy(user_kiot_keys=kiot_keys or None)
        except KiotProxyCooldown as e:
            return jsonify({
                "error": str(e),
                "wait_seconds": e.wait_seconds
            }), 429
        if proxy_info is None:
            error_detail = "\n".join(proxy_errors)
            status_code = 400 if any("hết hạn" in str(err).lower() or "KEY_EXPIRED" in str(err) for err in proxy_errors) else 500
            return jsonify({
                "error": "Không lấy được proxy KiotProxy!\n" + f"Chi tiết:\n{error_detail}"
            }), status_code
        masked_key = mask_proxy_key_for_log(proxy_key) if proxy_key else "?"
        print(f"[KiotProxy] Key dùng: {masked_key} cho {email} ({system_key})")

    if proxy_display_mode != 'login_ip_only' and proxy_display == "Không dùng":
        proxy_display = sanitize_proxy_display(proxy_info.get("http", "Không dùng") if proxy_info else "Không dùng")

    config = SYSTEMS[system_key]

    if not skip_proxy and proxy_mode == 'socknode':
        try:
            session, socknode_ip = create_socknode_session(verify_ip=True, session_key=email)
        except Exception as e:
            return jsonify({"error": f"Socknode lỗi: {e}"}), 500
        if socknode_ip:
            proxy_display = socknode_ip
        else:
            try:
                socknode_ip = get_public_ip_via_proxies(session.proxies, timeout=4) or ""
            except Exception:
                socknode_ip = ""
            if socknode_ip:
                proxy_display = socknode_ip
            else:
                proxy_display = "Socknode"
    else:
        session = requests.Session()
        session.trust_env = False
        if not skip_proxy and proxy_info:
            if proxy_mode == 'thuecloud':
                proxies = ci_build_static_proxy(proxy_info["http"])
            else:
                proxies = {"http": "http://" + proxy_info["http"], "https": "http://" + proxy_info["http"]}
            session.proxies.update(proxies)
    session.headers.update({
        "accept": "application/json, text/plain, */*",
        "content-type": "application/json",
        "api_key": config["api_key"],
        "user-agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)",
        "origin": config["origin"],
        "referer": config["referer"],
    })

    # Chỉ login lại lấy IP khi chế độ hiển thị bắt buộc login_ip_only mà cache chưa có IP
    if need_relogin_for_ip:
        try:
            auth_resp, auth_json, proxy_info, retry_proxy_key = traffic_login_with_proxy_retry(
                session, config, email, password, fp_random,
                proxy_mode=proxy_mode,
                proxy_info=proxy_info,
                change_ip_url=change_ip_url,
                kiot_keys=kiot_keys or None,
                max_attempts=2,
                timeout=15,
            )
            if retry_proxy_key:
                proxy_key = retry_proxy_key
            extracted_ip = extract_login_ip(auth_json, auth_resp.text or "")
            if extracted_ip:
                proxy_display = extracted_ip
                save_auth_cache(
                    email,
                    system_key,
                    token,
                    login_count=login_count,
                    ip=proxy_display,
                    timestamp=cached_auth.get("timestamp", time.time()),
                    password=password,
                )
            elif proxy_display_mode == 'login_ip_only':
                proxy_display = "-"
        except Exception:
            if proxy_display_mode == 'login_ip_only':
                proxy_display = "-"

    # Nếu không có token từ cache, đăng nhập bình thường
    if not token:
        try:
            auth_resp, auth_json, proxy_info, retry_proxy_key = traffic_login_with_proxy_retry(
                session, config, email, password, fp_random,
                proxy_mode=proxy_mode,
                proxy_info=proxy_info,
                change_ip_url=change_ip_url,
                kiot_keys=kiot_keys or None,
                max_attempts=3,
                timeout=15,
            )
            if retry_proxy_key:
                proxy_key = retry_proxy_key
            extracted_ip = extract_login_ip(auth_json, auth_resp.text or "")
            if extracted_ip:
                proxy_display = extracted_ip
            elif proxy_display_mode == 'login_ip_only':
                proxy_display = "-"
        except Exception as e:
            return jsonify({"error": f"Lỗi đăng nhập: {e}"}), 500

        auth_data = auth_json.get("data", {}) if isinstance(auth_json, dict) else {}
        token = auth_data.get("access_token") or auth_data.get("token") or auth_data.get("tokens")
        user = auth_data.get("user") if isinstance(auth_data.get("user"), dict) else {}
        login_user = dict(user) if isinstance(user, dict) else {}
        if proxy_display_mode == 'login_ip_only' and proxy_display == "-":
            user_login_ip = str(user.get("ipLogin", "")).strip() if isinstance(user, dict) else ""
            if user_login_ip:
                proxy_display = user_login_ip
        user_id = user.get("_id") if isinstance(user, dict) else None
        user_created_at = user.get("createdAt") or user.get("created_at")

        if not token:
            err_msg = auth_json.get("message", "Đăng nhập thất bại!")
            update_blocked_account_balance_to_google_sheet(email, err_msg)
            return jsonify({"error": err_msg}), 500

        prev_login_count = int((cached_auth or {}).get("login_count", 0))
        login_count = prev_login_count + 1

        save_auth_cache(email, system_key, token, login_count=login_count, ip=proxy_display, user_id=user_id, password=password, bank=extract_bank_fields_from_user(user) if isinstance(user, dict) else None, createdAt=user_created_at)
        print(f"Đã lưu cache token dùng chung cho {email} ({system_key})")

    step_timeout = 8
    if require_proxy:
        max_mission_limit = max(min(int(limit_missions or 50), 100), 50)
        mission_max_age_days = 3
        skip_mission_urls = True
    elif has_explicit_limit:
        max_mission_limit = min(max(int(limit_missions or 0), 0), 100)
        mission_max_age_days = None
        skip_mission_urls = False
    else:
        max_mission_limit = 0
        mission_max_age_days = None
        skip_mission_urls = False

    user_id = str(
        user_id
        or (login_user or {}).get("_id")
        or (cached_auth or {}).get("user_id")
        or _auth_jwt_payload_id(token)
        or ""
    ).strip() or None

    def make_read_session():
        read_session = requests.Session()
        read_session.trust_env = False
        read_session.headers.update(session.headers)
        try:
            from requests.adapters import HTTPAdapter
            _read_adapter = HTTPAdapter(pool_connections=16, pool_maxsize=32)
            read_session.mount("https://", _read_adapter)
            read_session.mount("http://", _read_adapter)
        except Exception:
            pass
        return read_session

    def _run_balance_reads(active_token, initial_user, initial_user_id, timeout_sec=6, mission_budget_sec=18):
        need_check_auth = not (
            isinstance(initial_user, dict)
            and initial_user.get("_id")
            and (initial_user.get("createdAt") or initial_user.get("created_at"))
            and any(extract_bank_fields_from_user(initial_user).values())
        )
        with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
            user_fut = (
                pool.submit(get_auth_user_with_retry, make_read_session(), active_token, system_key, timeout_sec, 1, 0.3)
                if need_check_auth else None
            )
            bal_fut = pool.submit(
                get_balance_and_bank, make_read_session(), active_token, system_key, initial_user, timeout_sec, "0", 1
            )
            pend_fut = pool.submit(
                get_pending_amount, make_read_session(), active_token, system_key, timeout_sec
            )
            mc_fut = pool.submit(
                get_mission_count, make_read_session(), active_token, system_key, timeout_sec
            )
            ms_fut = (
                pool.submit(
                    get_missions, make_read_session(), active_token, initial_user_id, system_key,
                    max_mission_limit, timeout_sec, mission_budget_sec,
                    mission_max_age_days, skip_mission_urls,
                )
                if (max_mission_limit > 0 and initial_user_id) else None
            )
            hist_fut = (
                pool.submit(
                    get_withdraw_history, make_read_session(), active_token, system_key, 10, timeout_sec
                )
                if include_withdraw_history else None
            )

            f_user, f_user_err = user_fut.result() if user_fut else (initial_user or {}, None)
            f_bal_str, f_bank = bal_fut.result()
            f_pend_val, f_pend_ep, f_pend_err = pend_fut.result()
            f_mc, f_mc_err = mc_fut.result()
            if ms_fut is not None:
                f_ms_rows, f_ms_err = ms_fut.result()
            else:
                f_ms_rows, f_ms_err = [], None
            if hist_fut is not None:
                f_hist_rows, f_hist_err = hist_fut.result()
            else:
                f_hist_rows, f_hist_err = [], None

        if initial_user:
            fresh_u = f_user if isinstance(f_user, dict) else {}
            merged_u = dict(initial_user)
            merged_u.update({k: v for k, v in fresh_u.items() if v not in (None, "", {}, [])})
            for k in ("paymentMissionSpam", "paymentMissionSpamTeam", "paymentInfo", "payment", "bank"):
                prev_v = initial_user.get(k)
                lat_v = fresh_u.get(k)
                if isinstance(prev_v, dict) and isinstance(lat_v, dict):
                    mv = dict(prev_v)
                    mv.update({field: val for field, val in lat_v.items() if val not in (None, "", {}, [])})
                    merged_u[k] = mv
            f_user = merged_u

        resolved_uid = str((f_user or {}).get("_id") or initial_user_id or _auth_jwt_payload_id(active_token) or "").strip() or None
        if isinstance(f_user, dict) and resolved_uid and not f_user.get("_id"):
            f_user["_id"] = resolved_uid

        f_bank = _merge_bank(f_bank, extract_bank_fields_from_user(f_user if isinstance(f_user, dict) else {}))
        if ms_fut is None and max_mission_limit > 0:
            if resolved_uid:
                f_ms_rows, f_ms_err = get_missions(
                    make_read_session(), active_token, resolved_uid, system_key,
                    max_mission_limit, step_timeout=timeout_sec, stats_budget_sec=mission_budget_sec,
                    max_age_days=mission_max_age_days, skip_url_lookup=skip_mission_urls,
                )
            else:
                f_ms_rows, f_ms_err = [], "Không lấy được user_id từ token"

        return (
            f_user, f_user_err, resolved_uid,
            f_bal_str, f_bank,
            f_pend_val, f_pend_ep, f_pend_err,
            f_mc, f_mc_err,
            f_ms_rows, f_ms_err,
            f_hist_rows, f_hist_err,
        )

    (
        user, user_err, user_id,
        balance_str, bank,
        pending_val, pending_ep, pending_err,
        mission_count, mission_count_err,
        missions_rows, missions_err,
        withdraw_history_rows, withdraw_history_err,
    ) = _run_balance_reads(token, login_user, user_id, timeout_sec=step_timeout, mission_budget_sec=18)

    pending_str = format_currency(pending_val) if pending_val is not None else "?"
    user_created_at = (user.get("createdAt") or user.get("created_at")) if isinstance(user, dict) else user_created_at

    # Nếu token trong cache đã hết hạn thì tự lấy proxy mới + login lại
    if use_cache and (user_err == "AUTH_EXPIRED" or missions_err == "AUTH_EXPIRED" or mission_count_err == "AUTH_EXPIRED"):
        print(f"🔄 Token hết hạn cho {email} ({system_key}) - tự động login lại với proxy mới")
        AUTH_CACHE.pop(cache_key, None)

        socknode_relogin = False
        if proxy_mode == 'thuecloud':
            try:
                static_proxies = ci_build_static_proxy(proxy_raw)
                proxy_http = static_proxies.get('http', '').replace('http://', '')
                proxy_info = {'http': proxy_http, 'location': 'Thuecloud'}
            except Exception as e:
                return jsonify({"error": str(e)}), 400
        elif proxy_mode == 'socknode':
            try:
                session, socknode_ip = create_socknode_session(verify_ip=True, session_key=email)
            except Exception as e:
                return jsonify({"error": f"Socknode lỗi: {e}"}), 500
            if socknode_ip:
                proxy_display = socknode_ip
            socknode_relogin = True
        elif proxy_mode:
            try:
                proxy_key, proxy_info, proxy_errors = get_new_proxy(user_kiot_keys=kiot_keys or None)
            except KiotProxyCooldown as e:
                return jsonify({
                    "error": str(e),
                    "wait_seconds": e.wait_seconds
                }), 429
            if proxy_info is None:
                error_detail = "\n".join(proxy_errors)
                return jsonify({
                    "error": "Token hết hạn và không lấy được proxy mới!\n" + f"Chi tiết:\n{error_detail}"
                }), 500

        if not socknode_relogin:
            session = requests.Session()
            session.trust_env = False
            if proxy_info:
                if proxy_mode == 'thuecloud':
                    proxies = ci_build_static_proxy(proxy_info["http"])
                else:
                    proxies = {"http": "http://" + proxy_info["http"], "https": "http://" + proxy_info["http"]}
                session.proxies.update(proxies)

        session.headers.update({
            "accept": "application/json, text/plain, */*",
            "content-type": "application/json",
            "api_key": config["api_key"],
            "user-agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)",
            "origin": config["origin"],
            "referer": config["referer"],
        })

        try:
            auth_resp, auth_json, proxy_info, retry_proxy_key = traffic_login_with_proxy_retry(
                session, config, email, password, fp_random,
                proxy_mode=proxy_mode,
                proxy_info=proxy_info,
                change_ip_url=change_ip_url,
                kiot_keys=kiot_keys or None,
                max_attempts=3,
                timeout=15,
            )
            if retry_proxy_key:
                proxy_key = retry_proxy_key
            extracted_ip = extract_login_ip(auth_json, auth_resp.text or "")
            if extracted_ip:
                proxy_display = extracted_ip
            elif proxy_display_mode == 'login_ip_only':
                proxy_display = "-"
        except Exception as e:
            return jsonify({"error": f"Lỗi đăng nhập lại: {e}"}), 500

        auth_data = auth_json.get("data", {}) if isinstance(auth_json, dict) else {}
        token = auth_data.get("access_token") or auth_data.get("token") or auth_data.get("tokens")
        user = auth_data.get("user") if isinstance(auth_data.get("user"), dict) else {}
        login_user = dict(user) if isinstance(user, dict) else login_user
        if proxy_display_mode == 'login_ip_only' and proxy_display == "-":
            user_login_ip = str(user.get("ipLogin", "")).strip() if isinstance(user, dict) else ""
            if user_login_ip:
                proxy_display = user_login_ip
        user_id = user.get("_id") if isinstance(user, dict) else _auth_jwt_payload_id(token)
        user_created_at = user.get("createdAt") or user.get("created_at")

        if not token:
            err_msg = auth_json.get("message", "Đăng nhập lại thất bại!")
            update_blocked_account_balance_to_google_sheet(email, err_msg)
            return jsonify({"error": err_msg}), 500

        prev_login_count = int((cached_auth or {}).get("login_count", 0))
        login_count = max(login_count, prev_login_count) + 1
        use_cache = False
        skip_proxy = False

        save_auth_cache(email, system_key, token, login_count=login_count, ip=proxy_display, user_id=user_id, password=password, bank=extract_bank_fields_from_user(user) if isinstance(user, dict) else None, createdAt=user_created_at)

        (
            user, user_err, user_id,
            balance_str, bank,
            pending_val, pending_ep, pending_err,
            mission_count, mission_count_err,
            missions_rows, missions_err,
            withdraw_history_rows, withdraw_history_err,
        ) = _run_balance_reads(token, login_user, user_id, timeout_sec=6, mission_budget_sec=18)
        pending_str = format_currency(pending_val) if pending_val is not None else "?"
        user_created_at = (user.get("createdAt") or user.get("created_at")) if isinstance(user, dict) else user_created_at

    if proxy_display_mode == 'login_ip_only' and proxy_display in {"Không dùng", ""}:
        proxy_display = "-"

    bank = _merge_bank(bank, _bank_from_cache(cached_auth))
    if not user_created_at and isinstance(cached_auth, dict):
        user_created_at = cached_auth.get('createdAt')
    if token:
        save_auth_cache(email, system_key, token, ip=proxy_display, user_id=user_id, bank=bank, createdAt=user_created_at)
    bank_str = _format_bank_str(bank)

    masked_key_used = mask_proxy_key_for_log(proxy_key) if proxy_mode == 'kiot' and proxy_key else None

    _sheet_balance_val = _get_effective_sheet_balance(balance_str, pending_val)
    sheet_updated, sheet_result = update_balance_to_google_sheet_async(email, _sheet_balance_val)

    unapproved_mission_count, unapproved_mission_total = _summarize_unapproved_missions_3d(missions_rows)
    sheet_col_e_updated = False
    sheet_col_e_value = ""
    if require_proxy and missions_err is None:
        sheet_col_e_updated, sheet_col_e_value = update_unapproved_total_to_google_sheet_async(
            email, unapproved_mission_total
        )

    return jsonify({
        "balance": balance_str,
        "pending": pending_str,
        "bank": bank_str,
        "proxy": proxy_display,
        "proxy_location": proxy_info.get("location", "N/A") if proxy_info else "N/A",
        "proxy_key_used": masked_key_used,
        "fp": fp_random,
        "token": token,
        "createdAt": format_date_vn(user_created_at) if user_created_at else "",
        "user": user,
        "missions": missions_rows,
        "missions_error": missions_err,
        "withdraw_history": withdraw_history_rows,
        "withdraw_history_error": withdraw_history_err,
        "from_cache": use_cache,
        "skip_proxy": skip_proxy,
        "login_count": login_count,
        "mission_count": mission_count if mission_count is not None else 0,
        "mission_count_error": mission_count_err or "",
        "unapproved_mission_count": unapproved_mission_count if missions_err is None else None,
        "unapproved_mission_total": unapproved_mission_total if missions_err is None else None,
        "sheet_updated": bool(sheet_updated),
        "sheet_balance": str(sheet_result or ""),
        "sheet_col_e_updated": bool(sheet_col_e_updated),
        "sheet_col_e_balance": str(sheet_col_e_value or ""),
    })

LINK_MISSIONS_USER_ID = ""


@app.route('/api/link-missions', methods=['POST'])
@admin_required
def link_missions_api():
    try:
        data = request.json or {}
        token = str(data.get('authorization', '')).strip()
        system_key = str(data.get('system', 'tf')).strip()
        limit_missions = min(max(int(data.get('limit', 10000) or 10000), 1), 10000)
        user_id = str(data.get('user_id', LINK_MISSIONS_USER_ID)).strip() or LINK_MISSIONS_USER_ID

        if token.lower().startswith('bearer '):
            token = token[7:].strip()
        if not token:
            return jsonify({"error": "Thiếu Authorization"}), 400
        if system_key not in SYSTEMS:
            return jsonify({"error": "Hệ thống không hợp lệ"}), 400

        session = requests.Session()
        rows, err = get_missions(
            session,
            token,
            user_id,
            system_key,
            limit_missions=limit_missions,
            step_timeout=10,
            stats_budget_sec=25,
        )
        return jsonify({"missions": rows, "missions_error": err, "user_id": user_id})
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route('/api/duyet-refresh-balance', methods=['POST'])
@admin_required
def duyet_refresh_balance():
    try:
        data = request.json or {}
        token = str(data.get('authorization', '')).strip()
        system_key = str(data.get('system', 'tf')).strip()
        if token.lower().startswith('bearer '):
            token = token[7:].strip()
        if not token:
            return jsonify({"error": "Thiếu Authorization"}), 400
        if system_key not in SYSTEMS:
            return jsonify({"error": "Hệ thống không hợp lệ"}), 400

        email = str(data.get("email", "") or data.get("gmail", "") or "").strip().lower()
        cached_auth = None
        token_norm = token.strip()
        for cache_key, cached in AUTH_CACHE.items():
            if not isinstance(cache_key, tuple) or str((cached or {}).get("token", "")).strip() != token_norm:
                continue
            cache_email, cache_system = cache_key
            if cache_system != system_key:
                continue
            cached_auth = cached if isinstance(cached, dict) else None
            if not email:
                email = str(cache_email or "").strip().lower()
            break

        inferred_user_id = str(
            (cached_auth or {}).get("user_id") or _auth_jwt_payload_id(token) or ""
        ).strip() or None
        refresh_limit = min(max(int(data.get("limit", 100) if data.get("limit") is not None else 100), 0), 100)

        def _make_duyet_sess():
            s = requests.Session()
            s.trust_env = False
            return s

        with concurrent.futures.ThreadPoolExecutor(max_workers=5) as pool:
            user_fut = pool.submit(get_auth_user_with_retry, _make_duyet_sess(), token, system_key, 6, 1, 0.3)
            bal_fut = pool.submit(get_balance_and_bank, _make_duyet_sess(), token, system_key, None, 6, None, 1)
            pend_fut = pool.submit(get_pending_amount, _make_duyet_sess(), token, system_key, 6)
            mc_fut = pool.submit(get_mission_count, _make_duyet_sess(), token, system_key, 6)
            ms_fut = (
                pool.submit(
                    get_missions, _make_duyet_sess(), token, inferred_user_id, system_key,
                    refresh_limit, 8, 18
                )
                if (inferred_user_id and refresh_limit > 0) else None
            )

            user, user_err = user_fut.result()
            balance_str, _ = bal_fut.result()
            pending_val, pending_ep, pending_err = pend_fut.result()
            mission_count, mission_count_err = mc_fut.result()
            if ms_fut is not None:
                missions_rows, missions_err = ms_fut.result()
            else:
                missions_rows, missions_err = [], ""

        user_loaded = isinstance(user, dict) and bool(user)
        if not email and user_loaded:
            email = str(user.get("email", "") or "").strip().lower()
        fresh_created_at = (user.get("createdAt") or user.get("created_at") or "") if user_loaded else ""
        cached_created_at = str((cached_auth or {}).get("createdAt", "")).strip()
        created_at = fresh_created_at or cached_created_at
        bank = _merge_bank(
            extract_bank_fields_from_user(user) if user_loaded else {},
            _bank_from_cache(cached_auth),
        )
        user_id = (user.get("_id") if user_loaded else None) or inferred_user_id
        if email and (any(bank.values()) or created_at or user_id):
            save_auth_cache(email, system_key, token, user_id=user_id, bank=bank, createdAt=created_at)

        if email and balance_str is not None:
            _sheet_balance_val = _get_effective_sheet_balance(balance_str, pending_val)
            sheet_updated, sheet_result = update_balance_to_google_sheet_async(email, _sheet_balance_val)
        else:
            sheet_updated, sheet_result = (False, "Khong xac dinh duoc Gmail tu token")

        bank_str = _format_bank_str(bank)
        missions_loaded = False
        if ms_fut is not None:
            missions_loaded = missions_err is None
        elif user_id and refresh_limit > 0:
            missions_rows, missions_err = get_missions(
                _make_duyet_sess(), token, user_id, system_key,
                limit_missions=refresh_limit, step_timeout=8, stats_budget_sec=18
            )
            missions_loaded = missions_err is None

        return jsonify({
            "balance": balance_str,
            "balance_loaded": balance_str is not None,
            "pending": format_currency(pending_val) if pending_val is not None else "",
            "pending_loaded": pending_val is not None,
            "bank": bank_str,
            "bank_loaded": bool(any(bank.values())),
            "createdAt": format_date_vn(created_at) if created_at else "",
            "created_loaded": bool(created_at),
            "user": user,
            "user_loaded": user_loaded,
            "user_error": user_err or "",
            "mission_count": mission_count if mission_count is not None else None,
            "mission_count_loaded": mission_count is not None and not mission_count_err,
            "mission_count_error": mission_count_err or "",
            "missions": missions_rows,
            "missions_loaded": missions_loaded,
            "missions_error": missions_err or "",
            "sheet_updated": bool(sheet_updated),
            "sheet_balance": str(sheet_result or ""),
        })
    except Exception as e:
        return jsonify({"error": str(e)}), 500

@app.route('/api/withdraw-history', methods=['POST'])
@admin_required
def withdraw_history_api():
    data = request.json or {}
    token = str(data.get('token', '')).strip()
    system_key = str(data.get('system', 'tf')).strip()
    limit = min(max(int(data.get('limit', 10) or 10), 1), 10)

    if not token:
        return jsonify({"error": "Thiếu token"}), 400
    if system_key not in SYSTEMS:
        return jsonify({"error": "Hệ thống không hợp lệ"}), 400

    session = requests.Session()
    rows, err = get_withdraw_history(session, token, system_key, limit=limit, step_timeout=CHECK_BALANCE_STEP_TIMEOUT)
    return jsonify({"history": rows, "error": err})


# ================== RÚT TIỀN ==================
@app.route('/ruttien')
@admin_required
def ruttien_page():
    return render_template('ruttien.html')

@app.route('/api/withdraw', methods=['POST'])
@admin_required
def withdraw():
    data = request.json
    email_input = data.get('email', '').strip()
    password_input = data.get('password', '').strip()
    system_key = data.get('system', 'tf')
    proxy_mode = str(data.get('proxy_mode', 'kiot')).strip().lower()
    use_existing_token = data.get('use_existing_token', False)
    existing_token = data.get('existing_token', '')

    # Parse email|password
    if '|' in email_input:
        try:
            parts = email_input.split('|')
            email = parts[0].strip()
            password = parts[1].strip()
        except:
            return jsonify({"error": "Sai định dạng! Hãy nhập: email|password"}), 400
    else:
        if not email_input:
            return jsonify({"error": "Thiếu email!"}), 400
        email = email_input
        password = password_input if password_input else ''

    # Get proxy by per-tab mode
    proxy_key, proxy_info, proxy_errors = get_proxy_from_global_settings(proxy_mode)
    if proxy_info is None:
        error_detail = "\n".join(proxy_errors)
        return jsonify({
            "error": "Không lấy được proxy!\n" + f"Chi tiết:\n{error_detail}"
        }), 500

    session = requests.Session()
    if proxy_mode == 'thuecloud':
        # proxy_info["http"] = "host:port:user:pass" → build lại
        proxies = ci_build_static_proxy(proxy_info["http"])
    else:
        # Kiot: proxy_info["http"] = "host:port" → thêm prefix
        proxies = {"http": "http://" + proxy_info["http"], "https": "http://" + proxy_info["http"]}
    session.proxies.update(proxies)
    config = SYSTEMS[system_key]
    session.headers.update({
        "accept": "application/json, text/plain, */*",
        "content-type": "application/json",
        "api_key": config["api_key"],
        "user-agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)",
        "origin": config["origin"],
        "referer": config["referer"],
    })

    token = None
    cached_auth, _ = get_cached_auth(email, system_key)

    # Ưu tiên token truyền từ frontend, sau đó tới cache dùng chung toàn web
    if use_existing_token and str(existing_token).strip():
        token = str(existing_token).strip()
        save_auth_cache(email, system_key, token)
    elif cached_auth:
        token = cached_auth.get("token")
        print(f"Rút tiền dùng cache token chung cho {email} ({system_key})")
    else:
        # Login to get token
        fp_random = generate_fp()
        auth_payload = {"email": email, "password": password, "fp": fp_random}
        auth_url = config["api"] + "/api/v1/auth/login"

        try:
            cfg_proxy = load_global_proxy_settings() if proxy_mode == "thuecloud" else {}
            auth_resp, auth_json, proxy_info, retry_proxy_key = traffic_login_with_proxy_retry(
                session, config, email, password, fp_random,
                proxy_mode=proxy_mode,
                proxy_info=proxy_info,
                change_ip_url=str(cfg_proxy.get("change_ip_url", "") or "").strip(),
                max_attempts=3,
                timeout=20,
            )
            if retry_proxy_key:
                proxy_key = retry_proxy_key
        except Exception as e:
            return jsonify({"error": f"Lỗi đăng nhập: {e}"}), 500

        # Get token
        try:
            data_auth = auth_json.get("data") or {}
            token = (
                data_auth.get("access_token")
                or data_auth.get("accessToken")
                or data_auth.get("token")
                or data_auth.get("tokens")
            )
        except Exception:
            token = None

        if not token:
            err_msg = auth_json.get("message", "Đăng nhập thất bại!")
            return jsonify({"error": err_msg}), 500

        login_user = data_auth.get("user") if isinstance(data_auth, dict) else None
        save_new_login_auth_cache(
            email, system_key, token,
            password=password,
            bank=extract_bank_fields_from_user(login_user) if isinstance(login_user, dict) else None,
        )

    # CheckAuth + Get withdrawable amount song song
    check_auth_url = f"{config['api']}/api/v1/auth/checkAuth"
    paid_url = f"{config['api']}/api/v1/payment-mission-spam/paid"
    check_headers = {
        "accept": "application/json, text/plain, */*",
        "api_key": config["api_key"],
        "authorization": f"Bearer {token}",
        "origin": config["origin"],
        "referer": config["referer"],
    }

    def _make_w_sess():
        s = requests.Session()
        s.trust_env = False
        s.proxies.update(session.proxies)
        return s

    def _fetch_check_auth():
        try:
            r = _make_w_sess().get(check_auth_url, headers=check_headers, timeout=12, verify=False)
            cj = r.json()
            ok = (r.status_code == 200 and isinstance(cj, dict) and cj.get("message") == "Verified")
            u_info = None
            if isinstance(cj, dict):
                u_info = cj.get("user")
                if not isinstance(u_info, dict):
                    d_obj = cj.get("data")
                    u_info = (d_obj.get("user") if isinstance(d_obj, dict) and isinstance(d_obj.get("user"), dict) else (d_obj if isinstance(d_obj, dict) else None))
            return ok, u_info, cj
        except Exception:
            return False, None, {}

    def _fetch_paid():
        try:
            r = _make_w_sess().get(paid_url, headers=check_headers, timeout=12, verify=False)
            pj = r.json()
            tot = (pj or {}).get("data", {}).get("totalAmountCanWithdraw")
            if isinstance(tot, (int, float)):
                return f"{int(tot):,}".replace(",", ".")
        except Exception:
            pass
        return "0"

    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as w_pool:
        ca_fut = w_pool.submit(_fetch_check_auth)
        pd_fut = w_pool.submit(_fetch_paid)
        ok_auth, user_info, check_json = ca_fut.result()
        amount_str = pd_fut.result()

    # Try withdraw
    bank_line = ""
    withdraw_message = ""
    if ok_auth and isinstance(user_info, dict):
        bank_fields = extract_bank_fields_from_user(user_info)
        if not all([bank_fields.get("bankName"), bank_fields.get("bankAccountNumber"), bank_fields.get("bankNameAccount")]) and isinstance(check_json, dict):
            check_bank_fields = extract_bank_fields_from_user(check_json)
            if check_bank_fields.get("bankName"):
                bank_fields["bankName"] = check_bank_fields.get("bankName", "")
            if check_bank_fields.get("bankAccountNumber"):
                bank_fields["bankAccountNumber"] = check_bank_fields.get("bankAccountNumber", "")
            if check_bank_fields.get("bankNameAccount"):
                bank_fields["bankNameAccount"] = check_bank_fields.get("bankNameAccount", "")

        bankName = bank_fields.get("bankName", "")
        bankAccountNumber = bank_fields.get("bankAccountNumber", "")
        bankNameAccount = bank_fields.get("bankNameAccount", "")
        bankNameFull = get_full_bank_name(bankName)
        bank_line = f"{bankNameFull} | {bankAccountNumber} | {bankNameAccount}".strip(" |")
        if token:
            save_auth_cache(email, system_key, token, bank=bank_fields)

        if bankName and bankAccountNumber and bankNameAccount:
            withdraw_url = f"{config['api']}/api/v1/payment-mission-spam"
            withdraw_headers = {
                "accept": "application/json, text/plain, */*",
                "api_key": config.get("api_key_withdraw", config["api_key"]),
                "authorization": f"Bearer {token}",
                "origin": config["origin"],
                "referer": config["referer"],
                "content-type": "application/json",
            }
            withdraw_payload = {
                "infoPayment": {
                    "bankName": bankName,
                    "bankAccountNumber": bankAccountNumber,
                    "bankNameAccount": bankNameAccount
                }
            }
            try:
                withdraw_resp = session.post(withdraw_url, headers=withdraw_headers, json=withdraw_payload, timeout=20)
                withdraw_json = withdraw_resp.json()
                if (withdraw_resp.status_code == 200) and (isinstance(withdraw_json, dict) and withdraw_json.get("status") in (1, True)):
                    # Rút thành công
                    return jsonify({
                        "amount": amount_str,
                        "bank": bank_line,
                        "message": "Rút tiền thành công!"
                    })
                else:
                    withdraw_message = withdraw_json.get("message", "Rút tiền thất bại")
            except Exception as e:
                withdraw_message = f"Lỗi rút: {e}"
        else:
            withdraw_message = "Thiếu thông tin ngân hàng"
    else:
        withdraw_message = "Không lấy được thông tin ngân hàng"

    # Xử lý khi rút thất bại
    msg_lower = withdraw_message.lower()
    if "150,000" in msg_lower or "150000" in msg_lower or "tối thiểu" in msg_lower:
        # Lấy pending amount
        pending_url = f"{config['api']}/api/v1/payment-mission-spam/pendingPayment"
        pending_headers = {
            "accept": "application/json, text/plain, */*",
            "api_key": config.get("api_key_pending", config.get("api_key_withdraw", config["api_key"])),
            "authorization": f"Bearer {token}",
            "origin": config["origin"],
            "referer": config["referer"],
        }
        try:
            pending_resp = session.get(pending_url, headers=pending_headers, timeout=12)
            pending_json = pending_resp.json()
            if isinstance(pending_json, dict) and pending_json.get("status") in (1, True):
                pending_val = pending_json.get("data")
                if isinstance(pending_val, (int, float)):
                    pending_str = f"{int(pending_val):,}".replace(",", ".")
                    return jsonify({
                        "amount": amount_str,
                        "pending": pending_str,
                        "message": "Đã rút"
                    })
        except Exception:
            pass
        
        return jsonify({
            "amount": amount_str,
            "message": "Đã rút"
        })
    else:
        # Hiển thị tiền và bank
        return jsonify({
            "amount": amount_str,
            "bank": bank_line,
            "message": withdraw_message
        })



@app.route('/api/withdraw_all', methods=['POST'])
@admin_required
def withdraw_all():
    data = request.json
    proxy_mode = str(data.get('proxy_mode', 'kiot')).strip().lower()

    # Check if single account or batch
    is_single = data.get('is_single', False)
    
    if is_single:
        # Single account mode - use existing logic
        account = data.get('account', '')
        system_key = data.get('system', 'tf')

        if not account or '|' not in account:
            return jsonify({"error": "Sai định dạng! Hãy nhập: email|password"}), 400

        parts = account.split('|')
        email = parts[0].strip()
        password = parts[1].strip()

        # Call single withdraw logic
        try:
            result = process_single_withdraw(email, password, system_key, proxy_mode=proxy_mode)
        except KiotProxyCooldown as e:
            wait_seconds = int(getattr(e, 'wait_seconds', 0) or 0)
            return jsonify({
                "error": str(e),
                "wait_seconds": wait_seconds,
                "wait_seconds_raw": max(0, wait_seconds - 2)
            }), 429
        return jsonify(result)
    
    # Batch mode - process multiple accounts
    accounts = data.get('accounts', [])
    system_key = data.get('system', 'tf')
    proxy_mode = str(data.get('proxy_mode', 'kiot')).strip().lower()
    delay_min = data.get('delay_min', 1)
    delay_max = data.get('delay_max', 3)
    start_delay = data.get('start_delay', False)
    
    if not accounts:
        return jsonify({"error": "Không có tài khoản nào!"}), 400
    
    # Convert system_key for tf_team
    if system_key == 'tf_team':
        team_mode = True
        system_key = 'tf'
    else:
        team_mode = False
    
    results = []
    
    # Start delay is now handled on frontend for real-time updates
    
    for idx, account_line in enumerate(accounts):
        account_line = account_line.strip()
        if not account_line or account_line.startswith('#'):
            continue
            
        if '|' not in account_line:
            results.append({
                "email": account_line,
                "system": system_key,
                "amount": "-",
                "bank": "-",
                "status": "❌ Sai định dạng"
            })
            continue
        
        try:
            parts = account_line.split('|')
            email = parts[0].strip()
            password = parts[1].strip()
        except:
            results.append({
                "email": account_line,
                "system": system_key,
                "amount": "-",
                "bank": "-",
                "status": "❌ Sai định dạng"
            })
            continue
        
        # Process this account
        try:
            result = process_single_withdraw(email, password, system_key, team_mode, proxy_mode=proxy_mode)
        except KiotProxyCooldown as e:
            wait_seconds = int(getattr(e, 'wait_seconds', 0) or 0)
            if len(accounts) == 1:
                return jsonify({
                    "error": str(e),
                    "wait_seconds": wait_seconds,
                    "wait_seconds_raw": max(0, wait_seconds - 2)
                }), 429
            results.append({
                "email": email,
                "system": system_key,
                "amount": "-",
                "bank": "-",
                "status": f"⏳ {str(e)}",
                "wait_seconds": wait_seconds,
                "wait_seconds_raw": max(0, wait_seconds - 2)
            })
            continue

        # Handle error case
        if 'error' in result:
            results.append({
                "email": email,
                "system": system_key,
                "amount": "-",
                "bank": "-",
                "status": f"❌ {result.get('error', 'Lỗi')}",
                "wait_seconds": result.get('wait_seconds'),
                "wait_seconds_raw": result.get('wait_seconds_raw')
            })
        else:
            results.append({
                "email": email,
                "system": system_key,
                "amount": result.get('amount', '-'),
                "bank": result.get('bank', '-'),
                "status": result.get('status', result.get('message', '-')),
                "wait_seconds": result.get('wait_seconds'),
                "wait_seconds_raw": result.get('wait_seconds_raw')
            })
        
        # Delay between accounts (except last)
        # Removed - now handled on frontend for real-time updates
    
    return jsonify({"results": results})

def process_single_withdraw(email, password, system_key='tf', team_mode=False, proxy_mode='kiot'):
    """Process single account withdrawal"""

    proxy_mode = str(proxy_mode or 'kiot').strip().lower()
    proxy_key = None
    proxy_info = None

    if proxy_mode == 'socknode':
        proxy_info = {'http': f'socknode:{email}', 'location': 'Socknode', 'session_key': email}
    else:
        # Get proxy by per-tab mode
        proxy_key, proxy_info, proxy_errors = get_proxy_from_global_settings(proxy_mode)
        if proxy_info is None:
            return {
                "error": "Không lấy được proxy!"
            }

    if proxy_mode == 'socknode':
        try:
            session, _socknode_ip = create_socknode_session(verify_ip=False, session_key=email)
        except Exception as e:
            return {"error": f"Socknode lỗi: {e}"}
    else:
        session = requests.Session()
        session.trust_env = False
        if proxy_mode == 'thuecloud':
            # proxy_info["http"] = "host:port:user:pass" → build lại
            proxies = ci_build_static_proxy(proxy_info["http"])
        else:
            # Kiot: proxy_info["http"] = "host:port" → thêm prefix
            proxies = {"http": "http://" + proxy_info["http"], "https": "http://" + proxy_info["http"]}
        session.proxies.update(proxies)
    config = SYSTEMS[system_key]
    session.headers.update({
        "accept": "application/json, text/plain, */*",
        "content-type": "application/json",
        "api_key": config["api_key"],
        "user-agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)",
        "origin": config["origin"],
        "referer": config["referer"],
    })
    
    token = None
    cached_auth, _ = get_cached_auth(email, system_key)
    if cached_auth:
        token = cached_auth.get("token")
        print(f"Rút hàng loạt dùng cache token chung cho {email} ({system_key})")
    else:
        # Login (traffic_login_with_proxy_retry đã tự xoay IP và retry tối đa 3 lần)
        fp_random = generate_fp()
        auth_json = None
        last_login_err = None
        try:
            cfg_proxy = load_global_proxy_settings() if proxy_mode == "thuecloud" else {}
            auth_resp, auth_json, proxy_info, retry_proxy_key = traffic_login_with_proxy_retry(
                session, config, email, password, fp_random,
                proxy_mode=proxy_mode,
                proxy_info=proxy_info,
                change_ip_url=str(cfg_proxy.get("change_ip_url", "") or "").strip(),
                max_attempts=3,
                timeout=15,
            )
            if retry_proxy_key:
                proxy_key = retry_proxy_key
            if not isinstance(auth_json, dict):
                try:
                    auth_json = auth_resp.json()
                except Exception:
                    body_preview = (auth_resp.text or '')[:220]
                    last_login_err = f"HTTP {auth_resp.status_code} không phải JSON: {body_preview}"
                    auth_json = None
        except Exception as e:
            last_login_err = str(e)

        if auth_json is None:
            return {"error": f"Lỗi đăng nhập: {last_login_err or 'không xác định'}"}

        # Get token
        try:
            data_auth = auth_json.get("data") or {}
            token = (
                data_auth.get("access_token")
                or data_auth.get("accessToken")
                or data_auth.get("token")
                or data_auth.get("tokens")
            )
        except Exception:
            token = None

        if not token:
            err_msg = auth_json.get("message", "Đăng nhập thất bại!")
            return {"error": err_msg}

        login_user = data_auth.get("user") if isinstance(data_auth, dict) else None
        save_new_login_auth_cache(
            email, system_key, token,
            password=password,
            bank=extract_bank_fields_from_user(login_user) if isinstance(login_user, dict) else None,
        )

    # CheckAuth + Get withdrawable amount song song
    check_auth_url = f"{config['api']}/api/v1/auth/checkAuth"
    paid_url = f"{config['api']}/api/v1/payment-mission-spam/paid"
    check_headers = {
        "accept": "application/json, text/plain, */*",
        "api_key": config["api_key"],
        "authorization": f"Bearer {token}",
        "origin": config["origin"],
        "referer": config["referer"],
    }

    def _make_sw_sess():
        s = requests.Session()
        s.trust_env = False
        s.proxies.update(session.proxies)
        return s

    def _sw_check_auth():
        try:
            r = _make_sw_sess().get(check_auth_url, headers=check_headers, timeout=12, verify=False)
            cj = r.json()
            ok = (r.status_code == 200 and isinstance(cj, dict) and cj.get("message") == "Verified")
            u_info = None
            if isinstance(cj, dict):
                u_info = cj.get("user")
                if not isinstance(u_info, dict):
                    d_obj = cj.get("data")
                    u_info = (d_obj.get("user") if isinstance(d_obj, dict) and isinstance(d_obj.get("user"), dict) else (d_obj if isinstance(d_obj, dict) else None))
            return ok, u_info, cj
        except Exception:
            return False, None, {}

    def _sw_paid():
        try:
            r = _make_sw_sess().get(paid_url, headers=check_headers, timeout=12, verify=False)
            pj = r.json()
            tot = (pj or {}).get("data", {}).get("totalAmountCanWithdraw")
            if isinstance(tot, (int, float)):
                return f"{int(tot):,}".replace(",", ".")
        except Exception:
            pass
        return "0"

    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as sw_pool:
        ca_fut = sw_pool.submit(_sw_check_auth)
        pd_fut = sw_pool.submit(_sw_paid)
        ok_auth, user_info, check_json = ca_fut.result()
        amount_str = pd_fut.result()
    
    # Try withdraw
    bank_line = ""
    withdraw_message = ""
    if ok_auth and isinstance(user_info, dict):
        bank_fields = extract_bank_fields_from_user(user_info)
        if not all([bank_fields.get("bankName"), bank_fields.get("bankAccountNumber"), bank_fields.get("bankNameAccount")]) and isinstance(check_json, dict):
            check_bank_fields = extract_bank_fields_from_user(check_json)
            if check_bank_fields.get("bankName"):
                bank_fields["bankName"] = check_bank_fields.get("bankName", "")
            if check_bank_fields.get("bankAccountNumber"):
                bank_fields["bankAccountNumber"] = check_bank_fields.get("bankAccountNumber", "")
            if check_bank_fields.get("bankNameAccount"):
                bank_fields["bankNameAccount"] = check_bank_fields.get("bankNameAccount", "")

        bankName = bank_fields.get("bankName", "")
        bankAccountNumber = bank_fields.get("bankAccountNumber", "")
        bankNameAccount = bank_fields.get("bankNameAccount", "")
        bankNameFull = get_full_bank_name(bankName)
        bank_line = f"{bankNameFull} | {bankAccountNumber} | {bankNameAccount}".strip(" |")
        if token:
            save_auth_cache(email, system_key, token, bank=bank_fields)

        if bankName and bankAccountNumber and bankNameAccount:
            withdraw_url = f"{config['api']}/api/v1/payment-mission-spam"
            withdraw_headers = {
                "accept": "application/json, text/plain, */*",
                "api_key": config.get("api_key_withdraw", config["api_key"]),
                "authorization": f"Bearer {token}",
                "origin": config["origin"],
                "referer": config["referer"],
                "content-type": "application/json",
            }
            withdraw_payload = {
                "infoPayment": {
                    "bankName": bankName,
                    "bankAccountNumber": bankAccountNumber,
                    "bankNameAccount": bankNameAccount
                }
            }
            try:
                withdraw_resp = session.post(withdraw_url, headers=withdraw_headers, json=withdraw_payload, timeout=20)
                withdraw_json = withdraw_resp.json()
                if (withdraw_resp.status_code == 200) and (isinstance(withdraw_json, dict) and withdraw_json.get("status") in (1, True)):
                    return {
                        "amount": amount_str,
                        "bank": bank_line,
                        "status": f"✅ Đã rút {amount_str}đ"
                    }
                else:
                    withdraw_message = withdraw_json.get("message", "Rút tiền thất bại")
            except Exception as e:
                withdraw_message = f"Lỗi rút: {e}"
        else:
            withdraw_message = "Thiếu thông tin ngân hàng"
    else:
        withdraw_message = "Không lấy được thông tin ngân hàng"

    # Xử lý khi rút thất bại
    msg_lower = withdraw_message.lower()
    if "150,000" in msg_lower or "150000" in msg_lower or "tối thiểu" in msg_lower:
        # Lấy pending amount
        pending_url = f"{config['api']}/api/v1/payment-mission-spam/pendingPayment"
        pending_headers = {
            "accept": "application/json, text/plain, */*",
            "api_key": config.get("api_key_pending", config.get("api_key_withdraw", config["api_key"])),
            "authorization": f"Bearer {token}",
            "origin": config["origin"],
            "referer": config["referer"],
        }
        try:
            pending_resp = session.get(pending_url, headers=pending_headers, timeout=20)
            pending_json = pending_resp.json()
            if isinstance(pending_json, dict) and pending_json.get("status") in (1, True):
                pending_val = pending_json.get("data")
                if isinstance(pending_val, (int, float)):
                    pending_str = f"{int(pending_val):,}".replace(",", ".")
                    return {
                        "amount": amount_str,
                        "bank": bank_line,
                        "pending": pending_str,
                        "status": f"Đã rút {amount_str}đ (Chờ duyệt {pending_str}đ)"
                    }
        except Exception:
            pass
        
        return {
            "amount": amount_str,
            "bank": bank_line,
            "status": withdraw_message
        }
    else:
        return {
            "amount": amount_str,
            "bank": bank_line,
            "status": withdraw_message
        }

# ================== NOP NHIEM VU API ==================


# Hàm lấy IP public
def get_public_ip(session=None):
    try:
        # Thử lấy IP từ các service
        ip_services = [
            "https://api.ipify.org?format=json",
            "https://ifconfig.me/ip",
            "https://icanhazip.com"
        ]
        http = session or requests
        for service in ip_services:
            try:
                resp = http.get(service, timeout=5)
                if resp.status_code == 200:
                    text = resp.text.strip()
                    if text.startswith('{'):
                        import json
                        return json.loads(text).get('ip', text)
                    return text
            except:
                continue
    except:
        pass
    return "unknown"

# ================== NOP NHIEM VU - Up Links Functions ==================
NOP_AUTH_ACCOUNT_GAP_SECONDS = 15

NOP_SYSTEMS = {
    "tf": {
        "api": "https://api.traffic90.com",
        "origin": "https://traffic90.com",
        "referer": "https://traffic90.com",
        "api_keys_add_update": [""],
        "api_key_check_trom": "",
        "add_path": "/api/v1/worker-spam/add-worker-mission-spam",
        "update_path": "/api/v1/worker-spam/update-status/{mid}",
    }
}

def nop_generate_fp(length=20):
    return ''.join(random.choice(string.ascii_letters + string.digits) for _ in range(length))

def nop_build_headers(api_key, bearer_token=None, content_json=False, origin=None, referer=None):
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

def nop_is_transient_network_error(error):
    msg = str(error or '').lower()
    markers = (
        'remotedisconnected', 'connection aborted', 'connection reset',
        'connection broken', 'max retries', 'eof occurred', 'unexpected_eof',
        'chunkedencoding', 'timed out', 'timeout', 'temporarily',
        'service unavailable', 'bad gateway', 'gateway timeout',
    )
    return any(m in msg for m in markers)


def nop_read_json_safe(resp):
    status = resp.status_code
    preview = (resp.text or "")[:200].replace("\n", " ").replace("\r", " ")
    if status != 200:
        return False, None, f"HTTP {status} {resp.reason or ''} | body: {preview}"
    try:
        return True, resp.json(), ""
    except ValueError:
        return False, None, f"Không phải JSON hợp lệ | HTTP 200 | body: {preview or '<empty>'}"


def nop_normalize_mission_url(value):
    raw = str(value or '').strip()
    if not raw:
        return ''
    try:
        from urllib.parse import urlsplit, urlunsplit
        if '://' not in raw:
            raw = 'https://' + raw
        parsed = urlsplit(raw)
        scheme = (parsed.scheme or 'https').lower()
        netloc = (parsed.netloc or parsed.path or '').lower()
        if netloc.startswith('www.'):
            netloc = netloc[4:]
        path = (parsed.path or '').rstrip('/') if parsed.netloc else ''
        return urlunsplit((scheme, netloc, path, '', ''))
    except Exception:
        return raw.rstrip('/')


def nop_mission_url_value(mission):
    if not isinstance(mission, dict):
        return ''
    return nop_normalize_mission_url(
        mission.get("url") or mission.get("link") or mission.get("domain") or ""
    )


def nop_get_allowed_url_set(allowed_urls):
    if allowed_urls is None:
        return None
    if not isinstance(allowed_urls, list):
        return None
    return {nop_normalize_mission_url(url) for url in allowed_urls if nop_normalize_mission_url(url)}


def nop_fetch_mission_list(session, cfg, token_login):
    url = cfg["api"] + "/api/v1/mission-spam/by-user"
    last_err = "unknown"
    for key in cfg["api_keys_add_update"]:
        headers = nop_build_headers(key, token_login, False, cfg["origin"], cfg["referer"])
        for attempt in range(3):
            try:
                r = session.get(url, headers=headers, timeout=30)
                ok, j, detail = nop_read_json_safe(r)
                if not ok:
                    last_err = detail
                    if r.status_code == 401:
                        return [], last_err
                    break
                data = j.get("data", []) if isinstance(j, dict) else []
                if not isinstance(data, list):
                    last_err = "data không phải list"
                    break
                return data, None
            except Exception as e:
                last_err = str(e)
                if nop_is_transient_network_error(e) and attempt < 2:
                    time.sleep(1.0 + attempt)
                    continue
                break
        if isinstance(last_err, str) and 'HTTP 401' in last_err:
            return [], last_err
    return [], last_err or "Không lấy được danh sách mission"


def nop_filter_available_missions(missions, allowed_urls=None):
    allowed_url_set = nop_get_allowed_url_set(allowed_urls)
    filtered = []
    for m in missions:
        if not isinstance(m, dict):
            continue
        if str(m.get("status", "")).strip() not in ("1", "True", "true"):
            continue
        if m.get("userHasCompleted") is not False or m.get("missionWorkerSpam") is not None:
            continue
        if not m.get("images"):
            continue
        if allowed_url_set is not None and nop_mission_url_value(m) not in allowed_url_set:
            continue
        if not str(m.get("_id") or m.get("id") or "").strip():
            continue
        filtered.append(m)
    return filtered


def nop_mission_filter_summary(missions, allowed_urls=None):
    allowed_url_set = nop_get_allowed_url_set(allowed_urls)
    summary = {"total": 0, "active": 0, "uncompleted": 0, "has_images": 0, "worker_available": 0, "url_matched": 0, "has_id": 0}
    for m in missions:
        if not isinstance(m, dict):
            continue
        summary["total"] += 1
        if str(m.get("status", "")).strip() not in ("1", "True", "true"):
            continue
        summary["active"] += 1
        if m.get("userHasCompleted") is not False:
            continue
        summary["uncompleted"] += 1
        if not m.get("images"):
            continue
        summary["has_images"] += 1
        if m.get("missionWorkerSpam") is not None:
            continue
        summary["worker_available"] += 1
        if allowed_url_set is not None and nop_mission_url_value(m) not in allowed_url_set:
            continue
        summary["url_matched"] += 1
        if str(m.get("_id") or m.get("id") or "").strip():
            summary["has_id"] += 1
    return summary


def nop_unique_mission_urls(missions):
    seen = set()
    urls = []
    for mission in nop_filter_available_missions(missions):
        mission_url = nop_mission_url_value(mission)
        if mission_url and mission_url not in seen:
            seen.add(mission_url)
            urls.append(mission_url)
    return urls


def nop_make_proxy_session(proxy_raw, proxy_mode='kiot'):
    session = requests.Session()
    mode = str(proxy_mode or 'kiot').strip().lower()
    raw = str(proxy_raw or '').strip()
    if not raw:
        return session
    if mode == 'thuecloud':
        session.proxies.update(ci_build_static_proxy(raw))
    else:
        proxy_url = raw if raw.startswith(('http://', 'https://')) else 'http://' + raw
        session.proxies.update({"http": proxy_url, "https": proxy_url})
    return session


def nop_get_new_proxy_session(proxy_mode='thuecloud', reserved_ips=None, email_ip=None, max_attempts=8, job_id=None, change_before_attempt=False, session_key=None):
    reserved_ips = reserved_ips if reserved_ips is not None else set()
    mode = str(proxy_mode or 'thuecloud').strip().lower()
    cfg_proxy = load_global_proxy_settings()
    thuecloud_proxy = str(cfg_proxy.get('proxy_raw', '') or '').strip()
    change_ip_url = str(cfg_proxy.get('change_ip_url', '') or '').strip()
    use_thuecloud = bool(thuecloud_proxy and change_ip_url)
    last_err = "Không lấy được proxy"

    if mode == 'socknode':
        for attempt in range(max_attempts):
            try:
                salt = "" if attempt == 0 else str(attempt)
                session, public_ip = create_socknode_session(
                    session_key=f"{session_key or email_ip or ''}|{salt}",
                    reserved_ips=reserved_ips,
                )
                ip_key = public_ip or 'unknown'
                if ip_key in reserved_ips and ip_key != email_ip:
                    last_err = f"IP Socknode bị trùng: {ip_key}"
                    if job_id:
                        nop_job_log(job_id, f"Socknode IP bị trùng {ip_key}, đang tạo session mới...", 'warning')
                    continue
                return session, get_socknode_proxy_url(), 'socknode', ip_key, None
            except Exception as error:
                last_err = str(error)
                continue
        return None, "", "", "", last_err

    for attempt in range(max_attempts):
        if use_thuecloud:
            if change_before_attempt and attempt == 0:
                ok_ip, ip_logs = ci_change_ip(change_ip_url)
                for line in ip_logs:
                    nop_job_log(job_id, line, 'info' if ok_ip else 'error')
                if not ok_ip:
                    return None, "", "", "", "Change IP thất bại"

            session = nop_make_proxy_session(thuecloud_proxy, 'thuecloud')
            public_ip = get_public_ip(session)
            ip_key = public_ip if public_ip and public_ip != "unknown" else thuecloud_proxy
            if ip_key in reserved_ips and ip_key != email_ip:
                last_err = f"IP/proxy bị trùng: {ip_key}"
                if use_thuecloud and change_ip_url:
                    if job_id and nop_job_should_stop(job_id):
                        return None, "", "", "", last_err
                    nop_job_log(job_id, f"IP ThuêCloud bị trùng {ip_key}, đang đổi IP...", 'warning')
                    ok_ip, ip_logs = ci_change_ip(change_ip_url)
                    for line in ip_logs:
                        nop_job_log(job_id, line, 'info' if ok_ip else 'error')
                    if not ok_ip:
                        last_err = "Change IP thất bại sau khi IP bị trùng"
                    # đợi ngắn để IP mới có hiệu lực trước lần thử tiếp theo
                    if job_id:
                        if not nop_wait_for_job(job_id, 2):
                            return None, "", "", "", last_err
                    else:
                        time.sleep(2)
                continue
            return session, thuecloud_proxy, 'thuecloud', ip_key, None

        proxy_key, proxy_info, proxy_errors = get_proxy_from_global_settings('kiot')
        if proxy_info is None:
            last_err = " | ".join(proxy_errors) if proxy_errors else last_err
            continue
        proxy_raw = str(proxy_info.get('http', '') or '').strip()
        if not proxy_raw:
            last_err = "Proxy rỗng"
            continue
        session = nop_make_proxy_session(proxy_raw, 'kiot')
        public_ip = get_public_ip(session)
        ip_key = public_ip if public_ip and public_ip != "unknown" else proxy_raw
        if ip_key in reserved_ips and ip_key != email_ip:
            last_err = f"IP/proxy bị trùng: {ip_key}"
            continue
        return session, proxy_raw, 'kiot', ip_key, None
    return None, "", "", "", last_err


def nop_login_and_get_token(email, password, session, system_key, force_login=False, cache_ip="", cache_proxy="", cache_proxy_mode="", save_cache=True):
    cached_auth = None
    if save_cache:
        cached_auth, _ = get_cached_auth(email, system_key)
    if cached_auth and not force_login:
        return cached_auth.get("token"), cached_auth.get("user_id"), nop_generate_fp(), None

    cfg = NOP_SYSTEMS[system_key]
    url = cfg["api"] + "/api/v1/auth/login"
    fp_random = nop_generate_fp()
    api_key_for_login = cfg["api_keys_add_update"][0]
    headers = nop_build_headers(api_key_for_login, content_json=True, origin=cfg["origin"], referer=cfg["referer"])
    payload = {"email": email, "password": password, "fp": fp_random}

    try:
        r = session.post(url, headers=headers, json=payload, timeout=60)
        status = r.status_code
        body_preview = (r.text or "")[:300]

        if status == 400 and "Email hoặc mật khẩu không đúng" in body_preview:
            return None, None, fp_random, "wrong_password"

        ok, j, detail = nop_read_json_safe(r)
        if not ok:
            return None, None, fp_random, detail

        data = j.get("data", {}) if isinstance(j, dict) else {}
        token = data.get("token") or data.get("access_token") or data.get("tokens")
        if not token:
            return None, None, fp_random, "no_token"

        u = data.get("user")
        uid = u.get("_id") if isinstance(u, dict) else u
        if save_cache:
            login_ip = extract_login_ip(j, r.text or "") or cache_ip
            save_new_login_auth_cache(
                email, system_key, token,
                ip=login_ip, user_id=uid, proxy=cache_proxy, proxy_mode=cache_proxy_mode,
                password=password,
                bank=extract_bank_fields_from_user(u) if isinstance(u, dict) else None,
            )
        return token, uid, fp_random, None
    except Exception as e:
        return None, None, fp_random, str(e)


def nop_prepare_session_and_auth(email, password, system_key, proxy_mode='thuecloud', reserved_ips=None, email_ips=None, job_id=None):
    reserved_ips = reserved_ips if reserved_ips is not None else set()
    email_ips = email_ips if email_ips is not None else {}
    email_key = str(email or '').strip().lower()
    email_ip = email_ips.get(email_key)
    requested_proxy_mode = str(proxy_mode or 'thuecloud').strip().lower()
    if requested_proxy_mode not in ('thuecloud', 'socknode'):
        requested_proxy_mode = 'thuecloud'
    fallback_proxy_mode = 'socknode' if requested_proxy_mode == 'thuecloud' else 'thuecloud'

    cached_auth, _ = get_cached_auth(email, system_key)
    if not cached_auth:
        cached_auth = get_auth_txt_source_for_email(email, system_key)

    has_cached_token = bool(cached_auth and cached_auth.get("token"))
    last_error = None
    last_ip = ""
    last_fp = nop_generate_fp()
    for current_proxy_mode in (requested_proxy_mode, fallback_proxy_mode):
        session, proxy_raw, actual_proxy_mode, public_ip, proxy_err = nop_get_new_proxy_session(
            current_proxy_mode,
            reserved_ips,
            email_ip,
            job_id=job_id,
            change_before_attempt=not has_cached_token,
            session_key=email_key,
        )
        last_ip = public_ip or last_ip
        if not session:
            last_error = proxy_err
            continue

        if has_cached_token:
            uid = str(cached_auth.get("user_id") or _auth_jwt_payload_id(cached_auth.get("token")) or "").strip() or None
            fp_used = nop_generate_fp()
            reserved_ips.add(public_ip)
            email_ips[email_key] = public_ip
            return session, cached_auth.get("token"), uid, fp_used, None, public_ip, True

        token, uid, fp_used, login_err = nop_login_and_get_token(
            email,
            password,
            session,
            system_key,
            force_login=True,
            cache_ip=public_ip,
            cache_proxy=proxy_raw,
            cache_proxy_mode=actual_proxy_mode,
            save_cache=True,
        )
        last_fp = fp_used
        last_ip = public_ip or last_ip
        if token:
            reserved_ips.add(public_ip)
            email_ips[email_key] = public_ip
            return session, token, uid, fp_used, None, public_ip, False
        last_error = login_err
        if login_err == "wrong_password":
            break

    return None, None, None, last_fp, last_error or "Không thể đăng nhập", last_ip, False

def nop_try_add_worker(session, cfg, token_login, mission_id):
    url_add = cfg["api"] + cfg["add_path"]
    last_err = None
    for key in cfg["api_keys_add_update"]:
        headers = nop_build_headers(key, token_login, True, cfg["origin"], cfg["referer"])
        try:
            r = session.post(url_add, headers=headers, json={"missionId": mission_id.strip()}, timeout=30)
            ok, j, detail = nop_read_json_safe(r)
            if not ok:
                last_err = detail
                if r.status_code == 401:
                    return None, None, last_err
                continue
            data = j.get("data", {}) if isinstance(j, dict) else {}
            mid = data.get("_id")
            if mid:
                return mid, key, None
            last_err = "missing _id"
        except Exception as e:
            last_err = str(e)
            continue
    return None, None, last_err or "unknown add error"

def nop_parse_total_results(value):
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return int(value)
    text = str(value or '').strip()
    if not text or text == '?':
        return None
    try:
        return int(float(text))
    except Exception:
        return None


def nop_extract_result_counts(payload):
    """Lấy số link API đã ghi nhận.
    Ưu tiên totalResults; với các response không có trường này, dùng total rồi
    wait như một fallback tương thích với các hệ thống API cũ."""
    if not isinstance(payload, dict):
        return len(payload) if isinstance(payload, list) else None

    data = payload.get("data")
    containers = [data, payload] if isinstance(data, dict) else [payload]
    for field in ("totalResults", "total", "wait", "ok", "success"):
        for container in containers:
            count = nop_parse_total_results(container.get(field))
            if count is not None and count > 0:
                return count
    # Phân biệt rõ response có tổng bằng 0 với response không có số liệu.
    for field in ("totalResults", "total", "wait", "ok", "success"):
        for container in containers:
            count = nop_parse_total_results(container.get(field))
            if count == 0:
                return 0
    return None


def nop_result_is_success(payload, sent_links):
    """Thành công khi số link ghi nhận > 80% số link của chính file đang up."""
    accepted = nop_extract_result_counts(payload)
    if accepted is None or sent_links <= 0:
        return False, accepted
    return accepted > sent_links * 0.8, accepted


def nop_try_update_status(session, cfg, token_login, mid, payload, job_id=''):
    url_up = (cfg["api"] + cfg["update_path"]).format(mid=mid)
    last_err = None
    for attempt in range(3):
        for key in cfg["api_keys_add_update"]:
            if job_id and nop_job_should_stop(job_id):
                return None, None, "STOP_REQUESTED"
            headers = nop_build_headers(key, token_login, True, cfg["origin"], cfg["referer"])
            try:
                r2 = session.post(url_up, headers=headers, json=payload, timeout=60)
                if job_id and nop_job_should_stop(job_id):
                    return None, None, "STOP_REQUESTED"
                ok2, j2, detail2 = nop_read_json_safe(r2)
                if not ok2:
                    last_err = detail2
                    if r2.status_code == 401:
                        return None, None, last_err
                    continue
                if isinstance(j2, dict) and j2.get("status") == -1:
                    last_err = str(j2.get("message") or "Có lỗi xảy ra")
                    continue
                # Một số hệ thống trả số link đã nhận trong total/totalResults/wait
                post_total = nop_extract_result_counts(j2)
                return post_total, key, None
            except Exception as e:
                last_err = str(e)
                continue
        err_text = str(last_err or "")
        if "HTTP 500" not in err_text and "Có lỗi xảy ra" not in err_text:
            break
        if job_id:
            if not nop_wait_for_job(job_id, 1.2 + attempt):
                return None, None, "STOP_REQUESTED"
        else:
            time.sleep(1.2 + attempt)
    return None, None, last_err or "unknown update error"

def nop_pick_random_mission_id(session, cfg, token_login, allowed_urls=None):
    last_err = None
    for attempt in range(3):
        data, fetch_err = nop_fetch_mission_list(session, cfg, token_login)
        if fetch_err:
            last_err = fetch_err
            if 'HTTP 401' in fetch_err:
                return None, fetch_err
            time.sleep(0.8 + attempt)
            continue

        filtered = nop_filter_available_missions(data, allowed_urls=allowed_urls)
        if filtered:
            picked = random.choice(filtered)
            mid = picked.get("_id") or picked.get("id")
            if mid:
                return str(mid).strip(), None
            last_err = "Mission được chọn không có ID"
            break
        summary = nop_mission_filter_summary(data, allowed_urls=allowed_urls)
        last_err = (
            "Không có mission phù hợp: "
            f"tổng={summary['total']}, active={summary['active']}, "
            f"chưa hoàn thành={summary['uncompleted']}, có ảnh={summary['has_images']}, "
            f"worker khả dụng={summary['worker_available']}, khớp URL đã chọn={summary['url_matched']}."
        )
        if summary["total"] == 0:
            time.sleep(0.8 + attempt)
            continue
        break
    return None, last_err or "Không lấy được mission"

def nop_check_links(session, cfg, token_login, mid):
    """Gọi API để lấy totalResults thực tế sau khi up link"""
    url = cfg["api"] + "/api/v1/link"
    api_key = cfg.get("api_key_link") or (cfg["api_keys_add_update"][0] if cfg["api_keys_add_update"] else "")
    params = {
        "workerspam": mid,
        "page": 1,
        "limit": 10
    }
    headers = nop_build_headers(api_key, token_login, origin=cfg["origin"], referer=cfg["referer"])
    
    try:
        r = session.get(url, headers=headers, params=params, timeout=30)
        ok, j, detail = nop_read_json_safe(r)
        if not ok:
            return None, f"Lỗi phản hồi /link: {detail}"
        
        if j.get("status") != 1:
            return None, f"status != 1"
        
        data = j.get("data") or {}
        # Ưu tiên đọc từ data, fallback top-level; chấp nhận totalResults/total/wait/ok
        total_res = nop_extract_result_counts({"data": data, **j}) if isinstance(j, dict) else None
        if total_res is not None:
            return total_res, None
        return None, "Không tìm thấy totalResults, total hoặc wait trong phản hồi"
    except Exception as e:
        return None, str(e)


def _nop_decode_json_response(response):
    raw = response.content or b''
    encoding = (response.headers.get('Content-Encoding') or '').lower()

    def _try_parse(raw_bytes):
        text_value = raw_bytes.decode('utf-8', errors='replace')
        try:
            return json.loads(text_value), text_value
        except Exception:
            return None, text_value

    parsed, text = _try_parse(raw)
    if parsed is not None:
        return {
            'status': response.status_code,
            'json': parsed,
            'text': text,
        }

    import gzip as _gzip_mod
    import zlib as _zlib_mod
    import io as _io_mod
    try:
        import zstandard as _zstd_mod
    except Exception:
        _zstd_mod = None
    try:
        import brotli as _brotli_mod
    except Exception:
        _brotli_mod = None

    candidates = []
    if 'zstd' in encoding or raw.startswith(b'\x28\xb5\x2f\xfd'):
        candidates.append('zstd')
    if 'gzip' in encoding or raw.startswith(b'\x1f\x8b'):
        candidates.append('gzip')
    if 'br' in encoding:
        candidates.append('brotli')
    candidates.extend(['zstd', 'gzip', 'zlib', 'brotli'])

    seen = set()
    for candidate in candidates:
        if candidate in seen or not raw:
            continue
        seen.add(candidate)
        try:
            if candidate == 'zstd' and _zstd_mod is not None:
                dctx = _zstd_mod.ZstdDecompressor()
                try:
                    with dctx.stream_reader(_io_mod.BytesIO(raw)) as reader:
                        decoded = reader.read()
                except Exception:
                    decoded = dctx.decompress(raw)
            elif candidate == 'gzip':
                decoded = _gzip_mod.decompress(raw)
            elif candidate == 'zlib':
                decoded = _zlib_mod.decompress(raw)
            elif candidate == 'brotli' and _brotli_mod is not None:
                decoded = _brotli_mod.decompress(raw)
            else:
                continue
        except Exception:
            continue

        parsed, text = _try_parse(decoded)
        if parsed is not None or text.strip().startswith(('{', '[')):
            return {
                'status': response.status_code,
                'json': parsed,
                'text': text,
            }

    return {
        'status': response.status_code,
        'json': None,
        'text': text,
    }


def nop_check_trom_single_link(session, cfg, token_login, link_url):
    """Kiểm tra 1 link qua https://api.traffic90.com/api/v1/link/check-trom-link
    dựa theo checknop.txt (bỏ qq88), dùng chính Bearer token của acc nộp."""
    check_api_key = str((cfg or {}).get('api_key_check_trom') or "").strip()
    token = str(token_login or '').strip()
    link_url = str(link_url or '').strip()
    if not token or not check_api_key or not link_url:
        raise ValueError('Thiếu dữ liệu check link đã nộp')

    api_base = ((cfg or {}).get('api') or 'https://api.traffic90.com').rstrip('/')
    origin = ((cfg or {}).get('origin') or 'https://traffic90.com').rstrip('/')
    referer = ((cfg or {}).get('referer') or 'https://traffic90.com').rstrip('/') + '/'

    headers = {
        'accept': 'application/json, text/plain, */*',
        'api_key': check_api_key,
        'authorization': f'Bearer {token}',
        'content-type': 'application/json',
        'origin': origin,
        'priority': 'u=1, i',
        'referer': referer,
        'sec-ch-ua': '"Google Chrome";v="149", "Chromium";v="149", "Not)A;Brand";v="24"',
        'sec-ch-ua-mobile': '?0',
        'sec-ch-ua-platform': '"Windows"',
        'sec-fetch-dest': 'empty',
        'sec-fetch-mode': 'cors',
        'sec-fetch-site': 'same-site',
        'user-agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/149.0.0.0 Safari/537.36',
    }
    http = session or requests
    response = http.post(
        f'{api_base}/api/v1/link/check-trom-link',
        headers=headers,
        json={'linkUrl': link_url},
        timeout=30,
    )
    return _nop_decode_json_response(response)


def nop_check_trom_links(session, cfg, token_login, links, sample_size=3, job_id=''):
    """Lấy ngẫu nhiên tối đa sample_size (mặc định 3) link trong file để check qua
    https://api.traffic90.com/api/v1/link/check-trom-link bằng Bearer token của acc nộp."""
    valid_links = [str(l).strip() for l in (links or []) if str(l or '').strip()]
    if not valid_links:
        return {
            'status': 'empty',
            'sample_count': 0,
            'da_nop': [],
            'chua_nop': [],
            'errors': [],
            'error': None,
        }
    sample = list(valid_links)
    if len(sample) > sample_size:
        sample = random.sample(sample, sample_size)

    da_nop = []
    chua_nop = []
    errors = []

    for link_url in sample:
        if job_id and nop_job_should_stop(job_id):
            return {
                'status': 'stopped',
                'sample_count': len(sample),
                'da_nop': da_nop,
                'chua_nop': chua_nop,
                'errors': errors,
                'error': 'STOP_REQUESTED',
            }
        try:
            result = nop_check_trom_single_link(session, cfg, token_login, link_url)
            status_code = result.get('status')
            payload = result.get('json') or {}
            if status_code == 401:
                msg = payload.get('message') if isinstance(payload, dict) else None
                msg = msg or result.get('text') or 'Unauthorized'
                return {
                    'status': 'auth_error',
                    'sample_count': len(sample),
                    'da_nop': da_nop,
                    'chua_nop': chua_nop,
                    'errors': errors,
                    'error': f'HTTP 401: {str(msg)[:200]}',
                }
            data = payload.get('data') if isinstance(payload, dict) else None
            if isinstance(data, list) and len(data) > 0:
                first_item = data[0] if isinstance(data[0], dict) else {}
                created_by = first_item.get('createdBy') if isinstance(first_item.get('createdBy'), dict) else {}
                da_nop.append({
                    'url': link_url,
                    'nop_status': 'da_nop',
                    'comment_id': str(first_item.get('comment_id') or nop_extract_comment_id(link_url) or '').strip(),
                    'created_by_email': str(created_by.get('email') or '').strip(),
                    'workerspam': str(first_item.get('workerspam') or '').strip(),
                })
            elif isinstance(data, list) and len(data) == 0:
                chua_nop.append(link_url)
            else:
                err_msg = (payload.get('message') if isinstance(payload, dict) else None) or result.get('text') or f'HTTP {status_code}'
                errors.append(str(err_msg)[:200])
        except Exception as exc:
            errors.append(str(exc)[:200])

    if da_nop:
        overall_status = 'da_nop'
    elif chua_nop:
        overall_status = 'chua_nop'
    else:
        overall_status = 'loi'

    return {
        'status': overall_status,
        'sample_count': len(sample),
        'da_nop': da_nop,
        'chua_nop': chua_nop,
        'errors': errors,
        'error': (' | '.join(errors[:2]) if errors and not da_nop and not chua_nop else None),
    }


def nop_fetch_all_worker_links(session, cfg, token_login, worker_id):
    """Lấy toàn bộ link đã up của worker qua /api/v1/link.
    Bước 1: gọi limit=10 để đọc totalResults. Bước 2: gọi lại với limit=totalResults.
    Trả về (results: list, error: str|None)."""
    url = cfg["api"] + "/api/v1/link"
    api_key = cfg.get("api_key_link") or (cfg["api_keys_add_update"][0] if cfg["api_keys_add_update"] else "")

    def _fetch(limit):
        params = {"workerspam": worker_id, "page": 1, "limit": limit}
        headers = nop_build_headers(api_key, token_login, origin=cfg["origin"], referer=cfg["referer"])
        r = session.get(url, headers=headers, params=params, timeout=30)
        return nop_read_json_safe(r)

    try:
        ok, j, detail = _fetch(10)
        if not ok:
            return [], f"Lỗi /link (bước 1): {detail}"
        data = (j or {}).get("data") or {}
        if not isinstance(data, dict):
            return [], "data không phải object"
        total = nop_parse_total_results(data.get("totalResults"))
        if total is None:
            total = nop_parse_total_results(data.get("total"))
        results = data.get("results") if isinstance(data, dict) else None
        if total is None or total <= 0:
            return (results if isinstance(results, list) else []), None
        # Đã lấy đủ trong lần đầu
        if isinstance(results, list) and len(results) >= total:
            return results, None
        ok2, j2, detail2 = _fetch(total)
        if not ok2:
            return [], f"Lỗi /link (bước 2): {detail2}"
        data2 = (j2 or {}).get("data") or {}
        results2 = data2.get("results") if isinstance(data2, dict) else None
        if isinstance(results2, list):
            return results2, None
        return [], "Không tìm thấy results trong phản hồi /link"
    except Exception as e:
        return [], str(e)


def nop_worker_link_is_confirmed(item):
    """Chỉ coi link đã up khi API xác nhận tìm thấy domain trên Facebook."""
    if not isinstance(item, dict):
        return False
    status = str(item.get('status') or '').strip().lower()
    reason = str(item.get('reason') or '').strip()
    return status == 'active' and reason == 'Tìm thấy domain trong comment trên Facebook.'

def nop_worker_created_timestamp(worker, mission):
    """Lấy thời điểm mở worker để chỉ nộp lại mission dưới 24 giờ."""
    for source in (worker, mission):
        if not isinstance(source, dict):
            continue
        for key in ("createdAt", "created_at", "created", "updatedAt", "updated_at"):
            raw = source.get(key)
            if raw in (None, ""):
                continue
            try:
                if isinstance(raw, (int, float)):
                    return float(raw) / (1000 if float(raw) > 10_000_000_000 else 1)
                dt = datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
                if dt.tzinfo is None:
                    dt = dt.replace(tzinfo=timezone.utc)
                return dt.timestamp()
            except Exception:
                continue
    return None


def nop_classify_worker_links(payload):
    """Phân loại /link của worker mà không đồng nhất ``total=0`` với chưa up.

    API hiện tại có response hợp lệ chỉ gồm ``data.results`` và bỏ toàn bộ các
    bộ đếm. Một ``results=[]`` như vậy vẫn là worker trống. Ngược lại, nếu
    results có item (kể cả item pending), worker tuyệt đối không được tái dùng
    dù một field total nào đó đang bằng 0.
    """
    if not isinstance(payload, dict) or payload.get("status") != 1:
        return None, "phản hồi /link không thành công"
    data = payload.get("data")
    if not isinstance(data, dict):
        return None, "data /link không hợp lệ"

    results = data.get("results")
    if not isinstance(results, list):
        return None, "results /link không phải danh sách"
    if results:
        pending = sum(
            1 for item in results
            if isinstance(item, dict)
            and str(item.get("status") or "").strip().lower()
            in ("0", "pending", "waiting", "wait", "new")
        )
        return False, f"đã có {len(results)} link" + (f" ({pending} pending)" if pending else "")

    # results rỗng là tín hiệu chính. Các counter dương (nếu API có trả) là
    # bằng chứng ngược lại; counter thiếu không còn làm worker bị loại nhầm.
    count_fields = (
        "totalResults", "total", "totalDocs", "count",
        "failure_count", "failureCount", "pending_count", "pendingCount",
        "waiting_count", "waitingCount", "success_count", "successCount",
    )
    positive = []
    for container in (data, payload):
        for field in count_fields:
            count = nop_parse_total_results(container.get(field))
            if count is not None and count > 0:
                positive.append(f"{field}={count}")
    if positive:
        return False, "bộ đếm /link dương: " + ", ".join(positive)
    return True, None


def nop_find_pending_worker_mission(session, cfg, token_login, user_id, excluded_worker_ids=None):
    """Tìm worker đã mở dưới 24 giờ, chưa có kết quả để up trực tiếp vào worker ID."""
    excluded_worker_ids = excluded_worker_ids or set()
    user_id = str(user_id or "").strip()
    if not user_id:
        return None, "Không có user_id để quét worker mission đã mở"

    url = cfg["api"] + "/api/v1/log-point-mission-spam"
    headers = nop_build_headers(
        cfg["api_keys_add_update"][0], token_login, False, cfg["origin"], cfg["referer"]
    )
    workers = None
    for attempt in range(3):
        try:
            response = session.get(url, headers=headers, params={"user": user_id, "page": 1, "limit": 100}, timeout=30)
            ok, payload, detail = nop_read_json_safe(response)
            if not ok:
                return None, f"Không lấy được log worker: {detail}"
            data = payload.get("data") if isinstance(payload, dict) else None
            if isinstance(payload, dict) and isinstance(payload.get("results"), list):
                workers = payload["results"]
            elif isinstance(data, list):
                workers = data
            elif isinstance(data, dict) and isinstance(data.get("results"), list):
                workers = data["results"]
            elif isinstance(data, dict) and isinstance(data.get("docs"), list):
                workers = data["docs"]
            else:
                return None, "Log worker không có danh sách kết quả hợp lệ"
            break
        except Exception as error:
            if nop_is_transient_network_error(error) and attempt < 2:
                time.sleep(1.0 + attempt)
                continue
            return None, f"Không lấy được log worker: {error}"
    if workers is None:
        return None, "Không lấy được log worker: lỗi mạng thoáng qua"

    now = time.time()
    unchecked_workers = []
    candidates = []
    rejected_links = 0
    link_samples = []
    for worker in workers:
        if not isinstance(worker, dict):
            continue
        worker_id = str(worker.get("_id") or worker.get("id") or "").strip()
        created_at = nop_worker_created_timestamp(worker, worker)
        if not worker_id or worker_id in excluded_worker_ids or created_at is None or not 0 <= now - created_at < 24 * 3600:
            continue
        candidates.append((created_at, worker, worker_id))
    recent_workers = len(candidates)

    # Cùng nguồn dữ liệu với tab Duyệt Nhiệm Vụ: worker mới mở nhất được nộp trước.
    for _, worker, worker_id in sorted(candidates, key=lambda item: item[0], reverse=True):
        url = cfg["api"] + "/api/v1/link"
        api_key = cfg.get("api_key_link") or cfg["api_keys_add_update"][0]
        link_headers = nop_build_headers(api_key, token_login, origin=cfg["origin"], referer=cfg["referer"])
        link_error = None
        for link_attempt in range(3):
            try:
                response = session.get(url, headers=link_headers, params={"workerspam": worker_id, "page": 1, "limit": 10}, timeout=30)
                ok, payload, detail = nop_read_json_safe(response)
                if response.status_code == 401:
                    return None, f"Token hết hạn khi kiểm tra worker: {detail}"
                if not ok or not isinstance(payload, dict) or payload.get("status") != 1:
                    link_error = detail or 'phản hồi /link không thành công'
                    break
                eligible, classification = nop_classify_worker_links(payload)
                if eligible is None:
                    link_error = classification
                    break
                if eligible:
                    return {
                        "worker_id": worker_id,
                    }, None
                rejected_links += 1
                if len(link_samples) < 3:
                    link_samples.append(f"{worker_id}: {classification}")
                link_error = None
                break
            except Exception as error:
                link_error = str(error)
                if nop_is_transient_network_error(error) and link_attempt < 2:
                    time.sleep(1.0 + link_attempt)
                    continue
                break
        if link_error:
            unchecked_workers.append(f"{worker_id}: {link_error}")

    if unchecked_workers:
        return None, "Không xác nhận được worker đã mở: " + " | ".join(unchecked_workers[:3])
    return None, (f"Đã đọc {len(workers)} worker; {recent_workers} worker dưới 24 giờ; "
                  f"{rejected_links} worker đã có link hoặc có bộ đếm /link dương. "
                  f"Mẫu /link: {' | '.join(link_samples) or 'không có'}")


def nop_upload_links_per_row(email, pwd, mission_id, fp_excel, system_key, reserved_ips=None, email_ips=None, auth_context=None, allowed_urls=None, logger=None, job_id='', check_nop_enabled=False):
    """Thực hiện up links cho 1 task"""
    cfg = NOP_SYSTEMS[system_key]
    t_start = time.time()
    email_key = str(email or '').strip().lower()
    public_ip = None

    def stopped_result():
        return {
            "email": email,
            "missionId": mission_id or "(tự động random)",
            "numLinks": 0,
            "time": f"{time.time() - t_start:.1f}s",
            "status": "stopped",
            "statusText": "Đã dừng",
            "details": "Đã dừng theo yêu cầu; không thử mission hoặc worker khác",
        }

    # Read links from Excel
    if logger:
        logger("Đang đọc file Excel...")
    try:
        wb = openpyxl.load_workbook(fp_excel, read_only=True, data_only=True)
        ws = wb.active
        links = []
        for row in ws.iter_rows(min_row=2, max_col=1, values_only=True):
            cell = row[0]
            if isinstance(cell, str):
                s = cell.strip()
                if s.lower().startswith("http"):
                    links.append(s)
        wb.close()
        original_link_count = len(links)
        skipped_uploaded_links = []
        num_links = len(links)
        if logger:
            logger(f"Đọc file xong: {num_links} link")
    except Exception as e:
        return {
            "email": email,
            "missionId": mission_id,
            "numLinks": 0,
            "time": "0s",
            "status": "error",
            "statusText": "Lỗi đọc file",
            "details": str(e)
        }

    if not links:
        if original_link_count > 0 and skipped_uploaded_links:
            return {
                "email": email,
                "missionId": mission_id,
                "numLinks": 0,
                "time": "0s",
                "status": "skipped",
                "statusText": "File này đã up",
                "details": f"Bỏ {len(skipped_uploaded_links)}/{original_link_count} link có comment_id đã up với Gmail này",
                "duplicateCount": len(skipped_uploaded_links),
                "originalLinkCount": original_link_count,
            }
        return {
            "email": email,
            "missionId": mission_id,
            "numLinks": 0,
            "time": "0s",
            "status": "error",
            "statusText": "Không có link",
            "details": "File không có link nào"
        }

    if logger:
        logger(f"Đã đọc file: {num_links} link")

    # Xác định public_ip: ưu tiên email_ips > auth_context > fallback
    if email_ips and email_key in email_ips:
        public_ip = email_ips[email_key]
    elif auth_context:
        public_ip = auth_context.get('ip') or "unknown"
    else:
        public_ip = "unknown"

    # Up Links dùng Bearer token đã login sẵn ở đầu job; không đọc/ghi cache auth.
    if auth_context:
        session = auth_context.get('session')
        token_login = auth_context.get('token')
        uid = auth_context.get('user_id')
        fp_used = auth_context.get('fp')
    else:
        session, token_login, uid, fp_used, login_err, public_ip, used_cache = nop_prepare_session_and_auth(
            email,
            pwd,
            system_key,
            reserved_ips=reserved_ips,
            email_ips=email_ips,
        )
        if not token_login:
            return {
                "email": email,
                "missionId": mission_id,
                "numLinks": num_links,
                "time": f"{time.time() - t_start:.1f}s",
                "status": "error",
                "statusText": "Sai mật khẩu" if login_err == "wrong_password" else "Login thất bại",
                "details": login_err or "Không thể đăng nhập",
                "ip": public_ip or "unknown",
            }

    # Chỉ loại comment_id đã ghi nhận thành công của chính Gmail này.
    local_conflicts = nop_get_uploaded_comment_conflicts(
        email, (nop_extract_comment_id(link) for link in links)
    )
    if local_conflicts:
        skipped_uploaded_links = [link for link in links if nop_extract_comment_id(link) in local_conflicts]
        links = [link for link in links if nop_extract_comment_id(link) not in local_conflicts]
        num_links = len(links)
        if logger:
            logger(f"Bỏ {len(skipped_uploaded_links)} link trùng của Gmail này, còn {num_links}/{original_link_count} link")
        if not links:
            return {
                "email": email, "missionId": mission_id, "numLinks": 0,
                "time": f"{time.time() - t_start:.1f}s", "status": "skipped",
                "statusText": "File này đã up",
                "details": f"Bỏ {len(skipped_uploaded_links)}/{original_link_count} link trùng của Gmail này",
                "duplicateCount": len(skipped_uploaded_links), "originalLinkCount": original_link_count,
            }

    auth_retry_used = False

    def refresh_auth_after_401(error):
        """Login lại tối đa một lần cho task khi API xác nhận Bearer token bị từ chối."""
        nonlocal token_login, uid, fp_used, auth_retry_used
        if 'HTTP 401' not in str(error or '') or auth_retry_used:
            return False, error
        auth_retry_used = True
        if logger:
            logger('Bearer token bị API từ chối; đang đăng nhập lại tài khoản này...')
        new_token, new_uid, new_fp, login_err = nop_login_and_get_token(
            email,
            pwd,
            session,
            system_key,
            force_login=True,
            save_cache=True,
        )
        if not new_token:
            return False, f"{error} | Đăng nhập lại thất bại: {login_err}"
        token_login = new_token
        uid = new_uid or uid
        fp_used = new_fp or fp_used
        if auth_context is not None:
            auth_context['token'] = token_login
            auth_context['user_id'] = uid
            auth_context['fp'] = fp_used
            auth_context['used_cache'] = False
        return True, None

    def check_trom_with_auth_retry(target_links):
        check_res = nop_check_trom_links(
            session, cfg, token_login, target_links, sample_size=3, job_id=job_id
        )
        if check_res.get('status') == 'auth_error':
            refreshed, refresh_err = refresh_auth_after_401(check_res.get('error'))
            if refreshed:
                return nop_check_trom_links(
                    session, cfg, token_login, target_links, sample_size=3, job_id=job_id
                )
            if refresh_err:
                check_res['error'] = refresh_err
        return check_res

    if check_nop_enabled:
        sample_target_count = min(3, len(links))
        if logger:
            logger(f"Đang check ngẫu nhiên {sample_target_count} link qua check-trom-link (traffic90.com)...")
        trom_res = check_trom_with_auth_retry(links)
        if trom_res.get('status') == 'stopped':
            return stopped_result()
        if trom_res.get('status') == 'auth_error':
            return {
                "email": email, "missionId": mission_id or "(tự động random)", "numLinks": num_links,
                "time": f"{time.time() - t_start:.1f}s", "status": "error",
                "statusText": "Token không hợp lệ", "details": trom_res.get('error') or "HTTP 401 khi check link đã nộp",
                "ip": public_ip,
            }
        da_nop_list = trom_res.get('da_nop') or []
        sample_count = int(trom_res.get('sample_count') or sample_target_count)
        if da_nop_list:
            sample_info_parts = []
            for item in da_nop_list[:3]:
                cid = item.get('comment_id') or '?'
                by_email = item.get('created_by_email')
                sample_info_parts.append(f"comment_id={cid}" + (f" ({by_email})" if by_email else ""))
            sample_info = ", ".join(sample_info_parts)
            detail_msg = (
                f"Check {sample_count} link ngẫu nhiên: phát hiện {len(da_nop_list)}/{sample_count} link đã nộp "
                f"[{sample_info}] -> Bỏ qua file"
            )
            if logger:
                logger(detail_msg)
            return {
                "email": email,
                "missionId": mission_id or "(tự động random)",
                "numLinks": num_links,
                "time": f"{time.time() - t_start:.1f}s",
                "status": "skipped",
                "statusText": "Link đã nộp",
                "ip": public_ip,
                "fileDeleted": False,
                "details": detail_msg,
                "duplicateCount": len(da_nop_list),
                "originalLinkCount": original_link_count,
            }
        elif trom_res.get('status') == 'chua_nop':
            if logger:
                logger(f"Check {len(trom_res.get('chua_nop') or [])}/{sample_count} link ngẫu nhiên: Chưa nộp -> Tiếp tục lấy mission")
        else:
            if logger:
                logger(f"Cảnh báo check-trom-link lỗi ({trom_res.get('error') or 'không rõ'}), tiếp tục lấy mission")

    def pick_mission_with_auth_retry():
        picked_id, picked_err = nop_pick_random_mission_id(
            session, cfg, token_login, allowed_urls=allowed_urls
        )
        refreshed, refresh_err = refresh_auth_after_401(picked_err)
        if refreshed:
            return nop_pick_random_mission_id(
                session, cfg, token_login, allowed_urls=allowed_urls
            )
        return picked_id, refresh_err if refresh_err is not None else picked_err

    def add_worker_with_auth_retry(selected_mission_id):
        worker_id, used_key, add_error = nop_try_add_worker(
            session, cfg, token_login, selected_mission_id
        )
        refreshed, refresh_err = refresh_auth_after_401(add_error)
        if refreshed:
            return nop_try_add_worker(session, cfg, token_login, selected_mission_id)
        return worker_id, used_key, refresh_err if refresh_err is not None else add_error

    def find_pending_with_auth_retry(excluded_worker_ids):
        pending, pending_error = nop_find_pending_worker_mission(
            session, cfg, token_login, uid, excluded_worker_ids=excluded_worker_ids
        )
        refreshed, refresh_err = refresh_auth_after_401(pending_error)
        if refreshed:
            return nop_find_pending_worker_mission(
                session, cfg, token_login, uid, excluded_worker_ids=excluded_worker_ids
            )
        return pending, refresh_err if refresh_err is not None else pending_error

    def update_status_with_auth_retry(worker_id, update_payload):
        total_result, used_key, update_error = nop_try_update_status(
            session, cfg, token_login, worker_id, update_payload, job_id=job_id
        )
        refreshed, refresh_err = refresh_auth_after_401(update_error)
        if refreshed:
            return nop_try_update_status(
                session, cfg, token_login, worker_id, update_payload, job_id=job_id
            )
        return total_result, used_key, refresh_err if refresh_err is not None else update_error

    # Đến lượt up mới lấy mission bằng token đã login; chỉ dùng worker cũ khi hết mission mới.
    mission_id = str(mission_id or '').strip()
    if mission_id and not re.fullmatch(r'[0-9a-fA-F]{24}', mission_id):
        if logger:
            logger(f"Mission ID không hợp lệ, tự động chọn mission mới: {mission_id}")
        mission_id = ''
    mid = None
    rejected_workers = auth_context.setdefault('rejected_workers', set()) if auth_context is not None else set()
    if not mission_id:
        if logger:
            logger("Đang lấy mission mới...")
        mission_id, pick_err = pick_mission_with_auth_retry()
        if not mission_id:
            if pick_err and 'HTTP 401' in pick_err:
                return {
                    "email": email, "missionId": "(tự động random)", "numLinks": num_links,
                    "time": f"{time.time() - t_start:.1f}s", "status": "error",
                    "statusText": "Token không hợp lệ", "details": pick_err,
                }
            if logger:
                logger(f"Hết mission mới ({pick_err}), đang tìm mission cũ chờ nộp...")
            pending_worker, pending_err = find_pending_with_auth_retry(rejected_workers)
            if pending_worker:
                mid = pending_worker["worker_id"]
                if logger:
                    logger(f"Dùng trực tiếp worker spam cũ vì hết mission mới: {mid}")
            elif pending_err:
                if 'HTTP 401' in pending_err:
                    return {
                        "email": email, "missionId": "(tự động random)", "numLinks": num_links,
                        "time": f"{time.time() - t_start:.1f}s", "status": "error",
                        "statusText": "Token không hợp lệ", "details": pending_err,
                    }
                if logger:
                    logger(f"Không xác nhận được mission cũ ({pending_err}) -> thử lại lấy mission mới")
                mission_id, retry_err = pick_mission_with_auth_retry()
                if not mission_id:
                    return {
                        "email": email,
                        "missionId": "(tự động random)",
                        "numLinks": num_links,
                        "time": f"{time.time() - t_start:.1f}s",
                        "status": "error",
                        "statusText": "Không lấy được mission",
                        "details": f"{pick_err} | pending: {pending_err} | retry: {retry_err or 'no mission'}",
                    }
            else:
                return {
                    "email": email,
                    "missionId": "(tự động random)",
                    "numLinks": num_links,
                    "time": f"{time.time() - t_start:.1f}s",
                    "status": "error",
                    "statusText": "Không có mission để up",
                    "details": f"{pick_err} | Không có worker đã mở và chưa up đủ điều kiện",
                }

    if mission_id and not mid:
        if logger:
            logger(f"Đang add mission: {mission_id}")
        mid, used_key_add, add_err = add_worker_with_auth_retry(mission_id)
        if not mid:
            return {
                "email": email,
                "missionId": mission_id,
                "numLinks": num_links,
                "time": f"{time.time() - t_start:.1f}s",
                "status": "error",
                "statusText": "Add mission thất bại",
                "details": add_err,
            }

    if not mid:
        return {
            "email": email, "missionId": mission_id or "(tự động random)",
            "numLinks": num_links, "time": f"{time.time() - t_start:.1f}s",
            "status": "error", "statusText": "Không có worker để up",
            "details": "Không tìm thấy worker spam ID hợp lệ",
        }

    if job_id and nop_job_should_stop(job_id):
        return stopped_result()

    # Update status with links
    payload = {
        "links": links,
        "status": 3,
        "fp": {"screen": "1024 x 768", "mobile": False, "lang": "en-US"},
        "token": "1",
        "cookies": "1"
    }
    if logger:
        logger(
            f"WORKER_SPAM_ID UP: {mid} | {num_links} link | "
            f"endpoint={cfg['update_path'].format(mid=mid)}"
        )
    post_total, used_key_upd, up_err = update_status_with_auth_retry(mid, payload)
    if up_err == "STOP_REQUESTED":
        return stopped_result()
    if not up_err and logger:
        logger(f"Update worker {mid} được chấp nhận bằng api_key={used_key_upd}")
    if up_err and 'HTTP 500' in str(up_err):
        # 500 có thể xảy ra sau khi server đã lưu link; kiểm tra trước khi gửi lại.
        confirmed_total, check_err = nop_check_links(session, cfg, token_login, mid)
        if confirmed_total is not None and confirmed_total > 0:
            post_total, up_err = confirmed_total, None
            if logger:
                logger(f"API update báo 500 nhưng /link đã ghi nhận {confirmed_total} link")
        else:
            if logger:
                logger("API update báo 500 và /link chưa ghi nhận link; chờ 10s rồi thử lại")
            if job_id and not nop_wait_for_job(job_id, 10):
                return stopped_result()
            if not job_id:
                time.sleep(10)
            post_total, used_key_upd, up_err = update_status_with_auth_retry(mid, payload)
            if up_err == "STOP_REQUESTED":
                return stopped_result()
            if not up_err and logger:
                logger(f"Update worker {mid} được chấp nhận bằng api_key={used_key_upd}")

    if up_err and "nhiệm vụ đã hoàn thành" in str(up_err).lower() and uid:
        rejected_workers.add(str(mid))
        excluded_workers = set(rejected_workers)
        for _ in range(5):
            if job_id and nop_job_should_stop(job_id):
                return stopped_result()
            pending_worker, pending_err = find_pending_with_auth_retry(excluded_workers)
            if not pending_worker:
                if pending_err and 'HTTP 401' in pending_err:
                    up_err = pending_err
                break
            mid = pending_worker["worker_id"]
            excluded_workers.add(str(mid))
            if logger:
                logger(
                    f"THỬ WORKER_SPAM_ID KHÁC: {mid} | "
                    f"endpoint={cfg['update_path'].format(mid=mid)}"
                )
            post_total, used_key_upd, up_err = update_status_with_auth_retry(mid, payload)
            if up_err == "STOP_REQUESTED":
                return stopped_result()
            if up_err and "nhiệm vụ đã hoàn thành" in str(up_err).lower():
                rejected_workers.add(str(mid))
            if not up_err or "nhiệm vụ đã hoàn thành" not in str(up_err).lower():
                break

    if up_err and 'HTTP 401' in str(up_err):
        return {
            "email": email, "missionId": mission_id, "numLinks": num_links,
            "time": f"{time.time() - t_start:.1f}s", "status": "error",
            "statusText": "Token không hợp lệ", "details": up_err,
        }
    if up_err:
        if job_id and nop_job_should_stop(job_id):
            return stopped_result()
        if logger:
            logger(f"Update status thất bại: {up_err} -> thử lấy mission mới")
        retry_mission_id, retry_err = pick_mission_with_auth_retry()
        if retry_err and 'HTTP 401' in retry_err:
            up_err = retry_err
        elif retry_mission_id:
            if logger:
                logger(f"Đang add mission (sau update lỗi): {retry_mission_id}")
            retry_mid, used_key_add, add_err = add_worker_with_auth_retry(retry_mission_id)
            if retry_mid:
                mission_id = retry_mission_id
                mid = retry_mid
                if logger:
                    logger(
                        f"WORKER_SPAM_ID UP SAU RETRY: {mid} | "
                        f"endpoint={cfg['update_path'].format(mid=mid)}"
                    )
                post_total, used_key_upd, up_err = update_status_with_auth_retry(mid, payload)
                if up_err == "STOP_REQUESTED":
                    return stopped_result()
                if not up_err and logger:
                    logger(f"Update worker {mid} được chấp nhận bằng api_key={used_key_upd}")
        if up_err and 'HTTP 401' in str(up_err):
            return {
                "email": email, "missionId": mission_id, "numLinks": num_links,
                "time": f"{time.time() - t_start:.1f}s", "status": "error",
                "statusText": "Token không hợp lệ", "details": up_err,
            }

    elapsed = time.time() - t_start

    if up_err:
        return {
            "email": email,
            "missionId": mission_id,
            "numLinks": num_links,
            "time": f"{elapsed:.1f}s",
            "status": "error",
            "statusText": "Update status thất bại",
            "details": up_err
        }

    # Kiểm tra lại totalResults bằng API check links
    if logger:
        logger("Đang kiểm tra totalResults...")
    final_total, check_err = nop_check_links(session, cfg, token_login, mid)
    # API /link có thể chưa kịp lập chỉ mục và trả 0 ngay sau update status.
    # Khi đó giữ số API update vừa ghi nhận thay vì ghi đè bằng 0.
    if final_total is not None and (final_total > 0 or post_total is None):
        post_total = final_total
    else:
        post_total = nop_parse_total_results(post_total)

    # Đánh giá theo từng file: chỉ 0 link mới là thất bại.
    # Dưới 80% vẫn hoàn tất job, nhưng được đánh dấu là thành công chưa đủ.
    confirmation_rate = (post_total / num_links) if post_total is not None and num_links > 0 else 0
    if post_total is None or post_total <= 0:
        details = f"Đã ghi nhận 0/{num_links} link (0.0%); không có link nào được xác nhận"
        if check_err:
            details += f" | check_links: {check_err}"
        return {
            "email": email,
            "missionId": mission_id,
            "numLinks": num_links,
            "time": f"{elapsed:.1f}s",
            "status": "error",
            "statusText": "Up thất bại",
            "details": details
        }

    is_complete = confirmation_rate > 0.8
    status_text = "Thành công" if is_complete else "Thành công nhưng chưa đủ"
    details = (
        f"Up {num_links} link, đã ghi nhận {post_total}/{num_links} "
        f"({confirmation_rate:.1%})"
    )
    if not is_complete:
        details += "; thiếu so với ngưỡng 80%"

    # Chỉ lưu comment_id của link thực sự có trong kết quả /link của worker.
    confirmed_links, confirmed_err = nop_fetch_all_worker_links(session, cfg, token_login, mid)
    if not confirmed_err:
        submitted_ids = {nop_extract_comment_id(link) for link in links}
        confirmed_ids = set()
        for item in confirmed_links:
            if isinstance(item, dict):
                if not nop_worker_link_is_confirmed(item):
                    continue
                for field in ('link', 'url', 'linkUrl', 'link_url'):
                    value = item.get(field)
                    if isinstance(value, dict):
                        value = value.get('url') or value.get('link')
                    cid = nop_extract_comment_id(value)
                    if cid in submitted_ids:
                        confirmed_ids.add(cid)
        saved_count = nop_record_uploaded_comments(
            email,
            [link for link in links if nop_extract_comment_id(link) in confirmed_ids],
            job_id,
        )
        if logger:
            logger(f"Đã lưu {saved_count} comment_id được API xác nhận thành công cho {email}")
    elif logger:
        logger(f"Chưa lưu comment_id: không xác nhận được từng link từ /link ({confirmed_err})")
    file_deleted = False

    return {
        "email": email,
        "missionId": mission_id,
        "numLinks": num_links,
        "time": f"{elapsed:.1f}s",
        "status": "completed",
        "statusText": status_text,
        "ip": public_ip,
        "fileDeleted": file_deleted,
        "details": f"{details}, IP: {public_ip}, {'đã xóa file' if file_deleted else 'chưa xóa file'}",
        "confirmedLinks": int(post_total),
    }

# Boot id để frontend biết server vừa restart -> bắt chọn lại URL (theo yêu cầu F5/tab giữ URL cũ)
NOP_SERVER_BOOT_ID = str(uuid.uuid4())

# Global state for NOP tasks
nop_stop_flag = False
nop_lock = threading.Lock()
nop_jobs = {}
nop_job_runners = set()

NOP_SESSIONS_DIR = os.path.join("config_all", "nop_sessions")
NOP_SESSIONS_FILE = os.path.join(NOP_SESSIONS_DIR, "sessions.json")
NOP_UPLOADS_BASE = os.path.join("config_all", "nop_uploads")
NOP_UPLOADED_COMMENTS_FILE = os.path.join("config_all", "nop_uploaded_comments.json")
_NOP_UPLOADED_COMMENTS_LOCK = threading.Lock()
_NOP_PERSIST_LOCK = threading.Lock()
_NOP_LAST_DELAY_PERSIST = {}
_NOP_DELAY_THROTTLE_SEC = 1.0


def _nop_ensure_dirs():
    try:
        os.makedirs(NOP_SESSIONS_DIR, exist_ok=True)
        os.makedirs(NOP_UPLOADS_BASE, exist_ok=True)
    except Exception:
        pass


def _durable_write_json(path, data):
    """Ghi JSON chống mất/corrupt khi mất điện: write tmp + fsync + backup + replace."""
    try:
        os.makedirs(os.path.dirname(os.path.abspath(path)) or ".", exist_ok=True)
    except Exception:
        pass
    tmp_path = str(path) + ".tmp"
    bak_path = str(path) + ".bak"
    with open(tmp_path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
        try:
            f.flush()
            os.fsync(f.fileno())
        except Exception:
            pass
    try:
        if os.path.exists(path):
            try:
                with open(path, "rb") as rf, open(bak_path, "wb") as wf:
                    wf.write(rf.read())
            except Exception:
                pass
    except Exception:
        pass
    os.replace(tmp_path, path)
    try:
        dir_fd = os.open(os.path.dirname(os.path.abspath(path)) or ".", os.O_RDONLY)
        try:
            os.fsync(dir_fd)
        finally:
            os.close(dir_fd)
    except Exception:
        pass


def _durable_read_json(path, default):
    for candidate in (path, str(path) + ".bak", str(path) + ".tmp"):
        try:
            if not os.path.exists(candidate):
                continue
            if os.path.getsize(candidate) == 0:
                continue
            with open(candidate, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            continue
    return default


def nop_extract_comment_id(link):
    """Tách comment_id dạng số từ link FB, ví dụ ...?comment_id=1454546506772410 -> '1454546506772410'."""
    try:
        raw = str(link or '').strip()
        if not raw:
            return ''
        parsed = _cl_urlparse(raw)
        query = (parsed.query or '').strip()
        frag = (parsed.fragment or '').strip()
        for source in (query, frag):
            if source:
                try:
                    value = str(_cl_parse_qs(source).get('comment_id', [''])[0] or '').strip()
                    if value.isdigit():
                        return value
                except Exception:
                    pass
        match = re.search(r'[?&#]comment_id=(\d+)', raw)
        if match:
            return match.group(1)
        return ''
    except Exception:
        return ''


_NOP_UPLOADED_COMMENTS_MEM_CACHE = {'mtime_ns': None, 'size': None, 'data': None}


def nop_load_uploaded_comments():
    try:
        try:
            st = os.stat(NOP_UPLOADED_COMMENTS_FILE)
            mtime_ns, size = st.st_mtime_ns, st.st_size
        except OSError:
            return {}
        cached = _NOP_UPLOADED_COMMENTS_MEM_CACHE
        if cached['data'] is not None and cached['mtime_ns'] == mtime_ns and cached['size'] == size:
            return cached['data']
        raw = _durable_read_json(NOP_UPLOADED_COMMENTS_FILE, {})
        data = raw if isinstance(raw, dict) else {}
        cached['mtime_ns'] = mtime_ns
        cached['size'] = size
        cached['data'] = data
        return data
    except Exception:
        return {}


def nop_save_uploaded_comments(records):
    _nop_ensure_dirs()
    _durable_write_json(NOP_UPLOADED_COMMENTS_FILE, records)
    try:
        st = os.stat(NOP_UPLOADED_COMMENTS_FILE)
        _NOP_UPLOADED_COMMENTS_MEM_CACHE['mtime_ns'] = st.st_mtime_ns
        _NOP_UPLOADED_COMMENTS_MEM_CACHE['size'] = st.st_size
        _NOP_UPLOADED_COMMENTS_MEM_CACHE['data'] = records if isinstance(records, dict) else {}
    except OSError:
        _NOP_UPLOADED_COMMENTS_MEM_CACHE['data'] = None


def nop_get_uploaded_comment_conflicts(email, comment_ids, records=None):
    email_key = str(email or '').strip().lower()
    wanted = {str(value or '').strip() for value in (comment_ids or []) if str(value or '').strip().isdigit()}
    if not email_key or not wanted:
        return {}
    if records is None:
        with _NOP_UPLOADED_COMMENTS_LOCK:
            records = nop_load_uploaded_comments()
    by_email = records.get(email_key) if isinstance(records.get(email_key), dict) else {}
    # Chỉ tính bản ghi đã up thành công; bản ghi cũ không có status vẫn tính để tương thích.
    return {
        comment_id: dict(by_email[comment_id])
        for comment_id in wanted
        if isinstance(by_email.get(comment_id), dict)
        and str(by_email.get(comment_id, {}).get('status') or 'success').strip().lower() == 'success'
    }


def nop_record_uploaded_comments(email, links, job_id=''):
    email_key = str(email or '').strip().lower()
    job_id = str(job_id or '').strip()
    if not email_key:
        return 0
    comment_ids = {nop_extract_comment_id(link) for link in (links or [])}
    comment_ids.discard('')
    if not comment_ids:
        return 0
    with _NOP_UPLOADED_COMMENTS_LOCK:
        records = nop_load_uploaded_comments()
        by_email = records.setdefault(email_key, {})
        if not isinstance(by_email, dict):
            by_email = {}
            records[email_key] = by_email
        saved_at = time.time()
        for comment_id in comment_ids:
            by_email[comment_id] = {
                'comment_id': comment_id,
                'email': str(email or '').strip(),
                'job_id': str(job_id or '').strip(),
                'saved_at': saved_at,
                # Chỉ lưu link đã up thành công (được API /link xác nhận active).
                'status': 'success',
            }
        nop_save_uploaded_comments(records)
    return len(comment_ids)


def _nop_serialize_jobs():
    data = {}
    with nop_lock:
        for jid, job in (nop_jobs or {}).items():
            try:
                data[str(jid)] = {
                    "id": job.get("id", jid),
                    "job_id": job.get("id", jid),
                    "status": job.get("status", "queued"),
                    "stop": bool(job.get("stop")),
                    "pause": bool(job.get("pause")),
                    "paused": bool(job.get("pause")),
                    "delay_remaining": float(job.get("delay_remaining", 0) or 0),
                    "total": int(job.get("total", 0) or 0),
                    "current": int(job.get("current", 0) or 0),
                    "completed": sorted(list(job.get("completed") or [])),
                    "completed_indices": sorted(list(job.get("completed") or [])),
                    "results": list(job.get("results") or []),
                    "logs": list(job.get("logs") or [])[-800:],
                    "created_at": float(job.get("created_at", 0) or 0),
                    "started_at": job.get("started_at"),
                    "finished_at": job.get("finished_at"),
                    "system": job.get("system", ""),
                    "proxy_mode": job.get("proxy_mode", "thuecloud"),
                    "num_workers": int(job.get("num_workers", 1) or 1),
                    "check_nop_enabled": bool(job.get("check_nop_enabled", False)),
                    "tasks": list(job.get("tasks") or []),
                    "delay_min": job.get("delay_min", 0),
                    "delay_max": job.get("delay_max", 0),
                    "allowed_urls": job.get("allowed_urls"),
                    "mission_url_counts": dict(job.get("mission_url_counts") or {}),
                    "retry_indices": job.get("retry_indices"),
                }
            except Exception:
                continue
    return data


def _nop_persist_sessions(force=False, throttle_delay=False, job_id=None):
    try:
        _nop_ensure_dirs()
        if throttle_delay and job_id:
            now = time.time()
            last = _NOP_LAST_DELAY_PERSIST.get(str(job_id), 0)
            if not force and (now - last) < _NOP_DELAY_THROTTLE_SEC:
                return
            _NOP_LAST_DELAY_PERSIST[str(job_id)] = now
        payload = _nop_serialize_jobs()
        with _NOP_PERSIST_LOCK:
            _durable_write_json(NOP_SESSIONS_FILE, payload)
    except Exception:
        pass


def _nop_load_persistent_sessions():
    try:
        _nop_ensure_dirs()
        raw = _durable_read_json(NOP_SESSIONS_FILE, None)
        if not isinstance(raw, dict):
            return
        with nop_lock:
            for jid, job in raw.items():
                if not isinstance(job, dict):
                    continue
                jid = str(jid or job.get("id") or job.get("job_id") or "").strip()
                if not jid:
                    continue
                job.setdefault("id", jid)
                job.setdefault("job_id", jid)
                if "completed" not in job and "completed_indices" in job:
                    job["completed"] = job.get("completed_indices") or []
                job["completed"] = sorted(list(job.get("completed") or []))
                job["results"] = list(job.get("results") or [])
                job["logs"] = list(job.get("logs") or [])
                job["total"] = int(job.get("total", 0) or 0)
                job["current"] = int(job.get("current", 0) or 0)
                if "paused" in job and "pause" not in job:
                    job["pause"] = bool(job.get("paused"))
                if "mission_url_counts" not in job or not isinstance(job.get("mission_url_counts"), dict):
                    job["mission_url_counts"] = dict(job.get("mission_url_counts") or {}) if isinstance(job.get("mission_url_counts"), dict) else {}
                if "allowed_urls" not in job:
                    job["allowed_urls"] = job.get("allowed_urls")
                job.setdefault("delay_min", 0)
                job.setdefault("delay_max", 0)
                job.setdefault("system", job.get("system") or "")
                job["proxy_mode"] = str(job.get("proxy_mode") or "thuecloud").strip().lower()
                if job["proxy_mode"] not in ("thuecloud", "socknode"):
                    job["proxy_mode"] = "thuecloud"
                job["num_workers"] = max(1, min(5, int(job.get("num_workers", 1) or 1)))
                job["check_nop_enabled"] = bool(job.get("check_nop_enabled", False))
                job.setdefault("tasks", list(job.get("tasks") or []))
                nop_jobs[jid] = job
    except Exception:
        pass


def _nop_resume_persistent_jobs():
    to_resume = []
    with nop_lock:
        for jid, job in list(nop_jobs.items()):
            if bool(job.get("pause")) or bool(job.get("paused")):
                if str(job.get("status") or "").lower() != "paused":
                    job["status"] = "paused"
                continue
            st = str(job.get("status") or "").lower()
            if st in ("queued", "running"):
                completed = set(job.get("completed") or job.get("completed_indices") or [])
                total = int(job.get("total", 0) or 0)
                if total and len(completed) >= total:
                    job["status"] = "completed"
                    job["finished_at"] = job.get("finished_at") or time.time()
                    continue
                to_resume.append((jid, job))
    for jid, job in to_resume:
        try:
            tasks = job.get("tasks") or []
            system = job.get("system") or "tf"
            delay_min = float(job.get("delay_min", 0) or 0)
            delay_max = float(job.get("delay_max", 0) or 0)
            allowed_urls = job.get("allowed_urls")
            proxy_mode = job.get("proxy_mode", "thuecloud")
            num_workers = max(1, min(5, int(job.get("num_workers", 1) or 1)))
            check_nop_enabled = bool(job.get("check_nop_enabled", False))
            missing_files = [
                str(task.get("filepath") or "")
                for task in tasks
                if isinstance(task, dict)
                and (not nop_normalize_filepath(task.get("filepath"))
                     or not os.path.isfile(nop_normalize_filepath(task.get("filepath"))))
            ]
            if missing_files:
                with nop_lock:
                    job["status"] = "error"
                    job["finished_at"] = time.time()
                nop_job_log(jid, "Không thể tiếp tục: thiếu file Excel đã tải lên server", "error")
                continue
            with nop_lock:
                job["status"] = "queued"
                job["stop"] = False
            threading.Thread(target=nop_run_upload_job, args=(jid, tasks, system, delay_min, delay_max, allowed_urls, [], proxy_mode, num_workers, check_nop_enabled), daemon=True).start()
        except Exception:
            continue
    if to_resume:
        _nop_persist_sessions(force=True)


def nop_job_log(job_id, message, log_type='info'):
    with nop_lock:
        job = nop_jobs.get(job_id)
        if job is not None:
            job['logs'].append({
                'time': time.time(),
                'message': message,
                'type': log_type,
            })
    _nop_persist_sessions()


def nop_job_should_stop(job_id):
    with nop_lock:
        job = nop_jobs.get(job_id)
        return job is None or bool(job.get('stop')) or nop_stop_flag


def nop_job_is_paused(job_id):
    with nop_lock:
        job = nop_jobs.get(job_id)
        return bool(job and job.get('pause'))


def nop_wait_if_paused(job_id):
    paused_flag = False
    while nop_job_is_paused(job_id):
        if not paused_flag:
            paused_flag = True
            _nop_persist_sessions(force=True)
        if nop_job_should_stop(job_id):
            return False
        time.sleep(0.5)
    if paused_flag:
        _nop_persist_sessions(force=True)
    return not nop_job_should_stop(job_id)


def nop_wait_for_job(job_id, seconds):
    remaining = max(0, float(seconds or 0))
    with nop_lock:
        job = nop_jobs.get(job_id)
        if job is not None:
            job['delay_remaining'] = remaining
    _nop_persist_sessions(force=True)
    while remaining > 0:
        if nop_job_should_stop(job_id):
            _nop_persist_sessions(force=True)
            return False
        if nop_job_is_paused(job_id):
            if not nop_wait_if_paused(job_id):
                return False
            continue
        step = min(1, remaining)
        time.sleep(step)
        if not nop_job_is_paused(job_id):
            remaining = max(0, remaining - step)
            with nop_lock:
                job = nop_jobs.get(job_id)
                if job is not None:
                    job['delay_remaining'] = remaining
            _nop_persist_sessions(throttle_delay=True, job_id=job_id)
    with nop_lock:
        job = nop_jobs.get(job_id)
        if job is not None:
            job['delay_remaining'] = 0
    _nop_persist_sessions(force=True)
    return True


def _nop_result_is_ok(result):
    return isinstance(result, dict) and str(result.get("status") or "").lower() == "completed"


def _nop_job_ok_fail_counts(job):
    results = [r for r in (job.get("results") or []) if isinstance(r, dict)]
    ok = sum(1 for r in results if _nop_result_is_ok(r))
    fail = len(results) - ok
    total = int(job.get("total", 0) or 0) or len(results)
    return ok, fail, total


def _nop_job_all_success(job):
    if not isinstance(job, dict):
        return False
    if str(job.get("status") or "").lower() != "completed":
        return False
    if bool(job.get("stop")):
        return False
    ok, fail, total = _nop_job_ok_fail_counts(job)
    return fail == 0 and total > 0 and ok >= total


def nop_append_job_result(job_id, result, task_index=None):
    """Ghi kết quả theo chỉ số task để worker hoàn tất lệch thứ tự vẫn checkpoint đúng."""
    with nop_lock:
        job = nop_jobs.get(job_id)
        if job is not None:
            if task_index is not None:
                task_index = int(task_index)
                result = dict(result)
                result['task_index'] = int(task_index)
                for position, previous in enumerate(job['results']):
                    if isinstance(previous, dict) and previous.get('task_index') == task_index:
                        job['results'][position] = result
                        break
                else:
                    job['results'].append(result)
            else:
                job['results'].append(result)
            if task_index is None:
                try:
                    task_index = int(job.get("current", 0) or 0) - 1
                except (TypeError, ValueError):
                    task_index = None
            if task_index is not None and task_index >= 0:
                completed = set(job.get("completed") or [])
                completed.add(task_index)
                job["completed"] = sorted(completed)
            job["current"] = len(set(job.get("completed") or []))
    _nop_persist_sessions()



def nop_build_upload_auth_context(login_auth, proxy_mode, job_id, email):
    """Tạo session độc lập cho request up; Socknode lỗi mới dùng direct session login."""
    if proxy_mode != 'socknode':
        return login_auth, login_auth.get('ip', 'unknown')
    try:
        up_session, exit_ip = create_socknode_session(session_key=email)
        context = dict(login_auth)
        context['session'] = up_session
        context['ip'] = exit_ip
        nop_job_log(job_id, f"Socknode hoạt động cho up: {email}, exit IP: {exit_ip}", 'success')
        return context, exit_ip
    except Exception as error:
        direct_session = requests.Session()
        direct_session.trust_env = False
        fallback_ip = get_direct_ip_cached() or 'unknown'
        context = dict(login_auth)
        context['session'] = direct_session
        context['ip'] = fallback_ip
        nop_job_log(job_id, f"Socknode up lỗi ({error}); fallback direct, IP: {fallback_ip}", 'warning')
        return context, fallback_ip


def nop_make_invalid_task_result(task, reason):
    return {
        "email": task.get('email', ''),
        "missionId": task.get('missionId', '') or "(tự động random)",
        "numLinks": 0, "time": "0s", "status": "error",
        "statusText": "Thiếu thông tin", "details": reason, "ip": "unknown",
    }

def nop_normalize_filepath(filepath):
    raw = str(filepath or '')
    if not raw:
        return ''
    normalized = raw.replace('﻿', '').replace('​', '').strip().strip('"').strip("'")
    normalized = os.path.expandvars(os.path.expanduser(normalized))
    normalized = normalized.replace('\\', os.sep).replace('/', os.sep)
    return os.path.normpath(normalized)


def nop_get_upload_match_name(filepath):
    raw = str(filepath or '').replace('\\', '/').strip()
    return os.path.basename(raw).strip().lower()


def _nop_run_upload_job(job_id, tasks, system, delay_min, delay_max, allowed_urls=None, temp_uploaded_paths=None, proxy_mode='thuecloud', num_workers=1, check_nop_enabled=False):
    stopped = False
    total = len(tasks)
    proxy_mode = str(proxy_mode or 'thuecloud').strip().lower()
    if proxy_mode not in ('thuecloud', 'socknode'):
        proxy_mode = 'thuecloud'
    try:
        workers = max(1, min(5, int(num_workers or 1)))
    except (TypeError, ValueError):
        workers = 1
    if proxy_mode == 'thuecloud':
        workers = 1
    check_nop_enabled = bool(check_nop_enabled)

    with nop_lock:
        job = nop_jobs.get(job_id)
        if job is not None:
            job.update(status='running', started_at=time.time(), proxy_mode=proxy_mode, num_workers=workers, check_nop_enabled=check_nop_enabled)
    _nop_persist_sessions(force=True)
    nop_job_log(
        job_id,
        f"Bắt đầu xử lý {total} task, hệ thống: {system}, proxy: {proxy_mode}, worker: {workers}, check link đã nộp: {'BẬT (3 link/file)' if check_nop_enabled else 'TẮT'}",
        'info',
    )
    if allowed_urls is not None:
        nop_job_log(job_id, f"Chỉ random mission thuộc {len(nop_get_allowed_url_set(allowed_urls))} URL đã chọn", 'info')
    with nop_lock:
        job = nop_jobs.get(job_id, {})
        retry_indices = job.get('retry_indices')
        completed_snapshot = set(job.get('completed') or [])
        if retry_indices is not None:
            completed_snapshot.update(set(range(total)) - set(retry_indices))
    if completed_snapshot:
        nop_job_log(job_id, f"Tiếp tục từ checkpoint: đã xong {len(completed_snapshot)}/{total} task", 'info')

    valid_tasks, accounts, account_order = [], {}, []
    for i, raw_task in enumerate(tasks):
        if i in completed_snapshot:
            continue
        task = dict(raw_task) if isinstance(raw_task, dict) else {}
        email, password = task.get('email', ''), task.get('password', '')
        filepath = nop_normalize_filepath(task.get('filepath', ''))
        if not all([email, password, filepath]):
            nop_append_job_result(job_id, nop_make_invalid_task_result(task, 'Thiếu email/password/filepath'), task_index=i)
            nop_job_log(job_id, f"[{i + 1}/{total}] Bỏ qua: thiếu thông tin", 'warning')
            continue
        task['filepath'] = filepath
        valid_tasks.append((i, task))
        email_key = str(email).strip().lower()
        if email_key not in accounts:
            accounts[email_key] = {'email': email, 'password': password}
            account_order.append(email_key)

    used_ips, email_ips = set(), {}
    account_auth, account_errors, account_up_context, account_up_ip = {}, {}, {}, {}
    account_lock = threading.Lock()

    def account_has_cached_auth(email_key):
        account = accounts.get(email_key) or {}
        cached_auth, _ = get_cached_auth(account.get('email'), system)
        if cached_auth and cached_auth.get('token'):
            return True
        return bool(get_auth_txt_source_for_email(account.get('email'), system))

    def login_one(index, email_key):
        account = accounts[email_key]
        email, password = account['email'], account['password']
        with account_lock:
            reserved_ips, saved_ips = set(used_ips), dict(email_ips)
        session, token, uid, fp, error, login_ip, used_cache = nop_prepare_session_and_auth(
            email, password, system, proxy_mode=proxy_mode, reserved_ips=reserved_ips,
            email_ips=saved_ips, job_id=job_id,
        )
        with account_lock:
            used_ips.update(reserved_ips)
            email_ips.update(saved_ips)
            if login_ip and login_ip != 'unknown':
                used_ips.add(login_ip)
                email_ips[email_key] = login_ip
        if not token:
            return email_key, None, {'statusText': 'Sai mật khẩu' if error == 'wrong_password' else 'Login thất bại', 'details': error or 'Không thể đăng nhập', 'ip': login_ip or 'unknown'}
        return email_key, {'session': session, 'token': token, 'user_id': uid, 'fp': fp, 'ip': login_ip or 'unknown', 'used_cache': bool(used_cache)}, None

    def store_login(index, email_key, auth, error):
        email = accounts[email_key]['email']
        if error:
            account_errors[email_key] = error
            nop_job_log(job_id, f"[Login {index + 1}/{len(account_order)}] {error['statusText']}: {email} | {error['details']}", 'error')
            return
        account_auth[email_key] = auth
        up_context, up_ip = nop_build_upload_auth_context(auth, proxy_mode, job_id, email)
        up_context['rejected_workers'] = set()
        account_up_context[email_key], account_up_ip[email_key] = up_context, up_ip
        if auth.get('used_cache'):
            nop_job_log(job_id, f"[Auth {index + 1}/{len(account_order)}] Dùng Bearer token từ auth.txt/cache: {email}, IP up: {up_ip}", 'success')
        else:
            nop_job_log(job_id, f"[Login {index + 1}/{len(account_order)}] Thành công: {email}, IP login: {auth['ip']}, IP up: {up_ip}, đã lấy Bearer token", 'success')

    if proxy_mode == 'socknode' and account_order:
        with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
            pending = {pool.submit(login_one, index, key): (index, key) for index, key in enumerate(account_order)}
            outcomes = []
            for future in concurrent.futures.as_completed(pending):
                index, key = pending[future]
                try:
                    _, auth, error = future.result()
                except Exception as exc:
                    auth, error = None, {'statusText': 'Login thất bại', 'details': str(exc), 'ip': 'unknown'}
                outcomes.append((index, key, auth, error))
            for index, key, auth, error in sorted(outcomes):
                store_login(index, key, auth, error)
    else:
        previous_needed_login = False
        for index, key in enumerate(account_order):
            if nop_job_should_stop(job_id) or not nop_wait_if_paused(job_id):
                stopped = True
                break
            needs_login = not account_has_cached_auth(key)
            if previous_needed_login and needs_login:
                nop_job_log(job_id, f"Đổi IP ThuêCloud, countdown {NOP_AUTH_ACCOUNT_GAP_SECONDS:.0f}s trước login acc tiếp theo", 'info')
                if not nop_wait_for_job(job_id, NOP_AUTH_ACCOUNT_GAP_SECONDS):
                    stopped = True
                    break
            _, auth, error = login_one(index, key)
            store_login(index, key, auth, error)
            previous_needed_login = needs_login and not (auth and auth.get('used_cache'))

    def upload_one(index, task):
        email, password, mission_id = task.get('email', ''), task.get('password', ''), task.get('missionId', '')
        email_key = str(email).strip().lower()
        if nop_job_should_stop(job_id) or not nop_wait_if_paused(job_id):
            return None
        error = account_errors.get(email_key)
        if error:
            result = {'email': email, 'missionId': mission_id or '(tự động random)', 'numLinks': 0, 'time': '0s', 'status': 'error', 'statusText': error['statusText'], 'details': error['details'], 'ip': error['ip']}
        else:
            auth_context = account_up_context.get(email_key)
            if not auth_context:
                result = {'email': email, 'missionId': mission_id or '(tự động random)', 'numLinks': 0, 'time': '0s', 'status': 'error', 'statusText': 'Chưa có token', 'details': 'Acc chưa login thành công nên không có Bearer token', 'ip': 'unknown'}
            else:
                mission_log = str(mission_id or '').strip() or '(tự động random)'
                nop_job_log(job_id, f"[{index + 1}/{total}] Đang up: {email} | mission={mission_log}", 'info')
                try:
                    result = nop_upload_links_per_row(email, password, mission_id, task['filepath'], system,
                        reserved_ips=used_ips, email_ips=email_ips, auth_context=auth_context,
                        allowed_urls=allowed_urls,
                        logger=lambda message: nop_job_log(job_id, f"[{index + 1}/{total}] {message}", 'info'),
                        job_id=job_id,
                        check_nop_enabled=check_nop_enabled)
                except Exception as exc:
                    result = {'email': email, 'missionId': mission_id or '(tự động random)', 'numLinks': 0, 'time': '0s', 'status': 'error', 'statusText': 'Lỗi xử lý', 'details': str(exc), 'ip': account_up_ip.get(email_key, 'unknown')}
                result['ip'] = result.get('ip') or account_up_ip.get(email_key, 'unknown')
        nop_append_job_result(job_id, result, task_index=index)
        res_status = result.get('status')
        log_level = 'success' if res_status == 'completed' else ('warning' if res_status == 'skipped' else 'error')
        nop_job_log(job_id, f"[{index + 1}/{total}] {result['statusText']}: {result.get('details', '-')}", log_level)
        if res_status == 'completed':
            sheet_count = result.get('confirmedLinks')
            if sheet_count is None:
                sheet_count = result.get('numLinks') or 0
            try:
                sheet_count = int(sheet_count)
            except (TypeError, ValueError):
                sheet_count = 0
            sent_links = result.get('numLinks') or 0
            try:
                sent_links = int(sent_links)
            except (TypeError, ValueError):
                sent_links = 0
            if sent_links > 0 and sheet_count > sent_links:
                sheet_count = sent_links
            sheet_ok, sheet_msg = add_uploaded_links_to_google_sheet(result.get('email') or email, sheet_count)
            if sheet_ok:
                nop_job_log(job_id, f"[{index + 1}/{total}] Cột E: +{sheet_count} link cho {result.get('email') or email} -> {sheet_msg}", 'success')
            else:
                nop_job_log(job_id, f"[{index + 1}/{total}] Không ghi được cột E cho {result.get('email') or email}: {sheet_msg}", 'warning')
        if res_status == 'skipped':
            return 'skipped'
        return res_status == 'completed'

    def run_account_tasks(items):
        nonlocal stopped
        for position, (index, task) in enumerate(items):
            outcome = upload_one(index, task)
            if outcome is None:
                return False
            if outcome != 'skipped' and position < len(items) - 1 and (delay_min > 0 or delay_max > 0):
                delay = random.uniform(delay_min * 60, delay_max * 60)
                nop_job_log(job_id, f"Delay {delay:.1f}s trước task tiếp theo", 'info')
                if not nop_wait_for_job(job_id, delay):
                    return False
        return True

    if not stopped:
        if proxy_mode == 'socknode' and workers > 1:
            by_account = {}
            for index, task in valid_tasks:
                by_account.setdefault(str(task.get('email', '')).strip().lower(), []).append((index, task))
            with concurrent.futures.ThreadPoolExecutor(max_workers=min(workers, len(by_account) or 1)) as pool:
                futures = [pool.submit(run_account_tasks, group) for group in by_account.values()]
                for future in concurrent.futures.as_completed(futures):
                    try:
                        if future.result() is False:
                            stopped = True
                    except Exception as exc:
                        nop_job_log(job_id, f"Lỗi worker Socknode: {exc}", 'error')
                        stopped = True
        else:
            stopped = not run_account_tasks(valid_tasks)

    with nop_lock:
        job = nop_jobs.get(job_id)
        job_stopped = bool(job and job.get('stop'))
        if job is not None:
            job['status'] = 'stopped' if stopped or job_stopped else 'completed'
            job['retry_indices'] = None
            job['finished_at'] = time.time()
        all_tasks_succeeded = _nop_job_all_success(job)

    if all_tasks_succeeded:
        completed_filepaths = {
            nop_normalize_filepath(task.get('filepath')) for task in tasks
            if isinstance(task, dict) and nop_normalize_filepath(task.get('filepath'))
        }
        for filepath in completed_filepaths:
            try:
                normalized_path = os.path.abspath(filepath)
                durable_base = os.path.abspath(os.path.normpath(NOP_UPLOADS_BASE))
                if os.path.isfile(filepath) and os.path.commonpath([normalized_path, durable_base]) == durable_base:
                    os.remove(filepath)
            except Exception as error:
                print(f"Không xóa được file {filepath}: {error}")

    for temp_path in temp_uploaded_paths or []:
        try:
            normalized_temp = os.path.abspath(os.path.normpath(temp_path or ''))
            durable_base = os.path.abspath(os.path.normpath(NOP_UPLOADS_BASE))
            if temp_path and os.path.exists(temp_path) and os.path.commonpath([normalized_temp, durable_base]) != durable_base:
                os.remove(temp_path)
        except Exception:
            pass

    nop_job_log(job_id, 'Đã dừng theo yêu cầu' if stopped else 'Hàng đợi đã xử lý xong', 'warning' if stopped else 'success')
    _nop_persist_sessions(force=True)


def nop_run_upload_job(job_id, tasks, system, delay_min, delay_max, allowed_urls=None, temp_uploaded_paths=None, proxy_mode='thuecloud', num_workers=1, check_nop_enabled=False):
    try:
        with nop_lock:
            nop_job_runners.add(str(job_id))
        _nop_run_upload_job(
            job_id,
            tasks,
            system,
            delay_min,
            delay_max,
            allowed_urls,
            temp_uploaded_paths,
            proxy_mode,
            num_workers,
            check_nop_enabled,
        )
    except Exception as error:
        with nop_lock:
            job = nop_jobs.get(job_id)
            if job is not None:
                job['status'] = 'error'
                job['finished_at'] = time.time()
        _nop_persist_sessions(force=True)
        nop_job_log(job_id, f"Lỗi nền khi xử lý hàng đợi: {error}", 'error')
    finally:
        with nop_lock:
            nop_job_runners.discard(str(job_id))


def nop_start_job_thread_if_needed(job_id):
    with nop_lock:
        job = nop_jobs.get(job_id)
        if job is None:
            return False, "Không tìm thấy job"
        if str(job_id) in nop_job_runners:
            return True, ""
        tasks = list(job.get("tasks") or [])
        system = job.get("system") or "tf"
        delay_min = float(job.get("delay_min", 0) or 0)
        delay_max = float(job.get("delay_max", 0) or 0)
        allowed_urls = job.get("allowed_urls")
        proxy_mode = job.get("proxy_mode", "thuecloud")
        num_workers = max(1, min(5, int(job.get("num_workers", 1) or 1)))
        check_nop_enabled = bool(job.get("check_nop_enabled", False))
        job["stop"] = False
        if job.get("status") in ("stopped", "error", "completed"):
            job["status"] = "queued"
            job["finished_at"] = None
    threading.Thread(
        target=nop_run_upload_job,
        args=(job_id, tasks, system, delay_min, delay_max, allowed_urls, [], proxy_mode, num_workers, check_nop_enabled),
        daemon=True,
    ).start()
    return True, ""


@app.route('/api/nop-prepare-merge', methods=['POST'])
@admin_required
def nop_prepare_merge():
    """Gộp và chia đều file Excel theo số mission đã chọn, dùng được cho file browser và file server."""
    try:
        tasks = json.loads(request.form.get('tasks', '[]'))
        mission_capacity = int(request.form.get('mission_capacity', 0) or 0)
    except (TypeError, ValueError, json.JSONDecodeError):
        return jsonify({"success": False, "error": "Dữ liệu gộp file không hợp lệ"}), 400

    if not isinstance(tasks, list) or not tasks:
        return jsonify({"success": False, "error": "Không có hàng để gộp"}), 400
    if mission_capacity <= 0:
        return jsonify({"success": False, "error": "Phải chọn URL có ít nhất 1 mission trước khi tạo hàng"}), 400

    merge_id = f"merge-{uuid.uuid4().hex}"
    merge_dir = os.path.join(NOP_UPLOADS_BASE, merge_id)
    os.makedirs(merge_dir, exist_ok=True)
    uploaded_file_map = {}
    for storage in request.files.getlist('files'):
        match_name = nop_get_upload_match_name(getattr(storage, 'filename', ''))
        if not match_name or match_name in uploaded_file_map:
            continue
        ext = os.path.splitext(match_name)[1] or '.xlsx'
        saved_path = os.path.join(merge_dir, f"source-{uuid.uuid4().hex}{ext}")
        storage.save(saved_path)
        uploaded_file_map[match_name] = saved_path

    normalized = []
    for raw_task in tasks:
        if not isinstance(raw_task, dict):
            continue
        task = dict(raw_task)
        match_name = str(task.get('fileName') or nop_get_upload_match_name(task.get('filepath'))).strip().lower()
        source_path = uploaded_file_map.get(match_name) or nop_normalize_filepath(task.get('filepath'))
        if not source_path or not os.path.isfile(source_path):
            return jsonify({
                "success": False,
                "error": f"Không tìm thấy file để gộp: {task.get('fileName') or task.get('filepath') or '(không rõ)'}"
            }), 400
        task['filepath'] = source_path
        normalized.append(task)

    groups = {}
    order = []
    for task in normalized:
        email_key = str(task.get('email') or '').strip().lower()
        if email_key not in groups:
            groups[email_key] = []
            order.append(email_key)
        groups[email_key].append(task)

    def _read_links_from_file(file_path):
        """Đọc danh sách link hợp lệ (cột A, bỏ dòng header, giữ nguyên thứ tự) từ 1 file Excel."""
        links = []
        try:
            workbook = openpyxl.load_workbook(file_path, read_only=True, data_only=True)
            sheet = workbook.active
            for row in sheet.iter_rows(min_row=2, max_col=1, values_only=True):
                value = row[0]
                if isinstance(value, str):
                    link = value.strip()
                    if link.lower().startswith('http'):
                        links.append(link)
            workbook.close()
        except Exception as error:
            return None, f"Không đọc được file {file_path}: {error}"
        return links, None

    def _write_links_to_file(file_path, links):
        workbook = openpyxl.Workbook()
        sheet = workbook.active
        sheet.title = 'Links'
        sheet.cell(row=1, column=1, value='Link')
        for row_index, link in enumerate(links, start=2):
            sheet.cell(row=row_index, column=1, value=link)
        workbook.save(file_path)

    output_tasks = []
    merge_logs = []
    for email_key in order:
        group = groups[email_key]
        if len(group) <= mission_capacity:
            output_tasks.extend(group)
            continue

        # Giữ nguyên các file đã khớp mission (giữ missionId + link gốc của nó),
        # chỉ lấy link của các file THỪA rồi chia đều dồn vào các file đã khớp.
        keep_tasks = group[:mission_capacity]
        excess_tasks = group[mission_capacity:]

        keep_links_by_task = []
        for task in keep_tasks:
            links, error = _read_links_from_file(task['filepath'])
            if error:
                return jsonify({"success": False, "error": error}), 400
            keep_links_by_task.append(links)

        keep_seen = set()
        for links in keep_links_by_task:
            for link in links:
                keep_seen.add(link.lower())

        excess_links = []
        excess_seen = set()
        for task in excess_tasks:
            links, error = _read_links_from_file(task['filepath'])
            if error:
                return jsonify({"success": False, "error": error}), 400
            for link in links:
                key = link.lower()
                if key in keep_seen or key in excess_seen:
                    continue
                excess_seen.add(key)
                excess_links.append(link)

        bucket_count = len(keep_tasks)
        base_share, remainder = divmod(len(excess_links), bucket_count)
        shares = []
        cursor = 0
        for index in range(bucket_count):
            size = base_share + (1 if index < remainder else 0)
            shares.append(excess_links[cursor:cursor + size])
            cursor += size

        total_links = sum(len(links) for links in keep_links_by_task) + len(excess_links)
        output_link_counts = []
        group_output_start = len(output_tasks)
        removed_duplicate_links = 0
        for index, task in enumerate(keep_tasks):
            links = list(keep_links_by_task[index]) + shares[index]
            conflicts = nop_get_uploaded_comment_conflicts(
                task.get('email'), (nop_extract_comment_id(link) for link in links)
            )
            duplicate_details = [
                conflicts[cid]
                for cid in (nop_extract_comment_id(link) for link in links)
                if cid in conflicts
            ]
            duplicate_count = len(duplicate_details)
            original_count = len(links)
            if duplicate_count:
                links = [
                    link for link in links
                    if nop_extract_comment_id(link) not in conflicts
                ]
                removed_duplicate_links += duplicate_count
            # Hàng trùng toàn bộ không được tạo lại sau bước gộp.
            if not links:
                continue
            filename = f"merged-{uuid.uuid4().hex}-{index + 1:02d}.xlsx"
            output_path = os.path.join(merge_dir, filename)
            _write_links_to_file(output_path, links)
            output_link_counts.append(len(links))
            output_tasks.append({
                **task,
                'filepath': output_path,
                'fileName': filename,
                # linkCount giữ tổng trước lọc để bảng hiển thị "còn / tổng";
                # file gộp thực tế chỉ chứa các link còn lại.
                'linkCount': original_count,
                'fileSource': 'server',
                'duplicateDetails': duplicate_details,
                'duplicateCount': duplicate_count,
                'hasDuplicateUploaded': duplicate_count > 0,
                'isFullyDuplicate': False,
                'autoMerged': True,
                'mergedSourceFileCount': len(group),
                'mergedOutputFileCount': 0,
                'mergedAddedLinks': len(shares[index]),
            })

        actual_output_count = len(output_tasks) - group_output_start
        for output_task in output_tasks[group_output_start:]:
            output_task['mergedOutputFileCount'] = actual_output_count

        merge_logs.append({
            'email': group[0].get('email', email_key),
            'source_files': len(group),
            'output_files': actual_output_count,
            'kept_files': actual_output_count,
            'excess_files': len(excess_tasks),
            'total_links': max(0, total_links - removed_duplicate_links),
            'duplicate_links_removed': removed_duplicate_links,
            'excess_links': len(excess_links),
            'min_links': min(output_link_counts) if output_link_counts else 0,
            'max_links': max(output_link_counts) if output_link_counts else 0,
        })

    return jsonify({
        "success": True,
        "tasks": output_tasks,
        "merge_logs": merge_logs,
        "mission_capacity": mission_capacity,
    })


@app.route('/api/nop-group-by-count', methods=['POST'])
@admin_required
def nop_group_by_count():
    """Gộp cứ mỗi N file của cùng 1 Gmail thành 1 file Excel."""
    is_multipart = bool(request.files or request.form)
    try:
        if is_multipart:
            tasks = json.loads(request.form.get('tasks', '[]'))
            group_size = int(request.form.get('group_size', 1) or 1)
        else:
            body = request.get_json(silent=True) or {}
            tasks = body.get('tasks', [])
            group_size = int(body.get('group_size', 1) or 1)
    except (TypeError, ValueError, json.JSONDecodeError):
        return jsonify({"success": False, "error": "Dữ liệu gộp file không hợp lệ"}), 400

    if not isinstance(tasks, list) or not tasks:
        return jsonify({"success": False, "error": "Không có hàng để gộp"}), 400
    if group_size <= 1:
        return jsonify({"success": True, "tasks": tasks, "group_size": 1, "merged_groups_count": 0})

    merge_id = f"group-{group_size}-{uuid.uuid4().hex[:12]}"
    merge_dir = os.path.join(NOP_UPLOADS_BASE, merge_id)
    os.makedirs(merge_dir, exist_ok=True)
    project_root = os.path.dirname(os.path.abspath(__file__))

    uploaded_file_map = {}
    if is_multipart:
        for storage in request.files.getlist('files'):
            match_name = nop_get_upload_match_name(getattr(storage, 'filename', ''))
            if not match_name or match_name in uploaded_file_map:
                continue
            ext = os.path.splitext(match_name)[1] or '.xlsx'
            saved_path = os.path.join(merge_dir, f"source-{uuid.uuid4().hex}{ext}")
            storage.save(saved_path)
            uploaded_file_map[match_name] = saved_path

    def _read_links_from_file(file_path):
        links = []
        try:
            workbook = openpyxl.load_workbook(file_path, read_only=True, data_only=True)
            sheet = workbook.active
            for row in sheet.iter_rows(min_row=2, max_col=1, values_only=True):
                value = row[0]
                if isinstance(value, str):
                    link = value.strip()
                    if link.lower().startswith('http'):
                        links.append(link)
            workbook.close()
        except Exception as error:
            return None, f"Không đọc được file {file_path}: {error}"
        return links, None

    def _write_links_to_file(file_path, links):
        workbook = openpyxl.Workbook()
        sheet = workbook.active
        sheet.title = 'Links'
        sheet.cell(row=1, column=1, value='Link')
        for row_index, link in enumerate(links, start=2):
            sheet.cell(row=row_index, column=1, value=link)
        workbook.save(file_path)

    groups = {}
    order = []
    for raw_task in tasks:
        if not isinstance(raw_task, dict):
            continue
        task = dict(raw_task)
        email_key = str(task.get('email') or '').strip().lower()
        if email_key not in groups:
            groups[email_key] = []
            order.append(email_key)
        groups[email_key].append(task)

    output_tasks = []
    merged_groups_count = 0
    with _NOP_UPLOADED_COMMENTS_LOCK:
        uploaded_records = nop_load_uploaded_comments()

    for email_key in order:
        group = groups[email_key]
        for chunk_idx in range(0, len(group), group_size):
            chunk = group[chunk_idx:chunk_idx + group_size]
            if len(chunk) == 1:
                single = dict(chunk[0])
                uid = single.get('_uid')
                single['_sourceUids'] = single.get('_sourceUids') or ([uid] if uid else [])
                output_tasks.append(single)
                continue

            combined_links = []
            seen_links = set()
            chunk_link_counts = []
            source_uids = []

            for item in chunk:
                uid = item.get('_uid')
                if isinstance(item.get('_sourceUids'), list) and item.get('_sourceUids'):
                    source_uids.extend(item.get('_sourceUids'))
                elif uid:
                    source_uids.append(uid)
                match_name = str(item.get('fileName') or nop_get_upload_match_name(item.get('filepath'))).strip().lower()
                source_path = uploaded_file_map.get(match_name) or nop_normalize_filepath(item.get('filepath'))
                if not source_path or not os.path.isfile(source_path):
                    return jsonify({
                        "success": False,
                        "error": f"Không tìm thấy file để gộp: {item.get('fileName') or item.get('filepath') or '(không rõ)'}"
                    }), 400
                links, error = _read_links_from_file(source_path)
                if error:
                    return jsonify({"success": False, "error": error}), 400
                chunk_link_counts.append(len(links))
                for link in links:
                    k = link.lower()
                    if k not in seen_links:
                        seen_links.add(k)
                        combined_links.append(link)

            first_task = dict(chunk[0])
            comment_ids = [nop_extract_comment_id(link) for link in combined_links]
            conflicts = nop_get_uploaded_comment_conflicts(
                first_task.get('email'), comment_ids, records=uploaded_records
            )
            duplicate_details = [
                conflicts[cid]
                for cid in comment_ids
                if cid in conflicts
            ]
            duplicate_count = len(duplicate_details)
            original_count = len(combined_links)
            filtered_links = (
                [link for link, cid in zip(combined_links, comment_ids) if cid not in conflicts]
                if duplicate_count else combined_links
            )
            write_links = filtered_links if filtered_links else combined_links

            filename = f"gop{len(chunk)}-{uuid.uuid4().hex[:10]}.xlsx"
            output_path = os.path.join(merge_dir, filename)
            _write_links_to_file(output_path, write_links)
            try:
                rel_output_path = os.path.relpath(output_path, project_root)
            except ValueError:
                rel_output_path = output_path

            merged_groups_count += 1
            output_tasks.append({
                **first_task,
                'filepath': rel_output_path,
                'fileName': filename,
                'linkCount': original_count,
                'fileSource': 'server',
                'duplicateDetails': duplicate_details,
                'duplicateCount': duplicate_count,
                'hasDuplicateUploaded': duplicate_count > 0,
                'isFullyDuplicate': len(filtered_links) == 0 and original_count > 0,
                'checkNopStatus': '',
                'checkNopMessage': '',
                'groupMergedCount': len(chunk),
                'groupMergedLinks': chunk_link_counts,
                '_sourceUids': source_uids,
            })

    return jsonify({
        "success": True,
        "tasks": output_tasks,
        "group_size": group_size,
        "merged_groups_count": merged_groups_count,
    })


@app.route('/api/nop-upload', methods=['POST'])
@admin_required
def nop_upload():
    global nop_stop_flag

    # Log chuẩn đoán: xác nhận request đã tới backend (không log dữ liệu nhạy cảm)
    print("[nop-upload] request received", flush=True)

    is_multipart = bool(request.files)
    temp_uploaded_paths = []

    if is_multipart:
        try:
            tasks = json.loads(request.form.get('tasks', '[]'))
        except Exception:
            tasks = []
        system = request.form.get('system', 'tf')
        proxy_mode = str(request.form.get('proxy_mode', 'thuecloud') or 'thuecloud').strip().lower()
        num_workers = request.form.get('num_workers', 1)
        delay_min = float(request.form.get('delay_min', 0) or 0)
        delay_max = float(request.form.get('delay_max', 0) or 0)
        check_nop_enabled = str(request.form.get('check_nop_enabled', '') or '').strip().lower() in ('1', 'true', 'yes', 'on')
        replace_job_id = str(request.form.get('replace_job_id', '') or '').strip()
        try:
            allowed_urls = json.loads(request.form.get('allowed_urls', 'null'))
        except Exception:
            allowed_urls = None
        try:
            mission_url_counts = json.loads(request.form.get('mission_url_counts', '{}'))
        except Exception:
            mission_url_counts = {}
    else:
        data = request.json or {}
        tasks = data.get('tasks', [])
        system = data.get('system', 'tf')
        proxy_mode = str(data.get('proxy_mode', 'thuecloud') or 'thuecloud').strip().lower()
        num_workers = data.get('num_workers', 1)
        delay_min = float(data.get('delay_min', 0) or 0)
        delay_max = float(data.get('delay_max', 0) or 0)
        check_nop_raw = data.get('check_nop_enabled', False)
        if isinstance(check_nop_raw, str):
            check_nop_enabled = check_nop_raw.strip().lower() in ('1', 'true', 'yes', 'on')
        else:
            check_nop_enabled = bool(check_nop_raw)
        replace_job_id = str(data.get('replace_job_id', '') or '').strip()
        allowed_urls = data.get('allowed_urls') if 'allowed_urls' in data else None
        mission_url_counts = data.get('mission_url_counts') if isinstance(data.get('mission_url_counts'), dict) else {}

    if allowed_urls is not None and not isinstance(allowed_urls, list):
        allowed_urls = None
    if not isinstance(mission_url_counts, dict):
        mission_url_counts = {}

    if proxy_mode not in ('thuecloud', 'socknode'):
        return jsonify({"error": "proxy_mode chỉ hỗ trợ thuecloud hoặc socknode"}), 400
    try:
        num_workers = max(1, min(5, int(num_workers or 1)))
    except (TypeError, ValueError):
        return jsonify({"error": "num_workers không hợp lệ"}), 400

    if not tasks:
        return jsonify({"error": "Không có task nào!"}), 400

    if delay_min > delay_max:
        delay_min, delay_max = delay_max, delay_min

    nop_stop_flag = False
    job_emails = []
    seen_emails = set()
    for task in tasks:
        if not isinstance(task, dict):
            continue
        email = str(task.get('email') or '').strip()
        key = email.lower()
        if email and key not in seen_emails:
            seen_emails.add(key)
            job_emails.append(email)
    # Nếu chạy lại từ một phiên lịch sử cũ (replace_job_id), cập nhật thẳng vào phiên đó thay vì tạo phiên mới.
    job_id = uuid.uuid4().hex
    existing_created_at = None
    with nop_lock:
        if replace_job_id and replace_job_id in nop_jobs and replace_job_id not in nop_job_runners:
            old_job = nop_jobs.get(replace_job_id) or {}
            if old_job.get('status') in ('completed', 'stopped', 'error'):
                job_id = replace_job_id
                existing_created_at = old_job.get('created_at')

    if is_multipart:
        _nop_ensure_dirs()
        upload_dir = os.path.join(NOP_UPLOADS_BASE, job_id)
        os.makedirs(upload_dir, exist_ok=True)
        uploaded_file_map = {}
        for storage in request.files.getlist('files'):
            match_name = nop_get_upload_match_name(getattr(storage, 'filename', ''))
            if not match_name:
                continue
            ext = os.path.splitext(match_name)[1] or '.xlsx'
            saved_path = os.path.join(upload_dir, f"{uuid.uuid4().hex}{ext}")
            storage.save(saved_path)
            temp_uploaded_paths.append(saved_path)
            if match_name not in uploaded_file_map:
                uploaded_file_map[match_name] = saved_path

        normalized_tasks = []
        for task in tasks:
            if not isinstance(task, dict):
                continue
            task_copy = dict(task)
            match_name = str(task_copy.get('fileName') or nop_get_upload_match_name(task_copy.get('filepath'))).strip().lower()
            if match_name and match_name in uploaded_file_map:
                task_copy['filepath'] = uploaded_file_map[match_name]
            normalized_tasks.append(task_copy)
        tasks = normalized_tasks

    missing_server_files = []
    for task in tasks:
        if not isinstance(task, dict):
            continue
        filepath = nop_normalize_filepath(task.get('filepath'))
        if not filepath or not os.path.isfile(filepath):
            missing_server_files.append(str(task.get('fileName') or task.get('filepath') or '(không rõ file)'))
    if missing_server_files:
        return jsonify({
            "error": "Server chưa nhận đủ file Excel. Hãy chọn thư mục hoặc các file trước khi bấm Up.",
            "missing_files": missing_server_files,
        }), 400

    with nop_lock:
        nop_jobs[job_id] = {
            'id': job_id,
            'status': 'queued',
            'stop': False,
            'pause': False,
            'delay_remaining': 0,
            'total': len(tasks),
            'current': 0,
            'completed': [],
            'results': [],
            'logs': [],
            'created_at': existing_created_at or time.time(),
            'started_at': None,
            'finished_at': None,
            'system': system,
            'proxy_mode': proxy_mode,
            'num_workers': num_workers,
            'check_nop_enabled': bool(check_nop_enabled),
            'tasks': list(tasks),
            'delay_min': float(delay_min or 0),
            'delay_max': float(delay_max or 0),
            'allowed_urls': allowed_urls,
            'mission_url_counts': dict(mission_url_counts or {}),
        }
    _nop_persist_sessions(force=True)

    threading.Thread(
        target=nop_run_upload_job,
        args=(job_id, tasks, system, delay_min, delay_max, allowed_urls, temp_uploaded_paths, proxy_mode, num_workers, bool(check_nop_enabled)),
        daemon=True,
    ).start()

    return jsonify({"job_id": job_id, "status": "running"})


@app.route('/api/nop-upload-user', methods=['POST'])
@admin_required
def nop_upload_user():
    """Up links cho User: nhận auth token + links, không cần email/password"""
    try:
        mission_id = request.form.get('mission_id', '').strip()
        auth = request.form.get('auth', '').strip()
        system = request.form.get('system', 'tf').strip()
        links_raw = request.form.get('links', '[]')
        links = json.loads(links_raw) if isinstance(links_raw, str) else links_raw
    except Exception as e:
        return jsonify({"success": False, "error": "Dữ liệu không hợp lệ: " + str(e)}), 400

    if not mission_id:
        return jsonify({"success": False, "error": "Thiếu Mission ID"}), 400
    if not auth:
        return jsonify({"success": False, "error": "Thiếu Authorization token"}), 400
    if not links or not isinstance(links, list):
        return jsonify({"success": False, "error": "Không có links nào"}), 400

    cfg = NOP_SYSTEMS.get(system, NOP_SYSTEMS['tf'])
    session = requests.Session()

    # 1. Add worker mission
    mid, add_key, add_err = nop_try_add_worker(session, cfg, auth, mission_id)
    if not mid:
        return jsonify({"success": False, "error": "Add mission thất bại: " + (add_err or "unknown")}), 400

    # 2. Update status with links
    payload = {
        "links": links,
        "status": 3,
        "fp": {"screen": "1024 x 768", "mobile": False, "lang": "en-US"},
        "token": "1",
        "cookies": "1"
    }
    post_total, used_key_upd, up_err = nop_try_update_status(session, cfg, auth, mid, payload)
    if up_err:
        return jsonify({"success": False, "error": "Up links thất bại: " + up_err}), 400

    # 3. Verify via link check API
    final_total, check_err = nop_check_links(session, cfg, auth, mid)
    if final_total is not None and (final_total > 0 or post_total is None):
        post_total = final_total
    else:
        post_total = nop_parse_total_results(post_total)

    confirmation_rate = (post_total / len(links)) if post_total is not None and links else 0
    if post_total is None or post_total <= 0:
        error_text = "Up thất bại: không có link nào được xác nhận (0/" + str(len(links)) + ")"
        if check_err:
            error_text += " | check_links: " + str(check_err)
        return jsonify({"success": False, "error": error_text}), 400

    is_complete = confirmation_rate > 0.8
    message = (
        "Up thành công " + str(post_total) + "/" + str(len(links)) + " links!"
        if is_complete else
        "Up thành công nhưng chưa đủ: " + str(post_total) + "/" + str(len(links)) + " links (< 80%)."
    )
    return jsonify({
        "success": True,
        "message": message,
        "uploaded": post_total,
        "confirmation_rate": confirmation_rate,
        "is_complete": is_complete,
        "missionId": mission_id,
        "mid": mid
    })


@app.route('/api/nop-mission-urls', methods=['POST'])
@admin_required
def nop_mission_urls():
    data = request.json or {}
    system = str(data.get('system', 'tf') or 'tf').strip().lower()
    if system not in NOP_SYSTEMS:
        return jsonify({"success": False, "error": "Hệ thống không hợp lệ"}), 400

    settings_account = _load_nop_url_settings()
    tasks = data.get('tasks') if isinstance(data.get('tasks'), list) else []
    candidates = []
    seen = set()

    # Luôn ưu tiên tài khoản đã lưu trong Cài đặt để tải URL cho Chọn URL up.
    settings_email = str(settings_account.get('email', '') or '').strip()
    settings_password = str(settings_account.get('password', '') or '').strip()
    if settings_email and settings_password:
        candidates.append({"email": settings_email, "password": settings_password})
        seen.add(settings_email.lower())

    # Chỉ dùng tài khoản trong hàng Up Links khi tài khoản ưu tiên lỗi/không có mission.
    for task in tasks:
        if not isinstance(task, dict):
            continue
        email = str(task.get('email', '') or '').strip()
        password = str(task.get('password', '') or '').strip()
        key = email.lower()
        if email and password and key not in seen:
            seen.add(key)
            candidates.append({"email": email, "password": password})

    if not candidates:
        email = str(data.get('email', '') or '').strip()
        password = str(data.get('password', '') or '').strip()
        if email and password:
            candidates.append({"email": email, "password": password})

    if not candidates:
        return jsonify({"success": False, "error": "Chưa có tài khoản hợp lệ để lấy URL mission"}), 400

    cfg = NOP_SYSTEMS[system]
    errors = []
    reserved_ips = set()
    email_ips = {}

    for account in candidates:
        email = account["email"]
        password = account["password"]
        session, token_login, uid, fp_used, login_err, public_ip, used_cache = nop_prepare_session_and_auth(
            email,
            password,
            system,
            reserved_ips=reserved_ips,
            email_ips=email_ips,
        )
        if not token_login:
            errors.append(f"{email}: {login_err or 'Không login được'}")
            continue

        missions, fetch_err = nop_fetch_mission_list(session, cfg, token_login)
        if fetch_err:
            errors.append(f"{email}: {fetch_err}")
            continue

        available_missions = nop_filter_available_missions(missions)
        urls = nop_unique_mission_urls(missions)
        url_counts = {}
        for mission in available_missions:
            url = nop_mission_url_value(mission)
            if url:
                url_counts[url] = int(url_counts.get(url, 0) or 0) + 1
        return jsonify({
            "success": True,
            "email": email,
            "ip": public_ip or "unknown",
            "urls": urls,
            "urlCounts": url_counts,
            "missionCount": len(available_missions),
        })

    return jsonify({"success": False, "error": "Không lấy được URL mission", "details": errors}), 400


@app.route('/api/nop-check-row-submitted', methods=['POST'])
@admin_required
def nop_check_row_submitted():
    """Kiểm tra file trong hàng đợi Up Links đã nộp chưa qua check-trom-link
    bằng Bearer token của tài khoản lấy link nộp (ưu tiên tài khoản Cài đặt / lấy URL)."""
    data = request.json or {}
    system = str(data.get('system', 'tf') or 'tf').strip().lower()
    if system not in NOP_SYSTEMS:
        return jsonify({"success": False, "error": "Hệ thống không hợp lệ"}), 400

    filepath = str(data.get('filepath', '') or '').strip()
    normalized_fp = nop_normalize_filepath(filepath) if filepath else ''
    links = []
    if normalized_fp and os.path.isfile(normalized_fp):
        try:
            wb = openpyxl.load_workbook(normalized_fp, read_only=True, data_only=True)
            ws = wb.active
            for row in ws.iter_rows(min_row=2, max_col=1, values_only=True):
                cell = row[0]
                if isinstance(cell, str):
                    s = cell.strip()
                    if s.lower().startswith("http"):
                        links.append(s)
            wb.close()
        except Exception as e:
            return jsonify({"success": False, "error": f"Lỗi đọc file Excel: {e}"}), 400

    if not links and isinstance(data.get('links'), list):
        links = [
            str(l).strip()
            for l in data.get('links')
            if isinstance(l, str) and l.strip().lower().startswith("http")
        ]

    if not links:
        return jsonify({"success": False, "error": "Không tìm thấy link hợp lệ trong file để check"}), 400

    settings_account = _load_nop_url_settings()
    tasks = data.get('tasks') if isinstance(data.get('tasks'), list) else []
    candidates = []
    seen = set()

    def _add_candidate(em, pw):
        em_s = str(em or '').strip()
        pw_s = str(pw or '').strip()
        key = em_s.lower()
        if em_s and key not in seen:
            seen.add(key)
            candidates.append({"email": em_s, "password": pw_s})

    # 1. Ưu tiên tài khoản lấy link nộp trong Cài đặt
    _add_candidate(settings_account.get('email'), settings_account.get('password'))
    # 2. Tài khoản lấy URL gửi từ client
    for task in tasks:
        if isinstance(task, dict):
            _add_candidate(task.get('email'), task.get('password'))
    # 3. Tài khoản của chính hàng đó
    _add_candidate(data.get('email'), data.get('password'))

    if not candidates:
        return jsonify({"success": False, "error": "Chưa có tài khoản lấy link nộp để lấy Bearer token"}), 400

    cfg = NOP_SYSTEMS[system]
    errors = []
    reserved_ips = set()
    email_ips = {}

    for account in candidates:
        acct_email = account["email"]
        acct_password = account["password"]
        trom_res = None

        # Thử dùng ngay Bearer token đã cache của acc lấy link nộp
        cached_auth, _ = get_cached_auth(acct_email, system)
        if not cached_auth:
            cached_auth = get_auth_txt_source_for_email(acct_email, system)
        cached_token = str((cached_auth or {}).get("token") or "").strip()

        if cached_token:
            cached_session = None
            cached_proxy = str((cached_auth or {}).get("proxy") or "").strip()
            cached_proxy_mode = str((cached_auth or {}).get("proxy_mode") or "thuecloud").strip().lower()
            if cached_proxy:
                try:
                    cached_session = nop_make_proxy_session(
                        cached_proxy,
                        'socknode' if cached_proxy_mode == 'socknode' else 'kiot'
                    )
                except Exception:
                    cached_session = None
            trom_res = nop_check_trom_links(cached_session, cfg, cached_token, links, sample_size=3)
            if trom_res.get('status') == 'loi' and cached_session is not None:
                # Thử lại không qua proxy cũ nếu proxy cache đã đổi/chết
                trom_res = nop_check_trom_links(None, cfg, cached_token, links, sample_size=3)

        if not trom_res or trom_res.get('status') in ('auth_error', 'loi'):
            if not acct_password:
                if trom_res and trom_res.get('error'):
                    errors.append(f"{acct_email}: {trom_res.get('error')}")
                continue
            session, token_login, uid, fp_used, login_err, public_ip, used_cache = nop_prepare_session_and_auth(
                acct_email,
                acct_password,
                system,
                reserved_ips=reserved_ips,
                email_ips=email_ips,
            )
            if not token_login:
                errors.append(f"{acct_email}: {login_err or 'Không login được'}")
                continue
            if used_cache and trom_res and trom_res.get('status') == 'auth_error':
                token_login, uid, fp_used, login_err = nop_login_and_get_token(
                    acct_email,
                    acct_password,
                    session,
                    system,
                    force_login=True,
                    cache_ip=public_ip,
                    save_cache=True,
                )
                if not token_login:
                    errors.append(f"{acct_email}: {login_err or 'Không login lại được'}")
                    continue

            trom_res = nop_check_trom_links(session, cfg, token_login, links, sample_size=3)
            if trom_res.get('status') == 'auth_error':
                new_token, uid, fp_used, login_err = nop_login_and_get_token(
                    acct_email,
                    acct_password,
                    session,
                    system,
                    force_login=True,
                    cache_ip=public_ip,
                    save_cache=True,
                )
                if new_token:
                    trom_res = nop_check_trom_links(session, cfg, new_token, links, sample_size=3)

        if trom_res and trom_res.get('status') in ('da_nop', 'chua_nop'):
            da_nop_list = trom_res.get('da_nop') or []
            chua_nop_list = trom_res.get('chua_nop') or []
            sample_count = int(trom_res.get('sample_count') or min(3, len(links)))
            if da_nop_list:
                sample_info_parts = []
                for item in da_nop_list[:3]:
                    cid = item.get('comment_id') or '?'
                    by_email = item.get('created_by_email')
                    sample_info_parts.append(f"comment_id={cid}" + (f" ({by_email})" if by_email else ""))
                sample_info = ", ".join(sample_info_parts)
                msg = f"Đã nộp ({len(da_nop_list)}/{sample_count} link mẫu trùng: {sample_info})"
            else:
                msg = f"Chưa nộp (0/{sample_count} link mẫu trùng)"

            return jsonify({
                "success": True,
                "status": trom_res.get('status'),
                "auth_email": acct_email,
                "total_links": len(links),
                "sample_count": sample_count,
                "da_nop_count": len(da_nop_list),
                "chua_nop_count": len(chua_nop_list),
                "da_nop": da_nop_list,
                "message": msg,
            })

        if trom_res and trom_res.get('error'):
            errors.append(f"{acct_email}: {trom_res.get('error')}")

    return jsonify({
        "success": False,
        "error": "Không check được trạng thái nộp (" + ("; ".join(errors[:2]) if errors else "Lỗi không xác định") + ")",
        "details": errors,
    }), 400


@app.route('/api/nop-status/<job_id>', methods=['GET'])
@admin_required
def nop_status(job_id):
    with nop_lock:
        job = nop_jobs.get(job_id)
        if job is None:
            return jsonify({"error": "Không tìm thấy job"}), 404
        return jsonify({
            "job_id": job_id,
            "status": job.get('status'),
            "runner_active": job_id in nop_job_runners,
            "paused": bool(job.get('pause')),
            "delay_remaining": job.get('delay_remaining', 0),
            "total": job.get('total', 0),
            "current": job.get('current', 0),
            "created_at": job.get('created_at'),
            "started_at": job.get('started_at'),
            "finished_at": job.get('finished_at'),
            "system": job.get('system', 'tf'),
            "proxy_mode": job.get('proxy_mode', 'thuecloud'),
            "num_workers": job.get('num_workers', 1),
            "delay_min": float(job.get('delay_min', 0) or 0),
            "delay_max": float(job.get('delay_max', 0) or 0),
            "check_nop_enabled": bool(job.get('check_nop_enabled', False)),
            "allowed_urls": job.get('allowed_urls'),
            "mission_url_counts": dict(job.get('mission_url_counts') or {}),
            "results": sorted(job.get('results', []), key=lambda r: r.get('task_index', 0) if isinstance(r, dict) else 0),
            "completed_indices": sorted(job.get('completed') or []),
            "logs": list(job.get('logs', [])),
            "tasks": list(job.get('tasks', [])),
        })

def _nop_job_emails(job):
    emails = []
    seen = set()
    for task in (job or {}).get('tasks') or []:
        if not isinstance(task, dict):
            continue
        email = str(task.get('email') or '').strip()
        key = email.lower()
        if email and key not in seen:
            seen.add(key)
            emails.append(email)
    return emails


def _nop_delete_jobs_for_emails(emails):
    targets = {str(e or '').strip().lower() for e in (emails or []) if str(e or '').strip()}
    if not targets:
        return []
    deleted = []
    with nop_lock:
        for jid, job in list(nop_jobs.items()):
            job_emails = {e.lower() for e in _nop_job_emails(job)}
            if not job_emails:
                continue
            if job_emails <= targets:
                deleted.append(jid)
                continue
            overlap = job_emails & targets
            if overlap:
                new_tasks = [t for t in (job.get('tasks') or []) if str((t or {}).get('email') or '').lower() not in overlap]
                job['tasks'] = new_tasks
                job['total'] = len(new_tasks)
        for jid in deleted:
            nop_jobs.pop(jid, None)
            nop_job_runners.discard(jid)
    if deleted:
        _nop_persist_sessions(force=True)
    return deleted


@app.route('/api/nop-sessions', methods=['GET', 'DELETE', 'POST'])
@admin_required
def nop_sessions():
    if request.method in ('DELETE', 'POST') and (request.args.get('action') == 'delete' or request.method == 'DELETE' or (request.is_json and (request.json or {}).get('email'))):
        data = request.json or {}
        if request.method == 'GET':
            data = {}
        email = str(data.get('email') or request.args.get('email') or '').strip()
        job_id = str(data.get('job_id') or request.args.get('job_id') or '').strip()
        if not email and not job_id:
            return jsonify({"success": False, "error": "Cần email hoặc job_id"}), 400
        deleted = []
        if job_id:
            with nop_lock:
                if job_id in nop_jobs:
                    nop_jobs.pop(job_id, None)
                    nop_job_runners.discard(job_id)
                    deleted.append(job_id)
            if deleted:
                _nop_persist_sessions(force=True)
        else:
            deleted = _nop_delete_jobs_for_emails([email])
        return jsonify({"success": True, "deleted": deleted})

    # Luôn nạp snapshot session trước khi trả lịch sử. Điều này giúp history
    # vẫn có dữ liệu sau restart hoặc khi process worker chưa nạp memory xong.
    _nop_load_persistent_sessions()
    sessions = []
    with nop_lock:
        for job_id, job in nop_jobs.items():
            emails = _nop_job_emails(job)
            ok, fail, total = _nop_job_ok_fail_counts(job)
            sessions.append({
                'job_id': job_id,
                'status': job.get('status', 'queued'),
                'paused': bool(job.get('pause')),
                'total': total,
                'ok': ok,
                'fail': fail,
                'current': int(job.get('current', 0) or 0),
                'created_at': float(job.get('created_at', 0) or 0),
                'started_at': job.get('started_at'),
                'finished_at': job.get('finished_at'),
                'system': job.get('system', 'tf'),
                'proxy_mode': job.get('proxy_mode', 'thuecloud'),
                'num_workers': job.get('num_workers', 1),
                'delay_min': float(job.get('delay_min', 0) or 0),
                'delay_max': float(job.get('delay_max', 0) or 0),
                'check_nop_enabled': bool(job.get('check_nop_enabled', False)),
                'emails': emails,
            })
    sessions.sort(key=lambda item: item.get('created_at', 0), reverse=True)
    return jsonify({'success': True, 'sessions': sessions})


@app.route('/api/nop-uploaded-comments', methods=['POST'])
@admin_required
def nop_uploaded_comments_api():
    items = (request.get_json(silent=True) or {}).get('items') or []
    if not isinstance(items, list):
        return jsonify({'error': 'items không hợp lệ'}), 400
    with _NOP_UPLOADED_COMMENTS_LOCK:
        records = nop_load_uploaded_comments()
    conflicts = []
    for item in items:
        if not isinstance(item, dict):
            continue
        email = str(item.get('email') or '').strip()
        conflicts.extend(nop_get_uploaded_comment_conflicts(email, item.get('comment_ids') or [], records).values())
    return jsonify({'success': True, 'conflicts': conflicts})


@app.route('/api/nop-worker-links', methods=['GET'])
@admin_required
def nop_worker_links_api():
    """Lấy toàn bộ link đã up của worker qua /api/v1/link (2 bước: limit=10 lấy totalResults rồi limit=totalResults)."""
    worker_id = str(request.args.get('workerspam') or request.args.get('worker_id') or '').strip()
    email = str(request.args.get('email') or '').strip()
    system_key = str(request.args.get('system') or 'tf').strip().lower()
    if system_key not in NOP_SYSTEMS:
        system_key = 'tf'
    if not worker_id:
        return jsonify({"success": False, "error": "Thiếu workerspam/worker_id"}), 400
    cfg = NOP_SYSTEMS[system_key]
    token = None
    if email:
        cached, _ = get_cached_auth(email, system_key)
        if cached:
            token = str(cached.get('token') or '').strip()
    if not token:
        # Thử mọi cache có token thuộc system này
        for (_em, _sys), _cached in list(AUTH_CACHE.items()):
            if str(_sys or '').strip().lower() != system_key:
                continue
            t = str((_cached or {}).get('token') or '').strip()
            if t:
                token = t
                break
    if not token:
        return jsonify({"success": False, "error": "Không có token đăng nhập cho system này"}), 400
    try:
        import requests as _rq
        session = _rq.Session()
        results, err = nop_fetch_all_worker_links(session, cfg, token, worker_id)
        if err:
            return jsonify({"success": False, "error": err}), 502
        return jsonify({"success": True, "results": results, "total": len(results)})
    except Exception as e:
        return jsonify({"success": False, "error": str(e)}), 500


@app.route('/api/nop-check-files', methods=['POST'])
@admin_required
def nop_check_files():
    """API kiểm tra file tồn tại. Không còn trả duplicate_* (đã chuyển sang check-trom-link lúc up)."""
    data = request.json or {}
    filepaths = data.get('filepaths', [])
    details = bool(data.get('details', False))

    results = {}
    for fp in filepaths:
        original_fp = str(fp or '')
        normalized_fp = nop_normalize_filepath(original_fp)
        exists = os.path.exists(normalized_fp)
        if not details:
            results[original_fp] = exists
            continue

        link_count = 0
        comment_ids = []
        if exists:
            try:
                wb = openpyxl.load_workbook(normalized_fp, read_only=True, data_only=True)
                ws = wb.active
                for row in ws.iter_rows(min_row=2, max_col=1, values_only=True):
                    cell = row[0]
                    if isinstance(cell, str) and cell.strip().lower().startswith("http"):
                        link_count += 1
                        comment_ids.append(nop_extract_comment_id(cell))
                wb.close()
            except Exception:
                link_count = 0
                comment_ids = []
        email = str((data.get('emails') or {}).get(original_fp) or '')
        conflicts = nop_get_uploaded_comment_conflicts(email, comment_ids) if exists and email else {}
        duplicate_details = [conflicts[cid] for cid in comment_ids if cid in conflicts]
        results[original_fp] = {
            "exists": exists,
            "link_count": link_count,
            "duplicate_count": len(duplicate_details),
            "duplicate_details": duplicate_details,
        }

    return jsonify(results)


@app.route('/api/nop-check-duplicates', methods=['POST'])
@admin_required
def nop_check_duplicates():
    """Kiểm tra trùng comment_id theo từng Gmail trước khi up.
    Input: {tasks: [{email, filepath}]} -> trả về từng task: tổng link,
    số trùng, chi tiết job_id/saved_at cũ để báo trước khi up."""
    data = request.json or {}
    tasks = data.get('tasks') or []
    with _NOP_UPLOADED_COMMENTS_LOCK:
        records = nop_load_uploaded_comments()
    out = []
    for task in tasks:
        if not isinstance(task, dict):
            continue
        email = str(task.get('email') or '').strip()
        fp = nop_normalize_filepath(task.get('filepath'))
        links, comment_ids = [], []
        exists = bool(fp) and os.path.isfile(fp)
        if exists:
            try:
                wb = openpyxl.load_workbook(fp, read_only=True, data_only=True)
                ws = wb.active
                for row in ws.iter_rows(min_row=2, max_col=1, values_only=True):
                    cell = row[0]
                    if isinstance(cell, str) and cell.strip().lower().startswith('http'):
                        link = cell.strip()
                        links.append(link)
                        comment_ids.append(nop_extract_comment_id(link))
                wb.close()
            except Exception:
                exists = False
        conflicts = nop_get_uploaded_comment_conflicts(email, comment_ids, records) if exists and email else {}
        dup_ids = [cid for cid in comment_ids if cid and cid in conflicts]
        out.append({
            'email': email,
            'filepath': str(task.get('filepath') or ''),
            'exists': exists,
            'total': len(links),
            'duplicate_count': len(dup_ids),
            'remaining': len(links) - len(dup_ids),
            'duplicate_details': [conflicts[cid] for cid in dup_ids[:50]],
            'is_fully_duplicate': bool(links) and len(dup_ids) >= len(links),
        })
    return jsonify({'success': True, 'items': out})


@app.route('/api/nop-filter-duplicates', methods=['POST'])
@admin_required
def nop_filter_duplicates():
    """Tạo lại file Excel đã lọc bỏ comment_id trùng của Gmail đó.
    Input: {tasks: [{email, filepath}]} -> trả về filepath mới cho từng task."""
    data = request.json or {}
    tasks = data.get('tasks') or []
    _nop_ensure_dirs()
    out_dir = os.path.join(NOP_UPLOADS_BASE, 'deduped')
    os.makedirs(out_dir, exist_ok=True)
    with _NOP_UPLOADED_COMMENTS_LOCK:
        records = nop_load_uploaded_comments()
    out = []
    for task in tasks:
        if not isinstance(task, dict):
            continue
        email = str(task.get('email') or '').strip()
        fp = nop_normalize_filepath(task.get('filepath'))
        links = []
        if fp and os.path.isfile(fp):
            try:
                wb = openpyxl.load_workbook(fp, read_only=True, data_only=True)
                ws = wb.active
                for row in ws.iter_rows(min_row=2, max_col=1, values_only=True):
                    cell = row[0]
                    if isinstance(cell, str) and cell.strip().lower().startswith('http'):
                        links.append(cell.strip())
                wb.close()
            except Exception:
                links = []
        conflicts = nop_get_uploaded_comment_conflicts(
            email, (nop_extract_comment_id(l) for l in links), records)
        kept = [l for l in links if nop_extract_comment_id(l) not in conflicts]
        removed = len(links) - len(kept)
        new_path = str(task.get('filepath') or '')
        if kept and removed > 0:
            base = os.path.splitext(os.path.basename(fp) or 'links')[0]
            new_path = os.path.join(out_dir, f"{base}-loc-trung-{uuid.uuid4().hex[:6]}.xlsx")
            wb2 = openpyxl.Workbook()
            ws2 = wb2.active
            ws2.title = 'Links'
            ws2.cell(row=1, column=1, value='Link')
            for i, link in enumerate(kept, start=2):
                ws2.cell(row=i, column=1, value=link)
            wb2.save(new_path)
        out.append({
            'email': email,
            'old_filepath': str(task.get('filepath') or ''),
            'new_filepath': new_path,
            'total': len(links),
            'removed': removed,
            'remaining': len(kept),
        })
    return jsonify({'success': True, 'items': out})


@app.route('/api/nop-stop', methods=['POST'])
@admin_required
def nop_stop():
    global nop_stop_flag
    data = request.json or {}
    job_id = str(data.get('job_id', '') or '').strip()

    affected = []
    with nop_lock:
        if job_id:
            job = nop_jobs.get(job_id)
            if job is None:
                return jsonify({"status": "error", "error": "Không tìm thấy job để dừng"}), 404
            if job.get('status') in ('queued', 'running', 'paused'):
                job['stop'] = True
                job['pause'] = False
                job['status'] = 'stopped'
                job['finished_at'] = time.time()
                affected.append(job_id)
        else:
            for jid, job in nop_jobs.items():
                if job.get('status') in ('queued', 'running', 'paused'):
                    job['stop'] = True
                    job['pause'] = False
                    job['status'] = 'stopped'
                    job['finished_at'] = time.time()
                    affected.append(jid)
    _nop_persist_sessions(force=True)

    for affected_job_id in affected:
        nop_job_log(affected_job_id, 'Đã nhận yêu cầu dừng; không retry và không chuyển sang worker/mission khác.', 'warning')

    return jsonify({"status": "ok", "stopped": affected, "message": "Đã gửi yêu cầu dừng"})

@app.route('/api/nop-pause', methods=['POST'])
@admin_required
def nop_pause():
    data = request.json or {}
    job_id = str(data.get('job_id', '') or '').strip()
    affected = []

    with nop_lock:
        targets = []
        if job_id and job_id in nop_jobs:
            targets = [nop_jobs[job_id]]
        elif not job_id:
            targets = [job for job in nop_jobs.values() if job.get('status') in ('queued', 'running')]

        for job in targets:
            if job.get('status') in ('queued', 'running') and not job.get('stop'):
                job['pause'] = True
                job['status'] = 'paused'
                affected.append(job.get('id'))
    _nop_persist_sessions(force=True)

    for affected_job_id in affected:
        nop_job_log(affected_job_id, 'Đã tạm dừng hàng đợi', 'warning')

    return jsonify({"status": "ok", "paused": True, "message": "Đã tạm dừng"})

@app.route('/api/nop-resume', methods=['POST'])
@admin_required
def nop_resume():
    data = request.json or {}
    job_id = str(data.get('job_id', '') or '').strip()
    affected = []

    with nop_lock:
        targets = []
        if job_id and job_id in nop_jobs:
            targets = [nop_jobs[job_id]]
        elif not job_id:
            targets = [job for job in nop_jobs.values() if job.get('pause')]

        for job in targets:
            if job.get('pause') and not job.get('stop'):
                job['pause'] = False
                job['status'] = 'running'
                affected.append(job.get('id'))
    _nop_persist_sessions(force=True)

    for affected_job_id in affected:
        nop_start_job_thread_if_needed(affected_job_id)
        nop_job_log(affected_job_id, 'Đã tiếp tục hàng đợi', 'success')

    if job_id and not affected:
        ok, err = nop_start_job_thread_if_needed(job_id)
        if not ok:
            return jsonify({"status": "error", "error": err or "Không tiếp tục được"}), 400
        nop_job_log(job_id, 'Đã tiếp tục hàng đợi (khởi động lại)', 'success')
        return jsonify({"status": "ok", "paused": False, "message": "Đã tiếp tục", "restarted": True})

    return jsonify({"status": "ok", "paused": False, "message": "Đã tiếp tục"})


@app.route('/api/nop-retry-failed/<job_id>', methods=['POST'])
@admin_required
def nop_retry_failed(job_id):
    job_id = str(job_id or '').strip()
    options = request.get_json(silent=True) or {}
    proxy_mode = str(options.get('proxy_mode') or '').strip().lower()
    if proxy_mode and proxy_mode not in ('thuecloud', 'socknode'):
        return jsonify({'error': 'proxy_mode chỉ hỗ trợ thuecloud hoặc socknode'}), 400
    try:
        num_workers = max(1, min(5, int(options.get('num_workers', 1)))) if proxy_mode else None
    except (TypeError, ValueError):
        return jsonify({'error': 'num_workers không hợp lệ'}), 400
    with nop_lock:
        job = nop_jobs.get(job_id)
        if job is None:
            return jsonify({'error': 'Không tìm thấy job'}), 404
        if job.get('status') not in ('completed', 'stopped', 'error') or job_id in nop_job_runners:
            return jsonify({'error': 'Hàng đợi vẫn đang chạy'}), 409
        tasks = job.get('tasks') or []
        results = job.get('results') or []
        completed = set(job.get('completed') or [])
        failed = {r['task_index'] for r in results if isinstance(r, dict)
                  and r.get('status') == 'error' and isinstance(r.get('task_index'), int)
                  and 0 <= r['task_index'] < len(tasks)}
        # Dữ liệu lịch sử cũ chưa có task_index: kết quả được ghi theo thứ tự task khi chạy 1 worker.
        if results and not all(isinstance(r, dict) and isinstance(r.get('task_index'), int) for r in results):
            if int(job.get('num_workers', 1) or 1) != 1 or any('task_index' in r for r in results if isinstance(r, dict)) or len(results) != len(completed) or completed != set(range(len(results))):
                return jsonify({'error': 'Lịch sử cũ không xác định được hàng lỗi chính xác'}), 400
            failed.update(i for i, r in enumerate(results)
                          if isinstance(r, dict) and 'task_index' not in r and r.get('status') == 'error')
        pending = set(range(len(tasks))) - completed
        indices = sorted(failed | pending)
        custom_tasks = options.get('tasks') if isinstance(options.get('tasks'), list) else None
        if custom_tasks is not None:
            custom_tasks = [dict(t) for t in custom_tasks if isinstance(t, dict)]
            if not custom_tasks:
                return jsonify({'error': 'Không có hàng nào trong bảng để chạy lại'}), 400
            missing = [str(t.get('fileName') or t.get('filepath') or '')
                       for t in custom_tasks if not os.path.isfile(nop_normalize_filepath(t.get('filepath')))]
            if missing:
                return jsonify({'error': 'Không tìm thấy file Excel của hàng cần chạy lại', 'missing_files': missing}), 400
            tasks = custom_tasks
        else:
            if not indices:
                return jsonify({'error': 'Không có hàng thất bại hoặc chưa up'}), 400
            missing = [str(tasks[i].get('fileName') or tasks[i].get('filepath') or '')
                       for i in indices if not os.path.isfile(nop_normalize_filepath(tasks[i].get('filepath')))]
            if missing:
                return jsonify({'error': 'Không tìm thấy file Excel của hàng cần chạy lại', 'missing_files': missing}), 400
            tasks = [dict(tasks[i]) for i in indices if 0 <= i < len(tasks)]

        indices = list(range(len(tasks)))
        job['tasks'] = tasks
        job['total'] = len(tasks)
        job['results'] = []
        job['completed'] = []
        job['current'] = 0
        job['retry_indices'] = None
        job['logs'] = []
        job['delay_remaining'] = 0
        if proxy_mode:
            job['proxy_mode'] = proxy_mode
            job['num_workers'] = num_workers if proxy_mode == 'socknode' else 1
        if options.get('system'):
            job['system'] = str(options.get('system')).strip().lower()
        if 'delay_min' in options:
            try:
                job['delay_min'] = max(0.0, float(options.get('delay_min') or 0))
            except (TypeError, ValueError):
                pass
        if 'delay_max' in options:
            try:
                job['delay_max'] = max(0.0, float(options.get('delay_max') or 0))
            except (TypeError, ValueError):
                pass
        if float(job.get('delay_min', 0) or 0) > float(job.get('delay_max', 0) or 0):
            job['delay_min'], job['delay_max'] = job['delay_max'], job['delay_min']
        if 'check_nop_enabled' in options:
            check_nop_raw = options.get('check_nop_enabled')
            if isinstance(check_nop_raw, str):
                job['check_nop_enabled'] = check_nop_raw.strip().lower() in ('1', 'true', 'yes', 'on')
            else:
                job['check_nop_enabled'] = bool(check_nop_raw)
        if 'allowed_urls' in options and isinstance(options.get('allowed_urls'), list):
            job['allowed_urls'] = options.get('allowed_urls')
        if isinstance(options.get('mission_url_counts'), dict) and options.get('mission_url_counts'):
            job['mission_url_counts'] = dict(options.get('mission_url_counts'))
        job['stop'] = False
        job['pause'] = False
        job['status'] = 'queued'
        job['finished_at'] = None
        nop_job_runners.add(job_id)
        args = (job_id, list(tasks), job.get('system') or 'tf', float(job.get('delay_min', 0) or 0),
                float(job.get('delay_max', 0) or 0), job.get('allowed_urls'), [],
                job.get('proxy_mode', 'thuecloud'), job.get('num_workers', 1),
                bool(job.get('check_nop_enabled', False)))
    _nop_persist_sessions(force=True)
    threading.Thread(target=nop_run_upload_job, args=args, daemon=True).start()
    nop_job_log(job_id, f'Chạy lại {len(indices)} hàng trong phiên gốc (đã thu gọn danh sách & làm mới log)', 'info')
    return jsonify({'job_id': job_id, 'retry_count': len(indices), 'status': 'running'})


@app.route('/api/nop-restart/<job_id>', methods=['POST'])
@admin_required
def nop_restart(job_id):
    job_id = str(job_id or '').strip()
    if not job_id:
        return jsonify({"status": "error", "error": "Thiếu job_id"}), 400
    ok, err = nop_start_job_thread_if_needed(job_id)
    if not ok:
        return jsonify({"status": "error", "error": err}), 404
    nop_job_log(job_id, 'Khởi động lại job từ checkpoint', 'info')
    return jsonify({"status": "ok", "message": "Đã khởi động lại", "job_id": job_id})


@app.route('/api/nop-delete', methods=['POST'])
@admin_required
def nop_delete_history():
    data = request.json or {}
    email = str(data.get('email') or '').strip()
    job_id = str(data.get('job_id') or '').strip()
    if not email and not job_id:
        return jsonify({"success": False, "error": "Cần email hoặc job_id"}), 400
    target_email = email.lower() if email else ""
    deleted = []
    with nop_lock:
        for jid, job in list(nop_jobs.items()):
            if job_id and str(jid) == job_id:
                deleted.append(jid)
                continue
            if target_email:
                emails = [str((t or {}).get('email') or '').lower() for t in (job.get('tasks') or []) if isinstance(t, dict)]
                if target_email not in emails:
                    continue
                if len(set(emails)) == 1:
                    deleted.append(jid)
                    continue
                new_tasks = [t for t in (job.get('tasks') or []) if str((t or {}).get('email') or '').lower() != target_email]
                job['tasks'] = new_tasks
                continue
        for jid in deleted:
            nop_jobs.pop(jid, None)
            nop_job_runners.discard(jid)
    if deleted:
        _nop_persist_sessions(force=True)
    return jsonify({"success": True, "deleted": deleted})



@app.route('/api/health', methods=['GET'])
def health():
    return jsonify({"status": "ok"})

# ================== CẤU HÌNH TÀI KHOẢN & API ==================

TF_EMAIL       = ""
TF_PASSWORD    = ""
TF_API_KEY     = ""

QQ_EMAIL       = ""
QQ_PASSWORD    = ""
QQ_API_KEY     = ""

TF_BASE = "https://api.traffic90.com"
QQ_BASE = "https://api.traffic90.com"

TF_LOGIN_URL   = f"{TF_BASE}/api/v1/auth/login"
QQ_LOGIN_URL   = f"{QQ_BASE}/api/v1/auth/login"

TF_CHECK_CT_URL  = f"{TF_BASE}/api/v1/link/check-token-cookies"
QQ_CHECK_CT_URL  = f"{QQ_BASE}/api/v1/link/check-token-cookies"

TF_LINK_URL      = f"{TF_BASE}/api/v1/worker-spam/check-link/{{link_id}}"
QQ_LINK_URL      = f"{QQ_BASE}/api/v1/worker-spam/check-link/{{link_id}}"

TF_RESULTS_URL   = f"{TF_BASE}/api/v1/link"
QQ_RESULTS_URL   = f"{QQ_BASE}/api/v1/link"
QQ_CHANGEPW_URL  = f"{QQ_BASE}/api/v1/user/changePassword"

# ================== DUYỆT NHIỆM VỤ API ==================

DUYET_SYSTEMS = {
    "tf": {
        "api": "https://api.traffic90.com",
        "origin": "https://traffic90.com",
        "referer": "https://traffic90.com",
        "api_key_auth": TF_API_KEY,
        "email": TF_EMAIL,
        "password": TF_PASSWORD,
    }
}

def duyet_get_auth(system):
    """Lấy auth token từ hệ thống"""
    cfg = DUYET_SYSTEMS.get(system, DUYET_SYSTEMS["tf"])
    
    email = cfg.get("email")
    password = cfg.get("password")
    api_key = cfg.get("api_key_auth")
    
    origin = cfg["origin"]
    referer = cfg["referer"]
    
    # Tạo fingerprint ngẫu nhiên
    import random
    import string
    fp = ''.join(random.choice(string.ascii_letters + string.digits) for _ in range(20))
    
    url = f"{cfg['api']}/api/v1/auth/login"
    headers = {
        "Content-Type": "application/json",
        "Origin": origin,
        "Referer": referer
    }
    
    # Thêm api_key nếu có
    if api_key:
        headers["api_key"] = api_key
    
    # Tạo session để GET trước (giống duyet_nhiemvu.py)
    session = requests.Session()
    
    try:
        # Bước 1: GET để set cookie/csrf
        print(f"Step 1: GET {referer}/auth/login to set cookies")
        session.get(f"{referer}/auth/login", timeout=30)
        
        # Bước 2: POST login
        print(f"Step 2: POST login to {url} with email: {email}")
        
        data = {"email": email, "password": password, "fp": fp}
        
        resp = session.post(url, json=data, headers=headers, timeout=30)
        print(f"Response status: {resp.status_code}")
        print(f"Response body: {resp.text[:500]}")
        
        # Kiểm tra response có phải JSON không
        try:
            result = resp.json()
        except:
            return None, f"API không trả về JSON. Status: {resp.status_code}, Response: {resp.text[:200]}"
        
        print(f"Full response: {result}")
        
        # Check for token in various fields (like duyet_nhiemvu.py)
        data = result.get("data", {})
        token = data.get("token") or data.get("tokens") or data.get("access_token")
        
        if result.get("status") == 1 and token:
            return token
        else:
            error_msg = result.get("message", "Unknown error")
            print(f"Lỗi từ API: {error_msg}")
            return None, error_msg
    except Exception as e:
        print(f"Lỗi lấy auth: {e}")
        return None, str(e)
    return None, "Unknown error"

@app.route('/api/duyet-get-auth', methods=['POST'])
@admin_required
def duyet_get_auth_api():
    """API lấy auth"""
    data = request.json
    system = data.get('system', 'tf')
    
    result = duyet_get_auth(system)
    
    # Check if result is a tuple (token, error) or just token
    if isinstance(result, tuple):
        token, error_msg = result
        if token:
            return jsonify({"success": True, "token": token})
        return jsonify({"success": False, "error": error_msg})
    else:
        # Backward compatibility
        if result:
            return jsonify({"success": True, "token": result})
        return jsonify({"success": False, "error": "Không lấy được auth"})

def duyet_get_missions_by_user(token, system='tf'):
    """Lấy danh sách nhiệm vụ từ /api/v1/mission-spam/by-user"""
    config = SYSTEMS.get(system, SYSTEMS.get('tf', {}))
    headers = {
        "accept": "application/json, text/plain, */*",
        "api_key": config.get("api_key", ""),
        "authorization": f"Bearer {token}",
        "origin": config.get("origin", ""),
        "referer": config.get("referer", ""),
    }
    path = "/api/v1/mission-spam/by-user"
    url = build_ep(system, path)
    try:
        resp = requests.get(url, headers=headers, timeout=30, verify=False)
        if resp.status_code in (401, 403):
            return None, "AUTH_EXPIRED"
        data = resp.json()
        return data, None
    except Exception as e:
        return None, str(e)

@app.route('/api/duyet-missions', methods=['POST'])
@admin_required
def duyet_missions_api():
    """API lấy danh sách nhiệm vụ qq88 qua backend (tránh CORS)"""
    data = request.json or {}
    system = data.get('system', 'tf')
    auth = data.get('auth', '').strip()

    if not auth:
        return jsonify({"success": False, "error": "Thiếu auth token"}), 400

    result, err = duyet_get_missions_by_user(auth, system)
    if err:
        return jsonify({"success": False, "error": err}), 401 if err == "AUTH_EXPIRED" else 500

    return jsonify({"success": True, "data": result})


@app.route('/api/duyet-link-count', methods=['POST'])
@admin_required
def duyet_link_count():
    data = request.json or {}
    workerspam_id = str(data.get('workerspam_id', '')).strip()
    auth = str(data.get('auth', '')).strip()
    system = str(data.get('system', 'tf')).strip()
    if not workerspam_id or not auth:
        return jsonify({"success": False, "error": "Thiếu tham số"}), 400
    config = SYSTEMS.get(system, SYSTEMS['tf'])
    headers = {
        "accept": "application/json, text/plain, */*",
        "api_key": config.get("api_key", ""),
        "authorization": f"Bearer {auth}",
        "origin": config.get("origin", ""),
        "referer": config.get("referer", ""),
    }
    url = build_ep(system, "/api/v1/link")
    params = {"workerspam": workerspam_id, "page": 1, "limit": 1}
    try:
        resp = requests.get(url, headers=headers, params=params, timeout=10, verify=False)
        if resp.status_code in (401, 403):
            return jsonify({"success": False, "error": "AUTH_EXPIRED"}), 401
        d = resp.json()
        total = d.get("data", {}).get("totalResults", -1)
        return jsonify({"success": True, "totalResults": total})
    except Exception as e:
        return jsonify({"success": False, "error": str(e)}), 500


@app.route('/api/clear-auth-cache', methods=['POST'])
@admin_required
def clear_auth_cache_api():
    """Xóa auth cache và các dòng auth.txt theo email hoặc toàn bộ."""
    data = request.json or {}
    email = str(data.get('email', '') or '').strip().lower()

    with _AUTH_BACKUP_LOCK:
        try:
            original_lines = []
            if os.path.exists(AUTH_TXT_FILE):
                with open(AUTH_TXT_FILE, "r", encoding="utf-8") as f:
                    original_lines = f.readlines()

            if email:
                def _line_email(line):
                    fields = _split_auth_txt_line(line)
                    return str((fields or {}).get('email') or '').strip().lower()

                kept_lines = [line for line in original_lines if _line_email(line) != email]
                removed_auths = len(original_lines) - len(kept_lines)
                AUTH_CACHE.pop(get_auth_cache_key(email, 'tf'), None)
                AUTH_CACHE.pop(get_auth_cache_key(email, 'qq'), None)
                if removed_auths:
                    with open(AUTH_TXT_FILE, "w", encoding="utf-8") as f:
                        f.writelines(kept_lines)
                return jsonify({
                    "success": True,
                    "message": f"Đã xóa {removed_auths} auth của {email}",
                    "removed_auths": removed_auths,
                })

            removed_auths = len(original_lines)
            AUTH_CACHE.clear()
            with open(AUTH_TXT_FILE, "w", encoding="utf-8") as f:
                f.write("")
            return jsonify({
                "success": True,
                "message": f"Đã xóa toàn bộ {removed_auths} auth trong auth.txt và cache",
                "removed_auths": removed_auths,
            })
        except OSError as e:
            return jsonify({"success": False, "error": f"Không thể cập nhật auth.txt: {e}"}), 500

@app.route('/api/changeinfor/change-ip', methods=['POST'])
@admin_required
def changeinfor_change_ip_api():
    data = request.json or {}
    change_ip_url = str(data.get('change_ip_url', '')).strip()
    ok, logs = ci_change_ip(change_ip_url)
    return jsonify({"success": ok, "logs": logs})


@app.route('/api/changeinfor/random-bank', methods=['POST'])
@admin_required
def changeinfor_random_bank_api():
    bank = ci_gen_random_bank()
    bank['bankNameAccount'] = ci_remove_accents_upper(bank.get('bankNameAccount', ''))
    return jsonify({"success": True, "bank": bank})


@app.route('/api/changeinfor/tab1-login-update', methods=['POST'])
@admin_required
def changeinfor_tab1_login_update_api():
    data = request.json or {}
    login_combo = str(data.get('login_combo', '')).strip()
    api_key_init = str(data.get('api_key_init', '')).strip()
    api_key_update = str(data.get('api_key_update', '')).strip()
    vidt = str(data.get('vidt', '')).strip()
    proxy_raw = str(data.get('proxy_raw', '')).strip()
    change_ip_url = str(data.get('change_ip_url', '')).strip()
    random_bank = bool(data.get('random_bank', False))
    proxy_mode = str(data.get('proxy_mode', 'thuecloud')).strip().lower()
    system_key = 'tf'

    if '|' not in login_combo:
        return jsonify({"success": False, "error": "Nhập login dạng email|password"}), 400
    parts = [x.strip() for x in login_combo.split('|')]
    email, password = parts[0], parts[1]
    if not email or not password:
        return jsonify({"success": False, "error": "Thiếu email hoặc password"}), 400

    logs = []
    ok_ip, ip_logs = ci_change_ip(change_ip_url)
    logs.extend(ip_logs)
    if not ok_ip:
        logs.append("[Change IP] Cảnh báo: không đổi IP được, tiếp tục bằng proxy hiện tại.")

    try:
        proxies = ci_get_proxies(proxy_mode, proxy_raw, logs)
    except Exception as e:
        return jsonify({"success": False, "error": str(e), "logs": logs}), 400

    origin_host = SYSTEMS[system_key]['origin']
    base_url = SYSTEMS[system_key]['api']
    session_ci = ci_make_session(api_key_init, origin_host, vidt, proxies)

    try:
        token, user_id, user_obj, login_resp, login_json, login_logs = ci_login(session_ci, base_url, email, password)
        logs.extend(login_logs)
        logs.append(f"Login: {login_resp.status_code}")
        logs.append((login_resp.text or '')[:500])
    except Exception as e:
        logs.append(f"[LOGIN] Proxy nhập tay lỗi: {e}")
        logs.append("[LOGIN] Thử tự lấy proxy mới từ hệ thống...")
        try:
            _, dynamic_proxy, proxy_errors = get_new_proxy()
        except KiotProxyCooldown as e:
            return jsonify({"success": False, "error": str(e), "logs": logs, "wait_seconds": e.wait_seconds}), 429
        if not dynamic_proxy:
            logs.append("[LOGIN] Không lấy được proxy mới")
            if proxy_errors:
                logs.extend(proxy_errors)
            return jsonify({"success": False, "error": f"LOGIN ERROR: {e}", "logs": logs}), 500

        try:
            dyn_proxy_raw = dynamic_proxy.get('http', '')
            if not dyn_proxy_raw:
                return jsonify({"success": False, "error": "Proxy động rỗng", "logs": logs}), 500
            session_ci = ci_make_session(api_key_init, origin_host, vidt, {
                'http': 'http://' + dyn_proxy_raw,
                'https': 'http://' + dyn_proxy_raw,
            })
            token, user_id, user_obj, login_resp, login_json, login_logs = ci_login(session_ci, base_url, email, password)
            logs.extend(login_logs)
            logs.append(f"[LOGIN FALLBACK] Login: {login_resp.status_code}")
            logs.append((login_resp.text or '')[:500])
            proxies = {'http': 'http://' + dyn_proxy_raw, 'https': 'http://' + dyn_proxy_raw}
        except Exception as e2:
            return jsonify({"success": False, "error": f"LOGIN ERROR: {e2}", "logs": logs}), 500

    if not token or not user_id:
        return jsonify({"success": False, "error": "Đăng nhập thất bại", "logs": logs, "raw": (login_json or {})}), 500

    save_new_login_auth_cache(
        email, system_key, token, user_id=user_id,
        password=password,
        bank=extract_bank_fields_from_user(user_obj) if isinstance(user_obj, dict) else None,
    )

    role = user_obj.get('role', '')
    if isinstance(role, dict):
        role = role.get('_id', '')

    if random_bank:
        bank = ci_gen_random_bank()
        bank['bankNameAccount'] = ci_remove_accents_upper(bank.get('bankNameAccount', ''))
        logs.append(f"[Random bank] {bank}")
        save_auth_cache(email, system_key, token, user_id=user_id, bank=bank)
    else:
        bank = {"bankName": "", "bankAccountNumber": "", "bankNameAccount": ""}

    fields = {
        "email": user_obj.get("email", email),
        "fullName": user_obj.get("fullName", ""),
        "password": user_obj.get("password", ""),
        "bankAccountNumber": bank["bankAccountNumber"],
        "bankNameAccount": bank["bankNameAccount"],
        "bankName": bank["bankName"],
        "fp": user_obj.get("fp", "") or "",
        "isActivated": str(user_obj.get("isActivated", True)).lower(),
        "role": role,
        "createdAt": user_obj.get("createdAt", "") or "",
    }

    try:
        upd_resp, upd_json, upd_logs = ci_update_user(session_ci, base_url, token, user_id, fields, api_key_update)
        logs.extend(upd_logs)
        logs.append(f"PUT update: {upd_resp.status_code}")
        logs.append((upd_resp.text or '')[:500])
    except Exception as e:
        return jsonify({"success": False, "error": f"UPDATE ERROR: {e}", "logs": logs}), 500

    return jsonify({
        "success": upd_resp.status_code < 400,
        "logs": logs,
        "token": token,
        "user_id": user_id,
        "user": user_obj,
        "bank": bank,
        "proxy": proxies.get('http', ''),
        "base_url": base_url,
        "system": system_key,
        "proxy_mode": proxy_mode,
        "update_response": upd_json,
    })


@app.route('/api/changeinfor/tab2-load-bank', methods=['POST'])
@admin_required
def changeinfor_tab2_load_bank_api():
    data = request.json or {}
    token = str(data.get('token', '')).strip()
    user_id = str(data.get('user_id', '')).strip()
    api_key_init = str(data.get('api_key_init', '')).strip()
    vidt = str(data.get('vidt', '')).strip()
    proxy_raw = str(data.get('proxy_raw', '')).strip()
    proxy_mode = str(data.get('proxy_mode', 'thuecloud')).strip().lower()
    system_key = 'tf'

    if not token or not user_id:
        return jsonify({"success": False, "error": "Thiếu token hoặc user_id"}), 400

    logs = []
    try:
        proxies = ci_get_proxies(proxy_mode, proxy_raw, logs)
    except Exception as e:
        return jsonify({"success": False, "error": str(e), "logs": logs}), 400

    origin_host = SYSTEMS[system_key]['origin']
    base_url = SYSTEMS[system_key]['api']
    session_ci = ci_make_session(api_key_init, origin_host, vidt, proxies)
    try:
        user_data, resp, user_json, get_logs = ci_get_user(session_ci, base_url, token, user_id)
        logs.extend(get_logs)
        logs.append(f"GET user: {resp.status_code}")
        logs.append((resp.text or '')[:500])
    except Exception as e:
        return jsonify({"success": False, "error": f"GET USER ERROR: {e}", "logs": logs}), 500

    bank_name = user_data.get('bankName', '') or 'MBBank'
    bank_number = str(user_data.get('bankAccountNumber', '') or '')
    bank_acc_name = user_data.get('bankNameAccount', '') or ''

    return jsonify({
        "success": resp.status_code < 400,
        "logs": logs,
        "bank": {
            "bankName": bank_name,
            "bankAccountNumber": bank_number,
            "bankNameAccount": bank_acc_name,
        },
        "user": user_data,
    })


@app.route('/api/changeinfor/tab2-save-bank', methods=['POST'])
@admin_required
def changeinfor_tab2_save_bank_api():
    data = request.json or {}
    use_tab1 = bool(data.get('use_tab1', False))
    login_combo = str(data.get('login_combo', '')).strip()
    api_key_init = str(data.get('api_key_init', '')).strip()
    api_key_update = str(data.get('api_key_update', '')).strip()
    vidt = str(data.get('vidt', '')).strip()
    proxy_raw = str(data.get('proxy_raw', '')).strip()
    change_ip_url = str(data.get('change_ip_url', '')).strip()
    proxy_mode = str(data.get('proxy_mode', 'thuecloud')).strip().lower()
    system_key = 'tf'

    token = str(data.get('token', '')).strip()
    user_id = str(data.get('user_id', '')).strip()

    bank_name = str(data.get('bankName', '')).strip()
    bank_number = str(data.get('bankAccountNumber', ''))
    bank_account_name = ci_remove_accents(str(data.get('bankNameAccount', '')).strip())

    logs = []
    try:
        proxies = ci_get_proxies(proxy_mode, proxy_raw, logs)
    except Exception as e:
        return jsonify({"success": False, "error": str(e), "logs": logs}), 400

    origin_host = SYSTEMS[system_key]['origin']
    base_url = SYSTEMS[system_key]['api']

    if use_tab1:
        ok_ip, ip_logs = ci_change_ip(change_ip_url)
        logs.extend(ip_logs)
        if not ok_ip:
            logs.append("[Change IP] Cảnh báo: không đổi IP được, tiếp tục bằng proxy hiện tại.")

        if '|' not in login_combo:
            return jsonify({"success": False, "error": "Nhập login dạng email|password", "logs": logs}), 400
        parts = [x.strip() for x in login_combo.split('|')]
        email, password = parts[0], parts[1]
        if not email or not password:
            return jsonify({"success": False, "error": "Thiếu email hoặc password", "logs": logs}), 400

        session_ci = ci_make_session(api_key_init, origin_host, vidt, proxies)
        try:
            token, user_id, user_obj, login_resp, login_json, login_logs = ci_login(session_ci, base_url, email, password)
            logs.extend(login_logs)
            logs.append(f"Login: {login_resp.status_code}")
            logs.append((login_resp.text or '')[:500])
        except Exception as e:
            logs.append(f"[LOGIN] Proxy nhập tay lỗi: {e}")
            logs.append("[LOGIN] Thử tự lấy proxy mới từ hệ thống...")
            try:
                _, dynamic_proxy, proxy_errors = get_new_proxy()
            except KiotProxyCooldown as e:
                return jsonify({"success": False, "error": str(e), "logs": logs, "wait_seconds": e.wait_seconds}), 429
            if not dynamic_proxy:
                logs.append("[LOGIN] Không lấy được proxy mới")
                if proxy_errors:
                    logs.extend(proxy_errors)
                return jsonify({"success": False, "error": f"LOGIN ERROR: {e}", "logs": logs}), 500

            try:
                dyn_proxy_raw = dynamic_proxy.get('http', '')
                if not dyn_proxy_raw:
                    return jsonify({"success": False, "error": "Proxy động rỗng", "logs": logs}), 500
                session_ci = ci_make_session(api_key_init, origin_host, vidt, {
                    'http': 'http://' + dyn_proxy_raw,
                    'https': 'http://' + dyn_proxy_raw,
                })
                token, user_id, user_obj, login_resp, login_json, login_logs = ci_login(session_ci, base_url, email, password)
                logs.extend(login_logs)
                logs.append(f"[LOGIN FALLBACK] Login: {login_resp.status_code}")
                logs.append((login_resp.text or '')[:500])
                proxies = {'http': 'http://' + dyn_proxy_raw, 'https': 'http://' + dyn_proxy_raw}
            except Exception as e2:
                return jsonify({"success": False, "error": f"LOGIN ERROR: {e2}", "logs": logs}), 500

        if not token or not user_id:
            return jsonify({"success": False, "error": "Đăng nhập thất bại", "logs": logs}), 500

        save_new_login_auth_cache(
            email, system_key, token, user_id=user_id,
            password=password,
            bank={
                "bankName": bank_name,
                "bankAccountNumber": bank_number,
                "bankNameAccount": bank_account_name,
            },
        )

        role = user_obj.get('role', '')
        if isinstance(role, dict):
            role = role.get('_id', '')

        # Chỉ gửi bank fields nếu có ít nhất 1 trường có giá trị
        fields_new = {}
        if bank_name:
            fields_new["bankName"] = bank_name
        if bank_number:
            fields_new["bankAccountNumber"] = bank_number
        if bank_account_name:
            fields_new["bankNameAccount"] = bank_account_name

        if fields_new:
            try:
                upd_resp, upd_json, upd_logs = ci_update_user(session_ci, base_url, token, user_id, fields_new, api_key_update)
                logs.extend(upd_logs)
                logs.append(f"PUT update bank: {upd_resp.status_code}")
                logs.append((upd_resp.text or '')[:500])
                upd_ok = upd_resp.status_code < 400
            except Exception as e:
                return jsonify({"success": False, "error": f"UPDATE BANK ERROR: {e}", "logs": logs}), 500
        else:
            logs.append("Bỏ qua: bank fields đều trống")
            upd_ok = True
            upd_json = {}

        return jsonify({
            "success": upd_ok,
            "logs": logs,
            "token": token,
            "user_id": user_id,
            "bank": {"bankName": bank_name, "bankAccountNumber": bank_number, "bankNameAccount": bank_account_name},
            "response": upd_json,
        })

    if not token or not user_id:
        return jsonify({"success": False, "error": "Thiếu token hoặc user_id"}), 400

    session_ci = ci_make_session(api_key_init, origin_host, vidt, proxies)

    # Chỉ gửi bank fields nếu có ít nhất 1 trường có giá trị
    bank_fields = {}
    if bank_name:
        bank_fields["bankName"] = bank_name
    if bank_number:
        bank_fields["bankAccountNumber"] = bank_number
    if bank_account_name:
        bank_fields["bankNameAccount"] = bank_account_name

    if not bank_fields:
        return jsonify({
            "success": True,
            "logs": logs + ["Bỏ qua: bank fields đều trống"],
            "bank": {},
        })

    try:
        upd_resp, upd_json, upd_logs = ci_update_user(session_ci, base_url, token, user_id, bank_fields, api_key_update)
        logs.extend(upd_logs)
        logs.append(f"PUT update bank: {upd_resp.status_code}")
        logs.append((upd_resp.text or '')[:500])
    except Exception as e:
        return jsonify({"success": False, "error": f"UPDATE ERROR: {e}", "logs": logs}), 500

    return jsonify({
        "success": upd_resp.status_code < 400,
        "logs": logs,
        "bank": bank_fields,
        "response": upd_json,
    })


def duyet_is_real_dead_token_error(message):
    text = str(message or '').lower()
    return any(x in text for x in (
        'error validating access token',
        'session has been invalidated',
        'user changed their password',
        'facebook has changed the session',
        'blocking, logged-in checkpoint',
        'invalid oauth access token',
        'access token has expired',
        'session has expired',
        'invalid access token',
        'token is invalid',
        'cannot parse access token',
        'deemed abusive',
        'otherwise disallowed',
    ))


def _duyet_check_token_cookies_internal(authorization, token, cookies="1", system="tf"):
    if token:
        token = ''.join(c for c in str(token) if c.isalnum() or c in 'ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789_-')
    if cookies:
        cookies = ''.join(c for c in str(cookies) if c.isalnum() or c in '=_;-')
    else:
        cookies = "1"

    if not token or not authorization:
        return {"alive": False, "error": "Thiếu token hoặc authorization", "real_dead": False, "temporary": False}

    cfg = DUYET_SYSTEMS.get(system, DUYET_SYSTEMS["tf"])
    url = f"{cfg['api']}/api/v1/link/check-token-cookies"
    headers = {
        "Authorization": f"Bearer {authorization}",
        "Content-Type": "application/json",
        "Origin": cfg["origin"],
        "Referer": cfg["referer"],
    }
    if cfg.get("api_key_auth"):
        headers["api_key"] = cfg["api_key_auth"]

    resolved_auth = _resolve_fresh_duyet_auth(authorization, system)
    if resolved_auth and resolved_auth != authorization:
        authorization = resolved_auth
        headers["Authorization"] = f"Bearer {authorization}"

    try:
        resp = None
        for attempt in range(2):
            sess = _get_duyet_http_session(fresh=(attempt > 0))
            req_headers = dict(headers)
            if attempt > 0:
                req_headers["Connection"] = "close"
            resp = sess.post(
                url, json={"token": token, "cookies": cookies}, headers=req_headers, timeout=12, verify=False
            )
            if resp.status_code == 401 and attempt == 0:
                newer_auth = _resolve_fresh_duyet_auth(authorization, system, force_lookup=True)
                if newer_auth and newer_auth != authorization:
                    authorization = newer_auth
                    headers["Authorization"] = f"Bearer {authorization}"
                    continue
            if resp.status_code in (500, 502, 503, 504, 520, 521, 522, 523, 524) and attempt == 0:
                time.sleep(0.4)
                continue
            break
        content_type = resp.headers.get("Content-Type", "") if hasattr(resp, "headers") else ""
        if "application/json" not in content_type and not (resp.text or "").strip().startswith("{"):
            return {
                "alive": False,
                "temporary": True,
                "real_dead": False,
                "error": f"API trả HTML thay vì JSON (HTTP {resp.status_code})",
            }
        try:
            result = resp.json()
        except ValueError:
            return {
                "alive": False,
                "temporary": True,
                "real_dead": False,
                "error": f"API lỗi mạng/không trả JSON (HTTP {resp.status_code})",
            }

        message = ""
        if isinstance(result, dict):
            message = str(result.get("message") or result.get("error") or "")
        alive = (isinstance(result, dict) and result.get("status") == 1)
        if alive:
            return {"alive": True, "temporary": False, "real_dead": False, "message": message, "data": result}

        if duyet_is_real_dead_token_error(message):
            return {"alive": False, "temporary": False, "real_dead": True, "message": message, "data": result}

        return {"alive": False, "temporary": True, "real_dead": False, "message": message or f"HTTP {resp.status_code}", "data": result}
    except requests.exceptions.RequestException as e:
        return {"alive": False, "temporary": True, "real_dead": False, "error": f"Lỗi kết nối: {e}"}
    except Exception as e:
        return {"alive": False, "temporary": True, "real_dead": False, "error": f"Lỗi kiểm tra tạm thời: {e}"}


@app.route('/api/duyet-check-cookie', methods=['POST'])
@admin_required
def duyet_check_cookie_api():
    """API kiểm tra cookie|token còn sống không"""
    data = request.json or {}
    token = data.get('token')
    cookies = data.get('cookies', '1')
    authorization = data.get('authorization')
    system = data.get('system', 'tf')
    releasing = bool(data.get('releasing'))
    worker_id = str(data.get('worker_id') or data.get('link_id') or '').strip()
    clean_tok = ''.join(c for c in str(token or '') if c.isalnum() or c in '_-')
    if releasing and clean_tok and clean_tok != '1':
        with DUYET_SERVER_JOBS_LOCK:
            cur = DUYET_SERVER_GLOBAL_LEASED_TOKENS.get(clean_tok)
            if cur and not cur.get("job_id"):
                cur["releasing"] = True
                cur["ts"] = time.time()
    try:
        res = _duyet_check_token_cookies_internal(authorization, token, cookies, system)
        return jsonify(res)
    finally:
        if releasing and clean_tok and clean_tok != '1':
            with DUYET_SERVER_JOBS_LOCK:
                cur = DUYET_SERVER_GLOBAL_LEASED_TOKENS.get(clean_tok)
                if cur and not cur.get("job_id"):
                    DUYET_SERVER_GLOBAL_LEASED_TOKENS.pop(clean_tok, None)


@app.route('/api/duyet-release-token', methods=['POST'])
@admin_required
def duyet_release_token_api():
    """API giải phóng khóa token của nhiệm vụ đơn lẻ"""
    data = request.json or {}
    token = data.get('token')
    worker_id = str(data.get('worker_id') or data.get('link_id') or '').strip()
    clean_tok = ''.join(c for c in str(token or '') if c.isalnum() or c in '_-')
    if clean_tok and clean_tok != '1':
        with DUYET_SERVER_JOBS_LOCK:
            cur = DUYET_SERVER_GLOBAL_LEASED_TOKENS.get(clean_tok)
            if cur and not cur.get("job_id"):
                DUYET_SERVER_GLOBAL_LEASED_TOKENS.pop(clean_tok, None)
    return jsonify({"success": True})



@app.route('/api/duyet-change-password', methods=['POST'])
@admin_required
def duyet_change_password_api():
    """API đổi mật khẩu QQ88"""
    data = request.json or {}
    email = data.get('email', '').strip()
    password = data.get('password', '')
    new_password = data.get('newPassword', '')

    if not password or not new_password:
        return jsonify({"success": False, "error": "Thiếu password hoặc newPassword"})

    # Token ở log được lấy từ hệ TF, nên dùng đúng cache key TF để gửi Bearer auth.
    token = None
    if email:
        cached, _ = get_cached_auth(email, 'tf')
        if cached:
            token = cached.get('token')

    cfg = DUYET_SYSTEMS["tf"]
    headers = {
        "Content-Type": "application/json",
        "Origin": cfg["origin"],
        "Referer": cfg["referer"]
    }
    if token:
        headers["Authorization"] = f"Bearer {token}"

    try:
        resp = requests.put(
            QQ_CHANGEPW_URL,
            json={"password": password, "newPassword": new_password},
            headers=headers,
            timeout=30
        )
        content_type = resp.headers.get("Content-Type", "")
        if "application/json" in content_type or resp.text.strip().startswith("{"):
            result = resp.json()
            if resp.ok and (result.get("success") or result.get("code") == 0):
                return jsonify({"success": True, "data": result})
            else:
                return jsonify({"success": False, "error": result.get("message", result.get("error", f"HTTP {resp.status_code}"))})
        else:
            return jsonify({"success": False, "error": f"API trả về HTML (HTTP {resp.status_code}). Response: {resp.text[:200]}"})
    except requests.exceptions.RequestException as e:
        return jsonify({"success": False, "error": f"Lỗi kết nối: {e}"})
    except (ValueError, Exception) as e:
        return jsonify({"success": False, "error": f"Lỗi xử lý phản hồi: {e}"})


_duyet_http_local = threading.local()


def _create_duyet_http_session():
    sess = requests.Session()
    sess.trust_env = False
    try:
        from requests.adapters import HTTPAdapter
        adapter = HTTPAdapter(pool_connections=16, pool_maxsize=32)
        sess.mount("https://", adapter)
        sess.mount("http://", adapter)
    except Exception:
        pass
    return sess


def _get_duyet_http_session(fresh=False):
    sess = getattr(_duyet_http_local, "session", None)
    if sess is None or fresh:
        if sess is not None:
            try:
                sess.close()
            except Exception:
                pass
        sess = _create_duyet_http_session()
        _duyet_http_local.session = sess
    return sess


_duyet_results_http_session = _create_duyet_http_session()


def _resolve_fresh_duyet_auth(auth, system="tf", force_lookup=False):
    """Nếu JWT ở một tab Chrome đã hết hạn/sắp hết hạn nhưng AUTH_CACHE hoặc auth.txt đã có token mới hơn cho cùng user_id, tự động lấy token mới."""
    auth_clean = str(auth or "").strip()
    if auth_clean.lower().startswith("bearer "):
        auth_clean = auth_clean[7:].strip()
    if not auth_clean:
        return auth_clean

    rem = get_jwt_remaining_seconds(auth_clean)
    if not force_lookup and rem is not None and rem > 60:
        return auth_clean

    uid = _auth_jwt_payload_id(auth_clean)
    if not uid:
        return auth_clean

    best_token = auth_clean
    best_rem = rem if rem is not None else -1

    try:
        for cache_key, cached in list(AUTH_CACHE.items()):
            if not isinstance(cache_key, tuple) or len(cache_key) < 2:
                continue
            if str(cache_key[1] or "").strip().lower() != str(system or "tf").strip().lower():
                continue
            cand_tok = str((cached or {}).get("token") or "").strip()
            if not cand_tok:
                continue
            cand_uid = str((cached or {}).get("user_id") or _auth_jwt_payload_id(cand_tok) or "").strip()
            if cand_uid != uid:
                continue
            cand_rem = get_jwt_remaining_seconds(cand_tok)
            if cand_rem is not None and cand_rem > max(best_rem, 60):
                best_rem = cand_rem
                best_token = cand_tok
    except Exception:
        pass

    if best_rem <= 60:
        try:
            sources, _ = load_valid_auth_txt_sources()
            for src in sources:
                cand_tok = str(src.get("token") or "").strip()
                if not cand_tok:
                    continue
                cand_uid = str(src.get("userId") or _auth_jwt_payload_id(cand_tok) or "").strip()
                if cand_uid != uid:
                    continue
                cand_rem = get_jwt_remaining_seconds(cand_tok)
                if cand_rem is not None and cand_rem > max(best_rem, 60):
                    best_rem = cand_rem
                    best_token = cand_tok
        except Exception:
            pass

    return best_token


@app.route('/api/duyet-get-results', methods=['POST'])
@admin_required
def duyet_get_results_api():
    """API lấy kết quả nhiệm vụ"""
    data = request.json or {}
    auth = str(data.get('authorization') or data.get('auth') or '').strip()
    if auth.lower().startswith('bearer '):
        auth = auth[7:].strip()
    worker_id = str(data.get('worker_id') or '').strip()
    system = str(data.get('system', 'tf') or 'tf').strip()

    if not auth or not worker_id:
        return jsonify({"error": "Thiếu auth hoặc worker_id"})

    orig_auth = auth
    auth = _resolve_fresh_duyet_auth(auth, system)

    cfg = DUYET_SYSTEMS.get(system, DUYET_SYSTEMS["tf"])
    url = f"{cfg['api']}/api/v1/link"
    headers = {
        "Authorization": f"Bearer {auth}",
        "Origin": cfg["origin"],
        "Referer": cfg["referer"],
        "Accept": "application/json, text/plain, */*",
    }
    if cfg.get("api_key_auth"):
        headers["api_key"] = cfg["api_key_auth"]
    params = {"workerspam": worker_id, "page": 1, "limit": 10000}

    transient_statuses = (500, 502, 503, 504, 520, 521, 522, 523, 524)
    last_err = None
    last_status = 0
    max_attempts = 3
    for attempt in range(max_attempts):
        try:
            sess = _get_duyet_http_session(fresh=(attempt > 0))
            req_headers = dict(headers)
            if attempt > 0:
                req_headers["Connection"] = "close"
            resp = sess.get(
                url, headers=req_headers, params=params, timeout=12, verify=False
            )
            last_status = resp.status_code

            if resp.status_code == 401 and attempt == 0:
                newer_auth = _resolve_fresh_duyet_auth(auth, system, force_lookup=True)
                if newer_auth and newer_auth != auth:
                    auth = newer_auth
                    headers["Authorization"] = f"Bearer {auth}"
                    continue

            try:
                result = resp.json()
            except Exception:
                result = None

            if isinstance(result, dict) and result.get("status") == 1:
                data_result = result.get("data", {})
                results = (
                    (data_result.get("results") or data_result.get("docs") or [])
                    if isinstance(data_result, dict)
                    else []
                )
                out_payload = {
                    "success": True,
                    "success_count": data_result.get("success_count", 0) if isinstance(data_result, dict) else 0,
                    "failure_count": data_result.get("failure_count", 0) if isinstance(data_result, dict) else 0,
                    "pending_count": data_result.get("pending_count", 0) if isinstance(data_result, dict) else 0,
                    "total": data_result.get("total", 0) if isinstance(data_result, dict) else 0,
                    "results": results,
                }
                if auth != orig_auth:
                    out_payload["refreshed_token"] = auth
                return jsonify(out_payload)

            msg = ""
            if isinstance(result, dict):
                msg = str(result.get("message") or result.get("error") or "").strip()
            last_err = msg or f"HTTP {resp.status_code}"

            if resp.status_code in transient_statuses and attempt < max_attempts - 1:
                time.sleep(0.45 * (attempt + 1))
                continue
            if result is None and attempt < max_attempts - 1:
                time.sleep(0.45 * (attempt + 1))
                continue
            break
        except Exception as e:
            last_err = str(e)
            if attempt < max_attempts - 1:
                time.sleep(0.45 * (attempt + 1))
                continue

    is_transient = last_status in transient_statuses or any(
        k in str(last_err or "").lower()
        for k in ("502", "503", "504", "520", "522", "524", "timeout", "timed out", "connection", "bad gateway")
    )
    return jsonify({
        "success": False,
        "temporary": is_transient,
        "upstream_status": last_status,
        "error": last_err or "Lỗi không xác định",
    }), 200


HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/124.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "vi-VN,vi;q=0.9,en-US;q=0.8,en;q=0.7",
    "Sec-Fetch-Mode": "navigate",
}
DUYET_COMMENT_UID_HEADERS = HEADERS
_DUYET_COMMENT_UID_CACHE = {}
_DUYET_COMMENT_UID_CACHE_TTL = 300


def _parse_uid_page_comment_response(url_or_id: str, target: str, full_url: str, html: str) -> dict:
    from urllib.parse import parse_qs, urlparse

    parsed = urlparse(full_url)
    qs = parse_qs(parsed.query)
    comment_id = (
        qs.get("comment_id", [None])[0]
        or qs.get("reply_comment_id", [None])[0]
        or (re.findall(r"\d{10,}", target)[-1] if re.findall(r"\d{10,}", target) else None)
    )
    post_fbid = qs.get("fbid", [None])[0] or qs.get("story_fbid", [None])[0]

    # Với dạng permalink.php?story_fbid=...&id=<uid_page>&comment_id=...
    uid_page = qs.get("id", [None])[0]
    uid_comment_author = None
    page_name = None

    # 1. Tìm chính xác theo comment_id trong khối dữ liệu comment
    if comment_id:
        esc_cid = re.escape(comment_id)
        token_m = re.search(r'"legacy_token":"(\d+)_' + esc_cid + r'"', html)
        if token_m and (not post_fbid or not post_fbid.isdigit()):
            post_fbid = token_m.group(1)

        author_m = re.search(
            r'"author":\{"__typename":"(?:User|Page)","id":"(\d+)"[^}]*?"short_name":"([^"]*)"'
            r'.*?"legacy_token":"\d+_' + esc_cid + r'"',
            html,
        )
        if author_m:
            uid_comment_author = author_m.group(1)
            page_name = author_m.group(2).encode("utf-8").decode("unicode_escape", errors="ignore")

        badge_m = re.search(
            r'\\"actor_id\\":(\d+),\\"target_id\\":(\d+),\\"surface\\":\\"comment\\",'
            r'\\"media_id\\":(\d+),\\"comment_id\\":' + esc_cid,
            html,
        )
        if badge_m:
            if not uid_comment_author:
                uid_comment_author = badge_m.group(1)
            if not uid_page:
                uid_page = badge_m.group(2)
            if not post_fbid or not post_fbid.isdigit():
                post_fbid = badge_m.group(3)

    # 2. Tìm UID chủ bài viết / Page (owning_profile)
    owner_m = re.search(
        r'"owning_profile":\{"__typename":"(?:User|Page)"(?:,"name":"([^"]*)")?,"id":"(\d+)"\}',
        html,
    )
    if owner_m:
        if not uid_page:
            uid_page = owner_m.group(2)
        if owner_m.group(1) and not page_name:
            page_name = owner_m.group(1).encode("utf-8").decode("unicode_escape", errors="ignore")

    # 3. Fallback từ URL hoặc các trường ID trong HTML
    if not uid_page:
        for pattern in (
            r"facebook\.com/(?:people/[^/]+/|profile\.php\?id=|permalink\.php\?[^\"']*?\bid=)(\d{10,})",
            r"facebook\.com/(\d{10,})/(?:posts|videos|photos)/",
            r'"owning_profile":\{"__typename":"(?:User|Page)","id":"(\d{10,})"',
            r'"owner"\s*:\s*\{[^}]*"id"\s*:\s*"(\d{10,})"',
            r'"pageID"\s*:\s*"(\d{10,})"',
            r'"profileOwner"\s*:\s*"(\d{10,})"',
            r'"user_id":"(\d{10,})"',
            r'"actor_id":(\d{10,})',
        ):
            m = re.search(pattern, full_url if "facebook.com" in pattern else html)
            if m and m.group(1) != "0":
                uid_page = m.group(1)
                break

    if not post_fbid or not post_fbid.isdigit():
        share_m = re.search(r'"share_fbid":"(\d+)"', html)
        if share_m:
            post_fbid = share_m.group(1)

    if not uid_comment_author:
        uid_comment_author = uid_page

    delegate_m = re.search(r'"delegate_page_id":"(\d+)"', html)
    delegate_page_id = delegate_m.group(1) if delegate_m else None

    return {
        "input": url_or_id,
        "full_url": full_url,
        "post_fbid": post_fbid,
        "comment_id": comment_id,
        "uid_page": uid_page,
        "uid_comment_author": uid_comment_author,
        "delegate_page_id": delegate_page_id,
        "name": page_name,
    }


def get_uid_page_comment(url_or_id: str, timeout: int = 15) -> dict:
    """Truy cập link/ID comment Facebook, lấy link full sau redirect và UID Page/Author."""
    target = str(url_or_id or "").strip().lstrip("\ufeff")
    if not target.startswith(("http://", "https://")):
        target = f"https://www.facebook.com/{target.lstrip('/')}"

    now_ts = time.time()
    cached = _DUYET_COMMENT_UID_CACHE.get(target)
    if cached and (now_ts - cached[0]) < _DUYET_COMMENT_UID_CACHE_TTL:
        cached_info = dict(cached[1])
        cached_info["input"] = url_or_id
        return cached_info

    last_info = None
    last_err = None

    # Xây dựng danh sách proxy ưu tiên: Thuecloud -> Socknode (2 lần xoay IP) -> Direct
    attempt_proxies = []
    try:
        px_thuecloud = _ahp_get_proxy("thuecloud")
        if px_thuecloud:
            attempt_proxies.append(px_thuecloud)
    except Exception:
        pass
    try:
        px_socknode = _ahp_get_proxy("socknode")
        if px_socknode:
            attempt_proxies.append(px_socknode)
            attempt_proxies.append(dict(px_socknode))
    except Exception:
        pass
    attempt_proxies.append(None)

    def _fetch_and_parse(px, extra_cookie=""):
        req_headers = dict(HEADERS)
        if extra_cookie:
            req_headers["Cookie"] = extra_cookie
        try:
            from curl_cffi.requests import Session as CurlSession
            with CurlSession(impersonate="chrome") as s:
                if px:
                    s.proxies.update(px)
                resp = s.get(
                    target,
                    headers=req_headers,
                    allow_redirects=True,
                    timeout=timeout,
                )
                final_u = str(getattr(resp, "url", "") or target)
                text_body = resp.text or ""
                return _parse_uid_page_comment_response(url_or_id, target, final_u, text_body)
        except Exception:
            resp = requests.get(
                target,
                headers=req_headers,
                proxies=px,
                allow_redirects=True,
                timeout=timeout,
            )
            resp.raise_for_status()
            return _parse_uid_page_comment_response(url_or_id, target, resp.url, resp.text)

    for px in attempt_proxies:
        try:
            info = _fetch_and_parse(px, extra_cookie="")
            last_info = info
            uid_val = str(info.get("uid_page") or "").strip()
            if uid_val and uid_val != "0":
                _DUYET_COMMENT_UID_CACHE[target] = (time.time(), dict(info))
                return info
        except Exception as exc:
            last_err = exc

    # Fallback dùng cookie AHP cache nếu ẩn danh bị bắt đăng nhập
    try:
        cached_ck = _ahp_load_cookie_cache() or ""
        if cached_ck:
            for px in attempt_proxies[:2]:
                try:
                    info = _fetch_and_parse(px, extra_cookie=cached_ck)
                    last_info = info
                    uid_val = str(info.get("uid_page") or "").strip()
                    if uid_val and uid_val != "0":
                        _DUYET_COMMENT_UID_CACHE[target] = (time.time(), dict(info))
                        return info
                except Exception as exc:
                    last_err = exc
    except Exception:
        pass

    if last_info is not None:
        return last_info
    if last_err is not None:
        raise last_err
    return _parse_uid_page_comment_response(url_or_id, target, target, "")


def _duyet_extract_link_url_from_result(result_item):
    if not isinstance(result_item, dict):
        return "", ""
    raw_link = (
        result_item.get("link") or
        result_item.get("linkUrl") or
        result_item.get("link_url") or
        result_item.get("url") or
        result_item.get("comment_id") or
        ""
    )
    raw = str(raw_link).strip()
    if not raw:
        return "", raw_link
    try:
        from urllib.parse import urlparse, parse_qs
        parsed = urlparse(raw)
        qs = parse_qs(parsed.query)
        comment_id = (
            qs.get('comment_id', [''])[0].strip()
            or qs.get('reply_comment_id', [''])[0].strip()
        )
        post_id = qs.get('id', [''])[0].strip()
        target_id = comment_id or post_id
        if target_id and re.fullmatch(r'\d+', target_id):
            return f"https://www.facebook.com/{target_id}", raw_link
        path_match = re.search(r'/(\d{10,20})(?:/|$)', parsed.path)
        if path_match:
            return f"https://www.facebook.com/{path_match.group(1)}", raw_link
        if parsed.path and re.fullmatch(r'\d+', parsed.path.lstrip('/')):
            return f"https://www.facebook.com/{parsed.path.lstrip('/')}", raw_link
    except Exception:
        pass
    return "", raw_link


def _duyet_normalize_comment_check_url(raw_url: str) -> str:
    raw = str(raw_url or "").strip().lstrip("\ufeff")
    if not raw:
        return ""
    if re.fullmatch(r"\d+", raw):
        return f"https://www.facebook.com/{raw}"
    norm_url, _ = _duyet_extract_link_url_from_result({"link": raw})
    if norm_url:
        return norm_url
    if not raw.startswith(("http://", "https://")):
        return f"https://www.facebook.com/{raw.lstrip('/')}"
    return raw


def _duyet_pick_link_from_results(results):
    if not isinstance(results, list) or not results:
        return "", ""
    pending_reason = "Không tìm thấy link trong comment trên Facebook."
    pending_candidates = []
    notfound_candidates = []
    other_candidates = []

    for r in results:
        if not isinstance(r, dict):
            continue
        link_url, raw_link = _duyet_extract_link_url_from_result(r)
        candidate_url = link_url or str(raw_link or "").strip()
        if not candidate_url:
            continue
        status = str(r.get("status") or "").strip().lower()
        reason = str(r.get("reason") or r.get("title") or r.get("message") or "").strip()
        if status == "pending":
            pending_candidates.append((candidate_url, raw_link))
        elif reason == pending_reason or "không tìm thấy link" in reason.lower():
            notfound_candidates.append((candidate_url, raw_link))
        else:
            other_candidates.append((candidate_url, raw_link))

    for group in (pending_candidates, notfound_candidates, other_candidates):
        if group:
            return group[0]
    return "", ""


def _duyet_check_mission_uid_before_approve(auth, worker_id, system="tf", link_url="", results_list=None, timeout=15):
    """Kiểm tra xem có lấy được UID Page từ link comment Facebook trước khi gửi duyệt không."""
    target_link = _duyet_normalize_comment_check_url(link_url)
    raw_link = link_url

    if not target_link:
        if results_list is None and auth and worker_id:
            cfg = DUYET_SYSTEMS.get(system, DUYET_SYSTEMS["tf"])
            try:
                resp = requests.get(
                    f"{cfg['api']}/api/v1/link",
                    headers={
                        "Authorization": f"Bearer {auth}",
                        "Origin": cfg["origin"],
                        "Referer": cfg["referer"],
                    },
                    params={"workerspam": worker_id, "page": 1, "limit": 10000},
                    timeout=30,
                )
                payload = resp.json()
                data_result = payload.get("data", {}) if isinstance(payload, dict) else {}
                if not isinstance(data_result, dict):
                    data_result = {}
                results_list = data_result.get("results") or data_result.get("docs") or []
            except Exception as exc:
                return {
                    "ok": False,
                    "uid_page": None,
                    "link_url": "",
                    "raw_link": "",
                    "info": None,
                    "error": f"Lỗi lấy danh sách link nhiệm vụ: {exc}",
                }

        picked_url, raw_link = _duyet_pick_link_from_results(results_list or [])
        target_link = _duyet_normalize_comment_check_url(picked_url)

    if not target_link:
        return {
            "ok": False,
            "uid_page": None,
            "link_url": "",
            "raw_link": raw_link or "",
            "info": None,
            "error": "Không tìm thấy link comment trong nhiệm vụ để kiểm tra UID Page",
        }

    try:
        info = get_uid_page_comment(target_link, timeout=timeout)
        uid_page = str((info or {}).get("uid_page") or "").strip()
        if uid_page and uid_page != "0":
            return {
                "ok": True,
                "uid_page": uid_page,
                "link_url": target_link,
                "raw_link": raw_link or target_link,
                "info": info,
                "error": "",
            }
        return {
            "ok": False,
            "uid_page": None,
            "link_url": target_link,
            "raw_link": raw_link or target_link,
            "info": info,
            "error": f"Không lấy được UID Page từ link {target_link}",
        }
    except Exception as exc:
        return {
            "ok": False,
            "uid_page": None,
            "link_url": target_link,
            "raw_link": raw_link or target_link,
            "info": None,
            "error": f"Lỗi kiểm tra UID Page từ link {target_link}: {exc}",
        }


@app.route('/api/duyet-check-uid-comment', methods=['POST'])
@admin_required
def duyet_check_uid_comment_api():
    """API kiểm tra UID Page từ link comment Facebook trước khi gửi duyệt."""
    data = request.json or {}
    auth = str(data.get("authorization") or "").strip()
    worker_id = str(data.get("worker_id") or data.get("link_id") or "").strip()
    system = str(data.get("system") or "tf").strip()
    link_url = str(data.get("link_url") or "").strip()

    if not link_url and (not auth or not worker_id):
        return jsonify({
            "success": False,
            "uid_page": None,
            "link_url": "",
            "error": "Thiếu link_url hoặc (authorization, worker_id)",
        }), 400

    res = _duyet_check_mission_uid_before_approve(
        auth=auth,
        worker_id=worker_id,
        system=system,
        link_url=link_url,
    )
    print(f"[DUYET-CHECK-UID] worker_id={worker_id} link={res.get('link_url')} -> uid_page={res.get('uid_page')} ok={res.get('ok')} err={res.get('error')}")
    return jsonify({
        "success": bool(res.get("ok")),
        "uid_page": res.get("uid_page"),
        "link_url": res.get("link_url"),
        "raw_link": res.get("raw_link"),
        "info": res.get("info"),
        "error": res.get("error", ""),
    })



@app.route('/api/duyet-withdraw-history', methods=['POST'])
@admin_required
def duyet_withdraw_history_api():
    """API lấy lịch sử rút tiền từ payment-mission-spam/history"""
    data = request.json or {}
    auth = data.get('authorization', '')
    system = data.get('system', 'tf')
    try:
        page = max(1, int(data.get('page', 1) or 1))
    except Exception:
        page = 1
    try:
        limit = min(max(1, int(data.get('limit', 10) or 10)), 100)
    except Exception:
        limit = 10

    if not auth:
        return jsonify({"error": "Thiếu authorization"})

    cfg = DUYET_SYSTEMS.get(system, DUYET_SYSTEMS["tf"])
    url = f"{cfg['api']}/api/v1/payment-mission-spam/history"
    headers = {
        "Authorization": f"Bearer {auth}",
        "Origin": cfg["origin"],
        "Referer": cfg["referer"]
    }
    params = {"page": page, "limit": limit}

    try:
        resp = requests.get(url, headers=headers, params=params, timeout=30, verify=False)
        if resp.status_code != 200:
            return jsonify({"error": f"HTTP {resp.status_code}: {resp.text[:200]}"})
        return jsonify(resp.json())
    except Exception as e:
        return jsonify({"error": str(e)})


def _ahp_get_cookie_or_relogin(cookie="", reason="duyet_cookie_missing"):
    cookie = ahp_extract_cookie(cookie) if cookie else _ahp_load_cookie_cache()
    if cookie:
        return cookie, None, False
    fresh_cookie, fresh_err = _ahp_fresh_login(reason=reason)
    if fresh_cookie:
        return fresh_cookie, None, True
    return "", fresh_err or "không rõ", False


@app.route('/api/duyet-resolve-live-page', methods=['POST'])
@admin_required
def duyet_resolve_live_page_api():
    data = request.json or {}
    auth = str(data.get('authorization', '')).strip()
    worker_id = str(data.get('worker_id', '')).strip()
    system = str(data.get('system', 'tf')).strip()
    cookie_input = str(data.get('cookie', '')).strip()
    use_login_cookie = bool(data.get('use_login_cookie'))

    if not auth or not worker_id:
        return jsonify({"success": False, "error": "Thiếu auth hoặc worker_id"})

    relogin_applied = False
    if use_login_cookie:
        cookie, login_err, relogin_applied = _ahp_get_cookie_or_relogin(cookie_input, reason="duyet_resolve_live_page_missing_cookie")
        if not cookie:
            return jsonify({"success": False, "error": f"Cookie die — login lại thất bại: {login_err}", "cookie_dead": True})
    else:
        cookie = cl_get_best_cookie() or cl_get_cookie_for_worker(0)
        if not cookie:
            cl_refresh_cookie_pool_direct(1)
            cookie = cl_get_best_cookie() or cl_get_cookie_for_worker(0)
    if not cookie:
        return jsonify({"success": False, "error": "Không có cookie hợp lệ để tìm page", "cookie_dead": use_login_cookie})

    cfg = DUYET_SYSTEMS.get(system, DUYET_SYSTEMS["tf"])
    url = f"{cfg['api']}/api/v1/link"
    headers = {
        "Authorization": f"Bearer {auth}",
        "Origin": cfg["origin"],
        "Referer": cfg["referer"]
    }
    params = {"workerspam": worker_id, "page": 1, "limit": 10000}
    not_found_reason = "Không tìm thấy link trong comment trên Facebook."

    try:
        resp = requests.get(url, headers=headers, params=params, timeout=30)
        result = resp.json()
        data_result = result.get("data", {}) or result
        results = (
            data_result.get("results") or
            data_result.get("docs") or
            []
        )

        candidates = []
        for idx, item in enumerate(reversed(results)):
            reason = str(item.get("reason") or "")
            if reason != not_found_reason:
                continue
            link_url, raw_link = _duyet_extract_link_url_from_result(item)
            if not link_url:
                continue
            resolve_result = ahp_extract_uid_from_link_internal(cookie, link_url)
            page_id = str(resolve_result.get("page_id") or "").strip()
            candidates.append({
                "index": idx,
                "link_url": link_url,
                "raw_link": raw_link,
                "page_id": page_id,
                "resolve_result": resolve_result,
            })

        if not candidates:
            return jsonify({"success": False, "error": "Không tìm thấy link notfound hợp lệ"})

        live_candidates = []
        graph_headers = {
            "Accept": "application/json, text/plain, */*",
            "Referer": "https://www.facebook.com/",
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/148.0.0.0 Safari/537.36",
        }
        proxy_dict = _ahp_get_proxy()
        session2 = ahp_build_cookie_session(cookie, proxy_dict=proxy_dict)

        for candidate in candidates:
            page_id = candidate.get("page_id", "")
            if not page_id or not re.match(r'^\d{10,16}$', page_id):
                continue
            live = False
            graph_error = ""
            try:
                graph_url = f"https://graph.facebook.com/{page_id}/picture?redirect=false"
                resp2 = session2.get(graph_url, headers=graph_headers, timeout=20)
                if resp2.status_code == 200:
                    json_data = resp2.json()
                    data_obj = json_data.get("data", {})
                    live = ("height" in data_obj) and ("width" in data_obj)
                else:
                    graph_error = f"Graph HTTP {resp2.status_code}"
            except Exception as e:
                graph_error = str(e)
            candidate["live"] = live
            candidate["graph_error"] = graph_error
            if live:
                live_candidates.append(candidate)

        latest_live = live_candidates[0] if live_candidates else None
        latest_candidate = candidates[0]
        return jsonify({
            "success": True,
            "fresh_login_applied": relogin_applied,
            "found_live": bool(latest_live),
            "latest_live": {
                "link_url": latest_live.get("link_url"),
                "raw_link": latest_live.get("raw_link"),
                "page_id": latest_live.get("page_id"),
                "live": True,
            } if latest_live else None,
            "latest_candidate": {
                "link_url": latest_candidate.get("link_url"),
                "raw_link": latest_candidate.get("raw_link"),
                "page_id": latest_candidate.get("page_id"),
                "live": bool(latest_candidate.get("live")),
                "graph_error": latest_candidate.get("graph_error", ""),
            },
        })
    except Exception as e:
        return jsonify({"success": False, "error": str(e)})


@app.route('/api/ahp/find-pending-link', methods=['POST'])
@admin_required
def ahp_find_pending_link():
    """
    Tìm link đầu tiên có status='pending' HOẶC reason='Không tìm thấy link trong comment'.
    Trả về link_url đã được normalize (chỉ còn post_id/comment_id).
    """
    data = request.json or {}
    auth = data.get('authorization', '')
    worker_id = data.get('worker_id', '')
    system = data.get('system', 'tf')

    if not auth or not worker_id:
        return jsonify({"success": False, "error": "Thiếu auth hoặc worker_id"})

    cfg = DUYET_SYSTEMS.get(system, DUYET_SYSTEMS["tf"])
    url = f"{cfg['api']}/api/v1/link"
    headers = {
        "Authorization": f"Bearer {auth}",
        "Origin": cfg["origin"],
        "Referer": cfg["referer"]
    }
    params = {"workerspam": worker_id, "page": 1, "limit": 10000}

    try:
        resp = requests.get(url, headers=headers, params=params, timeout=30)
        result = resp.json()
        data_result = result.get("data", {}) or result
        results = (
            data_result.get("results") or
            data_result.get("docs") or
            []
        )

        SR = "Tìm thấy domain trong comment trên Facebook."
        FR = "Không tìm thấy link trong comment trên Facebook."

        pending_reason = "Không tìm thấy link trong comment trên Facebook."

        preferred = None
        for r in results:
            status = str(r.get("status") or "").lower()
            reason = str(r.get("reason") or "")

            # Ưu tiên pending trước, rồi "Không tìm thấy"
            if status == "pending":
                preferred = r
                break
            if reason == pending_reason:
                if preferred is None:
                    preferred = r

        if not preferred:
            return jsonify({"success": False, "error": "Không tìm được link pending/notfound"})

        # Extract link_url
        raw_link = (
            preferred.get("link") or
            preferred.get("linkUrl") or
            preferred.get("link_url") or
            ""
        )

        # Normalize: rút comment_id hoặc post_id thành https://www.facebook.com/{id}
        link_url = ""
        raw = str(raw_link).strip()
        if raw:
            try:
                from urllib.parse import urlparse, parse_qs, urlunparse, urlencode
                parsed = urlparse(raw)
                qs = parse_qs(parsed.query)
                comment_id = qs.get('comment_id', [''])[0].strip()
                post_id = qs.get('id', [''])[0].strip()
                target_id = comment_id or post_id
                if target_id and re.fullmatch(r'\d+', target_id):
                    link_url = f"https://www.facebook.com/{target_id}"
                else:
                    path_match = re.search(r'/(\d{10,20})(?:/|$)', parsed.path)
                    if path_match:
                        link_url = f"https://www.facebook.com/{path_match.group(1)}"
                    elif parsed.path and re.fullmatch(r'\d+', parsed.path.lstrip('/')):
                        link_url = f"https://www.facebook.com/{parsed.path.lstrip('/')}"
            except Exception:
                pass

        if not link_url:
            return jsonify({"success": False, "error": "Không extract được link từ result"})

        return jsonify({
            "success": True,
            "link_url": link_url,
            "raw_link": raw_link,
            "status": preferred.get("status"),
            "reason": preferred.get("reason"),
        })
    except Exception as e:
        return jsonify({"success": False, "error": str(e)})


@app.route('/api/duyet-ahp-one', methods=['POST'])
@admin_required
def duyet_ahp_one_api():
    """
    Flow cho 1 nhiệm vụ:
      1. Tìm link pending/notfound đầu tiên từ worker_id
      2. Trích xuất UID từ link bằng cookie (từ ahp cookie cache)
      3. Hiện page (republish) bằng ahp_toggle_page
      4. Sleep 3s
      5. Gọi duyet-check-link để duyệt
    """
    data = request.json or {}
    worker_id = data.get('worker_id', '').strip()
    auth = data.get('authorization', '').strip()
    system = data.get('system', 'tf').strip()
    token = data.get('token', '').strip()
    cookies_val = data.get('cookies', '1').strip()

    if not worker_id or not auth:
        return jsonify({"success": False, "error": "Thiếu worker_id hoặc authorization"})

    # ── Bước 1: Tìm link pending/notfound ──────────────────────────────
    cfg = DUYET_SYSTEMS.get(system, DUYET_SYSTEMS["tf"])
    url = f"{cfg['api']}/api/v1/link"
    req_headers = {
        "Authorization": f"Bearer {auth}",
        "Origin": cfg["origin"],
        "Referer": cfg["referer"]
    }
    params = {"workerspam": worker_id, "page": 1, "limit": 10000}

    try:
        resp = requests.get(url, headers=req_headers, params=params, timeout=30)
        result = resp.json()
        data_result = result.get("data", {}) or result
        results = (
            data_result.get("results") or
            data_result.get("docs") or
            []
        )
    except Exception as e:
        return jsonify({"success": False, "error": f"Lỗi lấy results: {e}"})

    SR = "Tìm thấy domain trong comment trên Facebook."
    FR = "Không tìm thấy link trong comment trên Facebook."
    pending_reason = FR

    preferred = None
    for r in results:
        status = str(r.get("status") or "").lower()
        reason = str(r.get("reason") or "")
        if status == "pending":
            preferred = r
            break
        if reason == pending_reason:
            if preferred is None:
                preferred = r

    if not preferred:
        return jsonify({"success": False, "error": "Không tìm được link pending/notfound", "done": True})

    raw_link = (
        preferred.get("link") or
        preferred.get("linkUrl") or
        preferred.get("link_url") or
        ""
    )

    # Normalize: rút comment_id/post_id thành https://www.facebook.com/{id}
    link_url = ""
    raw = str(raw_link).strip()
    if raw:
        try:
            from urllib.parse import urlparse, parse_qs, urlunparse, urlencode
            parsed = urlparse(raw)
            qs = parse_qs(parsed.query)
            comment_id = qs.get('comment_id', [''])[0].strip()
            post_id = qs.get('id', [''])[0].strip()
            target_id = comment_id or post_id
            if target_id and re.fullmatch(r'\d+', target_id):
                link_url = f"https://www.facebook.com/{target_id}"
            else:
                path_match = re.search(r'/(\d{10,20})(?:/|$)', parsed.path)
                if path_match:
                    link_url = f"https://www.facebook.com/{path_match.group(1)}"
                elif parsed.path and re.fullmatch(r'\d+', parsed.path.lstrip('/')):
                    link_url = f"https://www.facebook.com/{parsed.path.lstrip('/')}"
        except Exception:
            pass

    if not link_url:
        return jsonify({"success": False, "error": f"Không extract được link từ result: {raw_link}"})

    # ── Bước 2: Lấy cookie từ ahp cache, thiếu thì tự login lại ──────
    cookie, login_err, relogin_applied = _ahp_get_cookie_or_relogin(reason="duyet_ahp_one_missing_cookie")
    if not cookie:
        return jsonify({"success": False, "error": f"Cookie die — login lại thất bại: {login_err}", "cookie_dead": True})

    # ── Bước 3: Trích xuất UID từ link bằng curl_cffi ─────────────────
    proxy_dict = _ahp_get_proxy()
    curl_headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/148.0.0.0 Safari/537.36",
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "en-US,en;q=0.5",
        "Referrer-Policy": "strict-origin-when-cross-origin",
        "DPR": "0.6666666666666",
        "sec-ch-prefers-color-scheme": "dark",
        "sec-ch-ua": '"Chromium";v="148", "Google Chrome";v="148", "Not/A)Brand";v="99"',
        "sec-ch-ua-full-version-list": '"Chromium";v="148.0.7778.168", "Google Chrome";v="148.0.7778.168", "Not/A)Brand";v="99.0.0.0"',
        "sec-ch-ua-mobile": "?0",
        "sec-ch-ua-model": '""',
        "sec-ch-ua-platform": '"Windows"',
        "sec-ch-ua-platform-version": '"19.0.0"',
        "upgrade-insecure-requests": "1",
        "viewport-width": "1343",
    }

    def _norm_url(raw_url):
        # Đồng bộ với ahp_normalize_link_url: comment_id -> https://www.facebook.com/{comment_id}
        return ahp_normalize_link_url(raw_url)

    def _extract_num_id(target_url):
        if not target_url:
            return None
        try:
            from urllib.parse import urlparse, parse_qs
            parsed = urlparse(target_url)
            qs = parse_qs(parsed.query)
            val = qs.get('id', [''])[0].strip()
            if val and re.fullmatch(r'\d+', val):
                return val
            val = qs.get('comment_id', [''])[0].strip()
            if val and re.fullmatch(r'\d+', val):
                return val
            m = re.search(r'/(\d+)(?:/|$)', parsed.path)
            if m:
                return m.group(1)
        except Exception:
            pass
        return None

    curl_session = ahp_build_curl_session(cookie, proxy_dict=proxy_dict)
    curl_session.headers.update(curl_headers)
    normalized_url = _norm_url(link_url)

    try:
        response = curl_session.get(normalized_url, allow_redirects=False, timeout=20)
    except Exception as e:
        err_str = str(e).lower()
        if 'timeout' in err_str or 'timed out' in err_str:
            return jsonify({"success": False, "error": "Timeout khi lấy page_id", "cookie_dead": False})
        return jsonify({"success": False, "error": str(e), "cookie_dead": False})

    redirect_url = response.headers.get('Location', '') or ''
    final_url = getattr(response, 'url', '') or normalized_url
    checkpoint_code = ahp_extract_checkpoint_code(
        redirect_url,
        final_url,
        response.text or '',
    )

    if checkpoint_code == "601051028565049":
        unlock_result = ahp_unlock_checkpoint_601(cookie, proxies=proxy_dict)
        if unlock_result.get("success"):
            cookie = str(unlock_result.get("cookie") or cookie).strip()
            curl_session = ahp_build_curl_session(cookie, proxy_dict=proxy_dict)
            curl_session.headers.update(curl_headers)
            time.sleep(1)
            response = curl_session.get(normalized_url, allow_redirects=False, timeout=20)
            redirect_url = response.headers.get('Location', '') or ''
            final_url = getattr(response, 'url', '') or normalized_url
            checkpoint_code = ahp_extract_checkpoint_code(
                redirect_url,
                final_url,
                response.text or '',
            )
        else:
            return jsonify({
                "success": False,
                "error": (
                    "Cookie bị checkpoint 601051028565049; "
                    f"core/unlock_dismiss.py chưa xử lý được ({unlock_result.get('status', 'unknown')})"
                ),
                "cookie_dead": bool(unlock_result.get("cookie_dead")),
                "checkpoint_code": checkpoint_code,
                "page_id": None,
            })

    for candidate in (redirect_url, final_url):
        candidate_lower = candidate.lower()
        if '/checkpoint/' in candidate_lower:
            return jsonify({
                "success": False,
                "error": f"Cookie bị checkpoint {checkpoint_code or 'unknown'}",
                "cookie_dead": False,
                "checkpoint_code": checkpoint_code,
                "page_id": None,
            })
        if '/login/' in candidate_lower or 'login.php' in candidate_lower:
            return jsonify({
                "success": False,
                "error": f"Cookie die — redirect về {candidate[:150]}",
                "cookie_dead": True,
                "page_id": None,
            })

    page_id = None
    photo_html_checked = False

    if redirect_url:
        if '/photo/' in redirect_url:
            photo_html_checked = True
            try:
                response2 = curl_session.get(redirect_url, allow_redirects=False, timeout=20)
                html = response2.text or ''
                owner_match = re.search(r'"owner"\s*:\s*\{[^}]*"id"\s*:\s*"(\d+)"', html)
                if owner_match:
                    page_id = owner_match.group(1)
            except Exception:
                pass
        if not page_id:
            page_id = _extract_num_id(redirect_url)

    if not page_id:
        page_id = _extract_num_id(final_url)
    if not page_id:
        page_id = _extract_num_id(normalized_url)

    if not page_id:
        return jsonify({
            "success": False,
            "error": f"Không trích được page_id từ Location='{redirect_url[:150]}' hoặc URL='{final_url[:150]}'",
            "page_id": None,
            "link_url": link_url,
        })

    # ── Bước 4: Hiện page (republish) ────────────────────────────────
    republish_result = ahp_toggle_page(cookie, page_id, 'republish', proxies=proxy_dict, source='duyet-backend-api')
    if not republish_result.get("success") and republish_result.get("cookie_dead") and not relogin_applied:
        fresh_cookie, fresh_err = _ahp_fresh_login(stale_cookie=cookie, reason="duyet_ahp_one_toggle_cookie_dead")
        if fresh_cookie:
            relogin_applied = True
            cookie = fresh_cookie
            time.sleep(1)
            republish_result = ahp_toggle_page(cookie, page_id, 'republish', proxies=proxy_dict, source='duyet-backend-api-relogin')
        else:
            republish_result["fresh_login_failed"] = True
            republish_result["fresh_login_error"] = fresh_err or "không rõ"
    if not republish_result.get("success"):
        return jsonify({
            "success": False,
            "error": f"Lỗi hiện page: {republish_result.get('error')}",
            "page_id": page_id,
            "link_url": link_url,
            "fresh_login_applied": relogin_applied,
            "fresh_login_error": republish_result.get("fresh_login_error", ""),
        })

    # ── Bước 5: Sleep 3s ─────────────────────────────────────────────
    import time as _time
    _time.sleep(3)

    # ── Bước 5.5: Check link lấy được UID Page thì mới duyệt ─────────
    uid_check = _duyet_check_mission_uid_before_approve(
        auth,
        worker_id,
        system=system,
        link_url=link_url,
    )
    if not uid_check.get("ok"):
        return jsonify({
            "success": False,
            "uid_check_failed": True,
            "error": uid_check.get("error") or "Không lấy được UID Page từ link Facebook",
            "page_id": page_id,
            "link_url": uid_check.get("link_url") or link_url,
        })

    # ── Bước 6: Duyệt link ──────────────────────────────────────────
    if token:
        token = ''.join(c for c in token if c.isalnum() or c in 'ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789_-')
    if cookies_val:
        cookies_val = ''.join(c for c in cookies_val if c.isalnum() or c in '=_;-')

    if token and token != '1':
        if not _duyet_try_lease_global_token(token, worker_id):
            return jsonify({
                "success": False,
                "status": 0,
                "retryable": True,
                "error": "Token đang được dùng cho nhiệm vụ khác",
                "message": "Token đang được dùng cho nhiệm vụ khác",
                "page_id": page_id,
                "link_url": link_url,
            })

    duyet_url = f"https://api.traffic90.com/api/v1/worker-spam/check-link/{worker_id}"
    duyet_origin = "https://traffic90.com"
    duyet_referer = "https://traffic90.com/"

    duyet_headers = {
        "Authorization": f"Bearer {auth}",
        "Origin": duyet_origin,
        "Referer": duyet_referer,
        "Content-Type": "application/json",
        "Accept": "application/json, text/plain, */*"
    }

    try:
        duyet_resp = requests.post(
            duyet_url,
            json={"token": token, "cookies": cookies_val},
            headers=duyet_headers,
            timeout=30
        )
        duyet_result = duyet_resp.json()
    except Exception as e:
        if token and token != '1':
            _duyet_release_global_token(token, worker_id)
        return jsonify({
            "success": False,
            "error": f"Lỗi duyệt link: {e}",
            "page_id": page_id,
            "link_url": link_url,
        })

    duyet_status = duyet_result.get("status")
    duyet_msg = duyet_result.get("message") or duyet_result.get("error") or ""
    if duyet_status != 1 and token and token != '1':
        _duyet_release_global_token(token, worker_id)

    return jsonify({
        "success": True,
        "page_id": uid_check.get("uid_page") or page_id,
        "uid_page": uid_check.get("uid_page") or page_id,
        "link_url": uid_check.get("link_url") or link_url,
        "worker_id": worker_id,
        "republish_ok": True,
        "fresh_login_applied": relogin_applied,
        "duyet_status": duyet_status,
        "duyet_message": duyet_msg,
        "duyet_data": duyet_result,
    })


def _duyet_try_lease_global_token(token, worker_id, job_id="", ttl_sec=180):
    """Đảm bảo 1 token chỉ duyệt cho đúng 1 worker_id tại cùng 1 thời điểm."""
    tok = ''.join(c for c in str(token or '') if c.isalnum() or c in '_-')
    wid = str(worker_id or "").strip()
    jid = str(job_id or "").strip()
    if not tok or tok == '1' or not wid:
        return True
    now = time.time()
    with DUYET_SERVER_JOBS_LOCK:
        # Dọn các lease hết hạn hoặc thuộc về cùng worker_id (nếu worker_id đổi sang token khác)
        stale_keys = []
        for k, meta in list(DUYET_SERVER_GLOBAL_LEASED_TOKENS.items()):
            if not isinstance(meta, dict):
                stale_keys.append(k)
                continue
            ts = float(meta.get("ts") or 0)
            m_jid = str(meta.get("job_id") or "")
            m_wid = str(meta.get("worker_id") or "")
            if m_jid:
                job_obj = DUYET_SERVER_JOBS.get(m_jid)
                if not job_obj or job_obj.get("status") in ("completed", "stopped", "error"):
                    stale_keys.append(k)
                    continue
            elif ts and (now - ts > ttl_sec):
                stale_keys.append(k)
                continue
            if k != tok and not m_jid and m_wid == wid and not meta.get("releasing"):
                stale_keys.append(k)
        for k in stale_keys:
            DUYET_SERVER_GLOBAL_LEASED_TOKENS.pop(k, None)

        existing = DUYET_SERVER_GLOBAL_LEASED_TOKENS.get(tok)
        if existing:
            ex_wid = str(existing.get("worker_id") or "")
            ex_releasing = bool(existing.get("releasing"))
            ex_ts = float(existing.get("ts") or 0)
            if ex_releasing and (now - ex_ts <= 35):
                return False
            if ex_wid and ex_wid != wid:
                return False
        DUYET_SERVER_GLOBAL_LEASED_TOKENS[tok] = {
            "job_id": jid,
            "worker_id": wid,
            "releasing": False,
            "ts": now,
        }
        return True


def _duyet_release_global_token(token, worker_id=""):
    tok = ''.join(c for c in str(token or '') if c.isalnum() or c in '_-')
    wid = str(worker_id or "").strip()
    if not tok or tok == '1':
        return
    with DUYET_SERVER_JOBS_LOCK:
        cur = DUYET_SERVER_GLOBAL_LEASED_TOKENS.get(tok)
        if not cur:
            return
        if not cur.get("job_id") or not wid or str(cur.get("worker_id") or "") in ("", wid):
            DUYET_SERVER_GLOBAL_LEASED_TOKENS.pop(tok, None)


def _duyet_build_check_link_request(auth, worker_id, token, cookies, system):
    if token:
        token = ''.join(c for c in token if c.isalnum() or c in 'ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789_-')
    if cookies:
        cookies = ''.join(c for c in cookies if c.isalnum() or c in '=_;-')

    url = f"https://api.traffic90.com/api/v1/worker-spam/check-link/{worker_id}"
    origin = "https://traffic90.com"
    referer = "https://traffic90.com/"

    headers = {
        "Authorization": f"Bearer {auth}",
        "Origin": origin,
        "Referer": referer,
        "Content-Type": "application/json",
        "Accept": "application/json, text/plain, */*"
    }
    body = {"token": token, "cookies": cookies}
    return url, headers, body


def _duyet_retry_check_link_later(seconds_remaining, auth, worker_id, token, cookies, system):
    def runner():
        clean_tok = ''.join(c for c in str(token or '') if c.isalnum() or c in '_-')
        leased_here = False
        try:
            print(f"[DUYET-CHECK-LINK-RETRY] Waiting {seconds_remaining}s for worker_id={worker_id}")
            time.sleep(seconds_remaining)
            uid_check = _duyet_check_mission_uid_before_approve(auth, worker_id, system=system)
            if not uid_check.get("ok"):
                print(f"[DUYET-CHECK-LINK-RETRY] Skip worker_id={worker_id} because UID Page check failed: {uid_check.get('error')}")
                return
            if clean_tok and clean_tok != '1':
                if not _duyet_try_lease_global_token(clean_tok, worker_id):
                    print(f"[DUYET-CHECK-LINK-RETRY] Skip worker_id={worker_id} because token is in use by another mission")
                    return
                leased_here = True
                check = _duyet_server_check_token(auth, clean_tok, cookies or '1', system)
                if not check.get("alive"):
                    print(f"[DUYET-CHECK-LINK-RETRY] Skip worker_id={worker_id} because token is no longer alive")
                    return
            url, headers, body = _duyet_build_check_link_request(auth, worker_id, token, cookies, system)
            resp = requests.post(url, json=body, headers=headers, timeout=30)
            print(f"[DUYET-CHECK-LINK-RETRY] worker_id={worker_id} status={resp.status_code} body={resp.text[:2000]}")
        except Exception as e:
            print(f"[DUYET-CHECK-LINK-RETRY] worker_id={worker_id} error={e}")
        finally:
            if leased_here and clean_tok and clean_tok != '1':
                _duyet_release_global_token(clean_tok, worker_id)

    threading.Thread(target=runner, daemon=True).start()


@app.route('/api/duyet-check-link', methods=['POST'])
@admin_required
def duyet_check_link_api():
    """API gửi duyệt link"""
    data = request.json or {}
    auth = data.get('authorization')
    worker_id = data.get('link_id')
    token = data.get('token')
    cookies = data.get('cookies', '1')
    system = data.get('system', 'tf')
    prechecked_uid_page = str(data.get('prechecked_uid_page') or '').strip()
    checked_link_url = str(data.get('link_url') or '').strip()

    print(f"[DUYET-CHECK-LINK] Received: system={system}, worker_id={worker_id}, token={token[:20] if token else None}...")

    if not auth or not worker_id:
        return jsonify({"error": "Thiếu auth hoặc worker_id", "status": 0})

    # Trước khi gửi đi duyệt, kiểm tra xem link comment Facebook có lấy được UID Page hay không
    resolved_uid_page = prechecked_uid_page if (prechecked_uid_page and prechecked_uid_page != "0" and prechecked_uid_page.isdigit()) else ""
    if not resolved_uid_page:
        uid_check = _duyet_check_mission_uid_before_approve(
            auth,
            worker_id,
            system=system,
            link_url=checked_link_url,
        )
        if not uid_check.get("ok"):
            err_msg = uid_check.get("error") or "Không lấy được UID Page từ link Facebook"
            print(f"[DUYET-CHECK-LINK] Pre-approve UID Page check FAILED for worker_id={worker_id}: {err_msg}")
            return jsonify({
                "success": False,
                "status": 0,
                "uid_check_failed": True,
                "link_url": uid_check.get("link_url") or checked_link_url,
                "error": err_msg,
                "message": err_msg,
            })
        resolved_uid_page = str(uid_check.get("uid_page") or "").strip()
        checked_link_url = str(uid_check.get("link_url") or checked_link_url).strip()
        print(f"[DUYET-CHECK-LINK] Pre-approve UID Page check OK for worker_id={worker_id}: link={checked_link_url} -> UID Page={resolved_uid_page}")

    url, headers, body = _duyet_build_check_link_request(auth, worker_id, token, cookies, system)
    clean_tok = body.get("token") or ""
    if clean_tok and clean_tok != '1':
        if not _duyet_try_lease_global_token(clean_tok, worker_id):
            print(f"[DUYET-CHECK-LINK] Token {clean_tok[:12]}... is locked by another worker_id, rejecting for {worker_id}")
            return jsonify({
                "success": False,
                "status": 0,
                "retryable": True,
                "error": "Token đang được dùng cho nhiệm vụ khác",
                "message": "Token đang được dùng cho nhiệm vụ khác",
            })

    print(f"[DUYET-CHECK-LINK] Calling: {url}")
    print(f"[DUYET-CHECK-LINK] Headers: {headers}")
    print(f"[DUYET-CHECK-LINK] Body: {body}")

    try:
        resp = requests.post(url, json=body, headers=headers, timeout=30)
        print(f"[DUYET-CHECK-LINK] Response status: {resp.status_code}")
        print(f"[DUYET-CHECK-LINK] Response body: {resp.text[:2000]}")
        result = resp.json()
        
        if result.get("status") == 1:
            print(f"[DUYET-CHECK-LINK] SUCCESS! Full response: {result}")
            return jsonify({
                "success": True,
                "status": 1,
                "message": "Duyệt thành công",
                "uid_page": resolved_uid_page,
                "checked_link": checked_link_url,
                "data": result,
            })
        print(f"[DUYET-CHECK-LINK] FAILED! Full response: {result}")
        msg = result.get("message") or result.get("error") or "Lỗi không xác định"
        msg_text = str(msg)
        print(f"[DUYET-CHECK-LINK] Raw message: '{msg_text}'")
        is_not_ready_12h = bool(re.search(r"12\s*(ti[eế]ng|h|gi[oờ])", msg_text, re.IGNORECASE))
        is_already_done = bool(re.search(r"tính tiền|đã duyệt|đã hoàn|completed|already", msg_text, re.IGNORECASE))
        if clean_tok and clean_tok != '1':
            _duyet_release_global_token(clean_tok, worker_id)
        
        # In log tất cả keys của result để debug
        print(f"[DUYET-CHECK-LINK] All keys in response: {list(result.keys())}")
        
        # Trích xuất thời gian còn lại từ message và tính ra giây
        # Các format: "Còn 05:30 nữa", "còn 2 tiếng", "còn 30 phút", "Còn 1 giờ 30 phút nữa", "00h08m", "11h52m"
        seconds_remaining = 0
        time_match = re.search(r"[Cc]òn\s+(\d{1,2}:\d{2}(?::\d{2})?)\s*nữa?", msg_text)
        if time_match:
            # Format HH:MM hoặc HH:MM:SS
            parts = time_match.group(1).split(':')
            if len(parts) == 2:
                seconds_remaining = int(parts[0]) * 3600 + int(parts[1]) * 60
            elif len(parts) == 3:
                seconds_remaining = int(parts[0]) * 3600 + int(parts[1]) * 60 + int(parts[2])
        else:
            # Format "XhYm" hoặc "Xh Ym" — ví dụ: "00h08m", "11h52m"
            # Không bắt prefix "Còn" vì message có thể là "00h08m" thuần túy
            hm_match = re.search(r"(\d+)h\s*(\d+)m", msg_text)
            if hm_match:
                seconds_remaining = int(hm_match.group(1)) * 3600 + int(hm_match.group(2)) * 60
                print(f"[DUYET-CHECK-LINK] Parsed XhYm: {hm_match.group(1)}h{hm_match.group(2)}m = {seconds_remaining}s")
            else:
                # Format "còn X tiếng" hoặc "còn X phút"
                tieng_match = re.search(r"[Cc]òn\s+(\d+)\s*ti[eế]ng", msg_text)
                phut_match = re.search(r"[Cc]òn\s+(\d+)\s*ph[uú]t", msg_text)
                gio_match = re.search(r"[Cc]òn\s+(\d+)\s*gi[oờ]", msg_text)
                if tieng_match:
                    seconds_remaining += int(tieng_match.group(1)) * 3600
                if gio_match:
                    seconds_remaining += int(gio_match.group(1)) * 3600
                if phut_match:
                    seconds_remaining += int(phut_match.group(1)) * 60
        
        # Thử lấy time từ các field khác trong response
        for key in ['remaining_seconds', 'time_remaining', 'time_check', 'remaining_time', 'time', 'cooldown', 'wait_time', 'time_wait', 'next_check']:
            tr = result.get(key)
            if tr is not None:
                print(f"[DUYET-CHECK-LINK] Found '{key}' = {tr}")
                if isinstance(tr, (int, float)) and float(tr) > 0:
                    seconds_remaining = int(float(tr))
                    print(f"[DUYET-CHECK-LINK] Using raw numeric: {seconds_remaining}s")
                    break
                elif isinstance(tr, str):
                    # Thử parse string
                    clock_match = re.search(r'^(\d{1,2}):(\d{2})(?::(\d{2}))?$', tr.strip())
                    if clock_match:
                        seconds_remaining = int(clock_match.group(1)) * 3600 + int(clock_match.group(2)) * 60 + int(clock_match.group(3) or 0)
                        print(f"[DUYET-CHECK-LINK] Parsed clock string '{tr}' → {seconds_remaining}s")
                        break
                    m = re.search(r'(\d+)', tr)
                    if m:
                        val = int(m.group(1))
                        # Xác định đơn vị
                        if any(u in tr.lower() for u in ['hour', 'tiếng', 'giờ', 'h']):
                            seconds_remaining = val * 3600
                        elif any(u in tr.lower() for u in ['min', 'phút', 'm']):
                            seconds_remaining = val * 60
                        else:
                            seconds_remaining = val
                        print(f"[DUYET-CHECK-LINK] Parsed string '{tr}' → {seconds_remaining}s")
                        break
        
        print(f"[DUYET-CHECK-LINK] Final seconds_remaining: {seconds_remaining}")
        scheduled_retry = False
        if is_not_ready_12h and seconds_remaining > 0:
            _duyet_retry_check_link_later(seconds_remaining, auth, worker_id, body.get('token'), body.get('cookies'), system)
            scheduled_retry = True

        # Khi không parse được thời gian cụ thể, để frontend tính từ Time của dòng hiện tại.
        return jsonify({
            "error": msg_text,
            "message": msg_text,
            "status": 0,
            "token_dead": duyet_is_real_dead_token_error(msg_text),
            "not_ready_12h": is_not_ready_12h,
            "seconds_remaining": seconds_remaining,
            "scheduled_retry": scheduled_retry,
            "uid_page": resolved_uid_page,
            "checked_link": checked_link_url,
            "data": result
        })
    except Exception as e:
        if clean_tok and clean_tok != '1':
            _duyet_release_global_token(clean_tok, worker_id)
        print(f"[DUYET-CHECK-LINK] Error: {e}")
        return jsonify({"error": str(e), "message": str(e), "status": 0, "not_ready_12h": False})


# ================== DUYỆT AUTO SERVER JOB ==================
# Job này không dùng AHP và không xử lý chế độ token=1. Browser chỉ gửi
# cấu hình một lần; vòng lặp duyệt/chờ kết quả chạy trong tiến trình Flask.
DUYET_SERVER_JOBS = {}
DUYET_SERVER_JOBS_LOCK = threading.Lock()
DUYET_SERVER_JOB_MAX_LOGS = 800
DUYET_SERVER_GLOBAL_LEASED_TOKENS = {}


def _duyet_server_job_log(job_id, message, log_type="info"):
    with DUYET_SERVER_JOBS_LOCK:
        job = DUYET_SERVER_JOBS.get(str(job_id))
        if not job:
            return
        job.setdefault("logs", []).append({
            "time": time.time(),
            "message": str(message),
            "type": str(log_type or "info"),
        })
        job["logs"] = job["logs"][-DUYET_SERVER_JOB_MAX_LOGS:]


def _duyet_server_job_snapshot(job):
    if not isinstance(job, dict):
        return {}
    leased_raw = job.get("leased_tokens")
    if isinstance(leased_raw, dict):
        leased_keys = list(leased_raw.keys())
    elif isinstance(leased_raw, (set, list, tuple)):
        leased_keys = list(leased_raw)
    else:
        leased_keys = []
    avail_tokens = [str(t.get("token") or "") for t in (job.get("tokens") or []) if isinstance(t, dict) and t.get("token")]
    dead_tokens = list(job.get("dead_tokens") or set())
    return {
        "id": job.get("id"),
        "status": job.get("status", "queued"),
        "stop": bool(job.get("stop")),
        "total": int(job.get("total", 0) or 0),
        "completed": int(job.get("completed", 0) or 0),
        "current": job.get("current", ""),
        "started_at": job.get("started_at"),
        "finished_at": job.get("finished_at"),
        "logs": list(job.get("logs") or [])[-DUYET_SERVER_JOB_MAX_LOGS:],
        "token_count": len(avail_tokens) + len(leased_keys),
        "available_token_count": len(avail_tokens),
        "available_tokens": avail_tokens,
        "leased_count": len(leased_keys),
        "leased_tokens": leased_keys,
        "dead_tokens": dead_tokens,
        "token_switches": int(job.get("token_switches", 0) or 0),
        "error": job.get("error", ""),
    }


def _duyet_server_acquire_exclusive_token(job_id, worker_id=""):
    """Lấy độc quyền 1 token từ hàng chờ (pop khỏi chỗ lấy): check hiệu lực, sống thì dùng cho worker_id, hết hiệu lực thì xóa."""
    deadline = time.time() + 180
    while time.time() < deadline and not _duyet_server_job_stopped(job_id):
        candidate = None
        auth = ""
        system = "tf"
        has_any_in_flight = False
        with DUYET_SERVER_JOBS_LOCK:
            job = DUYET_SERVER_JOBS.get(str(job_id))
            if not job:
                return None
            auth = job.get("authorization", "")
            system = job.get("system", "tf")
            leased = job.get("leased_tokens")
            if not isinstance(leased, dict):
                leased = {str(k): {"worker_id": "", "cookies": "1"} for k in (leased or [])}
                job["leased_tokens"] = leased
            dead_set = set(job.get("dead_tokens") or set())
            job["dead_tokens"] = dead_set
            tokens = list(job.get("tokens") or [])
            pick_idx = -1
            for idx, item in enumerate(tokens):
                tok = str(item.get("token") or "").strip()
                if not tok or tok in dead_set:
                    continue
                if tok in leased or tok in DUYET_SERVER_GLOBAL_LEASED_TOKENS:
                    continue
                pick_idx = idx
                break
            if pick_idx >= 0:
                candidate = tokens.pop(pick_idx)
                job["tokens"] = tokens
                tok = str(candidate.get("token") or "").strip()
                cookies = str(candidate.get("cookies") or "1")
                now_ts = time.time()
                leased[tok] = {"worker_id": str(worker_id or ""), "cookies": cookies, "releasing": False, "ts": now_ts}
                DUYET_SERVER_GLOBAL_LEASED_TOKENS[tok] = {
                    "job_id": str(job_id),
                    "worker_id": str(worker_id or ""),
                    "releasing": False,
                    "ts": now_ts,
                }
            else:
                has_any_in_flight = bool(leased) or bool(DUYET_SERVER_GLOBAL_LEASED_TOKENS)

        if not candidate:
            if has_any_in_flight:
                deadline = max(deadline, time.time() + 60)
                time.sleep(1)
                continue
            return None

        tok = str(candidate.get("token") or "").strip()
        cookies = str(candidate.get("cookies") or "1")
        check = _duyet_server_check_token(auth, tok, cookies, system)
        if check.get("alive"):
            return candidate

        with DUYET_SERVER_JOBS_LOCK:
            job2 = DUYET_SERVER_JOBS.get(str(job_id))
            DUYET_SERVER_GLOBAL_LEASED_TOKENS.pop(tok, None)
            if job2:
                leased2 = job2.get("leased_tokens")
                if isinstance(leased2, dict):
                    leased2.pop(tok, None)
                if check.get("temporary"):
                    # Lỗi mạng/tạm thời: trả lại cuối hàng chờ để thử lại sau
                    if not any(str(t.get("token") or "") == tok for t in (job2.get("tokens") or [])):
                        job2.setdefault("tokens", []).append({"token": tok, "cookies": cookies})
                else:
                    # Hết hiệu lực -> xóa vĩnh viễn khỏi chỗ lấy
                    dead2 = set(job2.get("dead_tokens") or set())
                    dead2.add(tok)
                    job2["dead_tokens"] = dead2
                    job2["tokens"] = [t for t in (job2.get("tokens") or []) if str(t.get("token") or "") != tok]
                    job2["token_count"] = len(job2.get("tokens") or []) + len(job2.get("leased_tokens") or {})
        if check.get("temporary"):
            _duyet_server_job_log(job_id, f"Token ...{tok[-6:]} lỗi tạm thời khi lấy ({check.get('message', '')}), trả về cuối hàng chờ", "warning")
            time.sleep(0.5)
        else:
            _duyet_server_job_log(job_id, f"Token ...{tok[-6:]} hết hiệu lực ({check.get('message', '')}), đã xóa khỏi kho", "warning")
    return None


def _duyet_server_release_token(job_id, token_str, return_to_queue=True, worker_id=""):
    """Nhả token sau khi xong nhiệm vụ: giữ khóa trong lúc check hiệu lực, sống thì trả lại vào kho, hết hiệu lực thì xóa."""
    tok = str(token_str or "").strip()
    if not tok:
        return
    cookies = "1"
    auth = ""
    system = "tf"
    with DUYET_SERVER_JOBS_LOCK:
        job = DUYET_SERVER_JOBS.get(str(job_id))
        if not job:
            DUYET_SERVER_GLOBAL_LEASED_TOKENS.pop(tok, None)
            return
        leased = job.get("leased_tokens")
        if isinstance(leased, set):
            leased = {str(k): {"worker_id": "", "cookies": "1"} for k in leased}
            job["leased_tokens"] = leased
        elif not isinstance(leased, dict):
            leased = {}
            job["leased_tokens"] = leased
        meta = leased.get(tok) or {}
        cookies = str(meta.get("cookies") or "1")
        existing_item = next((t for t in (job.get("tokens") or []) if str(t.get("token") or "") == tok), None)
        if existing_item and cookies == "1":
            cookies = str(existing_item.get("cookies") or "1")
        job["tokens"] = [t for t in (job.get("tokens") or []) if str(t.get("token") or "") != tok]
        if not return_to_queue:
            leased.pop(tok, None)
            DUYET_SERVER_GLOBAL_LEASED_TOKENS.pop(tok, None)
            dead_set = set(job.get("dead_tokens") or set())
            dead_set.add(tok)
            job["dead_tokens"] = dead_set
            job["token_count"] = len(job.get("tokens") or []) + len(leased)
            return
        # Đánh dấu đang kiểm tra trước khi nhả để không luồng/nhiệm vụ nào khác lấy trong lúc chờ check
        now_ts = time.time()
        leased[tok] = {
            "worker_id": str(worker_id or meta.get("worker_id") or ""),
            "cookies": cookies,
            "releasing": True,
            "ts": now_ts,
        }
        DUYET_SERVER_GLOBAL_LEASED_TOKENS[tok] = {
            "job_id": str(job_id),
            "worker_id": str(worker_id or meta.get("worker_id") or ""),
            "releasing": True,
            "ts": now_ts,
        }
        auth = job.get("authorization", "")
        system = job.get("system", "tf")

    check = _duyet_server_check_token(auth, tok, cookies, system)
    with DUYET_SERVER_JOBS_LOCK:
        DUYET_SERVER_GLOBAL_LEASED_TOKENS.pop(tok, None)
        job = DUYET_SERVER_JOBS.get(str(job_id))
        if not job:
            return
        leased_now = job.get("leased_tokens")
        if isinstance(leased_now, dict):
            leased_now.pop(tok, None)
        else:
            leased_now = {}
            job["leased_tokens"] = leased_now
        dead_set = set(job.get("dead_tokens") or set())
        if check.get("alive") or check.get("temporary"):
            if tok not in dead_set and tok not in leased_now and tok not in DUYET_SERVER_GLOBAL_LEASED_TOKENS:
                if not any(str(t.get("token") or "") == tok for t in (job.get("tokens") or [])):
                    job.setdefault("tokens", []).append({"token": tok, "cookies": cookies})
            job["token_count"] = len(job.get("tokens") or []) + len(leased_now)
            if check.get("alive"):
                _duyet_server_job_log(job_id, f"Token ...{tok[-6:]} còn hiệu lực, đã trả lại vào kho token", "info")
            else:
                _duyet_server_job_log(job_id, f"Token ...{tok[-6:]} lỗi mạng tạm thời khi nhả, giữ lại trong kho", "warning")
        else:
            dead_set.add(tok)
            job["dead_tokens"] = dead_set
            job["tokens"] = [t for t in (job.get("tokens") or []) if str(t.get("token") or "") != tok]
            job["token_count"] = len(job.get("tokens") or []) + len(leased_now)
            _duyet_server_job_log(job_id, f"Token ...{tok[-6:]} hết hiệu lực khi nhả, đã xóa khỏi kho", "warning")



def _duyet_server_job_stopped(job_id):
    with DUYET_SERVER_JOBS_LOCK:
        job = DUYET_SERVER_JOBS.get(str(job_id))
        return not job or bool(job.get("stop"))


def _duyet_server_sleep(job_id, seconds):
    end = time.time() + max(0, float(seconds or 0))
    while time.time() < end:
        if _duyet_server_job_stopped(job_id):
            return False
        time.sleep(min(1, max(0, end - time.time())))
    return True


def _duyet_server_extract_counts(payload):
    data = payload if isinstance(payload, dict) else {}
    if isinstance(data.get("data"), dict):
        data = data["data"]
    return (
        int(data.get("success_count", data.get("success", 0)) or 0),
        int(data.get("total", 0) or 0),
    )


def _duyet_server_get_results(auth, worker_id, system):
    cfg = DUYET_SYSTEMS.get(system, DUYET_SYSTEMS["tf"])
    try:
        response = requests.get(
            f"{cfg['api']}/api/v1/link",
            headers={
                "Authorization": f"Bearer {auth}",
                "Origin": cfg["origin"],
                "Referer": cfg["referer"],
            },
            params={"workerspam": worker_id, "page": 1, "limit": 10000},
            timeout=30,
        )
        payload = response.json()
        if payload.get("status") != 1:
            return {"success": False, "error": payload.get("message", "Không lấy được kết quả")}
        success, total = _duyet_server_extract_counts(payload)
        return {"success": True, "success_count": success, "total": total, "data": payload}
    except Exception as exc:
        return {"success": False, "error": str(exc)}


def _duyet_server_check_token(auth, token, cookies, system):
    res = _duyet_check_token_cookies_internal(auth, token, cookies, system)
    if "message" not in res:
        res["message"] = str(res.get("error") or "")
    return res


def _duyet_server_approve(auth, worker_id, token, cookies, system="tf"):
    url, headers, body = _duyet_build_check_link_request(auth, worker_id, token, cookies, system)
    try:
        response = requests.post(url, json=body, headers=headers, timeout=30)
        payload = response.json()
        message = str(payload.get("message") or payload.get("error") or "")
        return {
            "ok": payload.get("status") == 1,
            "status": payload.get("status"),
            "message": message,
            "not_ready_12h": bool(re.search(r"12\s*(ti[eế]ng|h|gi[oờ])", message, re.IGNORECASE)),
            "already_done": bool(re.search(r"tính tiền|đã duyệt|đã hoàn|completed|already", message, re.IGNORECASE)),
            "temporary": bool(re.search(r"rate limit|too many|timeout|tạm thời|đang được dùng", message, re.IGNORECASE)),
            "data": payload,
        }
    except Exception as exc:
        return {"ok": False, "message": str(exc), "temporary": True}


def _duyet_server_run_worker(job_id, mission):
    worker_id = str(mission.get("id") or "").strip()
    if not worker_id:
        return
    attempts = 0
    max_attempts = 3
    current_token_item = None
    try:
        while attempts < max_attempts and not _duyet_server_job_stopped(job_id):
            attempts += 1
            with DUYET_SERVER_JOBS_LOCK:
                job = DUYET_SERVER_JOBS.get(str(job_id))
                if not job:
                    return
                auth = job["authorization"]
                system = job["system"]
                interval = job["result_interval"]
                start_delay = job["result_start_delay"]
                max_switches = job["token_switch_limit"]
                token_switches = int(job.get("token_switches", 0) or 0)
                if not current_token_item and not (job.get("tokens") or []) and not (job.get("leased_tokens") or {}):
                    _duyet_server_job_log(job_id, f"{worker_id} - Hết token, dừng job", "error")
                    return

            with DUYET_SERVER_JOBS_LOCK:
                job = DUYET_SERVER_JOBS.get(str(job_id))
                if job:
                    job["current"] = worker_id
            baseline = _duyet_server_get_results(auth, worker_id, system)
            baseline_ok = int(baseline.get("success_count", 0) or 0)
            baseline_payload = baseline.get("data") if isinstance(baseline, dict) else {}
            baseline_data = (baseline_payload.get("data") or baseline_payload) if isinstance(baseline_payload, dict) else {}
            baseline_results = (
                (baseline_data.get("results") or baseline_data.get("docs") or [])
                if isinstance(baseline_data, dict)
                else []
            )
            uid_check = _duyet_check_mission_uid_before_approve(
                auth,
                worker_id,
                system=system,
                results_list=baseline_results,
            )
            if not uid_check.get("ok"):
                _duyet_server_job_log(
                    job_id,
                    f"{worker_id} - Không gửi duyệt: {uid_check.get('error') or 'Không lấy được UID Page từ link'}",
                    "warning",
                )
                with DUYET_SERVER_JOBS_LOCK:
                    job = DUYET_SERVER_JOBS.get(str(job_id))
                    if job:
                        job["completed"] = int(job.get("completed", 0) or 0) + 1
                return
            _duyet_server_job_log(
                job_id,
                f"{worker_id} - Link {uid_check.get('link_url', '')} → UID Page: {uid_check.get('uid_page', '')}",
                "info",
            )
            if not current_token_item:
                current_token_item = _duyet_server_acquire_exclusive_token(job_id, worker_id=worker_id)
            if not current_token_item:
                _duyet_server_job_log(job_id, f"{worker_id} - Không có token trống còn hiệu lực để duyệt", "error")
                return

            tok_val = str(current_token_item.get("token") or "")
            tok_cookies = current_token_item.get("cookies", "1")
            approve = _duyet_server_approve(auth, worker_id, tok_val, tok_cookies, system)
            if approve.get("not_ready_12h") or approve.get("already_done"):
                label = "Chưa đủ 12 giờ" if approve.get("not_ready_12h") else "Nhiệm vụ đã hoàn thành/tính tiền"
                _duyet_server_job_log(job_id, f"{worker_id} - {label}: {approve.get('message', '')}", "warning")
                with DUYET_SERVER_JOBS_LOCK:
                    job = DUYET_SERVER_JOBS.get(str(job_id))
                    if job:
                        job["completed"] = int(job.get("completed", 0) or 0) + 1
                _duyet_server_release_token(job_id, tok_val, return_to_queue=True, worker_id=worker_id)
                current_token_item = None
                return
            if not approve.get("ok"):
                _duyet_server_job_log(job_id, f"{worker_id} - Duyệt lỗi ({approve.get('message', '')}), kiểm tra lại hiệu lực token ...{tok_val[-6:]}", "warning")
                check = _duyet_server_check_token(auth, tok_val, tok_cookies, system)
                if check.get("alive") or check.get("temporary"):
                    _duyet_server_job_log(job_id, f"{worker_id} - Token ...{tok_val[-6:]} vẫn còn hiệu lực → giữ nguyên để gửi duyệt lại", "info")
                    if attempts < max_attempts:
                        if _duyet_server_sleep(job_id, 3):
                            continue
                    return
                # Token không còn hiệu lực -> xóa token đi và đổi sang token mới (có kiểm tra hiệu lực)
                _duyet_server_job_log(job_id, f"{worker_id} - Token ...{tok_val[-6:]} hết hiệu lực → xóa token và đổi sang token mới", "warning")
                _duyet_server_release_token(job_id, tok_val, return_to_queue=False, worker_id=worker_id)
                current_token_item = None
                with DUYET_SERVER_JOBS_LOCK:
                    job = DUYET_SERVER_JOBS.get(str(job_id))
                    if job:
                        job["token_switches"] = token_switches + 1
                if max_switches and token_switches + 1 >= max_switches:
                    return
                if attempts < max_attempts:
                    continue
                return

            _duyet_server_job_log(job_id, f"{worker_id} - Đã gửi duyệt bằng token ...{tok_val[-6:]}, chờ kết quả", "success")
            if not _duyet_server_sleep(job_id, start_delay):
                return
            last_ok = baseline_ok
            strikes = 0
            mission_done = False
            while strikes < 3 and not _duyet_server_job_stopped(job_id):
                result = _duyet_server_get_results(auth, worker_id, system)
                current_ok = int(result.get("success_count", last_ok) or 0)
                if current_ok > last_ok:
                    _duyet_server_job_log(job_id, f"{worker_id} - OK tăng: {last_ok} → {current_ok}", "success")
                    with DUYET_SERVER_JOBS_LOCK:
                        job = DUYET_SERVER_JOBS.get(str(job_id))
                        if job:
                            job["completed"] = int(job.get("completed", 0) or 0) + 1
                    mission_done = True
                    break
                strikes += 1
                if strikes >= 3:
                    _duyet_server_job_log(job_id, f"{worker_id} - OK chưa tăng sau {strikes} lần kiểm tra, kiểm tra hiệu lực token ...{tok_val[-6:]}", "warning")
                    if attempts < max_attempts:
                        check = _duyet_server_check_token(auth, tok_val, tok_cookies, system)
                        if check.get("alive") or check.get("temporary"):
                            _duyet_server_job_log(job_id, f"{worker_id} - Token ...{tok_val[-6:]} vẫn còn hiệu lực → gửi duyệt lại với token này", "info")
                        else:
                            _duyet_server_job_log(job_id, f"{worker_id} - Token ...{tok_val[-6:]} hết hiệu lực → xóa token và đổi sang token mới", "warning")
                            _duyet_server_release_token(job_id, tok_val, return_to_queue=False, worker_id=worker_id)
                            current_token_item = None
                            with DUYET_SERVER_JOBS_LOCK:
                                job = DUYET_SERVER_JOBS.get(str(job_id))
                                if job:
                                    job["token_switches"] = int(job.get("token_switches", 0) or 0) + 1
                    else:
                        with DUYET_SERVER_JOBS_LOCK:
                            job = DUYET_SERVER_JOBS.get(str(job_id))
                            if job:
                                job["completed"] = int(job.get("completed", 0) or 0) + 1
                        mission_done = True
                    break
                if not _duyet_server_sleep(job_id, interval):
                    return
            if mission_done:
                _duyet_server_release_token(job_id, tok_val, return_to_queue=True, worker_id=worker_id)
                current_token_item = None
                break
    finally:
        if current_token_item and current_token_item.get("token"):
            _duyet_server_release_token(
                job_id,
                str(current_token_item.get("token") or ""),
                return_to_queue=True,
                worker_id=worker_id,
            )
            current_token_item = None
    with DUYET_SERVER_JOBS_LOCK:
        job = DUYET_SERVER_JOBS.get(str(job_id))
        sleep_minutes = float(job.get("sleep_minutes", 0) or 0) if job else 0
    sleep_seconds = max(0, int(sleep_minutes * 60))
    if sleep_seconds and not _duyet_server_sleep(job_id, sleep_seconds):
        return
    return


def _duyet_server_job_runner(job_id):
    try:
        with DUYET_SERVER_JOBS_LOCK:
            job = DUYET_SERVER_JOBS.get(str(job_id))
            if not job:
                return
            job["status"] = "running"
            job["started_at"] = time.time()
            missions = list(job.get("missions") or [])
            threads = max(1, min(10, int(job.get("threads", 1) or 1)))
        _duyet_server_job_log(job_id, f"Bắt đầu {len(missions)} nhiệm vụ với {threads} luồng", "info")
        work = missions
        while work and not _duyet_server_job_stopped(job_id):
            batch, work = work[:threads], work[threads:]
            runners = []
            for mission in batch:
                thread = threading.Thread(target=_duyet_server_run_worker, args=(job_id, mission), daemon=True)
                thread.start()
                runners.append(thread)
            for thread in runners:
                thread.join()
        with DUYET_SERVER_JOBS_LOCK:
            job = DUYET_SERVER_JOBS.get(str(job_id))
            if job:
                job["status"] = "stopped" if job.get("stop") else "completed"
                job["finished_at"] = time.time()
    except Exception as exc:
        with DUYET_SERVER_JOBS_LOCK:
            job = DUYET_SERVER_JOBS.get(str(job_id))
            if job:
                job["status"] = "error"
                job["error"] = str(exc)
                job["finished_at"] = time.time()
        _duyet_server_job_log(job_id, f"Job lỗi: {exc}", "error")


@app.route('/api/duyet-job-start', methods=['POST'])
@admin_required
def duyet_job_start_api():
    data = request.json or {}
    auth = str(data.get("authorization") or "").strip()
    if not auth:
        return jsonify({"success": False, "error": "Thiếu authorization"}), 400
    missions = data.get("missions") if isinstance(data.get("missions"), list) else []
    raw_tokens = data.get("tokens") if isinstance(data.get("tokens"), list) else []
    tokens = []
    seen_toks = set()
    for item in raw_tokens:
        if isinstance(item, str):
            item = {"token": item, "cookies": "1"}
        token = str(item.get("token") or "").strip() if isinstance(item, dict) else ""
        if token and token not in seen_toks:
            seen_toks.add(token)
            tokens.append({"token": token, "cookies": str(item.get("cookies") or "1")})
    missions = [{"id": str(m.get("id") or "").strip()} for m in missions if isinstance(m, dict) and str(m.get("id") or "").strip()]
    if not missions or not tokens:
        return jsonify({"success": False, "error": "Cần có nhiệm vụ và token"}), 400
    job_id = str(uuid.uuid4())
    settings = data.get("settings") if isinstance(data.get("settings"), dict) else {}
    job = {
        "id": job_id, "status": "queued", "stop": False, "authorization": auth,
        "system": str(data.get("system") or "tf"), "missions": missions, "tokens": tokens,
        "threads": max(1, min(10, int(settings.get("threads", 1) or 1))),
        "sleep_minutes": max(0, min(120, float(settings.get("sleepMinutes", 0) or 0))),
        "result_interval": max(5, min(300, int(settings.get("resultIntervalSeconds", 30) or 30))),
        "result_start_delay": max(0, min(120, int(settings.get("resultStartDelaySeconds", 6) or 6))),
        "token_switch_limit": max(0, min(999, int(settings.get("tokenSwitchLimit", 5) or 0))),
        "total": len(missions), "token_count": len(tokens), "completed": 0, "token_switches": 0,
        "leased_tokens": {}, "dead_tokens": set(), "logs": [],
    }
    with DUYET_SERVER_JOBS_LOCK:
        DUYET_SERVER_JOBS[job_id] = job
    threading.Thread(target=_duyet_server_job_runner, args=(job_id,), daemon=True).start()
    return jsonify({"success": True, "job": _duyet_server_job_snapshot(job)})


@app.route('/api/duyet-job-add-tokens', methods=['POST'])
@admin_required
def duyet_job_add_tokens_api():
    data = request.json or {}
    job_id = str(data.get("job_id") or "").strip()
    raw_tokens = data.get("tokens") if isinstance(data.get("tokens"), list) else []
    if not job_id:
        return jsonify({"success": False, "error": "Thiếu job_id"}), 400
    new_tokens = []
    for item in raw_tokens:
        if isinstance(item, str):
            item = {"token": item, "cookies": "1"}
        tok = str(item.get("token") or "").strip() if isinstance(item, dict) else ""
        if tok:
            new_tokens.append({"token": tok, "cookies": str(item.get("cookies") or "1")})
    if not new_tokens:
        return jsonify({"success": False, "error": "Không có token mới"}), 400
    with DUYET_SERVER_JOBS_LOCK:
        job = DUYET_SERVER_JOBS.get(job_id)
        if not job:
            return jsonify({"success": False, "error": "Không tìm thấy job"}), 404
        existing = {str(t.get("token") or "") for t in (job.get("tokens") or [])}
        leased_dict = job.get("leased_tokens") or {}
        existing_leased = set(leased_dict.keys() if isinstance(leased_dict, dict) else leased_dict)
        dead_set = set(job.get("dead_tokens") or set())
        added = 0
        for item in new_tokens:
            tok = str(item.get("token") or "")
            if tok and tok not in existing and tok not in existing_leased and tok not in dead_set:
                job.setdefault("tokens", []).append(item)
                existing.add(tok)
                added += 1
        job["token_count"] = len(job.get("tokens") or []) + len(existing_leased)
    if added:
        _duyet_server_job_log(job_id, f"Đã thêm {added} token mới vào hàng chờ (tổng khả dụng {len(existing)} token)", "success")
    return jsonify({"success": True, "added": added, "total": len(existing), "leased": len(existing_leased)})


@app.route('/api/duyet-job-status', methods=['GET'])
@admin_required
def duyet_job_status_api():
    job_id = str(request.args.get("job_id") or "").strip()
    with DUYET_SERVER_JOBS_LOCK:
        job = DUYET_SERVER_JOBS.get(job_id)
        if not job:
            return jsonify({"success": False, "error": "Không tìm thấy job"}), 404
        return jsonify({"success": True, "job": _duyet_server_job_snapshot(job)})


@app.route('/api/duyet-jobs', methods=['GET'])
@admin_required
def duyet_jobs_api():
    with DUYET_SERVER_JOBS_LOCK:
        jobs = [_duyet_server_job_snapshot(job) for job in DUYET_SERVER_JOBS.values()]
    jobs.sort(key=lambda item: item.get("started_at") or 0, reverse=True)
    return jsonify({"success": True, "jobs": jobs[:20]})


@app.route('/api/duyet-job-stop', methods=['POST'])
@admin_required
def duyet_job_stop_api():
    data = request.json or {}
    job_id = str(data.get("job_id") or "").strip()
    with DUYET_SERVER_JOBS_LOCK:
        job = DUYET_SERVER_JOBS.get(job_id)
        if not job:
            return jsonify({"success": False, "error": "Không tìm thấy job"}), 404
        job["stop"] = True
        if job.get("status") in ("queued", "running"):
            job["status"] = "stopping"
    _duyet_server_job_log(job_id, "Đã yêu cầu dừng job", "warning")
    return jsonify({"success": True})


# ================== DUYỆT: SỐ LINK ON TOP (so với bảng top-5) ==================
# Logic:
#   - Đếm toàn bộ link "status": "active" của mình trong tháng, lấy theo từng
#     worker_id (task đã tải qua /api/duyet-get-results) rồi cộng dồn.
#   - Gọi analytics/top-5?limitUser=10&minCountLink=10, lấy activeCount của NGƯỜI
#     CUỐI CÙNG trong danh sách.
#   - Kết quả = activeCount(người cuối) - số link active của mình (âm/dương đều được).

DUYET_TOP_CACHE = {}
DUYET_TOP_LIMIT_USER = 10
DUYET_TOP_MIN_COUNT_LINK = 10
DUYET_TOP_WORKER_PAGE_LIMIT = 100
DUYET_TOP_MAX_PAGES = 20
DUYET_TOP_LINK_PAGE_LIMIT = 1000
DUYET_TOP_LINK_MAX_PAGES = 20
DUYET_TOP_CACHE_TTL = 5 * 60


def _duyet_top_cache_get(authorization, system):
    return DUYET_TOP_CACHE.get((str(authorization or "")[-24:], str(system)))


def _duyet_top_cache_set(authorization, system, value):
    DUYET_TOP_CACHE[(str(authorization or "")[-24:], str(system))] = (time.time(), value)


def _duyet_top_parse_dt(value):
    raw = str(value or "").strip()
    if not raw:
        return None
    try:
        if raw.endswith("Z"):
            raw = raw[:-1] + "+00:00"
        dt = datetime.fromisoformat(raw)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt
    except Exception:
        return None


def _duyet_top_month_start(now=None):
    now = now or datetime.now(timezone.utc)
    return now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)


def _duyet_top_headers(cfg, authorization):
    headers = {
        "Authorization": f"Bearer {authorization}",
        "Accept": "application/json, text/plain, */*",
        "Origin": cfg["origin"],
        "Referer": f"{cfg['referer']}/",
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/143.0.0.0 Safari/537.36",
    }
    if cfg.get("api_key_auth"):
        headers["api_key"] = cfg["api_key_auth"]
    return headers


def _duyet_top_worker_ids(session, cfg, authorization, worker_ids):
    """Lấy toàn bộ worker-spam của mình (nhiệm vụ trong tháng) qua /api/v1/worker-spam."""
    url = f"{cfg['api']}/api/v1/worker-spam"
    ids = []
    seen = set(str(w).strip() for w in worker_ids if str(w).strip())
    page = 1
    month_start = _duyet_top_month_start()
    while page <= DUYET_TOP_MAX_PAGES:
        try:
            resp = session.get(
                url,
                headers=_duyet_top_headers(cfg, authorization),
                params={"page": page, "limit": DUYET_TOP_WORKER_PAGE_LIMIT},
                timeout=30,
            )
            payload = resp.json()
        except Exception:
            break
        data = payload.get("data") if isinstance(payload, dict) else None
        rows = []
        if isinstance(data, list):
            rows = data
        elif isinstance(data, dict):
            rows = data.get("results") or data.get("docs") or []
        if not isinstance(rows, list) or not rows:
            break
        for row in rows:
            if not isinstance(row, dict):
                continue
            wid = str(row.get("_id") or row.get("id") or "").strip()
            if not wid:
                continue
            created = _duyet_top_parse_dt(row.get("createdAt") or row.get("created_at"))
            if created is not None and created < month_start:
                # trang đãSorted giảm dần theo createdAt → qua tháng khác thì dừng
                page = DUYET_TOP_MAX_PAGES  # thoát vòng while
                break
            if wid in seen:
                continue
            seen.add(wid)
            ids.append(wid)
        page += 1
    if not ids:
        ids = list(seen)
    return ids


def _duyet_top_count_active_links(session, cfg, authorization, worker_id, month_start):
    """Đếm link status=='active' trong tháng của 1 worker_id qua /api/v1/link."""
    url = f"{cfg['api']}/api/v1/link"
    active = 0
    total = 0
    page = 1
    while page <= DUYET_TOP_LINK_MAX_PAGES:
        try:
            resp = session.get(
                url,
                headers=_duyet_top_headers(cfg, authorization),
                params={"workerspam": worker_id, "page": page, "limit": DUYET_TOP_LINK_PAGE_LIMIT},
                timeout=30,
            )
            payload = resp.json()
        except Exception:
            break
        data = payload.get("data") if isinstance(payload, dict) else None
        if not isinstance(data, dict):
            break
        results = data.get("results")
        if not isinstance(results, list) or not results:
            break
        for row in results:
            if not isinstance(row, dict):
                continue
            created = _duyet_top_parse_dt(row.get("createdAt") or row.get("created_at"))
            if created is not None and created < month_start:
                # link đã sorted giảm dần → phần còn lại thuộc tháng trước
                return active, total
            total += 1
            if str(row.get("status") or "").strip().lower() == "active":
                active += 1
        if len(results) < DUYET_TOP_LINK_PAGE_LIMIT:
            break
        page += 1
    return active, total


def _duyet_top_fetch_users(session, cfg, authorization):
    """Gọi analytics/top-5, trả về toàn bộ danh sách users (theo thứ tự server trả)."""
    url = f"{cfg['api']}/api/v1/analytics/top-5"
    params = {"limitUser": DUYET_TOP_LIMIT_USER, "minCountLink": DUYET_TOP_MIN_COUNT_LINK}
    users = []
    try:
        resp = session.get(url, headers=_duyet_top_headers(cfg, authorization), params=params, timeout=30, stream=True)
        for raw_line in resp.iter_lines(decode_unicode=True):
            if not raw_line or raw_line.startswith(":"):
                continue
            try:
                obj = json.loads(raw_line)
            except Exception:
                continue
            if isinstance(obj, dict) and obj.get("status") == 1 and obj.get("message") == "Success":
                data = obj.get("data")
                if isinstance(data, dict):
                    users.append(data)
    except Exception:
        return []
    return users


def _duyet_top_fetch_last_user(session, cfg, authorization):
    """Gọi analytics/top-5, trả về user cuối cùng + activeCount."""
    users = _duyet_top_fetch_users(session, cfg, authorization)
    if not users:
        return None, None
    last = users[-1]
    return last, last.get("activeCount")


@app.route('/api/duyet-on-top-stats', methods=['POST'])
@admin_required
def duyet_on_top_stats_api():
    """Số link on top: activeCount(người cuối top-5) - tổng link active trong tháng của mình. Kèm top10."""
    data = request.json or {}
    auth = str(data.get('authorization', '')).strip()
    system = str(data.get('system', 'tf')).strip()
    worker_ids = data.get('worker_ids') or []
    force = bool(data.get('force'))
    want_top = bool(data.get('with_top'))
    if not isinstance(worker_ids, list):
        worker_ids = []

    if not auth:
        return jsonify({"success": False, "error": "Thiếu authorization"})

    cfg = DUYET_SYSTEMS.get(system, DUYET_SYSTEMS["tf"])
    cached = _duyet_top_cache_get(auth, system)
    if not force and cached and (time.time() - cached[0]) < DUYET_TOP_CACHE_TTL:
        value = dict(cached[1])
        value["cached"] = True
        # Top-10 luôn fetch tươi khi yêu cầu (không cache top list)
        if want_top:
            try:
                session2 = requests.Session()
                session2.trust_env = False
                users = _duyet_top_fetch_users(session2, cfg, auth)
                value["top"] = [_duyet_top_user_to_public(u) for u in users[:10]]
            except Exception:
                value["top"] = value.get("top") or []
        return jsonify({"success": True, **value})

    session = requests.Session()
    session.trust_env = False
    month_start = _duyet_top_month_start()

    ids = _duyet_top_worker_ids(session, cfg, auth, worker_ids)
    own_active = 0
    own_total = 0
    for wid in ids:
        a, t = _duyet_top_count_active_links(session, cfg, auth, wid, month_start)
        own_active += a
        own_total += t

    # Lấy toàn bộ users để vừa có last_user vừa có top10
    users_all = _duyet_top_fetch_users(session, cfg, auth)
    if not users_all:
        return jsonify({"success": False, "error": "Không lấy được bảng top-5", "own_active": own_active})
    last_user = users_all[-1]
    last_active = last_user.get("activeCount")

    diff = int(last_active or 0) - own_active
    top10 = [_duyet_top_user_to_public(u) for u in users_all[:10]]
    result = {
        "own_active": own_active,
        "own_total": own_total,
        "worker_count": len(ids),
        "last_user": _duyet_top_user_to_public(last_user),
        "diff": diff,
        "top": top10,
    }
    _duyet_top_cache_set(auth, system, result)
    return jsonify({"success": True, "cached": False, **result})


def _duyet_top_user_to_public(u):
    if not isinstance(u, dict):
        return {}
    user = u.get("user") if isinstance(u.get("user"), dict) else {}
    return {
        "fullName": (user.get("fullName") if isinstance(user, dict) else "") or "",
        "email": (user.get("email") if isinstance(user, dict) else "") or "",
        "userId": u.get("userId") or (user.get("_id") if isinstance(user, dict) else "") or "",
        "activeCount": u.get("activeCount"),
        "totalCount": u.get("totalCount"),
    }


# ================== LINK API (chỉ dùng traffic90) ==================
QQ_SYSTEM = {
    "api": "https://api.traffic90.com",
    "origin": "https://traffic90.com",
    "referer": "https://traffic90.com/",
    "api_key": TF_API_KEY,
}

QQ_HEADERS = {
    "accept": "application/json, text/plain, */*",
    "api_key": TF_API_KEY,
    "referer": "https://traffic90.com/",
    "origin": "https://traffic90.com",
    "content-type": "application/json",
    "user-agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/143.0.0.0 Safari/537.36",
}

ANALYTICS_URL_QQ = "https://api.traffic90.com/api/v1/analytics/top-5"
BASE_URL_LOG_QQ = "https://api.traffic90.com/api/v1/log-point-mission-spam"
BASE_URL_LINK_QQ = "https://api.traffic90.com/api/v1/link"
BASE_URL_AUTH_QQ = "https://api.traffic90.com/api/v1/auth/login"

QQ_EMAIL = TF_EMAIL
QQ_PASSWORD = TF_PASSWORD

def qq_generate_fp(length=20):
    chars = string.ascii_letters + string.digits
    return "".join(random.choice(chars) for _ in range(length))

def qq_get_auth_token():
    """Login to QQ system and get auth token and user info"""
    fp = qq_generate_fp()
    payload = {"email": QQ_EMAIL, "password": QQ_PASSWORD, "fp": fp}

    try:
        resp = requests.post(BASE_URL_AUTH_QQ, headers=QQ_HEADERS, json=payload, timeout=30, verify=False)

        # Check status code first
        if resp.status_code != 200:
            return None, None, f"HTTP {resp.status_code}: {resp.text[:200]}"

        # Check if response is JSON
        try:
            data = resp.json()
        except:
            return None, None, f"Không phải JSON: {resp.text[:200]}"

        tokens = data.get("data", {}).get("tokens")
        if not tokens:
            return None, None, f"Không lấy được token: {data}"

        user_data = data.get("data", {}).get("user", {})
        user_id = user_data.get("_id") if isinstance(user_data, dict) else None

        return tokens, user_id, None
    except requests.exceptions.RequestException as e:
        return None, None, f"Lỗi request: {str(e)}"

def qq_search_users(min_count_link=100):
    """Search users by minCountLink using analytics API"""
    token, user_id, err = qq_get_auth_token()
    if err:
        return [], err
    
    headers = {
        **QQ_HEADERS,
        "authorization": f"Bearer {token}",
    }
    params = {
        "limitUser": 200,
        "minCountLink": min_count_link,
    }
    
    try:
        resp = requests.get(ANALYTICS_URL_QQ, headers=headers, params=params, stream=True, timeout=60, verify=False)
        if resp.status_code != 200:
            return [], f"HTTP {resp.status_code}"
        
        users_data = []
        for raw_line in resp.iter_lines(decode_unicode=True):
            if not raw_line or raw_line.startswith(":"):
                continue
            try:
                obj = json.loads(raw_line)
                if obj.get("status") == 1 and obj.get("message") == "Success":
                    data = obj.get("data")
                    if isinstance(data, dict):
                        users_data.append(data)
            except:
                continue
        return users_data, None
    except Exception as e:
        return [], str(e)

def qq_get_workers_for_user(user_id, auth_token):
    """Get worker spam IDs for a user"""
    headers = {
        **QQ_HEADERS,
        "authorization": f"Bearer {auth_token}",
    }
    
    page = 1
    collected = []
    
    while True:
        params = {
            "user": user_id,
            "page": page,
            "limit": 100,
        }
        try:
            resp = requests.get(BASE_URL_LOG_QQ, headers=headers, params=params, timeout=30, verify=False)
            resp.raise_for_status()
            data = resp.json()
            results = data.get("results") or []
            total_pages = data.get("totalPages", page)
            
            if not results:
                break
                
            for item in results:
                _id = item.get("_id")
                total_amount = item.get("totalAmount", 0)
                created_at = item.get("createdAt") or item.get("created_at") or ""
                total_results = (
                    item.get("totalResults")
                    if item.get("totalResults") is not None
                    else item.get("total")
                )
                if _id:
                    collected.append({
                        "id": _id,
                        "totalAmount": total_amount,
                        "totalResults": total_results,
                        "createdAt": created_at,
                    })
            
            if page >= total_pages:
                break
            page += 1
        except Exception as e:
            break
    
    # Remove duplicates by id
    seen = set()
    unique_items = []
    for item in collected:
        if item["id"] not in seen:
            seen.add(item["id"])
            unique_items.append(item)
    
    return unique_items

def qq_get_link_total_for_worker(worker_id, auth_token):
    """Get totalResults for a worker spam ID without loading all links."""
    headers = {
        **QQ_HEADERS,
        "authorization": f"Bearer {auth_token}",
    }
    params = {
        "workerspam": worker_id,
        "page": 1,
        "limit": 1,
    }
    try:
        resp = requests.get(BASE_URL_LINK_QQ, headers=headers, params=params, timeout=12, verify=False)
        resp.raise_for_status()
        data = resp.json()
        data_obj = data.get("data") or {}
        for key in ("totalResults", "total", "totalDocs", "count"):
            val = data_obj.get(key)
            if isinstance(val, (int, float)):
                return int(val)
        results = data_obj.get("results") or data.get("results") or []
        if isinstance(results, list):
            return len(results)
    except Exception:
        return None
    return None


def qq_get_links_for_worker(worker_id, auth_token):
    """Get links for a worker spam ID"""
    # First call: get totalResults
    headers = {
        **QQ_HEADERS,
        "authorization": f"Bearer {auth_token}",
    }
    
    params = {
        "workerspam": worker_id,
        "page": 1,
        "limit": 1,
    }
    
    try:
        r1 = requests.get(BASE_URL_LINK_QQ, headers=headers, params=params, timeout=30, verify=False)
        r1.raise_for_status()
        data1 = r1.json()
        data_obj = data1.get("data") or {}
        total_results = data_obj.get("totalResults", 0)
        
        if total_results <= 0:
            return [], 0
        
        # Second call: get all links
        params["limit"] = total_results
        r2 = requests.get(BASE_URL_LINK_QQ, headers=headers, params=params, timeout=60, verify=False)
        r2.raise_for_status()
        data2 = r2.json()
        data_obj2 = data2.get("data") or {}
        results = data_obj2.get("results") or []
        
        links = []
        for item in results:
            links.append({
                "_id": item.get("_id"),
                "linkUrl": item.get("linkUrl"),
                "reason": item.get("reason"),
                "uid": item.get("uid"),
                "createdAt": item.get("createdAt"),
            })
        
        return links, total_results
    except Exception as e:
        return [], 0

@app.route('/api/qq-auth', methods=['POST'])
@admin_required
def qq_auth_api():
    """API get auth token and user_id for QQ"""
    token, user_id, err = qq_get_auth_token()
    if err:
        return jsonify({"success": False, "error": err})
    return jsonify({"success": True, "token": token, "user_id": user_id})

@app.route('/api/qq-search-users', methods=['POST'])
@admin_required
def qq_search_users_api():
    """API search users by minCountLink"""
    data = request.json
    min_count = data.get('min_count', 100)
    
    users, err = qq_search_users(min_count)
    if err:
        return jsonify({"success": False, "error": err})
    
    # Format users for frontend
    formatted_users = []
    for u in users:
        uid = u.get("user", {}).get("_id") or u.get("userId") or ""
        email = u.get("user", {}).get("email", "") or ""
        email_prefix = email.split("@", 1)[0] if "@" in email else email
        active = u.get("activeCount", 0)
        formatted_users.append({
            "userId": uid,
            "email": email_prefix,
            "activeCount": active,
            "fullData": u
        })
    
    return jsonify({"success": True, "users": formatted_users})

@app.route('/api/qq-workers', methods=['POST'])
@admin_required
def qq_workers_api():
    """API get workers for a user"""
    data = request.json
    user_id = data.get('user_id')
    token = data.get('token')
    
    if not user_id or not token:
        return jsonify({"success": False, "error": "Thiếu user_id hoặc token"})
    
    workers = qq_get_workers_for_user(user_id, token)
    return jsonify({"success": True, "workers": workers})

@app.route('/api/qq-links', methods=['POST'])
@admin_required
def qq_links_api():
    """API get links for a worker"""
    data = request.json
    worker_id = data.get('worker_id')
    token = data.get('token')

    if not worker_id or not token:
        return jsonify({"success": False, "error": "Thiếu worker_id hoặc token"})

    links, total = qq_get_links_for_worker(worker_id, token)
    return jsonify({"success": True, "links": links, "total": total})



# ================== PAGE LOAD PROFILES API ==================


def get_user_id_from_cookie(cookie: str) -> str:
    m = re.search(r"(?:^|;\s*)c_user=(\d+)(?:;|$)", str(cookie or ""))
    if not m:
        return None
    return m.group(1)

def get_xs_parts(cookie: str):
    m = re.search(r"(?:^|;\s*)xs=([^;]+)(?:;|$)", str(cookie or ""))
    if not m:
        return None, None
    parts = m.group(1).split(":")
    if len(parts) >= 4:
        return parts[0], parts[3]
    return None, None

def build_full_fb_dtsg(base_fb_dtsg: str, cookie: str) -> str:
    p0, p3 = get_xs_parts(cookie)
    if p0 and p3:
        suffix = f":{p0}:{p3}"
        if str(base_fb_dtsg or "").endswith(suffix):
            return base_fb_dtsg
        return f"{base_fb_dtsg}:{p0}:{p3}"
    return base_fb_dtsg


def _ahp_extract_input_value(page_html: str, field_name: str) -> str:
    """Read an input value without depending on HTML attribute order."""
    for tag in re.findall(r"<input\b[^>]*>", str(page_html or ""), re.IGNORECASE):
        name_match = re.search(r"\bname\s*=\s*(['\"])(.*?)\1", tag, re.IGNORECASE)
        if not name_match or name_match.group(2).lower() != field_name.lower():
            continue
        value_match = re.search(r"\bvalue\s*=\s*(['\"])(.*?)\1", tag, re.IGNORECASE)
        if value_match:
            return html.unescape(value_match.group(2)).strip()
    return ""


def ahp_extract_session_tokens(page_html: str, cookie: str) -> dict:
    """Extract Facebook session tokens from current and legacy HTML layouts."""
    source = html.unescape(str(page_html or ""))
    # Some bootloader payloads contain JSON with escaped quotes.
    normalized = source.replace(r'\"', '"').replace(r"\'", "'")

    def first_match(patterns):
        for pattern in patterns:
            match = re.search(pattern, normalized, re.IGNORECASE)
            if match and match.group(1):
                return html.unescape(match.group(1)).strip()
        return ""

    fb_dtsg = _ahp_extract_input_value(normalized, "fb_dtsg") or first_match((
        r'["\']DTSG(?:Initial|Init)Data["\']\s*,\s*\[\]\s*,\s*\{\s*["\']token["\']\s*:\s*["\']([^"\']+)',
        r'["\']DTSG(?:Initial|Init)Data["\']\s*:\s*\{\s*["\']token["\']\s*:\s*["\']([^"\']+)',
    ))
    lsd = _ahp_extract_input_value(normalized, "lsd") or first_match((
        r'["\']LSD["\']\s*,\s*\[\]\s*,\s*\{\s*["\']token["\']\s*:\s*["\']([^"\']+)',
        r'["\']LSD["\']\s*:\s*\{\s*["\']token["\']\s*:\s*["\']([^"\']+)',
    ))
    jazoest = _ahp_extract_input_value(normalized, "jazoest") or first_match((
        r'(?:[?&]|&amp;)jazoest=(\d+)',
        r'["\']jazoest["\']\s*:\s*["\']?(\d+)',
    ))

    if not jazoest and fb_dtsg:
        # Facebook derives jazoest as the character "2" plus the DTSG checksum.
        jazoest = f"2{sum(ord(char) for char in fb_dtsg)}"

    if not (fb_dtsg and lsd and jazoest):
        return {}

    return {
        "user_id": get_user_id_from_cookie(cookie),
        "fb_dtsg": build_full_fb_dtsg(fb_dtsg, cookie),
        "lsd": lsd,
        "jazoest": jazoest,
    }


def _ahp_probe_session_tokens(cookie: str, proxies=None):
    """Fetch token HTML with the CORS-style GET used by Groups create."""
    user_id = get_user_id_from_cookie(cookie)
    if not user_id:
        return None, {
            "error": "Không lấy được user_id từ cookie",
            "cookie_dead": True,
        }

    base_headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                      "AppleWebKit/537.36 (KHTML, like Gecko) "
                      "Chrome/143.0.0.0 Safari/537.36 Edg/143.0.0.0",
        "Content-Type": "application/x-www-form-urlencoded",
        "sec-ch-ua-full-version-list": '"Microsoft Edge";v="143.0.3650.75", "Chromium";v="143.0.7499.41", "Not A(Brand";v="24.0.0.0"',
        "sec-ch-ua-platform": '"Windows"',
        "sec-ch-ua": '"Microsoft Edge";v="143", "Chromium";v="143", "Not A(Brand";v="24"',
        "x-fb-friendly-name": "useGroupsCometCreateMutation",
        "sec-ch-ua-mobile": "?0",
        "sec-ch-ua-model": '""',
        "x-asbd-id": "359341",
        "sec-ch-prefers-color-scheme": "dark",
        "sec-ch-ua-platform-version": '"15.0.0"',
        "origin": "https://www.facebook.com",
        "sec-fetch-site": "same-origin",
        "sec-fetch-mode": "cors",
        "sec-fetch-dest": "empty",
        "accept-language": "vi,en;q=0.9",
        "priority": "u=1, i",
        "Cookie": cookie,
    }

    # Match the sample request's x-fb-lsd header when Active has already
    # obtained an LSD value for this exact login session.
    try:
        active_session = _active_load_session() or {}
        active_cookie = str(active_session.get("cookie") or "")
        requested_xs = re.search(r"(?:^|;\s*)xs=([^;]+)", str(cookie or ""))
        active_xs = re.search(r"(?:^|;\s*)xs=([^;]+)", active_cookie)
        active_lsd = str((active_session.get("tokens") or {}).get("lsd") or "").strip()
        if (
            requested_xs
            and active_xs
            and requested_xs.group(1) == active_xs.group(1)
            and active_lsd
        ):
            base_headers["x-fb-lsd"] = active_lsd
    except Exception:
        pass

    attempts = []
    checkpoint_code = ""
    saw_login = False
    for probe_url in (
        "https://www.facebook.com/groups/create/",
        f"https://www.facebook.com/profile.php?id={user_id}",
        "https://www.facebook.com/settings/",
        "https://www.facebook.com/",
    ):
        headers = dict(base_headers)
        headers["referer"] = probe_url
        if not proxies:
            proxies = _ahp_get_proxy()
        if not proxies:
            return None, {"error": "Không lấy được proxy socknode/thuecloud — không probe Facebook trực tiếp"}
        request_kwargs = {
            "headers": headers,
            "timeout": (10, 30),
            "allow_redirects": True,
            "proxies": proxies,
        }
        try:
            response = requests.get(probe_url, **request_kwargs)
        except requests.RequestException as error:
            attempts.append(f"connection:{type(error).__name__}")
            continue

        body = response.text or ""
        final_url = str(getattr(response, "url", "") or "")
        attempts.append(f"HTTP {response.status_code}")

        login_page = (
            'id="login_form"' in body
            or "/login/" in final_url.lower()
            or "login.php" in final_url.lower()
        )
        if login_page:
            saw_login = True
            continue

        tokens = ahp_extract_session_tokens(body, cookie)
        if tokens:
            return tokens, {
                "http_status": response.status_code,
                "final_url": final_url,
                "source": "facebook_get",
            }

        checkpoint_match = re.search(
            r"checkpoint(?:/|%2F)(\d{3,})",
            f"{final_url}\n{body}",
            re.IGNORECASE,
        )
        if checkpoint_match:
            checkpoint_code = checkpoint_match.group(1)
            continue

    if checkpoint_code:
        error = f"Cookie bị checkpoint {checkpoint_code}"
    elif saw_login and attempts:
        error = "Cookie hết hạn!"
    else:
        statuses = ", ".join(attempts) if attempts else "không có phản hồi"
        error = (
            "Không lấy được tokens (fb_dtsg, lsd, jazoest) sau khi thử "
            f"nhiều trang Facebook ({statuses})"
        )
    return None, {
        "error": error,
        "checkpoint_code": checkpoint_code,
        "cookie_dead": bool(saw_login and not checkpoint_code),
    }

_AHP_UNLOCK_DIMISS_MODULE = None
AHP_CHECKPOINT_UNLOCK_LOCK = threading.Lock()
AHP_CHECKPOINT_UNLOCK_CACHE = {}


def _ahp_load_unlock_dimiss_module():
    global _AHP_UNLOCK_DIMISS_MODULE
    if _AHP_UNLOCK_DIMISS_MODULE is not None:
        return _AHP_UNLOCK_DIMISS_MODULE

    import importlib.util
    module_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "core", "unlock_dismiss.py")
    spec = importlib.util.spec_from_file_location("ahp_unlock_dimiss", module_path)
    if spec is None or spec.loader is None:
        raise RuntimeError("Không load được core/unlock_dismiss.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    _AHP_UNLOCK_DIMISS_MODULE = module
    return module


def ahp_unlock_checkpoint_601(cookie: str, proxies=None):
    """Run checkpoint 601 through core/unlock_dismiss.py and return its structured result.

    Checkpoint 601 thường do IP kích hoạt, nên luôn dismiss qua proxy Socknode
    (IP mới) thay vì IP direct/thuecloud đang bị Facebook chặn.
    """
    cache_key = hash(str(cookie or ''))
    with AHP_CHECKPOINT_UNLOCK_LOCK:
        cached = AHP_CHECKPOINT_UNLOCK_CACHE.get(cache_key)
        if cached and (time.time() - cached.get("at", 0)) < 30:
            print("[AHP] Reusing recent checkpoint 601 unlock result.")
            return dict(cached.get("result") or {})

        socknode_proxies = None
        try:
            socknode_proxies = build_socknode_proxies()
        except Exception as error:
            print(f"[AHP] Không tạo được Socknode proxy cho dismiss 601: {error}")
        dismiss_proxies = socknode_proxies or proxies

        try:
            module = _ahp_load_unlock_dimiss_module()
            result = module.dismiss_checkpoint_601(cookie, proxies=dismiss_proxies)
            if not isinstance(result, dict):
                result = {
                    "success": bool(result),
                    "status": "legacy_result",
                    "cookie_dead": False,
                }
        except Exception as error:
            result = {
                "success": False,
                "status": "module_error",
                "cookie_dead": False,
                "error": type(error).__name__,
            }

        unlocked_cookie = str(result.get("cookie") or '').strip()
        if result.get("success") and unlocked_cookie:
            _ahp_save_cookie_cache(unlocked_cookie)

        AHP_CHECKPOINT_UNLOCK_CACHE[cache_key] = {
            "at": time.time(),
            "result": dict(result),
        }
        print(
            "[AHP] core/unlock_dismiss.py checkpoint 601: "
            f"status={result.get('status')}, success={bool(result.get('success'))}"
        )
        return result


def ahp_dismiss_checkpoint(cookie: str, proxies=None):
    result = ahp_unlock_checkpoint_601(cookie, proxies=proxies)
    return bool(result.get("success"))


def ahp_extract_checkpoint_code(*texts):
    for text in texts:
        raw = str(text or '')
        if not raw:
            continue
        match = re.search(r'checkpoint(?:/|%2F)(\d{3,})', raw, re.IGNORECASE)
        if match:
            return match.group(1)
    return ''


def ahp_unlock_checkpoint_649(cookie: str) -> bool:
    try:
        from core import unlock
        print("[AHP] Phát hiện checkpoint 649, đang chạy unlock dismiss...")
        unlock.run_with_cookie(cookie)
        print("[AHP] Đã chạy unlock dismiss cho checkpoint 649")
        return True
    except Exception as e:
        print(f"[AHP] Lỗi unlock checkpoint 649: {e}")
        return False


def _ahp_get_recent_active_session(cookie: str, max_age=300):
    """Reuse tokens just validated by the Active flow for the same account."""
    try:
        session_data = _active_load_session()
        if not isinstance(session_data, dict):
            return "", None

        saved_at = float(session_data.get("saved_at", 0) or 0)
        if not saved_at or (time.time() - saved_at) > max_age:
            return "", None

        active_cookie = str(session_data.get("cookie") or "").strip()
        requested_user = get_user_id_from_cookie(cookie)
        active_user = get_user_id_from_cookie(active_cookie)
        if not requested_user or active_user != requested_user:
            return "", None

        requested_xs = re.search(r"(?:^|;\s*)xs=([^;]+)", str(cookie or ""))
        active_xs = re.search(r"(?:^|;\s*)xs=([^;]+)", active_cookie)
        if (
            not requested_xs
            or not active_xs
            or requested_xs.group(1) != active_xs.group(1)
        ):
            return "", None

        stored_tokens = session_data.get("tokens")
        if not isinstance(stored_tokens, dict):
            return "", None

        fb_dtsg = str(stored_tokens.get("fb_dtsg") or "").strip()
        lsd = str(stored_tokens.get("lsd") or "").strip()
        jazoest = str(stored_tokens.get("jazoest") or "").strip()
        if not (fb_dtsg and lsd and jazoest):
            return "", None

        # Older Active sessions could contain the xs suffix twice.
        p0, p3 = get_xs_parts(active_cookie)
        if p0 and p3:
            suffix = f":{p0}:{p3}"
            while fb_dtsg.endswith(suffix + suffix):
                fb_dtsg = fb_dtsg[:-len(suffix)]
        fb_dtsg = build_full_fb_dtsg(fb_dtsg, active_cookie)

        return active_cookie, {
            "user_id": active_user,
            "fb_dtsg": fb_dtsg,
            "lsd": lsd,
            "jazoest": jazoest,
        }
    except Exception:
        return "", None


def get_all_profiles_from_cookie(cookie: str, max_pages=999, proxies=None):
    """Lấy danh sách tất cả page/profile (có pagination) từ cookie"""
    print(f"[PAGE API] 🔄 Lấy danh sách page...")

    url = "https://www.facebook.com/api/graphql/"
    user_id = get_user_id_from_cookie(cookie)

    if not user_id:
        return None, "Không lấy được user_id từ cookie"

    active_cookie, tokens = _ahp_get_recent_active_session(cookie)
    if tokens:
        cookie = active_cookie
        print("[PAGE API] Dùng token vừa lấy từ bước Active.")
        probe_info = {"source": "active_session"}
    else:
        tokens, probe_info = _ahp_probe_session_tokens(cookie, proxies=proxies)
    checkpoint_code = str((probe_info or {}).get("checkpoint_code") or "")
    if not tokens and checkpoint_code == "601051028565049":
        print("[PAGE API] Phát hiện checkpoint 601051028565049, đang tự dismiss...")
        unlock_result = ahp_unlock_checkpoint_601(cookie, proxies=proxies)
        if not unlock_result.get("success"):
            return None, (
                "Cookie bị checkpoint 601051028565049 và không thể dismiss "
                f"({unlock_result.get('status', 'unknown')})"
            )
        cookie = str(unlock_result.get("cookie") or cookie).strip()
        time.sleep(1)
        tokens, probe_info = _ahp_probe_session_tokens(cookie, proxies=proxies)

    if not tokens:
        return None, str((probe_info or {}).get("error") or "Không lấy được token Facebook")

    fb_dtsg_full = tokens["fb_dtsg"]
    lsd = tokens["lsd"]
    jazoest = tokens["jazoest"]

    session = requests.Session()
    session.trust_env = False
    if proxies:
        session.proxies.update(proxies)
    
    all_profiles = []
    cursor = None
    page = 0
    
    while page < max_pages:
        page += 1
        
        variables = {
            "count": 20,
            "cursor": cursor,
            "filter_ids": None,
            "scale": 1,
            "search": None
        }
        
        payload = {
            "av": user_id,
            "__aaid": "0",
            "__user": user_id,
            "__a": "1",
            "__req": "2z",
            "__hs": "20505.HCSV2:comet_pkg.2.1...0",
            "dpr": "1",
            "__ccg": "EXCELLENT",
            "__rev": "1033810692",
            "__s": "w3bl76:wwonf7:dqj1vf",
            "__hsi": "7609128735678312462",
            "__comet_req": "15",
            "fb_dtsg": fb_dtsg_full,
            "jazoest": jazoest,
            "lsd": lsd,
            "__spin_r": "1033810692",
            "__spin_b": "trunk",
            "__spin_t": "1771638341",
            "fb_api_caller_class": "RelayModern",
            "fb_api_req_friendly_name": "CometProfileSwitcherDialogListPaginationQuery",
            "server_timestamps": "true",
            "variables": json_lib.dumps(variables, separators=(",", ":")),
            "doc_id": "24673778975623080",
        }
        
        headers = {
            "authority": "www.facebook.com",
            "accept": "*/*",
            "content-type": "application/x-www-form-urlencoded",
            "origin": "https://www.facebook.com",
            "referer": f"https://www.facebook.com/profile.php?id={user_id}",
            "x-fb-lsd": lsd,
            "Cookie": cookie,
        }
        
        try:
            resp2 = session.post(url, headers=headers, data=payload, timeout=30)
            text = resp2.text or ""
        except Exception as e:
            session.close()
            return None, f"Lỗi request danh sách page: {type(e).__name__}"

        if resp2.status_code >= 400:
            session.close()
            return None, f"Facebook trả HTTP {resp2.status_code} khi lấy danh sách page"
        
        if text.startswith("for (;;);"):
            text = text[9:]
        
        try:
            data = json_lib.loads(text)
        except Exception as e:
            session.close()
            return None, f"Không parse được phản hồi danh sách page: {type(e).__name__}"
        if not isinstance(data, dict):
            session.close()
            return None, "Phản hồi danh sách page không đúng định dạng"

        graphql_errors = data.get("errors") or data.get("error")
        if graphql_errors:
            error_item = graphql_errors[0] if isinstance(graphql_errors, list) and graphql_errors else graphql_errors
            if isinstance(error_item, dict):
                error_message = error_item.get("message") or error_item.get("summary") or "Facebook GraphQL trả lỗi"
                error_code = error_item.get("code")
                if error_code is not None:
                    error_message += f" (code={error_code})"
            elif isinstance(error_item, (int, float)):
                error_message = f"Facebook GraphQL trả lỗi code={int(error_item)}"
            else:
                error_message = str(error_item)
            session.close()
            return None, error_message

        try:
            profiles_node = data.get("data", {}).get("viewer", {}).get("actor", {}).get("profiles")
            if not isinstance(profiles_node, dict):
                session.close()
                return None, "Phản hồi Facebook không có dữ liệu profiles"
            profiles = profiles_node.get("edges", [])
            
            if not profiles:
                break
            
            for edge in profiles:
                profile = edge.get("node", {}).get("profile", {})
                profile_id = profile.get("id")
                profile_name = profile.get("name", "Unknown")
                delegate_page_id = profile.get("delegate_page_id")
                
                all_profiles.append({
                    "id": profile_id,
                    "name": profile_name,
                    "delegate_page_id": delegate_page_id
                })
            
            page_info = profiles_node.get("page_info", {})
            has_next = page_info.get("has_next_page", False)
            cursor = page_info.get("end_cursor", None)
            
            if not has_next or not cursor:
                break
                
        except Exception as e:
            session.close()
            return None, f"Lỗi đọc dữ liệu page: {type(e).__name__}"
    
    session.close()
    print(f"[PAGE API] ✓ Tổng {len(all_profiles)} pages/profiles")
    return all_profiles, None

# ================== AN HIEN PAGE API ==================
AHP_URL_GROUPS_CREATE = "https://www.facebook.com/groups/create/"
AHP_URL_GRAPHQL = "https://www.facebook.com/api/graphql/"
AHP_UNPUBLISH_DOC_ID = "9678811222195266"
AHP_REPUBLISH_DOC_ID = "9665602063553888"
AHP_UNPUBLISH_FRIENDLY_NAME = "useUnpublishMutation"
AHP_REPUBLISH_FRIENDLY_NAME = "useRepublishMutation"
AHP_TOKEN_CACHE = {}
AHP_TOKEN_CACHE_TTL = 120
AHP_TOGGLE_REQUEST_RETRIES = 2
AHP_LOGIN_LOCK = threading.Lock()
AHP_LAST_LOGIN = {"stale_cookie": "", "cookie": "", "at": 0.0}

AHP_COOKIE_CACHE_FILE = os.path.join(os.path.dirname(__file__), "config_all", "ahp_cookie_cache.json")
AHP_COOKIE_CACHE_TTL = 3 * 24 * 3600  # 3 ngày


def _active_update_machine_id_from_cookie(cookie: str) -> str:
    """Tách datr từ cookie mới và lưu vào Machine ID."""
    try:
        m = re.search(r'datr=([^;\s]+)', str(cookie or ''))
        datr = m.group(1).strip() if m else ""
        if datr:
            cfg = _active_load_config()
            if datr != str(cfg.get("machine_id", "") or "").strip():
                cfg["machine_id"] = datr
                _active_save_config(cfg)
                print(f"[AHP] Auto-updated machine_id from datr ({datr[:10]}...)")
        return datr
    except Exception:
        return ""


def _ahp_save_cookie_cache(cookie: str):
    """Lưu cookie vào cache file với timestamp."""
    try:
        os.makedirs(os.path.dirname(AHP_COOKIE_CACHE_FILE), exist_ok=True)
        data = {"cookie": cookie, "saved_at": time.time()}
        with open(AHP_COOKIE_CACHE_FILE, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False)
        _active_update_machine_id_from_cookie(cookie)
    except Exception:
        pass


def _ahp_load_cookie_cache():
    """Đọc cookie từ cache file nếu còn hạn. Trả về cookie hoặc None."""
    try:
        if not os.path.exists(AHP_COOKIE_CACHE_FILE):
            return None
        with open(AHP_COOKIE_CACHE_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
        cookie = data.get("cookie", "")
        saved_at = data.get("saved_at", 0)
        if cookie and (time.time() - saved_at) < AHP_COOKIE_CACHE_TTL:
            return cookie
        return None
    except Exception:
        return None


def _ahp_clear_cookie_cache():
    try:
        if os.path.exists(AHP_COOKIE_CACHE_FILE):
            os.remove(AHP_COOKIE_CACHE_FILE)
    except Exception:
        pass


def _ahp_check_cookie_alive(cookie: str, proxies=None):
    """Return (True/False/None, reason). None means the check is inconclusive."""
    cookie = str(cookie or '').strip()
    if not re.search(r'(?:^|;\s*)c_user=\d+', cookie):
        return False, "missing_c_user"

    if not proxies:
        proxies = _ahp_get_proxy()
    if not proxies:
        return None, "no_proxy"

    session = requests.Session()
    session.trust_env = False
    session.proxies.update(proxies)
    session.headers.update({
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                      "AppleWebKit/537.36 (KHTML, like Gecko) "
                      "Chrome/143.0.0.0 Safari/537.36",
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Cookie": cookie,
    })

    try:
        response = session.get(
            "https://www.facebook.com/me",
            timeout=(10, 20),
            allow_redirects=False,
        )
    except requests.RequestException as exc:
        return None, f"connection_error:{type(exc).__name__}"
    finally:
        session.close()

    location = str(response.headers.get("Location", "") or '').lower()
    body = str(response.text or '').lower()

    if any(marker in location for marker in ("/login/", "login.php")):
        return False, "redirect_login"
    if 'id="login_form"' in body or 'name="login"' in body:
        return False, "login_form"
    if "/checkpoint/" in location or "/checkpoint/" in body:
        checkpoint_code = ahp_extract_checkpoint_code(location, body)
        return None, f"checkpoint:{checkpoint_code or 'unknown'}"
    if response.status_code == 200:
        return True, "authenticated_http_200"
    if response.status_code in (301, 302, 303, 307, 308) and location:
        return True, "authenticated_redirect"
    return None, f"http_{response.status_code}"


def _ahp_get_proxy(proxy_mode=None):
    """Lấy proxy bắt buộc cho Active và Ẩn/Hiện. Ưu tiên mode đã chọn, fallback sang mode còn lại."""
    if not proxy_mode:
        cfg = _active_load_config()
        proxy_mode = cfg.get("proxy_mode", "").strip()
    proxy_mode = str(proxy_mode or "").strip().lower() or "socknode"

    # Thử mode chính trước
    if proxy_mode == "socknode":
        try:
            proxies = build_socknode_proxies()
            if proxies:
                return proxies
        except Exception:
            pass
        # fallback sang thuecloud nếu socknode không có
        try:
            _, proxy_info, _ = get_proxy_from_global_settings("thuecloud")
            if proxy_info:
                proxy_http = str(proxy_info.get("http", "") or "").strip()
                if proxy_http:
                    return ci_build_static_proxy(proxy_http)
        except Exception:
            pass
        return None

    if proxy_mode == "thuecloud":
        try:
            _, proxy_info, _ = get_proxy_from_global_settings("thuecloud")
            if proxy_info:
                proxy_http = str(proxy_info.get("http", "") or "").strip()
                if proxy_http:
                    return ci_build_static_proxy(proxy_http)
        except Exception:
            pass
        # fallback sang socknode
        try:
            proxies = build_socknode_proxies()
            if proxies:
                return proxies
        except Exception:
            pass
        return None

    # mode lạ -> thử socknode rồi thuecloud
    try:
        proxies = build_socknode_proxies()
        if proxies:
            return proxies
    except Exception:
        pass
    try:
        _, proxy_info, _ = get_proxy_from_global_settings("thuecloud")
        if proxy_info:
            proxy_http = str(proxy_info.get("http", "") or "").strip()
            if proxy_http:
                return ci_build_static_proxy(proxy_http)
    except Exception:
        pass
    return None


def ahp_extract_cookie(raw_text: str) -> str:
    raw = str(raw_text or "").strip()
    if not raw:
        return ""

    if '|' in raw:
        for part in raw.split('|'):
            p = part.strip()
            if 'c_user=' in p:
                return p
    return raw if 'c_user=' in raw else ""


def ahp_build_page_cookie(base_cookie: str, page_id: str) -> str:
    cookie = str(base_cookie or '').strip()
    cookie = re.sub(r'\bi_user=\d+;?\s*', '', cookie)
    if cookie and not cookie.endswith(';'):
        cookie += ';'
    return f"i_user={page_id}; {cookie}" if cookie else f"i_user={page_id};"


def ahp_get_tokens_from_groups_create(cookie: str, proxies=None):
    user_id = get_user_id_from_cookie(cookie)
    if not user_id:
        return None, "Không tìm thấy c_user trong cookie"

    now_ts = time.time()
    cache_key = f"{user_id}:{cookie}"
    cached = AHP_TOKEN_CACHE.get(cache_key)
    if cached and (now_ts - cached.get('ts', 0) <= AHP_TOKEN_CACHE_TTL):
        return cached.get('tokens'), None

    # Active vừa xác thực chính cookie này và đã lưu đủ fb_dtsg/lsd/jazoest.
    # Tái sử dụng token đó cho cả page_cookie có thêm i_user, tránh gọi Facebook
    # lần nữa qua proxy và bị ConnectionError/ReadTimeout.
    _, active_tokens = _ahp_get_recent_active_session(cookie)
    if active_tokens:
        AHP_TOKEN_CACHE[cache_key] = {"tokens": active_tokens, "ts": now_ts}
        return active_tokens, None

    tokens, probe_info = _ahp_probe_session_tokens(cookie, proxies=proxies)
    if not tokens:
        return None, str((probe_info or {}).get("error") or "Không lấy được token Facebook")

    AHP_TOKEN_CACHE[cache_key] = {"tokens": tokens, "ts": now_ts}
    return tokens, None


def ahp_fetch_page_visibility_token(page_cookie: str, page_id: str, proxies=None) -> str | None:
    """Lấy PageVisibilityToken từ Facebook page settings để tránh lỗi 1357054."""
    headers = {
        'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/143.0.0.0 Safari/537.36',
        'Accept': 'text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8',
        'Accept-Language': 'vi,en-US;q=0.9,en;q=0.8',
        'Cookie': page_cookie,
        'sec-fetch-site': 'same-origin',
        'sec-fetch-mode': 'navigate',
        'sec-fetch-dest': 'document',
    }

    settings_urls = [
        f"https://www.facebook.com/{page_id}/settings/?tab=general",
        f"https://www.facebook.com/pages/settings/?page_id={page_id}",
    ]

    for url in settings_urls:
        try:
            if not proxies:
                continue
            kwargs = {"headers": headers, "timeout": 20, "allow_redirects": True, "proxies": proxies}
            resp = requests.get(url, **kwargs)
            if resp.status_code != 200:
                continue
            html = resp.text or ""

            # Tìm PageVisibilityToken trong HTML
            patterns = [
                r'"PageVisibilityToken"\s*:\s*"([^"]+)"',
                r'"page_visibility_token"\s*[:=]\s*"([^"]+)"',
                r'pageVisibilityToken["\s:=]+["\s]*([a-zA-Z0-9_-]+)',
            ]
            for pattern in patterns:
                m = re.search(pattern, html, re.IGNORECASE)
                if m and m.group(1):
                    return m.group(1)
        except Exception:
            continue

    return None


def ahp_build_graphql_headers(cookie: str, lsd: str, friendly_name: str):
    return {
        "authority": "www.facebook.com",
        "accept": "*/*",
        "accept-language": "en-US,en;q=0.9",
        "content-type": "application/x-www-form-urlencoded",
        "origin": "https://www.facebook.com",
        "referer": "https://www.facebook.com/publish_toggle_confirmation",
        "sec-ch-prefers-color-scheme": "dark",
        "sec-ch-ua": '"Google Chrome";v="143", "Chromium";v="143", "Not A(Brand";v="24"',
        "sec-ch-ua-full-version-list": '"Google Chrome";v="143.0.7499.194", "Chromium";v="143.0.7499.194", "Not A(Brand";v="24.0.0.0"',
        "sec-ch-ua-mobile": "?0",
        "sec-ch-ua-model": '""',
        "sec-ch-ua-platform": '"Windows"',
        "sec-ch-ua-platform-version": '"19.0.0"',
        "sec-fetch-dest": "empty",
        "sec-fetch-mode": "cors",
        "sec-fetch-site": "same-origin",
        "user-agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/143.0.0.0 Safari/537.36",
        "x-asbd-id": "359341",
        "x-fb-friendly-name": friendly_name,
        "x-fb-lsd": lsd,
        "cookie": cookie,
    }


def ahp_build_toggle_form(tokens: dict, page_id: str, friendly_name: str, doc_id: str, visibility_token: str | None = None):
    form = {
        "av": page_id,
        "__aaid": "0",
        "__user": page_id,
        "__a": "1",
        "dpr": "1",
        "fb_dtsg": tokens["fb_dtsg"],
        "jazoest": tokens["jazoest"],
        "lsd": tokens["lsd"],
        "__spin_r": "1032428035",
        "__spin_b": "trunk",
        "fb_api_caller_class": "RelayModern",
        "fb_api_req_friendly_name": friendly_name,
        "server_timestamps": "true",
        "doc_id": doc_id,
        "variables": json_lib.dumps({"profile_id": page_id}),
    }
    if visibility_token:
        form["PageVisibilityToken"] = visibility_token
    return form


def _ahp_is_expired_cookie_error(error) -> bool:
    message = str(error or "").strip().lower()
    return any(marker in message for marker in (
        "cookie hết hạn",
        "cookie expired",
        "session has expired",
        "session expired",
        "login required",
        "please log in",
        "please login",
        "đăng nhập lại",
        "bị đá login",
        "login_form",
        "login.php",
    ))


def _ahp_is_abusive_error(error) -> bool:
    return "abusive" in str(error or "").lower() or "otherwise disallowed" in str(error or "").lower()


def _ahp_relogin_and_retry_toggle(cookie, page_id, action, proxies, retry_count, reason):
    print(f"[AHP] Cookie expired during toggle ({reason}); logging in once...")
    fresh_cookie, fresh_err = _ahp_fresh_login(
        stale_cookie=cookie,
        reason=reason,
    )
    if not fresh_cookie:
        return {
            "success": False,
            "error": f"Cookie hết hạn! Login lại thất bại: {fresh_err or 'không rõ'}",
            "cookie_dead": True,
            "login_retry_failed": True,
        }

    result = ahp_toggle_page(
        fresh_cookie,
        page_id,
        action,
        proxies=proxies,
        source=source,
        _retries=retry_count + 1,
    )
    if not isinstance(result, dict):
        result = {"success": False, "error": "Kết quả retry toggle không hợp lệ"}
    result["cookie"] = fresh_cookie
    result["refreshed_cookie"] = fresh_cookie != str(cookie or "").strip()
    return result


def ahp_toggle_page(cookie: str, page_id: str, action: str, proxies=None, _retries=0, source=""):
    action = (action or '').strip().lower()
    if action not in ('unpublish', 'republish'):
        return {"success": False, "error": "action phải là unpublish hoặc republish"}

    source = str(source or 'unknown').strip()[:80] or 'unknown'
    print(f"[AHP TOGGLE] source={source} action={action} page_id={page_id} retry={_retries}")

    page_cookie = ahp_build_page_cookie(cookie, page_id)

    # Lấy token bằng page_cookie (có i_user=page_id) để fb_dtsg khớp context page
    tokens, token_err = ahp_get_tokens_from_groups_create(page_cookie, proxies=proxies)
    if token_err:
        if _ahp_is_expired_cookie_error(token_err):
            cookie_alive, check_reason = False, "token_page_login"
        else:
            cookie_alive, check_reason = _ahp_check_cookie_alive(cookie, proxies=proxies)
        if check_reason == "checkpoint:601051028565049" and _retries == 0:
            unlock_result = ahp_unlock_checkpoint_601(cookie, proxies=proxies)
            if unlock_result.get("success"):
                retry_cookie = str(unlock_result.get("cookie") or cookie).strip()
                time.sleep(1)
                return ahp_toggle_page(
                    retry_cookie,
                    page_id,
                    action,
                    proxies=proxies,
                    _retries=1,
                    source=source,
                )
            return {
                "success": False,
                "error": (
                    "Cookie bị checkpoint 601051028565049; "
                    f"core/unlock_dismiss.py chưa xử lý được ({unlock_result.get('status', 'unknown')})"
                ),
                "cookie_alive": None,
                "cookie_dead": bool(unlock_result.get("cookie_dead")),
                "checkpoint_code": "601051028565049",
            }
        if cookie_alive is False and _retries == 0:
            return _ahp_relogin_and_retry_toggle(
                cookie,
                page_id,
                action,
                proxies,
                _retries,
                check_reason,
            )
        if cookie_alive is False:
            return {
                "success": False,
                "error": token_err,
                "cookie_dead": True,
                "cookie_check": check_reason,
            }
        if cookie_alive is True:
            print(f"[AHP] Cookie is alive ({check_reason}); skip relogin after token error.")
        else:
            print(f"[AHP] Cookie state is inconclusive ({check_reason}); skip relogin.")
        return {
            "success": False,
            "error": token_err,
            "cookie_alive": cookie_alive,
            "cookie_check": check_reason,
        }

    if action == 'unpublish':
        friendly = AHP_UNPUBLISH_FRIENDLY_NAME
        doc_id = AHP_UNPUBLISH_DOC_ID
    else:
        friendly = AHP_REPUBLISH_FRIENDLY_NAME
        doc_id = AHP_REPUBLISH_DOC_ID

    headers = ahp_build_graphql_headers(page_cookie, tokens['lsd'], friendly)
    form = ahp_build_toggle_form(tokens, str(page_id), friendly, doc_id)

    # Retry cho lỗi mạng thoáng qua (RemoteDisconnected / SSLEOF / Max retries)
    # để giảm FAIL do SSL/proxy chập chờn như log [14/73] [15/73].
    last_exc = None
    resp = None
    body = ""
    for _attempt in range(AHP_TOGGLE_REQUEST_RETRIES + 1):
        try:
            if not proxies:
                return {"success": False, "error": "Không lấy được proxy socknode/thuecloud — không toggle page qua kết nối trực tiếp"}
            kwargs = {"headers": headers, "data": form, "timeout": 30, "proxies": proxies}
            resp = requests.post(AHP_URL_GRAPHQL, **kwargs)
            body = resp.text or ""
            last_exc = None
            break
        except Exception as e:
            last_exc = e
            msg = str(e).lower()
            transient = any(k in msg for k in (
                "remotedisconnected", "connection aborted", "ssl", "eof occurred",
                "unexpected_eof", "max retries", "connection reset", "timed out",
                "timeout", "connection broken", "chunkedencoding", "proxies",
            ))
            # requests hay bọc SSLError/ConnectionError nên coi như transient
            is_req_transient = isinstance(e, (
                requests.exceptions.ConnectionError,
                requests.exceptions.SSLError,
                requests.exceptions.ChunkedEncodingError,
                requests.exceptions.Timeout,
            ))
            should_retry = (transient or is_req_transient) and _attempt < AHP_TOGGLE_REQUEST_RETRIES
            if should_retry:
                sleep_s = 0.9 * (2 ** _attempt) + random.uniform(0, 0.5)
                print(f"[AHP TOGGLE] transient network fail attempt {_attempt+1}/{AHP_TOGGLE_REQUEST_RETRIES+1}: {e} -> retry sau {sleep_s:.1f}s")
                time.sleep(sleep_s)
                continue
            return {"success": False, "error": f"Lỗi request toggle: {e}"}
    if last_exc is not None:
        return {"success": False, "error": f"Lỗi request toggle: {last_exc}"}

    if body.startswith('for (;;);'):
        body = body[9:]

    try:
        payload = json_lib.loads(body)
    except Exception as e:
        if _retries == 0 and _ahp_is_expired_cookie_error(body):
            return _ahp_relogin_and_retry_toggle(
                cookie,
                page_id,
                action,
                proxies,
                _retries,
                "toggle_login_response",
            )
        preview = (body or '').replace('\n', ' ').replace('\r', ' ')[:220]
        return {
            "success": False,
            "error": f"Không parse được JSON toggle: {e}",
            "http_status": resp.status_code,
            "body_preview": preview,
        }

    err = payload.get('error') or payload.get('errors')
    if err:
        err_item = err[0] if isinstance(err, list) and err else err
        if isinstance(err_item, dict):
            code = err_item.get('code')
            subcode = err_item.get('error_subcode')
            msg = err_item.get('message') or err_item.get('summary') or 'Facebook trả lỗi khi toggle page'
            detail_base = f"{msg}"
            if code is not None:
                detail_base += f" (code={code}"
                if subcode:
                    detail_base += f", subcode={subcode}"
                detail_base += ")"

            if _retries == 0 and _ahp_is_expired_cookie_error(detail_base):
                return _ahp_relogin_and_retry_toggle(
                    cookie,
                    page_id,
                    action,
                    proxies,
                    _retries,
                    "toggle_graphql_expired",
                )

            if _retries == 0 and _ahp_is_abusive_error(detail_base):
                print("[AHP] abusive/disallowed -> relogin via login_app and retry once")
                return _ahp_relogin_and_retry_toggle(
                    cookie,
                    page_id,
                    action,
                    proxies,
                    _retries,
                    "toggle_graphql_abusive",
                )

            # Các mã lỗi token có thể retry được
            retryable_codes = (1357032, 1357054, 1357001, 1357004, 1357007)
            if code in retryable_codes and _retries == 0:
                # Retry 1 lần: chờ ngắn rồi lấy token mới
                import time as _time
                _time.sleep(1)
                return ahp_toggle_page(cookie, page_id, action, proxies=proxies, _retries=1, source=source)

            # Xử lý riêng cho một số mã
            if code == 1357054:
                detail = detail_base + " - Token phiên không khớp. Đã thử lấy PageVisibilityToken mới. Vui lòng thử lại."
                return {"success": False, "error": detail, "http_status": resp.status_code}

            return {"success": False, "error": detail_base, "http_status": resp.status_code}

        try:
            err_text = json_lib.dumps(err, ensure_ascii=False)
        except Exception:
            err_text = str(err)
        return {"success": False, "error": err_text, "http_status": resp.status_code}

    return {"success": True, "http_status": resp.status_code}


def _ahp_try_login_app(uid, password, two_fa_secret, proxy_str=""):
    """Login chính bằng login_app.py — chỉ cần uid/pass/2fa, không cần machine_id."""
    try:
        from core.login_app import FacebookAppLogin as AppLogin

        def _one_attempt(secret):
            app = AppLogin(
                username=uid,
                password=password,
                two2fa=secret or "",
                proxy=proxy_str or None,
                machine_id=None,
                random_device=True,
            )
            return app, app.login_until_success(max_fails=2, max_email_retries=1, delay=1.2)

        app, res = _one_attempt(two_fa_secret)
        # Nếu sai OTP do secret lệch (config nhầm ô) thì thử secret dự phòng:
        # machine_id trong config_active thực chất đang chứa secret cũ 5VMN...
        status = str(res.get("status") or "")
        is_otp_fail = "INVALID" in status or "CODE_REQUIRED" in status or "OTP" in status
        if res.get("status") != "SUCCESS" and is_otp_fail:
            alt = ""
            try:
                cfg2 = _active_load_config()
                alt = (cfg2.get("machine_id") or "").strip()
            except Exception:
                alt = ""
            looks_b32 = alt and len(alt) >= 16 and all(c in "ABCDEFGHIJKLMNOPQRSTUVWXYZ234567" for c in alt.upper().replace(" ","").replace("-",""))
            if looks_b32 and alt != (two_fa_secret or "").strip():
                print(f"[AHP] login_app OTP fail với secret cũ, thử lại bằng machine_id-as-2fa ({alt[:4]}...)")
                app2, res2 = _one_attempt(alt)
                if res2.get("status") == "SUCCESS":
                    app, res = app2, res2
                else:
                    # giữ res đầu để caller log, nhưng ghi chú thêm
                    res["_alt_attempt"] = res2.get("status")
        if res.get("status") == "SUCCESS":
            cookies = res.get("cookies", "") or res.get("cookies_dict", "")
            if isinstance(cookies, dict):
                parts = []
                for k in ("c_user", "xs", "fr", "datr", "sb"):
                    if k in cookies and cookies[k]:
                        parts.append(f"{k}={cookies[k]}")
                for k, v in cookies.items():
                    if k not in ("c_user", "xs", "fr", "datr", "sb") and v:
                        parts.append(f"{k}={v}")
                cookie = "; ".join(parts)
            else:
                cookie = str(cookies or "")
            # fallback: thử lấy từ session
            if (not cookie or "c_user=" not in cookie) and hasattr(app, "session"):
                try:
                    ck_parts = [f"{k}={v}" for k, v in app.session.cookies.items()]
                    if ck_parts:
                        cookie = "; ".join(ck_parts) if not cookie else cookie
                except Exception:
                    pass
            if cookie and "c_user=" in cookie:
                print("[AHP] login_app SUCCESS")
                return cookie, None
            return None, res.get("message") or "login_app không trả cookie"
        return None, res.get("message") or res.get("error") or f"login_app fail: {res.get('status')}"
    except Exception as e:
        return None, f"login_app exception: {e}"


def _ahp_try_login_legacy(uid, password, two_fa_secret, machine_id):
    """Fallback bằng Login2Fa khi login_app không được."""
    try:
        from core.login_2fa import FacebookLogin
        fb = FacebookLogin(
            uid_phone_mail=uid,
            password=password,
            twwwoo2fa=two_fa_secret if two_fa_secret else "",
            machine_id=machine_id if machine_id else None,
            convert_all_tokens=False,
        )
        result = fb.login()
        if not result.get('success'):
            error_msg = result.get('error', '') or result.get('error_user_msg', 'Login thất bại')
            return None, error_msg
        cookies_result = result.get('cookies', '')
        if isinstance(cookies_result, dict):
            cookie = cookies_result.get('string', '')
        elif isinstance(cookies_result, str):
            cookie = cookies_result
        else:
            cookie = ''
        if not isinstance(cookie, str) or not cookie.strip():
            return None, "Không lấy được cookie sau khi login (Login2Fa)"
        return cookie.strip(), None
    except Exception as e:
        return None, str(e)


def _ahp_fresh_login(stale_cookie="", reason="manual"):
    """Login once; concurrent retries reuse the cookie produced by the first request."""
    stale_cookie = str(stale_cookie or '').strip()

    with AHP_LOGIN_LOCK:
        cached_cookie = _ahp_load_cookie_cache()
        last_login_is_same_retry = (
            stale_cookie
            and cached_cookie
            and AHP_LAST_LOGIN.get("stale_cookie") == stale_cookie
            and AHP_LAST_LOGIN.get("cookie") == cached_cookie
            and (time.time() - float(AHP_LAST_LOGIN.get("at", 0) or 0)) < 60
        )
        if stale_cookie and cached_cookie and (
            cached_cookie != stale_cookie or last_login_is_same_retry
        ):
            print("[AHP] Another request already refreshed the cookie; reusing cache.")
            return cached_cookie, None

        if stale_cookie and cached_cookie == stale_cookie:
            _ahp_clear_cookie_cache()

        print(f"[AHP] Starting fresh login (reason={reason})...")
        cfg = _active_load_config()
        uid = cfg.get("uid", "").strip()
        password = cfg.get("password", "").strip()
        two_fa_secret = cfg.get("two_fa_secret", "").strip()
        machine_id = cfg.get("machine_id", "").strip()

        if not uid or not password:
            return None, "Thiếu UID/Password trong config Active Page"

        # Lấy proxy string nếu có để login_app dùng
        proxy_str = ""
        try:
            pd = _ahp_get_proxy()
            if pd:
                proxy_str = str(pd.get("http", "") or pd.get("https", "") or "")
                if proxy_str and "://" not in proxy_str:
                    proxy_str = "http://" + proxy_str
        except Exception:
            proxy_str = ""

        # Ưu tiên login_app (chỉ cần uid/pass/2fa, không cần machine_id)
        cookie, err = _ahp_try_login_app(uid, password, two_fa_secret, proxy_str=proxy_str)
        if cookie:
            _ahp_save_cookie_cache(cookie)
            AHP_LAST_LOGIN.update({"stale_cookie": stale_cookie, "cookie": cookie, "at": time.time()})
            return cookie, None
        print(f"[AHP] login_app failed ({err}); fallback Login2Fa...")

        cookie2, err2 = _ahp_try_login_legacy(uid, password, two_fa_secret, machine_id)
        if cookie2:
            _ahp_save_cookie_cache(cookie2)
            AHP_LAST_LOGIN.update({"stale_cookie": stale_cookie, "cookie": cookie2, "at": time.time()})
            return cookie2, None
        return None, err2 or err or "Login thất bại (cả login_app và Login2Fa)"


@app.route('/api/anhienpage/login', methods=['POST'])
@admin_required
def ahp_login_api():
    """Login mới để lấy cookie sạch cho Ẩn/Hiện Page, cập nhật cache."""
    cookie, err = _ahp_fresh_login()
    if err:
        return jsonify({"success": False, "error": err})
    # Trả kèm datr để frontend tự điền vào ô Machine ID
    _datr = _active_update_machine_id_from_cookie(cookie)
    return jsonify({"success": True, "cookie": cookie, "cached": False, "datr": _datr, "machine_id": _datr})


@app.route('/api/anhienpage/get-cached-cookie', methods=['POST'])
@admin_required
def ahp_get_cached_cookie_api():
    """Chỉ đọc cookie từ cache (không login)."""
    cached = _ahp_load_cookie_cache()
    if cached:
        return jsonify({"success": True, "cookie": cached, "cached": True})
    return jsonify({"success": False, "error": "Không có cookie cache"})


@app.route('/api/anhienpage/save-cookie-cache', methods=['POST'])
@admin_required
def ahp_save_cookie_cache_api():
    """Lưu cookie người dùng dán vào cache AHP."""
    data = request.json or {}
    cookie = ahp_extract_cookie(data.get("cookie", ""))
    if not cookie:
        return jsonify({
            "success": False,
            "error": "Cookie không hợp lệ (cần có c_user=)"
        }), 400
    _ahp_save_cookie_cache(cookie)
    datr = _active_update_machine_id_from_cookie(cookie)
    return jsonify({"success": True, "cookie": cookie, "datr": datr, "machine_id": datr})


@app.route('/api/anhienpage/clear-cache', methods=['POST'])
@admin_required
def ahp_clear_cache_api():
    """Xóa cookie cache."""
    try:
        _ahp_clear_cookie_cache()
        return jsonify({"success": True})
    except Exception as e:
        return jsonify({"success": False, "error": str(e)})


@app.route('/api/anhienpage/unlock-cookie', methods=['POST'])
@admin_required
def ahp_unlock_cookie_api():
    """Dismiss checkpoint 601051028565049 when the cookie is actually checkpointed."""
    data = request.json or {}
    cookie = str(data.get('cookie', '') or '').strip()
    if not cookie:
        return jsonify({"success": False, "error": "Thiếu cookie"})
    result = ahp_unlock_checkpoint_601(cookie, proxies=_ahp_get_proxy())
    if result.get("success"):
        status = str(result.get("status") or "")
        message = (
            "Cookie không có checkpoint, không cần unlock"
            if status == "not_required"
            else "Đã xử lý checkpoint cookie"
        )
        return jsonify({
            "success": True,
            "message": message,
            "status": status,
            "cookie": result.get("cookie") or cookie,
        })
    return jsonify({
        "success": False,
        "error": f"Unlock checkpoint thất bại ({result.get('status', 'unknown')})",
        "status": result.get("status"),
        "cookie_dead": bool(result.get("cookie_dead")),
    })


AHP_SAVED_PROFILES_FILE = os.path.join("config_all", "ahp_saved_profiles.json")
AHP_SAVED_PROFILES_LOCK = threading.Lock()


def _ahp_save_profiles_cache(profiles):
    try:
        os.makedirs(os.path.dirname(AHP_SAVED_PROFILES_FILE), exist_ok=True)
        payload = {
            "saved_at": time.time(),
            "profiles": profiles if isinstance(profiles, list) else [],
        }
        with AHP_SAVED_PROFILES_LOCK:
            with open(AHP_SAVED_PROFILES_FILE, "w", encoding="utf-8") as f:
                json.dump(payload, f, ensure_ascii=False, indent=2)
    except Exception as error:
        print(f"[AHP] Không lưu được danh sách page: {error}")


def _ahp_load_profiles_cache():
    try:
        if not os.path.exists(AHP_SAVED_PROFILES_FILE):
            return []
        with AHP_SAVED_PROFILES_LOCK:
            with open(AHP_SAVED_PROFILES_FILE, "r", encoding="utf-8") as f:
                payload = json.load(f)
        profiles = payload.get("profiles") if isinstance(payload, dict) else []
        return profiles if isinstance(profiles, list) else []
    except Exception as error:
        print(f"[AHP] Không đọc được danh sách page đã lưu: {error}")
        return []


@app.route('/api/anhienpage/get-saved-profiles', methods=['POST'])
@admin_required
def ahp_get_saved_profiles_api():
    profiles = _ahp_load_profiles_cache()
    return jsonify({"success": bool(profiles), "profiles": profiles})


@app.route('/api/anhienpage/load-profiles', methods=['POST'])
@admin_required
def ahp_load_profiles_api():
    data = request.json or {}
    cookie_input = data.get('cookie', '')
    cookie = ahp_extract_cookie(cookie_input)

    if not cookie:
        cookie = _ahp_load_cookie_cache()

    if not cookie:
        return jsonify({"success": False, "error": "Cookie không hợp lệ (cần có c_user=). Vui lòng lấy danh sách page trước."})

    # Lấy proxy để truy cập Facebook web
    cfg = _active_load_config()
    proxy_mode = cfg.get("proxy_mode", "").strip()
    proxy_dict = _ahp_get_proxy(proxy_mode)

    # Active runs immediately before this endpoint and may have refreshed the
    # login cookie. Keep the page request on that exact cookie/session.
    active_cookie, _ = _ahp_get_recent_active_session(cookie)
    if active_cookie:
        cookie = active_cookie
        _ahp_save_cookie_cache(cookie)

    original_cookie = cookie
    if not proxy_dict:
        return jsonify({"success": False, "error": "Không lấy được proxy socknode/thuecloud — kiểm tra cấu hình proxy trước khi tải danh sách Page."})
    profiles, error = get_all_profiles_from_cookie(cookie, proxies=proxy_dict)
    refreshed_cookie = False
    retry_error = None

    # Never infer a dead cookie from a parse/proxy error. Confirm it first.
    if error:
        if "Cookie hết hạn" in str(error):
            cookie_alive, check_reason = False, "token_page_login"
        else:
            cookie_alive, check_reason = _ahp_check_cookie_alive(cookie, proxies=proxy_dict)
        if cookie_alive is False:
            retry_error = error
            print(f"[AHP] Cookie confirmed dead ({check_reason}); logging in once...")
            cookie, login_err = _ahp_fresh_login(
                stale_cookie=original_cookie,
                reason=check_reason,
            )
            if login_err:
                return jsonify({
                    "success": False,
                    "error": f"Cookie hết hạn! {login_err}",
                    "cookie_dead": True,
                    "login_retry_failed": True,
                })
            refreshed_cookie = bool(cookie and cookie != original_cookie)
            profiles, error = get_all_profiles_from_cookie(cookie, proxies=proxy_dict)
            if error:
                return jsonify({
                    "success": False,
                    "error": error,
                    "cookie_dead": True,
                    "cookie": cookie,
                    "refreshed_cookie": refreshed_cookie,
                    "retry_error": retry_error,
                })
        elif cookie_alive is True:
            print(f"[AHP] Cookie is alive ({check_reason}); skip relogin after profile error.")
        else:
            print(f"[AHP] Cookie state is inconclusive ({check_reason}); skip relogin.")

    if error:
        return jsonify({
            "success": False,
            "error": error,
            "cookie_alive": cookie_alive,
            "cookie_check": check_reason,
        })

    profiles = profiles or []
    formatted = []
    for p in profiles:
        formatted.append({
            "id": str(p.get('id') or ''),
            "name": p.get('name') or '',
            "typename": p.get('typename') or '',
            "delegate_page_id": p.get('delegate_page_id') or '',
        })
    _ahp_save_profiles_cache(formatted)

    return jsonify({"success": True, "profiles": formatted, "cookie": cookie, "refreshed_cookie": refreshed_cookie})


@app.route('/api/anhienpage/toggle', methods=['POST'])
@admin_required
def ahp_toggle_api():
    data = request.json or {}
    cookie_input = data.get('cookie', '')
    page_id = str(data.get('page_id', '')).strip()
    action = str(data.get('action', '')).strip().lower()

    cookie = ahp_extract_cookie(cookie_input)
    if not cookie:
        cookie = _ahp_load_cookie_cache()
    if not cookie:
        return jsonify({"success": False, "error": "Cookie không hợp lệ (cần có c_user=). Vui lòng lấy danh sách page trước."})
    if not page_id:
        return jsonify({"success": False, "error": "Thiếu page_id"})

    source = str(data.get('source') or 'api').strip()[:80] or 'api'
    proxy_dict = _ahp_get_proxy()
    if not proxy_dict:
        return jsonify({"success": False, "error": "Không lấy được proxy socknode/thuecloud — kiểm tra cấu hình proxy trước khi ẩn/hiện page."})
    result = ahp_toggle_page(cookie, page_id, action, proxies=proxy_dict, source=source)
    return jsonify(result)


@app.route('/api/anhienpage/check-status', methods=['POST'])
@admin_required
def ahp_check_status_api():
    """Kiểm tra trạng thái ẩn/hiện của các page bằng graph.facebook.com/{id}/picture?redirect=false — bắt buộc qua proxy."""
    data = request.json or {}
    page_ids = data.get('page_ids', [])
    cookie_input = str(data.get('cookie', '') or '').strip()
    use_login_cookie = bool(data.get('use_login_cookie'))

    if not page_ids or not isinstance(page_ids, list):
        return jsonify({"success": False, "error": "Thiếu page_ids"})

    proxy_dict = _ahp_get_proxy()
    if not proxy_dict:
        return jsonify({"success": False, "error": "Không lấy được proxy socknode/thuecloud — không check trạng thái page qua kết nối trực tiếp"})

    cookie = ""
    if use_login_cookie:
        cookie = ahp_extract_cookie(cookie_input) if cookie_input else _ahp_load_cookie_cache()
    else:
        cookie = cl_get_best_cookie() or cl_get_cookie_for_worker(0)
        if not cookie:
            cl_refresh_cookie_pool_direct(1)
            cookie = cl_get_best_cookie() or cl_get_cookie_for_worker(0)

    results = {}

    def check_one(pid):
        try:
            headers = {
                "accept": "application/json, text/plain, */*",
                "cache-control": "no-cache",
                "pragma": "no-cache",
                "referer": "https://www.facebook.com/",
                "user-agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/149.0.0.0 Safari/537.36",
            }
            if cookie:
                headers["cookie"] = cookie
            resp = requests.get(
                f"https://graph.facebook.com/{pid}/picture?redirect=false",
                headers=headers,
                timeout=10,
                proxies=proxy_dict,
            )
            if resp.status_code != 200:
                results[pid] = "hidden"
                return
            j = resp.json()
            d = j.get("data", {}) if isinstance(j, dict) else {}
            # die(ẩn) = không có height/width, url là gif static; live(hiện) = có height/width
            h = d.get("height")
            w = d.get("width")
            if h or w:
                results[pid] = "visible"
            else:
                results[pid] = "hidden"
        except Exception:
            results[pid] = "hidden"

    threads = []
    for pid in page_ids:
        pid = str(pid).strip()
        if not pid:
            continue
        t = threading.Thread(target=check_one, args=(pid,))
        threads.append(t)
        t.start()

    for t in threads:
        t.join(timeout=15)

    return jsonify({"success": True, "statuses": results})


@app.route('/api/ahp/check-link-live-location', methods=['POST'])
@admin_required
def ahp_check_link_live_location():
    """Chỉ lấy page_id từ Location header (HEAD redirect), không check live/dead."""
    data = request.json or {}
    cookie_input = data.get('cookie', '')
    link_url = data.get('link_url', '').strip()

    if not link_url:
        return jsonify({"success": False, "error": "Thiếu link_url"})
    if not link_url.startswith('http'):
        link_url = 'https://' + link_url

    cookie = ahp_extract_cookie(cookie_input)
    if not cookie:
        return jsonify({"success": False, "error": "Cookie không hợp lệ"})
    proxy_dict = _ahp_get_proxy()
    if not proxy_dict:
        return jsonify({"success": False, "error": "Không lấy được proxy socknode/thuecloud — không check link qua kết nối trực tiếp"})

    try:
        from curl_cffi.requests import Session as CurlSession
        from urllib.parse import parse_qs as _parse_qs, urlparse as _urlparse

        session = CurlSession(impersonate="chrome")
        if proxy_dict:
            session.proxies.update(proxy_dict)
        session.headers["User-Agent"] = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/148.0.0.0 Safari/537.36"
        session.headers["Accept"] = "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8"
        session.headers["Accept-Language"] = "en-US,en;q=0.5"
        session.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
        session.headers["DPR"] = "0.6666666666666"
        session.headers["sec-ch-prefers-color-scheme"] = "dark"
        session.headers["sec-ch-ua"] = '"Chromium";v="148", "Google Chrome";v="148", "Not/A)Brand";v="99"'
        session.headers["sec-ch-ua-full-version-list"] = '"Chromium";v="148.0.7778.168", "Google Chrome";v="148.0.7778.168", "Not/A)Brand";v="99.0.0.0"'
        session.headers["sec-ch-ua-mobile"] = "?0"
        session.headers["sec-ch-ua-model"] = '""'
        session.headers["sec-ch-ua-platform"] = '"Windows"'
        session.headers["sec-ch-ua-platform-version"] = '"19.0.0"'
        session.headers["upgrade-insecure-requests"] = "1"
        session.headers["viewport-width"] = "1343"
        session.headers["Cookie"] = cookie

        resp = session.get(link_url, allow_redirects=False, timeout=20)
        resp_url = getattr(resp, "url", "") or ""
        location = resp.headers.get("Location", "") or ""

        page_id = ""
        if resp.status_code == 301 or resp.status_code == 302:
            redirect_url = location
            parsed = _urlparse(redirect_url)
            params = _parse_qs(parsed.query)

            if "/photo/" in redirect_url:
                resp2 = session.get(redirect_url, allow_redirects=False, timeout=20)
                html = resp2.text or ""
                owner_match = re.search(r'"owner"\s*:\s*\{[^}]*"id"\s*:\s*"(\d+)"', html)
                page_id = owner_match.group(1) if owner_match else ""
            else:
                page_id = params.get("id", [""])[0]
        else:
            # Không có redirect → fetch thường để lấy HTML rồi trích uid
            resp2 = session.get(link_url, timeout=20)
            html = resp2.text or ""

            # Thử trích page uid từ HTML
            owner_match = re.search(r'"owner"\s*:\s*\{[^}]*"id"\s*:\s*"(\d+)"', html)
            if owner_match:
                page_id = owner_match.group(1)
            else:
                # Thử các pattern khác trong HTML
                m = re.search(r'"pageID"\s*:\s*"(\d+)"', html)
                if m:
                    page_id = m.group(1)
                else:
                    m = re.search(r'"id"\s*:\s*"(\d{10,16})"\s*,\s*"name"\s*:\s*"[^"]*"\s*,\s*"url"\s*:\s*"[^"]*facebook\.com', html)
                    if m:
                        page_id = m.group(1)

        if not page_id:
            return jsonify({"success": False, "error": f"Không trích được page_id từ URL: {resp_url[:150]}", "location": location, "final_url": resp_url})

        return jsonify({"success": True, "page_id": page_id, "location": location, "final_url": resp_url})

    except Exception as e:
        return jsonify({"success": False, "error": f"Lỗi: {str(e)}"})


def ahp_normalize_link_url(link_url: str) -> str:
    raw = str(link_url or '').strip()
    if not raw:
        return ''
    if not raw.startswith('http'):
        raw = 'https://' + raw

    try:
        parsed = urllib.parse.urlparse(raw)
        qs = urllib.parse.parse_qs(parsed.query)
        comment_id = str(qs.get('comment_id', [''])[0]).strip()
        if comment_id and re.fullmatch(r'\d{6,20}', comment_id):
            # Comment điều hướng: link gốc https://www.facebook.com/<page>/posts/...?comment_id=xxx
            # phải tách thành https://www.facebook.com/{comment_id} để lấy đúng page_id
            return f"https://www.facebook.com/{comment_id}"
        # fallback: nếu chỉ có ?id=xxx (post_id) cũng tách tương tự
        post_id = str(qs.get('id', [''])[0]).strip()
        if post_id and re.fullmatch(r'\d{6,20}', post_id) and not parsed.path.strip('/'):
            return f"https://www.facebook.com/{post_id}"
    except Exception:
        pass

    return raw



def ahp_build_curl_session(cookie: str, proxy_dict=None):
    """Build a curl_cffi Session with Chrome impersonation headers."""
    session = CurlSession(impersonate="chrome")
    session.headers["User-Agent"] = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/148.0.0.0 Safari/537.36"
    session.headers["Accept"] = "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8"
    session.headers["Accept-Language"] = "en-US,en;q=0.5"
    session.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    session.headers["DPR"] = "0.6666666666666"
    session.headers["sec-ch-prefers-color-scheme"] = "dark"
    session.headers["sec-ch-ua"] = '"Chromium";v="148", "Google Chrome";v="148", "Not/A)Brand";v="99"'
    session.headers["sec-ch-ua-full-version-list"] = '"Chromium";v="148.0.7778.168", "Google Chrome";v="148.0.7778.168", "Not/A)Brand";v="99.0.0.0"'
    session.headers["sec-ch-ua-mobile"] = "?0"
    session.headers["sec-ch-ua-model"] = '""'
    session.headers["sec-ch-ua-platform"] = '"Windows"'
    session.headers["sec-ch-ua-platform-version"] = '"19.0.0"'
    session.headers["upgrade-insecure-requests"] = "1"
    session.headers["viewport-width"] = "1343"
    if cookie:
        session.headers["Cookie"] = cookie
    if proxy_dict:
        session.proxies.update(proxy_dict)
    return session


def ahp_build_cookie_session(cookie: str, proxy_dict=None):
    session = requests.Session()
    if proxy_dict:
        session.proxies.update(proxy_dict)

    jar = requests.cookies.RequestsCookieJar()
    for c in str(cookie or '').split(';'):
        if '=' in c:
            n, v = c.split('=', 1)
            jar.set(n.strip(), v.strip())
    session.cookies = jar
    return session



def ahp_extract_page_id_from_cookie(cookie: str, link_url: str, proxy_dict=None, _checkpoint_retry=False):
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/148.0.0.0 Safari/537.36",
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "en-US,en;q=0.5",
        "Referrer-Policy": "strict-origin-when-cross-origin",
        "DPR": "0.6666666666666",
        "sec-ch-prefers-color-scheme": "dark",
        "sec-ch-ua": '"Chromium";v="148", "Google Chrome";v="148", "Not/A)Brand";v="99"',
        "sec-ch-ua-full-version-list": '"Chromium";v="148.0.7778.168", "Google Chrome";v="148.0.7778.168", "Not/A)Brand";v="99.0.0.0"',
        "sec-ch-ua-mobile": "?0",
        "sec-ch-ua-model": '""',
        "sec-ch-ua-platform": '"Windows"',
        "sec-ch-ua-platform-version": '"19.0.0"',
        "upgrade-insecure-requests": "1",
        "viewport-width": "1343",
    }

    session = ahp_build_cookie_session(cookie, proxy_dict=proxy_dict)

    def _extract_id_from_query(target_url: str):
        if not target_url:
            return None
        parsed = urllib.parse.urlparse(target_url)
        qs = urllib.parse.parse_qs(parsed.query)
        val = str(qs.get('id', [''])[0]).strip()
        if val and re.fullmatch(r'\d+', val):
            return val
        return None

    def _extract_page_id_from_html(html: str):
        if not html:
            return None

        candidates = []
        for pattern in [
            r'"pageID"\s*:\s*"(\d+)"',
            r'"profileOwner"\s*:\s*"(\d+)"',
            r'"owner"\s*:\s*\{[^}]*"id"\s*:\s*"(\d+)"',
            r'"actorID"\s*:\s*"(\d+)"',
            r'"userID":"(\d+)"',
        ]:
            matches = re.findall(pattern, html)
            for match in matches:
                if match and match not in candidates:
                    candidates.append(match)

        for candidate in candidates:
            if str(candidate).startswith('615'):
                return candidate

        return candidates[0] if candidates else None

    try:
        response = session.get(link_url, headers=headers, allow_redirects=False, timeout=20)
    except requests.exceptions.Timeout:
        return {"success": False, "error": "Timeout khi lấy page_id", "cookie_dead": False}
    except Exception as e:
        return {"success": False, "error": f"Lỗi: {str(e)}", "cookie_dead": False}

    redirect_url = response.headers.get('Location', '') or ''
    final_url = getattr(response, 'url', '') or link_url
    checkpoint_code = ahp_extract_checkpoint_code(
        redirect_url,
        final_url,
        response.text or '',
    )

    for candidate in (redirect_url, final_url):
        candidate_lower = candidate.lower()
        if '/checkpoint/' in candidate_lower:
            if checkpoint_code == "601051028565049" and not _checkpoint_retry:
                unlock_result = ahp_unlock_checkpoint_601(cookie, proxies=proxy_dict)
                if unlock_result.get("success"):
                    retry_cookie = str(unlock_result.get("cookie") or cookie).strip()
                    time.sleep(1)
                    return ahp_extract_page_id_from_cookie(
                        retry_cookie,
                        link_url,
                        proxy_dict=proxy_dict,
                        _checkpoint_retry=True,
                    )
            return {
                "success": False,
                "error": f"Cookie bị checkpoint {checkpoint_code or 'unknown'}",
                "cookie_dead": False,
                "checkpoint_code": checkpoint_code,
                "normalized_url": link_url,
                "location": redirect_url,
                "final_url": final_url,
            }
        if '/login/' in candidate_lower or 'login.php' in candidate_lower:
            return {
                "success": False,
                "error": f"Cookie die — redirect về {candidate[:150]}",
                "cookie_dead": True,
                "normalized_url": link_url,
                "location": redirect_url,
                "final_url": final_url,
            }

    page_id = None
    photo_html_checked = False

    if redirect_url:
        if '/photo/' in redirect_url:
            photo_html_checked = True
            try:
                response2 = session.get(redirect_url, headers=headers, allow_redirects=False, timeout=20)
                html = response2.text or ''
                owner_match = re.search(r'"owner"\s*:\s*\{[^}]*"id"\s*:\s*"(\d+)"', html)
                if owner_match:
                    page_id = owner_match.group(1)
            except Exception:
                pass
        else:
            page_id = _extract_id_from_query(redirect_url)

    if not page_id:
        page_id = _extract_id_from_query(final_url)

    if not page_id:
        try:
            response3 = session.get(final_url, headers=headers, timeout=20)
            html = response3.text or ''
            page_id = _extract_page_id_from_html(html)
        except Exception:
            pass

    if not page_id:
        try:
            response4 = session.get(link_url, headers=headers, timeout=20)
            html = response4.text or ''
            page_id = _extract_page_id_from_html(html)
        except Exception:
            pass

    if not page_id:
        return {
            "success": True,
            "page_id": None,
            "is_valid_page_id": False,
            "normalized_url": link_url,
            "location": redirect_url,
            "final_url": final_url,
            "photo_html_checked": photo_html_checked,
            "error": f"Không trích được page_id từ Location='{redirect_url[:150]}' hoặc URL='{final_url[:150]}'",
        }

    return {
        "success": True,
        "page_id": page_id,
        "is_valid_page_id": re.match(r'^\d{10,16}$', str(page_id)) is not None,
        "normalized_url": link_url,
        "location": redirect_url,
        "final_url": final_url,
        "photo_html_checked": photo_html_checked,
    }


@app.route('/api/ahp/get-uid-from-cookie', methods=['POST'])
@admin_required
def ahp_get_uid_from_cookie():
    """Lấy page_id/page_uid từ URL bằng cookie. Delegate sang ahp_extract_uid_from_link."""
    data = request.json or {}
    cookie_input = data.get('cookie', '')
    link_url = data.get('link_url', '').strip()

    if not link_url:
        return jsonify({"success": False, "error": "Thiếu link_url"})

    cookie, login_err, relogin_applied = _ahp_get_cookie_or_relogin(cookie_input, reason="ahp_get_uid_missing_cookie")
    if not cookie:
        return jsonify({"success": False, "error": f"Cookie die — login lại thất bại: {login_err}", "cookie_dead": True})

    result = ahp_extract_uid_from_link_internal(cookie, link_url)
    if not result.get("success") and result.get("cookie_dead") and not relogin_applied:
        fresh_cookie, fresh_err = _ahp_fresh_login(stale_cookie=cookie, reason="ahp_get_uid_cookie_dead")
        if fresh_cookie:
            result = ahp_extract_uid_from_link_internal(fresh_cookie, link_url)
            result["fresh_login_applied"] = True
            relogin_applied = True
        else:
            result["fresh_login_failed"] = True
            result["fresh_login_error"] = fresh_err or "không rõ"
    result["fresh_login_applied"] = bool(result.get("fresh_login_applied") or relogin_applied)
    return jsonify(result)


@app.route('/api/ahp/check-link-live', methods=['POST'])
@admin_required
def ahp_check_link_live():
    """
    Bước 1: Dùng cookie + GET redirect để lấy page_id thực.
    Bước 2: Dùng Graph API /picture?redirect=false để check live/dead.
    - Có height + width -> LIVE
    - Chỉ có is_silhouette (không height/width) -> DEAD
    """
    data = request.json or {}
    cookie_input = data.get('cookie', '')
    link_url = data.get('link_url', '').strip()

    if not link_url:
        return jsonify({"success": False, "error": "Thiếu link_url", "is_valid_page_id": False})

    cookie = ahp_extract_cookie(cookie_input)
    if not cookie:
        return jsonify({"success": False, "error": "Cookie không hợp lệ", "is_valid_page_id": False})

    proxy_dict = _ahp_get_proxy()
    if not proxy_dict:
        return jsonify({"success": False, "error": "Không lấy được proxy socknode/thuecloud — không check link qua kết nối trực tiếp", "is_valid_page_id": False})
    resolve_result = ahp_extract_uid_from_link_internal(cookie, link_url)

    if resolve_result.get('success') is False:
        return jsonify({
            "success": False,
            "page_id": None,
            "live": None,
            "is_valid_page_id": False,
            "normalized_url": resolve_result.get('normalized_url', ''),
            "location": resolve_result.get('location', ''),
            "final_url": resolve_result.get('final_url', ''),
            "error": resolve_result.get('error', 'Không lấy được page_id'),
        })

    page_id = resolve_result.get('page_id')
    if not page_id:
        return jsonify({
            "success": True,
            "live": None,
            "page_id": None,
            "is_valid_page_id": False,
            "normalized_url": resolve_result.get('normalized_url', ''),
            "location": resolve_result.get('location', ''),
            "final_url": resolve_result.get('final_url', ''),
            "error": resolve_result.get('error', 'Không trích được page_id'),
        })

    graph_headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/147.0.0.0 Safari/537.36",
        "Accept": "*/*",
        "Accept-Language": "en-US,en;q=0.9,vi;q=0.8",
        "Referer": "https://www.facebook.com/",
    }

    graph_url = f"https://graph.facebook.com/{page_id}/picture?redirect=false"

    try:
        session2 = ahp_build_cookie_session(cookie, proxy_dict=proxy_dict)
        resp2 = session2.get(graph_url, headers=graph_headers, timeout=20)

        if resp2.status_code != 200:
            return jsonify({
                "success": True,
                "page_id": page_id,
                "live": False,
                "is_valid_page_id": False,
                "normalized_url": resolve_result.get('normalized_url', ''),
                "location": resolve_result.get('location', ''),
                "final_url": resolve_result.get('final_url', ''),
                "error": f"Graph HTTP {resp2.status_code}"
            })

        json_data = resp2.json()
        data_obj = json_data.get("data", {})
        has_height = "height" in data_obj
        has_width = "width" in data_obj
        live = has_height and has_width
        is_valid_page_id = re.match(r'^\d{10,16}$', str(page_id)) is not None

        return jsonify({
            "success": True,
            "page_id": page_id,
            "live": live,
            "is_valid_page_id": is_valid_page_id,
            "normalized_url": resolve_result.get('normalized_url', ''),
            "location": resolve_result.get('location', ''),
            "final_url": resolve_result.get('final_url', ''),
            "photo_html_checked": resolve_result.get('photo_html_checked', False),
            "debug": {
                "has_height": has_height,
                "has_width": has_width,
                "is_silhouette": data_obj.get("is_silhouette", True),
                "url": data_obj.get("url", ""),
            }
        })

    except requests.exceptions.Timeout:
        return jsonify({"success": True, "page_id": page_id, "live": False, "is_valid_page_id": False, "error": "Timeout Graph API"})
    except Exception as e:
        return jsonify({"success": True, "page_id": page_id, "live": False, "is_valid_page_id": False, "error": str(e)})


def ahp_extract_uid_from_link_internal(cookie: str, link_url: str):
    """
    Core logic to extract page_id from a Facebook link.
    Ưu tiên dùng get_uid_page_comment chuẩn trước; nếu page đang ẩn không lấy được mới fallback sang cookie session.
    """
    try:
        info = get_uid_page_comment(link_url)
        uid_from_comment = str((info or {}).get("uid_page") or "").strip()
        if uid_from_comment and uid_from_comment != "0":
            return {
                "success": True,
                "page_id": uid_from_comment,
                "uid_page": uid_from_comment,
                "normalized_url": info.get("input") or link_url,
                "location": info.get("full_url") or link_url,
                "final_url": info.get("full_url") or link_url,
                "info": info,
            }
    except Exception:
        pass

    # Đồng bộ normalize: mọi link vào đây đều tách comment_id -> https://www.facebook.com/{comment_id}
    # để tránh rơi vào nhánh page_id == c_user do giữ nguyên ?comment_id=...
    try:
        link_url = ahp_normalize_link_url(link_url)
    except Exception:
        pass
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/148.0.0.0 Safari/537.36",
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "en-US,en;q=0.5",
        "Referrer-Policy": "strict-origin-when-cross-origin",
        "DPR": "0.6666666666666",
        "sec-ch-prefers-color-scheme": "dark",
        "sec-ch-ua": '"Chromium";v="148", "Google Chrome";v="148", "Not/A)Brand";v="99"',
        "sec-ch-ua-full-version-list": '"Chromium";v="148.0.7778.168", "Google Chrome";v="148.0.7778.168", "Not/A)Brand";v="99.0.0.0"',
        "sec-ch-ua-mobile": "?0",
        "sec-ch-ua-model": '""',
        "sec-ch-ua-platform": '"Windows"',
        "sec-ch-ua-platform-version": '"19.0.0"',
        "upgrade-insecure-requests": "1",
        "viewport-width": "1343",
    }

    c_user_match = re.search(r'c_user=(\d+)', str(cookie or ''))
    c_user = c_user_match.group(1) if c_user_match else ""

    def _extract_id_from_redirect(target_url):
        if not target_url:
            return None
        try:
            from urllib.parse import urlparse, parse_qs
            parsed = urlparse(target_url)
            qs = parse_qs(parsed.query)
            val = qs.get('id', [''])[0].strip()
            if val and re.fullmatch(r'\d+', val):
                return val
        except Exception:
            pass
        return None

    def _extract_page_id_from_html(html):
        if not html:
            return None

        candidates = []
        for pattern in [
            r'"pageID"\s*:\s*"(\d+)"',
            r'"profileOwner"\s*:\s*"(\d+)"',
            r'"owner"\s*:\s*\{[^}]*"id"\s*:\s*"(\d+)"',
            r'"actorID"\s*:\s*"(\d+)"',
            r'"userID":"(\d+)"',
        ]:
            matches = re.findall(pattern, html)
            for match in matches:
                if match and match != "0" and match != c_user and match not in candidates:
                    candidates.append(match)

        for candidate in candidates:
            if str(candidate).startswith('615'):
                return candidate

        return candidates[0] if candidates else None

    def _resolve_page_id_once(current_cookie):
        proxy_dict = _ahp_get_proxy()
        if not proxy_dict:
            return {"success": False, "error": "Không lấy được proxy socknode/thuecloud — không lấy UID page qua kết nối trực tiếp", "page_id": None}
        session = ahp_build_curl_session(current_cookie, proxy_dict=proxy_dict)

        try:
            response = session.get(link_url, allow_redirects=False, timeout=20)
        except Exception as e:
            err_str = str(e).lower()
            if 'timeout' in err_str or 'timed out' in err_str:
                return {"success": False, "error": "Timeout khi lấy page_id", "page_id": None}
            return {"success": False, "error": str(e), "page_id": None}

        redirect_url = response.headers.get('Location', '') or ''
        final_url = getattr(response, 'url', '') or link_url
        checkpoint_code = ahp_extract_checkpoint_code(redirect_url, final_url, response.text or '')

        for candidate in (redirect_url, final_url):
            candidate_lower = candidate.lower()
            if '/checkpoint/' in candidate_lower:
                return {
                    "success": False,
                    "error": f"Cookie bị checkpoint {checkpoint_code or 'unknown'}",
                    "cookie_dead": False,
                    "checkpoint_code": checkpoint_code,
                    "page_id": None,
                }
            if '/login/' in candidate_lower or 'login.php' in candidate_lower:
                return {
                    "success": False,
                    "error": f"Cookie die — redirect về {candidate[:150]}",
                    "cookie_dead": True,
                    "checkpoint_code": checkpoint_code,
                    "page_id": None,
                }

        page_id = None
        photo_html_checked = False
        html_snapshots = [response.text or '']

        if redirect_url:
            if '/photo/' in redirect_url:
                photo_html_checked = True
                try:
                    response2 = session.get(redirect_url, allow_redirects=False, timeout=20)
                    html = response2.text or ''
                    html_snapshots.append(html)
                    owner_match = re.search(r'"owner"\s*:\s*\{[^}]*"id"\s*:\s*"(\d+)"', html)
                    if owner_match:
                        page_id = owner_match.group(1)
                except Exception:
                    pass
            else:
                page_id = _extract_id_from_redirect(redirect_url)

        if not page_id:
            page_id = _extract_id_from_redirect(final_url)

        if not page_id:
            try:
                response4 = session.get(final_url, timeout=20)
                html = response4.text or ''
                html_snapshots.append(html)
                page_id = _extract_page_id_from_html(html)
            except Exception:
                pass

        if not page_id:
            try:
                response5 = session.get(link_url, timeout=20)
                html = response5.text or ''
                html_snapshots.append(html)
                page_id = _extract_page_id_from_html(html)
            except Exception:
                pass

        if not page_id:
            checkpoint_code = checkpoint_code or ahp_extract_checkpoint_code(*html_snapshots)
            error_message = f"Không trích được page_id từ Location='{redirect_url[:150]}' hoặc URL='{final_url[:150]}'"
            if checkpoint_code:
                error_message = f"Cookie bị checkpoint {checkpoint_code} khi lấy UID page"
            return {
                "success": False,
                "error": error_message,
                "page_id": None,
                "checkpoint_code": checkpoint_code,
                "normalized_url": link_url,
                "location": redirect_url,
                "final_url": final_url,
            }

        return {
            "success": True,
            "page_id": page_id,
            "normalized_url": link_url,
            "location": redirect_url,
            "final_url": final_url,
            "photo_html_checked": photo_html_checked,
        }

    def _retry_after_active(base_result, active_cookie):
        cfg = _active_load_config()
        active_result = _active_start_internal(
            cfg.get("uid", "").strip(),
            cfg.get("password", "").strip(),
            cfg.get("two_fa_secret", "").strip(),
            cfg.get("machine_id", "").strip(),
            cfg.get("proxy_mode", "").strip(),
            active_cookie,
        )
        if active_result.get("success"):
            retry_cookie = active_result.get("cookie", "") or active_cookie
            retry_result = _resolve_page_id_once(retry_cookie)
            retry_result["active_retry"] = True
            retry_result["active_retry_logs"] = active_result.get("logs", [])
            if retry_cookie != active_cookie:
                retry_result["cookie"] = retry_cookie
                retry_result["refreshed_cookie"] = True
            return retry_result
        base_result["active_retry"] = True
        base_result["active_retry_error"] = active_result.get("error", "Active thất bại")
        base_result["active_retry_logs"] = active_result.get("logs", [])
        return base_result

    result = _resolve_page_id_once(cookie)

    if not result.get("success") and not result.get("checkpoint_code") and not result.get("cookie_dead"):
        result = _retry_after_active(result, cookie)
        if result.get("success"):
            return result

    if not result.get("success") and str(result.get("checkpoint_code") or "") == "601051028565049":
        unlock_result = ahp_unlock_checkpoint_601(cookie, proxies=_ahp_get_proxy())
        if unlock_result.get("success"):
            time.sleep(1)
            retry_cookie = str(unlock_result.get("cookie") or cookie).strip()
            retry_result = _resolve_page_id_once(retry_cookie)
            retry_result["unlock_601_applied"] = True
            retry_result["unlock_601_retry"] = True
            if retry_cookie != cookie:
                retry_result["cookie"] = retry_cookie
            if str(retry_result.get("checkpoint_code") or "") == "601051028565049":
                retry_result["cookie_dead"] = False
                retry_result["error"] = "Cookie vẫn bị checkpoint 601051028565049 sau khi dismiss"
            return retry_result

        result["cookie_dead"] = bool(unlock_result.get("cookie_dead"))
        result["unlock_601_applied"] = True
        result["unlock_601_failed"] = True
        result["unlock_601_status"] = unlock_result.get("status", "unknown")
        # Fallback: nếu dismiss 601 thất bại (checkpoint_form_missing, v.v.)
        # thử kiểm tra cookie còn sống không — nếu chết thì login lại như tab Ẩn/Hiện page
        _need_fresh = bool(unlock_result.get("cookie_dead")) or str(unlock_result.get("status") or "") in ("checkpoint_form_missing", "module_error", "exception")
        if not _need_fresh:
            try:
                _alive, _reason = _ahp_check_cookie_alive(cookie, proxies=_ahp_get_proxy())
                _need_fresh = (_alive is False)
            except Exception:
                _need_fresh = False
        if _need_fresh:
            fresh_cookie, fresh_err = _ahp_fresh_login(stale_cookie=cookie, reason="checkpoint_601_unlock_failed")
            if fresh_cookie:
                time.sleep(1)
                retry2 = _resolve_page_id_once(fresh_cookie)
                retry2["unlock_601_applied"] = True
                retry2["unlock_601_failed"] = True
                retry2["unlock_601_status"] = result["unlock_601_status"]
                retry2["fresh_login_applied"] = True
                retry2["fresh_login_retry"] = True
                if fresh_cookie != cookie:
                    retry2["cookie"] = fresh_cookie
                    retry2["refreshed_cookie"] = True
                if retry2.get("success"):
                    return retry2
                # vẫn giữ lỗi gốc kèm thông tin đã thử login lại
                result["fresh_login_applied"] = True
                result["fresh_login_retry"] = True
                result["fresh_login_error"] = retry2.get("error", "")
            else:
                result["fresh_login_applied"] = True
                result["fresh_login_failed"] = True
                result["fresh_login_error"] = fresh_err or "không rõ"
        result["error"] = (
            "Cookie bị checkpoint 601051028565049; "
            f"core/unlock_dismiss.py chưa xử lý được ({result['unlock_601_status']})"
        )

    if not result.get("success") and str(result.get("checkpoint_code") or "") == "649":
        if ahp_unlock_checkpoint_649(cookie):
            time.sleep(3)
            retry_result = _resolve_page_id_once(cookie)
            retry_result["unlock_649_applied"] = True
            retry_result["unlock_649_retry"] = True
            return retry_result
        result["unlock_649_applied"] = True
        result["unlock_649_failed"] = True

    if result.get("success") and c_user and result.get("page_id") == c_user:
        retry_result = _retry_after_active(result, cookie)
        if retry_result.get("success") and retry_result.get("page_id") and retry_result.get("page_id") != c_user:
            return retry_result
        result = retry_result

    return result


@app.route('/api/ahp/extract-uid-from-link', methods=['POST'])
@admin_required
def ahp_extract_uid_from_link():
    """
    Extract page_id (uid) from a Facebook link.
    Ưu tiên dùng get_uid_page_comment chuẩn trước; nếu không lấy được mới dùng cookie.
    """
    data = request.json or {}
    cookie_input = data.get('cookie', '').strip()
    link_url = data.get('link_url', '').strip()

    if not link_url:
        return jsonify({"success": False, "error": "Thiếu link_url"})

    try:
        info = get_uid_page_comment(link_url)
        uid_from_comment = str((info or {}).get("uid_page") or "").strip()
        if uid_from_comment and uid_from_comment != "0":
            return jsonify({
                "success": True,
                "page_id": uid_from_comment,
                "uid_page": uid_from_comment,
                "normalized_url": info.get("input") or link_url,
                "location": info.get("full_url") or link_url,
                "final_url": info.get("full_url") or link_url,
                "info": info,
            })
    except Exception:
        pass

    cookie, login_err, relogin_applied = _ahp_get_cookie_or_relogin(cookie_input, reason="ahp_extract_uid_missing_cookie")
    if not cookie:
        return jsonify({"success": False, "error": f"Cookie die — login lại thất bại: {login_err}", "cookie_dead": True})

    result = ahp_extract_uid_from_link_internal(cookie, link_url)
    if not result.get("success") and result.get("cookie_dead") and not relogin_applied:
        fresh_cookie, fresh_err = _ahp_fresh_login(stale_cookie=cookie, reason="ahp_extract_uid_cookie_dead")
        if fresh_cookie:
            result = ahp_extract_uid_from_link_internal(fresh_cookie, link_url)
            result["fresh_login_applied"] = True
            relogin_applied = True
        else:
            result["fresh_login_failed"] = True
            result["fresh_login_error"] = fresh_err or "không rõ"
    result["fresh_login_applied"] = bool(result.get("fresh_login_applied") or relogin_applied)
    return jsonify(result)


@app.route('/api/page-load-profiles', methods=['POST'])
@admin_required
def page_load_profiles():
    """API load danh sách page từ tài khoản Facebook (cookie)"""
    data = request.json
    inviter = data.get('inviter', '').strip()
    
    if not inviter:
        return jsonify({"success": False, "error": "Thiếu tài khoản mời"})
    
    # Parse cookie từ input: uid|password|cookie hoặc chỉ cookie
    cookie = None
    
    if '|' in inviter:
        parts = inviter.split('|')
        for p in parts:
            p = p.strip()
            if 'c_user=' in p:
                cookie = p
                break
    else:
        # Có thể là cookie trực tiếp
        if 'c_user=' in inviter:
            cookie = inviter.strip()
    
    if not cookie:
        return jsonify({"success": False, "error": "Không tìm thấy cookie hợp lệ (cần có c_user=)"})
    
    # Lấy danh sách page
    try:
        profiles, error = get_all_profiles_from_cookie(cookie)
        if error:
            return jsonify({"success": False, "error": error})
        
        if not profiles:
            return jsonify({"success": False, "error": "Không lấy được danh sách page"})
        
        # Format kết quả theo yêu cầu của frontend
        formatted_profiles = []
        for p in profiles:
            delegate = p.get('delegate_page_id', '')
            formatted_profiles.append({
                "id": p.get("id", ""),
                "name": p.get("name", ""),
                "delegate_page_id": delegate if delegate else "",
                "access_token": delegate if delegate else ""
            })
        
        return jsonify({"success": True, "profiles": formatted_profiles})
    except Exception as e:
        return jsonify({"success": False, "error": str(e)})

# ================== PAGE INVITE API ==================
def add_i_user_to_cookie(cookie: str, i_user: str) -> str:
    import re
    if re.search(r'i_user=', cookie):
        cookie = re.sub(r'i_user=[^;]*;?', f'i_user={i_user};', cookie)
    else:
        cookie = f'i_user={i_user};{cookie}'
    return cookie

def invite_admin_api(cookie_with_iuser, i_user, target_uid, inviter_password=""):
    """Mời người dùng làm admin của page"""
    print(f"[INVITE] Starting invite for target {target_uid} to page {i_user}")
    
    session = requests.Session()
    session.headers.update({
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/143.0.0.0 Safari/537.36 Edg/143.0.0.0",
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
        "Accept-Language": "vi,en;q=0.9",
        "Sec-Fetch-Dest": "document",
        "Sec-Fetch-Mode": "navigate",
        "Sec-Fetch-Site": "same-origin",
        "Sec-Fetch-User": "?1",
        "Upgrade-Insecure-Requests": "1",
        "Cookie": cookie_with_iuser
    })
    
    # Lấy tokens
    try:
        resp1 = session.get("https://www.facebook.com/groups/create/", timeout=30, allow_redirects=True)
        content = resp1.text
    except Exception as e:
        return {"success": False, "error": f"Lỗi kết nối: {e}"}
    
    fb_dtsg_match = re.search(r'"DTSGInitialData",\[\],\{"token":"(.*?)"\}', content)
    lsd_match = re.search(r'"LSD",\[\],\{"token":"(.*?)"\}', content)
    jazoest_match = re.search(r'name="jazoest" value="(\d+)"', content) or re.search(r"jazoest=(\d+)", content)
    
    if not fb_dtsg_match or not lsd_match or not jazoest_match:
        return {"success": False, "error": "Không lấy được tokens (fb_dtsg, lsd, jazoest)"}
    
    fb_dtsg = build_full_fb_dtsg(fb_dtsg_match.group(1), cookie_with_iuser)
    lsd = lsd_match.group(1)
    jazoest = jazoest_match.group(1)
    
    # Tìm user
    url2 = "https://www.facebook.com/api/graphql/"
    headers2 = {
        "Content-Type": "application/x-www-form-urlencoded",
        "x-fb-friendly-name": "useProfilePlusAddPermissionsSearchDataSourceQuery",
        "x-fb-lsd": lsd,
        "origin": "https://www.facebook.com",
        "sec-fetch-site": "same-origin",
        "sec-fetch-mode": "cors",
        "sec-fetch-dest": "empty",
        "referer": "https://www.facebook.com/settings/?tab=profile_access",
    }
    
    data2 = {
        "av": i_user,
        "__aaid": "0",
        "__user": i_user,
        "__a": "1",
        "__req": "1a",
        "__hs": "20240.HYP:comet_plat_default_pkg.2.1...0",
        "dpr": "1",
        "__ccg": "GOOD",
        "__rev": "1023384863",
        "__dyn": "7xeUmK1ixt0mUK2Wmh0noeEb8nwgUao5-ewSwMwNw9G2S0Lo6u3y4o1DU2_CxS320qa0FE886C11wBz81s8hwGxu782lwv89kbxS1FwnE6a0D85m1mzXw8W58jwGzEaE2iwJK14xm1Wxfxm16wUws9o8oaU3VwWwLyESE2KwkQq0xoc86-bwHwNxe6Uak0zU8oC1Iwqo4e4UcEeE4WVU-4FqwIxW1fBG2-2K0UE620hG",
        "__comet_req": "1",
        "fb_dtsg": fb_dtsg,
        "jazoest": jazoest,
        "lsd": lsd,
        "__spin_r": "1023384863",
        "__spin_b": "trunk",
        "__spin_t": "1748798223",
        "fb_api_caller_class": "RelayModern",
        "fb_api_req_friendly_name": "useProfilePlusAddPermissionsSearchDataSourceQuery",
        "variables": json_lib.dumps({"search_term": target_uid}),
        "server_timestamps": "true",
        "doc_id": "9673725249401044"
    }
    
    try:
        response2 = session.post(url2, headers=headers2, data=data2, timeout=30)
        print(f"[INVITE] Search response status: {response2.status_code}")
    except Exception as e:
        print(f"[INVITE] Search request failed: {e}")
        return {"success": False, "error": f"Lỗi request: {e}"}
    
    # Check nếu không tìm thấy user trong search
    if '"profile_plus_user_search":[]' in response2.text:
        print(f"[INVITE] User not found in search, trying to invite anyway...")
        # Thử kiểm tra xem đã là admin chưa - vẫn tiếp tục để mời
    
    # Xác thực mật khẩu (nếu có)
    if inviter_password:
        headers3 = headers2.copy()
        headers3["x-fb-friendly-name"] = "ProfilePlusMarkReauthedMutation"
        
        data3 = data2.copy()
        data3["fb_api_req_friendly_name"] = "ProfilePlusMarkReauthedMutation"
        data3["variables"] = json_lib.dumps({
            "input": {
                "password": {"sensitive_string_value": inviter_password},
                "actor_id": i_user,
                "client_mutation_id": "1"
            }
        })
        data3["doc_id"] = "24066063156313418"
        
        try:
            response3 = session.post(url2, headers=headers3, data=data3, timeout=30)
            if '"reauth_is_successful":true' not in response3.text:
                return {"success": False, "error": "Xác thực mật khẩu thất bại"}
        except Exception as e:
            return {"success": False, "error": f"Lỗi xác thực: {e}"}
    
    # Gửi lời mời
    headers4 = headers2.copy()
    headers4["x-fb-friendly-name"] = "ProfilePlusCoreAppAdminInviteMutation"
    
    data4 = data2.copy()
    data4["fb_api_req_friendly_name"] = "ProfilePlusCoreAppAdminInviteMutation"
    data4["variables"] = json_lib.dumps({
        "input": {
            "additional_profile_id": i_user,
            "admin_id": target_uid,
            "admin_visibility": "Unspecified",
            "grant_full_control": True,
            "actor_id": i_user,
            "client_mutation_id": "2"
        },
        "scale": "1"
    })
    data4["doc_id"] = "9662579520458217"
    
    try:
        response4 = session.post(url2, headers=headers4, data=data4, timeout=30)
        print(f"[INVITE] Invite response status: {response4.status_code}")
    except Exception as e:
        print(f"[INVITE] Invite request failed: {e}")
        return {"success": False, "error": f"Lỗi gửi lời mời: {e}"}
    
    response_text = response4.text
    print(f"[INVITE] Response length: {len(response_text)}, preview: {response_text[:200]}")
    
    if '"is_invite_sent":true' in response_text:
        return {"success": True, "result": "invited"}
    
    # Các trường hợp đặc biệt
    if any(x in response_text for x in ['"already_invited"', 'INVITE_ALREADY_SENT', 'already_sent', 'INVITE_EXISTS', 'duplicate', 'already added', 'is_self']):
        return {"success": True, "result": "has_invite"}
    
    if any(x in response_text for x in ['"user_is_admin"', 'ALREADY_ADMIN', 'already_admin', 'IS_ADMIN', 'is_an_admin', 'PERMISSION_DENIED', 'permission_denied', 'can_not', 'cannot', 'error']):
        return {"success": True, "result": "already_admin"}
    
    return {"success": False, "error": f"Lỗi không xác định: {response_text[:100]}"}

# ================== PAGE CHECK ADMIN API ==================
def check_is_admin_api(cookie, page_id):
    """Kiểm tra xem user đã là admin của page chưa"""
    # Lấy danh sách page của user và kiểm tra
    profiles, error = get_all_profiles_from_cookie(cookie, max_pages=50)
    
    if error:
        return {"is_admin": False, "status": "error", "message": error}
    
    if not profiles:
        return {"is_admin": False, "status": "error", "message": "Không lấy được danh sách page"}
    
    # Kiểm tra xem page_id có trong danh sách không
    for p in profiles:
        if str(p['id']) == str(page_id):
            return {"is_admin": True, "status": "already_admin"}
    
    return {"is_admin": False, "status": "not_admin"}

@app.route('/api/page-check-admin', methods=['POST'])
@admin_required
def page_check_admin_api():
    """API kiểm tra user đã là admin của page chưa"""
    try:
        data = request.json
        cookie = data.get('cookie', '').strip()
        page_id = data.get('page_id', '').strip()
        
        if not cookie or not page_id:
            return jsonify({"success": False, "error": "Thiếu cookie hoặc page_id"})
        
        result = check_is_admin_api(cookie, page_id)
        return jsonify({"success": True, **result})
    except Exception as e:
        print(f"[PAGE CHECK ADMIN ERROR] {str(e)}")
        return jsonify({"success": False, "error": str(e)})

@app.route('/api/page-invite', methods=['POST'])
@admin_required
def page_invite_api():
    """API mời user làm admin của page"""
    try:
        data = request.json
        inviter = data.get('inviter', '').strip()
        page_id = data.get('page_id', '').strip()
        target_uid = data.get('target_uid', '').strip()
        
        if not inviter or not page_id or not target_uid:
            return jsonify({"success": False, "error": "Thiếu thông tin (inviter, page_id, target_uid)"})
        
        # Parse cookie từ inviter
        cookie = None
        password = ""
        
        if '|' in inviter:
            parts = inviter.split('|')
            for p in parts:
                p = p.strip()
                if 'c_user=' in p:
                    cookie = p
                elif len(p) > 5 and not p.startswith('c_user'):
                    # Có thể là password
                    password = p
        
        if not cookie:
            if 'c_user=' in inviter:
                cookie = inviter.strip()
        
        if not cookie:
            return jsonify({"success": False, "error": "Không tìm thấy cookie hợp lệ"})
        
        # Thêm i_user vào cookie
        cookie_with_iuser = add_i_user_to_cookie(cookie, page_id)
        
        # Mời admin
        result = invite_admin_api(cookie_with_iuser, page_id, target_uid, password)
        return jsonify(result)
    except Exception as e:
        print(f"[PAGE INVITE ERROR] {str(e)}")
        return jsonify({"success": False, "error": str(e)})

# ================== PAGE ACCEPT API ==================
def get_profile_admin_invite_id(cookie, profile_id):
    """Lấy profile_admin_invite_id từ profile page"""
    url = f"https://www.facebook.com/profile.php?id={profile_id}"
    
    headers = {
        "accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,image/apng,*/*;q=0.8,application/signed-exchange;v=b3;q=0.7",
        "accept-language": "en-US,en;q=0.9",
        "cookie": cookie,
        "user-agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/143.0.0.0 Safari/537.36",
        "sec-ch-ua": '"Google Chrome";v="143", "Chromium";v="143", "Not A(Brand";v="24"',
        "sec-ch-ua-mobile": "?0",
        "sec-ch-ua-platform": '"Windows"',
        "sec-fetch-dest": "document",
        "sec-fetch-mode": "navigate",
        "sec-fetch-site": "none",
        "sec-fetch-user": "?1",
        "upgrade-insecure-requests": "1",
    }

    try:
        resp = requests.get(url, headers=headers, timeout=30, allow_redirects=True)
        resp.raise_for_status()
        text = resp.text

        patterns = [
            r'"profile_admin_invite_id"\s*:\s*"(\d+)"',
            r'profile_admin_invite_id["\']?\s*:\s*["\']?(\d+)',
            r'"profileAdminInviteId"\s*:\s*"(\d+)"',
        ]

        for pat in patterns:
            m = re.search(pat, text)
            if m:
                return m.group(1)

        return None
    except Exception as e:
        return None

def accept_admin_api(receiver_cookie, page_id):
    """Chấp nhận lời mời làm admin - copy từ invite_accept_page.py"""
    print(f"[ACCEPT] Starting accept for page {page_id}")
    
    # Bước 1: Lấy invite_id
    invite_id = get_profile_admin_invite_id(receiver_cookie, page_id)
    
    if not invite_id:
        print(f"[ACCEPT] No invite_id found for page {page_id}")
        return {"success": False, "error": "Không tìm thấy invite_id"}
    
    print(f"[ACCEPT] Found invite_id: {invite_id}")
    
    # Parse user_id từ cookie
    cookies_dict = {}
    for item in receiver_cookie.split(";"):
        item = item.strip()
        if "=" in item:
            k, v = item.split("=", 1)
            cookies_dict[k] = v
    
    user_id = cookies_dict.get('c_user', '')
    
    if not user_id:
        return {"success": False, "error": "Không lấy được user_id từ cookie"}
    
    # Bước 2: Tạo session và lấy session params (giống hệt invite_accept_page.py)
    session = requests.Session()
    session.cookies.update(cookies_dict)
    
    # Lấy session params
    url_init = "https://www.facebook.com/"
    headers_init = {
        "Cookie": receiver_cookie,
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,image/apng,*/*;q=0.8,application/signed-exchange;v=b3;q=0.7",
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/143.0.0.0 Safari/537.36",
        "Sec-Fetch-Dest": "document",
        "Sec-Fetch-Mode": "navigate",
        "Sec-Fetch-Site": "none",
        "Sec-Fetch-User": "?1",
        "Upgrade-Insecure-Requests": "1",
    }
    
    try:
        resp = session.get(url_init, headers=headers_init, timeout=30)
        text = resp.text
        
        fb_dtsg_match = re.search(r'"DTSGInitialData",\[\],\{"token":"(.*?)"\}', text)
        lsd_match = re.search(r'"LSD",\[\],\{"token":"(.*?)"\}', text)
        jazoest_match = re.search(r"name=\"jazoest\" value=\"(\d+)\"", text) or re.search(r"jazoest=(\d+)", text)
        
        session_params = {"fb_dtsg": "", "jazoest": "", "lsd": ""}
        
        if fb_dtsg_match:
            session_params["fb_dtsg"] = fb_dtsg_match.group(1)
        else:
            fb_dtsg_match2 = re.search(r'name="fb_dtsg" value="([^"]+)"', text)
            if fb_dtsg_match2:
                session_params["fb_dtsg"] = fb_dtsg_match2.group(1)
        
        if lsd_match:
            session_params["lsd"] = lsd_match.group(1)
        else:
            lsd_match2 = re.search(r'"LSD",\[\],{"token":"([^"]+)"}', text)
            if lsd_match2:
                session_params["lsd"] = lsd_match2.group(1)
        
        if jazoest_match:
            session_params["jazoest"] = jazoest_match.group(1)
        
        if not session_params["jazoest"] and session_params["fb_dtsg"]:
            total = sum(ord(c) for c in session_params["fb_dtsg"])
            session_params["jazoest"] = str(total)
        
        if not all([session_params["fb_dtsg"], session_params["jazoest"], session_params["lsd"]]):
            print(f"[ACCEPT] Missing session params: fb_dtsg={session_params['fb_dtsg']}, jazoest={session_params['jazoest']}, lsd={session_params['lsd']}")
            return {"success": False, "error": "Không lấy được đủ session params"}
        
    except Exception as e:
        print(f"[ACCEPT] Error getting session: {e}")
        return {"success": False, "error": f"Lỗi lấy session: {e}"}
    
    # Bước 3: Gửi accept mutation (giống hệt invite_accept_page.py)
    url = "https://www.facebook.com/api/graphql/"
    current_time = str(int(time.time()))
    
    headers = {
        'authority': 'www.facebook.com',
        'accept': '*/*',
        'accept-language': 'en-US,en;q=0.9',
        'content-type': 'application/x-www-form-urlencoded',
        'origin': 'https://www.facebook.com',
        'priority': 'u=1, i',
        'referer': f'https://www.facebook.com/profile.php?id={page_id}',
        'sec-ch-ua': '"Google Chrome";v="143", "Chromium";v="143", "Not A(Brand";v="24"',
        'sec-ch-ua-full-version-list': '"Google Chrome";v="143.0.7499.170", "Chromium";v="143.0.7499.170", "Not A(Brand";v="24.0.0.0"',
        'sec-ch-ua-mobile': '?0',
        'sec-ch-ua-platform': '"Windows"',
        'sec-fetch-dest': 'empty',
        'sec-fetch-mode': 'cors',
        'sec-fetch-site': 'same-origin',
        'user-agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/143.0.0.0 Safari/537.36',
        'x-asbd-id': '359341',
        'x-fb-friendly-name': 'ProfilePlusCometAcceptOrDeclineAdminInviteMutation',
        'x-fb-lsd': session_params['lsd'],
    }
    
    form_data = {
        '__aaid': '0',
        '__user': user_id,
        '__a': '1',
        '__req': '1',
        '__hs': '20455.HCSV2:comet_pkg.2.1...0',
        'dpr': '1',
        '__ccg': 'EXCELLENT',
        '__rev': '1031565780',
        '__s': '5q45eo:wknzxq:fy6i62',
        '__hsi': '7590681035166966744',
        '__comet_req': '1',
        'fb_dtsg': session_params['fb_dtsg'],
        'jazoest': session_params['jazoest'],
        'lsd': session_params['lsd'],
        '__spin_r': '1031565780',
        '__spin_b': 'trunk',
        '__spin_t': current_time,
        '__crn': 'comet.fbweb.CometProfileTimelineListViewRoute',
        'fb_api_caller_class': 'RelayModern',
        'fb_api_req_friendly_name': 'ProfilePlusCometAcceptOrDeclineAdminInviteMutation',
        'server_timestamps': 'true',
        'variables': json_lib.dumps({
            "input": {
                "client_mutation_id": current_time,
                "actor_id": user_id,
                "is_accept": True,
                "profile_admin_invite_id": invite_id,
                "user_id": page_id
            },
            "scale": 1
        }),
        'doc_id': '33774348612164545',
    }
    
    try:
        resp = session.post(url, headers=headers, data=form_data, timeout=30)
        text = resp.text
        print(f"[ACCEPT] Response status: {resp.status_code}")
        
        if text.startswith("for (;;);"):
            text = text[9:]
        
        data = json_lib.loads(text)
        
        if "error" in data:
            err = data.get("errorDescription", "Unknown error")
            print(f"[ACCEPT] GraphQL error: {err}")
            return {"success": False, "error": err}
        
        print(f"[ACCEPT] Success!")
        return {"success": True, "message": "Đã accept"}
    except Exception as e:
        print(f"[ACCEPT] Exception: {e}")
        return {"success": False, "error": str(e)}

@app.route('/api/page-accept', methods=['POST'])
@admin_required
def page_accept_api():
    """API chấp nhận lời mời làm admin"""
    try:
        data = request.json
        cookie = data.get('cookie', '').strip()
        page_id = data.get('page_id', '').strip()

        if not cookie or not page_id:
            return jsonify({"success": False, "error": "Thiếu cookie hoặc page_id"})

        result = accept_admin_api(cookie, page_id)
        return jsonify(result)
    except Exception as e:
        print(f"[PAGE ACCEPT ERROR] {str(e)}")
        return jsonify({"success": False, "error": str(e)})


@app.route('/api/nop-boot-id', methods=['GET'])
@admin_required
def nop_boot_id_api():
    return jsonify({"success": True, "boot_id": NOP_SERVER_BOOT_ID})


@app.route('/api/settings/nop-url-account', methods=['GET'])
@admin_required
def get_nop_url_account_settings_api():
    return jsonify({"success": True, "settings": _load_nop_url_settings()})


@app.route('/api/settings/nop-url-account', methods=['POST'])
@admin_required
def save_nop_url_account_settings_api():
    try:
        data = request.json or {}
        settings = {
            "email": str(data.get('email', '') or '').strip(),
            "password": str(data.get('password', '') or '').strip(),
        }
        _save_nop_url_settings(settings)
        return jsonify({"success": True, "settings": settings})
    except Exception as e:
        return jsonify({"success": False, "error": str(e)}), 500


@app.route('/api/settings/proxy', methods=['POST'])
@admin_required
def save_proxy_settings_api():
    try:
        data = request.json or {}
        proxy_raw = str(data.get('proxy_raw', '')).strip()
        change_ip_url = str(data.get('change_ip_url', '')).strip()
        kiot_keys = str(data.get('kiot_keys', '') or '')

        if not kiot_keys.strip() and not proxy_raw:
            return jsonify({"success": False, "error": "Thiếu dữ liệu proxy"}), 400

        payload = {
            "proxy_raw": proxy_raw,
            "change_ip_url": change_ip_url,
            "kiot_keys": kiot_keys,
            "updated_at": datetime.now().isoformat()
        }

        with open("config_all/proxy_settings.json", "w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False, indent=2)

        return jsonify({"success": True})
    except Exception as e:
        return jsonify({"success": False, "error": str(e)}), 500


@app.route('/api/settings/socknode', methods=['GET'])
@admin_required
def get_socknode_settings_api():
    try:
        saved = _load_socknode_settings()
        return jsonify({"success": True, "settings": {
            "proxy_url": str(saved.get("proxy_url", "") or "").strip() or SOCKNODE_PROXY_URL_DEFAULT,
            "ip_check_url": str(saved.get("ip_check_url", "") or "").strip() or SOCKNODE_IP_CHECK_URL_DEFAULT,
        }})
    except Exception as e:
        return jsonify({"success": False, "error": str(e)}), 500


@app.route('/api/settings/socknode', methods=['POST'])
@admin_required
def save_socknode_settings_api():
    try:
        data = request.json or {}
        proxy_url = str(data.get('proxy_url', '') or '').strip()
        ip_check_url = str(data.get('ip_check_url', '') or '').strip()
        if not proxy_url:
            return jsonify({"success": False, "error": "Thiếu Proxy URL"}), 400
        if not ip_check_url:
            ip_check_url = SOCKNODE_IP_CHECK_URL_DEFAULT
        payload = {
            "proxy_url": proxy_url,
            "ip_check_url": ip_check_url,
            "updated_at": datetime.now().isoformat()
        }
        os.makedirs(os.path.dirname(SOCKNODE_SETTINGS_FILE), exist_ok=True)
        with open(SOCKNODE_SETTINGS_FILE, "w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False, indent=2)
        return jsonify({"success": True, "settings": payload})
    except Exception as e:
        return jsonify({"success": False, "error": str(e)}), 500


@app.route('/api/test-proxy', methods=['POST'])
@admin_required
def test_proxy_api():
    """API test proxy"""
    try:
        req_data = request.get_json()
        proxy_keys_input = req_data.get('proxy_key', '').strip()
        region = req_data.get('region', 'random')
        
        # Tách các key theo dòng
        proxy_keys = [k.strip() for k in proxy_keys_input.split('\n') if k.strip()]
        
        if not proxy_keys:
            # Thử đọc từ file
            proxy_keys = load_proxy_keys()
        
        if not proxy_keys:
            return jsonify({"success": False, "error": "Không có proxy key!"})
        
        import time
        import requests
        
        results = []
        
        # Test tất cả các key
        for i, proxy_key in enumerate(proxy_keys):
            key_result = {
                "index": i + 1,
                "key": proxy_key[:10] + "..." if len(proxy_key) > 10 else proxy_key,
                "success": False,
                "ip": "",
                "location": "",
                "ttl": "",
                "method": "",
                "error": ""
            }
            
            # Thử /current trước
            url_current = "https://api.kiotproxy.com/api/v1/proxies/current"
            try:
                resp = requests.get(url_current, params={"key": proxy_key}, timeout=15, verify=False)
                resp_data = resp.json()
                if resp_data.get("success"):
                    proxy_info = resp_data["data"]
                    key_result["success"] = True
                    key_result["ip"] = proxy_info.get("realIpAddress", "")
                    key_result["location"] = proxy_info.get("location", "")
                    key_result["ttl"] = proxy_info.get("ttl", "")
                    key_result["method"] = "current"
                    results.append(key_result)
                    time.sleep(1)
                    continue
            except Exception as e:
                key_result["error"] = str(e)
            
            # Sleep 3s rồi thử /new
            time.sleep(3)
            
            url_new = "https://api.kiotproxy.com/api/v1/proxies/new"
            try:
                resp = requests.get(url_new, params={"key": proxy_key, "region": region}, timeout=15, verify=False)
                resp_data = resp.json()
                if resp_data.get("success"):
                    proxy_info = resp_data["data"]
                    key_result["success"] = True
                    key_result["ip"] = proxy_info.get("realIpAddress", "")
                    key_result["location"] = proxy_info.get("location", "")
                    key_result["ttl"] = proxy_info.get("ttl", "")
                    key_result["method"] = "new"
                    results.append(key_result)
                    time.sleep(1)
                    continue
                else:
                    key_result["error"] = resp_data.get("message", "Unknown error")
            except Exception as e:
                key_result["error"] = str(e)
            
            # Sleep 5s rồi thử /new lần nữa
            time.sleep(5)
            
            try:
                resp = requests.get(url_new, params={"key": proxy_key, "region": region}, timeout=15, verify=False)
                resp_data = resp.json()
                if resp_data.get("success"):
                    proxy_info = resp_data["data"]
                    key_result["success"] = True
                    key_result["ip"] = proxy_info.get("realIpAddress", "")
                    key_result["location"] = proxy_info.get("location", "")
                    key_result["ttl"] = proxy_info.get("ttl", "")
                    key_result["method"] = "new (retry)"
                    results.append(key_result)
                    time.sleep(1)
                    continue
                else:
                    key_result["error"] = resp_data.get("message", "Unknown error")
            except Exception as e:
                key_result["error"] = str(e)
            
            # Key lỗi
            results.append(key_result)
            time.sleep(1)
        
        # Đếm số key thành công
        success_count = sum(1 for r in results if r["success"])
        
        return jsonify({
            "success": success_count > 0,
            "results": results,
            "success_count": success_count,
            "total_keys": len(proxy_keys)
        })
    except Exception as e:
        return jsonify({"success": False, "error": str(e)})


@app.route('/api/unlock', methods=['POST'])
@admin_required
def unlock_api():
    """API unlock tài khoản Facebook"""
    try:
        data = request.json
        cookie = data.get('cookie', '').strip()
        
        if not cookie:
            return jsonify({"success": False, "error": "Vui lòng nhập cookie"})
        
        # Gọi hàm unlock
        from core import unlock
        result = unlock.run_with_cookie(cookie)
        
        return jsonify({"success": True, "result": result})
        
    except Exception as e:
        import traceback
        traceback.print_exc()
        return jsonify({"success": False, "error": str(e)})


# ============================================================
# LOGIN FB API
# ============================================================

LOGINAPI_STATE = {
    "running": False,
    "logs": [],
    "results": [],   # list of (uid, password, two2fa, cookies, token)
    "login_info": [],  # list of {uid, sst, ip, ua}
    "_current_login_info": None,  # temp storage for parsing
    "stop_flag": False,
}
LOGINAPI_LOCK = threading.Lock()


def _loginapi_log(msg):
    ts = datetime.now().strftime("%H:%M:%S")
    full = f"[{ts}] {msg}"
    with LOGINAPI_LOCK:
        LOGINAPI_STATE["logs"].append(full)
        
        # Lưu login_info khi gặp LOGIN_INFO
        if msg.startswith("[LOGIN_INFO]"):
            # Reset login_info entry
            LOGINAPI_STATE["_current_login_info"] = {"uid": "", "sst": "", "machine_id": "", "ip": "", "ua": ""}
        elif LOGINAPI_STATE.get("_current_login_info"):
            if msg.startswith("  UID:"):
                uid = msg.replace("  UID:", "").strip()
                LOGINAPI_STATE["_current_login_info"]["uid"] = uid
                # Xóa các entry trùng lặp của uid này trong login_info
                LOGINAPI_STATE["login_info"] = [x for x in LOGINAPI_STATE["login_info"] if x.get("uid") != uid]
            elif msg.startswith("  SST:"):
                LOGINAPI_STATE["_current_login_info"]["sst"] = msg.replace("  SST:", "").strip()
            elif msg.startswith("  MachineID:"):
                LOGINAPI_STATE["_current_login_info"]["machine_id"] = msg.replace("  MachineID:", "").strip()
            elif msg.startswith("  IP:"):
                LOGINAPI_STATE["_current_login_info"]["ip"] = msg.replace("  IP:", "").strip()
            elif msg.startswith("  UA:"):
                LOGINAPI_STATE["_current_login_info"]["ua"] = msg.replace("  UA:", "").strip()
                # Hoàn tất - lưu vào login_info
                if LOGINAPI_STATE["_current_login_info"]["uid"]:
                    LOGINAPI_STATE["login_info"].append(LOGINAPI_STATE["_current_login_info"].copy())
                    LOGINAPI_STATE["_current_login_info"] = None
    
    print(full)


def _add_login_info(uid, sst, ip, ua):
    with LOGINAPI_LOCK:
        LOGINAPI_STATE["login_info"].append({
            "uid": uid,
            "sst": sst[:30] + "..." if len(sst) > 30 else sst,
            "ip": ip,
            "ua": ua[:50] + "..." if len(ua) > 50 else ua
        })


def _run_loginapi_job(accounts_lines, proxy_list_str, change_ip_url, num_threads):
    try:
        from core.login_api import FacebookLogin
        import re as _re
        import requests as _requests

        def _extract_datr(cookie_str):
            m = _re.search(r'datr=([^;]+)', cookie_str)
            return m.group(1).strip() if m else None

        def _parse(account_str):
            account_str = _re.sub(r'\|{2,}', '||', account_str.strip())
            parts = account_str.split('|')
            uid      = parts[0].strip() if len(parts) > 0 else ""
            password = parts[1].strip() if len(parts) > 1 else ""
            two2fa   = ""
            machine_id = None
            idx = 2
            if idx < len(parts):
                field = parts[idx].strip()
                if 'c_user=' in field:
                    machine_id = _extract_datr(field)
                elif len(field) == 32 and field.isalnum():
                    two2fa = field
                    idx += 1
                    if idx < len(parts) and 'c_user=' in parts[idx]:
                        machine_id = _extract_datr(parts[idx])
                else:
                    idx += 1
                    if idx < len(parts) and 'c_user=' in parts[idx]:
                        machine_id = _extract_datr(parts[idx])
            return uid, password, two2fa, machine_id

        def _parse_proxy(proxy_str):
            """Chuyển đổi proxy từ nhiều định dạng sang dict cho requests"""
            raw = proxy_str.strip()
            if not raw:
                return None
            # Đã có prefix http://
            if raw.startswith('http://') or raw.startswith('https://'):
                return {"http": raw, "https": raw}
            parts = raw.split(':')
            if len(parts) == 4:
                ip, port, user, pwd = parts
                url = f"http://{user}:{pwd}@{ip}:{port}"
                return {"http": url, "https": url}
            elif len(parts) == 2:
                ip, port = parts
                url = f"http://{ip}:{port}"
                return {"http": url, "https": url}
            return None

        def _do_change_ip(url):
            """Gọi link change IP, log kết quả"""
            if not url:
                return
            try:
                r = _requests.get(url, timeout=15)
                _loginapi_log(f"[CHANGE IP] ✔ Đổi IP thành công.")
            except Exception as e:
                _loginapi_log(f"[CHANGE IP] ❌ {e}")

        # Parse danh sách proxy
        proxy_lines = [l.strip() for l in proxy_list_str.splitlines() if l.strip()]
        if not proxy_lines:
            _loginapi_log("[PROXY] ❌ Không có proxy — dừng lại!")
            return

        proxy_dicts = []
        for pl in proxy_lines:
            pd = _parse_proxy(pl)
            if pd:
                proxy_dicts.append(pd)
                _loginapi_log(f"[PROXY] ✔ Đã nạp: {pl.split(':')[0]}:{pl.split(':')[1]}")
            else:
                _loginapi_log(f"[PROXY] ⚠️ Bỏ qua proxy sai định dạng: {pl}")

        if not proxy_dicts:
            _loginapi_log("[PROXY] ❌ Không có proxy hợp lệ — dừng!")
            return

        # Change IP trước khi bắt đầu
        _loginapi_log(f"[CHANGE IP] Gọi link đổi IP...")
        _do_change_ip(change_ip_url)

        total = len(accounts_lines)
        _loginapi_log(f"[*] Bắt đầu {total} tài khoản với {num_threads} luồng")
        counter    = {"done": 0}
        lock       = threading.Lock()
        def _check_live(uid):
            """Kiểm tra live/die — KHÔNG dùng proxy (giống main_loginapi.py)."""
            try:
                resp = _requests.get(
                    f'https://graph.facebook.com/{uid}/picture?redirect=false',
                    headers={
                        'accept': '*/*',
                        'accept-language': 'vi,vi-VN;q=0.9,en-US;q=0.6,en;q=0.5',
                        'origin': 'https://timuid.com',
                        'referer': 'https://timuid.com/',
                        'user-agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/145.0.0.0 Safari/537.36',
                    },
                    timeout=15
                )
                data = resp.json().get('data', {})
                return bool(data.get('height') and data.get('width'))
            except Exception as e:
                _loginapi_log(f"[CHECK] ⚠️ {uid}: {e}")
                return None

        def _do_unlock(uid, cookie_str):
            """Unlock theo đúng logic unlock.py + REQUESTS_FACEBOOK.allow().
            KHÔNG dùng proxy — giống main_loginapi.py gọi unlock.run_with_cookie().
            """
            import time as _time
            import uuid as _uuid
            import httpx as _httpx

            HARD_CP        = '1501092823525282'
            SAVE_DEVICE_CP = '601051028565049'

            _headers_mobile = {
                'User-Agent': 'Mozilla/5.0 (Linux; Android 15; RMX5020 Build/AP3A.240617.008) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/139.0.7258.143 Mobile Safari/537.36',
                'Accept': 'text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,image/apng,*/*;q=0.8,application/signed-exchange;v=b3;q=0.7',
                'Content-Type': 'application/x-www-form-urlencoded',
                'cache-control': 'max-age=0',
                'dpr': '2', 'viewport-width': '980',
                'origin': 'https://m.facebook.com',
                'referer': f'https://m.facebook.com/checkpoint/{SAVE_DEVICE_CP}/?next=https%3A%2F%2Fm.facebook.com%2Flogin%2Fsave-device%2F&_rdr',
                'accept-language': 'vi-VN,vi;q=0.9,en-US;q=0.8,en;q=0.7',
                'upgrade-insecure-requests': '1',
                'x-requested-with': 'mark.via.gp',
            }

            # ── BƯỚC 1: Checkpoint — theo đúng unlock.py ──
            # Dùng requests, cookies={'cookie': cookie_str} (toàn bộ chuỗi, không parse)
            try:
                dt = _requests.get(
                    'https://www.facebook.com/',
                    headers=_headers_mobile,
                    cookies={'cookie': cookie_str},
                    timeout=25
                ).text

                if HARD_CP in dt:
                    _loginapi_log(f"[UNLOCK] ⚠️ {uid}: Checkpoint nặng ({HARD_CP}), bỏ qua")
                else:
                    try:
                        fb_dtsg = dt.split('name="fb_dtsg" value="')[1].split('"')[0]
                        jazoest = dt.split('name="jazoest" value="')[1].split('"')[0]
                        _time.sleep(5)
                        _requests.post(
                            f'https://m.facebook.com/checkpoint/{SAVE_DEVICE_CP}/submit/',
                            cookies={'cookie': cookie_str},
                            headers=_headers_mobile,
                            data={'jazoest': jazoest, 'fb_dtsg': fb_dtsg},
                            timeout=25
                        )
                        _loginapi_log(f"[UNLOCK] ✔ {uid}: Submit checkpoint xong")
                    except Exception:
                        _loginapi_log(f"[UNLOCK] ℹ️ {uid}: Không cần unlock checkpoint")
            except Exception as e:
                _loginapi_log(f"[UNLOCK] ❌ checkpoint {uid}: {e}")

            # ── BƯỚC 2: Allow consent — theo đúng REQUESTS_FACEBOOK.allow() ──
            try:
                cookie_clean = cookie_str.replace(' ', '')
                cookie_dict  = {
                    item.split('=', 1)[0].strip(): item.split('=', 1)[1].strip()
                    for item in cookie_clean.split(';') if '=' in item
                }
                api = _httpx.Client(http2=True, timeout=60, follow_redirects=True)
                api.headers.update({
                    'accept': 'text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,image/apng,*/*;q=0.8,application/signed-exchange;v=b3;q=0.7',
                    'accept-language': 'en-GB,en-US;q=0.9,en;q=0.8,vi;q=0.7',
                    'user-agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/145.0.0.0 Safari/537.36',
                    'sec-fetch-dest': 'document', 'sec-fetch-mode': 'navigate',
                    'sec-fetch-site': 'same-origin', 'upgrade-insecure-requests': '1',
                })
                api.cookies.update(cookie_dict)

                # GET 2 lần như REQUESTS_FACEBOOK.check_account()
                url  = api.get('https://www.facebook.com/').url
                html = api.get(str(url)).text

                fb_dtsg2 = html.split('["DTSGInitialData",[],{"token":"')[1].split('"},')[0]
                jazoest2 = html.split('&jazoest=')[1].split('",')[0]
                lsd2     = html.split('["LSD",[],{"token":"')[1].split('"},')[0]

                UUID = str(_uuid.uuid4())
                api.post(
                    'https://www.facebook.com/api/graphql/',
                    headers={
                        'content-type': 'application/x-www-form-urlencoded',
                        'origin': 'https://www.facebook.com',
                        'referer': 'https://www.facebook.com/',
                        'accept': '*/*',
                    },
                    data={
                        "av": uid, "__aaid": "0", "__user": uid, "__a": "1",
                        "fb_dtsg": fb_dtsg2, "jazoest": jazoest2, "lsd": lsd2,
                        "variables": (
                            f'{{"input":{{"client_mutation_id":"2","actor_id":"{uid}",'
                            f'"device_id":null,"experience_id":"{UUID}",'
                            f'"extra_params_json":"{{\\"__aectx__\\":\\"{{\\"id\\":\\"{UUID}\\",'
                            f'\\"flows\\":[{{\\"id\\":\\"user_cookie_choice_v2\\",'
                            f'\\"prompts\\":[{{\\"id\\":\\"user_cookie_choice_granular_control\\"}}]}}]}}\\"}}","flow":"USER_COOKIE_CHOICE_V2",'
                            f'"inputs_json":"{{\\"advertising\\":\\"\\",\\"analytics\\":\\"\\"}}",'
                            f'"outcome":"APPROVED","outcome_data_json":"{{}}",'
                            f'"prompt":"USER_COOKIE_CHOICE_GRANULAR_CONTROL",'
                            f'"runtime":"SAHARA","source":"pft_user_cookie_choice",'
                            f'"surface":"FACEBOOK_COMET"}}}}'
                        ),
                        "server_timestamps": "true",
                        "doc_id": "9822638027828705"
                    }
                )
                _loginapi_log(f"[UNLOCK] ✔ {uid}: Allow cookie consent xong")
                api.close()
            except Exception as e:
                _loginapi_log(f"[UNLOCK] ⚠️ consent {uid}: {e}")

        total = len(accounts_lines)
        _loginapi_log(f"[*] Bắt đầu {total} tài khoản với {num_threads} luồng")
        counter = {"done": 0}
        lock    = threading.Lock()

        def _process_one(line, proxy_dict):
            uid, password, two2fa, machine_id = _parse(line)
            _loginapi_log(f"UID: {uid}")

            # Kiểm tra live/die — không proxy (giống main_loginapi.py)
            live_status = _check_live(uid)
            if live_status is False:
                _loginapi_log(f"💀 DIE: {uid} — bỏ qua")
                return
            elif live_status is True:
                _loginapi_log(f"🟢 LIVE: {uid} — tiến hành login")
            else:
                _loginapi_log(f"❓ CHECK lỗi: {uid} — vẫn thử login")

            try:
                fb = FacebookLogin(
                    uid=uid, password=password, two2fa=two2fa,
                    machine_id=machine_id,
                    convert_all_tokens=True,
                    proxy_key=None,
                    proxy_type="http",
                    proxy_dict=proxy_dict,
                    log_callback=_loginapi_log
                )
                result = fb.login()
            except Exception as e:
                _loginapi_log(f"❌ Lỗi khởi tạo: {e}")
                return

            if result.get('success'):
                cookies = result['cookies'].get('string', '')
                token   = result['original_token']['access_token']
                _loginapi_log(f"✅ LOGIN_OK: {uid}")
                _do_unlock(uid, cookies)        # unlock không qua proxy
                with LOGINAPI_LOCK:
                    LOGINAPI_STATE["results"].append({
                        "uid": uid, "password": password,
                        "two2fa": two2fa, "cookies": cookies, "token": token
                    })
                    # Cập nhật login_info (tìm theo uid)
                    for info in LOGINAPI_STATE["login_info"]:
                        if info.get("uid") == uid:
                            info["status"] = "✅ OK"
                            info["password"] = password
                            info["two2fa"] = two2fa
                            info["cookie"] = cookies[:80] + "..." if len(cookies) > 80 else cookies
                            info["token"] = token[:50] + "..." if len(token) > 50 else token
                            break
            else:
                _loginapi_log(f"❌ LOGIN_FAILED: {uid} | {result.get('error')} | {result.get('error_user_msg','')}")
                # Cập nhật login_info
                with LOGINAPI_LOCK:
                    for info in LOGINAPI_STATE["login_info"]:
                        if info.get("uid") == uid:
                            info["status"] = "❌ FAILED"
                            info["error"] = result.get('error', '')[:50]
                            break

        def worker(idx_line):
            idx, line = idx_line
            if LOGINAPI_STATE["stop_flag"]:
                return
            with lock:
                counter["done"] += 1
                n = counter["done"]
            # Phân phối proxy round-robin theo index
            proxy_dict = proxy_dicts[idx % len(proxy_dicts)]
            _loginapi_log(f"\n[{n}/{total}] ─────────────────────")
            _process_one(line, proxy_dict)

        import concurrent.futures as _cf
        with _cf.ThreadPoolExecutor(max_workers=num_threads) as ex:
            futs = {ex.submit(worker, (i, l)): l for i, l in enumerate(accounts_lines)}
            for f in _cf.as_completed(futs):
                try:
                    f.result()
                except Exception as e:
                    _loginapi_log(f"❌ Thread lỗi: {e}")

        _loginapi_log("✅ Hoàn tất.")
    except Exception as e:
        _loginapi_log(f"❌ Job lỗi: {e}")
    finally:
        LOGINAPI_STATE["running"] = False


@app.route('/api/loginapi-start', methods=['POST'])
@admin_required
def loginapi_start():
    if LOGINAPI_STATE["running"]:
        return jsonify({"success": False, "error": "Job đang chạy"})
    data = request.json or {}
    accounts = [l.strip() for l in (data.get('accounts') or []) if (l or '').strip()]
    proxy_list_str = data.get('proxy_list', '')
    change_ip_url  = data.get('change_ip_url', '').strip()
    num_threads = max(1, int(data.get('threads', 10)))
    if not accounts:
        return jsonify({"success": False, "error": "Chưa có tài khoản"})
    LOGINAPI_STATE["running"] = True
    LOGINAPI_STATE["stop_flag"] = False
    LOGINAPI_STATE["logs"] = []
    LOGINAPI_STATE["results"] = []
    LOGINAPI_STATE["login_info"] = []
    LOGINAPI_STATE["_current_login_info"] = None
    t = threading.Thread(target=_run_loginapi_job, args=(accounts, proxy_list_str, change_ip_url, num_threads), daemon=True)
    t.start()
    return jsonify({"success": True})


@app.route('/api/loginapi-stop', methods=['POST'])
@admin_required
def loginapi_stop():
    LOGINAPI_STATE["stop_flag"] = True
    LOGINAPI_STATE["running"] = False
    _loginapi_log("[!] Đã dừng.")
    return jsonify({"success": True})


@app.route('/api/loginapi-status', methods=['GET'])
@admin_required
def loginapi_status():
    with LOGINAPI_LOCK:
        logs = list(LOGINAPI_STATE["logs"][-100:])
        results = list(LOGINAPI_STATE["results"])
        login_info = list(LOGINAPI_STATE["login_info"])
    return jsonify({
        "success": True,
        "running": LOGINAPI_STATE["running"],
        "logs": logs,
        "results": results,
        "login_info": login_info,
    })


# ================== SIMPLE LOGIN API ==================

def execute_login(uid, password, two_fa_secret="", machine_id=""):
    """
    Login Facebook, trả về tuple (success, access_token_or_error, cookie_string).
    - Thành công: (True, access_token, cookie_string)
    - Thất bại: (False, error_message, "")
    """
    try:
        from core.login_api import FacebookLogin
        fb = FacebookLogin(
            uid=uid,
            password=password,
            two2fa=two_fa_secret if two_fa_secret else "",
            machine_id=machine_id if machine_id else None,
            convert_all_tokens=False,
            proxy_key=None,
            proxy_dict=None
        )
        result = fb.login()
        if not result.get('success'):
            error_msg = result.get('error', '') or result.get('error_user_msg', 'Login thất bại')
            return (False, error_msg, "")

        access_token = result['original_token']['access_token']
        cookie = ""
        cookies_value = result.get('cookies', '')
        if isinstance(cookies_value, dict):
            cookie = cookies_value.get('string', '')
        elif isinstance(cookies_value, str):
            cookie = cookies_value
        return (True, access_token, cookie)
    except Exception as e:
        return (False, str(e), "")


@app.route('/api/fb-login', methods=['POST'])
@admin_required
def fb_login_simple():
    """API đơn giản: Login Facebook chỉ trả về Token (không cần unlock, không cần cookies)"""
    data = request.json or {}
    uid = data.get('uid', '').strip()
    password = data.get('password', '').strip()
    two2fa = data.get('two2fa', '').strip()
    proxy = data.get('proxy', '').strip()  # ip:port:user:pass hoặc ip:port

    if not uid or not password:
        return jsonify({"success": False, "error": "Thiếu uid hoặc password"})

    def _parse_proxy(proxy_str):
        """Chuyển đổi proxy từ nhiều định dạng sang dict cho requests"""
        if not proxy_str:
            return None
        raw = proxy_str.strip()
        if raw.startswith('http://') or raw.startswith('https://'):
            return {"http": raw, "https": raw}
        parts = raw.split(':')
        if len(parts) == 4:
            ip, port, user, pwd = parts
            url = f"http://{user}:{pwd}@{ip}:{port}"
            return {"http": url, "https": url}
        elif len(parts) == 2:
            ip, port = parts
            url = f"http://{ip}:{port}"
            return {"http": url, "https": url}
        return None

    proxy_dict = _parse_proxy(proxy)

    try:
        from core.login_api import FacebookLogin
        fb = FacebookLogin(
            uid=uid,
            password=password,
            two2fa=two2fa if two2fa else "",
            machine_id=None,
            convert_all_tokens=False,  # Chỉ cần token gốc
            proxy_key=None,
            proxy_dict=proxy_dict
        )
        result = fb.login()

        if result.get('success'):
            return jsonify({
                "success": True,
                "uid": uid,
                "token": result['original_token']['access_token'],
                "token_prefix": result['original_token']['token_prefix']
            })
        else:
            return jsonify({
                "success": False,
                "error": result.get('error', 'Login failed'),
                "error_msg": result.get('error_user_msg', '')
            })
    except Exception as e:
        return jsonify({"success": False, "error": str(e)})


@app.route('/api/fb-login-multiple', methods=['POST'])
@admin_required
def fb_login_multiple():
    """API login nhiều tài khoản cùng lúc - chỉ trả về token"""
    data = request.json or {}
    accounts = data.get('accounts', [])  # List of "uid|password|2fa" strings
    proxy_list = data.get('proxies', [])  # List of proxy strings
    threads = max(1, int(data.get('threads', 5)))

    if not accounts:
        return jsonify({"success": False, "error": "Chưa có tài khoản"})

    def _parse_proxy(proxy_str):
        if not proxy_str:
            return None
        raw = proxy_str.strip()
        if raw.startswith('http://') or raw.startswith('https://'):
            return {"http": raw, "https": raw}
        parts = raw.split(':')
        if len(parts) == 4:
            ip, port, user, pwd = parts
            url = f"http://{user}:{pwd}@{ip}:{port}"
            return {"http": url, "https": url}
        elif len(parts) == 2:
            ip, port = parts
            url = f"http://{ip}:{port}"
            return {"http": url, "https": url}
        return None

    def _parse_account(acc_str):
        import re
        acc_str = re.sub(r'\|{2,}', '||', acc_str.strip())
        parts = acc_str.split('|')
        uid = parts[0].strip() if len(parts) > 0 else ""
        password = parts[1].strip() if len(parts) > 1 else ""
        two2fa = ""
        if len(parts) > 2:
            field = parts[2].strip()
            if len(field) == 32 and field.isalnum():
                two2fa = field
        return uid, password, two2fa

    def _do_login(uid, password, two2fa, proxy_str):
        try:
            from core.login_api import FacebookLogin
            proxy_dict = _parse_proxy(proxy_str) if proxy_str else None
            fb = FacebookLogin(
                uid=uid,
                password=password,
                two2fa=two2fa if two2fa else "",
                machine_id=None,
                convert_all_tokens=False,
                proxy_key=None,
                proxy_dict=proxy_dict
            )
            result = fb.login()
            if result.get('success'):
                return {
                    "success": True,
                    "uid": uid,
                    "token": result['original_token']['access_token'],
                    "token_prefix": result['original_token']['token_prefix']
                }
            else:
                return {
                    "success": False,
                    "uid": uid,
                    "error": result.get('error', 'Login failed')
                }
        except Exception as e:
            return {"success": False, "uid": uid, "error": str(e)}

    # Xử lý đa luồng
    import concurrent.futures
    results = []

    def worker(idx):
        idx_acc, acc = idx
        uid, password, two2fa = _parse_account(acc)
        proxy_str = proxy_list[idx_acc % len(proxy_list)] if proxy_list else None
        return _do_login(uid, password, two2fa, proxy_str)

    with concurrent.futures.ThreadPoolExecutor(max_workers=threads) as ex:
        futures = {ex.submit(worker, (i, acc)): acc for i, acc in enumerate(accounts)}
        for f in concurrent.futures.as_completed(futures):
            try:
                results.append(f.result())
            except Exception as e:
                results.append({"success": False, "error": str(e)})

    success_count = sum(1 for r in results if r.get('success'))
    return jsonify({
        "success": True,
        "total": len(accounts),
        "success_count": success_count,
        "failed_count": len(accounts) - success_count,
        "results": results
    })


@app.route('/api/check-acc-login', methods=['POST'])
@admin_required
def check_acc_login():
    """API Check Acc — login từng tài khoản, trả về Live/Die (streaming SSE)"""
    body_data = request.get_data()
    data = json.loads(body_data) if body_data else {}
    accounts = data.get('accounts', [])
    proxy_mode = data.get('proxy_mode', 'kiot')
    delay = max(0, float(data.get('delay', 1)))

    def check_acc_login_inner():
        if not accounts:
            yield f"data: {json.dumps({'__error': 'Chưa có tài khoản'})}\n\n"
            return

        def _parse_account(acc_str):
            import re as _re
            acc_str = _re.sub(r'\|{2,}', '||', acc_str.strip())
            parts = acc_str.split('|')
            uid = parts[0].strip() if len(parts) > 0 else ""
            password = parts[1].strip() if len(parts) > 1 else ""
            two2fa = ""
            if len(parts) > 2:
                field = parts[2].strip()
                if len(field) == 16 and all(c in 'ABCDEFGHIJKLMNOPQRSTUVWXYZ234567' for c in field.upper()):
                    two2fa = field
            return uid, password, two2fa

        def _get_proxy_for_account(idx):
            try:
                if proxy_mode == 'kiot':
                    cfg = load_global_proxy_settings()
                    keys_text = str(cfg.get("kiot_keys", "") or "")
                    keys = [k.strip() for k in keys_text.splitlines() if k.strip()]
                    if not keys:
                        return None
                    key = keys[idx % len(keys)]
                    from core.login_api import KiotProxy
                    kp = KiotProxy(key, region="all")
                    p = kp.get_new_proxy()
                    if p and p.get("http"):
                        return {"http": p["http"], "https": p["http"]}
                elif proxy_mode == 'thuecloud':
                    cfg = load_global_proxy_settings()
                    raw = str(cfg.get("proxy_raw", "") or "").strip()
                    if not raw:
                        return None
                    if ':' in raw:
                        parts = raw.split(':')
                        if len(parts) == 4:
                            ip, port, user, pwd = parts
                            return {"http": f"http://{user}:{pwd}@{ip}:{port}",
                                    "https": f"http://{user}:{pwd}@{ip}:{port}"}
                        elif len(parts) == 2:
                            ip, port = parts
                            return {"http": f"http://{ip}:{port}",
                                    "https": f"http://{ip}:{port}"}
            except Exception:
                pass
            return None

        def _do_login_one(uid, password, two2fa, proxy_dict):
            try:
                import requests as _requests
                resp = _requests.post(
                    "http://127.0.0.2:6001/api/check-balance",
                    json={"email": uid, "password": password, "system": "tf", "limit": 0},
                    timeout=20
                )
                if resp.status_code != 200:
                    return {"success": False, "uid": uid, "status": "DIE", "createdAt": "", "error": f"HTTP {resp.status_code}"}
                result = resp.json()
                if result.get("success") is not False and result.get("token"):
                    created_at = result.get("createdAt", "")
                    return {"success": True, "uid": uid, "status": "LIVE", "createdAt": created_at, "error": ""}
                else:
                    error_msg = result.get("error", "Login failed")
                    return {"success": False, "uid": uid, "status": "DIE", "createdAt": "", "error": error_msg}
            except Exception as e:
                return {"success": False, "uid": uid, "status": "DIE", "createdAt": "", "error": str(e)}

        import time as _time

        def do_seq(idx_acc):
            uid, password, two2fa = _parse_account(accounts[idx_acc])
            if not uid or not password:
                return {"success": False, "uid": uid or f"[{idx_acc}]", "status": "DIE", "createdAt": "", "error": "Invalid account"}
            return _do_login_one(uid, password, two2fa, None)

        try:
            total = len(accounts)
            for i in range(total):
                result = do_seq(i)
                yield f"data: {json.dumps(result)}\n\n"
                if delay > 0 and i < total - 1:
                    yield f"data: {json.dumps({'__countdown': delay})}\n\n"
                    _time.sleep(delay)

            yield f"data: {json.dumps({'__done': True})}\n\n"

        except Exception as e:
            yield f"data: {json.dumps({'__error': str(e)})}\n\n"

    return Response(
        stream_with_context(check_acc_login_inner()),
        mimetype='text/event-stream',
        headers={
            'Cache-Control': 'no-cache',
            'X-Accel-Buffering': 'no',
        }
    )



# ==================== Active Page (Reactivate Profiles) ====================


ACTIVE_CONFIG_FILE = _os_module.path.join(_os_module.path.dirname(_os_module.path.abspath(__file__)), "config_active.json")
ACTIVE_SESSION_FILE = _os_module.path.join(_os_module.path.dirname(_os_module.path.abspath(__file__)), "session_active.json")


def _active_load_config():
    if _os_module.path.exists(ACTIVE_CONFIG_FILE):
        try:
            with open(ACTIVE_CONFIG_FILE, "r", encoding="utf-8") as f:
                cfg = json.load(f) or {}
                return {
                    "uid": str(cfg.get("uid", "") or "").strip(),
                    "password": str(cfg.get("password", "") or "").strip(),
                    "two_fa_secret": str(cfg.get("two_fa_secret", "") or "").strip(),
                    "machine_id": str(cfg.get("machine_id", "") or "").strip(),
                    "proxy_mode": str(cfg.get("proxy_mode", "") or "").strip(),
                }
        except Exception:
            pass
    return {"uid": "", "password": "", "two_fa_secret": "", "machine_id": "", "proxy_mode": ""}


def _active_save_config(cfg):
    with open(ACTIVE_CONFIG_FILE, "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False, indent=2)


def _active_load_session():
    if _os_module.path.exists(ACTIVE_SESSION_FILE):
        try:
            with open(ACTIVE_SESSION_FILE, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            pass
    return None


def _active_save_session(cookie, tokens, access_token):
    data = {
        "cookie": cookie,
        "tokens": tokens,
        "access_token": access_token,
        "saved_at": time.time(),
    }
    with open(ACTIVE_SESSION_FILE, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


def _active_clear_session():
    if _os_module.path.exists(ACTIVE_SESSION_FILE):
        _os_module.remove(ACTIVE_SESSION_FILE)


def _active_check_session_alive(cookie, proxies=None):
    """Trả về True/False/None — mọi request phải qua proxy nếu đã cấu hình."""
    cookie = str(cookie or "").strip()
    if not _re_module.search(r"(?:^|;\s*)c_user=\d+", cookie):
        return False
    # Yêu cầu proxy bắt buộc: nếu có proxies thì chỉ dùng proxy, không fallback direct
    if proxies is None:
        proxies = _ahp_get_proxy()
    if not proxies:
        return None  # không có proxy -> không thể kiểm tra, coi như inconclusive

    session = requests.Session()
    session.trust_env = False
    session.proxies.update(proxies)
    try:
        resp = session.get(
            "https://www.facebook.com/me",
            headers={
                "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                              "AppleWebKit/537.36 (KHTML, like Gecko) "
                              "Chrome/143.0.0.0 Safari/537.36",
                "Cookie": cookie,
            },
            allow_redirects=False,
            timeout=(5, 8),
        )
    except requests.RequestException:
        return None
    finally:
        session.close()

    location = str(resp.headers.get("Location", "") or "").lower()
    body = str(resp.text or "").lower()
    if any(marker in location for marker in ("/login/", "login.php")):
        return False
    if 'id="login_form"' in body or 'name="login"' in body:
        return False
    if resp.status_code == 200:
        return True
    if resp.status_code in (301, 302, 303, 307, 308) and location:
        return True
    return None


def _active_safe_connection_error(error):
    """Hide proxy credentials before returning a connection error to the UI."""
    message = str(error or "unknown")
    return _re_module.sub(r"(?i)(https?://)([^/@\s]+)@", r"\1***@", message)


def _active_mask_proxy(proxy_dict):
    """Chuỗi mô tả proxy không kèm user/pass để ghi log."""
    try:
        return _active_safe_connection_error(str(proxy_dict.get("http", "") or ""))
    except Exception:
        return ""


def _active_acquire_proxy(proxy_mode, logs):
    """
    Lấy proxy (thuecloud/kiot) từ Setting Proxy trước khi login.
    Trả về (proxy_dict, proxy_http). Nếu không lấy được proxy thì trả (None, "")
    và ghi log lý do - luồng Active vẫn chạy tiếp bằng kết nối trực tiếp.
    """
    mode = str(proxy_mode or "").strip().lower() or "thuecloud"
    if mode == "socknode":
        try:
            proxy_dict = build_socknode_proxies()
            if not proxy_dict:
                logs.append("[PROXY] Chưa cấu hình Socknode -> dùng kết nối trực tiếp.")
                return None, ""
            logs.append(f"[PROXY] Dùng socknode: {_active_mask_proxy(proxy_dict)}")
            return proxy_dict, str(proxy_dict.get("http", "") or "")
        except Exception as e:
            logs.append(f"[PROXY] Không lấy được Socknode: {_active_safe_connection_error(e)} -> dùng kết nối trực tiếp.")
            return None, ""

    try:
        proxy_key, proxy_info, proxy_errors = get_proxy_from_global_settings(mode)
    except Exception as e:
        logs.append(f"[PROXY] Không lấy được proxy {mode}: {_active_safe_connection_error(e)}")
        return None, ""

    if not proxy_info:
        error_detail = _active_safe_connection_error("\n".join(proxy_errors)) if proxy_errors else "Không lấy được proxy"
        logs.append(f"[PROXY] {error_detail} -> dùng kết nối trực tiếp.")
        return None, ""

    proxy_http = str(proxy_info.get("http", "") or "")
    if not proxy_http:
        logs.append(f"[PROXY] Proxy {mode} rỗng -> dùng kết nối trực tiếp.")
        return None, ""

    try:
        if mode == "thuecloud":
            proxy_dict = ci_build_static_proxy(proxy_http)
        else:
            proxy_url = "http://" + proxy_http.replace("http://", "").replace("https://", "")
            proxy_dict = {"http": proxy_url, "https": proxy_url}
    except Exception as e:
        logs.append(f"[PROXY] Lỗi dựng proxy {mode}: {_active_safe_connection_error(e)} -> dùng kết nối trực tiếp.")
        return None, ""

    logs.append(f"[PROXY] Dùng {mode}: {_active_mask_proxy(proxy_dict)}")
    return proxy_dict, proxy_http


def _active_get_tokens(cookie, logs, proxies=None):
    # Gọn log: không in chi tiết WARMUP/HTML/TOKENS để đỡ rối UI.
    user_match = _re_module.search(r'c_user=(\d+)', cookie)
    if not user_match:
        raise ValueError("Không tìm thấy c_user trong cookie")

    user_id = user_match.group(1)
    request_headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/143.0.0.0 Safari/537.36 Edg/143.0.0.0",
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
        "Accept-Language": "en-US,en;q=0.9",
        "Sec-Fetch-Dest": "document",
        "Sec-Fetch-Mode": "navigate",
        "Sec-Fetch-Site": "same-origin",
        "Sec-Fetch-User": "?1",
        "Upgrade-Insecure-Requests": "1",
        "Cookie": cookie,
    }

    # Bắt buộc dùng proxy: không fallback trực tiếp
    if not proxies:
        proxies = _ahp_get_proxy()
    if not proxies:
        raise RuntimeError("Không lấy được proxy (socknode/thuecloud) — không gọi Facebook bằng kết nối trực tiếp")
    candidates = [("proxy", proxies)]
    connection_errors = []
    html = ""
    status_code = None
    selected_connection = ""

    for connection_name, connection_proxies in candidates:
        max_attempts = 1
        for attempt in range(1, max_attempts + 1):
            session = requests.Session()
            session.trust_env = False
            session.proxies.update(connection_proxies)
            session.headers.update(request_headers)

            try:
                session.get(
                    "https://www.facebook.com/",
                    timeout=(6, 12),
                    allow_redirects=True,
                )
            except requests.RequestException as e:
                safe_error = _active_safe_connection_error(e)
                connection_errors.append(f"proxy: {safe_error}")
                session.close()
                break

            try:
                token_pages = (
                    ("/settings/reactivation", "https://www.facebook.com/settings/reactivation"),
                    ("/profile.php", f"https://www.facebook.com/profile.php?id={user_id}"),
                    ("/", "https://www.facebook.com/"),
                )
                candidate_html = ""
                candidate_status = None
                candidate_path = ""
                for path_label, page_url in token_pages:
                    resp = session.get(
                        page_url,
                        timeout=(6, 12),
                        allow_redirects=True,
                    )
                    candidate_html = resp.text or ""
                    candidate_status = resp.status_code
                    candidate_path = path_label
                    if candidate_status < 400:
                        break
                    logs.append(f"[RETRY] {connection_name} {path_label} trả về HTTP {candidate_status}, thử trang khác...")
            except requests.RequestException as e:
                safe_error = _active_safe_connection_error(e)
                connection_errors.append(f"{connection_name}: {safe_error}")
                logs.append(
                    f"[RETRY] Lấy token qua {connection_name} thất bại "
                    f"({attempt}/{max_attempts}): {safe_error}"
                )
                session.close()
                break

            session.close()
            if candidate_status >= 400:
                error = f"HTTP {candidate_status}"
                connection_errors.append(f"{connection_name}: {error}")
                logs.append(f"[RETRY] {connection_name} trả về {error}")
                raise RuntimeError(f"Không lấy được trang token: {error}")

            if 'id="login_form"' in candidate_html:
                raise RuntimeError("Cookie hết hạn hoặc bị đá login (qua proxy)")

            html = candidate_html
            status_code = candidate_status
            selected_connection = connection_name
            if candidate_path and candidate_path != "/settings/reactivation":
                logs.append(f"[PAGE] Lấy token fallback qua {candidate_path} -> HTTP {candidate_status}")
            break

        if html:
            break

    if not html:
        detail = "; ".join(connection_errors[-3:]) or "unknown"
        raise RuntimeError(f"Lỗi kết nối khi lấy token sau khi đã thử lại: {detail}")

    if 'id="login_form"' in html:
        raise RuntimeError("Cookie hết hạn hoặc bị đá login")

    fb_dtsg_match = _re_module.search(r'"DTSGInitialData",\[\],\{"token":"(.*?)"\}', html)
    if not fb_dtsg_match:
        fb_dtsg_match = _re_module.search(r'name="fb_dtsg" value="([^"]+)"', html)

    lsd_match = _re_module.search(r'"LSD",\[\],\{"token":"(.*?)"\}', html)
    if not lsd_match:
        lsd_match = _re_module.search(r'"LSD",\[\],\{"token":"([^"]+)"\}', html)

    jazoest_match = _re_module.search(r'name="jazoest" value="(\d+)"', html) or _re_module.search(r'jazoest=(\d+)', html)

    if not (fb_dtsg_match and lsd_match and jazoest_match):
        html_preview = html[:300].replace('\n', ' ').replace('\r', ' ')
        raise RuntimeError(f"Không parse được fb_dtsg/lsd/jazoest (HTTP {status_code}): {html_preview}")

    fb_dtsg = fb_dtsg_match.group(1)
    try:
        fb_dtsg = build_full_fb_dtsg(fb_dtsg, cookie)
    except Exception:
        pass

    # Extract dynamic params
    dynamic_params = {}
    m = _re_module.search(r'"server_revision":(\d+)', html)
    if m:
        dynamic_params["__rev"] = m.group(1)
        dynamic_params["__spin_r"] = m.group(1)
    m = _re_module.search(r'"hsi":"(\d+)"', html)
    if m:
        dynamic_params["__hsi"] = m.group(1)
    m = _re_module.search(r'"__s":"([a-z0-9]+:[a-z0-9]+:[a-z0-9]+)"', html)
    if m:
        dynamic_params["__s"] = m.group(1)
    m = _re_module.search(r'"haste_session":"([^"]+)"', html)
    if m:
        dynamic_params["__hs"] = m.group(1)
    m = _re_module.search(r'"__spin_b":"([^"]+)"', html)
    if m:
        dynamic_params["__spin_b"] = m.group(1)
    else:
        dynamic_params["__spin_b"] = "trunk"
    m = _re_module.search(r'"__spin_t":(\d+)', html)
    if m:
        dynamic_params["__spin_t"] = m.group(1)
    dynamic_params["__crn"] = "comet.fbweb.CometReactivateProfileRoute"
    dynamic_params["__ccg"] = "EXCELLENT"
    dynamic_params["__comet_req"] = "15"

    tokens = {
        "user_id": user_id,
        "fb_dtsg": fb_dtsg,
        "lsd": lsd_match.group(1),
        "jazoest": jazoest_match.group(1),
        "dynamic": dynamic_params,
        "_active_connection": "direct" if selected_connection == "trực tiếp" else "proxy",
    }
    if proxies and selected_connection == "trực tiếp":
        logs.append("[NETWORK] Proxy lỗi; tiếp tục Active bằng kết nối trực tiếp.")
    logs.append("[OK] Đã lấy token Active.")
    return tokens


def _active_build_graphql_data(tokens, friendly_name, doc_id, variables):
    user_id = tokens["user_id"]
    fb_dtsg = tokens["fb_dtsg"]
    lsd = tokens["lsd"]
    jazoest = tokens["jazoest"]
    dyn = tokens.get("dynamic", {})
    import time as _time
    data = {
        "av": user_id,
        "__aaid": "0",
        "__user": user_id,
        "__a": "1",
        "__req": "1",
        "dpr": "1",
        "__ccg": dyn.get("__ccg", "EXCELLENT"),
        "__comet_req": dyn.get("__comet_req", "15"),
        "fb_dtsg": fb_dtsg,
        "jazoest": jazoest,
        "lsd": lsd,
        "__spin_b": dyn.get("__spin_b", "trunk"),
        "__spin_t": dyn.get("__spin_t", str(int(_time.time()))),
        "__crn": dyn.get("__crn", "comet.fbweb.CometReactivateProfileRoute"),
        "fb_api_caller_class": "RelayModern",
        "fb_api_req_friendly_name": friendly_name,
        "server_timestamps": "true",
        "variables": json.dumps(variables),
        "doc_id": doc_id,
    }
    if "__rev" in dyn:
        data["__rev"] = dyn["__rev"]
        data["__spin_r"] = dyn["__rev"]
    if "__hsi" in dyn:
        data["__hsi"] = dyn["__hsi"]
    if "__s" in dyn:
        data["__s"] = dyn["__s"]
    if "__hs" in dyn:
        data["__hs"] = dyn["__hs"]
    return data


def _active_reactivate_mutation(cookie, tokens, profile_id, logs):
    lsd = tokens["lsd"]
    url = "https://www.facebook.com/api/graphql/"
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/143.0.0.0 Safari/537.36",
        "Accept": "*/*",
        "Content-Type": "application/x-www-form-urlencoded",
        "Origin": "https://www.facebook.com",
        "Referer": "https://www.facebook.com/settings/reactivation",
        "X-FB-Friendly-Name": "ReactivateProfileMutation",
        "X-FB-LSD": lsd,
        "Cookie": cookie,
    }
    data = _active_build_graphql_data(
        tokens,
        "ReactivateProfileMutation",
        "30461474920118000",
        {"profile_id": profile_id, "delegate_page_id": None}
    )
    proxies = _ahp_get_proxy()
    if not proxies:
        logs.append("[LỖI] Không có proxy cho mutation Active.")
        raise RuntimeError("Không có proxy cho mutation Active")
    resp = requests.post(url, headers=headers, data=data, proxies=proxies, timeout=30)
    logs.append(f"[MUTATION] Status code: {resp.status_code} cho profile_id {profile_id}")
    logs.append(resp.text[:200])
    i_user = resp.cookies.get("i_user")
    if i_user:
        logs.append(f"[MUTATION] i_user nhận được: {i_user}")


def _active_reactivate_root(cookie, tokens, logs, proxies=None):
    """
    Flow liên tục dùng requests.Session():
    1. GET /settings/reactivation để thiết lập server context
    2. Extract dynamic params + fresh fb_dtsg/lsd từ HTML
    3. POST ReactivateProfileRootQuery trên cùng session (với full GraphQL params)
    4. POST ReactivateProfileMutation cho từng profile trên cùng session
    Reference: fb_reactivate_gui.py
    """
    import time as _time
    user_id = tokens["user_id"]
    fb_dtsg = tokens["fb_dtsg"]
    lsd = tokens["lsd"]
    jazoest = tokens["jazoest"]

    # Toàn bộ luồng Active bắt buộc qua proxy đã lấy ở đầu flow
    if not proxies:
        proxies = _ahp_get_proxy()
    if not proxies:
        logs.append("[LỖI] Không có proxy cho Reactivate — hủy.")
        raise RuntimeError("Không có proxy cho Reactivate")

    # Tạo session liên tục
    sess = requests.Session()
    sess.trust_env = False
    if proxies:
        sess.proxies.update(proxies)
    sess.headers.update({
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/143.0.0.0 Safari/537.36",
        "Accept-Language": "en-US,en;q=0.9",
        "Cookie": cookie,
    })

    # BƯỚC 1: Visit /settings/reactivation
    try:
        page_resp = sess.get(
            "https://www.facebook.com/settings/reactivation",
            headers={
                "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
                "Sec-Fetch-Dest": "document",
                "Sec-Fetch-Mode": "navigate",
                "Sec-Fetch-Site": "none",
                "Sec-Fetch-User": "?1",
                "Upgrade-Insecure-Requests": "1",
            },
            timeout=(6, 15),
            allow_redirects=True,
        )
    except Exception as e:
        logs.append(f"[LỖI] Không truy cập được /settings/reactivation: {e}")
        return

    page_html = page_resp.text

    if 'id="login_form"' in page_html:
        logs.append("[LỖI] Cookie hết hạn hoặc bị đá login!")
        raise RuntimeError("Cookie hết hạn hoặc bị đá login")

    # Extract dynamic params từ HTML live
    dyn = {}
    m = _re_module.search(r'"server_revision":(\d+)', page_html)
    if m:
        dyn["__rev"] = m.group(1)
        dyn["__spin_r"] = m.group(1)
    m = _re_module.search(r'"hsi":"(\d+)"', page_html)
    if m:
        dyn["__hsi"] = m.group(1)
    m = _re_module.search(r'"haste_session":"([^"]+)"', page_html)
    if m:
        dyn["__hs"] = m.group(1)
    m = _re_module.search(r'"__spin_b":"([^"]+)"', page_html)
    dyn["__spin_b"] = m.group(1) if m else "trunk"
    m = _re_module.search(r'"__spin_t":(\d+)', page_html)
    dyn["__spin_t"] = m.group(1) if m else str(int(_time.time()))

    # Re-extract fb_dtsg/lsd fresh từ trang reactivation
    fb_dtsg_match2 = _re_module.search(r'"DTSGInitialData",\[\],\{"token":"(.*?)"\}', page_html)
    lsd_match2 = _re_module.search(r'"LSD",\[\],\{"token":"(.*?)"\}', page_html)
    if fb_dtsg_match2:
        fb_dtsg = fb_dtsg_match2.group(1)
    if lsd_match2:
        lsd = lsd_match2.group(1)

    # BƯỚC 2: POST ReactivateProfileRootQuery trên cùng session
    graphql_url = "https://www.facebook.com/api/graphql/"

    gql_headers = {
        "Accept": "*/*",
        "Content-Type": "application/x-www-form-urlencoded",
        "Origin": "https://www.facebook.com",
        "Referer": "https://www.facebook.com/settings/reactivation",
        "Sec-CH-Prefers-Color-Scheme": "dark",
        "Sec-CH-UA": '"Google Chrome";v="143", "Chromium";v="143", "Not A(Brand";v="24"',
        "Sec-CH-UA-Full-Version-List":
            '"Google Chrome";v="143.0.7499.193", '
            '"Chromium";v="143.0.7499.193", '
            '"Not A(Brand";v="24.0.0.0"',
        "Sec-CH-UA-Mobile": "?0",
        "Sec-CH-UA-Model": '""',
        "Sec-CH-UA-Platform": '"Windows"',
        "Sec-CH-UA-Platform-Version": '"19.0.0"',
        "Sec-Fetch-Dest": "empty",
        "Sec-Fetch-Mode": "cors",
        "Sec-Fetch-Site": "same-origin",
        "X-ASBD-ID": "359341",
        "X-FB-Friendly-Name": "ReactivateProfileRootQuery",
        "X-FB-LSD": lsd,
    }

    root_data = {
        "av": user_id,
        "__aaid": "0",
        "__user": user_id,
        "__a": "1",
        "__req": "1",
        "__hs": "20467.HCSV2:comet_pkg.2.1...0",
        "dpr": "1",
        "__ccg": "EXCELLENT",
        "__rev": "1031952138",
        "__spin_r": "1031952138",
        "__s": "i9edgm:agnmzz:6u0ft3",
        "__hsi": "7595019876120210838",
        "__dyn": (
            "7xe5WK1ixt0mUyEqxemh0no6u5U4e1Nxt3odE98K360O8G0IE6u3y4o2Gw6QCwjE1EEc87m0yE462mcw5Mx62G3i0"
            "Bo2ygao1aU2sx-3m1CK0zEkxe2GewGw9a2SU4i5oe8cEW4-5o4q3y261Qw4DwLyEbUGdwtU2ew8O321LwTwKG4Urw"
            "Fg2Xwr86C1nwro-5oabDzUiBG2OUqwjVqwLwHwea1wweW2K3a2q6E"
        ),
        "__csr": (
            "jgz4dh4r6tR-zqbbPmKRa-BdOOHbv4EBjOrZQBiA9GC--EWjFUGbtXFiXqhaiQtdBiLvKV4qVABmAVlBOpqwFACwF"
            "iz46oqByESJ17x2hoy9x6maxeuEd8bayECm5rAz8Ku1nzoO7pUW2W4u8wj432dy83mwCwZxG3u3e8xS3CUbUnwAwk"
            "ogwDx-2y1Ew8O2O3ymu367UfEnxe3O2im2G3WuEuws87abzVu6oqwi83wwZwJwfi0aLw4bw4PDg0ze3O0mK0jW360"
            "QE01uQU0hJo0w-0ki9w1hG1IDoho0pCyu1jy5o0l2w0SIc080o0bPqoeo0fAo08Mo1EE081Xw3E8"
        ),
        "__hsdp": (
            "l5SyhO9Fk7Q5EqehAcjlFSmQlzSgxdhbGih4DIwDCah9448iLiqgUglGy1O78xtpa8lqFqi4y6pkC8iryibyF8yC-a"
            "iiQDlVlFtqa89HWAm4BLGC7GybFfHAkxqET9N215KRqhXDXKV4V2rm4omxyUKXxq2qfx2axuWomGichm4Uc-x8oUO"
            "f89xoV8rAAs-IgyAAHbdftna9IlBpB6VT5EnK7baLq8Qm5RaEFUZedy4m4VVUgBDBUO268VEsDABBxSfQ5EGhyxgc"
            "Wqyo42EvwHDg-68twYDyK3a3q2mewwwoEdUCdK8ByULAEAwpU15Uy4828wJUeo6e1twMw8a4o2ewGwd60ie0eJw2J"
            "E0HS09jxy1Cw4AwaW0gm1pw2b83gw2rE1VE1G80tawh80gPG3S08Kw6Ew4Kw6tw5Gw1s-0ky06xE"
        ),
        "__hblp": (
            "02xU4-0nC5U0Cm1Dwam0Ro7qfxy2K0QU1eU0Nu0ie0_818U0Aa0mHwywRw1hC0fUw23E1781383jw2rE3Xwcm3G0k"
            "21hwko29w1di2K0mS14w3bU10WwZwtU1JE1G8886yaGE2jwbO1dwnUcE28wBxq0F85a05v82awbS0EU0nyw"
        ),
        "__sjsp": (
            "l5SyhO9Fk7Q5Eq9hegNd99-9hk49BAA4Cyo9XAiBeN9d9d1h5qEwswBngB2GBy4iaxCEgCzUyK4oyQmUJ2ry2q-8U"
            "im-GouG8KA-Khi29UEJc42KRqhXDXKUCvJohwLxe0xrG22cw4Uw2LWw3Qo06Ye0qy"
        ),
        "__comet_req": "15",
        "fb_dtsg": fb_dtsg,
        "jazoest": jazoest,
        "lsd": lsd,
        "__spin_r": "1031952138",
        "__spin_b": "trunk",
        "__spin_t": "1768353366",
        "__crn": "comet.fbweb.CometReactivateProfileRoute",
        "fb_api_caller_class": "RelayModern",
        "fb_api_req_friendly_name": "ReactivateProfileRootQuery",
        "server_timestamps": "true",
        "variables": "{}",
        "doc_id": "9878455382192938",
    }
    if "__rev" in dyn:
        root_data["__rev"] = dyn["__rev"]
        root_data["__spin_r"] = dyn["__rev"]
    if "__hsi" in dyn:
        root_data["__hsi"] = dyn["__hsi"]
    if "__hs" in dyn:
        root_data["__hs"] = dyn["__hs"]

    resp = sess.post(graphql_url, headers=gql_headers, data=root_data, timeout=30)

    text = resp.text
    if text.startswith("for (;;);"):
        raw_json = text[len("for (;;);"):]
    else:
        raw_json = text
    try:
        json_data = json.loads(raw_json)
    except Exception as e:
        logs.append(f"Không parse JSON được: {e}")
        logs.append("Raw response (500 chars): " + text[:500])
        return

    # Check error
    if "error" in json_data and "data" not in json_data:
        err_code = json_data.get('error')
        err_summary = json_data.get('errorSummary') or json_data.get('errorDescription') or 'Facebook trả lỗi'
        raise RuntimeError(f"ReactivateProfileRootQuery lỗi {err_code}: {err_summary}")

    try:
        dp = json_data["data"]["viewer"]["deactivated_profiles"]
    except Exception as e:
        logs.append(f"Không tìm thấy 'deactivated_profiles': {e}")
        logs.append(json.dumps(json_data, ensure_ascii=False, indent=2))
        return
    deleted = dp.get("deleted") or []
    deactivated = dp.get("deactivated") or []
    profiles = []
    for item in deleted:
        prof = item.get("profile") or item
        pid = prof.get("id")
        name = prof.get("name")
        if pid:
            profiles.append((pid, name, "deleted"))
    for item in deactivated:
        prof = item.get("profile") or item
        pid = prof.get("id")
        name = prof.get("name")
        if pid:
            profiles.append((pid, name, "deactivated"))
    if not profiles:
        logs.append("[OK] Không có profile cần kích hoạt lại.")
        return
    logs.append(f"[REACTIVATE] Có {len(profiles)} profile cần kích hoạt lại.")

    # BƯỚC 3: Gọi mutation cho từng profile trên cùng session
    ok_count = 0
    fail_count = 0
    timeout_count = 0
    for pid, name, kind in profiles:

        mut_headers = dict(gql_headers)
        mut_headers["X-FB-Friendly-Name"] = "ReactivateProfileMutation"

        mut_data = {
            "av": user_id,
            "__aaid": "0",
            "__user": user_id,
            "__a": "1",
            "__req": "1v",
            "__hs": "20467.HCSV2:comet_pkg.2.1...0",
            "dpr": "1",
            "__ccg": "EXCELLENT",
            "__rev": "1031952138",
            "__spin_r": "1031952138",
            "__s": "kndu8o:agnmzz:6u0ft3",
            "__hsi": "7595019876120210838",
            "__dyn": (
                "7xeUjGU5a5Q1ryaxG4Vp41twWwIxu13wFwhUngS3q2ibwNw9G2Sawba1DwUx60GE3Qwb-q7oc81EEc87m221Fwgo9o"
                "O0n24oaEnxO0Bo7O2l2Utwqo31wiE4u9x-3m1mzXw8W58jwGzEaE5e3ym2SU4i5oe8cEW4-5pUfEe88o4Wm7-2K0-ob"
                "UG2-azqwt8eo5d08O321LyUaUbGxe6Uak0zU8oC1Hg6C13xecwBwWzUlwEKufxamEbbxG1fBG2-2K2G1Rwgo620XEa"
                "UcEK6Eqwby"
            ),
            "__csr": (
                "jgQwmRYjPiYRHsiJldNAYIl7PcZOGgYPQzrHikIX_lahT-BbOF4Ot4FEzqbeXipHqTlqnBmBdAuiULDF6HiGbGXjAF"
                "4l345ryFoB4yESJ3Tx2hoyVoWF4uFGAADGui2eU-i5toG9BxmV8ObDxe7VEyEgzoO7pUGVU9EhUy5odAbwAzuq1Nxa"
                "2i2O4XzA3J1G7EowPy8twHzrwLxu2i8wi8gwDx-2iUaQ2Wcw_zoS322O3ymu367UfK5oOq3O2im2G3WuEuzo5qbwsE"
                "KfBUpxG18we3wXDg983Qw2HU12U158uDg1TE5i3O2u0gy3G0x82KyEy2y0QE05ku014Yw0e4W0UU2cyo0L9w23U1h8"
                "C056E6Otx5w3nE2Gw2n8DwkUxm05gE09kU1Y80CsM0w1woU0bqqoeo0pcw23E0sRw0ytwzw6yw1We8wmHw4Eo3cw6Ew"
            ),
            "__hsdp": (
                "gN78Oa7agGbxEV6gN0EzAqJFSgx1WQQhd8AgCJCah9448pbqhgOzAE4UyCDn8iyA8yOEi88kG4EWowyctcGW8x9598w"
                "xll97MX7hUS95A16mGdOsgwhjn4awJJdegDRyFEmxyUKXxq5UQxFll9cxp3hWKDxiF8N58aGQYwaf63UzgKdO2omei"
                "Fx1JAI49ewijdF8lBpB6VT5EnSfzbazEzhoAoBaHB9hFQUS8hp98Cuu49pVucwxGnCxOuimm7o_gmyF6a50ICFG8g8"
                "ouG7UO7Gefxybizp8CcxZ7ABUcEKmdc4o9pVEXEEy2p0WwTyoSUymby-iyiomm7odl83ue82m3Z9A88x25obEG2Saw"
                "BDUlwxU4G685R1C5oaESVk3W4o24yoG7U7O19yE3Wg9UmG0ga085z5Wg7i1JwijofS0AE2hw_wk81bU5265K0hO0qe"
                "0HUowpE2cw9u0HE11oy1gwCw2140Q80CW0uq0ie0x80j-w2iU4i0fqwmawZwPw5cwaS0qyE1aU3twb-0ME2Dw1jK0A"
                "U35w8a0vm04A8"
            ),
            "__hblp": (
                "0oEeU3Bw42xq8wCCo2Fwc-5UCm7o3rwi814EnwjU2Bwdm1SzUoyUtUSm0HEgwlE5S0xEcU0IS5o3XxS9yE2XwRwe66"
                "8a8mG0ga0im0mHwywRxa1bwdC0Ao1M87e0hC0fUw6ZwjK2q6U35xe0QUee0Qo2Hwoo1o83Xwcm2i5o13ocFo4K1hw8"
                "C048E2NwHw5Jwh80O-0GE425Z0Zwwxa13w48waS0JE3NG7o9E46aGE2jwbO222O1vxC6828xa4EjHwaa1iw_w20U1b"
                "U5G2e0ga0xE2ayUbE22wae0kKm1cw7Gw2gElwl8"
            ),
            "__sjsp": (
                "gN78Oa7agGbxEV6gN14QyehGSDp247fjh4Qy9DiQuV4AggxAJF53aeiwjyaXlsxa8lqb-y9y6oGkOah2Cz7j8-y8inq"
                "8xkJqkAv7Oh4t7zoAmg4pqET9N215dsgG2SQ8D_maCwLzXwOxum-2WWK5aAz48yGKj81jxC0F8xK0x8dEK1Qw5kxWE2"
                "9glwei0l60-o06Ye0qy"
            ),
            "__comet_req": "15",
            "fb_dtsg": fb_dtsg,
            "jazoest": jazoest,
            "lsd": lsd,
            "__spin_r": "1031952138",
            "__spin_b": "trunk",
            "__spin_t": "1768353366",
            "__crn": "comet.fbweb.CometReactivateProfileRoute",
            "fb_api_caller_class": "RelayModern",
            "fb_api_req_friendly_name": "ReactivateProfileMutation",
            "server_timestamps": "true",
            "variables": json.dumps({"profile_id": pid, "delegate_page_id": None}),
            "doc_id": "30461474920118000",
        }
        if "__rev" in dyn:
            mut_data["__rev"] = dyn["__rev"]
            mut_data["__spin_r"] = dyn["__rev"]
        if "__hsi" in dyn:
            mut_data["__hsi"] = dyn["__hsi"]
        if "__hs" in dyn:
            mut_data["__hs"] = dyn["__hs"]

        try:
            mut_resp = sess.post(graphql_url, headers=mut_headers, data=mut_data, timeout=(8, 25))
        except requests.exceptions.ReadTimeout:
            timeout_count += 1
            logs.append(f"[WARN] Reactivate timeout profile_id={pid}; bỏ qua profile này.")
            continue
        except requests.RequestException as e:
            fail_count += 1
            logs.append(f"[WARN] Reactivate lỗi mạng profile_id={pid}: {type(e).__name__}")
            continue

        mut_text = mut_resp.text or ""
        mut_body = mut_text[9:] if mut_text.startswith('for (;;);') else mut_text
        try:
            mut_json = json.loads(mut_body)
        except Exception:
            mut_json = {}

        if mut_resp.status_code == 200 and isinstance(mut_json, dict) and mut_json.get("data", {}).get("reactivate_profile"):
            ok_count += 1
            logs.append(f"[OK] Reactivate profile_id={pid}")
            continue

        fail_count += 1
        err_msg = "Facebook không trả success"
        if isinstance(mut_json, dict):
            err_obj = mut_json.get("error") or mut_json.get("errors")
            if isinstance(err_obj, list) and err_obj:
                err_obj = err_obj[0]
            if isinstance(err_obj, dict):
                err_msg = err_obj.get("message") or err_obj.get("summary") or err_msg
            elif err_obj:
                err_msg = str(err_obj)
        logs.append(f"[WARN] Reactivate thất bại profile_id={pid}: {err_msg}")

    logs.append(f"[REACTIVATE] Xong: {ok_count} OK, {fail_count} lỗi, {timeout_count} timeout.")


@app.route('/api/active-save-config', methods=['POST'])
@admin_required
def active_save_config():
    data = request.json or {}
    cfg = {
        "uid": data.get("uid", "").strip(),
        "password": data.get("password", "").strip(),
        "two_fa_secret": data.get("two_fa_secret", "").strip(),
        "machine_id": data.get("machine_id", "").strip(),
        "proxy_mode": data.get("proxy_mode", "").strip(),
    }
    _active_save_config(cfg)
    return jsonify({"success": True})


@app.route('/api/active-load-config', methods=['GET'])
@admin_required
def active_load_config():
    cfg = _active_load_config()
    return jsonify({"success": True, "config": cfg})


def _active_login_internal(uid, password, two_fa_secret="", machine_id="", proxies=None, logs=None):
    """Login Active; nếu proxy lỗi kết nối hoặc bị abusive thì tự thử lại bằng mạng trực tiếp."""
    from core.login_2fa import FacebookLogin

    mid_to_use = str(machine_id or "").strip()
    if not mid_to_use:
        try:
            cfg_mid = _active_load_config()
            mid_to_use = str(cfg_mid.get("machine_id", "") or "").strip()
        except Exception:
            mid_to_use = ""
    else:
        try:
            cfg_mid2 = _active_load_config()
            cfg_mid_val = str(cfg_mid2.get("machine_id", "") or "").strip()
            if cfg_mid_val and cfg_mid_val != mid_to_use:
                if logs is not None:
                    logs.append(f"[LOGIN] machine_id trong config mới hơn, dùng ***{cfg_mid_val[-6:]} thay vì ***{mid_to_use[-6:]}")
                mid_to_use = cfg_mid_val
        except Exception:
            pass

    def do_login(login_proxies, mid_val):
        fb = FacebookLogin(
            uid_phone_mail=uid,
            password=password,
            twwwoo2fa=two_fa_secret if two_fa_secret else "",
            machine_id=mid_val if mid_val else None,
            convert_all_tokens=False,
            proxies=login_proxies,
        )
        return fb.login()

    if logs is not None:
        logs.append(f"[LOGIN] Gửi login với machine_id={'***'+mid_to_use[-6:] if mid_to_use else '(auto-generate)'} proxies={'có' if proxies else 'không'}")

    try:
        result = do_login(proxies, mid_to_use)
    except Exception as error:
        result = {"success": False, "error": str(error)}

    # Bắt buộc qua proxy: không fallback trực tiếp, báo lỗi rõ để đổi proxy
    if logs is not None and not result.get("success"):
        err = str((result or {}).get("error") or "")
        if proxies and any(k in err.lower() for k in ("proxy", "public key", "pwd_key_fetch", "abusive", "deemed abusive")):
            logs.append(f"[LỖI] Login qua proxy thất bại: {err} — kiểm tra lại proxy socknode/thuecloud.")
    return result


@app.route('/api/active/login', methods=['POST'])
@admin_required
def active_login_api():
    """Login để lấy cookie cho Active Page."""
    cfg = _active_load_config()
    uid = cfg.get("uid", "").strip()
    password = cfg.get("password", "").strip()
    two_fa_secret = cfg.get("two_fa_secret", "").strip()
    machine_id = cfg.get("machine_id", "").strip()

    if not uid or not password:
        return jsonify({"success": False, "error": "Thiếu UID/Password trong config Active Page"})

    try:
        # Login qua proxy thuecloud đã có sẵn (lấy trước khi login)
        proxy_mode = str(cfg.get("proxy_mode", "") or "").strip() or "thuecloud"
        proxy_logs: list = []
        proxy_dict, _ = _active_acquire_proxy(proxy_mode, proxy_logs)
        result = _active_login_internal(uid, password, two_fa_secret, machine_id, proxies=proxy_dict, logs=proxy_logs)
        if not result.get('success'):
            error_msg = result.get('error', '') or result.get('error_user_msg', 'Login thất bại')
            return jsonify({"success": False, "error": error_msg})

        cookie = result.get('cookie', '')
        if not cookie:
            cookies_value = result.get('cookies', '')
            if isinstance(cookies_value, dict):
                cookie = cookies_value.get('string', '')
            else:
                cookie = cookies_value

        if not isinstance(cookie, str) or not cookie.strip():
            return jsonify({"success": False, "error": "Không lấy được cookie sau khi login"})

        _ahp_save_cookie_cache(cookie)
        datr = _active_update_machine_id_from_cookie(cookie)
        return jsonify({"success": True, "cookie": cookie, "datr": datr, "machine_id": datr})
    except Exception as e:
        return jsonify({"success": False, "error": str(e)})


@app.route('/api/active/do-work', methods=['POST'])
@admin_required
def active_do_work():
    """
    Endpoint gộp: thử dùng cookie có sẵn → nếu hết hạn thì login → lấy token → chạy reactivate.
    Frontend gửi optional cookie từ localStorage.
    """
    data = request.json or {}
    provided_cookie = data.get('cookie', '')
    proxy_mode = data.get('proxy_mode', '').strip()

    logs = []
    try:
        cookie = provided_cookie
        need_login = True

        # Lấy proxy trước để login và toàn bộ luồng đi qua cùng 1 kết nối
        proxy_dict, proxy_http = _active_acquire_proxy(proxy_mode, logs)

        if cookie:
            logs.append("[CHECK] Đang kiểm tra cookie...")
            cookie_status = _active_check_session_alive(cookie, proxy_dict)
            if cookie_status is False:
                logs.append("[EXPIRED] Cookie hết hạn, login lại...")
                cookie = None
            else:
                if cookie_status is None:
                    logs.append("[WARN] Không xác minh được qua mạng; tiếp tục thử cookie hiện có.")
                else:
                    logs.append("[OK] Cookie còn sống, bỏ qua login.")
                need_login = False

        if not cookie:
            cfg = _active_load_config()
            uid = cfg.get("uid", "").strip()
            password = cfg.get("password", "").strip()
            two_fa_secret = cfg.get("two_fa_secret", "").strip()
            machine_id = cfg.get("machine_id", "").strip()

            if not uid or not password:
                return jsonify({"success": False, "error": "Thiếu UID/Password", "logs": logs})

            logs.append("[LOGIN] Đang login...")
            result = _active_login_internal(uid, password, two_fa_secret, machine_id, proxies=proxy_dict, logs=logs)
            if not result.get('success'):
                error_msg = result.get('error', '') or result.get('error_user_msg', 'Login thất bại')
                logs.append(f"[LỖI] {error_msg}")
                return jsonify({"success": False, "error": error_msg, "logs": logs})

            raw_cookie = result.get('cookie', '')
            if not raw_cookie:
                raw_cookie = result.get('cookies', '')
                if isinstance(raw_cookie, dict):
                    raw_cookie = raw_cookie.get('string', '')
            if not isinstance(raw_cookie, str) or not raw_cookie.strip():
                raise RuntimeError("Không lấy được cookie sau khi login")
            cookie = raw_cookie
            _ahp_save_cookie_cache(cookie)
            logs.append("[OK] Login thành công!")

        tokens = _active_get_tokens(cookie, logs, proxy_dict)
        _active_save_session(cookie, tokens, tokens.get("access_token", ""))

        _active_reactivate_root(cookie, tokens, logs, proxy_dict)
        return jsonify({"success": True, "logs": logs})
    except Exception as e:
        logs.append(f"[LỖI] {e}")
        _active_clear_session()
        return jsonify({"success": False, "error": str(e), "logs": logs})


def _active_start_internal(uid, password, two_fa_secret="", machine_id="", proxy_mode="kiot", frontend_cookie=""):
    if not uid or not password:
        return {"success": False, "error": "Thiếu UID hoặc Password", "logs": []}

    logs = []
    try:
        cookie = ""
        tokens = {}
        access_token = ""

        # Lấy proxy thuecloud/kiot trước khi login - dùng chung cho toàn bộ luồng
        proxy_dict, proxy_http = _active_acquire_proxy(proxy_mode, logs)

        if frontend_cookie:
            logs.append("[COOKIE] Dùng cookie từ frontend...")
            cookie_status = _active_check_session_alive(frontend_cookie, proxy_dict)
            if cookie_status is False:
                logs.append("[WARN] Cookie đã hết hạn, đang login lại...")
                frontend_cookie = ""
            else:
                if cookie_status is None:
                    logs.append("[WARN] Không xác minh được qua mạng; tiếp tục thử cookie hiện có.")
                else:
                    logs.append("[OK] Cookie hợp lệ, bỏ qua login.")
                try:
                    cookie = frontend_cookie
                    tokens = _active_get_tokens(cookie, logs, proxy_dict)
                    _active_save_session(cookie, tokens, "")
                    logs.append("[CACHE] Đã lưu session.")
                except Exception as token_error:
                    logs.append(f"[WARN] Cookie frontend không lấy được token ({token_error}), đang login lại...")
                    cookie = ""
                    tokens = {}
                    frontend_cookie = ""

        if not cookie:
            session_data = _active_load_session()
            if session_data:
                saved_cookie = session_data.get("cookie", "")
                tokens = session_data.get("tokens", {})
                access_token = str(session_data.get("access_token", "") or "")
                logs.append("[CHECK] Đang kiểm tra session cũ...")
                session_status = _active_check_session_alive(saved_cookie, proxy_dict)
                if session_status is False:
                    logs.append("[EXPIRED] Session đã hết hạn, login lại...")
                    _active_clear_session()
                    session_data = None
                else:
                    if session_status is None:
                        logs.append("[WARN] Không xác minh được session qua mạng; tiếp tục thử session hiện có.")
                    else:
                        logs.append("[OK] Session còn sống, bỏ qua login.")
                    try:
                        cookie = saved_cookie
                        if not tokens:
                            tokens = _active_get_tokens(cookie, logs, proxy_dict)
                        _active_save_session(cookie, tokens, access_token)
                    except Exception as token_error:
                        logs.append(f"[EXPIRED] Session không lấy được token ({token_error}), login lại...")
                        cookie = ""
                        tokens = {}
                        _active_clear_session()
                        session_data = None

            if not cookie:
                logs.append("[LOGIN] Đang login...")
                result = _active_login_internal(
                    uid,
                    password,
                    two_fa_secret,
                    machine_id,
                    proxies=proxy_dict,
                    logs=logs,
                )
                if not result.get('success'):
                    error_msg = result.get('error', '') or result.get('error_user_msg', 'Login thất bại')
                    logs.append(f"[LỖI] Login thất bại: {error_msg}")
                    return {"success": False, "error": error_msg, "logs": logs}
                access_token = result['original_token']['access_token']
                cookie = result.get('cookie', '')
                if not cookie:
                    cookies_value = result.get('cookies', '')
                    if isinstance(cookies_value, dict):
                        cookie = cookies_value.get('string', '')
                    else:
                        cookie = cookies_value
                logs.append("[OK] Login thành công!")

                if not isinstance(cookie, str) or not cookie.strip():
                    raise RuntimeError("Không lấy được cookie string sau khi login")

                # Auto-sync machine_id từ datr trong cookie
                try:
                    _m = re.search(r'datr=([^;\s]+)', cookie or "")
                    _datr = _m.group(1).strip() if _m else ""
                    if _datr:
                        _cfg2 = _active_load_config()
                        if _datr != _cfg2.get("machine_id", "").strip():
                            _cfg2["machine_id"] = _datr
                            _active_save_config(_cfg2)
                except Exception:
                    pass

                try:
                    tokens = _active_get_tokens(cookie, logs, proxy_dict)
                except Exception as token_err:
                    raise RuntimeError(f"Không lấy được token qua proxy: {token_err}")
                _active_save_session(cookie, tokens, access_token)
                logs.append("[CACHE] Đã lưu session.")

        try:
            _active_reactivate_root(cookie, tokens, logs, proxy_dict)
        except Exception as react_error:
            msg = str(react_error)
            if "Cookie hết hạn" in msg or "bị đá login" in msg or "login_form" in msg.lower():
                logs.append(f"[WARN] Reactivate báo cookie chết ({msg}), đang login lại...")
                _active_clear_session()
                cookie = ""
                tokens = {}
                access_token = ""
            else:
                raise

        # Nếu cookie chết ở bước lấy token hoặc reactivate thì login lại 1 lần
        if not cookie:
            logs.append("[LOGIN] Cookie hết hạn, đang login lại bằng UID/password đã lưu...")
            result = _active_login_internal(uid, password, two_fa_secret, machine_id, proxies=proxy_dict, logs=logs)
            if not result.get('success'):
                err2 = result.get('error', '') or result.get('error_user_msg', 'Login thất bại')
                logs.append(f"[LỖI] Login lại thất bại: {err2}")
                return {"success": False, "error": err2, "logs": logs}
            access_token = result['original_token']['access_token']
            cookie = result.get('cookie', '') or (result.get('cookies', {}).get('string', '') if isinstance(result.get('cookies'), dict) else result.get('cookies', ''))
            if not isinstance(cookie, str) or not cookie.strip():
                raise RuntimeError("Không lấy được cookie string sau khi login lại")
            try:
                _m4 = re.search(r'datr=([^;\s]+)', cookie or "")
                _d4 = _m4.group(1).strip() if _m4 else ""
                if _d4:
                    _cfg4 = _active_load_config()
                    if _d4 != _cfg4.get("machine_id", "").strip():
                        _cfg4["machine_id"] = _d4
                        _active_save_config(_cfg4)
            except Exception:
                pass
            logs.append("[OK] Login lại thành công, đang lấy token mới...")
            tokens = _active_get_tokens(cookie, logs, proxy_dict)
            _active_save_session(cookie, tokens, access_token)
            logs.append("[CACHE] Đã lưu session mới.")
            _active_reactivate_root(cookie, tokens, logs, proxy_dict)

        # Mark this exact cookie/token pair as freshly validated for page load.
        _active_save_session(cookie, tokens, access_token)
        return {"success": True, "logs": logs, "cookie": cookie}
    except Exception as e:
        logs.append(f"[LỖI] {e}")
        # Không xóa session ngay nếu lỗi không liên quan cookie, nhưng với lỗi cookie chết thì xóa để lần sau buộc login
        if "Cookie hết hạn" in str(e) or "bị đá login" in str(e):
            _active_clear_session()
        return {"success": False, "error": str(e), "logs": logs}


@app.route('/api/active-start', methods=['POST'])
@admin_required
def active_start():
    data = request.json or {}
    # Frontend chỉ cần gửi cookie; UID/password/proxy ưu tiên lấy từ file cấu hình đã lưu
    # để giảm một request qua Cloudflare và tránh trường hợp active-load-config trả rỗng.
    cfg_file = _active_load_config()
    uid = str(data.get("uid", "") or "").strip() or str(cfg_file.get("uid", "") or "").strip()
    password = str(data.get("password", "") or "").strip() or str(cfg_file.get("password", "") or "").strip()
    two_fa_secret = str(data.get("two_fa_secret", "") or "").strip() or str(cfg_file.get("two_fa_secret", "") or "").strip()
    machine_id = str(data.get("machine_id", "") or "").strip() or str(cfg_file.get("machine_id", "") or "").strip()
    proxy_mode = str(data.get("proxy_mode", "") or "").strip() or str(cfg_file.get("proxy_mode", "") or "").strip()
    cookie = str(data.get("cookie", "") or "").strip()
    result = _active_start_internal(uid, password, two_fa_secret, machine_id, proxy_mode, cookie)
    if result.get("success"):
        active_cookie = str(result.get("cookie") or "").strip()
        if active_cookie:
            _ahp_save_cookie_cache(active_cookie)
        _datr2 = ""
        try:
            import re as _re2
            _m2 = _re2.search(r'datr=([^;\s]+)', active_cookie or "")
            _datr2 = _m2.group(1).strip() if _m2 else ""
        except Exception:
            _datr2 = ""
        return jsonify({
            "success": True,
            "logs": result.get("logs", []),
            "cookie": active_cookie,
            "datr": _datr2,
            "machine_id": _datr2,
        })
    return jsonify({"success": False, "error": result.get("error", "Lỗi không xác định"), "logs": result.get("logs", [])})


@app.route('/api/active-get-cookie', methods=['GET'])
@admin_required
def active_get_cookie():
    """Trả về cookie từ session_active.json nếu có"""
    session_data = _active_load_session()
    if not session_data:
        return jsonify({"success": False, "error": "Chưa có session Active"})
    cookie = session_data.get("cookie", "")
    if not cookie:
        return jsonify({"success": False, "error": "Session không có cookie"})
    return jsonify({"success": True, "cookie": cookie})


# ================== LINK NHÂN BẢN API ==================

import string as _str_module

CLONE_API_KEY = ""
CLONE_TARGET_WORKER_URL = "https://api.traffic90.com/api/v1/worker-spam/update-status/{mid}"


def _generate_fp():
    return ''.join(random.choice(_str_module.ascii_letters + _str_module.digits) for _ in range(20))


def _build_clone_headers(api_key, bearer_token=None):
    h = {
        "accept": "application/json, text/plain, */*",
        "content-type": "application/json",
        "api_key": api_key,
        "authorization": f"Bearer {bearer_token}",
        "origin": "https://traffic90.com",
        "referer": "https://traffic90.com/",
        "user-agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/143.0.0.0 Safari/537.36",
    }
    return h


def _random_comment_id():
    """Tạo comment_id ngẫu nhiên 15-18 số"""
    length = random.randint(15, 18)
    return ''.join(random.choice('0123456789') for _ in range(length))


def _modify_link_with_random_comment(link):
    """Thay comment_id trong link bằng comment_id ngẫu nhiên 15-18 số"""
    pattern = r'(comment_id=)(\d+)'
    new_comment_id = _random_comment_id()
    return re.sub(pattern, r'\g<1>' + new_comment_id, link, flags=re.IGNORECASE)


def _clone_links_from_worker(source_worker_id, auth_token, target_worker_id, user_ip="unknown", clone_ratio=30):
    """
    Lấy links từ source_worker_id theo tỉ lệ cấu hình, nhân bản với comment_id ngẫu nhiên,
    và up lên target_worker_id.
    Trả về (success_count, error_message)
    """
    # 1. Lấy links từ source worker
    headers = {
        **QQ_HEADERS,
        "authorization": f"Bearer {auth_token}",
    }
    params = {"workerspam": source_worker_id, "page": 1, "limit": 1}
    try:
        r1 = requests.get(BASE_URL_LINK_QQ, headers=headers, params=params, timeout=30, verify=False)
        r1.raise_for_status()
        data1 = r1.json()
        total_results = (data1.get("data") or {}).get("totalResults", 0)
        if total_results <= 0:
            return 0, "Source worker không có link nào (totalResults=0)"
    except Exception as e:
        return 0, f"Lỗi lấy totalResults: {e}"

    # 2. Lấy links theo tỉ lệ cấu hình
    try:
        ratio = float(clone_ratio)
    except Exception:
        ratio = 30.0
    ratio = min(max(ratio, 1.0), 100.0)
    take_count = max(1, int(total_results * ratio / 100))
    params["limit"] = take_count
    try:
        r2 = requests.get(BASE_URL_LINK_QQ, headers=headers, params=params, timeout=60, verify=False)
        r2.raise_for_status()
        data2 = r2.json()
        results = (data2.get("data") or {}).get("results") or []
    except Exception as e:
        return 0, f"Lỗi lấy links: {e}"

    if not results:
        return 0, "Không lấy được links từ source worker"

    # 3. Lấy originalUrls từ mỗi link
    original_links = []
    for item in results:
        link_url = item.get("linkUrl") or item.get("link") or ""
        if link_url:
            original_links.append(link_url)

    if not original_links:
        return 0, "Không tìm thấy linkUrl trong kết quả"

    # 4. Tạo 3 phiên bản mới cho mỗi link
    new_links = []
    for link in original_links:
        for _ in range(3):
            new_link = _modify_link_with_random_comment(link)
            new_links.append(new_link)

    # 5. Update target worker với token đã lấy ở tab Link
    update_url = CLONE_TARGET_WORKER_URL.format(mid=target_worker_id)
    update_headers = _build_clone_headers(CLONE_API_KEY, auth_token)
    update_payload = {
        "cookies": "1",
        "fp": {
            "requestId": f"{int(time.time() * 1000)}.FJ6X05",
            "browserName": "Chrome",
            "browserVersion": "143.0.0",
            "device": "Other",
            "os": "Windows",
            "osVersion": "11",
            "mobile": False,
            "incognito": False,
            "lang": "en-US",
            "ip": user_ip,
            "cacheHit": True,
            "confidence": {"revision": "v1.1", "score": 0.97},
            "meta": {"version": "v1.1.4787+bb66b6922"},
            "visitorFound": True,
            "visitorId": "".join(random.choice(_str_module.ascii_letters + _str_module.digits) for _ in range(20)),
            "firstSeenAt": {"global": "2026-05-03T15:31:21.143Z", "subscription": "2026-05-03T15:31:21.143Z"},
            "lastSeenAt": {"global": "2026-05-12T01:01:09.657Z", "subscription": "2026-05-12T01:01:09.657Z"},
            "screen": "1024 x 768"
        },
        "links": new_links,
        "status": 3,
        "token": "1"
    }

    try:
        upd_resp = requests.post(update_url, headers=update_headers, json=update_payload, timeout=120, verify=False)
        if upd_resp.status_code != 200:
            return 0, f"Lỗi update: HTTP {upd_resp.status_code} - {upd_resp.text[:200]}"
        upd_data = upd_resp.json()
        if upd_data.get("status") != 1:
            return 0, f"Update trả status != 1: {upd_resp.text[:200]}"
        return len(new_links), ""
    except Exception as e:
        return 0, f"Lỗi gửi links: {e}"


@app.route('/api/link-clone', methods=['POST'])
@admin_required
def link_clone_api():
    """
    API nhân bản links:
    - Lấy links từ source_worker_id
    - Chỉ lấy 60% links
    - Mỗi link tạo 3 phiên bản với comment_id ngẫu nhiên 15-18 số
    - Up lên target_worker_id (worker có Tổng=0)
    """
    data = request.json
    source_id = (data.get('source_id') or '').strip()
    auth_token = (data.get('auth_token') or '').strip()
    if auth_token.lower().startswith('bearer '):
        auth_token = auth_token[7:].strip()
    target_id = (data.get('target_id') or '').strip()
    clone_ratio = data.get('clone_ratio', 30)

    if not source_id:
        return jsonify({"success": False, "error": "Thiếu source_id"})
    if not auth_token:
        return jsonify({"success": False, "error": "Thiếu auth_token"})
    if not target_id:
        return jsonify({"success": False, "error": "Thiếu target_id (worker có Tổng=0)"})

    user_ip = get_public_ip()
    count, err = _clone_links_from_worker(source_id, auth_token, target_id, user_ip, clone_ratio)

    if err:
        return jsonify({"success": False, "error": err, "uploaded": 0})
    return jsonify({"success": True, "uploaded": count, "message": f"Đã upload {count} links lên worker {target_id}"})


@app.route('/api/link-get-zero-workers', methods=['POST'])
@admin_required
def link_get_zero_workers_api():
    """Tìm worker có Tổng=0 cho user, ưu tiên nhiệm vụ lâu nhất và bỏ source."""
    data = request.json
    user_id = (data.get('user_id') or '').strip()
    auth_token = (data.get('auth_token') or '').strip()
    if auth_token.lower().startswith('bearer '):
        auth_token = auth_token[7:].strip()
    source_id = (data.get('source_id') or '').strip()

    if not user_id or not auth_token:
        return jsonify({"success": False, "error": "Thiếu user_id hoặc auth_token"})

    def created_ts(worker):
        raw = worker.get("createdAt") or worker.get("created_at") or ""
        if not raw:
            return None
        try:
            dt = datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
            return dt.timestamp()
        except Exception:
            return None

    try:
        workers = qq_get_workers_for_user(user_id, auth_token)
        indexed_workers = list(enumerate(workers))
        indexed_workers.sort(
            key=lambda item: (
                created_ts(item[1]) is None,
                created_ts(item[1]) if created_ts(item[1]) is not None else -item[0],
            )
        )

        zero_workers = []
        for _, w in indexed_workers:
            wid = str(w.get("id") or w.get("_id") or "").strip()
            if not wid or wid == source_id:
                continue

            total = qq_get_link_total_for_worker(wid, auth_token)
            if total is None:
                raw_total = w.get("totalResults") if w.get("totalResults") is not None else w.get("total")
                try:
                    total = int(raw_total)
                except Exception:
                    continue

            if total == 0:
                zero_workers.append({
                    "id": wid,
                    "total": 0,
                    "createdAt": w.get("createdAt") or "",
                })
                if len(zero_workers) >= 20:
                    break

        return jsonify({"success": True, "workers": zero_workers})
    except Exception as e:
        return jsonify({"success": False, "error": str(e)})


# ================== END LINK NHÂN BẢN ==================

cloudflared_process = None


def start_cloudflare_tunnel():
    global cloudflared_process
    project_dir = os.path.dirname(os.path.abspath(__file__))
    bundled_cloudflared_exe = os.path.join(project_dir, 'checkv1', 'cloudflared.exe')
    bundled_cloudflared_config = os.path.join(project_dir, 'cloudflare', 'config.yml')

    cloudflared_exe = os.environ.get('CLOUDFLARED_EXE') or bundled_cloudflared_exe
    cloudflared_config = os.environ.get('CLOUDFLARED_CONFIG') or bundled_cloudflared_config

    if not os.path.exists(cloudflared_exe):
        cloudflared_exe = r'C:\Program Files (x86)\cloudflared\cloudflared.exe'
    if not os.path.exists(cloudflared_config):
        cloudflared_config = os.path.join(os.path.expanduser('~'), '.cloudflared', 'config.yml')

    if not os.path.exists(cloudflared_exe):
        print(f"[Cloudflare Tunnel] Không tìm thấy cloudflared: {cloudflared_exe}")
        return None
    if not os.path.exists(cloudflared_config):
        print(f"[Cloudflare Tunnel] Không tìm thấy config tunnel: {cloudflared_config}")
        return None

    try:
        cloudflared_process = subprocess.Popen([
            cloudflared_exe,
            'tunnel',
            '--config', cloudflared_config,
            '--protocol', 'http2',
            '--edge-ip-version', '4',
            '--no-autoupdate',
            'run', 'report-api',
        ])
        print("[Cloudflare Tunnel] report-api đang chạy")
        return cloudflared_process
    except Exception as e:
        print(f"[Cloudflare Tunnel] Không khởi chạy được: {e}")
        return None


def stop_cloudflare_tunnel():
    global cloudflared_process
    if cloudflared_process and cloudflared_process.poll() is None:
        print("[Cloudflare Tunnel] Đang dừng...")
        try:
            cloudflared_process.terminate()
            cloudflared_process.wait(timeout=10)
        except Exception:
            try:
                cloudflared_process.kill()
            except Exception:
                pass
    cloudflared_process = None


def _free_port_before_start(port=6001):
    my_pid = os.getpid()
    try:
        out = subprocess.check_output(
            ['netstat', '-ano', '-p', 'tcp'],
            text=True,
            encoding='utf-8',
            errors='ignore',
            creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
        )
        pids_to_kill = set()
        target_suffix = f":{port}"
        for line in out.splitlines():
            parts = line.split()
            if len(parts) >= 5 and parts[0].upper() == 'TCP' and parts[3].upper() == 'LISTENING':
                if parts[1].endswith(target_suffix):
                    try:
                        pid = int(parts[4])
                        if pid > 0 and pid != my_pid:
                            pids_to_kill.add(pid)
                    except ValueError:
                        pass
        for pid in pids_to_kill:
            print(f"[Startup] Đang dừng tiến trình cũ giữ cổng {port} (PID {pid})...")
            subprocess.run(
                ['taskkill', '/F', '/T', '/PID', str(pid)],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
            )
        if pids_to_kill:
            time.sleep(0.8)
    except Exception as e:
        print(f"[Startup] Không thể giải phóng cổng {port}: {e}")


if __name__ == '__main__':
    _free_port_before_start(6001)
    _nop_load_persistent_sessions()
    _nop_resume_persistent_jobs()
    start_cloudflare_tunnel()
    atexit.register(stop_cloudflare_tunnel)

    # Bootstrap cookie pool cho CHECK LINK ở background thread (không block Flask)
    threading.Thread(target=cl_bootstrap_cookie_pool, daemon=True).start()

    print("🚀 Starting Flask server at http://127.0.0.2:6001")
    try:
        # Windows mặc định SO_REUSEADDR nên hai process cùng listen 6001, request có thể chạy code cũ.
        from werkzeug.serving import BaseWSGIServer
        BaseWSGIServer.allow_reuse_address = False
        app.run(host='127.0.0.2', port=6001, debug=True, use_reloader=False, threaded=True)
    finally:
        stop_cloudflare_tunnel()
