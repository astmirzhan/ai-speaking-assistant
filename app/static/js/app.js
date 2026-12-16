// Voice recording in the browser (MediaRecorder) + mock analysis.
// Works in Chrome, Edge, Firefox and Safari 14.1+.
// Microphone access needs HTTPS or http://localhost.

const recordBtn = document.getElementById("record-btn");
const statusEl = document.getElementById("record-status");
const timerEl = document.getElementById("timer");
const playback = document.getElementById("playback");
const resultBlock = document.getElementById("result-block");

const MAX_SECONDS = 120; // IELTS Part 2 answer is up to 2 minutes

let recorder = null;
let stream = null;
let chunks = [];
let seconds = 0;
let timerId = null;

// Chrome/Firefox record webm/opus, Safari records mp4/aac.
function pickMimeType() {
  const types = ["audio/webm;codecs=opus", "audio/webm", "audio/mp4", "audio/ogg;codecs=opus"];
  return types.find((t) => MediaRecorder.isTypeSupported(t)) || "";
}

function extFor(mime) {
  if (mime.includes("mp4")) return "m4a";
  if (mime.includes("ogg")) return "ogg";
  return "webm";
}

function formatTime(s) {
  return `${String(Math.floor(s / 60)).padStart(2, "0")}:${String(s % 60).padStart(2, "0")}`;
}

function setStatus(text) {
  statusEl.textContent = text;
}

function isSupported() {
  return !!(navigator.mediaDevices && navigator.mediaDevices.getUserMedia && window.MediaRecorder);
}

async function startRecording() {
  if (!isSupported()) {
    setStatus("Браузер не поддерживает запись. Откройте сайт по HTTPS в Chrome или Safari.");
    return;
  }

  try {
    stream = await navigator.mediaDevices.getUserMedia({ audio: true });
  } catch (err) {
    setStatus(
      err.name === "NotAllowedError"
        ? "Нет доступа к микрофону. Разрешите его в настройках браузера."
        : "Не удалось включить микрофон: " + err.message
    );
    return;
  }

  const mimeType = pickMimeType();
  recorder = mimeType ? new MediaRecorder(stream, { mimeType }) : new MediaRecorder(stream);
  chunks = [];
  recorder.ondataavailable = (e) => e.data.size && chunks.push(e.data);
  recorder.onstop = onRecordingStopped;
  recorder.start(250); // timeslice: Safari delivers data reliably this way

  seconds = 0;
  timerEl.textContent = formatTime(0);
  timerId = setInterval(() => {
    timerEl.textContent = formatTime(++seconds);
    if (seconds >= MAX_SECONDS) stopRecording();
  }, 1000);

  recordBtn.classList.add("recording");
  recordBtn.setAttribute("aria-pressed", "true");
  setStatus("Идёт запись… нажмите, чтобы остановить");
  playback.classList.add("hidden");
  resultBlock.classList.add("hidden");
}

function stopRecording() {
  if (!recorder || recorder.state === "inactive") return;
  clearInterval(timerId);
  recorder.stop();
  stream.getTracks().forEach((t) => t.stop()); // turn the mic indicator off
  recordBtn.classList.remove("recording");
  recordBtn.setAttribute("aria-pressed", "false");
}

async function onRecordingStopped() {
  const mime = recorder.mimeType || chunks[0]?.type || "audio/webm";
  const blob = new Blob(chunks, { type: mime });

  if (playback.src) URL.revokeObjectURL(playback.src);
  playback.src = URL.createObjectURL(blob);
  playback.classList.remove("hidden");

  await analyze(blob, mime);
}

async function analyze(blob, mime) {
  recordBtn.disabled = true;
  setStatus("Анализируем ответ…");

  const form = new FormData();
  form.append("audio", blob, `answer.${extFor(mime)}`);
  form.append("question_id", document.getElementById("question-block").dataset.questionId);

  try {
    const res = await fetch("/api/analyze", { method: "POST", body: form });
    if (!res.ok) throw new Error(res.status);
    renderResult(await res.json());
    setStatus("Готово! Можно записать ещё раз");
  } catch (e) {
    setStatus("Ошибка при отправке, попробуйте ещё раз");
  } finally {
    recordBtn.disabled = false;
  }
}

