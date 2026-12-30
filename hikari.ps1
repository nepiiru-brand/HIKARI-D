<#
.SYNOPSIS
    HIKARI-D ランチャー（Windows PowerShell 5.1 / PowerShell 7 対応）

.DESCRIPTION
    TUI の起動、REST + MCP サーバーの起動、stdio MCP、CLI 検索、スキル書き出し、セットアップを
    1 つのスクリプトから行います。.venv\Scripts\hikari.exe を直接呼び出すので高速です。
    .venv が無い初回は uv sync を自動実行します。

.PARAMETER Mode
    tui（既定） / serve / mcp / search / sources / skill / doctor / setup

.PARAMETER Port
    serve モードで listen するポート（1-65535）。この起動だけの上書きで config.json には保存しません。

.PARAMETER BindHost
    serve モードで listen するホスト（既定は config.json の server.host = 127.0.0.1）。

.PARAMETER HikariHome
    プロジェクトホーム（config.json / data/ の場所）。省略時はこのスクリプトのあるフォルダ。
    エイリアス: -Home

.PARAMETER Query
    search モードの検索クエリ（必須）。

.PARAMETER Sources
    search モードで検索するソースID（カンマ区切り。例: manual:glossary,wikipedia-ja）。

.PARAMETER Limit
    search モードの最大件数（1-50）。

.PARAMETER IncludeContent
    search モードで手動アイテムの全文を content に含める。

.PARAMETER Json
    search / sources モードの出力を JSON にする。

.PARAMETER InstallSkillTo
    skill モードで SKILL.md を <DIR>\hikari-info\SKILL.md に書き出す（例: .opencode/skills）。

.PARAMETER Pause
    終了前に Enter キー入力を待つ（ダブルクリック相当の確認用）。

.EXAMPLE
    .\hikari.ps1
    TUI を起動し、同じプロセスで REST + MCP サーバーも起動します（既定）。

.EXAMPLE
    .\hikari.ps1 -Mode serve -Port 9000
    TUI なしで REST API + MCP をポート 9000 で起動します。

.EXAMPLE
    .\hikari.ps1 -Mode search -Query "MCP" -Sources "manual:glossary,wikipedia-ja" -Limit 5

.EXAMPLE
    .\hikari.ps1 -Mode skill -InstallSkillTo .opencode/skills

.EXAMPLE
    .\hikari.ps1 -Mode setup
    依存関係（テスト含む）を uv sync --extra dev で入れて doctor を実行します。
#>
[CmdletBinding()]
param(
    [ValidateSet('tui', 'serve', 'mcp', 'search', 'sources', 'skill', 'doctor', 'setup')]
    [string]$Mode = 'tui',

    [ValidateRange(1, 65535)]
    [int]$Port,

    [string]$BindHost,

    [Alias('Home')]
    [string]$HikariHome,

    [string]$Query,

    [string]$Sources,

    [ValidateRange(1, 50)]
    [int]$Limit,

    [switch]$IncludeContent,

    [switch]$Json,

    [string]$InstallSkillTo,

    [switch]$Pause
)

$ErrorActionPreference = 'Stop'

# 日本語の CLI / JSON 出力をパイプ・リダイレクトでも壊さないよう UTF-8 に揃える
try {
    $utf8NoBom = New-Object System.Text.UTF8Encoding($false)
    [Console]::OutputEncoding = $utf8NoBom
    $OutputEncoding = $utf8NoBom
} catch {
    # コンソールが無い環境では無視
}
$env:PYTHONUTF8 = '1'
$env:PYTHONIOENCODING = 'utf-8'

$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location -LiteralPath $Root
$Exe = Join-Path $Root '.venv\Scripts\hikari.exe'

function Get-UvPath {
    $cmd = Get-Command uv -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($null -eq $cmd) { return $null }
    if ($cmd.Source) { return $cmd.Source }
    if ($cmd.Path) { return $cmd.Path }
    return 'uv'
}

