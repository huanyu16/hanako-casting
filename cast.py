#!/usr/bin/env python3
"""
Hanako Casting Engine - DLNA/UPnP 投射引擎
将文字、图片、视频推送到局域网内任何 DLNA 电视

核心能力:
  discover    发现局域网 DLNA/UPnP 设备
  show        生成图片投射到电视（支持文字、图片、卡片）
  play        推送视频文件到电视
  stop        停止电视播放
"""
import socket
import urllib.request
import urllib.parse
import http.client
import xml.etree.ElementTree as ET
import time
import os
import sys
import subprocess
import tempfile
import argparse
import threading
import signal
import io
from typing import List, Dict, Optional, Tuple

# ─── Pillow 图片渲染 ─────────────────────────────────────
try:
    from PIL import Image, ImageDraw, ImageFont
    HAS_PIL = True
except ImportError:
    HAS_PIL = False


def render_text_card(
    text: str,
    title: str = "Hanako",
    width: int = 1920,
    height: int = 1080,
    style: str = "dark"
) -> bytes:
    """用 Pillow 渲染文字卡片为 JPEG"""
    if not HAS_PIL:
        raise RuntimeError("需要 Pillow: pip3 install Pillow")

    # 配色
    if style == "dark":
        bg = (10, 10, 15)
        fg = (255, 255, 255)
        accent = (99, 102, 241)
        muted = (150, 150, 170)
    else:
        bg = (250, 250, 255)
        fg = (10, 10, 15)
        accent = (99, 102, 241)
        muted = (100, 100, 120)

    img = Image.new("RGB", (width, height), bg)
    draw = ImageDraw.Draw(img)

    # 加载字体
    def load_font(size: int) -> ImageFont.FreeTypeFont:
        font_paths = [
            "/System/Library/Fonts/PingFang.ttc",
            "/System/Library/Fonts/STHeiti Light.ttc",
            "/System/Library/Fonts/Helvetica.ttc",
            "/Library/Fonts/Arial.ttf",
        ]
        for fp in font_paths:
            if os.path.exists(fp):
                try:
                    return ImageFont.truetype(fp, size)
                except Exception:
                    pass
        return ImageFont.load_default()

    title_font = load_font(72)
    body_font = load_font(42)
    time_font = load_font(28)

    # 标题
    draw.text((80, 60), f"🎙  {title}", font=title_font, fill=accent)

    # 分隔线
    draw.rectangle([(80, 160), (width - 80, 162)], fill=accent + (50,))

    # 内容区域
    max_width = width - 160
    max_height = height - 280

    # 文字换行
    lines = []
    words = text.split("\n")
    for line in words:
        if not line.strip():
            lines.append("")
            continue
        words_in_line = line.split()
        current = ""
        for word in words_in_line:
            test = (current + " " + word).strip()
            bbox = draw.textbbox((0, 0), test, font=body_font)
            if bbox[2] - bbox[0] <= max_width:
                current = test
            else:
                if current:
                    lines.append(current)
                current = word
        if current:
            lines.append(current)

    # 渲染内容
    y = 200
    for line in lines:
        bbox = draw.textbbox((0, 0), line, font=body_font)
        line_height = bbox[3] - bbox[1] + 20
        if y + line_height > max_height:
            break
        draw.text((80, y), line, font=body_font, fill=fg)
        y += line_height

    # 时间戳
    draw.text(
        (80, height - 80),
        f"Hanako  ·  {time.strftime('%Y-%m-%d %H:%M')}",
        font=time_font,
        fill=muted
    )

    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=90)
    return buf.getvalue()


# ─── SSDP 多播发现 ───────────────────────────────────────
SSDP_ADDR = "239.255.255.250"
SSDP_PORT = 1900


def ssdp_discover(st: str = "urn:schemas-upnp-org:device:MediaRenderer:1", timeout: float = 3.0) -> List[Dict]:
    """SSDP M-SEARCH 发现局域网设备"""
    found = {}

    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 4)
    sock.settimeout(timeout)

    msg = (
        f"M-SEARCH * HTTP/1.1\r\n"
        f"HOST: {SSDP_ADDR}:{SSDP_PORT}\r\n"
        f"MAN: \"ssdp:discover\"\r\n"
        f"MX: 3\r\n"
        f"ST: {st}\r\n\r\n"
    )
    sock.sendto(msg.encode(), (SSDP_ADDR, SSDP_PORT))

    while True:
        try:
            data, addr = sock.recvfrom(8192)
            headers = {}
            for line in data.decode("utf-8", errors="ignore").split("\r\n"):
                if ":" in line:
                    k, v = line.split(":", 1)
                    headers[k.strip().lower()] = v.strip()

            location = headers.get("location") or headers.get("al")
            if not location or location in found:
                continue

            desc = fetch_device(location)
            if desc:
                desc["addr"] = addr[0]
                found[location] = desc
        except socket.timeout:
            break
        except Exception:
            continue

    sock.close()
    return list(found.values())


