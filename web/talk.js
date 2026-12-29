// Talking instead of typing, hands free. There are two ways, and both use the same AI as the typed chat:
//   natural: we record, the server turns speech into text, and a natural voice reads the answer.
//   builtIn: the browser does the listening and speaking itself. Plainer, but needs no key.
const STEP = 50;            // how often we check how loud the microphone is, in milliseconds
const PAUSE = 900;          // this much quiet means the customer has finished
const LONGEST = 45_000;     // one turn
const GIVE_UP = 60_000;     // nobody has said anything for this long
const KINDS = ["audio/webm;codecs=opus", "audio/mp4", "audio/ogg;codecs=opus"];

const Recognition = window.SpeechRecognition || window.webkitSpeechRecognition;
export const canBuiltIn = Boolean(Recognition && window.speechSynthesis);
export const canNatural = Boolean(navigator.mediaDevices?.getUserMedia && window.MediaRecorder && window.AudioContext
  && KINDS.some((k) => MediaRecorder.isTypeSupported(k)));

/**
 * hear(blob) gives the words. send(words) gives the replies. address(id) is where the sound of a message is.
 * state(name) is told "listening", "thinking" or "speaking". over(reason) is told when the call ends by itself.
 */
export function natural({ hear, send, address, state, level, over }) {
  const audio = new Audio();
  let stream, ears, clock, recorder, chunks = [];
  let mode = "", live = true;
  let floor = 0.01, loudFor = 0, quietFor = 0, talking = false, since = 0, last = 0;
  let hush = null;   // stops what is being said
  let later = [];    // replies that arrived while we were busy

  function record() {
    if (recorder && recorder.state !== "inactive") {
      recorder.ondataavailable = null;
      recorder.stop();
    }
    const mine = chunks = [];
    recorder = new MediaRecorder(stream, { mimeType: KINDS.find((k) => MediaRecorder.isTypeSupported(k)), audioBitsPerSecond: 32_000 });
    recorder.ondataavailable = (event) => mine.push(event.data);
    recorder.start();
    since = performance.now();
  }
  const finish = () => new Promise((done) => {
    const mine = chunks, used = recorder;
    used.onstop = () => done(new Blob(mine, { type: used.mimeType }));
    used.stop();
  });
  function to(next) {
    mode = next;
    loudFor = quietFor = 0;
    talking = false;
    state(next);
  }

  /** Runs 20 times a second, and decides when the customer starts and stops talking. */
  function check() {
    const now = performance.now(), passed = Math.min(now - last, 500);
    last = now;
    const wave = new Float32Array(ears.fftSize);
    ears.getFloatTimeDomainData(wave);
    const volume = Math.sqrt(wave.reduce((sum, x) => sum + x * x, 0) / wave.length);
    level(mode === "listening" ? Math.min(1, volume * 9) : 0);
    if (mode !== "listening" && mode !== "speaking") return;
    // While the AI speaks, some of it leaks back into the microphone, so only a clear voice counts.
    const loud = volume > (mode === "speaking" ? Math.max(0.05, floor * 6) : Math.max(0.014, floor * 3));
    if (!loud && mode === "listening") floor += (volume - floor) * (volume < floor ? 0.3 : 0.02);
    loudFor = loud ? loudFor + passed : Math.max(0, loudFor - passed / 2);
    quietFor = loud ? 0 : quietFor + passed;
    if (mode === "speaking") {
      if (loudFor >= 250) {
        const kept = loudFor;   // the recording already holds these first words
        hush?.();
        to("listening");
        talking = true;
        loudFor = kept;
      } else if (!loud && now - since > 1200) record();
      return;
    }
    if (!talking && loudFor >= 150) talking = true;
    if (talking && (quietFor >= PAUSE || now - since > LONGEST)) turn().catch((error) => stop(error));
    else if (!talking && quietFor >= GIVE_UP) stop("quiet");
    else if (!talking && !loud && loudFor === 0 && now - since > 4000) record();   // keep the recording short
  }

  const play = (what) => new Promise((done, failed) => {
    hush = () => { audio.pause(); hush = null; done(false); };
    audio.onended = () => { hush = null; done(true); };
    audio.onerror = () => { hush = null; failed(new Error("The voice could not be played.")); };
    audio.src = address(what);
    audio.play().catch((error) => { if (error.name !== "AbortError") failed(error); });
  });

  /** Say these one after another. Stops as soon as the customer talks over it. */
  async function speak(list) {
    if (list.length) {
      to("speaking");
      record();
      for (const what of list) if (!live || !await play(what)) return;
    }
    if (live) {
      to("listening");
      record();
    }
  }

  async function turn() {
    to("thinking");
    const words = await hear(await finish());
    if (!live) return;
    if (!words) return speak([]);
    let filler = null;
    const slow = setTimeout(() => { filler = play("checking").catch(() => {}); }, 3200);
    const replies = await send(words) ?? [];
    clearTimeout(slow);
    await filler;
    if (live) await speak([...replies, ...later.splice(0)].map((r) => r.id));
  }

  function stop(reason) {
    if (!live) return;
    live = false;
    clearInterval(clock);
    hush?.();
    audio.removeAttribute("src");
    if (recorder && recorder.state !== "inactive") recorder.stop();
    stream?.getTracks().forEach((track) => track.stop());
    ears?.context.close();
    if (reason) over(reason);
  }

  return {
    stop: () => stop(),
    async start() {
      state("starting");
      stream = await navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true } });
      if (!live) return stream.getTracks().forEach((track) => track.stop());
      const context = new AudioContext();
      ears = context.createAnalyser();
      ears.fftSize = 1024;
      context.createMediaStreamSource(stream).connect(ears);
      await context.resume();
      last = performance.now();
      clock = setInterval(check, STEP);
      speak(["hello"]).catch((error) => stop(error));
    },
    /** Something new arrived without the customer asking, such as a reply from the team. */
    tell(replies) {
      later.push(...replies);
      if (mode === "listening" && !talking) speak(later.splice(0).map((r) => r.id)).catch((error) => stop(error));
    },
    skip() {
      if (mode !== "speaking") return;
      hush?.();
      to("listening");
      record();
    },
  };
}

