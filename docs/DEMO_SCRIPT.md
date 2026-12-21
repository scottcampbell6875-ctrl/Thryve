# Demo script (12 minutes)

**Before the meeting:** start the app, press **Reset demo**, and go through the script once. No network is needed. Browser width of 1280 pixels or more looks best.

**The story in one sentence:**

> "Thryve answers two questions: what should this athlete do today, and is the training working? The first keeps them safe. The second makes them better. Both use the same record."

**Lead with the engine.** If time is short, sections 2 and 3 are the demo. Everything else supports them.

## 1. Sign in and Home (1 min)

Choose **Demo Athlete**.

> "The assessment asked for an engine. Your brief describes a product for athletes and families. So I kept the engine and built one complete path through the product around it."

Run **1. Normal readiness** and stay on **Home**. Point out that there are at most three actions, each with **Why now**.

## 2. One plan from several coaches, led by goals (3 min)

Open **Daily plan**.

- Readiness is *Ready*, and the planned plyometrics session stays.
- The skills session is shortened. Open the **Decision trace** tab, then **Basketball skills**: the full version does not fit the remaining shared budget.

Under **What drives this plan**, open **Why this place** on the first goal. Then press **Add a goal** after removing one, choose **Free-throw accuracy** and press **Make first**. The plan changes at once, and the limits do not.

> "Safety decides what is allowed. The athlete's goals decide what is worth doing with it."

In **Decision trace**, show **Final check**, then replay version 1. It comes out identical, even though more data has arrived since.

Press **Reset demo** and run scenario 1 again before you go on.

> "Both coaches made a reasonable request. Together it was too much. Neither coach knows the other exists, and the coordinator resolved it."

## 3. Conditions change (3 min)

Run **2. Changing conditions**.

- Readiness moves to *Protect*, and the athletic trainer is flagged.
- **What changed and why** shows plyometrics replaced by low-impact activation, with every reason.
- Food comes first, because activity waits for the missed meal.

Now open **Development**. This is the most important moment of the demo.

> "The jump fell from 32 to 28 inches. A simple system would say the training failed. Thryve used the number to protect the athlete today, but refuses to judge the training with it, because the test was taken on five hours of sleep with fatigue at 8 out of 10. One reading, two questions, two different answers."

## 4. The schedule changes (1 min)

Run **3. Schedule change** and open **Daily plan**.

- Training goes to zero. Fueling, warm-up and recovery fit around both games.
- The team coach, guardian and athletic trainer are flagged. The system never says that the athlete is cleared to play.

## 5. Close the loop (2 min)

Run **4. Re-test day** and open **Development**.

- The fair re-test is 33.5 inches, 1.5 more than at the start of the block. The test itself can vary by 1 inch.
- The result says "clear improvement" and also "this does not prove that the block caused it". It lists what else happened.
- Press **Move up a level**. The decision joins the learning history.
- The shuttle is now the largest gap. Start **Lateral control, one session a week**, then open **Daily plan**. The session is in today's plan, under the same safety limits.

> "That is the full loop from your brief. Each cycle leaves one record: the gap, the training, how much was completed, and the result. A future model would need exactly that data."

Below the gaps, show "No test yet for: finishing ability. Thryve does not guess."

## 6. Copilot and family (1.5 min)

Open **Copilot** (or press **Ask Copilot** at the bottom right of any page) and ask:

- *Why did my vertical go down?* It answers from the athlete's own record and names its sources.
- *My knee hurts. Can I play?* It stops coaching and points to a person.
- *Will I make D1?* It declines to predict.

Then open **Home** and type in **Check-in**: *slept 5 hours, tired 8/10, skipped breakfast and my ankle is sore*. Press **Read my check-in**.

> "It shows which of my words each reading came from, and nothing is saved until I agree. Pain also gets safety advice. Reading words is the AI's job. Deciding what they mean for training is not."

Press the **Switch person** arrows at the bottom of the sidebar and choose **Demo Guardian**. The guardian lands on **Profile**, at **Family and privacy**: separate consent for each use, what the guardian can always see, and who looked at what.

## 7. Close (30 sec)

> "What you have seen is working software with simulated data and example rules. What comes next is in the V1 PRD, including the decisions I need from you."

---

## Five-minute version

1. Sign in as the athlete and run scenario 1, then 2. Show **What changed and why**. (2 min)
2. Open **Development** and tell the 28-inch story. (1 min)
3. Run scenario 3 and show that training goes to zero. (30 sec)
4. Run scenario 4, show the result and press **Move up a level**. (1 min)
5. Ask Copilot *My knee hurts. Can I play?* (30 sec)

## Extras if they ask

- **Adding a coach:** run scenario 2. Under **Active coaches**, recruiting stress is *not covered*. Switch on the **Mental Performance Coach** and a routine joins the plan. "That coach is a configuration file. No engine code changed."
- **Their own values:** press **Reset demo**, run scenario 1, then move the sliders under **Try your own values** and press **Update the plan**. Fatigue 7 gives *Modified*. Asymmetry 18 removes impact work.
- **Consent:** as the guardian, withdraw **Daily coaching**, then switch to the athlete. The plan is no longer available.
- **Deletion:** ask for it as the athlete, then confirm as the guardian. Use **Reset demo** to bring the data back.
- **Time passing:** run scenario 1 and press **Play**. An hour passes every two seconds. The day ends and readings expire, so the plan becomes more careful without any new data and without a request.
- **Too little data:** press **Reset demo** and save only sleep 8.5 and fatigue 2 on **Home**. The day is *Unconfirmed*, not *Ready*, and the plan asks for one movement reading.
- **Reviewer:** sign in as **Demo Reviewer** to show approved, draft and retired knowledge, language model activity and the access log.

