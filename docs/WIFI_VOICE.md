# ESP32 Wi-Fi 实时中文转录

板子连接 2.4 GHz Wi-Fi 并同步时间后自动开始采音，无需按 BOOT。看到聆听表情后直接说话。Windows 服务窗口在讲话时打印 `[临时]` 中文，停顿后打印 `[最终]` 中文。单次网络会话最多 120 秒，结束或断线后板子自动重连。停止演示时关闭板子电源或退出 Windows 语音服务。

独立说「小米同学」会显示中文结果。若最终结果匹配现有指令，例如「小米同学，开心一点」，会短暂停止采音、切换表情并播放板载「好的」，随后恢复转录。临时结果只显示。音频以 20 毫秒一帧发送，程序不保存音频和文字文件。启用该 Wi-Fi profile 后，在线时的环境声音也会经 Cloudflare 转发，识别由 Windows 上的本地模型执行。

## Windows 网关

切换到 `feat/h4-wifi-streaming-asr` 后，在仓库根目录分别运行：

```bat
"D:\NOMI-ASR-debug\pc\.venv\Scripts\python.exe" -m pip install "websockets>=14,<17"
"D:\NOMI-ASR-debug\pc\.venv\Scripts\python.exe" backend\scripts\run_local_voice.py "D:\NOMI-ASR-debug\pc"
```

复用原 USB 版的中文模型和已装好的 FastAPI、Uvicorn 和 HTTPX。首次配置这些依赖时也需安装 `fastapi>=0.115,<1`、`uvicorn>=0.34,<1`、`httpx>=0.28,<1`。输入板上配置的设备令牌，无需识别服务的 API Key。看到「Wi-Fi 实时中文转录，等待设备开始」后，保持这个窗口开启。使用普通 Windows CMD 时，可提前运行 `chcp 65001`。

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

在 **Desktop-NOMI H2 local audio** 菜单核对 2.4 GHz Wi-Fi 的 SSID、密码、完整 HTTPS URL 和设备令牌。URL 以 `/device/voice` 结尾，不加尾部斜杠。按 **S** 保存、**Q** 退出。配置保存在 Git 忽略的 `firmware/sdkconfig.wifi.local` 中。构建产物也包含这些配置，请保存在本机。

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

1. 网关和隧道保持运行，板子上电后等待自动连接。看到聆听表情或 `STREAM_READY` 后开始说话。
2. 说一句普通中文，再停顿。观察 Windows 网关窗口是否**在按停止前**显示临时与最终结果。连续说两句，确认每次停顿都能断句。
3. 说「小米同学，开心一点」，核对最终文字、表情和「好的」。回复后直接再说一句，确认自动恢复。退出 Windows 服务并重新启动，确认断线后能自动恢复。
4. 用独立电源给板子供电，拔掉 USB 数据线后重复前两步。
5. `Wi-Fi or clock not ready` 表示需要检查 2.4 GHz 网络与 NTP；WebSocket 握手 403 时检查令牌及新版网关是否运行；超时检查隧道地址和服务窗口。

原 `POST /device/voice` 路由继续供旧版四秒固件使用。恢复旧版时，使用旧分支重新构建并按其 `flash_args` 写入。
