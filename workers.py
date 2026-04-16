# workers.py ── 后台线程 Workers v5.0
import time
from pathlib import Path
from PyQt6.QtCore import QThread, pyqtSignal
import data as data_module
from browser import (
    scan_all_browsers,
    bit_check_health, bit_get_browsers, bit_get_open_ports, bit_open_browser,
    bit_get_cookies, bit_set_cookies,
    capture_cookies, inject_cookies,
    db_write_cookies, find_cookie_db_for_port, find_cookie_db_for_udd,
    open_url_with_system_chrome, launch_self_built_browser, is_port_open,
    fetch_page_title,
)


class ScanBrowsersWorker(QThread):
    finished = pyqtSignal(list)

    def __init__(self, cfg: dict, parent=None):
        super().__init__(parent)
        self.cfg = cfg

    def run(self):
        results = scan_all_browsers(self.cfg)
        self.finished.emit(results)


class OpenBrowserWorker(QThread):
    finished = pyqtSignal(bool, str, dict)
    progress = pyqtSignal(str)

    def __init__(self, browser_info: dict, cfg: dict, target_url: str = "", parent=None):
        super().__init__(parent)
        self.browser_info = browser_info
        self.cfg = cfg
        self.target_url = target_url

    def run(self):
        btype = self.browser_info.get("type", "")
        info = dict(self.browser_info)

        if btype == "chrome_profile":
            profile_name = info.get("profile_name", "")
            url = self.target_url or "https://www.google.com"
            self.progress.emit(f"正在用系统 Chrome 打开 Profile: {profile_name}...")
            ok = open_url_with_system_chrome(url, profile_name)
            if ok:
                info["is_open"] = True
                self.finished.emit(True, f"已用系统 Chrome 打开（{info.get('name','')}）", info)
            else:
                self.finished.emit(False, "未找到系统 Chrome，请确认已安装", info)
            return

        if btype == "self_built":
            port = info.get("port", 0)
            udd  = info.get("user_data_dir", "")
            url  = self.target_url or ""
            if not port:
                self.finished.emit(False, "自建浏览器端口未配置", info)
                return
            self.progress.emit(f"正在启动自建浏览器（端口 {port}）...")
            err = launch_self_built_browser(port, udd, url)
            if err:
                self.finished.emit(False, f"启动失败：{err}", info)
                return
            for _ in range(30):
                if is_port_open(port):
                    break
                time.sleep(0.5)
            else:
                self.finished.emit(False, f"端口 {port} 启动超时", info)
                return
            info["is_open"] = True
            self.finished.emit(True, f"自建浏览器已启动（端口 {port}）", info)
            return

        if btype == "bitbrowser":
            browser_id = info.get("id", "")
            name = info.get("display_name", info.get("name", browser_id))
            api_url = self.cfg.get("bit_api_url", "http://127.0.0.1:54345")
            token   = self.cfg.get("bit_api_token", "")
            self.progress.emit(f"正在打开比特浏览器环境「{name}」...")
            result = bit_open_browser(api_url, browser_id, token)
            if not result:
                self.finished.emit(False, "打开比特浏览器环境失败，请确认比特浏览器已启动", info)
                return
            port_str = result.get("port", "")
            port = int(port_str) if port_str else 0
            if not port:
                self.finished.emit(False, "获取比特浏览器端口失败", info)
                return
            for _ in range(20):
                if is_port_open(port):
                    break
                time.sleep(0.5)
            else:
                self.finished.emit(False, f"比特浏览器端口 {port} 未就绪", info)
                return
            info["port"] = port
            info["is_open"] = True
            self.finished.emit(True, f"比特环境「{name}」已打开（端口 {port}）", info)
            return

        self.finished.emit(False, f"未知浏览器类型: {btype}", info)


class CaptureCookieWorker(QThread):
    finished = pyqtSignal(bool, str, list, str)

    def __init__(self, port: int, parent=None):
        super().__init__(parent)
        self.port = port

    def run(self):
        cookies, url = capture_cookies(self.port)
        if cookies:
            self.finished.emit(True, f"获取到 {len(cookies)} 条 Cookie", cookies, url)
        else:
            self.finished.emit(False, f"无法连接端口 {self.port}，或页面无 Cookie", [], url)


