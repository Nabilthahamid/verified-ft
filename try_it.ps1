# Try the software yourself (Windows, Docker Desktop running).   Usage, in PowerShell from this folder:
#   .\try_it.ps1 up                       start the demo server and open the website
#   .\try_it.ps1 run                      one honest training run on the sign-language data (then use the website: Submit)
#   .\try_it.ps1 run -Cheat edit-data     same, but the "user" trains on an edited copy of the data (replay must reject it)
#   .\try_it.ps1 down                     stop and delete the demo (everything in it is in memory and is lost)
param([Parameter(Mandatory=$true)][ValidateSet("up","run","down")]$Cmd, [ValidateSet("none","edit-data")]$Cheat="none")
$here = $PSScriptRoot; $name = "vft-demo"
function Token { $m = docker logs $name 2>&1 | Select-String "TOKEN: (\S+)" | Select-Object -Last 1; if ($m) { $m.Matches[0].Groups[1].Value } }

if ($Cmd -eq "down") { docker rm -f $name | Out-Null; "demo stopped"; return }

if ($Cmd -eq "up") {
  docker rm -f $name 2>$null | Out-Null
  docker run -d --name $name --security-opt seccomp=unconfined -p 8000:8000 -v "${here}:/src:ro" vft-test bash -c "cp -r /src /w && cd /w && python -W ignore scripts/demo_server.py" | Out-Null
  do { Start-Sleep 2; $t = Token } until ($t)
  Start-Process "http://localhost:8000/runs#token=$t"
  "Website opened. Token: $t"; return
}

# run: the Start program runs inside the demo container (it has PyTorch), against the demo server
$t = Token; if (-not $t) { "Demo is not running: .\try_it.ps1 up"; return }
docker cp "$here\scripts\demo_client.py" "${name}:/w/scripts/demo_client.py"
if ($Cheat -eq "edit-data") { "Cheat mode: the server locks the original dataset, this client trains on an edited copy. Expect: reject." }
docker exec $name python /w/scripts/demo_client.py $t $Cheat
"Run finished. In the website press 'Submit for replay' and watch the verdict."
