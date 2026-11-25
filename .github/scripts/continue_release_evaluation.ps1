param(
    [Parameter(Mandatory = $true)][ValidatePattern('^\d+$')][string]$RunId,
    [string]$CheckpointDirectory = (Join-Path $env:USERPROFILE '.cache/aura-release-evaluation/ed8e778')
)

$ErrorActionPreference = 'Stop'
$repo = 'ParthAgrawal-07/AURA'
$branch = 'codex/faculty-release-eval'
$commit = 'ed8e778d98f6725fad08982171372fcf0818523e'
$current = Join-Path $CheckpointDirectory 'baseline.json'
$previous = if (Test-Path -LiteralPath $current) {
    Get-Content -LiteralPath $current -Raw -Encoding utf8 | ConvertFrom-Json
}

while ($true) {
    do {
        $run = $null
        for ($attempt = 1; $attempt -le 4; $attempt++) {
            $raw = gh run view $RunId --repo $repo --json status,conclusion,headBranch,url
            if ($LASTEXITCODE -eq 0) {
                $run = $raw | ConvertFrom-Json
                break
            }
            Start-Sleep -Seconds 10
        }
        if (!$run) { throw "Could not inspect run $RunId" }
        if ($run.headBranch -ne $branch) { throw "Unexpected branch for run $RunId" }
        if ($run.status -ne 'completed') { Start-Sleep -Seconds 20 }
    } until ($run.status -eq 'completed')

    $directory = Join-Path $CheckpointDirectory $RunId
    $next = Join-Path $directory 'baseline.json'
    if (!(Test-Path -LiteralPath $next)) {
        gh run download $RunId --repo $repo --name corpus-baseline --dir $directory
        if ($LASTEXITCODE -ne 0) { throw "No checkpoint available for $($run.url)" }
    }
    $report = Get-Content -LiteralPath $next -Raw -Encoding utf8 | ConvertFrom-Json
    if ($report.implementation -ne $commit -or $report.planned_chat_turns -ne 180 -or
        ($previous -and ($report.run_id -ne $previous.run_id -or
         $report.configuration_signature -ne $previous.configuration_signature -or
         $report.completed_chat_turns -lt $previous.completed_chat_turns))) {
        throw "Checkpoint from run $RunId does not match the current evaluation"
    }

    if ($previous) {
        Copy-Item -LiteralPath $current -Destination (Join-Path $CheckpointDirectory 'baseline.previous.json')
    }
    Copy-Item -LiteralPath $next -Destination $current
    Write-Output "$($report.completed_chat_turns)/180 | $($report.pause_reason) | $($run.url)"
    if ($report.complete) { break }

    $slot = [int]$report.groq_key_slot
    if ($run.conclusion -ne 'success') {
        throw "Evaluation paused. Inspect $($run.url) before resuming."
    }
    if ($report.pause_reason -eq 'provider_rate_limit' -and $report.groq_daily_limit -eq $true) {
        $slot++
        if ($slot -ge [int]$report.groq_key_count) {
            throw 'The daily quota is exhausted for all configured Groq key slots.'
        }
        Write-Output "Continuing from the saved checkpoint with Groq key slot $slot."
    }
    elseif ($report.pause_reason -notin 'batch_limit', 'token_reservation_limit' -or
            $report.batch_completed_chat_turns -lt 1) {
        throw "Evaluation paused ($($report.pause_reason)). Inspect $($run.url) before resuming."
    }

    $previous = $report
    $turns = [Math]::Min(2, (180 - $report.completed_chat_turns))
    $workflowArgs = @('workflow', 'run', 'evaluate-corpus.yml', '--repo', $repo, '--ref', $branch,
        '-f', 'ingestion_run_id=42809408814', '-f', 'approval=RUN_BASELINE_180_TURNS',
        '-f', 'smoke_only=false', '-f', "resume_run_id=$RunId", '-f', "batch_turns=$turns",
        '-f', "groq_key_slot=$slot")
    $dispatch = (gh @workflowArgs) -join ''
    if ($LASTEXITCODE -ne 0 -or $dispatch -notmatch '/actions/runs/(\d+)\s*$') {
        throw 'Could not confirm the workflow dispatch. Check GitHub before retrying.'
    }
    $RunId = $Matches[1]
    Write-Output "Dispatched $($dispatch.Trim())"
}
