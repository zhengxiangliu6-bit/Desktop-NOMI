# ESP32 Wi-Fi 实时中文转录

板子上电连网后自动把麦克风音频发到 Windows，Windows 在说话时打印 `[临时]` 中文，停顿后打印 `[最终]`。默认只转录。Windows 启动时加 `--commands` 可启用唤醒与表情指令。此前已烧录自动联网的 WebSocket 固件时，只需更新并重启 Windows 服务。

音频可经局域网直连或 Cloudflare 转发，识别在 Windows 本地完成。程序不保存音频或文字文件。单次网络会话最多 120 秒，到期或断线后板子自动重连。停止演示可关闭板子电源或 Windows 网关。

## 局域网直连

板子和电脑在可信局域网内、可互相访问时，可以直接连接电脑。以下示例假设电脑是 `192.168.0.101`：

```bat
"D:\NOMI-ASR-debug\pc\.venv\Scripts\python.exe" backend\scripts\run_local_voice.py "D:\NOMI-ASR-debug\pc" --lan-ip 192.168.0.101
```

固件菜单的 **Voice gateway URL including /device/voice** 填 `http://192.168.0.101:8788/device/voice`，随后重新编译烧录。板子会自动使用 WebSocket、跳过公网时间同步。保留一致的设备令牌。该模式的音频和令牌在局域网上明文传输，仅用于可信局域网。如果 Windows 防火墙阻断连接，只允许板子 IP 访问 TCP 8788，无需配置端口转发。使用 Cloudflare 时，恢复 HTTPS 地址并去掉启动命令的 `--lan-ip` 参数。

## 启用表情指令

在已跑通局域网转录的电脑上，重启网关时在命令末尾加 `--commands`。现有固件已支持相关消息，无需重刷。先说「小米同学」，看到聆听表情后在 20 秒内说「开心一点」「难过一点」或「眨一下眼」。Windows 始终显示临时和最终转录，只有最终文字匹配词表才发送动作。执行后板子播放固定回应并回到待机，下次指令重新唤醒。终端「指令已发送」表示网关发送了动作，实际执行以板子表情为准。要回到纯转录，重启网关时去掉该参数。

## 30 个表情与 AI 终端回复

先用本分支构建并烧录 Wi-Fi 固件。30 组表情及中文短语见 [表情目录](../shared/expressions.json)，也可发送串口 `demo` 预览。启用 `--commands` 时，唤醒后命中明确指令会在本地执行并播放「好的」。新增示例：「兴奋一下」「害羞一下」「大哭一下」「打个哈欠」。

启用 AI 时，Windows 的既有 ASR 虚拟环境需要 `pydantic-settings>=2.7,<3`。使用仓库根目录的 `.env`（Git 忽略）填写以下三项，Base URL 使用供应商提供的 OpenAI 兼容 API 根地址：

```dotenv
NOMI_LLM_BASE_URL=https://你的供应商域名/v1
NOMI_LLM_MODEL=供应商的模型名
NOMI_LLM_API_KEY=你的模型密钥
```

然后以局域网模式启动。在自己的电脑上使用真实令牌和密钥：

```bat
"D:\NOMI-ASR-debug\pc\.venv\Scripts\python.exe" backend\scripts\run_local_voice.py "D:\NOMI-ASR-debug\pc" --lan-ip 192.168.0.101 --commands --ai
```

说「小米同学」，看到聆听表情后说「我今天有点累」。终端先显示识别文字，再显示 `[AI 回复]`。AI 可以选一个白名单表情，板子安静显示。音频仍由 Windows 本地识别，只有唤醒后的非指令最终文字会提交到模型 API。同一会话最多一个请求在途，且不会自动重试。API 费用按供应商规则。去掉 `--ai` 即可使用局域网指令模式。

## Windows 网关

切换到 `feat/h5-expression-ai` 后，在仓库根目录分别运行：

```bat
"D:\NOMI-ASR-debug\pc\.venv\Scripts\python.exe" -m pip install "websockets>=14,<17"
"D:\NOMI-ASR-debug\pc\.venv\Scripts\python.exe" backend\scripts\run_local_voice.py "D:\NOMI-ASR-debug\pc"
```

复用原 USB 版的中文模型和已装好的 FastAPI、Uvicorn 和 HTTPX。首次配置这些依赖时也需安装 `fastapi>=0.115,<1`、`uvicorn>=0.34,<1`、`httpx>=0.28,<1`。输入板上配置的设备令牌，无需识别服务的 API Key。看到「Wi-Fi 纯转录。板子联网后直接说话。」后，保持这个窗口开启。使用普通 Windows CMD 时，可提前运行 `chcp 65001`。

若 Cloudflare 已在转发当前地址，保持原窗口开启即可。否则另开一个能运行 Cloudflare 的 CMD：

```bat
cloudflared tunnel --url http://127.0.0.1:8788
```

固件菜单仍填写 `https://你的域名/device/voice`。固件自动连接同域名的 `wss://你的域名/device/voice/stream`。临时隧道地址改变时，要更新固件配置并重刷。出门展示时，板子需要能访问配置的 Wi-Fi，Windows 服务与隧道需要继续运行。

## 构建和烧录

在 **ESP-IDF 5.5.4** 窗口逐行执行：

```bat
cd /d D:\codex\Desktop-NOMI
python firmware\scripts\build.py --profile wifi --menuconfig
```

在 **Desktop-NOMI H2 local audio** 菜单核对 2.4 GHz Wi-Fi 的 SSID、密码、完整网关 URL 和设备令牌。URL 以 `/device/voice` 结尾，不加尾部斜杠。按 **S** 保存、**Q** 退出。配置保存在 Git 忽略的 `firmware/sdkconfig.wifi.local` 中。构建产物也包含这些配置，请保存在本机。

使用已有私有回复素材：

```bat
python firmware\scripts\build.py --profile wifi --reply-assets "D:\codex\NOMI-private-reply"
```

看到 `Validated wifi:` 后，关闭所有占用 COM3 的串口监视器，逐行执行：

```bat
cd /d D:\codex\Desktop-NOMI\firmware\build-wifi
python -m esptool --chip esp32s3 --port COM3 --baud 460800 write_flash "@flash_args"
```

查板子日志时，可另开 Miniterm：

```bat
"D:\NOMI-ASR-debug\pc\.venv\Scripts\python.exe" -m serial.tools.miniterm COM3 115200 --eol CRLF
```

## 实体验收

1. 网关和隧道保持运行，板子开机后等待自动连接。串口可看到 `STREAM_READY`。电脑显示「已收到板载麦克风首帧」后，确认采音数据到达。断开时电脑会报告本次收到的帧数和原因。
2. 直接说两句普通中文，确认电脑边说边显示临时结果、停顿后显示最终结果。
3. 说「小米同学，开心一点」，确认只是打印文字，随后继续说话仍能转录。
4. 用独立电源给板子供电，拔掉 USB 数据线后重复以上步骤。
5. `Wi-Fi or clock not ready` 表示需要检查 2.4 GHz 网络与 NTP；WebSocket 握手 403 时检查令牌及新版网关是否运行；超时检查隧道地址和服务窗口。

原 `POST /device/voice` 路由继续供旧版四秒固件使用。恢复旧版时，使用旧分支重新构建并按其 `flash_args` 写入。
