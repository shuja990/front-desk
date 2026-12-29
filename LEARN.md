# Learn from it

Each idea below has: what it is, where it lives, something to try, and a question you may get in an
interview. Take them in order.

## 1. The agent loop

An agent is an AI in a loop. It reads the chat, picks a tool, sees the result, and repeats until it can answer.

> Customer: "Anything free on Monday?" The AI calls `free_times`, sees `09:00, 10:30`, and then replies.

- **Where:** `frontdesk/agent.py`. Each function marked `@desk_agent.tool` is something the AI may do.
- **Try:** add a tool called `directions` that returns the address. Ask "How do I find you?"
- **Interview:** *Why check bookings in code when the AI already checks free times?* Because an AI can be
  wrong, and two people can ask at the same moment. The database has the last word.

## 2. Context management

An AI only knows what you put in front of it. Too little and it guesses. Too much and it gets slow,
costly and starts missing things. This is the most important file in the project.

| Rule | Example here |
|---|---|
| Fixed things first, changing things last | The rules come first, the time of day comes last |
| Every part has a limit | FAQs can use about 1,200 tokens and no more |
| Pick what is relevant | With 100 FAQs, only the closest 8 are shown |
| Exact facts come from the database | A booking reference is never trusted to a summary |
| Old messages become a summary | After 24 messages, the older ones are shortened |

- **Where:** `frontdesk/context.py`
- **Try:** open **Activity**, open a reply, and look at the bars. They show what the AI was given to read.
- **Interview:** *Why does order matter?* AI companies charge much less for text that starts the same way
  each time. This is called prompt caching. One changing word at the top would lose it.

## 3. The classifier

A classifier puts one label on a message. A label is easy to test, and code can act on it.

> "I can't breathe" gets the label `emergency`. Code sends a fixed message and alerts a person. The AI
> does not get to improvise.

- **Where:** `frontdesk/classifier.py`
- **Try:** add your own urgent word under **My business**, then type it in the chat.
- **Interview:** *Why are emergency words checked with plain matching first?* It is instant, free, and
  nobody can talk it out of it.

## 4. Guardrails

"Never invent a price" in a prompt helps, but does not guarantee it. A guardrail is a check in code.

> The AI writes "Whitening is $199". No such price was shown to it, so the reply is stopped and the AI
> is told why. If it fails three times, the customer gets a safe message and a person is alerted.

- **Where:** `frontdesk/guardrails.py`
- **Try:** read `tests/test_agent.py`, where a pretend AI lies on purpose.
- **Interview:** *What can this one miss?* A wrong fact that is not a price, an email or a booking.
  Evals help to find those.

## 5. Skills

A skill is a short guide for one situation. The AI sees only the titles, and opens a guide when it fits.

- **Where:** the `skills/` folder, and `frontdesk/skills.py`
- **Try:** add a skill named "Insurance questions" on the **Skills** page.
- **Interview:** *Why not put every guide in the prompt?* It costs money on every message, and the more
  there is to read, the more gets missed.

## 6. Memory

- **Short term:** a long chat becomes a summary plus the newest messages.
- **Long term:** a few notes such as "Prefers mornings", kept for the next visit.

A customer is recognised only by their browser or phone number. Typing someone else's name proves nothing,
so it unlocks nothing. Notes about health or money are thrown away, and anyone can say "forget me".

- **Where:** `frontdesk/memory.py`
- **Try:** say "I prefer mornings", wait ten minutes, then look at **Customers**.
- **Interview:** *What should never be remembered?* Anything private, and anything the database already knows.

## 7. RAG

RAG means: find the right piece of text first, then answer from it.

- **Where:** `frontdesk/knowledge.py`. It cuts files into pieces and finds the best 4 by matching words.
- **Try:** upload a text file with an odd fact, then ask about it.
- **Interview:** *What is weak about word matching?* "Car park" does not find "garage". Searching by
  meaning (embeddings) does, but needs one more service. Measure first, then decide.

## 8. MCP

MCP is a standard plug for AI tools.

- **In:** connect a tool server under **Data**, and tick what customers may use.
- **Out:** `frontdesk/connector.py` lets an owner ask Claude "Who is booked tomorrow?"
- **Good tools explain themselves.** Each one says if it only looks or also changes things, and when it
  fails it says why ("This customer has not agreed to be called"), so the AI can tell the owner.
- **Try:** connect it to Claude and ask "What did callers want today?"
- **Interview:** *What is the risk?* Any customer can trigger a connected tool by chatting. That is why
  nothing is allowed until the owner ticks it.

## 9. Evals

An eval is an exam for the AI: made-up customers with known right answers.

- **Where:** `evals/cases.py`. Run `python -m evals.run`.
- **Try:** delete a line from the rules in `context.py`, run it with a real model, and see what drops.
- **Interview:** *Is a perfect score good?* Not by itself. I changed the rules after seeing the mistakes, so I
  also chat with it by hand and add a case for each new mistake.
- **A true story:** the AI passed 48 of 48, then in a hand test it offered a visit the clinic never
  mentioned, and took back a true sentence about the booking. It could not see what its tool had said one
  message earlier. The fix was context, not a cleverer AI: `context.py` now lists that fact.

## 10. Tracing

Tracing records each step with its time and cost, so you can see *why* the AI said something.

- **Where:** `frontdesk/tracing.py`, and the **Activity** page
- **Try:** make a free Langfuse account and put its two keys in `.env`.
- **Interview:** *What about privacy?* Customer messages are left out unless you turn them on.

## 11. Voice

A voice agent is the same agent with ears and a mouth. There are three steps:

> **Hear** (speech to words) → **Think** (the agent you already know) → **Speak** (words to speech)

There are also models that go straight from sound to sound. They feel quicker, but the words are never
written down first, so nothing can check them. Here every reply passes the guardrails *before* it is spoken.

| Problem on a call | What this project does |
|---|---|
| Silence feels broken | After about 3 seconds of thinking it says "One moment." |
| When has the caller finished? | In the browser, 0.9 seconds of quiet means "your turn" |
| Callers talk over it | It stops at once, and the AI is told how much the caller heard |
| "PMT74J" sounds like noise | `spoken()` turns it into "P, M, T, 7, 4, J" |
| Nobody is there | It asks twice, then hangs up, because each minute costs money |
| The good voice fails | It falls back to a plainer one, so the call still works |

- **Where:** `frontdesk/voice.py` and `web/talk.js` for the browser, `frontdesk/phone.py` for the phone
- **Try:** press **Talk**, and interrupt it. Then change `PAUSE` in `talk.js` to 400 and feel how it
  starts cutting you off.
- **Interview:** *Why is a phone call harder than a chat?* A chat can take four seconds. On a call that
  is a long silence. You also cannot show a list or a link, and you hear numbers wrong.
