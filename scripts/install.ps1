param([switch]$WithTests)
$ErrorActionPreference = 'Stop'
$projectRoot = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
Set-Location -LiteralPath $projectRoot
if (-not (Test-Path -LiteralPath '.venv\Scripts\python.exe')) {
    & py -3.11 -m venv .venv
    if ($LASTEXITCODE -ne 0) { throw '请先安装 Python 3.11 和 Windows Python Launcher。' }
}
& .venv\Scripts\python.exe -c "import sys; assert sys.version_info[:2] == (3,11), sys.version"
if ($LASTEXITCODE -ne 0) { throw '项目虚拟环境必须使用 Python 3.11。' }
& .venv\Scripts\python.exe -m pip install -r requirements-lock.txt
if ($LASTEXITCODE -ne 0) { throw 'Python依赖安装失败。' }
if ($WithTests) {
    & .venv\Scripts\python.exe -m pip install -e '.[test]'
    if ($LASTEXITCODE -ne 0) { throw '测试依赖安装失败。' }
}
Push-Location frontend
try {
    & npm.cmd ci
    if ($LASTEXITCODE -ne 0) { throw '前端依赖安装失败。' }
    & npm.cmd run build
    if ($LASTEXITCODE -ne 0) { throw '前端构建失败。' }
} finally { Pop-Location }
Write-Host '安装完成。运行 python run_platform.py，然后打开 http://127.0.0.1:8768/'
