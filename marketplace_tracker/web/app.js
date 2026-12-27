(() => {
  "use strict";

  const state = {
    meta: { sources: [], areas: [], statuses: [], counts: { total: 0, favorites: 0, watching: 0, watchlists: 0 } },
    listings: [],
    watchlists: [],
    sourcesData: { sources: [], refresh_plan: [] },
    digest: null,
    activeDigestTab: "nearby",
  };

  let toastTimer = null;

  function el(tag, props = {}, ...children) {
    const node = document.createElement(tag);
    for (const [key, val] of Object.entries(props)) {
      if (key === "className") {
        node.className = val;
      } else if (key === "text") {
        node.textContent = val;
      } else if (key.startsWith("on") && typeof val === "function") {
        node.addEventListener(key.slice(2).toLowerCase(), val);
      } else if (val !== null && val !== undefined && val !== false) {
        node.setAttribute(key, String(val));
      }
    }
    for (const child of children) {
      if (child === null || child === undefined || child === false) continue;
      if (typeof child === "string") {
        node.appendChild(document.createTextNode(child));
      } else {
        node.appendChild(child);
      }
    }
    return node;
  }

  function safeUrl(raw) {
    if (!raw) return null;
    try {
      const parsed = new URL(raw);
      return parsed.protocol === "http:" || parsed.protocol === "https:" ? parsed.href : null;
    } catch {
      return null;
    }
  }

  function showToast(message) {
    const toast = document.getElementById("toast");
    toast.textContent = message;
    toast.classList.remove("hidden");
    if (toastTimer) clearTimeout(toastTimer);
    toastTimer = setTimeout(() => toast.classList.add("hidden"), 2800);
  }

  async function api(url, options = {}) {
    const resp = await fetch(url, {
      headers: { "Content-Type": "application/json" },
      ...options,
    });
    const data = await resp.json().catch(() => ({}));
    if (!resp.ok) {
      throw new Error(data.error || `Request failed (${resp.status})`);
    }
    return data;
  }

  function freshnessBadgeClass(freshness) {
    if (freshness === "fresh") return "badge-ok";
    if (freshness === "manual_only") return "badge-observed";
    if (freshness === "error" || freshness === "stale") return "badge-danger";
    return "badge-warn";
  }

  function switchTab(tabName) {
    document.querySelectorAll(".tab-btn").forEach((btn) => {
      btn.classList.toggle("active", btn.dataset.tab === tabName);
    });
    document.querySelectorAll(".view").forEach((view) => {
      view.classList.toggle("active", view.id === `view-${tabName}`);
    });
    if (tabName === "digest") {
      loadDigest().catch((e) => showToast(e.message));
    } else if (tabName === "listings") {
      loadListings().catch((e) => showToast(e.message));
    } else if (tabName === "watchlists") {
      Promise.all([loadWatchlists(), loadSources()]).catch((e) => showToast(e.message));
    }
  }

  async function loadMeta() {
    const meta = await api("/api/meta");
    state.meta = meta;
    document.getElementById("stat-total").textContent = meta.counts.total;
    document.getElementById("stat-watchlists").textContent = meta.counts.watchlists || 0;
    document.getElementById("stat-fav").textContent = meta.counts.favorites;
    document.getElementById("stat-watch").textContent = meta.counts.watching;

    const statusSelect = document.getElementById("filter-status");
    const currentStatus = statusSelect.value || "all";
    statusSelect.innerHTML = "";
    statusSelect.appendChild(el("option", { value: "all", text: "All statuses" }));
    for (const s of meta.statuses) {
      statusSelect.appendChild(el("option", { value: s, text: s }));
    }
    statusSelect.value = currentStatus;

    const sourceSelect = document.getElementById("filter-source");
    const currentSource = sourceSelect.value || "all";
    sourceSelect.innerHTML = "";
    sourceSelect.appendChild(el("option", { value: "all", text: "All sources" }));
    sourceSelect.appendChild(el("option", { value: "__unknown__", text: "Unknown source" }));
    for (const src of meta.sources) {
      sourceSelect.appendChild(el("option", { value: src, text: src }));
    }
    sourceSelect.value = currentSource;
  }

  function currentFilterParams() {
    const params = new URLSearchParams();
    const q = document.getElementById("filter-q").value.trim();
    const status = document.getElementById("filter-status").value;
    const source = document.getElementById("filter-source").value;
    const area = document.getElementById("filter-area").value.trim();
    const sort = document.getElementById("filter-sort").value;
    const fav = document.getElementById("filter-fav").checked;
    const archived = document.getElementById("filter-archived").checked;
    if (q) params.set("q", q);
    if (status && status !== "all") params.set("status", status);
    if (source && source !== "all") params.set("source", source);
    if (area) params.set("area", area);
    if (sort) params.set("sort", sort);
    if (fav) params.set("favorites", "1");
    params.set("include_archived", archived ? "1" : "0");
    return params;
  }

  function renderPriceChangePill(item) {
    if (!item.previous_price_display) return null;
    if ((item.previous_currency || null) !== (item.currency || null)) {
      return el("span", {
        className: "price-change",
        text: `was ${item.previous_price_display} (currency changed)`,
      });
    }
    if (item.price_delta_cents === 0) return null;
    const down = item.price_delta_cents < 0;
    const arrow = down ? "↓" : "↑";
    return el("span", {
      className: `price-change ${down ? "drop" : "up"}`,
      text: `${arrow} was ${item.previous_price_display}`,
    });
  }

  function renderListingCard(item) {
    const href = safeUrl(item.canonical_url);
    const isSynthetic = item.data_kind === "synthetic";
    const favBtn = el("button", {
      type: "button",
      className: `fav-btn ${item.favorite ? "active" : ""}`,
      title: item.favorite ? "Remove from favorites" : "Add to favorites",
      text: item.favorite ? "★" : "☆",
      onClick: async () => {
        try {
          await api(`/api/listings/${item.id}`, {
            method: "PATCH",
            body: JSON.stringify({ favorite: !item.favorite }),
          });
          await Promise.all([loadMeta(), loadListings()]);
        } catch (err) {
          showToast(err.message);
        }
      },
    });

    const details = el(
      "div",
      { className: "listing-details" },
      el("span", { text: `Source: ${item.source || "unknown"}` }),
      href
        ? el("a", { href, target: "_blank", rel: "noopener noreferrer", text: "Open listing ↗" })
        : el("span", { text: "No link" }),
      el("span", { text: `Area: ${item.coarse_area || "unknown"}` }),
      el("span", { text: `Distance: ${item.distance_display || "distance unknown"}` }),
      item.delivery_option ? el("span", { text: `Delivery: ${item.delivery_option}` }) : null,
      el("span", { text: `Listed: ${item.listed_at || "unknown"}` }),
      el("span", {
        text: `Seen: ${item.first_seen_at}${item.last_seen_at !== item.first_seen_at ? ` → ${item.last_seen_at}` : ""}`,
      }),
    );

    const badges = el("div", { className: "badges" });
    badges.appendChild(
      el("span", {
        className: `badge ${isSynthetic ? "badge-synthetic" : "badge-observed"}`,
        text: isSynthetic ? "SYNTHETIC" : "OBSERVED",
      }),
    );
    if (item.price_history && item.price_history.length > 1) {
      badges.appendChild(el("span", { className: "badge", text: `${item.price_history.length} price observations` }));
    }
    for (const m of item.watchlist_matches || []) {
      const label =
        m.distance_status === "within_radius"
          ? `${m.watchlist_name}: nearby`
          : m.distance_status === "outside_radius"
          ? `${m.watchlist_name}: outside radius`
          : `${m.watchlist_name}: distance unknown`;
      badges.appendChild(
        el("span", {
          className: `badge ${m.distance_status === "within_radius" ? "badge-ok" : "badge-warn"}`,
          text: label,
        }),
      );
    }
    for (const u of item.unknowns || []) {
      badges.appendChild(el("span", { className: "badge badge-warn", text: `missing ${u}` }));
    }

    const statusSelect = el("select", { "aria-label": `Status for ${item.title}` });
    for (const s of state.meta.statuses) {
      statusSelect.appendChild(el("option", { value: s, text: s }));
    }
    statusSelect.value = item.status;
    statusSelect.addEventListener("change", async () => {
      try {
        await api(`/api/listings/${item.id}`, {
          method: "PATCH",
          body: JSON.stringify({ status: statusSelect.value }),
        });
        showToast(`Status updated to ${statusSelect.value}`);
        await Promise.all([loadMeta(), loadListings()]);
      } catch (err) {
        showToast(err.message);
      }
    });

    const notesInput = el("input", {
      type: "text",
      value: item.notes || "",
      placeholder: "Add notes...",
      "aria-label": `Notes for ${item.title}`,
    });

    const saveBtn = el("button", {
      type: "button",
      className: "btn btn-ghost btn-small",
      text: "Save note",
      onClick: async () => {
        try {
          await api(`/api/listings/${item.id}`, {
            method: "PATCH",
            body: JSON.stringify({ notes: notesInput.value }),
          });
          showToast("Notes saved");
          await loadListings();
        } catch (err) {
          showToast(err.message);
        }
      },
    });

    const deleteBtn = el("button", {
      type: "button",
      className: "btn btn-danger",
      text: "Delete",
      onClick: async () => {
        if (!window.confirm(`Delete "${item.title}" from the local database?`)) return;
        try {
          await api(`/api/listings/${item.id}`, { method: "DELETE" });
          showToast("Listing deleted");
          await Promise.all([loadMeta(), loadListings()]);
        } catch (err) {
          showToast(err.message);
        }
      },
    });

    const card = el(
      "article",
      { className: `listing-card ${item.favorite ? "is-favorite" : ""} ${isSynthetic ? "is-synthetic" : ""}` },
      el(
        "div",
        { className: "listing-top" },
        el("div", { className: "listing-title-row" }, favBtn, el("h3", { className: "listing-title", text: item.title })),
        el(
          "div",
          { className: "price-block" },
          el("div", { className: "price-main", text: item.price_display }),
          renderPriceChangePill(item),
        ),
      ),
      details,
      badges,
      el("div", { className: "listing-controls" }, statusSelect, notesInput, saveBtn, deleteBtn),
    );

    if (item.price_history && item.price_history.length > 1) {
      const list = el("ul");
      for (const obs of item.price_history) {
        list.appendChild(el("li", { text: `${obs.observed_at}: ${obs.price_display} (${obs.origin})` }));
      }
      card.appendChild(
        el(
          "details",
          { className: "history-panel" },
          el("summary", { text: `Price history (${item.price_history.length} observations)` }),
          list,
        ),
      );
    }

    return card;
  }

  async function loadListings() {
    const params = currentFilterParams();
    const data = await api(`/api/listings?${params.toString()}`);
    state.listings = data.listings || [];
    const meta = document.getElementById("listings-meta");
    meta.textContent = `Showing ${state.listings.length} listing${state.listings.length === 1 ? "" : "s"}.`;
    const container = document.getElementById("listings-container");
    container.innerHTML = "";

    if (!state.listings.length) {
      container.appendChild(
        el(
          "div",
          { className: "card empty-state" },
          el("p", { text: "No listings match the current filters." }),
          el("button", {
            type: "button",
            className: "btn btn-secondary",
            text: "Go to Import or Load Demo Fixtures",
            onClick: () => switchTab("import"),
          }),
        ),
      );
      return;
    }

    for (const item of state.listings) {
      container.appendChild(renderListingCard(item));
    }
  }

  // --- Watchlists & Sources ---

  function resetWatchlistForm() {
    document.getElementById("wl-edit-id").value = "";
    document.getElementById("wl-form-heading").textContent = "New Saved Watchlist";
    document.getElementById("wl-save-btn").textContent = "Save watchlist";
    document.getElementById("wl-cancel-btn").classList.add("hidden");
    document.getElementById("wl-form").reset();
    document.getElementById("wl-unit").value = "mi";
    document.getElementById("wl-interval").value = "60";
    document.getElementById("wl-enabled").checked = true;
  }

  function editWatchlist(wl) {
    document.getElementById("wl-edit-id").value = String(wl.id);
    document.getElementById("wl-form-heading").textContent = `Edit Watchlist: ${wl.name}`;
    document.getElementById("wl-save-btn").textContent = "Update watchlist";
    document.getElementById("wl-cancel-btn").classList.remove("hidden");
    document.getElementById("wl-name").value = wl.name || "";
    document.getElementById("wl-region").value = wl.region_label || "";
    document.getElementById("wl-country").value = wl.country || "";
    document.getElementById("wl-postal").value = wl.postal_code || "";
    document.getElementById("wl-radius").value = wl.radius != null ? String(wl.radius) : "";
    document.getElementById("wl-unit").value = wl.radius_unit || "mi";
    document.getElementById("wl-keywords").value = wl.keywords || "";
    document.getElementById("wl-source").value = wl.source_filter || "";
    document.getElementById("wl-max-price").value =
      wl.max_price_cents != null ? String(wl.max_price_cents / 100) : "";
    document.getElementById("wl-currency").value = wl.currency || "";
    document.getElementById("wl-interval").value = String(wl.refresh_interval_minutes || 60);
    document.getElementById("wl-enabled").checked = Boolean(wl.enabled);
    document.getElementById("wl-name").focus();
  }

  async function loadWatchlists() {
    const data = await api("/api/watchlists");
    state.watchlists = data.watchlists || [];
    const wrap = document.getElementById("wl-list");
    wrap.innerHTML = "";
    if (!state.watchlists.length) {
      wrap.appendChild(
        el("p", {
          className: "hint",
          text: "No watchlists saved yet. Create one or load the clearly labeled synthetic watchlists.",
        }),
      );
      return;
    }
    for (const wl of state.watchlists) {
      const cap = wl.max_price_display || "no price cap";
      const zip = wl.postal_code ? `${wl.country || "??"} ${wl.postal_code}` : "no ZIP";
      const rad = wl.radius != null ? `${wl.radius} ${wl.radius_unit}` : "no radius";
      wrap.appendChild(
        el(
          "div",
          { className: "wl-item" },
          el(
            "div",
            { className: "listing-top" },
            el(
              "div",
              {},
              el("strong", { text: wl.name }),
              wl.region_label ? el("span", { className: "hint", text: ` · ${wl.region_label}` }) : null,
            ),
            el("span", {
              className: `badge ${wl.enabled ? "badge-ok" : "badge-warn"}`,
              text: wl.enabled ? "enabled" : "paused",
            }),
          ),
          el(
            "div",
            { className: "listing-details" },
            el("span", { text: `ZIP: ${zip}` }),
            el("span", { text: `Radius: ${rad}` }),
            el("span", { text: `Keywords: ${wl.keywords || "any"}` }),
            el("span", { text: `Cap: ${cap}` }),
            el("span", { text: `Interval: ${wl.refresh_interval_minutes}m` }),
            wl.source_filter ? el("span", { text: `Source: ${wl.source_filter}` }) : null,
          ),
          el(
            "div",
            { className: "form-row" },
            el(
              "div",
              { className: "btn-group" },
              el("button", {
                type: "button",
                className: "btn btn-ghost btn-small",
                text: "Edit",
                id: `wl-edit-${wl.id}`,
                onClick: () => editWatchlist(wl),
              }),
              el("button", {
                type: "button",
                className: "btn btn-danger",
                text: "Delete",
                onClick: async () => {
                  if (!window.confirm(`Delete watchlist "${wl.name}"?`)) return;
                  try {
                    await api(`/api/watchlists/${wl.id}`, { method: "DELETE" });
                    showToast("Watchlist deleted");
                    await Promise.all([loadMeta(), loadWatchlists(), loadSources()]);
                  } catch (err) {
                    showToast(err.message);
                  }
                },
              }),
            ),
          ),
        ),
      );
    }
  }

  async function loadSources() {
    const data = await api("/api/sources");
    state.sourcesData = data;
    const srcWrap = document.getElementById("sources-container");
    srcWrap.innerHTML = "";
    const sources = data.sources || [];
    if (!sources.length) {
      srcWrap.appendChild(el("p", { className: "hint", text: "No sources recorded yet." }));
    } else {
      for (const s of sources) {
        srcWrap.appendChild(
          el(
            "div",
            { className: "source-item" },
            el(
              "div",
              { className: "listing-top" },
              el(
                "div",
                { className: "listing-title-row" },
                el("strong", { text: s.source }),
                el("span", { className: "badge", text: s.integration_mode }),
                el("span", {
                  className: `badge ${freshnessBadgeClass(s.freshness)}`,
                  text: s.freshness,
                }),
              ),
              el("span", {
                className: "hint",
                text: `last success: ${s.last_success_at || "never"}`,
              }),
            ),
            el(
              "div",
              { className: "listing-details" },
              el("span", { text: `Last attempt: ${s.last_attempt_at || "never"}` }),
              el("span", { text: `Failures: ${s.consecutive_failures || 0}` }),
              s.age_minutes != null ? el("span", { text: `Age: ${s.age_minutes}m` }) : null,
              s.next_retry_at ? el("span", { text: `Next retry: ${s.next_retry_at}` }) : null,
              s.last_error ? el("span", { text: `Error: ${s.last_error}` }) : null,
            ),
            s.notes ? el("div", { className: "hint", text: s.notes }) : null,
          ),
        );
      }
    }

    const planWrap = document.getElementById("refresh-plan-container");
    planWrap.innerHTML = "";
    const plan = data.refresh_plan || [];
    if (!plan.length) {
      planWrap.appendChild(el("p", { className: "hint", text: "No enabled watchlists scheduled." }));
    } else {
      for (const job of plan) {
        planWrap.appendChild(
          el(
            "div",
            { className: "source-item" },
            el("strong", { text: `${job.watchlist_name} → ${job.source}` }),
            el("span", { className: `badge ${job.action === "backoff_wait" ? "badge-danger" : job.action === "manual_only" ? "badge-observed" : "badge"}`, text: ` ${job.action}` }),
            el("div", { className: "hint", text: `${job.reason}${job.next_due_at ? ` (next: ${job.next_due_at})` : ""}` }),
          ),
        );
      }
    }
  }

  // --- Imports ---

  function renderImportResult(targetId, res) {
    const box = document.getElementById(targetId);
    box.innerHTML = "";
    box.classList.remove("hidden", "has-error");
    const hasErrors = res.errors && res.errors.length > 0;
    if (hasErrors && !res.inserted && !res.updated && !res.duplicates) {
      box.classList.add("has-error");
    }
    box.appendChild(
      el("div", {
        text: `Inserted: ${res.inserted} · Updated: ${res.updated} · Duplicates: ${res.duplicates} · Price changes: ${res.price_changes} · Skipped: ${res.skipped || 0}`,
      }),
    );
    const notes = [...(res.warnings || []).map((w) => `Warning: ${w}`), ...(res.errors || []).map((e) => `Error: ${e}`)];
    if (notes.length) {
      const ul = el("ul");
      for (const n of notes) ul.appendChild(el("li", { text: n }));
      box.appendChild(ul);
    }
  }

  function renderEbayResult(res) {
    const box = document.getElementById("ebay-result");
    box.innerHTML = "";
    box.classList.remove("hidden", "has-error");
    const results = res.results || [];
    if (results.some((r) => !r.ok && !r.skipped)) {
      box.classList.add("has-error");
    }
    box.appendChild(el("strong", { text: "SYNTHETIC provider run summary:" }));
    const ul = el("ul");
    for (const r of results) {
      if (r.skipped) {
        ul.appendChild(el("li", { text: `${r.watchlist_name}: skipped (${r.skipped})` }));
      } else if (!r.ok) {
        ul.appendChild(
          el("li", {
            text: `${r.watchlist_name}: FAILED after ${r.attempts} attempts (backoff: ${(r.backoff_seconds || []).join("s, ")}s). Next retry: ${r.next_retry_at}. Error: ${r.error}`,
          }),
        );
      } else {
        const s = r.summary || {};
        ul.appendChild(
          el(
            "li",
            {},
            `${r.watchlist_name}: OK (attempts=${r.attempts}) · inserted=${s.inserted} updated=${s.updated} duplicates=${s.duplicates} price_changes=${s.price_changes} `,
            r.request_preview ? el("code", { text: r.request_preview }) : null,
          ),
        );
      }
    }
    box.appendChild(ul);
  }

  // --- Digest ---

  function linkOrText(url, label) {
    const href = safeUrl(url);
    if (href) {
      return el("a", { href, target: "_blank", rel: "noopener noreferrer", text: label || "link" });
    }
    return el("span", { text: label ? `${label} (no link)` : "no link" });
  }

  function renderDigestList(items, formatter, emptyText = "None in this window.") {
    if (!items.length) return el("p", { className: "hint", text: emptyText });
    const ul = el("ul");
    for (const item of items) ul.appendChild(formatter(item));
    return ul;
  }

  function renderActiveDigestTab() {
    const d = state.digest;
    if (!d) return;
    document.querySelectorAll(".subtab-btn").forEach((btn) => {
      btn.classList.toggle("active", btn.dataset.dtab === state.activeDigestTab);
    });
    const wrap = document.getElementById("digest-content");
    wrap.innerHTML = "";

    const tab = state.activeDigestTab;
    if (tab === "nearby") {
      const confirmed = d.new_nearby.confirmed || [];
      const unknown = d.new_nearby.distance_unknown || [];
      wrap.appendChild(el("h3", { text: `New Nearby — Confirmed Within Radius (${confirmed.length})` }));
      wrap.appendChild(
        renderDigestList(confirmed, (item) =>
          el(
            "li",
            {},
            el("strong", { text: item.title }),
            item.data_kind === "synthetic" ? el("span", { className: "badge badge-synthetic", text: " SYNTHETIC" }) : null,
            ` — ${item.price_display} · ${item.distance_display} · ${item.coarse_area || "area unknown"} · `,
            linkOrText(item.canonical_url, item.source || "source"),
          ),
          "No confirmed within-radius listings in this window.",
        ),
      );
      wrap.appendChild(el("h4", { text: `Distance Unknown — never invented (${unknown.length})` }));
      wrap.appendChild(
        renderDigestList(unknown, (item) =>
          el(
            "li",
            {},
            el("strong", { text: item.title }),
            item.data_kind === "synthetic" ? el("span", { className: "badge badge-synthetic", text: " SYNTHETIC" }) : null,
            ` — ${item.price_display} · distance unknown · ${item.coarse_area || "area unknown"} · `,
            linkOrText(item.canonical_url, item.source || "source"),
          ),
        ),
      );
    } else if (tab === "drops") {
      const drops = d.price_drops || [];
      const others = d.other_price_changes || [];
      wrap.appendChild(el("h3", { text: `Price Drops (${drops.length})` }));
      wrap.appendChild(
        renderDigestList(drops, (item) =>
          el(
            "li",
            {},
            el("strong", { text: item.title }),
            `: ${item.previous_price_display} → ${item.price_display} (${item.delta_display}) · ${item.distance_display} · `,
            linkOrText(item.canonical_url, item.source || "source"),
          ),
          "No price drops in this window.",
        ),
      );
      if (others.length) {
        wrap.appendChild(el("h4", { text: `Other Price Changes (${others.length})` }));
        wrap.appendChild(
          renderDigestList(others, (item) =>
            el(
              "li",
              {},
              el("strong", { text: item.title }),
              `: ${item.previous_price_display} → ${item.price_display} (${item.delta_display}) · `,
              linkOrText(item.canonical_url, item.source || "source"),
            ),
          ),
        );
      }
    } else if (tab === "watching") {
      const watching = d.watching || [];
      wrap.appendChild(el("h3", { text: `Watching & Favorites (${watching.length})` }));
      wrap.appendChild(
        renderDigestList(watching, (item) =>
          el(
            "li",
            {},
            el("strong", { text: item.title }),
            ` [${item.status}] — ${item.price_display} · ${item.distance_display} · `,
            linkOrText(item.canonical_url, item.source || "source"),
          ),
          "No followed or watching listings yet.",
        ),
      );
    } else if (tab === "freshness") {
      const sources = d.source_freshness || [];
      wrap.appendChild(el("h3", { text: `Source Freshness (${sources.length})` }));
      wrap.appendChild(
        renderDigestList(sources, (s) =>
          el(
            "li",
            {},
            el("strong", { text: s.source }),
            ` [${s.integration_mode}] — `,
            el("span", { className: `badge ${freshnessBadgeClass(s.freshness)}`, text: s.freshness }),
            ` · last success: ${s.last_success_at || "never"} · failures: ${s.consecutive_failures}`,
            s.last_error ? ` · error: ${s.last_error}` : "",
            s.next_retry_at ? ` · next retry: ${s.next_retry_at}` : "",
          ),
          "No sources recorded yet.",
        ),
      );
    } else {
      const unknownSummary = Object.entries(d.unknown_counts || {})
        .map(([k, v]) => `${v} missing ${k}`)
        .join(", ");
      wrap.appendChild(el("h3", { text: `Clear Unknowns (${(d.unknown_items || []).length})` }));
      if (unknownSummary) wrap.appendChild(el("p", { className: "hint", text: unknownSummary }));
      wrap.appendChild(
        renderDigestList(d.unknown_items || [], (item) =>
          el("li", {}, el("strong", { text: item.title }), `: missing ${(item.unknowns || []).join(", ")}`),
          "No missing key fields.",
        ),
      );
    }
  }

  async function loadDigest() {
    const sinceInput = document.getElementById("digest-since");
    const params = new URLSearchParams();
    if (sinceInput.value) params.set("since", sinceInput.value);
    if (document.getElementById("digest-archived").checked) params.set("include_archived", "1");

    const digest = await api(`/api/digest?${params.toString()}`);
    if (!sinceInput.value && digest.since) sinceInput.value = digest.since;
    state.digest = digest;
    document.getElementById("digest-markdown").textContent = digest.markdown || "";

    const staleBadge = document.getElementById("digest-stale-banner");
    const staleCount = digest.totals.sources_stale || 0;
    if (staleCount > 0) {
      staleBadge.textContent = `${staleCount} stale/error/unsynced source${staleCount === 1 ? "" : "s"}`;
      staleBadge.classList.remove("hidden");
    } else {
      staleBadge.classList.add("hidden");
    }
    renderActiveDigestTab();
  }

  function wireEvents() {
    document.querySelectorAll(".tab-btn").forEach((btn) => {
      btn.addEventListener("click", () => switchTab(btn.dataset.tab));
    });
    document.querySelectorAll(".subtab-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        state.activeDigestTab = btn.dataset.dtab;
        renderActiveDigestTab();
      });
    });

    const reloadFiltered = () => loadListings().catch((e) => showToast(e.message));
    let searchTimer = null;
    document.getElementById("filter-q").addEventListener("input", () => {
      clearTimeout(searchTimer);
      searchTimer = setTimeout(reloadFiltered, 150);
    });
    document.getElementById("filter-area").addEventListener("input", () => {
      clearTimeout(searchTimer);
      searchTimer = setTimeout(reloadFiltered, 150);
    });
    ["filter-status", "filter-source", "filter-sort", "filter-fav", "filter-archived"].forEach((id) => {
      document.getElementById(id).addEventListener("change", reloadFiltered);
    });
    document.getElementById("filter-reset").addEventListener("click", () => {
      document.getElementById("filter-q").value = "";
      document.getElementById("filter-status").value = "all";
      document.getElementById("filter-source").value = "all";
      document.getElementById("filter-area").value = "";
      document.getElementById("filter-sort").value = "recent";
      document.getElementById("filter-fav").checked = false;
      document.getElementById("filter-archived").checked = true;
      reloadFiltered();
    });

    document.getElementById("wl-form").addEventListener("submit", async (e) => {
      e.preventDefault();
      const editId = document.getElementById("wl-edit-id").value;
      const payload = {
        name: document.getElementById("wl-name").value,
        region_label: document.getElementById("wl-region").value,
        country: document.getElementById("wl-country").value,
        postal_code: document.getElementById("wl-postal").value,
        radius: document.getElementById("wl-radius").value,
        radius_unit: document.getElementById("wl-unit").value,
        keywords: document.getElementById("wl-keywords").value,
        source_filter: document.getElementById("wl-source").value,
        max_price: document.getElementById("wl-max-price").value,
        currency: document.getElementById("wl-currency").value,
        refresh_interval_minutes: Number(document.getElementById("wl-interval").value || 60),
        enabled: document.getElementById("wl-enabled").checked,
      };
      try {
        if (editId) {
          await api(`/api/watchlists/${editId}`, { method: "PATCH", body: JSON.stringify(payload) });
          showToast("Watchlist updated");
        } else {
          await api("/api/watchlists", { method: "POST", body: JSON.stringify(payload) });
          showToast("Watchlist saved");
        }
        resetWatchlistForm();
        document.getElementById("wl-name").focus();
        await Promise.all([loadMeta(), loadWatchlists(), loadSources()]);
      } catch (err) {
        showToast(err.message);
      }
    });
    document.getElementById("wl-cancel-btn").addEventListener("click", () => {
      const editId = document.getElementById("wl-edit-id").value;
      resetWatchlistForm();
      const editButton = document.getElementById(`wl-edit-${editId}`);
      (editButton || document.getElementById("wl-name")).focus();
    });
    document.getElementById("wl-load-demo").addEventListener("click", async () => {
      try {
        const res = await api("/api/watchlists/demo", { method: "POST", body: JSON.stringify({}) });
        showToast(`Loaded ${res.created} synthetic watchlist(s)`);
        await Promise.all([loadMeta(), loadWatchlists(), loadSources()]);
      } catch (err) {
        showToast(err.message);
      }
    });
    document.getElementById("sources-refresh").addEventListener("click", () => {
      loadSources().catch((e) => showToast(e.message));
    });

    document.getElementById("paste-submit").addEventListener("click", async () => {
      const text = document.getElementById("paste-input").value;
      const seenAt = document.getElementById("paste-seen").value || null;
      try {
        const res = await api("/api/import/paste", {
          method: "POST",
          body: JSON.stringify({ text, seen_at: seenAt }),
        });
        renderImportResult("paste-result", res);
        showToast(`Imported: ${res.inserted} new, ${res.updated} updated`);
        await loadMeta();
      } catch (err) {
        renderImportResult("paste-result", { inserted: 0, updated: 0, duplicates: 0, price_changes: 0, skipped: 0, warnings: [], errors: [err.message] });
      }
    });

    document.getElementById("fb-submit").addEventListener("click", async () => {
      const text = document.getElementById("fb-input").value;
      const seenAt = document.getElementById("fb-seen").value || null;
      try {
        const res = await api("/api/import/facebook-manual", {
          method: "POST",
          body: JSON.stringify({ text, seen_at: seenAt }),
        });
        renderImportResult("fb-result", res);
        showToast("Captured observed Facebook listing");
        await loadMeta();
      } catch (err) {
        renderImportResult("fb-result", { inserted: 0, updated: 0, duplicates: 0, price_changes: 0, skipped: 0, warnings: [], errors: [err.message] });
      }
    });

    document.getElementById("csv-submit").addEventListener("click", async () => {
      const fileInput = document.getElementById("csv-file");
      const file = fileInput.files && fileInput.files[0];
      if (!file) {
        showToast("Choose a CSV file first.");
        return;
      }
      const csv = await file.text();
      const seenAt = document.getElementById("csv-seen").value || null;
      try {
        const res = await api("/api/import/csv", {
          method: "POST",
          body: JSON.stringify({ csv, seen_at: seenAt }),
        });
        renderImportResult("csv-result", res);
        showToast(`CSV processed: ${res.inserted} new, ${res.updated} updated`);
        await loadMeta();
      } catch (err) {
        renderImportResult("csv-result", { inserted: 0, updated: 0, duplicates: 0, price_changes: 0, skipped: 0, warnings: [], errors: [err.message] });
      }
    });

    document.getElementById("ebay-run").addEventListener("click", async () => {
      const snapshot = document.getElementById("ebay-snapshot").value;
      const simFail = Number(document.getElementById("ebay-sim-fail").value || 0);
      try {
        const res = await api("/api/providers/ebay-synthetic/refresh", {
          method: "POST",
          body: JSON.stringify({ snapshot, simulate_failures: simFail }),
        });
        renderEbayResult(res);
        showToast("Synthetic eBay refresh finished");
        await loadMeta();
      } catch (err) {
        showToast(err.message);
      }
    });

    document.getElementById("demo-load").addEventListener("click", async () => {
      try {
        const res = await api("/api/demo", { method: "POST", body: JSON.stringify({}) });
        renderImportResult("demo-result", res);
        showToast("Loaded fictional CSV demo fixtures");
        await loadMeta();
      } catch (err) {
        showToast(err.message);
      }
    });

    document.getElementById("digest-refresh").addEventListener("click", () => {
      loadDigest().catch((e) => showToast(e.message));
    });
    document.getElementById("digest-archived").addEventListener("change", () => {
      loadDigest().catch((e) => showToast(e.message));
    });
    document.getElementById("digest-copy").addEventListener("click", async () => {
      if (!state.digest) await loadDigest();
      try {
        await navigator.clipboard.writeText((state.digest && state.digest.markdown) || "");
        showToast("Digest Markdown copied");
      } catch {
        showToast("Clipboard unavailable — copy from Markdown section below.");
      }
    });
  }

  async function init() {
    wireEvents();
    await loadMeta();
    await loadListings();
  }

  init().catch((err) => showToast(`Failed to initialize: ${err.message}`));
})();
