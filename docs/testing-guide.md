# Testing guide

How RideDesk works, how to run it with sample data, and how to test each screen. Written for a tester who has never seen the code. Each test step gives an action, then the result to expect.

The business in this repo, "Example Car Service", is made up, and so is every customer and driver in the sample data.

## Contents

1. [How RideDesk works](#how-ridedesk-works)
2. [Running it](#running-it)
3. [AI on or off](#ai-on-or-off)
4. [What the sample data contains](#what-the-sample-data-contains)
5. [Test walkthrough](#test-walkthrough)
6. [Resetting](#resetting)

## How RideDesk works

### The pieces

- **The API** (FastAPI, Python) holds every rule: pricing, the calendar, flags, payments, messages, reports. Its docs are at <http://localhost:8000/v1/docs> when it runs locally.
- **The dashboard** (Angular) is the owner's app, made for a phone. It runs at <http://localhost:4200>.
- **The booking widget** is one script and one HTML element that a business puts on its own website. Customers use it to get a price estimate and send a request.
- **The database** (Postgres) stores everything. It is also the calendar: a time is busy when a confirmed booking covers it.

Email, SMS, maps, card payments and the AI model each sit behind an adapter with a mock. Locally every one runs on its mock, so nothing leaves your machine and no key is needed. The diagram is in the README's [Architecture](../README.md#architecture) section.

### The life of a booking

1. **Online request.** A customer fills in the widget, sees an estimate and sends it. The booking is saved as Requested. Nothing is sent to the customer yet.
2. **Inbox.** The owner sees the request with its flags (things that need a look, such as a large group) and the exact confirmation that approval will send.
3. **Approval.** The owner approves, edits then approves, or declines. Only approval sends anything: the confirmation email, with payment instructions. Declining sends nothing.
4. **Phone bookings** skip the inbox. The owner enters them, and they are saved as Confirmed.
5. **Driver.** The owner assigns a driver and can send him the ride details by text or email. A ride within 24 hours that has no driver shows "Needs a driver".
6. **Payment.** Zelle, Cash App and cash are marked paid by hand. Cards go through Stripe, which is off by default.
7. **Reminder.** Before the ride, a reminder waits in the inbox for the owner to send or skip.
8. **Report.** The weekly report counts the week's rides, revenue, payments by method and how fast online requests were answered.

### Where AI is used, and where it is not

AI does four small jobs: it reads a typed or dictated note into the booking form (quick-add), drafts a reply to an unusual online request, suggests flags for that request, and writes an optional summary of the weekly report.

Everything else is plain code: prices, the calendar, validation, rule-based flags, messages, payments and every number in the report. **AI never sets a price**, and every AI feature has a fallback, so the app works fully with AI off. The reasons are in [`design-decisions.md`](design-decisions.md), sections [1](design-decisions.md#1-code-first-ai-only-for-messy-input) and [2](design-decisions.md#2-ai-never-sets-a-price-and-everything-works-when-the-ai-fails).

## Running it

Follow the README's [Run it locally](../README.md#run-it-locally), with Docker or without. The seed command there includes `--sample-data`:

```bash
# With Docker
docker compose exec backend python -m ridedesk.cli seed-demo --vertical car_service --sample-data

# Without Docker, from backend/
uv run python -m ridedesk.cli seed-demo --vertical car_service --sample-data
```

- The command asks for the owner's password (12 characters or more). It prints two lines: one for the demo business and its owner, one for the sample data (4 drivers, 16 bookings).
- **Log in** at <http://localhost:4200> as `owner@example.com` with the password you chose.
- **Dates are relative to when you run the seed.** "Tomorrow" means the day after you seeded. If you test on a later day, some rides will have passed; see [Resetting](#resetting).
- **Real services and production are refused.** `--sample-data` runs only with the mock email, SMS, payments and maps (the defaults) and never in production. The sample customers are made up, so nothing may contact them or run a paid lookup for them. A real model is allowed (see [AI on or off](#ai-on-or-off)).
- **Already seeded?** Running it again changes nothing. The sample data is added only when the demo business has no bookings and no drivers; otherwise the command says it already has sample data. An existing demo business without bookings or drivers (one seeded before this flag existed) gets the data added.
- **Safari.** The session cookie is `Secure`. Chrome and Firefox accept it on `http://localhost`; Safari may not. For local Safari, set `RIDEDESK_SESSION_COOKIE_SECURE=false` on the backend.
- **Email and SMS** go to an in-memory mock outbox. Nothing is delivered. Each send is still stored, and shows in the booking's Messages section.

## AI on or off

### Off (the default)

Without a key the app uses a stand-in model (`RIDEDESK_LLM_PROVIDER=mock`, the default). It has no answers of its own, so each new AI call fails, is logged, and the feature falls back:

| Feature | With a real model | Without a key |
|---|---|---|
| Quick-add | Reads the note into the form and marks fields to check | The form opens empty, with your note kept in the notes field, and says the note could not be read automatically. You fill it in by hand |
| Inbox draft reply and suggested flags | A draft reply and suggested flags, shown as suggestions only | The request says there is no AI draft this time. Its rule-based flags, quote and confirmation preview still show |
| Weekly report summary | Two or three sentences about the week | The screen says a summary is not available. Every number still shows, since each comes from a database query |

More about the fallbacks:

- A reply that does not fit the expected format is retried once. A timeout or a provider error falls back at once.
- Every attempt, failed or not, is logged in the AI log (Settings, AI log).
- AI never sets a price, on or off.
- **The sample data's AI entries are the exception.** During seeding, answers are queued on the stand-in model, so the sample data has two drafted replies and one quick-add parse, all with model `mock` and status OK. They come from the stand-in, not from a real model. Any AI call you make afterwards in a normal mock session falls back.

### On (a real model)

Set the provider, the model and that provider's key on the backend, in your shell or in `backend/.env` (git-ignored), never in a committed file. For free testing, use Gemini with a free key from https://aistudio.google.com/apikey:

```bash
RIDEDESK_LLM_PROVIDER=google
RIDEDESK_LLM_MODEL=google:gemini-3.5-flash-lite
RIDEDESK_GEMINI_API_KEY=<your key>
```

For Claude, use `anthropic`, `anthropic:claude-sonnet-5-5` and `RIDEDESK_ANTHROPIC_API_KEY`. For OpenAI, use `openai`, `openai:<model>` and `RIDEDESK_OPENAI_API_KEY`. Then restart the API (with Docker, `docker compose restart backend`). Each call is logged with its tokens and its paid list price in the AI log. **Paid keys cost money.** A free Gemini key costs nothing, but Google may use what it is sent to improve its products, so use it with sample data only. Past the free tier's daily limit, calls fail as `rate_limited` and each feature falls back until the limit resets.

If a real provider is set when you run the seed, the sample data's drafts and parse are real calls to that model rather than the stand-in's queued answers.

## What the sample data contains

All times are in the business's timezone, America/New_York, and relative to when you ran the seed.

**Drivers (4).** Marcus Bell, Priya Natarajan and Diego Ramos are active. Tom Whitfield is deactivated. Drivers have a phone number and no email.

**Inbox (3 online requests waiting for approval):**

| Customer | Trip | What to notice |
|---|---|---|
| Jordan Ellis | Airport transfer to JFK, in 2 days | A plain request: no flags and no AI draft |
| Kwame Mensah | 10 people in an Executive Sprinter, 11:30 PM in 4 days | Flagged large group and after hours, with a drafted reply |
| Sofia Marin | Wedding, in 6 days, with a photo stop and ribbons in the notes | A drafted reply, with suggested flags wedding and multi stop (not applied) |

**Other online requests:**

- **Hannah Lowe:** declined. Nothing was sent to her.
- **Ravi Patel:** approved, in 8 days, with its confirmation email sent (to the mock outbox).

**Upcoming phone bookings:**

| Customer | When | What to notice |
|---|---|---|
| Mei Chen | About 20 hours out | No driver, so it shows "Needs a driver". Her day-before reminder waits in the inbox for approval |
| Owen Brooks | In 3 days | Driver Marcus Bell. A Zelle deposit of 25% of the total is recorded, so the payment status is Deposit paid |
| Lucia Moreno | In 7 days | The owner set his own price, $400, paid in full in cash. Driver Priya Natarajan. The quick-add parse for her note is in the AI log |

**Last week (for the weekly report).** 8 rides on 5 days (Monday, Tuesday, Wednesday, Thursday and Saturday), 4 online and 4 by phone, across airport, hourly, point to point, corporate and event trips. Payments by Zelle, Cash App and cash; one ride is unpaid. The 4 online requests were answered in 9 minutes, 45 minutes, 3 hours and 25 minutes. These rows are written straight to the database, because the app refuses bookings in the past, but they are still priced and flagged by the app's own code.

**AI log (3 calls).** Two inbox drafts and one quick-add parse, model `mock`, status OK.

Not included: a cancelled ride. The app never cancels a booking itself, so the sample data does not invent one.

## Test walkthrough

Use a phone-sized window (375px wide) for the dashboard if you can; it is designed for that width first. The top bar shows the business name and "Log out", and the tabs are List, Calendar, Inbox, Report and Settings.

### Login

1. Open <http://localhost:4200>. You are taken to the "Log in" screen.
2. Enter `owner@example.com` and a wrong password, then tap "Log in". Expect "That email and password do not match an account."
3. Enter the right password and tap "Log in". Expect the List tab, headed "Upcoming bookings", with "Example Car Service" in the top bar.
4. Tap "Log out". Expect the login screen again. Log back in for the rest of the tests.

### Bookings list

1. Open the List tab. Expect 8 cards, soonest first, starting with Mei Chen. Each card shows the customer, the time, the pickup, the total, a status (Requested, Confirmed or Declined), the source (Online or Phone) and any flags.
2. Find Mei Chen. Expect a "Needs a driver" tag. No other card has it: the others are more than 24 hours away or have a driver.
3. Find Hannah Lowe. Expect the Declined status.
4. Tap "Unassigned". Expect 5 cards: Mei Chen, Jordan Ellis, Kwame Mensah, Sofia Marin and Ravi Patel. Owen Brooks and Lucia Moreno have drivers, and Hannah Lowe is declined. The URL ends in `?unassigned=true`.
5. Tap "All". Expect all 8 again.
6. Tap a card. Expect its booking detail screen. "Back to bookings" returns to the list.

### Calendar

1. Open the Calendar tab. Expect this month, with a dot on each day that has bookings, including last week's rides when they fall in this month.
2. Tap a day with a dot. Expect that day's bookings listed below the month, with times only.
3. Tap a day without a dot. Expect "No bookings on this day."
4. Use the next and previous month buttons. Expect the month to change. Rides more than a few days out may sit in next month.

### Quick-add and the phone booking form

With AI off (the default), quick-add takes its fallback path.

1. On the List tab, type a note in the "Quick add" box, for example `Mr. Smith, JFK pickup Fri 9pm, 4 people, SUV`, and tap "Fill in the form".
2. Expect "New phone booking", with your note under "Your note" and the line "Could not read the note automatically, so fill in the form by hand. Your note is kept in "Anything else we should know"." The fields are empty, apart from the notes field holding your note.
3. Open Settings, then AI log. Expect a new "Read a request" call at the top with status Error. Its detail shows the prompts and the error "no mock response queued".
4. Back on the List tab, tap "Enter by hand". Expect the same empty form with no note, and no new AI call in the AI log.
5. Fill in the required fields with a future date and time. Under "Price and time", expect "Free at that time." and the itemized quote with a "Quote total".
6. Type a price in "Your price (optional)". Expect a line saying how much more or less than the quote it is. Empty it, and expect "Leave empty to charge the quote."
7. Leave "Send the customer a confirmation" checked and tap "Book". Expect the new booking's detail screen with "Booked. Confirmation sent." Its Messages section lists the confirmation as Sent.
8. Start another booking and set the date and time to Owen Brooks's pickup. Expect "Busy at that time." Tap "Book" anyway. Expect "That time is not available. Choose another time."

With a real model on, step 2 instead fills in the fields it read, marks unsure ones "Check this: read from your note." and required fields it did not find "Not in your note."

### Inbox: approve, edit and decline

1. Open the Inbox tab. Expect 3 requests under "Inbox", soonest first: Jordan Ellis, Kwame Mensah, Sofia Marin. Each has a "Confirmation sent on approval" panel with the exact email that approval will send.
2. Kwame Mensah: expect a "Needs a look" list with "Large group" and "After hours", each with a reason. Expect an "AI draft reply" panel marked "Suggestion", with the draft and a "Copy draft" button.
3. Sofia Marin: expect the "AI draft reply" panel, and under "Suggested flags (not applied)" the flags Wedding and Multi stop. They are suggestions only: they are not added to the booking.
4. Jordan Ellis: expect no flags and no AI draft panel.
5. **Approve.** On Jordan Ellis, tap "Approve". Expect the request to leave the inbox. Open his booking from the List tab: status Confirmed, and under Messages a Confirmation, Sent, by email to `jordan.ellis@example.com`.
6. **Edit then approve.** On Kwame Mensah, tap "Edit". Expect "Edit the request" with every field. Change the passengers to 6 and tap "Save and approve". Expect the request to leave the inbox. On his booking, the quote and flags are worked out again from the edit, so "Large group" is gone (it starts at 7 passengers).
7. **Decline.** On Sofia Marin, tap "Decline". Expect "Decline this request? Nothing is sent to the customer." Tap "Keep it" and expect the buttons back. Tap "Decline", then "Yes, decline". Expect the request to leave the inbox. On her booking, status Declined and "Nothing sent yet." under Messages.
8. With all three handled, expect "No requests waiting. New online requests show up here."
9. A request can also be handled from its booking detail screen: a Requested booking shows "Waiting for you" with the same Approve, Edit and Decline buttons.

To test approval again, [reset](#resetting), or send a new request through the widget.

### Booking detail

1. Open Ravi Patel from the List tab. Expect status Confirmed, source Online, a Quote, a Request section with his fields, a Messages section with a Confirmation marked Sent, and a Timeline with Received, First reply and Approved.
2. Open Hannah Lowe. Expect status Declined and nothing under Messages.

### Drivers and the no-driver warning

1. Open Mei Chen. Expect "Needs a driver" at the top and, under Driver, "Not assigned yet. Tap a driver to put him on this ride." The choices are the three active drivers; Tom Whitfield is not offered.
2. Tap Marcus Bell. Expect him selected, the "Needs a driver" tag gone, an "Unassign" button, and "Send ride details to Marcus Bell" with "Send by text" (no email button, since he has no email).
3. Tap "Send by text". Expect "Ride details sent to Marcus Bell by text." Messages lists a Driver assignment, Sent, by text to his number.
4. Tap "Send by text" again. Expect a question asking to send the ride details again by text, with "Send again" and "Cancel".
5. Tap "Unassign". Expect "Needs a driver" back. The ride returns to the Unassigned filter on the List tab.
6. Open Settings, then Drivers. Expect 4 drivers, with Tom Whitfield marked Inactive and a "Reactivate" button.
7. Tap "Add a driver", fill in a name and a phone, and tap "Save driver". Expect the new driver in the list. Try a phone like `abc` first, and expect "Enter a phone number like +1 555 0101."
8. Tap "Deactivate" on Marcus Bell. Expect a line saying he is still on 1 upcoming ride (Owen Brooks's), with a "Reassign them" link. The link opens the Unassigned filter, where Owen Brooks now appears.
9. Tap "Reactivate" on Marcus Bell to undo it.

### Settings

Settings has six pages: Prices, Payment methods, Business hours, Messages, Drivers and AI log.

1. **Prices.** Change the "Luxury sedan" base fare and tap "Save settings". Expect "Settings saved." Start a new phone booking for a sedan and expect the quote to use the new fare. Bookings already made keep the price they were quoted.
2. **A rejected value.** Type `abc` in a price and tap "Save settings". Expect an error under the field and "Some values need fixing before they can be saved." Nothing is saved.
3. **Two tabs.** Open Settings in two browser tabs. Save a change in the first, then save a different change in the second. Expect the second to say the settings were changed in another tab or on another device, with a "Reload settings" button, instead of overwriting.
4. **Payment methods.** Expect a toggle per method (for example "Accept Venmo") and a handle for each manual method. Card says it is paid online with the link in the confirmation.
5. **Business hours.** Expect one row per day with an open toggle and opening and closing times.
6. **Messages.** Expect a subject and message per template, such as the confirmation and the reminder. A word in braces that the app does not know is refused when you save.

### Payments

Each booking detail screen has a Payments section with a status, Total, Paid, Balance and, where one applies, Deposit.

1. Open Owen Brooks. Expect Deposit paid, with the Zelle deposit (note "Deposit") under "Recorded", and a balance still owed.
2. Open Lucia Moreno. Expect "Your price" $400.00 in the Quote section, and Paid in full with Total $400.00 and Balance $0.00.
3. Open Mei Chen. Expect Unpaid. The form is already filled in with the balance and the first enabled method, Zelle.
4. Tap "Mark paid". Expect the status to change (Deposit paid or Paid in full, depending on the amount) and the payment under "Recorded".
5. Type an amount above the balance. Expect a warning under the amount, not a block.
6. On a booking with a payment, choose "Refund given", pick the method, enter an amount and tap "Record refund". Expect the refund under "Recorded" and the balance to go back up. A refund above what was paid is refused.

### Reminders

1. Open the Inbox tab and scroll to "Reminders to approve". Expect one reminder for Mei Chen's ride, to `mei.chen@example.com`, with the subject and text that will be sent.
2. Open Mei Chen's booking. Under Messages, expect the Reminder as "Waiting for approval".
3. Back in the inbox, tap "Send". Expect "Reminder sent to mei.chen@example.com." and "No reminders waiting. Reminders for upcoming rides show up here." Her Messages now show the reminder as Sent.

Use "Skip" instead to test skipping; the reminder is then marked Skipped. New reminders come from the reminder job, `POST /v1/jobs/reminders`, which needs `RIDEDESK_JOB_SECRET` set on the backend and the same value in the `X-RideDesk-Job-Secret` header. See the README's [Reminders](../README.md#reminders) section.

### Weekly report and PDF

1. Open the Report tab. Expect "Weekly report" for this week. Under Collected, expect at least the Zelle deposit and Lucia Moreno's $400 cash, both recorded when you seeded.
2. Tap "Prev" to go to last week. Expect:
   - **Bookings:** 8, with Online 4 and Phone 4.
   - **Estimated revenue** for the 8 rides.
   - **Collected,** by Zelle, Cash App and Cash. One ride (Felix Wagner's) is unpaid, so Collected is less than Estimated revenue.
   - **Average response time:** 1 h 5 min, with "Online requests answered: 4. Still unanswered: 0."
   - **Busiest days:** Monday, Thursday and Saturday with 2 rides each, marked Busiest; Tuesday and Wednesday with 1.
   - **By trip type:** Airport transfer 2, Hourly charter 2, Point to point 2, Corporate account 1, Special event 1.
   - **Rides per driver:** Marcus Bell 3, Priya Natarajan 3, Diego Ramos 2.
3. Tap "Write a summary". With AI off, expect "A summary is not available right now. The numbers below are complete." and a new "Weekly summary" call with status Error in the AI log. With a real model, expect two or three sentences that use only the report's numbers.
4. Tap "Download PDF". Expect a file named `weekly-report-YYYY-Www.pdf` for the week shown, with the same numbers and sections as the screen. The AI summary is not in the PDF.
5. Tap "Back to this week". Expect this week again.

### AI log

1. Open Settings, then AI log. Expect the sample data's 3 calls (plus any you made), newest first: two "Inbox suggestion" and one "Read a request", each with model `mock`, status OK and a cost of $0.0000.
2. Set "Status" to Error. Expect only the failed calls you made while testing, or "No AI calls match." if you made none.
3. Set "Purpose" to "Read a request". Expect only quick-add parses.
4. Open a call. Expect its Usage (Model, Tokens, Latency, Cost), the User prompt and System prompt, and the Reply. The request holds customer details, and only the owner can see it. "Back to the AI log" keeps your filters.

### The booking widget

The widget is tested on a plain web page served on its own address, the way a business's website would embed it.

1. Build the widget, from `frontend/` (Node 24):

   ```bash
   npm ci && npm run build:widget
   ```

2. Find the demo business's id. While logged in to the dashboard, open <http://localhost:4200/v1/auth/me> and copy `business_id`. Or use the query in the README's [Using the API from another app](../README.md#using-the-api-from-another-app).
3. In `frontend/projects/widget/test-pages/plain.html`, replace `BUSINESS_ID` with that id. (Undo it afterwards with `git restore frontend/projects/widget/test-pages/plain.html`.)
4. Serve `frontend/` on port 4300:

   ```bash
   python3 -m http.server 4300 --bind 127.0.0.1
   ```

5. Open <http://127.0.0.1:4300/projects/widget/test-pages/plain.html>. Expect "Book a ride with Example Car Service" and the booking form.

   The API must allow this page's address. Docker Compose already sets `RIDEDESK_CORS_DEV_ORIGINS` for port 4300; without Docker, the `.env` copied from `.env.example` sets it too. If the form says it could not load, check that setting and restart the API.

6. Fill in the trip. Expect "Fill in your trip to see an instant estimate." until the details are in, then an "Estimated total" with itemized lines and "An estimate. Example Car Service confirms the final price."
7. Tap "Request booking". Expect "Request received" and a booking number.
8. In the dashboard, open the Inbox. Expect the new request, status Requested. If you typed in "Anything else we should know", the request counts as unusual: with AI off, expect "No AI draft this time. Reply from the confirmation above." and a failed "Inbox suggestion" call in the AI log.
9. `hostile.html` in the same folder has deliberately aggressive page styles. Repeat with it and expect the widget to look the same.

The README's [Booking widget](../README.md#booking-widget) section covers the embed code, styles, CORS and abuse limits.

## Resetting

The sample data is added only to a demo business with no bookings and no drivers, so to start over, start from an empty database.

With Docker, remove the database volume and start again (the API runs its migrations on start):

```bash
docker compose down -v
docker compose up -d --build --wait
docker compose exec backend python -m ridedesk.cli seed-demo --vertical car_service --sample-data
```

Without Docker, drop and recreate the `ridedesk` database (for example with `dropdb ridedesk && createdb ridedesk`), then from `backend/`:

```bash
uv run alembic upgrade head
uv run python -m ridedesk.cli seed-demo --vertical car_service --sample-data
```

Both ask for a new owner password. Reseed whenever the sample rides have moved into the past, since every date is relative to the moment you seed.
