---
name: hanako-casting
description: DLNA/UPnP 投射 — 将文字、图片、视频推送到局域网电视，支持纯文字渲染
triggers:
  - 投射到电视
  - 投屏
  - 显示在电视上
  - DLNA
  - 电视播放
  - push to TV
  - cast to TV
---

# Hanako Casting

将 Hanako 的输出投射到局域网内的 DLNA/UPnP 电视（小米、华为、三星、TCL 等均支持）。

## 能力矩阵

| 类型 | 命令 | 说明 |
|------|------|------|
| 发现设备 | `cast.py discover` | 扫描局域网 DLNA 设备 |
| 文字投射 | `cast.py show "你好"` | Pillow 渲染文字为图片推送到电视 |
| 图片投射 | `cast.py show --image photo.jpg` | 直接推送图片到电视 |
| 视频投射 | `cast.py play video.mp4` | 推送视频文件到电视播放 |
| 停止 | `cast.py stop` | 停止电视当前播放 |

## 工作原理

```
Hanako 输出
    ↓
cast.py (Python)
    ↓
├─ SSDP 多播 (UDP 239.255.255.250:1900)  → 发现局域网 DLNA 设备
├─ HTTP GET device.xml                   → 获取控制 URL
└─ SOAP/AVTransport SetAVTransportURI     → 推送媒体 URL 到电视

同时启动本地 HTTP 服务器 (端口 8765)
    ↓
DLNA TV 主动拉取媒体内容
```

## 依赖

```bash
pip3 install Pillow
# 系统已有: ffmpeg, python3 内置库 (socket, http.client, xml.etree)
```

## 示例对话

**用户**: 把"明天 9 点开会"投射到电视

**Hanako**:
```bash
python3 ~/.hanako/skills/hanako-casting/cast.py discover
python3 ~/.hanako/skills/hanako-casting/cast.py show "明天 9 点开会" --title "日程提醒"
```

## 技术细节

- **发现协议**: SSDP M-SEARCH (Simple Service Discovery Protocol)
- **控制协议**: UPnP AVTransport via SOAP over HTTP
- **渲染**: Pillow 生成 1920×1080 JPEG 文字卡片
- **编码**: `TransferMode.DLNA.ORG: Interactive` 头，兼容大多数 DLNA 电视
- **零外部依赖**: 除 Pillow 外全部使用 Python 内置库，无 npm 无 brew
