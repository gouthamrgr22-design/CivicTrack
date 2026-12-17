"use strict";

/* CivicTrack sign-in — username + password for citizens, employees
   and administrators. Login: POST /api/auth/login.
   All POSTs carry the X-CSRF-Token header (double-submit cookie).
   Citizens are sent to their private complaint dashboard; staff keep
   their existing workspace redirects. */

const authForm = document.querySelector("#auth-form");
const authMessage = document.querySelector("#auth-message");
const loginUsernameInput = document.querySelector("#login-username");
const passwordInput = document.querySelector("#password");
const submitButton = document.querySelector("#auth-submit");
const submitText = document.querySelector("#submit-text");

const DASHBOARD_ROUTES = Object.freeze({
    citizen: "/my-complaints",
    employee: "/employee",
    admin: "/admin",
});

let isSubmitting = false;

function showMessage(message, type = "error") {
    authMessage.textContent = message;
    authMessage.dataset.type = type;
}

function clearMessage() {
    authMessage.textContent = "";
    delete authMessage.dataset.type;
}

function setSubmitting(submitting) {
    isSubmitting = submitting;
    submitButton.disabled = submitting;
    submitText.textContent = submitting ? "Please wait..." : "Sign In";
}

document.querySelectorAll(".toggle-password").forEach((button) => {
    button.addEventListener("click", () => {
        const input = document.getElementById(button.dataset.target);
        if (!input) return;
        const isHidden = input.type === "password";
        input.type = isHidden ? "text" : "password";
        button.textContent = isHidden ? "HIDE" : "SHOW";
        button.setAttribute("aria-label", isHidden ? "Hide password" : "Show password");
        button.setAttribute("aria-pressed", String(isHidden));
    });
});

async function readAPIResponse(response) {
    const contentType = response.headers.get("content-type") || "";
    if (!contentType.includes("application/json")) {
        throw new Error("The server returned an unexpected response. Please try again.");
    }
    return response.json();
}

async function postJSON(url, payload) {
    const headers = await window.CivicTrackCSRF.csrfHeaders({
        "Content-Type": "application/json",
    });
    return fetch(url, {
        method: "POST",
        headers,
        credentials: "same-origin",
        body: JSON.stringify(payload),
    });
}

function redirectAuthenticatedUser(user) {
    const destination = DASHBOARD_ROUTES[user.role];
    if (!destination) {
        showMessage("Your account has an unsupported role. Please contact the administrator.");
        return;
    }
    showMessage("Login successful. Opening your dashboard...", "success");
    window.location.assign(destination);
}

async function loginAccount() {
    const response = await postJSON("/api/auth/login", {
        username: loginUsernameInput.value.trim(),
        password: passwordInput.value,
    });
    const result = await readAPIResponse(response);
    if (!response.ok) {
        showMessage(result.error || "Sign in failed. Please try again.");
        return;
    }
    passwordInput.value = "";
    redirectAuthenticatedUser(result.user);
}

authForm.addEventListener("submit", async (event) => {
    event.preventDefault();
    if (isSubmitting) return;
    clearMessage();

    if (!authForm.checkValidity()) {
        authForm.reportValidity();
        return;
    }

    setSubmitting(true);
    try {
        await loginAccount();
    } catch (error) {
        console.error("CivicTrack authentication error:", error);
        showMessage(error.message || "Unable to contact CivicTrack. Check your connection.");
    } finally {
        setSubmitting(false);
    }
});

if (window.CivicTrackCSRF) {
    window.CivicTrackCSRF.getCsrfToken().catch((error) => {
        showMessage(
            "Could not load the security (CSRF) token. " +
            "Please reload the page before signing in."
        );
        console.error("CivicTrack CSRF initialization error:", error);
    });
} else {
    showMessage(
        "Security protection failed to load. Please reload the page."
    );
}
