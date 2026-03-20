# Hanako Casting

DLNA/UPnP 投射引擎 — 将文字、图片、视频推送到局域网内的任何 DLNA 电视。

## 效果

```
📺 投射到: 小米电视
🌐 媒体地址: http://192.168.31.104:8765/display
✅ 投射成功！
```

## 安装

```bash
pip3 install Pillow
```

## 快速开始

```bash
# 发现设备
python3 cast.py discover

# 文字投射（推荐）
python3 cast.py show "会议提醒：明天 9 点开始"

# 图片投射
python3 cast.py show --image screenshot.jpg

# 视频投射
python3 cast.py play video.mp4

# 停止
python3 cast.py stop
```

## 工作原理

```
Hanako → Python → SSDP 发现 → SOAP 推送 → DLNA TV
                   ↕
            内嵌 HTTP 服务器
```

## 支持的电视

- ✅ 小米 / Redmi / EA / ES 系列
- ✅ 华为 / 荣耀
- ✅ 三星 Smart TV
- ✅ TCL / 雷鸟 / 乐华
- ✅ 海信 / Hisense
- ✅ 索尼 / Panasonic
- ✅ OPPO / realme 智能电视

## 依赖

- Python 3.7+
- Pillow (`pip3 install Pillow`)
- ffmpeg（可选，视频投射）
- 网络：电视和电脑在同一局域网

## 许可证

MIT
