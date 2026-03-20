#!/usr/bin/env python3
"""
Hanako Casting - DLNA/UPnP Device Discovery
纯 Python 实现，不依赖任何外部库
"""
import socket
import urllib.request
import urllib.parse
import http.client
import xml.etree.ElementTree as ET
import time
import struct
from typing import List, Dict, Optional

# ─── SSDP 多播发现 ───────────────────────────────────────
SSDP_ADDR = "239.255.255.250"
SSDP_PORT = 1900
MULTICAST_TTL = 4

M_SEARCH = (
    "M-SEARCH * HTTP/1.1\r\n"
    "HOST: {}:{}\r\n"
    "MAN: \"ssdp:discover\"\r\n"
    "MX: 3\r\n"
    "ST: urn:schemas-upnp-org:device:MediaRenderer:1\r\n"
    "\r\n"
).format(SSDP_ADDR, SSDP_PORT)


def discover_devices(timeout: float = 3.0) -> List[Dict]:
    """通过 SSDP 多播发现局域网内的 DLNA MediaRenderer 设备"""
    discovered = {}

    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, MULTICAST_TTL)
    sock.settimeout(timeout)

    # 发送 M-SEARCH 请求
    sock.sendto(M_SEARCH.encode(), (SSDP_ADDR, SSDP_PORT))

    while True:
        try:
            data, addr = sock.recvfrom(4096)
            lines = data.decode("utf-8", errors="ignore").split("\r\n")
            headers = {}
            for line in lines:
                if ":" in line:
                    key, val = line.split(":", 1)
                    headers[key.strip().lower()] = val.strip()

            location = headers.get("location") or headers.get("al")
            if not location:
                continue

            # 去重（同一个设备可能响应多次）
            if location in discovered:
                continue

            # 获取设备描述 XML
            try:
                desc = fetch_device_description(location)
                if desc:
                    discovered[location] = desc
            except Exception:
                # 降级：使用原始 headers 构造基本信息
                discovered[location] = {
                    "location": location,
                    "ip": addr[0],
                    "name": headers.get("server", "DLNA Device"),
                    "usn": headers.get("usn", location),
                    "devices": {}
                }

        except socket.timeout:
            break
        except Exception:
            continue

    sock.close()
    return list(discovered.values())


def fetch_device_description(location: str) -> Optional[Dict]:
    """获取并解析设备描述 XML"""
    try:
        req = urllib.request.Request(location, headers={"User-Agent": "Hanako-Casting/1.0"})
        with urllib.request.urlopen(req, timeout=5) as resp:
            xml_data = resp.read().decode("utf-8", errors="ignore")

        root = ET.fromstring(xml_data)

        # 提取设备基本信息
        ns = {"ns": "urn:schemas-upnp-org:device-1-0"}

        # 尝试不同命名空间
        device_elem = root.find(".//device")
        if device_elem is None:
            device_elem = root.find("device")

        if device_elem is None:
            return None

        def get_text(elem, tag, default=""):
            e = elem.find(tag)
            return e.text if e is not None else default

        base_url = "/".join(location.split("/")[:-1])

        # 收集所有服务
        services = {}
        for svc in device_elem.findall(".//service") + device_elem.findall("serviceList/service"):
            svc_type = get_text(svc, "serviceType")
            ctrl_url = get_text(svc, "controlURL")
            if svc_type and ctrl_url:
                # 构造完整 URL
                if ctrl_url.startswith("http"):
                    full_url = ctrl_url
                elif ctrl_url.startswith("/"):
                    parsed = urllib.parse.urlparse(location)
                    full_url = f"{parsed.scheme}://{parsed.netloc}{ctrl_url}"
                else:
                    full_url = f"{base_url}/{ctrl_url}"
                services[svc_type] = full_url

        return {
            "location": location,
            "ip": urllib.parse.urlparse(location).netloc.split(":")[0],
            "name": get_text(device_elem, "friendlyName") or get_text(device_elem, "modelName", "DLNA Device"),
            "manufacturer": get_text(device_elem, "manufacturer"),
            "model": get_text(device_elem, "modelName"),
            "udn": get_text(device_elem, "UDN"),
            "base_url": base_url,
            "services": services,
        }
    except Exception as e:
        return None


