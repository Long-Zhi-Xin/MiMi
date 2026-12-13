# MiMi 打包脚本：在 packaging/ 目录下运行（或任意位置直接执行本文件）
# 产出：dist/MiMi/（exe + _internal + assets + 使用说明.txt）和发布 zip
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

pyinstaller --noconfirm MiMi.spec
if ($LASTEXITCODE -ne 0) { throw "pyinstaller 失败" }

$out = Join-Path $PSScriptRoot "dist/MiMi"

# 素材外置：拷到 exe 同目录，用户可自行查看/替换。先清掉上一次拷的那份：素材库里删掉的片段
#（比如行数变少）靠覆盖拷贝是去不掉的，会一直留在包里
$assets_out = Join-Path $out "assets"
if (Test-Path $assets_out) { Remove-Item -Recurse -Force $assets_out }
Copy-Item -Recurse -Force (Join-Path $PSScriptRoot "../assets") $assets_out

@"
MiMi 桌面宠物 - 使用说明
1. 双击 MiMi.exe 启动，小猫会出现在屏幕上
2. 鼠标靠近小猫：它的头和眼睛会跟着你的鼠标转
3. 单击小猫：摸摸它，它会眯眼蹭你
4. 双击并按住拖动：把小猫拎到任意位置
5. 右下角托盘图标右键：暂停 / 调整大小 / 开机自启 / 退出
注意：请保持 assets 文件夹与 MiMi.exe 在同一目录。
"@ | Out-File -FilePath (Join-Path $out "使用说明.txt") -Encoding utf8

$zip = Join-Path $PSScriptRoot "dist/MiMi-桌面宠物-win64.zip"
if (Test-Path $zip) { Remove-Item $zip }
Compress-Archive -Path $out -DestinationPath $zip
Write-Host "完成: $out"
Write-Host "压缩包: $zip"
