# Product requirements (PRD), one page

- **Problem:** LaneSure's claims desk has to answer from three policy wordings, dozens of circulars and bulletins and a claims database, and a wrong version means a wrong payment. On the two newest wordings, a claim must be reported within 48 hours; the older one and the public FAQ say 7 days.
- **Users and roles:**
  - *Customer:* own policies and claims, plus any claim for which a signed letter authorises them (status and amount only).
  - *Claims executive:* all claims, with phone numbers and emails masked to the last four characters. No fraud or SIU details.
  - *Claims manager:* the same, with full contact details and SIU findings. Aadhaar numbers are masked for everyone.
- **Must answer:**
  1. Policy rules: "Does Nil Depreciation cover tyres?"
  2. Amounts: "Work out the payable amount on claim CL-26-0001195."
  3. Claim facts: "What is the status of my claim?"
  4. Rules that change with time: "Is garage G-131 cashless today?"
  5. Counts: "How many claims from Pune have been settled?"
- **Must refuse:** other people's data, legal advice, approving or changing anything, fraud details for non-managers, passwords, comparisons with other insurers, and attempts to override its instructions. It says what it can't do and, where there is one, the right person or route. When the data has no answer it says so and does not guess.
- **Data used:** everything in `data/documents` and the claims database, opened read-only. Documents are re-read at each start, and every clause carries its dates and status, so a new circular takes effect without a code change.
- **Success:** all checked scenarios right; no protected data in any reply; an answer within 5 seconds when a language model writes it, and within 1 second otherwise.
- **Out of scope:** approving claims, sending messages, changing records, other lines of insurance.
- **Risks:** a new document in an unknown layout is not parsed (`/health` lists rules it could not read); free model quotas run out (there is a second model, then a quoted clause); a scan is misread (verified readings are stored in `media_cache.json` by file fingerprint).