def fetch_device(location: str) -> Optional[Dict]:
    try:
        req = urllib.request.Request(location, headers={"User-Agent": "Hanako-Casting/1.0"})
        with urllib.request.urlopen(req, timeout=8) as resp:
            xml_data = resp.read().decode("utf-8", errors="ignore")

        root = ET.fromstring(xml_data)
        ns_map = {n: f"urn:schemas-upnp-org:{n}" for n in [
            "device-1-0", "service-1-0", "metadata-1-0"
        ]}

        def find_text(elem, path: str) -> str:
            for tag in path.split("/"):
                if elem is None:
                    return ""
                elem = elem.find(tag)
            return (elem.text or "") if elem is not None else ""

        device = root.find(".//{urn:schemas-upnp-org:device-1-0}device")
        if device is None:
            device = root.find("device")
        if device is None:
            device = root.find(".//device")

        if device is None:
            return None

        base = "/".join(location.split("/")[:-1])
        services = {}
        for svc in device.findall(".//{urn:schemas-upnp-org:device-1-0}service"):
            stype = find_text(svc, "serviceType")
            curl = find_text(svc, "controlURL")
            if stype and curl:
                if curl.startswith("http"):
                    services[stype] = curl
                else:
                    p = urllib.parse.urlparse(location)
                    port = p.port or 80
                    host = p.netloc.rsplit(":", 1)[0] if ":" in p.netloc else p.netloc
                    path_prefix = "" if curl.startswith("/") else "/"
                    services[stype] = f"http://{host}:{port}{path_prefix}{curl}"

        return {
            "location": location,
            "ip": urllib.parse.urlparse(location).netloc.split(":")[0],
            "name": find_text(device, "friendlyName") or find_text(device, "modelName") or "DLNA Device",
            "manufacturer": find_text(device, "manufacturer"),
            "model": find_text(device, "modelName"),
            "udn": find_text(device, "UDN"),
            "base_url": base,
            "services": services,
        }
    except Exception:
        return None


# ─── DLNA 控制 ───────────────────────────────────────────
class DLNARenderer:
    def __init__(self, device: Dict):
        self.device = device
        self.services = device.get("services", {})
        self.ip = device.get("ip", "")
        self.name = device.get("name", "TV")
        self.base_url = device.get("base_url", "")

    @property
    def av_url(self) -> Optional[str]:
        return self.services.get("urn:schemas-upnp-org:service:AVTransport:1")

    def _soap(self, url: str, action: str, body: str) -> Tuple[bool, str]:
        parsed = urllib.parse.urlparse(url)
        host = parsed.netloc
        if not host:
            return False, "no host"

        headers = {
            "Content-Type": 'text/xml; charset="utf-8"',
            "SOAPACTION": f'"urn:schemas-upnp-org:service:AVTransport:1#{action}"',
        }

        envelope = (
            '<?xml version="1.0" encoding="utf-8"?>'
            '<s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/" '
            's:encodingStyle="http://schemas.xmlsoap.org/soap/encoding/">'
            f"<s:Body>{body}</s:Body></s:Envelope>"
        )

        try:
            conn = http.client.HTTPConnection(host, parsed.port or 80, timeout=10)
            conn.request("POST", parsed.path or "/", envelope.encode(), headers)
            resp = conn.getresponse()
            data = resp.read().decode("utf-8", errors="ignore")
            conn.close()
            ok = "errorCode" not in data and "error" not in data.lower()[:200]
            return ok, data
        except Exception as e:
            return False, str(e)

    def _esc(self, s: str) -> str:
        return (s.replace("&", "&amp;")
                  .replace("<", "&lt;")
                  .replace(">", "&gt;")
                  .replace('"', "&quot;"))

    def _meta(self, url: str, title: str, mime: str) -> str:
        prot_info = f"http-get:*:{mime}:*"
        return (
            f"&lt;DIDL-Lite xmlns=&quot;urn:schemas-upnp-org:metadata-1-0/DIDL-Lite/&quot; &gt;"
            f"&lt;item id=&quot;0&quot; parentID=&quot;-1&quot; restricted=&quot;0&quot;&gt;"
            f"&lt;dc:title xmlns:dc=&quot;http://purl.org/dc/elements/1.1/&quot;&gt;{self._esc(title)}&lt;/dc:title&gt;"
            f"&lt;res protocolInfo=&quot;{self._esc(prot_info)}&quot;&gt;{self._esc(url)}&lt;/res&gt;"
            f"&lt;/item&gt;&lt;/DIDL-Lite&gt;"
        )

    def play(self, url: str, title: str = "Hanako", mime: str = "image/jpeg") -> bool:
        if not self.av_url:
            print(f"  ⚠️  AVTransport 服务未找到")
            return False

        set_body = (
            '<u:SetAVTransportURI xmlns:u="urn:schemas-upnp-org:service:AVTransport:1">'
            "<InstanceID>0</InstanceID>"
            f"<CurrentURI>{self._esc(url)}</CurrentURI>"
            f"<CurrentURIMetaData>{self._meta(url, title, mime)}</CurrentURIMetaData>"
            "</u:SetAVTransportURI>"
        )

        ok, _ = self._soap(self.av_url, "SetAVTransportURI", set_body)
        if not ok:
            return False

        play_body = (
            '<u:Play xmlns:u="urn:schemas-upnp-org:service:AVTransport:1">'
            "<InstanceID>0</InstanceID><Speed>1</Speed></u:Play>"
        )
        return self._soap(self.av_url, "Play", play_body)[0]

    def stop(self) -> bool:
        if not self.av_url:
            return False
        body = (
            '<u:Stop xmlns:u="urn:schemas-upnp-org:service:AVTransport:1">'
            "<InstanceID>0</InstanceID></u:Stop>"
        )
        return self._soap(self.av_url, "Stop", body)[0]


