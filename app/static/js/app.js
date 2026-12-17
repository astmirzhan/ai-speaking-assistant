// A session collects every answer first. Scoring starts only after the final answer.
const recordBtn = document.getElementById("record-btn");
const statusEl = document.getElementById("record-status");
const timerEl = document.getElementById("timer");
const playback = document.getElementById("playback");
const consentInput = document.getElementById("record-consent");
const consentError = document.getElementById("record-consent-error");
const practiceSection = document.getElementById("practice");
const reportSection = document.getElementById("session-report");
const nextAnswerButton = document.getElementById("next-answer");

const MAX_SECONDS = 120;
const CONSENT_STORAGE_KEY = "ieltsRecordingConsentV2";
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
let comparisonClips = null;
const exportButton = document.getElementById("export-eval");

function audioDataUrl(blob) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(reader.result);
    reader.onerror = reject;
    reader.readAsDataURL(blob);
  });
}

function loadRecordingConsent() {
  try {
    consentInput.checked = localStorage.getItem(CONSENT_STORAGE_KEY) === "accepted";
  } catch {
    // If browser storage is unavailable, the user can still consent for this page visit.
  }
}

function saveRecordingConsent(accepted) {
  try {
    if (accepted) localStorage.setItem(CONSENT_STORAGE_KEY, "accepted");
    else localStorage.removeItem(CONSENT_STORAGE_KEY);
  } catch {
    // Consent remains usable for this page visit if browser storage is unavailable.
  }
}

loadRecordingConsent();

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

