# T11 第二个模型获取脚本（registry.ollama.ai 大 blob 拉取卡死时的兜底）
# 用法: powershell -ExecutionPolicy Bypass -File scripts/fetch_second_model.ps1
# 依赖: 本机已装 ollama（D:\ollama\ollama.exe）；hf-mirror.com 可达。
#
# 作用: 从 hf-mirror.com（HuggingFace 国内镜像）下载 unsloth/Qwen3-1.7B-Q4_K_M.gguf，
#       并 ollama create 注册为 qwen3:1.7b，作为 config m2 档的本地占位真实模型。
# 注意: 该模型是「local_unconfigured」——未在 models.json 注册，非 config 的 Qwen2.5-32B。

$ErrorActionPreference = "Stop"

$Ollama = if (Test-Path "D:\ollama\ollama.exe") { "D:\ollama\ollama.exe" } else { "ollama" }
$GgufUrl = "https://hf-mirror.com/unsloth/Qwen3-1.7B-GGUF/resolve/main/Qwen3-1.7B-Q4_K_M.gguf"
$DlDir = "D:\ollama\_downloads"
$Gguf = Join-Path $DlDir "Qwen3-1.7B-Q4_K_M.gguf"
$ModelName = "qwen3:1.7b"

New-Item -ItemType Directory -Force -Path $DlDir | Out-Null
if (-not (Test-Path $Gguf) -or (Get-Item $Gguf).Length -lt 1107409472) {
    Write-Host "downloading $GgufUrl ..."
    curl.exe -L --retry 5 --retry-delay 3 -C - -o $Gguf $GgufUrl
}
if ((Get-Item $Gguf).Length -lt 1107409472) { throw "GGUF download incomplete" }

$Modelfile = Join-Path $DlDir "_Modelfile_qwen3_17b"
@"
FROM $Gguf
TEMPLATE """{{- range .Messages }}<|im_start|>{{ .Role }}
{{ .Content }}<|im_end|>
{{- end }}<|im_start|>assistant
"""
PARAMETER temperature 0
PARAMETER num_ctx 2048
"@ | Set-Content -Path $Modelfile -Encoding utf8

& $Ollama create $ModelName -f $Modelfile
& $Ollama list
Write-Host "done: $ModelName registered"
