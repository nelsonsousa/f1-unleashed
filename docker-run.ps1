# Docker launcher for F1Unleashed end users (Windows). Builds the image from
# this checkout and runs it as a background container, with the data
# directory and port configurable via instance.env (see instance.env.example)
# or environment variables of the same name.
#
# Usage: .\docker-run.ps1 install|start|stop|restart|status|logs

param(
    [Parameter(Position = 0)]
    [string]$Command
)

Set-Location -Path $PSScriptRoot

if (Test-Path "instance.env") {
    Get-Content "instance.env" | ForEach-Object {
        if ($_ -match '^\s*([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*)\s*$' -and -not $_.StartsWith('#')) {
            $name, $value = $matches[1], $matches[2]
            if ($value -ne '' -and -not (Test-Path "Env:$name")) {
                Set-Item -Path "Env:$name" -Value $value
            }
        }
    }
}

$Port = if ($env:PORT) { $env:PORT } else { "1950" }
$DataDir = if ($env:F1UNLEASHED_DOCKER_DATA_DIR) { $env:F1UNLEASHED_DOCKER_DATA_DIR } else { Join-Path $PSScriptRoot "f1unleashed-data" }
$TmpfsSize = if ($env:F1UNLEASHED_TMPFS_SIZE) { $env:F1UNLEASHED_TMPFS_SIZE } else { "2g" }
$Image = "f1unleashed:local"
$Container = "f1unleashed"

switch ($Command) {
    "install" {
        docker build -t $Image .
    }
    "start" {
        New-Item -ItemType Directory -Force -Path $DataDir | Out-Null
        docker image inspect $Image *> $null
        if ($LASTEXITCODE -ne 0) {
            docker build -t $Image .
        }
        docker rm -f $Container *> $null
        $DebugArgs = @()
        if ($env:F1U_LOGIN_GDB -eq "1") {
            $DebugArgs = @("-e", "F1U_LOGIN_GDB=1", "--cap-add=SYS_PTRACE", "--security-opt", "seccomp=unconfined")
        }
        docker run -d --name $Container --restart unless-stopped `
            -p "127.0.0.1:${Port}:1950" `
            -v "${DataDir}:/f1unleashed-data" `
            --tmpfs "/tmp:rw,mode=1777,size=$TmpfsSize" `
            @DebugArgs `
            $Image
        Write-Host "F1Unleashed running at http://localhost:$Port"
        Write-Host "Data directory: $DataDir"
    }
    "stop" {
        docker stop $Container
    }
    "restart" {
        docker restart $Container
    }
    "status" {
        docker ps --filter "name=$Container"
    }
    "logs" {
        docker logs -f $Container
    }
    default {
        Write-Host "Usage: .\docker-run.ps1 install|start|stop|restart|status|logs"
        exit 1
    }
}
