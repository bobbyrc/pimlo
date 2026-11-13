# Credit simulation (harness credit, P1 and P2 vs recorded)

Constants: START=2 GAIN=2 DRY_STEP=5 VOTE_CAP=20 CAP_CHARS=6000 PROTECTED=5 LATER=50 BARREN_USES=10. Reasons come from the recorded turns. Shares are fractions. Pass marks follow the module docstring.

### (a) Barren share (mean over play turns with >= 1 entry)

| run | recorded | P1 | P2 | pass recorded | pass P1 | pass P2 |
|---|---|---|---|---|---|---|
| pokemon-ornith-gemma-fre-20261111-161647 | 0.169 | 0.000 | 0.071 | - | PASS | PASS |
| ps2-press-outcomes-2h-be-20261111-041725 | 0.212 | 0.000 | 0.004 | - | PASS | PASS |
| pure-ornith-2h-bench-20261110-201030 | 0.119 | 0.000 | 0.000 | - | PASS | PASS |
| qwen3-8-flash-next-20261112-120814 | 0.012 | 0.000 | 0.000 | - | PASS | PASS |
| pooled | 0.173 | 0.000 | 0.023 | - | PASS | PASS |

### (a) Barren entries per play turn

| run | recorded | P1 | P2 |
|---|---|---|---|
| pokemon-ornith-gemma-fre-20261111-161647 | 0.890 | 0.000 | 0.460 |
| ps2-press-outcomes-2h-be-20261111-041725 | 1.239 | 0.000 | 0.045 |
| pure-ornith-2h-bench-20261110-201030 | 1.232 | 0.000 | 0.000 |
| qwen3-8-flash-next-20261112-120814 | 0.074 | 0.000 | 0.000 |
| pooled | 1.082 | 0.000 | 0.159 |

### (a) Notebook entries per play turn

| run | recorded | P1 | P2 |
|---|---|---|---|
| pokemon-ornith-gemma-fre-20261111-161647 | 4.152 | 23.998 | 4.705 |
| ps2-press-outcomes-2h-be-20261111-041725 | 6.202 | 19.135 | 14.153 |
| pure-ornith-2h-bench-20261110-201030 | 11.820 | 17.236 | 15.233 |
| qwen3-8-flash-next-20261112-120814 | 9.037 | 8.094 | 8.094 |
| pooled | 6.735 | 19.747 | 11.262 |

### (a) Prompt notebook chars per play turn

| run | recorded | P1 | P2 |
|---|---|---|---|
| pokemon-ornith-gemma-fre-20261111-161647 | 509 | 2540 | 417 |
| ps2-press-outcomes-2h-be-20261111-041725 | 1503 | 5190 | 4012 |
| pure-ornith-2h-bench-20261110-201030 | 2688 | 3905 | 3496 |
| qwen3-8-flash-next-20261112-120814 | 1445 | 1106 | 1106 |
| pooled | 1419 | 3985 | 2717 |

### (b) Kept after a new screen (all events)

| run | recorded | P1 | P2 | pass recorded | pass P1 | pass P2 |
|---|---|---|---|---|---|---|
| pokemon-ornith-gemma-fre-20261111-161647 | 0.818 | 1.000 | 1.000 | FAIL | PASS | PASS |
| ps2-press-outcomes-2h-be-20261111-041725 | 0.801 | 0.969 | 0.974 | FAIL | PASS | PASS |
| pure-ornith-2h-bench-20261110-201030 | 0.942 | 1.000 | 1.000 | PASS | PASS | PASS |
| qwen3-8-flash-next-20261112-120814 | 1.000 | 1.000 | 1.000 | PASS | PASS | PASS |
| pooled | 0.899 | 0.987 | 0.990 | FAIL | PASS | PASS |

### (b) Kept / events

| run | recorded | P1 | P2 |
|---|---|---|---|
| pokemon-ornith-gemma-fre-20261111-161647 | 9 / 11 | 2 / 2 | 5 / 5 |
| ps2-press-outcomes-2h-be-20261111-041725 | 149 / 186 | 157 / 162 | 150 / 154 |
| pure-ornith-2h-bench-20261110-201030 | 131 / 139 | 99 / 99 | 115 / 115 |
| qwen3-8-flash-next-20261112-120814 | 128 / 128 | 120 / 120 | 120 / 120 |
| pooled | 417 / 464 | 378 / 383 | 390 / 394 |

### (b) Per entry, first event only: kept share

| run | recorded | P1 | P2 | pass recorded | pass P1 | pass P2 |
|---|---|---|---|---|---|---|
| pokemon-ornith-gemma-fre-20261111-161647 | 0.857 | 1.000 | 1.000 | FAIL | PASS | PASS |
| ps2-press-outcomes-2h-be-20261111-041725 | 0.789 | 0.918 | 0.953 | FAIL | PASS | PASS |
| pure-ornith-2h-bench-20261110-201030 | 0.939 | 1.000 | 1.000 | PASS | PASS | PASS |
| qwen3-8-flash-next-20261112-120814 | 1.000 | 1.000 | 1.000 | PASS | PASS | PASS |
| pooled | 0.858 | 0.952 | 0.974 | FAIL | PASS | PASS |

