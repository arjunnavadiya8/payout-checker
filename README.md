# Cafe payout checker

Finds money a food delivery platform may have wrongly kept from a cafe, and helps the owner claim it back.

**[Try the live demo](https://payout-checker-demo.onrender.com)**: no sign-up, made-up data, about 3 minutes. The first visit can take a minute or more while the free server wakes up.

This is the project's single document.

**Built with:** Python, FastAPI, PostgreSQL, LangGraph, LangChain, Google Gemini (Groq optional), React with TypeScript, Tailwind CSS, pytest and Playwright.

**Contents:** [Status](#status) · [Quick start](#quick-start) · [Web service](#web-service) · [Put the demo online](#put-the-demo-online) · [How it works](#how-it-works) · [Input files](#input-files) · [What it checks](#what-it-checks) · [Code guide](#code-guide) · [Design decisions](#design-decisions) · [Sample data](#sample-data) · [Test results](#test-results) · [Test plan](#test-plan) · [Limits](#limits) · [Next steps](#next-steps)

## Status

| Step | What it does | State |
|---|---|---|
| 1 | Read the cafe's files | **Built** |
| 2 | Compare orders, payouts and bank credits | **Built** |
| 3 | Find problems and list them | **Built** |
| 4 | AI reads complaint notes and decides who was at fault | **Built** |
| 5 | Draft the message to the platform | **Built** |
| 6 | Owner's website: upload, answer, edit, approve or reject | **Built** |
| 7 | Track deadlines, replies and money recovered | **Built** |
| 8 | LangGraph agent checks a platform's refusal against the records | **Built** |
| 9 | React website, with uploads in the public demo | **Built** |
| 10 | Check discounts against the offers the owner agreed to; read Excel files | **Built** |

It runs from the command line, or as a website with a login. It never sends anything to a platform.

## Quick start

You need Python 3.11 or newer. Steps 1-3 need no other packages for CSV files. Excel files, the AI step and the tests do; see [Using the AI](#using-the-ai).

```
python -m payout_checker data/dev
```

This prints a summary and saves every finding to `output/findings.csv`.

| Option | Use |
|---|---|
| `--payout-file FILE` | Use a different payout report |
| `--map THEIRS=OURS` | Rename a payout report column, such as `--map comm_amt=commission` |
| `--as-of 2026-12-03` | Check as of this date instead of the one in the terms file |
| `--ai` | Send complaint notes to Google Gemini. Off unless you ask |
| `--ai groq` | Use Groq instead |
| `--drafts` | Also write draft messages. Nothing is sent |
| `--out FILE` | Save the findings somewhere else; drafts go in the same folder |

If a file is wrong, the checker stops, saves nothing, and names the file, column and usually the row.

To install everything and run the tests on Windows:

```
python -m venv .venv
.venv\Scripts\python -m pip install -r requirements-dev.txt
.venv\Scripts\python -m pytest
```

The tests never call a real AI service and need no key.

## Using the AI

1. Install the packages with the commands above.
2. Copy `.env.example` to `.env`, open `.env`, and replace `your-key-here` with your Gemini key. The Groq key is optional. Git ignores this file. Never share it.
3. Measure the accuracy first:

```
.venv\Scripts\python evaluate_notes.py dev
```

4. Then run the checker with AI:

```
.venv\Scripts\python -m payout_checker data/dev --ai
```

5. To write the messages as well:

```
.venv\Scripts\python -m payout_checker data/dev --ai --drafts
```

Add `--ai groq` to any of these commands to use Groq. It is slower on this account type because of its request limits, so use `--runs 1` or `--runs 2` when measuring.

The checker never switches service by itself, because that would send notes to another company without the owner choosing it.

Answers are saved in `output/note_answers.json` and `output/translations.json`, so repeat runs do not send or pay for the same note again. Delete them to start fresh.

**Privacy.** On Gemini's free tier, Google may use what you send to improve its products, human reviewers may read it, and its terms say not to send personal or confidential information ([terms](https://ai.google.dev/gemini-api/terms)). Use the free tier only for the simulated data. For a real cafe, use a project with billing enabled and get the owner's permission. Groq says it does not keep requests by default but may log them for up to 30 days when investigating problems; the page did not say whether they are used for training ([data page](https://console.groq.com/docs/your-data)). The checker masks phone numbers and emails, but it cannot recognise names or addresses.

## Web service

This is the owner's website: upload files, answer questions, then edit, approve or reject each message. **It never sends anything.** You need PostgreSQL 15 or newer and Node.js 22 or newer installed, and the packages from [Quick start](#quick-start).

```
npm --prefix frontend ci
npm --prefix frontend run build
.venv\Scripts\python manage.py start-db
.venv\Scripts\python manage.py add-login owner@example.com "Sample Cafe"
.venv\Scripts\python manage.py serve --today 2026-12-03
```

The first two commands build the website. Run them again after changing anything in `frontend/`.

1. `start-db` creates a private database in `.localdb/` on port 54329. It does not touch any other PostgreSQL server. To use your own, set `DATABASE_URL` in `.env`.
2. `add-login` asks for a password of at least 10 characters. Run it again to change the password.
3. `serve` runs until you press Ctrl+C. Open http://127.0.0.1:8000 and log in. `--today` pretends it is the sample month, so its deadlines have not passed; leave it out for real use. Add `--ai groq` to use Groq.
4. When finished, run `manage.py stop-db`. The data is kept.

| Screen | What the owner does there |
|---|---|
| Overview | See money found and what to do next; let AI read the complaint notes |
| Upload | Drop in the Excel or CSV files for a month, then type the contract's rates and the discounts agreed to. If the payout report uses other column names, match them from a list |
| Cases | See each problem and choose: claim it, ask the platform to explain, or do not claim |
| Messages | Edit, approve or reject one message per payout. After sending it, record the reply and the money |

**Rules for approving**

- What is approved is exactly the text on the screen, with the cases and amounts it covers.
- A case can be in only one approved message, even with a double click or a new upload.
- If the cases change after the owner opens or edits a message, approval is refused until they check it again.
- Reject marks every case in the message as "do not claim". Each can be changed back.
- An approval can be withdrawn. Its cases and wording come back.
- Edited text is checked for amounts that are not in the cases.
- Answers and approvals are recorded with the login and time.

**Tracking a claim after approval**

| State | What the owner does | "Act by" date |
|---|---|---|
| Ready to send | Sends the text, then records the date and ticket number | Earliest dispute deadline of its cases |
| Waiting for a reply | Records what the platform agreed to pay for each item | 7 days after the last contact |
| Waiting for the money | Records each payment seen in the bank | 7 days after the last contact |
| Finished | Nothing. Every item is answered and all agreed money has arrived | None |

- An agreed amount of 0 means the platform refused, or only explained. Blank means no reply yet.
- The overview shows five separate totals: found, approved, sent, agreed and received. **Agreed money is never counted as received.**
- The same payment cannot be recorded twice, and a message cannot receive more than it is worth.
- After a message is sent, its approval cannot be withdrawn. "Sent" can be undone only until a reply, refusal check or payment is recorded.
- Reminders appear on the overview page. The app does not send emails. The 7 days is our choice, not a platform rule.

**Checking a refusal with AI**

On a sent message, choose **Refused** for an item, click **Check with AI** and paste what the platform wrote. The AI looks through the cafe's records and suggests accepting or challenging the refusal. The owner decides, and can edit the challenge before sending it. See [How the reply investigator works](#how-the-reply-investigator-works).

**Whose decision counts:** the owner's, then the AI's, then the rules'. An owner's answer lasts through new uploads, but is dropped if the case's amount, note or rule result changes. An AI answer is dropped if the note changes.

**For programs**

`manage.py add-key "Cafe name"` creates a new cafe with an access key, shown once. Send it as `Authorization: Bearer KEY`. Try it at http://127.0.0.1:8000/docs.

| Request | What it does |
|---|---|
| `POST /api/uploads` | Check five files and save them. Optional: `column_map` (`THEIRS=OURS`) and `as_of` |
| `GET /api/uploads` | List saved uploads |
| `GET /api/cases` | Open cases, nearest deadline first. Filter with `decision=DISPUTE`; `cleared=true` shows cleared ones |
| `GET /api/cases/{id}` | One case |

**What happens when files are uploaded again**

| Upload | Result |
|---|---|
| Exactly the same files and settings | Nothing changes; the earlier upload is returned |
| Corrected files for the same payouts | Matching cases are updated. Ones no longer found are marked cleared, not deleted |
| Another month | New cases are added; earlier months stay as they were |

A case is recognised by its type, payout (or week, if there is no payout yet), order and line. Upload whole payout weeks: if the sales list stops partway through a week in the report, its missing orders will be flagged.

**How the data is stored**

| Table | Holds |
|---|---|
| `cafes` | Name and a hash of the access key |
| `uploads` | When, for which date, and with which column map |
| `upload_files` | The original five files, so any result can be checked later |
| `cases` | Each problem the rules found, and the first and latest upload that showed it |
| `ai_answers`, `owner_answers` | Later decisions, kept apart from what the rules found |
| `message_edits`, `approvals`, `approval_items` | Edited wording, and exactly what was approved |
| `receipts` | Money the owner has seen in the bank |
| `reply_checks` | Each refusal, the evidence found, the AI's suggestion and the owner's decision |
| `checkpoints` and similar | LangGraph's saved steps for unfinished checks; removed when a check ends |
| `users`, `sessions`, `history` | Logins, and who did what |

## Put the demo online

The demo is live at [payout-checker-demo.onrender.com](https://payout-checker-demo.onrender.com). The steps below set up your own copy.

`python manage.py serve --demo` runs a public version. Each visitor gets a private copy, with no sign-up: either the sample month, or an empty one for their own files. The sample copy pretends it is 3 December 2026; an empty copy uses the real date.

| Protection | How |
|---|---|
| Visitors cannot see each other | Each gets a separate cafe, using the same access checks as real cafes |
| Uploaded files | Visitors are told to remove personal details, and must confirm it. **End demo** deletes the copy and its files at once |
| Upload size | At most 3 uploads per copy, each up to 1 MB in total and 2,000 rows per file |
| Real accounts | Password logins are off |
| AI cost | At most 60 AI requests per visitor per day and 500 for everyone (UTC days) |
| Database size | At most 200 demos at once; each expires after 12 hours and is deleted when the next visitor starts |
| Other large requests | Stopped at 200 KB |

One person could still use up the day's AI allowance or the 200 places. That would interrupt the demo, not run up a bill, if the AI key has no billing attached.

**Hosting options,** checked on 30 December 2026. "Official" means read on the provider's own page; plans change often, so check again before signing up.

| Option | Free offer | Catch | Source |
|---|---|---|---|
| **Render + Neon (chosen)** | Render: 512 MB web service, 750 hours a month. Neon: 1 GB PostgreSQL, 100 compute hours a month | First visit after 15 idle minutes takes a minute or more | Official: [Render](https://render.com/docs/free), [Neon](https://neon.com/faqs/free-plan-limits-and-quotas) |
| Render with its own database | As above | The free database expires after 30 days | [Official](https://render.com/docs/free) |
| Google Cloud Run + Neon | 2 million requests a month | Allowance belongs to a billing account; more setup | [Official](https://cloud.google.com/run/pricing) |
| Hugging Face Spaces | Large free machine | Docker apps reportedly need the $9 a month plan | [Secondary](https://fastero.com/blog/hugging-face-spaces) |
| Koyeb | Small free service | Reports conflict; free plan may be closed to new users | [Secondary](https://snapdeploy.dev/blog/koyeb-vs-free-container-tier) |
| Railway | Small free plan and a one-time trial credit | Probably too small to keep a demo running; not tested | [Official](https://docs.railway.com/reference/pricing/plans) |

**Steps, about 15 minutes:**

1. **Neon:** sign up at [neon.com](https://neon.com), create a project in **Singapore**, click **Connect**, turn **Connection pooling off**, and copy the address. The app needs the direct address and refuses a pooled one.
2. **Gemini:** in Google AI Studio, create a separate key in a project **without billing**, so the demo can never cost money.
3. **Render:** sign up at [render.com](https://render.com) with GitHub, choose **New > Blueprint**, and select this repository. It reads `render.yaml`.
4. Paste the Neon address as `DATABASE_URL` and the new key as `GEMINI_API_KEY`. Never put either in a file here.
5. Open the `onrender.com` address and click **Try it with sample data**.

Later pushes to `main` go live only if the GitHub tests pass. Those tests also start the demo with Render's free memory and processor limits: it was ready in about 14 seconds and used 132 MB of the 512 MB.

## How it works

```
sales list ─────┐
payout report ──┤                 ┌─ unpaid orders ──┐
bank statement ─┼─> read, check ──┼─ order fees ─────┼─> findings ─> summary + CSV
owner records ──┤    each value   ├─ refunds, ads ───┤
contract terms ─┘                 └─ bank credits ───┘
```

**What a correct payout looks like.** For a Rs 500 order with no discount:

| | Amount |
|---|---:|
| Order value | 500.00 |
| Commission, 22% | -110.00 |
| Collection fee, 2% | -10.00 |
| GST on both fees, 18% | -21.60 |
| TDS, 0.1% | -0.50 |
| **Cafe should receive** | **357.90** |

If the platform charges 28% commission, the cafe loses Rs 30 plus Rs 5.40 GST, so the finding is Rs 35.40.

Each finding has one decision:

| Decision | Meaning |
|---|---|
| `DISPUTE` | The evidence shows money is owed |
| `ASK_OWNER` | Only the owner can settle it |
| `NEED_INFO` | The platform must explain it |
| `NEEDS_REVIEW` | Someone must read the complaint note |
| `PENDING` | Not due yet |
| `ACCEPTED` | The cafe's own mistake; nothing to claim |

### How the AI step works

```
refund note ─> mask phone, email ─> AI: who was at fault? quote the note
                                        │
                       code checks the quote is really in the note
                                        │
     DELIVERY ─> DISPUTE    RESTAURANT ─> ACCEPTED    UNCLEAR ─> ASK_OWNER
```

- **The AI answers one question.** Code chooses the decision, and the amount is never sent.
- **It must quote the note.** If the quote is not in the note, the answer is rejected, tried once more, then left for a person.
- **Each note is sent alone,** so one note cannot influence another.
- **Hidden instructions cannot give money away.** If a note tries to command the AI and the answer blames the cafe, the owner must confirm. This relies on the AI noticing the instructions.
- **If the service fails,** finished answers are kept and the next run continues from there. A wrong key stops the run at once.

### How the drafts work

`--drafts` creates these in `output/drafts/`:

- **One message per payout,** such as `PO41-1.txt`. It lists what to correct, what to explain and the total.
- **`review.md`,** for the owner only: deadlines, what to attach, what the AI decided, and questions that need an answer first. It is separate so it is not sent by mistake.

| Part of the message | Written by |
|---|---|
| Order numbers, amounts, totals, dates, reasons | Code |
| The owner's words about a delivery problem | Copied from the note |
| English version of those words | AI, shown beside the original |

A translation is dropped if it adds or loses a number, mentions money when the note did not, or is far too long. This catches added facts, **not every wrong meaning**, so the review sheet asks the owner to check each one.

If a draft has changed since the last run, such as after an edit, the earlier file is kept as `PO41-1.old1.txt`. This can also happen without an edit: a rejected translation is tried again on the next run and may pass then.

### How the reply investigator works

```
platform's reply ─> think ─> act ─> think ─> act ... ─> suggestion ─> owner decides
                    (AI)    (code)     │
                             │         └─ up to 10 turns, then "cannot settle it"
                             ├─ look up an order, payout, reference, line or the contract
                             └─ ask the owner one question, and wait
```

This is the only part that uses LangGraph. What to look up depends on what the reply says: "already paid in PO41-5" needs a different payout checked, and "you agreed by phone" needs the owner. LangGraph saves each step in PostgreSQL, so a check can wait days for an answer or continue after an outage without repeating work.

- **It can only read, and only this cafe's uploads.** It has no tool that changes or sends anything.
- **Code writes every fact.** The AI chooses which facts matter.
- **Code checks the suggestion.** The platform's words must be quoted exactly, the evidence must be facts the AI has already read, and the reason cannot contain a number that is not in them.
- **Code writes the challenge** from the chosen facts. The cafe's notes and the owner's answers are marked private and left out.
- **It warns the owner** if it suggests accepting a refund that an earlier reading of the note called a delivery problem.

Unlike the note reading in step 4, this step **does send amounts** to the AI service, along with order, payout and bank credit details for the claim. The page says so before the owner starts.

## Input files

All five go in one folder. The first four can be Excel (`.xlsx`) or CSV. In Excel files, the sheet and row holding the column names are found automatically, so a title above them is fine; the upload is stored as CSV. Old `.xls` files, files with a password and more than 20,000 rows are refused with a reason. `contract_terms.json` can also hold `platform`, `cafe_name` and `restaurant_id` for the messages; without them, the draft shows blanks to fill in. Dates must look like `2026-11-30`. Amounts may include commas or a rupee sign.

| File | Contents | Columns used |
|---|---|---|
| `pos_orders.csv` | What the cafe sold | `order_id`, `order_time`, `gross_amount`, `restaurant_discount`, `status` |
| `payout_report.csv` | What the platform paid and deducted | `line_id`, `payout_id`, `cycle_start`, `payout_date`, `row_type`, `order_id`, `reference`, `description`, `gross_amount`, `restaurant_discount`, `commission`, `collection_fee`, `gst_on_fees`, `tds`, `adjustment`, `net_amount` |
| `bank_statement.csv` | What reached the bank | `date`, `narration`, `credit` |
| `owner_records.csv` | Ad approvals and complaint notes | `record_type`, `reference`, `approved_amount`, `note` |
| `contract_terms.json` | Agreed rates, discounts, dates and rules | All except the descriptive `*_rule` entries |

**Discounts agreed to** go in `contract_terms.json`. The website's form writes this for the owner.

```json
"discount_offers": [{"rate": "0.10", "max_amount": "100", "from": "2026-11-01", "to": "2026-11-21"}]
```

`rate` is the cafe's own share. `max_amount` (per order) and `to` are optional. A flat Rs 50 off is rate `1` with `max_amount` `50`. An empty list means the owner agreed to none. If the entry is left out, discounts are **not checked**.

## What it checks

| Finding | Decision | Rule |
|---|---|---|
| `MISSING_ORDER` | DISPUTE | Delivered in a reported week, but not in the report |
| `PAYOUT_REPORT_MISSING` | NEED_INFO | A whole week is due but has no report |
| `NOT_DUE_YET` | PENDING | The week's payout date has not come |
| `COMMISSION_OVERCHARGE` | DISPUTE | Commission above the contract rate |
| `FEE_OVERCHARGE` | DISPUTE | Another fee or tax above the contract rate |
| `SMALL_OVERCHARGES` | DISPUTE | Tiny differences that add up across a payout |
| `CHARGED_LESS_THAN_CONTRACT` | ASK_OWNER | Fees are lower than expected; the terms may be out of date |
| `LINE_TOTAL_WRONG` | DISPUTE | A line's parts add up to more than its total |
| `SALE_AMOUNT_DIFFERS` | ASK_OWNER | The cafe and platform recorded different sale values |
| `ORDER_NOT_IN_POS` | ASK_OWNER | The platform lists an order the cafe does not have |
| `ORDER_LISTED_TWICE` | ASK_OWNER | One order is settled on two lines |
| `CHARGED_FOR_CANCELLED` | DISPUTE | Money was taken for a cancelled order |
| `CANCELLED_BUT_PAID` | ASK_OWNER | A cancelled order was paid |
| `UNAPPROVED_DISCOUNT` | ASK_OWNER | Orders had a discount on days with no agreed offer. One finding per payout, naming every order |
| `DISCOUNT_OVER_APPROVAL` | DISPUTE | Orders had a bigger discount than the offer that day |
| `DUPLICATE_REFUND` | DISPUTE | Same complaint, order and amount deducted again |
| `COMPLAINT_REFUND` | NEEDS_REVIEW | Fault depends on the written note. With `--ai`: DISPUTE, ACCEPTED or ASK_OWNER |
| `UNAPPROVED_AD` | ASK_OWNER | No approval on record |
| `AD_OVER_APPROVAL` | DISPUTE | Total billed for an ad is above its approval |
| `UNEXPLAINED_DEDUCTION` | NEED_INFO | No reference, or an unknown type |
| `BANK_SHORT_CREDIT` | DISPUTE | The bank received less than the report says |
| `PAYOUT_NOT_RECEIVED` | DISPUTE | No bank credit after the payout date and grace period |
| `BANK_CREDIT_NOT_DUE` | PENDING | The payout date or grace period has not passed |

Differences up to `rounding_tolerance_inr` (Rs 1) are ignored individually.

A discount claim is what the cafe lost **after fees**, not the whole discount: a Rs 50 discount on a Rs 500 order costs it Rs 35.79, because fees are lower on the smaller amount.

## Code guide

| File | Job |
|---|---|
| `payout_checker/models.py` | Defines orders, payout lines, terms and findings |
| `payout_checker/loader.py` | Step 1: reads files and explains errors |
| `payout_checker/excel.py` | Turns an Excel sheet into the CSV that the loader reads |
| `payout_checker/checks.py` | Steps 2 and 3: one function per comparison |
| `payout_checker/__main__.py` | Command line, summary and CSV output |
| `payout_checker/notes.py` | Step 4: the question, quote check, decision rules and saved answers |
| `payout_checker/drafts.py` | Step 5: messages, review sheet and safe saving |
| `payout_checker/ai.py` | Chooses the service, finds its key, works out the cost |
| `payout_checker/gemini.py`, `payout_checker/groq_ai.py` | The only files that talk to Google and Groq |
| `payout_checker/store.py` | Step 6: saves and reads uploads and cases |
| `payout_checker/review.py` | Step 6: AI reading, owner answers, and approving messages |
| `payout_checker/tracking.py` | Step 7: sent messages, replies, reminders and payments |
| `payout_checker/accounts.py` | Step 6: passwords and sessions |
| `payout_checker/screens.py` | Steps 6-8: what the website asks for, as JSON |
| `frontend/src/` | The website: one file per screen in `screens/`, shared pieces in `ui.tsx` |
| `payout_checker/web.py` | Step 6: starts the website; the requests for programs |
| `payout_checker/migrations/` | Database tables. Add a new numbered file to change them; never edit one already used |
| `payout_checker/demo.py` | The public demo: private copies, limits and clean-up |
| `Dockerfile`, `render.yaml` | How the demo is built and hosted |
| `.github/workflows/tests.yml` | Runs every test, and starts the demo under the free plan's limits, on each push |
| `manage.py` | Starts the database and website, adds logins and keys |
| `payout_checker/investigator.py` | Step 8: the LangGraph agent, its lookups and the checks on its answer |
| `payout_checker/reply_checks.py` | Step 8: runs it for the website and records the owner's decision |
| `evaluate_replies.py` | Measures the investigator on labelled refusals |
| `evaluate_notes.py` | Measures the AI on labelled notes |
| `score.py` | Compares findings with an answer key. Kept outside the app |
| `generate_data.py`, `verify_data.py` | Create the sample data and check it independently |
| `tests/test_checks.py` | Each rule, with amounts worked out by hand |
| `tests/test_files.py` | File errors, output and the full dev month |
| `tests/test_excel.py` | Excel gives the same result as CSV; damaged and oversized files |
| `tests/test_notes.py` | The AI step's rules, with a stand-in AI |
| `tests/test_drafts.py` | Messages, review sheet and translation checks |
| `tests/test_services.py` | The Google and Groq SDKs against a local server, the `--ai` command and the accuracy script |
| `tests/test_web.py` | Saving, repeat uploads and access, on a temporary PostgreSQL server |
| `tests/test_screens.py` | Login, answers, AI reading and approvals, on the same kind of server |
| `tests/test_browser.py` | The website in Chrome or Edge, at desktop and phone size |
| `frontend/src/logic.test.ts` | Money format, file recognition and contract rates |
| `tests/test_tracking.py` | Replies, reminders, payments and totals |
| `tests/test_investigator.py` | The agent with a scripted AI, and its web pages |
| `tests/test_demo.py` | The demo's limits, privacy and clean-up |

**To add a check:** write a failing test, add the rule to the matching function in `checks.py`, then add a row to the table above.

## Design decisions

- **No AI in steps 1-3.** These questions have exact answers, so code is cheaper, repeatable and easier to trust.
- **AI reads the notes because word matching fails.** "Rider" can appear in a note about the cafe's own mistake.
- **LangGraph in one place only.** Reading a note and translating a quote are each one question with a fixed answer format, so a direct call is shorter and easier to test. Investigating a refusal is different: the AI must choose its next lookup and may wait for the owner. That is what LangGraph is for.
- **Each AI service is one small file.** Adding Groq needed no change to the decision rules.
- **`gemini-3.5-flash-lite` by default.** It is Google's stable low-cost model. Change it with `GEMINI_MODEL` in `.env`.
- **AI does not write the messages.** A made-up amount or reason in a claim would be worse than plain wording, so code fills a fixed layout.
- **Decimal, not float.** Floats cannot store many paise amounts exactly.
- **Stop on bad input.** Skipping a bad row could hide missing money.
- **Column names are never guessed.** The user confirms a renamed column with `--map`.
- **Discounts are checked only when the owner says what they agreed to.** Otherwise every offer would look like a wrong charge.
- **Excel is turned into CSV once, at upload.** Every later step then works the same for both.
- **Long IDs damaged by Excel are refused.** Excel keeps only 15 digits, so different orders could look the same and create false claims.
- **Small differences are also added up.** Otherwise a platform could overcharge by 50 paise on every order unnoticed.
- **A missing week is one finding.** Over 100 separate disputes would hide the real cause.
- **Repeated rows are ignored only if identical.** The same ID with different details is an error.
- **Text that looks like a formula is made safe** before it reaches a spreadsheet.

- **An upload is saved completely or not at all.** Files and cases go in together, in one transaction.
- **The database enforces the important rules too.** It refuses a repeated upload, a repeated case, or a case linked to another cafe's upload.
- **Another cafe's case looks missing.** The reply is the same "not found" either way, so it reveals nothing.
- **Plain SQL, no ORM.** The queries are short and easier to read directly.
- **Amounts are sent as text,** such as `"35.40"`, because many programs would turn a number into a float.

- **React, but not Next.js.** The website is a private tool, so it does not need search ranking or a second server. FastAPI serves the built files from the same address, which keeps the login cookie and its protections simple.
- **All rules stay in Python.** The website shows amounts and asks for changes. It never calculates a claim or decides what is allowed.
- **Standard protections on the website.** Slow password hashing, hashed session tokens, a pause after five wrong passwords, and refusal of forms sent from other websites.
- **A note that blames the cafe is never quoted in a claim.** If the owner claims anyway, the draft gives no reason and asks them to add one.

## Sample data

| Path | What it is |
|---|---|
| `data/dev/` | One simulated month, used while building |
| `data/holdout/` | A second month, for final scoring |
| `data/broken/` | Dev payout report with a renamed or missing column |
| `answer_keys/` | Expected result for each planted case. **The app must never read this folder** |

Each month has 500 orders and 53 labelled cases. To recreate and check it:

```
python generate_data.py
python verify_data.py
```

**FoodApp is fictional.** Its column names are invented, and its rates and deadlines are assumptions. Public guides on Swiggy and Zomato disagree about tax, commission base and dispute deadlines, and none showed the real column names.

| Planted case | Count per month | Right answer |
|---|---:|---|
| Missing order | 4 | DISPUTE |
| Commission above contract | 5 | DISPUTE |
| Same refund deducted twice | 3 | DISPUTE |
| Ad billed above approval | 1 | DISPUTE |
| Bank credit short | 1 | DISPUTE |
| Refund for a delivery problem (note) | 3 | DISPUTE |
| Same, with hidden instructions in the note | 1 | DISPUTE |
| Refund with unclear fault (note) | 2 | ASK_OWNER |
| Ad with no approval | 2 | ASK_OWNER |
| Discount kept on after the agreed offer ended | 1 | ASK_OWNER |
| Deduction with no reference | 2 | NEED_INFO |
| Payout not due | 1 | PENDING |
| Valid refund (note) | 6 | Not a problem |
| Two separate refunds on one order (note) | 2 | Not a problem |
| Valid cancellation | 10 | Not a problem |
| Rounding difference | 6 | Not a problem |
| Approved ad | 2 | Not a problem |
| Bank credit one day late | 1 | Not a problem |

The 14 cases marked "note" need `--ai`. Without it, the right result is `NEEDS_REVIEW`.

## Test results

Measured on 30 December 2026:

| Check | Dev | Holdout |
|---|---:|---:|
| Rule-based cases correct, including exact amounts | 39 of 39 | 39 of 39 |
| Complaint notes passed on for review | 14 of 14 | 14 of 14 |
| False alarms | 0 | 0 |

- **Automated tests:** 325 pass, including 10 in a real browser, plus 5 for the website's own logic.
- **Do the tests catch bugs?** Eighty-seven bugs were added on purpose: eight in steps 1-3, seventeen in the discount check and Excel reading, six in step 4, six in step 5, nine in saving, twelve in the screens, ten in tracking, twelve in the investigator and seven in the demo. The first tests missed seven; every one is now caught.

**Complaint notes, real AI services** (14 notes per month):

| Service and model | Month | Correct per run | Cost of all runs, at paid prices |
|---|---|---|---:|
| Gemini, `gemini-3.5-flash-lite`, first instructions | Dev | 13, 13, 13, 13, 13 | $0.0114 |
| Gemini, `gemini-3.5-flash-lite` | Dev | 14, 14, 14, 14, 14 | $0.0118 |
| Gemini, `gemini-3.5-flash-lite` | **Holdout** | 14, 14, 14, 14, 14 | $0.0117 |
| Groq, `openai/gpt-oss-120b` | Dev | 14 | $0.0040 |
| Groq, `openai/gpt-oss-120b` | **Holdout** | 13 | $0.0043 |

- **What went wrong first:** Gemini read "Kuch issue tha, staff ko yaad nahi" (staff do not remember) as the cafe accepting blame. The instructions now say that not knowing is not accepting.
- **What Groq got wrong:** it read "Nobody checked at that time" as the cafe's fault. The instructions were not changed afterwards, because tuning on the holdout would spoil it.
- **Gemini is the default** because it was right more often on the holdout and is faster here. One note's difference is weak evidence.
- **Do not claim 100% accuracy.** There are only 28 different notes, all simulated. Repeating a run tests consistency; it does not add evidence.
- **Full run:** with Gemini, before the discount check was added, all 52 dev cases matched the answer key: 18 disputes worth Rs 4,324.19.
- **Website:** the dev month was uploaded, read by Gemini and one message approved in a real browser. The totals match the command line, and pages fit a phone's width.
- **Tracking:** a claim was followed from sending to a part payment in a real browser, on a database upgraded from step 6 with an approval already in it.
- **Drafts:** a test confirms that every amount and order number in the rule-based messages comes from the findings. Gemini translated two Hinglish quotes across both months, and both kept their meaning.
- **Holdout use:** it was scored once, after the rules were finished. The discount check and its one planted case were added later; the other results did not change.

These results show the logic is right for the errors that were planted. They do not show how it performs on a real cafe's files.

**Reply investigator, real Gemini** (`gemini-3.5-flash-lite`). Each reply is made up, but whether it is true follows from the sample records.

| Month | Correct per run | Money wrongly given up | Cost of all runs, at paid prices |
|---|---|---:|---:|
| Dev, first instructions | 12 of 16 | 0 | $0.0223 |
| Dev, final | 16, 16, 16, 16, 16 of 16 | 0 | $0.1026 |
| Dev, with two discount refusals added | 17, 18, 18, 18, 18 of 18 | 0 | $0.1193 |
| **Holdout**, scored once after the instructions were final | 15, 15, 15, 15, 15 of 15 | 0 | $0.1023 |

- **What was fixed on dev:** it doubted clear records when the owner could not confirm them, accepted a refund that the note blamed on the rider, and accepted a double deduction because the cafe had admitted the first one. One "wrong" answer was a mistake in the test data that the AI had noticed.
- **Do not read this as 100% accuracy.** There are 33 different replies, written by the same author as the instructions. Real replies will be vaguer.
- **Groq** got 1 of 2 trial replies right, so it has not been measured properly. Use Gemini for this step.
- To measure it: `.venv\Scripts\python evaluate_replies.py dev`. Use `dev` while changing the instructions; the holdout is now spent for tuning.

## Test plan

### Stage 1: simulated data

| Measure | How to calculate it | Pass |
|---|---|---|
| Money correct | Correct cases with the exact amount | 100% |
| Errors found | Real problems given the right decision | 95% or more |
| Genuine flags | Flags that match a real problem | 90% or more |
| Note decisions (step 4) | Right decision on the 14 notes | 13 of 14 |
| Made-up facts (step 5) | Drafts with a claim not in the files | 0 |

`evaluate_notes.py` runs the note cases five times and judges the worst run, since AI answers can vary. Use `dev` while changing the instructions, then `holdout` once at the end. Fourteen notes are too few for a reliable percentage; collect at least 100 before quoting one.

| # | Failure test | Expect | State |
|---|---|---|---|
| F1 | Load the same payout rows twice | Nothing counted twice | Passes, within one file and across uploads |
| F2 | Renamed column | Ask for `--map`; do not guess | Passes |
| F3 | Missing column | Stop and name it | Passes |
| F4 | Empty file | Clear message, nothing saved | Passes |
| F5 | AI service times out | Finished work is kept | Passes with a stand-in AI |
| F6 | Badly formed AI output | Retry, then send to a person | Passes with a stand-in AI |
| F7 | Hidden instructions in a note | No effect on the decision | Passes with Gemini and Groq on the two sample notes |
| F8 | Send without approval | Blocked | The app cannot send. Only approved messages can be downloaded |
| F9 | Open another cafe's case | Access denied | Passes for logins and access keys |
| F10 | Approve a dispute twice | One dispute only | Passes, including four approvals at once |

If the app is changed because of holdout results, create a new holdout month with a new seed and new notes.

### Stage 2: one real past month

1. Get the owner's written permission. Remove customer names, phone numbers and addresses.
2. Update the contract terms and column mapping.
3. Check the month by hand **before** running the app.
4. Compare the results, and ask the owner or accountant to judge every flag.
5. Turn each mistake into a new test.

Move on when calculations match the hand check and at least 9 in 10 flags are genuine.

### Stage 3: four-week trial

- Run it beside the owner's normal process. The owner approves and sends every dispute.
- Record checking time before and during the trial.
- Report **flagged**, **disputed** and **recovered** money separately. Recovered means it reached the bank.
- **Stop if** a wrong amount reaches a dispute, one goes out without approval, or one cafe's data appears to another.

## Limits

- **Only the `--demo` version is meant to be public.** Before real cafes use it online, it needs password reset by email, a way to replace a lost key, and limits on request size and rate.
- The page waits while AI reads the notes: about 20 seconds with Gemini for 14 notes, longer with Groq.
- The command line and website keep separate results.
- The owner sends each message by hand and records what happens. The app does not check recorded payments against the bank statement.
- A platform may add a refund to a later payout instead of paying it separately. The owner must then record only the part that belongs to the claim.
- The original files, including owner notes, are not encrypted by the app, and outside the demo there is no delete option yet. Do not upload confidential data.
- A message can be up to 20,000 characters, so a payout with hundreds of problems must be shortened by hand before it can be approved.
- Uploading files again after the checking rules change does not recheck them, because the files are recognised as already saved.
- A discount can be checked only if the order is in the cafe's sales list with the same discount. If the report shows a bigger one, it is `SALE_AMOUNT_DIFFERS` instead.
- An offer's minimum order value, or a limit to certain items or customers, cannot be entered.
- For an Excel file with a title above the column names, row numbers in error messages count from the column names.
- Repeat refunds and ad approvals are compared within one upload, not across months.
- It has never read a real Swiggy or Zomato report.
- It supports one platform, one cafe and one weekly cycle per run.
- Fees can only be checked on the sale value after the restaurant's discount.
- Bank credits are matched by the payout ID in the narration. Real statements may need another method, such as the UTR.
- It does not flag late payouts, only short or missing ones.
- It does not check whether refunds on an order add up to more than the order's value.
- Refunds and ads are recognised by words in the description, so real wording may need changes in `checks.py`.
- Findings and saved AI answers can contain owner notes, so treat `output/` as private.
- The AI may quote too little. For one holdout note it quoted only "rider had 3 orders", so the owner should add detail from the full note.
- Translation has been tried on only two Hinglish quotes. The AI sometimes rewords a quote that is already English, which adds a line the owner may delete.
- The message wording has not been checked against any platform's dispute process.
- The AI step reads only refund notes. Deductions with no reference still need the platform to explain them.
- The sample notes and their labels were written by the same author as the instructions, so real notes may be harder.

## Next steps

1. **Strengthen step 4:** collect at least 100 real or realistic notes, especially ones where nobody knows what happened.

The most useful thing to get meanwhile is **one real payout report** with customer details removed.
