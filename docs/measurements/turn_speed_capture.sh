#!/bin/bash
# Copy N consecutive live turn prompts (last_prompt.json + turn.png) off apple, read-only.
OUT=$1; N=$2; R=$(ssh apple cat .local/share/pimlo/runs/current); D=.local/share/pimlo/runs/$R
last=""; i=0
while [ $i -lt $N ]; do
  m=$(ssh apple "stat -f %m $D/last_prompt.json" 2>/dev/null)
  if [ -n "$m" ] && [ "$m" != "$last" ]; then
    sleep 0.3
    ssh apple "tar -C $D -cf - last_prompt.json turn.png" | tar -C $OUT -xf - && mkdir -p $OUT/$i && mv $OUT/last_prompt.json $OUT/turn.png $OUT/$i/ && last=$m && i=$((i+1))
  fi
  sleep 1
done
echo done $i