# ─── DLNA 控制客户端 ─────────────────────────────────────
class DLNARenderer:
    """DLNA MediaRenderer 控制客户端"""

    def __init__(self, device: Dict):
        self.device = device
        self.services = device.get("services", {})
        self.ip = device.get("ip", "")
        self.name = device.get("name", "DLNA Device")
        self.base_url = device.get("base_url", "")

        # 解析 base_url
        parsed = urllib.parse.urlparse(self.base_url)
        self.host = parsed.netloc or self.ip
        self.port = parsed.port or 80

    def _get_service_url(self, service_type: str) -> Optional[str]:
        return self.services.get(service_type)

    def _soap_request(self, service_url: str, action: str, body: str) -> Optional[str]:
        """发送 SOAP 请求"""
        parsed = urllib.parse.urlparse(service_url)
        host = parsed.netloc or self.host
        port = parsed.port or 80

        headers = {
            "Content-Type": "text/xml; charset=\"utf-8\"",
            "SOAPACTION": f"\"urn:schemas-upnp-org:service:AVTransport:1#{action}\"",
        }

        soap_envelope = (
            '<?xml version="1.0" encoding="utf-8"?>'
            '<s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/" '
            's:encodingStyle="http://schemas.xmlsoap.org/soap/encoding/">'
            "<s:Body>" + body + "</s:Body>"
            "</s:Envelope>"
        )

        try:
            conn = http.client.HTTPConnection(host, port, timeout=10)
            conn.request("POST", parsed.path or "/", soap_envelope.encode(), headers)
            resp = conn.getresponse()
            data = resp.read().decode("utf-8", errors="ignore")
            conn.close()
            return data
        except Exception as e:
            print(f"  SOAP error: {e}")
            return None

    def play_url(self, url: str, title: str = "Hanako", content_type: str = "video/x-ms-wmv") -> bool:
        """将媒体 URL 推送到 TV 播放"""
        av_url = self._get_service_url("urn:schemas-upnp-org:service:AVTransport:1")
        if not av_url:
            print(f"  ❌ AVTransport 服务未找到")
            return False

        # 转义 XML 中的特殊字符
        def esc(s):
            return (s.replace("&", "&amp;")
                     .replace("<", "&lt;")
                     .replace(">", "&gt;")
                     .replace('"', "&quot;"))

        # 1. SetAVTransportURI
        set_body = (
            f'<u:SetAVTransportURI xmlns:u="urn:schemas-upnp-org:service:AVTransport:1">'
            f"<InstanceID>0</InstanceID>"
            f"<CurrentURI>{esc(url)}</CurrentURI>"
            f"<CurrentURIMetaData>"
            f"&lt;DIDL-Lite xmlns=&quot;urn:schemas-upnp-org:metadata-1-0/DIDL-Lite/&quot; &gt;"
            f"&lt;item id=&quot;0&quot; parentID=&quot;-1&quot; restricted=&quot;0&quot;&gt;"
            f"&lt;dc:title xmlns:dc=&quot;http://purl.org/dc/elements/1.1/&quot;&gt;{esc(title)}&lt;/dc:title&gt;"
            f"&lt;res protocolInfo=&quot;http-get:*:{esc(content_type)}:*&quot;&gt;{esc(url)}&lt;/res&gt;"
            f"&lt;/item&gt;"
            f"&lt;/DIDL-Lite&gt;"
            f"</CurrentURIMetaData>"
            f"</u:SetAVTransportURI>"
        )

        resp = self._soap_request(av_url, "SetAVTransportURI", set_body)
        if not resp or "errorCode" in resp:
            print(f"  ❌ SetAVTransportURI failed")
            return False

        # 2. Play
        play_body = (
            '<u:Play xmlns:u="urn:schemas-upnp-org:service:AVTransport:1">'
            "<InstanceID>0</InstanceID>"
            "<Speed>1</Speed>"
            "</u:Play>"
        )

        resp = self._soap_request(av_url, "Play", play_body)
        if not resp or "errorCode" in resp:
            print(f"  ❌ Play failed")
            return False

        return True

    def stop(self) -> bool:
        """停止播放"""
        av_url = self._get_service_url("urn:schemas-upnp-org:service:AVTransport:1")
        if not av_url:
            return False

        body = (
            '<u:Stop xmlns:u="urn:schemas-upnp-org:service:AVTransport:1">'
            "<InstanceID>0</InstanceID>"
            "</u:Stop>"
        )
        resp = self._soap_request(av_url, "Stop", body)
        return bool(resp and "errorCode" not in resp)


# ─── 主程序 ──────────────────────────────────────────────
def main():
    print("🔍 搜索局域网 DLNA 设备...")
    devices = discover_devices(timeout=3.0)

    if not devices:
        print("❌ 未发现 DLNA 设备")
        print("   请确保电视已开启 DLNA/无线显示功能")
        return

    print(f"\n📺 发现 {len(devices)} 个设备:\n")
    for i, dev in enumerate(devices, 1):
        print(f"  {i}. {dev.get('name', 'Unknown')}")
        print(f"     位置: {dev.get('location', 'N/A')}")
        print(f"     IP: {dev.get('ip', 'N/A')}")
        print(f"     制造商: {dev.get('manufacturer', 'N/A')}")
        print()


if __name__ == "__main__":
    main()
