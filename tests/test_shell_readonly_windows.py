"""Windows/PowerShell 上最常见的只读扫描命令，不该每条都弹审批。

背景：模型在 Windows 上干活几乎全用 Get-ChildItem / Select-String / Get-Content，
之前白名单只认 ls/grep/cat，导致一个任务里同一个前缀被问十几遍。
"""
from backend.tools.shell import needs_confirmation


def test_powershell_scan_commands_are_readonly():
    cmds = [
        'Get-ChildItem -Recurse -Include *.py -Path backend',
        'Get-ChildItem -Recurse -Include *.py -Path backend | Select-String -Pattern "shell\\s*=\\s*True"',
        'Get-ChildItem -Recurse -Include *.py -Path backend | Select-String -Pattern "shell" | ForEach-Object { "$($_.Path):$($_.LineNumber)" }',
        'Select-String -Path backend\\main.py -Pattern "app.mount"',
        'Get-Content package.json -Raw',
        'Test-Path src/views/ChatView.vue',
        '$files = Get-ChildItem -Recurse -Filter *.py; $files.Count',
        'grep -rn "TODO" src | head -20',
    ]
    for c in cmds:
        assert needs_confirmation(c) is False, c


def test_writes_and_destructive_still_need_confirmation():
    cmds = [
        'Remove-Item -Recurse -Force build',
        'Get-ChildItem > out.txt',
        'Set-Content -Path a.txt -Value hi',
        'npm install',
        'git push origin main',
        'python -c "import shutil; shutil.rmtree(\'x\')"',
    ]
    for c in cmds:
        assert needs_confirmation(c) is True, c
