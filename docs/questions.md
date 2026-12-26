# What can I ask?

> Last updated: 2026-12-25 — P25.32 · Source: the recorded sessions REC-0…REC-6 ([manifest](assets/media.json)), [core questions](product/core-questions.md)

The questions you answer today by opening several consoles and finishing the sum in a spreadsheet. Your agent pulls the rows it needs from MIA, joins them, does the math and says where each number came from. MIA computes no metric itself ([why](product/philosophy.md)).

Each recording is a real Claude Code session on MIA's demo data (three fictional apps), shortened only where it waited. The recordings ran on demo data pinned to end on 2026-09-30; a fresh demo ends the day before you load it, so its months and counts differ: to see the recorded numbers, have your agent load the demo with `end` set to 2026-09-30 (`mia demo --end 2026-09-30`). The answers on your own data depend on which sources you connect.

| You ask | Your agent reads | Recorded answer |
|---|---|---|
| *Which of my apps earned the most last month?* | Subscription revenue per app, exchange rates | [REC-0: zero to first answer](assets/recordings/REC-0-dark.svg) |
| *Why is one of my apps earning less than the others?* | Revenue and installs per app, trial starts per store, the store release and the pull request behind the drop | [REC-1: the short version](use-cases/why-revenue-dropped.md#the-short-session-rec-1) |
| *Did the last release cost me trials?* | Revenue, installs, trials, store releases, analytics by app version, the app's code | [REC-2: the full investigation](assets/recordings/REC-2-dark.svg), written up in [why revenue dropped](use-cases/why-revenue-dropped.md) |
| *What did we decide last time?* | The project memory: the decision a past conversation saved | [REC-3: the next conversation](assets/recordings/REC-3-dark.svg) |
| *Which campaign should I pause?* | Spend per campaign, installs, subscribers; it ends in a change you approve | [REC-4: proposal and review card](assets/recordings/REC-4-dark.svg) |
| *What changed last week, and what did MIA know at the time?* | The same rows as of the start of the week, its end and now | [REC-5: as of](assets/recordings/REC-5-dark.svg) |
| *Am I making money this week after ad spend and refunds?* | Spend from each ad network, subscription revenue and refunds, exchange rates | [REC-6: the weekly question](assets/recordings/REC-6-dark.svg) |
| *An ad network reports more installs than the store. Why do they differ?* | The network's install claims, store installs, attribution on paying users | not recorded yet |
| *Why did refunds jump this month?* | Refunds by product and day, the history of your subscription offerings | not recorded yet |

Revenue per campaign needs attribution from an MMP or the attribution your subscription SDK records; without it your agent answers by country and platform instead ([quick start](quickstart.md#ask-without-a-terminal)).
