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
    const replies = await send(words);
    clearTimeout(slow);
    await filler;
    if (live) await speak(replies.map((r) => r.id));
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
    tell(replies) { if (mode === "listening" && !talking) speak(replies.map((r) => r.id)).catch((error) => stop(error)); },
  };
}

export function builtIn({ send, state, over, hello }) {
  let live = true, ear;
  function listen() {
    if (!live) return;
    state("listening");
    ear = new Recognition();
    ear.lang = navigator.language;
    let heard = "";
    ear.onresult = (event) => { heard = event.results[0][0].transcript; };
    ear.onerror = (event) => {
      if (["not-allowed", "service-not-allowed"].includes(event.error)) stop(new DOMException("", "NotAllowedError"));
      else if (["network", "audio-capture"].includes(event.error)) stop(new Error("Your browser could not listen."));
    };
    ear.onend = async () => {
      if (!live) return;
      if (!heard) return void setTimeout(listen, 300);
      state("thinking");
      const replies = await send(heard);
      say(replies.map((r) => r.text).join(" "));
    };
    ear.start();
  }
  function say(text) {
    if (!live) return;
    if (!text) return listen();
    state("speaking");
    const voice = new SpeechSynthesisUtterance(text);
    voice.lang = navigator.language;
    voice.onend = voice.onerror = listen;
    speechSynthesis.speak(voice);
  }
  function stop(reason) {
    if (!live) return;
    live = false;
    ear?.abort();
    speechSynthesis.cancel();
    if (reason) over(reason);
  }
  return { stop: () => stop(), start: async () => say(hello), tell() {} };
}