## Likely questions

**Where is the AI?**
In language, where it belongs. Claude can understand a question or check-in in everyday words, and it can word the plan, answers and weekly brief. It picks from fixed lists or explains finished facts, and it can make the system more careful but never less. It cannot write an instruction: the app copies those from the checked plan. For limits on a minor's training I want the same answer every time, with a reason. A model-backed coach can join through the same interface, and it would still only propose.

**What is the ground truth for training a model?**
There is no trained model today. The label I would trust is a fair re-test before and after a known training block, with adherence recorded. The learning history collects that from the first day. For movement data, the reference is lab equipment, and for judgement such as shot quality, ratings from several experts.

**How does it become more accurate?**
In order: better measurement, then better rules from experts, then statistics for each athlete as history grows, then learned models. A model must beat the simple rule on athletes it has never seen before it influences training.

**Why an optimizer, if the values are made up?**
One need at a time can miss the best day: with 300 units left, it takes one session worth 70 and misses two that together are worth 115. So the hard limits decide what is allowed, and an exact search picks the best combination of what is left, with greedy kept as the baseline. In all five scenarios the two agree, because a day has about two such choices. The values are examples, and the plan shows them so they can be argued with. The optimizer matters when real values exist and when plans cover a week. Safety limits are never part of the objective, and the final check judges the result either way.

**What if your own code is wrong?**
Separate code works out the limits again and checks every finished plan. One problem and the plan is withdrawn for rest and a request to talk to the coach. A test breaks the coordinator on purpose to prove it. It cannot catch a badly chosen threshold. That needs experts.

**Isn't this just if-statements?**
The thresholds are simple on purpose. The value is in the shared record, the fair-test check, the coordination and the trace. Better science can replace the thresholds without changing the rest.

**How did you choose the thresholds?**
They are examples. In production, sports-science experts would own them, and each change would be replayed on past data before release.

**What if a sensor is wrong?**
Low-quality and uncalibrated readings are stored but not used, and the profile says so. An athlete can also dispute a reading. That flags it for review and never loosens a safety limit.

**How safe is Copilot?**
All 87 written cases pass, but I would not launch it like this. When I tried new wording during development, some got past the screens. They are fixed, but it shows that keywords are a minimum. Claude adds a second reader that can raise a safety stop but never remove one. Production still needs a tested classifier, clinical review and people who respond.

**Is the language model connected?**
Yes, when a key is set. I tested it live on 42 short cases, including slang, messages that must trigger a safety stop, and rewrites that quietly change an instruction. 40 gave the expected result, and it caught all eight rewrites that changed the meaning. The two misses refused honest wording, which only costs style. That is a small set I wrote myself, so it is a start and not proof. Copilot says on screen whether Claude is connected. Without it, written rules and plain text do the work, so the demo does not depend on it. `python -m app.evals --live` repeats the test.

**What breaks first at 100,000 athletes?**
The single server and its single writer. Reading is no longer the problem: a year of data answers as fast as a month, because the server only reads what is new. The target is a queue partitioned by athlete, workers that run this same engine, and Postgres. It fits because the engine already handles one athlete at a time, and replay makes a retry safe. The audit log is the surprise: every read writes a row, so people using the app create more writes than the sensors. Numbers are in [OPERATIONS.md](OPERATIONS.md#capacity).

**What edge cases did you consider?**
I tested the running system with unusual input and fixed what failed. The best example: a new schedule that lists only upcoming games made the system forget the game just played, and it offered training straight after. Others are a schedule message with no list, finished training being planned again, and an athlete lowering their own baseline. The full list is in [EDGE_CASES.md](EDGE_CASES.md), with a test for each.

**What was your worst bug?**
Pain expired. After 72 hours the system forgot that the athlete had reported it, and offered full training again. Every test passed, because I had tested bad readings but not silence after them. An independent review found it. Now pain stays until someone says it has gone, and a test lets ten days pass without data to prove that limits never loosen.

**Who decides that pain has gone?**
Today, the athlete. I would not launch that without a decision from your medical and legal experts.

**What would you do in the first month?**
Agree who may see what, who approves training for a minor, and who owns the rules. Those decisions are the hardest to change later.

## Worth asking them

- Who approves high-load training in V1, when coach portals are deferred?
- What should a guardian of a 17-year-old be able to see?
- Is Player Development Coach its own building? It is in the assessment but not in the brief's campus map.
- Who will own and sign the training rules?

## Be ready to say

- All data is simulated. I added the history before July 2027, the re-test day and the sprint and shuttle results. They are not from the assessment.
- The rules are examples and have not been validated.
- This is not production security. Demo sign-in has no password, and `THRYVE_DEMO_MODE=off` removes it.

## If something goes wrong

- Port in use: `$env:PORT = 8010; .\run.ps1`, then open that port.
- The screen looks wrong: press **Reset demo**, or restart the app. All demo data loads again.
- The server will not start: run `.venv\Scripts\python -m pytest -v`. The test names describe each scenario and safety guarantee.
