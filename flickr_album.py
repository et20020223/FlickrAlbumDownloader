import json
import os
import re
import shutil
import subprocess
import tempfile
import time
from collections import OrderedDict
from contextlib import contextmanager
from dataclasses import dataclass
from html import unescape
from html.parser import HTMLParser
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import parse_qs, urljoin, urlsplit
from urllib.request import Request, urlopen


class Stopped(Exception):
    pass


def check(stop):
    if stop.is_set():
        raise Stopped()


def album_address(value):
    u = urlsplit(value.strip())
    match = re.fullmatch(r"/photos/([\w@.-]+)/(?:albums|sets)/(\d+)(?:/page\d+)?(?:/with/\d+)?/?", u.path)
    if u.scheme not in ("http", "https") or u.hostname not in ("www.flickr.com", "flickr.com") or not match:
        raise ValueError("請貼上 Flickr 相簿網址，例如 https://www.flickr.com/photos/帳號/albums/相簿編號/")
    owner, album = match.groups()
    return f"https://www.flickr.com/photos/{owner}/albums/{album}/", owner, album


def get(url, stop, referer=None):
    headers = {"User-Agent": "Mozilla/5.0 FlickrAlbumTool/1.0"}
    if referer:
        headers["Referer"] = referer
    for attempt in range(3):
        check(stop)
        try:
            return urlopen(Request(url, headers=headers), timeout=25)
        except HTTPError as e:
            if e.code not in (502, 503, 504) or attempt == 2:
                raise
            retry = e.headers.get("Retry-After", "")
            if retry.isdecimal() and int(retry) > 60:
                raise
            stop.wait(int(retry) if retry.isdecimal() else 2 ** (attempt + 1))


def export(html):
    start = re.search(r"\bmodelExport\s*:\s*(?=\{)", html)
    if not start:
        raise ValueError("Flickr 未回傳相片資料，請確認相簿可公開瀏覽。")
    return json.JSONDecoder().raw_decode(html[start.end():])[0]


def unpack(node, model):
    value = node.get("data") if isinstance(node, dict) else None
    if isinstance(value, str) and re.fullmatch(r"~\d+", value):
        target = model["main"]
        for key in model["legend"][int(value[1:])]:
            target = target[int(key)] if isinstance(target, list) else target[key]
        return target
    return value


@dataclass
class Photo:
    id: str
    title: str
    sizes: dict | None = None


def read_photo(data, model):
    sizes = {}
    engagement = unpack(data.get("engagement"), model) or {}
    if engagement.get("canDownload") is True:
        for key, obj in (unpack(data.get("sizes"), model) or {}).items():
            spec = unpack(obj, model) or {}
            url = spec.get("url", "")
            if url.startswith("//"):
                url = "https:" + url
            u = urlsplit(url)
            if u.scheme == "https" and (u.hostname or "").endswith(".staticflickr.com"):
                sizes[key] = (int(spec["width"]), int(spec["height"]), url)
    return Photo(str(data["id"]), data.get("title") or str(data["id"]), sizes)


def page_info(html, album):
    model = export(html)
    for obj in model["main"].get("set-models", []):
        info = unpack(obj, model)
        if str(info.get("id")) == album:
            listing = unpack(info["photoPageList"], model)
            photos = []
            for obj in listing["_data"]:
                data = unpack(obj, model)
                if data and not data.get("isVideo") and data.get("media") != "video":
                    photos.append(read_photo(data, model))
            next_link = re.search(r'<link\b[^>]*\brel="next"[^>]*\bhref="([^"]+)"', html, re.I)
            next_url = unescape(next_link[1]) if next_link and not listing.get("fetchedEnd") else None
            return info["title"], int(info["photoCount"]), photos, next_url
    raise ValueError("找不到相符的 Flickr 相簿資料。")


