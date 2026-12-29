# Front Desk

An AI receptionist for any business. The owner adds their details once. It then answers customers,
books them in, sends confirmations, and calls a person over when one is needed.
Customers can type, talk in the browser, or ring a phone number.

![The front page: a street at night where one shop is still lit](docs/home.png)

| The appointment book | A chat that needs the owner | What the customer sees |
|---|---|---|
| ![Appointment book](docs/today.png) | ![Chats](docs/chats.png) | ![Customer chat](docs/chat.png) |

The people and businesses in these pictures are made up.

## How customers reach it

| Way | What the owner does | What it needs |
|---|---|---|
| A button on their website | Pastes one line of code | Nothing else |
| A link or QR code | Shares it on Instagram, Google Maps or the shop window | Nothing else |
| Talking in the browser | Nothing. It is inside the button and the link | An OpenRouter key for a natural voice |
| A phone number | Buys a number at Twilio and pastes three values | A Twilio account, and this app online |

![A customer talking to the assistant on a sample website](docs/voice.png)

All four are on the **Share** page. They lead to the same AI, the same rules and the same calendar.

Text messages are switched off. In the US every business must register before it may text from a normal
number (this is called A2P 10DLC). Calls do not need that. If you are registered, set `TEXTS=1`.

## Run it

You need Python 3.13.

```bash
python -m venv .venv && . .venv/bin/activate && pip install -r requirements.txt
```

```bash
uvicorn frontdesk.main:app
```

On Windows, activate with `.venv\Scripts\activate` instead.

Open http://localhost:8000, create a desk with an example business, and press **Try your chat**.

**No AI key?** It still works, in demo mode. Demo mode follows simple rules, so it is good for looking
around but not clever. Add a key under **Connections** to get a real AI. Claude, OpenAI, Google and
OpenRouter all work the same way.

The default Claude model, Opus 5.6, needs an account that allows 30 days of data retention.

## What is inside

| Part | What it does | File |
|---|---|---|
| Classifier | Labels each message, such as "booking" or "emergency" | `frontdesk/classifier.py` |
| Context | Decides what the AI reads before each reply | `frontdesk/context.py` |
| Agent | The main AI and its tools | `frontdesk/agent.py` |
| Skills | Short guides the AI opens when needed | `skills/`, `frontdesk/skills.py` |
| Memory | Chat summaries, and notes about returning customers | `frontdesk/memory.py` |
| Guardrails | Checks each reply before it is sent | `frontdesk/guardrails.py` |
| Accounts | "Forgot password" and "confirm your email" links | `frontdesk/accounts.py` |
| Booking rules | Hours, double bookings, and whose booking it is | `frontdesk/booking.py` |
| Data | Documents (RAG) and tables | `frontdesk/knowledge.py`, `sources.py` |
| MCP | Your tools in, and Front Desk inside Claude | `frontdesk/chat.py`, `connector.py` |
| Phone calls | Live calls, talking over the AI, passing a call to a person | `frontdesk/phone.py` |
| Browser voice | Speech to words, and words to speech | `frontdesk/voice.py`, `web/talk.js` |
| Messages | Email and calendar | `messaging.py`, `calendar.py` |
| Tracing | Sends each step to Langfuse | `frontdesk/tracing.py` |
| Pages | The dashboard, customer chat and website button | `web/` |
| Payments | Plans and limits with Stripe | `frontdesk/billing.py` |

**New to these ideas? Read [LEARN.md](LEARN.md).** It explains each one with an example to try.

## Test it

```bash
pip install -r requirements-dev.txt
```

```bash
pytest -n 4
```

To score the AI on 54 made-up customers:

```bash
python -m evals.run
```

That uses demo mode and is free. Demo mode gets 54 of 54 too, but only because its rules were written with these customers in mind. Real people say things that no rule expects, and that is what the AI is for. To score a real model, which costs money (about 5 cents with the small model below):

