# importer.py ── Cookie 离线读取层 v3.1
import os, sys, json, base64, shutil, sqlite3, tempfile
from pathlib import Path
from datetime import datetime


def get_chrome_user_data_dir() -> Path:
    if sys.platform == "win32":
        return Path(os.environ.get("LOCALAPPDATA", "")) / "Google" / "Chrome" / "User Data"
    elif sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "Google" / "Chrome"
    return Path.home() / ".config" / "google-chrome"


def list_profiles() -> list:
    user_data = get_chrome_user_data_dir()
    if not user_data.exists():
        return []
    results = []
    candidates = ["Default"] + [f"Profile {i}" for i in range(1, 30)]
    for name in candidates:
        profile_dir = user_data / name
        cookie_file = _get_cookie_path(profile_dir)
        if cookie_file and cookie_file.exists():
            try:
                mod_str = datetime.fromtimestamp(cookie_file.stat().st_mtime).strftime("%Y-%m-%d %H:%M")
            except Exception:
                mod_str = "未知"
            display = _get_profile_display_name(user_data, name)
            results.append((name, display, mod_str))
    return results


def list_self_built_profiles() -> list:
    base = Path(__file__).parent
    results = []
    for d in sorted(base.glob("chrome_user_data_port_*")):
        if not d.is_dir():
            continue
        try:
            port = int(d.name.replace("chrome_user_data_port_", ""))
        except ValueError:
            continue
        cookie_path = _get_cookie_path(d / "Default") or _get_cookie_path(d)
        if cookie_path:
            results.append((str(d), f"自建端口 {port}", port))
    return results


def _get_profile_display_name(user_data: Path, profile_name: str) -> str:
    try:
        ls = json.loads((user_data / "Local State").read_text("utf-8"))
        name = ls.get("profile", {}).get("info_cache", {}).get(profile_name, {}).get("name", "")
        if name:
            return f"{profile_name} ({name})"
    except Exception:
        pass
    return profile_name


def _get_cookie_path(profile_dir: Path):
    for p in [profile_dir / "Network" / "Cookies", profile_dir / "Cookies"]:
        if p.exists():
            return p
    return None


def _get_master_key(user_data: Path) -> bytes:
    try:
        ls = json.loads((user_data / "Local State").read_text("utf-8"))
        enc_key = base64.b64decode(ls["os_crypt"]["encrypted_key"])[5:]
        if sys.platform == "win32":
            import win32crypt
            return win32crypt.CryptUnprotectData(enc_key, None, None, None, 0)[1]
    except Exception:
        pass
    return b""


def _decrypt_value(master_key: bytes, enc_val: bytes) -> str:
    try:
        if enc_val[:3] in (b"v10", b"v11", b"v20"):
            from Crypto.Cipher import AES
            iv, payload, tag = enc_val[3:15], enc_val[15:-16], enc_val[-16:]
            return AES.new(master_key, AES.MODE_GCM, nonce=iv).decrypt_and_verify(
                payload, tag).decode("utf-8", errors="replace")
        if sys.platform == "win32":
            import win32crypt
            return win32crypt.CryptUnprotectData(enc_val, None, None, None, 0)[1].decode(
                "utf-8", errors="replace")
        return enc_val.decode("utf-8", errors="replace")
    except Exception:
        return ""


def webkit_to_unix(ts: int):
    return None if ts == 0 else int(ts / 1_000_000) - 11_644_473_600


def _cookie_table_columns(conn: sqlite3.Connection) -> set:
    try:
        rows = conn.execute("PRAGMA table_info(cookies)").fetchall()
        return {str(row[1]).lower() for row in rows if len(row) > 1}
    except Exception:
        return set()


def _build_cookie_select_sql(columns: set) -> tuple:
    wanted = {
        "name": "name",
        "value": "value",
        "encrypted_value": "encrypted_value",
        "host_key": "host_key",
        "path": "path",
        "is_secure": "is_secure",
        "is_httponly": "is_httponly",
        "expires_utc": "expires_utc",
        "samesite": "samesite",
        "source_scheme": "source_scheme",
        "source_port": "source_port",
        "is_partitioned": "is_partitioned",
        "top_frame_site_key": "top_frame_site_key",
        "has_cross_site_ancestor": "has_cross_site_ancestor",
    }
    select_parts = []
    aliases = []
    for alias, col in wanted.items():
        aliases.append(alias)
        if col in columns:
            select_parts.append(col)
        else:
            select_parts.append(f"NULL AS {alias}")
    sql = "SELECT " + ", ".join(select_parts) + " FROM cookies"
    return sql, aliases


