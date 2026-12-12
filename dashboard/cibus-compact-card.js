const CIBUS_ENTITIES = {
  personalCode: 'sensor.cibus_pluxee_my_payment_code',
  friendCode: 'sensor.cibus_pluxee_friend_payment_code',
  personalButton: 'button.cibus_pluxee_generate_my_code',
  friendButton: 'button.cibus_pluxee_generate_friend_code',
  friendSelect: 'select.cibus_pluxee_payment_code_friend',
  refreshButton: 'button.cibus_pluxee_refresh_friends',
};

const CIBUS_CARD = `
  <style>
    ha-card { padding: 16px; }
    .actions, .codes { display: grid; grid-template-columns: 1fr 1fr; gap: 8px; }
    .codes { margin-top: 10px; }
    .codes > :only-child { grid-column: 1 / -1; }
    .code { min-width: 0; padding: 10px 12px; border: 1px solid var(--divider-color); border-radius: 12px; }
    .recipient { display: block; overflow-wrap: anywhere; font-weight: 600; }
    .digits { display: block; margin-block: 3px; color: var(--primary-text-color); font: 700 clamp(24px, 8vw, 38px)/1.15 ui-monospace, monospace; text-align: right; user-select: text; }
    .deadline, .status { color: var(--secondary-text-color); font-size: 12px; }
    .status { margin: 9px 0 0; }
    .status[data-error] { color: var(--error-color); }
    .picker { display: grid; grid-template-columns: minmax(0, 1fr) auto; gap: 8px; align-items: end; margin-top: 12px; }
    .picker label { display: grid; gap: 4px; font-size: 12px; color: var(--secondary-text-color); }
    button, select { min-height: 44px; font: inherit; color: var(--primary-text-color); background: var(--card-background-color); border: 1px solid var(--divider-color); border-radius: 10px; }
    button { display: flex; justify-content: center; align-items: center; gap: 6px; padding: 6px 8px; cursor: pointer; font-weight: 600; }
    button[data-cibus-action="friendButton"] { color: var(--primary-color); }
    button[aria-busy="true"], button:disabled, select:disabled { opacity: .55; cursor: default; }
    select { width: 100%; padding-inline: 8px; }
    button:focus-visible, select:focus-visible { outline: 2px solid var(--primary-color); outline-offset: 2px; }
    ha-icon { --mdc-icon-size: 19px; }
    [hidden] { display: none !important; }
  </style>
  <ha-card dir="rtl">
    <div class="actions">
      <button type="button" data-cibus-action="personalButton"><ha-icon icon="mdi:account-outline" aria-hidden="true"></ha-icon>קוד אישי</button>
      <button type="button" data-cibus-action="friendButton"><ha-icon icon="mdi:account-multiple-outline" aria-hidden="true"></ha-icon>קוד לחבר</button>
    </div>
    <div class="codes" aria-live="polite" hidden></div>
    <p class="status" role="status" hidden></p>
    <div class="picker">
      <label>חבר לקוד תשלום<select aria-label="חבר לקוד תשלום"></select></label>
      <button type="button" data-cibus-action="refreshButton" aria-label="רענון חברים" title="רענון חברים"><ha-icon icon="mdi:refresh" aria-hidden="true"></ha-icon></button>
    </div>
  </ha-card>`;

class CibusCompactCard extends HTMLElement {
  constructor() {
    super();
    this.attachShadow({mode: 'open'}).innerHTML = CIBUS_CARD;
    this.select = this.shadowRoot.querySelector('select');
    this.cards = this.shadowRoot.querySelector('.codes');
    this.status = this.shadowRoot.querySelector('.status');
    this.buttons = Object.fromEntries([...this.shadowRoot.querySelectorAll('button')].map(button => [button.dataset.cibusAction, button]));
    this.select.addEventListener('change', () => this.selectFriend());
    for (const [action, button] of Object.entries(this.buttons)) {
      button.addEventListener('click', () => this.press(action));
    }
  }

  setConfig(config) {
    this.entities = {...CIBUS_ENTITIES, ...config.entities};
    this.update();
  }

  getCardSize() { return 3; }

  set hass(hass) {
    this.homeAssistant = hass;
    this.update();
  }

