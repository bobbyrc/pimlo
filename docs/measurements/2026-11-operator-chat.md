# Operator chat — does steering help? (2026-11-09)

The setup: live on apple, Pokémon Red first run, slow brain Bonsai 2 9B. Looks that carry a new
operator message go to the 27B, and must reply.

Each window lasted 16 minutes, with a screenshot of the model's view every 2 minutes. Notebook
goals and thoughts come from `events.jsonl`.

| | Baseline, no messages (09:01–09:17) | Steered, 4 messages (09:35–09:51) |
|---|---|---|
| Looks | 134 | 146 |
| Notebook goal | "Find and interact with the object/robot near cabinets to raise young Pokemon" (134/134) | "Explore this outdoor town and talk to all its people." (146/146) |
| Thoughts about Pikachu / cabinets / clusters / rapid patterns | almost every look | 46 of 146 |
| Looks pressing the superstitious RIGHT+UP, DOWN+LEFT pattern | most | 13 |
| Thoughts about talking or dialogue | ~0 | 36 |
| Where it went (screenshots) | Lab → town → north edge of town | North edge of town → north-west fence corner, where it stayed |

## Messages sent

All four were answered within about 20 s by the 27B.

1. **The objective.** Explore, talk to people with A, win battles; no secret button patterns.
   - The first send went to the 9B, before the escalation change. It **inverted** the message
     ("the operator confirms the rapid pattern…") and did not reply.
   - After the change, operator turns go to the 27B, a reply is required, and the latest
     instruction stays on top of every prompt.
2. **Where it is.** "You are outdoors in a town, not the lab; the posts are a fence; describe the
   screen." The reply described the screen accurately: buildings, open ground, a fence of posts,
   impassable trees.
3. **Talk to the person next to you and fix the goal.** It set the new goal, walked over and
   pressed A.
4. **Townspeople aren't Pikachu; the exit is the grass gap at the top left.** It replied "walking
   up through it now".

## Conclusion

- **Steering fixes the objective.** Within four messages pimlo dropped its "collect
  Pikachu/robots" fantasy, set a sensible goal, and started talking to people.
- **It does not fix execution.** The 9B could not walk through the gap it was pointed at. In the
  last minutes it repeatedly claimed "I have exited town through the gap" while the screenshots
  show it still at the fence corner. The 9B's screen reading and spatial reasoning, not its grasp
  of the objective, are the bottleneck now.
- **Next experiment.** Hot-swap the slow brain (admin → Models) to the 27B, or to
  Qwen3.6-35B-A3B, and repeat this measurement.
