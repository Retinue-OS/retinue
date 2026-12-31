// <retinue-instance-settings> — the settings of this instance, the same for
// every device: how it presents itself (name and accent colour, GET/POST
// /instance), the navigation row's tab order and hidden tabs (GET/POST
// /nav-layout), whether it follows focus modes (GET /attention/profile, POST
// /attention/modes {enabled}), which model each subagent runs on (GET/POST
// /agent-models), and the system pages (gateways, Claude sign-in, pending sends, the life store).
//
// Two pages show it: the Settings page (settings.html, its "This instance"
// section) and settings-instance.html, which the Android app embeds as the
// last section of its own settings page. The element renders into the light
// DOM, so the page's styles.css applies; it carries no state of its own and
// re-renders every card from the server's answer, so what is shown is what is
// in force. A card whose endpoint the gateway does not offer (an older one)
// stays hidden.

const TEMPLATE = `
  <section class="scard" data-instance hidden>
    <h2>Name and colour</h2>
    <p class="hint">How this Retinue presents itself, on every device: a short
      name for the home-screen icon, the page titles and the Android app's
      endpoint menu, and the accent colour of the icons and the dashboard. An
      installed home-screen icon picks up a new name or colour when the
      browser next checks the manifest, about daily.</p>
    <label class="num-setting instance-name">Name
      <input type="text" autocomplete="off" spellcheck="false" maxlength="40" data-instance-name
        data-dictate-exempt="saves-on-change">
    </label>
    <label class="num-setting instance-color">Accent colour
      <input type="color" data-instance-color>
    </label>
    <div class="shell-actions">
      <button type="button" class="setting-btn" data-instance-stock-color>Stock colour</button>
    </div>
    <p class="hint" data-instance-note hidden></p>
  </section>

  <section class="scard" data-nav-layout hidden>
    <h2>Navigation</h2>
    <p class="hint">The tabs of the row at the top of every page, on every
      device: move them up or down, and switch off the ones you do not use.
      The first tab shown is the page the dashboard opens with. Settings and
      the pending sends always stay at the row's end.</p>
    <ol class="nav-layout-rows" data-nav-layout-rows></ol>
    <div class="shell-actions">
      <button type="button" class="setting-btn" data-nav-layout-reset>Default order</button>
    </div>
    <p class="hint" data-nav-layout-note hidden></p>
  </section>

  <section class="scard" data-focus hidden>
    <h2>Focus modes</h2>
    <p class="hint">Rest, Focused, Chores and Social, by schedule or set by
      hand from the home's header: what may ring depends on the mode in force.
      Useful on a personal instance; on a shared one, or one with a single
      remit, turn them off — then anything time-sensitive rings at any time,
      active items wait for the next digest and passive ones are only
      listed. The week and the modes are kept for
      when they are turned back on.</p>
    <label class="num-setting">Follow focus modes on this instance
      <input type="checkbox" data-focus-enabled>
    </label>
    <p class="hint" data-focus-note hidden></p>
  </section>

  <section class="scard" data-agent-models hidden>
    <h2>Agent models</h2>
    <p class="hint">Which model each of Ara's subagents runs on in dashboard
      threads, messenger turns, scheduled jobs and Ask-Ara answers; a change
      applies to their next dispatch. The Claude-app session keeps the
      built-in models. "Built-in" is the model the agent's definition pins.
      Every agent calls tools — even the Secretary reads its style files —
      so pick a model that supports tool use; small local tags often do
      not.</p>
    <div data-agent-models-rows></div>
    <p class="hint" data-agent-models-note hidden></p>
  </section>

  <section class="scard" data-keyboard-settings hidden>
    <h2>Ara keyboard</h2>
    <p class="hint">The model behind <em>Process</em> in the Ara keyboard of
      the Android app: it reworks the draft (or carries out the instruction in
      it) in one call, with no tools and nothing kept. A fast model keeps the
      wait short.</p>
    <label class="num-setting agent-model"><span>Process model</span>
      <select data-keyboard-model></select></label>
    <p class="hint" data-keyboard-note hidden></p>
  </section>

  <section class="scard">
    <h2>System</h2>
    <ul class="linklist">
      <li><a href="/gateways">Messenger gateways &mdash; connection status &amp; pairing</a></li>
      <li><a href="/claude-auth">Claude sign-in &mdash; account status &amp; browser re-login</a></li>
      <li><a href="/sends">Pending sends &mdash; messages waiting for approval</a></li>
      <li><a href="/sparql">Life store &mdash; SPARQL endpoint, ontology &amp; runnable example queries</a></li>
    </ul>
  </section>
`;