  connectedCallback() { this.update(); }

  disconnectedCallback() { clearTimeout(this.expiryTimer); }

  entity(key) { return this.homeAssistant?.states[this.entities[key]]; }

  available(key) {
    const entity = this.entity(key);
    return this.homeAssistant?.connected !== false && !!entity && entity.state !== 'unavailable';
  }

  showStatus(message, error = false) {
    this.status.textContent = message;
    this.status.hidden = !message;
    this.status.toggleAttribute('data-error', error);
  }

  async press(action) {
    if (this.waiting || !this.available(action)) return;
    const refreshing = action === 'refreshButton';
    this.waiting = action;
    this.showStatus(refreshing ? 'מרענן חברים…' : 'מפיק קוד…');
    this.update();
    try {
      await this.homeAssistant.callService('button', 'press', {entity_id: this.entities[action]});
      this.showStatus('');
    } catch {
      this.showStatus(refreshing ? 'רשימת החברים לא נטענה. נסו שוב.' : 'הקוד לא הופק. נסו שוב בעוד כמה שניות.', true);
    } finally {
      this.waiting = null;
      this.update();
    }
  }

  async selectFriend() {
    if (!this.available('friendSelect')) return;
    this.waiting = 'friendSelect';
    this.showStatus('');
    this.update();
    try {
      await this.homeAssistant.callService('select', 'select_option', {entity_id: this.entities.friendSelect, option: this.select.value});
    } catch {
      this.showStatus('בחירת החבר לא נשמרה. נסו שוב.', true);
    } finally {
      this.waiting = null;
      this.update();
    }
  }

  codeFor(key, recipient) {
    const entity = this.entity(key);
    const code = entity?.attributes.code;
    const until = Date.parse(entity?.attributes.visible_until ?? '');
    if (entity?.state !== 'valid' || !code || !(until > Date.now())) return null;
    return {recipient, code, until};
  }

  update() {
    if (!this.entities || !this.homeAssistant) return;
    const current = this.entity('friendSelect');
    const options = current?.attributes.options ?? [];
    if (this.optionsKey !== JSON.stringify(options)) {
      this.optionsKey = JSON.stringify(options);
      this.select.replaceChildren(...options.map(value => new Option(value === '—' ? 'בחר חבר' : value, value)));
    }
    if (this.waiting !== 'friendSelect') this.select.value = current?.state ?? '';
    this.select.disabled = !!this.waiting || !this.available('friendSelect');
    for (const [action, button] of Object.entries(this.buttons)) {
      button.disabled = !!this.waiting || !this.available(action);
      button.setAttribute('aria-busy', String(this.waiting === action));
    }

    const friend = this.entity('friendCode')?.attributes.recipient_name;
    const codes = [this.codeFor('personalCode', 'שלי'), friend && this.codeFor('friendCode', friend)].filter(Boolean);
    if (this.codesKey !== JSON.stringify(codes)) {
      this.codesKey = JSON.stringify(codes);
      this.cards.replaceChildren(...codes.map(code => this.codePanel(code)));
      this.cards.hidden = codes.length === 0;
    }
    clearTimeout(this.expiryTimer);
    if (this.isConnected && codes.length) {
      this.expiryTimer = setTimeout(() => this.update(), Math.max(0, Math.min(...codes.map(code => code.until)) - Date.now()));
    }
  }

  codePanel({recipient, code, until}) {
    const panel = document.createElement('section');
    panel.className = 'code';
    const label = document.createElement('bdi');
    label.className = 'recipient';
    label.textContent = recipient;
    const digits = document.createElement('span');
    digits.className = 'digits';
    digits.dir = 'ltr';
    digits.textContent = code;
    const deadline = document.createElement('span');
    deadline.className = 'deadline';
    const time = new Intl.DateTimeFormat('he-IL', {hour: '2-digit', minute: '2-digit', timeZone: this.homeAssistant.config.time_zone}).format(until);
    deadline.textContent = `מוצג עד ${time}`;
    panel.append(label, digits, deadline);
    return panel;
  }
}

if (!customElements.get('cibus-compact-card')) customElements.define('cibus-compact-card', CibusCompactCard);