# ─── 内嵌 HTTP 服务器 ────────────────────────────────────
class LocalServer:
    def __init__(self):
        self.port = 0
        self._thread = None
        self._server = None
        self.files = {}  # path -> (content, mime)
        self.serve_dir = "/tmp/hanako-casting"

    def _handler_class(self):
        files = self.files
        import http.server, socketserver

        class H(http.server.SimpleHTTPRequestHandler):
            def do_GET(self):
                path = self.path.split("?")[0]
                entry = files.get(path) or files.get(path.rstrip("/"))
                if not entry:
                    self.send_response(404)
                    self.end_headers()
                    self.wfile.write(b"Not found")
                    return

                content, mime = entry
                self.send_response(200)
                self.send_header("Content-Type", mime)
                self.send_header("Content-Length", str(len(content)))
                self.send_header("Accept-Ranges", "bytes")
                self.send_header("TransferMode.DLNA.ORG", "Interactive")
                self.end_headers()
                self.wfile.write(content if isinstance(content, bytes) else content.encode())

            def log_message(self, fmt, *args):
                pass

        return H

    def start(self, port: int = 0) -> int:
        os.makedirs(self.serve_dir, exist_ok=True)

        Handler = self._handler_class()

        class ReuseTCPServer(socketserver.TCPServer):
            allow_reuse_address = True

        self._server = ReuseTCPServer(("", port), Handler)
        self.port = self._server.server_address[1]
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)
        self._thread.start()
        return self.port

    def serve(self, path: str, content: bytes, mime: str) -> str:
        self.files[path] = (content, mime)
        return f"http://{get_local_ip()}:{self.port}{path}"

    def stop(self):
        if self._server:
            self._server.shutdown()
            self._server = None


def get_local_ip() -> str:
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("8.8.8.8", 80))
        return s.getsockname()[0]
    except Exception:
        return "127.0.0.1"
    finally:
        s.close()


# ─── CLI 命令 ────────────────────────────────────────────
def cmd_discover():
    print("🔍 搜索局域网 DLNA/UPnP 设备...\n")
    devices = ssdp_discover()
    if not devices:
        print("❌ 未发现 DLNA 设备")
        print("   确保电视开启了 DLNA/无线显示功能（路径因品牌而异）")
        print("   · 小米/Redmi: 设置 → 更多连接方式 → 无线显示")
        print("   · 华为: 设置 → 更多 → 手机投屏 → 无线投屏")
        print("   · 三星: Settings → Connection → Screen Mirroring")
        print("   · TCL/雷鸟: 设置 → 网络 → 无线显示")
        return

    print(f"✅ 发现 {len(devices)} 个设备:\n")
    for i, dev in enumerate(devices, 1):
        print(f"  📺 {i}. {dev.get('name', 'Unknown')}")
        print(f"     制造商: {dev.get('manufacturer', 'N/A')}")
        print(f"     IP: {dev.get('ip', 'N/A')}")
        if dev.get("services"):
            av = "✅ AVTransport" if dev["services"].get(
                "urn:schemas-upnp-org:service:AVTransport:1"
            ) else "❌"
            print(f"     服务: {av} AVTransport, {len(dev['services'])} 个服务")
        print()


