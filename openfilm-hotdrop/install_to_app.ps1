<#
.SYNOPSIS
  一键将 G06 拍摄思路 Skill、助学/助老画布工作流与本机 FFmpeg 热装入《暖阳公益视频工坊-V1-Demo》目录。
.EXAMPLE
  powershell -ExecutionPolicy Bypass -File G06_拍摄思路MVP\openfilm_hotdrop\install_to_app.ps1 -AppDir "D:\暖阳公益视频工坊-V1-Demo"
#>
param(
  [Parameter(Mandatory=$true)]
  [string]$AppDir
)

$ErrorActionPreference = "Stop"
$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$AssetBase = $ScriptDir
if (-not (Test-Path (Join-Path $AssetBase "skills"))) {
  $NestedBase = Join-Path $ScriptDir "openfilm_hotdrop"
  if (Test-Path (Join-Path $NestedBase "skills")) {
    $AssetBase = $NestedBase
  } else {
    $SkillRefBase = Join-Path (Split-Path -Parent $ScriptDir) "references\openfilm_hotdrop"
    if (Test-Path (Join-Path $SkillRefBase "skills")) {
      $AssetBase = $SkillRefBase
    }
  }
}
$UserWs = Join-Path $AppDir "user-workspace"
$SkillsDst = Join-Path $UserWs "skills"
$WfDst = Join-Path $UserWs "workflows"
$BinDst = Join-Path $AppDir "resources\bin"

if (-not (Test-Path $UserWs)) {
  throw "找不到 $UserWs，请确认 -AppDir 指向解压后的《暖阳公益视频工坊-V1-Demo》根目录。"
}

New-Item -ItemType Directory -Force -Path $SkillsDst, $WfDst, $BinDst | Out-Null

Copy-Item -Path (Join-Path $AssetBase "skills\*.md") -Destination $SkillsDst -Force
Copy-Item -Path (Join-Path $AssetBase "workflows\*.json") -Destination $WfDst -Force
Write-Host "[OK] 已热装入 Skill 与助学/助老画布工作流到 $UserWs" -ForegroundColor Green

$SeedSkillsDst = Join-Path $AppDir "resources\workspace\skills"
$SeedWfDst = Join-Path $AppDir "resources\workspace\workflows"
if (Test-Path $SeedSkillsDst) {
  Copy-Item -Path (Join-Path $AssetBase "skills\*.md") -Destination $SeedSkillsDst -Force
  Write-Host "[OK] 已同步写入种子目录 $SeedSkillsDst" -ForegroundColor Green
}
if (Test-Path $SeedWfDst) {
  Copy-Item -Path (Join-Path $AssetBase "workflows\*.json") -Destination $SeedWfDst -Force
  Write-Host "[OK] 已同步写入种子目录 $SeedWfDst" -ForegroundColor Green
}

# 自动补齐本机 ffmpeg / ffprobe 到 resources\bin\（若软件已内置则保留原版，避免覆盖）
foreach ($bin in @("ffmpeg.exe", "ffprobe.exe")) {
  $dstBin = Join-Path $BinDst $bin
  if (Test-Path $dstBin) {
    Write-Host "[SKIP] 已内置 $bin，保留软件自带版本" -ForegroundColor DarkCyan
    continue
  }
  $cmd = Get-Command $bin -ErrorAction SilentlyContinue
  if ($cmd -and (Test-Path $cmd.Source)) {
    Copy-Item -Path $cmd.Source -Destination $dstBin -Force
    Write-Host "[OK] 已补齐 $bin -> $BinDst" -ForegroundColor Green
  } else {
    Write-Host "[WARN] 本机 PATH 未找到 $bin，跳过补齐。" -ForegroundColor Yellow
  }
}

Write-Host "`n完成！现在双击 $AppDir\暖阳公益视频工坊.exe，在顶部工作流下拉列表即可看到「G06 助学拍摄思路」与「G06 助老拍摄思路」，右侧 AI 助手已自动学会机构脱敏与拍摄规范。" -ForegroundColor Cyan
