# CosyVoice WebSocket

CosyVoice WebSocket 是一个基于 FunAudioLLM CosyVoice 的实时流式语音合成服务扩展。它提供 WebSocket 服务端、Python 客户端和浏览器测试页面，支持 SFT、zero-shot、cross-lingual、instruct 以及 8kHz 电话系统输出模式。

本仓库只包含 WebSocket 扩展代码，不包含 CosyVoice 本体、模型权重、生成音频、运行日志或本地配置。

## 功能特性

- 实时流式传输音频片段，降低首包延迟。
- 一个 WebSocket 连接可处理多个合成会话。
- 支持 SFT、zero-shot、跨语种、指令控制等 CosyVoice 合成模式。
- 支持标准 24kHz PCM 输出，也支持 8kHz μ-law/A-law 电话系统兼容输出。
- 提供 Python 命令行客户端和浏览器测试页面。
- 支持并发连接上限、等待队列、心跳、连接超时和优雅关闭。

## 项目结构

```text
cosyvoice-websocket/
|-- core/                  # 连接、音频、电话模式转换等核心逻辑
|-- handlers/              # 各合成模式的请求处理器
|-- utils/                 # 日志工具
|-- client.py              # Python WebSocket 客户端
|-- server.py              # WebSocket 服务端
|-- web_client.html        # 浏览器测试页面
|-- start.bat              # Windows 启动脚本
|-- start.sh               # Linux/macOS 启动脚本
|-- requirements.txt       # WebSocket 扩展运行依赖
|-- requirements-audio.txt # 可选实时播放依赖
`-- requirements-dev.txt   # 可选开发依赖
```

## 安装方式

### 方式一：作为 CosyVoice runtime 扩展

```bash
git clone --recursive https://github.com/FunAudioLLM/CosyVoice.git
cd CosyVoice

git clone https://github.com/Allencc5658/CosyVoice-WebSocket.git runtime/python/websocket
```

如果 `runtime/python/websocket` 已经存在，请先备份或删除旧目录，再 clone 本仓库。

### 方式二：独立 clone 后指向 CosyVoice

```bash
git clone --recursive https://github.com/FunAudioLLM/CosyVoice.git
git clone https://github.com/Allencc5658/CosyVoice-WebSocket.git cosyvoice-websocket

# Windows PowerShell
$env:COSYVOICE_ROOT="C:\path\to\CosyVoice"

# Linux/macOS
export COSYVOICE_ROOT=/path/to/CosyVoice
```

`COSYVOICE_ROOT` 指向 CosyVoice 项目根目录。未设置时，服务端默认按 `runtime/python/websocket` 的相对位置向上三级推断 CosyVoice 根目录。

## 环境准备

先按照 CosyVoice 官方文档安装基础环境。一个常见流程如下：

```bash
cd CosyVoice
conda create -n cosyvoice -y python=3.10
conda activate cosyvoice
conda install -y -c conda-forge pynini==2.1.5
pip install -r requirements.txt
```

然后安装 WebSocket 扩展依赖：

```bash
pip install -r runtime/python/websocket/requirements.txt
```

独立 clone 方式下，把路径换成你的扩展目录：

```bash
pip install -r cosyvoice-websocket/requirements.txt
```

如果需要 `client.py --realtime_play` 实时播放音频，再安装可选音频依赖：

```bash
pip install -r requirements-audio.txt
```

## 下载模型

模型权重不随仓库提交。可以在 CosyVoice 根目录下载 CosyVoice2-0.5B：

```bash
python -c "from modelscope import snapshot_download; snapshot_download('iic/CosyVoice2-0.5B', local_dir='pretrained_models/CosyVoice2-0.5B')"
```

Windows 也可以使用脚本：

```bat
runtime\python\websocket\start.bat --download-model
```

## 启动服务

在 CosyVoice 根目录中启动：

```bash
python runtime/python/websocket/server.py \
  --host 0.0.0.0 \
  --port 8765 \
  --model_dir pretrained_models/CosyVoice2-0.5B \
  --max_connections 20
