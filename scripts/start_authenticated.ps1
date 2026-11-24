param(
    [string]$Workspace = 'runs',
    [int]$Port = 8765,
    [string]$DatabaseUrl = 'mysql://127.0.0.1:3307/reproproof_auth',
    [string]$DatabaseUser = 'reproproof_auth',
    [string]$QwenBaseUrl = 'http://127.0.0.1:8000/v1',
    [string]$QwenModel = 'qwen27b',
    [switch]$NoLocalModels
)
$ErrorActionPreference = 'Stop'
$projectRoot = Split-Path -Parent $PSScriptRoot
Push-Location -LiteralPath $projectRoot
try {
    $pythonExecutable = Join-Path $projectRoot '.venv\Scripts\python.exe'
    if (-not (Test-Path -LiteralPath $pythonExecutable)) { throw '请先创建 .venv 并安装 requirements.in。' }
    $env:AUTH_DB_URL = $DatabaseUrl
    $env:AUTH_DB_USERNAME = $DatabaseUser
    if (-not (Test-Path Env:AUTH_DB_PASSWORD)) {
        $databaseSecret = Read-Host '请输入 MySQL 业务账号密码' -AsSecureString
        $env:AUTH_DB_PASSWORD = [System.Net.NetworkCredential]::new('', $databaseSecret).Password
    }
    $privateDirectory = Join-Path ([System.IO.Path]::GetFullPath($Workspace)) 'private-config'
    if (-not $env:AUTH_IDENTITY_SECRET) {
        New-Item -ItemType Directory -Path $privateDirectory -Force | Out-Null
        $identityFile = Join-Path $privateDirectory 'identity.key'
        if (-not (Test-Path -LiteralPath $identityFile)) {
            $identitySecret = & $pythonExecutable -c 'import secrets; print(secrets.token_urlsafe(48))'
            [System.IO.File]::WriteAllText($identityFile, $identitySecret.Trim(), [System.Text.UTF8Encoding]::new($false))
        }
        # The fingerprint secret stays outside every user's downloadable workspace.
        $identityAcl = [System.Security.AccessControl.FileSecurity]::new()
        $identityAcl.SetAccessRuleProtection($true, $false)
        foreach ($sid in @([System.Security.Principal.WindowsIdentity]::GetCurrent().User, [System.Security.Principal.SecurityIdentifier]::new('S-1-5-18'))) {
            $identityAcl.AddAccessRule([System.Security.AccessControl.FileSystemAccessRule]::new($sid, 'FullControl', 'Allow'))
        }
        Set-Acl -LiteralPath $identityFile -AclObject $identityAcl
        $env:AUTH_IDENTITY_SECRET = [System.IO.File]::ReadAllText($identityFile).Trim()
    }
    $env:REPROPROOF_CHAT_BACKEND = 'mysql'
    $serveArgs = @('start.py', 'serve', '--out', $Workspace, '--port', $Port)
    if ($NoLocalModels) {
        $serveArgs += '--no-local-models'
    } else {
        $env:LOCAL_BASE_URL = $QwenBaseUrl
        $env:LOCAL_MODEL_NAME = $QwenModel
        $qwenUri = [System.Uri]$QwenBaseUrl
        if ($qwenUri.Host -notin @('localhost', '127.0.0.1', '::1')) { $env:LOCAL_ALLOWED_HOSTS = $qwenUri.Host }
    }
    & $pythonExecutable @serveArgs
    if ($LASTEXITCODE -ne 0) { throw "后端退出，返回码 $LASTEXITCODE" }
} finally {
    Pop-Location
}
