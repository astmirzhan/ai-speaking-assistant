// Result page: renders a saved session report (the JSON is embedded in the page).
// The rendering code is Bektas's renderReport from app.js, unchanged except for page sections.

function renderReport(report) {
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
    // Older saved reports have one review per part with its own band; new ones have one review for the attempt.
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
      appendTableCell(row, band == null ? "—" : band.toFixed(1), "criterion-band");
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
        const answerPart = part.part || report.answers[correction.question - 1]?.part;
        const location = `Part ${answerPart} · вопрос ${correction.question}${correction.timestamp ? ` (${correction.timestamp})` : ""}`;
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
    // Older reports stored a review per part (answer.part_review); new ones have one review for all answers.
    const partAnswerIndex = answer.part_review
      ? report.answers.slice(0, index).filter((item) => item.part === answer.part).length
      : index;
    const partDetails = answer.part_review?.details || report.parts?.[0]?.details || {};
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

const reportData = document.getElementById("report-data");
if (reportData) renderReport(JSON.parse(reportData.textContent));
