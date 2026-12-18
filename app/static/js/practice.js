// Practice page: one part or a full test. Every answer is transcribed right after «Стоп»;
// scoring starts only after the final answer, then the browser opens the result page.
const recordBtn = document.getElementById("record-btn");
const statusEl = document.getElementById("record-status");
const timerEl = document.getElementById("timer");
const playback = document.getElementById("playback");
const consentInput = document.getElementById("record-consent");
const consentError = document.getElementById("record-consent-error");
const practiceSection = document.getElementById("practice");
const nextAnswerButton = document.getElementById("next-answer");

const MAX_SECONDS = 120;
let recorder = null;
let stream = null;
let chunks = [];
let seconds = 0;
let timerId = null;
let consentRevokedDuringRecording = false;
let sessionMode = null;
let sessionPart = null;
let sessionQuestions = [];
let sessionIndex = 0;
let sessionAnswers = [];
let transcribing = false;

function formatTime(value) {
  return `${String(Math.floor(value / 60)).padStart(2, "0")}:${String(value % 60).padStart(2, "0")}`;
}

function pickMimeType() {
  const types = ["audio/webm;codecs=opus", "audio/webm", "audio/mp4", "audio/ogg;codecs=opus"];
  return types.find((type) => MediaRecorder.isTypeSupported(type)) || "";
}

function extFor(mime) {
  if (mime.includes("mp4")) return "m4a";
  if (mime.includes("ogg")) return "ogg";
  return "webm";
}

function updateProgress() {
  const question = sessionQuestions[sessionIndex];
  if (sessionMode === "full") {
    if (question.part === 2) {
      document.getElementById("session-progress").textContent = "Часть 2 из 3 · карточка 1 из 1";
    } else {
      const questionsInPartBefore = sessionQuestions.slice(0, sessionIndex).filter((item) => item.part === question.part).length;
      const questionsInPart = sessionQuestions.filter((item) => item.part === question.part).length;
      document.getElementById("session-progress").textContent = `Часть ${question.part} из 3 · вопрос ${questionsInPartBefore + 1} из ${questionsInPart}`;
    }
    document.getElementById("session-step").textContent = `Полный тест · вопрос ${sessionIndex + 1} из ${sessionQuestions.length}`;
  } else if (sessionPart === 2) {
    document.getElementById("session-progress").textContent = "Part 2 · карточка 1 из 1";
    document.getElementById("session-step").textContent = "Тренировка одной части";
  } else {
    document.getElementById("session-progress").textContent = `Part ${sessionPart} · вопрос ${sessionIndex + 1} из ${sessionQuestions.length}`;
    document.getElementById("session-step").textContent = "Тренировка одной части";
  }
}

function renderSessionQuestion() {
  const question = sessionQuestions[sessionIndex];
  updateProgress();
  const block = document.getElementById("question-block");
  block.dataset.questionId = question.id;
  document.getElementById("question-part").textContent = `Part ${question.part}`;
  document.getElementById("question-topic").textContent = question.topic;
  document.getElementById("question-text").textContent = question.text;
  const cue = document.getElementById("cue");
  const bullets = document.getElementById("cue-bullets");
  bullets.replaceChildren();
  for (const bullet of question.bullets || []) {
    const li = document.createElement("li");
    li.textContent = bullet;
    bullets.append(li);
  }
  document.getElementById("cue-explain").textContent = question.explain || "";
  cue.classList.toggle("hidden", !question.bullets?.length);
  document.getElementById("part2-notes-wrap").classList.toggle("hidden", question.part !== 2);
  document.getElementById("next-question").classList.add("hidden");
  timerEl.textContent = "00:00";
  recordBtn.disabled = false;
  recordBtn.classList.remove("recording");
  recordBtn.setAttribute("aria-pressed", "false");
  recordBtn.setAttribute("aria-label", "Начать запись");
  statusEl.textContent = "Нажмите, чтобы начать запись";
  playback.pause();
  playback.removeAttribute("src");
  playback.classList.add("hidden");
  nextAnswerButton.classList.add("hidden");
  consentError.classList.add("hidden");
}

// Full test only: Bektas's "keep a copy for teachers" option. Audio stays in this tab (never on the server).
const keepAudioInput = document.getElementById("keep-eval-audio");
let comparisonClips = null;

function audioDataUrl(blob) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(reader.result);
    reader.onerror = reject;
    reader.readAsDataURL(blob);
  });
}

