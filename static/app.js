/* Ajaia Docs — vanilla JS client.
 * Responsibilities: mocked sign-in, document list, Quill editor with debounced autosave,
 * optimistic-concurrency conflict handling, light polling for collaborators' changes,
 * file import/export and the share dialog. */
(() => {
  "use strict";

  const $ = (sel) => document.querySelector(sel);
  const AUTOSAVE_MS = 800;
  const POLL_MS = 4000;

  // localStorage can throw (private mode, sandboxed iframes) — degrade gracefully.
  const storage = {
    get: (k) => { try { return localStorage.getItem(k); } catch { return null; } },
    set: (k, v) => { try { localStorage.setItem(k, v); } catch { /* ignore */ } },
    del: (k) => { try { localStorage.removeItem(k); } catch { /* ignore */ } },
  };

  const state = {
    token: storage.get("ajaia.token"),
    user: null,
    current: null,      // currently open document (server shape)
    dirty: false,       // local changes not yet sent
    saving: false,
    saveQueued: false,
    conflict: false,
    saveTimer: null,
    pollTimer: null,
    pollTick: 0,
  };

  // ------------------------------------------------------------ utilities

  class ApiError extends Error {
    constructor(status, message) { super(message); this.status = status; }
  }

  async function api(path, { method = "GET", json, form, raw = false } = {}) {
    const headers = {};
    if (state.token) headers.Authorization = `Bearer ${state.token}`;
    let body;
    if (json !== undefined) { headers["Content-Type"] = "application/json"; body = JSON.stringify(json); }
    if (form) body = form;
    let res;
    try {
      res = await fetch(path, { method, headers, body });
    } catch {
      throw new ApiError(0, "Network error — check your connection.");
    }
    if (res.status === 401 && path !== "/api/auth/login") { logout(); throw new ApiError(401, "Please sign in again."); }
    if (!res.ok) {
      let msg = `Request failed (${res.status})`;
      try {
        const data = await res.json();
        if (typeof data.detail === "string") msg = data.detail;
        else if (Array.isArray(data.detail)) msg = data.detail.map((d) => d.msg).join("; ");
      } catch { /* non-JSON error */ }
      throw new ApiError(res.status, msg);
    }
    if (raw) return res;
    return res.status === 204 ? null : res.json();
  }

  function toast(message, isError = false) {
    const el = $("#toast");
    el.textContent = message;
    el.classList.toggle("error", isError);
    el.classList.remove("hidden");
    clearTimeout(toast.t);
    toast.t = setTimeout(() => el.classList.add("hidden"), 3500);
  }

  function initials(name) {
    return name.split(/\s+/).map((p) => p[0]).join("").slice(0, 2).toUpperCase();
  }

  function parseDate(iso) {
    // SQLite returns naive UTC timestamps; make sure JS treats them as UTC.
    return new Date(/[zZ]|[+-]\d\d:?\d\d$/.test(iso) ? iso : `${iso}Z`);
  }

  function timeAgo(iso) {
    const seconds = Math.round((parseDate(iso) - Date.now()) / 1000);
    const rtf = new Intl.RelativeTimeFormat("en", { numeric: "auto" });
    const units = [["year", 31536000], ["month", 2592000], ["day", 86400], ["hour", 3600], ["minute", 60]];
    for (const [unit, s] of units) if (Math.abs(seconds) >= s) return rtf.format(Math.round(seconds / s), unit);
    return "just now";
  }

  const canEdit = () => state.current && (state.current.role === "owner" || state.current.role === "editor");

  // ------------------------------------------------------------ editor

  const quill = new Quill("#editor", {
    theme: "snow",
    placeholder: "Start writing…",
    modules: {
      // matchVisual:false stops Quill from inserting extra blank lines when it re-parses stored HTML.
      clipboard: { matchVisual: false },
      toolbar: [
        [{ header: [1, 2, 3, false] }],
        ["bold", "italic", "underline", "strike"],
        [{ list: "ordered" }, { list: "bullet" }],
        [{ indent: "-1" }, { indent: "+1" }],
        ["blockquote", "link"],
        ["clean"],
      ],
    },
  });

  function setEditorHtml(html) {
    const selection = quill.hasFocus() ? quill.getSelection() : null;
    quill.setContents(quill.clipboard.convert(html || ""), "silent");
    quill.history.clear();
    if (selection) quill.setSelection(Math.min(selection.index, quill.getLength() - 1), 0, "silent");
  }

  quill.on("text-change", (_delta, _old, source) => {
    if (source === "user") scheduleSave();
  });

  // ------------------------------------------------------------ auth

  async function showLogin() {
    $("#app-view").classList.add("hidden");
    $("#login-view").classList.remove("hidden");
    const box = $("#demo-users");
    box.innerHTML = "";
    try {
      const users = await api("/api/users/demo");
      for (const u of users) {
        const b = document.createElement("button");
        b.className = "btn demo-user";
        b.innerHTML = `<span class="avatar"></span><span><strong></strong><small></small></span>`;
        b.querySelector(".avatar").textContent = initials(u.name);
        b.querySelector("strong").textContent = u.name;
        b.querySelector("small").textContent = u.email;
        b.onclick = () => login(u.email);
        box.appendChild(b);
      }
    } catch (e) {
      box.textContent = `Could not load demo users: ${e.message}`;
    }
  }

  async function login(email) {
    try {
      const { token, user } = await api("/api/auth/login", { method: "POST", json: { email } });
      state.token = token;
      storage.set("ajaia.token", token);
      await startApp(user);
    } catch (e) { toast(e.message, true); }
  }

  function logout() {
    state.token = null;
    state.user = null;
    state.current = null;
    storage.del("ajaia.token");
    clearInterval(state.pollTimer);
    history.replaceState(null, "", "#/");
    showLogin();
  }

  async function startApp(user) {
    state.user = user;
    $("#login-view").classList.add("hidden");
    $("#app-view").classList.remove("hidden");
    const chip = $("#current-user");
    chip.innerHTML = `<span class="avatar"></span><span></span>`;
    chip.querySelector(".avatar").textContent = initials(user.name);
    chip.lastChild.textContent = user.name;
    await loadList();
    await route();
    clearInterval(state.pollTimer);
    state.pollTimer = setInterval(poll, POLL_MS);
  }

  // ------------------------------------------------------------ document list

  async function loadList() {
    const { owned, shared } = await api("/api/documents");
    renderList($("#owned-list"), owned, "No documents yet.", (d) => `Edited ${timeAgo(d.updated_at)}`);
    renderList($("#shared-list"), shared, "Nothing shared with you yet.",
      (d) => `${d.owner.name} · ${d.role === "editor" ? "can edit" : "view only"}`);
  }

  function renderList(ul, docs, emptyText, meta) {
    ul.innerHTML = "";
    if (!docs.length) {
      const li = document.createElement("li");
      li.className = "empty";
      li.textContent = emptyText;
      ul.appendChild(li);
      return;
    }
    for (const d of docs) {
      const li = document.createElement("li");
      li.dataset.id = d.id;
      li.classList.toggle("active", state.current?.id === d.id);
      li.innerHTML = `<div class="doc-title"></div><div class="doc-meta"></div>`;
      li.querySelector(".doc-title").textContent = d.title;
      li.querySelector(".doc-meta").textContent = meta(d);
      li.onclick = () => { location.hash = `#/d/${d.id}`; };
      ul.appendChild(li);
    }
  }

  // ------------------------------------------------------------ routing / open doc

  async function route() {
    const match = location.hash.match(/^#\/d\/(\d+)$/);
    if (match) await openDoc(Number(match[1]));
    else closeDoc();
  }

  async function openDoc(id) {
    if (state.current?.id === id) return;
    await flushSave();
    try {
      const doc = await api(`/api/documents/${id}`);
      renderDoc(doc);
    } catch (e) {
      toast(e.status === 404 ? "That document doesn't exist or isn't shared with you." : e.message, true);
      history.replaceState(null, "", "#/");
      closeDoc();
    }
  }

  function closeDoc() {
    state.current = null;
    $("#editor-view").classList.add("hidden");
    $("#empty-state").classList.remove("hidden");
    document.querySelectorAll(".doc-list li").forEach((li) => li.classList.remove("active"));
  }

  function renderDoc(doc) {
    state.current = doc;
    state.dirty = false;
    state.conflict = false;
    $("#conflict-banner").classList.add("hidden");
    $("#empty-state").classList.add("hidden");
    $("#editor-view").classList.remove("hidden");
    setEditorHtml(doc.content_html);
    renderDocChrome(doc);
    setStatus(canEdit() ? "All changes saved" : "");
    document.querySelectorAll(".doc-list li").forEach((li) =>
      li.classList.toggle("active", Number(li.dataset.id) === doc.id));
  }

  function renderDocChrome(doc) {
    const editable = doc.role === "owner" || doc.role === "editor";
    const title = $("#title-input");
    if (document.activeElement !== title) title.value = doc.title;
    title.readOnly = !editable;
    const badge = $("#role-badge");
    badge.className = `badge ${doc.role}`;
    badge.textContent = { owner: "Owner", editor: "Can edit", viewer: "View only" }[doc.role];
    $("#owner-line").textContent = doc.role === "owner"
      ? `Owned by you · shared with ${doc.shares.length} ${doc.shares.length === 1 ? "person" : "people"}`
      : `Owned by ${doc.owner.name} (${doc.owner.email})`;
    $("#share-btn").classList.toggle("hidden", doc.role !== "owner");
    $("#delete-btn").classList.toggle("hidden", doc.role !== "owner");
    $("#import-into-label").classList.toggle("hidden", !editable);
    quill.enable(editable);
    $(".page").classList.toggle("readonly", !editable);
  }

  // ------------------------------------------------------------ saving

  function setStatus(text, isError = false) {
    const el = $("#save-status");
    el.textContent = text;
    el.classList.toggle("error", isError);
  }

  function scheduleSave() {
    if (!canEdit() || state.conflict) return;
    state.dirty = true;
    setStatus("Unsaved changes…");
    clearTimeout(state.saveTimer);
    state.saveTimer = setTimeout(save, AUTOSAVE_MS);
  }

  async function save() {
    clearTimeout(state.saveTimer);
    if (!state.current || !canEdit() || state.conflict || !state.dirty) return;
    if (state.saving) { state.saveQueued = true; return; }
    state.saving = true;
    state.dirty = false; // edits made while the request is in flight will set it again
    setStatus("Saving…");
    const doc = state.current;
    const title = $("#title-input").value.trim() || "Untitled document";
    try {
      const saved = await api(`/api/documents/${doc.id}`, {
        method: "PATCH",
        json: { title, content_html: quill.root.innerHTML, base_version: doc.version },
      });
      if (state.current?.id === saved.id) {
        state.current.version = saved.version;
        state.current.title = saved.title;
        state.current.updated_at = saved.updated_at;
      }
      setStatus(state.dirty ? "Unsaved changes…" : "All changes saved");
      loadList().catch(() => {});
    } catch (e) {
      if (e.status === 409) {
        state.conflict = true;
        $("#conflict-text").textContent = e.message;
        $("#conflict-banner").classList.remove("hidden");
        setStatus("Not saved — conflict", true);
      } else {
        state.dirty = true;
        setStatus("Save failed — retrying", true);
        toast(e.message, true);
        state.saveTimer = setTimeout(save, 3000);
      }
    } finally {
      state.saving = false;
      if (state.saveQueued) { state.saveQueued = false; save(); }
    }
  }

  async function flushSave() {
    if (state.dirty) await save();
    while (state.saving) await new Promise((r) => setTimeout(r, 50));
  }

  $("#title-input").addEventListener("input", scheduleSave);
  $("#title-input").addEventListener("keydown", (e) => {
    if (e.key === "Enter") { e.preventDefault(); quill.focus(); }
  });
  $("#title-input").addEventListener("blur", () => {
    if (!$("#title-input").value.trim()) $("#title-input").value = "Untitled document";
    if (state.dirty) save();
  });

  $("#reload-btn").onclick = async () => {
    const doc = await api(`/api/documents/${state.current.id}`);
    renderDoc(doc);
    toast("Loaded the latest version.");
  };

  window.addEventListener("beforeunload", (e) => {
    if (state.dirty || state.saving) { e.preventDefault(); e.returnValue = ""; }
  });

  // ------------------------------------------------------------ polling (light collaboration)

  async function poll() {
    if (!state.user) return;
    state.pollTick += 1;
    if (state.pollTick % 3 === 0) loadList().catch(() => {});
    const doc = state.current;
    if (!doc || state.dirty || state.saving || state.conflict) return;
    try {
      const latest = await api(`/api/documents/${doc.id}`);
      if (state.current?.id !== latest.id || state.dirty || state.saving) return;
      if (latest.version !== doc.version) {
        state.current = latest;
        setEditorHtml(latest.content_html);
        renderDocChrome(latest);
        setStatus("Updated with latest changes");
      } else if (latest.role !== doc.role) {
        state.current = latest;
        renderDocChrome(latest);
      }
    } catch (e) {
      if (e.status === 404) {
        toast("This document is no longer available to you.", true);
        history.replaceState(null, "", "#/");
        closeDoc();
        loadList().catch(() => {});
      }
    }
  }

  // ------------------------------------------------------------ actions

  $("#new-doc-btn").onclick = async () => {
    try {
      await flushSave();
      const doc = await api("/api/documents", { method: "POST", json: { title: "Untitled document" } });
      await loadList();
      location.hash = `#/d/${doc.id}`;
      setTimeout(() => { $("#title-input").focus(); $("#title-input").select(); }, 50);
    } catch (e) { toast(e.message, true); }
  };

  function fileForm(input) {
    const file = input.files[0];
    input.value = ""; // allow re-selecting the same file
    if (!file) return null;
    if (!/\.(txt|md|markdown|docx)$/i.test(file.name)) { toast("Only .txt, .md and .docx files are supported.", true); return null; }
    if (file.size > 2 * 1024 * 1024) { toast("File is too large (max 2 MB).", true); return null; }
    const form = new FormData();
    form.append("file", file);
    return form;
  }

  $("#import-new-input").onchange = async (e) => {
    const form = fileForm(e.target);
    if (!form) return;
    try {
      await flushSave();
      const doc = await api("/api/documents/import", { method: "POST", form });
      await loadList();
      location.hash = `#/d/${doc.id}`;
      toast(`Imported "${doc.title}".`);
    } catch (err) { toast(err.message, true); }
  };

  $("#import-into-input").onchange = async (e) => {
    const form = fileForm(e.target);
    if (!form || !state.current) return;
    try {
      await flushSave();
      const doc = await api(`/api/documents/${state.current.id}/import`, { method: "POST", form });
      renderDoc(doc);
      loadList().catch(() => {});
      toast("File content appended to this document.");
    } catch (err) { toast(err.message, true); }
  };

  $("#export-btn").onclick = async () => {
    try {
      await flushSave();
      const res = await api(`/api/documents/${state.current.id}/export.md`, { raw: true });
      const blob = await res.blob();
      const name = (res.headers.get("Content-Disposition") || "").match(/filename="(.+)"/)?.[1] || "document.md";
      const a = Object.assign(document.createElement("a"), { href: URL.createObjectURL(blob), download: name });
      a.click();
      URL.revokeObjectURL(a.href);
    } catch (e) { toast(e.message, true); }
  };

  $("#delete-btn").onclick = async () => {
    if (!confirm(`Delete "${state.current.title}"? This cannot be undone.`)) return;
    try {
      await api(`/api/documents/${state.current.id}`, { method: "DELETE" });
      state.dirty = false;
      history.replaceState(null, "", "#/");
      closeDoc();
      await loadList();
      toast("Document deleted.");
    } catch (e) { toast(e.message, true); }
  };

  $("#logout-btn").onclick = async () => { await flushSave(); logout(); };

  // ------------------------------------------------------------ share dialog

  async function openShare() {
    $("#share-error").classList.add("hidden");
    const select = $("#share-user");
    select.innerHTML = "";
    try {
      const users = await api("/api/users");
      for (const u of users) {
        const opt = document.createElement("option");
        opt.value = u.email;
        opt.textContent = `${u.name} (${u.email})`;
        select.appendChild(opt);
      }
    } catch (e) { toast(e.message, true); return; }
    renderShares();
    $("#share-modal").classList.remove("hidden");
  }

  function renderShares() {
    const ul = $("#share-list");
    ul.innerHTML = "";
    const doc = state.current;
    const ownerLi = document.createElement("li");
    ownerLi.innerHTML = `<span class="avatar"></span><span class="who"><strong></strong><small></small></span><span class="badge owner">Owner</span>`;
    ownerLi.querySelector(".avatar").textContent = initials(doc.owner.name);
    ownerLi.querySelector("strong").textContent = `${doc.owner.name} (you)`;
    ownerLi.querySelector("small").textContent = doc.owner.email;
    ul.appendChild(ownerLi);
    for (const s of doc.shares) {
      const li = document.createElement("li");
      li.innerHTML = `<span class="avatar"></span><span class="who"><strong></strong><small></small></span>
        <span class="badge"></span><button class="btn small danger">Remove</button>`;
      li.querySelector(".avatar").textContent = initials(s.user.name);
      li.querySelector("strong").textContent = s.user.name;
      li.querySelector("small").textContent = s.user.email;
      const badge = li.querySelector(".badge");
      badge.classList.add(s.role);
      badge.textContent = s.role === "editor" ? "Can edit" : "View only";
      li.querySelector("button").onclick = async () => {
        try {
          const updated = await api(`/api/documents/${doc.id}/shares/${s.user.id}`, { method: "DELETE" });
          applyShareUpdate(updated);
          toast(`Removed ${s.user.name}'s access.`);
        } catch (e) { showShareError(e.message); }
      };
      ul.appendChild(li);
    }
  }

  function applyShareUpdate(updated) {
    state.current.shares = updated.shares;
    renderShares();
    renderDocChrome(state.current);
  }

  function showShareError(msg) {
    const el = $("#share-error");
    el.textContent = msg;
    el.classList.remove("hidden");
  }

  $("#share-form").onsubmit = async (e) => {
    e.preventDefault();
    $("#share-error").classList.add("hidden");
    const email = $("#share-user").value;
    const role = $("#share-role").value;
    if (!email) return showShareError("Choose someone to share with.");
    try {
      const updated = await api(`/api/documents/${state.current.id}/shares`, { method: "POST", json: { email, role } });
      applyShareUpdate(updated);
      toast("Access updated.");
    } catch (err) { showShareError(err.message); }
  };

  $("#share-btn").onclick = openShare;
  $("#share-close").onclick = () => $("#share-modal").classList.add("hidden");
  $("#share-modal").addEventListener("click", (e) => { if (e.target.id === "share-modal") e.target.classList.add("hidden"); });
  document.addEventListener("keydown", (e) => { if (e.key === "Escape") $("#share-modal").classList.add("hidden"); });

  // ------------------------------------------------------------ boot

  window.addEventListener("hashchange", () => { if (state.user) route(); });

  (async function boot() {
    if (!state.token) return showLogin();
    try {
      const user = await api("/api/me");
      await startApp(user);
    } catch {
      showLogin();
    }
  })();
})();