class ChromeProfileCaptureWorker(QThread):
    finished = pyqtSignal(bool, str, list, str)

    def __init__(self, profile_name: str, parent=None):
        super().__init__(parent)
        self.profile_name = profile_name

    def run(self):
        try:
            import importer
            cookies = importer.import_cookies_auto("chrome_profile", profile_name=self.profile_name)
            if not cookies:
                self.finished.emit(False, f"Profile {self.profile_name} 未读取到 Cookie", [], "")
                return
            domains = []
            for ck in cookies:
                domain = str(ck.get("domain", "")).lstrip(".")
                if domain and domain not in domains:
                    domains.append(domain)
            url = f"https://{domains[0]}" if domains else ""
            self.finished.emit(True, f"获取到 {len(cookies)} 条 Cookie", cookies, url)
        except Exception as e:
            self.finished.emit(False, str(e), [], "")


class BitCaptureCookieWorker(QThread):
    finished = pyqtSignal(bool, str, list)

    def __init__(self, api_url: str, browser_id: str, token: str = "", parent=None):
        super().__init__(parent)
        self.api_url = api_url
        self.browser_id = browser_id
        self.token = token

    def run(self):
        cookies = bit_get_cookies(self.api_url, self.browser_id, self.token)
        if cookies:
            self.finished.emit(True, f"获取到 {len(cookies)} 条 Cookie", cookies)
        else:
            self.finished.emit(False, "未获取到Cookie，请确认环境ID正确", [])


class UseCardInjectWorker(QThread):
    finished = pyqtSignal(bool, str)

    def __init__(self, port: int, url: str, cookies: list, parent=None):
        super().__init__(parent)
        self.port = port; self.url = url; self.cookies = cookies

    def run(self):
        ok, detail = inject_cookies(self.port, self.url, self.cookies)
        if ok:
            self.finished.emit(True, f"Cookie 已注入，页面已导航。{detail}")
        else:
            self.finished.emit(False, f"注入失败：{detail}")


class UseCardDbWriteWorker(QThread):
    finished = pyqtSignal(bool, str)

    def __init__(self, port: int, cookies: list, user_data_dir: str = "", parent=None):
        super().__init__(parent)
        self.port = port
        self.cookies = cookies
        self.user_data_dir = user_data_dir

    def run(self):
        db_path, udd = find_cookie_db_for_port(self.port) if self.port else ("", "")
        if not db_path and self.user_data_dir:
            db_path, udd = find_cookie_db_for_udd(self.user_data_dir)
        if not db_path:
            self.finished.emit(False, "找不到 Cookie 数据库，请确认浏览器已关闭后重试")
            return
        count, err = db_write_cookies(db_path, self.cookies, udd)
        if err:
            self.finished.emit(False, f"写入失败：{err}")
        else:
            self.finished.emit(True, f"已写入 {count} 条 Cookie，重启浏览器后生效")


class DefaultOpenWorker(QThread):
    finished = pyqtSignal(bool, str)
    progress = pyqtSignal(str)

    def __init__(self, card: dict, cfg: dict, parent=None):
        super().__init__(parent)
        self.card = card
        self.cfg  = cfg

    def run(self):
        source   = self.card.get("browser_source", {})
        src_type = source.get("type", "")
        url      = self.card.get("open_url", "") or self.card.get("url", "")
        cookies  = self.card.get("cookies", [])

        if src_type == "chrome_profile":
            profile_name = source.get("profile_name", "")
            self.progress.emit(f"正在用系统 Chrome 打开 {url} ...")
            ok = open_url_with_system_chrome(url, profile_name)
            if ok:
                self.finished.emit(True, "已用系统 Chrome 打开（使用原有登录态，无需注入）")
            else:
                self.finished.emit(False, "未找到系统 Chrome，请确认已安装")
            return

        if src_type == "self_built":
            port          = source.get("port", 0)
            user_data_dir = source.get("user_data_dir", "")
            name          = source.get("name", f"端口{port}")
            self.progress.emit(f"正在启动自建浏览器「{name}」(端口 {port})...")
            err = launch_self_built_browser(port, user_data_dir, "")
            if err:
                self.finished.emit(False, f"启动失败：{err}")
                return
            for _ in range(30):
                if is_port_open(port):
                    break
                time.sleep(0.5)
            else:
                self.finished.emit(False, f"端口 {port} 启动超时")
                return
            time.sleep(1.0)
            self.progress.emit("浏览器已就绪，正在注入Cookie并导航...")
            ok, detail = inject_cookies(port, url, cookies)
            if ok:
                self.finished.emit(True, f"已用自建浏览器「{name}」打开（{detail}）")
            else:
                self.finished.emit(False, f"浏览器已打开，Cookie注入失败：{detail}")
            return

        if src_type == "bitbrowser":
            browser_id = source.get("browser_id", "")
            name       = source.get("name", browser_id)
            api_url    = self.cfg.get("bit_api_url", "http://127.0.0.1:54345")
            token      = self.cfg.get("bit_api_token", "")
            self.progress.emit(f"正在打开比特浏览器环境「{name}」...")
            result = bit_open_browser(api_url, browser_id, token)
            if not result:
                self.finished.emit(False, "打开比特浏览器环境失败，请确认比特浏览器已启动")
                return
            port_str = result.get("port", "")
            port = int(port_str) if port_str else 0
            if not port:
                self.finished.emit(False, "获取比特浏览器端口失败")
                return
            for _ in range(20):
                if is_port_open(port):
                    break
                time.sleep(0.5)
            else:
                self.finished.emit(False, f"比特浏览器端口 {port} 未就绪")
                return
            time.sleep(1.0)
            self.progress.emit("环境已就绪，正在注入Cookie并导航...")
            ok, detail = inject_cookies(port, url, cookies)
            if ok:
                self.finished.emit(True, f"已用比特环境「{name}」打开（{detail}）")
            else:
                self.finished.emit(False, f"Cookie注入失败：{detail}")
            return

        self.finished.emit(False, f"未知的来源浏览器类型：{src_type}")