async function exportBundle(report) {
  const exportButton = document.getElementById("export-eval");
  exportButton.disabled = true;
  try {
    const bundle = { report, answers: await Promise.all(sessionAnswersForExport.map(async (answer, i) => ({
      ...answer, part: sessionQuestions[i].part, question: report.answers[i].question,
      audio: await audioDataUrl(comparisonClips[i]),
    }))) };
    const url = URL.createObjectURL(new Blob([JSON.stringify(bundle)], { type: "application/json" }));
    const link = document.createElement("a");
    link.href = url;
    link.download = "speaking-session.json";
    link.click();
    setTimeout(() => URL.revokeObjectURL(url), 60000);
  } catch {
    window.alert("Не удалось сохранить записи. Повторите скачивание в этой вкладке.");
  } finally {
    exportButton.disabled = false;
  }
}

let sessionAnswersForExport = [];

function showExportPanel(report) {
  document.getElementById("practice-body").classList.add("hidden");
  document.getElementById("export-panel").classList.remove("hidden");
  document.getElementById("open-result").href = report.result_url;
  document.getElementById("export-eval").onclick = () => exportBundle(report);
}

async function startSession(mode, part = null) {
  const loading = document.getElementById("session-loading");
  try {
    const params = new URLSearchParams({ mode });
    if (part !== null) params.set("part", String(part));
    const response = await fetch(`/api/session/questions?${params}`);
    if (!response.ok) throw new Error("Не удалось подготовить вопросы. Обновите страницу.");
    const data = await response.json();
    sessionMode = data.mode;
    sessionPart = data.part;
    sessionQuestions = data.questions;
    sessionIndex = 0;
    sessionAnswers = [];
    document.getElementById("part2-notes").value = "";
    loading.classList.add("hidden");
    document.getElementById("practice-body").classList.remove("hidden");
    renderSessionQuestion();
  } catch (error) {
    loading.textContent = error.message || "Не удалось начать тренировку";
  }
}

function startRecording() {
  if (!consentInput.checked) {
    consentError.classList.remove("hidden");
    consentInput.focus();
    statusEl.textContent = "Перед записью подтверди согласие";
    return;
  }
  consentError.classList.add("hidden");
  if (!(navigator.mediaDevices?.getUserMedia && window.MediaRecorder)) {
    statusEl.textContent = "Браузер не поддерживает запись. Открой сайт по HTTPS в Chrome или Safari.";
    return;
  }

  navigator.mediaDevices.getUserMedia({ audio: true }).then((audioStream) => {
    if (!consentInput.checked) {
      audioStream.getTracks().forEach((track) => track.stop());
      consentError.classList.remove("hidden");
      return;
    }
    stream = audioStream;
    const mimeType = pickMimeType();
    recorder = mimeType ? new MediaRecorder(stream, { mimeType }) : new MediaRecorder(stream);
    chunks = [];
    consentRevokedDuringRecording = false;
    recorder.ondataavailable = (event) => { if (event.data.size) chunks.push(event.data); };
    recorder.onstop = onRecordingStopped;
    recorder.start(250);
    seconds = 0;
    timerEl.textContent = formatTime(0);
    timerId = setInterval(() => {
      timerEl.textContent = formatTime(++seconds);
      if (seconds >= MAX_SECONDS) stopRecording();
    }, 1000);
    recordBtn.classList.add("recording");
    recordBtn.setAttribute("aria-pressed", "true");
    recordBtn.setAttribute("aria-label", "Остановить запись");
    statusEl.textContent = "Идёт запись… нажми, чтобы закончить";
    nextAnswerButton.classList.add("hidden");
    playback.classList.add("hidden");
  }).catch((error) => {
    statusEl.textContent = error.name === "NotAllowedError"
      ? "Нет доступа к микрофону. Разреши его в настройках браузера."
      : "Не удалось включить микрофон. Попробуй ещё раз.";
  });
}

function stopRecording() {
  if (!recorder || recorder.state === "inactive") return;
  clearInterval(timerId);
  recorder.stop();
  stream?.getTracks().forEach((track) => track.stop());
  stream = null;
  recordBtn.classList.remove("recording");
  recordBtn.setAttribute("aria-pressed", "false");
  recordBtn.setAttribute("aria-label", "Начать запись");
}

async function onRecordingStopped() {
  if (!consentInput.checked || consentRevokedDuringRecording) {
    chunks = [];
    statusEl.textContent = "Согласие отозвано. Запись не отправлена на сервер.";
    return;
  }
  const mime = recorder.mimeType || chunks[0]?.type || "audio/webm";
  const audio = new Blob(chunks, { type: mime });
  if (playback.src) URL.revokeObjectURL(playback.src);
  playback.src = URL.createObjectURL(audio);
  playback.classList.remove("hidden");
  await transcribeAnswer(audio, mime);
}

