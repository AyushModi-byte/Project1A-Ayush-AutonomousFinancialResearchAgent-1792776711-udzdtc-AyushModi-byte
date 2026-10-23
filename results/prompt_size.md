# Executor system prompt size

Counter: heuristic(3.5 chars/token). Registry: 9 callable tools. The prompt without any tool list is 525 tokens; with all 9 tools it is 3067. Turns are the `thought` spans of each saved trace.

| run | turns | all tools (tokens sent) | step candidates only | saved | share |
|---|---|---|---|---|---|
| challenge_1 | 11 | 33,737 | 10,190 | 23,547 | 70% |
| challenge_2 | 11 | 33,737 | 10,532 | 23,205 | 69% |
| challenge_3 | 20 | 61,340 | 18,708 | 42,632 | 70% |
| challenge_4 | 12 | 36,804 | 12,087 | 24,717 | 67% |
| challenge_5 | 21 | 64,407 | 19,479 | 44,928 | 70% |
| challenge_6 | 21 | 64,407 | 22,341 | 42,066 | 65% |
| challenge_7 | 3 | 9,201 | 2,685 | 6,516 | 71% |
| challenge_7_seeded | 2 | 6,134 | 1,790 | 4,344 | 71% |
| challenge_8 | 13 | 39,871 | 13,435 | 26,436 | 66% |
| **total** | 114 | 349,638 | 111,247 | 238,391 | 68% |

Estimated input tokens only; the saved figure is the system prompt, not the whole turn.
