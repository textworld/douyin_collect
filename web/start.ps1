# PowerShell 启动器（Windows 推荐）
# 用法：
#   .\start.ps1                 前台运行
#   .\start.ps1 -Background     后台运行
#   .\start.ps1 -Stop           停止
#   .\start.ps1 -Status         查看状态
#   .\start.ps1 -Dev            开发模式

param(
    [switch]$Background = $false,
    [switch]$Stop = $false,
    [switch]$Status = $false,
    [switch]$Dev = $false
)

$ErrorActionPreference = 'Stop'
$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path

# 让 PowerShell 输出 ANSI 颜色
$Host.UI.RawUI.WindowTitle = "douyin-collect"

if ($Stop) {
    & python $ScriptDir\run.py stop
} elseif ($Status) {
    & python $ScriptDir\run.py status
} elseif ($Dev) {
    & python $ScriptDir\run.py dev
} elseif ($Background) {
    & python $ScriptDir\run.py start --bg
} else {
    & python $ScriptDir\run.py start
}