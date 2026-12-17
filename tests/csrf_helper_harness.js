"use strict";
/* Behavioral regression harness for app/static/js/csrf.js.
   Run with: node tests/csrf_helper_harness.js
   Exits non-zero on any failure. */
const fs = require("fs");
const path = require("path");
const vm = require("vm");

const source = fs.readFileSync(
    path.join(__dirname, "..", "app", "static", "js", "csrf.js"),
    "utf8"
);

let failures = 0;
function check(name, condition) {
    console.log((condition ? "PASS" : "FAIL") + ": " + name);
    if (!condition) failures++;
}

function makeEnv(fetchImpl) {
    const env = {
        cookie: "",
        fetchCalls: 0,
    };
    const sandbox = {
        window: {},
        console,
        decodeURIComponent,
    };
    sandbox.document = {
        get cookie() { return env.cookie; },
        set cookie(v) { env.cookie = v; },
    };
    sandbox.fetch = async (...args) => {
        env.fetchCalls++;
        return fetchImpl(env, ...args);
    };
    vm.createContext(sandbox);
    vm.runInContext(source, sandbox);
    env.api = sandbox.window.CivicTrackCSRF;
    return env;
}

function okResponse(body) {
    return { ok: true, status: 200, json: async () => body };
}

(async () => {
    // 1. No cookie yet: fetch initializes, header matches cookie.
    {
        const env = makeEnv(async (e) => {
            e.cookie = "civictrack_csrf=token-from-server-00000000000001";
            return okResponse({ csrf_token: "token-from-server-00000000000001" });
        });
        const headers = await env.api.csrfHeaders({ "Content-Type": "application/json" });
        check("init: header token present", typeof headers["X-CSRF-Token"] === "string" && headers["X-CSRF-Token"].length >= 32);
        check("init: header matches cookie", env.cookie.includes("civictrack_csrf=" + headers["X-CSRF-Token"]));
        check("init: credentials used", env.fetchCalls >= 1);
    }

    // 2. Cookie rotated/cleared after first use: no stale cached token.
    {
        const original = "original-token-" + "o".repeat(28);
        const rotated = "rotated-token-" + "r".repeat(29);
        let serverToken = original;
        const env = makeEnv(async () => okResponse({ csrf_token: serverToken }));
        env.cookie = "civictrack_csrf=" + original;
        const first = await env.api.getCsrfToken();
        serverToken = rotated;
        env.cookie = "civictrack_csrf=" + rotated;
        const second = await env.api.getCsrfToken();
        check("rotation: first call returns cookie token", first === original);
        check("rotation: second call returns NEW cookie token (not stale cache)", second === rotated);
    }

    // 3. Cookie cleared mid-session: refetch instead of stale cache.
    {
        let n = 0;
        const env = makeEnv(async (e) => {
            n++;
            const tok = "refetched-token-00000000000033-xxxxxxxxxxxx" + n;
            e.cookie = "civictrack_csrf=" + tok;
            return okResponse({ csrf_token: tok });
        });
        env.cookie = "civictrack_csrf=original-token-00000000000001xxxxxxxxxxxxxx";
        await env.api.getCsrfToken();
        env.cookie = ""; // expired / cleared
        const tok = await env.api.getCsrfToken();
        check("cleared cookie: refetched fresh token", tok.startsWith("refetched-token-"));
        check("cleared cookie: fetch was called again", n >= 1);
    }

    // 4. Fetch failure: throws (never silently returns empty token).
    {
        const env = makeEnv(async () => { throw new Error("network down"); });
        let threw = false;
        try { await env.api.csrfHeaders({}); } catch (e) { threw = true; }
        check("fetch failure: csrfHeaders throws instead of empty header", threw);
    }

    // 5. HTTP error / empty token payload: throws.
    {
        const env = makeEnv(async () => ({ ok: false, status: 500, json: async () => ({}) }));
        let threw = false;
        try { await env.api.getCsrfToken(); } catch (e) { threw = true; }
        check("HTTP 500 from /api/auth/csrf: getCsrfToken throws", threw);
    }

    // 6. Server returns a JSON token but NO cookie: must throw,
    //    never fall back to trusting the JSON value alone.
    {
        const env = makeEnv(async () =>
            okResponse({ csrf_token: "json-only-token-0000000000000001" }));
        let threw = false;
        try { await env.api.getCsrfToken(); } catch (e) { threw = true; }
        check("missing cookie after fetch: getCsrfToken throws (no JSON fallback)", threw);
        let threw2 = false;
        try { await env.api.csrfHeaders({}); } catch (e) { threw2 = true; }
        check("missing cookie after fetch: csrfHeaders throws, no POST header sent", threw2);
    }

    // 7. Cookie set by fetch differs from JSON token: must throw.
    {
        const env = makeEnv(async (e) => {
            e.cookie = "civictrack_csrf=cookie-token-00000000000000002xxxxxxxxxxxxx";
            return okResponse({ csrf_token: "different-json-token-000000003xxxxxxxxxxxxx" });
        });
        let threw = false;
        try { await env.api.getCsrfToken(); } catch (e) { threw = true; }
        check("cookie/JSON mismatch: getCsrfToken throws", threw);
    }

    // 8. Short/legacy cookie: server rejects tokens < 32 chars, so it
    //    must be ignored and a fresh token fetched instead of sent.
    {
        const fresh = "fresh-token-" + "f".repeat(31);
        const env = makeEnv(async (e) => {
            e.cookie = "civictrack_csrf=" + fresh;
            return okResponse({ csrf_token: fresh });
        });
        env.cookie = "civictrack_csrf=short";
        const tok = await env.api.getCsrfToken();
        check("short legacy cookie: refreshed from server", tok === fresh);
        check("short legacy cookie: fetch was called", env.fetchCalls === 1);
    }

    // 9. Duplicate cookies with different values (different paths or
    //    domains): the server may see a different one than document.cookie
    //    lists first. Ask the server and use the value it reports.
    {
        const first = "first-cookie-" + "1".repeat(30);
        const second = "second-cookie-" + "2".repeat(29);
        const env = makeEnv(async () => okResponse({ csrf_token: second }));
        env.cookie = `civictrack_csrf=${first}; civictrack_csrf=${second}`;
        const tok = await env.api.getCsrfToken();
        check("duplicate distinct cookies: server value used", tok === second);
        check("duplicate distinct cookies: server consulted", env.fetchCalls === 1);
    }

    // 10. Duplicate cookies with the same value: validated once, then reused.
    {
        const same = "same-cookie-" + "s".repeat(31);
        const env = makeEnv(async () => okResponse({ csrf_token: same }));
        env.cookie = `civictrack_csrf=${same}; civictrack_csrf=${same}`;
        const tok = await env.api.getCsrfToken();
        const tok2 = await env.api.getCsrfToken();
        check("duplicate identical cookies: returned and cached",
              tok === same && tok2 === same && env.fetchCalls === 1);
    }

    // 11. The server token may match the first listed cookie, not the
    //     last: accept whichever visible cookie matches the server.
    {
        const first = "first-cookie-" + "1".repeat(30);
        const second = "second-cookie-" + "2".repeat(29);
        const env = makeEnv(async () => okResponse({ csrf_token: first }));
        env.cookie = `civictrack_csrf=${first}; civictrack_csrf=${second}`;
        const tok = await env.api.getCsrfToken();
        check("duplicate cookies: matches server token anywhere in list",
              tok === first);
    }

    // 12. A cookie scoped to a non-root path is visible to JS but not
    //     sent to /api. The server then issues a root cookie; use that.
    {
        const nonRoot = "non-root-cookie-" + "n".repeat(27);
        const root = "root-cookie-" + "r".repeat(30);
        const env = makeEnv(async (e) => {
            e.cookie = `civictrack_csrf=${nonRoot}; civictrack_csrf=${root}`;
            return okResponse({ csrf_token: root });
        });
        env.cookie = `civictrack_csrf=${nonRoot}`;
        const tok = await env.api.getCsrfToken();
        check("non-root cookie: server-issued root cookie used", tok === root);
    }

    console.log(failures === 0 ? "ALL PASS" : failures + " FAILURE(S)");
    process.exit(failures === 0 ? 0 : 1);
})().catch((e) => { console.error(e); process.exit(1); });
