$ErrorActionPreference='Stop'
$projectRoot=(Resolve-Path (Join-Path $PSScriptRoot '..')).Path
Set-Location -LiteralPath $projectRoot
if(-not (Test-Path '.venv\Scripts\python.exe')){
    $localPython=Get-ChildItem -LiteralPath '.runtime' -Filter python.exe -Recurse -ErrorAction SilentlyContinue | Where-Object {$_.FullName -match '3.11'} | Select-Object -First 1
    if($localPython){& $localPython.FullName -m venv .venv}
    else{
        # Bootstrap requires an existing Python, but never installs into its global environment.
        & py -3 -m venv .bootstrap
        if($LASTEXITCODE -ne 0){throw '需要已有Python3，或手动提供项目.runtime内Python3.11'}
        & .bootstrap\Scripts\python.exe -m pip install uv==0.9.7
        & .bootstrap\Scripts\uv.exe python install 3.11.14 --install-dir .runtime --no-bin --no-registry --cache-dir .cache\uv --native-tls
        if($LASTEXITCODE -ne 0){throw '项目内Python3.11下载安装失败'}
        $localPython=Get-ChildItem -LiteralPath '.runtime' -Filter python.exe -Recurse | Select-Object -First 1
        & $localPython.FullName -m venv .venv
    }
}
& .venv\Scripts\python.exe -c "import sys; assert sys.version_info[:2]==(3,11), sys.version"
if($LASTEXITCODE -ne 0){throw '项目虚拟环境必须为Python3.11'}
if(Test-Path requirements-lock.txt){& .venv\Scripts\python.exe -m pip install -r requirements-lock.txt}else{& .venv\Scripts\python.exe -m pip install -e '.[test]'}
if($LASTEXITCODE -ne 0){throw '依赖安装失败；需联网或另行准备轮子缓存'}
Push-Location ui
try{& npm.cmd ci;if($LASTEXITCODE -ne 0){throw '前端安装失败'};& npm.cmd run build;if($LASTEXITCODE -ne 0){throw '前端构建失败'}}finally{Pop-Location}
Write-Host '安装及前端构建完成。日常启动不需要联网。'
