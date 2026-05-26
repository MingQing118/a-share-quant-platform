$ErrorActionPreference = "Stop"

$WorkspacePython = "C:\Users\35881\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe"
$VenvPython = ".\.venv\Scripts\python.exe"

if (Test-Path ".\.env") {
    Get-Content ".\.env" | ForEach-Object {
        $line = $_.Trim()
        if ($line -and -not $line.StartsWith("#") -and $line.Contains("=")) {
            $parts = $line.Split("=", 2)
            [Environment]::SetEnvironmentVariable($parts[0].Trim(), $parts[1].Trim(), "Process")
        }
    }
}

if (-not (Test-Path $VenvPython)) {
    Write-Host "Creating Python virtual environment..."
    & $WorkspacePython -m venv .venv
}

Write-Host "Installing dependencies..."
& $VenvPython -m pip install --upgrade pip
& $VenvPython -m pip install -r requirements.txt

Write-Host "Starting A-share quant platform at http://127.0.0.1:8000"
& $VenvPython -m uvicorn quant_platform.main:app --app-dir src --host 127.0.0.1 --port 8000 --reload