```

Windows：

```bat
runtime\python\websocket\start.bat --host 0.0.0.0 --port 8765
```

Linux/macOS：

```bash
chmod +x runtime/python/websocket/start.sh
runtime/python/websocket/start.sh start
```

电话模式：

```bash
python runtime/python/websocket/server.py \
  --host 0.0.0.0 \
  --port 8765 \
  --model_dir pretrained_models/CosyVoice2-0.5B \
  --telephony-mode \
  --telephony-codec ulaw
```

本地测试建议绑定 `127.0.0.1`。如果要暴露到公网，请在前面加认证、TLS 和反向代理限流。

## 环境变量

命令行参数优先级高于环境变量。

| 环境变量 | 默认值 | 说明 |
| --- | --- | --- |
| `COSYVOICE_ROOT` | 向上三级推断 | CosyVoice 项目根目录 |
| `COSYVOICE_WS_HOST` | `0.0.0.0` | 服务监听地址 |
| `COSYVOICE_WS_PORT` | `8765` | 服务监听端口 |
| `COSYVOICE_WS_MODEL_DIR` | `pretrained_models/CosyVoice2-0.5B` | 模型目录，可为绝对路径或相对 CosyVoice 根目录 |
| `COSYVOICE_WS_MAX_CONNECTIONS` | `10` | 最大活跃连接数 |
| `COSYVOICE_WS_MAX_QUEUE_SIZE` | `20` | 最大等待队列长度 |
| `COSYVOICE_WS_TELEPHONY_MODE` | `false` | 是否启用电话模式 |
| `COSYVOICE_WS_TELEPHONY_CODEC` | `ulaw` | 电话编码，支持 `ulaw` / `alaw` |
| `COSYVOICE_WS_TELEPHONY_SAMPLE_RATE` | `8000` | 电话模式采样率 |
| `COSYVOICE_WS_USE_NATIVE_TELEPHONY` | `true` | 是否使用优化的原生电话转换路径 |

## Python 客户端

SFT 模式：

```bash
python runtime/python/websocket/client.py \
  --uri ws://localhost:8765 \
  --mode sft \
  --tts_text "你好，我是 CosyVoice WebSocket 语音合成服务。" \
  --spk_id "中文女" \
  --output output.wav
```

Zero-shot 模式：

```bash
python runtime/python/websocket/client.py \
  --uri ws://localhost:8765 \
  --mode zero_shot \
  --tts_text "这是一段测试文本。" \
  --prompt_text "希望你以后能够做的比我还好呦。" \
  --prompt_audio asset/zero_shot_prompt.wav \
  --output output_zero_shot.wav
```

电话模式服务端启动后，客户端仍可使用 `client.py` 接收输出。输出文件名以 `_ulaw.wav` 或 `_alaw.wav` 结尾时，客户端会按对应电话编码格式保存。

## 浏览器测试页面

```bash
cd runtime/python/websocket
python -m http.server 8080
```

打开 `http://127.0.0.1:8080/web_client.html`，将服务地址设为 `ws://localhost:8765`。

## WebSocket 消息格式

连接建立后，服务端会发送：

```json
{
  "type": "connection_established",
  "connection_id": "uuid",
  "supported_modes": ["zero_shot", "sft", "cross_lingual", "instruct"],
  "available_speakers": ["中文女", "中文男"],
  "timestamp": 1703123456.789
}
```

SFT 请求示例：

```json
{
  "type": "sft",
  "session_id": "demo-session",
  "tts_text": "你好，这是一次 WebSocket 流式合成测试。",
  "spk_id": "中文女",
  "stream": true,
  "speed": 1.0
}
```

服务端会返回 `status`、`audio_chunk`、`complete` 或 `error` 等消息。`audio_chunk.audio_data` 为 Base64 编码的音频片段。

## 开源说明

- 本项目采用 Apache License 2.0，详见 `LICENSE`。
- 本仓库不包含 CosyVoice 本体、模型权重、生成音频、日志或本地 `.env`。
- 第三方组件、上游项目和模型条款请见 `THIRD_PARTY_NOTICES.md`。
- 该服务默认没有鉴权；生产环境请通过网关、反向代理或业务层添加访问控制。