function Invoke-UvSync {
    param([string[]]$SyncArgs)
    $uv = Get-UvPath
    if (-not $uv) {
        Write-Host '[HIKARI-D] .venv が見つからず、uv コマンドも見つかりません。' -ForegroundColor Red
        Write-Host '          https://docs.astral.sh/uv/ から uv をインストールしてから再実行してください。' -ForegroundColor Red
        return $false
    }
    Write-Host ("[HIKARI-D] セットアップ: uv " + ($SyncArgs -join ' ')) -ForegroundColor Yellow
    # uv は進捗を stderr に書くため、パイプラインではなく別プロセスとして直接実行する。
    # こうすると Windows PowerShell 5.1 の NativeCommandError を避けつつ、
    # このスクリプトの標準出力（JSON など）を汚さない。
    try {
        $process = Start-Process -FilePath $uv -ArgumentList $SyncArgs -NoNewWindow -Wait -PassThru
        $uvCode = $process.ExitCode
    } catch {
        Write-Host ("[HIKARI-D] uv の起動に失敗しました: " + $_.Exception.Message) -ForegroundColor Red
        return $false
    }
    if ($null -eq $uvCode) { $uvCode = 0 }
    if ($uvCode -ne 0) {
        Write-Host ("[HIKARI-D] uv の実行に失敗しました (終了コード " + $uvCode + ")。") -ForegroundColor Red
        return $false
    }
    return $true
}

function Test-HikariExe {
    if (Test-Path -LiteralPath $Exe) { return $true }
    if (-not (Invoke-UvSync -SyncArgs @('sync'))) { return $false }
    if (-not (Test-Path -LiteralPath $Exe)) {
        Write-Host '[HIKARI-D] uv sync 後も .venv\Scripts\hikari.exe が見つかりません。' -ForegroundColor Red
        return $false
    }
    return $true
}

function Wait-IfPaused {
    if ($Pause) {
        Read-Host 'Enter キーで終了' | Out-Null
    }
}

# ------------------------------------------------------------------ setup mode
if ($Mode -eq 'setup') {
    if (-not (Invoke-UvSync -SyncArgs @('sync', '--extra', 'dev'))) {
        Wait-IfPaused
        exit 1
    }
    if (-not (Test-HikariExe)) {
        Wait-IfPaused
        exit 1
    }
    $doctorArgs = New-Object System.Collections.Generic.List[string]
    if ($HikariHome) {
        $doctorArgs.Add('--home')
        $doctorArgs.Add($HikariHome)
    }
    $doctorArgs.Add('doctor')
    $previous = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    try {
        & $Exe @($doctorArgs.ToArray())
        $code = $LASTEXITCODE
    } finally {
        $ErrorActionPreference = $previous
    }
    if ($null -eq $code) { $code = 0 }
    Wait-IfPaused
    exit $code
}

# ------------------------------------------------------------------ build arguments
$argList = New-Object System.Collections.Generic.List[string]
if ($HikariHome) {
    $argList.Add('--home')
    $argList.Add($HikariHome)
}

switch ($Mode) {
    'tui' {
        $argList.Add('tui')
        if ($PSBoundParameters.ContainsKey('Port') -or $PSBoundParameters.ContainsKey('BindHost')) {
            Write-Host '[HIKARI-D] 注意: TUI のポートは TUI 内の設定 (F2) か config.json で変更してください。-Port / -BindHost は serve 用です。' -ForegroundColor Yellow
        }
    }
    'serve' {
        $argList.Add('serve')
        if ($PSBoundParameters.ContainsKey('Port')) {
            $argList.Add('--port')
            $argList.Add([string]$Port)
        }
        if ($BindHost) {
            $argList.Add('--host')
            $argList.Add($BindHost)
        }
    }
    'mcp' {
        $argList.Add('mcp')
    }
    'search' {
        if (-not $Query) {
            Write-Host '[HIKARI-D] -Mode search には -Query "検索語" が必要です。' -ForegroundColor Red
            Wait-IfPaused
            exit 2
        }
        $argList.Add('search')
        $argList.Add($Query)
        if ($Sources) {
            $argList.Add('--sources')
            $argList.Add($Sources)
        }
        if ($PSBoundParameters.ContainsKey('Limit')) {
            $argList.Add('--limit')
            $argList.Add([string]$Limit)
        }
        if ($IncludeContent) { $argList.Add('--include-content') }
        if ($Json) { $argList.Add('--json') }
    }
    'sources' {
        $argList.Add('sources')
        if ($Json) { $argList.Add('--json') }
    }
    'skill' {
        $argList.Add('skill')
        if ($InstallSkillTo) {
            $argList.Add('--install')
            $argList.Add($InstallSkillTo)
        }
    }
    'doctor' {
        $argList.Add('doctor')
    }
}

if (-not (Test-HikariExe)) {
    Wait-IfPaused
    exit 1
}

# ------------------------------------------------------------------ run
$argArray = $argList.ToArray()
$previous = $ErrorActionPreference
$ErrorActionPreference = 'Continue'
try {
    if ($argArray.Length -gt 0) {
        & $Exe @argArray
    } else {
        & $Exe
    }
    $code = $LASTEXITCODE
} finally {
    $ErrorActionPreference = $previous
}
if ($null -eq $code) { $code = 0 }
Wait-IfPaused
exit $code
