# Front Desk: the plan

An AI receptionist that any business can set up with its own information.
It answers customers, books appointments, sends emails and texts, and talks
on the phone.

**Status:** the code for all eight steps is written. README.md lists what has
only been tested with stand-ins and still needs a try with real accounts.

> **Changed since this plan:** text messages are switched off, because US businesses must register before
> they can send them. Customers can type, talk in the browser, or ring a phone number.

## How it works

```
 Customer                 Front Desk                    The business
 --------                 ----------                    ------------
 Website chat  \       1. Classify the message       /  Business info, files
 Text message   ---->  2. Think and pick a tool  --->   Database
 Phone call    /       3. Check the safety rules     \  Calendar
                       4. Reply, book or hand over      Email and texts
```

There is one "brain". Chat, texts and calls are different doors into it, so
a rule or fix made once works everywhere.

## Who does what

| Person | What they do |
|---|---|
| Business owner | Adds info, connects data and calendar, sees bookings, takes over chats |
| Customer | Chats, texts or calls. Never sees any setup or keys |
| You | Run it, watch quality in Langfuse, improve it |

## What can be connected

| Part | Simple start | Later |
|---|---|---|
| AI model | API key: Claude, OpenAI, Google, OpenRouter | OpenRouter login button |
| Business data | Typed info | Files, database, any MCP server |
| Appointments | Built-in calendar | Google Calendar or another service, any MCP server |
| Messages | Shown on screen (test mode) | Real email and texts |
| Calls | Talk in the browser | Real phone number |

MCP is a standard plug for AI tools. We use it both ways:
- **In:** Front Desk uses the business's own tools.
- **Out:** the owner asks Claude "Who is booked tomorrow?" and Claude asks Front Desk.

## The AI parts

| Agent | Job |
|---|---|
| Sorter | Puts one label on each message, such as "booking" or "emergency" |
| Receptionist | Talks to the customer and uses the tools |
| Note taker | Shortens long chats, and keeps a few notes about returning customers |

- **Skills** are short guides, such as "Handle a complaint". The AI sees the titles and opens one when needed.
- **Memory** is short term (a summary of a long chat) and long term ("prefers mornings").
- **Context management** decides what the AI reads before each reply. This is the heart of the project.

## The steps

Each step ends with something that works and that you can try.

### Step 1: Chat and book
Set up any business, paste any API key, chat, and get a real booking saved.
- **You learn:** the agent loop, tools, and why code (not the AI) must check bookings
- **Done when:** a customer can ask a question and book, and double bookings are impossible

### Step 2: See inside it and score it
Add Langfuse. Write about 50 fake customer chats with known right answers.
- **You learn:** tracing and evals
- **Done when:** one command gives a score, such as "41 of 50 correct"

### Step 3: Make it safe
Add the classifier, the guardrails and handover to a human.
- **You learn:** classifiers, guardrails, prompt injection (a customer trying to trick the AI)
- **Done when:** the score goes up and the trick messages fail
- **This is the first version worth showing in an interview**

### Step 4: Connect real data
Upload files, connect a database, plug in MCP servers.
- **You learn:** RAG (finding the right text before answering), safe database access, MCP
- **Done when:** it answers correctly from a file and a database it has never seen
- **Rule:** databases are read only, and only the tables the owner picks

### Step 5: Real calendar, emails and texts
- **You learn:** connecting outside services, retries, and never sending twice
- **Done when:** a booking appears in a real calendar and a confirmation arrives

### Step 6: The connector
Owners add Front Desk to their own Claude app.
- **You learn:** building an MCP server with login
- **Done when:** "Move Sam to Friday" works from Claude

### Step 7: Calls
Speech becomes text, the same brain answers, and the reply becomes speech.
1. Talk to it in the browser
2. Customers ring a real phone number
3. The AI rings customers, for example with a reminder
- **You learn:** speech tools, speed, and handling interruptions
- **Done when:** the same booking works by voice

### Step 8: Sell it
Accounts, payments, limits per business, and hosting.
- **You learn:** keeping each business's data separate, billing, running a live service
- **Done when:** a stranger can sign up and pay without your help

## Tools

| Job | Choice | Why |
|---|---|---|
| Code | Python with FastAPI | Simple, and common in AI jobs |
| Agent | Pydantic AI | Works with many AI companies |
| Storage | SQLite | Nothing to install |
| Tracing and evals | Langfuse | Free to start |
| Screen | A plain web page | Easy to read and change |

## Things to be careful about

- **Calls and texts cost money** for every minute or message, and need a paid phone service.
- **AI ringing people has legal rules.** Many countries need the person to agree first.
  Answering calls is simpler, so it comes first.
- **Health data has strict laws.** Use made-up clinics for demos. Get advice before
  selling to a real one.
- **API keys are secrets.** They are encrypted on the server, because customers chat while the owner is
  away. The screen only ever shows the last four letters.
- **The market is busy.** The product is general, but sell to one type of business first.
