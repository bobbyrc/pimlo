# Task 4 rerun report
Code commit fc37b83 (CLI --model/--reasoning, 600 s timeout, model id in output filenames, test). Results and tables are in
docs/measurements/2026-11-plan-2a.md section 1. Summary: both models no-go. 9B raw x0/y2, masked x0/y1, median 13.7/11.4 s;
27B raw x1/y0, masked x0/y0, median 28.4/33.3 s; prompt 7622/7630 tokens; 554 table lines, cap 150 (404 cut; position bytes at rows 36-37, inside the cap).
No call failed; no retries needed. pytest: 65 passed.
Note: the pre-existing old-style ram_naming-{raw,masked}-N.json files from the stopped run remain in the experiments dir.

## Fix round 1
Corrected the 9B masked trial 0 label (it has y=True, via m1533) and added full raw hypothesis lists for 9B and 27B trial 0 to section 1.
