#!/usr/bin/env node
/**
 * Hanako → OpenClaw Gateway Bridge
 * 
 * 连接 OpenClaw Gateway，提供 TTS 和 Canvas 投射能力。
 * 用法:
 *   node gateway-bridge.js speak "Hello, TV!"
 *   node gateway-bridge.js show --html "<h1>Hello TV</h1>"
 *   node gateway-bridge.js mirror   # 触发屏幕镜像提示
 *   node gateway-bridge.js status
 */

import { readFileSync } from "node:fs";
import { join, dirname } from "node:path";
import { fileURLToPath } from "node:url";
import { spawn } from "node:child_process";

const __dirname = dirname(fileURLToPath(import.meta.url));
const WS_PATH = "/opt/homebrew/lib/node_modules/openclaw/node_modules/ws";

// ─── 配置 ───────────────────────────────────────────────
const GATEWAY_URL = "ws://127.0.0.1:18789";
const IDENTITY_DIR = join(process.env.HOME || "/Users/max-mac", ".openclaw/identity");

function loadDeviceIdentity() {
  const auth = JSON.parse(readFileSync(join(IDENTITY_DIR, "device-auth.json"), "utf-8"));
  const token = auth.tokens?.operator?.token;
  if (!token) throw new Error("No operator token found in device-auth.json");
  return token;
}

function loadDeviceInfo() {
  return JSON.parse(readFileSync(join(IDENTITY_DIR, "device.json"), "utf-8"));
}

// ─── WebSocket 客户端 ───────────────────────────────────
class GatewayClient {
  constructor(url, token, deviceInfo) {
    this.url = url;
    this.token = token;
    this.deviceInfo = deviceInfo;
    this.ws = null;
    this.pending = new Map();
    this.idCounter = 1;
    this.connected = false;
    this.nonce = null;
  }

  async connect() {
    const { WebSocket } = await import(WS_PATH).catch(() => {
      // fallback: 尝试从 openclaw 包加载
      const openclawWs = "/opt/homebrew/lib/node_modules/openclaw/node_modules/ws/index.js";
      return import(openclawWs);
    });

    return new Promise((resolve, reject) => {
      this.ws = new WebSocket(this.url, {
        headers: { Origin: "http://127.0.0.1:18789" }
      });

      this.ws.on("open", () => {
        // 等待 challenge
      });

      this.ws.on("message", (data) => {
        const msg = JSON.parse(data.toString());
        this._handleMessage(msg);
      });

      this.ws.on("error", (err) => {
        if (!this.connected) reject(err);
      });

      // 等待连接 + 握手完成
      const handshakeDone = () => {
        if (this.connected) resolve();
      };
      this._onConnect = handshakeDone;
    });
  }

  _handleMessage(msg) {
    if (msg.type === "event" && msg.event === "connect.challenge") {
      // 收到 challenge，立即发送 connect 帧
      const nonce = msg.payload.nonce;
      this._sendConnect(nonce);
      return;
    }

    if (msg.type === "res" && msg.id) {
      const pending = this.pending.get(msg.id);
      if (pending) {
        this.pending.delete(msg.id);
        if (msg.ok === false) {
          pending.reject(new Error(msg.error?.message || "Gateway error"));
        } else {
          pending.resolve(msg.result);
        }
      }
      return;
    }

    // 连接成功事件
    if (msg.type === "event" && msg.event === "connected" && this._onConnect) {
      this.connected = true;
      this._onConnect();
    }
  }

  _sendConnect(serverNonce) {
    const payload = {
      type: "req",
      id: this.idCounter++,
      method: "connect",
      params: {
        client: {
          id: this.deviceInfo.deviceId,
          displayName: "Hanako Casting Bridge",
          platform: "macos",
          deviceFamily: "mac",
          mode: "cli"
        },
        role: "operator",
        scopes: ["operator.admin", "operator.approvals", "operator.pairing", "operator.read", "operator.write"],
        token: this.token,
        nonce: serverNonce
      }
    };
    this.ws.send(JSON.stringify(payload));
  }

  _send(method, params = {}) {
    return new Promise((resolve, reject) => {
      const id = this.idCounter++;
      this.pending.set(id, { resolve, reject });
      this.ws.send(JSON.stringify({ type: "req", id, method, params }));

      // 5s 超时
      setTimeout(() => {
        if (this.pending.has(id)) {
          this.pending.delete(id);
          reject(new Error(`Gateway call timeout: ${method}`));
        }
      }, 5000);
    });
  }

  async call(method, params = {}) {
    if (!this.connected) throw new Error("Not connected");
    return this._send(method, params);
  }

  async tts(text, voice = "zh-CN-XiaoxiaoNeural") {
    const result = await this.call("tts.convert", {
      text,
      voice,
      outputFormat: "mp3"
    });
    return result.audioPath;
  }

  async getStatus() {
    return this.call("tts.status");
  }

  async health() {
    return this.call("health");
  }

  async systemEvent(text) {
    return this.call("system-event", { text });
  }

  close() {
    if (this.ws) {
      this.ws.close();
      this.ws = null;
    }
  }
}

// ─── CLI 入口 ───────────────────────────────────────────
const args = process.argv.slice(2);
const command = args[0];

async function main() {
  let client;
  try {
    const token = loadDeviceIdentity();
    const deviceInfo = loadDeviceInfo();

    client = new GatewayClient(GATEWAY_URL, token, deviceInfo);
    await client.connect();
    console.log("✅ Connected to OpenClaw Gateway");

    switch (command) {
      case "speak": {
        const text = args.slice(1).join(" ") || "Hello from Hanako";
        console.log(`🔊 Generating TTS: "${text}"`);
        const audioPath = await client.tts(text);
        console.log(`📁 Audio: ${audioPath}`);
        console.log(`▶ Playing...`);
        spawn("afplay", [audioPath], { stdio: "inherit", detached: true });
        break;
      }

      case "status": {
        const health = await client.health();
        const tts = await client.getStatus();
        console.log(JSON.stringify({ health, tts }, null, 2));
        break;
      }

      case "event": {
        const text = args.slice(1).join(" ") || "Hanako is here";
        await client.systemEvent(text);
        console.log(`✅ Event sent: "${text}"`);
        break;
      }

      case "mirror": {
        console.log("📺 屏幕镜像提示:");
        console.log("   方式1: macOS 菜单栏 → 控制中心 → 屏幕镜像 → 选择 Apple TV");
        console.log("   方式2: 使用 Raycast/Alfred 搜索 'Screen Mirroring' 快速触发");
        console.log("   方式3: 浏览器打开 Canvas: http://127.0.0.1:18789/__openclaw__/canvas/");
        console.log("\n💡 Hanako 已在 Canvas 准备好内容，请在电视上使用屏幕镜像");
        break;
      }

      default:
        console.log("Usage:");
        console.log("  node gateway-bridge.js speak <text>   # 文字转语音并播放");
        console.log("  node gateway-bridge.js status          # 查看 Gateway 状态");
        console.log("  node gateway-bridge.js event <text>    # 发送系统事件");
        console.log("  node gateway-bridge.js mirror          # 显示屏幕镜像提示");
    }
  } catch (err) {
    console.error(`❌ Error: ${err.message}`);
    if (err.message.includes("ECONNREFUSED")) {
      console.error("   Gateway 未运行。启动: openclaw gateway run");
    }
    process.exit(1);
  } finally {
    if (client) client.close();
  }
}

main();
