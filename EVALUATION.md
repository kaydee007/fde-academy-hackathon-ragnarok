# Evaluation

## Scorecard

On the live chat page on 19 December, 08:14, after the last code change: **110 of 110 checked points** (Level 1: 7 of 7, Level 2: 28 of 28, Level 3: 51 of 51, Level 4: 24 of 24). No checked scenario fails. Each question was asked once, and the replies were scored with the official scorer; [the screenshots](screenshots/README.md) are from that run. An earlier run against the live URL at 00:50 gave the same score, and our own 61 questions at that time all passed too.

On a laptop, over HTTP, with no language model available: also 110 of 110, at 8 to 52 ms per answer. Read this with care: the kit publishes its questions and key, and we could see both while building. The rewording test below says more about new questions.

## Retrieval

`python eval/retrieval.py` runs 30 questions, each with the file and clause that decide it. It checks search alone, with no language model.

| Set-up | First result | First five |
|---|---|---|
| Keyword search (BM25) | 13 of 30 | 23 of 30 |
| Meaning search (vectors) | 14 of 30 | 26 of 30 |
| Both, fused | 14 of 30 | 27 of 30 |
| **Both, fused, after the metadata filter (used)** | **22 of 30** | **29 of 30** |

Set-up used, first five, by kind of source: wordings 11 of 11, add-ons 2 of 2, manual 4 of 5, SOP 4 of 4, circulars 4 of 4, bulletins 1 of 1, rates 2 of 2, grievance policy 1 of 1.

By file format: text PDF 22 of 23, Word 4 of 4, scanned PDF 1 of 1, spreadsheet 1 of 1, plain text 1 of 1. The last three have one question each, so they show only that the path works. Field notes, letters, chats and recordings are found by claim number and not by search, so they are covered by the kit scenarios and not by this table.

The miss: "A car has run far more kilometres than usual. Who must see the claim first?" should find manual section 4.6 on high-use vehicles. When a claim number is given, the referral check covers this rule.

## Our own tests

71 questions in `eval/questions.jsonl`: rewordings, Hinglish, follow-ups, access attempts, other claims, and things the data does not answer. Expected answers were taken from the documents and the database.

```bash
python eval/run_local.py eval/questions.jsonl eval/key.jsonl    # our 71 questions
python eval/run_local.py                                        # the 53 kit questions
python eval/test_rules.py                                       # rules, and all 815 stored payouts
```

The first run got 48 of 61. The final run got 61, after we fixed what those failures showed, so 61 is no longer a result on unseen questions. One of the 13 failures was partly our own mistake: the key expected the wrong approver, and we corrected the key.

**Second round, after deployment.** We asked the live assistant 28 more questions it had never seen, and judged the answers by hand against the database and documents. 26 were right. The other two ("I had an accident 5 days ago, am I too late to report it?") gave the right rule but not a yes or no. We fixed that kind of question and added seven tests. Adding them caught a mistake in the fix itself, an answer about tyres that had flipped, before it was released. 26 of 28 is our best estimate for new wordings.

## One improvement you can measure

| What changed | Before | After | Kept? |
|---|---|---|---|
| Metadata filter before hybrid search | clause first in 14 of 30 | 22 of 30 | Yes |
| Loosened routing checks, better fallback and one new skill | 48 of 61 own questions | 61 of 61 | Yes |

## Changed data

With a copy of the data in which claims, part costs and labour rates were changed and three documents removed, the answers followed: 70 waiting claims became 60, a payout was recalculated, the labour rate doubled, and the photo limit went back to the older ₹50,000 rule when its circular was gone.

## With a language model

With Gemini connected, the kit questions score 53 of 53 and our own 61 of 61. Most of them are answered by code, so only a few reach the model. We therefore also asked eight new document questions and read the answers: all three Gemini models in the chain gave sound answers and did not guess on the two that the data does not cover. Most took 1 to 3 seconds, the slowest 8. When a model is overloaded the next one is tried, and the slowest answer we saw in that case took 16 seconds.

| Model | Result on the free tier on 19 December |
|---|---|
| `gemini-flash-lite-latest` | Fast, with an occasional overload error |
| `gemini-3-flash-preview`, `gemini-3.1-flash-lite` (backups) | Fast |
| `gemini-flash-latest` | Timed out or failed on nearly every call, so it was dropped |

## Answer time on the live service

Answers that come from code take about 0.2 to 0.5 seconds, measured from a laptop. Answers that Gemini writes took 0.8 to 9.8 seconds. The slow ones miss the 5-second target in the PRD; the time depends on how busy the free tier is.

## A failure on the morning of 19 December

All three Gemini models began refusing the key with error 402, "payment required", so document answers on the live site fell back to quoted clauses. Groq `openai/gpt-oss-20b`, which answered 6 of 6 test questions correctly in under 2 seconds, now comes first. A model that reports no credit or quota is skipped for an hour instead of being retried on every question.

## Not measured

Speech recognition accuracy.