### (b) Per entry, first event only: kept / entries

| run | recorded | P1 | P2 |
|---|---|---|---|
| pokemon-ornith-gemma-fre-20261111-161647 | 6 / 7 | 2 / 2 | 4 / 4 |
| ps2-press-outcomes-2h-be-20261111-041725 | 45 / 57 | 45 / 49 | 41 / 43 |
| pure-ornith-2h-bench-20261110-201030 | 31 / 33 | 24 / 24 | 23 / 23 |
| qwen3-8-flash-next-20261112-120814 | 9 / 9 | 8 / 8 | 8 / 8 |
| pooled | 91 / 106 | 79 / 83 | 76 / 78 |

### Entries ever seen, removals by reason, ids back after absence (pooled row omitted)

| run | world | ever seen | credit | cap | model | model_vote | re-added |
|---|---|---|---|---|---|---|---|
| pokemon-ornith-gemma-fre-20261111-161647 | recorded | 112 | 0 | 0 | 0 | 0 | 0 |
| pokemon-ornith-gemma-fre-20261111-161647 | P1 | 112 | 62 | 0 | 5 | 0 | 0 |
| pokemon-ornith-gemma-fre-20261111-161647 | P2 | 112 | 11 | 0 | 5 | 87 | 0 |
| ps2-press-outcomes-2h-be-20261111-041725 | recorded | 288 | 0 | 0 | 0 | 0 | 0 |
| ps2-press-outcomes-2h-be-20261111-041725 | P1 | 288 | 103 | 165 | 1 | 0 | 0 |
| ps2-press-outcomes-2h-be-20261111-041725 | P2 | 288 | 81 | 15 | 2 | 171 | 0 |
| pure-ornith-2h-bench-20261110-201030 | recorded | 76 | 0 | 0 | 0 | 0 | 0 |
| pure-ornith-2h-bench-20261110-201030 | P1 | 76 | 24 | 31 | 0 | 0 | 0 |
| pure-ornith-2h-bench-20261110-201030 | P2 | 76 | 23 | 8 | 0 | 24 | 0 |
| qwen3-8-flash-next-20261112-120814 | recorded | 17 | 0 | 0 | 0 | 0 | 0 |
| qwen3-8-flash-next-20261112-120814 | P1 | 17 | 1 | 0 | 0 | 0 | 0 |
| qwen3-8-flash-next-20261112-120814 | P2 | 17 | 1 | 0 | 0 | 0 | 0 |

### Lost before a new screen: recorded new-screen events whose entry the sim had already removed

| run | recorded events | P1 lost | P1 credit | P1 cap | P1 model | P1 model_vote | P2 lost | P2 credit | P2 cap | P2 model | P2 model_vote |
|---|---|---|---|---|---|---|---|---|---|---|---|
| pokemon-ornith-gemma-fre-20261111-161647 | 11 | 9 | 9 | 0 | 0 | 0 | 6 | 6 | 0 | 0 | 0 |
| ps2-press-outcomes-2h-be-20261111-041725 | 186 | 54 | 40 | 14 | 0 | 0 | 55 | 51 | 0 | 0 | 4 |
| pure-ornith-2h-bench-20261110-201030 | 141 | 57 | 53 | 4 | 0 | 0 | 57 | 52 | 2 | 0 | 3 |
| qwen3-8-flash-next-20261112-120814 | 132 | 8 | 8 | 0 | 0 | 0 | 8 | 8 | 0 | 0 | 0 |
| pooled | 470 | 128 | 110 | 18 | 0 | 0 | 126 | 117 | 2 | 0 | 7 |

### Lost before a new screen, per distinct entry (first recorded event of each entry)

| run | recorded entries | P1 lost | P1 credit | P1 cap | P1 model | P1 model_vote | P2 lost | P2 credit | P2 cap | P2 model | P2 model_vote |
|---|---|---|---|---|---|---|---|---|---|---|---|
| pokemon-ornith-gemma-fre-20261111-161647 | 7 | 5 | 5 | 0 | 0 | 0 | 3 | 3 | 0 | 0 | 0 |
| ps2-press-outcomes-2h-be-20261111-041725 | 57 | 15 | 9 | 6 | 0 | 0 | 15 | 12 | 0 | 0 | 3 |
| pure-ornith-2h-bench-20261110-201030 | 34 | 11 | 9 | 2 | 0 | 0 | 11 | 9 | 1 | 0 | 1 |
| qwen3-8-flash-next-20261112-120814 | 10 | 1 | 1 | 0 | 0 | 0 | 1 | 1 | 0 | 0 | 0 |
| pooled | 108 | 32 | 24 | 8 | 0 | 0 | 30 | 25 | 1 | 0 | 4 |

