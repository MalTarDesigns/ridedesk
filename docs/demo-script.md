# Demo script: RideDesk in 2 minutes

For a Loom recording. Record the dashboard in a phone-sized window (375px wide) and the widget on its plain test page. Times are from the start of the video. Say the lines in your own words; keep each one short.

## Before you record

- Run the app locally (README, "Run it locally") and seed the demo business with `seed-demo --sample-data`. That provides what the script needs: online requests waiting in the inbox, a confirmed ride with no driver picking up within the next 24 hours (so the "Needs a driver" badge shows), drivers in Settings, and last week's rides for the report. [`testing-guide.md`](testing-guide.md) lists everything it adds. Seed shortly before recording, because the no-driver ride is placed about 20 hours ahead of the seed. Set the model variables (the `RIDEDESK_LLM_PROVIDER` point below) before seeding, so the inbox drafts are real model output. Drafts seeded with the default stand-in model are canned text: never present them as the AI's work.
- Have this note ready to paste or dictate: `Mr. Smith, JFK pickup Fri 9pm, 4 people, Escalade`.
- Set a real model on the backend. The free option is Gemini: `RIDEDESK_LLM_PROVIDER=google`, `RIDEDESK_LLM_MODEL=google:gemini-3.5-flash-lite` and a free `RIDEDESK_GEMINI_API_KEY` from https://aistudio.google.com/apikey. The sample data is made up, so a free key is fine here (Google may use free tier prompts to improve its products). For Claude, use `anthropic`, `anthropic:claude-sonnet-5-5` and `RIDEDESK_ANTHROPIC_API_KEY`. With the default mock, quick-add takes the fallback path and the AI log shows only failed calls.
- Turn off notifications. Close other tabs.

## Script

| Time | Screen | Do | Say |
|---|---|---|---|
| 0:00 to 0:10 | Widget test page | Show the widget on the page | "RideDesk is a booking system for small service businesses. This is a car service. Customers book from a widget on the business's own website." |
| 0:10 to 0:25 | Widget | Fill in a trip, wait for the estimate, send it | "The price is plain code from the business's config. The widget shows an itemised estimate, and the request goes to the owner for approval." |
| 0:25 to 0:35 | Dashboard, login, then the bookings list | Log in, show the list and the "Needs a driver" badge | "The owner runs the business from their phone. This is the list of upcoming rides." |
| 0:35 to 0:55 | Quick-add box, then the booking form | Paste the note, tap "Fill in the form", point at "Check this" | "Most bookings come in by phone. The owner types or dictates a note, the AI reads it into the form, and code prices it and checks the calendar. The AI never sets a price, and fields it is unsure of are marked to check. If the AI fails, the same form opens with the note kept in it." |
| 0:55 to 1:15 | Inbox | Open the waiting request, show the confirmation preview, tap Approve | "Online requests wait here. Nothing reaches a customer until the owner approves. For an unusual request, the AI drafts a reply, but only as a suggestion." |
| 1:15 to 1:30 | Booking detail | Tap the driver to assign them, then show "Mark paid" | "Drivers are assigned later, in one tap. Zelle, Cash App and cash are marked paid here; card payments come in through Stripe." |
| 1:30 to 1:45 | Report tab | Show the week's numbers | "The weekly report: bookings, revenue, payments by method, response time. Every number is a SQL query, tested against seeded data." |
| 1:45 to 2:00 | Settings, AI log | Show the AI log list | "Every AI call is logged with its tokens, latency and cost. Prices, hours and message wording are in Settings. The code, tests and design decisions are in the repo." |

## If you run long

Cut the report (1:30 to 1:45) first, then shorten the widget to one line.
