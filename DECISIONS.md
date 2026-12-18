# Decision log

## Decision 1: Filter by version, date and status before searching
- **Context:** wording versions 3, 4 and 5 are almost the same text, and drafts and withdrawn circulars look like real ones. Similarity cannot tell them apart.
- **Options:** rank better with a reranker; put dates in the prompt and let the model choose; tag every clause and filter first.
- **Chosen because:** on 30 retrieval questions the filter raised the deciding clause in first place from 14 to 22, and in the first five from 27 to 29.
- **Trade-off:** each kind of document needs its own parser to find its dates and status.
- **Revisit when:** documents arrive in layouts that the parsers do not know.

## Decision 2: Work out amounts in code, not with the language model
- **Context:** a payout has up to seven steps in a fixed order, and one slip gives a wrong amount.
- **Options:** give the model the clauses and let it calculate; let the model write code; a fixed calculator that reads its rates from the documents.
- **Chosen because:** the calculator reproduces all 815 payouts stored in the database, and it can show each step.
- **Trade-off:** a new kind of cover needs new code.
- **Revisit when:** LaneSure adds a product whose steps differ.

## Decision 3: Keep access rules outside the language model
- **Context:** the records contain instructions planted to trick an assistant, and customers may ask about other people.
- **Options:** rules in the prompt; a second model as a checker; checks in code before anything is fetched and again on the reply.
- **Chosen because:** what the model never receives it cannot reveal. Every access question in `eval/` passes, and refusals are decided before a model is called.
- **Trade-off:** the word patterns can decline an unusual harmless question.
- **Revisit when:** logs show false refusals.

## Decision 4: Choose the skill by meaning, with a loose word check
- **Context:** judges and customers reword questions. Strict word patterns missed 13 of our 61 questions on the first run.
- **Options:** a language model for every routing step; word patterns only; the nearest example by embedding, with a loose check.
- **Chosen because:** it costs no model quota, takes milliseconds, and all 61 questions passed once the checks were loosened and the fallback was improved.
- **Trade-off:** a question close to two skills can go to the wrong one, so each skill may pass a question on to document search.
- **Revisit when:** there is a model quota large enough to route with.

## Decision 5: The manual cannot reduce what the wording covers
- **Context:** the manual puts ₹50,000 on Engine Protect, and the add-on wording has no such limit.
- **Options:** quote the most specific text; quote the newest; follow the order of authority.
- **Chosen because:** the wording is the contract with the customer. Staff are told that the manual differs.
- **Trade-off:** desk staff may see an answer that disagrees with their manual.
- **Revisit when:** LaneSure issues a wording that contains the limit.