def _chrome_samesite_to_text(value) -> str:
    mapping = {
        -1: "Unspecified",
        0: "Unspecified",
        1: "Lax",
        2: "Strict",
        3: "None",
    }
    try:
        if value is None:
            return ""
        if isinstance(value, str):
            text = value.strip()
            if not text:
                return ""
            if text.isdigit() or (text.startswith("-") and text[1:].isdigit()):
                return mapping.get(int(text), "")
            return text
        return mapping.get(int(value), "")
    except Exception:
        return ""


def _read_cookie_db(cookie_file: Path, master_key: bytes, domain_filter: str = "") -> list:
    def _query_rows(conn: sqlite3.Connection):
        columns = _cookie_table_columns(conn)
        sql, aliases = _build_cookie_select_sql(columns)
        rows = conn.execute(sql).fetchall()
        return [dict(zip(aliases, row)) for row in rows]

    results = []
    rows = None

    try:
        conn = sqlite3.connect(
            f"file:{cookie_file.as_posix()}?mode=ro",
            uri=True,
            detect_types=sqlite3.PARSE_DECLTYPES,
        )
        try:
            rows = _query_rows(conn)
        finally:
            conn.close()
    except Exception:
        rows = None

    if rows is None:
        tmp = Path(tempfile.mkdtemp()) / "Cookies"
        try:
            shutil.copy2(cookie_file, tmp)
            conn = sqlite3.connect(str(tmp), detect_types=sqlite3.PARSE_DECLTYPES)
            try:
                rows = _query_rows(conn)
            finally:
                conn.close()
        except Exception as e:
            shutil.rmtree(tmp.parent, ignore_errors=True)
            raise RuntimeError(f"读取Cookie数据库失败：{e}\n当前系统Chrome正在占用Cookie库，无法直接复制读取")
        shutil.rmtree(tmp.parent, ignore_errors=True)

    for row in rows:
        domain = row.get("host_key", "") or ""
        if domain_filter and domain_filter not in domain:
            continue
        raw = row.get("encrypted_value")
        if isinstance(raw, memoryview):
            enc = bytes(raw)
        elif isinstance(raw, bytes):
            enc = raw
        else:
            enc = b""
        if enc:
            value = (_decrypt_value(master_key, enc)
                     if master_key
                     else enc.decode("utf-8", errors="replace"))
        else:
            raw_value = row.get("value")
            value = raw_value if isinstance(raw_value, str) else (raw_value.decode("utf-8", errors="replace") if isinstance(raw_value, bytes) else "")

        expiry = webkit_to_unix(row.get("expires_utc") or 0)
        ck = {
            "name": row.get("name", ""), "value": value, "domain": domain,
            "path": row.get("path", "/") or "/",
            "secure": bool(row.get("is_secure", False)),
            "httpOnly": bool(row.get("is_httponly", False)),
        }
        if expiry is not None:
            ck["expiry"] = expiry
        same_site = _chrome_samesite_to_text(row.get("samesite"))
        if same_site:
            ck["sameSite"] = same_site
        source_scheme = row.get("source_scheme")
        if source_scheme is not None:
            try:
                ck["sourceScheme"] = int(source_scheme)
            except Exception:
                pass
        source_port = row.get("source_port")
        if source_port is not None:
            try:
                ck["sourcePort"] = int(source_port)
            except Exception:
                pass
        is_partitioned = row.get("is_partitioned")
        if is_partitioned is not None:
            ck["isPartitioned"] = bool(is_partitioned)
        top_frame_site_key = row.get("top_frame_site_key")
        if top_frame_site_key:
            ck["topFrameSiteKey"] = top_frame_site_key
        has_cross_site_ancestor = row.get("has_cross_site_ancestor")
        if has_cross_site_ancestor is not None:
            ck["hasCrossSiteAncestor"] = bool(has_cross_site_ancestor)
        results.append(ck)

    return results


