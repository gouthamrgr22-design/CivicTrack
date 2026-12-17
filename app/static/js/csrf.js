"use strict";

/* CivicTrack CSRF helper (double-submit cookie).
 *
 * The server is the authority on which civictrack_csrf value a
 * request will actually carry: a browser can hold duplicate cookies
 * (different paths/domains), a legacy short cookie, or a cookie that
 * is not sent to /api at all. On the first call for a given cookie
 * state this helper asks /api/auth/csrf and only accepts the token it
 * returns when that exact value is visible in document.cookie (there
 * is no JSON-only fallback). The result is cached per cookie state,
 * so the cookie is revalidated after any rotation/expiry but a POST
 * never reuses a token that no longer matches the cookie. If no token
 * can be obtained, getCsrfToken() throws - callers must surface that
 * error and must NOT send a state-changing request with an empty or
 * missing header. */
(function () {
    const COOKIE_NAME = "civictrack_csrf";
    // The server rejects tokens shorter than 32 characters, so a
    // legacy/short cookie must never be trusted as-is.
    const MIN_TOKEN_LENGTH = 32;
    let pending = null;
    let verifiedToken = null;
    let verifiedCookieState = null;

    function cookieTokens() {
        return document.cookie
            .split(";")
            .map((part) => part.trim())
            .filter((part) => part.startsWith(COOKIE_NAME + "="))
            .map((part) => part.slice(COOKIE_NAME.length + 1))
            .map((value) => {
                try {
                    return decodeURIComponent(value);
                } catch (error) {
                    return value;
                }
            })
            // SimpleCookie on the server unquotes values; mirror that so
            // the header matches the parsed cookie.
            .map((token) => (
                token.length >= 2 &&
                token.startsWith('"') &&
                token.endsWith('"')
                    ? token.slice(1, -1)
                    : token
            ))
            .filter((token) => token.length >= MIN_TOKEN_LENGTH);
    }

    async function fetchToken() {
        if (!pending) {
            pending = (async () => {
                const response = await fetch("/api/auth/csrf", {
                    credentials: "same-origin",
                    cache: "no-store",
                });
                if (!response.ok) {
                    throw new Error(
                        "Security token check failed (HTTP " + response.status + ")."
                    );
                }
                const data = await response.json();
                // No JSON-token fallback: the double-submit cookie must
                // actually be present and match the returned token,
                // otherwise the POST would fail server-side anyway.
                const cookieValues = cookieTokens();
                if (!cookieValues.length) {
                    throw new Error(
                        "Security (CSRF) cookie was not set by the server. " +
                        "Please reload the page and try again."
                    );
                }
                if (!data.csrf_token || !cookieValues.includes(data.csrf_token)) {
                    throw new Error(
                        "Security (CSRF) token mismatch. " +
                        "Please reload the page and try again."
                    );
                }
                return data.csrf_token;
            })().finally(() => { pending = null; });
        }
        return pending;
    }

    async function getCsrfToken() {
        const state = document.cookie;
        if (verifiedToken && state === verifiedCookieState) {
            return verifiedToken;
        }
        const fetched = await fetchToken();
        if (fetched && cookieTokens().includes(fetched)) {
            verifiedToken = fetched;
            verifiedCookieState = document.cookie;
            return fetched;
        }
        throw new Error(
            "Could not load the security (CSRF) token. " +
            "Please reload the page and try again."
        );
    }

    async function csrfHeaders(extra) {
        const token = await getCsrfToken();
        if (!token) {
            throw new Error(
                "Could not load the security (CSRF) token. " +
                "Please reload the page and try again."
            );
        }
        return { ...(extra || {}), "X-CSRF-Token": token };
    }

    window.CivicTrackCSRF = { getCsrfToken, csrfHeaders };
})();
