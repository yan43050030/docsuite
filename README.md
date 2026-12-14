# Sunny Pet（桌宠）

Windows 桌面宠物 + 唤醒词语音呼叫程序。桌宠常驻桌面，Sunny 在 n2 上工作时显示「工作中」动画、休息时显示待机动画；喊一声「Sunny / 桑尼」就能把 Sunny 叫来语音对话。

当前版本：**3.3（voice + layers）**

## 功能

- **分层实时动画**：形象拆成 base / blink / mouth1-3 / smile / surprise 等图层（`layers/`），呼吸、眨眼、说话口型、惊讶/微笑表情由程序实时合成，不是循环录像；另有 GIF 模式（工作中 / 待机两套预渲染动画）可回退。
- **在场感知**：Sunny 通过 SSH 连接 n2 时会刷新 `active.flag`（60 秒 TTL），桌宠据此切换工作/休息状态，也决定唤醒应答用哪一条。
- **唤醒应答双状态**：听到唤醒词后立即播放 Lily 女声应答——Sunny 在场时播 `voice/wake-ack.mp3`，不在场时播 `voice/wake-ack-away.mp3`，请求会被标记为排队（queued），Sunny 上线后处理。
- **连续对话**：回答播完后进入 180 秒会话窗口，窗口内直接开口就能继续说，不用再喊唤醒词；每轮对话刷新计时。
- **本地转写 + 云端备用**：唤醒前音频只在本地处理、不落盘不上传；唤醒后本地流式 ASR（sherpa-onnx）转写，原始 wav 随请求一并投递到 `D:\sunny\voice-inbox\`，本地转写失败时以云端转写为准。Sunny 的回答以 mp3 形式回到同一收件箱，桌宠轮询到后自动播放。
- **小互动**：点击戳一戳有 Lily 语音回应；右键菜单可调大小（240/320/420）、关闭；位置和大小记在 `pet-config.json`。

## 安装

1. 把整个目录放到 `D:\sunny\pet\`（语音引擎的收件箱路径按此写死）。
2. 准备 Python 3.14（`C:\Python314\pythonw.exe`），依赖装到本目录 `libs\`（见下）。
3. 下载语音模型：运行 `dl-models.ps1`（见 `models/README.md`）。
4. 双击 **`install-pet.vbs`**：静默安装，把启动器复制进开机自启文件夹并立即启动桌宠，全程无黑窗。

日常启动走 `run-pet.vbs`（用 pythonw 静默运行 `sunny-pet.py`）。

## 目录结构

```
sunny-pet.py          桌宠主程序（tkinter，分层动画/状态/互动）
pet_voice_engine.py   语音引擎（唤醒词 KWS、录音、转写、投递、回播状态机）
install-pet.vbs       安装器（自启 + 立即启动）
run-pet.vbs           静默启动器
install-pet.bat       旧版安装入口（转发到 vbs）
pet-config.json       配置示例（窗口位置、大小、voice 开关）
keywords.txt          唤醒词表（桑尼 / Sunny 的拼音与音素写法）
dl-models.ps1         模型下载脚本
build-pet-gifs.py     由帧图合成 GIF 动画的工具
probe-devices.py      麦克风设备探测小工具
pet_voice_test.py / pet_voice_test_gate.py   语音链路自检脚本
layers/               分层形象素材（manifest.json + 各表情 webp）
voice/                Lily 应答音频（come/leave/poke1/poke2/wake-ack/wake-ack-away）
models/               sherpa-onnx 模型（不入库，见 models/README.md）
libs/                 随附 Python 依赖（不入库，见下）
frames/               GIF 模式帧图（本地素材，未入库）
```

## 依赖

- Python 3.14（Windows），依赖包放在 `libs\`（程序启动时自动加入 `sys.path`）：`sherpa-onnx`、`sounddevice`、`numpy`、`Pillow`（含各自的传递依赖）。
- 语音模型（KWS 唤醒 + 流式 ASR）不随仓库分发，按 `models/README.md` 下载。
- `voice\` 里的应答音频是预生成的 Lily 语音 mp3；`layers\` 与 `frames\` 是形象素材。这些二进制素材未包含在本次代码快照中，本机 `D:\sunny\pet\` 里是完整的一份。

## 隐私说明

唤醒词监听全程本地运行：未唤醒时音频不录制、不落盘、不出本机。只有唤醒后你说的话会被录音并投递给 Sunny 处理。