def cmd_show(args):
    """文字/图片投射到电视"""
    devices = ssdp_discover()
    if not devices:
        print("❌ 未发现 DLNA 设备"); return

    device = devices[args.device - 1] if args.device <= len(devices) else devices[0]
    renderer = DLNARenderer(device)
    print(f"📺 投射到: {renderer.name} ({renderer.ip})")

    # 生成内容
    if args.image:
        with open(args.image, "rb") as f:
            content = f.read()
        mime = "image/jpeg" if args.image.lower().endswith((".jpg", ".jpeg")) else "image/png"
    else:
        if not HAS_PIL:
            print("❌ 需要 Pillow 来渲染文字卡片: pip3 install Pillow")
            return
        content = render_text_card(args.text, args.title, style=args.style)
        mime = "image/jpeg"

    # 启动本地服务器并推送
    server = LocalServer()
    port = server.start(args.port)
    url = server.serve("/display", content, mime)
    print(f"🌐 媒体地址: {url}")

    if renderer.play(url, args.title or "Hanako", mime):
        print(f"✅ 投射成功！")
        if args.image:
            print(f"   格式: {mime}")
        else:
            print(f"   文字: {args.text[:50]}{'...' if len(args.text) > 50 else ''}")
    else:
        print("❌ 推送失败（部分电视不支持图片，请尝试视频格式）")

    if args.watch:
        print("\n按 Ctrl+C 保持显示...")
        try:
            signal.sigwait([signal.SIGINT, signal.SIGTERM])
        except KeyboardInterrupt:
            pass
    else:
        time.sleep(2)
    server.stop()


def cmd_play(args):
    """视频文件投射到电视"""
    if not os.path.exists(args.file):
        print(f"❌ 文件不存在: {args.file}"); return

    devices = ssdp_discover()
    if not devices:
        print("❌ 未发现 DLNA 设备"); return

    device = devices[args.device - 1] if args.device <= len(devices) else devices[0]
    renderer = DLNARenderer(device)
    print(f"📺 投射到: {renderer.name}")

    mime = args.mime or "video/mp4"
    size = os.path.getsize(args.file)
    print(f"📁 文件: {args.file} ({size // 1024} KB)")

    server = LocalServer()
    port = server.start(args.port)
    path = "/video"
    with open(args.file, "rb") as f:
        content = f.read()
    url = server.serve(path, content, mime)
    print(f"🌐 媒体地址: {url}")

    if renderer.play(url, args.title or os.path.basename(args.file), mime):
        print(f"✅ 播放中: {args.title or args.file}")
        print("\n按 Ctrl+C 停止...")
        try:
            signal.sigwait([signal.SIGINT, signal.SIGTERM])
        except KeyboardInterrupt:
            pass
        renderer.stop()
    else:
        print("❌ 推送失败")

    server.stop()


def cmd_stop():
    devices = ssdp_discover()
    if not devices:
        print("❌ 未发现 DLNA 设备"); return
    renderer = DLNARenderer(devices[0])
    if renderer.stop():
        print(f"✅ 已在 {renderer.name} 上停止播放")
    else:
        print("❌ 停止失败")


# ─── 入口 ────────────────────────────────────────────────
def main():
    parser = argparse.ArgumentParser(
        description="Hanako Casting - DLNA 投射引擎",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
示例:
  python3 cast.py discover              # 发现设备
  python3 cast.py show "你好，电视！"    # 文字投射
  python3 cast.py show --image 1.jpg   # 图片投射
  python3 cast.py play video.mp4        # 视频投射
  python3 cast.py stop                  # 停止播放
        """
    )
    sub = parser.add_subparsers(dest="cmd")

    # discover
    sub.add_parser("discover", help="发现局域网 DLNA 设备")

    # show
    show = sub.add_parser("show", help="文字/图片投射到电视")
    show.add_argument("text", nargs="?", help="要显示的文字（省略则使用 --image）")
    show.add_argument("--image", "-i", help="图片文件路径")
    show.add_argument("--title", default="Hanako", help="标题")
    show.add_argument("--style", default="dark", choices=["dark", "light"], help="样式")
    show.add_argument("--port", type=int, default=8765, help="HTTP 服务端口")
    show.add_argument("--device", type=int, default=1, help="设备编号（从 discover 获取）")
    show.add_argument("--watch", "-w", action="store_true", help="保持显示")

    # play
    play = sub.add_parser("play", help="视频投射到电视")
    play.add_argument("file", help="视频文件路径")
    play.add_argument("--title", help="标题")
    play.add_argument("--mime", default="video/mp4", help="MIME 类型")
    play.add_argument("--port", type=int, default=8765, help="HTTP 服务端口")
    play.add_argument("--device", type=int, default=1, help="设备编号")

    # stop
    sub.add_parser("stop", help="停止播放")

    args = parser.parse_args()

    if args.cmd == "discover" or args.cmd is None:
        cmd_discover()
    elif args.cmd == "show":
        if not args.text and not args.image:
            print("❌ 需要提供文字内容或图片: show <text> 或 show --image <file>")
            return
        cmd_show(args)
    elif args.cmd == "play":
        cmd_play(args)
    elif args.cmd == "stop":
        cmd_stop()


if __name__ == "__main__":
    main()