class RetinueInstanceSettings extends HTMLElement {
  connectedCallback() {
    if (this._wired) return;
    this._wired = true;
    this.innerHTML = TEMPLATE;
    this._wireInstance();
    this._wireNavLayout();
    this._wireFocus();
    this._wireAgentModels();
    this._wireKeyboard();
  }

  // Ara keyboard (GET/POST /keyboard/settings): the model Process runs on.
  // "Default" is no choice of the dashboard's (KEYBOARD_PROCESS_MODEL, else
  // Sonnet); a choice saves on change and the card re-renders from the
  // server's answer. Hidden when the gateway offers no model.
  _wireKeyboard() {
    const card = this.querySelector('[data-keyboard-settings]');
    const select = this.querySelector('[data-keyboard-model]');
    const note = this.querySelector('[data-keyboard-note]');
    const render = (data) => {
      const models = Array.isArray(data.models) ? data.models : [];
      if (!models.length) { card.hidden = true; this._changed(); return; }
      card.hidden = false;
      select.replaceChildren();
      const pick = typeof data.process_model === 'string' ? data.process_model : '';
      const add = (value, text) => {
        const opt = document.createElement('option');
        opt.value = value; opt.textContent = text; opt.selected = value === pick;
        select.appendChild(opt);
      };
      add('', `Default${data.default_model ? ` (${data.default_model})` : ''}`);
      let present = !pick;
      for (const m of models) {
        if (m.id === pick) present = true;
        add(m.id, m.label || m.id);
      }
      // A stored choice no longer offered: show it rather than lie.
      if (!present) add(pick, pick);
      select.disabled = false;
      this._changed();
    };
    select.addEventListener('change', async () => {
      select.disabled = true;
      try {
        const res = await fetch('/keyboard/settings', {
          method: 'POST', headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ process_model: select.value }),
        });
        const body = await res.json().catch(() => ({}));
        if (!res.ok) throw new Error(body.error || `HTTP ${res.status}`);
        note.hidden = true;
        render(body);
      } catch (err) {
        note.textContent = `Could not save: ${err.message}`;
        note.hidden = false;
        select.disabled = false;
        this._changed();
      }
    });
    (async () => {
      try {
        const res = await fetch('/keyboard/settings', { cache: 'no-store' });
        if (!res.ok) return;
        render(await res.json());
      } catch (_err) { /* card stays hidden */ }
    })();
  }

  // Name and colour (GET/POST /instance): each field saves on change and the
  // card re-renders from the server's answer; the deployment default
  // (RETINUE_INSTANCE_NAME) shows as the name's placeholder.
  _wireInstance() {
    const card = this.querySelector('[data-instance]');
    const name = this.querySelector('[data-instance-name]');
    const color = this.querySelector('[data-instance-color]');
    const stock = this.querySelector('[data-instance-stock-color]');
    const note = this.querySelector('[data-instance-note]');
    let stockColor = '#6ea8fe';
    // A colour is stored (the Stock colour button has something to clear).
    let storedColor = false;
    const render = (data) => {
      card.hidden = false;
      stockColor = data.stock_color || stockColor;
      if (document.activeElement !== name) name.value = data.name || '';
      name.placeholder = (data.defaults && data.defaults.name) || 'Retinue';
      if (Number.isFinite(data.max_name_length)) name.maxLength = data.max_name_length;
      color.value = (data.effective && data.effective.color) || stockColor;
      storedColor = !!data.color;
      stock.disabled = !storedColor;
      this._changed();
    };
    const save = async (body) => {
      name.disabled = color.disabled = stock.disabled = true;
      try {
        const res = await fetch('/instance', {
          method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body),
        });
        const data = await res.json().catch(() => ({}));
        if (!res.ok) throw new Error(data.error || `HTTP ${res.status}`);
        note.hidden = true;
        render(data);
      } catch (err) {
        note.textContent = `Could not save: ${err.message}`;
        note.hidden = false;
        this._changed();
      } finally {
        // On success render has set these from the answer; on failure they go
        // back to what was in force before the attempt.
        name.disabled = color.disabled = false;
        stock.disabled = !storedColor;
      }
    };
    name.addEventListener('change', () => save({ name: name.value }));
    color.addEventListener('change', () => save({ color: color.value }));
    stock.addEventListener('click', () => save({ color: '' }));
    (async () => {
      try {
        const res = await fetch('/instance', { cache: 'no-store' });
        if (!res.ok) return;
        render(await res.json());
      } catch (_err) { /* card stays hidden */ }
    })();
  }

  // The navigation row (GET/POST /nav-layout, scripts/nav_layout.py): one
  // row per tab in its order, with ↑/↓ to move it and a switch to show it.
  // Every press saves the whole layout and the card re-renders from the
  // server's answer, which also says which tab is the default page. The
  // switch of the last tab shown is disabled: one always stays.
  _wireNavLayout() {
    const card = this.querySelector('[data-nav-layout]');
    const list = this.querySelector('[data-nav-layout-rows]');
    const reset = this.querySelector('[data-nav-layout-reset]');
    const note = this.querySelector('[data-nav-layout-note]');
    let tabs = [];
    let customized = false;
    let busy = false;
    const setBusy = (on) => {
      busy = on;
      for (const el of card.querySelectorAll('button, input')) el.disabled = on;
    };
    const save = async (body) => {
      if (busy) return;
      setBusy(true);
      try {
        const res = await fetch('/nav-layout', {
          method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body),
        });
        const data = await res.json().catch(() => ({}));
        if (!res.ok) throw new Error(data.error || `HTTP ${res.status}`);
        note.textContent = 'Saved. Other pages pick it up when they next load.';
        note.hidden = false;
        render(data);
      } catch (err) {
        note.textContent = `Could not save: ${err.message}`;
        note.hidden = false;
        render({ tabs, customized });
      } finally {
        busy = false;
      }
    };
    const layoutOf = (rows) => ({
      order: rows.map((t) => t.id), hidden: rows.filter((t) => t.hidden).map((t) => t.id),
    });
    const render = (data) => {
      tabs = Array.isArray(data.tabs) ? data.tabs.map((t) => ({ ...t })) : [];
      if (!tabs.length) { card.hidden = true; this._changed(); return; }
      card.hidden = false;
      const shown = tabs.filter((t) => !t.hidden).length;
      const first = tabs.find((t) => !t.hidden);
      list.replaceChildren();
      tabs.forEach((t, i) => {
        const li = document.createElement('li');
        li.className = 'nav-layout-row' + (t.hidden ? ' is-hidden' : '');
        const label = document.createElement('label');
        label.className = 'nav-layout-label';
        const box = document.createElement('input');
        box.type = 'checkbox';
        box.checked = !t.hidden;
        box.disabled = !t.hidden && shown === 1;
        box.setAttribute('aria-label', `Show ${t.label}`);
        box.addEventListener('change', () => {
          const rows = tabs.map((r) => (r.id === t.id ? { ...r, hidden: !box.checked } : r));
          save(layoutOf(rows));
        });
        const name = document.createElement('span');
        name.textContent = t.label;
        label.append(box, name);
        if (first && t.id === first.id) {
          const tag = document.createElement('span');
          tag.className = 'nav-layout-default';
          tag.textContent = 'opens first';
          label.appendChild(tag);
        }
        const move = (delta) => {
          const rows = tabs.slice();
          const [row] = rows.splice(i, 1);
          rows.splice(i + delta, 0, row);
          save(layoutOf(rows));
        };
        const up = document.createElement('button');
        up.type = 'button'; up.className = 'nav-layout-move'; up.textContent = '\u2191';
        up.setAttribute('aria-label', `Move ${t.label} up`);
        up.disabled = i === 0;
        up.addEventListener('click', () => move(-1));
        const down = document.createElement('button');
        down.type = 'button'; down.className = 'nav-layout-move'; down.textContent = '\u2193';
        down.setAttribute('aria-label', `Move ${t.label} down`);
        down.disabled = i === tabs.length - 1;
        down.addEventListener('click', () => move(1));
        li.append(label, up, down);
        list.appendChild(li);
      });
      customized = !!data.customized;
      reset.disabled = !customized;
      this._changed();
    };
    reset.addEventListener('click', () => save({ reset: true }));
    (async () => {
      try {
        const res = await fetch('/nav-layout', { cache: 'no-store' });
        if (!res.ok) return;
        render(await res.json());
      } catch (_err) { /* card stays hidden */ }
    })();
  }

  // Focus modes on or off (focus.json `enabled`, on unless set to false):
  // read from GET /attention/profile, written through the same patch the
  // Focus rules take (POST /attention/modes {enabled}); the switch shows what
  // the server answered.
  _wireFocus() {
    const card = this.querySelector('[data-focus]');
    const box = this.querySelector('[data-focus-enabled]');
    const note = this.querySelector('[data-focus-note]');
    const render = (focus) => {
      card.hidden = false;
      box.checked = !focus || focus.enabled !== false;
      box.disabled = false;
      this._changed();
    };
    box.addEventListener('change', async () => {
      const wanted = box.checked;
      box.disabled = true;
      try {
        const res = await fetch('/attention/modes', {
          method: 'POST', headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ enabled: wanted }),
        });
        const data = await res.json().catch(() => ({}));
        if (!res.ok) throw new Error(data.error || `HTTP ${res.status}`);
        note.hidden = true;
        render(data.focus);
      } catch (err) {
        box.checked = !wanted;
        box.disabled = false;
        note.textContent = `Could not save: ${err.message}`;
        note.hidden = false;
        this._changed();
      }
    });
    (async () => {
      try {
        const res = await fetch('/attention/profile', { cache: 'no-store' });
        if (!res.ok) return;
        render((await res.json()).focus);
      } catch (_err) { /* card stays hidden */ }
    })();
  }

  // Agent models (GET/POST /agent-models): one dropdown per subagent, built
  // from the same model list the thread picker offers, after "Built-in" and,
  // where RETINUE_AGENT_MODELS sets one, "Deployment default". A choice is
  // saved on change and the card re-rendered from the server's answer, so what
  // is shown is what the next spawned dispatch will run. The card stays hidden
  // when the gateway offers no model.
  _wireAgentModels() {
    const card = this.querySelector('[data-agent-models]');
    const rows = this.querySelector('[data-agent-models-rows]');
    const note = this.querySelector('[data-agent-models-note]');
    const render = (data) => {
      const models = Array.isArray(data.models) ? data.models : [];
      const agents = Array.isArray(data.agents) ? data.agents : [];
      if (!agents.length || !models.length) { card.hidden = true; this._changed(); return; }
      card.hidden = false;
      rows.replaceChildren();
      for (const a of agents) {
        const label = document.createElement('label');
        label.className = 'num-setting agent-model';
        const agentName = document.createElement('span');
        agentName.textContent = a.label;
        agentName.title = a.description || '';
        label.appendChild(agentName);
        const select = document.createElement('select');
        select.dataset.agent = a.id;
        const addOption = (value, text, selected, reset = false) => {
          const opt = document.createElement('option');
          opt.value = value; opt.textContent = text; opt.selected = selected;
          if (reset) opt.dataset.reset = '1';
          select.appendChild(opt);
        };
        // A fixed agent runs on its built-in model whatever is stored for it.
        const pick = a.overridable ? a.chosen : '';
        const deployment = a.overridable ? a.env_default : '';
        addOption('', `Built-in${a.builtin ? ` (${a.builtin})` : ''}`,
          pick === '' || (pick === null && !deployment));
        // No dashboard choice: the agent follows RETINUE_AGENT_MODELS.
        if (deployment) addOption('', `Deployment default (${deployment})`, pick === null, true);
        let present = !pick;
        for (const m of models) {
          if (pick && m.id === pick) present = true;
          addOption(m.id, m.label || m.id, !!pick && m.id === pick);
        }
        // A stored choice no longer on the offered list (dropped upstream
        // since): show it rather than lie.
        if (!present) addOption(pick, pick, true);
        select.disabled = !a.overridable;
        if (!a.overridable) agentName.title = 'This agent’s definition cannot be overridden.';
        select.addEventListener('change', async () => {
          select.disabled = true;
          try {
            const res = await fetch('/agent-models', {
              method: 'POST', headers: { 'Content-Type': 'application/json' },
              body: JSON.stringify(select.selectedOptions[0]?.dataset.reset
                ? { agent: a.id, reset: true } : { agent: a.id, model: select.value }),
            });
            const body = await res.json().catch(() => ({}));
            if (!res.ok) throw new Error(body.error || `HTTP ${res.status}`);
            note.hidden = true;
            render(body);
          } catch (err) {
            note.textContent = `Could not save: ${err.message}`;
            note.hidden = false;
            select.disabled = false;
            this._changed();
          }
        });
        label.appendChild(select);
        rows.appendChild(label);
      }
      this._changed();
    };
    (async () => {
      try {
        const res = await fetch('/agent-models', { cache: 'no-store' });
        if (!res.ok) return;
        render(await res.json());
      } catch (_err) { /* card stays hidden */ }
    })();
  }

  // A card appeared, disappeared or changed size: the page embedding this one
  // (settings-instance.html) adjusts its frame.
  _changed() {
    this.dispatchEvent(new CustomEvent('retinue-instance-settings-change', { bubbles: true }));
  }
}

if (!customElements.get('retinue-instance-settings')) {
  customElements.define('retinue-instance-settings', RetinueInstanceSettings);
}
