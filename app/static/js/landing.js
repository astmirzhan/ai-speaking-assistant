// Landing page: the «Записаться» form (contacts for the team).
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
