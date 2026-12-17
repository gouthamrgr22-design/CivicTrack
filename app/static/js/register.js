"use strict";

/* CivicTrack citizen registration.
   POST /api/auth/register with only full_name, username and password.
   The server always validates the same rules and assigns the role. */

const registerForm = document.querySelector("#register-form");
const registerMessage = document.querySelector("#register-message");
const fullNameInput = document.querySelector("#full-name");
const usernameInput = document.querySelector("#register-username");
const passwordInput = document.querySelector("#register-password");
const registerButton = document.querySelector("#register-submit");
const registerButtonText = document.querySelector("#register-submit-text");

const USERNAME_PATTERN = /^[A-Za-z0-9][A-Za-z0-9_.-]{2,29}$/;

let isSubmitting = false;

function showMessage(message, type = "error") {
    registerMessage.textContent = message;
    registerMessage.dataset.type = type;
}

function clearMessage() {
    registerMessage.textContent = "";
    delete registerMessage.dataset.type;
}

function setFieldError(field, message) {
    const target = document.querySelector(`#${field}-error`);
    if (!target) return;
    target.textContent = message || "";
    target.dataset.type = message ? "error" : "";
}

function validateFullName() {
    const value = fullNameInput.value.trim();
    if (!value) {
        setFieldError("full-name", "Full name is required.");
        return false;
    }
    if (value.length < 2 || value.length > 100) {
        setFieldError("full-name", "Full name must contain 2–100 characters.");
        return false;
    }
    setFieldError("full-name", "");
    return true;
}

function validateUsername() {
    const value = usernameInput.value.trim();
    if (!value) {
        setFieldError("username", "Username is required.");
        return false;
    }
    if (!USERNAME_PATTERN.test(value)) {
        setFieldError(
            "username",
            "Use 3–30 characters: letters, numbers, dots, underscores or hyphens."
        );
        return false;
    }
    setFieldError("username", "");
    return true;
}

function validatePassword() {
    const value = passwordInput.value;
    if (!value) {
        setFieldError("password", "Password is required.");
        return false;
    }
    if (value.length < 12) {
        setFieldError("password", "Password must contain at least 12 characters.");
        return false;
    }
    if (value.length > 128) {
        setFieldError("password", "Password must not exceed 128 characters.");
        return false;
    }
    if (!/[A-Za-z]/.test(value)) {
        setFieldError("password", "Password must contain at least one letter.");
        return false;
    }
    if (!/[0-9]/.test(value)) {
        setFieldError("password", "Password must contain at least one number.");
        return false;
    }
    if (value.trim().length === 0) {
        setFieldError("password", "Password must contain more than spaces.");
        return false;
    }
    if (
        usernameInput.value.trim() &&
        value.toLowerCase() === usernameInput.value.trim().toLowerCase()
    ) {
        setFieldError("password", "Password must not be the same as your username.");
        return false;
    }
    setFieldError("password", "");
    return true;
}

function setSubmitting(submitting) {
    isSubmitting = submitting;
    registerButton.disabled = submitting;
    registerButtonText.textContent = submitting
        ? "Creating account..."
        : "Create Account";
}

document.querySelectorAll(".toggle-password").forEach((button) => {
    button.addEventListener("click", () => {
        const input = document.getElementById(button.dataset.target);
        if (!input) return;
        const hidden = input.type === "password";
        input.type = hidden ? "text" : "password";
        button.textContent = hidden ? "HIDE" : "SHOW";
        button.setAttribute("aria-label", hidden ? "Hide password" : "Show password");
        button.setAttribute("aria-pressed", String(hidden));
    });
});

fullNameInput.addEventListener("blur", validateFullName);
usernameInput.addEventListener("blur", validateUsername);
passwordInput.addEventListener("blur", validatePassword);

for (const input of [fullNameInput, usernameInput, passwordInput]) {
    input.addEventListener("input", () => {
        const id = input.id === "full-name"
            ? "full-name"
            : input.id === "register-username"
                ? "username"
                : "password";
        setFieldError(id, "");
        clearMessage();
    });
}

async function readAPIResponse(response) {
    const contentType = response.headers.get("content-type") || "";
    if (!contentType.includes("application/json")) {
        throw new Error("The server returned an unexpected response. Please try again.");
    }
    return response.json();
}

registerForm.addEventListener("submit", async (event) => {
    event.preventDefault();
    if (isSubmitting) return;

    clearMessage();

    const valid = [
        validateFullName(),
        validateUsername(),
        validatePassword(),
    ].every(Boolean);

    if (!valid) {
        showMessage("Please fix the highlighted fields.", "error");
        return;
    }

    if (!window.CivicTrackCSRF) {
        showMessage("Security protection failed to load. Please reload the page.");
        return;
    }

    setSubmitting(true);

    try {
        const headers = await window.CivicTrackCSRF.csrfHeaders({
            "Content-Type": "application/json",
        });

        const response = await fetch("/api/auth/register", {
            method: "POST",
            headers,
            credentials: "same-origin",
            body: JSON.stringify({
                full_name: fullNameInput.value.trim(),
                username: usernameInput.value.trim(),
                password: passwordInput.value,
            }),
        });

        const result = await readAPIResponse(response);

        if (!response.ok) {
            showMessage(result.error || "Could not create your account.");
            return;
        }

        showMessage("Account created. Opening your dashboard...", "success");
        window.location.assign("/my-complaints");
    } catch (error) {
        console.error("CivicTrack registration error:", error);
        showMessage(
            error.message || "Unable to contact CivicTrack. Check your connection."
        );
    } finally {
        setSubmitting(false);
    }
});

if (window.CivicTrackCSRF) {
    window.CivicTrackCSRF.getCsrfToken().catch((error) => {
        showMessage(
            "Could not load the security (CSRF) token. Please reload the page.",
            "error"
        );
        console.error("CivicTrack CSRF initialization error:", error);
    });
} else {
    showMessage("Security protection failed to load. Please reload the page.");
}
