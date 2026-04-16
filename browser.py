# browser.py ── 浏览器适配层 v5.0
import os, shutil, socket, sqlite3, subprocess, sys, tempfile, json, ctypes
from pathlib import Path
import requests

try:
    from selenium import webdriver
    from selenium.webdriver.chrome.options import Options as COptions
    from selenium.webdriver.chrome.service import Service
    _SELENIUM_OK = True
except ImportError:
    _SELENIUM_OK = False

DEFAULT_NAV_TIMEOUT = 15000

# ── 有效登录Cookie的特征过滤 ─────────────────────────────────────
# 这些域名后缀通常是统计/广告/CDN，不包含登录态
SKIP_DOMAIN_SUFFIXES = [
    ".doubleclick.net", ".googlesyndication.com", ".google-analytics.com",
    ".facebook.com", ".twitter.com", ".analytics.", ".cloudflare.com",
    ".jsdelivr.net", ".unpkg.com", ".cdnjs.cloudflare.com",
]

# 有登录态价值的cookie名称关键词
AUTH_COOKIE_NAMES = [
    "session", "sess", "token", "auth", "login", "uid", "user",
    "account", "passport", "ticket", "sid", "csrf", "remember",
    "access", "refresh", "jwt", "bearer", "credential", "identity",
    "logged", "member", "customer", "visitor_id", "openid", "unionid",
    "_ga", "PHPSESSID", "JSESSIONID", "ASP.NET_SessionId", "laravel_session",
    "django", "wordpress", "wp-", "__utma", "connect.sid",
]

def is_auth_cookie(ck: dict) -> bool:
    """
    判断是否是有价值的认证/会话Cookie。
    规则：
    1. Cookie名称包含认证相关关键词
    2. 或者 httpOnly=True（服务器设置的，通常含登录态）
    3. 或者 有过期时间（persistent cookie，通常是remember me类）
    4. 排除明显的追踪域名
    """
    domain = ck.get("domain", "").lower()
    for suffix in SKIP_DOMAIN_SUFFIXES:
        if domain.endswith(suffix):
            return False

    name = ck.get("name", "").lower()
    # httpOnly 的 cookie 通常是服务器设置的会话 cookie
    if ck.get("httpOnly"):
        return True
    # 名称包含认证关键词
    for kw in AUTH_COOKIE_NAMES:
        if kw.lower() in name:
            return True
    # 有明确的过期时间（不是会话cookie）
    expiry = ck.get("expiry") or ck.get("expires")
    if expiry and float(expiry) > 0:
        return True
    return False


def filter_auth_cookies(cookies: list) -> list:
    """过滤只保留有登录意义的Cookie"""
    return [ck for ck in cookies if is_auth_cookie(ck)]


def group_cookies_by_root_domain(cookies: list) -> dict:
    """
    按根域名归组（合并 www.example.com 和 example.com 到同一组）
    返回 {root_domain: [cookies]}
    """
    from urllib.parse import urlparse

    def get_root(domain: str) -> str:
        d = domain.lstrip(".")
        parts = d.split(".")
        if len(parts) >= 2:
            return "." + ".".join(parts[-2:])
        return "." + d

    grouped = {}
    for ck in cookies:
        root = get_root(ck.get("domain", "unknown"))
        grouped.setdefault(root, []).append(ck)
    return grouped


# ══════════════════════════════════════════════════════════════════
#  工具
# ══════════════════════════════════════════════════════════════════