async function startSession(mode, part = null) {
  const buttons = document.querySelectorAll("[data-start-part], #start-full-exam");
  buttons.forEach((button) => { button.disabled = true; });
  try {
    const params = new URLSearchParams({ mode });
    if (part !== null) params.set("part", String(part));
    const response = await fetch(`/api/session/questions?${params}`);
    if (!response.ok) throw new Error("Не удалось подготовить вопросы");
    const data = await response.json();
    comparisonClips = mode === "full" && document.getElementById("keep-eval-audio").checked ? [] : null;
    exportButton.onclick = null;
    sessionMode = data.mode;
    sessionPart = data.part;
    sessionQuestions = data.questions;
    sessionIndex = 0;
    sessionAnswers = [];
    document.getElementById("part2-notes").value = "";
    document.getElementById("session-report").classList.add("hidden");
    document.getElementById("parts").classList.add("hidden");
    practiceSection.classList.remove("hidden");
    renderSessionQuestion();
    practiceSection.scrollIntoView({ behavior: "smooth", block: "start" });
  } catch (error) {
    window.alert(error.message || "Не удалось начать тренировку");
  } finally {
    buttons.forEach((button) => { button.disabled = false; });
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
    if (!response.ok) throw new Error(`Ошибка обработки: ${response.status}`);
    const data = await response.json();
    if (comparisonClips) comparisonClips[sessionIndex] = audio;
    sessionAnswers[sessionIndex] = {
      question_id: data.question_id,
      transcript: data.transcript,
      metrics: data.metrics || {},
      word_timings: data.word_timings || [],
    };
    statusEl.textContent = "Ответ сохранён для общего разбора.";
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

function renderReport(report) {
  exportButton.classList.toggle("hidden", !comparisonClips);
  exportButton.onclick = async () => {
    exportButton.disabled = true;
    try {
      const bundle = {report, answers: await Promise.all(sessionAnswers.map(async (answer, i) => ({
        ...answer, part: sessionQuestions[i].part, question: report.answers[i].question,
        audio: await audioDataUrl(comparisonClips[i]),
      })))};
      const url = URL.createObjectURL(new Blob([JSON.stringify(bundle)], {type: "application/json"}));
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
  };
  document.getElementById("report-title").textContent = report.mode === "full"
    ? "Итоговый отчёт по Speaking"
    : `Отчёт по Part ${report.part}`;
  document.getElementById("report-mode-label").textContent = report.mode === "full"
    ? "ПОЛНЫЙ SPEAKING TEST"
    : `ТРЕНИРОВКА PART ${report.part}`;
  document.getElementById("report-answer-count").textContent = `${report.answer_count} ответов`;
  document.getElementById("session-band").textContent = report.band ?? "—";

  const criteria = document.getElementById("session-criteria");
  criteria.replaceChildren();
  for (const [name, value] of Object.entries(report.criteria)) {
    const li = document.createElement("li");
    const label = document.createElement("span");
    const score = document.createElement("b");
    label.textContent = name;
    score.textContent = value == null ? "Недостаточно данных" : value.toFixed(1);
    li.append(label, score);
    criteria.append(li);
  }
  const criterionValues = Object.values(report.criteria);
  const meanScore = report.mean_score ?? criterionValues.reduce((sum, value) => sum + value, 0) / criterionValues.length;
  document.getElementById("session-calculation").textContent =
    report.band == null ? "Общий балл требует оценки всех четырёх критериев." : `Расчёт: (${criterionValues.map((value) => value.toFixed(1)).join(" + ")}) ÷ ${criterionValues.length} = ${meanScore.toFixed(2)} → Band ${Number(report.band).toFixed(1)}`;

  const tips = document.getElementById("session-feedback");
  tips.replaceChildren();
  for (const tip of report.feedback) {
    const li = document.createElement("li");
    li.textContent = tip;
    tips.append(li);
  }

  const disclaimer = document.getElementById("session-disclaimer");
  disclaimer.textContent = report.disclaimer || "Оценка ориентировочная и не является официальным результатом IELTS.";
  const partReports = document.getElementById("session-parts");
  partReports.replaceChildren();
  for (const part of report.parts || []) {
    const card = document.createElement("article");
    card.className = "part-analysis";
    const heading = document.createElement("h3");
    heading.textContent = part.part ? `Разбор Part ${part.part}` : "Разбор всей попытки";
    card.append(heading);
    const details = part.details || {};
    const criterionKeys = {
      fluency_coherence: "Fluency & Coherence",
      lexical_resource: "Lexical Resource",
      grammar: "Grammatical Range & Accuracy",
      pronunciation: "Pronunciation",
    };
    const criterionLabels = {
      fluency_coherence: "Fluency & Coherence · Беглость и связность",
      lexical_resource: "Lexical Resource · Словарный запас",
      grammar: "Grammatical Range & Accuracy · Грамматика",
      pronunciation: "Pronunciation · Произношение",
    };
    const scorecardWrap = document.createElement("div");
    scorecardWrap.className = "analysis-table-wrap";
    const scorecard = document.createElement("table");
    scorecard.className = "analysis-table criterion-table";
    const scoreHead = document.createElement("thead");
    const scoreHeadRow = document.createElement("tr");
    for (const label of ["Критерий", "Оценка", "Ближайшие границы", "Обоснование и примеры"]) {
      const th = document.createElement("th");
      th.scope = "col";
      th.textContent = label;
      scoreHeadRow.append(th);
    }
    scoreHead.append(scoreHeadRow);
    const scoreBody = document.createElement("tbody");
    for (const [criterion, note] of Object.entries(details.comments || {})) {
      const band = part.criteria?.[criterionKeys[criterion]];
      const row = document.createElement("tr");
      appendTableCell(row, criterionLabels[criterion] || criterion, "criterion-name");
      appendTableCell(row, band?.toFixed(1), "criterion-band");
      const lowerBand = band > 0 ? (band - 0.5).toFixed(1) : "—";
      const upperBand = band != null && band < 9 ? (band + 0.5).toFixed(1) : "—";
      appendTableCell(row, `${lowerBand} / ${upperBand}`, "criterion-borderline");
      const evidence = document.createElement("td");
      const evidenceText = document.createElement("p");
      evidenceText.textContent = note.comment;
      const borderlineText = document.createElement("p");
      borderlineText.className = "review-borderline";
      borderlineText.textContent = note.borderline;
      evidence.append(evidenceText, borderlineText);
      row.append(evidence);
      scoreBody.append(row);
    }
    scorecard.append(scoreHead, scoreBody);
    scorecardWrap.append(scorecard);
    card.append(scorecardWrap);
    for (const [kind, answerInfo] of [["Сильный ответ", details.strongest_answer], ["Ответ для роста", details.weakest_answer]]) {
      if (!answerInfo?.why) continue;
      const p = document.createElement("p");
      p.textContent = `${kind} · вопрос ${answerInfo.question}: ${answerInfo.why}`;
      card.append(p);
    }
    if (details.main_issue?.issue) {
      const p = document.createElement("p");
      p.textContent = `Для практики: ${details.main_issue.issue} ${details.main_issue.drill} ${details.main_issue.success_check}`;
      card.append(p);
    }
    if (details.corrections?.length) {
      const correctionsHeading = document.createElement("h4");
      correctionsHeading.className = "corrections-heading";
      correctionsHeading.textContent = "Точечные исправления";
      const correctionWrap = document.createElement("div");
      correctionWrap.className = "analysis-table-wrap";
      const correctionTable = document.createElement("table");
      correctionTable.className = "analysis-table correction-table";
      const correctionHead = document.createElement("thead");
      const correctionHeadRow = document.createElement("tr");
      for (const label of ["Вопрос / время", "Исходная фраза", "Минимальное исправление", "Почему это важно", "Подсказка во время речи"]) {
        const th = document.createElement("th");
        th.scope = "col";
        th.textContent = label;
        correctionHeadRow.append(th);
      }
      correctionHead.append(correctionHeadRow);
      const correctionBody = document.createElement("tbody");
      for (const correction of details.corrections) {
        const row = document.createElement("tr");
        const location = `Part ${report.answers[correction.question - 1].part} · вопрос ${correction.question}${correction.timestamp ? ` (${correction.timestamp})` : ""}`;
        appendTableCell(row, location, "correction-location");
        appendTableCell(row, correction.original, "correction-original");
        const fixed = document.createElement("td");
        const correctionType = document.createElement("strong");
        correctionType.textContent = correction.type === "style" ? "Можно естественнее" : (correction.category || "Ошибка");
        const fixedPhrase = document.createElement("p");
        fixedPhrase.textContent = correction.corrected;
        fixed.append(correctionType, fixedPhrase);
        row.append(fixed);
        appendTableCell(row, correction.why, "correction-explanation");
        appendTableCell(row, correction.speaking_tip, "correction-tip");
        correctionBody.append(row);
      }
      correctionTable.append(correctionHead, correctionBody);
      correctionWrap.append(correctionTable);
      card.append(correctionsHeading, correctionWrap);
    }
    partReports.append(card);
  }

  const reviews = document.getElementById("session-answers");
  reviews.replaceChildren();
  report.answers.forEach((answer, index) => {
    const detail = document.createElement("details");
    const summary = document.createElement("summary");
    summary.textContent = report.mode === "full"
      ? `Part ${answer.part} · ответ ${index + 1}`
      : `Вопрос ${index + 1}`;
    const question = document.createElement("p");
    question.className = "review-question";
    question.textContent = answer.question;
    const transcript = document.createElement("p");
    transcript.className = "review-transcript";
    transcript.textContent = answer.transcript;
    const partAnswerIndex = index;
    const partDetails = report.parts[0]?.details || {};
    const answerReview = partDetails.per_answer?.[partAnswerIndex];
    detail.append(summary, question, transcript);
    if (answerReview?.strength) appendLabeledText(detail, "Что получилось", answerReview.strength, "review-note");
    if (answerReview?.focus) appendLabeledText(detail, "Что улучшить", answerReview.focus, "review-focus");
    const improved = partDetails.improved_answer;
    if (improved?.question === partAnswerIndex + 1 && improved.text) {
      appendLabeledText(detail, "Вариант ответа с исправлениями", improved.text, "improved-answer");
      if (improved.optional_development) appendLabeledText(detail, "Идея для развития", improved.optional_development, "review-development");
    }
    reviews.append(detail);
  });

  practiceSection.classList.add("hidden");
  document.getElementById("parts").classList.remove("hidden");
  reportSection.classList.remove("hidden");
  reportSection.scrollIntoView({ behavior: "smooth", block: "start" });
}

function appendLabeledText(parent, labelText, valueText, className = "") {
  if (!valueText) return;
  const block = document.createElement("div");
  if (className) block.className = className;
  const label = document.createElement("strong");
  label.textContent = labelText;
  const value = document.createElement("p");
  value.textContent = valueText;
  block.append(label, value);
  parent.append(block);
}

function appendTableCell(row, valueText, className = "") {
  const cell = document.createElement("td");
  if (className) cell.className = className;
  cell.textContent = valueText || "—";
  row.append(cell);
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
    if (!response.ok) throw new Error(`Не удалось подготовить анализ: ${response.status}`);
    renderReport(await response.json());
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

consentInput.addEventListener("change", () => {
  saveRecordingConsent(consentInput.checked);
  consentError.classList.add("hidden");
  if (!consentInput.checked && recorder?.state === "recording") {
    consentRevokedDuringRecording = true;
    stopRecording();
  }
});

document.querySelectorAll("[data-start-part]").forEach((button) => {
  button.addEventListener("click", () => startSession("part", Number(button.dataset.startPart)));
});
document.getElementById("start-full-exam").addEventListener("click", () => startSession("full"));
document.getElementById("exit-session").addEventListener("click", () => {
  if (!window.confirm("Выйти из тренировки? Незавершённые ответы не попадут в отчёт.")) return;
  if (recorder?.state === "recording") {
    consentRevokedDuringRecording = true;
    stopRecording();
  }
  sessionMode = null;
  sessionQuestions = [];
  sessionAnswers = [];
  practiceSection.classList.add("hidden");
  reportSection.classList.add("hidden");
  document.getElementById("parts").classList.remove("hidden");
});

// ---- Sign-up form ----
const signupForm = document.getElementById("signup-form");
const signupMsg = document.getElementById("signup-msg");

function showSignupMsg(text, ok) {
  signupMsg.textContent = text;
  signupMsg.className = "form-msg " + (ok ? "ok" : "error");
}

signupForm.addEventListener("submit", async (event) => {
  event.preventDefault();
  const nameInput = signupForm.elements.name;
  const contactInput = signupForm.elements.contact;
  const name = nameInput.value.trim();
  const contact = contactInput.value.trim();
  nameInput.classList.toggle("invalid", name.length < 2);
  contactInput.classList.toggle("invalid", contact.length < 3);
  if (name.length < 2 || contact.length < 3) {
    showSignupMsg("Заполни имя и контакт", false);
    return;
  }
  const button = signupForm.querySelector("button");
  button.disabled = true;
  try {
    const response = await fetch("/api/signup", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ name, contact }),
    });
    if (response.ok) {
      signupForm.reset();
      showSignupMsg("Спасибо! Мы скоро с тобой свяжемся.", true);
    } else if (response.status === 422) {
      const error = await response.json();
      const field = error.detail?.[0]?.loc?.at(-1);
      if (field && signupForm.elements[field]) signupForm.elements[field].classList.add("invalid");
      showSignupMsg((error.detail?.[0]?.msg || "Проверь данные").replace(/^Value error, /, ""), false);
    } else {
      throw new Error(response.status);
    }
  } catch {
    showSignupMsg("Не удалось отправить заявку. Попробуй ещё раз.", false);
  } finally {
    button.disabled = false;
  }
});