def browser_exe():
    for base in ("ProgramFiles(x86)", "ProgramFiles", "LOCALAPPDATA"):
        for name in ("Microsoft/Edge/Application/msedge.exe", "Google/Chrome/Application/chrome.exe"):
            candidate = Path(os.environ.get(base, ".")) / name
            if candidate.is_file():
                return str(candidate)
    raise RuntimeError("此相簿需要捲動載入，請安裝 Microsoft Edge 或 Google Chrome。")


@contextmanager
def browser(stop):
    from websockets.sync.client import connect

    profile = Path(tempfile.mkdtemp(prefix="flickr-album-"))
    process = None
    try:
        process = subprocess.Popen([browser_exe(), "--headless=new", "--remote-debugging-port=0",
                                    "--remote-debugging-address=127.0.0.1", "--disable-extensions",
                                    "--no-first-run", "--no-default-browser-check",
                                    "--window-size=1350,980", "--user-data-dir=" + str(profile), "about:blank"],
                                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        endpoint = profile / "DevToolsActivePort"
        deadline = time.monotonic() + 20
        while not endpoint.exists():
            check(stop)
            if process.poll() is not None or time.monotonic() > deadline:
                raise RuntimeError("無法啟動背景瀏覽器。")
            stop.wait(.15)
        port = int(endpoint.read_text().splitlines()[0])
        with urlopen(f"http://127.0.0.1:{port}/json/list", timeout=5) as tabs:
            tab = next(t for t in json.load(tabs) if t["type"] == "page")
        with connect(tab["webSocketDebuggerUrl"], max_size=8_000_000) as socket:
            serial = 0

            def call(method, **params):
                nonlocal serial
                serial += 1
                socket.send(json.dumps(dict(id=serial, method=method, params=params)))
                while True:
                    check(stop)
                    reply = json.loads(socket.recv(timeout=15))
                    if reply.get("id") == serial:
                        if "error" in reply:
                            raise RuntimeError(reply["error"]["message"])
                        return reply["result"]

            try:
                yield call
            finally:
                socket.send(json.dumps({"id": serial + 1, "method": "Browser.close"}))
    finally:
        if process:
            try:
                process.wait(timeout=4)
            except subprocess.TimeoutExpired:
                process.terminate()
                process.wait(timeout=5)
        shutil.rmtree(profile, ignore_errors=True)


def visible_photos(page, album, call, stop, report):
    call("Page.navigate", url=page)
    # Flickr virtualizes its grid. Collect anchors at each scroll position.
    script = r"""(() => {
      const links = [...document.querySelectorAll('a[href*="/in/album-ALBUM"]')];
      const photos = links.flatMap(a => {
        const match = a.pathname.match(/^\/photos\/[^/]+\/(\d+)\//);
        return match ? [[match[1], a.title || a.getAttribute('aria-label') || '']] : [];
      });
      const old = window.scrollY;
      if (photos.length) window.scrollBy(0, Math.max(700, innerHeight * 1.5));
      const navigation = performance.getEntriesByType('navigation')[0];
      return [navigation ? new URL(navigation.name).pathname : location.pathname, photos, old, document.documentElement.scrollHeight,
              window.scrollY + innerHeight >= document.documentElement.scrollHeight - 3];
    })()""".replace("ALBUM", album)
    found = OrderedDict()
    stable = 0
    last = None
    deadline = time.monotonic() + 100
    while time.monotonic() < deadline:
        check(stop)
        reply = call("Runtime.evaluate", expression=script, returnByValue=True)
        result = reply["result"].get("value")
        if result and re.sub(r"/with/\d+/?$", "", result[0]).rstrip("/") == urlsplit(page).path.rstrip("/"):
            path, items, top, height, bottom = result
            for pid, title in items:
                if pid not in found:
                    found[pid] = Photo(pid, title or pid)
            mark = (len(found), top, height)
            stable = stable + 1 if bottom and last == mark and found else 0
            if last is None or mark[0] != last[0]:
                report(f"捲動相簿中，本頁已找到 {len(found)} 張")
            last = mark
            if stable >= 8:
                break
        stop.wait(.35)
    return found


def scan(value, stop, report):
    base, owner, album = album_address(value)
    pages, seen, known = [], set(), OrderedDict()
    page = base
    while page:
        check(stop)
        if page in seen or (page != base and not re.fullmatch(re.escape(base) + r"page\d+/?", page)):
            raise ValueError("相簿分頁網址異常。")
        seen.add(page)
        report(f"讀取相簿第 {len(seen)} 頁")
        with get(page, stop) as response:
            title, count, rows, next_page = page_info(response.read().decode("utf-8"), album)
        pages.append((page, rows))
        known.update((p.id, p) for p in rows)
        page = next_page
    if len(known) == count:
        return title, count, list(known.values())
    ordered = OrderedDict()
    with browser(stop) as call:
        for page, rows in pages:
            visible = visible_photos(page, album, call, stop, report)
            for p in visible.values():
                ordered[p.id] = known.get(p.id, p)
            for p in rows:
                ordered.setdefault(p.id, p)
    return title, count, list(ordered.values())


def resolve(owner, photo, stop):
    if photo.sizes is None:
        with get(f"https://www.flickr.com/photos/{owner}/{photo.id}/", stop) as response:
            model = export(response.read().decode("utf-8"))
        for obj in model["main"].get("photo-models", []):
            data = unpack(obj, model)
            if data and str(data["id"]) == photo.id:
                if data.get("isVideo") or data.get("media") == "video":
                    photo.sizes = {}
                    return
                detail = read_photo(data, model)
                photo.title, photo.sizes = detail.title, detail.sizes
                return
        raise ValueError("無法解析照片尺寸")


def choose(photo, fallback):
    if "o" in photo.sizes:
        return "o", photo.sizes["o"]
    if fallback and photo.sizes:
        return max(photo.sizes.items(), key=lambda item: item[1][0] * item[1][1])
    return None


class DownloadLink(HTMLParser):
    def __init__(self, page, photo_id, size):
        super().__init__()
        self.page, self.photo_id, self.size = page, photo_id, size
        self.url = None

    def handle_starttag(self, tag, attrs):
        if tag != "a":
            return
        target = urljoin(self.page, dict(attrs).get("href") or "")
        uri = urlsplit(target)
        query = parse_qs(uri.query)
        if (uri.scheme == "https" and uri.netloc == "www.flickr.com" and uri.path == "/photo_download.gne"
                and query.get("id") == [self.photo_id] and query.get("size") == [self.size]):
            self.url = target


def save(folder, owner, photo, choice, stop):
    key, (w, h, url) = choice
    ext = Path(urlsplit(url).path).suffix.lower()
    if not re.fullmatch(r"\.[a-z0-9]{1,8}", ext):
        raise ValueError("未知的檔案格式")
    title = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", photo.title)[:65].strip(". ")
    filename = f"{photo.id}_{title}_{'Original' if key == 'o' else key}{ext}"
    dest = folder / filename
    if dest.is_file() and dest.stat().st_size > 0:
        return "已存在"
    page = f"https://www.flickr.com/photos/{owner}/{photo.id}/sizes/{key}/"
    parser = DownloadLink(page, photo.id, key)
    with get(page, stop) as response:
        parser.feed(response.read().decode("utf-8"))
    if not parser.url:
        return "略過"
    with tempfile.NamedTemporaryFile(dir=folder, prefix=".flickr-", suffix=".part", delete=False) as tmp:
        partial = Path(tmp.name)
    try:
        with get(parser.url, stop, referer=page) as response, partial.open("wb") as file:
            if not response.headers.get_content_type().startswith("image/"):
                raise ValueError("Flickr 回傳的檔案不是圖片")
            expected = response.headers.get("Content-Length")
            while True:
                check(stop)
                block = response.read(128 * 1024)
                if not block:
                    break
                file.write(block)
            if not file.tell() or expected is not None and file.tell() != int(expected):
                raise IOError("圖片傳輸不完整")
        check(stop)
        try:
            partial.rename(dest)  # Windows refuses to overwrite an existing destination.
        except FileExistsError:
            return "已存在"
        return "已下載"
    finally:
        partial.unlink(missing_ok=True)