/** The same words, written so that they sound right. "16:15" becomes "4:15 PM", and "PMT74J" becomes "P, M, T, 7, 4, J". */
export function speakable(text, language = navigator.language) {
  const english = language.startsWith("en");
  return text
    .replace(/https?:\/\/(www\.)?/g, "").replace(/[*_#`|]+/g, " ")
    .replace(/\b[A-Z0-9]{6}\b/g, (code) => (/^\d+$/.test(code) ? code : [...code].join(", ")))
    .replace(/\b([01]?\d|2[0-3]):([0-5]\d)\b/g, (all, hour, minute) => (!english ? all.replace(/^0(\d)/, "$1")
      : `${hour % 12 || 12}${minute === "00" ? "" : `:${minute}`} ${hour < 12 ? "AM" : "PM"}`))
    .replace(/\s+/g, " ").trim();
}

/** Browsers cut off a long text after about 15 seconds, so it is read in short pieces. */
export function pieces(text) {
  const parts = [];
  for (const sentence of text.match(/[^.!?]+(?:[.!?]+(?!\s|$)[^.!?]+)*[.!?]*/g) ?? []) {
    let part = "";
    for (const word of sentence.trim().split(" ")) {
      if (part && part.length + word.length > 160) { parts.push(part); part = ""; }
      part += (part && " ") + word;
    }
    if (part) parts.push(part);
  }
  return parts;
}

function bestVoice() {
  const same = speechSynthesis.getVoices().filter((v) => v.lang.replace("_", "-").slice(0, 2) === navigator.language.slice(0, 2));
  const score = (v) => (/natural|premium|enhanced|siri/i.test(v.name) ? 4 : /google/i.test(v.name) ? 2 : 0)
    + (v.lang.replace("_", "-") === navigator.language ? 1 : 0);
  return same.sort((a, b) => score(b) - score(a))[0];
}
if (canBuiltIn) speechSynthesis.getVoices();   // some browsers only load the list once it is asked for

// Android repeats itself when it listens without a break.
const LONG_LISTEN = !/android/i.test(navigator.userAgent);
const NUDGE = 20_000;       // after this much quiet, ask if they are still there

export function builtIn({ send, state, over, hello }) {
  let live = true, mode = "", ear = null, later = [];
  let hush = null;          // stops what is being said
  let quietSince = 0, nudged = false, troubles = 0, restart;

  function listen() {
    if (!live) return;
    mode = "listening";
    state("listening");
    const mine = ear = new Recognition();
    mine.lang = navigator.language;
    mine.interimResults = true;
    mine.continuous = LONG_LISTEN;
    let heard = "", pause, closed = false, quiet;
    const close = () => {
      if (closed) return false;
      closed = true;
      clearTimeout(pause);
      clearTimeout(quiet);
      if (ear === mine) ear = null;
      return live;
    };
    const finish = () => {
      if (!close()) return;
      try { mine.abort(); } catch { /* it had stopped already */ }
      if (heard) return void turn(heard).catch((error) => stop(error));
      if (later.length) return void say("");
      if (performance.now() - quietSince > GIVE_UP) return stop("quiet");
      if (!nudged && performance.now() - quietSince > NUDGE) {
        nudged = true;
        return void say("Are you still there?");
      }
      restart = setTimeout(listen, 300);
    };
    mine.finish = finish;
    mine.onresult = (event) => {
      heard = [...event.results].map((r) => r[0].transcript.trim()).filter(Boolean).join(" ");
      if (!heard || closed) return;
      troubles = 0;
      state("listening", heard);
      clearTimeout(pause);
      // People stop for breath in the middle of a phone number.
      const digits = heard.replace(/\D/g, "").length, counting = /\d\W*$/.test(heard) && digits > 2 && digits < 10;
      pause = setTimeout(finish, counting ? 2600 : 1300);
    };
    mine.onerror = (event) => {
      if (["not-allowed", "service-not-allowed"].includes(event.error)) stop(new DOMException("", "NotAllowedError"));
      else if (event.error === "audio-capture") stop(new DOMException("", "NotFoundError"));
      else if (event.error === "network" && ++troubles > 2) {
        stop(new Error("This browser cannot turn speech into text. Chrome, Edge and Safari can."));
      }
    };
    mine.onend = finish;
    // Some browsers go quiet without saying that they stopped.
    quiet = setTimeout(() => { if (!heard) finish(); }, NUDGE + 1000);
    try { mine.start(); } catch { finish(); }
  }

  async function turn(words) {
    mode = "thinking";
    state("thinking");
    const replies = await send(words);
    await say(replies ? replies.map((r) => r.text).join(" ") : "Sorry, something went wrong. Please say that again.");
  }

  /** One piece at a time. A browser sometimes forgets to say that it has finished, so there is a time limit too. */
  const speak = (text) => new Promise((done) => {
    const voice = new SpeechSynthesisUtterance(text);
    const end = (whole) => { clearTimeout(limit); hush = null; done(whole); };
    const limit = setTimeout(() => { speechSynthesis.cancel(); end(true); }, 4000 + text.length * 120);
    speak.now = voice;   // without this, Chrome can throw the voice away while it talks
    voice.lang = navigator.language;
    voice.voice = bestVoice() ?? null;
    voice.onend = voice.onerror = () => end(true);
    hush = () => { end(false); speechSynthesis.cancel(); };
    speechSynthesis.speak(voice);
  });

  async function say(text) {
    if (!live) return;
    const all = [text, ...later.map((r) => r.text)].filter(Boolean).join(" ");
    later = [];
    if (all) {
      mode = "speaking";
      state("speaking");
      for (const piece of pieces(speakable(all))) if (!await speak(piece) || !live) break;
    }
    if (!live) return;
    if (later.length) return say("");
    if (text !== "Are you still there?") {
      quietSince = performance.now();
      nudged = false;
    }
    listen();
  }

  function stop(reason) {
    if (!live) return;
    live = false;
    clearTimeout(restart);
    ear?.abort();
    hush?.();
    speechSynthesis.cancel();
    if (reason) over(reason);
  }
  return {
    stop: () => stop(),
    start() {
      speechSynthesis.cancel();   // something left over from before would block us
      return say(hello);
    },
    skip() { hush?.(); },
    tell(replies) {
      later.push(...replies);
      if (mode === "listening") ear?.finish();
    },
  };
}