async function transcribeAnswer(audio, mime) {
  if (transcribing) return;
  transcribing = true;
  recordBtn.disabled = true;
  statusEl.textContent = "Сохраняю ответ, оценка будет после всех вопросов…";
  const form = new FormData();
  form.append("audio", audio, `answer.${extFor(mime)}`);
  form.append("question_id", sessionQuestions[sessionIndex].id);
  form.append("consent", String(consentInput.checked));
  try {
    const response = await fetch("/api/session/transcribe", { method: "POST", body: form });
    if (response.status === 401) return goToLogin();
    if (response.status === 429) {
      statusEl.textContent = "На сегодня лимит тренировок исчерпан. Возвращайтесь завтра.";
      return;
    }
    if (!response.ok) throw new Error(`Ошибка обработки: ${response.status}`);
    const data = await response.json();
    if (sessionIndex === 0 && keepAudioInput) {
      comparisonClips = keepAudioInput.checked ? [] : null;
      keepAudioInput.disabled = true;
    }
    if (comparisonClips) comparisonClips[sessionIndex] = audio;
    sessionAnswers[sessionIndex] = {
      question_id: data.question_id,
      transcript: data.transcript,
      metrics: data.metrics || {},
      word_timings: data.word_timings || [],
      audio_ref: data.audio_ref || null,
    };
    // pending: the AI limit is reached or Gemini is down; the recording is kept and graded later.
    statusEl.textContent = data.pending
      ? "Сервис оценки сейчас недоступен. Ответ сохранён, оценка придёт позже."
      : "Ответ сохранён для общего разбора.";
    nextAnswerButton.textContent = sessionIndex === sessionQuestions.length - 1
      ? "Завершить и получить анализ"
      : "Следующий вопрос";
    nextAnswerButton.classList.remove("hidden");
  } catch (error) {
    statusEl.textContent = "Не удалось обработать ответ. Проверь соединение и запиши его ещё раз.";
    recordBtn.disabled = false;
  } finally {
    transcribing = false;
  }
}

function goToLogin() {
  window.location.href = `/login?next=${encodeURIComponent(window.location.pathname + window.location.search)}`;
}

async function finishSession() {
  nextAnswerButton.disabled = true;
  statusEl.textContent = "Собираю общий анализ по всем ответам…";
  try {
    const response = await fetch("/api/session/analyze", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ mode: sessionMode, part: sessionPart, answers: sessionAnswers }),
    });
    if (response.status === 401) return goToLogin();
    if (!response.ok) throw new Error(`Не удалось подготовить анализ: ${response.status}`);
    const report = await response.json();
    sessionAnswersForExport = sessionAnswers;
    sessionAnswers = [];  // saved on the server: leaving the page is safe now
    if (!report.queued && comparisonClips && comparisonClips.length === sessionQuestions.length) showExportPanel(report);
    else window.location.href = report.result_url;
  } catch {
    statusEl.textContent = "Не удалось получить анализ. Ответы остались в этой вкладке — попробуй ещё раз.";
    nextAnswerButton.disabled = false;
  }
}

nextAnswerButton.addEventListener("click", async () => {
  if (sessionIndex === sessionQuestions.length - 1) {
    await finishSession();
    return;
  }
  sessionIndex += 1;
  renderSessionQuestion();
  practiceSection.scrollIntoView({ behavior: "smooth", block: "start" });
});

recordBtn.addEventListener("click", () => {
  if (recorder?.state === "recording") stopRecording();
  else if (!transcribing && !recordBtn.disabled) startRecording();
});

consentInput.addEventListener("change", async () => {
  consentError.classList.add("hidden");
  if (!consentInput.checked && recorder?.state === "recording") {
    consentRevokedDuringRecording = true;
    stopRecording();
  }
  // First recording: the consent is saved to the account, so it is not asked again.
  if (consentInput.checked && consentInput.dataset.saveConsent) {
    const response = await fetch("/api/me/consent", { method: "POST" });
    if (response.status === 401) goToLogin();
  }
});

document.getElementById("exit-session").addEventListener("click", (event) => {
  if (!sessionAnswers.some(Boolean)) return;
  if (!window.confirm("Выйти из тренировки? Незавершённые ответы не попадут в отчёт.")) {
    event.preventDefault();
    return;
  }
  if (recorder?.state === "recording") {
    consentRevokedDuringRecording = true;
    stopRecording();
  }
});

window.addEventListener("beforeunload", (event) => {
  if (sessionAnswers.some(Boolean) || recorder?.state === "recording") event.preventDefault();
});

const partValue = practiceSection.dataset.part;
startSession(practiceSection.dataset.mode, partValue ? Number(partValue) : null);