class ImportOfflineCookiesWorker(QThread):
    finished = pyqtSignal(bool, str, dict)

    def __init__(self, source_type: str, **kwargs):
        super().__init__()
        self.source_type = source_type
        self.kwargs = kwargs

    def run(self):
        try:
            if self.source_type == "bitbrowser_api":
                api_url    = self.kwargs.get("api_url", "http://127.0.0.1:54345")
                browser_id = self.kwargs.get("browser_id", "")
                token      = self.kwargs.get("token", "")
                all_cookies = bit_get_cookies(api_url, browser_id, token)
                if not all_cookies:
                    self.finished.emit(False, "未获取到Cookie，请确认环境ID正确且比特浏览器已启动", {})
                    return
            else:
                import importer
                all_cookies = importer.import_cookies_auto(self.source_type, **self.kwargs)

            grouped: dict = {}
            for ck in all_cookies:
                domain = ck.get("domain", "unknown")
                grouped.setdefault(domain, []).append(ck)
            self.finished.emit(True, f"共 {len(all_cookies)} 条 Cookie，来自 {len(grouped)} 个域", grouped)
        except Exception as e:
            self.finished.emit(False, str(e), {})


class TestCardWorker(QThread):
    """测试卡片：获取页面标题，判断是否登录"""
    result = pyqtSignal(str, bool, str, str)  # card_id, ok, title, detail

    def __init__(self, card_id: str, url: str, cookies: list, parent=None):
        super().__init__(parent)
        self.card_id = card_id
        self.url = url
        self.cookies = cookies

    def run(self):
        title, ok, detail = fetch_page_title(self.url, self.cookies)
        self.result.emit(self.card_id, ok, title, detail)


class ScanBrowserTypeWorker(QThread):
    """扫描特定类型的浏览器"""
    finished = pyqtSignal(list)

    def __init__(self, browser_type: str, cfg: dict, parent=None):
        super().__init__(parent)
        self.browser_type = browser_type
        self.cfg = cfg

    def run(self):
        from browser import scan_chrome_profiles, scan_self_built_dirs, bit_get_browsers, bit_get_open_ports, bit_check_health
        results = []
        if self.browser_type == "chrome_profile":
            results = scan_chrome_profiles()
        elif self.browser_type == "self_built":
            results = scan_self_built_dirs()
        elif self.browser_type == "bitbrowser":
            api_url = self.cfg.get("bit_api_url", "http://127.0.0.1:54345")
            token   = self.cfg.get("bit_api_token", "")
            if bit_check_health(api_url, token):
                open_ports = bit_get_open_ports(api_url, token)
                for b in bit_get_browsers(api_url, token):
                    bid = b.get("id", "")
                    bname = b.get("name", f"比特环境 {bid[:6]}")
                    is_open = bid in open_ports
                    port = int(open_ports[bid]) if is_open else 0
                    results.append({
                        "type": "bitbrowser",
                        "id": bid,
                        "name": f"比特浏览器-{bname}",
                        "display_name": bname,
                        "seq": b.get("seq", ""),
                        "port": port,
                        "url": "",
                        "user_data_dir": "",
                        "is_open": is_open,
                        "browser_id": bid,
                    })
        self.finished.emit(results)