def import_cookies_from_profile(profile_name: str, domain_filter: str = "") -> list:
    user_data = get_chrome_user_data_dir()
    cookie_file = _get_cookie_path(user_data / profile_name)
    if not cookie_file:
        raise FileNotFoundError(f"找不到 Profile {profile_name} 的 Cookie 文件")
    master_key = _get_master_key(user_data)
    return _read_cookie_db(cookie_file, master_key, domain_filter)


def import_cookies_from_self_built(user_data_dir: str, domain_filter: str = "") -> list:
    udd = Path(user_data_dir)
    cookie_file = _get_cookie_path(udd / "Default") or _get_cookie_path(udd)
    if not cookie_file:
        raise FileNotFoundError(f"找不到自建浏览器 Cookie 文件: {user_data_dir}")
    master_key = _get_master_key(udd)
    return _read_cookie_db(cookie_file, master_key, domain_filter)


def import_cookies_from_bitbrowser_udd(user_data_dir: str, domain_filter: str = "") -> list:
    return import_cookies_from_self_built(user_data_dir, domain_filter)


def import_cookies_auto(source_type: str, **kwargs) -> list:
    domain_filter = kwargs.get("domain_filter", "")
    if source_type == "chrome_profile":
        return import_cookies_from_profile(kwargs["profile_name"], domain_filter)
    elif source_type == "self_built":
        return import_cookies_from_self_built(kwargs["user_data_dir"], domain_filter)
    elif source_type == "bitbrowser":
        return import_cookies_from_bitbrowser_udd(kwargs["user_data_dir"], domain_filter)
    else:
        raise ValueError(f"未知来源类型: {source_type}")


# ══════════════════════════════════════════════════════════════════
#  读取 Chrome 保存的账号密码
# ══════════════════════════════════════════════════════════════════

def _get_login_data_path(profile_dir: Path):
    p = profile_dir / "Login Data"
    return p if p.exists() else None


def _read_login_db(login_file: Path, master_key: bytes) -> list:
    """读取 Chrome Login Data，返回 [{origin_url, username, password}]"""
    tmp = Path(tempfile.mkdtemp()) / "LoginData"
    shutil.copy2(login_file, tmp)
    results = []
    try:
        conn = sqlite3.connect(str(tmp))
        rows = conn.execute(
            "SELECT origin_url, username_value, password_value FROM logins"
        ).fetchall()
        conn.close()
    except Exception:
        shutil.rmtree(tmp.parent, ignore_errors=True)
        return results

    for origin_url, username, enc_pw in rows:
        if not username:
            continue
        raw = bytes(enc_pw) if isinstance(enc_pw, memoryview) else (enc_pw if isinstance(enc_pw, bytes) else b"")
        password = _decrypt_value(master_key, raw) if (master_key and raw) else (raw.decode("utf-8", errors="replace") if raw else "")
        results.append({"origin_url": origin_url, "username": username, "password": password})

    shutil.rmtree(tmp.parent, ignore_errors=True)
    return results


def _extract_root_domain(url: str) -> str:
    try:
        from urllib.parse import urlparse
        host = urlparse(url).netloc.split(":")[0].lstrip(".")
        parts = host.split(".")
        if len(parts) >= 2:
            return ".".join(parts[-2:])
        return host
    except Exception:
        return ""


def get_login_for_domain(domain: str, source_type: str, **kwargs) -> tuple:
    """
    根据域名查找 Chrome 保存的账号密码。
    source_type: "chrome_profile" 或 "self_built"
    返回 (username, password)，找不到返回 ("", "")
    """
    try:
        if source_type == "chrome_profile":
            profile_name = kwargs.get("profile_name", "")
            user_data = get_chrome_user_data_dir()
            profile_dir = user_data / profile_name
            master_key = _get_master_key(user_data)
        elif source_type == "self_built":
            udd = Path(kwargs.get("user_data_dir", ""))
            profile_dir = udd / "Default" if (udd / "Default").exists() else udd
            master_key = _get_master_key(udd)
        else:
            return "", ""

        login_file = _get_login_data_path(profile_dir)
        if not login_file:
            return "", ""

        logins = _read_login_db(login_file, master_key)
        # 匹配域名
        target = domain.lstrip(".")
        for entry in logins:
            rd = _extract_root_domain(entry["origin_url"])
            if rd and (rd == target or target.endswith("." + rd) or rd.endswith("." + target)):
                return entry["username"], entry["password"]
    except Exception:
        pass
    return "", ""
