$ErrorActionPreference = "Continue"
New-Item -ItemType Directory -Force D:\sunny\pet\models | Out-Null
$env:http_proxy = "http://127.0.0.1:7898"
$env:https_proxy = "http://127.0.0.1:7898"
cd D:\sunny\pet\models
if (-not (Test-Path kws.tar.bz2)) {
  curl.exe -L -o kws.tar.bz2 "https://github.com/k2-fsa/sherpa-onnx/releases/download/kws-models/sherpa-onnx-kws-zipformer-wenetspeech-3.3M-2024-01-01.tar.bz2"
}
Write-Output "KWS_DL_DONE"
if (-not (Test-Path asr.tar.bz2)) {
  curl.exe -L -o asr.tar.bz2 "https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/sherpa-onnx-streaming-zipformer-zh-14M-2023-02-23.tar.bz2"
}
Write-Output "ASR_DL_DONE"
tar.exe -xf kws.tar.bz2
Write-Output "KWS_EXTRACT_DONE"
tar.exe -xf asr.tar.bz2
Write-Output "ASR_EXTRACT_DONE"
Get-ChildItem D:\sunny\pet\models | Select-Object Name, Length | Format-Table -AutoSize | Out-String -Width 200
