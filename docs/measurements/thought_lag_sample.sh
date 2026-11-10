#!/bin/zsh
# Read-only live sampler: copies turn.png + last_prompt.json per turn and stream.jpg every ~2 s from apple.
# The run name below is the live run of 2026-11-09; change R for another run. Read-only: it never writes on apple.
OUT=$1; SECS=$2; R='~/.local/share/pimlo/runs/first-run-20261109-070832'
CM="-o BatchMode=yes"
end=$(( $(date +%s) + SECS )); lastpng=""; lastjpg=""
while (( $(date +%s) < end )); do
  m=$(ssh $CM apple "stat -f '%m %Fm' $R/turn.png $R/stream.jpg" 2>/dev/null | tr '\n' ' ')
  png=${${(z)m}[2]}; jpg=${${(z)m}[4]}
  if [[ -n $png && $png != $lastpng ]]; then
    d=$OUT/turn-$png; mkdir -p $d
    ssh $CM apple "cd $R && tar cf - turn.png last_prompt.json" 2>/dev/null | tar xf - -C $d; lastpng=$png
  fi
  if [[ -n $jpg && $jpg != $lastjpg ]]; then
    ssh $CM apple "cat $R/stream.jpg" > $OUT/stream-$jpg.jpg 2>/dev/null; lastjpg=$jpg
  fi
  sleep 0.25
done
ssh $CM apple "cat $R/events.jsonl" > $OUT/events.jsonl
echo done