```bash
AI_KEY=your-key python -m evals.run --provider openrouter --model anthropic/claude-haiku-5.5
```

The result appears on the **Activity** page.

## What has and has not been tried

| Tried for real | Tried only with a stand-in |
|---|---|
| All pages, in a browser | Your own Claude, OpenAI or Google key (only OpenRouter was used) |
| Real AI replies: Claude Haiku 5.5, through OpenRouter | Email through Gmail or another mail server (only Resend was used) |
| Bookings, including 20 people wanting one slot | Phone calls. A real AI took a whole call, but a script played Twilio |
| Talking in the browser with the real voice, from a button on another website. The microphone was fed a recording | A person speaking into a real microphone, and iPhones |
| CSV, SQLite and PostgreSQL | |
| MCP in both directions | Stripe, the OpenRouter login, Google Calendar |
| Emails, sent and delivered through Resend to its test inbox | Langfuse |
| Demo mode, and the Docker image | |

Claude Haiku 5.5 first scored 47 of 48. Its one mistake, and two more found by chatting with it, led to
clearer rules and two new test customers. Four phone callers were added later. It now scores 54 of 54. That is a good sign, not a promise:
the rules were changed after seeing the mistakes, and answers vary from run to run.

## Put it online

It needs a host that keeps files on a disk. Vercel and similar hosts do not.

**The easy way, on [Railway](https://railway.com).** It has a free plan that needs no card. On that plan the
app sleeps when nobody uses it: the next visitor waits a few seconds, and reminders only go out while it is awake.

1. Sign in with GitHub, and make a new project from this repository.
2. Add a volume to the service, with the mount path `/data`.
3. Under Variables, set `RAILWAY_RUN_UID` to `0` (so the app may write to the volume), and set `APP_SECRET`.
   `.env.example` shows how to make one.
4. Under Settings, Networking, generate a domain. The app finds its own address from there.
5. Under Settings, Deploy, set the healthcheck path to `/health`, so an update only goes live once it works.

**Anywhere else:**

1. Use the `Dockerfile`, and mount a disk at `/data`.
2. Set `PUBLIC_URL` to your https address, and set `APP_SECRET`. See `.env.example`.

**Before strangers use it, on any host:**

1. Set `SMTP_HOST` and the lines under it (Gmail, Resend or any mail server; Resend needs
   your own domain to reach other people), so the server can email "confirm your email" and "new
   password" links. Until an owner confirms, they cannot connect email or a phone number.
2. If your host passes visitors on through a proxy, set `VISITOR_HEADER` to the header where it puts the
   visitor's address. Otherwise all visitors share one rate limit.
3. For Stripe, send these events to `/stripe/webhook`: `checkout.session.completed`,
   `customer.subscription.updated` and `customer.subscription.deleted`. Set the prices in Stripe to
   match `billing.py`.

## Answer a phone

1. Put it online first. Twilio cannot reach your own computer.
2. Open an account at Twilio and buy a number that takes calls.
3. In Twilio's Voice settings, accept the "Predictive and Generative AI/ML Features Addendum". It switches
   on the natural voice. Without it, callers get a plainer voice that cannot be interrupted.
4. Under **Connections**, open **Phone calls**, and paste the Account SID, auth token and number.
   Saving also points the number's calls here.
5. Optional: add a number under "Pass calls to". It rings when a caller asks for a person.

To keep an old number, ask its phone company to forward calls to the new one.

## Known limits

- **One server process only.** Chat locks and rate limits are kept in memory.
- **Private addresses are blocked by a check before connecting.** A clever attacker who controls a
  domain could change where it points right after the check. On a public server, block private
  addresses in the network settings too.
- **Uploads and other customers' data** sit on one disk. Back up `/data`.
- **Law:** many countries need consent before an AI rings someone, and health data has strict rules.
  Get advice before selling to a clinic.

## Thanks

Icons from [Lucide](https://lucide.dev) and the fonts Gabarito and Figtree. Their licences are in `web/`.