def is_port_open(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(0.3)
        return s.connect_ex(("127.0.0.1", port)) == 0


def find_chrome_path() -> str:
    candidates = []
    if sys.platform == "win32":
        candidates = [
            r"C:\Program Files\Google\Chrome\Application\chrome.exe",
            r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
            os.path.expandvars(r"%LOCALAPPDATA%\Google\Chrome\Application\chrome.exe"),
        ]
    elif sys.platform == "darwin":
        candidates = ["/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"]
    else:
        candidates = ["/usr/bin/google-chrome", "/usr/bin/chromium-browser"]
    for p in candidates:
        if os.path.exists(p):
            return p
    return shutil.which("chrome") or shutil.which("google-chrome") or ""


def find_chromedriver_path() -> str:
    local = Path(__file__).parent / ("chromedriver.exe" if sys.platform == "win32" else "chromedriver")
    if local.exists():
        return str(local)
    return shutil.which("chromedriver") or ""


# ══════════════════════════════════════════════════════════════════
#  扫描已存在的浏览器
# ══════════════════════════════════════════════════════════════════

def scan_chrome_profiles() -> list:
    results = []
    if sys.platform == "win32":
        user_data = Path(os.environ.get("LOCALAPPDATA", "")) / "Google" / "Chrome" / "User Data"
    elif sys.platform == "darwin":
        user_data = Path.home() / "Library" / "Application Support" / "Google" / "Chrome"
    else:
        user_data = Path.home() / ".config" / "google-chrome"

    if not user_data.exists():
        return results

    display_names = {}
    try:
        ls_path = user_data / "Local State"
        if ls_path.exists():
            ls = json.loads(ls_path.read_text("utf-8"))
            cache = ls.get("profile", {}).get("info_cache", {})
            for pname, info in cache.items():
                display_names[pname] = info.get("name", pname)
    except Exception:
        pass

    candidates = ["Default"] + [f"Profile {i}" for i in range(1, 50)]
    for name in candidates:
        profile_dir = user_data / name
        has_cookie = any(
            (profile_dir / rel).exists()
            for rel in ["Network/Cookies", "Cookies"]
        )
        if not has_cookie:
            continue
        display = display_names.get(name, name)
        sub_name = f"系统Chrome-{display}"
        is_open = is_system_chrome_profile_open(name, str(user_data)) or is_chrome_profile_in_use(profile_dir)
        results.append({
            "type": "chrome_profile",
            "id": f"profile_{name}",
            "name": sub_name,
            "profile_name": name,
            "display_name": display,
            "user_data_dir": str(user_data),
            "port": 0,
            "url": "",
            "is_open": is_open,
        })
    return results


def _iter_chrome_command_lines() -> list[str]:
    cmds: list[str] = []

    if sys.platform == "win32":
        try:
            result = subprocess.run(
                ["wmic", "process", "where", "name='chrome.exe'", "get", "CommandLine", "/value"],
                capture_output=True,
                text=True,
                encoding="gbk",
                errors="ignore",
                timeout=5,
            )
            for line in result.stdout.splitlines():
                line = line.strip()
                if line.startswith("CommandLine="):
                    cmd = line.split("=", 1)[1].strip()
                    if cmd:
                        cmds.append(cmd)
        except Exception:
            pass
        return cmds

    try:
        result = subprocess.run(
            ["ps", "-ax", "-o", "command="],
            capture_output=True,
            text=True,
            timeout=5,
        )
        for line in result.stdout.splitlines():
            cmd = line.strip()
            if "chrome" in cmd.lower() or "chromium" in cmd.lower():
                cmds.append(cmd)
    except Exception:
        pass
    return cmds


def is_system_chrome_profile_open(profile_name: str, user_data_dir: str = "") -> bool:
    profile_name = (profile_name or "").strip()
    if not profile_name:
        return False

    expected_udd = str(Path(user_data_dir)).lower().replace("/", "\\") if user_data_dir else ""
    profile_name_l = profile_name.lower()

    for raw_cmd in _iter_chrome_command_lines():
        cmd = raw_cmd.lower()
        normalized = cmd.replace("/", "\\")

        if expected_udd and "--user-data-dir" in normalized and expected_udd not in normalized:
            continue

        if f"--profile-directory={profile_name_l}" in normalized:
            return True
        if f'--profile-directory="{profile_name_l}"' in normalized:
            return True
        if f"--profile-directory {profile_name_l}" in normalized:
            return True
        if f'--profile-directory "{profile_name_l}"' in normalized:
            return True

        if profile_name_l == "default" and expected_udd and expected_udd in normalized:
            return True

    return False


def _is_file_in_use_windows(path: Path) -> bool:
    try:
        if not path.exists():
            return False
        GENERIC_READ = 0x80000000
        OPEN_EXISTING = 3
        INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value
        handle = ctypes.windll.kernel32.CreateFileW(
            str(path),
            GENERIC_READ,
            0,
            None,
            OPEN_EXISTING,
            0,
            None,
        )
        if handle == INVALID_HANDLE_VALUE:
            err = ctypes.windll.kernel32.GetLastError()
            return err in (5, 32, 33)
        ctypes.windll.kernel32.CloseHandle(handle)
        return False
    except Exception:
        return False


def is_chrome_profile_in_use(profile_dir: Path) -> bool:
    candidates = [
        profile_dir / "Network" / "Cookies",
        profile_dir / "Cookies",
        profile_dir / "History",
        profile_dir / "Login Data",
        profile_dir / "Web Data",
    ]
    if sys.platform == "win32":
        return any(_is_file_in_use_windows(p) for p in candidates)
    return False


def scan_self_built_dirs() -> list:
    results = []
    base = Path(__file__).parent
    for d in sorted(base.glob("chrome_user_data_port_*")):
        if not d.is_dir():
            continue
        try:
            port = int(d.name.replace("chrome_user_data_port_", ""))
        except ValueError:
            continue
        is_open = is_port_open(port)
        sub_name = f"自建浏览器-端口{port}"
        results.append({
            "type": "self_built",
            "id": f"self_built_{port}",
            "name": sub_name,
            "port": port,
            "user_data_dir": str(d),
            "url": "",
            "is_open": is_open,
        })
    return results


def scan_chrome_debug_ports(port_range=(9200, 9260)) -> list:
    results = []
    for port in range(port_range[0], port_range[1]):
        if not is_port_open(port):
            continue
        try:
            info = requests.get(f"http://127.0.0.1:{port}/json/version", timeout=1).json()
            udd = info.get("userDataDir", "")
            url = ""
            try:
                for tab in requests.get(f"http://127.0.0.1:{port}/json", timeout=1).json():
                    if tab.get("type") == "page":
                        url = tab.get("url", "")
                        break
            except Exception:
                pass
            p = Path(udd)
            try:
                inferred_port = int(p.name.replace("chrome_user_data_port_", ""))
                sub_name = f"自建浏览器-端口{inferred_port}"
            except Exception:
                sub_name = f"自建浏览器-端口{port}"
            results.append({
                "type": "self_built",
                "id": f"chrome_{port}",
                "name": sub_name,
                "port": port,
                "url": url,
                "user_data_dir": udd,
                "is_open": True,
            })
        except Exception:
            continue
    return results


def scan_all_browsers(cfg: dict) -> list:
    results = []
    results.extend(scan_chrome_profiles())

    self_built = scan_self_built_dirs()
    running_ports = {b["port"]: b for b in scan_chrome_debug_ports()}
    self_built_ports = {b["port"] for b in self_built}

    for b in self_built:
        if b["port"] in running_ports:
            b["is_open"] = True
            b["url"] = running_ports[b["port"]].get("url", "")
    results.extend(self_built)

    for port, b in running_ports.items():
        if port not in self_built_ports:
            results.append(b)

    api_url = cfg.get("bit_api_url", "http://127.0.0.1:54345")
    token   = cfg.get("bit_api_token", "")
    if bit_check_health(api_url, token):
        open_ports = bit_get_open_ports(api_url, token)
        for b in bit_get_browsers(api_url, token):
            bid = b.get("id", "")
            bname = b.get("name", f"比特环境 {bid[:6]}")
            is_open = bid in open_ports
            port = int(open_ports[bid]) if is_open else 0
            sub_name = f"比特浏览器-{bname}"
            results.append({
                "type": "bitbrowser",
                "id": bid,
                "name": sub_name,
                "display_name": bname,
                "port": port,
                "url": "",
                "user_data_dir": "",
                "is_open": is_open,
                "browser_id": bid,
            })

    return results


# ══════════════════════════════════════════════════════════════════
#  比特浏览器 HTTP API
# ══════════════════════════════════════════════════════════════════

def _bit_req(api_url, endpoint, payload=None, token="", timeout=10):
    headers = {"Content-Type": "application/json"}
    if token:
        headers["x-api-key"] = token
    try:
        resp = requests.post(
            f"{api_url}{endpoint}", headers=headers,
            json=payload or {}, timeout=timeout
        )
        return resp.json()
    except Exception as e:
        return {"_error": str(e)}


def bit_check_health(api_url, token="") -> bool:
    """检测比特浏览器API是否可用，返回(bool, error_msg)"""
    # 方式1: GET /health
    try:
        r = requests.get(f"{api_url}/health", timeout=3)
        if r.status_code == 200:
            return True
    except Exception:
        pass
    # 方式2: POST /browser/list 看是否success
    d = _bit_req(api_url, "/browser/list", {"page": 0, "pageSize": 1}, token=token, timeout=5)
    if d.get("success"):
        return True
    return False


def bit_check_health_detail(api_url, token="") -> tuple:
    """返回 (ok: bool, msg: str)"""
    try:
        r = requests.get(f"{api_url}/health", timeout=3)
        if r.status_code == 200:
            return True, "连接成功"
    except requests.exceptions.ConnectionError:
        return False, f"连接被拒绝，比特浏览器主程序未启动或端口不对\nAPI地址: {api_url}"
    except requests.exceptions.Timeout:
        return False, f"连接超时\nAPI地址: {api_url}"
    except Exception as e:
        pass

    # 尝试list接口
    d = _bit_req(api_url, "/browser/list", {"page": 0, "pageSize": 1}, token=token, timeout=5)
    if d.get("success"):
        return True, "连接成功"
    if "_error" in d:
        return False, f"无法连接比特浏览器: {d['_error']}\nAPI地址: {api_url}"
    if d.get("code") == 401 or "unauthorized" in str(d).lower():
        return False, f"Token认证失败，请检查Token是否正确\nToken: {token[:8]}..."
    return False, f"比特浏览器API返回异常: {d}\nAPI地址: {api_url}"


def bit_get_browsers(api_url, token="") -> list:
    d = _bit_req(api_url, "/browser/list", {"page": 0, "pageSize": 200}, token=token)
    return d.get("data", {}).get("list", []) if d.get("success") else []


def bit_get_open_ports(api_url, token="") -> dict:
    d = _bit_req(api_url, "/browser/ports", token=token, timeout=5)
    return d.get("data", {}) if d.get("success") else {}


def bit_open_browser(api_url, browser_id, token="") -> dict | None:
    d = _bit_req(api_url, "/browser/open",
                 {"id": browser_id, "args": [], "queue": True}, token=token, timeout=30)
    if d.get("success"):
        info = d.get("data", {})
        http = info.get("http", "")
        return {
            "http": http,
            "port": http.split(":")[-1] if http else "",
            "ws": info.get("ws", ""),
        }
    return None


def bit_close_browser(api_url, browser_id, token="") -> bool:
    return _bit_req(api_url, "/browser/close", {"id": browser_id}, token=token).get("success", False)


def bit_get_cookies(api_url, browser_id, token="") -> list:
    d = _bit_req(api_url, "/browser/cookies/get", {"id": browser_id}, token=token, timeout=10)
    if d.get("success"):
        raw = d.get("data", {})
        if isinstance(raw, list):
            return raw
        if isinstance(raw, dict):
            return raw.get("cookies", []) or raw.get("list", [])
    return []


def bit_set_cookies(api_url, browser_id, cookies: list, token="") -> bool:
    d = _bit_req(api_url, "/browser/cookies/set",
                 {"id": browser_id, "cookies": cookies}, token=token, timeout=10)
    return d.get("success", False)


# ══════════════════════════════════════════════════════════════════
#  系统 Chrome 默认打开
# ══════════════════════════════════════════════════════════════════

def open_url_with_system_chrome(url: str, profile_name: str = "") -> bool:
    chrome = find_chrome_path()
    if not chrome:
        return False
    cmd = [chrome]
    if profile_name:
        cmd += [f"--profile-directory={profile_name}"]
    cmd.append(url)
    try:
        subprocess.Popen(cmd)
        return True
    except Exception:
        return False


# ══════════════════════════════════════════════════════════════════
#  自建浏览器启动
# ══════════════════════════════════════════════════════════════════

def launch_self_built_browser(port: int, user_data_dir: str, url: str = "") -> str:
    if is_port_open(port):
        return ""
    chrome = find_chrome_path()
    if not chrome:
        return "未找到 Chrome，请确认已安装"
    Path(user_data_dir).mkdir(parents=True, exist_ok=True)
    cmd = [
        chrome,
        f"--remote-debugging-port={port}",
        f"--user-data-dir={user_data_dir}",
        "--no-first-run",
        "--no-default-browser-check",
        "--disable-blink-features=AutomationControlled",
        "--remote-allow-origins=*",
    ]
    if url:
        cmd.append(url)
    try:
        if sys.platform == "win32":
            subprocess.Popen(cmd, creationflags=0x00000008)
        else:
            subprocess.Popen(cmd)
        return ""
    except Exception as e:
        return str(e)


# ══════════════════════════════════════════════════════════════════
#  Cookie 规范化
# ══════════════════════════════════════════════════════════════════

def normalize_cookies_for_injection(cookies: list, target_url: str = "") -> list:
    result = []
    for ck in cookies:
        name = ck.get("name", "")
        if not name:
            continue
        domain = ck.get("domain", "")
        if domain and not domain.startswith(".") and not domain.startswith("localhost") and not _is_ip(domain):
            domain = "." + domain
        new_ck = {
            "name":     name,
            "value":    ck.get("value", ""),
            "domain":   domain,
            "path":     ck.get("path", "/"),
            "secure":   bool(ck.get("secure", False)),
            "httpOnly": bool(ck.get("httpOnly", False)),
        }
        expiry = ck.get("expiry") or ck.get("expires")
        if expiry:
            try:
                exp_float = float(expiry)
                if exp_float > 0:
                    new_ck["expiry"] = exp_float
            except (ValueError, TypeError):
                pass
        same_site = _normalize_cookie_same_site(ck.get("sameSite") or ck.get("same_site"))
        if same_site:
            new_ck["sameSite"] = same_site
        source_scheme = ck.get("sourceScheme")
        if source_scheme is None:
            source_scheme = ck.get("source_scheme")
        if source_scheme is not None:
            try:
                new_ck["sourceScheme"] = int(source_scheme)
            except (ValueError, TypeError):
                pass
        source_port = ck.get("sourcePort")
        if source_port is None:
            source_port = ck.get("source_port")
        if source_port is not None:
            try:
                new_ck["sourcePort"] = int(source_port)
            except (ValueError, TypeError):
                pass
        if ck.get("isPartitioned") is not None:
            new_ck["isPartitioned"] = bool(ck.get("isPartitioned"))
        elif ck.get("is_partitioned") is not None:
            new_ck["isPartitioned"] = bool(ck.get("is_partitioned"))
        top_frame_site_key = ck.get("topFrameSiteKey") or ck.get("top_frame_site_key")
        if top_frame_site_key:
            new_ck["topFrameSiteKey"] = top_frame_site_key
        has_cross_site_ancestor = ck.get("hasCrossSiteAncestor")
        if has_cross_site_ancestor is None:
            has_cross_site_ancestor = ck.get("has_cross_site_ancestor")
        if has_cross_site_ancestor is not None:
            new_ck["hasCrossSiteAncestor"] = bool(has_cross_site_ancestor)
        result.append(new_ck)
    return result


def _normalize_cookie_same_site(value) -> str:
    mapping = {
        "unspecified": "Unspecified",
        "no_restriction": "None",
        "none": "None",
        "lax": "Lax",
        "strict": "Strict",
    }
    if value is None:
        return ""
    text = str(value).strip()
    if not text:
        return ""
    return mapping.get(text.lower(), text)


def _copy_cookie_extra_fields(src: dict, dst: dict, for_playwright: bool = False):
    same_site = _normalize_cookie_same_site(src.get("sameSite"))
    if same_site and same_site != "Unspecified":
        dst["sameSite"] = same_site

    source_scheme = src.get("sourceScheme")
    if source_scheme is not None and not for_playwright:
        dst["sourceScheme"] = source_scheme

    source_port = src.get("sourcePort")
    if source_port is not None and not for_playwright:
        dst["sourcePort"] = source_port

    if src.get("isPartitioned") is not None and not for_playwright:
        dst["partitionKey"] = {"topLevelSite": src.get("topFrameSiteKey") or src.get("domain", "").lstrip(".")}

    has_cross_site_ancestor = src.get("hasCrossSiteAncestor")
    if has_cross_site_ancestor is not None and not for_playwright:
        dst["hasCrossSiteAncestor"] = bool(has_cross_site_ancestor)


def _is_ip(s: str) -> bool:
    parts = s.split(".")
    if len(parts) == 4:
        try:
            return all(0 <= int(p) <= 255 for p in parts)
        except ValueError:
            pass
    return False


# ══════════════════════════════════════════════════════════════════
#  Cookie 注入核心 —— 纯 CDP WebSocket
# ══════════════════════════════════════════════════════════════════

def _cdp_ws_connect(port: int):
    try:
        tabs = requests.get(f"http://127.0.0.1:{port}/json", timeout=3).json()
        for tab in tabs:
            if tab.get("type") == "page":
                return tab.get("webSocketDebuggerUrl", "")
    except Exception:
        pass
    return ""


def inject_via_cdp(port: int, url: str, cookies: list) -> tuple:
    """
    返回 (ok: bool, detail: str) 包含详细失败原因
    """
    import websocket, json as _json

    ws_url = _cdp_ws_connect(port)
    if not ws_url:
        return False, f"无法连接调试端口 {port}，请确认浏览器已启动且开启了远程调试"

    normalized = normalize_cookies_for_injection(cookies, url)

    try:
        ws = websocket.create_connection(ws_url, timeout=10, header={"Origin": "http://127.0.0.1"})
        msg_id = [1]

        def send(method, params=None):
            _id = msg_id[0]
            msg_id[0] += 1
            ws.send(_json.dumps({"id": _id, "method": method, "params": params or {}}))
            for _ in range(20):
                resp = _json.loads(ws.recv())
                if resp.get("id") == _id:
                    return resp
            return {}

        send("Network.enable")

        ok_count = 0
        fail_count = 0
        fail_details = []
        for ck in normalized:
            params = {
                "name":     ck.get("name", ""),
                "value":    ck.get("value", ""),
                "domain":   ck.get("domain", ""),
                "path":     ck.get("path", "/"),
                "secure":   bool(ck.get("secure", False)),
                "httpOnly": bool(ck.get("httpOnly", False)),
            }
            expiry = ck.get("expiry")
            if expiry and float(expiry) > 0:
                params["expires"] = float(expiry)
            _copy_cookie_extra_fields(ck, params)

            try:
                r = send("Network.setCookie", params)
                if r.get("result", {}).get("success"):
                    ok_count += 1
                else:
                    domain = params.get("domain", "")
                    if domain.startswith("."):
                        params2 = dict(params)
                        params2["domain"] = domain[1:]
                        r2 = send("Network.setCookie", params2)
                        if r2.get("result", {}).get("success"):
                            ok_count += 1
                        else:
                            fail_count += 1
                            fail_details.append(f"{ck.get('name')}@{domain}: CDP拒绝设置")
                    else:
                        fail_count += 1
                        fail_details.append(f"{ck.get('name')}@{domain}: 设置失败")
            except Exception as e:
                fail_count += 1
                fail_details.append(f"{ck.get('name')}: 异常 {e}")

        if url:
            try:
                send("Page.navigate", {"url": url})
            except Exception as e:
                pass

        ws.close()

        if ok_count == 0:
            detail = f"全部 {len(normalized)} 条Cookie注入失败。"
            if fail_details:
                detail += " 原因: " + "; ".join(fail_details[:3])
            return False, detail

        detail = f"成功注入 {ok_count} 条"
        if fail_count > 0:
            detail += f"，{fail_count} 条失败（可能是domain不匹配或安全限制）"
        return True, detail

    except Exception as e:
        return False, f"WebSocket连接异常: {e}"


def capture_via_cdp(port: int) -> tuple:
    import websocket, json as _json

    ws_url = _cdp_ws_connect(port)
    if not ws_url:
        return [], ""

    try:
        ws = websocket.create_connection(ws_url, timeout=10, header={"Origin": "http://127.0.0.1"})
        msg_id = [1]

        def send(method, params=None):
            _id = msg_id[0]
            msg_id[0] += 1
            ws.send(_json.dumps({"id": _id, "method": method, "params": params or {}}))
            for _ in range(20):
                resp = _json.loads(ws.recv())
                if resp.get("id") == _id:
                    return resp
            return {}

        send("Network.enable")
        page_resp = send("Runtime.evaluate", {"expression": "window.location.href"})
        url = page_resp.get("result", {}).get("result", {}).get("value", "")

        ck_resp = send("Network.getAllCookies")
        raw_cookies = ck_resp.get("result", {}).get("cookies", [])

        cookies = []
        for ck in raw_cookies:
            c = {
                "name":     ck.get("name", ""),
                "value":    ck.get("value", ""),
                "domain":   ck.get("domain", ""),
                "path":     ck.get("path", "/"),
                "secure":   ck.get("secure", False),
                "httpOnly": ck.get("httpOnly", False),
            }
            exp = ck.get("expires", -1)
            if exp and exp > 0:
                c["expiry"] = int(exp)
            same_site = _normalize_cookie_same_site(ck.get("sameSite"))
            if same_site:
                c["sameSite"] = same_site
            if ck.get("sourceScheme") is not None:
                c["sourceScheme"] = ck.get("sourceScheme")
            if ck.get("sourcePort") is not None:
                c["sourcePort"] = ck.get("sourcePort")
            partition_key = ck.get("partitionKey") or {}
            if partition_key:
                c["isPartitioned"] = True
                top_level_site = partition_key.get("topLevelSite")
                if top_level_site:
                    c["topFrameSiteKey"] = top_level_site
            if ck.get("hasCrossSiteAncestor") is not None:
                c["hasCrossSiteAncestor"] = ck.get("hasCrossSiteAncestor")
            cookies.append(c)

        ws.close()
        return cookies, url

    except Exception:
        return [], ""


def _pw_to_unified(pw_cookies: list) -> list:
    out = []
    for ck in pw_cookies:
        c = {
            "name":     ck.get("name", ""),
            "value":    ck.get("value", ""),
            "domain":   ck.get("domain", ""),
            "path":     ck.get("path", "/"),
            "secure":   ck.get("secure", False),
            "httpOnly": ck.get("httpOnly", False),
        }
        exp = ck.get("expires", -1)
        if exp and exp > 0:
            c["expiry"] = int(exp)
        same_site = _normalize_cookie_same_site(ck.get("sameSite"))
        if same_site:
            c["sameSite"] = same_site
        out.append(c)
    return out


def playwright_capture(port: int) -> tuple:
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        browser = p.chromium.connect_over_cdp(f"http://127.0.0.1:{port}")
        try:
            ctx = browser.contexts[0] if browser.contexts else browser.new_context()
            page = ctx.pages[0] if ctx.pages else ctx.new_page()
            url = page.url
            pw_cookies = ctx.cookies()
            return _pw_to_unified(pw_cookies), url
        finally:
            browser.disconnect()


def _selenium_capture(port: int) -> tuple:
    if not _SELENIUM_OK:
        return [], ""
    try:
        opts = COptions()
        opts.add_experimental_option("debuggerAddress", f"127.0.0.1:{port}")
        opts.add_experimental_option("excludeSwitches", ["enable-logging"])
        cd = find_chromedriver_path()
        driver = (webdriver.Chrome(service=Service(cd, log_output=subprocess.DEVNULL), options=opts)
                  if cd else webdriver.Chrome(options=opts))
        cookies = driver.get_cookies()
        url = driver.current_url
        return cookies, url
    except Exception:
        return [], ""


# ══════════════════════════════════════════════════════════════════
#  统一对外接口
# ══════════════════════════════════════════════════════════════════

def capture_cookies(port: int) -> tuple:
    cookies, url = capture_via_cdp(port)
    if cookies:
        return cookies, url
    try:
        cookies, url = playwright_capture(port)
        if cookies:
            return cookies, url
    except Exception:
        pass
    return _selenium_capture(port)


def inject_cookies(port: int, url: str, cookies: list) -> tuple:
    """
    返回 (ok: bool, detail: str)
    """
    try:
        ok, detail = inject_via_cdp(port, url, cookies)
        if ok:
            return True, detail
        cdp_fail = detail
    except Exception as e:
        cdp_fail = f"CDP异常: {e}"

    # 降级：Playwright
    try:
        from playwright.sync_api import sync_playwright
        normalized = normalize_cookies_for_injection(cookies, url)
        with sync_playwright() as p:
            browser = p.chromium.connect_over_cdp(f"http://127.0.0.1:{port}")
            try:
                ctx = browser.contexts[0] if browser.contexts else browser.new_context()
                page = ctx.pages[0] if ctx.pages else ctx.new_page()
                ctx.clear_cookies()
                pw_cookies = []
                for ck in normalized:
                    c = {
                        "name": ck.get("name", ""),
                        "value": ck.get("value", ""),
                        "domain": ck.get("domain", ""),
                        "path": ck.get("path", "/"),
                        "secure": bool(ck.get("secure", False)),
                        "httpOnly": bool(ck.get("httpOnly", False)),
                    }
                    exp = ck.get("expiry")
                    if exp and float(exp) > 0:
                        c["expires"] = float(exp)
                    _copy_cookie_extra_fields(ck, c, for_playwright=True)
                    pw_cookies.append(c)
                ctx.add_cookies(pw_cookies)
                if url:
                    page.goto(url, timeout=DEFAULT_NAV_TIMEOUT, wait_until="domcontentloaded")
                browser.disconnect()
                return True, f"Playwright注入成功（{len(normalized)}条）"
            except Exception as e2:
                browser.disconnect()
                pw_fail = str(e2)
    except Exception as e:
        pw_fail = str(e)

    # 降级：Selenium
    if _SELENIUM_OK:
        try:
            normalized = normalize_cookies_for_injection(cookies, url)
            opts = COptions()
            opts.add_experimental_option("debuggerAddress", f"127.0.0.1:{port}")
            opts.add_experimental_option("excludeSwitches", ["enable-logging"])
            cd = find_chromedriver_path()
            driver = (webdriver.Chrome(service=Service(cd, log_output=subprocess.DEVNULL), options=opts)
                      if cd else webdriver.Chrome(options=opts))
            driver.set_page_load_timeout(15)
            if url:
                driver.get(url)
            ok_count = 0
            for ck in normalized:
                params = {
                    "name": ck.get("name", ""),
                    "value": ck.get("value", ""),
                    "domain": ck.get("domain", ""),
                    "path": ck.get("path", "/"),
                    "secure": bool(ck.get("secure", False)),
                    "httpOnly": bool(ck.get("httpOnly", False)),
                }
                exp = ck.get("expiry")
                if exp:
                    params["expires"] = float(exp)
                _copy_cookie_extra_fields(ck, params)
                try:
                    driver.execute_cdp_cmd("Network.setCookie", params)
                    ok_count += 1
                except Exception:
                    pass
            if url:
                driver.refresh()
            if ok_count > 0:
                return True, f"Selenium注入成功（{ok_count}条）"
        except Exception as e:
            pass

    return False, f"三种注入方式均失败。CDP: {cdp_fail}"


# ══════════════════════════════════════════════════════════════════
#  网页标题获取（用于测试卡片）
# ══════════════════════════════════════════════════════════════════

def fetch_page_title(url: str, cookies: list, timeout: int = 10) -> tuple:
    """
    用requests + cookies获取页面标题，返回 (title: str, ok: bool, detail: str)
    """
    import re
    if not url or not url.startswith("http"):
        return "", False, "URL无效"

    try:
        from urllib.parse import urlparse
        parsed = urlparse(url)
        domain = parsed.netloc

        session = requests.Session()
        # 设置cookies
        for ck in cookies:
            ck_domain = ck.get("domain", "").lstrip(".")
            if ck_domain and (ck_domain in domain or domain.endswith("." + ck_domain)):
                session.cookies.set(
                    ck.get("name", ""),
                    ck.get("value", ""),
                    domain=ck.get("domain", ""),
                    path=ck.get("path", "/"),
                )

        headers = {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
            "Accept": "text/html,application/xhtml+xml,*/*",
            "Accept-Language": "zh-CN,zh;q=0.9",
        }
        resp = session.get(url, headers=headers, timeout=timeout, allow_redirects=True)

        # 提取title
        html = resp.text[:50000]
        m = re.search(r"<title[^>]*>(.*?)</title>", html, re.IGNORECASE | re.DOTALL)
        if m:
            title = m.group(1).strip()
            title = re.sub(r'\s+', ' ', title)
            # 检测是否登录态
            login_keywords = ["登录", "login", "sign in", "请先登录", "未登录"]
            is_login_page = any(kw in title.lower() for kw in login_keywords)
            if is_login_page:
                return title, False, f"检测到登录页面，Cookie可能已失效: {title}"
            return title, True, f"HTTP {resp.status_code}"
        return f"HTTP {resp.status_code}", resp.status_code == 200, "无法提取标题"
    except requests.exceptions.ConnectionError:
        return "", False, "网络连接失败"
    except requests.exceptions.Timeout:
        return "", False, "请求超时"
    except Exception as e:
        return "", False, str(e)


# ══════════════════════════════════════════════════════════════════
#  SQLite 直写 Cookie 数据库
# ══════════════════════════════════════════════════════════════════

def _unix_to_webkit(ts: int) -> int:
    return (ts + 11_644_473_600) * 1_000_000


def _get_master_key_from_udd(udd: str) -> bytes:
    try:
        import base64, json as _j
        ls = _j.loads((Path(udd) / "Local State").read_text("utf-8"))
        enc = base64.b64decode(ls["os_crypt"]["encrypted_key"])[5:]
        if sys.platform == "win32":
            import win32crypt
            return win32crypt.CryptUnprotectData(enc, None, None, None, 0)[1]
    except Exception:
        pass
    return b""


def _encrypt_val(val: str, master_key: bytes) -> bytes:
    if not val:
        return b""
    if sys.platform == "win32" and master_key:
        try:
            from Crypto.Cipher import AES
            iv = os.urandom(12)
            cipher = AES.new(master_key, AES.MODE_GCM, nonce=iv)
            ct, tag = cipher.encrypt_and_digest(val.encode())
            return b"v10" + iv + ct + tag
        except Exception:
            pass
    return val.encode("utf-8")


def db_write_cookies(cookie_db_path: str, cookies: list, user_data_dir: str = "") -> tuple:
    db_path = Path(cookie_db_path)
    if not db_path.exists():
        return 0, f"Cookie 数据库不存在: {cookie_db_path}"
    master_key = _get_master_key_from_udd(user_data_dir) if user_data_dir else b""
    tmp = Path(tempfile.mktemp(suffix=".db"))
    shutil.copy2(db_path, tmp)
    try:
        import time as _t
        conn = sqlite3.connect(str(tmp))
        cursor = conn.cursor()
        cursor.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='cookies'")
        if not cursor.fetchone():
            conn.close(); tmp.unlink(missing_ok=True)
            return 0, "数据库没有 cookies 表"
        cookie_columns = {row[1] for row in cursor.execute("PRAGMA table_info(cookies)").fetchall() if len(row) > 1}
        count = 0
        normalized = normalize_cookies_for_injection(cookies)
        for ck in normalized:
            name       = ck.get("name", "")
            value      = ck.get("value", "")
            domain     = ck.get("domain", "")
            path       = ck.get("path", "/")
            secure     = 1 if ck.get("secure") else 0
            http_only  = 1 if ck.get("httpOnly") else 0
            expiry     = ck.get("expiry")
            same_site  = _normalize_cookie_same_site(ck.get("sameSite"))
            source_scheme = ck.get("sourceScheme")
            source_port = ck.get("sourcePort")
            expires_utc = _unix_to_webkit(int(expiry)) if expiry else 0
            enc_val  = _encrypt_val(value, master_key)
            now_wk   = _unix_to_webkit(int(_t.time()))
            cursor.execute("DELETE FROM cookies WHERE name=? AND host_key=?", (name, domain))
            try:
                samesite_db = {"Unspecified": 0, "Lax": 1, "Strict": 2, "None": 3}.get(same_site, 0)
                source_scheme_db = 2 if secure else 1
                if source_scheme is not None:
                    try:
                        source_scheme_db = int(source_scheme)
                    except Exception:
                        pass
                source_port_db = -1
                if source_port is not None:
                    try:
                        source_port_db = int(source_port)
                    except Exception:
                        pass
                values_map = {
                    "creation_utc": now_wk,
                    "host_key": domain,
                    "name": name,
                    "value": "",
                    "encrypted_value": enc_val,
                    "path": path,
                    "expires_utc": expires_utc,
                    "is_secure": secure,
                    "is_httponly": http_only,
                    "last_access_utc": now_wk,
                    "has_expires": 1 if expiry else 0,
                    "is_persistent": 1 if expiry else 0,
                    "priority": 1,
                    "samesite": samesite_db,
                    "source_scheme": source_scheme_db,
                    "source_port": source_port_db,
                    "is_partitioned": 1 if ck.get("isPartitioned") else 0,
                    "top_frame_site_key": ck.get("topFrameSiteKey", ""),
                    "has_cross_site_ancestor": 1 if ck.get("hasCrossSiteAncestor") else 0,
                }
                insert_columns = [col for col in values_map.keys() if col in cookie_columns]
                placeholders = ",".join(["?"] * len(insert_columns))
                insert_sql = f"INSERT INTO cookies ({','.join(insert_columns)}) VALUES({placeholders})"
                cursor.execute(insert_sql, tuple(values_map[col] for col in insert_columns))
                count += 1
            except Exception:
                continue
        conn.commit(); conn.close()
        shutil.copy2(tmp, db_path); tmp.unlink(missing_ok=True)
        return count, ""
    except Exception as e:
        tmp.unlink(missing_ok=True)
        return 0, str(e)


def find_cookie_db_for_port(port: int) -> tuple:
    try:
        info = requests.get(f"http://127.0.0.1:{port}/json/version", timeout=2).json()
        udd = info.get("userDataDir", "")
        if udd:
            for rel in ["Default/Network/Cookies", "Default/Cookies"]:
                p = Path(udd) / rel
                if p.exists():
                    return str(p), udd
    except Exception:
        pass
    return "", ""


def find_cookie_db_for_udd(user_data_dir: str) -> tuple:
    udd = Path(user_data_dir)
    for rel in ["Default/Network/Cookies", "Default/Cookies"]:
        p = udd / rel
        if p.exists():
            return str(p), str(udd)
    return "", ""