function renderResult(data) {
  document.getElementById("band-value").textContent = data.band;
  document.getElementById("transcript").textContent = data.transcript;

  const criteria = document.getElementById("criteria");
  criteria.innerHTML = "";
  for (const [name, score] of Object.entries(data.criteria)) {
    const li = document.createElement("li");
    li.append(name, Object.assign(document.createElement("b"), { textContent: score }));
    criteria.appendChild(li);
  }

  const feedback = document.getElementById("feedback");
  feedback.innerHTML = "";
  for (const tip of data.feedback) {
    feedback.appendChild(Object.assign(document.createElement("li"), { textContent: tip }));
  }

  resultBlock.classList.remove("hidden");
}

recordBtn.addEventListener("click", () =>
  recorder && recorder.state === "recording" ? stopRecording() : startRecording()
);

// ---- Questions ----
let currentPart = ""; // "" = all parts

function renderQuestion(q) {
  document.getElementById("question-block").dataset.questionId = q.id;
  document.getElementById("question-part").textContent = `Part ${q.part}`;
  document.getElementById("question-topic").textContent = q.topic;
  document.getElementById("question-text").textContent = q.text;

  const cue = document.getElementById("cue");
  const bullets = document.getElementById("cue-bullets");
  bullets.innerHTML = "";
  for (const b of q.bullets) bullets.appendChild(Object.assign(document.createElement("li"), { textContent: b }));
  document.getElementById("cue-explain").textContent = q.explain;
  cue.classList.toggle("hidden", q.bullets.length === 0);

  playback.classList.add("hidden");
  resultBlock.classList.add("hidden");
}

async function loadQuestion() {
  const url = currentPart ? `/api/question?part=${currentPart}` : "/api/question";
  renderQuestion(await (await fetch(url)).json());
}

document.getElementById("next-question").addEventListener("click", loadQuestion);

document.querySelectorAll("#part-tabs .tab").forEach((tab) =>
  tab.addEventListener("click", () => {
    document.querySelectorAll("#part-tabs .tab").forEach((t) => t.classList.remove("active"));
    tab.classList.add("active");
    currentPart = tab.dataset.part;
    loadQuestion();
  })
);

// ---- Sign up form ----
const signupForm = document.getElementById("signup-form");
const signupMsg = document.getElementById("signup-msg");

function showSignupMsg(text, ok) {
  signupMsg.textContent = text;
  signupMsg.className = "form-msg " + (ok ? "ok" : "error");
}

signupForm.addEventListener("submit", async (e) => {
  e.preventDefault();
  const nameInput = signupForm.elements.name;
  const contactInput = signupForm.elements.contact;
  const name = nameInput.value.trim();
  const contact = contactInput.value.trim();

  nameInput.classList.toggle("invalid", name.length < 2);
  contactInput.classList.toggle("invalid", contact.length < 3);
  if (name.length < 2 || contact.length < 3) {
    showSignupMsg("Заполните имя и контакт", false);
    return;
  }

  const button = signupForm.querySelector("button");
  button.disabled = true;
  try {
    const res = await fetch("/api/signup", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ name, contact }),
    });
    if (res.ok) {
      signupForm.reset();
      showSignupMsg("Спасибо! Мы скоро с вами свяжемся.", true);
    } else if (res.status === 422) {
      const err = await res.json();
      const field = err.detail?.[0]?.loc?.at(-1);
      if (field && signupForm.elements[field]) signupForm.elements[field].classList.add("invalid");
      showSignupMsg((err.detail?.[0]?.msg || "Проверьте данные").replace(/^Value error, /, ""), false);
    } else {
      throw new Error(res.status);
    }
  } catch {
    showSignupMsg("Не удалось отправить, попробуйте ещё раз", false);
  } finally {
    button.disabled = false;
  }
});
