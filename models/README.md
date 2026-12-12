# 语音模型（不入库）

模型文件体积较大，不随仓库分发。在桌宠目录下运行 `..\dl-models.ps1`（或手动下载解压到本目录）即可，来源均为 sherpa-onnx 官方 GitHub Release：

| 用途 | 模型 | 下载 |
|---|---|---|
| 唤醒词检测（KWS） | sherpa-onnx-kws-zipformer-wenetspeech-3.3M-2024-01-01 | https://github.com/k2-fsa/sherpa-onnx/releases/download/kws-models/sherpa-onnx-kws-zipformer-wenetspeech-3.3M-2024-01-01.tar.bz2 |
| 流式语音转写（ASR，中文） | sherpa-onnx-streaming-zipformer-zh-14M-2023-02-23 | https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/sherpa-onnx-streaming-zipformer-zh-14M-2023-02-23.tar.bz2 |

解压后目录名保持原样放在本目录下，`pet_voice_engine.py` 按目录名引用。
`dl-models.ps1` 默认走本机代理 127.0.0.1:7898 下载；能直连 GitHub 时删掉脚本里的代理两行即可。
